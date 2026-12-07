"""PR-15 source capture on the existing real DB/fixture pipeline."""

from copy import deepcopy

import pytest
from django.contrib.auth import get_user_model

from tests.test_editorial_corrections import edit, ready
from tests.test_interpretation_flow import response_for, run_fixture, submitted
from tests.test_interview_session import answer, current, prepared
from travelbook.core.errors import ApiError
from travelbook.editorial import snapshot
from travelbook.editorial.models import KnowledgeSnapshot
from travelbook.gateway.models import ModelCall
from travelbook.interview import session
from travelbook.knowledge.models import PhotoAnalysis

pytestmark = pytest.mark.django_db


def test_complete_index_exact_original_and_protected_photo(trip, monkeypatch):
    topics, corpus = prepared(trip, monkeypatch)
    answer(trip, current(trip), option_ids=["mixed"])
    answer(trip, current(trip), option_ids=["spicy"])
    selected = corpus.asset_refs[1]
    answer(trip, current(trip), asset_id=selected)
    original = "  Мне запомнился продавец.\nНе было фото этого события.  "
    receipt, job = submitted(trip, text=original, scope=topics.local_refs["topic:food"])
    session.stop(trip.owner, trip.pk, revision=1, key="stop")
    calls = ModelCall.objects.count()
    row = snapshot.capture(trip.owner, trip.pk, revision=1)
    assert snapshot.capture(trip.owner, trip.pk, revision=1).pk == row.pk
    data = row.data
    assert {item["asset_id"] for item in data["photo_descriptions"]} == set(corpus.asset_refs)
    assert data["protected_refs"] == [selected]
    assert len(data["component_capabilities"]) == 39
    ref = f"answer:{receipt['answer_id']}"
    original_row = next(item for item in data["raw_answers"] if item["answer_ref"] == ref)
    assert original_row["text"] == original
    assert data["source_index"][ref]["state"] == "available"
    assert data["pending_originals"] == [{"ref": ref, "status": "queued"}]
    assert not data["source_complete"]
    assert ModelCall.objects.count() == calls
    assert row.content_hash == snapshot.digest(data)
    assert job.payload["ref"] == ref


def test_late_interpretation_creates_new_snapshot_without_overwriting_old(trip, monkeypatch):
    topics, corpus = prepared(trip, monkeypatch)
    topic = topics.local_refs["topic:food"]
    _, job = submitted(trip, scope=topic)
    session.stop(trip.owner, trip.pk, revision=1, key="stop")
    before = snapshot.capture(trip.owner, trip.pk, revision=1)
    response = response_for(job, topic, corpus.asset_refs[0])
    run_fixture(trip, job, response, monkeypatch)
    after = snapshot.capture(trip.owner, trip.pk, revision=1)
    assert after.pk != before.pk and after.content_hash != before.content_hash
    assert after.data["pending_originals"] == []
    assert len(after.data["memories"]) == 1
    assert after.data["memories"][0]["event_asset_ids"] == []
    assert after.data["memories"][0]["context_asset_ids"] == [corpus.asset_refs[0]]
    assert after.data["claims"][0]["excerpt"] == "Продавец предложил самому приготовить блинчик."
    before.refresh_from_db()
    assert before.data["memories"] == []
    assert KnowledgeSnapshot.objects.count() == 2


def test_owner_revision_and_coverage_refused(trip, monkeypatch):
    _, corpus = prepared(trip, monkeypatch)
    session.stop(trip.owner, trip.pk, revision=1, key="stop")
    stranger = get_user_model().objects.create_user(username="snapshot-stranger")
    with pytest.raises(ApiError) as forbidden:
        snapshot.capture(stranger, trip.pk, revision=1)
    assert forbidden.value.status == 404
    with pytest.raises(ApiError) as stale:
        snapshot.capture(trip.owner, trip.pk, revision=2)
    assert stale.value.status == 409
    missing = corpus.asset_refs[-1]
    PhotoAnalysis.objects.filter(asset_ref=missing).delete()
    with pytest.raises(ApiError) as incomplete:
        snapshot.capture(trip.owner, trip.pk, revision=1)
    assert incomplete.value.details["missing_asset_refs"] == [missing]
    assert not KnowledgeSnapshot.objects.exists()


def test_literary_source_gate_requires_closed_and_complete_current_snapshot(trip, monkeypatch):
    topics, corpus = prepared(trip, monkeypatch)
    with pytest.raises(ApiError) as open_interview:
        snapshot.require_ready(trip.owner, trip.pk, revision=1)
    assert open_interview.value.status == 409
    session.stop(trip.owner, trip.pk, revision=1, key="stop")
    topic = topics.local_refs["topic:food"]
    _, job = submitted(trip, scope=topic)
    before = snapshot.capture(trip.owner, trip.pk, revision=1)
    with pytest.raises(ApiError) as pending:
        snapshot.require_ready(trip.owner, trip.pk, revision=1)
    assert pending.value.details["pending_originals"] == before.data["pending_originals"]
    run_fixture(trip, job, response_for(job, topic, corpus.asset_refs[0]), monkeypatch)
    current_source = snapshot.require_ready(trip.owner, trip.pk, revision=1)
    assert current_source.data["source_complete"]
    assert current_source.data["source_corpus_refs"] == sorted(corpus.asset_refs)
    with pytest.raises(ApiError) as stale:
        snapshot.require_ready(trip.owner, trip.pk, revision=1, expected_hash=before.content_hash)
    assert stale.value.status == 409
    assert (
        snapshot.require_ready(
            trip.owner, trip.pk, revision=1, expected_hash=current_source.content_hash
        ).pk
        == current_source.pk
    )


def test_literary_source_gate_retains_protected_and_excluded_ids(trip, monkeypatch):
    base = ready(trip, monkeypatch)
    hero = base.data["photo_descriptions"][0]["asset_id"]
    memory = base.data["memories"][0]["memory_ref"]
    preview = edit(trip, protect=[hero], exclude=[memory])
    edit(trip, protect=[hero], exclude=[memory], preview_hash=preview["preview_hash"], key="seal")
    row = snapshot.require_ready(trip.owner, trip.pk, revision=2)
    assert row.data["source_corpus_refs"] == base.data["source_corpus_refs"]
    assert hero in row.data["protected_refs"]
    assert row.data["source_index"][memory]["state"] == "excluded"
    assert row.data["source_complete"]
    replay = snapshot.require_ready(
        trip.owner, trip.pk, revision=2, expected_hash=row.content_hash
    )
    assert replay.pk == row.pk
    with pytest.raises(ApiError) as stale:
        snapshot.require_ready(trip.owner, trip.pk, revision=1)
    assert stale.value.status == 409


def test_reindex_detects_silent_corpus_loss(trip, monkeypatch):
    base = ready(trip, monkeypatch)
    data = deepcopy(base.data)
    missing = data["photo_descriptions"].pop()["asset_id"]
    snapshot.reindex(data)
    assert {"code": "missing_corpus_asset", "ref": missing} in data["diagnostics"]
    assert not data["source_complete"]
    assert missing in base.data["source_corpus_refs"]
