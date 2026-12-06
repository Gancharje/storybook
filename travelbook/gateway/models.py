"""Private call journal; offline and live records can never be confused."""

import uuid

from django.db import models


class ModelCall(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trip = models.ForeignKey("trips.Trip", on_delete=models.CASCADE)
    revision = models.PositiveSmallIntegerField()
    job_id = models.UUIDField(null=True, blank=True)
    operation = models.CharField(max_length=32)
    mode = models.CharField(max_length=8, choices=[("offline", "Offline"), ("live", "Live")])
    model = models.CharField(max_length=160)
    prompt_version = models.CharField(max_length=100)
    input_hash = models.CharField(max_length=64)
    config_hash = models.CharField(max_length=64)
    status = models.CharField(max_length=32)
    usage = models.JSONField(default=dict)
    cost_usd = models.DecimalField(max_digits=20, decimal_places=12, null=True)
    provider_id = models.CharField(max_length=160, blank=True)
    latency_ms = models.PositiveIntegerField(default=0)
    error_code = models.CharField(max_length=40, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["trip", "revision", "operation"], name="gateway_call_scope")
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(mode__in=["offline", "live"]), name="gateway_call_mode"
            ),
            models.CheckConstraint(
                condition=models.Q(revision__gte=1), name="gateway_call_revision"
            ),
        ]

    def __str__(self):
        return f"Model call {self.id}: {self.mode}/{self.operation}"
