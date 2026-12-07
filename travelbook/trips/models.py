import uuid

from django.conf import settings
from django.db import models

from travelbook.trips.rules import NAME_MAX_LENGTH


class Language(models.TextChoices):
    """The language of a trip: the model writes in it, the book is set in it."""

    ENGLISH = "en", "English"
    RUSSIAN = "ru", "Russian"


class Phase(models.TextChoices):
    """Where a trip is (spec/01). Moves between phases are made by domain
    services against an explicit transition table, which grows with them."""

    DRAFT = "draft", "Draft"
    INGESTING = "ingesting", "Ingesting"
    ANALYZING = "analyzing", "Analysing"
    GROUPING = "grouping", "Grouping"
    PLANNING_INTERVIEW = "planning_interview", "Planning the interview"
    INTERVIEWING = "interviewing", "Interview"
    INTERVIEW_CLOSED = "interview_closed", "Interview closed"
    EDITING = "editing", "Editing"
    PRODUCING = "producing", "Producing"
    RENDERED = "rendered", "Rendered"
    APPROVED = "approved", "Approved"


class StageStatus(models.TextChoices):
    """Whether the current phase can proceed. Kept apart from the phase, so
    that a pause or a failure is not a phase of its own."""

    OK = "ok", "OK"
    PAUSED = "paused", "Paused"
    FAILED = "failed", "Failed"
    STALE = "stale", "Stale"


class Trip(models.Model):
    """One travel book project: everything in it belongs to its owner.

    ``current_revision`` names the revision in force. A service writes the
    trip and the ``Revision`` of its number in one transaction
    (``trips.services.create_trip``); nothing in the database ties the two
    together yet. ``active`` and ``deleted_at`` change together: a trip that
    was deleted is at once out of every answer, even for its owner.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="trips"
    )
    name = models.CharField(max_length=NAME_MAX_LENGTH, blank=True)
    language = models.CharField(max_length=5, choices=Language.choices)
    phase = models.CharField(max_length=24, choices=Phase.choices, default=Phase.DRAFT)
    stage_status = models.CharField(
        max_length=8, choices=StageStatus.choices, default=StageStatus.OK
    )
    current_revision = models.PositiveSmallIntegerField(default=1)
    active = models.BooleanField(default=True)
    # When the owner agreed that photos and stories go to the configured AI provider.
    consent_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(current_revision__gte=1),
                name="trips_trip_revision_gte_1",
            ),
            # Active means not deleted, and nothing else.
            models.CheckConstraint(
                condition=models.Q(active=True, deleted_at__isnull=True)
                | models.Q(active=False, deleted_at__isnull=False),
                name="trips_trip_active_iff_not_deleted",
            ),
        ]
        indexes = [
            # The list of a person's trips, most recently changed first.
            models.Index(fields=["owner", "active", "-updated_at"], name="trips_trip_owner_list"),
        ]

    def __str__(self) -> str:
        return self.name or f"Trip {self.id}"


class Revision(models.Model):
    """One number of a trip, written when it comes into being and not after.

    It records why it came into being and the limits in force at that moment.
    Saving a row that exists is refused. A bulk update of the table is not
    stopped by that, and no code of this project makes one. Later pull requests
    add the asset count and the prompt, model and configuration versions.
    """

    class Reason(models.TextChoices):
        CREATED = "created", "Trip created"
        ASSET_REMOVED = "asset_removed", "Photo removed"
        EDITORIAL_EDIT = "editorial_edit", "Editorial edit"

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="revisions")
    number = models.PositiveSmallIntegerField()
    reason = models.CharField(max_length=32, choices=Reason.choices)
    limits = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["trip", "number"], name="trips_revision_unique"),
            models.CheckConstraint(
                condition=models.Q(number__gte=1), name="trips_revision_number_gte_1"
            ),
        ]
        ordering = ["trip_id", "number"]

    def __str__(self) -> str:
        return f"Revision {self.number} of {self.trip}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("A revision is not changed once it is written.")
        super().save(*args, **kwargs)


class Asset(models.Model):
    """Original and derivatives of one accepted upload, scoped to a trip."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="assets")
    revision = models.PositiveSmallIntegerField()
    name = models.CharField(max_length=255)
    mime = models.CharField(max_length=32)
    sha256 = models.CharField(max_length=64)
    proxy_sha256 = models.CharField(max_length=64)
    width = models.PositiveIntegerField()
    height = models.PositiveIntegerField()
    byte_count = models.PositiveBigIntegerField()
    stored_bytes = models.PositiveBigIntegerField()
    original_key = models.CharField(max_length=160, unique=True)
    proxy_key = models.CharField(max_length=160, unique=True)
    thumbnail_key = models.CharField(max_length=160, unique=True)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["trip", "active", "id"], name="trips_asset_active_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(
                    width__gt=0,
                    height__gt=0,
                    byte_count__gt=0,
                    revision__gte=1,
                    stored_bytes__gte=models.F("byte_count"),
                ),
                name="trips_asset_positive",
            ),
        ]

    def __str__(self) -> str:
        return f"Asset {self.id}"


class UploadBatch(models.Model):
    """Replay record for an exact multipart request, including rejected files."""

    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="upload_batches")
    key = models.CharField(max_length=100)
    fingerprint = models.CharField(max_length=64)
    result = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["trip", "key"], name="trips_upload_batch_unique"),
        ]

    def __str__(self) -> str:
        return f"Upload batch {self.pk}"
