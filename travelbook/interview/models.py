"""Versioned L3 plan; option effects are inert data until a later answer service."""

import uuid

from django.db import models

from travelbook.core.refs import REF_MAX_LENGTH


class FunnelPlan(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trip = models.ForeignKey("trips.Trip", on_delete=models.CASCADE)
    revision = models.ForeignKey("trips.Revision", on_delete=models.CASCADE)
    model_call_id = models.UUIDField(unique=True)
    input_hash = models.CharField(max_length=64)
    prompt_version = models.CharField(max_length=100)
    config_version = models.CharField(max_length=100)
    version = models.PositiveIntegerField(default=1)
    active_order = models.JSONField(default=list)
    backlog_order = models.JSONField(default=list)
    reserved_steps = models.PositiveSmallIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["trip", "revision", "version"], name="interview_plan_version"
            ),
        ]

    def __str__(self):
        return f"Funnel plan {self.pk} v{self.version}"


class Funnel(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    plan = models.ForeignKey(FunnelPlan, on_delete=models.CASCADE, related_name="funnels")
    local_id = models.CharField(max_length=100)
    scope_kind = models.CharField(max_length=6)
    scope_ref = models.CharField(max_length=REF_MAX_LENGTH)
    title = models.CharField(max_length=200)
    information_goal = models.CharField(max_length=500)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["plan", "local_id"], name="interview_funnel_local"
            ),
        ]

    def __str__(self):
        return self.title


class Stage(models.Model):
    funnel = models.ForeignKey(Funnel, on_delete=models.CASCADE, related_name="stages")
    number = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ["number"]
        constraints = [
            models.UniqueConstraint(fields=["funnel", "number"], name="interview_stage_once"),
            models.CheckConstraint(
                condition=models.Q(number__gte=1, number__lte=4), name="interview_stage_bounds"
            ),
        ]

    def __str__(self):
        return f"Stage {self.number}"


class Variant(models.Model):
    stage = models.ForeignKey(Stage, on_delete=models.CASCADE, related_name="variants")
    local_id = models.CharField(max_length=100)
    position = models.PositiveSmallIntegerField()
    # Validated L3 envelope. No Claim, Answer or ComponentRequest is created here.
    draft = models.JSONField()

    class Meta:
        ordering = ["position"]
        constraints = [
            models.UniqueConstraint(fields=["stage", "local_id"], name="interview_variant_local"),
            models.UniqueConstraint(fields=["stage", "position"], name="interview_variant_order"),
        ]

    def __str__(self):
        return self.local_id
