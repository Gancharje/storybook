"""Immutable editorial input versions, independent of the later L5 output."""

import uuid

from django.conf import settings
from django.db import models

from travelbook.core import db
from travelbook.core.refs import REF_MAX_LENGTH


class KnowledgeSnapshot(models.Model):
    """One frozen projection of a trip, written once under its trip lock."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trip = models.ForeignKey("trips.Trip", on_delete=models.CASCADE)
    revision = models.ForeignKey("trips.Revision", on_delete=models.CASCADE)
    version = models.PositiveBigIntegerField()
    schema_version = models.PositiveIntegerField()
    corpus_generation = models.PositiveBigIntegerField()
    digest = models.CharField(max_length=64)
    document = models.JSONField()
    source_index = models.JSONField()
    diagnostics = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["trip_id", "version"]
        constraints = [
            models.UniqueConstraint(fields=["trip", "version"], name="editorial_snapshot_version"),
            models.CheckConstraint(
                condition=models.Q(version__gte=1, schema_version__gte=1),
                name="editorial_snapshot_positive_versions",
            ),
            models.CheckConstraint(
                condition=models.Q(digest__regex=r"^[0-9a-f]{64}$"),
                name="editorial_snapshot_digest",
            ),
            models.CheckConstraint(
                condition=db.json_is("document", "object")
                & db.json_is("source_index", "object")
                & db.json_is("diagnostics", "array"),
                name="editorial_snapshot_json",
            ),
        ]

    def __str__(self) -> str:
        return f"Snapshot {self.version} of {self.trip_id}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("A knowledge snapshot is written once.")
        super().save(*args, **kwargs)


class Correction(models.Model):
    """One owner operation, with its predecessor and complete affected set.

    The three operations share one append-only history. Nothing changes the
    answer, claim or memory that supplied the original.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trip = models.ForeignKey("trips.Trip", on_delete=models.CASCADE)
    revision = models.ForeignKey("trips.Revision", on_delete=models.CASCADE)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    operation = models.CharField(max_length=7)
    target_ref = models.CharField(max_length=REF_MAX_LENGTH)
    field = models.CharField(max_length=9)
    original = models.JSONField()
    replacement = models.JSONField()
    provenance = models.JSONField()
    affected_refs = models.JSONField(default=list)
    supersedes = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.CASCADE, related_name="superseded_by"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["trip", "revision"], name="editorial_correction_once"),
            models.CheckConstraint(
                condition=(
                    models.Q(operation="correct", field__in=("text", "value", "summary"))
                    | models.Q(operation="exclude", field="excluded")
                    | models.Q(operation="protect", field="protected")
                ),
                name="editorial_correction_operation",
            ),
        ]
        indexes = [
            models.Index(
                fields=["trip", "target_ref", "operation"], name="editorial_correction_target"
            ),
        ]

    def __str__(self) -> str:
        return f"Editorial {self.operation} {self.pk}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("An editorial correction is written once.")
        super().save(*args, **kwargs)


# These fields, together with the snapshot FK, are the complete job/result
# identity. The hash of their canonical representation is unique in the DB.
PLAN_IDENTITY_FIELDS = (
    "snapshot_version",
    "snapshot_digest",
    "corpus_generation",
    "snapshot_schema_version",
    "revision",
    "model_id",
    "prompt_version",
    "schema_digest",
    "config_version",
    "assembly_version",
    "output_tokens",
    "response_format",
    "execution_mode",
    "request_digest",
)


class EditorialPlan(models.Model):
    """Accepted structure only; not a finding of factual or literary quality."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trip = models.ForeignKey("trips.Trip", on_delete=models.CASCADE)
    snapshot = models.ForeignKey(KnowledgeSnapshot, on_delete=models.CASCADE)
    snapshot_version = models.PositiveBigIntegerField()
    snapshot_digest = models.CharField(max_length=64)
    corpus_generation = models.PositiveBigIntegerField()
    snapshot_schema_version = models.PositiveIntegerField()
    revision = models.PositiveIntegerField()
    model_id = models.CharField(max_length=128)
    prompt_version = models.CharField(max_length=64)
    schema_digest = models.CharField(max_length=64)
    config_version = models.CharField(max_length=64)
    assembly_version = models.CharField(max_length=64)
    output_tokens = models.PositiveIntegerField()
    response_format = models.JSONField(null=True)
    execution_mode = models.CharField(max_length=7)
    request_digest = models.CharField(max_length=64)
    input_hash = models.CharField(max_length=64, unique=True)
    model_call_ids = models.JSONField()
    structural_status = models.CharField(max_length=8, default="accepted")
    acceptance_limit = models.TextField()
    # The complete accepted output is immutable. Unit rows mirror its ordered
    # entries; the database checks their positions and content on INSERT.
    document = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(structural_status="accepted"),
                name="editorial_plan_structural",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    snapshot_version__gte=1,
                    snapshot_schema_version__gte=1,
                    revision__gte=1,
                    output_tokens__gte=1,
                ),
                name="editorial_plan_positive",
            ),
            models.CheckConstraint(
                condition=models.Q(execution_mode__in=("offline", "live")),
                name="editorial_plan_execution_mode",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    snapshot_digest__regex=r"^[0-9a-f]{64}$",
                    prompt_version__regex=r"^[0-9a-f]{64}$",
                    schema_digest__regex=r"^[0-9a-f]{64}$",
                    config_version__regex=r"^[0-9a-f]{64}$",
                    request_digest__regex=r"^[0-9a-f]{64}$",
                    input_hash__regex=r"^[0-9a-f]{64}$",
                ),
                name="editorial_plan_hashes",
            ),
            models.CheckConstraint(
                condition=db.json_is("document", "object")
                & db.json_is("model_call_ids", "array")
                & db.json_has_at_least("model_call_ids", 1),
                name="editorial_plan_json",
            ),
        ]

    def __str__(self):
        return f"Editorial plan {self.pk}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("An editorial plan is written once.")
        super().save(*args, **kwargs)

    @property
    def identity(self):
        return {
            "snapshot_id": str(self.snapshot_id),
            **{name: getattr(self, name) for name in PLAN_IDENTITY_FIELDS},
        }


class EditorialUnit(models.Model):
    """A unit's immutable position, local ID and complete text specifications."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    plan = models.ForeignKey(EditorialPlan, on_delete=models.CASCADE, related_name="units")
    position = models.PositiveIntegerField()
    local_id = models.CharField(max_length=100)
    document = models.JSONField()

    class Meta:
        ordering = ["position"]
        constraints = [
            models.UniqueConstraint(fields=["plan", "position"], name="editorial_unit_position"),
            models.UniqueConstraint(fields=["plan", "local_id"], name="editorial_unit_local_id"),
            models.CheckConstraint(
                condition=models.Q(local_id__regex=r"^[A-Za-z0-9_-]{1,100}$"),
                name="editorial_unit_id",
            ),
            models.CheckConstraint(
                condition=db.json_is("document", "object"), name="editorial_unit_json"
            ),
        ]

    def __str__(self):
        return f"Editorial unit {self.local_id} of {self.plan_id}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("An editorial unit is written once.")
        super().save(*args, **kwargs)


class Manuscript(models.Model):
    """One immutable, complete structural acceptance of an ordered plan."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trip = models.ForeignKey("trips.Trip", on_delete=models.CASCADE)
    plan = models.ForeignKey(EditorialPlan, on_delete=models.CASCADE)
    version = models.PositiveBigIntegerField()
    job_id = models.UUIDField(unique=True)
    input_hash = models.CharField(max_length=64)
    identity = models.JSONField()
    checkpoints = models.JSONField()
    acceptance = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["trip_id", "version"]
        constraints = [
            models.UniqueConstraint(
                fields=["trip", "version"], name="editorial_manuscript_version"
            ),
            models.UniqueConstraint(
                fields=["trip", "input_hash"], name="editorial_manuscript_input"
            ),
            models.UniqueConstraint(
                models.F("trip"),
                models.Func(
                    "identity",
                    template="(%(expressions)s - ARRAY['context_tokens','repair_bytes'])",
                    output_field=models.JSONField(),
                ),
                name="editorial_manuscript_identity",
            ),
            models.CheckConstraint(
                condition=models.Q(input_hash__regex=r"^[0-9a-f]{64}$"),
                name="editorial_manuscript_hash",
            ),
            models.CheckConstraint(
                condition=models.Q(version__gte=1), name="editorial_manuscript_positive"
            ),
        ]

    def __str__(self):
        return f"Manuscript {self.version} of {self.plan_id}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("A manuscript is written once.")
        super().save(*args, **kwargs)


class ManuscriptBlock(models.Model):
    """The canonical ordered block and its immutable catalog realization."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    manuscript = models.ForeignKey(Manuscript, on_delete=models.CASCADE, related_name="blocks")
    unit = models.ForeignKey(EditorialUnit, on_delete=models.CASCADE)
    position = models.PositiveIntegerField()
    spec_local_id = models.CharField(max_length=100)
    document = models.JSONField()
    component = models.OneToOneField("catalog.Component", on_delete=models.CASCADE)

    class Meta:
        ordering = ["unit__position", "position"]
        constraints = [
            models.UniqueConstraint(
                fields=["manuscript", "unit", "position"], name="editorial_block_position"
            ),
            models.UniqueConstraint(
                fields=["manuscript", "spec_local_id"], name="editorial_block_spec"
            ),
        ]

    def __str__(self):
        return f"Manuscript block {self.position} of {self.manuscript_id}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("A manuscript block is written once.")
        super().save(*args, **kwargs)


class ManuscriptReview(models.Model):
    """One immutable authenticated review of a particular accepted draft."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    manuscript = models.ForeignKey(Manuscript, on_delete=models.CASCADE, related_name="reviews")
    job_id = models.UUIDField(unique=True)
    identity = models.JSONField()
    input_hash = models.CharField(max_length=64)
    admission = models.JSONField()
    model_call_id = models.UUIDField(unique=True)
    response_digest = models.CharField(max_length=64)
    output = models.JSONField()
    acceptance = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["manuscript", "input_hash"], name="editorial_review_input"
            ),
            models.CheckConstraint(
                condition=models.Q(
                    input_hash__regex=r"^[0-9a-f]{64}$",
                    response_digest__regex=r"^[0-9a-f]{64}$",
                ),
                name="editorial_review_hashes",
            ),
        ]

    def __str__(self):
        return f"Manuscript review of {self.manuscript_id}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("A manuscript review is written once.")
        super().save(*args, **kwargs)


class RewriteAllowance(models.Model):
    """A spent automatic rewrite slot, independent of delivery or receipt."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    generation = models.ForeignKey(
        Manuscript, on_delete=models.CASCADE, related_name="rewrite_allowances"
    )
    review = models.OneToOneField(ManuscriptReview, on_delete=models.CASCADE)
    round = models.PositiveIntegerField(default=1)
    writing_identity = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["generation", "round"], name="editorial_rewrite_round"),
            models.CheckConstraint(condition=models.Q(round=1), name="editorial_rewrite_one"),
        ]

    def __str__(self):
        return f"Rewrite allowance {self.round} of {self.generation_id}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("A rewrite allowance is written once.")
        super().save(*args, **kwargs)


class Generation(models.Model):
    """One explicitly requested, pinned manuscript flow; not a PDF publication."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trip = models.ForeignKey("trips.Trip", on_delete=models.CASCADE)
    revision = models.PositiveIntegerField()
    corpus_generation = models.PositiveBigIntegerField()
    snapshot = models.OneToOneField(KnowledgeSnapshot, on_delete=models.CASCADE)
    stage = models.CharField(max_length=16)
    links = models.JSONField(default=dict)
    blocker = models.CharField(max_length=64, blank=True, default="")
    message = models.TextField(blank=True, default="")
    review = models.ForeignKey(
        ManuscriptReview,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="generation_results",
    )
    acknowledged_review = models.ForeignKey(
        ManuscriptReview,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="generation_acknowledgements",
    )
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["trip", "revision", "corpus_generation"],
                name="editorial_generation_fence",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    stage__in=(
                        "plan",
                        "writing",
                        "review",
                        "rewrite",
                        "re_review",
                        "ready",
                        "blocked",
                        "stale",
                    )
                ),
                name="editorial_generation_stage",
            ),
        ]

    def __str__(self):
        return f"Generation {self.stage} of {self.trip_id} r{self.revision}"
