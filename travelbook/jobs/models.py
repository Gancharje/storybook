"""The job: one row for one piece of work on one revision of a trip.

The database is the only authority (spec/01): the broker carries the id of a
row and nothing else, and every change of a row is one statement that holds
to what the row was (compare-and-set). A worker claims a job, keeps a lease
on it while its handler runs and finishes it fenced by that lease; whoever
lost the lease changes nothing.

``revision`` is the number the job was made for. When the trip moves on to
its next revision, the jobs of older revisions that have not run become
``stale`` at once (``jobs.services.revision_advanced``, written by the
service that advanced the trip, in its transaction), and one that is running
ends ``stale`` when it finishes: its result is not kept.

A job that failed waits, when attempts are left, as ``failed`` with
``retryable`` and a ``retry_after``; the reconciler queues it again when that
moment has passed. When the attempts are used up it stays ``failed`` and the
person decides whether to run it again (``retry``): nothing is lost silently.

``error`` is written for the person and names nothing internal: no path, no
secret, no traceback. ``result`` is what the job keeps: what an attempt
checkpointed of a paid call (``jobs.services.checkpoint``) until it succeeded,
then what its handler returned.

This module imports nothing of ``trips`` (docs/architecture-review.md): the
trip is reached through ``Job.trip`` — ``job.trip`` is the trip of the job,
and a query on jobs can lock the trip's row and read its revision (``FOR
UPDATE OF`` the table behind ``trip``).
"""

from __future__ import annotations

import uuid

from django.db import models

from travelbook.core import db
from travelbook.jobs.registry import OPERATION_MAX_LENGTH

# How much of the reason of a pause or of a cancellation is kept for the person.
REASON_MAX_LENGTH = 2000


class Status(models.TextChoices):
    """Where a job is (spec/01). ``queued``: waiting for a worker. ``running``:
    claimed, a lease held. ``succeeded`` and ``failed``: an attempt ended.
    ``paused``: stopped on purpose until it is resumed. ``canceled``: stopped
    by the person. ``stale``: the trip moved on and the job's result is not
    kept."""

    QUEUED = "queued", "Queued"
    RUNNING = "running", "Running"
    SUCCEEDED = "succeeded", "Succeeded"
    FAILED = "failed", "Failed"
    PAUSED = "paused", "Paused"
    CANCELED = "canceled", "Canceled"
    STALE = "stale", "Stale"


# A job in one of these states has ended.
ENDED = frozenset({Status.SUCCEEDED, Status.FAILED, Status.CANCELED, Status.STALE})

LEASE_MAX_LENGTH = 128
VERSION_MAX_LENGTH = 64


class Job(models.Model):
    """One piece of work on one revision of a trip (the module docstring)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trip = models.ForeignKey("trips.Trip", on_delete=models.CASCADE, related_name="jobs")
    # The number of the revision the job was made for.
    revision = models.PositiveSmallIntegerField()
    operation = models.CharField(max_length=OPERATION_MAX_LENGTH)

    # The logical key: what makes two requests for the same work one job.
    input_hash = models.CharField(max_length=64)
    prompt_version = models.CharField(max_length=VERSION_MAX_LENGTH, blank=True, default="")
    config_version = models.CharField(max_length=VERSION_MAX_LENGTH, blank=True, default="")

    # What the job is to work on; its canonical form is hashed into ``input_hash``.
    payload = models.JSONField(default=dict)

    status = models.CharField(max_length=9, choices=Status.choices, default=Status.QUEUED)
    # The number of the attempt in progress, or of the last one: 1 for the first.
    attempts = models.PositiveIntegerField(default=0)
    max_attempts = models.PositiveIntegerField()
    # How many times in a row the gateway answered with a wait (a 429 that
    # named one) and the call was not made: a wait is not one of the job's
    # attempts (PR-07), so it is counted here, bounded by the runner.
    waits = models.PositiveIntegerField(default=0)
    # When a failed job may run again, and when a job may first be claimed.
    retry_after = models.DateTimeField(null=True, blank=True)
    run_after = models.DateTimeField(null=True, blank=True)
    # When the job was last handed to the broker: a queued job that was handed
    # over a while ago and is still there lost its message.
    sent_at = models.DateTimeField(null=True, blank=True)

    # The lease: who holds the job, until when. Set only while it runs.
    lease_owner = models.CharField(max_length=LEASE_MAX_LENGTH, blank=True, default="")
    lease_expires_at = models.DateTimeField(null=True, blank=True)

    result = models.JSONField(default=dict)
    error = models.TextField(blank=True, default="")
    error_code = models.CharField(max_length=32, blank=True, default="")
    # A failed job that may run again, by the reconciler or by the person.
    retryable = models.BooleanField(default=False)
    # Why a job is paused or was canceled, in words for the person.
    reason = models.TextField(blank=True, default="")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            # The stable logical key (spec/01): one row for one piece of work
            # on one revision. Two requests for the same work meet here.
            models.UniqueConstraint(
                fields=[
                    "trip",
                    "revision",
                    "operation",
                    "input_hash",
                    "prompt_version",
                    "config_version",
                ],
                name="jobs_job_key",
            ),
            models.CheckConstraint(condition=models.Q(revision__gte=1), name="jobs_job_revision"),
            # A job that runs counts its attempts from one.
            models.CheckConstraint(
                condition=models.Q(attempts__gte=1)
                | ~models.Q(status__in=(Status.RUNNING, Status.SUCCEEDED, Status.FAILED)),
                name="jobs_job_attempts",
            ),
            models.CheckConstraint(
                condition=models.Q(attempts__gte=0) & models.Q(max_attempts__gte=1),
                name="jobs_job_attempt_bounds",
            ),
            # A lease is held by a running job, and by nothing else.
            models.CheckConstraint(
                condition=models.Q(status=Status.RUNNING, lease_owner__gt="")
                & models.Q(lease_expires_at__isnull=False)
                | ~models.Q(status=Status.RUNNING)
                & models.Q(lease_owner="")
                & models.Q(lease_expires_at__isnull=True),
                name="jobs_job_lease",
            ),
            # An error is kept by a failed job, and by nothing else; a failed
            # job keeps one.
            models.CheckConstraint(
                condition=models.Q(status=Status.FAILED, error__gt="", error_code__gt="")
                | ~models.Q(status=Status.FAILED) & models.Q(error="") & models.Q(error_code=""),
                name="jobs_job_error",
            ),
            models.CheckConstraint(
                condition=models.Q(retryable=False) | models.Q(status=Status.FAILED),
                name="jobs_job_retryable",
            ),
            # A retry is scheduled for a failed job that may be retried, alone.
            models.CheckConstraint(
                condition=models.Q(retry_after__isnull=True)
                | models.Q(status=Status.FAILED, retryable=True),
                name="jobs_job_retry_after",
            ),
            # Ended means finished: the moment is written with the state.
            models.CheckConstraint(
                condition=models.Q(status__in=ENDED, finished_at__isnull=False)
                | ~models.Q(status__in=ENDED) & models.Q(finished_at__isnull=True),
                name="jobs_job_finished",
            ),
            models.CheckConstraint(
                condition=models.Q(reason="")
                | models.Q(status__in=(Status.PAUSED, Status.CANCELED)),
                name="jobs_job_reason",
            ),
            models.CheckConstraint(
                condition=models.Q(input_hash__regex=r"^[0-9a-f]{64}$"),
                name="jobs_job_input_hash",
            ),
            models.CheckConstraint(
                condition=db.json_is("payload", "object"), name="jobs_job_payload"
            ),
            models.CheckConstraint(
                condition=db.json_is("result", "object"), name="jobs_job_result"
            ),
        ]
        indexes = [
            # The reconciler asks for the jobs in one state.
            models.Index(fields=["status"], name="jobs_job_status"),
        ]

    def __str__(self) -> str:
        return f"{self.operation} job {self.id} of trip {self.trip_id}"

    def save(self, *args, **kwargs):
        """A row that exists is changed field by field, never as a whole: an
        instance read a moment ago must not write its old status over a newer
        one. The runner and the services change a job with one statement that
        holds to the state it saw."""
        if not self._state.adding and not kwargs.get("update_fields"):
            raise RuntimeError("A job that exists is changed field by field (update_fields).")
        super().save(*args, **kwargs)
