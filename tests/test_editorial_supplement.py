"""Post-edit originals use the same session limit and never restore excluded sources."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.contrib.auth import get_user_model
from django.db import connections

from tests.test_api_trips import api, token
from tests.test_editorial_corrections import edit, ready
from travelbook.core.errors import ApiError
from travelbook.editorial import corrections, snapshot, supplement
from travelbook.editorial.models import EditorialEdit, SupplementInterpretation
from travelbook.gateway.models import ModelCall
from travelbook.interview.models import Answer, BudgetLedger, InterviewSession
from travelbook.jobs.models import Job, State
from travelbook.trips.models import Revision

pytestmark = pytest.mark.django_db


def seal(trip, monkeypatch, *, exclude=False):
    base = ready(trip, monkeypatch)
    ref = base.data["memories"][0]["memory_ref"]
    changes = {"exclude": [ref]} if exclude else {"protect": [ref]}
    preview = edit(trip, **changes)
    edit(trip, **changes, preview_hash=preview["preview_hash"], key="seal")
    return base, snapshot.capture(trip.owner, trip.pk, revision=2)


def append(trip, *, revision=2, key="supplement", text="A new memory.", scope="", corrects=""):
    return corrections.submit_text(
        trip.owner,
        trip.pk,
        revision=revision,
        key=key,
        text=text,
        scope_ref=scope,
        corrects_claim_ref=corrects,
    )


def test_append_after_exclusion_preserves_history_and_budget(trip, monkeypatch):
    _, base = seal(trip, monkeypatch, exclude=True)
    excluded = set(base.data["excluded_refs"])
    text = "  Вспомнился ещё один случай.\nФотографии нет.  "
    counts = (Job.objects.count(), ModelCall.objects.count())
    ledger = BudgetLedger.objects.values().get()
    response = append(trip, text=text)
    assert response["revision"] == 3 and not response["source_complete"]
    assert response["interpretation_status"] == "unprocessed"
    assert "job_id" not in response
    ref = response["answer_ref"]
    newest = snapshot.capture(trip.owner, trip.pk, revision=3)
    assert set(newest.data["excluded_refs"]) == excluded
    assert newest.data["source_revision"] == 1
    assert newest.data["parent_snapshot_hash"] == base.content_hash
    assert newest.data["pending_originals"] == [{"ref": ref, "status": "unprocessed"}]
    assert ref in newest.data["protected_refs"]
    assert snapshot.read_ref(newest.data, ref)["text"] == text
    assert newest.data["memories"] == base.data["memories"]
    assert newest.data["claims"] == base.data["claims"]
    row = Answer.objects.get(pk=response["answer_id"])
    assert row.text == text and row.editorial_revision.number == 3
    assert row.story_session.plan.revision.number == 1
    assert row.story_session.stopped
    assert InterviewSession.objects.count() == 1
    assert BudgetLedger.objects.values().get() == ledger
    assert (Job.objects.count(), ModelCall.objects.count()) == counts
    base.refresh_from_db()
    assert ref not in base.data["source_index"]
    assert append(trip, text=text) == response
    assert Answer.objects.count() == 2 and Revision.objects.count() == 3
    with pytest.raises(ApiError) as changed:
        append(trip, text="Different words.")
    assert changed.value.status == 409


def test_pending_supplement_can_only_be_explicitly_withdrawn(trip, monkeypatch):
    _, base = seal(trip, monkeypatch)
    ref = append(trip)["answer_ref"]
    with pytest.raises(ApiError) as pending:
        edit(trip, revision=3, protect=[base.data["photo_descriptions"][0]["asset_id"]])
    assert pending.value.status == 409
    preview = edit(trip, revision=3, exclude=[ref])
    assert ref not in preview["protected_refs"]
    result = edit(
        trip, revision=3, exclude=[ref], preview_hash=preview["preview_hash"], key="withdraw"
    )
    assert result["revision"] == 4
    newest = snapshot.capture(trip.owner, trip.pk, revision=4)
    assert not newest.data["pending_originals"]
    assert newest.data["source_index"][ref]["state"] == "excluded"
    assert Answer.objects.count() == 2
    assert Answer.objects.get(editorial_revision__number=3).text == "A new memory."


def test_excluded_scope_and_claim_not_accepted(trip, monkeypatch):
    old, _ = seal(trip, monkeypatch, exclude=True)
    ref = old.data["memories"][0]["memory_ref"]
    claim = old.data["claims"][0]["claim_ref"]
    for fields in ({"scope": ref}, {"corrects": claim}):
        with pytest.raises(ApiError) as refused:
            append(trip, **fields)
        assert refused.value.status == 400
    assert Revision.objects.count() == 2 and Answer.objects.count() == 1


def test_supplemental_correction_is_not_a_replacement_until_interpreted(trip, monkeypatch):
    _, base = seal(trip, monkeypatch)
    claim = base.data["claims"][0]
    ref = claim["claim_ref"]
    response = append(trip, corrects=ref, text="That was not what happened.")
    newest = snapshot.capture(trip.owner, trip.pk, revision=3)
    assert snapshot.read_ref(newest.data, ref) == claim
    original = snapshot.read_ref(newest.data, response["answer_ref"])
    assert original["corrects_claim_ref"] == ref
    assert original["interpretation_status"] == "unprocessed"
    assert not newest.data["source_complete"]
    assert not newest.data.get("confirmed_text_corrections")


def test_supplement_api_and_historical_quota(trip, monkeypatch):
    _, base = seal(trip, monkeypatch)
    client = api(trip.owner)
    url = f"/api/v1/trips/{trip.pk}/corrections"
    payload = {"expected_revision": 2, "text": "A new story without a photo."}
    stranger = api(get_user_model().objects.create_user("supplement-stranger"))
    foreign = stranger.post(
        url,
        payload,
        content_type="application/json",
        HTTP_X_CSRFTOKEN=token(stranger),
        HTTP_IDEMPOTENCY_KEY="story",
    )
    assert foreign.status_code == 404
    assert client.post(url, payload, content_type="application/json").status_code == 403
    response = client.post(
        url,
        payload,
        content_type="application/json",
        HTTP_X_CSRFTOKEN=token(client),
        HTTP_IDEMPOTENCY_KEY="story",
    )
    assert response.status_code == 201
    ref = response.json()["answer_ref"]
    review = client.get(url, {"ref": ref}).json()
    assert review["source"]["text"] == payload["text"]
    assert not client.get(url).json()["source_complete"]
    original = InterviewSession.objects.get()
    limit = original.plan.revision.limits["max_story_submissions"]
    Answer.objects.bulk_create(
        [
            Answer(story_session=original, status="answered", text="Quota fixture")
            for _ in range(limit - original.stories.count())
        ]
    )
    with pytest.raises(ApiError) as quota:
        append(trip, revision=3, key="over-limit")
    assert quota.value.status == 409
    assert Revision.objects.count() == 3
    assert EditorialEdit.objects.count() == 2
    assert base.data["source_revision"] == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_supplements_one_revision_wins(trip, monkeypatch):
    seal(trip, monkeypatch)
    barrier = Barrier(2)

    def commit(key):
        try:
            barrier.wait(timeout=10)
            return append(trip, key=key)
        except ApiError as error:
            return error.status
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(commit, key) for key in ["one", "two"]]
        results = [future.result(timeout=30) for future in futures]
    assert sum(isinstance(item, dict) for item in results) == 1
    assert 409 in results
    assert Revision.objects.count() == 3
    assert Answer.objects.count() == 2


def test_live_submission_schedules_once_and_reports_current_job(trip, monkeypatch):
    _, base = seal(trip, monkeypatch, exclude=True)
    monkeypatch.setattr(supplement, "automatic_enabled", lambda _data: True)
    calls = ModelCall.objects.count()
    text = "  Вспомнился ещё один случай.  "
    response = append(trip, text=text)
    assert response["interpretation_dispatch"] == "queued"
    job = Job.objects.get(pk=response["job_id"])
    current = snapshot.capture(trip.owner, trip.pk, revision=3)
    assert job.revision == 3 and job.status == State.QUEUED
    assert job.payload == {
        "trigger": "editorial_story",
        "ref": response["answer_ref"],
        "source_hash": current.content_hash,
    }
    assert current.data["excluded_refs"] == base.data["excluded_refs"]
    assert snapshot.read_ref(current.data, response["answer_ref"])["text"] == text
    assert append(trip, text=text) == response
    assert SupplementInterpretation.objects.count() == 1
    assert ModelCall.objects.count() == calls
    assert snapshot.review(trip.owner, trip.pk)["interpretation_jobs"] == [
        {"job_id": str(job.pk), "answer_ref": response["answer_ref"], "status": "queued"}
    ]


def test_live_preflight_refusal_still_saves_original(trip, monkeypatch):
    seal(trip, monkeypatch)
    monkeypatch.setattr(supplement, "automatic_enabled", lambda _data: True)

    def refuse(_data, _original):
        from travelbook.core.errors import conflict

        raise conflict("This correction requires further review.")

    monkeypatch.setattr(supplement, "_correction_plan", refuse)
    count = Job.objects.count()
    response = append(trip)
    assert response["interpretation_dispatch"] == "requires_review"
    assert "job_id" not in response
    assert Job.objects.count() == count
    assert not SupplementInterpretation.objects.exists()
    assert Answer.objects.get(pk=response["answer_id"]).text == "A new memory."
    assert snapshot.capture(trip.owner, trip.pk, revision=3).data["pending_originals"]


def test_live_new_revision_keeps_prior_pending_without_automatic_resubmission(trip, monkeypatch):
    seal(trip, monkeypatch)
    monkeypatch.setattr(supplement, "automatic_enabled", lambda _data: True)
    first = append(trip, text="First original.")
    second = append(trip, revision=3, key="second", text="Second original.")
    assert second["interpretation_dispatch"] == "earlier_original_pending"
    assert "job_id" not in second
    assert Job.objects.get(pk=first["job_id"]).status == State.STALE
    assert SupplementInterpretation.objects.count() == 1
    current = snapshot.capture(trip.owner, trip.pk, revision=4)
    assert [row["ref"] for row in current.data["pending_originals"]] == [
        first["answer_ref"],
        second["answer_ref"],
    ]
    assert snapshot.read_ref(current.data, first["answer_ref"])["text"] == "First original."
    assert snapshot.read_ref(current.data, second["answer_ref"])["text"] == "Second original."
    assert not current.data["source_complete"]
