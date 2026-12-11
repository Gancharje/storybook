"""The job registry, the job model and the services of the jobs, against
PostgreSQL (PR-05).

What is proved here: the registry (one handler for one operation), what the
database refuses of a job, the logical key and ``enqueue`` — two threads that
ask for the same work at once make one row and one message, and nothing is
handed over before the commit — the jobs that become stale when the trip
moves on, what a worker may keep, stopping and starting again, and what
``progress`` answers.
"""

import hashlib
import uuid
from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, OperationalError, connection, transaction
from django.utils import timezone
from psycopg.errors import DeadlockDetected

from tests import test_jobs_support as support
from tests.tools import make_photos as m
from travelbook.core.clock import iso
from travelbook.core.errors import ApiError
from travelbook.jobs import locks, reconcile, registry, runner, services, tasks
from travelbook.jobs.models import Job, Status
from travelbook.trips import services as trips
from travelbook.trips.models import Trip

# The fixtures of the jobs tests (``tests/test_jobs_support``), found by pytest
# in the namespace of this module; the rest is reached through ``support``.
broker, frozen, handlers = support.broker, support.frozen, support.handlers
pytestmark = support.TRANSACTIONAL

HASH = "0" * 64
PHRASE = "a passphrase chosen for a test account"


class Upload:
    """An uploaded file as the upload service reads it."""

    def __init__(self, name, data):
        self.name = name
        self.size = len(data)
        self.content_type = "application/octet-stream"
        self._data = data

    def read(self, count=-1):
        return self._data if count < 0 else self._data[:count]


def queued(trip, operation, payload=None, **options) -> Job:
    """A job queued for the revision in force; its message is in the broker."""
    job, made = services.enqueue(trip, operation=operation, payload=payload, **options)
    assert made
    return job


def fresh(job) -> Job:
    return Job.objects.get(pk=job.pk)


def refused(status: int, call) -> ApiError:
    with pytest.raises(ApiError) as caught:
        call()
    assert caught.value.status == status
    return caught.value


def moved_on(trip, to: int) -> None:
    """The trip is in revision ``to`` — as a test sets it, without the service
    that advances a revision (one test below goes through that service)."""
    Trip.objects.filter(pk=trip.pk).update(current_revision=to)
    services.revision_advanced(trip, to)


# --- The registry ------------------------------------------------------------------


def test_the_operations_are_the_job_types_of_the_specification():
    assert sorted(registry.OPERATIONS) == [
        "cleanup",
        "finalize_plan",
        "l1",
        "l1_barrier",
        "l2",
        "l3",
        "l3_targeted",
        "l4",
        "l5_plan",
        "l5_review",
        "l5_write",
        "normalize_asset",
        "prepare_layout",
        "produce_component",
        "render",
    ]


def test_the_same_handler_is_registered_once_and_another_handler_is_refused(handlers):
    def handler(job):
        return {}

    operation = handlers(handler)
    registry.register(operation, handler)  # a module imported twice registers twice
    assert registry.handler_for(operation) is handler
    with pytest.raises(RuntimeError, match="another handler"):
        registry.register(operation, lambda job: {})
    assert registry.handler_for(operation) is handler
    with pytest.raises(TypeError):
        registry.register(operation, "not callable")


def test_an_operation_nobody_registered_is_a_lookup_error(handlers):
    operation = handlers(support.ok)
    registry._handlers.pop(operation)
    with pytest.raises(LookupError) as caught:
        registry.handler_for(operation)
    assert operation in str(caught.value)
    assert isinstance(caught.value, registry.NotRegistered)


@pytest.mark.parametrize("name", ["L1", "l 1", "", "1l", "l-1", "l1 ", "x" * 33, 3, None])
def test_an_operation_is_named_in_lower_case_with_underscores(name):
    with pytest.raises(ValueError):
        registry.register(name, lambda job: {})
    with pytest.raises(ValueError):
        services.enqueue(None, operation=name)


def test_the_registry_needs_no_model_and_no_database(handlers, django_db_blocker):
    """A layer registers from the ``ready`` of its app: the registry works
    while no table exists — here with every access to the database refused."""

    def handler(job):
        return {}

    django_db_blocker.block()  # every access to the database is refused again
    try:
        operation = handlers(handler)
        assert registry.handler_for(operation) is handler
        assert operation in registry.registered()
    finally:
        django_db_blocker.unblock()


def test_handed_puts_the_handler_back_after_a_normal_and_an_exceptional_exit(handlers):
    """The gate of a probe lends its handler for one run: what the start
    registered is taken out for the block and put back after it -- after a
    normal exit and after an exceptional one -- and for an operation with
    nothing before, nothing is left behind."""

    def gate(job):
        return {}

    operation = handlers(support.ok)
    registry._handlers.pop(operation)  # the operation stands alone here
    with registry.handed(operation, gate):
        assert registry.handler_for(operation) is gate
    with pytest.raises(registry.NotRegistered):
        registry.handler_for(operation)  # nothing before, nothing after

    operation = handlers(support.ok)
    with registry.handed(operation, gate):
        assert registry.handler_for(operation) is gate
    assert registry.handler_for(operation) is support.ok  # back after a normal exit
    with (
        pytest.raises(RuntimeError, match="the gate ended badly"),
        registry.handed(operation, gate),
    ):
        raise RuntimeError("the gate ended badly")
    assert registry.handler_for(operation) is support.ok  # back after an exceptional one


def test_handed_refuses_a_handler_that_is_not_callable_as_register_does(handlers):
    """``handed`` writes the registry the way ``register`` does: a handler
    that is not callable is refused with the same sentence, and nothing is
    lent."""
    operation = handlers(support.ok)
    with (
        pytest.raises(TypeError, match="must be callable"),
        registry.handed(operation, "not callable"),
    ):
        pass  # never entered
    assert registry.handler_for(operation) is support.ok


# --- What the database refuses -----------------------------------------------------

NOW = timezone.now()


@pytest.mark.parametrize(
    ("why", "fields"),
    [
        ("a lease without running", {"lease_owner": "worker", "lease_expires_at": NOW}),
        ("running without a lease", {"status": "running", "attempts": 1}),
        ("running without an owner", {"status": "running", "attempts": 1, "lease_expires_at": NOW}),
        (
            "running with no attempt",
            {"status": "running", "attempts": 0, "lease_owner": "w", "lease_expires_at": NOW},
        ),
        ("succeeded with no attempt", {"status": "succeeded", "attempts": 0, "finished_at": NOW}),
        (
            "failed with no attempt",
            {
                "status": "failed",
                "attempts": 0,
                "error": "x",
                "error_code": "x",
                "finished_at": NOW,
            },
        ),
        ("an error without failed", {"error": "x", "error_code": "x"}),
        ("failed without an error", {"status": "failed", "attempts": 1, "finished_at": NOW}),
        (
            "failed without a code",
            {"status": "failed", "attempts": 1, "error": "x", "finished_at": NOW},
        ),
        ("retryable outside failed", {"retryable": True}),
        ("a retry outside a retryable failure", {"retry_after": NOW}),
        ("ended without a finish", {"status": "succeeded", "attempts": 1}),
        ("not ended, finished", {"finished_at": NOW}),
        ("a reason on a queued job", {"reason": "why"}),
        ("a hash that is no SHA-256", {"input_hash": "abc"}),
        ("a payload that is not an object", {"payload": [1]}),
        ("a result that is not an object", {"result": "text"}),
        ("revision zero", {"revision": 0}),
        ("no attempt at all", {"max_attempts": 0}),
    ],
)
def test_the_database_refuses_what_no_job_may_be(trip, why, fields):
    base = {
        "trip": trip,
        "revision": 1,
        "operation": "test_never",
        "input_hash": HASH,
        "max_attempts": 3,
    }
    with transaction.atomic(), pytest.raises(IntegrityError):
        Job.objects.create(**{**base, **fields})
    assert not Job.objects.filter(operation="test_never").exists(), why


def test_the_logical_key_is_unique(trip):
    same = {
        "trip": trip,
        "revision": 1,
        "operation": "test_same",
        "input_hash": HASH,
        "prompt_version": "",
        "config_version": "",
        "max_attempts": 3,
    }
    Job.objects.create(**same)
    with transaction.atomic(), pytest.raises(IntegrityError):
        Job.objects.create(**same)
    # Another payload on the same revision is another job.
    Job.objects.create(**{**same, "input_hash": "1" * 64})
    assert Job.objects.filter(operation="test_same").count() == 2


def test_a_row_that_exists_is_never_written_as_a_whole(trip, broker, handlers):
    job = queued(trip, handlers(support.ok))
    job.max_attempts = 9
    with pytest.raises(RuntimeError):
        job.save()
    job.save(update_fields=["max_attempts"])  # field by field is the way
    assert fresh(job).max_attempts == 9


def test_a_job_leaves_only_with_its_trip(trip, broker, handlers):
    operation = handlers(support.ok)
    queued(trip, operation, {"a": 1})
    queued(trip, operation, {"a": 2})
    assert Job.objects.filter(trip=trip).count() == 2
    Trip.objects.filter(pk=trip.pk).delete()
    assert not Job.objects.filter(trip_id=trip.pk).exists()


def test_the_input_hash_is_the_sha256_of_the_canonical_json():
    payload = {"b": [1, {"d": "é", "c": None}], "a": 1}
    canonical = '{"a":1,"b":[1,{"c":null,"d":"é"}]}'
    assert services.input_hash(payload) == hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    # The order of the keys of what a caller passes changes nothing.
    reordered = {"a": 1, "b": [1, {"c": None, "d": "é"}]}
    assert services.input_hash(reordered) == services.input_hash(payload)
    assert services.input_hash({}) == hashlib.sha256(b"{}").hexdigest()
    assert services.input_hash(None) == hashlib.sha256(b"null").hexdigest()
    with pytest.raises(ValueError):
        services.input_hash({"nan": float("nan")})


# --- enqueue -----------------------------------------------------------------------


def test_enqueue_makes_a_job_for_the_revision_in_force_and_hands_it_over_at_the_commit(
    trip, broker, handlers, frozen
):
    operation = handlers(support.ok)
    with transaction.atomic():
        job, made = services.enqueue(
            trip,
            operation=operation,
            payload={"photo": 3},
            prompt_version="p1",
            config_version="c1",
        )
        assert made
        # Inside the transaction: the row exists, nothing was handed over.
        assert Job.objects.filter(pk=job.pk).exists()
        assert broker == []
    assert broker == [str(job.pk)]
    row = fresh(job)
    assert row.status == Status.QUEUED
    assert (row.revision, trip.current_revision) == (1, 1)
    assert row.input_hash == services.input_hash({"photo": 3})
    assert row.payload == {"photo": 3}
    assert (row.prompt_version, row.config_version) == ("p1", "c1")
    assert (row.max_attempts, row.attempts) == (4, 0)  # JOBS_MAX_ATTEMPTS, never run
    assert row.sent_at == frozen.at
    assert (row.retry_after, row.run_after, row.lease_owner) == (None, None, "")


def test_a_rolled_back_transaction_queues_nothing(trip, broker, handlers):
    operation = handlers(support.ok)
    with pytest.raises(RuntimeError), transaction.atomic():
        services.enqueue(trip, operation=operation, payload={"a": 1})
        raise RuntimeError("the request failed after all")
    assert not Job.objects.exists()
    assert broker == []


@pytest.mark.parametrize("trip_has_jobs", [False, True], ids=["first-job", "trip-with-jobs"])
def test_two_threads_that_enqueue_one_logical_key_at_once_make_one_row_and_one_message(
    trip, broker, frozen, handlers, trip_has_jobs
):
    """The stable logical key: two requests for the same work are one job.
    The first job of a trip has no row to lock the trip through; the second
    road of ``enqueue`` is the one taken then."""
    operation = handlers(support.ok)
    if trip_has_jobs:
        services.enqueue(trip, operation=operation, payload={"other": True})

    def ask():
        return services.enqueue(
            trip, operation=operation, payload={"photo": 7}, prompt_version="p1"
        )

    answers = support.at_once(ask, ask)
    assert all(isinstance(answer, tuple) for answer in answers), answers
    rows = list(
        Job.objects.filter(
            operation=operation, input_hash=services.input_hash({"photo": 7}), prompt_version="p1"
        )
    )
    assert len(rows) == 1
    assert sorted(made for _job, made in answers) == [False, True]
    assert {job.pk for job, _made in answers} == {rows[0].pk}
    assert broker.count(str(rows[0].id)) == 1
    assert len(broker) == (2 if trip_has_jobs else 1)


def test_the_same_work_is_one_job_and_another_payload_or_version_another(trip, broker, handlers):
    operation = handlers(support.ok)
    first, made = services.enqueue(trip, operation=operation, payload={"a": 1, "b": 2})
    again, made_again = services.enqueue(trip, operation=operation, payload={"b": 2, "a": 1})
    other, made_other = services.enqueue(trip, operation=operation, payload={"a": 2, "b": 1})
    versioned, made_version = services.enqueue(
        trip, operation=operation, payload={"a": 1, "b": 2}, config_version="c2"
    )
    assert (made, made_again, made_other, made_version) == (True, False, True, True)
    assert again.pk == first.pk
    assert Job.objects.filter(operation=operation).count() == 3
    assert sorted(broker) == sorted(str(job.pk) for job in (first, other, versioned))


def test_an_explicit_revision_that_is_not_in_force_is_refused_and_nothing_is_written(
    trip, broker, handlers
):
    operation = handlers(support.ok)
    error = refused(409, lambda: services.enqueue(trip, operation=operation, revision=2))
    assert error.details == {"revision": 1, "expected_revision": 2}
    assert not Job.objects.exists()
    assert broker == []
    # The revision in force is accepted, and None means the same.
    assert services.enqueue(trip, operation=operation, revision=1)[0].revision == 1


def test_a_job_for_a_revision_that_moved_meanwhile_is_made_for_the_one_in_force(
    trip, broker, handlers, monkeypatch
):
    """The first job of a trip is made before the trip can be locked: the
    revision the trip carries was read, then the trip moved on before the row
    was made. The job is made for the revision in force, not for the old one."""
    operation = handlers(support.ok)
    real = Job.objects.create
    advanced = False

    def create(*args, **fields):
        nonlocal advanced
        if not advanced:
            advanced = True
            Trip.objects.filter(pk=trip.pk).update(current_revision=5)
        return real(*args, **fields)

    monkeypatch.setattr(Job.objects, "create", create)
    job, made = services.enqueue(trip, operation=operation, payload={"a": 1})
    assert made and advanced
    assert fresh(job).revision == 5
    assert Job.objects.filter(trip=trip).count() == 1


def deadlock_detected() -> OperationalError:
    """What Django raises when PostgreSQL ends a transaction because two held
    each other: its own error, the driver's kept as the cause."""
    error = OperationalError("deadlock detected")
    error.__cause__ = DeadlockDetected("deadlock detected")
    return error


def test_a_caller_that_the_database_ended_in_a_deadlock_asks_once_more(
    trip, broker, handlers, monkeypatch
):
    """Two callers that ask for the first job of a trip at once can hold each
    other — the two roads of ``enqueue`` — and the database ends one of them.
    Nothing was written by that one: it asks once more, and finds one row."""
    operation = handlers(support.ok)
    reach = locks.trip_of
    asked = []

    def deadlocked_once(trip_id):
        asked.append(trip_id)
        if len(asked) == 1:
            raise deadlock_detected()
        return reach(trip_id)

    monkeypatch.setattr(locks, "trip_of", deadlocked_once)
    job, made = services.enqueue(trip, operation=operation, payload={"a": 1})
    assert made and asked == [trip.pk, trip.pk]
    assert broker == [str(job.pk)]  # one row, one message
    assert services.enqueue(trip, operation=operation, payload={"a": 1}) == (fresh(job), False)
    assert asked == [trip.pk] * 3 and broker == [str(job.pk)]


def test_only_a_deadlock_is_asked_again(trip, broker, handlers, monkeypatch):
    """Any other error of the database ends ``enqueue``; a deadlock twice ends
    it too: the second asking is the last."""

    def unreachable(trip_id):
        raise OperationalError("the connection was closed")

    monkeypatch.setattr(locks, "trip_of", unreachable)
    operation = handlers(support.ok)
    with pytest.raises(OperationalError, match="connection was closed"):
        services.enqueue(trip, operation=operation)
    asked = []

    def always_deadlocked(trip_id):
        asked.append(trip_id)
        raise deadlock_detected()

    monkeypatch.setattr(locks, "trip_of", always_deadlocked)
    with pytest.raises(OperationalError):
        services.enqueue(trip, operation=operation)
    assert len(asked) == 2
    assert broker == [] and not Job.objects.exists()


def test_a_deadlock_inside_the_transaction_of_a_caller_is_not_asked_again(
    trip, broker, handlers, monkeypatch
):
    """Inside a transaction of a caller the database ended that whole
    transaction: it is the caller's to begin again, not ``enqueue``'s."""
    asked = []

    def deadlocked(trip_id):
        asked.append(trip_id)
        raise deadlock_detected()

    monkeypatch.setattr(locks, "trip_of", deadlocked)
    operation = handlers(support.ok)
    with pytest.raises(OperationalError), transaction.atomic():
        services.enqueue(trip, operation=operation)
    assert asked == [trip.pk]
    assert broker == [] and not Job.objects.exists()


def test_a_job_for_a_deleted_trip_is_refused(trip, broker, handlers):
    operation = handlers(support.ok)
    Trip.objects.filter(pk=trip.pk).update(active=False, deleted_at=timezone.now())
    refused(409, lambda: services.enqueue(trip, operation=operation))
    assert not Job.objects.exists()
    assert broker == []


def test_a_record_is_of_its_own_operation_and_of_no_product(trip):
    """(ruling of the second review, V12) A record -- the row a call made in
    this very process leaves with -- is of the record's own operation: no
    product's job, no handler of one, never delivered to a broker. The trip
    is named by its id, and the revision is the one its own row carries."""
    job = services.record(trip.id, input_hash="c" * 64)

    assert job.operation == services.RECORD_OPERATION == "probe"
    assert job.trip_id == trip.id and job.revision == trip.current_revision
    assert (job.status, job.attempts, job.max_attempts) == (Status.SUCCEEDED, 1, 1)
    assert job.started_at is not None and job.finished_at is not None
    with pytest.raises(registry.NotRegistered):
        registry.handler_for(services.RECORD_OPERATION)  # no worker claims one

    # The record of a trip that does not exist, or is not active, is refused.
    with pytest.raises(LookupError):
        services.record(uuid.uuid4(), input_hash="d" * 64)
    Trip.objects.filter(pk=trip.pk).update(active=False, deleted_at=timezone.now())
    with pytest.raises(LookupError):
        services.record(trip.id, input_hash="e" * 64)
    assert Job.objects.count() == 1  # the first record alone stands


def test_a_record_of_a_key_that_is_taken_is_refused_as_a_lookup_error(trip):
    """(ruling of the live run of 2026-12-09, G2) One key, one record: a
    second record of the same key is a clean refusal that names what
    happened -- ``LookupError``, never the database's traceback. The caller
    decides what a refused record means; here it is only refused."""
    services.record(trip.id, input_hash="c" * 64)
    with pytest.raises(LookupError, match="already exists"):
        services.record(trip.id, input_hash="c" * 64)
    assert Job.objects.count() == 1  # the first record alone stands


def test_an_integrity_error_that_is_not_the_key_is_raised_as_it_is(trip):
    """(the follow-up of G2) Only the taken key is the clean refusal. An
    integrity error of any other constraint -- here ``jobs_job_input_hash``,
    the shape the model asks of a hash -- is the database's own answer, and
    is raised as it is: naming it a taken key would be untrue, for no record
    of this key stands."""
    # Sixty-four characters, as the record asks, but no hash: the model's own
    # check refuses them, and the refusal names its constraint.
    with pytest.raises(IntegrityError, match="jobs_job_input_hash"):
        services.record(trip.id, input_hash="z" * 64)
    assert Job.objects.count() == 0  # nothing was written, and nothing named a key


def test_a_synthetic_integrity_error_is_raised_as_it_is(trip, monkeypatch):
    """(fix round) An integrity error that names no constraint at all -- no
    cause, or a cause without the driver's ``diag`` -- is not a taken key
    either: the very object that came in goes out, and the caller reads of
    it what it needs itself."""
    broken = IntegrityError("the database refused, and named no constraint")

    def without_cause(**kwargs):
        raise broken

    monkeypatch.setattr(Job.objects, "create", without_cause)
    with pytest.raises(IntegrityError) as raised:
        services.record(trip.id, input_hash="c" * 64)
    assert raised.value is broken

    class BareCause(Exception):
        """The shape of an error of a driver without its ``diag``."""

    def with_a_bare_cause(**kwargs):
        raise broken from BareCause()

    monkeypatch.setattr(Job.objects, "create", with_a_bare_cause)
    with pytest.raises(IntegrityError) as raised:
        services.record(trip.id, input_hash="d" * 64)
    assert raised.value is broken
    assert Job.objects.filter(operation=services.RECORD_OPERATION).count() == 0


def test_a_refused_record_leaves_the_transaction_of_its_caller_usable(trip, broker, handlers):
    """(fix round) A record refused inside a transaction of the caller does
    not end that transaction: the caller goes on writing in it and the
    commit carries what it wrote -- no row of the refused record stands.
    The refusal is the database's own: sixty-four characters that are no
    hash, refused by the model's own check, which names its constraint."""
    operation = handlers(support.ok)
    with transaction.atomic():  # a caller's own transaction
        with pytest.raises(IntegrityError, match="jobs_job_input_hash"):
            services.record(trip.id, input_hash="z" * 64)
        job, made = services.enqueue(trip, operation=operation)  # the caller goes on
        assert made
    assert broker == [str(job.pk)]  # the transaction committed, message and all
    assert Job.objects.filter(operation=services.RECORD_OPERATION).count() == 0
    assert Job.objects.filter(pk=job.pk, operation=operation).exists()


def test_a_deferred_job_is_not_handed_over_before_its_time(trip, broker, frozen, handlers):
    operation = handlers(support.ok)
    job, made = services.enqueue(
        trip, operation=operation, run_after=frozen.at + timedelta(seconds=30)
    )
    assert made
    assert fresh(job).status == Status.QUEUED
    assert fresh(job).sent_at is None
    assert broker == []


def test_an_existing_job_is_answered_as_it_is_whatever_its_state(trip, broker, handlers):
    operation = handlers(support.ok)
    job, _made = services.enqueue(trip, operation=operation, payload={"a": 1})
    services.cancel(trip, job.pk)
    broker.clear()
    answered, made = services.enqueue(trip, operation=operation, payload={"a": 1})
    assert (made, answered.pk, answered.status) == (False, job.pk, Status.CANCELED)
    assert broker == []  # only retry and resume make a job run again


def test_a_malformed_operation_or_version_is_a_mistake_of_the_caller(trip):
    with pytest.raises(ValueError):
        services.enqueue(trip, operation="L1")
    with pytest.raises(ValueError):
        services.enqueue(trip, operation="l1", prompt_version="x" * 65)
    with pytest.raises(ValueError):
        services.enqueue(trip, operation="l1", payload=[1, 2])


# --- The trip moves on -------------------------------------------------------------


def test_revision_advanced_makes_queued_and_paused_jobs_of_older_revisions_stale(
    trip, broker, frozen, handlers, settings
):
    settings.JOBS_MAX_ATTEMPTS = 1
    failing = handlers(support.boom)
    operation = handlers(support.ok)
    jobs = {
        "queued": queued(trip, operation, {"s": "queued"}),
        "paused": queued(trip, operation, {"s": "paused"}),
        "canceled": queued(trip, operation, {"s": "canceled"}),
        "running": queued(trip, operation, {"s": "running"}),
        "succeeded": queued(trip, operation, {"s": "succeeded"}),
        "failed": queued(trip, failing, {"s": "failed"}),
    }
    services.pause(trip, jobs["paused"].pk, "The budget is used up.")
    services.cancel(trip, jobs["canceled"].pk)
    runner.claim(jobs["running"].pk, "worker")
    assert tasks.run(str(jobs["succeeded"].pk)) == Status.SUCCEEDED
    assert tasks.run(str(jobs["failed"].pk)) == Status.FAILED
    before = {name: fresh(job).status for name, job in jobs.items()}
    assert [name for name, status in before.items() if status != name] == []

    assert services.revision_advanced(trip, 2) == 2  # queued and paused
    after = {name: fresh(job).status for name, job in jobs.items()}
    assert [name for name, status in after.items() if status != name] == ["queued", "paused"]
    assert after["queued"] == after["paused"] == Status.STALE
    assert fresh(jobs["paused"]).reason == ""
    assert fresh(jobs["running"]).lease_owner == "worker"
    # The revision in force is not an older one: nothing is touched.
    assert services.revision_advanced(trip, 2) == 0
    assert services.revision_advanced(trip, 1) == 0


def test_revision_advanced_ends_the_failures_of_older_revisions_that_waited_for_another_attempt(
    trip, broker, frozen, handlers, settings
):
    settings.JOBS_MAX_ATTEMPTS = 3
    waiting = queued(trip, handlers(support.boom), {"s": "waiting"})
    settled = queued(trip, handlers(support.refuse), {"s": "settled"})
    assert tasks.run(str(waiting.pk)) == Status.FAILED
    assert tasks.run(str(settled.pk)) == Status.FAILED
    assert fresh(waiting).retry_after == frozen.at + timedelta(seconds=5)

    assert services.revision_advanced(trip, 2) == 1
    row = fresh(waiting)
    assert (row.status, row.retry_after, row.retryable) == (Status.STALE, None, False)
    assert (row.error, row.error_code, row.finished_at) == ("", "", frozen.at)
    # A failure that is never asked again on its own is left as the person saw it.
    assert fresh(settled).status == Status.FAILED
    assert services.revision_advanced(trip, 2) == 0
    # Its wait is over: nothing is handed over, and nothing could be claimed.
    frozen.advance(1000)
    assert reconcile.reconcile(now=frozen.at) == dict.fromkeys(
        ("requeued", "failed", "resumed", "resent", "stale"), 0
    )
    assert runner.claim(waiting.pk, "a-late-message") is None
    assert broker.count(str(waiting.pk)) == 1


def test_adding_a_photo_makes_the_queued_job_of_the_old_revision_stale_in_the_same_transaction(
    trip, broker, handlers, monkeypatch, private_media
):
    """Through the real service that advances a revision (PR-04): the job is
    marked inside the transaction that writes the new revision, under its lock."""
    operation = handlers(support.ok)
    job = queued(trip, operation, {"photo": 1})
    seen = []
    real = services.revision_advanced

    def watched(changed, revision):
        seen.append((changed.pk, revision, connection.in_atomic_block))
        return real(changed, revision)

    monkeypatch.setattr(services, "revision_advanced", watched)
    private_media.mkdir(parents=True, exist_ok=True)
    name, data = m.photo(1)
    trips.add_assets(
        trip.owner, trip.id, [Upload(name, data)], idempotency_key="add-1", expected_revision=1
    )
    trip.refresh_from_db()
    assert trip.current_revision == 2
    assert seen == [(trip.pk, 2, True)]
    assert fresh(job).status == Status.STALE
    # The message that was handed over for it delivers nothing.
    assert tasks.run(str(job.pk)) is None
    # For the revision in force nothing was asked yet: the stale job is of the
    # revision the trip left, and progress speaks of the revision in force.
    assert services.progress(trip)["counts"] == support.counts()
    assert services.jobs_of(trip) == []


def test_removing_a_photo_makes_the_jobs_of_the_old_revision_stale(
    trip, broker, handlers, private_media
):
    operation = handlers(support.ok)
    private_media.mkdir(parents=True, exist_ok=True)
    name, data = m.photo(1)
    answer = trips.add_assets(
        trip.owner, trip.id, [Upload(name, data)], idempotency_key="add-1", expected_revision=1
    )
    asset_id = answer.body["accepted"][0]["asset_id"]
    job = queued(trip, operation, {"photo": 1})
    trips.remove_asset(
        trip.owner, trip.id, asset_id, idempotency_key="remove-1", expected_revision=2
    )
    assert fresh(job).status == Status.STALE


# --- What a worker keeps -----------------------------------------------------------


def test_a_checkpoint_is_kept_under_the_lease_and_merges_with_what_was_kept(
    trip, broker, frozen, handlers
):
    operation = handlers(support.ok)
    job = queued(trip, operation, {"a": 1})
    record = runner.claim(job.pk, "worker")
    services.checkpoint(record, {"paid": "first"})
    services.checkpoint(record, {"more": [1, 2]})
    assert fresh(job).result == {"paid": "first", "more": [1, 2]}
    assert record.result == {"paid": "first", "more": [1, 2]}
    # A checkpoint changes the result, never the state.
    row = fresh(job)
    assert (row.status, row.attempts, row.lease_owner) == (Status.RUNNING, 1, "worker")


@pytest.mark.parametrize("data", [None, "text", [1, 2], {"no": {1, 2}}])
def test_what_cannot_be_kept_as_json_is_refused_before_anything_is_written(
    trip, broker, handlers, data
):
    operation = handlers(support.ok)
    job = queued(trip, operation)
    record = runner.claim(job.pk, "worker")
    error = refused(422, lambda: services.checkpoint(record, data))
    assert error.code == "invalid_result"
    assert fresh(job).result == {}


def test_a_worker_that_does_not_hold_the_job_keeps_nothing(trip, broker, handlers):
    operation = handlers(support.ok)
    job = queued(trip, operation)
    record = runner.claim(job.pk, "worker")
    impostor = fresh(job)
    impostor.lease_owner = "somebody-else"
    error = refused(409, lambda: services.checkpoint(impostor, {"paid": "x"}))
    assert error.details == {"job_id": str(job.pk)}
    # Canceled while it ran: the worker that holds it keeps nothing more.
    services.cancel(trip, job.pk)
    refused(409, lambda: services.checkpoint(record, {"paid": "x"}))
    assert fresh(job).result == {}


# --- Stopping and starting again ---------------------------------------------------


def failed(trip, operation, payload=None) -> Job:
    """A job that failed and is not asked again by itself."""
    job = queued(trip, operation, payload)
    tasks.run(str(job.pk))
    row = fresh(job)
    assert row.status == Status.FAILED, row.status
    return row


@pytest.fixture
def one_attempt(settings):
    """A job has one attempt: a failure is for a person to decide about."""
    settings.JOBS_MAX_ATTEMPTS = 1
    return 1


def test_retry_queues_that_one_job_by_its_id_with_its_attempts_kept(
    trip, broker, frozen, handlers, one_attempt
):
    failing = handlers(support.boom)
    first = failed(trip, failing, {"a": 1})
    second = failed(trip, failing, {"a": 2})
    broker.clear()
    answered = services.retry(trip, first.pk)
    assert answered.pk == first.pk
    assert answered.status == Status.QUEUED
    assert answered.attempts == 1  # kept: not a blind restart
    assert (answered.error, answered.error_code, answered.retryable) == ("", "", False)
    assert (answered.retry_after, answered.finished_at) == (None, None)
    assert answered.payload == {"a": 1}
    assert broker == [str(first.pk)]  # one message: nothing else is restarted
    assert fresh(second).status == Status.FAILED
    # A person asked for it: it runs once more and counts its second attempt.
    tasks.run(str(first.pk))
    row = fresh(first)
    assert (row.status, row.attempts) == (Status.FAILED, 2)


def test_retry_of_a_job_that_cannot_be_retried_is_409(trip, broker, frozen, handlers, one_attempt):
    operation = handlers(support.ok)
    states = {
        "queued": queued(trip, operation, {"s": "queued"}),
        "running": queued(trip, operation, {"s": "running"}),
        "succeeded": queued(trip, operation, {"s": "succeeded"}),
        "paused": queued(trip, operation, {"s": "paused"}),
    }
    runner.claim(states["running"].pk, "worker")
    tasks.run(str(states["succeeded"].pk))
    services.pause(trip, states["paused"].pk, "no budget")
    broker.clear()
    for name, job in states.items():
        error = refused(409, lambda job=job: services.retry(trip, job.pk))
        assert error.job_id == str(job.pk)
        assert error.details == {"status": name}
    assert "resume" in services.PAUSED_MESSAGE
    assert {name: fresh(job).status for name, job in states.items()} == {
        name: Status(name) for name in states
    }
    assert broker == []


def test_retry_of_a_stale_job_depends_on_its_revision(trip, broker, frozen, handlers):
    failing = handlers(support.boom)
    refusing = handlers(support.stale)
    old = queued(trip, failing, {"s": "old"})
    moved_on(trip, 2)
    assert fresh(old).status == Status.STALE
    error = refused(409, lambda: services.retry(trip, old.pk))
    assert error.details == {"revision": 2, "job_revision": 1}
    # A job of the revision in force whose handler could not write (409) is
    # stale too — and a person may ask for that one again.
    in_force = queued(trip, refusing, {"s": "in force"})
    tasks.run(str(in_force.pk))
    assert fresh(in_force).status == Status.STALE
    assert services.retry(trip, in_force.pk).status == Status.QUEUED


def test_a_canceled_job_runs_again_when_a_person_asks_for_it(trip, broker, handlers):
    operation = handlers(support.ok)
    job = queued(trip, operation)
    services.cancel(trip, job.pk)
    broker.clear()
    assert services.retry(trip, job.pk).status == Status.QUEUED
    assert broker == [str(job.pk)]


def test_cancel_stops_a_queued_job_and_it_never_runs(trip, broker, handlers):
    ran = []

    def counting(job):
        ran.append(job.pk)
        return support.ok(job)

    operation = handlers(counting)
    job = queued(trip, operation)
    stopped = services.cancel(trip, job.pk)
    assert stopped.status == Status.CANCELED
    assert stopped.finished_at is not None
    # The message that was handed over before arrives, twice: nothing runs.
    assert tasks.run(str(job.pk)) is None
    assert tasks.run(str(job.pk)) is None
    assert ran == []
    row = fresh(job)
    assert (row.status, row.attempts, row.result, row.finished_at) == (
        Status.CANCELED,
        0,
        {},
        stopped.finished_at,
    )


def test_cancel_asked_again_changes_nothing_and_an_ended_job_is_409(trip, broker, frozen, handlers):
    operation = handlers(support.ok)
    job = queued(trip, operation)
    first = services.cancel(trip, job.pk)
    again = services.cancel(trip, job.pk)
    assert (again.pk, again.status, again.finished_at) == (
        first.pk,
        Status.CANCELED,
        first.finished_at,
    )
    done = queued(trip, operation, {"s": "done"})
    tasks.run(str(done.pk))
    error = refused(409, lambda: services.cancel(trip, done.pk))
    assert error.job_id == str(done.pk)
    assert fresh(done).status == Status.SUCCEEDED


def test_cancel_all_stops_the_open_jobs_of_the_trip_and_counts_them(
    trip, broker, handlers, one_attempt
):
    operation = handlers(support.ok)
    failing = handlers(support.refuse)
    mine = {
        "queued": queued(trip, operation, {"s": "queued"}),
        "running": queued(trip, operation, {"s": "running"}),
        "paused": queued(trip, operation, {"s": "paused"}),
        "failed": queued(trip, failing, {"s": "failed"}),
        "canceled": queued(trip, operation, {"s": "canceled"}),
        "done": queued(trip, operation, {"s": "done"}),
    }
    runner.claim(mine["running"].pk, "worker")
    services.pause(trip, mine["paused"].pk, "no budget")
    services.cancel(trip, mine["canceled"].pk)
    tasks.run(str(mine["done"].pk))
    tasks.run(str(mine["failed"].pk))
    assert fresh(mine["failed"]).status == Status.FAILED
    stranger = get_user_model().objects.create_user("stranger", password=PHRASE)
    theirs = queued(trips.create_trip(stranger, language="en", consent=True), operation)

    assert services.cancel_all(trip) == 4  # queued, running, paused, failed
    after = {name: fresh(job).status for name, job in mine.items()}
    assert after == {
        name: (Status.SUCCEEDED if name == "done" else Status.CANCELED) for name in mine
    }
    stopped = fresh(mine["running"])
    assert (stopped.lease_owner, stopped.lease_expires_at, stopped.error) == ("", None, "")
    assert fresh(theirs).status == Status.QUEUED
    assert services.cancel_all(trip) == 0  # asked again: nothing left to stop
    empty = trips.create_trip(stranger, language="en", consent=True)
    assert services.cancel_all(empty) == 0  # a trip without a job


def test_pause_keeps_the_reason_and_resume_queues_the_job_again(trip, broker, frozen, handlers):
    operation = handlers(support.ok)
    job = queued(trip, operation)
    paused = services.pause(trip, job.pk, "  The budget is used up.  ")
    assert (paused.status, paused.reason) == (Status.PAUSED, "The budget is used up.")
    assert paused.retry_after is None
    assert services.pause(trip, job.pk, "Still no budget.").reason == "Still no budget."
    broker.clear()
    resumed = services.resume(trip, job.pk)
    assert resumed.status == Status.QUEUED
    assert resumed.reason == ""
    assert resumed.attempts == 0
    assert broker == [str(job.pk)]
    error = refused(409, lambda: services.resume(trip, job.pk))  # not paused any more
    assert error.details == {"status": Status.QUEUED}
    assert broker == [str(job.pk)]


def test_a_job_that_ended_is_neither_paused_nor_resumed(trip, broker, handlers):
    operation = handlers(support.ok)
    done = queued(trip, operation, {"s": "done"})
    tasks.run(str(done.pk))
    error = refused(409, lambda: services.pause(trip, done.pk, "why"))
    assert error.details == {"status": Status.SUCCEEDED}
    refused(409, lambda: services.resume(trip, done.pk))
    assert fresh(done).status == Status.SUCCEEDED


def test_a_job_scheduled_for_later_keeps_its_time_when_it_is_resumed(
    trip, broker, frozen, handlers
):
    """``pause`` kept the moment a job was scheduled for and ``resume`` cleared
    it: resumed before its time, the job ran at once. It keeps its time."""
    operation = handlers(support.ok)
    at = frozen.at + timedelta(hours=1)
    job = queued(trip, operation, {"s": "later"}, run_after=at)
    services.pause(trip, job.pk, "The budget is used up.")
    assert fresh(job).run_after == at
    resumed = services.resume(trip, job.pk)
    assert (resumed.status, resumed.run_after, resumed.sent_at) == (Status.QUEUED, at, None)
    assert broker == []  # nothing is handed over before its time
    assert tasks.run(str(job.pk)) is None  # and a message that came would claim nothing
    nothing = dict.fromkeys(("requeued", "failed", "resumed", "resent", "stale"), 0)
    assert reconcile.reconcile(now=at - timedelta(seconds=1)) == nothing
    frozen.advance(3600)  # its time has come
    assert reconcile.reconcile(now=frozen.at)["resent"] == 1
    assert broker == [str(job.pk)]
    assert tasks.run(str(job.pk)) == Status.SUCCEEDED
    # A job that failed was run already: asked again, it is handed over at once.
    failed = queued(trip, handlers(support.boom), {"s": "failed"})
    assert tasks.run(str(failed.pk)) == Status.FAILED
    broker.clear()
    assert services.retry(trip, failed.pk).sent_at == frozen.at
    assert broker == [str(failed.pk)]


def test_a_paused_job_of_a_revision_the_trip_left_is_not_resumed(trip, broker, handlers):
    operation = handlers(support.ok)
    job = queued(trip, operation)
    services.pause(trip, job.pk, "no budget")
    moved_on(trip, 2)
    assert fresh(job).status == Status.STALE
    refused(409, lambda: services.resume(trip, job.pk))


def test_pause_of_a_running_job_takes_its_lease_away(trip, broker, handlers):
    operation = handlers(support.ok)
    job = queued(trip, operation)
    runner.claim(job.pk, "worker")
    paused = services.pause(trip, job.pk, "no budget")
    assert (paused.status, paused.lease_owner, paused.lease_expires_at) == (Status.PAUSED, "", None)


def test_a_job_of_another_trip_or_no_job_is_404(trip, broker, handlers):
    operation = handlers(support.ok)
    job = queued(trip, operation)
    other = trips.create_trip(trip.owner, language="en", consent=True)
    refused(404, lambda: services.retry(other, job.pk))
    refused(404, lambda: services.cancel(other, job.pk))
    refused(404, lambda: services.pause(other, job.pk, "why"))
    refused(404, lambda: services.resume(other, job.pk))
    refused(404, lambda: services.retry(trip, "not-a-uuid"))
    refused(404, lambda: services.retry(trip, "00000000-0000-4000-8000-000000000000"))
    refused(404, lambda: services.job_payload(Job(id="00000000-0000-4000-8000-000000000000")))
    # A job of another trip is never a job of this one, even for its owner.
    stranger = get_user_model().objects.create_user("stranger", password=PHRASE)
    theirs = queued(trips.create_trip(stranger, language="en", consent=True), operation)
    refused(404, lambda: services.retry(trip, theirs.pk))
    assert (fresh(job).status, fresh(theirs).status) == (Status.QUEUED, Status.QUEUED)


def test_a_job_of_another_trip_is_refused_without_locking_that_trip(
    trip, broker, handlers, monkeypatch
):
    """``POST /trips/{mine}/jobs/{theirs}/cancel`` names the job of another
    person. The row of that person's trip is never locked: two crossing
    requests would otherwise hold their own trip and wait for each other's,
    and the database ends one of them. A probe from another connection, with
    NOWAIT, looks at the moment between the lock of the trip and the lock of
    the job — where reaching the trip through the job alone once locked the
    trip of whoever owned the job."""
    operation = handlers(support.ok)
    stranger = get_user_model().objects.create_user("stranger", password=PHRASE)
    other = trips.create_trip(stranger, language="en", consent=True)
    made = {holder.pk: queued(holder, operation) for holder in (trip, other)}

    def free(trip_id) -> str:
        # NOWAIT: the statement fails at once instead of waiting for a lock.
        with transaction.atomic():
            Trip.objects.select_for_update(nowait=True).get(pk=trip_id)
        return "free"

    seen = []
    lock_the_job = locks.job_of

    def lock_the_job_and_look(trip_id, job_id):
        seen.append(support.at_once(lambda: free(trip.pk), lambda: free(other.pk)))
        return lock_the_job(trip_id, job_id)

    def asked(caller, change, job_id) -> None:
        with transaction.atomic():
            # As the request holds it (``trips.services.answer_request``): the
            # row of the caller's trip, locked for the whole request.
            Trip.objects.select_for_update().get(pk=caller.pk)
            refused(404, lambda: change(caller, job_id))
        # The caller's trip is locked; the trip of the job's owner is not.
        looked = seen[-1]
        assert [
            "locked" if isinstance(outcome, OperationalError) else outcome for outcome in looked
        ] == ["locked" if holder is caller else "free" for holder in (trip, other)], looked

    monkeypatch.setattr(locks, "job_of", lock_the_job_and_look)
    changes = (
        services.cancel,
        services.retry,
        lambda caller, job_id: services.pause(caller, job_id, "why"),
        services.resume,
    )
    for caller, owner in ((trip, other), (other, trip)):
        for change in changes:
            asked(caller, change, made[owner.pk].pk)


def test_the_reason_of_a_pause_is_a_text_and_never_long(trip, broker, handlers):
    operation = handlers(support.ok)
    job = queued(trip, operation)
    with pytest.raises(ValueError):
        services.pause(trip, job.pk, None)
    paused = services.pause(trip, job.pk, "x" * 5000)
    assert len(paused.reason) == services.REASON_MAX_LENGTH


# --- Progress ----------------------------------------------------------------------


def test_progress_of_a_trip_without_jobs(trip):
    assert services.progress(trip) == {
        "revision": 1,
        "counts": support.counts(),
        "running": [],
        "failed": [],
        "latest": {},
    }
    assert services.jobs_of(trip) == []


def test_progress_reflects_the_database_in_every_state(trip, broker, frozen, handlers, settings):
    settings.JOBS_MAX_ATTEMPTS = 3
    left = queued(trip, handlers(support.ok), {"s": "revision 1"})
    moved_on(trip, 2)
    assert fresh(left).status == Status.STALE
    handlers_of = {
        "queued": handlers(support.ok),
        "running": handlers(support.boom),
        "succeeded": handlers(support.ok),
        "waiting": handlers(support.boom),  # failed, asked again later
        "failed": handlers(support.refuse),  # failed, for a person to decide
        "paused": handlers(support.ok),
        "canceled": handlers(support.ok),
        "stale": handlers(support.stale),  # of the revision in force: its handler could not write
    }
    jobs = {name: queued(trip, operation, {"s": name}) for name, operation in handlers_of.items()}
    runner.claim(jobs["running"].pk, "worker")
    assert tasks.run(str(jobs["succeeded"].pk)) == Status.SUCCEEDED
    assert tasks.run(str(jobs["waiting"].pk)) == Status.FAILED  # at the frozen moment
    frozen.advance(10)
    assert tasks.run(str(jobs["failed"].pk)) == Status.FAILED  # ten seconds later
    assert tasks.run(str(jobs["stale"].pk)) == Status.STALE
    services.pause(trip, jobs["paused"].pk, "no budget")
    services.cancel(trip, jobs["canceled"].pk)
    stranger = get_user_model().objects.create_user("stranger", password=PHRASE)
    queued(trips.create_trip(stranger, language="en", consent=True), handlers(support.boom))

    state = services.progress(trip)
    assert state["revision"] == 2
    assert state["counts"] == support.counts(
        queued=1, running=1, succeeded=1, failed=2, paused=1, canceled=1, stale=1
    )
    assert state["running"] == [
        {
            "id": str(jobs["running"].pk),
            "operation": handlers_of["running"],
            "attempts": 1,
            "started_at": iso(frozen.at - timedelta(seconds=10)),
        }
    ]
    # The failed jobs, the latest finished first: what the person may do.
    assert [row["id"] for row in state["failed"]] == [
        str(jobs["failed"].pk),
        str(jobs["waiting"].pk),
    ]
    refused_output, waiting = state["failed"]
    assert (refused_output["retryable"], refused_output["retry_after"]) == (False, None)
    assert (refused_output["error"], refused_output["error_code"]) == (
        "The output does not fit the contract.",
        "invalid_contract",
    )
    assert (waiting["retryable"], waiting["attempts"], waiting["max_attempts"]) == (True, 1, 3)
    # Five seconds after its failure (the base wait), for its second attempt.
    assert waiting["retry_after"] == iso(frozen.at - timedelta(seconds=10) + timedelta(seconds=5))
    assert (waiting["error"], waiting["error_code"]) == (runner.FAILED_MESSAGE, runner.FAILED_CODE)
    # The newest job of each operation, for the revision in force alone.
    assert set(state["latest"]) == set(handlers_of.values())
    by_name = {row["operation"]: row for row in state["latest"].values()}
    for name, operation in handlers_of.items():
        assert by_name[operation]["id"] == str(jobs[name].pk)
        assert by_name[operation]["status"] == (Status.FAILED if name == "waiting" else name)
    assert str(left.pk) not in {row["id"] for row in state["latest"].values()}

    listed = services.jobs_of(trip)
    assert {row["id"] for row in listed} == {str(job.pk) for job in jobs.values()}
    assert set(listed[0]) == set(services.FIELDS)
    assert {row["revision"] for row in listed} == {2}
    by_id = {row["id"]: row for row in listed}
    assert by_id[str(jobs["paused"].pk)]["reason"] == "no budget"
    assert by_id[str(jobs["running"].pk)]["started_at"] == iso(frozen.at - timedelta(seconds=10))
    assert by_id[str(jobs["waiting"].pk)]["retry_after"] == iso(
        frozen.at - timedelta(seconds=10) + timedelta(seconds=5)
    )
    assert by_id[str(jobs["canceled"].pk)]["finished_at"] is not None
    assert by_id[str(jobs["queued"].pk)]["finished_at"] is None


def test_progress_follows_one_job_through_its_states(trip, broker, frozen, handlers, settings):
    settings.JOBS_MAX_ATTEMPTS = 2
    calls = []

    def once(job):
        calls.append(job.attempts)
        if job.attempts == 1:
            raise RuntimeError("the first attempt fails")
        return {"ok": True}

    job = queued(trip, handlers(once), {"a": 1})
    seen = [services.progress(trip)["counts"]]
    tasks.run(str(job.pk))  # attempt 1 fails: failed, asked again later
    seen.append(services.progress(trip)["counts"])
    services.pause(trip, job.pk, "hold")
    seen.append(services.progress(trip)["counts"])
    services.resume(trip, job.pk)
    seen.append(services.progress(trip)["counts"])
    tasks.run(str(job.pk))  # attempt 2 works
    seen.append(services.progress(trip)["counts"])
    assert services.progress(trip)["latest"][job.operation]["status"] == Status.SUCCEEDED
    refused(409, lambda: services.cancel(trip, job.pk))  # ended: not stopped again
    seen.append(services.progress(trip)["counts"])
    assert seen == [
        support.counts(queued=1),
        support.counts(failed=1),
        support.counts(paused=1),
        support.counts(queued=1),
        support.counts(succeeded=1),
        support.counts(succeeded=1),
    ]
    assert calls == [1, 2]


# --- What a layer reads of the jobs --------------------------------------------------


def test_the_newest_job_of_an_operation_is_read_once_whatever_its_revision(trip, broker):
    """``newest_of`` answers the newest job of an operation on the trip --
    whatever the revision it was made for, unlike ``jobs_of`` and
    ``progress`` -- as the page shows a job and with its payload: one row,
    read once. None for an operation the trip never asked for."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    older = queued(trip, "l2")
    # An older job of the operation exists too, so the newest is read, not
    # any of them.
    queued(trip, "l4", payload={"answers": [1]})
    newest = queued(trip, "l4", payload={"answers": [1, 2]})
    moved_on(trip, 2)
    # Two jobs of the operation exist; the NEWEST is read, not any of them.
    found = services.newest_of(trip, "l4")
    assert (found["id"], found["payload"], found["revision"]) == (
        str(newest.pk),
        {"answers": [1, 2]},
        1,
    )
    # A job of a revision the trip left is still the newest of its operation.
    found = services.newest_of(trip, "l2")
    assert (found["id"], found["revision"], found["status"]) == (str(older.pk), 1, Status.STALE)
    assert services.newest_of(trip, "l1") is None
    with CaptureQueriesContext(connection) as read:
        services.newest_of(trip, "l4")
    assert len(read.captured_queries) == 1


def test_a_job_that_started_earlier_is_seen_running_until_its_lease_runs_out(trip, broker):
    """``running_before`` answers whether a job of an operation on the trip
    that started BEFORE the job named did is running under a lease that has
    not run out: never the job itself, never a job that is no row of the
    database, never a job that was never claimed, never one that started
    after it, never one whose lease ran out or that ended, never one of
    another operation or of another trip -- only a live one that started
    earlier. The table below carries the rows: of the other trip's live job
    (1) and of the other operation (2) and the ended first (4), the lease
    that ran out (5), the asked job itself (6) and the job of the trip that
    started after it, live (9) nothing holds the road; the first, live and
    started before the asked one, holds it (3), and on the other trip's
    road the job that started after the other trip's earlier job is held by
    it (8). An id that is no row holds nothing (7), and the asked job that
    was not claimed yet reads no road either, whoever runs (10).

    The table reads the road ONCE, for one job of the trip and of the
    operation -- the asked job -- claimed after every row but the later one
    (9): every row was made first, then one reading of the clock
    (``base``), then each claim at the moment after it, a millisecond
    apart, so the starts are ordered by the claims and each lease runs from
    its own claim's moment (sixty seconds; the table stays inside them)."""
    stranger = trips.create_trip(
        get_user_model().objects.create_user("stranger-of-the-road", password=PHRASE),
        language="ru",
        consent=True,
    )
    other_trip = queued(stranger, "l4", payload={"n": 1})
    other_op = queued(trip, "l2", payload={"n": 1})
    first = queued(trip, "l4", payload={"n": 1})
    lease_out = queued(trip, "l4", payload={"n": 2})
    stranger_later = queued(stranger, "l4", payload={"n": 2})
    asked = queued(trip, "l4", payload={"n": 3})
    later = queued(trip, "l4", payload={"n": 4})
    # Row 10, before any claim: the asked job exists and was never claimed
    # -- it reads no road while nothing runs.
    assert services.running_before(trip, "l4", asked.pk) is False
    base = timezone.now()
    assert runner.claim(other_trip.pk, now=base + timedelta(milliseconds=1)) is not None
    assert runner.claim(other_op.pk, now=base + timedelta(milliseconds=2)) is not None
    held = runner.claim(first.pk, now=base + timedelta(milliseconds=3))
    assert held is not None
    # Row 10, once more: the first of the trip runs, and the asked job, not
    # claimed yet, still reads no road.
    assert services.running_before(trip, "l4", asked.pk) is False
    assert runner.claim(lease_out.pk, now=base + timedelta(milliseconds=4)) is not None
    assert runner.claim(stranger_later.pk, now=base + timedelta(milliseconds=5)) is not None
    assert runner.claim(asked.pk, now=base + timedelta(milliseconds=6)) is not None
    assert runner.claim(later.pk, now=base + timedelta(milliseconds=7)) is not None
    # Row 5: one of the trip's jobs ran out of its lease (written in the
    # past; nobody finishes it), so it holds the road no more.
    Job.objects.filter(pk=lease_out.pk).update(lease_expires_at=base - timedelta(seconds=1))
    # Row 3, the one positive: the only live job of the trip and of the
    # operation that started before the asked one -- the first -- holds the
    # road.
    assert services.running_before(trip, "l4", asked.pk) is True
    # Row 4: the first ended. Nothing of the trip and of the operation is
    # left that started before the asked job -- a live job of another trip
    # (row 1), a live job of another operation (row 2), the first that
    # ended (row 4), the lease that ran out (row 5), the asked job itself
    # (row 6) and the job of the trip that started AFTER it, live (row 9),
    # hold nothing.
    assert runner.finish(held, {}) == Status.SUCCEEDED
    assert services.running_before(trip, "l4", asked.pk) is False
    # Row 7: an id that is no row of the database is no holder either.
    assert services.running_before(trip, "l4", uuid.uuid4()) is False
    # Row 8: on the stranger's trip, the job that starts after the
    # stranger's earlier live one is held by it.
    assert services.running_before(stranger, "l4", stranger_later.pk) is True


def test_two_jobs_that_started_at_one_moment_are_ordered_by_their_id(trip, broker):
    """Two claims on one reading of the clock have one ``started_at``: the
    smaller id is the one that started first, so the other waits for it and
    never the other way -- the order is total, and two jobs claimed at one
    moment never wait on each other."""
    first = queued(trip, "l4", payload={"n": 1})
    second = queued(trip, "l4", payload={"n": 2})
    moment = timezone.now()
    assert runner.claim(first.pk, now=moment) is not None
    assert runner.claim(second.pk, now=moment) is not None
    earlier, later = sorted((first, second), key=lambda job: job.pk)
    assert services.running_before(trip, "l4", later.pk) is True
    assert services.running_before(trip, "l4", earlier.pk) is False
