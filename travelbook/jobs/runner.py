"""The worker's sequence: claim, heartbeat, handler, finish.

One task of the broker carries one job id (``travelbook.jobs.tasks``). What a
worker does with it, in this order:

1. **Claim** — one statement: ``queued`` becomes ``running``, the lease is
   this worker's, only where the job is queued and its time has come. A job
   that is not queued is not claimed and the worker is done: a message
   delivered twice, a job that ended, a job another worker holds — nothing
   happens twice.
2. **Heartbeat** — a thread of its own extends the lease while the handler
   runs. When it can no longer (the job was canceled, paused, or its lease
   ran out and another worker took it), the worker knows it lost the job.
3. **Handler** — outside any transaction, with no row lock held: the handler
   opens its own short transactions and makes its paid calls in between. What
   it returns is kept as the result of the job. What it raises decides the
   end (``_verdict``).
4. **Finish** — the trip's row is locked, then the job's; the write holds to
   the lease token (``fenced``). A worker whose lease ran out and was
   replaced changes nothing. When the trip moved on to another revision, or
   was deleted, the job ends ``stale`` and its result is dropped: a result
   never overwrites that of a newer revision (spec/01, compare-and-set).

A worker that dies leaves the job ``running`` with a lease that runs out. The
reconciler (``travelbook.jobs.reconcile``) queues it again.
"""

from __future__ import annotations

import json
import logging
import math
import os
import socket
import threading
import uuid
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta

from django.conf import settings
from django.db import connection, transaction
from django.db.models import F, Q

from travelbook.core.errors import CONFLICT, UNPROCESSABLE, ApiError
from travelbook.jobs import clock, locks, registry
from travelbook.jobs.models import REASON_MAX_LENGTH, Job, Status

logger = logging.getLogger(__name__)

# What is written for the person. A traceback never is: it goes to the log.
FAILED_MESSAGE = "The job could not be completed."
FAILED_CODE = "attempt_failed"
STOPPED_MESSAGE = "The worker stopped while the job ran."
STOPPED_CODE = "worker_lost"
NOT_REGISTERED_CODE = "not_registered"
NOT_REGISTERED_MESSAGE = "No handler is registered for the operation {operation}."
# The refusals of the gateway that end the attempt with the job waiting for a
# person: the budget has no room for the call, spending is frozen, or the
# call was made and accepted already -- paying again would buy one answer
# twice (PR-07). Asking again gives the same answer until a person decides.
PAUSE_CODES = frozenset({"budget_exhausted", "budget_frozen", "result_accepted"})
# The refusals of the gateway that name a wait (PR-07, ruling M3): ``busy`` --
# no place among the calls in flight -- and ``attempt_underway`` -- another
# worker's attempt of the same call still out. ``rate_limited`` is a wait too
# (the live gate of PR-09, 2026-12-10): the provider's own 429 is the gateway
# refusing to run the call for now -- the call was not made, whether the
# throttle is the gateway's limiter or the provider's. In every case the wait
# is not one of the job's attempts; it is counted on the job as a wait.
WAIT_CODES = frozenset({"busy", "attempt_underway", "rate_limited"})
# The blocked states the layers refuse with a 409 (ADR-0037, ADR-0038): the
# barrier of L1 -- a photo that is not analysed yet -- and the barrier of L2 --
# no grouping yet, or one that is not about the photos of now. They are NOT a
# stale writer: the trip is at the revision the job was made for, and what the
# job waits for is another layer's work. The job pauses with the sentence the
# layer wrote, until a person resumes it; a real ``conflict`` stays stale.
BLOCKED_CODES = frozenset({"analysis_incomplete", "not_grouped", "grouping_stale"})
# How many waits one job may sit through in a row: a wait costs no attempt,
# so without a bound a busy gateway could hold a job for ever. Past the bound
# the job pauses, with the reason a person can act on (``WAITS_PAUSE_REASON``).
MAX_WAITS = 20
# What the person reads on a job that waited past the bound: what kept
# happening, that nothing was charged for it, and what ends it.
WAITS_PAUSE_REASON = (
    "The gateway answered '{code}' to {waits} attempts in a row and the call was never made "
    "(a wait is not an attempt of the job). See what holds the gateway -- the calls in "
    "flight (python manage.py budget_reconcile) -- then resume the job."
)

# What ``finish`` answers besides a status: the job is gone, or this worker
# no longer held it and changed nothing.
GONE = "gone"
FENCED = "fenced"

ERROR_CODE_MAX_LENGTH = 32


def lease_length() -> timedelta:
    """How long a lease holds a job when its worker falls silent."""
    return timedelta(seconds=settings.JOBS_LEASE_SECONDS)


def worker_token() -> str:
    """What names this worker in the lease it holds: its host, its process,
    and a random part, so that no two claims are ever the same."""
    token = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex}"
    return token[: Job._meta.get_field("lease_owner").max_length]


def _due(now: datetime) -> Q:
    """A job whose time has come: no ``run_after``, or one that passed."""
    return Q(run_after__isnull=True) | Q(run_after__lte=now)


def in_force(job_id) -> bool:
    """Whether the job ``job_id`` is of the revision in force on an active
    trip, as it is now — read without a lock, before the claim.

    One of a revision the trip left is never claimed, whatever queued it: it
    ends ``stale`` by the reconciler, and running it would cost an attempt —
    paid call included — for a result the runner drops.

    This is a read of its own, not a condition of the statement that claims:
    that condition would be a join, and Django writes an UPDATE with a join
    as a subquery — whose conditions are read before the statement waits for
    a lock. A second worker then claimed a job the first had just claimed.
    The claim stays one statement on the row of the job alone, where the
    database looks at the row again after the wait. What moves between this
    read and that statement is caught where it always was: the job that runs
    for a revision the trip left meanwhile ends stale when it finishes.
    """
    row = (
        Job.objects.filter(pk=job_id)
        .values_list("revision", "trip__current_revision", "trip__active")
        .first()
    )
    return row is not None and row[2] and row[0] == row[1]


def claim(job_id, token: str | None = None, *, now: datetime | None = None, lease=None):
    """Claim the job for this worker, in one statement; answer only the
    acquisition made by that statement while its lease still holds, or None.

    Only a queued job whose ``run_after`` has passed and whose revision is
    still the one in force (``in_force``, read first) is claimed. The
    statement is the compare-and-set: two workers that receive the same job
    at once — one row, one claim. ``attempts`` is the number of this attempt,
    and 1 for the first. The read uses the current time, or the supplied
    moment, and never hands this worker a successor's acquisition.
    """
    claimed_at = clock.now() if now is None else now
    lease = lease_length() if lease is None else lease
    token = worker_token() if token is None else token
    if not in_force(job_id):
        return None
    claimed = Job.objects.filter(Q(pk=job_id, status=Status.QUEUED), _due(claimed_at)).update(
        status=Status.RUNNING,
        attempts=F("attempts") + 1,
        lease_owner=token,
        lease_expires_at=claimed_at + lease,
        started_at=claimed_at,
        updated_at=claimed_at,
    )
    if not claimed:
        return None
    read_at = clock.now() if now is None else now
    return (
        Job.objects.select_related("trip")
        .filter(
            pk=job_id,
            status=Status.RUNNING,
            lease_owner=token,
            lease_expires_at__gt=read_at,
        )
        .first()
    )


def extend(job_id, token: str, *, now: datetime | None = None, lease=None) -> bool:
    """Extend the lease this worker holds on the job. False when it no longer
    holds it: the job is not running under this token any more."""
    now = clock.now() if now is None else now
    lease = lease_length() if lease is None else lease
    return bool(
        Job.objects.filter(pk=job_id, status=Status.RUNNING, lease_owner=token).update(
            lease_expires_at=now + lease, updated_at=now
        )
    )


def _default_pause(stop: threading.Event, interval: float) -> None:
    """The wait of one beat: on the heart's own stop event, so a stop that
    arrives mid-wait ends the wait at once."""
    stop.wait(interval)


class Heartbeat:
    """Extends the lease of a claimed job while its handler runs.

    A thread of its own, with its own connection, every third of the lease:
    one short statement, no lock kept. When the lease can no longer be
    extended the job is lost to this worker (``lost``) — its finish and its
    checkpoints are fenced all the same. When the database does not answer,
    the lease may run out; the reconciler then gives the job to another
    worker, and this one is fenced. A pause that raises ends the heart the
    same way — logged by the kind of the failure, the job lost, the thread
    over: a heart that cannot wait cannot keep the lease either.

    The wait between two beats is the heart's own: the default pause is
    exactly ``stop.wait(interval)`` — a stop that arrives mid-wait wakes the
    heart at once. Another pause may be given, to the construction
    (``pause=...``) or to the class, where a test gives one that moves the
    clock of the jobs instead of waiting (``clock.py``): no beat of a test
    races a wall.
    """

    pause = staticmethod(_default_pause)

    def __init__(
        self,
        job_id,
        token: str,
        *,
        lease: timedelta | None = None,
        pause: Callable[[threading.Event, float], None] | None = None,
    ):
        self.job_id = job_id
        self.token = token
        self.lease = lease_length() if lease is None else lease
        # A lease of a test can be a fraction of a second: the first beat must
        # come before it runs out.
        self.interval = max(0.02, self.lease.total_seconds() / 3)
        self.lost = threading.Event()
        self._stop = threading.Event()
        # Through the class, never the instance: a function there stays the
        # plain callable it is, and none of the two is read as a method.
        self._pause = type(self).pause if pause is None else pause
        self._thread = threading.Thread(
            target=self._loop, name=f"jobs-lease-{str(job_id)[:8]}", daemon=True
        )

    def __enter__(self) -> Heartbeat:
        self._thread.start()
        return self

    def __exit__(self, *_exc) -> bool:
        self._stop.set()
        # A beat that is waiting for the database ends by itself; the thread
        # is a daemon and never keeps a worker alive.
        self._thread.join(timeout=self.interval + 10)
        return False

    def _loop(self) -> None:
        try:
            while not self._stop.is_set():
                try:
                    self._pause(self._stop, self.interval)
                except Exception as error:
                    # The kind of the failure alone: a message of the pause
                    # may hold an address. A heart that cannot wait cannot
                    # keep the lease either; the lost event marks the death
                    # for whoever watches the heart, and the runner itself
                    # never reads it -- the fence of the handler's finish is
                    # the reconciler's, which queues the expired job again,
                    # so a finish meets a job this worker no longer holds
                    # instead of running on a lease nobody keeps.
                    logger.warning(
                        "The pause of job %s raised (%s); the lease is lost.",
                        self.job_id,
                        type(error).__name__,
                    )
                    self.lost.set()
                    return
                if self._stop.is_set():
                    break
                try:
                    kept = extend(self.job_id, self.token, lease=self.lease)
                except Exception as error:
                    # The kind of failure alone: a message of the driver may
                    # hold an address.
                    logger.warning(
                        "The lease of job %s could not be extended (%s).",
                        self.job_id,
                        type(error).__name__,
                    )
                    continue
                if not kept:
                    self.lost.set()
                    return
        finally:
            # The connection is this thread's; it is not left for a later job.
            connection.close()


def keepable(outcome: object) -> dict:
    """What the handler returned, as the job can keep it; raises when it
    cannot be kept (not a mapping, or not JSON)."""
    if not isinstance(outcome, Mapping):
        raise TypeError("the handler of a job returns a mapping")
    kept = dict(outcome)
    json.dumps(kept, allow_nan=False)
    return kept


def execute(job_id, *, token: str | None = None) -> str | None:
    """Run one job: the sequence of the module docstring. Answer the status
    the job ended in, ``FENCED`` or ``GONE`` when this worker changed nothing,
    None when there was nothing to claim.

    Nothing a handler raises leaves this function: the end of the job is
    written in its row. What leaves is a mistake of the runner itself.
    """
    record = claim(job_id, token)
    if record is None:
        return None
    with Heartbeat(record.pk, record.lease_owner):
        try:
            outcome: object = registry.handler_for(record.operation)(record)
            keepable(outcome)
        except Exception as error:
            outcome = error
    return finish(record, outcome)


def _failed(message: object, code: object, now: datetime) -> dict:
    """The fields of a failed attempt.

    What the person reads is never blank: the row of a failed job must carry
    a code and a message (``jobs_job_error``), and a handler that gave an
    empty one, or one that is no text, gets the runner's own. Without this
    the end of the attempt could not be written: the row stayed running
    until its lease ran out, and the handler ran again.
    """
    text = message if isinstance(message, str) and message.strip() else FAILED_MESSAGE
    name = code.strip() if isinstance(code, str) else ""
    return {
        "status": Status.FAILED,
        "error": text,
        "error_code": (name or FAILED_CODE)[:ERROR_CODE_MAX_LENGTH],
        "retryable": True,
    }


def _verdict(job: Job, outcome: object, now: datetime) -> dict:
    """The fields the job is written with at the end of an attempt. A wait
    gives back the attempt the claim counted -- and never 0: a wait on a
    job's very first delivery leaves the row reading 1, because
    ``jobs_job_attempts`` forbids 0 (models.py)."""
    end = {
        "lease_owner": "",
        "lease_expires_at": None,
        "retry_after": None,
        "finished_at": now,
        "updated_at": now,
        # A wait series belongs to one struggle for a place; whatever else
        # this attempt ended with, the next one starts counting anew (M3).
        "waits": 0,
    }
    if not isinstance(outcome, BaseException):
        return {**end, "status": Status.SUCCEEDED, "result": keepable(outcome)}
    if isinstance(outcome, ApiError) and outcome.code in BLOCKED_CODES:
        # A blocked state, not a stale writer: what the job waits for is
        # another layer's work, and the trip is where the job left it. Nothing
        # is retried on its own and no attempt is thrown away: the job pauses
        # with the sentence the layer wrote, until a person resumes it.
        return {
            **end,
            "status": Status.PAUSED,
            "retryable": False,
            "error": "",
            "error_code": "",
            "reason": outcome.message.strip()[:REASON_MAX_LENGTH],
            "finished_at": None,
        }
    if isinstance(outcome, ApiError) and outcome.status == CONFLICT:
        # A stale writer, a deleted trip: the handler found that what it made
        # cannot be written. Nothing is kept, and nothing is retried.
        return {**end, "status": Status.STALE, "result": {}}
    if isinstance(outcome, registry.NotRegistered):
        message = NOT_REGISTERED_MESSAGE.format(operation=job.operation)
        return {**end, **_failed(message, NOT_REGISTERED_CODE, now), "retryable": False}
    if isinstance(outcome, ApiError) and outcome.status == UNPROCESSABLE:
        # An invalid contract: asking again would give the same answer.
        return {**end, **_failed(outcome.message, outcome.code, now), "retryable": False}
    if isinstance(outcome, ApiError):
        if outcome.code in PAUSE_CODES:
            # Nothing is retried on its own: the job waits until a person
            # resumes it, and keeps the reason for that person.
            return {
                **end,
                "status": Status.PAUSED,
                "retryable": False,
                "error": "",
                "error_code": "",
                "reason": outcome.message.strip()[:REASON_MAX_LENGTH],
                "finished_at": None,
            }
        if outcome.code in WAIT_CODES:
            # The call was not made, so the wait is not one of the job's
            # attempts (ruling M3): the count the claim made is given back
            # and the wait is counted on the job as a wait, bounded. The job
            # is asked again at the wait it was named -- or at the backoff,
            # when the gateway named none.
            waited = job.waits + 1
            if waited > MAX_WAITS:
                return {
                    **end,
                    "status": Status.PAUSED,
                    "retryable": False,
                    "error": "",
                    "error_code": "",
                    "reason": WAITS_PAUSE_REASON.format(code=outcome.code, waits=job.waits)[
                        :REASON_MAX_LENGTH
                    ],
                    "finished_at": None,
                    # The count stands, for the person who reads the row: the
                    # sentence names it, and the next series counts anew.
                    "waits": job.waits,
                    # No attempt was spent: the call was never made.
                    "attempts": max(1, job.attempts - 1),
                }
            return {
                **end,
                **_failed(outcome.message, outcome.code, now),
                "retry_after": now + (asked_wait(outcome) or backoff(job.attempts)),
                "attempts": max(1, job.attempts - 1),
                "waits": waited,
            }
        if not outcome.retryable:
            # The error says so: a paid call whose fate is unknown, a key the
            # provider refuses. Asking again is not allowed.
            return {**end, **_failed(outcome.message, outcome.code, now), "retryable": False}
    # Anything else — a provider that did not answer, an output that could
    # not be read, a mistake — costs one attempt and is asked again later,
    # with a wait that grows, until the attempts are used up.
    message, code = (
        (outcome.message, outcome.code)
        if isinstance(outcome, ApiError)
        else (FAILED_MESSAGE, FAILED_CODE)
    )
    verdict = {**end, **_failed(message, code, now)}
    if job.attempts < job.max_attempts:
        verdict["retry_after"] = now + (asked_wait(outcome) or backoff(job.attempts))
    return verdict


def asked_wait(error: BaseException) -> timedelta | None:
    """The wait the provider named before the same call is made again (its
    Retry-After, as the gateway writes it), never longer than the longest
    wait of the runner; None when the error names none. The wait the
    gateway's own limiter invents -- ``busy``: no place among the calls in
    flight -- is drawn with the jitter of the runner (a third up or down,
    ruling V7 of the second review): the wait is its own invention, and two
    workers refused together do not ask again in lockstep. A wait the
    provider named, and one that names what is left of a timeout, is kept as
    it stands."""
    if isinstance(error, ApiError) and isinstance(error.details, Mapping):
        seconds = error.details.get("retry_after_seconds")
        if (
            isinstance(seconds, (int, float))
            and not isinstance(seconds, bool)
            and math.isfinite(seconds)
            and seconds > 0
        ):
            capped = min(seconds, settings.JOBS_RETRY_MAX_SECONDS)
            if error.code == "busy":  # the limiter's own wait (gateway.limiter)
                capped *= clock.uniform(2 / 3, 4 / 3)
            return timedelta(seconds=min(capped, settings.JOBS_RETRY_MAX_SECONDS))
    return None


def backoff(attempt: int, *, base: float | None = None, cap: float | None = None) -> timedelta:
    """How long to wait before the attempt after ``attempt`` (1 for the first
    that failed) is asked again: the base, doubled for every attempt that
    failed, a third up or down, and never more than the cap."""
    base = settings.JOBS_RETRY_BASE_SECONDS if base is None else base
    cap = settings.JOBS_RETRY_MAX_SECONDS if cap is None else cap
    seconds = base * 2 ** min(attempt - 1, 30)
    seconds = min(seconds, cap) * clock.uniform(2 / 3, 4 / 3)
    return timedelta(seconds=min(seconds, cap))


def finish(record: Job, outcome: object, *, now: datetime | None = None) -> str:
    """Write the end of the attempt of ``record`` — fenced by its lease.

    The trip's row is locked, then the job's. A job that is no longer running
    under the unexpired lease of ``record`` is left as it is (``FENCED``).
    Expiry is checked after both locks, at the current or supplied moment.
    With the lease still held, a job whose trip moved on, or was deleted,
    ends ``stale`` and keeps no result.
    """
    with transaction.atomic():
        state = locks.trip_of_job(record.trip_id, record.pk)
        job = Job.objects.select_for_update().filter(pk=record.pk).first()
        if job is None:
            return GONE
        now = clock.now() if now is None else now
        if (
            job.status != Status.RUNNING
            or job.lease_owner != record.lease_owner
            or job.lease_expires_at is None
            or job.lease_expires_at <= now
        ):
            # An expected loss of the lease, not a fault: it expired, the
            # job was taken back, or a person ended it. One line, no traceback.
            logger.warning("Job %s: the lease was lost; its worker changed nothing.", job.pk)
            return FENCED
        revision, active = state if state is not None else (job.revision, False)
        if not active or revision != job.revision:
            fields = {
                "status": Status.STALE,
                "result": {},
                "lease_owner": "",
                "lease_expires_at": None,
                "retry_after": None,
                "finished_at": now,
                "updated_at": now,
            }
        else:
            fields = _verdict(job, outcome, now)
        Job.objects.filter(pk=job.pk).update(**fields)
        if fields["status"] == Status.PAUSED:
            # A person is needed: the job does not move until one resumes it.
            logger.warning(
                "Job %s (%s, attempt %d of %d) is paused: %s",
                job.pk,
                job.operation,
                job.attempts,
                job.max_attempts,
                fields["reason"],
            )
        if isinstance(outcome, Exception) and fields["status"] == Status.FAILED:
            # The traceback is for the log, never for the row. The runner
            # passes it itself: this runs after the ``except`` of ``execute``,
            # where ``sys.exc_info()`` — what ``exc_info=True`` would read — is
            # empty, and nothing of the failure but its line reached the log.
            logger.error(
                "Job %s (%s, attempt %d of %d) failed: %s.",
                job.pk,
                job.operation,
                job.attempts,
                job.max_attempts,
                type(outcome).__name__,
                exc_info=(
                    (type(outcome), outcome, outcome.__traceback__)
                    if not isinstance(outcome, ApiError)
                    else False
                ),
            )
        return fields["status"]
