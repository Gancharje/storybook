"""Immutable editorial input snapshots; never a replacement for domain records."""

import uuid

from django.db import models


class KnowledgeSnapshot(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trip = models.ForeignKey("trips.Trip", on_delete=models.CASCADE)
    revision = models.ForeignKey("trips.Revision", on_delete=models.CASCADE)
    schema_version = models.PositiveSmallIntegerField()
    content_hash = models.CharField(max_length=64)
    data = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["trip", "revision", "content_hash"], name="editorial_snapshot_once"
            ),
            models.CheckConstraint(
                condition=models.Q(content_hash__regex=r"^[0-9a-f]{64}$"),
                name="editorial_snapshot_hash",
            ),
        ]

    def __str__(self):
        return f"Knowledge snapshot {self.pk}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("An editorial snapshot is not changed.")
        super().save(*args, **kwargs)


class EditorialEdit(models.Model):
    """Append-only receipt linking the exact source and resulting snapshot."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trip = models.ForeignKey("trips.Trip", on_delete=models.CASCADE)
    source = models.ForeignKey(
        KnowledgeSnapshot, on_delete=models.CASCADE, related_name="outgoing_edits"
    )
    result = models.OneToOneField(
        KnowledgeSnapshot, on_delete=models.CASCADE, related_name="incoming_edit"
    )
    key = models.CharField(max_length=100)
    body_hash = models.CharField(max_length=64)
    changes = models.JSONField()
    response = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["trip", "key"], name="editorial_edit_key"),
            models.CheckConstraint(
                condition=models.Q(body_hash__regex=r"^[0-9a-f]{64}$"),
                name="editorial_edit_hash",
            ),
        ]

    def __str__(self):
        return f"Editorial edit {self.pk}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("An editorial edit is not changed.")
        super().save(*args, **kwargs)


class SupplementInterpretation(models.Model):
    """One explicit, snapshot-bound L4 request and its accepted successor."""

    trip = models.ForeignKey("trips.Trip", on_delete=models.CASCADE)
    source = models.ForeignKey(KnowledgeSnapshot, on_delete=models.CASCADE, related_name="+")
    result = models.OneToOneField(
        KnowledgeSnapshot, on_delete=models.CASCADE, null=True, blank=True, related_name="+"
    )
    job_id = models.UUIDField(unique=True)
    key = models.CharField(max_length=100)
    answer_ref = models.CharField(max_length=112)
    body_hash = models.CharField(max_length=64)
    response = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["trip", "key"], name="editorial_supplement_key"),
            models.UniqueConstraint(
                fields=["source", "answer_ref"], name="editorial_supplement_source"
            ),
        ]

    def __str__(self):
        return f"Supplement interpretation {self.pk}"


class LiteraryPlan(models.Model):
    """Accepted global L5 plan, scoped to one immutable source snapshot."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source = models.OneToOneField(KnowledgeSnapshot, on_delete=models.CASCADE)
    job_id = models.UUIDField(unique=True)
    model_call_id = models.UUIDField(unique=True)
    input_hash = models.CharField(max_length=64)
    prompt_version = models.CharField(max_length=100)
    config_version = models.CharField(max_length=100)
    data = models.JSONField()
    unit_refs = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Literary plan {self.pk}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("An accepted literary plan is not changed.")
        super().save(*args, **kwargs)


class UnitWriting(models.Model):
    """Accepted prose and component references for one unit of a sealed plan."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    plan = models.ForeignKey(LiteraryPlan, on_delete=models.CASCADE, related_name="writings")
    unit_ref = models.CharField(max_length=112)
    job_id = models.UUIDField(unique=True)
    model_call_id = models.UUIDField(unique=True)
    input_hash = models.CharField(max_length=64)
    data = models.JSONField()
    components = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["plan", "unit_ref"], name="editorial_unit_written_once")
        ]

    def __str__(self):
        return f"Unit writing {self.pk}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("An accepted unit writing is not changed.")
        super().save(*args, **kwargs)


class ManuscriptVersion(models.Model):
    """Complete, ordered manuscript before literary review (PR-18)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    plan = models.OneToOneField(LiteraryPlan, on_delete=models.CASCADE)
    content_hash = models.CharField(max_length=64)
    data = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Manuscript version {self.pk}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("A manuscript version is not changed.")
        super().save(*args, **kwargs)
