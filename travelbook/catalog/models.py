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
# What ``Component.production_version`` looks like: a producer and its
# version, ``text@1`` (PR-19).
PRODUCTION_VERSION_SYNTAX = r"[a-z][a-z0-9_]{0,23}@[0-9][0-9A-Za-z.-]{0,14}"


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
    # PR-19: the content hash of the resolved inputs -- what the request asks
    # and what the records it cites said when it was last resolved
    # (``artwork.services.materialize``). Empty means "not resolved yet".
    cache_key = models.CharField(max_length=HASH_LENGTH, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(type__regex=r"^[VITD][0-9]{2}$"), name="catalog_request_type"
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
            models.CheckConstraint(
                condition=models.Q(cache_key="") | models.Q(cache_key__regex=r"^[0-9a-f]{64}$"),
                name="catalog_request_cache_key",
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
    # PR-19: what the component was made from and how.
    # The references it was made from, of the kinds a person may correct or
    # exclude (``catalog.lifecycle.source_links``).
    source_refs = models.JSONField(default=list)
    # The resolved-input key of the request when the component was made.
    # Empty means "the request had not been resolved".
    cache_key = models.CharField(max_length=HASH_LENGTH, blank=True)
    # What made the component and in which version of its rules, as ``text@1``.
    # Empty means "not given".
    production_version = models.CharField(max_length=40, blank=True)
    review_status = models.CharField(max_length=STATUS_MAX_LENGTH, choices=ReviewStatus.choices)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # What may be written to a row that exists: what the review made of it,
    # and that it was switched off. Everything else is written once, when the
    # row is made -- a correction makes a new component (ADR-0048). The
    # database repeats this for every other path (migration ``0003``).
    _CHANGEABLE = frozenset({"active", "review_status", "updated_at"})

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(type__regex=r"^[VITD][0-9]{2}$"), name="catalog_component_type"
            ),
            models.CheckConstraint(
                condition=models.Q(content_hash__regex=r"^[0-9a-f]{64}$"),
                name="catalog_component_hash",
            ),
            models.CheckConstraint(
                condition=models.Q(review_status__in=ReviewStatus.values),
                name="catalog_component_review",
            ),
            models.CheckConstraint(
                condition=models.Q(origin__in=Origin.values), name="catalog_component_origin"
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
            models.CheckConstraint(
                condition=db.json_is("source_refs", "array"), name="catalog_component_sources"
            ),
            models.CheckConstraint(
                condition=models.Q(cache_key="") | models.Q(cache_key__regex=r"^[0-9a-f]{64}$"),
                name="catalog_component_cache_key",
            ),
            models.CheckConstraint(
                condition=models.Q(production_version="")
                | models.Q(production_version__regex=PRODUCTION_VERSION_SYNTAX),
                name="catalog_component_production",
            ),
        ]
        indexes = [
            # The component made from one resolved input is found, not made
            # twice; what was made from a reference is found when the person
            # corrects or excludes it (the GIN index of migration ``0003``).
            models.Index(fields=["cache_key"], name="catalog_component_cache"),
        ]

    def __str__(self) -> str:
        return f"{self.type} {self.role} ({self.origin})"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            fields = kwargs.get("update_fields")
            # The review and the switching off are written, and nothing else.
            if fields is None or not set(fields) <= self._CHANGEABLE:
                raise RuntimeError("A component is written once; it is reviewed or switched off.")
        super().save(*args, **kwargs)
