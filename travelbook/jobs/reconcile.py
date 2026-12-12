"""The reconciler: what a job that lost its worker or its message needs.

Run every minute by the periodic task (``CELERY_BEAT_SCHEDULE``) and by the
command ``reconcile_jobs``; two runs at once are safe. It changes a job only
with one statement that holds to the state it saw, so that of two reconcilers
— or a reconciler and a worker — only the one that saw the job first changes
it. A message it sends for a job that ran meanwhile delivers nothing: a
worker that receives a job that is not queued does nothing.

Three lists, each bounded to ``BATCH`` jobs a run:

* **A worker that fell silent.** A running job whose lease ran out is queued
  again and its message is sent — or, when its attempts are used up, ends
  ``failed`` where the person sees it. Nothing is lost.
* **A failure that may be asked again.** A failed job whose ``retry_after``
  passed is queued again and its message is sent.
* **A message that never came.** A queued job whose time has come and that
  was handed to the broker a while ago (``JOBS_RESEND_AFTER``), or never, is
  handed over again. One that is queued for a revision the trip left, or for
  a trip that was deleted, is made ``stale`` instead: it is never sent.

A job of a revision its trip left, or of a trip that is not active, is never
given a worker by any of the three: the first two end it ``stale`` where they
would have queued it, as the third always did. To let it run would be a
wasted attempt — paid call included — for a result nobody keeps.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from django.conf import settings
from django.db.models import F, Q

from travelbook.jobs import clock, registry, runner, tasks
from travelbook.jobs.models import Job, Status

# How many jobs one run looks at in each of its lists.
BATCH = 200


def left_behind(revision: int, current: int, active: bool) -> bool:
    """Whether a job is of a revision its trip left, or of a trip that is not
    active: it must never run again."""
    return not active or revision != current


def _lost_workers(now: datetime, batch: int) -> dict:
    found = {"requeued": 0, "failed": 0, "stale": 0}
    lost = (
        Job.objects.filter(status=Status.RUNNING, lease_expires_at__lte=now)
        .order_by("lease_expires_at", "pk")
        .values_list(
            "pk", "attempts", "max_attempts", "revision", "trip__current_revision", "trip__active"
        )[:batch]
    )
    for pk, attempts, limit, revision, current, active in lost:
        # Holds to the lease that ran out: one extended since is left alone.
        held = Job.objects.filter(pk=pk, status=Status.RUNNING, lease_expires_at__lte=now)
        if left_behind(revision, current, active):
            # Not queued again, and not ended failed either: nobody ran it.
            if held.update(
                status=Status.STALE,
                lease_owner="",
                lease_expires_at=None,
                finished_at=now,
                updated_at=now,
            ):
                found["stale"] += 1
            continue
        if attempts < limit:
            if held.update(
                status=Status.QUEUED,
                lease_owner="",
                lease_expires_at=None,
                sent_at=now,
                updated_at=now,
            ):
                found["requeued"] += 1
                tasks.deliver(str(pk))
        elif held.update(
            status=Status.FAILED,
            lease_owner="",
            lease_expires_at=None,
            error=runner.STOPPED_MESSAGE,
            error_code=runner.STOPPED_CODE,
            retryable=True,
            finished_at=now,
            updated_at=now,
        ):
            found["failed"] += 1
    return found


def _failed_that_may_run_again(now: datetime, batch: int) -> dict:
    found = {"resumed": 0, "stale": 0}
    due = (
        Job.objects.filter(status=Status.FAILED, retryable=True, retry_after__lte=now)
        .order_by("retry_after", "pk")
        .values_list("pk", "revision", "trip__current_revision", "trip__active")[:batch]
    )
    for pk, revision, current, active in due:
        held = Job.objects.filter(pk=pk, status=Status.FAILED, retryable=True, retry_after__lte=now)
        if left_behind(revision, current, active):
            # The wait is over, but nobody asks again for a revision that is
            # not the one in force: what the attempt failed of is forgotten.
            if held.update(
                status=Status.STALE,
                retry_after=None,
                retryable=False,
                error="",
                error_code="",
                finished_at=now,
                updated_at=now,
            ):
                found["stale"] += 1
            continue
        if held.update(
            status=Status.QUEUED,
            error="",
            error_code="",
            retryable=False,
            retry_after=None,
            finished_at=None,
            sent_at=now,
            updated_at=now,
        ):
            found["resumed"] += 1
            tasks.deliver(str(pk))
    return found


def _messages_that_never_came(now: datetime, batch: int) -> dict:
    found = {"resent": 0, "stale": 0}
    silent_since = now - timedelta(seconds=settings.JOBS_RESEND_AFTER)
    late = (
        Job.objects.filter(Q(status=Status.QUEUED), runner._due(now))
        .filter(Q(sent_at__isnull=True) | Q(sent_at__lte=silent_since))
        .order_by(F("sent_at").asc(nulls_first=True), "pk")
        .values_list("pk", "revision", "trip__current_revision", "trip__active", "sent_at")[:batch]
    )
    for pk, revision, current, active, sent_at in late:
        if left_behind(revision, current, active):
            if Job.objects.filter(pk=pk, status=Status.QUEUED).update(
                status=Status.STALE, finished_at=now, updated_at=now
            ):
                found["stale"] += 1
            continue
        # Holds to the moment the job was last handed over: of two reconcilers
        # that saw the same job, only the first hands it over.
        unchanged = Q(pk=pk, status=Status.QUEUED) & (
            Q(sent_at__isnull=True) if sent_at is None else Q(sent_at=sent_at)
        )
        if Job.objects.filter(unchanged).update(sent_at=now, updated_at=now):
            found["resent"] += 1
            tasks.deliver(str(pk))
    return found


def reconcile(*, now: datetime | None = None, batch: int = BATCH) -> dict:
    """One pass of the reconciler. Answer how many jobs it requeued, ended as
    failed, resumed, handed over again and made stale.

    ``now`` is the moment the pass believes in: a test gives it one, so that
    a lease runs out and a wait ends without a clock that waits.
    """
    now = clock.now() if now is None else now
    counts = dict.fromkeys(("requeued", "failed", "resumed", "resent", "stale"), 0)
    for part in (_lost_workers, _failed_that_may_run_again, _messages_that_never_came):
        for name, number in part(now, batch).items():
            counts[name] += number
    registry.reconcile_domains(batch=batch)
    return counts
