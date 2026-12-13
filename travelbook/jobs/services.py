"""Jobs: what the other modules ask of the job runner, and nothing else.

A layer never writes the row of a job. It enqueues work by its logical key,
keeps what a paid call gave it before it commits (``checkpoint``), asks how
a trip is doing (``progress``), reads the newest job of an operation and
whether one runs (``newest_of``, ``running_before``), and stops or resumes
one job. The runner owns
the lease, the attempts, the pause and the compare-and-set of the commit
(``travelbook.jobs.runner``).

The logical key is ``(trip, revision, operation, input_hash, prompt_version,
config_version)``: two requests for the same work on one revision are one
row (spec/01). ``enqueue`` answers the row and whether it made it: a job
that exists is answered as it is, whatever its state — ended or not — and
only ``retry`` or ``resume`` makes a job run again. A message to a worker is
sent at the commit of the transaction that queued the job, by the one caller
that made the row, and never before.

Locks are taken in one order, everywhere here: the row of the trip, then the
row of the job (``travelbook.jobs.locks``).
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Mapping
from contextlib import contextmanager
from datetime import datetime
from functools import partial
from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, OperationalError, connection, transaction
from django.db.models import Count, Q, Subquery

from travelbook.core.clock import iso
from travelbook.core.errors import CONFLICT, UNPROCESSABLE, ApiError, conflict, not_found
from travelbook.jobs import clock, locks, registry, tasks
from travelbook.jobs.models import REASON_MAX_LENGTH, VERSION_MAX_LENGTH, Job, Status

logger = logging.getLogger(__name__)

# What a person reads when a request cannot be done (spec/02: 409).
CHANGED_MESSAGE = "The trip changed since this job was made."
DELETED_MESSAGE = "The trip was deleted."
OLD_REVISION_MESSAGE = "The job was made for another revision of the trip."
NOT_RETRIABLE_MESSAGE = "This job cannot be retried now."
PAUSED_MESSAGE = "The job is paused; resume it instead."
NOT_PAUSED_MESSAGE = "Only a paused job can be resumed."
ENDED_MESSAGE = "A job that has ended cannot be stopped again."
LOST_MESSAGE = "The job is no longer run by this worker; nothing was kept."
NOT_AN_OBJECT_MESSAGE = "What a job keeps must be a JSON object."

# The jobs a person or the gateway can still act on.
OPEN = frozenset({Status.QUEUED, Status.RUNNING, Status.FAILED, Status.PAUSED})
# The jobs that may be made to run again by ``retry``.
TO_RETRY = frozenset({Status.FAILED, Status.CANCELED, Status.STALE})

# What the API and the page show of one job.
FIELDS = (
    "id",
    "operation",
    "revision",
    "status",
    "attempts",
    "max_attempts",
    "retryable",
    "retry_after",
    "run_after",
    "error",
    "error_code",
    "reason",
    "created_at",
    "started_at",
    "finished_at",
)


# --- The logical key ---------------------------------------------------------------


def input_hash(payload) -> str:
    """The SHA-256 of the canonical JSON of a payload: keys sorted, UTF-8,
    no spaces. Two payloads that mean the same have one hash."""
    return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


def _canonical(payload) -> str:
    return json.dumps(
        payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )


def _versions(prompt_version, config_version) -> dict:
    for name, value in (("prompt_version", prompt_version), ("config_version", config_version)):
        if not isinstance(value, str) or len(value) > VERSION_MAX_LENGTH:
            raise ValueError(f"{name} is a text of at most {VERSION_MAX_LENGTH} characters")
    return {"prompt_version": prompt_version, "config_version": config_version}


def enqueue(
    trip,
    *,
    operation,
    payload=None,
    revision=None,
    prompt_version="",
    config_version="",
    run_after=None,
) -> tuple[Job, bool]:
    """Make sure there is a job for ``operation`` on ``trip``, or answer the
    one there is: ``(job, made)``. ``_enqueue`` says how. What it says of a
    deadlock is handled here: the caller that the database ended asks once
    more, outside any transaction of its own."""
    asked = (trip, operation, payload, revision, prompt_version, config_version, run_after)
    try:
        return _enqueue(*asked)
    except OperationalError as error:
        if connection.in_atomic_block or not _deadlock(error):
            raise
    return _enqueue(*asked)


# PostgreSQL ends a transaction with this SQLSTATE when two of them hold each
# other (``deadlock_detected``).
DEADLOCK = "40P01"


def _deadlock(error: OperationalError) -> bool:
    """Whether the database ended the transaction because two of them held
    each other. Django raises an error of its own and keeps the driver's as
    the cause: the SQLSTATE is read on one or the other."""
    for value in (error, getattr(error, "__cause__", None)):
        state = getattr(value, "sqlstate", None) or getattr(value, "pgcode", None)
        if state == DEADLOCK:
            return True
    return False


def _enqueue(
    trip, operation, payload, revision, prompt_version, config_version, run_after
) -> tuple[Job, bool]:
    """Make sure there is a job for ``operation`` on ``trip``, or answer the one
    there is: ``(job, made)``.

    ``revision`` None means the revision in force at that moment, read with
    the row of the trip locked; another number must be the one in force (409
    otherwise, and nothing is written). ``payload`` is hashed into the logical
    key. ``run_after`` defers the first run of the job to that moment.

    Two callers that ask for the same work at once get one row — the unique
    key decides, and the other re-reads the winner — and one message: sent at
    the commit, by the caller that made the row. A job that exists is
    answered as it is; ``retry`` and ``resume`` are what make a job run again.

    Two callers that ask for the first job of a trip at once can hold each
    other — one on the row of the trip, the other on the key of the new row —
    and the database ends one of them (a deadlock, SQLSTATE 40P01). Nothing
    was written by the one it ends, so ``enqueue`` asks once more; inside the
    transaction of a caller the error is raised, as that transaction is the
    caller's to begin again. Two callers that ask for any other job take turns
    on the trip's row and never meet: the unique key decides between them.
    """

    registry.check_operation(operation)
    if payload is not None and not isinstance(payload, Mapping):
        raise ValueError("the payload of a job is a mapping")
    versions = _versions(prompt_version, config_version)
    digest = input_hash({} if payload is None else payload)
    now = clock.now()
    immediate = run_after is None or run_after <= now

    def key_of(number: int) -> dict:
        return {
            "trip_id": trip.pk,
            "revision": number,
            "operation": operation,
            "input_hash": digest,
            **versions,
        }

    def refused(number: int, current: int) -> ApiError:
        return conflict(CHANGED_MESSAGE, {"revision": current, "expected_revision": number})

    with transaction.atomic():
        # The trip's row, locked through one of its jobs. A trip without any
        # job has no row to lock through: the second road, below.
        state = locks.trip_of(trip.pk)
        if state is not None:
            current, active = state
            if not active:
                raise conflict(DELETED_MESSAGE)
            wanted = current if revision is None else revision
            if wanted != current:
                raise refused(wanted, current)
            job, made = _make(key_of(wanted), payload, run_after, now if immediate else None)
            registry.admission_scope(job)
            if made and immediate:
                transaction.on_commit(partial(tasks.deliver, str(job.id)))
            return job, made

        # The first job of a trip. The revision is the one the caller named,
        # or the one the trip instance carries; nothing holds the trip yet.
        # The row is made first. Making it takes a share of the trip row's key
        # until this transaction ends, so a change of revision that wants the
        # trip from now on waits for it and then sees this job; a change that
        # came before is seen by the read that follows, through the new row.
        candidate = trip.current_revision if revision is None else revision
        for _ in range(3):
            job, made = _make(key_of(candidate), payload, run_after, now if immediate else None)
            if not made:
                registry.admission_scope(job)
                return job, False
            fresh = locks.read_trip(trip.pk)
            if fresh is None or not fresh[1]:
                raise conflict(DELETED_MESSAGE)
            if fresh[0] == candidate:
                registry.admission_scope(job)
                if immediate:
                    transaction.on_commit(partial(tasks.deliver, str(job.id)))
                return job, True
            if revision is not None:
                raise refused(revision, fresh[0])
            # The revision in force was asked for: the row was made for one
            # the trip left, and is made again for the one in force.
            Job.objects.filter(pk=job.pk).delete()
            candidate = fresh[0]
        raise refused(candidate, candidate)


def _make(key: dict, payload, run_after, sent_at) -> tuple[Job, bool]:
    """The job of that logical key — the one there is, or a new one."""
    earlier = Job.objects.filter(**key).first()
    if earlier is not None:
        return earlier, False
    try:
        with transaction.atomic():
            return (
                Job.objects.create(
                    **key,
                    payload={} if payload is None else dict(payload),
                    max_attempts=settings.JOBS_MAX_ATTEMPTS,
                    run_after=run_after,
                    # Written with the row: the message follows at the commit.
                    # A row that says its message went and got none is the
                    # job the reconciler hands over again.
                    sent_at=sent_at,
                ),
                True,
            )
    except IntegrityError:
        # Another caller made the row first. Its message is on the way.
        winner = Job.objects.filter(**key).first()
        if winner is None:
            raise
        return winner, False


def trip_state(trip_id) -> tuple[int, bool] | None:
    """The state of the trip ``trip_id`` -- its revision in force, and
    whether it is active -- read from the trip's own row, without a lock
    (``locks.read_trip`` reads it the same way once the trip has a job; its
    first record has none to read through). The trip is reached through the
    foreign key the jobs declare: never by a label lookup, and never by a
    row the caller holds (ruling of the second review, V11). None when there
    is no such trip."""
    trips = Job._meta.get_field("trip").remote_field.model
    row = trips.objects.filter(pk=trip_id).values_list("current_revision", "active").first()
    return (row[0], row[1]) if row is not None else None


# The operation of a record -- the row a call made in this very process
# leaves with (``record``), never work for a worker to claim. It is the
# record's own (ruling V12 of the second review): no product's job, and no
# handler of one is registered under it.
RECORD_OPERATION = "probe"


def constraint_of(error: IntegrityError) -> str | None:
    """The name of the constraint the database refused, as the driver
    (psycopg 3) exposes it on the error the ``django.db`` wrapper carries as
    its cause; ``None`` when it names none."""
    return getattr(getattr(error.__cause__, "diag", None), "constraint_name", None)


def record(trip_id, *, input_hash: str) -> Job:
    """A job that is a record, not work: the row a call that is made in this
    very process -- the paid gate of PR-07 -- leaves with, ended at once, so
    that no worker claims it and nothing is delivered to the broker.

    One row per call: the caller names what makes one -- the hash of its
    input (the same words ``enqueue`` keys a job by). The operation is the
    record's own (``RECORD_OPERATION``): a record is never one of a
    product's jobs. The trip is named by its id, and the revision is the one
    its own row carries, read without a lock (``trip_state``); the row is
    its own end -- succeeded, started and finished now, one attempt and none
    left. The caller that makes a record answers for the work itself.
    ``LookupError`` for a trip that does not exist, or is not active: a
    record leaves with its trip. And ``LookupError`` for a key a record
    already holds -- one key, one record (ruling of the live run of
    2026-12-09): the call it stands for was recorded once, and is not
    recorded again; the refusal names it, and is never the database's
    traceback. Any other integrity error of the database is raised as it
    is: it is not a taken key, and must not be named one.
    """
    if not isinstance(input_hash, str) or len(input_hash) != 64:
        raise ValueError("the hash of the input is a text of 64 characters")
    state = trip_state(trip_id)
    if state is None or not state[1]:
        raise LookupError("The trip the record belongs to does not exist, or is not active.")
    now = clock.now()
    try:
        with transaction.atomic():
            return Job.objects.create(
                trip_id=trip_id,
                revision=state[0],
                operation=RECORD_OPERATION,
                input_hash=input_hash,
                max_attempts=1,
                attempts=1,
                status=Status.SUCCEEDED,
                started_at=now,
                finished_at=now,
            )
    except IntegrityError as error:
        # The key is taken, and the key alone: a record of this logical call
        # stands for the trip and its revision already. A record is one
        # call's own row -- the caller is refused by name (ruling of the live
        # run of 2026-12-09), never left with the database's traceback to
        # catch. The constraint is read the way the driver exposes it, on the
        # error the ``django.db`` wrapper carries as its cause: a violation
        # of any other constraint -- a check, a not-null, a foreign key -- is
        # the database's own and is raised as it is.
        constraint = constraint_of(error)
        if constraint == "jobs_job_key":
            raise LookupError(
                "A record of this key already exists for the trip and its revision: "
                "the call was recorded once, and is not recorded again."
            ) from None
        raise


def revision_advanced(trip, revision: int) -> int:
    """The trip moved on to ``revision``: the jobs of older revisions that
    have not run — queued or paused — and the failures of older revisions
    that waited to be asked again are ``stale`` from now. Answer how many.

    Called by the service that wrote the new revision, inside its transaction
    and under the lock it holds on the trip's row, so that a job queued for
    the old revision and this change take turns: either the job was queued
    first and is marked here, or it was made after and is made for the new
    revision. A job that is running is not touched: it ends ``stale`` when it
    finishes, by the compare-and-set of the runner.

    A failure that waited for another attempt is ended here as well: asked
    again, it would run — paid call included — for a revision nobody wants,
    and end stale only after that.
    """
    now = clock.now()
    older = Job.objects.filter(trip_id=trip.pk, revision__lt=revision)
    not_run = older.filter(status__in=(Status.QUEUED, Status.PAUSED)).update(
        status=Status.STALE,
        retry_after=None,
        run_after=None,
        reason="",
        finished_at=now,
        updated_at=now,
    )
    # Only a failed job that may be retried carries a ``retry_after``.
    waiting = older.filter(retry_after__isnull=False).update(
        status=Status.STALE,
        retry_after=None,
        retryable=False,
        error="",
        error_code="",
        finished_at=now,
        updated_at=now,
    )
    return not_run + waiting


# --- What a handler keeps ----------------------------------------------------------


def _lease_identity(job) -> dict:
    """The immutable identity of this acquisition, not its heartbeat expiry."""
    return {
        "pk": job.pk,
        "trip_id": job.trip.pk,
        "revision": job.revision,
        "status": Status.RUNNING,
        "lease_owner": getattr(job, "lease_owner", "") or "",
        "started_at": getattr(job, "started_at", None),
        "attempts": job.attempts,
    }


def lease_is_ours(job) -> bool:
    """A read before payment; a write must instead hold the locked fence."""
    return Job.objects.filter(**_lease_identity(job), lease_expires_at__gt=clock.now()).exists()


def lock_admission(job) -> Job:
    """Serialize gateway admissions, trip before job, in the caller's transaction.

    The caller retains both locks until reservation commits. This is not a
    lease claim: the handler's still_held callback verifies the acquisition
    and its domain-specific input fence. Never hold these locks in transport.
    """
    state, row = _locked(job.trip, job.id)
    revision, active = state
    if not active:
        raise conflict(DELETED_MESSAGE)
    if row.revision != revision:
        # Keep the existing payment hook's revision conflict contract.
        raise conflict(
            "The trip changed since this result was made.",
            {"revision": revision, "expected_revision": row.revision},
        )
    return row


@contextmanager
def lease_fence(job):
    """Lock trip, then job, and verify this particular live acquisition.

    A caller that needs the session lock takes it after the trip and before
    entering this fence. The targeted writer needs no session lock: stop
    already locks the trip before canceling its job. Keep the fence through
    the write, never through a paid call.
    """
    with transaction.atomic():
        try:
            state, row = _locked(job.trip, job.pk)
        except ApiError as error:
            if error.status == 404:
                raise conflict(LOST_MESSAGE, {"job_id": str(job.id)}) from None
            raise
        _in_force(state, row)
        identity = _lease_identity(job)
        if (
            any(getattr(row, name) != value for name, value in identity.items())
            or row.lease_expires_at is None
            or row.lease_expires_at <= clock.now()
        ):
            raise conflict(LOST_MESSAGE, {"job_id": str(job.id)})
        yield row


def checkpoint(job, data) -> None:
    """Keep the paid answer under the live acquisition, merging the stored
    checkpoint rather than overwriting it from an old in-memory copy.
    """
    if not isinstance(data, Mapping):
        raise ApiError("invalid_result", NOT_AN_OBJECT_MESSAGE, UNPROCESSABLE)
    with lease_fence(job) as row:
        kept = {**dict(row.result or {}), **dict(data)}
        try:
            _canonical(kept)
        except (TypeError, ValueError):
            raise ApiError("invalid_result", NOT_AN_OBJECT_MESSAGE, UNPROCESSABLE) from None
        Job.objects.filter(pk=row.pk).update(result=kept, updated_at=clock.now())
    job.result = kept


# --- What the person sees ----------------------------------------------------------


def _moment(value):
    return iso(value) if value is not None else None


def _summary(row: Mapping[str, Any]) -> dict:
    """One job as the API and the page show it: from a row of ``FIELDS``."""
    return {
        "id": str(row["id"]),
        "operation": row["operation"],
        "revision": row["revision"],
        "status": row["status"],
        "attempts": row["attempts"],
        "max_attempts": row["max_attempts"],
        "retryable": row["retryable"],
        "retry_after": _moment(row["retry_after"]),
        "run_after": _moment(row["run_after"]),
        "error": row["error"],
        "error_code": row["error_code"],
        "reason": row["reason"],
        "created_at": _moment(row["created_at"]),
        "started_at": _moment(row["started_at"]),
        "finished_at": _moment(row["finished_at"]),
    }


def inspect_job(trip, job_id, *, locked=False) -> Job:
    """Read one owner-scoped job including its durable result.

    Domain transitions already holding the trip transaction use the locked
    form to serialize against cancellation, pause and terminal settlement.
    """
    if locked:
        if not connection.in_atomic_block:
            raise RuntimeError("Locked job inspection requires a transaction.")
        return _locked(trip, job_id)[1]
    try:
        job = Job.objects.filter(trip_id=trip.pk, pk=job_id).first()
    except (ValidationError, TypeError, ValueError):
        raise not_found() from None
    if job is None:
        raise not_found()
    return job


def job_payload(job: Job) -> dict:
    """One job as it is in the database now."""
    row = Job.objects.filter(pk=job.pk).values(*FIELDS).first()
    if row is None:
        raise not_found()
    return _summary(row)


def jobs_of(trip) -> list[dict]:
    """The jobs of the revision in force of the trip, newest first."""
    state = locks.read_trip(trip.pk)
    revision = state[0] if state is not None else trip.current_revision
    rows = Job.objects.filter(trip_id=trip.pk, revision=revision).values(*FIELDS)
    return [_summary(row) for row in rows.order_by("-created_at", "-pk")]


def newest_of(trip, operation) -> dict | None:
    """The newest job of ``operation`` on the trip, whatever the revision it
    was made for: what ``_summary`` says of it and its payload -- one row,
    read once --, or None when the trip asked for none. For a layer whose
    page narrows its state to what the last request named (the extraction of
    a boundary of the interview): the job rows are reached through here and
    never through the model."""
    row = (
        Job.objects.filter(trip_id=trip.pk, operation=operation)
        .order_by("-created_at", "-pk")
        .values(*FIELDS, "payload")
        .first()
    )
    return None if row is None else {**_summary(row), "payload": row["payload"]}


def first_equivalent(trip, operation, identity, *, ignored_fields=()):
    """Read the oldest job of this logical input, including unfinished work.

    The caller holds the trip fence. Legacy payloads may carry additional
    admission-only fields, but never additional semantic input fields.
    The original job remains authoritative across pause, failure and reclaim.
    """
    candidates = Job.objects.filter(
        trip_id=trip.pk,
        operation=operation,
        revision=identity["revision"],
        payload__contains=identity,
    ).order_by("created_at", "pk")
    return next(
        (
            row
            for row in candidates
            if {key: value for key, value in row.payload.items() if key not in ignored_fields}
            == identity
        ),
        None,
    )


def running_before(trip, operation, job_id) -> bool:
    """Whether a job of ``operation`` on the trip that started before the job
    ``job_id`` did is running under a lease that has not run out -- read
    without a lock; False for a job that is no row of the database.

    For a layer whose work on one trip is held by one attempt at a time,
    whatever job asks for it. A job is running from its claim to its end --
    ``started_at`` is the moment of the claim -- and one whose worker died
    stops running when its lease runs out. So the job that started first
    never waits, two jobs can never wait on each other, and of two jobs
    delivered at once the one claimed later waits: it asks nothing and lets
    the runner ask it again (a wait of the runner's). The order is the one
    the workers' clocks wrote into the claims: the workers are taken to
    share one clock, and a job claimed again takes the last place."""
    started = Subquery(Job.objects.filter(pk=job_id).values("started_at"))
    return (
        Job.objects.filter(
            trip_id=trip.pk,
            operation=operation,
            status=Status.RUNNING,
            lease_expires_at__gt=clock.now(),
        )
        .filter(Q(started_at__lt=started) | Q(started_at=started, pk__lt=job_id))
        .exists()
    )


def progress(trip) -> dict:
    """Where the jobs of the trip are, read from the database alone: how many
    are in each status, the ones running, the ones failed with what the person
    may do about them, and the newest job of each operation — all for the
    revision in force. The page and the API show this and compute nothing."""
    state = locks.read_trip(trip.pk)
    revision = state[0] if state is not None else trip.current_revision
    jobs = Job.objects.filter(trip_id=trip.pk, revision=revision)
    counts = dict.fromkeys(Status.values, 0)
    counts.update(dict(jobs.values_list("status").annotate(number=Count("id"))))
    running = [
        {
            "id": str(row["id"]),
            "operation": row["operation"],
            "attempts": row["attempts"],
            "started_at": iso(row["started_at"]),
        }
        for row in jobs.filter(status=Status.RUNNING)
        .order_by("started_at", "pk")
        .values("id", "operation", "attempts", "started_at")
    ]
    failed = [
        _summary(row)
        for row in jobs.filter(status=Status.FAILED).order_by("-finished_at", "pk").values(*FIELDS)
    ]
    newest = jobs.order_by("operation", "-created_at", "-pk").distinct("operation").values(*FIELDS)
    return {
        "revision": revision,
        "counts": counts,
        "running": running,
        "failed": failed,
        "latest": {row["operation"]: _summary(row) for row in newest},
    }


# --- Stopping and starting again ---------------------------------------------------


def _refusal(message: str, job: Job, details: Mapping[str, Any] | None = None) -> ApiError:
    return ApiError("conflict", message, CONFLICT, dict(details or {}), job_id=str(job.id))


def _in_force(state, job: Job) -> None:
    (revision, active) = state
    if not active:
        raise conflict(DELETED_MESSAGE)
    if job.revision != revision:
        raise _refusal(
            OLD_REVISION_MESSAGE, job, {"revision": revision, "job_revision": job.revision}
        )


def _locked(trip, job_id) -> tuple[tuple[int, bool], Job]:
    """The state of the trip — its row locked — and the job of that trip with
    its row locked. A job that is not the trip's, or is not a job, is 404, and
    no row of any trip is locked on the way: the trip is reached through the
    job as one of the trip's own."""
    try:
        state = locks.trip_of_job(trip.pk, job_id)
        job = locks.job_of(trip.pk, job_id)
    except (ValidationError, ValueError, TypeError):
        raise not_found() from None
    if state is None or job is None:
        raise not_found()
    return state, job


def _queued(job: Job, now: datetime) -> None:
    """Queue the job again: a new series of attempts and waits starts, so the
    waits that ended it are not carried over (ruling L1). Its message is sent
    at the commit when its time has come — most jobs were scheduled for none —
    and otherwise when it comes, by the reconciler (``reconcile``): a job that
    was scheduled for a later moment keeps its time, and resumed before it
    does not run early. ``job`` is the row as it is, locked by the caller."""
    due = job.run_after is None or job.run_after <= now
    Job.objects.filter(pk=job.pk).update(
        status=Status.QUEUED,
        retry_after=None,
        retryable=False,
        error="",
        error_code="",
        reason="",
        finished_at=None,
        waits=0,
        # Written with the row: the message follows at the commit. A row that
        # says its message went and got none is the job the reconciler hands
        # over again.
        sent_at=now if due else None,
        updated_at=now,
    )
    if due:
        transaction.on_commit(partial(tasks.deliver, str(job.id)))


def retry(trip, job_id) -> Job:
    """Make the failed job run again — by its id, and no other: its attempts
    are kept and nothing else is restarted. Answer the job as it is now.

    A failed job, also one whose attempts are used up (a person asks for one
    attempt more), a canceled one and a stale one of the revision in force.
    409 for a job that is queued, running or succeeded, that is paused (it is
    resumed), or that was made for a revision the trip left: asking again
    would end the same way. A job of another trip is 404.
    """
    with transaction.atomic():
        state, job = _locked(trip, job_id)
        if job.status == Status.PAUSED:
            raise _refusal(PAUSED_MESSAGE, job, {"status": job.status})
        if job.status not in TO_RETRY:
            raise _refusal(NOT_RETRIABLE_MESSAGE, job, {"status": job.status})
        _in_force(state, job)
        registry.admission_scope(job, recover=True)
        _queued(job, clock.now())
    return Job.objects.get(pk=job.pk)


def cancel(trip, job_id) -> Job:
    """Stop the job. A queued one never runs; a running one is stopped by the
    fence when its worker finishes: its result is not kept and its checkpoints
    are refused from now on. Answer the job as it is now.

    Asking again for a job that is canceled changes nothing. A job that
    succeeded or went stale has ended: 409.
    """
    with transaction.atomic():
        _state, job = _locked(trip, job_id)
        if job.status == Status.CANCELED:
            return job
        if job.status not in OPEN:
            raise _refusal(ENDED_MESSAGE, job, {"status": job.status})
        now = clock.now()
        Job.objects.filter(pk=job.pk).update(
            status=Status.CANCELED,
            lease_owner="",
            lease_expires_at=None,
            retry_after=None,
            run_after=None,
            retryable=False,
            error="",
            error_code="",
            reason="",
            finished_at=now,
            updated_at=now,
        )
    return Job.objects.get(pk=job.pk)


def cancel_all(trip) -> int:
    """Stop every job of the trip that has not ended (``cancel``). Answer how
    many were stopped. A trip without a job, or whose jobs all ended, answers 0."""
    with transaction.atomic():
        if locks.trip_of(trip.pk) is None:
            return 0
        now = clock.now()
        return Job.objects.filter(trip_id=trip.pk, status__in=OPEN).update(
            status=Status.CANCELED,
            lease_owner="",
            lease_expires_at=None,
            retry_after=None,
            run_after=None,
            retryable=False,
            error="",
            error_code="",
            reason="",
            finished_at=now,
            updated_at=now,
        )


def pause(trip, job_id, reason) -> Job:
    """Hold the job until it is resumed, with ``reason`` kept for the person
    (a budget that is used up). A running one loses its lease: its worker is
    fenced when it finishes. A job that ended is 409; a paused one keeps the
    new reason. Answer the job as it is now."""
    if not isinstance(reason, str):
        raise ValueError("the reason of a pause is a text")
    text = reason.strip()[:REASON_MAX_LENGTH]
    with transaction.atomic():
        _state, job = _locked(trip, job_id)
        if job.status not in OPEN:
            raise _refusal(ENDED_MESSAGE, job, {"status": job.status})
        Job.objects.filter(pk=job.pk).update(
            status=Status.PAUSED,
            lease_owner="",
            lease_expires_at=None,
            retry_after=None,
            retryable=False,
            error="",
            error_code="",
            reason=text,
            finished_at=None,
            updated_at=clock.now(),
        )
    return Job.objects.get(pk=job.pk)


def resume(trip, job_id) -> Job:
    """Queue the paused job again; its message is sent at the commit — at its
    time, for a job that was scheduled for a later moment and keeps it. A job
    that is not paused, or that was made for a revision the trip left, is 409.
    Answer the job as it is now."""
    with transaction.atomic():
        state, job = _locked(trip, job_id)
        if job.status != Status.PAUSED:
            raise _refusal(NOT_PAUSED_MESSAGE, job, {"status": job.status})
        _in_force(state, job)
        registry.admission_scope(job, recover=True)
        _queued(job, clock.now())
    return Job.objects.get(pk=job.pk)


__all__ = [
    "FIELDS",
    "OPEN",
    "TO_RETRY",
    "cancel",
    "cancel_all",
    "checkpoint",
    "enqueue",
    "input_hash",
    "job_payload",
    "jobs_of",
    "lease_fence",
    "lease_is_ours",
    "newest_of",
    "pause",
    "progress",
    "record",
    "resume",
    "retry",
    "revision_advanced",
    "running_before",
]
