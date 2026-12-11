"""The runner must finish and read back only a live acquisition."""

from datetime import timedelta

import pytest
from django.db import OperationalError, connection, transaction

from tests import test_jobs_support as support
from travelbook.core.errors import ApiError
from travelbook.jobs import reconcile, registry, runner
from travelbook.jobs.models import LEASE_MAX_LENGTH, Job, Status

broker, frozen, handlers = support.broker, support.frozen, support.handlers
pytestmark = support.TRANSACTIONAL

OUTCOMES = [
    pytest.param({"answer": 42}, Status.SUCCEEDED, id="success"),
    pytest.param(RuntimeError("The handler failed."), Status.FAILED, id="failure"),
    pytest.param(
        ApiError("busy", "No place.", 429, {"retry_after_seconds": 10}, retryable=True),
        Status.FAILED,
        id="wait",
    ),
]


def snapshot(job):
    """Read every persisted field, not the instance the claim returned."""
    return Job.objects.values().get(pk=job.pk)


@pytest.mark.parametrize(("outcome", "expected"), OUTCOMES)
@pytest.mark.parametrize("past_expiry", (0, 1), ids=("at-expiry", "after-expiry"))
def test_expired_lease_cannot_finish(
    trip, broker, frozen, handlers, outcome, expected, past_expiry
):
    job = support.queued(trip, handlers(support.ok))
    record = runner.claim(job.pk, "first")
    assert record is not None
    frozen.at = record.lease_expires_at + timedelta(seconds=past_expiry)
    before = snapshot(job)
    assert before["status"] == Status.RUNNING
    assert before["lease_owner"] == "first"
    assert before["lease_expires_at"] <= frozen.at
    assert before["result"] == {}
    assert (before["error"], before["error_code"]) == ("", "")

    assert runner.finish(record, outcome) == runner.FENCED
    assert snapshot(job) == before
    assert broker == [str(job.pk)]


def test_finish_reads_the_clock_after_both_locks(trip, broker, frozen, handlers):
    job = support.queued(trip, handlers(support.ok))
    record = runner.claim(job.pk, "first")
    before = snapshot(job)
    assert frozen.at < record.lease_expires_at
    both_locked = False

    def is_locked(model, pk):
        # A separate connection tries to lock precisely this row. Only
        # PostgreSQL's lock-not-available error establishes contention.
        try:
            with transaction.atomic():
                model.objects.select_for_update(nowait=True).get(pk=pk)
        except OperationalError as error:
            cause = error.__cause__
            assert getattr(cause, "sqlstate", getattr(cause, "pgcode", None)) == "55P03"
            return True
        return False

    def advance_when_locked(execute, sql, params, many, context):
        nonlocal both_locked
        result = execute(sql, params, many, context)
        if connection.in_atomic_block and not both_locked:
            held = support.at_once(
                lambda: is_locked(type(trip), trip.pk),
                lambda: is_locked(Job, job.pk),
            )
            assert all(isinstance(value, bool) for value in held), held
            trip_locked, job_locked = held
            assert not job_locked or trip_locked
            if trip_locked and job_locked:
                # Model expiry while waiting for the second row lock,
                # regardless of how the locking queries are written.
                frozen.at = record.lease_expires_at
                both_locked = True
        return result

    with connection.execute_wrapper(advance_when_locked):
        ended = runner.finish(record, {"late": True})
    assert both_locked
    assert ended == runner.FENCED
    assert snapshot(job) == before


@pytest.mark.parametrize(("outcome", "expected"), OUTCOMES)
@pytest.mark.parametrize("explicit", (False, True), ids=("clock", "supplied-moment"))
def test_live_lease_finishes_as_before(trip, broker, frozen, handlers, outcome, expected, explicit):
    job = support.queued(trip, handlers(support.ok))
    record = runner.claim(job.pk, "first")
    at = record.lease_expires_at - timedelta(seconds=1)
    frozen.at = record.lease_expires_at if explicit else at
    options = {"now": at} if explicit else {}
    assert runner.finish(record, outcome, **options) == expected
    row = support.fresh(job)
    assert (row.status, row.finished_at, row.lease_owner, row.lease_expires_at) == (
        expected,
        at,
        "",
        None,
    )
    assert row.attempts == 1
    if isinstance(outcome, dict):
        assert (row.result, row.error, row.waits, row.retry_after) == (outcome, "", 0, None)
    else:
        assert row.result == {} and row.retryable
        assert row.error
        if isinstance(outcome, ApiError):
            assert (row.error_code, row.waits) == ("busy", 1)
            assert row.retry_after == at + timedelta(seconds=10)
        else:
            assert (row.error_code, row.waits) == (runner.FAILED_CODE, 0)
            assert row.retry_after == at + timedelta(seconds=5)
    assert broker == [str(job.pk)]


@pytest.mark.parametrize("successor", (False, True), ids=("expired", "reclaimed"))
@pytest.mark.parametrize("entry", ("claim", "execute"))
def test_claim_read_is_bound_to_its_acquisition(
    trip, broker, frozen, handlers, successor, entry
):
    ran = []

    def handler(record):
        ran.append((record.lease_owner, record.attempts))
        return {"runs": len(ran)}

    job = support.queued(trip, handlers(handler))
    acquisitions = []
    observed = []

    def stall_after_claim(execute, sql, params, many, context):
        result = execute(sql, params, many, context)
        if not observed and sql.startswith('UPDATE "jobs_job"') and "first" in (params or ()):
            # The statement has committed but the worker has not read its
            # acquisition. Move the frozen clock without any wall-time wait.
            claimed = support.fresh(job)
            assert (claimed.status, claimed.lease_owner) == (Status.RUNNING, "first")
            frozen.at = claimed.lease_expires_at
            observed.append(snapshot(job))
            if successor:
                assert reconcile.reconcile(now=frozen.at)["requeued"] == 1
                second = runner.claim(job.pk, "second")
                assert second is not None
                acquisitions.append(second)
                observed.append(snapshot(job))
        return result

    with connection.execute_wrapper(stall_after_claim):
        # Pin the acquisition read itself as well as the full worker entry.
        if entry == "claim":
            first = runner.claim(job.pk, token="first")
        else:
            first = runner.execute(job.pk, token="first")
    assert observed
    assert first is None
    assert ran == []
    assert snapshot(job) == observed[-1]

    if successor:
        (second,) = acquisitions
    else:
        row = support.fresh(job)
        assert (row.status, row.lease_owner, row.attempts) == (Status.RUNNING, "first", 1)
        assert row.lease_expires_at == frozen.at
        assert reconcile.reconcile(now=frozen.at)["requeued"] == 1
        row = support.fresh(job)
        assert (row.status, row.lease_owner, row.lease_expires_at) == (Status.QUEUED, "", None)
        second = runner.claim(job.pk, "second")
        assert second is not None

    outcome = registry.handler_for(second.operation)(second)
    assert runner.finish(second, outcome) == Status.SUCCEEDED
    assert ran == [("second", 2)]
    row = support.fresh(job)
    assert (row.status, row.attempts, row.result) == (Status.SUCCEEDED, 2, {"runs": 1})
    assert broker == [str(job.pk)] * 2


def test_worker_tokens_keep_their_random_part():
    assert LEASE_MAX_LENGTH == 128
    assert Job._meta.get_field("lease_owner").max_length == 128
    first, second = runner.worker_token(), runner.worker_token()
    assert first != second
    assert 0 < len(first) <= 128 and 0 < len(second) <= 128
