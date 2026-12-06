"""PR-14 first slice: actual L4 job CAS, immutable plan, stale action guards."""

from copy import deepcopy

import pytest

from tests.test_interpretation_flow import response_for, run_fixture, submitted
from tests.test_interview_session import current, prepared
from travelbook.interview import session
from travelbook.interview.models import AdaptiveDecision, BudgetLedger, FunnelPlan, InterviewSession
from travelbook.jobs import services as jobs
from travelbook.jobs.models import State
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
        "question_already_displayed", "applied",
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
        "outcome": "refused", "reason": "stale_action", "attempts": [],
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


def test_unsupported_branch_still_persists_memory(trip, monkeypatch):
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
    assert job.result["decision"]["attempts"][0]["outcome"] == "executor_not_implemented"
    assert job.result["decision"]["outcome"] == "applied"
    ledger = BudgetLedger.objects.get()
    assert ledger.reserved_branches == ledger.started_branches == ledger.spent_steps == 0
