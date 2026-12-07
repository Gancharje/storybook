"""Bounded host actions for the immutable plan and adaptive execution.

Model proposals are data. The accepted L4 job calls dispatch under its final
CAS after extracting knowledge. A refusal never discards valid extraction.
"""

from django.db import transaction

from travelbook.interview import adaptive_prompt, branches
from travelbook.interview.models import AdaptiveDecision, BudgetLedger, Funnel, InterviewSession
from travelbook.trips import services as trips

ACTION_FIELDS = frozenset(
    {
        "type",
        "target_ref",
        "parent_memory_ref",
        "new_goal",
        "question",
        "reason",
        "replace_unstarted_funnel_ref",
    }
)


def order_for(session):
    """Keep the original plan immutable, even when execution order changes."""
    return list(
        session.plan.active_order if session.execution_order is None else session.execution_order
    )


def _current_root(session):
    order = order_for(session)
    if session.root_index >= len(order):
        return None
    ref = order[session.root_index]
    return Funnel.objects.filter(plan=session.plan, pk=ref.split(":", 1)[1]).first()


def _has_pending_question(session):
    return session.interactions.filter(displayed_at__isnull=False, answer__isnull=True).exists()


def _save_cursor(session, ledger):
    session.action_epoch += 1
    session.save(
        update_fields=[
            "action_epoch",
            "execution_order",
            "root_index",
            "stage_number",
            "closed_funnels",
            "finished",
            "stopped",
            "held_steps",
        ]
    )
    ledger.save(update_fields=["reserved_steps"])


def _close_current(session, ledger, root, *, release):
    if not 0 <= release <= ledger.reserved_steps:
        return "reservation_unavailable"
    ledger.reserved_steps -= release
    branches.consume(session, ledger, root, release)
    branches.complete_branch(session, ledger, root)
    session.closed_funnels.append(f"funnel:{root.pk}")
    session.root_index += 1
    session.stage_number = 1
    session.finished = session.root_index == len(order_for(session))
    _save_cursor(session, ledger)
    return "applied"


def _attempt(trip, session, ledger, action, *, job):
    if not isinstance(action, dict) or set(action) != ACTION_FIELDS:
        return "invalid_action"
    kind, target = action["type"], action["target_ref"]
    if branches.pending_for(session) and kind != "continue_funnel":
        return "branch_pending"
    if kind == "create_funnel":
        if _has_pending_question(session) or adaptive_prompt.active_for(session):
            return "question_already_displayed"
        return branches.reserve(trip, session, ledger, action, job)
    if kind in {"invite_story", "clarify_memory"}:
        if _has_pending_question(session) or adaptive_prompt.active_for(session):
            return "question_already_displayed"
        return adaptive_prompt.reserve(trip, session, ledger, action, job.pk)
    if kind not in {
        "continue_funnel",
        "skip_stage",
        "switch_funnel",
        "close_topic",
        "finish_interview",
    }:
        return "invalid_action"
    if any(
        action[key] is not None
        for key in ("parent_memory_ref", "new_goal", "question", "replace_unstarted_funnel_ref")
    ):
        return "unexpected_action_fields"
    root = _current_root(session)
    current_ref = f"funnel:{root.pk}" if root else None
    if kind == "continue_funnel":
        return "applied" if target in (None, current_ref) else "invalid_target"
    if _has_pending_question(session) or adaptive_prompt.active_for(session):
        return "question_already_displayed"
    if kind == "finish_interview":
        if target is not None:
            return "invalid_target"
        branches.finish_all(session, ledger)
        session.closed_funnels.extend(order_for(session)[session.root_index :])
        session.root_index = len(order_for(session))
        session.stage_number = 1
        session.finished = True
        session.stopped = True
        session.held_steps = 0
        ledger.reserved_steps = 0
        _save_cursor(session, ledger)
        trips.hold_interview(trip, revision=session.plan.revision.number)
        return "applied"
    if root is None or session.finished:
        return "no_current_funnel"
    if kind == "skip_stage":
        if target not in (None, current_ref):
            return "invalid_target"
        if ledger.reserved_steps < 1:
            return "reservation_unavailable"
        if session.stage_number == 4:
            return _close_current(session, ledger, root, release=1)
        ledger.reserved_steps -= 1
        branches.consume(session, ledger, root, 1)
        session.stage_number += 1
        _save_cursor(session, ledger)
        return "applied"
    if kind == "close_topic":
        if target not in (current_ref, root.scope_ref):
            return "invalid_target"
        return _close_current(session, ledger, root, release=5 - session.stage_number)
    # First slice: switch only between unstarted active roots. Never abandon
    # an in-progress funnel, or activate a backlog root without reservation.
    order = order_for(session)
    if target not in order[session.root_index :]:
        return "invalid_target"
    if session.stage_number != 1 or session.interactions.filter(funnel=root).exists():
        return "current_funnel_started"
    if session.interactions.filter(funnel_id=target.split(":", 1)[1]).exists():
        return "target_funnel_started"
    index = order.index(target)
    order[session.root_index], order[index] = order[index], order[session.root_index]
    session.execution_order = order
    _save_cursor(session, ledger)
    return "applied"


@transaction.atomic
def dispatch(job, proposals):
    """Execute at most one allowed primary/fallback action under revision lock."""
    trip = job.trip
    stamp = trips.revision_in_force(trip, expected_revision=job.revision)
    prior = AdaptiveDecision.objects.filter(job_id=job.pk).first()
    if prior is not None:
        return prior.result
    session = (
        InterviewSession.objects.select_for_update()
        .filter(pk=job.payload.get("session_id"), plan__trip=trip, plan__revision=stamp)
        .first()
    )
    if session is None:
        return {"outcome": "refused", "reason": "session_unavailable", "attempts": []}
    ledger = BudgetLedger.objects.select_for_update().get(session=session)
    epoch = job.payload.get("action_epoch")
    trip.refresh_from_db(fields=["phase"])
    result = {"outcome": "refused", "reason": "", "attempts": []}
    if session.stopped or trip.phase != "interviewing":
        result["reason"] = "stopped_or_closed"
    elif type(epoch) is not int or epoch != session.action_epoch:
        result["reason"] = "stale_action"
    elif job.operation != "l4" or job.config_version != session.plan.config_version:
        result["reason"] = "invalid_job"
    else:
        branches.waiting(trip, session, ledger)
        for index, action in enumerate([proposals["action"], *proposals["fallback_actions"]]):
            outcome = _attempt(trip, session, ledger, action, job=job)
            result["attempts"].append(
                {
                    "index": index,
                    "type": action.get("type") if isinstance(action, dict) else None,
                    "outcome": outcome,
                }
            )
            if outcome == "applied":
                result["outcome"] = "applied"
                result["reason"] = ""
                break
        if result["outcome"] != "applied":
            result["reason"] = "no_permitted_action"
    AdaptiveDecision.objects.create(
        session=session,
        job_id=job.pk,
        epoch=epoch if type(epoch) is int and epoch >= 0 else None,
        result=result,
    )
    return result
