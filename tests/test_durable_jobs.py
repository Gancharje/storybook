"""Durability and CAS on PostgreSQL, without paid or external calls."""

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Event

import pytest
from django.db import connections, transaction
from django.utils import timezone

from travelbook.core.errors import ApiError
from travelbook.jobs import services
from travelbook.jobs.interface import JobFailure, PreparedResult
from travelbook.jobs.models import Job, RetryReceipt, State

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def handlers(monkeypatch):
    monkeypatch.setattr(services, "_HANDLERS", {})


def enqueue(trip, **changes):
    values = {
        "revision": trip.current_revision,
        "operation": "l1",
        "input_hash": "a" * 64,
        "prompt_version": "l1@1",
        "config_version": "models@1",
        "payload": {"asset_id": "synthetic"},
        **changes,
    }
    return services.enqueue(trip, **values)


def test_one_key_one_notification_after_commit(
    trip, monkeypatch, django_capture_on_commit_callbacks
):
    sent = []
    monkeypatch.setattr(services, "_dispatch", sent.append)
    with django_capture_on_commit_callbacks(execute=True):
        first = enqueue(trip)
        again = enqueue(trip)
        assert sent == []
        assert first.pk == again.pk
    assert sent == [first.pk]
    assert Job.objects.count() == 1
    with pytest.raises(ApiError) as error:
        enqueue(trip, payload={"asset_id": "other"})
    assert error.value.status == 409


def test_rollback_does_not_dispatch(trip, monkeypatch, django_capture_on_commit_callbacks):
    sent = []
    monkeypatch.setattr(services, "_dispatch", sent.append)
    with (
        django_capture_on_commit_callbacks(execute=True),
        pytest.raises(RuntimeError),
        transaction.atomic(),
    ):
        enqueue(trip)
        raise RuntimeError("rollback")
    assert sent == []
    assert Job.objects.count() == 0


def test_claim_redelivery_and_token_cas(trip):
    job = enqueue(trip)
    claimed = services.claim(job.pk)
    assert claimed.attempts == 1
    assert services.claim(job.pk) is None
    assert not services.complete(job.pk, uuid.uuid4(), {"bad": True})
    assert services.heartbeat(job.pk, claimed.lease_token)
    assert services.complete(job.pk, claimed.lease_token, {"ref": "synthetic"})
    assert services.claim(job.pk) is None
    assert not services.complete(job.pk, claimed.lease_token, {"bad": True})
    job.refresh_from_db()
    assert job.status == State.SUCCEEDED
    assert job.result == {"ref": "synthetic"}


def test_revision_change_prevents_domain_commit(trip):
    job = enqueue(trip)
    claimed = services.claim(job.pk)
    trip.current_revision = 2
    trip.save(update_fields=["current_revision"])
    writes = []
    assert not services.complete(
        job.pk,
        claimed.lease_token,
        PreparedResult(lambda: writes.append("forbidden") or {}),
    )
    job.refresh_from_db()
    assert job.status == State.STALE
    assert writes == []


def test_late_commit_refused_after_cancel(trip):
    job = enqueue(trip)
    claimed = services.claim(job.pk)
    services.cancel(trip, job.pk)
    assert not services.complete(job.pk, claimed.lease_token, {})
    job.refresh_from_db()
    assert job.status == State.CANCELED
    assert job.cancel_requested


def test_safe_retry_bounded_and_unknown_never_retried(trip):
    job = enqueue(trip)
    claimed = services.claim(job.pk)
    services.fail(job.pk, claimed.lease_token, JobFailure("not_dispatched", safe_to_retry=True))
    services.retry(trip, job.pk, revision=1)
    second = services.claim(job.pk)
    assert second.attempts == 2
    assert second.lease_token != claimed.lease_token
    services.fail(job.pk, second.lease_token, JobFailure("unknown_outcome", safe_to_retry=True))
    with pytest.raises(ApiError) as error:
        services.retry(trip, job.pk, revision=1)
    assert error.value.status == 409


def test_reconcile_orphan_and_expired_worker(trip, monkeypatch, django_capture_on_commit_callbacks):
    orphan = enqueue(trip)
    running = enqueue(trip, input_hash="b" * 64)
    services.claim(running.pk)
    past = timezone.now() - timedelta(seconds=1)
    Job.objects.filter(pk=orphan.pk).update(dispatch_after=past)
    Job.objects.filter(pk=running.pk).update(lease_until=past)
    sent = []
    monkeypatch.setattr(services, "_dispatch", sent.append)
    with django_capture_on_commit_callbacks(execute=True):
        assert services.reconcile() == {"expired": 1, "renotified": 1}
    assert sent == [orphan.pk]
    running.refresh_from_db()
    assert running.status == State.FAILED
    assert running.error_code == "lease_expired"
    assert not running.retryable


def test_registered_worker_prepares_then_commits_once(trip):
    writes = []
    services.register_handler(
        "l1",
        lambda job: PreparedResult(
            lambda: writes.append(job.pk) or {"reference": "synthetic"},
        ),
    )
    job = enqueue(trip)
    services.run(str(job.pk))
    services.run(str(job.pk))
    assert writes == [job.pk]
    job.refresh_from_db()
    assert job.status == State.SUCCEEDED
    assert services.progress(trip)["counts"]["succeeded"] == 1


def test_missing_handler_is_visible_failure(trip):
    job = enqueue(trip)
    services.run(str(job.pk))
    job.refresh_from_db()
    assert job.status == State.FAILED
    assert job.error_code == "missing_handler"


def test_foreign_retry_and_cancel_refused(trip, django_user_model):
    from travelbook.trips.services import create_trip

    another = create_trip(
        django_user_model.objects.create_user("other"),
        language="en",
        consent=True,
    )
    job = enqueue(trip)
    with pytest.raises(ApiError) as error:
        services.cancel(another, job.pk)
    assert error.value.status == 404
    with pytest.raises(ApiError) as error:
        services.retry(another, job.pk, revision=1)
    assert error.value.status == 404


def test_progress_api_is_current_revision_and_owner_scoped(trip, client, django_user_model):
    first = enqueue(trip)
    claimed = services.claim(first.pk)
    services.fail(first.pk, claimed.lease_token, JobFailure("not_dispatched", safe_to_retry=True))
    enqueue(trip, input_hash="b" * 64, operation="l2", payload={"private": "never sent"})
    url = f"/api/v1/trips/{trip.pk}"
    client.force_login(trip.owner)
    response = client.get(url)
    assert response.status_code == 200
    assert response["Cache-Control"] == "private, no-store"
    progress = response.json()["progress"]
    assert progress["counts"]["failed"] == 1
    assert progress["counts"]["queued"] == 1
    assert progress["stages"]["l1"]["failed"] == 1
    assert progress["stages"]["l2"]["queued"] == 1
    assert progress["errors"] == [{"operation": "l1", "code": "not_dispatched", "count": 1}]
    assert [job["job_id"] for job in progress["retryable_jobs"]] == [str(first.pk)]
    assert b"never sent" not in response.content
    previous = trip.revisions.get(number=1)
    trip.revisions.create(number=2, reason="asset_removed", limits=previous.limits)
    trip.current_revision = 2
    trip.save(update_fields=["current_revision"])
    assert not any(client.get(url).json()["progress"]["counts"].values())
    stranger = django_user_model.objects.create_user("stranger")
    client.force_login(stranger)
    assert client.get(url).status_code == 404


@pytest.mark.django_db(transaction=True)
def test_concurrent_enqueue_and_claim_have_one_winner(trip, monkeypatch):
    monkeypatch.setattr(services, "_dispatch", lambda _job_id: None)
    barrier = Barrier(2)
    trip_id = trip.pk
    trip_model = type(trip)

    def submit():
        try:
            local_trip = trip_model.objects.get(pk=trip_id)
            barrier.wait(timeout=10)
            return enqueue(local_trip).pk
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = [pool.submit(submit) for _ in range(2)]
        job_id = first.result(timeout=15)
        assert second.result(timeout=15) == job_id
    assert Job.objects.filter(trip_id=trip_id).count() == 1

    def claim():
        try:
            barrier.wait(timeout=10)
            job = services.claim(job_id)
            return job is not None
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = [pool.submit(claim) for _ in range(2)]
        assert sorted([first.result(timeout=15), second.result(timeout=15)]) == [False, True]
    assert Job.objects.get(pk=job_id).attempts == 1


def test_retry_api_receipt_survives_lost_response_and_second_failure(trip, client):
    job = enqueue(trip)
    claimed = services.claim(job.pk)
    services.fail(job.pk, claimed.lease_token, JobFailure("not_dispatched", safe_to_retry=True))
    client.force_login(trip.owner)
    url = f"/api/v1/trips/{trip.pk}/retry"
    data = {"job_id": str(job.pk), "expected_revision": 1}

    def request(payload, key):
        return client.post(url, payload, content_type="application/json", HTTP_IDEMPOTENCY_KEY=key)

    accepted = request(data, "first")
    assert accepted.status_code == 202
    assert accepted.json()["status"] == "queued"
    assert accepted["Cache-Control"] == "private, no-store"
    second = services.claim(job.pk)
    assert second.attempts == 2
    services.fail(job.pk, second.lease_token, JobFailure("unknown_outcome"))
    replay = request(data, "first")
    assert replay.status_code == 202
    assert replay.json() == accepted.json()
    assert request(data, "another").status_code == 409
    assert request({**data, "expected_revision": 2}, "first").status_code == 409
    assert request(data, "").status_code == 400
    assert RetryReceipt.objects.count() == 1
    job.refresh_from_db()
    assert job.attempts == 2
    assert job.status == State.FAILED


def test_retry_api_checks_owner_and_does_not_lock_foreign_trip(trip, client, django_user_model):
    from travelbook.trips.services import create_trip

    stranger = django_user_model.objects.create_user("other")
    foreign = create_trip(stranger, language="en", consent=True)
    job = enqueue(trip)
    data = {"job_id": str(job.pk), "expected_revision": 1}
    client.force_login(stranger)
    for project in (trip, foreign):
        response = client.post(
            f"/api/v1/trips/{project.pk}/retry",
            data,
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="foreign",
        )
        assert response.status_code == 404
    assert RetryReceipt.objects.count() == 0


def test_slow_handler_renews_lease(trip, monkeypatch):
    renewed = Event()
    monkeypatch.setattr(services, "HEARTBEAT_SECONDS", 0.01)

    def heartbeat(_job_id, _token):
        renewed.set()
        return True

    def slow_handler(_job):
        assert renewed.wait(timeout=2)
        return {"ref": "synthetic"}

    monkeypatch.setattr(services, "heartbeat", heartbeat)
    services.register_handler("l1", slow_handler)
    job = enqueue(trip)
    services.run(str(job.pk))
    job.refresh_from_db()
    assert job.status == State.SUCCEEDED
