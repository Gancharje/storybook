"""PR-15: explicit, versioned exclusion/protection transaction and stale CAS."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.contrib.auth import get_user_model
from django.db import connections

from tests.handoff import example
from tests.test_api_trips import api, token
from tests.test_interpretation_flow import response_for, run_fixture, submitted
from tests.test_interview_session import answer, current, prepared
from travelbook.core.errors import ApiError
from travelbook.editorial import corrections, snapshot
from travelbook.editorial.models import EditorialEdit, KnowledgeSnapshot
from travelbook.gateway.models import ModelCall
from travelbook.interview import session
from travelbook.interview.models import Answer
from travelbook.jobs import services as jobs
from travelbook.jobs.interface import PreparedResult
from travelbook.jobs.models import Job, State
from travelbook.knowledge.models import Claim
from travelbook.trips.models import Revision

pytestmark = pytest.mark.django_db


def ready(trip, monkeypatch):
    topics, corpus = prepared(trip, monkeypatch)
    session.stop(trip.owner, trip.pk, revision=1, key="stop")
    topic = topics.local_refs["topic:food"]
    _, job = submitted(trip, scope=topic)
    run_fixture(trip, job, response_for(job, topic, corpus.asset_refs[0]), monkeypatch)
    assert job.status == State.SUCCEEDED, job.error_code
    return snapshot.capture(trip.owner, trip.pk, revision=1)


def edit(trip, *, revision=1, exclude=None, protect=None, **kwargs):
    return corrections.edit(
        trip.owner,
        trip.pk,
        revision=revision,
        exclude=exclude or [],
        protect=protect or [],
        **kwargs,
    )


def test_confirmed_edits_create_revisions_and_keep_history(trip, monkeypatch):
    base = ready(trip, monkeypatch)
    memory = base.data["memories"][0]["memory_ref"]
    original = base.data["raw_answers"][0]["text"]
    calls = ModelCall.objects.count()
    preview = edit(trip, protect=[memory])
    assert not preview["applied"] and preview["next_revision"] == 2
    assert Revision.objects.count() == 1
    approved = edit(trip, protect=[memory], preview_hash=preview["preview_hash"], key="protect")
    assert approved["applied"] and approved["revision"] == 2
    replay = edit(trip, protect=[memory], preview_hash=preview["preview_hash"], key="protect")
    assert replay == approved
    trip.refresh_from_db()
    assert trip.phase == "editing" and trip.current_revision == 2
    assert trip.stage_status == "stale"
    second = snapshot.capture(trip.owner, trip.pk, revision=2)
    assert second.data["source_revision"] == 1
    assert second.data["parent_snapshot_hash"] == base.content_hash
    assert memory in second.data["protected_refs"]
    assert second.data["raw_answers"][0]["text"] == original
    preview = edit(trip, revision=2, exclude=[memory])
    third = edit(
        trip, revision=2, exclude=[memory], preview_hash=preview["preview_hash"], key="exclude"
    )
    assert third["revision"] == 3
    newest = snapshot.capture(trip.owner, trip.pk, revision=3)
    assert newest.data["source_revision"] == 1
    assert newest.data["parent_snapshot_hash"] == second.content_hash
    assert newest.data["memories"] == []
    assert newest.data["source_index"][memory]["state"] == "excluded"
    base.refresh_from_db()
    second.refresh_from_db()
    assert base.data["raw_answers"][0]["text"] == second.data["raw_answers"][0]["text"]
    assert Answer.objects.get().text == original
    assert EditorialEdit.objects.count() == 2 and KnowledgeSnapshot.objects.count() == 3
    assert ModelCall.objects.count() == calls


def test_preview_required_pending_and_changed_revision_refused(trip, monkeypatch):
    topics, _ = prepared(trip, monkeypatch)
    target = topics.local_refs["topic:food"]
    with pytest.raises(ApiError) as open_interview:
        edit(trip, exclude=[target])
    assert open_interview.value.status == 409
    session.stop(trip.owner, trip.pk, revision=1, key="stop")
    _, job = submitted(trip, scope=target)
    with pytest.raises(ApiError) as pending:
        edit(trip, exclude=[target])
    assert pending.value.details["pending_originals"][0]["ref"] == job.payload["ref"]
    assert Revision.objects.count() == 1 and not EditorialEdit.objects.exists()


def test_stale_preview_and_idempotency_mismatch_refused(trip, monkeypatch):
    base = ready(trip, monkeypatch)
    ref = base.data["memories"][0]["memory_ref"]
    preview = edit(trip, protect=[ref])
    with pytest.raises(ApiError) as wrong:
        edit(trip, protect=[ref], preview_hash="0" * 64, key="wrong")
    assert wrong.value.status == 409 and Revision.objects.count() == 1
    edit(trip, protect=[ref], preview_hash=preview["preview_hash"], key="valid")
    with pytest.raises(ApiError) as reused:
        edit(trip, exclude=[ref], preview_hash=preview["preview_hash"], key="valid")
    assert reused.value.status == 409
    with pytest.raises(ApiError) as stale:
        edit(trip, exclude=[ref], preview_hash=preview["preview_hash"], key="new")
    assert stale.value.status == 409 and Revision.objects.count() == 2


def test_revision_invalidates_queued_and_late_running_work(trip, monkeypatch):
    base = ready(trip, monkeypatch)
    target = base.data["memories"][0]["memory_ref"]
    common = {
        "revision": 1,
        "operation": "l3",
        "prompt_version": "test-v1",
        "config_version": "offline-fixture-v1",
        "payload": {},
    }
    running = jobs.enqueue(trip, input_hash="a" * 64, **common)
    queued = jobs.enqueue(trip, input_hash="b" * 64, **common)
    lease = jobs.claim(running.pk)
    assert lease is not None
    preview = edit(trip, protect=[target])
    applied = edit(trip, protect=[target], preview_hash=preview["preview_hash"], key="edit")
    assert applied["invalidated_jobs"] == 1
    queued.refresh_from_db()
    assert queued.status == State.STALE and not queued.retryable

    def must_not_apply():
        pytest.fail("A stale job wrote a result.")

    assert not jobs.complete(running.pk, lease.lease_token, PreparedResult(must_not_apply))
    running.refresh_from_db()
    assert running.status == State.STALE
    assert jobs.claim(queued.pk) is None


def test_corrections_api_owner_csrf_and_replay(trip, monkeypatch):
    base = ready(trip, monkeypatch)
    target = base.data["memories"][0]["memory_ref"]
    url = f"/api/v1/trips/{trip.pk}/corrections"
    payload = {"expected_revision": 1, "protect": [target]}
    client = api(trip.owner)
    csrf = token(client)
    stranger = api(get_user_model().objects.create_user("edit-stranger"))
    foreign = stranger.post(
        url, payload, content_type="application/json", HTTP_X_CSRFTOKEN=token(stranger)
    )
    assert foreign.status_code == 404
    assert client.post(url, payload, content_type="application/json").status_code == 403
    response = client.post(url, payload, content_type="application/json", HTTP_X_CSRFTOKEN=csrf)
    assert response.status_code == 200 and not response.json()["applied"]
    payload["preview_hash"] = response.json()["preview_hash"]
    response = client.post(
        url,
        payload,
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_IDEMPOTENCY_KEY="apply-edit",
    )
    assert response.status_code == 200 and response.json()["applied"]
    assert response["Cache-Control"] == "private, no-store"
    replay = client.post(
        url + "/",
        payload,
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_IDEMPOTENCY_KEY="apply-edit",
    )
    assert replay.json() == response.json()


@pytest.mark.django_db(transaction=True)
def test_concurrent_confirmations_can_advance_only_once(trip, monkeypatch):
    base = ready(trip, monkeypatch)
    ref = base.data["memories"][0]["memory_ref"]
    preview = edit(trip, protect=[ref])
    ready_to_edit = Barrier(2)

    def commit(key):
        try:
            ready_to_edit.wait(timeout=10)
            return edit(trip, protect=[ref], preview_hash=preview["preview_hash"], key=key)
        except ApiError as error:
            return error.status
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(commit, key) for key in ["a", "b"]]
        results = [future.result(timeout=30) for future in futures]
    assert sum(isinstance(item, dict) for item in results) == 1
    assert 409 in results
    assert EditorialEdit.objects.count() == 1
    assert Revision.objects.count() == 2


def test_text_correction_via_api_and_confirmed_new_revision(trip, monkeypatch):
    topics, _ = prepared(trip, monkeypatch)
    topic = topics.local_refs["topic:food"]
    answer(trip, current(trip), option_ids=["mixed"])
    old_answer = answer(trip, current(trip), option_ids=["spicy"])
    prior = Claim.objects.get(predicate="sensory")
    prior_ref = f"claim:{prior.pk}"
    session.stop(trip.owner, trip.pk, revision=1, key="stop")
    before = snapshot.capture(trip.owner, trip.pk, revision=1)
    original = "  Нет, блюда совсем не были острыми.  "
    url = f"/api/v1/trips/{trip.pk}/corrections"
    client = api(trip.owner)
    csrf = token(client)
    payload = {
        "expected_revision": 1,
        "text": original,
        "corrects_claim_ref": prior_ref,
        "scope_ref": topic,
    }
    response = client.post(
        url,
        payload,
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_IDEMPOTENCY_KEY="text-correction",
    )
    assert response.status_code == 202
    ref = response.json()["correction_answer_ref"]
    job = Job.objects.get(pk=response.json()["job_id"])
    assert job.payload["ref"] == ref
    assert Answer.objects.get(pk=response.json()["answer_id"]).text == original
    with pytest.raises(ApiError) as pending:
        corrections.edit(
            trip.owner, trip.pk, revision=1, exclude=[], protect=[], correction_answer_ref=ref
        )
    assert pending.value.status == 409
    output = example("l4")
    output["claims"][0].update(
        subject_ref=prior.subject_ref,
        scope_ref=prior.scope_ref,
        predicate=prior.predicate,
        value="not_spicy",
        source_refs=[ref],
        exact_excerpt=original.strip(),
    )
    output["memories"] = []
    output["requests"] = []
    run_fixture(trip, job, output, monkeypatch)
    assert job.status == State.SUCCEEDED, job.error_code
    replacement = Claim.objects.get(supersedes=prior)
    review = client.get(url).json()
    assert review["text_corrections"] == [
        {
            "answer_ref": ref,
            "corrects_claim_ref": prior_ref,
            "status": "succeeded",
            "replacement_refs": [f"claim:{replacement.pk}"],
        }
    ]
    old_ref = f"answer:{old_answer['answer_id']}"
    old_review = client.get(url, {"ref": old_ref}).json()
    assert old_review["source"]["superseded_claim_refs"] == [prior_ref]
    request = {"expected_revision": 1, "correction_answer_ref": ref}
    preview = client.post(url, request, content_type="application/json", HTTP_X_CSRFTOKEN=csrf)
    assert preview.status_code == 200 and not preview.json()["applied"]
    request["preview_hash"] = preview.json()["preview_hash"]
    applied = client.post(
        url,
        request,
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_IDEMPOTENCY_KEY="confirm-correction",
    )
    assert applied.status_code == 200 and applied.json()["revision"] == 2
    latest = snapshot.capture(trip.owner, trip.pk, revision=2)
    assert latest.data["confirmed_text_corrections"][0]["replacement_ref"] == (
        f"claim:{replacement.pk}"
    )
    assert snapshot.read_ref(latest.data, ref)["text"] == original
    assert client.get(url, {"ref": prior_ref}).status_code == 404
    assert client.get(url, {"ref": f"claim:{replacement.pk}"}).json()["source"]["value"] == (
        "not_spicy"
    )
    before.refresh_from_db()
    assert snapshot.read_ref(before.data, prior_ref)["value"] == "some_dishes_too_spicy"
    assert client.get(url).json()["revision"] == 2
    replay = client.post(
        url,
        payload,
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_IDEMPOTENCY_KEY="text-correction",
    )
    assert replay.status_code == 202 and replay.json() == response.json()
    changed = client.post(
        url,
        {**payload, "text": "Other words."},
        content_type="application/json",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_IDEMPOTENCY_KEY="text-correction",
    )
    assert changed.status_code == 409
    assert ModelCall.objects.filter(operation="l4").count() == 1


def test_current_review_exclusion_and_owner_boundary(trip, monkeypatch):
    base = ready(trip, monkeypatch)
    memory = base.data["memories"][0]["memory_ref"]
    ref = base.data["photo_descriptions"][0]["asset_id"]
    preview = edit(trip, exclude=[memory])
    edit(trip, exclude=[memory], preview_hash=preview["preview_hash"], key="exclude")
    url = f"/api/v1/trips/{trip.pk}/corrections"
    client = api(trip.owner)
    current_review = client.get(url)
    assert current_review.status_code == 200
    assert current_review["Cache-Control"] == "private, no-store"
    assert current_review.json()["revision"] == 2
    assert client.get(url, {"ref": memory}).status_code == 404
    assert client.get(url, {"ref": ref}).json()["source"]["asset_id"] == ref
    stranger = api(get_user_model().objects.create_user("review-stranger"))
    assert stranger.get(url).status_code == 404
    assert stranger.get(url, {"ref": ref}).status_code == 404
    assert api().get(url).status_code == 401
