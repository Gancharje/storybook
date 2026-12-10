"""What the tests of the jobs share. No test is here.

The tests of the jobs commit for real and use threads: a worker is a thread
with a connection of its own, and a message is handed over at the commit of
the transaction that queued it. They therefore run like a
``TransactionTestCase`` (``TRANSACTIONAL``), never wrapped in the transaction
of a test case.

No test waits for a clock: ``frozen`` holds the clock of the jobs where the
test puts it and moves it by as much as the test says, so that a lease runs
out and a wait ends in no time at all.
"""

from __future__ import annotations

import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from django.db import connection

import travelbook
from travelbook.core.errors import conflict, unprocessable
from travelbook.jobs import clock, registry, services
from travelbook.jobs.models import Job
from travelbook.trips.models import Trip

# Every test of the jobs that touches the database.
TRANSACTIONAL = pytest.mark.django_db(transaction=True)
# The task of the runner, as the broker knows it.
TASK = "travelbook.jobs.tasks.run"
ZERO = dict.fromkeys(("queued", "running", "succeeded", "failed", "paused", "canceled", "stale"), 0)


def counts(**states) -> dict:
    """The counts by status of a progress answer: the named ones, the rest 0."""
    return {**ZERO, **states}


def queued(trip, operation, payload=None, **options) -> Job:
    """A job queued for the revision in force, made by ``enqueue``; its
    message is in the broker of the test."""
    job, made = services.enqueue(trip, operation=operation, payload=payload, **options)
    assert made
    return job


def fresh(job) -> Job:
    """The job as it is in the database now."""
    return Job.objects.get(pk=job.pk)


def moved_on(trip, to: int) -> None:
    """The trip is in revision ``to``: set by the test, the jobs of the older
    revisions marked as the service that advances a revision marks them. One
    test goes through that service itself."""
    Trip.objects.filter(pk=trip.pk).update(current_revision=to)
    services.revision_advanced(trip, to)


# --- Handlers of a test ------------------------------------------------------------


def ok(job):
    """A handler that works: it keeps its payload."""
    return {"ok": True, **job.payload}


def boom(job):
    """A handler that breaks — anything but a refusal of the contract."""
    raise RuntimeError("the handler could not do its work")


def refuse(job):
    """A handler whose output the contract refuses: 422, never asked again."""
    raise unprocessable("invalid_contract", "The output does not fit the contract.")


def stale(job):
    """A handler that found its result cannot be written: 409."""
    raise conflict("The trip changed since this result was made.")


class Moment:
    """The clock of the jobs, standing where a test puts it."""

    def __init__(self, at: datetime):
        self.at = at

    def advance(self, seconds: float) -> datetime:
        self.at = self.at + timedelta(seconds=seconds)
        return self.at


@pytest.fixture
def frozen(monkeypatch) -> Moment:
    """The clock of the jobs does not move unless the test moves it.

    The jitter is fixed at the middle of its range — a wait is exactly what
    its base says — until a test sets ``clock.uniform`` otherwise.
    """
    moment = Moment(datetime(2026, 6, 1, 12, tzinfo=UTC))
    monkeypatch.setattr(clock, "now", lambda: moment.at)
    monkeypatch.setattr(clock, "uniform", lambda low, high: low + (high - low) / 2)
    return moment


@pytest.fixture
def handlers(monkeypatch):
    """Register a handler for an operation of this test. Answer the name of the
    operation. Both are gone when the test ends: an operation never has the
    handler of a test of another."""
    before = dict(registry._handlers)

    def register(handler, name: str | None = None) -> str:
        name = name or f"test_{uuid.uuid4().hex[:12]}"
        registry.register(name, handler)
        return name

    yield register
    registry._handlers.clear()
    registry._handlers.update(before)


@pytest.fixture
def broker(monkeypatch, settings) -> list[str]:
    """The broker of a test.

    Queuing a job hands the id of the job over to this list and nothing runs
    by itself — not eagerly, not in the process. A test hands a message to a
    worker itself, with ``tasks.run(job_id)``, as a worker process receives
    it. The list is what was handed over: the messages of the test. One
    exception, of the whole suite: the message of a job of an operation in
    ``HELD_BACK`` (``tests.conftest.py`` -- the extraction of L4) is held
    back by the suite's rule before it is made, and never reaches this
    list; the fixture ``handed_over`` holds its id.
    """
    settings.JOBS_EAGER = False
    handed: list[str] = []
    # ``run.delay(job_id)`` calls ``apply_async(args, kwargs)``: the id is the
    # one and only argument of the message.
    monkeypatch.setattr(
        travelbook.celery_app.tasks[TASK],
        "apply_async",
        lambda args, kwargs=None, **options: handed.append(args[0]),
    )
    return handed


def at_once(*attempts, timeout: float = 60) -> list:
    """Run every function in a thread of its own, all at the same moment (a
    barrier), against the database. Answer what each returned, or raised.

    Each thread has its own connection; they are closed when the thread ends,
    because the teardown needs them closed.
    """
    here = threading.Barrier(len(attempts))
    outcome: list = [None] * len(attempts)

    def run(index: int, attempt) -> None:
        try:
            here.wait(timeout=timeout)
            outcome[index] = attempt()
        except Exception as error:  # what a thread raised is what the test reads
            outcome[index] = error
        finally:
            connection.close()

    threads = [
        threading.Thread(target=run, args=(index, attempt))
        for index, attempt in enumerate(attempts)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout)
    assert not any(thread.is_alive() for thread in threads), "a thread of the test did not end"
    return outcome


def in_background(attempt) -> threading.Thread:
    """Start a function of the test in a thread, while the test goes on — a
    worker whose handler is busy. What it returned, or raised, is in
    ``thread.outcome`` once it has ended (``thread.join()``)."""
    thread = threading.Thread(daemon=True)
    thread.outcome = None

    def run():
        try:
            thread.outcome = attempt()
        except Exception as error:  # what the thread raised is what the test reads
            thread.outcome = error
        finally:
            connection.close()

    thread.run = run
    thread.start()
    return thread
