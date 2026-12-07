"""New ordinary supplemental memories on an actual DB snapshot, synthetic L4."""

import json
from copy import deepcopy

import pytest

from tests.handoff import example
from tests.test_editorial_corrections import edit
from tests.test_editorial_supplement import append, seal
from tests.test_interpretation_flow import ORIGINAL, response_for, run_fixture, submitted
from tests.test_interview_session import answer, current, prepared
from travelbook.core.errors import ApiError
from travelbook.core.refs import Ref, resolve
from travelbook.editorial import snapshot, supplement
from travelbook.gateway.models import ModelCall
from travelbook.gateway.services import FixtureCompleter
from travelbook.interview import interpretation, session
from travelbook.interview.models import BudgetLedger
from travelbook.jobs import services as jobs
from travelbook.jobs.models import Job, State
from travelbook.knowledge.models import Claim, Memory

pytestmark = pytest.mark.django_db


def queued(trip, monkeypatch):
    _, base = seal(trip, monkeypatch, exclude=True)
    topic = base.data["topics"][0]["topic_ref"]
    photo = base.data["photo_descriptions"][0]["asset_id"]
    saved = append(trip, text=ORIGINAL, scope=topic)
    result = supplement.enqueue(
        trip.owner, trip.pk, revision=3, ref=saved["answer_ref"], key="interpret"
    )
    replay = supplement.enqueue(
        trip.owner, trip.pk, revision=3, ref=saved["answer_ref"], key="interpret"
    )
    assert replay == result
    return base, Job.objects.get(pk=result["job_id"]), topic, photo


def run(trip, job, output, monkeypatch, inspect=None):
    fixture = FixtureCompleter(trip.pk, {("l4", job.payload["ref"]): output})

    def adapter(prompt, **kwargs):
        if inspect:
            inspect(json.loads(prompt.user))
        return fixture(prompt, **kwargs)

    def handler(row):
        return supplement.prepare(row, completer=adapter)

    monkeypatch.setitem(jobs._HANDLERS, "l4", handler)
    jobs.run(job.pk)
    job.refresh_from_db()


def test_projected_story_uses_real_domain_records_and_current_snapshot(trip, monkeypatch):
    base, job, topic, photo = queued(trip, monkeypatch)
    ref = job.payload["ref"]
    before = snapshot.capture(trip.owner, trip.pk, revision=3)
    ledger = BudgetLedger.objects.values().get()
    old = set(base.data["excluded_refs"])

    def inspect(body):
        assert body["previous_original_texts"] == {ref: ORIGINAL}
        assert not old.intersection(body["allowed_refs"])
        assert body["plan"]["stopped"]
        assert body["known_memories"] == []
        assert body["budget"]["remaining_system_steps"] == 0

    run(trip, job, response_for(job, topic, photo), monkeypatch, inspect)
    assert job.status == State.SUCCEEDED, job.error_code
    after = snapshot.capture(trip.owner, trip.pk, revision=3)
    assert after.pk != before.pk
    assert after.data["pending_originals"] == []
    assert set(after.data["excluded_refs"]) == old
    assert after.data["memories"][0]["original_answer_refs"] == [ref]
    assert after.data["memories"][0]["event_asset_ids"] == []
    assert Memory.objects.filter(revision__number=3).count() == 1
    assert snapshot.read_ref(after.data, ref)["interpretation_status"] == "succeeded"
    assert after.data["available_component_requests"]
    assert BudgetLedger.objects.values().get() == ledger
    assert not resolve(trip.pk, Ref.parse(topic), revision=3).ok
    before.refresh_from_db()
    assert before.data["pending_originals"]
    calls = ModelCall.objects.count()
    jobs.run(job.pk)
    assert ModelCall.objects.count() == calls


def test_projected_story_rejects_excluded_reference_and_keeps_original(trip, monkeypatch):
    base, job, topic, photo = queued(trip, monkeypatch)
    output = response_for(job, topic, photo)
    excluded = next(ref for ref in base.data["excluded_refs"] if ref.startswith("memory:"))
    output["claims"][0]["subject_ref"] = excluded
    run(trip, job, output, monkeypatch)
    assert job.status == State.FAILED
    assert job.error_code == "invalid_contract"
    current = snapshot.capture(trip.owner, trip.pk, revision=3)
    assert current.data["pending_originals"] == [
        {"ref": job.payload["ref"], "status": "unprocessed"}
    ]
    assert not Memory.objects.filter(revision__number=3).exists()


def test_offline_worker_pauses_without_spend(trip, monkeypatch):
    _, job, _, _ = queued(trip, monkeypatch)
    # The acquisition fixture replaced the L4 handler during preparation.
    # Restore the registered production dispatcher for this offline test.
    monkeypatch.setitem(jobs._HANDLERS, "l4", interpretation.worker_prepare)
    calls = ModelCall.objects.count()
    jobs.run(job.pk)
    job.refresh_from_db()
    assert job.status == State.PAUSED and job.retryable, job.error_code
    assert ModelCall.objects.count() == calls
    with pytest.raises(ApiError) as duplicate:
        supplement.enqueue(trip.owner, trip.pk, revision=3, ref=job.payload["ref"], key="other")
    assert duplicate.value.status == 409


def test_isolated_historical_fact_replaced_without_mutating_previous_record(trip, monkeypatch):
    prepared(trip, monkeypatch)
    answer(trip, current(trip), option_ids=["mixed"])
    old_answer = answer(trip, current(trip), option_ids=["spicy"])
    prior = Claim.objects.get(predicate="sensory")
    target = f"claim:{prior.pk}"
    session.stop(trip.owner, trip.pk, revision=1, key="stop")
    base = snapshot.capture(trip.owner, trip.pk, revision=1)
    photo = base.data["photo_descriptions"][0]["asset_id"]
    preview = edit(trip, protect=[photo])
    edit(trip, protect=[photo], preview_hash=preview["preview_hash"], key="seal")
    original = "Нет, блюда совсем не были острыми."
    saved = append(trip, text=original, corrects=target, scope=prior.scope_ref)
    ref = saved["answer_ref"]
    result = supplement.enqueue(trip.owner, trip.pk, revision=3, ref=ref, key="interpret")
    job = Job.objects.get(pk=result["job_id"])
    output = example("l4")
    output["claims"][0].update(
        subject_ref=prior.subject_ref,
        scope_ref=prior.scope_ref,
        predicate=prior.predicate,
        value="not_spicy",
        source_refs=[ref],
        exact_excerpt=original,
    )
    output["memories"] = []
    output["requests"] = []

    def inspect(body):
        assert body["explicit_correction_target"]["claim_ref"] == target
        assert body["previous_original_texts"] == {ref: original}

    run(trip, job, output, monkeypatch, inspect)
    assert job.status == State.SUCCEEDED, job.error_code
    replacement = Claim.objects.get(supersedes=prior)
    replacement_ref = f"claim:{replacement.pk}"
    after = snapshot.capture(trip.owner, trip.pk, revision=3)
    assert after.data["pending_originals"] == []
    assert after.data["source_index"][target]["state"] == "excluded"
    assert snapshot.read_ref(after.data, replacement_ref)["value"] == "not_spicy"
    old_ref = f"answer:{old_answer['answer_id']}"
    assert snapshot.read_ref(after.data, old_ref)["superseded_claim_refs"] == [target]
    assert all(
        target not in {*row["source_refs"], *row["payload_refs"]}
        for row in after.data["available_component_requests"]
    )
    prior.refresh_from_db()
    assert prior.status == Claim.Status.USER_CONFIRMED
    assert prior.value == "some_dishes_too_spicy"
    assert snapshot.read_ref(base.data, target)["value"] == prior.value


@pytest.mark.parametrize("drop_original", [False, True])
def test_linked_fact_reconciles_memory_in_snapshot_only(trip, monkeypatch, drop_original):
    _, base = seal(trip, monkeypatch)
    target = base.data["claims"][0]
    memory = base.data["memories"][0]
    memory_ref = memory["memory_ref"]
    original = "Продавец не предлагал готовить блинчик."
    saved = append(trip, corrects=target["claim_ref"], text=original)
    ref = saved["answer_ref"]
    result = supplement.enqueue(trip.owner, trip.pk, revision=3, ref=ref, key="interpret")
    job = Job.objects.get(pk=result["job_id"])
    output = example("l4")
    output["claims"][0].update(
        subject_ref=target["subject_ref"],
        scope_ref=target["scope_ref"],
        predicate=target["predicate"],
        value=False,
        source_refs=[ref],
        exact_excerpt=original,
    )
    output["memories"][0].update(
        existing_ref=memory_ref,
        original_answer_refs=[*memory["original_answer_refs"], ref],
        summary=original,
        claim_refs=["claim:k01"],
        topic_refs=memory["topic_refs"],
        event_asset_ids=memory["event_asset_ids"],
        context_asset_ids=memory["context_asset_ids"],
        visual_constraints=memory["visual_constraints"],
        priority=memory["priority"],
    )
    output["requests"] = []
    if drop_original:
        output["memories"][0]["original_answer_refs"] = [ref]
    before = snapshot.capture(trip.owner, trip.pk, revision=3)

    def inspect(body):
        assert body["explicit_correction_target"]["memory_refs"] == [memory_ref]
        assert set(body["previous_original_texts"]) == {*memory["original_answer_refs"], ref}

    run(trip, job, output, monkeypatch, inspect)
    latest = snapshot.capture(trip.owner, trip.pk, revision=3)
    historical = Memory.objects.get(pk=Ref.parse(memory_ref).id)
    assert historical.summary == memory["summary"]
    assert historical.original_answer_refs == memory["original_answer_refs"]
    assert historical.claims.count() == 1
    if drop_original:
        assert job.status == State.FAILED
        assert latest.pk == before.pk
        assert latest.data["pending_originals"]
        assert Claim.objects.count() == 1
        return
    assert job.status == State.SUCCEEDED, job.error_code
    assert latest.pk != before.pk
    updated = snapshot.read_ref(latest.data, memory_ref)
    assert updated["summary"] == original
    assert updated["original_answer_refs"] == [*memory["original_answer_refs"], ref]
    assert updated["event_asset_ids"] == memory["event_asset_ids"]
    assert updated["context_asset_ids"] == memory["context_asset_ids"]
    assert len(latest.data["memories"]) == 1
    new_claim = snapshot.read_ref(latest.data, updated["claim_refs"][0])
    assert new_claim["supersedes_ref"] == target["claim_ref"]
    assert new_claim["value"] is False
    assert latest.data["source_index"][target["claim_ref"]]["state"] == "excluded"
    assert not latest.data["pending_originals"]
    assert not latest.data["available_component_requests"] or all(
        memory_ref not in {row["subject_ref"], row["scope_ref"]}
        for row in latest.data["available_component_requests"]
    )
    assert snapshot.read_ref(base.data, memory_ref)["summary"] == memory["summary"]


@pytest.mark.parametrize("omit_second", [False, True])
def test_shared_fact_reconciles_every_affected_memory(trip, monkeypatch, omit_second):
    topics, corpus = prepared(trip, monkeypatch)
    topic = topics.local_refs["topic:food"]
    session.stop(trip.owner, trip.pk, revision=1, key="stop")
    _, job = submitted(trip, scope=topic)
    initial = response_for(job, topic, corpus.asset_refs[0])
    second = deepcopy(initial["memories"][0])
    second.update(local_id="m02", summary="Другой аспект этого воспоминания.")
    initial["memories"].append(second)
    run_fixture(trip, job, initial, monkeypatch)
    assert job.status == State.SUCCEEDED, job.error_code
    base = snapshot.capture(trip.owner, trip.pk, revision=1)
    target = base.data["claims"][0]
    memories = base.data["memories"]
    assert len(memories) == 2
    assert all(row["claim_refs"] == [target["claim_ref"]] for row in memories)
    protected = [row["memory_ref"] for row in memories]
    preview = edit(trip, protect=protected)
    edit(trip, protect=protected, preview_hash=preview["preview_hash"], key="seal")
    original = "Продавец не предлагал готовить блинчик."
    saved = append(trip, corrects=target["claim_ref"], text=original)
    ref = saved["answer_ref"]
    ticket = supplement.enqueue(trip.owner, trip.pk, revision=3, ref=ref, key="interpret")
    job = Job.objects.get(pk=ticket["job_id"])
    output = example("l4")
    output["claims"][0].update(
        subject_ref=target["subject_ref"],
        scope_ref=target["scope_ref"],
        predicate=target["predicate"],
        value=False,
        source_refs=[ref],
        exact_excerpt=original,
    )
    output["memories"] = []
    output["requests"] = []
    for index, memory in enumerate(memories):
        row = deepcopy(example("l4")["memories"][0])
        row.update(
            local_id=f"update{index}",
            existing_ref=memory["memory_ref"],
            original_answer_refs=[*memory["original_answer_refs"], ref],
            summary=original,
            claim_refs=["claim:k01"],
            topic_refs=memory["topic_refs"],
            event_asset_ids=memory["event_asset_ids"],
            context_asset_ids=memory["context_asset_ids"],
            visual_constraints=memory["visual_constraints"],
            priority=memory["priority"],
        )
        output["memories"].append(row)
    if omit_second:
        output["memories"].pop()
    before = snapshot.capture(trip.owner, trip.pk, revision=3)
    run(trip, job, output, monkeypatch)
    latest = snapshot.capture(trip.owner, trip.pk, revision=3)
    if omit_second:
        assert job.status == State.FAILED
        assert latest.pk == before.pk
        assert latest.data["pending_originals"]
        assert Claim.objects.count() == 1
        return
    assert job.status == State.SUCCEEDED, job.error_code
    replacement = Claim.objects.get(supersedes__pk=Ref.parse(target["claim_ref"]).id)
    assert latest.data["pending_originals"] == []
    assert set(protected) <= set(latest.data["protected_refs"])
    assert latest.data["source_index"][target["claim_ref"]]["state"] == "excluded"
    for old in memories:
        current_memory = snapshot.read_ref(latest.data, old["memory_ref"])
        assert current_memory["summary"] == original
        assert current_memory["claim_refs"] == [f"claim:{replacement.pk}"]
        assert current_memory["original_answer_refs"] == [*old["original_answer_refs"], ref]
        historical = Memory.objects.get(pk=Ref.parse(old["memory_ref"]).id)
        assert historical.summary == old["summary"]
        assert historical.claims.count() == 1
    assert snapshot.require_ready(trip.owner, trip.pk, revision=3).pk == latest.pk
