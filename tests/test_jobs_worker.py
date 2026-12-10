"""The worker's sequence — claim, heartbeat, handler, finish — and the
reconciler, against PostgreSQL (PR-05).

What is proved here, in the order of the brief: redelivery (the same job id
delivered twice, to two workers at once, runs the handler once) and the fence
(a worker whose lease was replaced can finish nothing, keep nothing, extend
nothing); crash and restart (a worker that dies is replaced by the reconciler,
a job out of attempts ends failed where the person sees it, a message that
never came is handed over again); the stale job (a job of revision 2 that
finishes after the trip moved to 3 ends stale and keeps no result); retry
(a handler that fails three times and then works succeeds at its fourth
attempt; the backoff grows and is capped); cancel while a job runs.

No test waits more than a second of real time: the clock of the jobs is
``frozen`` where time matters.
"""

import logging
import threading
import time
import uuid
from collections import Counter
from datetime import timedelta

import pytest
from django.conf import settings
from django.core.management import call_command
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

import travelbook
from tests import test_jobs_support as support
from travelbook.core.errors import ApiError, conflict, throttled
from travelbook.jobs import clock, reconcile, runner, services, tasks
from travelbook.jobs.models import Job, Status
from travelbook.trips.models import Trip

# The fixtures of the jobs tests (``tests/test_jobs_support``), found by pytest
# in the namespace of this module; the rest is reached through ``support``.
broker, frozen, handlers = support.broker, support.frozen, support.handlers
pytestmark = support.TRANSACTIONAL

QUEUED, RUNNING, SUCCEEDED, FAILED = Status.QUEUED, Status.RUNNING, Status.SUCCEEDED, Status.FAILED
NOTHING = {"requeued": 0, "failed": 0, "resumed": 0, "resent": 0, "stale": 0}


def no_job() -> str:
    """The id of a job that does not exist."""
    return str(uuid.uuid4())


def the_task():
    """The task of the runner as the broker and the worker know it."""
    return travelbook.celery_app.tasks[support.TASK]


def refuse_to_write(job):
    """A handler that raises a 409."""
    raise conflict("The trip changed since this result was made.")


def the_provider_is_busy(job):
    """A handler that raises a 429: asked again later."""
    raise throttled("The provider is busy.")


def losing_a_key(job):
    """A handler with a mistake: a LookupError, as an unregistered operation is."""
    raise KeyError("asset_ref")


def the_budget_has_no_room(job):
    """A handler the gateway refused: the budget has no room (PR-07)."""
    raise ApiError(
        "budget_exhausted",
        "The project budget has no room for this call.",
        429,
        {"pause": True},
        retryable=False,
    )


def the_spending_is_frozen(job):
    """A handler the gateway refused: spending is frozen (PR-07)."""
    raise ApiError(
        "budget_frozen",
        "Spending is frozen for this project.",
        403,
        {"pause": True},
        retryable=False,
    )


def the_budget_refuses_with_its_numbers(job):
    """A refusal of the guard as the real one carries them (PR-07): its
    details hold the numbers of the cap, for the operator's report. The row
    of the job holds the sentence only (ruling L8)."""
    raise ApiError(
        "budget_exhausted",
        "The budget has no room for this model call, so it was not made.",
        429,
        {
            "pause": True,
            "cap": "PROJECT_BUDGET_USD",
            "cause": "no_room",
            "limit": "1.00000000",
            "spent": "0.90000000",
            "reserved": "0.12500000",
            "unknown": "0.00000000",
            "remaining": "0.00000000",
        },
        retryable=False,
    )


def the_fate_of_the_call_is_unknown(job):
    """A handler whose paid call may have been billed (504): not asked again."""
    raise ApiError("outcome_unknown", "The provider did not answer in time.", 504, retryable=False)


def the_provider_names_its_wait(job):
    """A 429 that says how long to wait."""
    raise ApiError(
        "rate_limited",
        "The provider asks to wait.",
        429,
        {"retry_after_seconds": 40},
        retryable=True,
    )


def the_provider_names_an_endless_wait(job):
    """A 429 whose wait is longer than any the runner makes."""
    raise ApiError(
        "rate_limited",
        "The provider asks to wait.",
        429,
        {"retry_after_seconds": 10**6},
        retryable=True,
    )


def the_gateway_has_no_place(job):
    """A refusal of the gateway that names a wait (PR-07): the call was not
    made, because no place among the calls in flight was free."""
    raise ApiError(
        "busy",
        "The model gateway is running as many calls as it may at once; the call was not "
        "made. Try again shortly.",
        429,
        {"kind": "text", "limit": 2, "in_flight": 2, "retry_after_seconds": 1.0},
        retryable=True,
    )


def the_attempt_of_another_worker_is_out(job):
    """A refusal of the gateway that names a wait (PR-07): another worker's
    attempt of the same call is still with its worker."""
    raise ApiError(
        "attempt_underway",
        "Another attempt of this call is still with its worker. Nothing was asked; the "
        "call is asked again after the wait it names.",
        429,
        {"attempt": 1, "retry_after_seconds": 12.0},
        retryable=True,
    )


def the_call_was_accepted_already(job):
    """A refusal of the gateway (PR-07, ruling c): the call was made and its
    answer accepted already; paying again would buy one answer twice, and a
    person decides."""
    raise ApiError(
        "result_accepted",
        "This call was made and its answer was accepted already: nothing is paid again.",
        429,
        {"model_call_id": "5" * 8 + "-0000-0000-0000-000000000000"},
        retryable=False,
    )


def returning_text(job):
    """A handler that returns what a job cannot keep."""
    return "a text, not a mapping"


# --- Claim and run -----------------------------------------------------------------


def test_the_first_attempt_is_numbered_one_and_the_handler_runs_outside_any_transaction(
    trip, broker, frozen, handlers
):
    seen = {}

    def handler(job):
        seen["inside_a_transaction"] = connection.in_atomic_block
        seen["job"] = job
        return {"answer": 42}

    operation = handlers(handler)
    job = support.queued(trip, operation, {"photo": "asset:1"})
    assert tasks.run(str(job.pk)) == SUCCEEDED
    row = support.fresh(job)
    assert (row.status, row.attempts, row.result) == (SUCCEEDED, 1, {"answer": 42})
    assert (row.lease_owner, row.lease_expires_at) == ("", None)
    assert (row.finished_at, row.error, row.retryable) == (frozen.at, "", False)
    assert seen["inside_a_transaction"] is False
    given = seen["job"]
    assert given.id == job.pk
    assert (given.revision, given.payload, given.attempts) == (1, {"photo": "asset:1"}, 1)
    assert given.result == {}  # empty on the first run
    assert given.trip_id == trip.pk and given.trip.pk == trip.pk  # job.trip is the trip


def test_the_lease_lasts_as_long_as_the_setting_says_and_the_token_is_never_reused(
    trip, broker, frozen, handlers, settings
):
    settings.JOBS_LEASE_SECONDS = 90
    operation = handlers(support.ok)
    first = runner.claim(support.queued(trip, operation).pk, "worker-7")
    assert first.lease_expires_at - first.started_at == timedelta(seconds=90)
    assert (first.status, first.lease_owner, first.attempts) == (RUNNING, "worker-7", 1)
    second = runner.claim(support.queued(trip, operation, {"s": 2}).pk)
    third = runner.claim(support.queued(trip, operation, {"s": 3}).pk)
    assert second.lease_owner != third.lease_owner != "worker-7"
    assert all(0 < len(record.lease_owner) <= 128 for record in (second, third))


def test_a_claim_that_waited_for_another_one_finds_the_job_taken(trip, broker, frozen, handlers):
    """The claim is a compare-and-set. Two workers that receive the same job at
    once make one claim: the statement of the one that comes second waits for
    the row, and once the first has committed it sees that the job is no
    longer queued. A claim whose conditions were read through a join — a
    subquery, read before the wait — let the second worker claim too."""
    job = support.queued(trip, handlers(support.ok))

    def a_claim_is_waiting() -> bool:
        # Another backend has the table of the jobs open for writing and waits
        # for a transaction to end: the claim of the second worker, on the row
        # the first holds. Read from ``pg_locks``, as it is now: the view of
        # the backends is a snapshot kept for the whole transaction.
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*) FROM pg_locks AS waiting "
                "WHERE waiting.locktype = 'transactionid' AND NOT waiting.granted "
                "AND EXISTS (SELECT 1 FROM pg_locks AS held WHERE held.pid = waiting.pid "
                "AND held.relation = 'jobs_job'::regclass)"
            )
            return cursor.fetchone()[0] > 0

    with transaction.atomic():
        # The first worker has written its claim and not committed it yet.
        Job.objects.filter(pk=job.pk).update(
            status=RUNNING,
            attempts=1,
            lease_owner="the-first-worker",
            lease_expires_at=frozen.at + timedelta(seconds=60),
            started_at=frozen.at,
        )
        second = support.in_background(lambda: runner.claim(job.pk, "the-second-worker"))
        # Only once the second claim is seen waiting is the first one committed.
        deadline = time.monotonic() + 15
        while not a_claim_is_waiting():
            assert time.monotonic() < deadline, f"the second claim never waited: {second.outcome!r}"
            threading.Event().wait(0.01)
    second.join(30)
    assert second.outcome is None, second.outcome
    row = support.fresh(job)
    assert (row.status, row.attempts, row.lease_owner) == (RUNNING, 1, "the-first-worker")


def test_the_message_carries_the_id_of_the_job_and_nothing_else(trip, broker, handlers):
    job = support.queued(trip, handlers(support.ok), {"photo": "asset:1"}, prompt_version="p1")
    assert broker == [str(job.pk)]


def test_a_job_is_not_claimed_before_its_run_after(trip, broker, frozen, handlers):
    job = support.queued(trip, handlers(support.ok), run_after=frozen.at + timedelta(seconds=30))
    assert tasks.run(str(job.pk)) is None
    assert (support.fresh(job).status, support.fresh(job).attempts) == (QUEUED, 0)
    frozen.advance(30)
    assert tasks.run(str(job.pk)) == SUCCEEDED


def test_a_message_that_names_no_job_does_nothing(broker):
    assert tasks.run(no_job()) is None


def test_a_handler_that_returns_what_cannot_be_kept_costs_one_attempt(
    trip, broker, frozen, handlers
):
    job = support.queued(trip, handlers(returning_text))
    assert tasks.run(str(job.pk)) == FAILED
    row = support.fresh(job)
    assert (row.attempts, row.error_code, row.retryable) == (1, runner.FAILED_CODE, True)


# --- Redelivery and the fence ------------------------------------------------------


def test_the_same_job_delivered_twice_to_two_workers_at_once_runs_the_handler_once(
    trip, broker, frozen, handlers
):
    ran = []

    def handler(job):
        ran.append(job.attempts)
        time.sleep(0.2)  # the other message arrives while this worker holds the job
        return {"runs": len(ran)}

    operation = handlers(handler)
    job = support.queued(trip, operation)
    assert broker == [str(job.pk)]
    broker.append(str(job.pk))  # the same message, delivered a second time
    outcome = support.at_once(lambda: tasks.run(str(job.pk)), lambda: tasks.run(str(job.pk)))
    # One of the two ran it; which one is not decided. The other had nothing
    # to claim: for it the message delivered nothing.
    assert sorted(str(answer) for answer in outcome) == sorted([str(SUCCEEDED), "None"])
    assert ran == [1]
    row = support.fresh(job)
    assert (row.status, row.attempts, row.result) == (SUCCEEDED, 1, {"runs": 1})
    # Delivered once more after it ended: nothing.
    assert tasks.run(str(job.pk)) is None
    assert ran == [1]


def test_a_worker_whose_lease_was_replaced_can_neither_finish_nor_keep_nor_extend(
    trip, broker, frozen, handlers
):
    """Worker A claims and falls silent; its lease runs out and the reconciler
    gives the job to worker B, which is running the handler when A comes back."""
    started = threading.Event()
    proceed = threading.Event()

    def handler(job):
        started.set()
        assert proceed.wait(30)
        return {"by": "second"}

    operation = handlers(handler)
    job = support.queued(trip, operation)
    first = runner.claim(str(job.pk), "first")
    frozen.advance(settings.JOBS_LEASE_SECONDS + 1)
    assert reconcile.reconcile(now=frozen.at)["requeued"] == 1
    second = support.in_background(lambda: tasks.run(str(job.pk)))
    assert started.wait(30)
    try:
        # A comes back while B holds the job: every write of A is refused.
        assert runner.extend(str(job.pk), "first") is False
        for kept in ({"paid": "A"}, {"more": "A"}):
            with pytest.raises(ApiError) as caught:
                services.checkpoint(first, kept)
            assert caught.value.status == 409
        for outcome in ({"by": "A"}, conflict("stale"), RuntimeError("A failed too")):
            assert runner.finish(first, outcome) == runner.FENCED
        assert support.fresh(job).result == {}
    finally:
        proceed.set()
        second.join(30)
    assert second.outcome == SUCCEEDED, second.outcome
    row = support.fresh(job)
    assert (row.status, row.attempts, row.result, row.finished_at) == (
        SUCCEEDED,
        2,
        {"by": "second"},
        frozen.at,
    )
    assert row.lease_owner == ""


@pytest.mark.parametrize("stop", ["cancel", "pause"])
def test_a_job_stopped_while_its_worker_runs_keeps_nothing_and_ends_as_stopped(
    trip, broker, frozen, handlers, stop
):
    started = threading.Event()
    proceed = threading.Event()
    seen = {}

    def handler(job):
        started.set()
        assert proceed.wait(30)
        try:
            services.checkpoint(job, {"paid": "call"})
            seen["kept"] = True
        except ApiError as error:
            seen["kept"] = error.status
        return {"answer": 1}

    operation = handlers(handler)
    job = support.queued(trip, operation)
    worker = support.in_background(lambda: tasks.run(str(job.pk)))
    assert started.wait(30)
    if stop == "cancel":
        stopped = services.cancel(trip, job.pk)
        expected = Status.CANCELED
    else:
        stopped = services.pause(trip, job.pk, "no budget")
        expected = Status.PAUSED
    proceed.set()
    worker.join(30)
    assert (seen["kept"], worker.outcome) == (409, runner.FENCED)
    row = support.fresh(job)
    assert (row.status, row.result) == (expected, {})
    if stop == "cancel":
        assert row.finished_at == stopped.finished_at


def test_a_later_attempt_reads_what_the_earlier_one_kept_of_its_paid_call(
    trip, broker, frozen, handlers
):
    paid = []

    def handler(job):
        if "output" not in job.result:
            paid.append(job.attempts)
            services.checkpoint(job, {"output": "the answer of the model"})
            raise RuntimeError("the worker died after the paid call, before it committed")
        return {"written": job.result["output"], "attempt": job.attempts}

    job = support.queued(trip, handlers(handler))
    assert tasks.run(str(job.pk)) == FAILED
    frozen.advance(5)  # the first wait
    assert reconcile.reconcile(now=frozen.at)["resumed"] == 1
    assert tasks.run(str(job.pk)) == SUCCEEDED
    assert paid == [1]  # paid for once
    assert support.fresh(job).result == {"written": "the answer of the model", "attempt": 2}


# --- Crash and restart -------------------------------------------------------------


def test_after_a_worker_died_the_reconciler_queues_the_job_again_and_the_next_run_works(
    trip, broker, frozen, handlers
):
    operation = handlers(support.ok)
    job = support.queued(trip, operation)
    runner.claim(job.pk, "the-worker-that-dies")  # claimed; it dies before it finishes
    assert support.fresh(job).status == RUNNING
    assert reconcile.reconcile(now=frozen.at) == NOTHING  # its lease still holds
    frozen.advance(settings.JOBS_LEASE_SECONDS + 1)
    assert reconcile.reconcile(now=frozen.at)["requeued"] == 1
    row = support.fresh(job)
    assert (row.status, row.attempts, row.lease_owner, row.lease_expires_at) == (
        QUEUED,
        1,
        "",
        None,
    )
    assert broker == [str(job.pk), str(job.pk)]
    assert tasks.run(str(job.pk)) == SUCCEEDED
    row = support.fresh(job)
    assert (row.status, row.attempts) == (SUCCEEDED, 2)
    assert reconcile.reconcile(now=frozen.at) == NOTHING


def test_a_job_whose_attempts_are_used_up_ends_failed_visibly_and_is_never_lost(
    trip, broker, frozen, handlers, settings
):
    settings.JOBS_MAX_ATTEMPTS = 2
    operation = handlers(support.ok)
    job = support.queued(trip, operation)
    for attempt in (1, 2):
        runner.claim(job.pk, f"worker-{attempt}")
        frozen.advance(settings.JOBS_LEASE_SECONDS + 1)
        counts = reconcile.reconcile(now=frozen.at)
        assert (counts["requeued"], counts["failed"]) == ((1, 0) if attempt == 1 else (0, 1))
    row = support.fresh(job)
    assert (row.status, row.attempts, row.retryable, row.retry_after) == (FAILED, 2, True, None)
    assert (row.error, row.error_code) == (runner.STOPPED_MESSAGE, runner.STOPPED_CODE)
    assert "Traceback" not in row.error and "/" not in row.error
    assert broker.count(str(job.pk)) == 2  # the first message, and one for the second attempt
    assert tasks.run(str(job.pk)) is None  # nothing is handed over for it any more
    assert [item["id"] for item in services.progress(trip)["failed"]] == [str(job.pk)]
    assert reconcile.reconcile(now=frozen.at) == NOTHING
    # A person may ask for one attempt more: it is queued again, attempts kept.
    assert services.retry(trip, job.pk).attempts == 2


def test_a_queued_job_whose_message_never_came_is_handed_over_again_after_the_resend_age(
    trip, broker, frozen, handlers, monkeypatch, settings
):
    settings.JOBS_RESEND_AFTER = 120
    real = tasks.deliver
    reached = {"broker": False}

    def deliver(job_id):
        return real(job_id) if reached["broker"] else False  # the broker was down

    monkeypatch.setattr(tasks, "deliver", deliver)
    operation = handlers(support.ok)
    job = support.queued(trip, operation)
    assert support.fresh(job).sent_at == frozen.at
    reached["broker"] = True
    assert reconcile.reconcile(now=frozen.at + timedelta(seconds=119))["resent"] == 0
    assert reconcile.reconcile(now=frozen.at + timedelta(seconds=120))["resent"] == 1
    assert broker == [str(job.pk)]
    # Handed over again, it is left alone for another age.
    assert reconcile.reconcile(now=frozen.at + timedelta(seconds=121))["resent"] == 0
    assert reconcile.reconcile(now=frozen.at + timedelta(seconds=240))["resent"] == 1
    assert broker == [str(job.pk)] * 2


def test_a_failed_job_whose_retry_after_has_passed_is_queued_and_handed_over_again(
    trip, broker, frozen, handlers
):
    job = support.queued(trip, handlers(support.boom))
    assert tasks.run(str(job.pk)) == FAILED
    row = support.fresh(job)
    assert (row.retryable, row.retry_after) == (True, frozen.at + timedelta(seconds=5))
    assert reconcile.reconcile(now=frozen.at + timedelta(seconds=4))["resumed"] == 0
    assert support.fresh(job).status == FAILED
    assert reconcile.reconcile(now=frozen.at + timedelta(seconds=5))["resumed"] == 1
    row = support.fresh(job)
    assert (row.status, row.error, row.retry_after, row.sent_at) == (
        QUEUED,
        "",
        None,
        frozen.at + timedelta(seconds=5),
    )
    assert broker == [str(job.pk)] * 2
    assert reconcile.reconcile(now=frozen.at + timedelta(seconds=6)) == NOTHING


# --- A job of a revision the trip left never runs again ----------------------------


def test_a_job_that_waits_for_another_attempt_of_a_revision_the_trip_left_never_runs(
    trip, broker, frozen, handlers, settings
):
    """The case of the review: a job fails with a wait, the person adds a photo
    meanwhile, and the wait ends. No worker is given to it — the paid call is
    not made for a result that would be dropped."""
    settings.JOBS_MAX_ATTEMPTS = 3
    job = support.queued(trip, handlers(support.boom))
    assert tasks.run(str(job.pk)) == FAILED
    assert support.fresh(job).retry_after == frozen.at + timedelta(seconds=5)
    support.moved_on(trip, 2)  # what adding a photo does to the jobs of revision 1
    frozen.advance(1000)  # the wait is over
    assert reconcile.reconcile(now=frozen.at) == NOTHING
    row = support.fresh(job)
    assert (row.status, row.retry_after, row.retryable) == (Status.STALE, None, False)
    assert (row.error, row.error_code) == ("", "")
    assert broker.count(str(job.pk)) == 1  # the message of the first attempt, and no other
    assert tasks.run(str(job.pk)) is None  # a message that came late would claim nothing


def test_what_no_pass_saw_of_a_left_revision_is_ended_by_the_pass_that_would_have_queued_it(
    trip, broker, frozen, handlers, settings
):
    """A failure written, or a worker lost, after the trip moved on — rows no
    advance of the revision marked: the reconciler ends them stale, with
    attempts left or used up, instead of queueing or failing them."""
    settings.JOBS_MAX_ATTEMPTS = 3
    operation = handlers(support.ok)
    waiting = support.queued(trip, operation, {"s": "waiting"})
    lost = support.queued(trip, operation, {"s": "lost"})
    exhausted = support.queued(trip, operation, {"s": "exhausted"})
    Trip.objects.filter(pk=trip.pk).update(current_revision=2)  # the trip moved on
    Job.objects.filter(pk=waiting.pk).update(
        status=FAILED,
        attempts=1,
        retryable=True,
        retry_after=frozen.at,
        error="The job could not be completed.",
        error_code="attempt_failed",
        finished_at=frozen.at,
    )
    for job, attempts in ((lost, 1), (exhausted, 3)):
        Job.objects.filter(pk=job.pk).update(
            status=RUNNING,
            attempts=attempts,
            lease_owner="the-worker-that-died",
            lease_expires_at=frozen.at,
            started_at=frozen.at,
        )
    assert reconcile.reconcile(now=frozen.at) == {
        "requeued": 0,
        "failed": 0,
        "resumed": 0,
        "resent": 0,
        "stale": 3,
    }
    for job, attempts in ((waiting, 1), (lost, 1), (exhausted, 3)):
        row = support.fresh(job)
        assert (row.status, row.attempts, row.lease_owner, row.finished_at) == (
            Status.STALE,
            attempts,
            "",
            frozen.at,
        )
        assert broker.count(str(job.pk)) == 1
    row = support.fresh(waiting)
    assert (row.retry_after, row.retryable, row.error, row.error_code) == (None, False, "", "")
    assert reconcile.reconcile(now=frozen.at) == NOTHING


def test_nothing_of_a_trip_that_is_not_active_is_given_a_worker_again(
    trip, broker, frozen, handlers, settings
):
    settings.JOBS_MAX_ATTEMPTS = 3
    operation = handlers(support.ok)
    waiting = support.queued(trip, handlers(support.boom))
    assert tasks.run(str(waiting.pk)) == FAILED
    lost = support.queued(trip, operation)
    runner.claim(lost.pk, "the-worker-that-dies")
    gone = {"active": False, "deleted_at": timezone.now()}  # a trip is not active once deleted
    Trip.objects.filter(pk=trip.pk).update(**gone)
    frozen.advance(1000)  # the wait and the lease are over
    assert reconcile.reconcile(now=frozen.at)["stale"] == 2
    assert reconcile.reconcile(now=frozen.at) == NOTHING
    assert [support.fresh(job).status for job in (waiting, lost)] == [Status.STALE] * 2
    assert broker.count(str(waiting.pk)) == 1


def test_a_job_of_a_revision_the_trip_left_or_of_an_inactive_trip_is_never_claimed(
    trip, broker, frozen, handlers
):
    """Whatever queued it — a message that came late, a pass that saw nothing
    — the claim of the worker holds to the revision in force."""
    operation = handlers(support.ok)
    old = support.queued(trip, operation, {"s": "old"})
    support.moved_on(trip, 2)
    # Of revision 1, and queued again by whatever road.
    Job.objects.filter(pk=old.pk).update(status=QUEUED, finished_at=None)
    current = support.queued(trip, operation, {"s": "current"})
    deleted = {"active": False, "deleted_at": timezone.now()}
    Trip.objects.filter(pk=trip.pk).update(**deleted)
    assert runner.claim(old.pk, "a-late-message") is None
    assert runner.claim(current.pk, "a-late-message") is None
    Trip.objects.filter(pk=trip.pk).update(active=True, deleted_at=None)
    assert runner.claim(old.pk, "a-late-message") is None  # the revision is not the one in force
    for job in (old, current):
        assert (support.fresh(job).status, support.fresh(job).attempts) == (QUEUED, 0)
    with CaptureQueriesContext(connection) as queries:
        claimed = runner.claim(current.pk, "a-late-message")
    # The trip is read first, without a lock; the claim is one statement on
    # the row of the job alone — no join, no subquery: the compare-and-set.
    assert claimed is not None and claimed.attempts == 1
    statements = [query["sql"] for query in queries]
    assert not any("FOR UPDATE" in sql for sql in statements)
    assert any("trips_trip" in sql and sql.startswith("SELECT") for sql in statements)
    updates = [sql for sql in statements if sql.startswith("UPDATE")]
    assert len(updates) == 1
    assert "trips_trip" not in updates[0] and " IN (" not in updates[0]
    assert (support.fresh(old).status, support.fresh(old).attempts) == (QUEUED, 0)
    assert (support.fresh(current).status, support.fresh(current).attempts) == (RUNNING, 1)


def test_the_reconciler_is_safe_to_run_twice_at_the_same_moment(trip, broker, frozen, handlers):
    operation = handlers(support.boom)
    lost = support.queued(trip, operation, {"s": "lost"})
    runner.claim(lost.pk, "dead")
    waiting = support.queued(trip, operation, {"s": "waiting"})
    assert tasks.run(str(waiting.pk)) == FAILED
    silent = support.queued(trip, operation, {"s": "silent"})
    frozen.advance(1000)  # every wait is over: the lease, the retry, the resend age
    passes = support.at_once(
        lambda: reconcile.reconcile(now=frozen.at), lambda: reconcile.reconcile(now=frozen.at)
    )
    assert all(isinstance(counts, dict) for counts in passes), passes
    merged = {name: sum(counts[name] for counts in passes) for name in NOTHING}
    assert merged == {"requeued": 1, "failed": 0, "resumed": 1, "resent": 1, "stale": 0}
    assert Counter(broker) == Counter({str(job.pk): 2 for job in (lost, waiting, silent)})
    assert [support.fresh(job).status for job in (lost, waiting, silent)] == [QUEUED] * 3


def test_the_reconciler_looks_at_a_bounded_number_of_jobs_in_one_pass(
    trip, broker, frozen, handlers
):
    operation = handlers(support.boom)
    lost = [support.queued(trip, operation, {"s": number}) for number in range(3)]
    for job in lost:
        runner.claim(job.pk, "dead")
    frozen.advance(settings.JOBS_LEASE_SECONDS + 1)
    assert reconcile.reconcile(now=frozen.at, batch=2)["requeued"] == 2
    assert reconcile.reconcile(now=frozen.at, batch=2)["requeued"] == 1


def test_a_queued_job_of_a_revision_the_trip_left_is_made_stale_by_the_reconciler(
    trip, broker, frozen, handlers
):
    """No service leaves such a job — ``revision_advanced`` marks it with the
    revision change. Should one exist, the reconciler never hands it over."""
    job = support.queued(trip, handlers(support.ok))
    Trip = type(trip)  # the test sets the state directly; no service does this
    Trip.objects.filter(pk=trip.pk).update(current_revision=4)
    frozen.advance(settings.JOBS_RESEND_AFTER)
    broker.clear()
    assert reconcile.reconcile(now=frozen.at)["stale"] == 1
    row = support.fresh(job)
    assert (row.status, row.finished_at) == (Status.STALE, frozen.at)
    assert broker == []


def test_the_command_runs_one_pass_of_the_reconciler(trip, broker, frozen, handlers, capsys):
    lost = support.queued(trip, handlers(support.ok))
    runner.claim(lost.pk, "dead")
    frozen.advance(settings.JOBS_LEASE_SECONDS + 1)
    call_command("reconcile_jobs")
    assert support.fresh(lost).status == QUEUED
    assert "1 requeued" in capsys.readouterr().out


def test_the_reconciler_is_scheduled_every_minute_under_the_name_of_its_task():
    entry = settings.CELERY_BEAT_SCHEDULE["travelbook.jobs.reconcile"]
    assert entry["task"] == tasks.reconcile.name == "travelbook.jobs.tasks.reconcile"
    assert entry["schedule"] == 60
    assert travelbook.celery_app.tasks[entry["task"]] is not None


# --- The trip moves on -------------------------------------------------------------


def test_a_job_of_revision_2_finishing_after_the_trip_moved_to_revision_3_is_stale(
    trip, broker, frozen, handlers
):
    operation = handlers(support.ok)
    support.moved_on(trip, 2)
    old = support.queued(trip, operation, {"for": "revision 2"})
    record = runner.claim(old.pk, "worker")
    assert record.revision == 2
    support.moved_on(trip, 3)
    assert support.fresh(old).status == RUNNING  # a running job is not touched
    newest = support.queued(trip, operation, {"for": "revision 3"})
    assert tasks.run(str(newest.pk)) == SUCCEEDED
    assert runner.finish(record, {"late": "the result of revision 2"}) == Status.STALE
    row = support.fresh(old)
    assert (row.status, row.result, row.lease_owner) == (Status.STALE, {}, "")
    assert row.finished_at == frozen.at
    # Nothing of revision 3 was overwritten.
    assert support.fresh(newest).result == {"ok": True, "for": "revision 3"}
    assert services.progress(trip)["counts"] == support.counts(succeeded=1, stale=0)


def test_a_handler_that_cannot_write_what_it_made_ends_the_job_as_stale(
    trip, broker, frozen, handlers
):
    job = support.queued(trip, handlers(support.stale))
    assert tasks.run(str(job.pk)) == Status.STALE
    row = support.fresh(job)
    assert (row.result, row.attempts, row.retry_after) == ({}, 1, None)
    assert (row.error, row.error_code, row.retryable) == ("", "", False)
    assert broker.count(str(job.pk)) == 1  # never asked again by itself


def test_the_job_of_a_trip_deleted_while_it_ran_ends_stale(trip, broker, frozen, handlers):
    job = support.queued(trip, handlers(support.ok))
    record = runner.claim(job.pk, "worker")
    type(trip).objects.filter(pk=trip.pk).update(active=False, deleted_at=timezone.now())
    assert runner.finish(record, {"late": 1}) == Status.STALE
    assert support.fresh(job).result == {}


def test_the_finish_of_a_worker_that_lost_the_lease_changes_nothing_even_when_the_trip_moved(
    trip, broker, frozen, handlers
):
    job = support.queued(trip, handlers(support.ok))
    first = runner.claim(job.pk, "first")
    frozen.advance(settings.JOBS_LEASE_SECONDS + 1)
    reconcile.reconcile(now=frozen.at)
    support.moved_on(trip, 2)
    before = support.fresh(job)
    assert before.status == Status.STALE  # of revision 1, queued when the trip moved on
    assert runner.finish(first, {"by": "first"}) == runner.FENCED
    assert support.fresh(job).status == before.status  # its worker changed nothing
    assert support.fresh(job).result == {}


def test_the_handler_holds_no_row_lock_while_it_runs(trip, broker, frozen, handlers):
    """The handler makes its paid calls between its own short transactions: no
    row of the trip or of the job stays locked while it runs. Another
    connection locks both at once while the handler is busy, without waiting."""

    def handler(job):
        seen.append(support.at_once(lock_both_nowait))
        return {"ok": True}

    def lock_both_nowait():
        # NOWAIT: the statement fails at once instead of waiting for a lock.
        with transaction.atomic():
            Job.objects.filter(pk=job.pk).select_for_update(
                of=("trip",), nowait=True
            ).select_related("trip").only("trip__active").first()
            Job.objects.select_for_update(nowait=True).get(pk=job.pk)
        return "locked"

    seen = []
    job = support.queued(trip, handlers(handler))
    assert tasks.run(str(job.pk)) == SUCCEEDED
    assert seen == [["locked"]], seen
    # With the job done, the same statement waits for nobody either: the
    # worker left no lock behind.
    assert support.at_once(lock_both_nowait) == ["locked"]


# --- Retry -------------------------------------------------------------------------


def test_a_handler_that_fails_three_times_then_works_succeeds_at_its_fourth_attempt(
    trip, broker, frozen, handlers, settings
):
    settings.JOBS_MAX_ATTEMPTS = 4

    def handler(job):
        if job.attempts < 4:
            raise RuntimeError("the provider did not answer")
        return {"attempt": job.attempts}

    job = support.queued(trip, handlers(handler))
    waits = []
    for attempt in (1, 2, 3):
        assert tasks.run(str(job.pk)) == FAILED
        row = support.fresh(job)
        assert (row.retryable, row.attempts, row.error_code) == (True, attempt, runner.FAILED_CODE)
        waits.append((row.retry_after - frozen.at).total_seconds())
        frozen.advance(waits[-1])
        assert reconcile.reconcile(now=frozen.at)["resumed"] == 1
    assert tasks.run(str(job.pk)) == SUCCEEDED
    assert waits == [5, 10, 20]  # the base, then doubled
    row = support.fresh(job)
    assert (row.status, row.attempts, row.result, row.error, row.retry_after) == (
        SUCCEEDED,
        4,
        {"attempt": 4},
        "",
        None,
    )
    assert broker.count(str(job.pk)) == 4  # one message per attempt


def test_under_two_attempts_the_job_ends_failed_retryable_with_a_text_safe_for_the_interface(
    trip, broker, frozen, handlers, settings, caplog
):
    settings.JOBS_MAX_ATTEMPTS = 2

    def handler(job):
        raise RuntimeError(
            "key sk-live-0123456789 at C:/Users/someone/private/photo.jpg — Traceback follows"
        )

    job = support.queued(trip, handlers(handler))
    with caplog.at_level(logging.ERROR, logger="travelbook.jobs.runner"):
        assert tasks.run(str(job.pk)) == FAILED
        frozen.advance(5)
        assert reconcile.reconcile(now=frozen.at)["resumed"] == 1
        assert tasks.run(str(job.pk)) == FAILED
    row = support.fresh(job)
    assert (row.status, row.attempts, row.retryable, row.retry_after) == (FAILED, 2, True, None)
    text = row.error
    for secret in ("sk-live", "C:/", "Users", "Traceback", "RuntimeError", "photo.jpg"):
        assert secret not in text, secret
    assert (text, row.error_code) == (runner.FAILED_MESSAGE, runner.FAILED_CODE)
    assert broker.count(str(job.pk)) == 2
    assert tasks.run(str(job.pk)) is None
    assert services.progress(trip)["failed"][0]["error"] == text
    # The traceback is in the log, for whoever looks after the deployment —
    # and it is a traceback: the record carries the exception itself, which
    # ``exc_info=True`` cannot find where the runner writes the end of a job.
    failures = [record for record in caplog.records if record.levelno == logging.ERROR]
    assert len(failures) == 2  # one for each attempt
    for record in failures:
        assert record.name == "travelbook.jobs.runner"
        assert record.exc_info[0] is RuntimeError
        assert isinstance(record.exc_info[1], RuntimeError)
        assert record.exc_info[2] is record.exc_info[1].__traceback__
    assert caplog.text.count("Traceback (most recent call last):") == 2
    assert "raise RuntimeError(" in caplog.text  # the line of the handler
    assert str(job.pk) in caplog.text


def test_an_invalid_contract_fails_the_job_once_and_it_is_never_asked_again(
    trip, broker, frozen, handlers
):
    job = support.queued(trip, handlers(support.refuse))
    assert tasks.run(str(job.pk)) == FAILED
    row = support.fresh(job)
    assert (row.retryable, row.retry_after, row.attempts) == (False, None, 1)
    assert (row.error, row.error_code) == (
        "The output does not fit the contract.",
        "invalid_contract",
    )
    frozen.advance(10000)
    assert reconcile.reconcile(now=frozen.at) == NOTHING
    assert broker.count(str(job.pk)) == 1
    assert tasks.run(str(job.pk)) is None


def test_an_operation_with_no_handler_fails_the_job_once_and_names_the_operation(
    trip, broker, frozen
):
    job = support.queued(trip, "test_nobody_registered_this")
    assert tasks.run(str(job.pk)) == FAILED
    row = support.fresh(job)
    assert (row.retryable, row.attempts) == (False, 1)
    assert row.error_code == "not_registered"
    assert "test_nobody_registered_this" in row.error
    assert broker.count(str(job.pk)) == 1


def test_a_lookup_error_a_handler_raises_is_not_read_as_an_unregistered_operation(
    trip, broker, frozen, handlers
):
    job = support.queued(trip, handlers(losing_a_key))
    assert tasks.run(str(job.pk)) == FAILED
    row = support.fresh(job)
    assert (row.retryable, row.error_code) == (True, runner.FAILED_CODE)


def test_another_refusal_of_a_handler_keeps_its_message_and_code_and_is_asked_again(
    trip, broker, frozen, handlers
):
    job = support.queued(trip, handlers(the_provider_is_busy))
    assert tasks.run(str(job.pk)) == FAILED
    row = support.fresh(job)
    assert (row.retryable, row.error, row.error_code) == (
        True,
        "The provider is busy.",
        "throttled",
    )
    assert row.retry_after is not None


@pytest.mark.parametrize(
    ("code", "message", "status", "retryable", "kept_error", "kept_code"),
    [
        ("", "", 500, True, runner.FAILED_MESSAGE, runner.FAILED_CODE),
        ("   ", " ", 422, False, runner.FAILED_MESSAGE, runner.FAILED_CODE),
        (None, None, 504, False, runner.FAILED_MESSAGE, runner.FAILED_CODE),
        (17, ["busy"], 500, True, runner.FAILED_MESSAGE, runner.FAILED_CODE),
        ("", "The provider is busy.", 500, True, "The provider is busy.", runner.FAILED_CODE),
        ("throttled", "", 500, True, runner.FAILED_MESSAGE, "throttled"),
    ],
)
def test_a_blank_code_or_message_of_a_handler_never_reaches_the_row(
    trip, broker, frozen, handlers, code, message, status, retryable, kept_error, kept_code
):
    """The row of a failed job must carry a code and a message. A handler that
    gave none — or something that is no text — used to make the end of its
    attempt impossible to write: the row stayed running until its lease ran
    out, and the handler ran again. The runner writes its own instead."""

    def handler(job):
        raise ApiError(code, message, status, retryable=retryable)

    job = support.queued(trip, handlers(handler))
    assert tasks.run(str(job.pk)) == FAILED
    row = support.fresh(job)
    assert (row.status, row.error, row.error_code) == (FAILED, kept_error, kept_code)
    assert (row.retryable, row.attempts, row.lease_owner, row.lease_expires_at) == (
        retryable,
        1,
        "",
        None,
    )
    assert broker.count(str(job.pk)) == 1 and tasks.run(str(job.pk)) is None


@pytest.mark.parametrize(
    ("refusal", "reason"),
    [
        (the_budget_has_no_room, "The project budget has no room for this call."),
        (the_spending_is_frozen, "Spending is frozen for this project."),
    ],
)
def test_a_job_the_budget_refuses_is_paused_until_a_person_resumes_it(
    trip, broker, frozen, handlers, caplog, refusal, reason
):
    job = support.queued(trip, handlers(refusal))
    assert tasks.run(str(job.pk)) == Status.PAUSED
    row = support.fresh(job)
    assert (row.retryable, row.retry_after, row.attempts) == (False, None, 1)
    assert (row.error, row.error_code, row.finished_at) == ("", "", None)
    assert row.reason == reason
    assert reason in caplog.text
    # Nothing moves it by itself: no redelivery, no pass of the reconciler.
    frozen.advance(10000)
    assert reconcile.reconcile(now=frozen.at) == NOTHING
    assert tasks.run(str(job.pk)) is None
    assert broker.count(str(job.pk)) == 1
    # A person resumes it: then, and only then, it is asked again.
    services.resume(trip, job.pk)
    assert broker.count(str(job.pk)) == 2


def test_a_paused_jobs_row_holds_the_sentence_and_none_of_the_figures(
    trip, broker, frozen, handlers
):
    """(ruling L8) The guard's details reach the operator's report only: the
    row of a paused job carries the sentence a person reads, never the numbers
    of the cap -- those belong to the budget report and the log, not to a row
    the product shows."""
    job = support.queued(trip, handlers(the_budget_refuses_with_its_numbers))
    assert tasks.run(str(job.pk)) == Status.PAUSED
    row = support.fresh(job)
    assert row.reason == "The budget has no room for this model call, so it was not made."
    assert (row.error, row.error_code) == ("", "")
    for figure in ("PROJECT_BUDGET_USD", "no_room", "1.00000000", "0.9", "0.125", "remaining"):
        assert figure not in row.reason
        assert figure not in row.error


def test_a_refusal_that_may_not_be_retried_fails_the_job_once(trip, broker, frozen, handlers):
    job = support.queued(trip, handlers(the_fate_of_the_call_is_unknown))
    assert tasks.run(str(job.pk)) == FAILED
    row = support.fresh(job)
    assert (row.retryable, row.retry_after, row.attempts) == (False, None, 1)
    assert (row.error, row.error_code) == (
        "The provider did not answer in time.",
        "outcome_unknown",
    )
    assert broker.count(str(job.pk)) == 1


def test_the_wait_the_provider_names_is_kept_and_is_capped(trip, broker, frozen, handlers):
    """A 429 the provider answers with a wait of its own (``rate_limited``)
    is a wait as ``busy`` is (the live gate of PR-09, 2026-12-10): the call
    did not run, so no attempt is spent and the wait is counted on the job --
    at the delay the provider named, kept as it stands, and never longer than
    the longest wait of the runner."""
    job = support.queued(trip, handlers(the_provider_names_its_wait))
    assert tasks.run(str(job.pk)) == FAILED
    row = support.fresh(job)
    assert (row.status, row.attempts, row.waits, row.retryable) == (FAILED, 1, 1, True)
    assert row.error_code == "rate_limited"
    assert row.retry_after == frozen.at + timedelta(seconds=40)
    other = support.queued(trip, handlers(the_provider_names_an_endless_wait))
    assert tasks.run(str(other.pk)) == FAILED
    row = support.fresh(other)
    assert (row.attempts, row.waits) == (1, 1)
    assert row.retry_after == frozen.at + timedelta(seconds=settings.JOBS_RETRY_MAX_SECONDS)


@pytest.mark.parametrize(
    "handler, code, named",
    [
        (the_gateway_has_no_place, "busy", 1.0),
        (the_attempt_of_another_worker_is_out, "attempt_underway", 12.0),
    ],
)
def test_a_wait_of_the_gateway_is_not_one_of_the_job_s_attempts(
    trip, broker, frozen, handlers, handler, code, named
):
    """(M3) ``busy`` and ``attempt_underway`` -- the call was not made --
    cost the job no attempt: the count the claim made is given back, the wait
    is counted as a wait, and the job is asked again at the wait it named."""
    operation = handlers(handler)
    job = support.queued(trip, operation)
    assert tasks.run(str(job.pk)) == FAILED
    row = support.fresh(job)
    assert (row.status, row.attempts, row.waits, row.retryable) == (FAILED, 1, 1, True)
    assert row.error_code == code
    assert row.retry_after == frozen.at + timedelta(
        seconds=min(named, settings.JOBS_RETRY_MAX_SECONDS)
    )

    # The wait passes, the job runs again, and the next wait costs no attempt.
    assert reconcile.reconcile(now=frozen.at + timedelta(seconds=30))["resumed"] == 1
    assert tasks.run(str(job.pk)) == FAILED
    row = support.fresh(job)
    assert (row.status, row.attempts, row.waits) == (FAILED, 1, 2)

    # A verdict that is not a wait starts the count of waits anew.
    other = support.queued(trip, handlers(support.ok))
    assert tasks.run(str(other.pk)) == SUCCEEDED
    assert support.fresh(other).waits == 0


def test_a_job_that_waits_past_the_bound_is_paused_with_a_reason(trip, broker, frozen, handlers):
    """(M3) The waits of one job are bounded: past the bound the job pauses
    with a sentence a person can act on, and no attempt was spent."""
    operation = handlers(the_gateway_has_no_place)
    job = support.queued(trip, operation)
    for number in range(1, runner.MAX_WAITS + 1):
        assert tasks.run(str(job.pk)) == FAILED
        row = support.fresh(job)
        # The wait costs no attempt and is counted as a wait.
        assert (row.attempts, row.waits, row.retryable) == (1, number, True)
        frozen.advance(30)
        assert reconcile.reconcile(now=frozen.at)["resumed"] == 1
    row = support.fresh(job)
    assert (row.attempts, row.waits) == (1, runner.MAX_WAITS)

    assert tasks.run(str(job.pk)) == Status.PAUSED

    row = support.fresh(job)
    assert row.status == Status.PAUSED and row.attempts == 1  # not one attempt was spent
    assert row.waits == runner.MAX_WAITS
    assert "busy" in row.reason and "resume the job" in row.reason
    assert row.error == "" and row.result == {}
    assert reconcile.reconcile(now=frozen.at) == NOTHING  # a paused job is not asked again


def test_a_job_that_paused_for_waits_counts_anew_when_it_is_resumed(
    trip, broker, frozen, handlers
):
    """(L1) ``resume`` queues the job for a new series and the waits count
    anew: a job that paused past the bound of waits does not pause again on
    the first wait of the next series (today the row still read ``MAX_WAITS``
    and the wait after it paused: 21 -> pause)."""
    operation = handlers(the_gateway_has_no_place)
    job = support.queued(trip, operation)
    for number in range(1, runner.MAX_WAITS + 1):
        assert tasks.run(str(job.pk)) == FAILED
        row = support.fresh(job)
        # The wait costs no attempt and is counted as a wait.
        assert (row.attempts, row.waits, row.retryable) == (1, number, True)
        frozen.advance(30)
        assert reconcile.reconcile(now=frozen.at)["resumed"] == 1
    assert tasks.run(str(job.pk)) == Status.PAUSED  # the wait after the bound
    row = support.fresh(job)
    assert row.status == Status.PAUSED and (row.attempts, row.waits) == (1, runner.MAX_WAITS)

    # A person resumes the job: it is queued again and its waits count anew.
    assert services.resume(trip, job.pk).status == Status.QUEUED
    row = support.fresh(job)
    assert row.waits == 0

    # ONE wait of the new series does not pause the job again (today the row
    # still read MAX_WAITS and this wait past it paused the job again).
    assert tasks.run(str(job.pk)) == FAILED
    row = support.fresh(job)
    assert (row.status, row.waits) == (FAILED, 1)


def test_a_rate_limited_call_waits_and_then_succeeds_untouched(trip, broker, frozen, handlers):
    """(the live gate of PR-09, 2026-12-10) The provider's 429 used to cost
    the job its attempts: the fourth attempt of the grouping ended
    ``rate_limited`` and the job FAILED with its attempts used up. A rate
    limit of the provider is a wait, not a spent attempt: the job waits, is
    asked again at the wait named, then succeeds -- and the wait spent
    nothing of it. The row reads 2 at the end because every delivery counts
    one attempt; a wait on a job's first delivery leaves the row reading 1
    (the count the claim made is given back, never below 1:
    ``jobs_job_attempts`` forbids 0, models.py)."""
    asked = []

    def fourth_answers(job):
        asked.append(1)
        if len(asked) == 1:
            raise ApiError(
                "rate_limited",
                "The model provider is busy; the request did not run. Try again later.",
                429,
                {"retry_after_seconds": 30},
                retryable=True,
            )
        return {"ok": True}

    job = support.queued(trip, handlers(fourth_answers))
    assert tasks.run(str(job.pk)) == FAILED
    row = support.fresh(job)
    assert (row.status, row.attempts, row.waits) == (FAILED, 1, 1)

    assert reconcile.reconcile(now=frozen.at + timedelta(seconds=30))["resumed"] == 1
    assert tasks.run(str(job.pk)) == SUCCEEDED

    row = support.fresh(job)
    # The wait gave its increment back (the row read 1 before the second
    # claim), so the row counts the one run that really happened as the
    # attempt it was: the 429 spent nothing, and the job's bound of attempts
    # is where it was (a job past the bound: the test after this one).
    assert (row.status, row.attempts) == (SUCCEEDED, 2)
    assert row.waits == 0  # a verdict that is not a wait starts the count anew
    assert len(asked) == 2


def test_a_job_the_provider_limits_past_the_bound_is_paused(trip, broker, frozen, handlers):
    """(the live gate of PR-09, 2026-12-10) ``rate_limited`` past the bound
    of waits pauses the job with the reason a person can act on, and no
    attempt was spent."""
    job = support.queued(trip, handlers(the_provider_names_its_wait))
    for number in range(1, runner.MAX_WAITS + 1):
        assert tasks.run(str(job.pk)) == FAILED
        row = support.fresh(job)
        # The wait costs no attempt and is counted as a wait.
        assert (row.attempts, row.waits, row.retryable) == (1, number, True)
        frozen.advance(40)
        assert reconcile.reconcile(now=frozen.at)["resumed"] == 1
    row = support.fresh(job)
    assert (row.attempts, row.waits) == (1, runner.MAX_WAITS)

    assert tasks.run(str(job.pk)) == Status.PAUSED

    row = support.fresh(job)
    assert row.status == Status.PAUSED and row.attempts == 1  # not one attempt was spent
    assert row.waits == runner.MAX_WAITS
    assert "rate_limited" in row.reason and "resume the job" in row.reason
    assert row.error == "" and row.result == {}
    assert reconcile.reconcile(now=frozen.at) == NOTHING  # a paused job is not asked again


def test_an_accepted_call_pauses_the_job_until_a_person_frees_it(trip, broker, frozen, handlers):
    """(c) The refusal for a call that was made and accepted already pauses
    the job: paying again would buy one answer twice, and a person decides."""
    job = support.queued(trip, handlers(the_call_was_accepted_already))

    assert tasks.run(str(job.pk)) == Status.PAUSED

    row = support.fresh(job)
    assert (row.status, row.retryable, row.error, row.error_code) == (
        Status.PAUSED,
        False,
        "",
        "",
    )
    assert "accepted" in row.reason and "paid again" in row.reason
    assert broker.count(str(job.pk)) == 1
    assert reconcile.reconcile(now=frozen.at) == NOTHING  # a person decides, not the runner


def test_the_backoff_doubles_is_jittered_by_a_third_and_is_capped(monkeypatch):
    attempts = (1, 2, 3, 4, 5, 6, 7, 12)
    monkeypatch.setattr(clock, "uniform", lambda low, high: low)  # a third down
    down = [runner.backoff(attempt).total_seconds() for attempt in attempts]
    monkeypatch.setattr(clock, "uniform", lambda low, high: high)  # a third up
    up = [runner.backoff(attempt).total_seconds() for attempt in attempts]
    nominal = [5, 10, 20, 40, 80, 160, 300, 300]  # 640 and more are capped
    # The cap is a ceiling: the wait that doubles stops at it, the jitter
    # moves it by a third at most, and it never goes past the cap.
    assert down == pytest.approx([seconds * 2 / 3 for seconds in nominal])
    assert up == pytest.approx([min(seconds * 4 / 3, 300) for seconds in nominal])
    # With the real draw, every wait stays between the two thirds and the cap.
    monkeypatch.undo()
    for attempt in (1, 4, 9):
        waits = [runner.backoff(attempt).total_seconds() for _ in range(300)]
        base = min(5 * 2 ** (attempt - 1), 300)
        assert min(waits) >= base * 2 / 3 - 1e-6 and max(waits) <= min(base * 4 / 3, 300) + 1e-6


def test_the_settings_of_the_waits_are_whole_positive_seconds():
    assert settings.JOBS_RETRY_BASE_SECONDS == 5 and settings.JOBS_RETRY_MAX_SECONDS == 300
    assert settings.JOBS_MAX_ATTEMPTS == 4 and settings.JOBS_LEASE_SECONDS == 60
    assert settings.JOBS_RESEND_AFTER == 120


def test_the_wait_the_gateway_names_is_asked_with_the_jitter_of_the_runner(monkeypatch):
    """(ruling of the second review, V7) The wait the gateway's limiter
    invents -- ``busy`` -- is drawn with the jitter of the runner, as its
    own backoff is: two workers refused together do not ask again in
    lockstep. A wait the provider named is kept as it stands (PR-06), and
    never longer than the longest wait of the runner."""
    busy = ApiError("busy", "No place.", 429, {"retry_after_seconds": 30})
    monkeypatch.setattr(clock, "uniform", lambda low, high: low)  # a third down
    assert runner.asked_wait(busy) == timedelta(seconds=30 * 2 / 3)
    monkeypatch.setattr(clock, "uniform", lambda low, high: high)  # a third up
    assert runner.asked_wait(busy) == timedelta(seconds=30 * 4 / 3)
    # A wait the provider named, and one that names what is left of a
    # timeout, are kept as they stand, whatever the draw.
    monkeypatch.setattr(clock, "uniform", lambda low, high: low)
    named = ApiError("rate_limited", "The provider asks to wait.", 429, {"retry_after_seconds": 6})
    assert runner.asked_wait(named) == timedelta(seconds=6)
    underway = ApiError("attempt_underway", "Another attempt.", 429, {"retry_after_seconds": 12})
    assert runner.asked_wait(underway) == timedelta(seconds=12)
    endless = ApiError(
        "rate_limited", "The provider asks to wait.", 429, {"retry_after_seconds": 10**6}
    )
    assert runner.asked_wait(endless) == timedelta(seconds=300)  # the cap
    assert runner.asked_wait(ApiError("busy", "No place.", 429)) is None  # none named, none made


def test_the_backoff_uses_the_settings(monkeypatch, settings):
    settings.JOBS_RETRY_BASE_SECONDS = 2
    settings.JOBS_RETRY_MAX_SECONDS = 7
    monkeypatch.setattr(clock, "uniform", lambda low, high: high)
    assert [runner.backoff(attempt).total_seconds() for attempt in (1, 2, 3)] == pytest.approx(
        [2 * 4 / 3, 4 * 4 / 3, 7]
    )


# --- The heartbeat -----------------------------------------------------------------


def test_the_heartbeat_keeps_the_lease_while_the_handler_runs(
    trip, broker, handlers, frozen, monkeypatch
):
    """On the clock of the jobs: the lease lasts 0.3 s and the handler runs
    on over 0.6 s of it. Without a heartbeat the reconciler would take the
    job back past 0.4 s; with it there is nothing to take. The beats move the
    clock themselves -- the pause of the heart is the step of the clock -- so
    the heart, the handler and the reconciler keep one clock, and no wall is
    raced. The cadence is asserted too, not only the keeping: a beat waits
    a third of the lease -- a heart that waited three leases before its first
    beat would let the lease run out between two beats -- and no read ever
    finds the lease within a beat of its end."""
    monkeypatch.setattr(runner, "lease_length", lambda: timedelta(seconds=0.3))

    def beat(stop: threading.Event, seconds: float) -> None:
        """One wait of the heart: the clock moves by it, and the machine
        yields once, so the handler's thread and the test have their turn.
        The stop event is left alone: waiting on it is waiting on the wall,
        and no beat of this test races one. The interval is recorded: the
        test holds the heart to the wait it says it makes."""
        seen["interval"] = seconds
        frozen.advance(seconds)
        time.sleep(0.001)

    monkeypatch.setattr(runner.Heartbeat, "pause", beat)
    seen = {"smallest_gap": None}
    inside = threading.Event()  # the handler is in, under the lease
    passed = threading.Event()  # the reconciler has run; the handler may end

    def handler(job):
        seen["first"] = Job.objects.get(pk=job.pk).lease_expires_at
        # A beat writes the expiry of its own moment on the job: this goes on
        # only until one has moved the lease past 0.55 s -- the heart is
        # keeping it, read from the database and not waited out on the wall.
        # Bounded, so that a broken heart ends the test instead of hanging it.
        # The clock is read before every read of the lease, and the smallest
        # remaining time is kept: a lease that ever comes within one beat of
        # its end is one the reconciler can take back between two beats.
        limit = time.monotonic() + 10
        while time.monotonic() < limit:
            at = frozen.at
            last = Job.objects.get(pk=job.pk).lease_expires_at
            gap = last - at
            if seen["smallest_gap"] is None or gap < seen["smallest_gap"]:
                seen["smallest_gap"] = gap
            seen["last"] = last
            if seen["last"] > seen["first"] + timedelta(seconds=0.25):
                break
            time.sleep(0.001)
        inside.set()
        passed.wait(10)
        return {"ok": True}

    operation = handlers(handler)
    job = support.queued(trip, operation)
    worker = support.in_background(lambda: tasks.run(str(job.pk)))
    try:
        # Longer than the bound of the handler's wait, so that a heart that
        # never moves the lease is reported by the handler's read and the
        # assertions of the guarantee, not by this wait.
        assert inside.wait(30), "the handler never came in under the lease"
        # The moment the reconciler would have taken the job back: a tenth
        # past the expiry the claim wrote (0.3 s), while the handler runs.
        seen["reconciled"] = reconcile.reconcile(now=seen["first"] + timedelta(seconds=0.1))
    finally:
        passed.set()
        worker.join(10)
    assert worker.outcome == SUCCEEDED, worker.outcome
    assert seen["reconciled"] == NOTHING
    assert seen["last"] > seen["first"] + timedelta(seconds=0.25)
    # The cadence: the beat waits the lease's third -- a tenth here --, and
    # no read finds the lease with less than one beat of it left (0.2 s).
    assert seen["interval"] == pytest.approx(0.3 / 3)
    assert seen["smallest_gap"] >= timedelta(seconds=0.2)


def test_when_the_lease_cannot_be_extended_the_heartbeat_says_the_job_is_lost(
    trip, broker, handlers, monkeypatch
):
    monkeypatch.setattr(runner, "lease_length", lambda: timedelta(seconds=0.06))
    job = support.queued(trip, handlers(support.ok))
    with runner.Heartbeat(job.pk, "nobody-holds-this") as beat:
        assert beat.lost.wait(5) is True
    assert runner.extend(job.pk, "nobody-holds-this") is False


def test_a_pause_that_raises_says_the_job_is_lost_and_the_handler_is_fenced(
    trip, broker, handlers, frozen, monkeypatch, caplog
):
    """(fix round) A pause that raises must not kill the heart silently: a
    heart that cannot wait cannot keep the lease either. It ends as lost --
    the kind of the failure alone in the log -- and a handler that goes on
    is fenced: the reconciler gives the job back a tenth past the expiry the
    claim wrote, and the worker's finish changes nothing."""
    monkeypatch.setattr(runner, "lease_length", lambda: timedelta(seconds=0.3))

    def broken(stop: threading.Event, seconds: float) -> None:
        raise RuntimeError("the pause of the heart is broken")

    monkeypatch.setattr(runner.Heartbeat, "pause", broken)
    job = support.queued(trip, handlers(support.ok))
    # The heart alone, and no read of the row at all -- ``extend`` is held
    # still, so the only thing that can say the job is lost is the pause
    # that raises, not an extension that came back false.
    real_extend = runner.extend
    monkeypatch.setattr(runner, "extend", lambda *args, **kwargs: True)
    with (
        caplog.at_level(logging.WARNING, logger=runner.logger.name),
        runner.Heartbeat(job.pk, "the-worker-of-this-test") as beat,
    ):
        assert beat.lost.wait(5) is True
    # The death is pinned in the log: the kind of the failure alone, and
    # none of the pause's own message, which may hold an address.
    (death,) = [
        record
        for record in caplog.records
        if record.name == runner.logger.name
        and record.levelno == logging.WARNING
        and str(job.pk) in record.getMessage()
    ]
    assert death.getMessage() == (
        f"The pause of job {job.pk} raised (RuntimeError); the lease is lost."
    )
    assert "the pause of the heart is broken" not in death.getMessage()

    # The sequence: the heart died at its first beat, the lease was never
    # extended past the claim, and the handler runs on. The reconciler takes
    # the job back; the finish meets a job this worker no longer holds.
    seen = {}
    inside = threading.Event()  # the handler is in, under the dead heart
    passed = threading.Event()  # the reconciler has run; the handler may end

    def handler(running):
        seen["expiry"] = Job.objects.get(pk=running.pk).lease_expires_at
        inside.set()
        passed.wait(10)
        return {"ok": True}

    # The stub of ``extend`` goes, and the real read of the row comes back;
    # everything else the test patched stands -- the clock and the broker of
    # the test among it. The pause stays broken: this is the same heart's
    # death, followed through the whole sequence.
    monkeypatch.setattr(runner, "extend", real_extend)
    operation = handlers(handler)
    job = support.queued(trip, operation)
    worker = support.in_background(lambda: tasks.run(str(job.pk)))
    try:
        assert inside.wait(10), "the handler never came in under the lease"
        seen["reconciled"] = reconcile.reconcile(now=seen["expiry"] + timedelta(seconds=0.1))
    finally:
        passed.set()
        worker.join(10)
    assert worker.outcome == runner.FENCED, worker.outcome
    assert seen["reconciled"] == {"requeued": 1, "failed": 0, "resumed": 0, "resent": 0, "stale": 0}
    row = support.fresh(job)
    assert row.status == QUEUED and row.lease_owner == "" and row.lease_expires_at is None


# --- The test adapter --------------------------------------------------------------


def test_under_the_eager_setting_a_job_runs_in_the_process_at_the_commit_through_the_same_sequence(
    trip, handlers, monkeypatch
):
    assert settings.JOBS_EAGER is True  # the test profile
    calls = []
    reals = {name: getattr(runner, name) for name in ("claim", "finish", "extend")}

    def spied(name):
        def call(*args, **options):
            calls.append(name)
            return reals[name](*args, **options)

        return call

    for name in reals:
        monkeypatch.setattr(runner, name, spied(name))

    class Beating(runner.Heartbeat):
        def __enter__(self):
            calls.append("heartbeat")
            return super().__enter__()

    monkeypatch.setattr(runner, "Heartbeat", Beating)
    operation = handlers(support.ok)
    with transaction.atomic():
        job, made = services.enqueue(trip, operation=operation, payload={"a": 1})
        assert made and calls == []  # nothing runs inside the transaction
        assert support.fresh(job).status == QUEUED
    assert calls[0] == "claim" and "heartbeat" in calls and calls[-1] == "finish"
    assert support.fresh(job).status == SUCCEEDED


def test_under_the_eager_setting_a_rolled_back_transaction_runs_nothing(trip, handlers):
    operation = handlers(support.ok)
    with pytest.raises(RuntimeError), transaction.atomic():
        services.enqueue(trip, operation=operation)
        raise RuntimeError("rolled back")
    assert not Job.objects.exists()


def test_when_the_broker_cannot_be_reached_the_job_stays_queued_and_is_handed_over_again(
    trip, broker, frozen, handlers, monkeypatch, settings
):
    def unreachable(*args, **options):
        raise OSError("the broker is down")

    monkeypatch.setattr(the_task(), "apply_async", unreachable)
    job = support.queued(trip, handlers(support.ok))
    assert support.fresh(job).status == QUEUED
    assert support.fresh(job).sent_at == frozen.at
    monkeypatch.setattr(
        the_task(), "apply_async", lambda args, kwargs=None, **options: broker.append(args[0])
    )
    frozen.advance(settings.JOBS_RESEND_AFTER)
    assert reconcile.reconcile(now=frozen.at)["resent"] == 1
    assert broker == [str(job.pk)]
