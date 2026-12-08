"""The art road (PR-22): the one way a picture of a user's book is asked
from the provider.

``make_art_caller`` is the factory, ``gateway.art`` the road, as
``gateway.complete`` is for text. One logical call, in this order:

1. The gates, before anything is written, reserved or asked: the mode and
   the provider are the paid ones and a key exists (the local, disabled mode
   makes no live call and no transport object is even made); the model of
   the operation is one of the two art profiles; the Qwen route is confirmed
   by the operator for user data; the request satisfies the rules of its
   model profile; and the snapshot prices an image -- a compute-billed model
   only through the operator's ceiling document. A refusal here is an
   ``ApiError`` that fails a job once, never a fallback to another model.
2. A ``ModelCall`` row is written with the task UUID that names this attempt
   at the provider from its first byte on; the UUID is written once, and a
   recovery polls it instead of ever submitting another.
3. The guard reserves the budget under the stage of the block
   (``budget.stage``), as for text.
4. A place among the calls in flight (the limiter, kind ``art``), and then
   ONE attempt of the transport: the submit and its polls are one attempt;
   polls are not attempts.
5. The row is settled with what the provider reported, then the guard is
   told; the outcome table is in ADR-0051. The picture is decoded and
   validated before anything is stored, and stored in the private store
   under the trip's prefix. No component row is written here: a component
   needs a request of the planner (a later PR), so the road returns the
   picture's record -- the provenance a component will carry -- to its
   caller.

At most two paid attempts per logical call, and only a rejection that is
known to have run nothing is retried: an overload before the queue, with the
wait the provider named. Everything else -- a task that was accepted and
then failed, a deadline that passed, a connection that was lost -- leaves
the reservation standing and is ended by a person, never by a second task.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import logging
import re
import time
import traceback
import warnings
from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal
from typing import Any
from uuid import UUID, uuid4

from django.conf import settings
from django.utils import timezone
from PIL import Image as PillowImage

from travelbook.core.errors import UNPROCESSABLE, ApiError
from travelbook.core.storage import LocalStorage
from travelbook.gateway import budget, completer, config, limiter, runtime
from travelbook.gateway.interface import Guard, Image
from travelbook.gateway.models import UNKNOWN_FATE, ErrorCategory, ModelCall, Status
from travelbook.gateway.transport import (
    FLUX_AIR,
    NOT_RUN,
    PROTOCOL,
    QWEN_AIR,
    ImageRequest,
    Transport,
    TransportError,
    fingerprint,
    image_request_problems,
)
from travelbook.jobs import clock

logger = logging.getLogger(__name__)

# The operations the road serves: the two of the model configuration. An
# edit works from real crops; a scene is generated from what is known.
OPERATIONS = ("art_edit", "art_scene")

# The codes a caller and the job runner read.
ART_DISABLED = "art_disabled"
ROUTE_NOT_CONFIRMED = "route_not_confirmed"
INVALID_REQUEST = "invalid_art_request"
PRICE_MISSING = "price_missing"
INVALID_OUTPUT = "invalid_output"

DISABLED_MESSAGE = (
    "The art road makes no live call here: it needs ART_PROVIDER=runware, "
    "LLM_MODE=live and a provider key (RUNWARE_API_KEY)."
)
ROUTE_MESSAGE = (
    "The Qwen route is not confirmed for user data: a prompt or a reference "
    "image of a user takes it only after the operator verified the route and "
    "the consent text names it (RUNWARE_QWEN_ROUTE_CONFIRMED)."
)
INVALID_REQUEST_MESSAGE = (
    "The image request does not satisfy the rules of its model profile, so it was not sent."
)
OUTPUT_MESSAGE = "The picture the provider made was refused: {what}"

# What a generated picture of this road is: never documentary. A scene
# without a photo carries the interpretive label of the acceptance criteria
# (AC16, AC27); a drawing made from real crops is generated art as well.
LABEL = "interpretive"
TEXT_TO_IMAGE, EDIT = "text_to_image", "edit"
# What names the way of this road, as ``photo@1`` names the local one: the
# ``made_by`` and the ``style_version`` a component of it will carry.
MADE_BY = "art@1"

# Eight places: the precision of the cost of a call.
CENTS = Decimal("0.00000001")

# The PNG this build writes: the same fixed settings as the local encoder.
PNG_LEVEL = 6

_BASE64 = re.compile(r"(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?")


class _Refused(Exception):
    """The picture the provider made was refused; the words are this
    build's, never the provider's."""


# --- The gates -----------------------------------------------------------------------------


def disabled_reason() -> dict[str, Any] | None:
    """What keeps the road disabled, as facts for the details of the
    refusal; None when the road may make a live call."""
    facts = {
        "art_provider": str(getattr(settings, "ART_PROVIDER", "local")),
        "llm_mode": runtime.mode(),
        "key": bool(getattr(settings, "RUNWARE_API_KEY", "")),
    }
    if facts["art_provider"] != "runware" or facts["llm_mode"] != "live" or not facts["key"]:
        return facts
    return None


def _refuse(code: str, message: str, *, details: dict[str, Any] | None = None) -> ApiError:
    """A refusal of the road that is decided before the provider is asked:
    a job that reads it fails once, and asks no more."""
    return ApiError(code, message, UNPROCESSABLE, details, retryable=False)


def _configured(operation: str) -> tuple[str, Any, Any]:
    """``(model, capability, prices)`` of the operation, as ``ApiError`` when
    the configuration cannot serve it: the configuration of a deployment is
    read per call, and a fault of it ends the attempt instead of retrying
    the same fault."""
    try:
        model = config.model_for(operation)
        entry = config.capability(model)
        price = config.prices(model)
    except config.ConfigError as error:
        raise _refuse(
            PRICE_MISSING, budget.CAUSES["price_missing"], details={"why": str(error)}
        ) from None
    return model, entry, price


# --- What the caller reads -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Artwork:
    """What one accepted art call made: the picture in the private store and
    everything a component of it will name. ``mode`` is ``text_to_image`` or
    ``edit``; ``label`` is ``interpretive`` -- the picture is generated, and
    is never shown as a photograph of the trip. ``cost_usd`` is what the
    provider reported, or None while it has not: the reservation then stays
    held until a person ends the call."""

    model_call_id: UUID
    task_uuid: UUID
    model: str
    attempt: int
    mode: str
    label: str
    key: str
    content_hash: str
    width: int
    height: int
    alpha_channel: bool
    transparent_pixels: bool
    seed: int | None
    cost_usd: Decimal | None
    input_hash: str
    reference_hashes: tuple[str, ...]
    prompt_version: str
    config_version: str
    provenance: dict
    generator: dict

    def as_record(self) -> dict[str, Any]:
        """The artwork as a job result keeps it: JSON, and nothing of what
        was sent or answered."""
        return {
            "model_call_id": str(self.model_call_id),
            "task_uuid": str(self.task_uuid),
            "model": self.model,
            "attempt": self.attempt,
            "mode": self.mode,
            "label": self.label,
            "key": self.key,
            "content_hash": self.content_hash,
            "width": self.width,
            "height": self.height,
            "alpha_channel": self.alpha_channel,
            "transparent_pixels": self.transparent_pixels,
            "seed": self.seed,
            "cost_usd": None if self.cost_usd is None else budget.text(self.cost_usd),
            "input_hash": self.input_hash,
            "reference_hashes": list(self.reference_hashes),
            "provenance": dict(self.provenance),
            "generator": dict(self.generator),
        }


# --- The output ----------------------------------------------------------------------------


def read_output(payload: str | None, *, width: int, height: int) -> tuple[bytes, dict[str, bool]]:
    """The bytes of the picture, and what is true about it, when it is what
    was asked for: decoded, within the byte and pixel caps of this build, a
    PNG, of exactly the requested size. Whether it has an alpha channel and
    whether any pixel is transparent is recorded as it is -- a PNG alone is
    not transparency, and nothing here claims a cutout. ``_Refused`` names
    what is wrong, in this build's own words."""
    if not isinstance(payload, str) or not payload:
        raise _Refused("the provider answered no picture")
    if _BASE64.fullmatch(payload) is None:
        raise _Refused("the picture is not the base64 payload that was asked for")
    try:
        raw = base64.b64decode(payload, validate=False)
    except binascii.Error:
        raise _Refused("the picture is not the base64 payload that was asked for") from None
    if len(raw) > settings.MAX_IMAGE_BYTES:
        raise _Refused("the picture is larger than this build keeps")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", PillowImage.DecompressionBombWarning)
            with PillowImage.open(io.BytesIO(raw)) as opened:
                if opened.format != "PNG":
                    raise _Refused("the picture is not a PNG")
                if opened.width * opened.height > settings.MAX_IMAGE_PIXELS:
                    raise _Refused("the picture has more pixels than this build reads")
                if (opened.width, opened.height) != (width, height):
                    raise _Refused(
                        f"the picture is {opened.width} x {opened.height} pixels, "
                        f"not the {width} x {height} that was asked for"
                    )
                opened.load()
                picture = opened
    except _Refused:
        raise
    except (
        OSError,
        ValueError,
        SyntaxError,
        PillowImage.DecompressionBombError,
        PillowImage.DecompressionBombWarning,
    ):
        raise _Refused("the picture does not decode as the picture it says it is") from None

    if "A" in picture.getbands() or (picture.mode == "P" and "transparency" in picture.info):
        picture = picture.convert("RGBA")
    alpha_channel = "A" in picture.getbands()
    transparent = False
    if alpha_channel:
        lowest, _highest = picture.getchannel("A").getextrema()
        transparent = lowest < 255
    # What is stored is rebuilt from the pixels: nothing the provider put
    # around them -- a comment, a profile, text chunks -- is kept.
    clean = PillowImage.frombytes(picture.mode, picture.size, picture.tobytes())
    buffer = io.BytesIO()
    clean.save(buffer, "PNG", compress_level=PNG_LEVEL)
    return buffer.getvalue(), {"alpha_channel": alpha_channel, "transparent_pixels": transparent}


# --- The road ------------------------------------------------------------------------------


class _ArtRoad:
    """``make_art_caller`` makes one. It holds the transport, the guard and
    the limiter and nothing else: no state between calls."""

    def __init__(self, *, transport: Transport, guard: Guard | None, limiter: Any = None):
        self.transport = transport
        self.guard = guard
        self.limiter = limiter

    def _held(self, job_id: str | None):
        if self.limiter is None:
            from contextlib import nullcontext

            return nullcontext()
        return self.limiter.place("art", job_id=job_id)

    def _attempts(self) -> int:
        """How many attempts one logical call may make: at most two
        (``MAX_ART_ATTEMPTS``, never raised above the cap of the road)."""
        try:
            wanted = int(getattr(settings, "MAX_ART_ATTEMPTS", 2))
        except (TypeError, ValueError):
            wanted = 2
        return max(1, min(2, wanted))

    def __call__(
        self,
        *,
        trip: Any,
        operation: str,
        positive_prompt: str,
        width: int,
        height: int,
        seed: int | None = None,
        references: tuple[Image, ...] = (),
        job: Any = None,
    ) -> Artwork:
        """One logical call, in the order of the module docstring. ``trip``
        is the caller's scope: the picture is stored under its id, and the
        road keeps nothing else of it."""
        if operation not in OPERATIONS:
            raise config.ConfigError(f"the operation {operation!r} makes no image call")
        model, _capability, price = _configured(operation)
        if model not in (FLUX_AIR, QWEN_AIR):
            # No other AIR id is sent, whatever the configuration names; no
            # model is taken in another's place.
            raise _refuse(
                PRICE_MISSING,
                budget.CAUSES["model_not_listed"],
                details={"cause": "model_not_listed", "configured": True},
            )
        if model == QWEN_AIR and not getattr(settings, "RUNWARE_QWEN_ROUTE_CONFIRMED", False):
            # No automatic route and no fallback model: the refusal stands.
            raise _refuse(
                ROUTE_NOT_CONFIRMED, ROUTE_MESSAGE, details={"model": model, "provider": "runware"}
            )
        if price.per_image is None:
            # A model without a fixed price in the snapshot -- or without the
            # operator's ceiling for a compute-billed one -- is not made.
            raise _refuse(
                PRICE_MISSING,
                budget.CAUSES["price_missing"],
                details={"cause": "price_missing", "model": model},
            )
        estimate = price.per_image
        if not estimate.is_finite() or estimate <= 0:
            raise _refuse(PRICE_MISSING, budget.UNBOUNDED_MESSAGE, details={"cause": "unbounded"})

        # The UUID names this attempt at the provider from its first byte on.
        # It is made now, validated with the request, and written with the
        # row: one attempt, one task, one write.
        task_uuid = uuid4()
        draft = ImageRequest(
            model=model,
            task_uuid=task_uuid,
            positive_prompt=positive_prompt,
            width=width,
            height=height,
            number_results=1,
            reference_images=tuple(references),
            seed=seed,
            operation=operation,
        )
        problems = image_request_problems(draft)
        if problems:
            raise _refuse(INVALID_REQUEST, INVALID_REQUEST_MESSAGE, details={"problems": problems})

        version = hashlib.sha256(positive_prompt.encode("utf-8")).hexdigest()
        digest = fingerprint(
            operation,
            model,
            positive_prompt,
            "",
            tuple(references),
            extra={
                "width": width,
                "height": height,
                "seed": seed,
                "number_results": 1,
                "prompt_version": version,
            },
        )
        snapshots = price.snapshot(model)
        job_pk = None if job is None else job.id
        job_id = None if job_pk is None else str(job_pk)
        hashes = tuple(hashlib.sha256(image.data).hexdigest() for image in references)
        for attempt in range(1, self._attempts() + 1):
            with self._held(job_id):
                task_uuid = uuid4() if attempt > 1 else task_uuid
                call = ModelCall.objects.create(
                    job_id=job_pk,
                    operation=operation,
                    attempt=attempt,
                    model=model,
                    request_fingerprint=digest,
                    prompt_version=version,
                    config_version=price.version,
                    price_snapshot=snapshots,
                    estimated_cost_usd=estimate,
                    task_uuid=task_uuid,
                )
                if self.guard is not None:
                    try:
                        self.guard.reserve(call)
                    except ApiError:
                        # The guard refused: nothing was asked, nothing owed.
                        self._end(call, None, Status.FAILED, ErrorCategory.BUDGET, Decimal(0), "")
                        raise
                    except Exception as error:
                        self._end(call, None, Status.FAILED, ErrorCategory.INTERNAL, Decimal(0), "")
                        self._fault(call, error)
                        raise
                draft = draft if attempt == 1 else _redraft(draft, task_uuid)
                started = timezone.now()
                ModelCall.objects.filter(pk=call.pk).update(started_at=started)
                call.started_at = started
                try:
                    response = self.transport.infer_image(draft)
                except TransportError as error:
                    if error.category == "rate_limited" and attempt < self._attempts():
                        # Rejected before anything ran: one attempt is left,
                        # after the wait the provider named.
                        self._end(
                            call,
                            started,
                            Status.FAILED,
                            error.category,
                            Decimal(0),
                            error.provider_request_id,
                        )
                        _pause(_wait(error.retry_after))
                        continue
                    status, owed = _ended(error.category)
                    self._end(
                        call, started, status, error.category, owed, error.provider_request_id
                    )
                    raise completer.api_error(
                        error.category, call, retry_after=error.retry_after, job_id=job_id
                    ) from None
                except Exception as error:
                    # A fault while asking: whether the request left is not known.
                    self._fault(call, error)
                    self._end(call, started, Status.UNKNOWN, ErrorCategory.INTERNAL, None, "")
                    raise completer.api_error(ErrorCategory.INTERNAL, call, job_id=job_id) from None

                actual = (
                    None
                    if response.cost_usd is None
                    else response.cost_usd.quantize(CENTS, rounding=ROUND_CEILING)
                )
                try:
                    picture, facts = read_output(
                        response.content, width=draft.width, height=draft.height
                    )
                except _Refused as refused:
                    # The picture was made and billed; it is refused here and
                    # stored nowhere. The call stays what it was: succeeded,
                    # at the cost the provider reported.
                    self._end(
                        call,
                        started,
                        Status.SUCCEEDED,
                        "",
                        actual,
                        response.provider_request_id,
                        duration=response.duration_ms,
                    )
                    raise _refuse(
                        INVALID_OUTPUT,
                        OUTPUT_MESSAGE.format(what=refused),
                        details={
                            "model_call_id": str(call.id),
                            "task_uuid": str(call.task_uuid),
                        },
                    ) from None
                self._end(
                    call,
                    started,
                    Status.SUCCEEDED,
                    "",
                    actual,
                    response.provider_request_id,
                    duration=response.duration_ms,
                )
                key = LocalStorage(settings.MEDIA_ROOT_PRIVATE).save(trip.id, "art", picture, "png")
                used_seed = response.seed if response.seed is not None else seed
                provenance = {
                    "producer": "runware",
                    "model_call": str(call.id),
                    "input_hash": digest,
                    "prompt_version": version,
                    "model_id": model,
                    "attempt": str(attempt),
                }
                generator = {
                    "model_call": str(call.id),
                    "model_id": model,
                    "config_version": price.version,
                    "prompt_version": version,
                    "seed": used_seed,
                    "style_version": MADE_BY,
                }
                return Artwork(
                    model_call_id=call.id,
                    task_uuid=call.task_uuid,
                    model=model,
                    attempt=attempt,
                    mode=EDIT if references else TEXT_TO_IMAGE,
                    label=LABEL,
                    key=key,
                    content_hash=hashlib.sha256(picture).hexdigest(),
                    width=draft.width,
                    height=draft.height,
                    alpha_channel=facts["alpha_channel"],
                    transparent_pixels=facts["transparent_pixels"],
                    seed=used_seed,
                    cost_usd=actual,
                    input_hash=digest,
                    reference_hashes=hashes,
                    prompt_version=version,
                    config_version=price.version,
                    provenance=provenance,
                    generator=generator,
                )
        raise RuntimeError("the art road made no attempt")  # pragma: no cover

    def _end(
        self,
        call: ModelCall,
        started: Any,
        status: str,
        category: str,
        actual: Decimal | None,
        request_id: str,
        *,
        duration: int | None = None,
    ) -> None:
        """The settlement: the row is written field by field, then the guard
        is told. A succeeded attempt with no cost reported keeps its actual
        at None: the estimate stays held until a person ends the call."""
        finished = timezone.now()
        clocked = (
            None if started is None else max(0, int((finished - started).total_seconds() * 1000))
        )
        fields: dict[str, Any] = {
            "status": status,
            "error_category": category,
            "input_tokens": None,
            "output_tokens": None,
            "reasoning_tokens": None,
            "actual_cost_usd": actual,
            "duration_ms": duration if duration else clocked,
            "provider_request_id": (request_id or "")[:128],
            "finished_at": finished,
        }
        ModelCall.objects.filter(pk=call.pk).update(**fields)
        for name, value in fields.items():
            setattr(call, name, value)
        if status == Status.SUCCEEDED:
            logger.info(
                "gateway: %s attempt %d succeeded (model call %s, %s ms)",
                call.operation,
                call.attempt,
                call.id,
                fields["duration_ms"],
            )
        else:
            logger.warning(
                "gateway: %s attempt %d ended %s: %s (model call %s)",
                call.operation,
                call.attempt,
                status,
                category,
                call.id,
            )
        if self.guard is not None:
            self.guard.settle(call, completer.outcome_of(call))

    def _fault(self, call: ModelCall, error: BaseException) -> None:
        """A fault of the gateway, for the log: the type and the frames. Not
        the message: it may carry what was sent or received."""
        frames = "".join(traceback.format_tb(error.__traceback__))
        logger.error(
            "gateway: a fault while asking the provider (%s; model call %s):\n%s",
            type(error).__name__,
            call.id,
            frames,
        )


def _redraft(request: ImageRequest, task_uuid: UUID) -> ImageRequest:
    """The request of the second attempt: the same request under the task
    UUID that names this attempt. The first task was refused before it was
    queued, so a new task -- and no other -- is the same logical call."""
    return ImageRequest(
        model=request.model,
        task_uuid=task_uuid,
        positive_prompt=request.positive_prompt,
        width=request.width,
        height=request.height,
        number_results=request.number_results,
        reference_images=request.reference_images,
        seed=request.seed,
        operation=request.operation,
        fingerprint=request.fingerprint,
    )


def _ended(category: str) -> tuple[str, Decimal | None]:
    """``(status, actual cost)`` of an attempt that gave no picture, as the
    outcome table of ADR-0051 reads. Refused before it ran (a rate limit, a
    refusal of the credentials or of the request, no fixture): ``failed`` and
    nothing owed. Of unknown fate -- a task that was accepted and then
    failed, a deadline that passed, a connection or an answer that was lost,
    an answer in a form the API does not document: ``unknown``, and the
    reservation stays."""
    if category in UNKNOWN_FATE or category == PROTOCOL:
        return Status.UNKNOWN, None
    return Status.FAILED, Decimal(0) if category in NOT_RUN else None


def _wait(retry_after: float | None) -> float:
    """The seconds before the one attempt that is left: the wait the
    provider named, with a third of it for jitter, or the road's own short
    wait when it named none."""
    base = retry_after if retry_after is not None else 1.0
    return base + clock.uniform(0, base / 3)


def _pause(seconds: float) -> None:
    """The wait between the attempts of one logical call. A test replaces
    this; a worker waits the seconds."""
    time.sleep(seconds)


def make_art_caller(
    *,
    transport: Transport | None = None,
    guard: Guard | None = None,
    limiter_: Any = None,
) -> _ArtRoad:
    """The art road over ``transport``, with ``guard`` standing in front of
    every paid attempt and ``limiter_`` holding a place around it. Without a
    transport it is the live road: the disabled mode is refused here, before
    any transport object exists, and the live transport is made only with a
    key. A test passes the offline adapter and, if it wants one, a guard."""
    if transport is None:
        if disabled_reason() is not None:
            raise _refuse(ART_DISABLED, DISABLED_MESSAGE, details=disabled_reason())
        guard = budget.BudgetGuard() if guard is None else guard
        from travelbook.gateway.transport import RunwareTransport

        transport = RunwareTransport()
    if limiter_ is None:
        limiter_ = limiter.default()
    return _ArtRoad(transport=transport, guard=guard, limiter=limiter_)


__all__ = [
    "ART_DISABLED",
    "EDIT",
    "INVALID_OUTPUT",
    "INVALID_REQUEST",
    "LABEL",
    "MADE_BY",
    "OPERATIONS",
    "PRICE_MISSING",
    "ROUTE_NOT_CONFIRMED",
    "TEXT_TO_IMAGE",
    "Artwork",
    "make_art_caller",
    "read_output",
]
