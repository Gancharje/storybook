"""PR-11 / AC08,09,11: real DB session transitions; no provider calls."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Barrier

import pytest
from django.db import connections

from tests.handoff import example, substitute
from tests.test_funnel_planner import initial_job
from travelbook.catalog.models import ComponentRequest
from travelbook.core.errors import ApiError
from travelbook.core.refs import Ref, resolve
from travelbook.gateway.models import ModelCall
from travelbook.gateway.services import FixtureCompleter
from travelbook.interview import effects, planner, session
from travelbook.interview.models import Answer, BudgetLedger, Interaction, InterviewSession
from travelbook.jobs import services as jobs
from travelbook.jobs.models import State
from travelbook.knowledge.models import Claim, Evidence

pytestmark = pytest.mark.django_db


def prepared(trip, monkeypatch, modify=None):
    job, snapshot, corpus = initial_job(trip, monkeypatch)
    response = substitute(
        example("l3"),
        {
            "topic:food": snapshot.local_refs["topic:food"],
            "asset:p01": corpus.asset_refs[0],
            "asset:p02": corpus.asset_refs[1],
        },
    )
    if modify is not None:
        modify(response)
    adapter = FixtureCompleter(trip.pk, {("l3", "initial"): response})

    def handler(row):
        return planner.prepare(row, completer=adapter)

    monkeypatch.setitem(jobs._HANDLERS, "l3", handler)
    jobs.run(job.pk)
    job.refresh_from_db()
    assert job.status == State.SUCCEEDED, job.error_code
    trip.refresh_from_db()
    assert trip.phase == "interviewing"
    return snapshot, corpus


def current(trip):
    return session.current(trip.owner, trip.pk, revision=1)


def answer(trip, state, *, key=None, **data):
    row = state["interaction"]
    return session.answer(
        trip.owner,
        trip.pk,
        revision=1,
        key=key or f"answer-{row['stage']}",
        interaction_id=row["interaction_id"],
        question_version=row["question_version"],
        **data,
    )


def test_selected_effects_scope_hero_and_exact_display_charge(trip, monkeypatch):
    snapshot, corpus = prepared(trip, monkeypatch)
    model_count = ModelCall.objects.count()
    initial_requests = ComponentRequest.objects.count()
    initial_evidence = Evidence.objects.count()
    first = current(trip)
    assert first["budget"] == {"max_steps": 40, "reserved_steps": 3, "spent_steps": 1}
    assert current(trip) == first
    assert "claim_drafts" not in str(first)
    accepted = answer(trip, first, option_ids=["mixed"])
    assert answer(trip, first, option_ids=["mixed"]) == accepted
    assert Claim.objects.count() == 1
    assert Interaction.objects.count() == Answer.objects.count() == 1
    with pytest.raises(ApiError) as changed:
        answer(trip, first, option_ids=["no"])
    assert changed.value.status == 409
    second = current(trip)
    assert second["interaction"]["stage"] == 2
    spicy = answer(trip, second, option_ids=["spicy"])
    claim = Claim.objects.get(predicate="sensory")
    scope = snapshot.local_refs["topic:food"]
    assert claim.subject_ref == claim.scope_ref == scope
    assert claim.value == "some_dishes_too_spicy"
    assert claim.status == Claim.Status.USER_CONFIRMED
    assert claim.source_refs == [f"answer:{spicy['answer_id']}"]
    marker = ComponentRequest.objects.get(type="I02")
    assert marker.payload["claim_ref"] == f"claim:{claim.pk}"
    assert marker.subject_ref == marker.scope_ref == scope
    assert marker.activation["answer_ref"] == claim.source_refs[0]
    assert Evidence.objects.count() == initial_evidence + 2
    third = current(trip)
    assert third["interaction"]["stage"] == 3
    chosen = corpus.asset_refs[1]
    result = answer(trip, third, asset_id=chosen)
    hero = ComponentRequest.objects.get(role="hero", type="V01")
    assert hero.payload["asset_id"] == chosen and hero.scope_ref == scope
    assert hero.activation["answer_ref"] == f"answer:{result['answer_id']}"
    assert not ComponentRequest.objects.filter(role="favorite").exists()
    assert Claim.objects.count() == 2
    fourth = current(trip)
    assert fourth["interaction"]["kind"] == "cue"
    done = answer(trip, fourth)
    assert done["finished"] and done["completed_funnels"] == 1
    assert done["budget"] == {"max_steps": 40, "reserved_steps": 0, "spent_steps": 4}
    assert current(trip)["interaction"] is None
    assert ModelCall.objects.count() == model_count
    assert ComponentRequest.objects.count() == initial_requests + 2
    assert Answer.objects.count() == Interaction.objects.count() == 4


@pytest.mark.parametrize(
    "selection,expected",
    [
        ({"status": "skipped"}, "skipped"),
        ({"option_ids": ["unknown"]}, "unknown"),
        ({"option_ids": ["no"]}, "not_tried"),
        ({"status": "declined"}, "declined"),
    ],
)
def test_exceptional_status_has_no_effects(trip, monkeypatch, selection, expected):
    prepared(trip, monkeypatch)
    first = current(trip)
    requests = ComponentRequest.objects.count()
    evidence = Evidence.objects.count()
    result = answer(trip, first, **selection)
    assert result["answer_status"] == expected
    assert Answer.objects.get().status == expected
    assert not Claim.objects.exists()
    assert ComponentRequest.objects.count() == requests
    assert Evidence.objects.count() == evidence


def test_guard_and_forward_jump_release_unshown_slots(trip, monkeypatch):
    def modify(response):
        stages = response["funnels"][0]["steps"]
        guarded = deepcopy(stages[1]["variants"][0])
        guarded.update(id="q2_skip", guard_option_ids=["no"], kind="cue", options=[], next_stage=4)
        stages[1]["variants"].append(guarded)

    prepared(trip, monkeypatch, modify)
    answer(trip, current(trip), option_ids=["no"])
    second = current(trip)
    assert second["interaction"]["kind"] == "cue"
    answer(trip, second)
    fourth = current(trip)
    assert fourth["interaction"]["stage"] == 4
    done = answer(trip, fourth, status="skipped")
    assert done["finished"]
    assert done["budget"]["spent_steps"] == 3
    assert done["budget"]["reserved_steps"] == 0
    assert not Interaction.objects.filter(stage_number=3).exists()
    assert not Claim.objects.exists()


def test_stale_question_wrong_options_and_unknown_mixing(trip, monkeypatch):
    prepared(trip, monkeypatch)
    first = current(trip)
    row = first["interaction"]
    with pytest.raises(ApiError) as error:
        session.answer(
            trip.owner,
            trip.pk,
            revision=1,
            key="stale",
            interaction_id=row["interaction_id"],
            question_version="wrong",
            option_ids=["mixed"],
        )
    assert error.value.status == 409
    with pytest.raises(ApiError):
        answer(trip, first, option_ids=["invented"])
    assert not Answer.objects.exists()
    answer(trip, first, option_ids=["mixed"])
    second = current(trip)
    with pytest.raises(ApiError):
        answer(trip, second, option_ids=["spicy", "none"])
    assert Claim.objects.count() == 1
    assert Answer.objects.count() == 1
    assert current(trip) == second


def test_stop_resume_is_explicit_and_never_resets_spent_steps(trip, monkeypatch):
    prepared(trip, monkeypatch)
    first = current(trip)
    accepted = answer(trip, first, option_ids=["mixed"])
    second = current(trip)
    stopped = session.stop(trip.owner, trip.pk, revision=1, key="stop1")
    assert stopped["stopped"] and stopped["budget"]["reserved_steps"] == 0
    assert stopped["budget"]["spent_steps"] == 2
    assert current(trip)["interaction"] is None
    assert answer(trip, first, option_ids=["mixed"]) == accepted
    with pytest.raises(ApiError):
        answer(trip, second, option_ids=["spicy"])
    assert Answer.objects.count() == 1
    resumed = session.resume(trip.owner, trip.pk, revision=1, key="resume1")
    assert not resumed["stopped"]
    assert current(trip)["interaction"] == second["interaction"]
    assert current(trip)["budget"]["spent_steps"] == 2
    session.stop(trip.owner, trip.pk, revision=1, key="stop2")
    # Old resume receipt is returned, but must never reopen the stopped session.
    assert session.resume(trip.owner, trip.pk, revision=1, key="resume1") == resumed
    assert current(trip)["stopped"] and current(trip)["interaction"] is None
    assert InterviewSession.objects.get().stopped
    assert BudgetLedger.objects.get().spent_steps == 2


def test_owner_and_answer_resolver(trip, monkeypatch, django_user_model):
    prepared(trip, monkeypatch)
    stranger = django_user_model.objects.create_user("other")
    with pytest.raises(ApiError) as error:
        session.current(stranger, trip.pk, revision=1)
    assert error.value.status == 404
    first = current(trip)
    result = answer(trip, first, option_ids=["mixed"])
    ref = Ref("answer", result["answer_id"])
    assert resolve(trip.pk, ref, revision=1).ok
    assert not resolve(stranger.pk, ref, revision=1).ok
    with pytest.raises(ApiError):
        session.current(trip.owner, trip.pk, revision=2)


@pytest.mark.django_db(transaction=True)
def test_concurrent_first_display_is_charged_once(trip, monkeypatch):
    prepared(trip, monkeypatch)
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
    assert Interaction.objects.count() == InterviewSession.objects.count() == 1
    assert BudgetLedger.objects.get().spent_steps == 1
    assert BudgetLedger.objects.get().reserved_steps == 3


def test_not_applicable_releases_slot_without_display(trip, monkeypatch):
    def modify(response):
        ref = response["funnels"][0]["scope_ref"]
        replacement = substitute(response, {ref: "funnel:trip_context"})
        response.clear()
        response.update(replacement)
        funnel = response["funnels"][0]
        funnel["scope_kind"] = "trip"
        choice = funnel["steps"][2]["variants"][0]
        choice.update(kind="not_applicable", question=None, photo_ids=[])

    prepared(trip, monkeypatch, modify)
    answer(trip, current(trip), status="skipped")
    answer(trip, current(trip), status="skipped")
    fourth = current(trip)
    assert fourth["interaction"]["stage"] == 4
    invisible = Interaction.objects.get(stage_number=3)
    assert invisible.displayed_at is None and invisible.answer.status == "not_applicable"
    assert fourth["budget"]["spent_steps"] == 3
    assert fourth["budget"]["reserved_steps"] == 0
    assert not Claim.objects.exists()
    assert not ComponentRequest.objects.filter(role="hero").exists()


def test_refused_effect_rolls_back_answer_and_prior_claim(trip, monkeypatch):
    prepared(trip, monkeypatch)
    answer(trip, current(trip), status="skipped")
    second = current(trip)
    original_count = Evidence.objects.count()

    def refuse(*args, **kwargs):
        raise ApiError("invalid_contract", "Synthetic refusal", 422)

    monkeypatch.setattr(effects.knowledge, "create_request", refuse)
    with pytest.raises(ApiError) as error:
        answer(trip, second, option_ids=["spicy"])
    assert error.value.status == 422
    assert not Claim.objects.exists()
    assert Evidence.objects.count() == original_count
    assert Answer.objects.count() == 1
    assert current(trip) == second


@pytest.mark.django_db(transaction=True)
def test_stop_racing_answer_never_reopens_session(trip, monkeypatch):
    prepared(trip, monkeypatch)
    first = current(trip)
    ready = Barrier(2)

    def send():
        try:
            ready.wait(timeout=10)
            try:
                answer(trip, first, option_ids=["mixed"])
                return "accepted"
            except ApiError as error:
                assert error.status == 409
                return "blocked"
        finally:
            connections.close_all()

    def stop():
        try:
            ready.wait(timeout=10)
            return session.stop(trip.owner, trip.pk, revision=1, key="race-stop")
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        sent = pool.submit(send)
        stopped = pool.submit(stop)
        result = sent.result(timeout=15)
        assert stopped.result(timeout=15)["stopped"]
    assert current(trip)["interaction"] is None
    assert current(trip)["stopped"]
    assert Claim.objects.count() == (1 if result == "accepted" else 0)
    assert Answer.objects.count() == Claim.objects.count()
    assert BudgetLedger.objects.get().spent_steps == 1
    assert BudgetLedger.objects.get().reserved_steps == 0
