"""Durable job state. Broker deliveries are only notifications of these rows."""

import uuid

from django.db import models
from django.utils import timezone


class State(models.TextChoices):
    QUEUED = "queued", "Queued"
    RUNNING = "running", "Running"
    SUCCEEDED = "succeeded", "Succeeded"
    FAILED = "failed", "Failed"
    PAUSED = "paused", "Paused"
    CANCELED = "canceled", "Canceled"
    STALE = "stale", "Stale"


class Job(models.Model):
    """The logical key survives retry and broker redelivery."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trip = models.ForeignKey("trips.Trip", on_delete=models.CASCADE, related_name="jobs")
    revision = models.PositiveSmallIntegerField()
    operation = models.CharField(max_length=32)
    input_hash = models.CharField(max_length=64)
    prompt_version = models.CharField(max_length=100)
    config_version = models.CharField(max_length=100)
    payload = models.JSONField(default=dict)
    status = models.CharField(max_length=12, choices=State.choices, default=State.QUEUED)
    attempts = models.PositiveSmallIntegerField(default=0)
    max_attempts = models.PositiveSmallIntegerField(default=2)
    lease_token = models.UUIDField(null=True, blank=True)
    lease_until = models.DateTimeField(null=True, blank=True)
    heartbeat_at = models.DateTimeField(null=True, blank=True)
    dispatch_after = models.DateTimeField(default=timezone.now)
    retry_after = models.DateTimeField(null=True, blank=True)
    cancel_requested = models.BooleanField(default=False)
    retryable = models.BooleanField(default=False)
    error_code = models.CharField(max_length=40, blank=True)
    result = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=[
                    "trip",
                    "revision",
                    "operation",
                    "input_hash",
                    "prompt_version",
                    "config_version",
                ],
                name="jobs_logical_key",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    revision__gte=1,
                    max_attempts__gte=1,
                    max_attempts__lte=3,
                    attempts__lte=models.F("max_attempts"),
                ),
                name="jobs_attempt_bounds",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(status="running", lease_token__isnull=False, lease_until__isnull=False)
                    | (
                        ~models.Q(status="running")
                        & models.Q(lease_token__isnull=True, lease_until__isnull=True)
                    )
                ),
                name="jobs_lease_iff_running",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=State.values),
                name="jobs_known_state",
            ),
        ]
        indexes = [
            models.Index(fields=["status", "dispatch_after"], name="jobs_dispatch_due"),
            models.Index(fields=["status", "lease_until"], name="jobs_lease_due"),
            models.Index(fields=["trip", "revision", "status"], name="jobs_trip_progress"),
        ]

    def __str__(self) -> str:
        return f"Job {self.id}: {self.operation}"


class RetryReceipt(models.Model):
    """Persist the accepted response, not the current mutable job state."""

    trip = models.ForeignKey("trips.Trip", on_delete=models.CASCADE)
    key = models.CharField(max_length=100)
    job_id = models.UUIDField()
    revision = models.PositiveSmallIntegerField()
    response = models.JSONField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["trip", "key"], name="jobs_retry_key"),
            models.CheckConstraint(condition=models.Q(revision__gte=1), name="jobs_retry_revision"),
        ]

    def __str__(self) -> str:
        return f"Retry receipt {self.pk}"
