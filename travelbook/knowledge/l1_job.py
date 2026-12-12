"""The jobs of L1: one photo each, and the barrier that counts them.

A layer never enqueues, claims or retries (``jobs.interface``): the runner
does. ``make_handler`` is what the runner registers for the job that analyses
one photo. It reads the trip, the revision and the photo of a job, asks the
model through the completer it was given -- ``gateway.complete`` in
production, a stand-in in a test -- and commits the answer through
``knowledge.analysis`` with the revision in force. ``make_barrier_handler`` is
what it registers for the barrier: every active photo analysed, or the job
refuses and says which are not.

Nothing here imports a service of the runner, or Celery: enqueueing, leases,
pauses and retries stay the runner's, and so does what a failure means for a
job -- the handler reads the runner's set of the codes it pauses on, to keep
no failure of a photo for them; what the layer keeps is the reason, per
photo, for the person to see.
The gateway is asked through the ``Completer`` a handler is handed
(``gateway.interface``, types only). ``register``, called at the
application's start, makes the two handlers and registers them: offline it
builds the completer of the mode there; live it hands one resolved at the
first job.
"""

from __future__ import annotations

import contextlib
import io
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any
from uuid import UUID

from django.conf import settings
from django.db import connection
from PIL import Image as PillowImage

from travelbook.contracts.checks import local_ids
from travelbook.contracts.parsing import NotAnObject
from travelbook.contracts.problems import Problem, Problems
from travelbook.core import errors
from travelbook.core.errors import ApiError
from travelbook.core.refs import LocalIds, Ref, valid_id
from travelbook.core.storage import InvalidKey, content_type, key_belongs_to, parse_key
from travelbook.gateway import runtime
from travelbook.gateway.interface import (
    Answer,
    Completer,
    Image,
    Prompt,
    Validator,
    response_format,
)
from travelbook.jobs import registry
from travelbook.jobs import services as jobs_services
from travelbook.jobs.interface import Handler, Job
from travelbook.jobs.runner import PAUSE_CODES, WAIT_CODES
from travelbook.knowledge import analysis, l1, services
from travelbook.trips import services as trips

if TYPE_CHECKING:
    from travelbook.trips.models import Trip

# The operations as the runner knows them: "L1 per asset" and "barrier L1".
OPERATION = "l1"
BARRIER_OPERATION = "l1_barrier"
# Where the payload of a job names its photo: ``{"asset_ref": "asset:<id>"}``.
ASSET_KEY = "asset_ref"
# Where the answer the model gave is kept with the job (``jobs.services.
# checkpoint``) until the handler commits it: the key under ``job.result``.
ANSWER_KEY = "l1_answer"

IMAGE_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})
# How many problems of a refused output a kept failure names.
MAX_KEPT_PROBLEMS = 20

# The output format the logical call of L1 is asked in (the live probe of
# 2026-12-09, ruling L1): without it the provider answers inside a Markdown
# fence, which the parser refuses -- paid attempts spent for nothing. Framed
# through the gateway's own context, it reaches every attempt of the call,
# the repair included, and it is part of what the logical call is: it feeds
# the fingerprint. The parser stays strict; the format only makes the model
# answer bare JSON.
JSON_OUTPUT = {"type": "json_object"}


# --- What the gateway is given ----------------------------------------------


def make_validator(trip, revision: int, asset_ref: str) -> Validator:
    """The service validators of L1 for one photo.

    First the rules that need the output alone. Then, for a request that
    passes them, every check the services make when they store it -- read-only,
    with the local IDs of the response standing for the records they will
    become. The IDs are declared as the writer declares them: an observation
    or an object before the requests that cite it, and each request after its
    own check -- so that a request naming a later one is refused here, at the
    path and code the write would refuse it with. A repair gets the chance to
    fix what would have been refused only after the call was paid for.
    """

    def validate(response: Mapping[str, Any]) -> list[Problem]:
        problems = Problems()
        problems.extend(l1.output_problems(response, asset_ref=asset_ref))
        if problems or not isinstance(response, dict):
            return problems.items
        local = LocalIds()
        for found in local_ids(response):
            if found.kind != "request":
                local.declare(found.kind, found.token, Ref(found.kind, found.token))
        for index, item in enumerate(response["requests"]):
            problems.extend(
                services.request_problems(
                    trip,
                    revision,
                    item,
                    producer=analysis.PRODUCER,
                    local=local,
                    path=f"$.requests[{index}]",
                )
            )
            if isinstance(item, dict) and valid_id(item.get("local_id")):
                local.declare("request", item["local_id"], Ref("request", item["local_id"]))
        return problems.items

    return validate


# --- The photo as the model gets it -----------------------------------------


def proxy_image(trip, asset) -> Image:
    """The proxy of a photo, read from the private storage by its key: the
    re-encoded, oriented working copy without metadata. Never an original,
    never an address, and never a file of another trip. Its media type is the
    one of its key."""
    key = analysis.field(asset, "proxy_key")
    if not key_belongs_to(key, trip.id):
        raise InvalidKey("the proxy of a photo is stored under its own trip")
    media_type = content_type(parse_key(key)[3])
    if media_type not in IMAGE_TYPES:
        raise ValueError("the proxy of a photo is a JPEG, a PNG or a WebP")
    with analysis.private_storage().open(key) as handle:
        data = handle.read()
    if len(data) > settings.MAX_IMAGE_BYTES:
        raise ValueError("the proxy of a photo is larger than an image may be")
    return Image(data=data, media_type=media_type)


def dimensions(image: Image) -> tuple[int, int]:
    """The width and height of the picture that is sent, in pixels: the
    oriented proxy as it is, read from the header of the file -- the picture
    is not decoded here. A proxy stored on its side (an orientation of 5-8)
    is named turned, as the model is shown it. The assets service keeps the
    size of the photo the proxy was shrunk from; the context names the
    picture the model is shown."""
    with PillowImage.open(io.BytesIO(image.data)) as opened:
        width, height = opened.size
        orientation = opened.getexif().get(0x0112, 1)
    if orientation in (5, 6, 7, 8):
        width, height = height, width
    if not (isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0):
        raise ValueError("the proxy of a photo has no size a picture can be asked in")
    return width, height


# --- Why an attempt failed ---------------------------------------------------


def _kept(item: object) -> dict[str, str] | None:
    """A problem as it was reported: where, a code, a message."""
    if isinstance(item, dict) and all(
        isinstance(item.get(name), str) for name in ("path", "code", "message")
    ):
        return {name: item[name] for name in ("path", "code", "message")}
    return None


def failure_of(error: BaseException) -> dict[str, Any]:
    """Why an attempt failed, in a shape that is safe to show: a stable code, a
    sentence, and the problems of a refused output. Never the text of an
    unexpected error: it may hold a path, an address or a key -- only the name
    of its class, for whoever looks after the deployment."""
    problems: list[dict[str, str]] = []
    if isinstance(error, ApiError):
        code, message = error.code, error.message
        listed = (error.details or {}).get("problems")
        if isinstance(listed, list):
            problems = [found for item in listed if (found := _kept(item)) is not None]
    elif isinstance(error, NotAnObject):
        code, message = "invalid_output", "The output is not one JSON object."
        problems = [problem.as_json() for problem in error.problems]
    elif isinstance(error, OSError):
        code, message = "unreadable", "The photo could not be read for the analysis."
    else:
        code, message = "internal_error", "The analysis could not be completed."
    failure: dict[str, Any] = {
        "code": code,
        "message": message,
        "problems": problems[:MAX_KEPT_PROBLEMS],
    }
    if not isinstance(error, ApiError | NotAnObject):
        failure["exception"] = type(error).__name__
    return failure


def _keep_failure(
    trip, asset, versions: l1.Versions, error: BaseException, *, input_hash, expected_revision
) -> None:
    """Keep why an attempt failed, for the photo and under the versions.

    A conflict is not a failure of the analysis: the revision moved on or the
    trip went, and nothing is kept for it. Neither is a refusal the runner
    pauses on (``PAUSE_CODES`` -- the budget has no room, spending is frozen,
    or the call was accepted already): the call was refused before it ran and
    nothing was paid, the job carries the gateway's sentence for the person,
    and a failed row here would name a failure of the photo that never
    happened. Nor is a wait of the gateway (``WAIT_CODES`` -- no place among
    the calls in flight, or another worker's attempt of the call still out):
    nothing was written and nothing was asked, the wait costs the job no
    attempt, and a row here would pile one failure on the photo for every
    wait. The one definitions are the runner's, and one test holds the sets
    together. When the reason itself cannot be kept -- the database is gone,
    the revision moved on during the call -- the error still goes to the
    runner, which keeps its own.
    """
    if isinstance(error, ApiError) and (
        error.status == errors.CONFLICT or error.code in PAUSE_CODES or error.code in WAIT_CODES
    ):
        return
    with contextlib.suppress(Exception):
        analysis.record_failure(
            trip,
            asset_ref=analysis.asset_ref_of(asset),
            content_hash=analysis.content_hash_of(asset),
            model_id=versions.model_id,
            prompt_version=versions.prompt_version,
            config_version=versions.config_version,
            failure=failure_of(error),
            input_hash=input_hash,
            expected_revision=expected_revision,
        )


# --- The job for one photo ----------------------------------------------------


def _asset_ref(job: Job) -> str:
    try:
        ref = Ref.parse(job.payload[ASSET_KEY])
    except (KeyError, IndexError, TypeError, ValueError):
        raise ValueError(f"an L1 job names its photo in payload[{ASSET_KEY!r}]") from None
    if ref.kind != "asset":
        raise ValueError(f"an L1 job names a photo ({ASSET_KEY!r}), not {ref}")
    return str(ref)


def _result(asset_ref: str, applied: analysis.Applied) -> dict[str, Any]:
    """What the job keeps: identifiers, and the local IDs of the response as
    they were mapped. No text of the analysis."""
    return {
        "operation": OPERATION,
        "asset_ref": asset_ref,
        "analysis_id": str(applied.analysis.id),
        "reused": applied.reused,
        "local_ids": applied.local.mapping(),
    }


def _checkpointed_answer(
    job: Job, asset_ref: str, sent: str, versions: l1.Versions
) -> tuple[dict[str, Any], str] | None:
    """What an earlier attempt of this job kept before it stopped
    (``ANSWER_KEY`` under ``job.result``): the answer the model gave for this
    same input, under these same versions -- the photo, the hash of what was
    sent, the model, the prompt and the configuration. ``None`` when nothing
    was kept, or what was kept is of another input or other versions: a new
    prompt or model analyses the photo again."""
    kept = job.result or {}
    recorded = kept.get(ANSWER_KEY) if isinstance(kept, Mapping) else None
    if not isinstance(recorded, Mapping):
        return None
    for key, expected in (
        ("asset_ref", asset_ref),
        ("input_hash", sent),
        ("model_id", versions.model_id),
        ("prompt_version", versions.prompt_version),
        ("config_version", versions.config_version),
    ):
        if recorded.get(key) != expected:
            return None
    answer, call = recorded.get("answer"), recorded.get("model_call_id")
    if not isinstance(answer, Mapping) or not isinstance(call, str):
        return None
    return dict(answer), call


def recoverable_checkpoint(job, asset) -> bool:
    """Read-only admission for unpaid recovery, using the worker's exact input.

    Only server-owned successful checkpoints of this job qualify. A malformed
    or stale checkpoint cannot convert a refused photo into a paid retry.
    The worker independently repeats the input and validator checks.
    """
    if not isinstance(job.result, Mapping) or ANSWER_KEY not in job.result:
        return False
    trip = job.trip
    asset_ref = _asset_ref(job)
    try:
        versions = l1.Versions.current()
        image = proxy_image(trip, asset)
        width, height = dimensions(image)
        prompt = l1.build_prompt(
            asset_ref=asset_ref, language=trip.language, width=width, height=height, image=image
        )
        kept = _checkpointed_answer(job, asset_ref, l1.input_hash(prompt), versions)
        if kept is None:
            return False
        data, call = kept
        return not make_validator(trip, job.revision, asset_ref)(
            data
        ) and runtime.matches_l1_checkpoint(
            job.pk,
            trip.pk,
            asset_ref,
            analysis.content_hash_of(asset),
            prompt,
            versions.model_id,
            l1.SCHEMA,
            JSON_OUTPUT,
            UUID(call),
            data,
        )
    except (OSError, InvalidKey, ValueError, TypeError):
        return False


def make_handler(completer: Completer, *, model_id: str | None = None) -> Handler:
    """The handler of the job that analyses one photo.

    The job names its photo in ``payload["asset_ref"]`` and the revision it was
    made for in ``job.revision``. Nothing is asked of the model when the photo
    already has an accepted analysis for its content and the versions in
    force. The paid call is made outside any transaction -- the handler
    refuses to run inside one, where the read of the revision in force would
    hold the row lock of the trip over the call (spec/01) -- and the answer is
    committed with the revision in force, or discarded with 409 when the
    revision moved on. When the attempt fails, the reason is kept for the
    photo and the error goes on to the runner.

    Without a model given, the setting ``RUNWARE_MODEL_L1`` must name one:
    a blank setting is refused here, when the handler is made -- at the start
    of the worker, before any job, since a failed attempt could not honestly
    name a model that was never configured. An explicitly blank id given here
    is refused too, whatever the setting says: a blank is no model.

    The logical call is asked inside the gateway's ``response_format`` frame
    for bare JSON (``JSON_OUTPUT``; the live probe of 2026-12-09): the
    provider answers fenced Markdown without it, and the parser refuses what
    it cannot read. The answer the model gave is checkpointed with the job
    (``jobs.services.checkpoint``) before it is committed, so that a
    redelivery after a crash between the call and the commit asks the model
    nothing again -- it commits the kept answer (M6).
    """
    if model_id is not None and not str(model_id).strip():
        raise ValueError("the model id of the analysis is blank")
    if model_id is None:
        l1.configured_model()

    def analyse(job: Job) -> Mapping[str, Any]:
        if connection.in_atomic_block:
            # The read of the revision in force locks the row of the trip
            # until the caller's transaction ends; a paid call behind that
            # lock would hold the database hostage to the provider.
            raise RuntimeError(
                "the analysis of a photo is not run inside a transaction: "
                "a paid call must not hold the row lock of the trip"
            )
        trip = job.trip
        asset_ref = _asset_ref(job)
        # Nothing is paid for a result that could not be written any more.
        revision = trips.revision_in_force(trip, expected_revision=job.revision)
        versions = l1.Versions.current(model_id)
        asset = analysis.active_asset(trip, asset_ref)
        content_hash = analysis.content_hash_of(asset)
        # A photo already accepted under these versions is not asked of the
        # model again: what the versions select is found under the lock and its
        # generation is set in force -- no call, no second record.
        again = analysis.generation_in_force(
            trip,
            asset_ref,
            content_hash=content_hash,
            prompt_version=versions.prompt_version,
            config_version=versions.config_version,
        )
        if again is not None:
            return _result(asset_ref, analysis.Applied(again, LocalIds(), True))
        # Already paid, valid checkpoints remain recoverable without asking.
        # All other work stops before opening the proxy if the ledger refused
        # this exact upload, regardless of the job or configuration.
        if not isinstance(job.result, Mapping) or ANSWER_KEY not in job.result:
            runtime.require_photo_admission(trip.pk, asset_ref, content_hash, job_id=job.id)
        sent = None
        try:
            image = proxy_image(trip, asset)
            width, height = dimensions(image)
            prompt = l1.build_prompt(
                asset_ref=asset_ref,
                language=trip.language,
                width=width,
                height=height,
                image=image,
            )
            sent = l1.input_hash(prompt)

            # What an earlier attempt of this job kept before it stopped: the
            # answer the model gave for this same input. It is committed here,
            # and the model is not asked again for it -- the call was paid
            # once, and the answer must not be lost to a crash (M6 of the live
            # probe of 2026-12-09). The validator runs first, read-only, as it
            # would have before the call.
            kept = _checkpointed_answer(job, asset_ref, sent, versions)
            if kept is not None:
                data, call = kept
                if not make_validator(trip, revision.number, asset_ref)(data):
                    # On the unpaid path, a competing refusal does not erase
                    # this job's prior successful response. Authenticate that
                    # response again before accepting it despite the refusal.
                    try:
                        runtime.require_photo_admission(
                            trip.pk, asset_ref, content_hash, job_id=job.id
                        )
                    except ApiError as error:
                        if error.code != "provider_refused" or not runtime.matches_l1_checkpoint(
                            job.id,
                            trip.pk,
                            asset_ref,
                            content_hash,
                            prompt,
                            versions.model_id,
                            l1.SCHEMA,
                            JSON_OUTPUT,
                            UUID(call),
                            data,
                        ):
                            raise
                    applied = analysis.accept(
                        trip,
                        data,
                        asset_ref=asset_ref,
                        content_hash=content_hash,
                        model_call_id=UUID(call),
                        model_id=versions.model_id,
                        prompt_version=versions.prompt_version,
                        config_version=versions.config_version,
                        input_hash=sent,
                        attempt=job.attempts,
                        expected_revision=job.revision,
                    )
                    return _result(asset_ref, applied)

            runtime.require_photo_admission(trip.pk, asset_ref, content_hash, job_id=job.id)

            def still_held(job: Job) -> None:
                # After the limiter and again after reservation, including
                # repairs. A changed photo, revision or acquisition cannot
                # send bytes belonging to the earlier admission.
                trips.revision_in_force(trip, expected_revision=job.revision)
                current = analysis.active_asset(trip, asset_ref)
                if analysis.content_hash_of(current) != content_hash:
                    raise errors.conflict("The original photo changed before admission.")
                if job.lease_owner:
                    with jobs_services.lease_fence(job):
                        pass
                runtime.require_photo_admission(trip.pk, asset_ref, content_hash, job_id=job.id)

            # The gateway's own frame for the output format: every attempt of
            # this logical call -- the repair included -- asks for bare JSON.
            with response_format(JSON_OUTPUT):
                answer = completer(
                    prompt,
                    trip=trip,
                    job=job,
                    schema=l1.SCHEMA,
                    validate=make_validator(trip, revision.number, asset_ref),
                    still_held=still_held,
                )
            if job.lease_owner:
                # The answer is paid for; keep it with the job before anything
                # is committed, fenced by the lease the claim gave this
                # worker: a redelivery after a crash between here and the
                # commit finds it and commits it -- no second call, and no
                # accepted key left waiting for a person (M6). A job nobody
                # claimed has no fence to write under.
                jobs_services.checkpoint(
                    job,
                    {
                        ANSWER_KEY: {
                            "asset_ref": asset_ref,
                            "input_hash": sent,
                            "model_call_id": str(answer.model_call_id),
                            "model_id": versions.model_id,
                            "prompt_version": versions.prompt_version,
                            "config_version": versions.config_version,
                            "answer": answer.data,
                        }
                    },
                )
            applied = analysis.accept(
                trip,
                answer.data,
                asset_ref=asset_ref,
                content_hash=content_hash,
                model_call_id=answer.model_call_id,
                model_id=versions.model_id,
                prompt_version=versions.prompt_version,
                config_version=versions.config_version,
                input_hash=sent,
                attempt=job.attempts,
                expected_revision=job.revision,
            )
            return _result(asset_ref, applied)
        except Exception as error:
            # Kept for the photo, then handed on: what it means for the job --
            # paused, failed, terminal -- is the runner's decision.
            _keep_failure(
                trip, asset, versions, error, input_hash=sent, expected_revision=job.revision
            )
            raise

    return analyse


def make_barrier_handler(*, model_id: str | None = None) -> Handler:
    """The handler of the barrier of L1: it passes when every active photo has
    an accepted analysis under the versions in force, and raises
    ``AnalysisBlocked`` (409, not retryable as it is) naming the photos that
    are not. Moving the trip on to grouping is the transition of the trips
    services, which the runner calls; a layer changes no phase. Without a
    model given, or one that is blank, the setting is refused here, as in
    ``make_handler``."""
    if model_id is not None and not str(model_id).strip():
        raise ValueError("the model id of the analysis is blank")
    if model_id is None:
        l1.configured_model()

    def count(job: Job) -> Mapping[str, Any]:
        trip = job.trip
        trips.revision_in_force(trip, expected_revision=job.revision)
        found = analysis.barrier(trip, l1.Versions.current(model_id))
        return {
            "operation": BARRIER_OPERATION,
            "total": found.total,
            "accepted": len(found.accepted),
        }

    return count


class _LazyCompleter:
    """The completer of live mode, resolved when the first job asks for it.

    A completer by shape (``gateway.interface.Completer``): the first call
    resolves ``runtime.default_completer()`` and keeps what resolved -- one
    transport, one HTTP client, for the life of the process. What the
    resolution raises is never kept: the next job asks again, and the runner
    keeps what the attempt meant. L2's handler runs under the same shape
    (``l2_job.register``).
    """

    def __init__(self) -> None:
        self._completer: Completer | None = None

    def __call__(
        self,
        prompt: Prompt,
        *,
        trip: Trip,
        job: Any = None,
        schema: str,
        validate: Validator | None = None,
        still_held: Callable[[Any], None] | None = None,
    ) -> Answer:
        if self._completer is None:
            # Resolved here, not at the start: only a process that runs a
            # live job makes the live client, the budget guard and the
            # limiter -- the web process that never asks the model makes
            # none of them. The start has validated everything this reads
            # (``core.config.validate_settings``; the gateway's ``ready``
            # reads the caps in a paid mode), so a started process is not
            # refused here.
            from travelbook.gateway import runtime

            self._completer = runtime.default_completer()
        return self._completer(
            prompt,
            trip=trip,
            job=job,
            schema=schema,
            validate=validate,
            still_held=still_held,
        )


def register() -> None:
    """Make the two handlers the ones that run ``l1`` and ``l1_barrier``.

    Both makers are called here, when the application starts: a blank
    ``RUNWARE_MODEL_L1`` or a blank model id is refused now, and the worker's
    start ends with the error -- never a per-job retry of a start-up
    mistake. Both operations are registered only after both makers returned,
    so a refusal can never leave one registered alone.

    Offline, the completer is built here, exactly as before. Live, the
    handlers get ``_LazyCompleter``: the completer of the mode is resolved
    when the first job asks for it. The key itself is no new check here:
    ``core.config.validate_settings`` already ends a live start without it,
    before any app's ``ready``. The completer the resolution makes carries
    the budget guard of PR-07 -- ``make_completer`` refuses to wrap a
    transport that can pay without one -- so a live call is always guarded,
    and a refusal of the budget pauses the job: it is kept neither as a
    failure of the photo nor as a second call.
    """
    from travelbook.gateway import runtime

    barrier = make_barrier_handler()
    if runtime.mode() == "offline":
        completer: Completer = runtime.default_completer()
        handler = make_handler(completer)
    else:
        handler = make_handler(_LazyCompleter())
    registry.register(OPERATION, handler)
    registry.register(BARRIER_OPERATION, barrier)


__all__ = [
    "ANSWER_KEY",
    "ASSET_KEY",
    "BARRIER_OPERATION",
    "JSON_OUTPUT",
    "OPERATION",
    "dimensions",
    "failure_of",
    "make_barrier_handler",
    "make_handler",
    "make_validator",
    "proxy_image",
    "register",
]
