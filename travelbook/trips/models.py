import uuid

from django.conf import settings
from django.db import models

from travelbook.core import db
from travelbook.core.storage import KEY_MAX_LENGTH, key_syntax
from travelbook.trips.rules import (
    IDEMPOTENCY_KEY_MAX_LENGTH,
    IDEMPOTENCY_KEY_SYNTAX,
    NAME_MAX_LENGTH,
    UPLOAD_NAME_MAX_LENGTH,
)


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


def _from_everywhere(*targets: str) -> frozenset[tuple[str, str]]:
    return frozenset((phase, target) for phase in Phase.values for target in targets)


# The moves between phases that are allowed, each under the service that makes
# it (architecture review, section 4): ``(from, to)``. A service moves a trip
# along one of its own moves and along no other (``trips.services.move_phase``).
PHASE_MOVES = {
    # A photo is added while the trip is in any phase: the files are stored
    # first, and the trip waits while they are normalised.
    "add_assets": _from_everywhere(Phase.INGESTING),
    "normalisation_settled": frozenset({(Phase.INGESTING, Phase.DRAFT)}),
    # A photo is removed while the trip is in any phase: what was made from the
    # photos is stale from then on, and the trip is a draft again.
    "remove_asset": _from_everywhere(Phase.DRAFT),
    "editorial_correction": _from_everywhere(Phase.DRAFT, Phase.EDITING),
    # The plan of the interview is persisted and validated: the interview
    # begins. The authority of the move is
    # ``interview.services.planning.complete``.
    "planning": frozenset({(Phase.PLANNING_INTERVIEW, Phase.INTERVIEWING)}),
    # A consented manuscript generation is editorial work, not rendering.
    "generation": frozenset(
        (phase, Phase.EDITING)
        for phase in (
            Phase.DRAFT,
            Phase.ANALYZING,
            Phase.GROUPING,
            Phase.PLANNING_INTERVIEW,
            Phase.INTERVIEWING,
            Phase.INTERVIEW_CLOSED,
            Phase.EDITING,
        )
    ),
}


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
    # Fence same-revision changes that can restore an older corpus digest.
    corpus_generation = models.PositiveBigIntegerField(default=0, editable=False)
    # Effective explicit exclusions, kept with the revision for upstream readers.
    editorial_exclusions = models.JSONField(default=list, editable=False)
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
        ASSETS_ADDED = "assets_added", "Photos added"
        ASSET_REMOVED = "asset_removed", "Photo removed"
        CORRECTION = "correction", "Editorial correction"
        EXCLUSION = "exclusion", "Editorial exclusion"
        PROTECTION = "protection", "Editorial protection"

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


def _key(category: str, *suffixes: str) -> str:
    """The whole-key grammar of one category, anchored: for a check constraint."""
    return rf"^{key_syntax(category, *suffixes)}$"


class AssetFormat(models.TextChoices):
    """The three forms a photo may be uploaded in (spec/00), as the suffix the
    original is stored under tells them apart."""

    JPEG = "jpeg", "JPEG"
    PNG = "png", "PNG"
    WEBP = "webp", "WebP"


class AssetStatus(models.TextChoices):
    """How far a stored photo is. ``ready``: its proxy and its thumbnail exist.
    A status that is not ``ready`` comes with the pull request that stores a
    photo before it is normalised (PR-05)."""

    READY = "ready", "Ready"


class Asset(models.Model):
    """One photo of a trip: the file that was uploaded, and what was made from it.

    The original is stored once, exactly as it was sent, under a key the server
    made (``original_key``), and is never written again: saving a row that
    exists is refused unless only the removal is written, and a trigger of the
    database (migration ``0002``) refuses any change to the four columns that
    say which file it is and what it holds. The proxy (``proxy_key``) and the
    thumbnail (``thumbnail_key``) are derived from it: turned to the way the
    photo was taken, and written as new files without a byte of the metadata of
    the original.

    ``width`` and ``height`` are the size of the photo as taken, after its EXIF
    orientation (spec/02); a reference to the photo is ``asset:<id>``, answered
    by ``trips.refs``. ``ordinal`` is the place of the photo in the order in
    which the photos of the trip arrived. A removed photo stays as a row with
    ``active`` false, so that what cited it can tell "removed" from "never
    there"; its files are deleted by the service that removed it.

    Among the active photos of a trip, no two hold the same content
    (``content_hash``, the SHA-256 of the original as uploaded).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="assets")
    # The revision in which the photo was added; "the revision it was made in".
    revision = models.ForeignKey(Revision, on_delete=models.CASCADE, related_name="assets")
    ordinal = models.PositiveIntegerField()
    # The name the file was uploaded under, when it is a bare file name.
    name = models.CharField(max_length=UPLOAD_NAME_MAX_LENGTH)
    status = models.CharField(max_length=8, choices=AssetStatus.choices, default=AssetStatus.READY)
    active = models.BooleanField(default=True)
    original_key = models.CharField(max_length=KEY_MAX_LENGTH)
    proxy_key = models.CharField(max_length=KEY_MAX_LENGTH)
    thumbnail_key = models.CharField(max_length=KEY_MAX_LENGTH)
    width = models.PositiveIntegerField()
    height = models.PositiveIntegerField()
    byte_size = models.PositiveBigIntegerField()
    content_hash = models.CharField(max_length=64)
    format = models.CharField(max_length=4, choices=AssetFormat.choices)
    created_at = models.DateTimeField(auto_now_add=True)
    removed_at = models.DateTimeField(null=True)

    # What may be written to a row that exists: only that the photo was removed.
    _CHANGEABLE = frozenset({"active", "removed_at"})

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(original_key__regex=_key("original", "jpg", "png", "webp")),
                name="trips_asset_original_key",
            ),
            models.CheckConstraint(
                condition=models.Q(proxy_key__regex=_key("proxy", "jpg"))
                & models.Q(thumbnail_key__regex=_key("thumbnail", "jpg")),
                name="trips_asset_derived_keys",
            ),
            models.CheckConstraint(condition=models.Q(ordinal__gte=1), name="trips_asset_ordinal"),
            models.CheckConstraint(
                condition=models.Q(width__gte=1) & models.Q(height__gte=1),
                name="trips_asset_dimensions",
            ),
            models.CheckConstraint(
                condition=models.Q(byte_size__gte=1), name="trips_asset_byte_size"
            ),
            models.CheckConstraint(
                condition=models.Q(content_hash__regex=r"^[0-9a-f]{64}$"),
                name="trips_asset_content_hash",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=AssetStatus.values)
                & models.Q(format__in=AssetFormat.values),
                name="trips_asset_status_format",
            ),
            # Active means not removed, and nothing else.
            models.CheckConstraint(
                condition=models.Q(active=True, removed_at__isnull=True)
                | models.Q(active=False, removed_at__isnull=False),
                name="trips_asset_active_iff_not_removed",
            ),
            models.UniqueConstraint(fields=["trip", "ordinal"], name="trips_asset_ordinal_unique"),
            models.UniqueConstraint(
                fields=["trip", "content_hash"],
                condition=models.Q(active=True),
                name="trips_asset_active_hash_unique",
            ),
        ]
        indexes = [
            # The photos of a trip that are ready, in the order they arrived
            # (the list, the count of the limit), on one index.
            models.Index(fields=["trip", "active", "status", "ordinal"], name="trips_asset_ready")
        ]

    def __str__(self) -> str:
        return f"{self.name or 'photo'} in {self.trip}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            fields = kwargs.get("update_fields")
            # A removal is written whole, and nothing else is written at all.
            if fields is None or set(fields) != self._CHANGEABLE:
                raise RuntimeError("A photo that was stored is not changed; it is removed.")
        super().save(*args, **kwargs)

    def remove(self, at) -> None:
        """Mark the photo removed at ``at``: the one write a row that exists takes."""
        self.active = False
        self.removed_at = at
        self.save(update_fields=["active", "removed_at"])


class ApiRequest(models.Model):
    """One state-changing request to a trip, kept so that sending it again is
    not doing it again (spec/02, architecture review section 8).

    A request that changes a trip names an ``Idempotency-Key``; the first time
    it is made, its answer is kept here with a fingerprint of what was asked.
    Sent again with the same key and the same content, the kept answer is
    returned and nothing is done twice; with the same key and other content,
    the second request conflicts (409). The record is written once, and a key
    is one request for one person and one trip.

    The record is named as the architecture review names it (``ApiRequest``),
    which places it in ``core``: it is kept in ``trips`` until another module
    needs it, and moves without a change of shape.
    """

    id = models.BigAutoField(primary_key=True)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="requests")
    key = models.CharField(max_length=IDEMPOTENCY_KEY_MAX_LENGTH)
    # The SHA-256 of what was asked: the files, their names and sizes, and the
    # revision the request expected.
    fingerprint = models.CharField(max_length=64)
    status = models.PositiveSmallIntegerField()
    response = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["owner", "trip", "key"], name="trips_request_unique"),
            models.CheckConstraint(
                condition=models.Q(key__regex=IDEMPOTENCY_KEY_SYNTAX), name="trips_request_key"
            ),
            models.CheckConstraint(
                condition=models.Q(fingerprint__regex=r"^[0-9a-f]{64}$"),
                name="trips_request_fingerprint",
            ),
            models.CheckConstraint(
                condition=models.Q(status__gte=200), name="trips_request_status"
            ),
            models.CheckConstraint(
                condition=db.json_is("response", "object"), name="trips_request_response"
            ),
        ]

    def __str__(self) -> str:
        return f"Request {self.key} of {self.trip}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("A request is answered once and its answer is not changed.")
        super().save(*args, **kwargs)
