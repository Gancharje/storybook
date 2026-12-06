"""Durability and CAS on PostgreSQL, without paid or external calls."""

import uuid
from datetime import timedelta

import pytest
from django.db import transaction
from django.utils import timezone

from travelbook.core.errors import ApiError
from travelbook.jobs import services
from travelbook.jobs.interface import JobFailure, PreparedResult
from travelbook.jobs.models import Job, State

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
