"""Targeted L3 reservation and application; model calls outside database locks."""

import hashlib
import unicodedata

from django.db import transaction

from travelbook.contracts.problems import Problems
from travelbook.core.errors import conflict
from travelbook.core.refs import Ref
from travelbook.gateway.prompts import input_digest
from travelbook.gateway.services import accepted_provenance, text_context_limit
from travelbook.interview import planner
from travelbook.interview.models import (
    AdaptiveBranch,
    BudgetLedger,
    Funnel,
    InterviewSession,
    Stage,
    Variant,
)
from travelbook.jobs import services as jobs
from travelbook.jobs.interface import JobFailure, PreparedResult
from travelbook.knowledge import thematic
from travelbook.trips import limits
from travelbook.trips import services as trips

_COUNTERS = [
    "reserved_steps",
    "reserved_extra_steps",
    "spent_extra_steps",
    "reserved_branches",
    "started_branches",
]


def order_for(session):
    return list(
        session.plan.active_order if session.execution_order is None else session.execution_order
    )


def execution_parent(session):
    order = order_for(session)
    if not order:
        return ""
    index = min(session.root_index, len(order) - 1)
    if (
        0 < session.root_index < len(order)
        and session.stage_number == 1
        and not session.interactions.filter(funnel_id=Ref.parse(order[index]).id).exists()
    ):
        index -= 1
    return order[index]


def _branch_for(session, ref):
    if not ref:
        return None
    return session.adaptive_branches.filter(funnel_id=Ref.parse(ref).id).first()


def pending_for(session):
    return session.adaptive_branches.filter(state="pending").first()


def _replacement(session, ref):
    order = order_for(session)
    return (
        ref in session.plan.active_order
        and ref in order[session.root_index :]
        and ref not in session.closed_funnels
        and (ref != order[session.root_index] or session.stage_number == 1)
        and not session.interactions.filter(funnel_id=Ref.parse(ref).id).exists()
    )


def _request(trip, branch):
    context, request = planner.targeted_request(
        trip,
        revision=branch.session.plan.revision.number,
        memory_ref=branch.parent_memory_ref,
        remaining_steps=4,
        depth=branch.depth,
        goal=branch.goal,
    )
    if thematic.context_size(request) > text_context_limit(
        "l3", branch.session.plan.config_version
    ):
        raise JobFailure("invalid_contract")
    return context, request


def _key(branch, request):
    return hashlib.sha256(f"{branch.pk}:{input_digest(request)}".encode()).hexdigest()


def reserve(trip, session, ledger, action, job):
    parent = action["parent_memory_ref"]
    goal = action["new_goal"]
    replacement = action["replace_unstarted_funnel_ref"] or ""
    if (
        not isinstance(parent, str)
        or not isinstance(goal, str)
        or not goal.strip()
        or len(goal) > 500
        or any(unicodedata.category(char) in {"Cc", "Cs"} for char in goal)
        or action["target_ref"] not in (None, parent)
        or action["question"] is not None
    ):
        return "invalid_branch"
    if pending_for(session):
        return "branch_pending"
    budget = limits.load(session.plan.revision.limits)
    parent_ref = (
        job.payload["ref"]
        if job.payload.get("trigger") == "boundary"
        else job.payload.get("execution_parent_ref", execution_parent(session))
    )
    ancestor = _branch_for(session, parent_ref)
    depth = 1 if ancestor is None else ancestor.depth + 1
    if depth > budget.max_branch_depth:
        return "branch_depth_limit"
    if ledger.started_branches + ledger.reserved_branches >= budget.max_extra_branches:
        return "branch_limit"
    if replacement and not _replacement(session, replacement):
        return "invalid_replacement"
    global_slots = 0 if replacement else 4
    if ledger.spent_steps + ledger.reserved_steps + global_slots > ledger.max_steps:
        return "system_step_limit"
    if ledger.spent_extra_steps + ledger.reserved_extra_steps + 4 > budget.max_extra_steps:
        return "extra_step_limit"
    branch = AdaptiveBranch(
        session=session,
        source_job_id=job.pk,
        parent_memory_ref=parent,
        parent_funnel_ref=parent_ref,
        replacement_ref=replacement,
        goal=goal,
        depth=depth,
        epoch=session.action_epoch + 1,
        global_reserved=global_slots,
    )
    try:
        _, request = _request(trip, branch)
    except JobFailure:
        return "invalid_branch_context"
    branch.save()
    queued = jobs.enqueue(
        trip,
        revision=session.plan.revision.number,
        operation="l3",
        input_hash=_key(branch, request),
        prompt_version=request.prompt_version,
        config_version=session.plan.config_version,
        payload={"session_id": str(session.pk), "branch_id": str(branch.pk)},
    )
    branch.job_id = queued.pk
    branch.save(update_fields=["job_id"])
    ledger.reserved_steps += global_slots
    ledger.reserved_extra_steps += 4
    ledger.reserved_branches += 1
    ledger.save(update_fields=_COUNTERS)
    session.action_epoch = branch.epoch
    session.save(update_fields=["action_epoch"])
    return "applied"


def _cancel_pending(ledger, branch):
    ledger.reserved_steps -= branch.global_reserved
    ledger.reserved_extra_steps -= branch.remaining_slots
    ledger.reserved_branches -= 1
    ledger.save(update_fields=_COUNTERS)
    branch.state = "canceled"
    branch.remaining_slots = branch.global_reserved = 0
    branch.save(update_fields=["state", "remaining_slots", "global_reserved"])


def waiting(trip, session, ledger):
    branch = pending_for(session)
    if branch is None:
        return False
    status = next(
        (
            row["status"]
            for row in jobs.operation_records(
                trip, revision=session.plan.revision.number, operation="l3"
            )
            if row["job_id"] == str(branch.job_id)
        ),
        None,
    )
    if branch.epoch == session.action_epoch and status in {"queued", "running"}:
        return True
    _cancel_pending(ledger, branch)
    return False


@transaction.atomic
def _load(job):
    trip = job.trip
    stamp = trips.revision_in_force(trip, expected_revision=job.revision)
    session = (
        InterviewSession.objects.select_for_update()
        .filter(pk=job.payload.get("session_id"), plan__trip=trip, plan__revision=stamp)
        .first()
    )
    if session is None:
        raise JobFailure("invalid_contract")
    ledger = BudgetLedger.objects.select_for_update().get(session=session)
    branch = session.adaptive_branches.filter(
        pk=job.payload.get("branch_id"), job_id=job.pk
    ).first()
    trip.refresh_from_db(fields=["phase"])
    if (
        branch is None
        or branch.state != "pending"
        or branch.epoch != session.action_epoch
        or session.stopped
        or trip.phase != "interviewing"
        or job.config_version != session.plan.config_version
        or ledger.reserved_branches < 1
        or ledger.reserved_extra_steps < 4
        or ledger.reserved_steps < branch.global_reserved
        or (branch.replacement_ref and not _replacement(session, branch.replacement_ref))
    ):
        raise JobFailure("invalid_contract")
    context, request = _request(trip, branch)
    if _key(branch, request) != job.input_hash or request.prompt_version != job.prompt_version:
        raise JobFailure("invalid_contract")
    return session, ledger, branch, context, request


def _problems(job, context, output):
    found = planner.problems(job.trip, job.revision, context, output)
    if found:
        return found
    if len(output["funnels"]) != 1 or len(output["active_order"]) != 1 or output["backlog_order"]:
        errors = Problems()
        errors.add("$.active_order", "budget", "targeted plan must activate exactly one branch")
        return errors.items
    return []


def prepare(job, *, completer):
    _, _, _, context, request = _load(job)
    answer = completer(
        request,
        trip=job.trip,
        job=job,
        schema="l3",
        validate=lambda output: _problems(job, context, output),
    )

    def apply():
        session, _, branch, current, current_request = _load(job)
        if input_digest(current_request) != input_digest(request) or _problems(
            job, current, answer.data
        ):
            raise JobFailure("invalid_contract")
        accepted_provenance(
            job.trip, answer.model_call_id, revision=job.revision, operation="l3", job_id=job.id
        )
        item = answer.data["funnels"][0]
        funnel = Funnel.objects.create(
            plan=session.plan,
            local_id=f"branch_{branch.pk.hex}",
            scope_kind="memory",
            scope_ref=branch.parent_memory_ref,
            title=item["title"],
            information_goal=item["information_goal"],
        )
        for step in item["steps"]:
            stage = Stage.objects.create(funnel=funnel, number=step["stage"])
            Variant.objects.bulk_create(
                [
                    Variant(stage=stage, local_id=row["id"], position=index, draft=row)
                    for index, row in enumerate(step["variants"])
                ]
            )
        order = order_for(session)
        ref = f"funnel:{funnel.pk}"
        if branch.replacement_ref:
            index = order.index(branch.replacement_ref)
            order[index] = ref
            session.closed_funnels.append(branch.replacement_ref)
        else:
            index = session.root_index
            if index < len(order) and (
                session.stage_number != 1
                or session.interactions.filter(funnel_id=Ref.parse(order[index]).id).exists()
            ):
                index += 1
            order.insert(index, ref)
        session.execution_order = order
        session.finished = False
        session.action_epoch += 1
        session.save(
            update_fields=["execution_order", "closed_funnels", "finished", "action_epoch"]
        )
        branch.funnel = funnel
        branch.state = "ready"
        branch.global_reserved = 4
        branch.save(update_fields=["funnel", "state", "global_reserved"])
        return {"branch_id": str(branch.pk), "funnel_ref": ref, "depth": branch.depth}

    return PreparedResult(apply)


def consume(session, ledger, funnel, amount, *, spend=False):
    """Mirror an already-accounted global slot in the independent extra ledger."""
    branch = _branch_for(session, f"funnel:{funnel.pk}")
    if branch is None:
        return
    if not 0 <= amount <= min(branch.remaining_slots, ledger.reserved_extra_steps):
        raise conflict("The branch reservation is unavailable.")
    branch.remaining_slots -= amount
    branch.global_reserved -= amount
    ledger.reserved_extra_steps -= amount
    if spend:
        ledger.spent_extra_steps += amount
        if branch.state == "ready":
            ledger.reserved_branches -= 1
            ledger.started_branches += 1
            branch.state = "started"
    branch.save(update_fields=["remaining_slots", "global_reserved", "state"])
    ledger.save(update_fields=_COUNTERS)


def complete_branch(session, ledger, funnel):
    branch = _branch_for(session, f"funnel:{funnel.pk}")
    if branch is None:
        return
    if branch.remaining_slots:
        raise conflict("The branch still has unused slots.")
    if branch.state == "ready":
        ledger.reserved_branches -= 1
    branch.state = "completed"
    branch.save(update_fields=["state"])
    ledger.save(update_fields=_COUNTERS)


def cancel_unstarted(session, ledger):
    pending = pending_for(session)
    if pending:
        _cancel_pending(ledger, pending)
    order = order_for(session)
    for branch in session.adaptive_branches.filter(state="ready"):
        ref = f"funnel:{branch.funnel_id}"
        index = order.index(ref)
        ledger.reserved_steps -= branch.remaining_slots
        ledger.reserved_extra_steps -= branch.remaining_slots
        ledger.reserved_branches -= 1
        branch.remaining_slots = branch.global_reserved = 0
        branch.state = "canceled"
        branch.save(update_fields=["state", "remaining_slots", "global_reserved"])
        order.remove(ref)
        session.closed_funnels.append(ref)
        if index == session.root_index:
            session.stage_number = 1
    session.execution_order = order
    session.finished = session.root_index == len(order)
    session.save(update_fields=["execution_order", "closed_funnels", "stage_number", "finished"])
    ledger.save(update_fields=_COUNTERS)


def finish_all(session, ledger):
    cancel_unstarted(session, ledger)
    for branch in session.adaptive_branches.filter(state="started"):
        ledger.reserved_steps -= branch.remaining_slots
        ledger.reserved_extra_steps -= branch.remaining_slots
        branch.remaining_slots = branch.global_reserved = 0
        branch.state = "completed"
        branch.save(update_fields=["state", "remaining_slots", "global_reserved"])
    ledger.save(update_fields=_COUNTERS)
