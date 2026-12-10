"""The command of the Compose smoke test (``manage.py smoke_jobs``), against
PostgreSQL with a worker of the test in a thread (PR-05).

In the CI the worker is the real one in its container and the trip is made by
the step that calls the command. Here a thread takes every message the broker
of the test hands over and runs it, as a worker process does, and the trip is
made by the fixtures. The handler of ``smoke`` is told to wait where in the
stack it sleeps, so that no test waits more than a second of real time.
"""

import io
import threading
import time
import uuid
from types import SimpleNamespace

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, transaction

from tests import test_jobs_support as support
from travelbook.jobs import reconcile, registry, runner, services, smoke, tasks
from travelbook.jobs.models import Job, Status
from travelbook.trips import services as trips
from travelbook.trips.models import Revision, Trip

# The fixtures of the jobs tests (``tests/test_jobs_support``), found by pytest
# in the namespace of this module; the rest is reached through ``support``.
broker, frozen, handlers = support.broker, support.frozen, support.handlers
pytestmark = support.TRANSACTIONAL


class Gate:
    """Where the handler of ``smoke`` waits instead of sleeping: the job runs
    until the test lets it go. The first job to arrive waits; a later one
    (the second attempt of a job whose worker died) goes straight through."""

    def __init__(self):
        self.open = threading.Event()
        self.waited = threading.Event()
        self.passed = threading.Event()

    def sleep(self, seconds: float) -> None:
        if not self.waited.is_set():
            self.waited.set()
            assert self.open.wait(30)  # the worker "runs" until the test says otherwise
        else:
            self.passed.set()


class Worker(threading.Thread):
    """A worker process of the test: it takes every message the broker hands
    over, in order, and runs it — until ``stop`` is set."""

    def __init__(self, handed: list[str]):
        self.handed = handed
        self.taken: list[str] = []
        self.answered: list = []
        self.stop = threading.Event()
        super().__init__(daemon=True)

    def run(self):
        try:
            while not self.stop.is_set():
                if len(self.taken) < len(self.handed):
                    self.taken.append(self.handed[len(self.taken)])
                    self.answered.append(tasks.run(self.taken[-1]))
                else:
                    self.stop.wait(0.01)
        finally:
            connection.close()


@pytest.fixture
def gate(monkeypatch):
    """The handler of ``smoke`` waits at a gate instead of sleeping."""
    held = Gate()
    monkeypatch.setattr(smoke, "time", SimpleNamespace(sleep=held.sleep))
    return held


@pytest.fixture
def workers(broker):
    """Start workers of the test and stop them when it ends."""
    started = []

    def start(count: int = 1) -> list[Worker]:
        for _ in range(count):
            worker = Worker(broker)
            worker.start()
            started.append(worker)
        return started[-count:]

    yield start
    for worker in started:
        worker.stop.set()
    for worker in started:
        worker.join(10)
    assert not any(worker.is_alive() for worker in started)


class Beat(threading.Thread):
    """Beat as the worker runs it: a pass of the reconciler now and then, in a
    thread of its own, until ``stop`` is set. The worker makes one a minute;
    the test one every few hundredths of a second, for no test waits."""

    def __init__(self, every: float):
        self.every = every
        self.stop = threading.Event()
        self.passes = 0
        super().__init__(daemon=True)

    def run(self):
        try:
            while not self.stop.is_set():
                reconcile.reconcile()
                self.passes += 1
                self.stop.wait(self.every)
        finally:
            connection.close()


@pytest.fixture
def beat():
    """Start beat of the test and stop it when the test ends."""
    started = []

    def start(every: float = 0.02) -> Beat:
        started.append(Beat(every))
        started[-1].start()
        return started[-1]

    yield start
    for thread in started:
        thread.stop.set()
    for thread in started:
        thread.join(10)
    assert not any(thread.is_alive() for thread in started)


def command(*arguments) -> str:
    """Run the smoke command; answer what it wrote. What it refused is raised."""
    out = io.StringIO()
    call_command("smoke_jobs", *arguments, stdout=out)
    return out.getvalue().strip().splitlines()[-1]


def in_a_thread(*arguments):
    """Run the smoke command in a thread: it waits while the test goes on."""
    out = io.StringIO()
    holder = {}

    def run():
        try:
            call_command("smoke_jobs", *arguments, stdout=out)
            holder["last"] = out.getvalue().strip().splitlines()[-1]
        except CommandError as error:
            holder["refused"] = str(error)
        finally:
            connection.close()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, holder


def until(predicate, limit: float = 5.0) -> None:
    """Wait for a state of the database, for far less than a second usually."""
    deadline = time.monotonic() + limit
    while not predicate():
        assert time.monotonic() < deadline, "the state was not reached"
        threading.Event().wait(0.01)


# --- once --------------------------------------------------------------------------


def test_once_a_job_runs_once_however_many_times_the_same_work_is_asked_for(
    trip, broker, frozen, workers, gate
):
    gate.open.set()  # the handler of the test does not wait
    workers()
    last = command("--trip", str(trip.id), "--revision", "1", "--settle", "0", "once")
    assert last.startswith("once: job ")
    assert "ran once and the same work did not run again" in last
    rows = list(Job.objects.filter(trip=trip))
    assert len(rows) == 1
    assert (rows[0].status, rows[0].attempts, rows[0].result) == (
        Status.SUCCEEDED,
        1,
        {"runs": 1, "slept": 2},
    )
    # Two messages were asked for at once, one was handed over; then nothing.
    assert len(broker) == 1
    assert rows[0].operation == "smoke"


def test_once_fails_when_the_same_work_runs_again(trip, broker, frozen, workers, monkeypatch):
    """The command watches the job after it ended: a second run is caught."""
    workers()

    def run_it_again(seconds: float) -> None:  # what the command does for "sleep"
        job = Job.objects.get(trip=trip)
        if job.status == Status.SUCCEEDED:  # the watch after the job ended
            # A second delivery got through, as the claim never lets one: the
            # test writes the state a second message would find.
            Job.objects.filter(pk=job.pk).update(status=Status.QUEUED, finished_at=None)
            tasks.run(str(job.pk))
        else:  # the wait for the job to end
            threading.Event().wait(seconds)

    monkeypatch.setattr(time, "sleep", run_it_again)
    with pytest.raises(CommandError, match="ran again"):
        command("--trip", str(trip.id), "--revision", "1", "--settle", "1", "once")
    assert Job.objects.get(trip=trip).attempts == 2


def test_once_fails_when_the_trip_already_has_the_job_of_the_smoke_operation(
    trip, broker, frozen, workers, gate
):
    gate.open.set()
    workers()
    command("--trip", str(trip.id), "--revision", "1", "--settle", "0", "once")
    with pytest.raises(CommandError, match="made 1 jobs"):
        command("--trip", str(trip.id), "--revision", "1", "--settle", "0", "once")


def test_once_needs_the_revision_of_a_trip_without_a_job(trip, broker, frozen):
    with pytest.raises(CommandError, match="--revision"):
        command("--trip", str(trip.id), "once")
    with pytest.raises(CommandError, match="does not name an id"):
        command("--trip", "not-an-id", "--revision", "1", "once")


# --- start and await ---------------------------------------------------------------


def test_start_returns_when_the_worker_holds_the_job(trip, broker, frozen, workers, gate):
    workers()
    thread, held = in_a_thread(
        "--trip", str(trip.id), "--revision", "1", "start", "--seconds", "20"
    )
    assert gate.waited.wait(10)  # the worker is inside the handler
    thread.join(10)
    assert not thread.is_alive() and "refused" not in held, held
    job = Job.objects.get(trip=trip)
    assert held["last"] == str(job.pk)
    assert (job.status, job.attempts, job.lease_owner != "") == (Status.RUNNING, 1, True)
    # The job keeps running: the await does not return.
    with pytest.raises(CommandError, match="still running"):
        command("--trip", str(trip.id), "await", "--job", str(job.pk), "--wait", "0")
    gate.open.set()
    until(lambda: Job.objects.get(pk=job.pk).status == Status.SUCCEEDED)
    gate.passed.set()
    last = command("--trip", str(trip.id), "await", "--job", str(job.pk))
    assert last == f"await: job {job.pk} ended succeeded after 1 attempt(s)"


def test_await_says_a_job_of_a_revision_the_trip_left_ended_stale(
    trip, broker, frozen, workers, gate
):
    workers()
    thread, held = in_a_thread(
        "--trip", str(trip.id), "--revision", "1", "start", "--seconds", "20"
    )
    assert gate.waited.wait(10)
    thread.join(10)
    job = Job.objects.get(pk=job_id(held))
    support.moved_on(trip, 2)  # the step of the CI advances the trip meanwhile
    waiting, waited = in_a_thread(
        "--trip", str(trip.id), "await", "--job", str(job.pk), "--expect", "stale"
    )
    gate.open.set()
    waiting.join(10)
    until(lambda: Job.objects.get(pk=job.pk).status == Status.STALE)
    assert waited == {"last": f"await: job {job.pk} ended stale after 1 attempt(s)"}, waited
    assert Job.objects.get(pk=job.pk).result == {}


def test_await_fails_when_the_job_did_not_end_as_expected(trip, broker, frozen, workers, gate):
    workers()
    thread, held = in_a_thread(
        "--trip", str(trip.id), "--revision", "1", "start", "--seconds", "20"
    )
    assert gate.waited.wait(10)
    thread.join(10)
    job = Job.objects.get(pk=job_id(held))
    gate.open.set()
    until(lambda: Job.objects.get(pk=job.pk).status == Status.SUCCEEDED)
    with pytest.raises(CommandError, match="old revision is succeeded"):
        command("--trip", str(trip.id), "await", "--job", str(job.pk), "--expect", "stale")


def job_id(held: dict) -> str:
    assert "last" in held, held
    return held["last"]


def test_await_says_a_job_whose_worker_died_was_finished_by_another(
    trip, broker, frozen, workers, beat, gate, monkeypatch, settings
):
    """The worker that held the job is killed: its lease runs out, the pass of
    the reconciler that beat makes queues the job again, and a second worker
    finishes it — two attempts in all. The command only looks. The clock is
    the frozen one: every second the command would sleep, the test moves it."""
    settings.JOBS_LEASE_SECONDS = 5
    # The worker that took the job died with it: nobody started the handler.
    thread, held = in_a_thread(
        "--trip", str(trip.id), "--revision", "1", "start", "--seconds", "20"
    )
    until(lambda: Job.objects.filter(trip=trip).exists())
    dead = Job.objects.get(trip=trip)
    record = runner.claim(dead.pk, "the-worker-that-dies")
    assert record.lease_owner == "the-worker-that-dies"
    # The handler had begun: it kept its count before the worker died.
    services.checkpoint(record, {"runs": 1})
    thread.join(10)
    job = Job.objects.get(pk=job_id(held))
    assert job.status == Status.RUNNING

    # A new worker process, as the restart policy starts one, and beat with
    # it: a pass of the reconciler now and then, as the worker makes one every
    # minute. Every second the command would sleep the test moves the frozen
    # clock instead: the lease runs out in no real time, and the pass of beat
    # queues the job again.
    def a_second(seconds: float) -> None:
        # The clock moves only while the dead worker holds the job. The attempt
        # that comes after holds a lease of its own and works in real time: a
        # clock that went on moving would run its lease out under it.
        row = Job.objects.get(pk=job.pk)
        if row.status == Status.RUNNING and row.lease_owner == "the-worker-that-dies":
            frozen.advance(seconds)
        else:
            threading.Event().wait(0.02)

    monkeypatch.setattr(time, "sleep", a_second)
    # The worker takes the message that was lost before the clock moves: it
    # finds nothing to claim. Its first statement opens a connection, which
    # takes a moment: a claim that began while the dead worker held the job
    # and landed after the job was queued again would read the clock of
    # before and hold a lease that ran out the moment it was written.
    worker = workers(1)[0]
    until(lambda: len(worker.answered) == len(broker))
    assert worker.answered == [None]
    ticking = beat()
    gate.open.set()
    last = command("--trip", str(trip.id), "await", "--job", str(job.pk), "--expect", "recovered")
    assert last == f"await: job {job.pk} ended succeeded after 2 attempt(s)"
    assert ticking.passes > 0
    row = Job.objects.get(pk=job.pk)
    assert row.result == {"runs": 2, "slept": 20}
    assert broker.count(str(job.pk)) == 2  # the lost message, and the one after the lease ran out


def test_the_command_runs_no_pass_of_the_reconciler_by_hand(
    trip, broker, frozen, workers, gate, monkeypatch
):
    """What queues a job whose worker died is the pass that beat schedules, in
    the worker. The command only looks: the step of the CI proves beat, and
    not a pass the command made on its own."""

    def by_hand(**options):
        raise AssertionError("the command ran the reconciler by hand")

    monkeypatch.setattr(reconcile, "reconcile", by_hand)
    gate.open.set()
    workers()
    job, _made = services.enqueue(trip, operation=smoke.OPERATION, payload={"seconds": 2})
    last = command("--trip", str(trip.id), "await", "--job", str(job.id))
    assert last == f"await: job {job.id} ended succeeded after 1 attempt(s)"


def test_await_refuses_a_job_that_ran_again_where_one_attempt_was_expected(
    trip, broker, frozen, workers, gate
):
    """A restart that lost the job and needed a second attempt is not the warm
    shutdown the step asks about: ``succeeded`` means one attempt."""
    gate.open.set()
    workers()
    job, _made = services.enqueue(trip, operation=smoke.OPERATION, payload={"seconds": 2})
    until(lambda: Job.objects.get(pk=job.pk).status == Status.SUCCEEDED)
    Job.objects.filter(pk=job.pk).update(attempts=2)
    for arguments in ((), ("--expect", "succeeded")):
        with pytest.raises(CommandError, match="succeeded after 2 attempt"):
            command("--trip", str(trip.id), "await", "--job", str(job.pk), *arguments)


def test_await_needs_a_job_that_exists(trip, broker, frozen):
    with pytest.raises(CommandError, match="needs --job"):
        command("--trip", str(trip.id), "await")
    with pytest.raises(CommandError, match="no job"):
        command("--trip", str(trip.id), "await", "--job", str(uuid.uuid4()), "--wait", "0")


def test_the_command_registers_the_handler_of_the_smoke_operation(trip, broker):
    registry._handlers.pop("smoke", None)
    try:
        assert "smoke" not in registry.registered()
        with pytest.raises(CommandError):
            command("--trip", "not-an-id", "once")
        assert "smoke" in registry.registered()
        assert registry.handler_for("smoke") is smoke.handler
    finally:
        smoke.register()


# --- What the step of the CI does around the command --------------------------------


def test_the_trip_is_advanced_and_removed_as_the_step_of_the_ci_does(
    trip, broker, frozen, handlers
):
    """The snippets of the step, in a test: the trip moves on to its next
    revision where the service that advances a revision does it, under the
    lock of its row; and a trip removed takes its jobs with it."""
    job = support.queued(trip, handlers(support.ok))
    with transaction.atomic():
        owned = Trip.objects.select_for_update().get(pk=trip.pk)
        trips._advance(owned, Revision.Reason.CREATED, ())
    assert owned.current_revision == 2
    assert support.fresh(job).status == Status.STALE
    assert Revision.objects.filter(trip_id=trip.pk).count() == 2
    Trip.objects.filter(pk=trip.pk).delete()
    assert not Job.objects.exists()
