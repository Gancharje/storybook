"""Database-authoritative queue; all provider operations run outside row locks."""

from __future__ import annotations

import json
import logging
import re
import uuid
from collections.abc import Mapping
from contextlib import contextmanager
from datetime import timedelta
from threading import Event, Thread

from django.db import connections, transaction
from django.db.models import Count, Q
from django.utils import timezone

from travelbook.core.clock import iso
from travelbook.core.errors import conflict, invalid, not_found
from travelbook.jobs.interface import Handler, JobFailure, PreparedResult
from travelbook.jobs.models import Job, RetryReceipt, State

logger = logging.getLogger(__name__)

OPERATIONS = frozenset(
    {
        "normalize_asset",
        "l1",
        "barrier_l1",
        "l2",
        "l3",
        "l4",
        "l5_plan",
        "l5_write",
        "l5_review",
        "prepare_layout",
        "produce_component",
        "finalize_plan",
        "render",
        "export",
        "cleanup",
    }
)
SAFE_CODES = frozenset(
    {
        "budget_paused",
        "rate_limited",
        "not_dispatched",
        "invalid_contract",
        "missing_handler",
        "lease_expired",
        "unknown_outcome",
        "internal_error",
    }
)
LEASE = timedelta(seconds=180)
HEARTBEAT_SECONDS = 60
DISPATCH_WINDOW = timedelta(seconds=60)
MAX_JSON_BYTES = 64 * 1024
_HANDLERS: dict[str, Handler] = {}
HEX = re.compile(r"[0-9a-f]{64}")
VERSION = re.compile(r"[A-Za-z0-9_.:@-]{1,100}")
RETRY_KEY = re.compile(r"[A-Za-z0-9_-]{1,100}")


def register_handler(operation: str, handler: Handler) -> None:
    if operation not in OPERATIONS or not callable(handler):
        raise ValueError("Invalid job handler.")
    previous = _HANDLERS.get(operation)
    if previous is not None and previous is not handler:
        raise ValueError("Operation already has a handler.")
    _HANDLERS[operation] = handler


def _json(value):
    if not isinstance(value, Mapping):
        raise invalid("Job data must be an object.")
    try:
        # A JSON round trip avoids mutating caller data and rejects nonfinite numbers.
        wire = json.dumps(dict(value), ensure_ascii=True, allow_nan=False, sort_keys=True)
        if len(wire.encode()) > MAX_JSON_BYTES:
            raise ValueError("too large")
        return json.loads(wire)
    except (ValueError, TypeError, RecursionError):
        raise invalid("Job data is not bounded JSON.") from None


def _eligible(trip, revision, operation):
    return trip.current_revision == revision and (
        (operation == "cleanup" and not trip.active) or (operation != "cleanup" and trip.active)
    )


def _dispatch(job_id):
    # Broker failure leaves a durable queued row; reconcile will notify again.
    from travelbook.jobs.tasks import run_job

    try:
        run_job.delay(str(job_id))
    except Exception as error:
        logger.warning("Job dispatch deferred (%s).", type(error).__name__)


def _schedule(job):
    job_id = job.pk
    transaction.on_commit(lambda: _dispatch(job_id))


def enqueue(
    trip,
    *,
    revision,
    operation,
    input_hash,
    prompt_version,
    config_version,
    payload,
    max_attempts=2,
):
    """Internal service. Caller has authenticated and authorized the trip.

    The caller may have already locked the trip to seal a revision. A stale
    queued row can never be claimed: claim and finish recheck locked trip state.
    """
    if (
        operation not in OPERATIONS
        or type(revision) is not int
        or revision < 1
        or type(max_attempts) is not int
        or not 1 <= max_attempts <= 3
        or not isinstance(input_hash, str)
        or not HEX.fullmatch(input_hash)
        or not isinstance(prompt_version, str)
        or not VERSION.fullmatch(prompt_version)
        or not isinstance(config_version, str)
        or not VERSION.fullmatch(config_version)
    ):
        raise invalid("Invalid logical job key.")
    payload = _json(payload)
    with transaction.atomic():
        trip.refresh_from_db(
            fields=["current_revision", "active"],
            from_queryset=type(trip).objects.select_for_update(),
        )
        if not _eligible(trip, revision, operation):
            raise conflict("The trip changed.")
        job, created = Job.objects.get_or_create(
            trip=trip,
            revision=revision,
            operation=operation,
            input_hash=input_hash,
            prompt_version=prompt_version,
            config_version=config_version,
            defaults={
                "payload": payload,
                "max_attempts": max_attempts,
                "dispatch_after": timezone.now() + DISPATCH_WINDOW,
            },
        )
        if job.payload != payload or job.max_attempts != max_attempts:
            raise conflict("Logical job key has different inputs.")
        if created:
            _schedule(job)
        return job


def _locked(job_id, *, trip_id=None):
    """Always lock the trip before the job, matching domain service order."""
    rows = Job.objects.filter(pk=job_id)
    if trip_id is not None:
        rows = rows.filter(trip_id=trip_id)
    related = rows.select_related("trip")
    if related.select_for_update(of=("trip",)).first() is None:
        return None
    return related.select_for_update(of=("self",)).first()


def _end(job, state, *, code="", retryable=False, retry_after=None):
    job.status = state
    job.lease_token = None
    job.lease_until = None
    job.retryable = retryable
    job.error_code = code
    job.retry_after = retry_after
    job.save()


def _current(job):
    if job.cancel_requested:
        _end(job, State.CANCELED)
        return False
    if not _eligible(job.trip, job.revision, job.operation):
        _end(job, State.STALE)
        return False
    return True


def claim(job_id):
    """One broker message can win. Running/terminal redeliveries do nothing."""
    with transaction.atomic():
        job = _locked(job_id)
        now = timezone.now()
        if job is None or job.status != State.QUEUED:
            return None
        if not _current(job):
            return None
        if job.retry_after and job.retry_after > now:
            return None
        if job.operation == "l4":
            peers = Job.objects.filter(
                trip_id=job.trip_id, revision=job.revision, operation="l4"
            ).exclude(pk=job.pk)
            earlier = Q(created_at__lt=job.created_at) | Q(created_at=job.created_at, pk__lt=job.pk)
            # Under the trip lock, no two L4 jobs may enter inference together.
            # Deferred queued notifications are recovered by reconcile; no attempt spent.
            if (
                peers.filter(status=State.RUNNING).exists()
                or peers.filter(
                    earlier,
                    Q(retry_after__isnull=True) | Q(retry_after__lte=now),
                    status=State.QUEUED,
                    cancel_requested=False,
                ).exists()
            ):
                return None
        if job.attempts >= job.max_attempts:
            _end(job, State.FAILED, code="internal_error")
            return None
        job.status = State.RUNNING
        job.attempts += 1
        job.lease_token = uuid.uuid4()
        job.lease_until = now + LEASE
        job.heartbeat_at = now
        job.retry_after = None
        job.error_code = ""
        job.retryable = False
        job.save()
        return job


def _lease(job, token):
    if job is None or job.status != State.RUNNING or job.lease_token != token:
        return False
    if not _current(job):
        return False
    if job.lease_until <= timezone.now():
        _end(job, State.FAILED, code="lease_expired")
        return False
    return True


def heartbeat(job_id, token) -> bool:
    with transaction.atomic():
        job = _locked(job_id)
        if not _lease(job, token):
            return False
        job.heartbeat_at = timezone.now()
        job.lease_until = job.heartbeat_at + LEASE
        job.save(update_fields=["heartbeat_at", "lease_until", "updated_at"])
        return True


def complete(job_id, token, prepared) -> bool:
    """The CAS covers both the domain commit and the durable result."""
    if not isinstance(prepared, PreparedResult):
        prepared = _json(prepared)
    with transaction.atomic():
        job = _locked(job_id)
        if not _lease(job, token):
            return False
        result = _json(prepared.apply()) if isinstance(prepared, PreparedResult) else prepared
        job.result = result
        _end(job, State.SUCCEEDED)
        return True


def fail(job_id, token, failure: JobFailure) -> bool:
    with transaction.atomic():
        job = _locked(job_id)
        if not _lease(job, token):
            return False
        code = failure.code if failure.code in SAFE_CODES else "internal_error"
        retryable = (
            failure.safe_to_retry
            and code in {"budget_paused", "rate_limited", "not_dispatched"}
            and job.attempts < job.max_attempts
        )
        delay = failure.retry_after_seconds
        delay = max(0, min(delay, 3600)) if type(delay) is int else 0
        _end(
            job,
            State.PAUSED if failure.paused and retryable else State.FAILED,
            code=code,
            retryable=retryable,
            retry_after=timezone.now() + timedelta(seconds=delay) if retryable else None,
        )
        return True


def retry(trip, job_id, *, revision):
    """Explicit retry, scoped to the already-authorized trip and safe outcome."""
    with transaction.atomic():
        job = _locked(job_id, trip_id=trip.pk)
        if job is None:
            raise not_found()
        if job.revision != revision or not _eligible(job.trip, revision, job.operation):
            raise conflict("The trip changed.")
        if job.status in {State.QUEUED, State.RUNNING, State.SUCCEEDED}:
            return job
        if (
            job.status not in {State.FAILED, State.PAUSED}
            or not job.retryable
            or job.attempts >= job.max_attempts
        ):
            raise conflict("This job cannot be retried safely.")
        if job.retry_after and job.retry_after > timezone.now():
            raise conflict("Retry is not due yet.")
        job.dispatch_after = timezone.now() + DISPATCH_WINDOW
        _end(job, State.QUEUED)
        _schedule(job)
        return job


def retry_request(trip, job_id, *, revision, key):
    """Accept an exact retry once even if the response is lost by the client."""
    if not isinstance(key, str) or not RETRY_KEY.fullmatch(key):
        raise invalid("Provide a valid Idempotency-Key.")
    if type(revision) is not int or not 1 <= revision <= 32767:
        raise invalid("Provide expected_revision.")
    try:
        job_id = uuid.UUID(str(job_id))
    except (ValueError, TypeError):
        raise invalid("Provide a valid job_id.") from None
    with transaction.atomic():
        trip.refresh_from_db(
            fields=["current_revision", "active"],
            from_queryset=type(trip).objects.select_for_update(),
        )
        if not trip.active:
            raise not_found()
        prior = RetryReceipt.objects.filter(trip=trip, key=key).first()
        if prior is not None:
            if prior.job_id != job_id or prior.revision != revision:
                raise conflict("Idempotency key was already used for a different request.")
            return prior.response
        job = retry(trip, job_id, revision=revision)
        response = public_job(job)
        RetryReceipt.objects.create(
            trip=trip, key=key, job_id=job_id, revision=revision, response=response
        )
        return response


def cancel(trip, job_id):
    with transaction.atomic():
        job = _locked(job_id, trip_id=trip.pk)
        if job is None:
            raise not_found()
        if job.status not in {State.SUCCEEDED, State.STALE, State.CANCELED}:
            job.cancel_requested = True
            _end(job, State.CANCELED)
        return job


def reconcile(*, limit=100):
    """Re-notify missing queued messages; expired running work stays uncertain.

    Never blindly repeat a paid operation after worker death. Future gateway
    reconciliation can prove a result or a safe retry. Bounded scans only.
    """
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Invalid reconciliation batch.")
    now = timezone.now()
    expired = list(
        Job.objects.filter(
            status=State.RUNNING,
            lease_until__lte=now,
        )
        .order_by("lease_until")
        .values_list("pk", flat=True)[:limit]
    )
    failed = 0
    for job_id in expired:
        with transaction.atomic():
            job = _locked(job_id)
            if job and job.status == State.RUNNING and job.lease_until <= timezone.now():
                if _current(job):
                    _end(job, State.FAILED, code="lease_expired")
                failed += 1

    with transaction.atomic():
        queued = list(
            Job.objects.select_for_update(skip_locked=True)
            .filter(
                status=State.QUEUED,
                dispatch_after__lte=now,
            )
            .order_by("dispatch_after")[:limit]
        )
        for job in queued:
            job.dispatch_after = now + DISPATCH_WINDOW
            job.save(update_fields=["dispatch_after", "updated_at"])
            _schedule(job)
    return {"expired": failed, "renotified": len(queued)}


@contextmanager
def _heartbeat_while(job_id, token):
    """Renew a running lease during slow I/O, on a separate DB connection."""
    stopped = Event()

    def renew():
        try:
            while not stopped.wait(HEARTBEAT_SECONDS):
                try:
                    if not heartbeat(job_id, token):
                        break
                except Exception as error:
                    # Fail closed if the lease cannot be renewed in time.
                    logger.warning("Job heartbeat deferred (%s).", type(error).__name__)
        finally:
            connections.close_all()

    thread = Thread(target=renew, name="job-heartbeat", daemon=True)
    thread.start()
    try:
        yield
    finally:
        stopped.set()
        thread.join(timeout=5)


def run(job_id):
    """No network or semantic work in the runner itself."""
    try:
        job_id = uuid.UUID(str(job_id))
    except (ValueError, TypeError):
        return
    job = claim(job_id)
    if job is None:
        return
    token = job.lease_token
    handler = _HANDLERS.get(job.operation)
    if handler is None:
        fail(job.id, token, JobFailure("missing_handler"))
        return
    try:
        with _heartbeat_while(job.id, token):
            prepared = handler(job)
        complete(job.id, token, prepared)
    except JobFailure as failure:
        fail(job.id, token, failure)
    except Exception:
        # Exception messages may contain private provider responses.
        fail(job.id, token, JobFailure("unknown_outcome"))


def public_job(job):
    return {
        "job_id": str(job.pk),
        "operation": job.operation,
        "revision": job.revision,
        "status": job.status,
        "attempts": job.attempts,
        "retryable": job.retryable,
        "retry_after": iso(job.retry_after) if job.retry_after else None,
        "error": job.error_code or None,
    }


def progress(trip):
    rows = Job.objects.filter(trip=trip, revision=trip.current_revision)
    counts = dict.fromkeys(State.values, 0)
    stages = {}
    errors = []
    groups = (
        rows.values("operation", "status", "error_code")
        .annotate(n=Count("pk"))
        .order_by("operation", "status", "error_code")
    )
    for row in groups:
        operation, state, number = row["operation"], row["status"], row["n"]
        counts[state] += number
        stage = stages.setdefault(operation, dict.fromkeys(State.values, 0))
        stage[state] += number
        if row["error_code"]:
            errors.append(
                {
                    "operation": operation,
                    "code": row["error_code"],
                    "count": number,
                }
            )
    retryable = list(
        rows.filter(retryable=True, status__in=[State.FAILED, State.PAUSED]).order_by(
            "created_at", "pk"
        )[:201]
    )
    return {
        "revision": trip.current_revision,
        "counts": counts,
        "stages": stages,
        "errors": errors,
        "retryable_jobs": [public_job(job) for job in retryable[:200]],
        "retryable_jobs_truncated": len(retryable) > 200,
    }


def check_external_dispatch(job, trip, operation):
    """Called under the gateway's committed dispatch transaction.

    Lock in the normal trip -> job order. No I/O while either row is locked.
    A concurrent delete/cancel can still arrive after dispatch commits; the
    final CAS refuses its result, while the financial attempt survives.
    """
    if job is None or job.trip_id != trip.pk:
        raise JobFailure("invalid_contract")
    current = _locked(job.id, trip_id=trip.pk)
    if (
        current is None
        or current.status != State.RUNNING
        or current.lease_token != job.lease_token
        or current.lease_until <= timezone.now()
        or current.cancel_requested
        or not current.trip.active
        or not current.trip.consent_at
        or current.trip.current_revision != job.revision
        or current.revision != job.revision
        or current.operation != operation
    ):
        raise JobFailure("not_dispatched")


def photo_jobs(trip, asset_refs):
    """Public fields only, no queue payload or model result."""
    wanted = set(asset_refs)
    result = {}
    rows = Job.objects.filter(trip=trip, revision=trip.current_revision, operation="l1").order_by(
        "created_at", "pk"
    )
    for job in rows:
        ref = job.payload.get("asset_ref")
        if isinstance(ref, str) and ref in wanted:
            result[ref] = public_job(job)
    return result


def all_photo_jobs_succeeded(trip, job_ids):
    """Check the exact sealed job manifest, not just a count."""
    rows = Job.objects.filter(
        trip=trip, revision=trip.current_revision, operation="l1", pk__in=job_ids
    )
    return len(set(job_ids)) == len(job_ids) == rows.filter(status=State.SUCCEEDED).count()


def barrier_progress(trip):
    job = (
        Job.objects.filter(trip=trip, revision=trip.current_revision, operation="barrier_l1")
        .order_by("created_at", "pk")
        .first()
    )
    return public_job(job) if job else None


def operation_records(trip, *, revision, operation):
    """Internal, revision-scoped job metadata for a domain's own operation."""
    return [
        {
            "job_id": str(row.pk),
            "payload": row.payload,
            "status": row.status,
            "retryable": row.retryable,
        }
        for row in Job.objects.filter(trip=trip, revision=revision, operation=operation).order_by(
            "created_at", "pk"
        )
    ]


@transaction.atomic
def invalidate_prior(trip, *, revision):
    """Retire old waiting/retryable work, without touching provider settlement.

    Running work still owns its lease; the existing claim/finish CAS rejects
    its obsolete result. Succeeded rows remain available as historical evidence.
    """
    trip.refresh_from_db(
        fields=["current_revision", "active"],
        from_queryset=type(trip).objects.select_for_update(),
    )
    if trip.current_revision != revision or not trip.active:
        raise conflict("The trip changed.")
    return (
        Job.objects.filter(
            trip=trip,
            revision__lt=revision,
            status__in=[State.QUEUED, State.PAUSED, State.FAILED],
        ).update(
            status=State.STALE,
            retryable=False,
            retry_after=None,
            error_code="",
            updated_at=timezone.now(),
        )
    )
