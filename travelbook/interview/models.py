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
            models.UniqueConstraint(fields=["plan", "local_id"], name="interview_funnel_local"),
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


class InterviewSession(models.Model):
    """Execution cursor for one immutable plan, under the trip/session lock."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    plan = models.OneToOneField(FunnelPlan, on_delete=models.CASCADE, related_name="session")
    root_index = models.PositiveSmallIntegerField(default=0)
    stage_number = models.PositiveSmallIntegerField(default=1)
    stopped = models.BooleanField(default=False)
    finished = models.BooleanField(default=False)
    held_steps = models.PositiveSmallIntegerField(default=0)
    completed_funnels = models.JSONField(default=list)
    execution_order = models.JSONField(null=True, default=None)
    closed_funnels = models.JSONField(default=list)
    action_epoch = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(stage_number__gte=1, stage_number__lte=4),
                name="interview_cursor_stage",
            ),
        ]

    def __str__(self):
        return f"Interview {self.pk}"


class BudgetLedger(models.Model):
    """Question budget, independent of provider spend; never refunds a display."""

    session = models.OneToOneField(
        InterviewSession, on_delete=models.CASCADE, related_name="ledger"
    )
    max_steps = models.PositiveSmallIntegerField()
    reserved_steps = models.PositiveSmallIntegerField()
    spent_steps = models.PositiveSmallIntegerField(default=0)
    reserved_branches = models.PositiveSmallIntegerField(default=0)
    started_branches = models.PositiveSmallIntegerField(default=0)
    reserved_extra_steps = models.PositiveSmallIntegerField(default=0)
    spent_extra_steps = models.PositiveSmallIntegerField(default=0)
    reserved_clarifications = models.PositiveSmallIntegerField(default=0)
    spent_clarifications = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(
                    max_steps__gte=models.F("reserved_steps") + models.F("spent_steps")
                ),
                name="interview_step_cap",
            ),
        ]

    def __str__(self):
        return f"Question budget {self.session_id}"


class Interaction(models.Model):
    """Exact immutable question as displayed (or a recorded not-applicable stage)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    session = models.ForeignKey(
        InterviewSession, on_delete=models.CASCADE, related_name="interactions"
    )
    funnel = models.ForeignKey(Funnel, on_delete=models.CASCADE)
    variant = models.ForeignKey(Variant, on_delete=models.CASCADE)
    stage_number = models.PositiveSmallIntegerField()
    question_version = models.CharField(max_length=64)
    draft = models.JSONField()
    displayed_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["session", "funnel", "stage_number"], name="interview_display_once"
            ),
            models.CheckConstraint(
                condition=models.Q(stage_number__gte=1, stage_number__lte=4),
                name="interview_interaction_stage",
            ),
        ]

    def __str__(self):
        return f"Interaction {self.pk}"


class Answer(models.Model):
    """Accepted answer, including a distinct status and its original selection."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    interaction = models.OneToOneField(
        Interaction, on_delete=models.CASCADE, related_name="answer", null=True, blank=True
    )
    story_session = models.ForeignKey(
        InterviewSession, on_delete=models.CASCADE, related_name="stories", null=True, blank=True
    )
    story_scope_ref = models.CharField(max_length=REF_MAX_LENGTH, blank=True)
    corrects_claim_ref = models.CharField(max_length=REF_MAX_LENGTH, blank=True)
    editorial_revision = models.ForeignKey(
        "trips.Revision",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="supplemental_answers",
    )
    status = models.CharField(max_length=14)
    option_ids = models.JSONField(default=list)
    asset_ref = models.CharField(max_length=REF_MAX_LENGTH, blank=True)
    photo_context_only = models.BooleanField(default=False)
    text = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(
                    status__in=[
                        "answered",
                        "skipped",
                        "unknown",
                        "declined",
                        "not_tried",
                        "none",
                        "not_applicable",
                    ]
                ),
                name="interview_answer_status",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(interaction__isnull=False, story_session__isnull=True)
                    | models.Q(interaction__isnull=True, story_session__isnull=False)
                ),
                name="interview_answer_origin",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(editorial_revision__isnull=True)
                    | models.Q(story_session__isnull=False, status="answered")
                ),
                name="interview_editorial_answer_origin",
            ),
        ]

    def __str__(self):
        return f"Answer {self.pk}"


class InterviewReceipt(models.Model):
    """Exact mutation replay; different request bodies cannot reuse a key."""

    session = models.ForeignKey(InterviewSession, on_delete=models.CASCADE)
    key = models.CharField(max_length=100)
    body_hash = models.CharField(max_length=64)
    response = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["session", "key"], name="interview_receipt_key"),
        ]

    def __str__(self):
        return f"Interview receipt {self.pk}"


class AdaptiveDecision(models.Model):
    """One durable host decision for one accepted interpretation job."""

    session = models.ForeignKey(InterviewSession, on_delete=models.CASCADE)
    job_id = models.UUIDField(unique=True)
    epoch = models.PositiveIntegerField(null=True)
    result = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Adaptive decision {self.job_id}"


class AdaptivePrompt(models.Model):
    """One optional L4 question, distinct from the immutable L3 plan."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    session = models.ForeignKey(
        InterviewSession, on_delete=models.CASCADE, related_name="adaptive_prompts"
    )
    job_id = models.UUIDField(unique=True)
    kind = models.CharField(max_length=20)
    scope_ref = models.CharField(max_length=REF_MAX_LENGTH, blank=True)
    question = models.TextField()
    question_version = models.CharField(max_length=64)
    state = models.CharField(max_length=12, default="reserved")
    displayed_at = models.DateTimeField(null=True)
    answer = models.OneToOneField(
        Answer, on_delete=models.SET_NULL, null=True, blank=True, related_name="adaptive_prompt"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["session"],
                condition=models.Q(state__in=["reserved", "displayed"]),
                name="interview_one_active_adaptive_prompt",
            ),
            models.CheckConstraint(
                condition=models.Q(kind__in=["invite_story", "clarify_memory"]),
                name="interview_adaptive_prompt_kind",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    state__in=[
                        "reserved",
                        "displayed",
                        "answered",
                        "skipped",
                        "declined",
                        "unknown",
                        "canceled",
                    ]
                ),
                name="interview_adaptive_prompt_state",
            ),
        ]

    def __str__(self):
        return f"Adaptive prompt {self.pk}"


class AdaptiveBranch(models.Model):
    """Durable targeted L3 reservation and execution lineage."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    session = models.ForeignKey(
        InterviewSession, on_delete=models.CASCADE, related_name="adaptive_branches"
    )
    source_job_id = models.UUIDField(unique=True)
    job_id = models.UUIDField(null=True, unique=True)
    parent_memory_ref = models.CharField(max_length=REF_MAX_LENGTH)
    parent_funnel_ref = models.CharField(max_length=REF_MAX_LENGTH, blank=True)
    replacement_ref = models.CharField(max_length=REF_MAX_LENGTH, blank=True)
    goal = models.CharField(max_length=500)
    depth = models.PositiveSmallIntegerField()
    epoch = models.PositiveIntegerField()
    remaining_slots = models.PositiveSmallIntegerField(default=4)
    global_reserved = models.PositiveSmallIntegerField()
    state = models.CharField(max_length=12, default="pending")
    funnel = models.OneToOneField(
        Funnel, null=True, blank=True, on_delete=models.CASCADE, related_name="adaptive_branch"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["session"],
                condition=models.Q(state="pending"),
                name="interview_one_pending_branch",
            ),
            models.CheckConstraint(
                condition=models.Q(depth__gte=1, remaining_slots__lte=4, global_reserved__lte=4),
                name="interview_branch_bounds",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    state__in=["pending", "ready", "started", "completed", "canceled"]
                ),
                name="interview_branch_state",
            ),
        ]

    def __str__(self):
        return f"Adaptive branch {self.pk}"
