"""Requests for the parts of a book, and the parts made for them.

A ``ComponentRequest`` is what a role asks for: a type, a semantic role, what
it is about (the subject), where it belongs (the scope), the evidence it
rests on and a typed payload. Roles L1–L5 make them long before anything is
produced. A ``Component`` is what was made for a request: text, or a private
file.

Every row names its trip and the revision it was made in. A service
(``catalog.services``) writes them with the revision in force; nothing in the
database ties the two together. A request is stored only after the catalog
checked it, so the database repeats only what it can: the shape of a type, a
status or a reference, and that a component is text or a file, never both.
"""

import uuid

from django.db import models

from travelbook.core import db
from travelbook.core.refs import REF_MAX_LENGTH

TYPE_MAX_LENGTH = 4
ROLE_MAX_LENGTH = 16
STATUS_MAX_LENGTH = 12
HASH_LENGTH = 64

# Frozen census, independent of production availability. The migration pins
# the same values; descriptive registry prose is never a database rule.
COMPONENT_TYPES = (
    *(f"V{i:02}" for i in range(1, 13)),
    *(f"I{i:02}" for i in range(1, 10)),
    *(f"T{i:02}" for i in range(1, 11)),
    *(f"D{i:02}" for i in range(1, 9)),
)
TYPE_ORIGIN = (
    models.Q(type__in=("V01", "V07", "V12"), origin__in=("document", "photo_crop"))
    | models.Q(type__in=("V02", "V10"), origin="photo_crop")
    | models.Q(type__in=("V03", "V04", "V05", "V08", "V09"), origin="generated")
    | models.Q(type="V06", origin__in=("photo_crop", "generated"))
    | models.Q(type__in=("V11", *(f"I{i:02}" for i in range(1, 10))), origin="diagram")
    | models.Q(type__in=tuple(f"T{i:02}" for i in range(1, 11)), origin="text")
    | models.Q(type__in=tuple(f"D{i:02}" for i in range(1, 9)), origin="decorative")
)


class Producer(models.TextChoices):
    """Which role made a request; ``host`` for what the host derives itself,
    such as the request for the photo a person chose."""

    L1 = "L1", "L1"
    L2 = "L2", "L2"
    L3 = "L3", "L3"
    L4 = "L4", "L4"
    L5 = "L5", "L5"
    HOST = "host", "Host"


class Priority(models.TextChoices):
    LOW = "low", "Low"
    NORMAL = "normal", "Normal"
    HIGH = "high", "High"


class RequestStatus(models.TextChoices):
    """Where a request is. Written by the host only, never by a model."""

    CANDIDATE = "candidate", "Candidate"
    APPROVED = "approved", "Approved"
    QUEUED = "queued", "Queued"
    READY = "ready", "Ready"
    FAILED = "failed", "Failed"
    EXCLUDED = "excluded", "Excluded"


class ComponentRequest(models.Model):
    """One typed request for a component of the book.

    ``payload`` is kept as it was validated, with the temporary references of
    the model response replaced by the canonical ones. ``activation`` is None
    for a request that stands on its own, and the condition a draft waits for
    otherwise (PR-10). A draft may hold the placeholder ``claim:optionN`` until
    the option is chosen.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trip = models.ForeignKey(
        "trips.Trip", on_delete=models.CASCADE, related_name="component_requests"
    )
    revision = models.ForeignKey(
        "trips.Revision", on_delete=models.CASCADE, related_name="component_requests"
    )
    producer = models.CharField(max_length=4, choices=Producer.choices)
    type = models.CharField(max_length=TYPE_MAX_LENGTH)
    role = models.CharField(max_length=ROLE_MAX_LENGTH)
    subject_ref = models.CharField(max_length=REF_MAX_LENGTH)
    scope_ref = models.CharField(max_length=REF_MAX_LENGTH)
    source_refs = models.JSONField()
    payload = models.JSONField()
    # The visual description: what the picture is to show, in words.
    description = models.TextField()
    visual_constraints = models.JSONField()
    priority = models.CharField(max_length=6, choices=Priority.choices)
    activation = models.JSONField(null=True)
    dependencies = models.JSONField()
    # Empty means "not given".
    allowed_representation = models.CharField(max_length=40, blank=True)
    status = models.CharField(max_length=STATUS_MAX_LENGTH, choices=RequestStatus.choices)
    variant = models.CharField(max_length=40, blank=True)
    # The version of the contracts the payload was validated against.
    spec_version = models.CharField(max_length=8)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(type__regex=r"^[VITD][0-9]{2}$"), name="catalog_request_type"
            ),
            models.CheckConstraint(
                condition=models.Q(type__in=COMPONENT_TYPES), name="catalog_request_exact_type"
            ),
            models.CheckConstraint(
                condition=models.Q(producer__in=Producer.values), name="catalog_request_producer"
            ),
            models.CheckConstraint(
                condition=models.Q(priority__in=Priority.values), name="catalog_request_priority"
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=RequestStatus.values), name="catalog_request_status"
            ),
            models.CheckConstraint(
                condition=db.ref_syntax("subject_ref", "scope_ref"), name="catalog_request_refs"
            ),
            models.CheckConstraint(
                condition=db.json_is("payload", "object")
                & db.json_is("source_refs", "array")
                & db.json_is("dependencies", "array")
                & db.json_is("visual_constraints", "array"),
                name="catalog_request_json",
            ),
            models.CheckConstraint(
                condition=db.json_is("activation", "object", "null"),
                name="catalog_request_activation",
            ),
        ]
        indexes = [
            models.Index(fields=["trip", "revision"], name="catalog_request_trip_revision"),
        ]

    def __str__(self) -> str:
        return f"{self.type} {self.role} ({self.status})"


class Origin(models.TextChoices):
    """Where a component comes from. ``text`` is added to the five of spec/02:
    text is the one component that is neither a file nor a crop (ADR-0035)."""

    DOCUMENT = "document", "Document"
    PHOTO_CROP = "photo_crop", "Crop of a photo"
    DIAGRAM = "diagram", "Diagram"
    GENERATED = "generated", "Generated"
    DECORATIVE = "decorative", "Decorative"
    TEXT = "text", "Text"


class ReviewStatus(models.TextChoices):
    """What the host's review made of a component. ``pending`` until then."""

    PENDING = "pending", "Pending"
    ACCEPTED = "accepted", "Accepted"
    REJECTED = "rejected", "Rejected"


class Component(models.Model):
    """What was made for one request.

    Exactly one of ``text`` and ``file_key`` is set (the other is empty), and a
    component with text has the origin ``text``. ``content_hash`` is the SHA-256
    of the content:
    of the UTF-8 bytes of a text, of the bytes of a file. ``generator`` names
    what made a file -- the model, the seed, the version of the configuration
    -- and never a key. Type, role and subject are copied from the request, so
    that a component stays what it was even if the request is excluded later.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # A component leaves with its request, and so with its trip.
    request = models.OneToOneField(
        ComponentRequest, on_delete=models.CASCADE, related_name="component"
    )
    type = models.CharField(max_length=TYPE_MAX_LENGTH)
    role = models.CharField(max_length=ROLE_MAX_LENGTH)
    subject_ref = models.CharField(max_length=REF_MAX_LENGTH)
    origin = models.CharField(max_length=12, choices=Origin.choices)
    text = models.TextField(blank=True)
    file_key = models.CharField(max_length=160, blank=True)
    # Dimension, alpha, focal point and mask, as the producer measured them.
    geometry = models.JSONField(null=True, blank=True)
    generator = models.JSONField(null=True, blank=True)
    content_hash = models.CharField(max_length=HASH_LENGTH)
    provenance = models.JSONField()
    review_status = models.CharField(max_length=STATUS_MAX_LENGTH, choices=ReviewStatus.choices)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(type__regex=r"^[VITD][0-9]{2}$"), name="catalog_component_type"
            ),
            models.CheckConstraint(condition=TYPE_ORIGIN, name="catalog_component_type_origin"),
            models.CheckConstraint(
                condition=models.Q(content_hash__regex=r"^[0-9a-f]{64}$"),
                name="catalog_component_hash",
            ),
            models.CheckConstraint(
                condition=models.Q(review_status__in=ReviewStatus.values),
                name="catalog_component_review",
            ),
            # Text or a file, never both and never neither; text has the origin
            # text. An empty text or key means "not set".
            models.CheckConstraint(
                condition=models.Q(origin=Origin.TEXT, file_key="") & ~models.Q(text="")
                | models.Q(
                    origin__in=[value for value in Origin.values if value != Origin.TEXT],
                    text="",
                )
                & ~models.Q(file_key=""),
                name="catalog_component_content",
            ),
            models.CheckConstraint(
                condition=db.ref_syntax("subject_ref"), name="catalog_component_subject"
            ),
            models.CheckConstraint(
                condition=db.json_is("provenance", "object"), name="catalog_component_provenance"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.type} {self.role} ({self.origin})"


class LifecycleEvent(models.Model):
    """Append-only transition; the queued event's ID identifies a production attempt."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    request = models.ForeignKey(ComponentRequest, on_delete=models.CASCADE, related_name="events")
    before = models.CharField(max_length=STATUS_MAX_LENGTH, choices=RequestStatus.choices)
    after = models.CharField(max_length=STATUS_MAX_LENGTH, choices=RequestStatus.choices)
    sequence = models.PositiveIntegerField()
    # Null only for legacy events and non-queue transitions. SQL NULL is
    # distinct from an empty string here: it marks "no admission happened".
    admitted_key = models.CharField(max_length=HASH_LENGTH, null=True, blank=True)  # noqa: DJ001
    attempt = models.ForeignKey("self", on_delete=models.CASCADE, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["request", "sequence"], name="catalog_event_sequence"),
            models.CheckConstraint(
                condition=models.Q(before__in=RequestStatus.values, after__in=RequestStatus.values),
                name="catalog_event_states",
            ),
        ]

    def __str__(self):
        return f"Lifecycle event {self.sequence} of {self.request_id}"


class Replacement(models.Model):
    """A successor never reuses or overwrites the predecessor's OneToOne content."""

    predecessor = models.OneToOneField(
        ComponentRequest, on_delete=models.CASCADE, related_name="replacement"
    )
    successor = models.OneToOneField(
        ComponentRequest, on_delete=models.CASCADE, related_name="replaces"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(predecessor=models.F("successor")),
                name="catalog_distinct_replacement",
            ),
        ]

    def __str__(self):
        return f"Replacement {self.predecessor_id} -> {self.successor_id}"


class ProductionRecord(models.Model):
    """A separate immutable validation record; absence denotes unvalidated legacy content.

    Keeping this outside Component preserves existing manuscript links and their
    immutability trigger. The key is scoped to the production input, not a path.
    """

    component = models.ForeignKey(Component, on_delete=models.CASCADE, related_name="productions")
    attempt = models.OneToOneField(LifecycleEvent, on_delete=models.CASCADE)
    cache_key = models.CharField(max_length=HASH_LENGTH, db_index=True)
    production_version = models.CharField(max_length=100)
    configuration_hash = models.CharField(max_length=HASH_LENGTH)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(cache_key__regex=r"^[0-9a-f]{64}$")
                & models.Q(configuration_hash__regex=r"^[0-9a-f]{64}$")
                & ~models.Q(production_version=""),
                name="catalog_production_identity",
            ),
        ]

    def __str__(self):
        return f"Production of {self.component_id} ({self.production_version})"


class ProductionVerification(models.Model):
    """Immutable downstream proof, deliberately absent from the semantic corpus.

    One proof per request and admitted identity, reused by identical retry
    attempts. The optional review mask is private binary data, not a public
    path or an upstream Evidence edge.
    """

    request = models.ForeignKey(
        ComponentRequest, on_delete=models.CASCADE, related_name="verifications"
    )
    revision = models.ForeignKey("trips.Revision", on_delete=models.CASCADE)
    corpus_generation = models.PositiveBigIntegerField()
    admitted_key = models.CharField(max_length=HASH_LENGTH)
    origin = models.CharField(max_length=12, choices=Origin.choices)
    request_digest = models.CharField(max_length=HASH_LENGTH)
    source_hashes = models.JSONField()
    semantic_hash = models.CharField(max_length=HASH_LENGTH)
    configuration_hash = models.CharField(max_length=HASH_LENGTH)
    manifest = models.JSONField()
    output_hash = models.CharField(max_length=HASH_LENGTH)
    verifier_version = models.CharField(max_length=100)
    production_version = models.CharField(max_length=100)
    mask_hash = models.CharField(max_length=HASH_LENGTH, blank=True)
    mask_data = models.BinaryField(null=True, editable=False)
    verified_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["request", "admitted_key"], name="catalog_verification_identity"
            ),
            models.CheckConstraint(
                condition=models.Q(admitted_key__regex=r"^[0-9a-f]{64}$")
                & models.Q(request_digest__regex=r"^[0-9a-f]{64}$")
                & models.Q(semantic_hash__regex=r"^[0-9a-f]{64}$")
                & models.Q(configuration_hash__regex=r"^[0-9a-f]{64}$")
                & models.Q(output_hash__regex=r"^[0-9a-f]{64}$")
                & ~models.Q(verifier_version="")
                & (
                    models.Q(
                        origin__in=("document", "photo_crop"),
                        production_version__startswith="pr20-local-",
                    )
                    | models.Q(
                        origin="diagram",
                        production_version__startswith="local-pr21-svg-",
                        mask_hash="",
                        mask_data__isnull=True,
                    )
                ),
                name="catalog_verification_shape",
            ),
            models.CheckConstraint(
                condition=db.json_is("source_hashes", "array") & db.json_is("manifest", "object"),
                name="catalog_verification_json",
            ),
            models.CheckConstraint(
                condition=models.Q(mask_hash="", mask_data__isnull=True)
                | models.Q(mask_hash__regex=r"^[0-9a-f]{64}$", mask_data__isnull=False),
                name="catalog_verification_mask",
            ),
        ]

    def __str__(self):
        return f"Verification of {self.request_id}"
