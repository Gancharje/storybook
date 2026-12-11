"""The job of the branch of an interview (``l3_targeted``, PR-14): the plan
the targeted call of L3 makes for the scope an action of the dispatch asked
about.

A layer never enqueues, claims or retries (``jobs.interface``): the runner
does. ``make_targeted_handler`` is what the runner registers for the branch's
job -- under the name ``l3_targeted`` (``TARGETED_OPERATION``) --, and
``register_targeted_maker`` is the one call the interview app takes from its
``ready``: the registry is given the MAKER of the completer, and the
completer is built once, at the first branch job, in a worker. Nothing of the
gateway is built in a web process.

One call, no image, outside any transaction. What this module takes from the
runner is the fence of ``jobs.services`` -- ``lease_is_ours`` and
``checkpoint``, as the extraction job does (``interview.l4_job``): the lease
is honoured before the call is paid for and before the answer is written, and
what the call answered is kept with the job before it is applied, so that a
delivery that comes after a crash between the call and the commit asks once
and pays once (third round).

Nothing here imports a service of the gateway or of Celery: registration and
the fence are handed over or named. What a failure means for a job is the
runner's; what the layer keeps is the reason, for the person to see.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any
from uuid import UUID

from django.db import connection, transaction

from travelbook.contracts.parsing import NotAnObject
from travelbook.core import errors
from travelbook.core.errors import ApiError
from travelbook.core.refs import REF_MAX_LENGTH, Ref, resolve
from travelbook.gateway.interface import Completer, response_format
from travelbook.interview import l3, planning, rules
from travelbook.interview.l3_job import (
    JSON_OUTPUT,
    MAX_KEPT_PROBLEMS,
    PAUSE_CODES,
    WAIT_CODES,
    make_validator,
)
from travelbook.jobs import services as jobs
from travelbook.jobs.interface import Handler, Job
from travelbook.knowledge import grouping
from travelbook.trips import services as trips

# The operation as the runner knows it: the branch an action of the dispatch
# asked for, under the contract of the plan.
TARGETED_OPERATION = l3.TARGETED_OPERATION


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
        code, message = "internal_error", "The interview of the trip could not be planned."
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
    versions: l3.Versions,
    error: BaseException,
    *,
    input_hash: str | None,
    model_call_ids: list,
    expected_revision: int,
    job: Job,
) -> None:
    """Keep why an attempt of the branch failed, stamped as a branch: a row of
    its own that names no plan it departed from, for the call was never the
    plan of the trip (third round) -- ``_why`` reads the plans of the whole
    trip alone. Conflicts, pauses and waits are not failures of planning.
    When the reason itself cannot be kept,
    the error still goes to the runner, which keeps its own."""
    if isinstance(error, ApiError):
        if error.status == errors.CONFLICT or error.code in PAUSE_CODES | WAIT_CODES:
            return
        carried = (error.details or {}).get("model_call_id")
        if isinstance(carried, str) and carried and carried not in map(str, model_call_ids):
            model_call_ids = [*model_call_ids, carried]
    # A late refusal belongs to the old worker, not to the current job.
    with contextlib.suppress(Exception), jobs.lease_fence(job):
        planning.record_failure(
            trip,
            model_id=versions.model_id,
            prompt_version=versions.prompt_version,
            config_version=versions.config_version,
            failure=failure_of(error),
            input_hash=input_hash,
            model_call_ids=model_call_ids,
            expected_revision=expected_revision,
            targeted=True,
        )


# --- What the dispatch named ---------------------------------------------------


def _scope_of(payload: Mapping[str, Any]) -> l3.Scope:
    """The scope the branch is about, as the dispatch named it in the payload:
    a topic of the trip or one of its memories. Its absence is a mistake of
    the caller: the named 422, before anything is read (third round) -- a
    refusal the runner does not retry, for asking again would end the same
    way. A scope that is there and names nothing is the same mistake, and the
    same named 422 -- not the bare ``ValueError`` of the parser, which the
    runner would retry (the lows round)."""
    scope = payload.get("scope")
    if (
        not isinstance(scope, Mapping)
        or scope.get("kind") not in ("topic", "memory")
        or not isinstance(scope.get("ref"), str)
        or len(scope["ref"]) > REF_MAX_LENGTH
    ):
        raise ApiError(
            "branch_input",
            "the payload of a branch names its scope in payload['scope']",
            errors.UNPROCESSABLE,
        )
    try:
        return l3.Scope.of(scope["kind"], scope["ref"])
    except ValueError:
        raise ApiError(
            "branch_input",
            "the payload of a branch names its scope in payload['scope']",
            errors.UNPROCESSABLE,
        ) from None


def _counter(payload: Mapping[str, Any], name: str, minimum: int) -> int:
    """Counters from the dispatch are integers, never coerced or defaulted."""
    value = payload.get(name)
    if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
        raise ApiError(
            "branch_input",
            f"payload['{name}'] must be a whole number of {minimum} or more.",
            errors.UNPROCESSABLE,
        )
    return value


def _branch_askings(payload: Mapping[str, Any]) -> tuple[str, str]:
    """The new information goal and the memory parent the dispatch asked the
    branch for (spec/01: a branch names an independent new goal and a memory
    parent). Their absence is a mistake of the caller: the named 422, before
    anything is read (third round) -- a refusal the runner does not retry,
    for asking again would end the same way."""
    goal, parent = payload.get("new_goal"), payload.get("parent_memory_ref")
    problem = rules.action_text_problem(goal, rules.ACTION_GOAL_MAX_LENGTH)
    if problem is not None:
        raise ApiError("branch_input", f"payload['new_goal']: {problem}", errors.UNPROCESSABLE)
    try:
        if not isinstance(parent, str) or len(parent) > REF_MAX_LENGTH:
            raise ValueError
        memory = Ref.parse(parent)
        if memory.kind != "memory":
            raise ValueError
    except ValueError:
        raise ApiError(
            "branch_input",
            "payload['parent_memory_ref'] must name a memory.",
            errors.UNPROCESSABLE,
        ) from None
    return goal, str(memory)


def _heroes(payload: Mapping[str, Any]) -> list[str]:
    """The photos chosen as heroes so far, as the dispatch reported them."""
    heroes = payload.get("selected_heroes")
    try:
        if not isinstance(heroes, list) or any(
            not isinstance(hero, str) or len(hero) > REF_MAX_LENGTH for hero in heroes
        ):
            raise ValueError
        parsed = [Ref.parse(hero) for hero in heroes]
        if any(hero.kind != "asset" for hero in parsed):
            raise ValueError
    except ValueError:
        raise ApiError(
            "branch_input",
            "payload['selected_heroes'] must be a list of photo references.",
            errors.UNPROCESSABLE,
        ) from None
    return [str(hero) for hero in parsed]


def compact_plan(plan) -> dict[str, Any]:
    """The plan in force as the branch's call is told about it: the two orders
    and what each funnel is about -- what the trip already asks, so that a
    branch is planned as something new and not as another copy of it."""
    return {
        "active_order": list(plan.active_order),
        "backlog_order": list(plan.backlog_order),
        "funnels": [
            {
                "local_id": funnel.local_id,
                "scope_kind": funnel.scope_kind,
                "scope_ref": funnel.scope_ref,
                "title": funnel.title,
                "information_goal": funnel.information_goal,
            }
            for funnel in plan.funnels.order_by("position")
        ],
    }


def _result_of(
    applied: planning.Applied | None = None, *, stopped: str | None = None
) -> dict[str, Any]:
    """What the job keeps: the branch plan, the funnel the session walks, and
    whether an earlier call answered instead -- or why the run went no
    further: the lease was lost, and the delivery that comes after carries the
    branch on. No text of the funnel."""
    kept: dict[str, Any] = {"operation": TARGETED_OPERATION}
    if applied is not None:
        kept.update(
            {
                "plan_id": str(applied.plan.id),
                "funnel_local_id": applied.plan.active_order[0],
                "reused": applied.reused,
                "funnels": applied.plan.funnels.count(),
            }
        )
    if stopped is not None:
        kept["stopped"] = stopped
    return kept


# --- The job ------------------------------------------------------------------

# The runner counts this as a wait, not a paid attempt, and asks again.
IN_FLIGHT_RETRY_AFTER_SECONDS = 15.0


def _check_road(trip, job: Job) -> None:
    """The earlier live interview jobs hold the road, including between
    the initial payment and the gateway's one repair."""
    operations = (TARGETED_OPERATION, "l3", "l4")
    if any(jobs.running_before(trip, operation, job.id) for operation in operations):
        raise ApiError(
            "busy",
            "Another interview call of this trip is running; this one must wait.",
            errors.THROTTLED,
            {
                "kind": "branch",
                "retry_after": IN_FLIGHT_RETRY_AFTER_SECONDS,
                "retry_after_seconds": IN_FLIGHT_RETRY_AFTER_SECONDS,
            },
            retryable=True,
            job_id=str(job.id),
        )


# What the call answered, as a job keeps it between the call and the write:
# the answer and the id of the call that produced it, which the applied row
# names.
CHECKPOINT = "branch"


def _checkpointed(job: Job) -> tuple[dict, Any] | None:
    """What an earlier attempt of this job was answered: the answer and the
    call that produced it; None when nothing was kept."""
    kept = (job.result or {}).get(CHECKPOINT)
    if not isinstance(kept, Mapping) or not isinstance(kept.get("answer"), Mapping):
        return None
    call = kept.get("call")
    return dict(kept["answer"]), UUID(call) if isinstance(call, str) else None


def make_targeted_handler(completer: Completer, *, model_id: str | None = None) -> Handler:
    """The handler of the job that plans the branch an action of L4 asked for
    (PR-14, operation ``l3_targeted``).

    The payload names the branch: the scope it is about, the memory parent
    the action named, the goal it asks for, the depth it stands at, the steps
    the interview has spent and the heroes chosen so far. The plan in force is
    sent along as ``current_plan``. One call of L3 under the branch's scope,
    no image, outside any transaction; the answer is checked against the
    contract of L3 and against what a branch may hold
    (``planning.branch_problems``) and committed through
    ``planning.apply_branch`` with the revision in force -- or discarded with
    409 when the revision moved on. The lease is honoured before the call and
    before the write, and what the call answered is kept with the job before
    it is applied: a delivery that comes after a crash between the call and
    the commit applies what was paid for and asks nothing (third round). When
    the attempt fails, the reason is kept for the branch and the error goes on
    to the runner.
    """

    def branch(job: Job) -> Mapping[str, Any]:
        if connection.in_atomic_block:
            raise RuntimeError(
                "a targeted call of L3 is paid for outside any transaction; "
                "the handler was entered inside one"
            )
        trip = job.trip
        scope = _scope_of(job.payload)
        goal, parent = _branch_askings(job.payload)
        depth = _counter(job.payload, "depth", 1)
        spent = _counter(job.payload, "spent_steps", 0)
        heroes = _heroes(job.payload)
        versions = planning.versions_in_force(model_id)
        # Nothing is paid for a result that could not be written any more: the
        # revision in force, the plan the branch stands under, and the input
        # of the call, in one short transaction. What refuses here is kept for
        # the branch, then handed on.
        try:
            with transaction.atomic():
                revision = trips.revision_in_force(trip, expected_revision=job.revision)
                _check_road(trip, job)
                limits = trips.limits_of(trip)
                if depth > limits.max_branch_depth or spent > limits.max_system_steps:
                    raise ApiError(
                        "branch_input",
                        "The branch counters exceed the revision's budget.",
                        errors.UNPROCESSABLE,
                    )
                plan = planning.in_force(trip)
                if plan is None:
                    raise ApiError(
                        "conflict",
                        "The interview of the trip is not planned for its photos as they are now.",
                        errors.CONFLICT,
                    )
                try:
                    # Resolve each worker-supplied reference independently of
                    # the snapshot, which supplies the context of the call.
                    for name, reference in (
                        ("scope", scope.ref),
                        ("parent", parent),
                        *(("hero", hero) for hero in heroes),
                    ):
                        if not resolve(trip.id, Ref.parse(reference), revision=job.revision).ok:
                            raise ValueError(f"The branch's {name} is not in force for this trip.")
                    found = planning.snapshot(
                        trip,
                        grouping.versions_in_force(),
                        scope=scope,
                        spent_steps=spent,
                        selected_heroes=heroes,
                    )
                except ValueError as error:
                    # The trip moved under the branch while the call was on
                    # its way: a hero whose photo is gone, a scope no longer
                    # in force. A refusal with a name, before anything is
                    # sent -- not a traceback, and asking again would end the
                    # same way.
                    raise ApiError("branch_input", str(error), errors.UNPROCESSABLE) from None
        except Exception as error:
            _keep_failure(
                trip,
                versions,
                error,
                input_hash=None,
                model_call_ids=[],
                expected_revision=job.revision,
                job=job,
            )
            raise
        # The identity of a branch carries the goal and the parent the
        # dispatch asked it under: two branches about one scope whose goals
        # differ are two calls and two plans (third round).
        again = planning.find_accepted(
            trip,
            input_hash=planning.branch_input_hash(found, new_goal=goal, parent_memory_ref=parent),
            prompt_version=versions.prompt_version,
            config_version=versions.config_version,
        )
        if again is not None:
            with jobs.lease_fence(job):
                return _result_of(planning.Applied(again, True))
        sent, calls = None, []
        try:
            source = replace(
                found.source,
                current_plan=compact_plan(plan),
                new_goal=goal,
                parent_memory_ref=parent,
            )
            call = l3.call_of(source, assets=found.assets, memories=found.memories)
            sent = l3.input_hash(call.context)
            base = make_validator(trip, revision.number, call.shown)

            def validate(response: Mapping[str, Any]) -> list:
                return [
                    *base(response),
                    *planning.branch_problems(
                        response,
                        scope,
                        taken=frozenset(plan.funnels.values_list("local_id", flat=True)),
                    ),
                ]

            answered = _checkpointed(job)
            if answered is not None:
                # An earlier attempt paid for this call and died before it was
                # written: its answer is kept with the job, and no call is
                # made again.
                data, call_id = answered
            else:
                if not jobs.lease_is_ours(job):
                    # The lease was lost: nothing more is paid and nothing is
                    # written by this worker; the delivery that comes after
                    # carries the branch on.
                    return _result_of(stopped="lease_lost")

                def still_held(held_job: Job) -> None:
                    # The gateway asks before every paid attempt, including repair.
                    trips.revision_in_force(trip, expected_revision=held_job.revision)
                    if not jobs.lease_is_ours(held_job):
                        raise errors.conflict(
                            "The worker no longer holds the job.",
                            {"job_id": str(held_job.id)},
                        )
                    _check_road(trip, held_job)

                with response_format(JSON_OUTPUT):
                    answer = completer(
                        l3.build_prompt(call),
                        trip=trip,
                        job=job,
                        schema=l3.SCHEMA,
                        validate=validate,
                        still_held=still_held,
                    )
                calls.append(answer.model_call_id)
                data, call_id = dict(answer.data), answer.model_call_id
                # Kept with the job before the write, and the write is made
                # only while the lease still holds (``checkpoint`` is fenced):
                # a crash between the call and the commit is followed by a
                # delivery that asks once.
                jobs.checkpoint(job, {CHECKPOINT: {"answer": data, "call": str(call_id)}})
            # The checkpoint was committed separately. A stop or a new
            # acquisition may have won since then, including during replay.
            with jobs.lease_fence(job):
                applied = planning.apply_branch(
                    trip,
                    data,
                    scope=scope,
                    new_goal=goal,
                    parent_memory_ref=parent,
                    model_call_ids=[call_id],
                    model_id=versions.model_id,
                    prompt_version=versions.prompt_version,
                    config_version=versions.config_version,
                    expected_revision=job.revision,
                    spent_steps=spent,
                    selected_heroes=heroes,
                )
                return _result_of(applied)
        except Exception as error:
            # Kept for the branch, then handed on: what it means for the job --
            # paused, failed, terminal -- is the runner's decision.
            _keep_failure(
                trip,
                versions,
                error,
                input_hash=sent,
                model_call_ids=calls,
                expected_revision=job.revision,
                job=job,
            )
            raise

    return branch


def register_targeted(registry, completer: Completer, *, model_id: str | None = None) -> None:
    """Make the handler of the branch the one the runner runs for
    ``l3_targeted``. The interview app calls this from its ``ready`` with the
    registry of the runner and the default completer of the gateway (PR-14):
    the handler is the module's own, and the registration is the interview's,
    because the branch is the interview's to ask for.
    """
    registry.register(TARGETED_OPERATION, make_targeted_handler(completer, model_id=model_id))


def register_targeted_maker(
    registry, make_completer: Callable[[], Completer], *, model_id: str | None = None
) -> None:
    """What the interview app calls from its ``ready``: the registry is given a
    maker, and the completer is built once, lazily, where it is first needed --
    at the first branch job, in a worker. Nothing of the gateway is built in a
    web process, and in live mode no client of the provider exists before a
    branch asks for one."""
    holder: dict[str, Handler] = {}

    def handler(job: Job) -> Mapping[str, Any]:
        if "handler" not in holder:
            holder["handler"] = make_targeted_handler(make_completer(), model_id=model_id)
        return holder["handler"](job)

    registry.register(TARGETED_OPERATION, handler)


__all__ = [
    "MAX_KEPT_PROBLEMS",
    "TARGETED_OPERATION",
    "compact_plan",
    "failure_of",
    "make_targeted_handler",
    "register_targeted",
    "register_targeted_maker",
]
