"""The job of L4: the extraction of a boundary of the interview.

A layer never enqueues, claims or retries (``jobs.interface``): the runner
does -- and the boundary itself is not this module's either. The interview
calls ``boundary`` in the transaction that stored an answer that ended a
funnel, ended the interview, or gave a story in the person's own words; the
boundary names
every answer the session holds -- its reference and the funnel and stage it
was asked in, nothing else (``entries_of``, ``payload_of``) -- and asks the
runner for the one job of the operation ``l4`` through its enqueue service
(``jobs.services.enqueue``), inside that transaction; the runner's message
leaves at the commit, and a boundary that names the same answers twice is
one job. A structured click alone never starts an extraction.

``make_handler`` is what the runner registers for that job. Under the trip's
lock, in a short transaction, it reads the answers of the boundary that no
applied extraction covers yet and builds the input (``interview.l4.pending``);
when an applied extraction for the same answers and the same versions exists,
it is reused and nothing is asked. Otherwise the answers are sent whole when
they fit one call, in chunks by funnel when they do not, and each chunk is
one logical call through the completer the handler was given
(``gateway.complete`` in production, a stand-in in a test), outside any
transaction, under the gateway's frame for a JSON output and with the
revision asked before every paid attempt -- the repair included; the lease
is the runner's, fenced at the checkpoint and at the finish. The
answer of a paid call is kept with the job the moment it is paid
(``jobs.services.checkpoint``), under the versions it was accepted in,
before the write that uses it: a worker that dies between the call and the
write is followed by a redelivery that reads the checkpoint and pays nothing
again. What a chunk answered is applied
in one transaction under the trip's lock, with the revision compared: a
revision that moved on is 409 and nothing is kept. When the call cannot be
made -- the budget refuses it, the attempts end -- the answers stay uncovered
and the next boundary covers them: nothing is lost, and
``interview.l4.extraction_state`` says so.

The road of a trip's extraction is held by one attempt: a job of the
operation that finds a job of its trip that started before it running under
a lease that has not run out raises the runner's own ``busy`` wait before
any call. A job is ``running`` from its claim to its end, and its claim is
its ``started_at``: so the job that started first never waits, two jobs can
never wait on each other, and of two delivered at once the one claimed
later waits. The order is the one the workers' clocks wrote into the
claims: the workers are taken to share one clock, and a job claimed again
takes the last place. A job whose worker died stops holding the road when
its lease runs out. The runner asks a job that waited again when the wait
it named has passed, at the reconciler's own period -- sixty seconds --, so
one wait costs ten to eighty seconds; after twenty waits it pauses the job
with its own reason, for a person. And the job asked again reads its
uncovered answers anew, so what the first applied it does not pay for.

What this module takes of the runner is exactly the fence the seam test
allows, said at the imports: ``PAUSE_CODES`` and ``WAIT_CODES`` of
``travelbook.jobs.runner`` -- the refusals of the gateway that keep no
failure of the extraction -- and two public services of ``travelbook.jobs``:
``enqueue``, for the one job of a boundary, and ``running_before``, for the
road of a trip's extraction. The job rows are reached through the jobs'
services and never through their model. The
registry, a task and the runner itself are never imported: registration at
the start (``apps.ready``) is the app config's,
which hands the completer of the mode -- an offline one built there, or
``_LazyCompleter`` in live mode, resolved at the first job -- and the
runner's own checkpoint. What a failure means for a job -- paused, failed,
terminal -- is theirs; what the layer keeps is the reason, for the person to
see. The answers are read through the reference registry (``core.refs``),
which the interview answers for: this module imports no record of it.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Mapping
from typing import Any
from uuid import UUID

from django.db import connection, transaction

from travelbook.contracts.parsing import NotAnObject
from travelbook.core import errors
from travelbook.core.errors import ApiError
from travelbook.gateway.interface import Answer, Completer, Validator, response_format
from travelbook.interview import l4
from travelbook.interview.models import Session

# The fence of the jobs sync, exactly what this module takes of the runner
# and nothing more: the two refusals of the gateway known here by their codes
# -- a pause (``PAUSE_CODES``) or a wait (``WAIT_CODES``) keeps no failure of
# the extraction -- and two public services of the jobs, the one job of a
# boundary (``enqueue``) and the road of a trip's extraction
# (``running_before``: whether a job of the operation that started earlier
# still runs for the trip). The answer of a paid call is kept through
# ``checkpoint``, which the start hands to the handler as an argument, as it
# does for the plan; a registry, a task, the job rows and the runner itself
# stay theirs. The seam test of ``tests/test_l3_architecture`` allows
# exactly these four names.
from travelbook.jobs.interface import Handler, Job
from travelbook.jobs.runner import PAUSE_CODES, WAIT_CODES
from travelbook.jobs.services import enqueue, running_before
from travelbook.trips import services as trips

# The operation as the runner knows it: the extraction of a boundary.
OPERATION = l4.OPERATION
# How many problems of a refused answer a kept failure names.
MAX_KEPT_PROBLEMS = 20
# Where the answer a call of this job paid for is kept with the job
# (``jobs.services.checkpoint``), under ``job.result``, until the write that
# uses it: the one key of the answers of the job's paid calls, as L3 keeps
# its own under ``l3_answers``.
ANSWERS_KEY = "l4_answers"
# The output format every attempt of a logical call is asked under, as L1, L2
# and L3 ask their own: the provider answers fenced Markdown without it, and
# the parser refuses what it cannot read.
JSON_OUTPUT = {"type": "json_object"}
# What the runner hands the handler for the checkpoint of a paid call
# (``jobs.services``): given to ``make_handler`` by ``register``, left out by
# a test that runs the handler against a stand-in job that is no row of the
# database.
Checkpoint = Callable[[Job, Mapping[str, Any]], None]


# --- The boundary ----------------------------------------------------------------


def entries_of(session: Session) -> list[dict[str, Any]]:
    """What a boundary of the interview names: every answer the session
    holds, its reference and the funnel and stage it was asked in, never its
    text. These are the ``answers`` of the payload a job of the operation
    ``l4`` carries (``payload_of`` builds that payload); the boundary hands
    it to the runner's enqueue (``jobs.enqueue``, the jobs sync) when the
    runner is in this base, and a test builds the payload of a stand-in job
    with it."""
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
    return entries


def payload_of(session: Session) -> dict[str, Any]:
    """The payload a job of the operation ``l4`` carries: the answers of the
    session the boundary names, references only, with the session's budget
    and stop state. This is what the boundary hands the runner's enqueue (the
    jobs sync), and what a test builds a stand-in job with."""
    return {
        "answers": entries_of(session),
        "spent_steps": session.steps_displayed,
        "stopped": session.status == "stopped",
        "finished": session.status == "finished",
    }


def boundary(trip, session) -> dict[str, Any]:
    """One boundary of the interview: called inside the transaction that
    stored an answer that ended a funnel or the interview, or a story in the
    person's own words. Every answer the trip holds is named -- its
    reference and the funnel and stage it was asked in, never its text -- and
    the one job of
    the operation ``l4`` is asked for through the runner's enqueue
    (``jobs.services.enqueue``), inside this transaction; the runner's
    message leaves at the commit, and a boundary that names the same answers
    twice is one job. What the state of the extractions is at this moment is
    answered, for the answer the person sees.

    Nothing here raises: the answer this transaction stored stands whatever
    the configuration says. Without a model configured for L4 no job is
    asked for, and the state answers why: the answers stay in the store, and
    the next boundary extracts them once a model is configured."""
    try:
        l4.Versions.current()
    except ValueError as error:
        return {**l4.extraction_state(trip), "reason": str(error)}
    # The one job of the operation, with ``payload_of(session)`` for its
    # payload: what a boundary names of the answers the session holds, and
    # the session's budget and stop state. The revision is the one in force,
    # read by the enqueue under the trip's row, which this transaction
    # already holds.
    enqueue(
        trip,
        operation=OPERATION,
        payload=payload_of(session),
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

    def still_held(job: Job) -> None:
        # Run by the completer before every attempt, the repair included: the
        # same read the call is opened with, so that a trip edited while a
        # refused attempt was on its way pays for no repair (as L1, L2 and L3
        # hold their own).
        trips.revision_in_force(trip, expected_revision=job.revision)

    # The gateway's own frame for the output format: every attempt of this
    # logical call -- the repair included -- asks for bare JSON.
    with response_format(JSON_OUTPUT):
        answer = completer(
            l4.call_of(read, chunk, number=number, total=total),
            trip=trip,
            job=job,
            schema=l4.SCHEMA,
            validate=make_validator(trip, revision, l4.shown_of(read, chunk)),
            still_held=still_held,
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
    """Why an attempt failed, in a shape that is safe to show: a stable code, a
    sentence, and the problems of a refused answer. Never the text of an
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
    attempt: int | None = None,
) -> None:
    """Keep why an attempt failed, for the trip and under the versions.

    A conflict is not a failure of the extraction: the revision moved on or
    the trip went, and nothing is kept for it. Nor is a refusal the gateway
    pauses the job on (``PAUSE_CODES`` -- the budget has no room, spending is
    frozen, an answer was accepted): that attempt paid nothing the job could
    use, and the runner pauses it with the reason. Nor is a wait of the
    gateway (``WAIT_CODES`` -- no place among the calls in flight, another
    attempt of the same call still out): the call was never made, the runner
    counts a wait and asks the job again at the wait it names, so no
    extraction failed for it either. When the reason itself cannot be kept --
    the database is gone, the revision moved on during the call -- the error
    still goes to the runner, which keeps its own. The attempt is named when
    the caller knows it: the call of a refused answer stands in the gateway's
    own ledger of calls, and the attempt names which one. A refusal of the
    gateway carries the id of the call it refused in its details; the row
    names it, as it names a call that was answered."""
    if isinstance(error, ApiError) and error.status == errors.CONFLICT:
        return
    if isinstance(error, ApiError) and error.code in PAUSE_CODES:
        return
    if isinstance(error, ApiError) and error.code in WAIT_CODES:
        return
    failure = failure_of(error)
    if attempt is not None:
        failure = {**failure, "attempt": attempt}
    if isinstance(error, ApiError):
        carried = (error.details or {}).get("model_call_id")
        named = {str(call) for call in model_call_ids}
        if isinstance(carried, str) and carried and carried not in named:
            model_call_ids = [*model_call_ids, carried]
    with contextlib.suppress(Exception):
        l4.record_failure(
            trip,
            model_id=versions.model_id,
            prompt_version=versions.prompt_version,
            config_version=versions.config_version,
            failure=failure,
            input_hash=input_hash,
            model_call_ids=model_call_ids,
            expected_revision=expected_revision,
        )


# --- The road of a trip's extraction ------------------------------------------------


# How long a job that found an earlier extraction of its trip still running
# asks to wait. The wait is not a timer of its own: the runner asks the job
# again when the wait has passed, at the reconciler's own period -- sixty
# seconds --, so one wait costs ten to twenty seconds when a pass of the
# reconciler follows the wait at once, and up to eighty when the next pass
# is nearly a minute behind it; the runner counts the wait, gives the
# attempt back, and after twenty waits (``MAX_WAITS``, a bound of the
# runner this module does not read) pauses the job with its own reason for
# a person. Fifteen seconds ask for one wait behind an extraction that ends
# before the job is asked again; behind a worker that died the job waits
# once more whenever it is asked again before the lease runs out.
IN_FLIGHT_RETRY_AFTER_SECONDS = 15.0


def another_extraction_in_flight(trip, job_id) -> bool:
    """Whether a job of the trip and of the operation ``l4`` that started
    before the job ``job_id`` did is ``running`` under a lease that has not
    run out: the road of the trip's extraction is held by one attempt, and
    the job that started first holds it. Never the job itself, and never one
    that started after it. The job rows are read through the jobs' service
    (``running_before``)."""
    return running_before(trip, OPERATION, job_id)


def _in_flight_refusal(job_id) -> ApiError:
    """The wait that keeps the road of the trip's extraction one attempt: the
    runner reads it as a wait of its own -- the attempt is given back, and
    the job is asked again at the wait named (``busy``, the shape the
    gateway's limiter raises when it has no place)."""
    return ApiError(
        "busy",
        "Another extraction of this trip is running; this one was not started and is asked again.",
        errors.THROTTLED,
        {
            "kind": "extraction",
            "retry_after": IN_FLIGHT_RETRY_AFTER_SECONDS,
            "retry_after_seconds": IN_FLIGHT_RETRY_AFTER_SECONDS,
        },
        retryable=True,
        job_id=str(job_id),
    )


# --- The job --------------------------------------------------------------------------


def _versions_of(versions: l4.Versions) -> dict[str, str]:
    """The three versions an answer was accepted under, as the checkpoint
    keeps them with the answer."""
    return {
        "model_id": versions.model_id,
        "prompt_version": versions.prompt_version,
        "config_version": versions.config_version,
    }


def _kept_answers(asked: Mapping[str, Answer], versions: l4.Versions) -> dict[str, dict[str, Any]]:
    """The answers of the job's paid calls, as the checkpoint keeps them:
    each answer as it was accepted, the call that gave it, what the provider
    counted for it, and the versions it was accepted under."""
    kept_versions = _versions_of(versions)
    return {
        key: {
            "data": answer.data,
            "model_call_id": str(answer.model_call_id),
            "usage": dict(answer.usage or {}),
            "versions": kept_versions,
        }
        for key, answer in asked.items()
    }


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


def make_handler(
    completer: Completer, *, model_id: str | None = None, checkpoint: Checkpoint | None = None
) -> Handler:
    """The handler of the job that extracts a boundary of the interview.

    The job names the answers of its boundary in its payload and the revision
    it was made for in ``job.revision``. Nothing is asked of the model when an
    applied extraction already covers the answers, or when nothing of the
    boundary is left to cover. A job that finds a job of its trip and of
    ``l4`` that started before it running under a lease that has not run out
    raises the runner's own ``busy`` wait before any call: the road of a
    trip's extraction is held by one attempt, and the job asked again reads
    its uncovered answers anew, so what the first applied it does not pay
    for. The paid calls are made outside any transaction, one per chunk, and
    what a chunk answered is kept with the job the moment it is paid -- before
    the write that uses it, under the versions it was accepted in: an answer
    this job paid for on an earlier attempt, under the same versions, is read
    from ``job.result`` and written, one chunk of one job is paid for once
    (PR-07's note (c), as L3 keeps its one answer). What a chunk answered is
    applied with the revision in force, or discarded with 409 when the
    revision moved on. A group of answers that fits no call is refused before
    any call and recorded once.
    When the attempt fails, the reason is kept for the trip and the error
    goes on to the runner -- a conflict, a pause or a wait keeps no failure:
    the error goes on all the same, and what it means for the job is the
    runner's.

    Without a model given, the setting ``RUNWARE_MODEL_L4`` must name one: a
    blank setting is refused here, when the handler is made -- at the start
    of the worker, before any job, since a failed attempt could not honestly
    name a model that was never configured. An explicitly blank id given here
    is refused too, whatever the setting says: a blank is no model.

    ``checkpoint`` (``jobs.services.checkpoint``) is what keeps the answer of
    a paid call with the job before the write; a test that runs the handler
    against a stand-in job that is no row of the database gives none, and
    nothing is kept for it.
    """
    if model_id is not None and not str(model_id).strip():
        raise ValueError("the model id of L4 is blank")
    if model_id is None:
        l4.configured_model()

    def extract(job: Job) -> Mapping[str, Any]:
        trip = job.trip
        if connection.in_atomic_block:
            # The paid call is made outside any transaction: entered from
            # inside one, the read of the revision in force would hold the
            # row lock of the trip across the call (spec/01). Refused here,
            # before anything is read, whoever entered the handler -- as L1,
            # L2 and L3 refuse their own.
            raise RuntimeError(
                "a call of L4 is paid for outside any transaction; the handler was "
                "entered inside one"
            )
        # Nothing is paid for a result that could not be written any more:
        # the trip's lock, the revision in force, and the uncovered answers
        # with their input, in one short transaction. Under the same
        # transaction, only when the boundary has uncovered answers, it is
        # read whether an extraction of the trip that started earlier is in
        # flight: the road of a trip's extraction is one attempt.
        with transaction.atomic():
            revision = trips.revision_in_force(trip, expected_revision=job.revision)
            found = l4.pending(trip, job.payload, revision.number)
            in_flight = bool(found.entries) and another_extraction_in_flight(trip, job.id)
        if not found.entries:
            return _result([], asked=False)
        if in_flight:
            # A job of the trip and of the operation that started earlier
            # runs under a lease that has not run out: this job waits --
            # raised right after the transaction, before any call and before
            # the ``try`` that keeps a failure (a wait keeps no failure row).
            raise _in_flight_refusal(job.id)
        versions = l4.Versions.current(model_id)
        applied: list[dict] = []
        calls: list = []
        sent = None
        # What this job paid for on an earlier attempt: one answer per chunk,
        # kept with the job under the hash of the chunk's answers, before the
        # write that uses it. An entry that cannot be read again, or that was
        # kept under other versions, is not used: the call is asked again,
        # and the answer then written takes its place on the checkpoint -- a
        # chunk the job paid for is never lost to a damaged entry (W4, as L3
        # keeps its own).
        asked: dict[str, Answer] = {}
        kept_versions = _versions_of(versions)
        stored = (job.result or {}).get(ANSWERS_KEY) or {}
        if not isinstance(stored, Mapping):
            stored = {}
        for key, kept in stored.items():
            try:
                if not isinstance(kept, Mapping) or not isinstance(kept.get("data"), Mapping):
                    raise ValueError("the answer kept is not one object")
                if kept.get("versions") != kept_versions:
                    # Kept under other versions -- the model, the prompt or
                    # the configuration changed between the attempts: it is
                    # not this run's answer, and the chunk is asked again.
                    continue
                asked[key] = Answer(
                    data=kept["data"],
                    model_call_id=UUID(kept["model_call_id"]),
                    usage=kept.get("usage") or {},
                    cost_usd=None,
                )
            except (AttributeError, KeyError, TypeError, ValueError):
                pass
        try:
            # One split of the answers: the groups that fit no call are
            # refused before any call, and once -- their answers are not
            # asked for again under these versions; the rest is the plan of
            # the calls.
            split = l4.chunks(found)
            for chunk in split.refused:
                hash_ = l4.input_hash(chunk.entries)
                if (
                    l4.find_refused(
                        trip,
                        input_hash=hash_,
                        prompt_version=versions.prompt_version,
                        config_version=versions.config_version,
                    )
                    is not None
                ):
                    continue
                l4.record_failure(
                    trip,
                    model_id=versions.model_id,
                    prompt_version=versions.prompt_version,
                    config_version=versions.config_version,
                    failure={
                        "code": "context_exceeded",
                        "message": (
                            f"The answers of {chunk.funnel or 'the stories'} do not fit one call "
                            f"({l4.BUDGET_SETTING}); they are not shortened."
                        ),
                    },
                    input_hash=hash_,
                    expected_revision=job.revision,
                )
            plan = split.chunks

            def paid(answer: Answer, key: str) -> Answer:
                # One chunk of one job is paid for once: asked here, kept with
                # the job before the write that uses it, so that a worker that
                # dies between the call and the write pays nothing again (M2,
                # as L3 keeps the answer of its one call).
                asked[key] = answer
                if checkpoint is not None:
                    checkpoint(job, {ANSWERS_KEY: _kept_answers(asked, versions)})
                return answer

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
                answer = asked.get(hash_)
                if answer is None:
                    # The one call for the chunk, under the hash of its
                    # answers: what an earlier attempt of this job paid for is
                    # never paid again.
                    answer = paid(
                        _ask(
                            completer,
                            found,
                            chunk,
                            number=number,
                            total=len(plan),
                            trip=trip,
                            job=job,
                            revision=job.revision,
                            calls=calls,
                        ),
                        hash_,
                    )
                else:
                    # Reused: this job asked this exact chunk already, and its
                    # answer is what an earlier attempt paid for and kept
                    # before it died -- never a second paid call.
                    calls.append(answer.model_call_id)
                answered, call_id = dict(answer.data), answer.model_call_id
                written = l4.apply(
                    trip,
                    job.payload,
                    answered,
                    chunk=chunk,
                    model_call_ids=[call_id],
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
                attempt=getattr(job, "attempts", None),
            )
            raise

    return extract


def register(
    registry,
    completer: Completer,
    *,
    model_id: str | None = None,
    checkpoint: Checkpoint | None = None,
) -> None:
    """Make the handler of L4 the one the runner runs for ``l4``.

    The registry of the runner is given, never imported -- a layer never
    imports the runner. The interview app calls this from its ``ready`` with
    ``jobs.registry``, the completer of the mode and the runner's own
    checkpoint service (``jobs.services.checkpoint``), and a test passes a
    stand-in for either. In live mode the app hands ``_LazyCompleter``, which
    builds the completer once, lazily, where it first is needed -- at the
    first job, in a worker -- as the plan's registration does; offline it
    hands the completer built at the start. Without a model id given, the
    model each job names is the one configured then.
    """
    registry.register(OPERATION, make_handler(completer, model_id=model_id, checkpoint=checkpoint))


__all__ = [
    "ANSWERS_KEY",
    "IN_FLIGHT_RETRY_AFTER_SECONDS",
    "JSON_OUTPUT",
    "MAX_KEPT_PROBLEMS",
    "OPERATION",
    "another_extraction_in_flight",
    "boundary",
    "entries_of",
    "failure_of",
    "make_handler",
    "make_validator",
    "payload_of",
    "register",
]
