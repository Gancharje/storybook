"""New ordinary supplemental memories on an actual DB snapshot, synthetic L4."""

import json

import pytest

from tests.test_editorial_supplement import append, seal
from tests.test_interpretation_flow import ORIGINAL, response_for
from travelbook.core.errors import ApiError
from travelbook.core.refs import Ref, resolve
from travelbook.editorial import snapshot, supplement
from travelbook.gateway.models import ModelCall
from travelbook.gateway.services import FixtureCompleter
from travelbook.interview.models import BudgetLedger
from travelbook.jobs import services as jobs
from travelbook.jobs.models import Job, State
from travelbook.knowledge.models import Memory

pytestmark = pytest.mark.django_db


def queued(trip, monkeypatch):
    _, base = seal(trip, monkeypatch, exclude=True)
    topic = base.data["topics"][0]["topic_ref"]
    photo = base.data["photo_descriptions"][0]["asset_id"]
    saved = append(trip, text=ORIGINAL, scope=topic)
    result = supplement.enqueue(
        trip.owner, trip.pk, revision=3, ref=saved["answer_ref"], key="interpret"
    )
    assert supplement.enqueue(
        trip.owner, trip.pk, revision=3, ref=saved["answer_ref"], key="interpret"
    ) == result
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
    calls = ModelCall.objects.count()
    jobs.run(job.pk)
    job.refresh_from_db()
    assert job.status == State.PAUSED and job.retryable
    assert ModelCall.objects.count() == calls
    with pytest.raises(ApiError) as duplicate:
        supplement.enqueue(
            trip.owner, trip.pk, revision=3, ref=job.payload["ref"], key="other"
        )
    assert duplicate.value.status == 409
