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
    budget_attempt_id = models.UUIDField(null=True, unique=True)
    raw_content = models.TextField(blank=True, default="")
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


class BudgetAccount(models.Model):
    """Single development spend scope. Disabled until reconciled by the operator."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    cap_usd = models.DecimalField(max_digits=20, decimal_places=12)
    external_by_stage = models.JSONField(default=dict)
    enabled = models.BooleanField(default=False)
    reconciled = models.BooleanField(default=False)
    frozen = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(id=1), name="budget_single_account"),
            models.CheckConstraint(
                condition=models.Q(cap_usd__gte=0, cap_usd__lte=5), name="budget_dev_cap"
            ),
        ]

    def __str__(self):
        return "Development budget"


class BudgetProject(models.Model):
    """Pseudonymous accounting scope survives removal of private trip data."""

    id = models.UUIDField(primary_key=True, editable=False)
    cap_usd = models.DecimalField(max_digits=20, decimal_places=12)
    call_cap = models.PositiveIntegerField()
    token_cap = models.PositiveBigIntegerField()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(cap_usd__gte=0, call_cap__gte=1, token_cap__gte=1),
                name="budget_project_caps",
            ),
        ]

    def __str__(self):
        return f"Project budget {self.id}"


class BudgetState(models.TextChoices):
    RESERVED = "reserved", "Reserved"
    DISPATCHED = "dispatched", "Dispatched"
    UNKNOWN = "unknown", "Unknown"
    ESTIMATED = "estimated", "Estimated"
    ACTUAL = "actual", "Actual"
    RELEASED = "released", "Released"


class BudgetAttempt(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(BudgetProject, on_delete=models.PROTECT)
    stage = models.CharField(max_length=32)
    logical_key = models.CharField(max_length=64)
    number = models.PositiveSmallIntegerField()
    modality = models.CharField(max_length=8)
    snapshot = models.JSONField()
    state = models.CharField(max_length=12, choices=BudgetState.choices)
    reserved_usd = models.DecimalField(max_digits=20, decimal_places=12)
    charged_usd = models.DecimalField(max_digits=20, decimal_places=12)
    actual_usd = models.DecimalField(max_digits=20, decimal_places=12, null=True)
    estimated_usd = models.DecimalField(max_digits=20, decimal_places=12, null=True)
    token_bound = models.PositiveBigIntegerField()
    charged_tokens = models.PositiveBigIntegerField()
    actual_tokens = models.PositiveBigIntegerField(null=True)
    repair_allowed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["project", "logical_key", "number"], name="budget_logical_attempt"
            ),
            models.CheckConstraint(
                condition=models.Q(number__gte=1, number__lte=2), name="budget_attempt_bound"
            ),
            models.CheckConstraint(
                condition=models.Q(
                    reserved_usd__gt=0, charged_usd__gte=0, state__in=BudgetState.values
                ),
                name="budget_attempt_valid",
            ),
        ]
        indexes = [models.Index(fields=["stage", "state"], name="budget_stage_state")]

    def __str__(self):
        return f"Budget attempt {self.id}: {self.state}"
