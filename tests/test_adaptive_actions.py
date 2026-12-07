"""PR-14 first slice: actual L4 job CAS, immutable plan, stale action guards."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Barrier, Event

import pytest
from django.db import connections

from tests.handoff import example, substitute
from tests.test_interpretation_flow import response_for, run_fixture, submitted
from tests.test_interview_session import answer, current, prepared
from travelbook.core.errors import ApiError
from travelbook.gateway.services import FixtureCompleter
from travelbook.interview import interpretation, planner, session
from travelbook.interview.models import (
    AdaptiveBranch,
    AdaptiveDecision,
    AdaptivePrompt,
    Answer,
    BudgetLedger,
    FunnelPlan,
    InterviewSession,
)
from travelbook.jobs import services as jobs
from travelbook.jobs.models import Job, State
from travelbook.knowledge.models import Memory

pytestmark = pytest.mark.django_db


def action(kind, target=None, **fields):
    result = {
        "type": kind,
        "target_ref": target,
        "parent_memory_ref": None,
        "new_goal": None,
        "question": None,
        "reason": "Synthetic test action",
        "replace_unstarted_funnel_ref": None,
    }
    result.update(fields)
    return result


def output(primary, *fallbacks):
    return {
        "claims": [],
        "memories": [],
        "requests": [],
        "action": primary,
        "fallback_actions": list(fallbacks),
    }


def test_skip_unshown_stage_and_replay_no_extra_charge(trip, monkeypatch):
    prepared(trip, monkeypatch)
    _, job = submitted(trip)
    plan = FunnelPlan.objects.get()
    response = output(action("skip_stage", plan.active_order[0]))
    run_fixture(trip, job, response, monkeypatch)
    assert job.status == State.SUCCEEDED, job.error_code
    assert job.result["decision"]["outcome"] == "applied"
    jobs.run(job.pk)
    assert AdaptiveDecision.objects.count() == 1
    assert BudgetLedger.objects.get().reserved_steps == 3
    assert BudgetLedger.objects.get().spent_steps == 0
    displayed = current(trip)
    assert displayed["interaction"]["stage"] == 2
    assert displayed["budget"]["spent_steps"] == 1
    assert displayed["budget"]["reserved_steps"] == 2
    assert current(trip) == displayed
    plan.refresh_from_db()
    assert plan.reserved_steps == 4


def test_pending_question_immutable_and_ordered_fallback(trip, monkeypatch):
    prepared(trip, monkeypatch)
    first = current(trip)
    _, job = submitted(trip)
    response = output(action("finish_interview"), action("continue_funnel"))
    run_fixture(trip, job, response, monkeypatch)
    assert job.status == State.SUCCEEDED, job.error_code
    decision = job.result["decision"]
    assert decision["outcome"] == "applied"
    assert [item["outcome"] for item in decision["attempts"]] == [
        "question_already_displayed",
        "applied",
    ]
    assert current(trip) == first
    assert not InterviewSession.objects.get().stopped


def test_stop_resume_invalidates_old_action_and_all_fallbacks(trip, monkeypatch):
    prepared(trip, monkeypatch)
    _, job = submitted(trip)
    session.stop(trip.owner, trip.pk, revision=1, key="stop")
    session.resume(trip.owner, trip.pk, revision=1, key="resume")
    response = output(action("finish_interview"), action("skip_stage"))
    run_fixture(trip, job, response, monkeypatch)
    assert job.status == State.SUCCEEDED, job.error_code
    assert job.result["decision"] == {
        "outcome": "refused",
        "reason": "stale_action",
        "attempts": [],
    }
    state = current(trip)
    assert state["interaction"]["stage"] == 1 and not state["stopped"]
    assert state["budget"]["spent_steps"] == 1


def test_finish_releases_reservation_and_closes_phase(trip, monkeypatch):
    prepared(trip, monkeypatch)
    _, job = submitted(trip)
    run_fixture(trip, job, output(action("finish_interview")), monkeypatch)
    assert job.status == State.SUCCEEDED, job.error_code
    assert job.result["decision"]["outcome"] == "applied"
    state = current(trip)
    assert state["finished"] and state["stopped"]
    assert state["interaction"] is None
    assert state["budget"]["reserved_steps"] == state["budget"]["spent_steps"] == 0
    trip.refresh_from_db()
    assert trip.phase == "interview_closed"


def test_close_topic_releases_only_unshown_reservations(trip, monkeypatch):
    snapshot, _ = prepared(trip, monkeypatch)
    _, job = submitted(trip)
    topic = snapshot.local_refs["topic:food"]
    run_fixture(trip, job, output(action("close_topic", topic)), monkeypatch)
    assert job.status == State.SUCCEEDED, job.error_code
    assert job.result["decision"]["outcome"] == "applied"
    state = current(trip)
    assert state["finished"] and state["closed_funnels"] == 1
    assert state["completed_funnels"] == 0
    assert state["budget"]["reserved_steps"] == 0


def test_switch_only_unstarted_active_roots_without_mutating_plan(trip, monkeypatch):
    def modify(response):
        root = deepcopy(response["funnels"][0])
        root["local_id"] = "second_root"
        root["title"] = "Second synthetic theme view"
        for step in root["steps"]:
            for variant in step["variants"]:
                for option in variant["options"]:
                    for request in option["request_drafts"]:
                        request["local_id"] += "_second"
        response["funnels"].append(root)
        response["active_order"].append("funnel:second_root")

    prepared(trip, monkeypatch, modify)
    plan = FunnelPlan.objects.get()
    old = list(plan.active_order)
    _, job = submitted(trip)
    run_fixture(trip, job, output(action("switch_funnel", old[1])), monkeypatch)
    assert job.status == State.SUCCEEDED, job.error_code
    assert job.result["decision"]["outcome"] == "applied"
    plan.refresh_from_db()
    assert plan.active_order == old
    assert InterviewSession.objects.get().execution_order == old[::-1]
    state = current(trip)
    assert state["interaction"]["funnel_ref"] == old[1]
    assert state["budget"]["reserved_steps"] == 7


def test_branch_reserves_and_preserves_memory(trip, monkeypatch):
    snapshot, corpus = prepared(trip, monkeypatch)
    _, job = submitted(trip, scope=snapshot.local_refs["topic:food"])
    response = response_for(job, snapshot.local_refs["topic:food"], corpus.asset_refs[0])
    response["action"] = action(
        "create_funnel", parent_memory_ref="memory:m01", new_goal="Explore recollection"
    )
    response["fallback_actions"] = [action("continue_funnel")]
    run_fixture(trip, job, response, monkeypatch)
    assert job.status == State.SUCCEEDED, job.error_code
    assert Memory.objects.count() == 1
    assert job.result["decision"]["attempts"][0]["outcome"] == "applied"
    branch = AdaptiveBranch.objects.get()
    assert branch.depth == 1 and branch.state == "pending"
    assert branch.parent_memory_ref == f"memory:{Memory.objects.get().pk}"
    ledger = BudgetLedger.objects.get()
    assert ledger.reserved_branches == 1
    assert ledger.started_branches == ledger.spent_steps == 0
    assert ledger.reserved_steps == 8 and ledger.reserved_extra_steps == 4
    assert current(trip)["adaptation_pending"]
    run_target(trip, branch, monkeypatch)
    branch.refresh_from_db()
    assert branch.state == "ready"
    state = current(trip)
    assert state["interaction"]["funnel_ref"] == f"funnel:{branch.funnel_id}"
    assert current(trip) == state
    ledger.refresh_from_db()
    assert ledger.started_branches == 1 and ledger.reserved_branches == 0
    assert ledger.spent_extra_steps == ledger.spent_steps == 1
    assert FunnelPlan.objects.get().reserved_steps == 4


def test_invitation_display_once_exact_answer_and_replay(trip, monkeypatch):
    snapshot, _ = prepared(trip, monkeypatch)
    _, job = submitted(trip)
    scope = snapshot.local_refs["topic:food"]
    response = output(action("invite_story", scope, question="What do you remember?"))
    run_fixture(trip, job, response, monkeypatch)
    assert job.status == State.SUCCEEDED, job.error_code
    assert job.result["decision"]["outcome"] == "applied"
    ledger = BudgetLedger.objects.get()
    assert ledger.reserved_steps == 5 and ledger.reserved_extra_steps == 1
    state = current(trip)
    assert state["interaction"]["kind"] == "adaptive_text"
    assert state["interaction"]["scope_ref"] == scope
    assert current(trip) == state
    original = "  A memory without a photograph.\nExactly as written.  "
    accepted = answer(trip, state, key="optional-original", text=original)
    assert answer(trip, state, key="optional-original", text=original) == accepted
    record = Answer.objects.get(pk=accepted["answer_id"])
    assert record.text == original and record.story_scope_ref == scope
    assert AdaptivePrompt.objects.get().answer_id == record.pk
    ledger.refresh_from_db()
    assert ledger.spent_steps == ledger.spent_extra_steps == 1
    assert ledger.reserved_steps == 4 and ledger.reserved_extra_steps == 0
    assert current(trip)["interaction"]["stage"] == 1


def test_stop_cancels_unshown_invitation_without_spending(trip, monkeypatch):
    prepared(trip, monkeypatch)
    _, job = submitted(trip)
    run_fixture(trip, job, output(action("invite_story", question="Anything else?")), monkeypatch)
    assert job.status == State.SUCCEEDED, job.error_code
    session.stop(trip.owner, trip.pk, revision=1, key="stop")
    ledger = BudgetLedger.objects.get()
    assert ledger.spent_steps == ledger.reserved_extra_steps == 0
    assert InterviewSession.objects.get().held_steps == 4
    assert AdaptivePrompt.objects.get().state == "canceled"
    session.resume(trip.owner, trip.pk, revision=1, key="resume")
    assert current(trip)["interaction"]["stage"] == 1


def test_clarification_resolves_new_memory_and_counts_on_display(trip, monkeypatch):
    snapshot, corpus = prepared(trip, monkeypatch)
    _, job = submitted(trip, scope=snapshot.local_refs["topic:food"])
    response = response_for(job, snapshot.local_refs["topic:food"], corpus.asset_refs[0])
    response["action"] = action("clarify_memory", "memory:m01", question="What happened next?")
    run_fixture(trip, job, response, monkeypatch)
    assert job.status == State.SUCCEEDED, job.error_code
    assert job.result["decision"]["outcome"] == "applied"
    ledger = BudgetLedger.objects.get()
    assert ledger.reserved_clarifications == 1 and ledger.spent_clarifications == 0
    state = current(trip)
    assert state["interaction"]["scope_ref"] == f"memory:{Memory.objects.get().pk}"
    result = answer(trip, state, key="skip-clarification", status="skipped")
    assert result["answer_id"] is None
    ledger.refresh_from_db()
    assert ledger.reserved_clarifications == 0 and ledger.spent_clarifications == 1
    assert ledger.spent_steps == ledger.spent_extra_steps == 1
    assert AdaptivePrompt.objects.get().state == "skipped"


@pytest.mark.parametrize("counter", ["spent_extra_steps", "spent_steps"])
def test_invitation_budget_refusal_uses_fallback(trip, monkeypatch, counter):
    prepared(trip, monkeypatch)
    _, job = submitted(trip)
    ledger = BudgetLedger.objects.get()
    setattr(ledger, counter, 10 if counter == "spent_extra_steps" else 36)
    ledger.save(update_fields=[counter])
    run_fixture(
        trip,
        job,
        output(action("invite_story", question="Anything else?"), action("continue_funnel")),
        monkeypatch,
    )
    assert job.status == State.SUCCEEDED, job.error_code
    assert job.result["decision"]["attempts"][0]["outcome"] in {
        "extra_step_limit",
        "system_step_limit",
    }
    assert job.result["decision"]["outcome"] == "applied"
    assert not AdaptivePrompt.objects.exists()


def test_stop_after_display_keeps_charge_and_refuses_old_prompt(trip, monkeypatch):
    prepared(trip, monkeypatch)
    _, job = submitted(trip)
    run_fixture(trip, job, output(action("invite_story", question="Anything else?")), monkeypatch)
    assert job.status == State.SUCCEEDED, job.error_code
    state = current(trip)
    session.stop(trip.owner, trip.pk, revision=1, key="stop")
    session.resume(trip.owner, trip.pk, revision=1, key="resume")
    assert AdaptivePrompt.objects.get().state == "canceled"
    with pytest.raises(ApiError) as error:
        answer(trip, state, key="old-prompt", text="Must not attach to another question")
    assert error.value.status == 409
    ledger = BudgetLedger.objects.get()
    assert ledger.spent_steps == ledger.spent_extra_steps == 1
    assert ledger.reserved_steps == 4


def test_clarification_limit_refuses_third_prompt(trip, monkeypatch):
    snapshot, corpus = prepared(trip, monkeypatch)
    _, job = submitted(trip, scope=snapshot.local_refs["topic:food"])
    ledger = BudgetLedger.objects.get()
    ledger.spent_clarifications = 2
    ledger.spent_extra_steps = 2
    ledger.spent_steps = 2
    ledger.save(update_fields=["spent_clarifications", "spent_extra_steps", "spent_steps"])
    response = response_for(job, snapshot.local_refs["topic:food"], corpus.asset_refs[0])
    response["action"] = action("clarify_memory", "memory:m01", question="What happened next?")
    response["fallback_actions"] = [action("continue_funnel")]
    run_fixture(trip, job, response, monkeypatch)
    assert job.status == State.SUCCEEDED, job.error_code
    assert job.result["decision"]["attempts"][0]["outcome"] == "clarification_limit"
    assert job.result["decision"]["outcome"] == "applied"
    assert Memory.objects.count() == 1 and not AdaptivePrompt.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_concurrent_adaptive_display_is_charged_once(trip, monkeypatch):
    prepared(trip, monkeypatch)
    _, job = submitted(trip)
    run_fixture(trip, job, output(action("invite_story", question="Anything else?")), monkeypatch)
    assert job.status == State.SUCCEEDED, job.error_code
    ready = Barrier(2)

    def display():
        try:
            ready.wait(timeout=10)
            return current(trip)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(display) for _ in range(2)]
        one, two = [future.result(timeout=15) for future in futures]
    assert one == two
    assert AdaptivePrompt.objects.count() == 1
    ledger = BudgetLedger.objects.get()
    assert ledger.spent_steps == ledger.spent_extra_steps == 1
    assert ledger.reserved_steps == 4 and ledger.reserved_extra_steps == 0


def run_target(trip, branch, monkeypatch):
    response = substitute(example("l3"), {"topic:food": branch.parent_memory_ref})
    funnel = response["funnels"][0]
    funnel["scope_kind"] = "memory"
    choice = funnel["steps"][2]["variants"][0]
    choice.update(kind="not_applicable", question=None, photo_ids=[])
    adapter = FixtureCompleter(trip.pk, {("l3", "targeted"): response})

    def handler(row):
        return planner.prepare(row, completer=adapter)

    monkeypatch.setitem(jobs._HANDLERS, "l3", handler)
    jobs.run(branch.job_id)
    row = Job.objects.get(pk=branch.job_id)
    assert row.status == State.SUCCEEDED, row.error_code
    jobs.run(row.pk)
    return row


def test_branch_stop_releases_pending(trip, monkeypatch):
    snapshot, corpus = prepared(trip, monkeypatch)
    _, job = submitted(trip, scope=snapshot.local_refs["topic:food"])
    response = response_for(job, snapshot.local_refs["topic:food"], corpus.asset_refs[0])
    response["action"] = action(
        "create_funnel", parent_memory_ref="memory:m01", new_goal="Explore recollection"
    )
    run_fixture(trip, job, response, monkeypatch)
    assert job.status == State.SUCCEEDED, job.error_code
    branch = AdaptiveBranch.objects.get()
    session.stop(trip.owner, trip.pk, revision=1, key="stop")
    branch.refresh_from_db()
    ledger = BudgetLedger.objects.get()
    assert branch.state == "canceled"
    assert ledger.reserved_branches == ledger.reserved_extra_steps == 0
    assert InterviewSession.objects.get().held_steps == 4
    session.resume(trip.owner, trip.pk, revision=1, key="resume")
    assert current(trip)["interaction"]["stage"] == 1
    assert Memory.objects.count() == 1


def test_branch_replacement_transfers_only_unshown_root_slots(trip, monkeypatch):
    snapshot, corpus = prepared(trip, monkeypatch)
    plan = FunnelPlan.objects.get()
    original_order = list(plan.active_order)
    _, job = submitted(trip, scope=snapshot.local_refs["topic:food"])
    response = response_for(job, snapshot.local_refs["topic:food"], corpus.asset_refs[0])
    response["action"] = action(
        "create_funnel",
        parent_memory_ref="memory:m01",
        new_goal="Explore recollection",
        replace_unstarted_funnel_ref=original_order[0],
    )
    run_fixture(trip, job, response, monkeypatch)
    assert job.status == State.SUCCEEDED, job.error_code
    branch = AdaptiveBranch.objects.get()
    ledger = BudgetLedger.objects.get()
    assert ledger.reserved_steps == 4 and ledger.reserved_extra_steps == 4
    run_target(trip, branch, monkeypatch)
    branch.refresh_from_db()
    ledger.refresh_from_db()
    plan.refresh_from_db()
    assert plan.active_order == original_order
    assert ledger.reserved_steps == 4
    assert InterviewSession.objects.get().closed_funnels == original_order
    assert current(trip)["interaction"]["funnel_ref"] == f"funnel:{branch.funnel_id}"


def start_branch(trip, monkeypatch, *, no_photos=False):
    snapshot, corpus = prepared(trip, monkeypatch)
    topic = snapshot.local_refs["topic:food"]
    _, job = submitted(trip, scope=topic)
    response = response_for(job, topic, corpus.asset_refs[0])
    if no_photos:
        response["memories"][0]["context_asset_ids"] = []
    response["action"] = action(
        "create_funnel", parent_memory_ref="memory:m01", new_goal="Explore recollection"
    )
    run_fixture(trip, job, response, monkeypatch)
    assert job.status == State.SUCCEEDED, job.error_code
    assert job.result["decision"]["outcome"] == "applied"
    return AdaptiveBranch.objects.get()


def finish_branch(trip, branch):
    for stage in (1, 2, 4):
        state = current(trip)
        assert state["interaction"]["funnel_ref"] == f"funnel:{branch.funnel_id}"
        assert state["interaction"]["stage"] == stage
        answer(trip, state, key=f"branch-{branch.pk}-{stage}", status="skipped")
    branch.refresh_from_db()
    assert branch.state == "completed" and branch.remaining_slots == 0
    return Job.objects.get(operation="l4", payload__ref=f"funnel:{branch.funnel_id}")


def test_two_nested_branches_no_photos_third_depth_and_count_refused(trip, monkeypatch):
    first = start_branch(trip, monkeypatch, no_photos=True)
    memory = Memory.objects.get()
    assert memory.event_asset_ids == memory.context_asset_ids == []
    run_target(trip, first, monkeypatch)
    first.refresh_from_db()
    boundary = finish_branch(trip, first)
    proposal = action(
        "create_funnel", parent_memory_ref=f"memory:{memory.pk}", new_goal="Independent detail"
    )
    run_fixture(trip, boundary, output(proposal), monkeypatch)
    assert boundary.status == State.SUCCEEDED, boundary.error_code
    assert boundary.result["decision"]["outcome"] == "applied"
    second = AdaptiveBranch.objects.exclude(pk=first.pk).get()
    assert second.depth == 2 and second.parent_funnel_ref == f"funnel:{first.funnel_id}"
    run_target(trip, second, monkeypatch)
    second.refresh_from_db()
    boundary = finish_branch(trip, second)
    run_fixture(trip, boundary, output(proposal, action("continue_funnel")), monkeypatch)
    assert boundary.status == State.SUCCEEDED, boundary.error_code
    assert boundary.result["decision"]["attempts"][0]["outcome"] == "branch_depth_limit"
    assert AdaptiveBranch.objects.count() == 2
    ledger = BudgetLedger.objects.get()
    assert ledger.started_branches == 2 and ledger.reserved_branches == 0
    assert ledger.spent_extra_steps == 6 and ledger.reserved_extra_steps == 0
    assert ledger.spent_steps == 6 and ledger.reserved_steps == 4
    root = FunnelPlan.objects.get().active_order[0]
    for stage in (1, 2, 3, 4):
        state = current(trip)
        assert state["interaction"]["funnel_ref"] == root
        answer(trip, state, key=f"root-{stage}", status="skipped")
    root_boundary = Job.objects.get(operation="l4", payload__ref=root)
    run_fixture(trip, root_boundary, output(proposal, action("continue_funnel")), monkeypatch)
    assert root_boundary.status == State.SUCCEEDED, root_boundary.error_code
    assert root_boundary.result["decision"]["attempts"][0]["outcome"] == "branch_limit"
    assert AdaptiveBranch.objects.count() == 2
    assert current(trip)["finished"]


def test_failed_target_releases_reservation_and_keeps_original(trip, monkeypatch):
    branch = start_branch(trip, monkeypatch)
    adapter = FixtureCompleter(trip.pk, {("l3", "targeted"): {}})

    def handler(row):
        return planner.prepare(row, completer=adapter)

    monkeypatch.setitem(jobs._HANDLERS, "l3", handler)
    jobs.run(branch.job_id)
    row = Job.objects.get(pk=branch.job_id)
    assert row.status == State.FAILED
    state = current(trip)
    branch.refresh_from_db()
    assert branch.state == "canceled"
    assert state["interaction"]["funnel_ref"] == FunnelPlan.objects.get().active_order[0]
    ledger = BudgetLedger.objects.get()
    assert ledger.reserved_branches == ledger.reserved_extra_steps == 0
    assert ledger.reserved_steps == 3 and ledger.spent_steps == 1
    assert Memory.objects.count() == 1


def test_semantic_wait_does_not_consume_or_replace_displayed_question(trip, monkeypatch):
    prepared(trip, monkeypatch)
    monkeypatch.setattr(interpretation, "automatic_adaptation", lambda _session: True)
    _, job = submitted(trip)
    waiting = current(trip)
    assert waiting["adaptation_pending"] and waiting["interaction"] is None
    assert waiting["budget"]["spent_steps"] == 0
    assert current(trip) == waiting
    run_fixture(trip, job, output(action("skip_stage")), monkeypatch)
    assert job.status == State.SUCCEEDED, job.error_code
    displayed = current(trip)
    assert displayed["interaction"]["stage"] == 2
    _, late = submitted(trip, key="while-shown")
    assert current(trip) == displayed
    run_fixture(trip, late, output(action("finish_interview")), monkeypatch)
    assert late.status == State.SUCCEEDED, late.error_code
    assert late.result["decision"]["attempts"][0]["outcome"] == "question_already_displayed"
    assert current(trip) == displayed


def test_boundary_wait_before_next_root(trip, monkeypatch):
    prepared(trip, monkeypatch)
    monkeypatch.setattr(interpretation, "automatic_adaptation", lambda _session: True)
    for stage in (1, 2, 3, 4):
        answer(trip, current(trip), key=f"root-{stage}", status="skipped")
    job = Job.objects.get(operation="l4")
    waiting = current(trip)
    assert waiting["adaptation_pending"] and waiting["interaction"] is None
    assert waiting["budget"]["spent_steps"] == 4
    run_fixture(trip, job, output(action("continue_funnel")), monkeypatch)
    assert job.status == State.SUCCEEDED, job.error_code
    state = current(trip)
    assert state["finished"] and not state.get("adaptation_pending")


@pytest.mark.django_db(transaction=True)
def test_stop_wins_against_targeted_worker_after_model_response(trip, monkeypatch):
    branch = start_branch(trip, monkeypatch)
    response = substitute(example("l3"), {"topic:food": branch.parent_memory_ref})
    funnel = response["funnels"][0]
    funnel["scope_kind"] = "memory"
    choice = funnel["steps"][2]["variants"][0]
    choice.update(kind="not_applicable", question=None, photo_ids=[])
    adapter = FixtureCompleter(trip.pk, {("l3", "targeted"): response})
    ready = Event()
    release = Event()

    def handler(row):
        result = planner.prepare(row, completer=adapter)
        ready.set()
        assert release.wait(timeout=15)
        return result

    def execute():
        try:
            jobs.run(branch.job_id)
        finally:
            connections.close_all()

    monkeypatch.setitem(jobs._HANDLERS, "l3", handler)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(execute)
        try:
            assert ready.wait(timeout=15)
            stopped = session.stop(trip.owner, trip.pk, revision=1, key="race-stop")
            assert stopped["stopped"]
        finally:
            release.set()
        future.result(timeout=15)
    branch.refresh_from_db()
    job = Job.objects.get(pk=branch.job_id)
    ledger = BudgetLedger.objects.get()
    assert job.status == State.FAILED
    assert branch.state == "canceled" and branch.funnel_id is None
    assert ledger.reserved_branches == ledger.reserved_extra_steps == ledger.reserved_steps == 0
    assert ledger.spent_steps == 0
    assert current(trip)["stopped"] and current(trip)["interaction"] is None
    assert Memory.objects.count() == 1
    assert InterviewSession.objects.get().held_steps == 4


@pytest.mark.django_db(transaction=True)
def test_concurrent_first_branch_display_charges_once(trip, monkeypatch):
    branch = start_branch(trip, monkeypatch)
    run_target(trip, branch, monkeypatch)
    branch.refresh_from_db()
    ready = Barrier(2)

    def display():
        try:
            ready.wait(timeout=10)
            return current(trip)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(display) for _ in range(2)]
        one, two = [future.result(timeout=15) for future in futures]
    assert one == two
    assert one["interaction"]["funnel_ref"] == f"funnel:{branch.funnel_id}"
    ledger = BudgetLedger.objects.get()
    assert ledger.started_branches == 1 and ledger.reserved_branches == 0
    assert ledger.spent_steps == ledger.spent_extra_steps == 1
    assert ledger.reserved_steps == 7 and ledger.reserved_extra_steps == 3


@pytest.mark.parametrize(
    "spent,extra,reason",
    [(36, 0, "system_step_limit"), (7, 7, "extra_step_limit")],
)
def test_branch_budget_refusal_preserves_memory(trip, monkeypatch, spent, extra, reason):
    snapshot, corpus = prepared(trip, monkeypatch)
    _, job = submitted(trip, scope=snapshot.local_refs["topic:food"])
    ledger = BudgetLedger.objects.get()
    ledger.spent_steps = spent
    ledger.spent_extra_steps = extra
    ledger.save(update_fields=["spent_steps", "spent_extra_steps"])
    response = response_for(job, snapshot.local_refs["topic:food"], corpus.asset_refs[0])
    response["action"] = action(
        "create_funnel", parent_memory_ref="memory:m01", new_goal="Explore recollection"
    )
    response["fallback_actions"] = [action("continue_funnel")]
    run_fixture(trip, job, response, monkeypatch)
    assert job.status == State.SUCCEEDED, job.error_code
    assert job.result["decision"]["attempts"][0]["outcome"] == reason
    assert job.result["decision"]["outcome"] == "applied"
    assert Memory.objects.count() == 1 and not AdaptiveBranch.objects.exists()
    ledger.refresh_from_db()
    assert ledger.reserved_steps == 4 and ledger.reserved_extra_steps == 0
