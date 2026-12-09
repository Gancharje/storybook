"""The job of L2: all the photos of a trip in one grouping.

A layer never enqueues, claims or retries (``jobs.interface``): the runner
does. ``make_handler`` is what the runner registers for the job that groups a
trip. It waits for the barrier of L1 -- every active photo analysed, or the
job refuses and says which are not --, reads what L1 saw of every photo, asks
the model through the completer it was given (``gateway.complete`` in
production, a stand-in in a test) and commits the answer through
``knowledge.grouping`` with the revision in force.

The corpus is sent whole when it fits one call. When it does not, the photos
go in chunks, oldest first, and one more call of the same role reconciles the
topics the chunks proposed; what is committed is the reconciled answer. The
paid calls are made outside any transaction. Nothing is paid for a result
that could not be written: a job for a revision that is not in force, or for
a trip that already has its grouping for this input and these versions, makes
none.

``register``, called at the application's start, makes the handler and
registers it, as ``l1_job.register`` does for the two operations of L1:
offline it builds the completer of the mode there; live it hands one resolved
at the first job. What a failure means for the job -- paused, failed,
terminal, stale -- is the runner's; what the layer keeps is the reason, for
the person to see. The runner's own refusals are known here by their codes
only: a pause of the gateway (nothing was paid that could be used) is not a
failure of the grouping, and a blocked state (the photos are not all
analysed, or not grouped yet) is not a stale writer -- the runner keeps the
two apart.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import uuid
from collections.abc import Callable, Mapping
from typing import Any

from django.db import connection

from travelbook.contracts.checks import local_ids
from travelbook.contracts.parsing import NotAnObject
from travelbook.contracts.problems import MAX_REPORTED, Problems
from travelbook.core import errors
from travelbook.core.errors import ApiError
from travelbook.core.refs import LocalIds, Ref
from travelbook.gateway.interface import Answer, Completer, Prompt, Validator, response_format
from travelbook.jobs import registry
from travelbook.jobs.interface import Handler, Job
from travelbook.jobs.runner import PAUSE_CODES, WAIT_CODES
from travelbook.knowledge import analysis, grouping, l2, services
from travelbook.knowledge.models import Grouping
from travelbook.trips import services as trips

# The operation as the runner knows it: "L2".
OPERATION = "l2"
# The output format every attempt of a logical call is asked under, as L1
# asks its own: the provider answers fenced Markdown without it, and the
# parser refuses what it cannot read.
JSON_OUTPUT = {"type": "json_object"}
# How many problems of a refused answer a kept failure names.
MAX_KEPT_PROBLEMS = 20

# What the runner hands the handler for the checkpoints of a paid call, and
# for the pause of a person (``jobs.services``): given to ``make_handler`` by
# ``register``, left out by a test that runs the handler against a stand-in
# job that is no row of the database.
Checkpoint = Callable[[Job, Mapping[str, Any]], None]
Pause = Callable[[Any, Job, str], None]


class TooManyChunks(ApiError):
    """The corpus does not fit one call and its plan is split into more
    chunks than ``l2.max_chunks`` allows: the grouping fails with this reason
    and no further call is paid for. Not retryable: nothing is cut to make
    the corpus fit, so running the job again plans the same chunks."""

    def __init__(self, chunks: int, allowed: int):
        super().__init__(
            "too_many_chunks",
            f"The photos of the trip do not fit one call and their plan is split into "
            f"{chunks} chunks; at most {allowed} are allowed ({l2.CHUNKS_SETTING}).",
            errors.UNPROCESSABLE,
            {"chunks": chunks, "allowed": allowed},
            retryable=False,
        )


class AttemptOverCap(ApiError):
    """The job's delivered attempts are past the cap the runner enforces
    (``max_attempts``, the setting ``JOBS_MAX_ATTEMPTS``): a delivery the
    runner itself would not have made. No new call is paid for it -- what
    earlier attempts of this job already paid for is still used -- and it is
    not a failure of the grouping, so nothing is kept for it."""

    def __init__(self, attempts: int, cap: int):
        super().__init__(
            "attempt_over_cap",
            f"The job was delivered for its {attempts}. attempt, past the {cap} the "
            "runner schedules; no new call is paid for it.",
            errors.UNPROCESSABLE,
            {"attempts": attempts, "max_attempts": cap},
            retryable=False,
        )


# --- What the gateway is given ----------------------------------------------


def make_validator(trip, revision: int, shown: l2.Shown) -> Validator:
    """The service validators of L2 for one call.

    First the rules that need the answer alone, against what this call was
    shown. Then, for a request that passes them, every check the services make
    when they store it -- read-only, with the local IDs of the answer standing
    for the records they will become. A repair gets the chance to fix what
    would have been refused only after the call was paid for. The list is
    capped at ``MAX_REPORTED`` -- as many problems as an error answer carries;
    the rest is counted only, and the answer is refused all the same.
    """

    def validate(response: Mapping[str, Any]) -> list:
        problems = Problems()
        problems.extend(l2.output_problems(response, shown=shown))
        if problems or not isinstance(response, dict):
            return problems.items[:MAX_REPORTED]
        local = LocalIds()
        for found in local_ids(response):
            local.declare(found.kind, found.token, Ref(found.kind, found.token))
        for index, item in enumerate(response["requests"]):
            problems.extend(
                services.request_problems(
                    trip,
                    revision,
                    item,
                    producer=grouping.PRODUCER,
                    local=local,
                    path=f"$.requests[{index}]",
                )
            )
        return problems.items[:MAX_REPORTED]

    return validate


def _ask(completer: Completer, call: l2.Call, *, trip, job: Job, calls: list) -> Answer:
    """One call of L2 through the completer; its id is kept with the others.

    The revision is read again under the lock of the trip row before the
    money is spent: an edit of the trip while an earlier chunk was on its way
    stops the job here, before the next call. The call itself is made outside
    any transaction, as the gateway requires of a paid call. A job whose
    delivered attempts are already past the cap the runner enforces
    (``max_attempts``) pays for no new call here: the answer of a call this
    job paid for is still used, what is missing is refused (review v4, Q2)."""
    if connection.in_atomic_block:
        raise RuntimeError(
            "a call of L2 is paid for outside any transaction; the handler was entered inside one"
        )
    if job.attempts > job.max_attempts:
        raise AttemptOverCap(job.attempts, job.max_attempts)
    revision = trips.revision_in_force(trip, expected_revision=job.revision)

    def still_held(job: Job) -> None:
        # Run by the completer before every attempt, the repair included: the
        # same read the call is opened with, so that a trip edited while a
        # refused attempt was on its way pays for no repair (W2, as the
        # base's L1 holds its own).
        trips.revision_in_force(trip, expected_revision=job.revision)

    # The gateway's own frame for the output format, as L1 asks its own:
    # every attempt of this logical call -- the repair included -- asks for
    # bare JSON.
    with response_format(JSON_OUTPUT):
        answer = completer(
            l2.build_prompt(call),
            trip=trip,
            job=job,
            schema=l2.SCHEMA,
            validate=make_validator(trip, revision.number, call.shown),
            still_held=still_held,
        )
    calls.append(answer.model_call_id)
    return answer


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
    sentence, and the problems of a refused answer. Never the text of an
    unexpected error: it may hold a path, an address or a key -- only the name
    of its class, for whoever looks after the deployment. Through the real
    completer the gateway refuses a cut output itself and raises ApiErrors, so
    what arrives here beside an ``ApiError`` is the ``NotAnObject`` of a
    completer that hands the parse fault on -- the answer to both is the same
    refusal."""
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
        code, message = "internal_error", "The photos could not be grouped."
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
    versions: l2.Versions,
    error: BaseException,
    *,
    input_hash: str | None,
    model_call_ids: list,
    attempt: int | None,
    expected_revision: int | None,
) -> None:
    """Keep why an attempt failed, for the trip and under the versions, with
    the number of the attempt that failed, as an accepted grouping keeps its.

    A conflict is not a failure of the grouping: the photos are not all
    analysed yet, the revision moved on or the trip went, and nothing is kept
    for it. Nor is a refusal of the runner's own bookkeeping
    (``AttemptOverCap``): no call was paid for it. Nor is a refusal the
    gateway pauses the job on (``PAUSE_CODES``): nothing was paid that the
    job could use, the runner pauses it with the reason, and no grouping
    failed for it (the integration of PR-09 onto PR-07). Nor is a wait of the
    gateway (``WAIT_CODES`` -- no place among the calls in flight, another
    attempt of the same call still out): the call was never made, the runner
    counts a wait and asks the job again at the wait it names, so no grouping
    failed for it either (as the base's L1 keeps its own). When the reason
    itself cannot be kept -- the database is gone, the revision moved on
    during the call -- the error still goes to the runner, which keeps its
    own.
    """
    if isinstance(error, ApiError) and error.status == errors.CONFLICT:
        return
    if isinstance(error, AttemptOverCap):
        return
    if isinstance(error, ApiError) and error.code in PAUSE_CODES:
        return
    if isinstance(error, ApiError) and error.code in WAIT_CODES:
        return
    with contextlib.suppress(Exception):
        grouping.record_failure(
            trip,
            model_id=versions.model_id,
            prompt_version=versions.prompt_version,
            config_version=versions.config_version,
            failure=failure_of(error),
            input_hash=input_hash,
            model_call_ids=model_call_ids,
            attempt=attempt,
            expected_revision=expected_revision,
        )


# --- The job ------------------------------------------------------------------


def _result(found: Grouping, reused: bool) -> dict[str, Any]:
    """What the job keeps: identifiers, the mode of the grouping, and whether
    an earlier grouping answered instead. No text of the topics."""
    return {
        "operation": OPERATION,
        "grouping_id": str(found.id),
        "reused": reused,
        "mode": found.snapshot.get("mode"),
    }


def make_handler(
    completer: Completer,
    *,
    model_id: str | None = None,
    checkpoint: Checkpoint | None = None,
    pause: Pause | None = None,
) -> Handler:
    """The handler of the job that groups the photos of a trip.

    The job names the revision it was made for in ``job.revision``; its
    payload is not read. Nothing is asked of the model when the trip already
    has an accepted grouping for its photos and analyses under the versions in
    force. The revision is read again under the lock of the trip row before
    every call, so an edit of the trip stops the job between two paid calls;
    a plan that needs more chunks than ``L2_MAX_CHUNKS`` allows is refused
    before the first one, and the fit of the index the reconciliation reads is
    checked after every chunk, so the job stops while only part of the corpus
    was paid for. The paid calls are made outside any transaction; the answer
    is committed with the revision in force, or discarded with 409 when the
    revision moved on. When the attempt fails, the reason is kept for the trip
    and the error goes on to the runner -- an output that is not one JSON
    object goes on as the 422 of a refused answer, which no runner retries.

    Without a model given, the setting ``RUNWARE_MODEL_L2`` must name one:
    a blank setting is refused here, when the handler is made -- at the start
    of the worker, before any job, since a failed attempt could not honestly
    name a model that was never configured. An explicitly blank id given here
    is refused too, whatever the setting says: a blank is no model.

    ``checkpoint`` (``jobs.services.checkpoint``) is what keeps the answer of
    a call with the job as soon as it is paid for; ``pause``
    (``jobs.services.pause``) is what holds the job for a person. With them,
    an answer this job paid for on an earlier attempt is read from
    ``job.result`` and reused -- a prompt of one job is paid for once, and a
    chunk asked again is answered from what is stored, never a second paid
    call (PR-07's note (c)). Where the code would ask a prompt the job
    already asked and the stored answer cannot be read again, the job is
    paused with the reason named instead of paying twice. A test that runs
    the handler against a stand-in job gives neither.
    """
    if model_id is not None and not str(model_id).strip():
        raise ValueError("the model id of the grouping is blank")
    if model_id is None:
        l2.configured_model()

    def group(job: Job) -> Mapping[str, Any]:
        trip = job.trip
        # Nothing is paid for a result that could not be written any more.
        trips.revision_in_force(trip, expected_revision=job.revision)
        versions = grouping.versions_in_force(model_id)
        # The barrier of L1: every active photo analysed, or 409 and no call.
        found = grouping.snapshot(trip, analysis.versions_in_force())
        again = grouping.find_accepted(
            trip,
            input_hash=found.input_hash(trip.language),
            prompt_version=versions.prompt_version,
            config_version=versions.config_version,
        )
        if again is not None:
            grouping.in_force(trip, again, expected_revision=job.revision)
            return _result(again, True) | {"local_ids": {}}
        # What this job paid for on an earlier attempt: the answer of each
        # call is kept under the key of its exact prompt. An entry that cannot
        # be read again is remembered as asked, so the loop below never pays
        # for it a second time.
        asked: dict[str, Answer] = {}
        unreadable: set[str] = set()
        for key, kept in ((job.result or {}).get(ANSWERS_KEY) or {}).items():
            try:
                if not isinstance(kept, Mapping) or not isinstance(kept.get("data"), Mapping):
                    raise ValueError("the answer kept is not one object")
                asked[key] = Answer(
                    data=kept["data"],
                    model_call_id=uuid.UUID(kept["model_call_id"]),
                    usage=kept.get("usage") or {},
                    cost_usd=None,
                )
            except (KeyError, TypeError, ValueError):
                unreadable.add(key)
        sent, calls = None, []

        def paid(answer: Answer, key: str) -> Answer:
            # One prompt of one job is paid for once: asked here, kept with
            # the job before the next call.
            asked[key] = answer
            if checkpoint is not None:
                checkpoint(job, {ANSWERS_KEY: _kept_answers(asked)})
            return answer

        try:
            plan = l2.plan(found.photos, language=trip.language)
            if len(plan.chunks) > (allowed := l2.max_chunks()):
                raise TooManyChunks(len(plan.chunks), allowed)
            sent = found.input_hash(trip.language)
            answers = []
            for number, chunk in enumerate(plan.chunks, start=1):
                selector = f"chunk:{number}/{len(plan.chunks)}" if plan.chunked else l2.CORPUS
                call = l2.call_of(trip.language, chunk, selector=selector)
                key = _prompt_key(l2.build_prompt(call), versions)
                answer = asked.get(key)
                if answer is None and key in unreadable:
                    # The job paid for this prompt already, and the answer it
                    # kept cannot be read again: asking again would pay a
                    # second time for one prompt of one job (PR-07's note
                    # (c)). The job pauses with the reason named, for a
                    # person to decide.
                    raise StoredAnswerUnreadable(key)
                if answer is not None:
                    # Reused: this job asked this prompt already, and its
                    # answer is what was stored -- never a second paid call.
                    calls.append(answer.model_call_id)
                    answers.append(answer)
                else:
                    answers.append(
                        paid(_ask(completer, call, trip=trip, job=job, calls=calls), key)
                    )
                if (
                    plan.chunked
                    and l2.index_room(
                        l2.index_of(plan.chunks[:number], [answer.data for answer in answers]),
                        language=trip.language,
                    )
                    < 0
                ):
                    # The fit of the reconciliation is checked while the
                    # chunks are still being paid for: an index that is
                    # already over the budget stops the job before the next
                    # chunk, and says the same reason the reconciliation
                    # would have said.
                    raise l2.DoesNotFit(l2.INDEX_TOO_LARGE)
            if plan.chunked:
                index = l2.index_of(plan.chunks, [answer.data for answer in answers])
                reconciliation = l2.reconciliation_of(trip.language, found.photos, index)
                key = _prompt_key(l2.build_prompt(reconciliation), versions)
                answer = asked.get(key)
                if answer is None and key in unreadable:
                    raise StoredAnswerUnreadable(key)
                if answer is not None:
                    calls.append(answer.model_call_id)
                    answers.append(answer)
                else:
                    answers.append(
                        paid(
                            _ask(
                                completer,
                                reconciliation,
                                trip=trip,
                                job=job,
                                calls=calls,
                            ),
                            key,
                        )
                    )
            applied = grouping.apply(
                trip,
                answers[-1].data,
                model_call_ids=calls,
                model_id=versions.model_id,
                prompt_version=versions.prompt_version,
                config_version=versions.config_version,
                chunks=[answer.data for answer in answers[:-1]] if plan.chunked else (),
                attempt=job.attempts,
                expected_revision=job.revision,
            )
            return _result(applied.grouping, applied.reused) | {
                "local_ids": applied.local.mapping()
            }
        except StoredAnswerUnreadable as error:
            # Paused by the runner's own service, with the reason a person
            # reads: resuming starts the attempt over, and the damaged entry
            # is then refused again until a person clears the job's result.
            if pause is not None:
                pause(
                    trip,
                    job.pk,
                    f"The answer this job paid for under {error.key[:12]}… cannot be read "
                    "again, and the prompt is not asked twice in one job: clear the "
                    "job's checkpoints and retry.",
                )
            raise ApiError(
                "stored_answer_unreadable",
                "An answer this job paid for cannot be read again; the prompt is not "
                "asked twice in one job.",
                errors.UNPROCESSABLE,
                {"key": error.key},
                retryable=False,
            ) from None
        except Exception as error:
            # Kept for the trip, then handed on: what it means for the job --
            # paused, failed, terminal -- is the runner's decision. An output
            # that is not one JSON object is a refusal and not a failure to
            # run again: handed on as it is, a runner would retry it and pay
            # for the same cut output once more, so it leaves as the 422 a
            # refused answer leaves as.
            _keep_failure(
                trip,
                versions,
                error,
                input_hash=sent,
                model_call_ids=calls,
                attempt=job.attempts,
                expected_revision=job.revision,
            )
            if isinstance(error, NotAnObject):
                failure = failure_of(error)
                raise ApiError(
                    failure["code"],
                    failure["message"],
                    errors.UNPROCESSABLE,
                    {"problems": failure["problems"]},
                    retryable=False,
                ) from error
            raise

    return group


# What the job's result names the kept answers of its paid calls by.
ANSWERS_KEY = "l2_answers"


class StoredAnswerUnreadable(Exception):
    """An entry of the job's checkpoints names a prompt this job paid for,
    and its answer cannot be read again."""

    def __init__(self, key: str):
        super().__init__(key)
        self.key = key


def _prompt_key(prompt: Prompt, versions: l2.Versions) -> str:
    """What names one exact prompt of one job under one set of versions: the
    hash of the whole prompt -- system, selector and data message -- bound to
    the model, the prompt version and the configuration the call is made
    under. The same bytes under other versions are another question: what
    another attempt kept for them is not kept here, and the grouping is never
    stamped with one model over an answer another gave (W3, as the base's L1
    binds its own checkpoint)."""
    return hashlib.sha256(
        json.dumps(
            [
                versions.model_id,
                versions.prompt_version,
                versions.config_version,
                prompt.system,
                prompt.selector,
                prompt.user,
            ]
        ).encode("utf-8")
    ).hexdigest()


def _kept_answers(asked: Mapping[str, Answer]) -> dict[str, dict[str, Any]]:
    """The answers of the job's paid calls, as the checkpoint keeps them:
    the answer as it was accepted, the call that gave it, and what the
    provider counted for it."""
    return {
        key: {
            "data": answer.data,
            "model_call_id": str(answer.model_call_id),
            "usage": dict(answer.usage or {}),
        }
        for key, answer in asked.items()
    }


def register() -> None:
    """Make the handler the one that runs ``l2``, as ``l1_job.register`` does
    for L1.

    The maker is called here, when the application starts: a blank
    ``RUNWARE_MODEL_L2`` or a blank model id is refused now, and the worker's
    start ends with the error -- never a per-job retry of a start-up mistake.
    Offline, the completer is built here. Live, the handler gets the
    ``_LazyCompleter`` of ``l1_job``: the completer of the mode is resolved
    when the first job asks for it. The checkpoints of a paid call and the
    pause of a person are the runner's own services.
    """
    from travelbook.gateway import runtime
    from travelbook.jobs import services as job_services
    from travelbook.knowledge.l1_job import _LazyCompleter

    if runtime.mode() == "offline":
        completer: Completer = runtime.default_completer()
        handler = make_handler(
            completer, checkpoint=job_services.checkpoint, pause=job_services.pause
        )
    else:
        handler = make_handler(
            _LazyCompleter(), checkpoint=job_services.checkpoint, pause=job_services.pause
        )
    registry.register(OPERATION, handler)


__all__ = [
    "ANSWERS_KEY",
    "JSON_OUTPUT",
    "MAX_KEPT_PROBLEMS",
    "OPERATION",
    "AttemptOverCap",
    "StoredAnswerUnreadable",
    "TooManyChunks",
    "failure_of",
    "make_handler",
    "make_validator",
    "register",
]
