"""The job of L4: the extraction of a boundary of the interview.

A layer never enqueues, claims or retries (``jobs.interface``): the runner
does -- and the boundary itself is not this module's either. The interview
calls ``boundary`` in the transaction that stored an answer that ended a
stage, ended the interview, or gave a voluntary story; ``boundary`` lists the
answers the trip holds -- references and, for each, the funnel and stage it
was asked in, nothing else -- and asks the runner for one job of the
operation ``l4``, whose message leaves at the commit, as PR-05 does. A
structured click alone never starts an extraction.

``make_handler`` is what the runner registers for that job. Under the trip's
lock, in a short transaction, it reads the answers of the boundary that no
applied extraction covers yet and builds the input (``knowledge.l4.pending``);
when an applied extraction for the same answers and the same versions exists,
it is reused and nothing is asked. Otherwise the answers are sent whole when
they fit one call, in chunks by funnel when they do not, and each chunk is
one logical call through the completer the handler was given
(``gateway.complete`` in production, a stand-in in a test), outside any
transaction. What a chunk answered is applied in one transaction under the
trip's lock, with the revision compared: a revision that moved on is 409 and
nothing is kept. When the call cannot be made -- the budget refuses it, the
attempts end -- the answers stay uncovered and the next boundary covers them:
nothing is lost, and ``knowledge.l4.extraction_state`` says so.

Nothing here imports a service of the gateway or of the runner, or Celery:
registration, enqueueing, leases, pauses and retries are wired when the
runner and the gateway exist. What a failure means for a job is theirs; what
the layer keeps is the reason, for the person to see. The answers are read
through the reference registry (``core.refs``), which the interview answers
for: this module imports no record of it.
"""

from __future__ import annotations

import contextlib
from collections.abc import Mapping
from typing import Any

from django.db import transaction

from travelbook.contracts.parsing import NotAnObject
from travelbook.core import errors
from travelbook.core.errors import ApiError
from travelbook.gateway.interface import Answer, Completer, Validator
from travelbook.jobs import services as jobs
from travelbook.jobs.interface import Handler, Job
from travelbook.knowledge import l4
from travelbook.trips import services as trips

# The operation as the runner knows it: the extraction of a boundary.
OPERATION = l4.OPERATION
# How many problems of a refused answer a kept failure names.
MAX_KEPT_PROBLEMS = 20

# The statuses a session of the interview can stand in (PR-11). Their words
# are read from the session the boundary hands over; this module imports no
# record of the interview, so they stand here as the words they are.
STOPPED, FINISHED = "stopped", "finished"


# --- The boundary ----------------------------------------------------------------


def boundary(trip, session) -> dict[str, Any]:
    """One boundary of the interview: called inside the transaction that
    stored an answer that ended a stage or the interview, or a voluntary
    story. Every answer the trip holds is named -- its reference and the
    funnel and stage it was asked in, never its text -- and one job of the
    operation ``l4`` is asked for the revision in force; the runner's message
    leaves at the commit, and a boundary that names the same answers twice is
    one job. What the state of the extractions is at this moment is answered,
    for the answer the person sees."""
    entries = []
    for answer in session.answers.select_related(
        "interaction__stage", "interaction__funnel"
    ).order_by("created_at", "id"):
        interaction = answer.interaction
        entries.append(
            {
                "ref": f"answer:{answer.id}",
                "funnel": interaction.funnel.local_id if interaction else None,
                "stage": interaction.stage.stage if interaction else None,
            }
        )
    payload = {
        "answers": entries,
        "spent_steps": session.steps_displayed,
        "stopped": session.status == STOPPED,
        "finished": session.status == FINISHED,
    }
    versions = l4.Versions.current()
    jobs.enqueue(
        trip,
        operation=OPERATION,
        payload=payload,
        revision=trip.current_revision,
        prompt_version=versions.prompt_version,
        config_version=versions.config_version,
    )
    return l4.extraction_state(trip)


# --- What the gateway is given -----------------------------------------------------


def make_validator(trip, revision: int, shown: l4.Shown) -> Validator:
    """The service validators of L4 for one call.

    First the rules that need the answer alone, against what this call was
    shown. Then, for an answer that passes them, every check the store makes
    when it applies it -- read-only: what the trip answers about the memory it
    is asked to update, the photos it is asked to keep apart, and every
    request it is asked for. A repair gets the chance to fix what would have
    been refused only after the call was paid for.
    """

    def validate(response: Mapping[str, Any]) -> list:
        return l4.validate(trip, revision, response, shown)

    return validate


def _ask(
    completer: Completer,
    read: l4.Read,
    chunk: l4.Chunk,
    *,
    number: int,
    total: int,
    trip,
    job: Job,
    revision: int,
    calls: list,
) -> Answer:
    """One logical call for one chunk, through the completer; its id is kept
    with the others."""
    answer = completer(
        l4.call_of(read, chunk, number=number, total=total),
        trip=trip,
        job=job,
        schema=l4.SCHEMA,
        validate=make_validator(trip, revision, l4.shown_of(read, chunk)),
    )
    calls.append(answer.model_call_id)
    return answer


# --- Why an attempt failed -----------------------------------------------------------


def _kept(item: object) -> dict[str, str] | None:
    """A problem as it was reported: where, a code, a message."""
    if isinstance(item, dict) and all(
        isinstance(item.get(name), str) for name in ("path", "code", "message")
    ):
        return {name: item[name] for name in ("path", "code", "message")}
    return None


def failure_of(error: BaseException) -> dict[str, Any]:
    """Why an attempt failed, in a shape that is safe to show: a stable code,
    a sentence, and the problems of a refused answer. Never the text of an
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
    else:
        code, message = "internal_error", "The answers could not be extracted."
    failure: dict[str, Any] = {
        "code": code,
        "message": message,
        "problems": problems[:MAX_KEPT_PROBLEMS],
    }
    if not isinstance(error, ApiError | NotAnObject):
        failure["exception"] = type(error).__name__
    return failure


def _keep_failure(
    trip,
    versions: l4.Versions,
    error: BaseException,
    *,
    input_hash,
    model_call_ids,
    expected_revision,
) -> None:
    """Keep why an attempt failed, for the trip and under the versions.

    A conflict is not a failure of the extraction: the revision moved on or
    the trip went, and nothing is kept for it. When the reason itself cannot
    be kept -- the database is gone, the revision moved on during the call --
    the error still goes to the runner, which keeps its own.
    """
    if isinstance(error, ApiError) and error.status == errors.CONFLICT:
        return
    with contextlib.suppress(Exception):
        l4.record_failure(
            trip,
            model_id=versions.model_id,
            prompt_version=versions.prompt_version,
            config_version=versions.config_version,
            failure=failure_of(error),
            input_hash=input_hash,
            model_call_ids=model_call_ids,
            expected_revision=expected_revision,
        )


# --- The job --------------------------------------------------------------------------


def _entry_of(extraction, *, reused: bool) -> dict[str, Any]:
    """One applied extraction as the job keeps it."""
    return {
        "extraction_id": str(extraction.id),
        "reused": reused,
        "covered": len(extraction.answer_refs),
        "counts": dict(extraction.counts),
    }


def _result(applied: list[dict], *, asked: bool) -> dict[str, Any]:
    """What the job keeps: which extraction answered for which answers, and
    what was counted. No text of an answer, no excerpt, no action."""
    return {
        "operation": OPERATION,
        "asked": asked,
        "covered": sum(entry["covered"] for entry in applied),
        "claims_duplicate": sum(entry["counts"].get("claims_duplicate", 0) for entry in applied),
        "extractions": applied,
    }


def make_handler(completer: Completer, *, model_id: str | None = None) -> Handler:
    """The handler of the job that extracts a boundary of the interview.

    The job names the answers of its boundary in its payload and the revision
    it was made for in ``job.revision``. Nothing is asked of the model when an
    applied extraction already covers the answers -- a job delivered after a
    dead worker reuses it -- or when nothing of the boundary is left to cover.
    The paid calls are made outside any transaction, one per chunk; what a
    chunk answered is applied with the revision in force, or discarded with
    409 when the revision moved on. When the attempt fails, the reason is
    kept for the trip and the error goes on to the runner.
    """

    def extract(job: Job) -> Mapping[str, Any]:
        trip = job.trip
        # Nothing is paid for a result that could not be written any more:
        # the trip's lock, the revision in force, and the uncovered answers
        # with their input, in one short transaction.
        with transaction.atomic():
            revision = trips.revision_in_force(trip, expected_revision=job.revision)
            found = l4.pending(trip, job.payload, revision.number)
        if not found.entries:
            return _result([], asked=False)
        versions = l4.Versions.current(model_id)
        applied: list[dict] = []
        calls: list = []
        sent = None
        try:
            plan = l4.chunks(found)
            for number, chunk in enumerate(plan, start=1):
                hash_ = l4.input_hash(chunk.entries)
                again = l4.find_applied(
                    trip,
                    input_hash=hash_,
                    prompt_version=versions.prompt_version,
                    config_version=versions.config_version,
                )
                if again is not None:
                    applied.append(_entry_of(again, reused=True))
                    continue
                sent = hash_
                answer = _ask(
                    completer,
                    found,
                    chunk,
                    number=number,
                    total=len(plan),
                    trip=trip,
                    job=job,
                    revision=job.revision,
                    calls=calls,
                )
                written = l4.apply(
                    trip,
                    job.payload,
                    answer.data,
                    chunk=chunk,
                    model_call_ids=[answer.model_call_id],
                    model_id=versions.model_id,
                    prompt_version=versions.prompt_version,
                    config_version=versions.config_version,
                    expected_revision=job.revision,
                )
                if written.extraction is not None:
                    applied.append(_entry_of(written.extraction, reused=written.reused))
            return _result(applied, asked=True)
        except Exception as error:
            # Kept for the trip, then handed on: what it means for the job --
            # paused, failed, terminal -- is the runner's decision.
            _keep_failure(
                trip,
                versions,
                error,
                input_hash=sent,
                model_call_ids=calls,
                expected_revision=job.revision,
            )
            raise

    return extract


def register(registry, completer: Completer, *, model_id: str | None = None) -> None:
    """Make the handler of L4 the one the runner runs for ``l4``.

    The seam of PR-05 and PR-06: the registry of the runner is given, never
    imported -- a layer is written before the runner exists. The knowledge app
    calls this from its ``ready`` with ``jobs.registry`` and the default
    completer of the gateway once both are in its base, and until then a test
    passes a stand-in for either.
    """
    registry.register(OPERATION, make_handler(completer, model_id=model_id))


__all__ = [
    "MAX_KEPT_PROBLEMS",
    "OPERATION",
    "boundary",
    "failure_of",
    "make_handler",
    "make_validator",
    "register",
]
