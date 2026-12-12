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
