"""PE-07/08/09 and AC07: initial L3 plans, not an interview runner."""

from copy import deepcopy

import pytest

from tests.handoff import example, substitute
from tests.test_grouping_flow import l1_finished, run_with_fixtures
from tests.test_thematic import output, topic
from travelbook.catalog.models import ComponentRequest
from travelbook.core.refs import Ref, resolve
from travelbook.gateway.models import ModelCall
from travelbook.gateway.services import FixtureCompleter
from travelbook.interview import planner, validation
from travelbook.interview.models import Funnel, FunnelPlan, Stage, Variant
from travelbook.jobs import services as jobs
from travelbook.jobs.models import Job, State
from travelbook.knowledge.models import Claim, Evidence, TopicSnapshot

pytestmark = pytest.mark.django_db


def visual_context(max_steps=40):
    scope = validation.Scope(
        "topic",
        frozenset({"asset:p01", "asset:p02"}),
        frozenset(),
        frozenset({"topic:food", "asset:p01", "asset:p02"}),
    )
    return validation.PlanContext({"topic:food": scope}, max_steps, 8)


def test_pe07_example_real_hero_and_exact_stages():
    response = example("l3")
    assert not validation.problems(visual_context(), response)
    variant = response["funnels"][0]["steps"][2]["variants"][0]
    variant["photo_ids"].append("asset:invented")
    assert any(p.code == "photo" for p in validation.problems(visual_context(), response))


@pytest.mark.parametrize(
    "damage,code",
    [
        ("loop", "transition"),
        ("duplicate", "duplicate"),
        ("future_guard", "guard"),
        ("default", "guard"),
        ("overlap", "guard"),
        ("effects", "effects"),
        ("placeholder", "placeholder"),
        ("scope", "scope"),
        ("budget", "budget"),
    ],
)
def test_pe08_structural_negative_cases(damage, code):
    response = example("l3")
    context = visual_context()
    stages = response["funnels"][0]["steps"]
    first = stages[0]["variants"][0]
    second = stages[1]["variants"][0]
    if damage == "loop":
        second["next_stage"] = 2
    elif damage == "duplicate":
        second["id"] = first["id"]
    elif damage == "future_guard":
        second["guard_option_ids"] = ["spicy"]
    elif damage in {"default", "overlap"}:
        alternate = deepcopy(second)
        alternate["id"] = "q2b"
        alternate["options"] = []
        alternate["kind"] = "cue"
        if damage == "overlap":
            alternate["guard_option_ids"] = ["mixed"]
            third = deepcopy(alternate)
            third["id"] = "q2c"
            stages[1]["variants"].append(third)
        stages[1]["variants"].append(alternate)
    elif damage == "effects":
        first["options"][1]["claim_drafts"] = deepcopy(first["options"][0]["claim_drafts"])
    elif damage == "placeholder":
        second["options"][0]["request_drafts"][0]["payload"]["claim_ref"] = "claim:option7"
    elif damage == "scope":
        second["options"][0]["claim_drafts"][0]["scope_ref"] = "asset:p01"
    else:
        context = visual_context(max_steps=3)
    assert any(p.code == code for p in validation.problems(context, response))


def test_pe08_mutually_exclusive_guards_allowed():
    response = example("l3")
    step = response["funnels"][0]["steps"][1]
    for key in ("mixed", "no"):
        alternate = deepcopy(step["variants"][0])
        alternate.update(id="cue_" + key, guard_option_ids=[key], kind="cue", options=[])
        step["variants"].append(alternate)
    assert not validation.problems(visual_context(), response)


def test_pe09_no_photo_memory_not_applicable_or_context_only():
    response = substitute(example("l3"), {"topic:food": "memory:m1"})
    funnel = response["funnels"][0]
    funnel["scope_kind"] = "memory"
    choice = funnel["steps"][2]["variants"][0]
    choice.update(kind="not_applicable", question=None, photo_ids=[])
    scope = validation.Scope(
        "memory",
        frozenset(),
        frozenset({"asset:p01"}),
        frozenset({"memory:m1", "asset:p01"}),
    )
    context = validation.PlanContext({"memory:m1": scope}, 4, 1, target="memory:m1")
    assert not validation.problems(context, response)
    choice.update(kind="photo", question="Context photograph", photo_ids=["asset:p01"])
    assert validation.problems(context, response)
    choice["photo_context_only"] = True
    assert not validation.problems(context, response)
    exhausted = validation.PlanContext(context.scopes, 0, 1, target="memory:m1")
    assert any(p.code == "budget" for p in validation.problems(exhausted, response))


def initial_job(trip, monkeypatch):
    plan, corpus = l1_finished(trip, monkeypatch)
    jobs.run(plan.pk)
    final = Job.objects.get(operation="l2", payload__mode="global")
    run_with_fixtures(
        final.pk,
        trip,
        {("l2", "global"): output(topic("food", corpus.asset_refs))},
        monkeypatch,
    )
    snapshot = TopicSnapshot.objects.get()
    trip.refresh_from_db()
    assert trip.phase == "planning_interview"
    return Job.objects.get(operation="l3"), snapshot, corpus


def test_initial_plan_is_inert_and_canonical(trip, monkeypatch, django_user_model):
    job, snapshot, corpus = initial_job(trip, monkeypatch)
    response = substitute(
        example("l3"),
        {
            "topic:food": snapshot.local_refs["topic:food"],
            "asset:p01": corpus.asset_refs[0],
            "asset:p02": corpus.asset_refs[1],
        },
    )
    adapter = FixtureCompleter(trip.pk, {("l3", "initial"): response})
    evidence_count = Evidence.objects.count()
    request_count = ComponentRequest.objects.count()

    def handler(row):
        return planner.prepare(row, completer=adapter)

    monkeypatch.setitem(jobs._HANDLERS, "l3", handler)
    jobs.run(job.pk)
    jobs.run(job.pk)
    job.refresh_from_db()
    assert job.status == State.SUCCEEDED, job.error_code
    trip.refresh_from_db()
    assert trip.phase == "interviewing"
    plan = FunnelPlan.objects.get()
    funnel = Funnel.objects.get()
    assert plan.active_order == [f"funnel:{funnel.pk}"]
    assert plan.reserved_steps == 4 and plan.backlog_order == []
    assert Stage.objects.count() == Variant.objects.count() == 4
    draft = Variant.objects.get(local_id="q2").draft["options"][0]["request_drafts"][0]
    assert draft["payload"]["claim_ref"] == "claim:option0"
    assert Claim.objects.count() == 0
    assert Evidence.objects.count() == evidence_count
    assert ComponentRequest.objects.count() == request_count
    assert ModelCall.objects.filter(operation="l3").count() == 1
    ref = Ref.parse(plan.active_order[0])
    assert resolve(trip.pk, ref, revision=1).ok
    stranger = django_user_model.objects.create_user("other")
    assert not resolve(stranger.pk, ref, revision=1).ok


def test_default_l3_worker_pauses_without_fixture(trip, monkeypatch):
    job, _, _ = initial_job(trip, monkeypatch)
    jobs.run(job.pk)
    job.refresh_from_db()
    assert job.status == State.PAUSED
    assert not FunnelPlan.objects.exists()
    assert not ModelCall.objects.filter(operation="l3").exists()
