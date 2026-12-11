"""The dispatch of what an extraction of L4 proposed (PR-14).

An extraction keeps the action the model proposed and the fallbacks to take
instead (PR-13); nothing executes them until the interview asks for what
comes next. This module is that execution: called in the transaction that
holds the locks of the trip and of the session (``interview.services``), it
takes at most one item of one extraction, the action first and then its
fallbacks in their order, and records what it did -- and what it refused, and
why -- on a row of its own (``interview.models.Dispatch``), so that whatever
asks again gets the same answer.

Every action is validated before anything is written: the target exists and
belongs to the trip and is in force, the state allows the action, and the
budget of the revision admits it (``interview.services.admits``, asked under
the lock, so two turns cannot pass the caps together). What no code can judge
is not judged: whether a branch's goal is worth asking about is the model's
proposal, and the rules here check only what a rule can check -- that a
branch names a memory parent and a goal of its own (spec/01), not merely
another detail of one it has.

The actions and what executing one does:

* ``continue_funnel`` -- the walk goes on; the dispatch records it.
* ``skip_stage`` -- the prompt that waits is passed over for good, as a
  prompt of a re-plan is; the walk goes on at the stage that followed it, and
  no step is given back (the prompt was displayed, and a prompt that was
  shown counts as shown).
* ``invite_story`` and ``clarify_memory`` -- a prompt of the interview's own
  (``interview.models.Invite``), displayed once, counted once, answered with
  words as every voluntary text is. An invitation takes no step of the extra
  budget; a clarification takes one, and counts against the clarifications.
* ``switch_funnel`` -- the next funnel of the walk is the one the action
  named, instead of the plan's next.
* ``close_topic`` -- the unstarted funnels of the topic are passed over from
  now on.
* ``create_funnel`` -- a branch: the counters are reserved here, in this
  transaction (branches, depth, extra steps, and global steps), then the
  reservation transfers to the funnel at its boundary. The targeted call of L3 is asked for the
  branch's funnel. It takes the next turn of the session; until its call has
  answered, ``interaction`` says so (409 ``branch_pending``) rather than
  walking past it. A funnel of a branch that already holds interactions is
  never started again: the plan answered the ask with a funnel the person
  was asked about once, and the branch gives up instead (``already_started``).
* ``finish_interview`` -- the interview ends here, with everything that was
  answered; a prompt that waited is stale for good.

A stop is checked before anything of this is done, the way a stop is checked
before anything else is answered or shown: what waited is invalidated, and
what the extraction of words given while the session was stopped proposes is
refused (``after_stop``) -- the words themselves are stored, and nothing of
the interview is reopened for them.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import uuid
from typing import Any

from django.db import transaction
from django.db.models import Q

from travelbook.core.errors import CONFLICT, ApiError
from travelbook.core.refs import REF_MAX_LENGTH, Ref, resolve
from travelbook.interview import bridge, rules
from travelbook.interview.models import Answer, Dispatch, Invite, Session
from travelbook.jobs import services as jobs
from travelbook.trips import services as trips

BRANCH = Dispatch.Kind.CREATE_FUNNEL
SWITCH = Dispatch.Kind.SWITCH_FUNNEL
CLOSE = Dispatch.Kind.CLOSE_TOPIC
SKIP = Dispatch.Kind.SKIP_STAGE
INVITES = frozenset({Dispatch.Kind.INVITE_STORY, Dispatch.Kind.CLARIFY_MEMORY})

# The steps a branch is reserved out of the budgets of the session: its four
# stages, as every funnel of the plan (spec/01; the stages that turn out not
# to apply are released when the branch ends, as theirs are).
STEPS = bridge.l3.STEPS_PER_FUNNEL

WAITING, DONE = Dispatch.State.values

# The one predicate of "an action that took effect": the interview took an
# item of the extraction -- the row carries a position -- and nothing has
# taken the effect away. Every reader of the rows filters with it: a refused
# action (no position) and one a stop took away change nothing.
TOOK_EFFECT = Q(position__isnull=False, invalidated=False)

# What ``interaction`` answers while a branch holds the turn and its call has
# not come back yet: a waiting state, as the barriers of the plan are (PR-12
# turns them into a waiting screen).
BRANCH_PENDING = "branch_pending"
BRANCH_PENDING_MESSAGE = (
    "The interview is asking about something new. Take the current screen again."
)

# What an invitation says when the action named no question of its own. A
# fixed sentence in the language of the trip, not a judgement of anything.
INVITE_TEXT = {
    "en": "Tell a story of your own, if you like.",
    "ru": "Расскажите свою историю, если захочется.",
}
INVITE_LABEL = {"en": "An invitation", "ru": "Приглашение"}
CLARIFY_LABEL = {"en": "A clarification", "ru": "Уточнение"}


def _services():
    """The session's own services. Imported here: ``interview.services`` reads
    this module when it loads, and the walk of a session is what the dispatch
    starts a branch funnel with."""
    from travelbook.interview import services

    return services


def _in(trip, words: dict[str, str]) -> str:
    return words["ru"] if trip.language == "ru" else words["en"]


def _canonical(document: Any) -> str:
    return json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


# --- What holds the turn -------------------------------------------------------


def turn_holder(session: Session) -> Dispatch | None:
    """The dispatch whose effect is still to be taken: it holds the next turn
    of the session -- an invitation waiting for a moment with nothing else
    shown, or a branch whose funnel is being made. None when the walk may
    take the turn."""
    if session is None or session.pk is None:
        return None
    return (
        session.dispatches.filter(TOOK_EFFECT, state=WAITING).order_by("-created_at", "-pk").first()
    )


def waiting_branch_steps(session: Session) -> int:
    """Global steps reserved by admitted branches that have not started.

    The dispatch is the reservation until it becomes DONE under the lock
    that starts its funnel. A released or consumed row reserves nothing.
    """
    if session.pk is None:
        return 0
    return sum(
        session.dispatches.filter(TOOK_EFFECT, kind=BRANCH, state=WAITING).values_list(
            "extra", flat=True
        )
    )


def replaced_local_ids(session: Session, plan) -> set[str]:
    """Roots removed from THIS plan by valid replacement dispatches.

    The exact FK identifies the root; a later plan can reuse its local id.
    A failed or canceled waiting branch restores the root by invalidation.
    These are prospective slots, never charges to the actual counters.
    """
    return set(
        session.dispatches.filter(TOOK_EFFECT, kind=BRANCH, replaced_funnel__plan=plan).values_list(
            "replaced_funnel__local_id", flat=True
        )
    )


def closed_topic_refs(session: Session) -> set[str]:
    """The references of the topics an action closed: the walk passes the
    unstarted funnels of those topics over from now on."""
    return {
        dispatch.target_ref
        for dispatch in session.dispatches.filter(TOOK_EFFECT, kind=CLOSE)
        if dispatch.target_ref
    }


def branch_of_funnel(funnel_id) -> Dispatch | None:
    """The branch a funnel was planned for -- the one that took effect, newest
    first: a re-ask that took no effect is not it (the lows round). None for
    any funnel of the plan. Asked when a funnel ends, to give what a branch
    reserved for the stages that were never shown back."""
    return (
        Dispatch.objects.filter(TOOK_EFFECT, kind=BRANCH, funnel_id=funnel_id)
        .order_by("-created_at", "-pk")
        .first()
    )


def _unstarted_switches(session: Session):
    """Accepted switches whose exact target has not been displayed."""
    for dispatch in session.dispatches.filter(TOOK_EFFECT, kind=SWITCH, state=DONE).order_by(
        "-created_at", "-pk"
    ):
        if dispatch.funnel_id is not None and not dispatch.funnel.interactions.exists():
            yield dispatch


def pending_switch(trip, revision, session: Session, plan) -> Dispatch | None:
    """Revalidate the selected switch before walking or declaring exhaustion.

    A switch is bound to the exact root, not a local name reused by a replan.
    Refusals take ordered fallbacks; a new waiting holder takes the next turn.
    """
    while session.status == Session.Status.OPEN:
        holder = next(_unstarted_switches(session), None)
        if holder is None:
            return None
        # Older deferred switches must never resurface, including rows made
        # before this rule was installed.
        for older in _unstarted_switches(session):
            if older.pk != holder.pk:
                _refuse_effect(older, "superseded")
        # Execution validates the stored FK itself. Never resolve a deferred
        # command's local name in the replacement plan.
        if _given_during_a_stop(session, holder.extraction):
            problem = ApiError("after_stop", "", CONFLICT)
        elif holder.revision_id != revision.pk:
            problem = ApiError("unknown_target", "", CONFLICT)
        else:
            problem = _switch_funnel_problem(session, plan, holder.funnel)
        if problem is None:
            return holder
        code = problem.code
        fallback = refuse_switch(trip, revision, session, plan, holder, code)
        if fallback is not None and fallback.state == WAITING:
            return None
    return None


def refuse_switch(trip, revision, session, plan, holder, code):
    """Release a deferred switch that cannot execute at the funnel boundary."""
    return _release_and_fall_back(trip, revision, session, plan, holder, code, pending=None)


def branch_funnel(holder: Dispatch, trip):
    """The funnel the branch's targeted call planned, once it is there; None
    while the call is on its way. Read through the plan's own query, never
    guessed from what the job says alone."""
    if holder.funnel_id is not None:
        return holder.funnel
    result = holder.job.result if holder.job_id is not None else {}
    if not isinstance(result, dict):
        return None
    plan_id, local = result.get("plan_id"), result.get("funnel_local_id")
    if not isinstance(plan_id, str) or not isinstance(local, str):
        return None
    try:
        plan_id = uuid.UUID(plan_id)
    except ValueError:
        return None
    funnel = bridge.planning.branch_funnel(trip, plan_id, local)
    if funnel is not None:
        holder.funnel = funnel
        holder.save(update_fields=["funnel", "updated_at"])
    return funnel


# --- The turn of the session -----------------------------------------------------


def take_turn(trip, revision, limits, session: Session, plan, *, pending) -> dict | None:
    """The moment between what is shown and what comes next, inside the
    transaction that holds the locks: dispatch the oldest extraction that was
    never taken, take the effect that waits, display an invitation whose
    moment has come, and start the branch whose funnel has been made.

    Answers the document of an invitation it displayed, or None. When a
    branch holds the turn and its call is still on its way, None comes back
    and the branch is the holder (``turn_holder``): ``interaction`` answers
    409 ``branch_pending`` -- the session waits for the branch rather than
    walking past it, and the screen asks again.
    """
    if session is None:
        return None
    holder = _release_dead_branches(trip, revision, session, plan, pending=pending)
    if holder is None:
        holder = turn_holder(session)
    if holder is None:
        extraction = _oldest_undispatched(session)
        if extraction is not None:
            holder = _dispatch(trip, revision, limits, session, plan, extraction, pending=pending)
            # The row is the trace, not the turn: when no item of the
            # extraction was allowed here, the walk goes on at once.
            if holder is not None and holder.position is None:
                holder = None
    return take_holder(trip, revision, limits, session, plan, holder)


def take_holder(trip, revision, limits, session, plan, holder):
    """Execute the chosen holder, including a fallback, before another extraction."""
    if holder is None or holder.invalidated or session.status != Session.Status.OPEN:
        return None
    # A fallback may have skipped the pending stage or ended the interview.
    pending = _services()._pending(session)
    if (holder.kind in INVITES or holder.kind == BRANCH) and _given_during_a_stop(
        session, holder.extraction
    ):
        return _fall_back_at_turn(trip, revision, limits, session, plan, holder, "after_stop")
    if holder.kind == BRANCH:
        if pending is not None and session.plan_id == plan.id:
            return None  # the prompt that waits is answered first
        # A gap between prompts is not a funnel boundary. Let the current
        # funnel spend its own reservation before the branch takes the turn.
        services = _services()
        if session.funnel_id is not None and session.plan_id == plan.id:
            found = services._prompt_from(
                session.funnel, session.stage, services._chosen(session, session.funnel)
            )
            if found is not None:
                return None
            services._end_funnel(session)
            session.save()
        return _branch_turn(trip, revision, limits, session, plan, holder)
    if holder.kind in INVITES:
        if pending is not None:
            return None  # the invitation waits for a moment with nothing shown
        return _display(trip, revision, limits, session, plan, holder)
    return None


def _oldest_undispatched(session: Session):
    """The oldest applied extraction the interview has not taken yet."""
    taken = set(session.dispatches.values_list("extraction_id", flat=True))
    for extraction in bridge.l4.applied_extractions(session.trip):
        if extraction.pk not in taken:
            return extraction
    return None


def _dispatch(
    trip, revision, limits, session: Session, plan, extraction, *, pending
) -> Dispatch | None:
    """Take the first item of the extraction that is allowed here: the action,
    then its fallbacks in their order. Every refusal is kept on the row --
    the trace of what the interview did with what the extraction proposed."""
    items = [extraction.action, *extraction.fallback_actions]
    given = extraction.action if isinstance(extraction.action, dict) else {}
    primary = given.get("type")
    refusals: list[dict] = []
    after_stop = _given_during_a_stop(session, extraction)
    for index, item in enumerate(items):
        kind = item.get("type") if isinstance(item, dict) else None
        named = {"index": index, "type": kind if isinstance(kind, str) else None}
        if kind not in Dispatch.Kind.values:
            refusals.append({**named, "code": "unknown_action"})
            continue
        if after_stop:
            refusals.append({**named, "code": "after_stop"})
            continue
        taken = _take(
            trip,
            revision,
            limits,
            session,
            plan,
            item,
            kind,
            pending=pending,
            extraction=extraction,
        )
        if isinstance(taken, ApiError):
            refusals.append({**named, "code": taken.code})
            continue
        state, fields = taken
        return Dispatch.objects.create(
            trip=trip,
            revision=revision,
            session=session,
            extraction=extraction,
            position=index,
            kind=kind,
            action=dict(item),
            target_ref=_target_of(item),
            state=state,
            refusals=refusals,
            **fields,
        )
    # Nothing was allowed here: the walk goes on as the plan has it, and the
    # trace says why every item was refused.
    return Dispatch.objects.create(
        trip=trip,
        revision=revision,
        session=session,
        extraction=extraction,
        position=None,
        kind=primary if primary in Dispatch.Kind.values else Dispatch.Kind.CONTINUE_FUNNEL,
        action=given if isinstance(given, dict) else {},
        state=DONE,
        refusals=refusals,
    )


def _target_of(item: dict) -> str:
    target = item.get("target_ref")
    return target if isinstance(target, str) else ""


# --- One item of one extraction ---------------------------------------------------


# The L4 envelope always carries the optional fields, with null for fields
# not used by an action. A non-null field must belong to that action.
_ACTION_FIELDS = {
    Dispatch.Kind.CONTINUE_FUNNEL: {"target_ref"},
    Dispatch.Kind.SKIP_STAGE: {"target_ref"},
    Dispatch.Kind.INVITE_STORY: {"target_ref", "question"},
    Dispatch.Kind.CLARIFY_MEMORY: {"target_ref", "question"},
    Dispatch.Kind.SWITCH_FUNNEL: {"target_ref"},
    BRANCH: {"target_ref", "parent_memory_ref", "new_goal", "replace_unstarted_funnel_ref"},
    CLOSE: {"target_ref"},
    Dispatch.Kind.FINISH_INTERVIEW: set(),
}
_OPTIONAL_FIELDS = {
    "target_ref",
    "parent_memory_ref",
    "new_goal",
    "question",
    "replace_unstarted_funnel_ref",
}


def _candidate_problem(item: dict, kind: str) -> ApiError | None:
    target = item.get("target_ref")
    if target is not None:
        if not isinstance(target, str) or len(target) > REF_MAX_LENGTH:
            return ApiError("unknown_target", "", CONFLICT)
        try:
            Ref.parse(target)
        except ValueError:
            return ApiError("unknown_target", "", CONFLICT)
        if "target_ref" not in _ACTION_FIELDS[kind]:
            # Finishing is untargeted, including when a reference happens to
            # name a real record of this trip.
            return ApiError("unknown_target", "", CONFLICT)
    if set(item) != _OPTIONAL_FIELDS | {"type", "reason"} or any(
        item.get(field) is not None for field in _OPTIONAL_FIELDS - _ACTION_FIELDS[kind]
    ):
        return ApiError("invalid_action", "Fields do not belong to this action.", CONFLICT)
    problem = rules.action_text_problem(item["reason"], rules.ACTION_QUESTION_MAX_LENGTH)
    if problem is not None:
        return ApiError("invalid_text", problem, CONFLICT)
    return None


def _take(
    trip, revision, limits, session: Session, plan, item: dict, kind: str, *, pending, extraction
) -> tuple[str, dict] | ApiError:
    """Validate one item and take its effect: ``(state, fields of the row)``.
    ``ApiError`` is a refusal; only its code is kept, never its words."""
    problem = _candidate_problem(item, kind)
    if problem is not None:
        return problem
    target = _target_of(item)
    if kind == Dispatch.Kind.FINISH_INTERVIEW:
        _finish(session)
        return DONE, {}
    if kind == Dispatch.Kind.CONTINUE_FUNNEL:
        if not _funnel_of(session, plan, target):
            return ApiError("unknown_target", "", CONFLICT)
        return DONE, {}
    if kind == Dispatch.Kind.CLOSE_TOPIC:
        if not _topic_in_force(trip, revision, target):
            return ApiError("unknown_target", "", CONFLICT)
        return DONE, {}
    if kind == Dispatch.Kind.SWITCH_FUNNEL:
        return _switch(session, plan, target)
    if kind == Dispatch.Kind.SKIP_STAGE:
        return _skip(session, target)
    if kind == Dispatch.Kind.INVITE_STORY:
        return _invite(session, plan, item, pending=pending)
    if kind == Dispatch.Kind.CLARIFY_MEMORY:
        return _clarify(trip, revision, limits, session, item, pending=pending)
    if kind == BRANCH:
        return _branch(trip, revision, limits, session, plan, item, extraction)
    return ApiError("unknown_action", "", CONFLICT)  # cannot happen: Kind is the eight


def _finish(session: Session) -> None:
    """The interview ends here: a prompt that waited is stale for good, the
    stages reserved and never shown are released, and everything that was
    answered stays."""
    for stale in session.interactions.filter(pending=True):
        stale.pending = False
        stale.save(update_fields=["pending"])
    for holder in session.dispatches.filter(TOOK_EFFECT, kind=BRANCH, state=WAITING):
        _release_branch(holder, session, "finished")
    for holder in _unstarted_switches(session):
        _refuse_effect(holder, "finished")
    _services()._end_funnel(session)
    session.status = Session.Status.FINISHED
    session.save()


def _funnel_of(session: Session, plan, target: str):
    """The funnel a target names: one of the session's own (a funnel of a
    branch that took effect) by its local id first -- a branch's funnel keeps
    its name even when a plan of the whole trip later takes the same one
    (PR-14) --, or of the plan in force. None for anything else."""
    if not target:
        return None
    try:
        ref = Ref.parse(target)
    except ValueError:
        return None
    if ref.kind != "funnel":
        return None
    branch = (
        session.dispatches.filter(TOOK_EFFECT, kind=BRANCH, funnel__local_id=ref.id)
        .order_by("-created_at", "-pk")
        .first()
    )
    if branch is not None:
        return branch.funnel
    return plan.funnels.filter(local_id=ref.id).first()


def _topic_in_force(trip, revision, target: str) -> bool:
    """Whether the target names a topic of the trip that still stands."""
    if not target:
        return False
    try:
        ref = Ref.parse(target)
    except ValueError:
        return False
    return ref.kind == "topic" and resolve(trip.id, ref, revision=revision.number).ok


def _switch(session: Session, plan, target: str) -> tuple[str, dict] | ApiError:
    taken = _switch_target(session, plan, target)
    if not isinstance(taken, ApiError):
        for older in _unstarted_switches(session):
            _refuse_effect(older, "superseded")
    return taken


def _switch_target(session: Session, plan, target: str) -> tuple[str, dict] | ApiError:
    """A switch to a funnel the session has not reached. It takes its funnel
    from the plan in force, never from a branch that shares the local id (the
    lows round): a switch meant for the plan's funnel must not be refused for
    a branch that started, and must not walk a branch's funnel for the plan's
    name -- that would release steps this walk never reserved. The funnel has
    to exist in the plan in force, was never displayed, is not in the way of
    what a branch replaced or a close removed, and shows something when it is
    reached."""
    if not target:
        return ApiError("unknown_target", "", CONFLICT)
    try:
        ref = Ref.parse(target)
    except ValueError:
        return ApiError("unknown_target", "", CONFLICT)
    if ref.kind != "funnel":
        return ApiError("unknown_target", "", CONFLICT)
    funnel = plan.funnels.filter(local_id=ref.id).first()
    problem = _switch_funnel_problem(session, plan, funnel)
    if problem is not None:
        return problem
    return DONE, {"funnel": funnel}


def _switch_funnel_problem(session: Session, plan, funnel) -> ApiError | None:
    """The same exact-root eligibility check at admission and execution."""
    if (
        funnel is None
        or funnel.plan_id != plan.pk
        or funnel.local_id not in (*plan.active_order, *plan.backlog_order)
    ):
        return ApiError("unknown_target", "", CONFLICT)
    if funnel.interactions.exists() or (
        session.funnel_id is not None and session.funnel_id == funnel.pk
    ):
        return ApiError("already_started", "", CONFLICT)
    if funnel.local_id in replaced_local_ids(
        session, plan
    ) or funnel.scope_ref in closed_topic_refs(session):
        return ApiError("unknown_target", "", CONFLICT)
    if _services()._prompt_from(funnel, 1, ()) is None:
        return ApiError("shows_nothing", "", CONFLICT)
    return None


def _skip(session: Session, target: str) -> tuple[str, dict] | ApiError:
    """A stage is passed over: the prompt that waits is stale for good (as a
    prompt of a re-plan is), and the walk goes on at the stage that followed
    it. No step is given back: the prompt was displayed, and a prompt that was
    shown counts as shown (the steps that are released are the reserved ones
    that were never shown, as at a re-plan)."""
    current = _services()._pending(session)
    if (
        current is None
        or not target
        or session.funnel_id is None
        or current.funnel_id != session.funnel_id
    ):
        return ApiError("not_in_progress", "", CONFLICT)
    try:
        ref = Ref.parse(target)
    except ValueError:
        return ApiError("unknown_target", "", CONFLICT)
    if ref.kind != "funnel" or current.funnel.local_id != ref.id:
        return ApiError("unknown_target", "", CONFLICT)
    following = current.variant.next_stage
    if following is None:
        return ApiError("not_in_progress", "", CONFLICT)
    current.pending = False
    current.save(update_fields=["pending"])
    session.stage = following
    session.save()
    return DONE, {"funnel": current.funnel, "stage": current.stage.stage}


def _invite(session: Session, plan, item: dict, *, pending) -> tuple[str, dict] | ApiError:
    """An invitation to tell a story: displayed once, counted once, answered
    with words. It takes no step of the extra budget; the display counts
    against the global budget, as every displayed prompt does. The target it
    may name -- a topic, a memory, a funnel -- has to be one the trip has."""
    target = _target_of(item)
    if target:
        try:
            ref = Ref.parse(target)
        except ValueError:
            return ApiError("unknown_target", "", CONFLICT)
        if ref.kind not in ("topic", "memory", "funnel"):
            return ApiError("unknown_target", "", CONFLICT)
        if ref.kind == "funnel":
            if _funnel_of(session, plan, target) is None:
                return ApiError("unknown_target", "", CONFLICT)
        elif not resolve(session.trip_id, ref, revision=session.trip.current_revision).ok:
            return ApiError("unknown_target", "", CONFLICT)
    question = item.get("question")
    if question is not None:
        problem = rules.action_text_problem(question, rules.ACTION_QUESTION_MAX_LENGTH)
        if problem is not None:
            return ApiError("invalid_text", problem, CONFLICT)
    state = WAITING if pending is not None else DONE
    return state, {"extra": 0}


def _clarify(trip, revision, limits, session: Session, item: dict, *, pending):
    """A short question that clarifies a memory: it names the memory, it asks
    its own question, and it counts against the clarifications and the extra
    steps -- checked here, under the lock, with every counter at once."""
    target = _target_of(item)
    try:
        ref = Ref.parse(target) if target else None
    except ValueError:
        ref = None
    if (
        ref is None
        or ref.kind != "memory"
        or not resolve(trip.id, ref, revision=revision.number).ok
    ):
        return ApiError("unknown_target", "", CONFLICT)
    question = item.get("question")
    problem = rules.action_text_problem(question, rules.ACTION_QUESTION_MAX_LENGTH)
    if problem is not None:
        # Keep the existing missing-question verdict, but do not let
        # str.strip() disguise a prohibited whitespace character.
        missing = question is None or problem == "The text is empty."
        code = "no_question" if missing else "invalid_text"
        return ApiError(code, problem, CONFLICT)
    if not _services().admits(limits, session, steps=1, extra=1, clarifications=1):
        return ApiError("cap", "", CONFLICT)
    state = WAITING if pending is not None else DONE
    return state, {"extra": 0}


def _branch(trip, revision, limits, session: Session, plan, item: dict, extraction):
    """A branch: the memory parent and a goal of its own are what the
    specification asks a branch to name (spec/01); the depth comes from the
    funnel the boundary ended; and every counter the branch will spend is
    reserved here, in this transaction -- two turns cannot pass the caps
    together. The targeted call of L3 is asked for the branch's funnel; the
    session waits for it (409 ``branch_pending``) rather than walking past."""
    goal = item.get("new_goal")
    parent_ref = item.get("parent_memory_ref")
    problem = rules.action_text_problem(goal, rules.ACTION_GOAL_MAX_LENGTH)
    if problem is not None:
        code = "no_parent" if goal is None or problem == "The text is empty." else "invalid_text"
        return ApiError(code, problem, CONFLICT)
    if not isinstance(parent_ref, str):
        return ApiError("no_parent", "", CONFLICT)
    if len(parent_ref) > REF_MAX_LENGTH:
        return ApiError("unknown_target", "", CONFLICT)
    try:
        parent = Ref.parse(parent_ref)
    except ValueError:
        parent = None
    if (
        parent is None
        or parent.kind != "memory"
        or not resolve(trip.id, parent, revision=revision.number).ok
    ):
        return ApiError("unknown_target", "", CONFLICT)
    scope = _target_of(item)
    scope_ref = None
    if scope:
        try:
            parsed = Ref.parse(scope)
        except ValueError:
            parsed = None
        if (
            parsed is None
            or parsed.kind not in ("topic", "memory")
            or not resolve(trip.id, parsed, revision=revision.number).ok
        ):
            return ApiError("unknown_target", "", CONFLICT)
        scope_ref = scope
    replaced = item.get("replace_unstarted_funnel_ref")
    replaced_funnel = None
    if replaced is not None:
        if not isinstance(replaced, str) or len(replaced) > REF_MAX_LENGTH:
            return ApiError("unknown_target", "", CONFLICT)
        try:
            root = Ref.parse(replaced)
        except ValueError:
            root = None
        funnel = plan.funnels.filter(local_id=root.id if root else "").first()
        closed = closed_topic_refs(session)
        blocked = replaced_local_ids(session, plan) | {
            funnel.local_id for funnel in plan.funnels.filter(scope_ref__in=closed)
        }
        if (
            root is None
            or root.kind != "funnel"
            or funnel is None
            or funnel.local_id not in plan.active_order
            or funnel.interactions.exists()
            or session.funnel_id == funnel.pk
            or funnel.local_id in blocked
        ):
            return ApiError("unknown_target", "", CONFLICT)
        replaced_funnel = funnel
    depth = _depth_of(session, extraction)
    if not _services().admits(limits, session, steps=STEPS, branches=1, depth=depth, extra=STEPS):
        if depth > limits.max_branch_depth:
            return ApiError("too_deep", "", CONFLICT)
        return ApiError("cap", "", CONFLICT)
    scope_data = Ref.parse(scope_ref) if scope_ref else parent
    versions = bridge.planning.versions_in_force()
    heroes = list(session.answers.exclude(hero_ref="").values_list("hero_ref", flat=True))
    payload = {
        "scope": {"kind": scope_data.kind, "ref": str(scope_data)},
        "parent_memory_ref": str(parent),
        "new_goal": goal,
        "depth": depth,
        "spent_steps": session.steps_reserved + session.steps_displayed,
        "selected_heroes": heroes,
    }
    job, made = jobs.enqueue(
        trip,
        operation=bridge.l3_targeted.TARGETED_OPERATION,
        payload=payload,
        revision=revision.number,
        prompt_version=versions.prompt_version,
        config_version=versions.config_version,
    )
    if not made and job.status == "canceled":
        if _stop_released(session, job):
            # A stop canceled this job: nothing was concluded by it, and the ask
            # runs it once more, under the locks this transaction holds; the
            # branch waits for its answer, as at first.
            job = jobs.retry(trip, job.id)
        else:
            # A job canceled any other way keeps its verdict: the person's own
            # cancel through the jobs API (PR-05) writes the same row a stop's
            # cancel writes, and asking again would run what the person
            # stopped (the lows round).
            return ApiError("branch_failed", "", CONFLICT)
    elif not made:
        # The same call was asked before and the runner has ended it for good
        # -- a final failure, or a revision the trip left: its verdict
        # stands, and asking again would end the same way. The item is
        # refused on the trace, and no new attempt is made (third round).
        return ApiError("branch_failed", "", CONFLICT)
    session.branches_started += 1
    session.extra_steps_started += STEPS
    session.branch_depth = max(session.branch_depth, depth)
    session.save()
    return WAITING, {
        "depth": depth,
        "extra": STEPS,
        "job": job,
        "replaced_funnel": replaced_funnel,
    }


def _stop_released(session: Session, job) -> bool:
    """Whether the newest dispatch of this job in this session was given up by
    a stop: its trace carries ``after_stop`` at its own position -- the mark
    ``_release_branch`` writes when a stop takes a waiting branch away. Only
    the trace tells that cancel from any other: the jobs API's cancel (PR-05)
    writes the same status on the job row, and a job canceled any other way is
    never asked again (the lows round)."""
    dispatch = (
        Dispatch.objects.filter(session=session, job=job).order_by("-created_at", "-pk").first()
    )
    if dispatch is None:
        return False
    return any(
        refusal.get("code") == "after_stop" and refusal.get("index") == dispatch.position
        for refusal in dispatch.refusals
        if isinstance(refusal, dict)
    )


def _depth_of(session: Session, extraction) -> int:
    """The depth a branch would stand at, from the answers the extraction
    covers (spec/01: the depth follows the execution parent): the funnel the
    prompts those answers were given in, and the branch standing over it -- one
    below that branch's depth. A branch whose covered answers name no branch's
    funnel -- the plan's own funnels, words given besides every prompt --
    stands one deep."""
    named = [Ref.parse(ref).id for ref in extraction.answer_refs if isinstance(ref, str)]
    covered = (
        Answer.objects.filter(session=session, pk__in=named)
        .select_related("interaction__funnel")
        .order_by("-created_at", "-pk")
    )
    for answer in covered:
        if answer.interaction_id is None:
            continue  # words given besides any prompt
        parent = (
            session.dispatches.filter(
                TOOK_EFFECT, kind=BRANCH, funnel_id=answer.interaction.funnel_id
            )
            .order_by("-created_at", "-pk")
            .first()
        )
        if parent is not None:
            return parent.depth + 1
    return 1


def _given_during_a_stop(session: Session, extraction) -> bool:
    """An extraction loses all its actions if any covered answer predates
    the last stop or was given while stopped. Evidence remains untouched.
    Both stamps were written under the session lock, not inferred from clocks.
    """
    named = [ref for ref in extraction.answer_refs if isinstance(ref, str)]
    return (
        Answer.objects.filter(session=session, pk__in=[Ref.parse(ref).id for ref in named])
        .filter(Q(stop_generation__lt=session.stop_generation) | Q(given_while_stopped=True))
        .exists()
    )


# --- What a branch does at its turns -----------------------------------------------


def _branch_turn(trip, revision, limits, session: Session, plan, holder: Dispatch) -> dict | None:
    """The turn a branch holds: start its funnel when the targeted call has
    answered, let the session wait -- ``interaction`` answers 409
    ``branch_pending`` once what the branch reserved is safe -- and give the
    reservation back, with the next fallback taken, when the call cannot be
    made any more. None when the turn is still the branch's."""
    funnel = branch_funnel(holder, trip)
    if funnel is None:
        return None  # the call is on its way: the caller says what waiting is
    if funnel.interactions.exists():
        # The branch's funnel was started already: the plan answered a second,
        # identical ask with the funnel the person is walking or walked once,
        # and starting it once more would ask the same questions again. The
        # branch gives up, what it reserved is given back, and the next
        # fallback is taken (third round).
        return _fall_back_at_turn(trip, revision, limits, session, plan, holder, "already_started")
    services = _services()
    first = services._prompt_from(funnel, 1, ())
    if first is None:
        return _fall_back_at_turn(trip, revision, limits, session, plan, holder, "shows_nothing")
    # Transfer the reservation under the trip/session lock. The ordinary
    # start admission counts every OTHER waiting branch, not this one a
    # second time. Both writes live in one savepoint: a refused start restores
    # the waiting reservation before the fallback releases it.
    with transaction.atomic():
        services._follow(session, plan)
        holder.state = DONE
        holder.save(update_fields=["state", "updated_at"])
        shown = services.start_funnel(
            trip, revision, limits, session, plan, funnel, first, branch=True
        )
        if shown is None:
            transaction.set_rollback(True)
    if shown is None:
        session.refresh_from_db()
        holder.refresh_from_db()
        return _fall_back_at_turn(trip, revision, limits, session, plan, holder, "cap")
    return dict(shown.shown)


def _fall_back_at_turn(trip, revision, limits, session, plan, holder, code):
    pending = _services()._pending(session)
    next_holder = _release_and_fall_back(
        trip, revision, session, plan, holder, code, pending=pending
    )
    return take_holder(trip, revision, limits, session, plan, next_holder)


def _refuse_effect(holder: Dispatch, code: str) -> None:
    holder.invalidated = True
    holder.state = DONE
    holder.refusals = [
        *list(holder.refusals),
        {"index": holder.position, "type": holder.kind, "code": code},
    ]
    holder.save()


def _release_and_fall_back(
    trip, revision, session: Session, plan, holder: Dispatch, code: str, *, pending
) -> Dispatch | None:
    """Refuse the current effect once, then try the original extraction's
    remaining candidates. Only waiting branches own a reservation.
    """
    holder.refresh_from_db()
    if holder.invalidated or holder.position is None:
        return None
    if holder.kind == BRANCH:
        if not _release_branch(holder, session, code):
            return None
    else:
        _refuse_effect(holder, code)
    items = [holder.extraction.action, *holder.extraction.fallback_actions]
    refusals = list(holder.refusals)
    after_stop = _given_during_a_stop(session, holder.extraction)
    for index in range(holder.position + 1, len(items)):
        item = items[index]
        kind = item.get("type") if isinstance(item, dict) else None
        named = {"index": index, "type": kind if isinstance(kind, str) else None}
        if kind not in Dispatch.Kind.values:
            refusals.append({**named, "code": "unknown_action"})
            continue
        if after_stop:
            refusals.append({**named, "code": "after_stop"})
            continue
        limits = trips.limits_of(trip)
        taken = _take(
            trip,
            revision,
            limits,
            session,
            plan,
            item,
            kind,
            pending=pending,
            extraction=holder.extraction,
        )
        if isinstance(taken, ApiError):
            refusals.append({**named, "code": taken.code})
            continue
        state, fields = taken
        holder.position = index
        holder.kind = kind
        holder.action = dict(item)
        holder.target_ref = _target_of(item)
        # Invitations selected here still need their display. Keep a holder
        # for the fetch even when there is currently no prompt pending.
        holder.state = WAITING if kind in INVITES else state
        holder.refusals = refusals
        holder.extra = fields.get("extra", 0)
        holder.depth = fields.get("depth", 0)
        holder.funnel = fields.get("funnel")
        holder.replaced_funnel = fields.get("replaced_funnel")
        holder.stage = fields.get("stage")
        holder.job = fields.get("job")
        holder.invalidated = False
        holder.save()
        return holder
    holder.position = None
    holder.refusals = refusals
    holder.save()
    return None


def _release_branch(holder: Dispatch, session: Session, code: str) -> bool:
    """Give the counters a branch reserved back: the branch slot and its extra
    steps. The depth already reached stays: it is how deep the interview went,
    not how many branches it may still make. A stop, a call that cannot be
    made and a funnel that shows nothing all end here. An old instance
    of a dispatch cannot release a reservation that is already consumed
    or invalidated.
    """
    holder.refresh_from_db()
    if (
        holder.kind != BRANCH
        or holder.state != WAITING
        or holder.invalidated
        or holder.position is None
    ):
        return False
    if holder.job_id is not None:
        with contextlib.suppress(Exception):
            # The job may already be gone (a trip's jobs go with the trip);
            # the cancel is the person's own service, under the same locks. A
            # job the runner has ended for good is left its verdict: it is
            # never asked again, and an identical fallback is refused on the
            # trace (third round).
            job = holder.job
            if job is not None:
                job.refresh_from_db(fields=["status"])
                if job.status in ("queued", "running", "paused"):
                    jobs.cancel(session.trip, holder.job_id)
    session.branches_started = max(0, session.branches_started - 1)
    session.extra_steps_started = max(0, session.extra_steps_started - holder.extra)
    session.save()
    _refuse_effect(holder, code)
    return True


def _release_dead_branches(trip, revision, session: Session, plan, *, pending):
    """Release terminal branches and return the first fallback that took effect.
    A paused job or one with a scheduled retry still owns its reservation.
    A missing job or a success without a resolvable funnel has ended.
    """
    for holder in session.dispatches.filter(TOOK_EFFECT, kind=BRANCH, state=WAITING).order_by(
        "created_at", "pk"
    ):
        # A cached funnel records what was resolved, not whether the job
        # can still support this waiting reservation. Check the job first.
        job = holder.job
        if job is not None:
            job.refresh_from_db(fields=["status", "retry_after", "result"])
            if job.status in ("queued", "running", "paused"):
                continue
            if job.status == "failed" and job.retry_after is not None:
                continue
            if job.status == "succeeded" and branch_funnel(holder, trip) is not None:
                continue
        fallback = _release_and_fall_back(
            trip, revision, session, plan, holder, "branch_failed", pending=pending
        )
        if fallback is not None:
            return fallback
    return None


# --- What an invitation does at its turn ---------------------------------------------


def _display(trip, revision, limits, session: Session, plan, holder: Dispatch) -> dict | None:
    """Show the invitation or clarification the turn has come for: exactly
    what was shown is on the row, with its digest and its version; it counts
    once, here, against the counters it was admitted for. When the budget
    closed since it was proposed, the invitation is given up instead, and the
    trace says so."""
    services = _services()
    clarify = holder.kind == Dispatch.Kind.CLARIFY_MEMORY
    extra = 1 if clarify else 0
    if not services.admits(limits, session, steps=1, extra=extra, clarifications=extra):
        return _fall_back_at_turn(trip, revision, limits, session, plan, holder, "cap")
    ident = uuid.uuid4()
    remaining = services._remaining(plan, session, None)
    document = {
        "interaction_id": str(ident),
        "kind": "clarify" if clarify else "invite",
        "stage_label": _in(trip, CLARIFY_LABEL if clarify else INVITE_LABEL),
        "question": _question_of(holder),
        "options": [],
        "photos": [],
        "multiple": False,
        "free_text": True,
        "skip": None,
        "progress": {
            "answered": session.steps_displayed,
            "remaining": remaining,
            "stage": _in(trip, CLARIFY_LABEL if clarify else INVITE_LABEL),
        },
        "stopped": False,
        "story_open": True,
        "revision": trip.current_revision,
    }
    if clarify and holder.target_ref:
        document["about"] = {"memory_ref": holder.target_ref}
    digest = hashlib.sha256(_canonical(document).encode("utf-8")).hexdigest()
    version = int(digest[:14], 16) >> 3 or 1
    document["question_version"] = version
    Invite.objects.create(
        id=ident,
        trip=trip,
        revision=revision,
        session=session,
        dispatch=holder,
        kind=holder.kind,
        question=document["question"],
        digest=digest,
        question_version=version,
        shown=document,
    )
    session.steps_displayed += 1
    if clarify:
        session.extra_steps_started += 1
        session.clarifications_started += 1
    session.save()
    holder.state = DONE
    holder.save(update_fields=["state", "updated_at"])
    return document


def _question_of(holder: Dispatch) -> str:
    question = holder.action.get("question")
    if isinstance(question, str) and question.strip():
        return question
    return _in(holder.session.trip, INVITE_TEXT)


# --- What a stop takes away ----------------------------------------------------------


def invalidate_for_stop(session: Session) -> None:
    """A stop, before anything else is answered or shown: what the dispatch
    still held is taken away. A waiting invitation is never displayed; a
    branch that never started gives its reservation back and any open job
    is canceled. The stopped branch is not applied to the interview; a call
    already issued may have been paid for. What was displayed or started
    before the stop stays."""
    for holder in _unstarted_switches(session):
        _refuse_effect(holder, "after_stop")
    for holder in session.dispatches.filter(state=WAITING, invalidated=False):
        if holder.kind == BRANCH:
            _release_branch(holder, session, "after_stop")
        else:
            holder.invalidated = True
            holder.state = DONE
            holder.refusals = [
                *list(holder.refusals),
                {"index": holder.position, "type": holder.kind, "code": "after_stop"},
            ]
            holder.save()


def answer_linked(session: Session, answer: Answer) -> None:
    """The words the person gave are the answer of the invitation that still
    waits for them, if there is one: written with the moment, once."""
    invite = (
        session.invites.filter(answer__isnull=True).order_by("-created_at", "-pk").first()
        if session is not None and session.pk is not None
        else None
    )
    if invite is not None:
        invite.answer = answer
        invite.answered_at = answer.created_at
        invite.save(update_fields=["answer", "answered_at"])
