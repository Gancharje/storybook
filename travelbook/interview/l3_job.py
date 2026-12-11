"""The job of L3: the plan of the interview of a trip.

A layer never enqueues, claims or retries (``jobs.interface``): the runner
does. ``make_handler`` is what the runner registers for the job that plans a
trip -- under the name ``l3`` (``OPERATION``). ``register`` is called at the
application's start (the interview app's ``ready``), as L1's and L2's are:
it hands the handler the runner's registry, the completer of the mode and
the runner's own checkpoint, and the start builds the completer offline or
leaves one to be resolved at the first job live.
It waits for the barrier of L1 and the barrier of L2 -- every active photo
analysed, and the photos grouped as they are now --, reads the input in force
(``interview.planning.snapshot``), asks the model through the completer it
was given (the gateway's real completer in production, a stand-in in a test)
and commits the answer through ``interview.planning`` with the revision in
force.

One call, no image. The paid call is made outside any transaction. Nothing is
paid for a result that could not be written: a job for a revision that is not
in force, or for a trip that already has its plan for the grouping it holds
now under the versions in force, makes none -- and neither does a job whose
input no rung of the compaction brings within the budget of one call. A late
answer -- the revision moved on during the call -- is refused and nothing is
kept for it: a conflict is no failure of the plan, and the error goes on to
the runner.

The branch of an interview (``l3_targeted``, PR-14) answers under the same
contract; its job is a module of its own (``interview.l3_targeted``), for
the branch's handler takes the fence of the runner -- ``jobs.services``,
as the extraction's handler does -- and the rule that this module imports
no service of the runner stands (third round).

Nothing here imports a service of the gateway or of the runner, or Celery:
enqueueing, leases, pauses and retries stay the runner's, and so does what a
failure means for a job -- the runner's own refusals are known here by their
codes only (``PAUSE_CODES``, ``WAIT_CODES``). Registration and the
checkpoint of a paid call are wired at the start (``apps.ready``). What the
layer keeps is the reason, for the person to see.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import uuid
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any

from django.db import connection, transaction

from travelbook.contracts.parsing import NotAnObject
from travelbook.core import errors
from travelbook.core.errors import ApiError
from travelbook.gateway.interface import Answer, Completer, Validator, response_format
from travelbook.interview import l3, planning
from travelbook.jobs.interface import Handler, Job
from travelbook.jobs.runner import PAUSE_CODES, WAIT_CODES
from travelbook.knowledge import analysis, grouping
from travelbook.trips import services as trips

# The operation as the runner knows it: the plan of the whole trip.
OPERATION = "l3"
# How many problems of a refused answer a kept failure names.
MAX_KEPT_PROBLEMS = 20
# How many problems the one repair is handed: a repair that fixes everything
# it was given has done its work, and the problems of the second refusal are
# kept for the trip up to ``MAX_KEPT_PROBLEMS`` (ADR-0039).
MAX_REPAIR_PROBLEMS = 20

# The output format every attempt of a logical call is asked under, as L1 and
# L2 ask their own: the provider answers fenced Markdown without it, and the
# parser refuses what it cannot read.
JSON_OUTPUT = {"type": "json_object"}
# Where the answer a call of this job paid for is kept with the job
# (``jobs.services.checkpoint``), under ``job.result``, until the plan is
# committed: the one key of the answers of the job's paid calls, as L2 keeps
# its own under ``l2_answers``.
ANSWERS_KEY = "l3_answers"
# What the runner hands the handler for the checkpoint of a paid call
# (``jobs.services``): given to ``make_handler`` by ``register``, left out by
# a test that runs the handler against a stand-in job that is no row of the
# database.
Checkpoint = Callable[[Job, Mapping[str, Any]], None]


# --- What the gateway is given ----------------------------------------------


def make_validator(trip, revision: int, shown: l3.Shown) -> Validator:
    """The service validators of L3 for one call.

    First the rules that need the answer alone, against what this call was
    shown. Then, for an answer that passes them, every check the planner makes
    when it stores it -- read-only: each reference of a draft against the
    records of the trip. A repair gets the chance to fix what would have been
    refused only after the call was paid for, and it is handed at most
    ``MAX_REPAIR_PROBLEMS`` problems: a repair that fixes everything it was
    given has done its work.
    """

    def validate(response: Mapping[str, Any]) -> list:
        return planning.validate(trip, revision, response, shown)[:MAX_REPAIR_PROBLEMS]

    return validate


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
    expected_revision: int | None,
    targeted: bool = False,
) -> None:
    """Keep why an attempt failed, for the trip and under the versions.

    A conflict is not a failure of the plan: the revision moved on or the trip
    went, and nothing is kept for it. Nor is a refusal the gateway pauses the
    job on (``PAUSE_CODES`` -- the budget has no room, spending is frozen, an
    answer was accepted): that attempt paid nothing the job could use, and
    the runner pauses it with the reason. ``result_accepted`` means a call
    of this job was paid for and accepted already: the gateway refuses the
    second payment, the job pauses for a person and keeps no failure row,
    and the answer is used only from the checkpoint, where the attempt that
    paid it wrote it. Nor is a wait of the gateway
    (``WAIT_CODES`` -- no place among the calls in flight, another attempt of
    the same call still out): the call was never made, the runner counts a
    wait and asks the job again at the wait it names, so no plan failed for
    it either (as the base's L1 and L2 keep their own). The attempt of a
    branch is stamped as one (``targeted``, third round). When the reason
    itself cannot be kept -- the database is gone, the revision moved on
    during the call -- the error still goes to the runner, which keeps its
    own.
    """
    if isinstance(error, ApiError) and error.status == errors.CONFLICT:
        return
    if isinstance(error, ApiError) and error.code in PAUSE_CODES:
        return
    if isinstance(error, ApiError) and error.code in WAIT_CODES:
        return
    with contextlib.suppress(Exception):
        planning.record_failure(
            trip,
            model_id=versions.model_id,
            prompt_version=versions.prompt_version,
            config_version=versions.config_version,
            failure=failure_of(error),
            input_hash=input_hash,
            model_call_ids=model_call_ids,
            expected_revision=expected_revision,
            targeted=targeted,
        )


# --- The job ------------------------------------------------------------------


def _payload_of(job: Job) -> tuple[int, list[str]]:
    """What a replan (PR-11) hands over: the steps already spent in the
    interview and the heroes chosen so far. Both are optional -- an initial
    plan spends nothing and names no hero -- and both are validated before
    anything is sent: a payload that makes no valid request is refused, and
    nothing is paid for it."""
    payload = job.payload or {}
    steps = payload.get("spent_steps", 0)
    heroes = payload.get("selected_heroes", [])
    if isinstance(steps, bool) or not isinstance(steps, int) or steps < 0:
        raise ApiError(
            "invalid_input",
            "spent_steps is a whole number of steps, zero or more.",
            errors.UNPROCESSABLE,
            {"spent_steps": steps},
        )
    if not isinstance(heroes, list) or any(not isinstance(hero, str) for hero in heroes):
        raise ApiError(
            "invalid_input",
            "selected_heroes is a list of the references of the photos chosen.",
            errors.UNPROCESSABLE,
        )
    return steps, heroes


def _result(plan, reused: bool) -> dict[str, Any]:
    """What the job keeps: the plan, how many funnels it holds, and the two
    orders. No text of the funnels."""
    return {
        "operation": OPERATION,
        "plan_id": str(plan.id),
        "reused": reused,
        "funnels": plan.funnels.count(),
        "active_order": list(plan.active_order),
        "backlog_order": list(plan.backlog_order),
    }


def make_handler(
    completer: Completer, *, model_id: str | None = None, checkpoint: Checkpoint | None = None
) -> Handler:
    """The handler of the job that plans the interview of a trip.

    The job names the revision it was made for in ``job.revision``; its
    payload may name the steps already spent and the heroes chosen so far --
    what a replan (PR-11) hands over, validated here before anything is
    sent, default none and zero. Nothing is asked of the model when the trip
    already has an accepted plan for the grouping it holds now under the
    versions in force. The paid call is made outside any transaction; the
    answer is committed with the revision in force, or discarded with 409
    when the revision moved on. When the attempt fails, the reason is kept
    for the trip and the error goes on to the runner -- a conflict, a pause
    or a wait keeps no failure: the error goes on all the same, and what it
    means for the job is the runner's.

    The logical call is asked inside the gateway's ``response_format`` frame
    for bare JSON (``JSON_OUTPUT``; the live probe of 2026-12-09): the
    provider answers fenced Markdown without it, and the parser refuses what
    it cannot read.

    ``checkpoint`` (``jobs.services.checkpoint``) is what keeps the answer of
    the call with the job the moment it is paid, before the plan is
    committed: an answer this job paid for on an earlier attempt is read from
    ``job.result`` and committed -- one prompt of one job is paid for once
    (PR-07's note (c)). A stored entry that cannot be read again is not kept:
    the call is asked again, and the answer then written takes its place
    (W4). A test that runs the handler against a stand-in job gives none.

    Without a model given, the setting ``RUNWARE_MODEL_L3`` must name one:
    a blank setting is refused here, when the handler is made -- at the start
    of the worker, before any job, since a failed attempt could not honestly
    name a model that was never configured. An explicitly blank id given here
    is refused too, whatever the setting says: a blank is no model.
    """
    if model_id is not None and not str(model_id).strip():
        raise ValueError("the model id of the plan is blank")
    if model_id is None:
        l3.configured_model()

    def plan(job: Job) -> Mapping[str, Any]:
        trip = job.trip
        if connection.in_atomic_block:
            # The paid call is made outside any transaction: entered from
            # inside one, the reads of the revision in force would hold the
            # row lock of the trip across the call (spec/01). Refused here,
            # before anything is read, whoever entered the handler -- as L1
            # and L2 refuse their own.
            raise RuntimeError(
                "a call of L3 is paid for outside any transaction; the handler was "
                "entered inside one"
            )
        versions = planning.versions_in_force(model_id)
        # The payload is validated before anything is written: a refused
        # payload is the caller's mistake, and no failure row is kept for it.
        # Its message carries none of the payload's text; the names travel in
        # the details.
        steps, heroes = _payload_of(job)
        # A deleted or moved-on trip is refused before the payload is judged
        # against it: nothing of this refusal is written either.
        revision = trips.revision_in_force(trip, expected_revision=job.revision)
        limits = trips.limits_of(trip)
        if steps > limits.max_system_steps:
            raise ApiError(
                "invalid_input",
                f"spent_steps is within the budget of the trip ({limits.max_system_steps} steps).",
                errors.UNPROCESSABLE,
                {"spent_steps": steps},
            )
        ready = {
            analysis.asset_ref_of(asset) for asset in analysis.active_assets(trip)
        }  # the same read the snapshot makes
        unknown = [hero for hero in heroes if hero not in ready]
        if unknown:
            raise ApiError(
                "invalid_input",
                "selected_heroes names photos of this trip; the ones that are not "
                "travel in the details.",
                errors.UNPROCESSABLE,
                {"selected_heroes": unknown},
            )
        identity, calls = None, []
        # What this job paid for on an earlier attempt: the answer of the one
        # call is kept under the key of its exact prompt. An entry that cannot
        # be read again is not kept: the call is asked again, and the answer
        # then written takes its place on the checkpoint -- a prompt the job
        # paid for is never lost to a damaged entry (W4, as L2 keeps its own).
        asked: dict[str, Answer] = {}
        stored = (job.result or {}).get(ANSWERS_KEY) or {}
        if not isinstance(stored, Mapping):
            stored = {}
        for key, kept in stored.items():
            try:
                if not isinstance(kept, Mapping) or not isinstance(kept.get("data"), Mapping):
                    raise ValueError("the answer kept is not one object")
                asked[key] = Answer(
                    data=kept["data"],
                    model_call_id=uuid.UUID(kept["model_call_id"]),
                    usage=kept.get("usage") or {},
                    cost_usd=None,
                )
            except (AttributeError, KeyError, TypeError, ValueError):
                pass
        try:
            with transaction.atomic():
                # The reuse block begins with the row lock of the revision: a
                # trip that was deleted or moved on while this job waited is
                # refused here, before any reuse or call.
                revision = trips.revision_in_force(trip, expected_revision=job.revision)
                # The barriers of L1 and L2: every active photo analysed, and
                # the photos grouped as they are now -- or 409 and no call.
                found = planning.snapshot(
                    trip, grouping.versions_in_force(), spent_steps=steps, selected_heroes=heroes
                )
                again = planning.find_accepted(
                    trip,
                    input_hash=found.input_hash(),
                    prompt_version=versions.prompt_version,
                    config_version=versions.config_version,
                )
                if again is not None and planning.stale_cause(trip, again) is None:
                    # The plan that stands is in force: the trip leaves
                    # planning_interview on the reuse path too. A plan that is
                    # out of force is replaced, never reused -- the run goes
                    # on to the call below, and the writer computes the
                    # replacement under its lock.
                    planning.complete(trip)
                    return _result(again, True)
            call = found.call()
            # What was sent is kept under the identity a plan of it would
            # carry: the grouping, the scope and the language.
            identity = l3.input_hash(call.context)
            # One call, within the budget of one call (spec/01): the rungs of
            # the compaction run before anything is sent, and what even the
            # last rung leaves over is refused here -- nothing is paid for an
            # input no plan can be asked for. How far the rungs went, and the
            # three sizes, are kept with the plan (spec/07: nothing is
            # silently truncated).
            carried = l3.within_budget(call.context)
            # What the call was shown is what was sent to it: a rung drops
            # whole items, and an answer that names one of them is refused
            # as ungrounded, not stored.
            call = replace(
                call,
                context=carried.context,
                shown=l3.shown_of(
                    carried.context, assets=call.shown.assets, memories=call.shown.memories
                ),
            )
            # The one call, under the key of its exact prompt and the versions it is
            # made under: what an earlier attempt of this job paid for is never
            # paid again. The answer is kept with the job the moment it is
            # paid, before the plan is committed -- a run that lost the commit
            # after it paid asks nothing again (M2, as L2 keeps a chunk it
            # paid for; PR-07's note (c)).
            prompt = l3.build_prompt(call)
            key = _prompt_key(prompt, versions)

            def paid(answer: Answer, key: str) -> Answer:
                # One prompt of one job is paid for once: asked here, kept with
                # the job before the commit.
                asked[key] = answer
                if checkpoint is not None:
                    checkpoint(job, {ANSWERS_KEY: _kept_answers(asked)})
                return answer

            answer = asked.get(key)
            if answer is not None:
                # Reused: this job asked this exact prompt already, and its
                # answer is what was stored -- never a second paid call.
                calls.append(answer.model_call_id)
            else:

                def still_held(job: Job) -> None:
                    # Run by the completer before every attempt, the repair
                    # included: the same read the call is opened with, so that
                    # a trip edited while a refused attempt was on its way
                    # pays for no repair (M1, as the base's L1 and L2 hold
                    # their own).
                    trips.revision_in_force(trip, expected_revision=job.revision)

                # The gateway's own frame for the output format, as L1 and L2
                # ask their own: every attempt of this logical call -- the
                # repair included -- asks for bare JSON.
                with response_format(JSON_OUTPUT):
                    answer = paid(
                        completer(
                            prompt,
                            trip=trip,
                            job=job,
                            schema=l3.SCHEMA,
                            validate=make_validator(trip, revision.number, call.shown),
                            still_held=still_held,
                        ),
                        key,
                    )
                calls.append(answer.model_call_id)
            applied = planning.apply(
                trip,
                answer.data,
                model_call_ids=calls,
                model_id=versions.model_id,
                prompt_version=versions.prompt_version,
                config_version=versions.config_version,
                expected_revision=job.revision,
                spent_steps=steps,
                selected_heroes=heroes,
                compaction={
                    "rung": carried.rung,
                    "whole_bytes": carried.whole_bytes,
                    "sent_bytes": carried.sent_bytes,
                    "budget_bytes": carried.budget_bytes,
                },
            )
            return _result(applied.plan, applied.reused)
        except Exception as error:
            # Kept for the trip, then handed on: what it means for the job --
            # paused, failed, terminal -- is the runner's decision.
            _keep_failure(
                trip,
                versions,
                error,
                input_hash=identity,
                model_call_ids=calls,
                expected_revision=job.revision,
            )
            raise

    return plan


def _prompt_key(prompt, versions: l3.Versions) -> str:
    """What names one exact prompt of one job under one set of versions: the
    hash of the whole prompt -- system, selector and data message -- bound to
    the model, the prompt version and the configuration the call is made
    under. The same bytes under other versions are another question: what
    another attempt kept for them is not kept here, and the plan is never
    stamped with one model over an answer another gave (W3, as L2 binds its
    own checkpoint)."""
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
    """The answer of the job's paid call, as the checkpoint keeps it: the
    answer as it was accepted, the call that gave it, and what the provider
    counted for it."""
    return {
        key: {
            "data": answer.data,
            "model_call_id": str(answer.model_call_id),
            "usage": dict(answer.usage or {}),
        }
        for key, answer in asked.items()
    }


def register(
    registry,
    completer: Completer,
    *,
    model_id: str | None = None,
    checkpoint: Checkpoint | None = None,
) -> None:
    """Make the handler of L3 the one the runner runs for ``l3``.

    The registry of the runner is given, never imported -- a layer never
    imports the runner. The interview app calls this from its ``ready`` with
    ``jobs.registry``, the completer of the mode and the runner's own
    checkpoint service (``jobs.services.checkpoint``), and a test passes a
    stand-in for either. Without a model id given, the model each job names
    is the one configured then; the app resolves ``RUNWARE_MODEL_L3`` here
    and hands it in, so a blank setting ends the start. At this head L3 runs
    on L2's model: the settings name ``deepseek:v4@flash`` for both.
    """
    registry.register(OPERATION, make_handler(completer, model_id=model_id, checkpoint=checkpoint))


__all__ = [
    "ANSWERS_KEY",
    "JSON_OUTPUT",
    "MAX_KEPT_PROBLEMS",
    "MAX_REPAIR_PROBLEMS",
    "OPERATION",
    "failure_of",
    "make_handler",
    "make_validator",
    "register",
]
