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
2. The rows of the logical call (the job, the operation and the fingerprint)
   are read, the way the gateway core reads them: a prepared attempt that
   may still answer blocks with a retryable ``attempt_underway``; one past
   its time is of unknown fate and refuses ``outcome_unknown``; two started
   attempts are the cap and refuse ``attempts_exhausted``.
3. A ``ModelCall`` row is written with the task UUID that names this attempt
   at the provider from its first byte on; the UUID is written once, and a
   recovery polls it instead of ever submitting another.
4. The guard reserves the budget under the stage of the block
   (``budget.stage``), as for text.
5. A place among the calls in flight (the limiter, kind ``art``), and then
   ONE attempt of the transport: the submit and its polls are one attempt;
   polls are not attempts. A rate limit or an overload before the queue ends
   the delivery as a retryable refusal with the wait the provider named:
   asking again is the runner's decision, as a new delivery -- never a
   second task inside this one.
6. The row is settled with what the provider reported, then the guard is
   told; the outcome table is in ADR-0051. What was made is decoded and
   validated before it leaves, as metadata-free PNG bytes -- the gateway
   stores nothing (ruling 5 of the review): the caller stores the bytes
   under the trip's prefix of the private store, as PR-20's producer does.
   No component row is written here: a component needs a request of the
   planner (a later PR), so the road returns the picture's record -- the
   bytes, the provenance a component will carry -- to its caller.

One attempt per delivery; the cap of paid attempts of one logical call is
the core's own two, counted from the rows. Everything else -- a task that
was accepted and then failed, a deadline that passed, a connection that was
lost -- leaves the reservation standing and is ended by a person, never by a
second task.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import logging
import re
import traceback
import warnings
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from django.conf import settings
from django.db import IntegrityError
from django.utils import timezone
from PIL import Image as PillowImage

from travelbook.core.errors import UNPROCESSABLE, ApiError
from travelbook.gateway import budget, completer, config, limiter, runtime
from travelbook.gateway.interface import Guard, Image
from travelbook.gateway.models import UNKNOWN_FATE, ErrorCategory, ModelCall, Status
from travelbook.gateway.transport import (
    FLUX_AIR,
    IMAGE_POLL_DEADLINE_SECONDS,
    IMAGE_SUBMIT_TIMEOUT_SECONDS,
    NOT_RUN,
    PROTOCOL,
    QWEN_AIR,
    TIMEOUT,
    ImageRequest,
    Transport,
    TransportError,
    fingerprint,
    image_request_problems,
)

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


# What the caller reads for a category of the transport: the core's table
# (``gateway.completer.SEEING``) with the two categories an image road can
# never call "ran nothing and owes nothing" named as what they are. A 5xx or
# an answer in a form the API does not document may name a task that was
# accepted and is running or has run: its fate is unknown, and nothing is
# resubmitted on its own (ruling 2).
SEEING = {
    **completer.SEEING,
    completer.SERVER_ERROR: (
        "outcome_unknown",
        completer.UNKNOWN_MESSAGE,
        completer.GATEWAY_TIMEOUT,
        False,
    ),
    completer.PROTOCOL: (
        "outcome_unknown",
        completer.NOT_UNDERSTOOD_MESSAGE,
        completer.GATEWAY_TIMEOUT,
        False,
    ),
}


def api_error(
    category: str, call: ModelCall, *, retry_after: float | None = None, job_id: str | None = None
) -> ApiError:
    """The ``ApiError`` the art road's caller reads for a category of an
    attempt that gave no picture: the core's construction, over the road's
    own table. ``retry_after_seconds`` is kept for the two categories the
    runner may ask again after."""
    error = completer.api_error(category, call, retry_after=retry_after, job_id=job_id)
    if SEEING[category] == completer.SEEING[category]:
        return error
    code, message, status, retryable = SEEING[category]
    return ApiError(code, message, status, error.details, retryable=retryable, job_id=job_id)


# --- What the caller reads -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Artwork:
    """What one accepted art call made: the picture's bytes -- validated,
    metadata-free PNG -- and everything a component of it will name. The
    gateway stores nothing (ruling 5 of the review): the caller stores the
    bytes under the trip's prefix of the private store, as PR-20's producer
    does, and ``content_hash`` is what it checks them against. ``mode`` is
    ``text_to_image`` or ``edit``; ``label`` is ``interpretive`` -- the
    picture is generated, and is never shown as a photograph of the trip.
    ``cost_usd`` is what the provider reported, or None while it has not:
    the reservation then stays held until a person ends the call."""

    model_call_id: UUID
    task_uuid: UUID
    model: str
    attempt: int
    mode: str
    label: str
    png: bytes
    content_hash: str
    width: int
    height: int
    alpha_channel: bool
    transparent_pixels: bool
    seed: int | None
    cost_usd: Decimal | None
    cost_source: str
    input_hash: str
    reference_hashes: tuple[str, ...]
    prompt_version: str
    config_version: str
    provenance: dict
    generator: dict
    origin: str = "generated"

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
            "content_hash": self.content_hash,
            "width": self.width,
            "height": self.height,
            "alpha_channel": self.alpha_channel,
            "transparent_pixels": self.transparent_pixels,
            "seed": self.seed,
            "cost_usd": None if self.cost_usd is None else budget.text(self.cost_usd),
            "cost_source": self.cost_source,
            "input_hash": self.input_hash,
            "reference_hashes": list(self.reference_hashes),
            "provenance": dict(self.provenance),
            "generator": dict(self.generator),
            "origin": self.origin,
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

    # Every mode becomes one the rebuild can carry the colours of, as
    # ``artwork/images.py::_plain`` does: a palette PNG keeps the colours its
    # palette names -- the indices alone are not the picture (M3).
    if "A" in picture.getbands() or "transparency" in picture.info:
        # (L4) A colour key is transparency too: the tRNS of an L or an RGB
        # picture names the pixels that show through, and the key is kept as
        # the alpha it names -- never dropped as if there were none.
        picture = picture.convert("RGBA")
    elif picture.mode not in ("RGB", "L"):
        if picture.mode.startswith("I;16"):
            # Sixteen bits hold too much for a shade: the high byte is it.
            picture = picture.convert("I").point(lambda value: value * (1 / 256)).convert("L")
        elif picture.mode in ("1", "I", "F"):
            picture = picture.convert("L")
        else:
            picture = picture.convert("RGB")
    alpha_channel = "A" in picture.getbands()
    transparent = False
    if alpha_channel:
        lowest, _highest = picture.getchannel("A").getextrema()
        transparent = lowest < 255
    # What is handed back is rebuilt from the pixels: nothing the provider
    # put around them -- a comment, a profile, text chunks -- is kept.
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
        """The place of the ``art`` kind, held for the time one attempt may
        take: the hold is given back at it even when the worker died."""
        if self.limiter is None:
            from contextlib import nullcontext

            return nullcontext()
        return self.limiter.place("art", seconds=self._attempt_timeout(), job_id=job_id)

    def _attempt_timeout(self) -> float:
        """How long one attempt may take: the transport's own submit and
        poll budget when it names both, else the documented bound of the
        image road. It is what a limiter place is held for and what the wait
        of ``attempt_underway`` counts from."""
        submit = getattr(self.transport, "submit_timeout", None)
        deadline = getattr(self.transport, "poll_deadline", None)
        if (
            isinstance(submit, int | float)
            and not isinstance(submit, bool)
            and isinstance(deadline, int | float)
            and not isinstance(deadline, bool)
            and submit > 0
            and deadline > 0
        ):
            return float(submit) + float(deadline)
        return IMAGE_SUBMIT_TIMEOUT_SECONDS + IMAGE_POLL_DEADLINE_SECONDS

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
        still_held: Any = None,
    ) -> Artwork:
        """One logical call, in the order of the module docstring. ``trip``
        is the caller's scope: its id is what the caller stores the picture
        under, and the road keeps nothing else of it. One call makes ONE
        attempt of the transport; asking again is the runner's decision, as
        a new delivery. ``still_held`` is the caller's own check before that
        attempt (L7, as the completer takes one): a job that is no longer
        held, or of a revision no longer in force, pays nothing -- the fault
        it raises is the caller's own and it propagates."""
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

        # (L3) The address the transport will read is proved before the row:
        # a configuration that cannot serve the call is refused here, with
        # its name -- and no row is written, nothing reserved, no attempt of
        # unknown fate. A transport that reads no address (the offline
        # adapter, a script) names no check.
        check = getattr(self.transport, "check", None)
        if check is not None:
            check()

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
        config_version = config.version()
        job_pk = None if job is None else job.id
        job_id = None if job_pk is None else str(job_pk)
        if job is not None and trip is not None and job.trip_id != trip.pk:
            # (L7, as the completer refuses) A row leaves with its job, and a
            # job with its trip: a job of another trip is a mistake of the
            # caller, refused before any row is written and before anything
            # is asked.
            raise ValueError(
                "the job belongs to another trip than the one given: nothing is written "
                "and no call is made"
            )
        hashes = tuple(hashlib.sha256(image.data).hexdigest() for image in references)
        with self._held(job_id):
            if still_held is not None:
                # (L7) The caller's check before the one paid attempt, with
                # a job or without one (L3, as the completer runs it): a job
                # that is no longer held, or of a revision no longer in
                # force, pays nothing more. The fault is the caller's own
                # (the runner's conflict), and it propagates: nothing was
                # written for this attempt yet.
                still_held(job)
            recovered, attempt = self._previous(
                operation,
                digest,
                job,
                job_id,
                width=width,
                height=height,
                references=tuple(references),
            )
            if recovered is not None:
                return recovered
            try:
                call = ModelCall.objects.create(
                    job_id=job_pk,
                    operation=operation,
                    attempt=attempt,
                    model=model,
                    request_fingerprint=digest,
                    prompt_version=version,
                    # The configuration a row was estimated under is the digest of
                    # the snapshot file (ruling H), as the completer writes it;
                    # the dated label the snapshot gives itself is kept inside the
                    # price snapshot.
                    config_version=config.version(),
                    price_snapshot=snapshots,
                    estimated_cost_usd=estimate,
                    task_uuid=task_uuid,
                )
            except IntegrityError:
                # (L2) The partial unique index of the prepared rows refused
                # the write: a prepared row of the key appeared since the
                # read -- another worker's attempt, as the completer reads
                # its own. Nothing was written by this delivery and nothing
                # was asked; what the caller reads is the retryable wait.
                raise ApiError(
                    completer.ATTEMPT_UNDERWAY,
                    completer.ATTEMPT_UNDERWAY_MESSAGE,
                    completer.THROTTLED,
                    {"attempt": attempt, "retry_after_seconds": self._attempt_timeout()},
                    retryable=True,
                    job_id=job_id,
                ) from None
            if self.guard is not None:
                try:
                    self.guard.reserve(call)
                except ApiError:
                    # The guard refused: nothing was asked, nothing owed, and
                    # nothing was reserved -- the guard is told nothing of
                    # this end (L1, as the completer does with tell=False).
                    self._end(
                        call,
                        None,
                        Status.FAILED,
                        ErrorCategory.BUDGET,
                        Decimal(0),
                        "",
                        tell=False,
                        source="",
                    )
                    raise
                except Exception as error:
                    self._end(
                        call,
                        None,
                        Status.FAILED,
                        ErrorCategory.INTERNAL,
                        Decimal(0),
                        "",
                        tell=False,
                        source="",
                    )
                    self._fault(call, error)
                    raise
            try:
                # (L2) The write that starts the attempt holds to the row it
                # saw, as the completer starts: a row that was settled
                # meanwhile -- a concurrent pass, a person -- is no longer
                # ours to ask, and no request is sent.
                started = timezone.now()
                begun = ModelCall.objects.filter(pk=call.pk, status=Status.PREPARED).update(
                    started_at=started
                )
                if not begun:
                    raise RuntimeError("the model call was settled before the attempt began")
                call.started_at = started
                response = self.transport.infer_image(draft)
            except TransportError as error:
                # One attempt per delivery: whatever the transport said, the
                # row is settled and the verdict is raised. A rate limit or
                # an overload before the queue is a retryable refusal with
                # the wait the provider named; everything of unknown fate is
                # never retried on its own.
                status, owed = _ended(error.category)
                self._end(
                    call,
                    started,
                    status,
                    error.category,
                    owed,
                    error.provider_request_id,
                    # The zero of an attempt that never ran is structural: no
                    # reported figure stands behind it (F7, as the completer).
                    source="" if owed is not None else "unknown",
                )
                raise api_error(
                    error.category, call, retry_after=error.retry_after, job_id=job_id
                ) from None
            except BaseException as error:
                # A fault while starting or asking, of any kind: whether the
                # request left is not known (L2, as the completer settles).
                self._fault(call, error)
                self._end(call, started, Status.UNKNOWN, ErrorCategory.INTERNAL, None, "")
                raise api_error(ErrorCategory.INTERNAL, call, job_id=job_id) from error

            try:
                # The figures are read inside the guarded block: a fault here
                # is a fault of the attempt, settled like one (F5, as the
                # completer settles its own answers).
                stated = (
                    None
                    if response.cost_usd is None
                    else completer._figure(response.cost_usd, "cost the provider returned")
                )
                # (L2) A reported cost of zero is no known cost until the
                # snapshot has seen the model live, as the text road keeps one
                # (``completer.reported``): the zero stands beside an actual
                # that stays unknown, and the estimate stays held.
                actual = (
                    stated if stated is not None and (stated > 0 or price.verified_live) else None
                )
                try:
                    picture, facts = read_output(
                        response.content, width=draft.width, height=draft.height
                    )
                except _Refused as refused:
                    # The picture was made and billed; it is refused here, stored
                    # nowhere, and it is never the standing result of the call
                    # (ruling 6): failed, of an output this build cannot accept,
                    # at the cost the provider reported -- or, when the provider
                    # named none, of no known cost, its estimate held.
                    self._end(
                        call,
                        started,
                        Status.FAILED,
                        ErrorCategory.INVALID_OUTPUT,
                        actual,
                        response.provider_request_id,
                        duration=response.duration_ms,
                        provider=stated,
                        source="provider" if actual is not None else "unknown",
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
                    provider=stated,
                    source="provider" if actual is not None else "unknown",
                )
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
                    "config_version": config_version,
                    "prompt_version": version,
                    "style_version": MADE_BY,
                }
                if used_seed is not None:
                    generator["seed"] = used_seed
                return Artwork(
                    model_call_id=call.id,
                    task_uuid=call.task_uuid,
                    model=model,
                    attempt=attempt,
                    mode=EDIT if references else TEXT_TO_IMAGE,
                    label=LABEL,
                    png=picture,
                    content_hash=hashlib.sha256(picture).hexdigest(),
                    width=draft.width,
                    height=draft.height,
                    alpha_channel=facts["alpha_channel"],
                    transparent_pixels=facts["transparent_pixels"],
                    seed=used_seed,
                    cost_usd=actual,
                    cost_source="provider" if actual is not None else "unknown",
                    input_hash=digest,
                    reference_hashes=hashes,
                    prompt_version=version,
                    config_version=config_version,
                    provenance=provenance,
                    generator=generator,
                )
            except ApiError:
                raise  # settled where it was raised
            except BaseException as error:
                # (F5) A fault between the transport's answer and the
                # settlement, of any kind -- a figure no column of the
                # gateway keeps among them: the row is ended where the fault
                # left it prepared -- unknown: what the attempt did is not
                # known -- and the guard is told once. Nothing of it is
                # guessed at the row.
                if ModelCall.objects.filter(pk=call.pk, status=Status.PREPARED).exists():
                    self._end(call, started, Status.UNKNOWN, ErrorCategory.INTERNAL, None, "")
                self._fault(call, error)
                raise api_error(ErrorCategory.INTERNAL, call, job_id=job_id) from error

    def _previous(
        self,
        operation: str,
        digest: str,
        job: Any,
        job_id: str | None,
        *,
        width: int,
        height: int,
        references: tuple[Image, ...],
    ) -> tuple[Artwork | None, int]:
        """What the rows of the logical call decide for this delivery (ruling
        1: the cap of paid attempts is counted from the rows, the way the
        gateway core counts them). Answers ``(an artwork recovered from an
        earlier attempt, the number of a new row)`` and raises what stands in
        the way: ``attempt_underway`` while a prepared attempt may still
        answer, ``outcome_unknown`` past its time, ``attempts_exhausted`` at
        the cap -- always before anything is written or asked. A row is an
        attempt when it was started and it is not a refusal before the
        request ran; a call of no job has no history to count."""
        if job is None:
            return None, 1
        # (F4) A logical call whose earlier attempt was accepted already is
        # not paid again: the refusal the completer raises, before anything
        # is written or asked -- the standing answer is what the job keeps,
        # and a person frees the key (budget_accept).
        accepted_call = budget.accepted(operation, digest, job_id=job_id)
        if accepted_call is not None:
            raise ApiError(
                completer.RESULT_ACCEPTED,
                completer.RESULT_ACCEPTED_MESSAGE,
                completer.THROTTLED,
                {"model_call_id": str(accepted_call.id)},
                retryable=False,
                job_id=job_id,
            )
        previous = list(
            ModelCall.objects.filter(
                job_id=job.id, operation=operation, request_fingerprint=digest
            ).order_by("created_at", "attempt")
        )
        now = timezone.now()
        timeout = timedelta(seconds=self._attempt_timeout())
        blocking = [row for row in previous if row.status == Status.PREPARED]
        if blocking:
            expired = [
                row for row in blocking if (row.started_at or row.created_at) + timeout < now
            ]
            underway: ModelCall | None = None
            for row in expired:
                if row.started_at is None:
                    # Never started: nothing was sent, nothing can be billed.
                    # Settled failed at the known cost of 0, the guard told
                    # as for any end -- and not an attempt. The settlement
                    # holds to ``started_at IS NULL``: a row that started
                    # between this read and the statement is not ours to end.
                    if not self._end(
                        row,
                        None,
                        Status.FAILED,
                        ErrorCategory.INTERNAL,
                        Decimal(0),
                        "",
                        never_started=True,
                        source="",
                    ):
                        underway = row
                else:
                    # Sent, never answered, past its time: the worker died
                    # between the start and the settle. The task it named is
                    # answered by polling the UUID its row keeps -- never a
                    # second submit (ruling 4). The artwork of the recovered
                    # attempt is what this delivery returns.
                    return (
                        self._recover(
                            row,
                            job_id,
                            width=width,
                            height=height,
                            references=references,
                        ),
                        0,
                    )
            if underway is not None:
                fresh = ModelCall.objects.filter(pk=underway.pk).first()
                moment = (fresh.started_at or fresh.created_at) if fresh else now
                remaining = (moment + timeout - now).total_seconds()
                raise ApiError(
                    completer.ATTEMPT_UNDERWAY,
                    completer.ATTEMPT_UNDERWAY_MESSAGE,
                    completer.THROTTLED,
                    {
                        "attempt": underway.attempt,
                        "model_call_id": str(underway.id),
                        "retry_after_seconds": max(remaining, 0.0),
                    },
                    retryable=True,
                    job_id=job_id,
                )
            standing = [row for row in blocking if row not in expired]
            if standing:
                # Inside the time: the worker may still answer the row.
                latest = max((row.started_at or row.created_at) for row in standing)
                remaining = (latest + timeout - now).total_seconds()
                holder = max(standing, key=lambda row: row.started_at or row.created_at)
                raise ApiError(
                    completer.ATTEMPT_UNDERWAY,
                    completer.ATTEMPT_UNDERWAY_MESSAGE,
                    completer.THROTTLED,
                    {
                        "attempt": holder.attempt,
                        "model_call_id": str(holder.id),
                        "retry_after_seconds": max(remaining, 0.0),
                    },
                    retryable=True,
                    job_id=job_id,
                )
        sent = [
            row
            for row in previous
            if row.started_at is not None
            and not (row.status == Status.FAILED and row.error_category in NOT_RUN)
        ]
        if len(sent) >= completer.PAID_ATTEMPTS:
            # The cap of paid attempts of this logical call is used up: the
            # road refuses the call itself, so a job fails once and is never
            # asked again on its own.
            raise ApiError(
                completer.ATTEMPTS_EXHAUSTED,
                completer.ATTEMPTS_EXHAUSTED_MESSAGE,
                completer.UNPROCESSABLE,
                {"attempt": len(sent), "model_call_id": str(sent[-1].id)},
                retryable=False,
                job_id=job_id,
            )
        return None, len(sent) + 1

    def _recover(
        self,
        row: ModelCall,
        job_id: str | None,
        *,
        width: int,
        height: int,
        references: tuple[Image, ...],
    ) -> Artwork:
        """The attempt whose worker died between the start and the settle is
        answered by polling the UUID its row keeps -- ``getResponse`` only,
        never a second submit (ruling 4). The row settles once, at the
        reservation its own worker made; no new row is written and nothing
        new is reserved. A poll that cannot settle the task within its
        deadline leaves the attempt unknown and the call is refused
        ``outcome_unknown``; a transport that cannot poll at all is read the
        same way."""
        poll = getattr(self.transport, "poll_image", None)
        started = row.started_at
        if poll is None:
            self._end(row, started, Status.UNKNOWN, ErrorCategory.TIMEOUT, None, "")
            raise api_error("timeout", row, job_id=job_id) from None
        try:
            response = poll(row.task_uuid)
        except TransportError as error:
            if error.category in NOT_RUN:
                # (F1) The task was accepted once -- the worker submitted it
                # and died. A poll that fails as a request -- a rate limit, a
                # refusal of the credentials or of the request -- says
                # nothing of the task's fate: unknown, the estimate held, as
                # ``infer_image`` reads its own polls. Settling failed at
                # zero would free money the provider may bill, and the
                # retryable refusal would have the runner ask for a second
                # task.
                error = TransportError(TIMEOUT, provider_request_id=error.provider_request_id)
            status, owed = _ended(error.category)
            self._end(
                row,
                started,
                status,
                error.category,
                owed,
                error.provider_request_id,
                source="" if owed is not None else "unknown",
            )
            raise api_error(error.category, row, job_id=job_id) from None
        except Exception as error:
            self._fault(row, error)
            self._end(row, started, Status.UNKNOWN, ErrorCategory.INTERNAL, None, "")
            raise api_error(ErrorCategory.INTERNAL, row, job_id=job_id) from None
        try:
            # The figures are read inside the guarded block, as in __call__
            # (F5): the recovery settles like any attempt, never hung.
            stated = (
                None
                if response.cost_usd is None
                else completer._figure(response.cost_usd, "cost the provider returned")
            )
            # (L2) As in ``__call__``: a reported cost of zero is no known
            # cost until the snapshot the row was reserved under has seen the
            # model live; the estimate stays held beside the provider's zero.
            verified = row.price_snapshot.get("verified_live", False)
            actual = stated if stated is not None and (stated > 0 or verified) else None
            try:
                picture, facts = read_output(response.content, width=width, height=height)
            except _Refused as refused:
                # The picture was made and billed; it is refused here, stored
                # nowhere, and it is never the standing result of the call
                # (ruling 6): failed, of an output this build cannot accept, at
                # the cost the provider reported -- or, when the provider named
                # none, of no known cost, its estimate held.
                self._end(
                    row,
                    started,
                    Status.FAILED,
                    ErrorCategory.INVALID_OUTPUT,
                    actual,
                    response.provider_request_id,
                    duration=response.duration_ms,
                    provider=stated,
                    source="provider" if actual is not None else "unknown",
                )
                raise _refuse(
                    INVALID_OUTPUT,
                    OUTPUT_MESSAGE.format(what=refused),
                    details={"model_call_id": str(row.id), "task_uuid": str(row.task_uuid)},
                ) from None
            self._end(
                row,
                started,
                Status.SUCCEEDED,
                "",
                actual,
                response.provider_request_id,
                duration=response.duration_ms,
                provider=stated,
                source="provider" if actual is not None else "unknown",
            )
            used_seed = response.seed
            provenance = {
                "producer": "runware",
                "model_call": str(row.id),
                "input_hash": row.request_fingerprint,
                "prompt_version": row.prompt_version,
                "model_id": row.model,
                "attempt": str(row.attempt),
            }
            generator = {
                "model_call": str(row.id),
                "model_id": row.model,
                "config_version": row.config_version,
                "prompt_version": row.prompt_version,
                "style_version": MADE_BY,
            }
            if used_seed is not None:
                generator["seed"] = used_seed
            return Artwork(
                model_call_id=row.id,
                task_uuid=row.task_uuid,
                model=row.model,
                attempt=row.attempt,
                mode=EDIT if references else TEXT_TO_IMAGE,
                label=LABEL,
                png=picture,
                content_hash=hashlib.sha256(picture).hexdigest(),
                width=width,
                height=height,
                alpha_channel=facts["alpha_channel"],
                transparent_pixels=facts["transparent_pixels"],
                seed=used_seed,
                cost_usd=actual,
                cost_source="provider" if actual is not None else "unknown",
                input_hash=row.request_fingerprint,
                reference_hashes=tuple(
                    hashlib.sha256(image.data).hexdigest() for image in references
                ),
                prompt_version=row.prompt_version,
                config_version=row.config_version,
                provenance=provenance,
                generator=generator,
            )
        except ApiError:
            raise  # settled where it was raised
        except BaseException as error:
            # (F5) A fault between the poll's answer and the settlement, of
            # any kind: the row is ended where the fault left it prepared --
            # unknown -- and the guard is told once.
            if ModelCall.objects.filter(pk=row.pk, status=Status.PREPARED).exists():
                self._end(row, started, Status.UNKNOWN, ErrorCategory.INTERNAL, None, "")
            self._fault(row, error)
            raise api_error(ErrorCategory.INTERNAL, row, job_id=job_id) from error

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
        tell: bool = True,
        never_started: bool = False,
        provider: Decimal | None = None,
        source: str = "unknown",
    ) -> bool:
        """The settlement: one statement, then the guard -- written once.
        The statement holds to the row it saw (``status=prepared``, and with
        ``never_started`` also ``started_at IS NULL``), so of two ends of one
        row only the first writes anything and only it tells the guard: money
        moves once per attempt. It answers whether this end was the one that
        wrote. A succeeded attempt with no cost reported keeps its actual at
        None: the estimate stays held until a person ends the call.
        ``provider`` is the cost the provider itself returned, kept beside
        ``actual``; ``source`` is where ``actual`` comes from -- empty for
        the structural zero of an attempt that never ran, else ``provider``
        (the picture's own cost, the only figure an image attempt can name)
        or ``unknown`` (F7, as the completer's rows are written)."""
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
            "provider_cost_usd": provider,
            "cost_source": source,
            "duration_ms": duration if duration else clocked,
            "provider_request_id": (request_id or "")[:128],
            "finished_at": finished,
        }
        holds = {"status": Status.PREPARED}
        if never_started:
            holds["started_at__isnull"] = True
        settled = ModelCall.objects.filter(pk=call.pk, **holds).update(**fields)
        if not settled and not ModelCall.objects.filter(pk=call.pk).exists():
            if getattr(call, "reserved_at", None) is None:
                logger.warning(
                    "gateway: %s attempt %d has no row and held nothing; the second end "
                    "wrote nothing",
                    call.operation,
                    call.attempt,
                )
                return False
            # The row is gone -- its trip was deleted while the attempt ran.
            # The fields stand on the instance, where the guard reads them.
            logger.warning(
                "gateway: %s attempt %d has no row any more (its trip was deleted); "
                "the guard settles what it held",
                call.operation,
                call.attempt,
            )
        elif not settled:
            logger.warning(
                "gateway: %s attempt %d was settled already; the second end wrote nothing",
                call.operation,
                call.attempt,
            )
            return False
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
        if tell and self.guard is not None:
            try:
                self.guard.settle(call, completer.outcome_of(call))
            except BaseException as error:
                # The guard is told once; its own bookkeeping is not the
                # attempt's. The settlement above stands.
                self._fault(call, error)
        return True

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
    key, under the budget guard of the process. A test passes the offline
    adapter and, if it wants one, a guard.

    A transport that can pay is never wrapped without a guard (ruling D, as
    ``make_completer`` refuses it): the guard is the one place that can
    refuse before anything is asked, so the wrapping itself is refused --
    ``ConfigError``, before any call is made."""
    if transport is None:
        if disabled_reason() is not None:
            raise _refuse(ART_DISABLED, DISABLED_MESSAGE, details=disabled_reason())
        guard = budget.BudgetGuard() if guard is None else guard
        from travelbook.gateway.transport import RunwareTransport

        transport = RunwareTransport()
    if guard is None and getattr(transport, "PAID", False):
        raise config.ConfigError(
            "a transport that can pay is not wrapped without a budget guard "
            "(gateway.interface.Guard): no picture can be asked for"
        )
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
