"""The records of what is known about a trip, and the evidence behind them.

Every record names its trip and the revision it was made in. A service
(``knowledge.services``) writes it inside one transaction with the revision in
force. ``Evidence`` is written once and never changed. Nothing here decides
what a text means: an observation is what an analysis wrote, a claim is what
was extracted, and the status of each is the host's.

A photo is named by its typed reference ``asset:…``. The photo itself comes
with its own module, which registers who answers for that kind.

The limits of the text fields are those of the wire contracts of L1, L2 and
L4, so that nothing that passes a contract is refused by a column.
"""

import uuid

from django.db import models
from django.db.models import F, Q

from travelbook.contracts.checks import EVIDENCE_KINDS
from travelbook.contracts.status import CLAIM_STATUSES, EVIDENCE_STATUSES
from travelbook.core import db
from travelbook.core.refs import REF_MAX_LENGTH

OBSERVATION_TEXT_MAX_LENGTH = 800
OBJECT_LABEL_MAX_LENGTH = 200
ATTRIBUTES_MAX = 12
ATTRIBUTE_MAX_LENGTH = 300
RELATION_DESCRIPTION_MAX_LENGTH = 500
CLAIM_PREDICATE_MAX_LENGTH = 100
CLAIM_VALUE_MAX_LENGTH = 4000
CLAIM_VALUE_LIST_MAX = 30
CLAIM_VALUE_ITEM_MAX_LENGTH = 300
CLAIM_EXCERPT_MAX_LENGTH = 12_000
MEMORY_SUMMARY_MAX_LENGTH = 3000
CONSTRAINTS_MAX = 20
CONSTRAINT_MAX_LENGTH = 500
CERTAINTY_MAX_LENGTH = 9
EVIDENCE_STATUS_MAX_LENGTH = 8

# The kinds of the scope of a claim (the contracts of L1–L4).
CLAIM_SCOPE_KINDS = ("topic", "memory", "asset", "funnel")
# The kinds a link between topics can have (the contract of L2).
RELATION_KINDS = ("contrast", "shared_subject", "context", "similarity", "detail_of")


class Stamped(models.Model):
    """What every record of a trip has: its trip, its revision, its moment.
    Reached from a trip as ``trip.<record>_set``."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trip = models.ForeignKey("trips.Trip", on_delete=models.CASCADE)
    revision = models.ForeignKey("trips.Revision", on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True


class Certainty(models.TextChoices):
    """Whether an analysis says it saw something, or only supposes it."""

    VISIBLE = "visible", "Visible"
    UNCERTAIN = "uncertain", "Uncertain"


class Priority(models.TextChoices):
    LOW = "low", "Low"
    NORMAL = "normal", "Normal"
    HIGH = "high", "High"


class _AppendOnly(models.QuerySet):
    """The query set of the evidence table: no update, no bulk update."""

    def update(self, **kwargs):
        raise RuntimeError("Evidence is written once and is not changed.")

    def bulk_update(self, *args, **kwargs):
        raise RuntimeError("Evidence is written once and is not changed.")


class Evidence(Stamped):
    """What a source said or showed for something, kept exactly as it was.

    Written once. ``save`` refuses to change a row, the query set refuses an
    update, and a trigger of the database (migration ``0002``) refuses every
    ``UPDATE`` and any ``DELETE`` of a row whose trip still exists and is not
    deleted. A correction is a new row whose ``supersedes`` names the row it
    replaces. What a model said never changes the status here: ``verified`` is
    written only after the host compared the original with its source.

    ``source_ref`` is one of the five kinds of evidence of spec/02;
    ``target_ref`` names the record the evidence is for. ``original_text`` or
    ``original_data`` holds what the source gave, unchanged.
    """

    class SourceKind(models.TextChoices):
        ASSET = "asset", "Photo"
        OBSERVATION = "observation", "Observation"
        ANSWER = "answer", "Answer"
        MEMORY = "memory", "Memory"
        CLAIM = "claim", "Claim"

    class Status(models.TextChoices):
        RECORDED = "recorded", "Recorded"
        VERIFIED = "verified", "Verified"

    source_ref = models.CharField(max_length=REF_MAX_LENGTH)
    target_ref = models.CharField(max_length=REF_MAX_LENGTH)
    # Empty means "no text was given".
    original_text = models.TextField(blank=True)
    original_data = models.JSONField(null=True, blank=True)
    status = models.CharField(
        max_length=EVIDENCE_STATUS_MAX_LENGTH, choices=Status.choices, default=Status.RECORDED
    )
    provenance = models.JSONField()
    # A row leaves only with its trip (the trigger of migration 0002 sees to
    # it); a correcting row goes with the row it corrects, so that a trip with
    # a correction can still be removed.
    supersedes = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.CASCADE, related_name="superseded_by"
    )

    objects = _AppendOnly.as_manager()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=db.ref_syntax("source_ref", kinds=EVIDENCE_KINDS),
                name="knowledge_evidence_source",
            ),
            models.CheckConstraint(
                condition=db.ref_syntax("target_ref"), name="knowledge_evidence_target"
            ),
            models.CheckConstraint(
                condition=~Q(original_text="") | Q(original_data__isnull=False),
                name="knowledge_evidence_original",
            ),
            models.CheckConstraint(
                condition=Q(status__in=EVIDENCE_STATUSES), name="knowledge_evidence_status"
            ),
            models.CheckConstraint(
                condition=db.json_is("provenance", "object"), name="knowledge_evidence_provenance"
            ),
            models.CheckConstraint(
                condition=db.json_is(
                    "original_data", "object", "array", "string", "number", "boolean"
                ),
                name="knowledge_evidence_data",
            ),
        ]
        indexes = [
            models.Index(fields=["trip", "target_ref"], name="knowledge_evidence_target"),
        ]

    def __str__(self) -> str:
        return f"{self.source_ref} for {self.target_ref}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("Evidence is written once and is not changed.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError(
            "A row of evidence is not removed on its own: it goes with a deleted trip."
        )


class Observation(Stamped):
    """One thing an analysis saw in one photo. ``asset_ref`` names the photo."""

    asset_ref = models.CharField(max_length=REF_MAX_LENGTH)
    text = models.TextField()
    certainty = models.CharField(max_length=CERTAINTY_MAX_LENGTH, choices=Certainty.choices)
    active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=db.ref_syntax("asset_ref", kinds=("asset",)),
                name="knowledge_observation_photo",
            ),
            models.CheckConstraint(
                condition=Q(certainty__in=Certainty.values) & ~Q(text=""),
                name="knowledge_observation_text",
            ),
        ]
        indexes = [
            models.Index(fields=["trip", "asset_ref"], name="knowledge_observation_photo"),
        ]

    def __str__(self) -> str:
        return self.text


class ObjectCandidate(Stamped):
    """An object an analysis located in one photo. A candidate is not a mask.

    ``bbox_*`` is the box relative to the oriented photo, ``0 <= xmin < xmax
    <= 1`` and the same for ``y``; all four numbers or none. The database
    refuses a box without order or outside the photo; the service gives the
    readable message.
    """

    asset_ref = models.CharField(max_length=REF_MAX_LENGTH)
    label = models.CharField(max_length=OBJECT_LABEL_MAX_LENGTH)
    bbox_xmin = models.FloatField(null=True)
    bbox_ymin = models.FloatField(null=True)
    bbox_xmax = models.FloatField(null=True)
    bbox_ymax = models.FloatField(null=True)
    attributes = models.JSONField()
    certainty = models.CharField(max_length=CERTAINTY_MAX_LENGTH, choices=Certainty.choices)
    active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=db.ref_syntax("asset_ref", kinds=("asset",)),
                name="knowledge_object_photo",
            ),
            models.CheckConstraint(
                condition=Q(certainty__in=Certainty.values) & ~Q(label=""),
                name="knowledge_object_label",
            ),
            models.CheckConstraint(
                condition=db.json_is("attributes", "array"), name="knowledge_object_attributes"
            ),
            models.CheckConstraint(
                condition=Q(
                    bbox_xmin__isnull=False,
                    bbox_ymin__isnull=False,
                    bbox_xmax__isnull=False,
                    bbox_ymax__isnull=False,
                )
                | Q(
                    bbox_xmin__isnull=True,
                    bbox_ymin__isnull=True,
                    bbox_xmax__isnull=True,
                    bbox_ymax__isnull=True,
                ),
                name="knowledge_object_box_complete",
            ),
            # A NULL passes a comparison; a box that is not there is not checked here.
            models.CheckConstraint(
                condition=Q(bbox_xmin__gte=0, bbox_xmax__lte=1, bbox_ymin__gte=0, bbox_ymax__lte=1),
                name="knowledge_object_box_inside",
            ),
            models.CheckConstraint(
                condition=Q(bbox_xmin__lt=F("bbox_xmax")) & Q(bbox_ymin__lt=F("bbox_ymax")),
                name="knowledge_object_box_ordered",
            ),
        ]
        indexes = [
            models.Index(fields=["trip", "asset_ref"], name="knowledge_object_photo"),
        ]

    def __str__(self) -> str:
        return self.label


class Relation(Stamped):
    """A typed link between two records of one trip, with its evidence: L2
    links topics this way. The endpoints are typed references; the model of a
    topic comes with its own pull request."""

    class Kind(models.TextChoices):
        CONTRAST = "contrast", "Contrast"
        SHARED_SUBJECT = "shared_subject", "Shared subject"
        CONTEXT = "context", "Context"
        SIMILARITY = "similarity", "Similarity"
        DETAIL_OF = "detail_of", "Detail of"

    kind = models.CharField(max_length=14, choices=Kind.choices)
    left_ref = models.CharField(max_length=REF_MAX_LENGTH)
    right_ref = models.CharField(max_length=REF_MAX_LENGTH)
    source_refs = models.JSONField()
    description = models.TextField()
    active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(kind__in=RELATION_KINDS), name="knowledge_relation_kind"
            ),
            models.CheckConstraint(
                condition=db.ref_syntax("left_ref", "right_ref") & ~Q(left_ref=F("right_ref")),
                name="knowledge_relation_ends",
            ),
            models.CheckConstraint(
                condition=db.json_is("source_refs", "array")
                & db.json_has_at_least("source_refs", 1),
                name="knowledge_relation_sources",
            ),
            models.CheckConstraint(condition=~Q(description=""), name="knowledge_relation_text"),
        ]

    def __str__(self) -> str:
        return f"{self.left_ref} {self.kind} {self.right_ref}"


class Claim(Stamped):
    """A fact extracted from what a person said or an analysis saw.

    ``status`` is the host's: the certainty of L4 becomes a status through
    ``contracts.status``, and only the host changes it afterwards. ``value`` is
    a string, a number, a boolean or a list of strings. ``excerpt`` is a quote
    from a cited answer, compared word for word before it is stored.
    """

    class Status(models.TextChoices):
        USER_CONFIRMED = "user_confirmed", "Confirmed by the person"
        OBSERVED = "observed", "Observed"
        UNCERTAIN = "uncertain", "Uncertain"
        RETRACTED = "retracted", "Retracted"

    subject_ref = models.CharField(max_length=REF_MAX_LENGTH)
    scope_ref = models.CharField(max_length=REF_MAX_LENGTH)
    predicate = models.CharField(max_length=CLAIM_PREDICATE_MAX_LENGTH)
    value = models.JSONField()
    status = models.CharField(max_length=14, choices=Status.choices)
    source_refs = models.JSONField()
    # The exact excerpt of a cited answer; empty when there is none.
    excerpt = models.TextField(blank=True)
    # A correcting claim goes with the claim it corrects when the trip is
    # removed; no service deletes a claim on its own.
    supersedes = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.CASCADE, related_name="superseded_by"
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=db.ref_syntax("subject_ref"), name="knowledge_claim_subject"
            ),
            models.CheckConstraint(
                condition=db.ref_syntax("scope_ref", kinds=CLAIM_SCOPE_KINDS),
                name="knowledge_claim_scope",
            ),
            models.CheckConstraint(
                condition=Q(status__in=CLAIM_STATUSES) & ~Q(predicate=""),
                name="knowledge_claim_status",
            ),
            models.CheckConstraint(
                condition=db.json_is("value", "string", "number", "boolean", "array"),
                name="knowledge_claim_value",
            ),
            models.CheckConstraint(
                condition=db.json_is("source_refs", "array")
                & db.json_has_at_least("source_refs", 1),
                name="knowledge_claim_sources",
            ),
        ]
        indexes = [
            models.Index(fields=["trip", "scope_ref"], name="knowledge_claim_scope"),
        ]

    def __str__(self) -> str:
        return f"{self.predicate} = {self.value!r} ({self.status})"


class Memory(Stamped):
    """One remembered episode or fact of a person, with everything it rests
    on. ``original_answer_refs`` names the answers it was made from, and their
    originals are kept as evidence. Event photos and context photos are
    disjoint: the service refuses an overlap, as a check constraint cannot."""

    summary = models.TextField()
    original_answer_refs = models.JSONField()
    claims = models.ManyToManyField(Claim, related_name="memories")
    topic_refs = models.JSONField()
    event_asset_ids = models.JSONField()
    context_asset_ids = models.JSONField()
    visual_constraints = models.JSONField()
    priority = models.CharField(max_length=6, choices=Priority.choices)
    active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=~Q(summary=""), name="knowledge_memory_summary"),
            models.CheckConstraint(
                condition=Q(priority__in=Priority.values), name="knowledge_memory_priority"
            ),
            models.CheckConstraint(
                condition=db.json_is("original_answer_refs", "array")
                & db.json_has_at_least("original_answer_refs", 1),
                name="knowledge_memory_answers",
            ),
            models.CheckConstraint(
                condition=db.json_is("topic_refs", "array")
                & db.json_is("event_asset_ids", "array")
                & db.json_is("context_asset_ids", "array")
                & db.json_is("visual_constraints", "array"),
                name="knowledge_memory_lists",
            ),
        ]

    def __str__(self) -> str:
        return self.summary


class PhotoAnalysis(Stamped):
    """Accepted L1 result for exactly one asset and current snapshot."""

    asset_ref = models.CharField(max_length=REF_MAX_LENGTH)
    description = models.TextField()
    model_call_id = models.UUIDField(unique=True)
    input_hash = models.CharField(max_length=64)
    local_refs = models.JSONField()
    request_refs = models.JSONField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["trip", "revision", "asset_ref"], name="knowledge_analysis_once"
            ),
            models.CheckConstraint(
                condition=db.ref_syntax("asset_ref", kinds=("asset",)),
                name="knowledge_analysis_asset",
            ),
        ]

    def __str__(self):
        return f"Analysis {self.asset_ref}"


class AnalysisStart(Stamped):
    """Immutable response to an explicit analyze request, including the sealed job list."""

    key = models.CharField(max_length=100)
    response = models.JSONField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["trip", "key"], name="knowledge_analysis_key"),
        ]

    def __str__(self):
        return f"Analysis start {self.pk}"


class TopicSnapshot(Stamped):
    """Accepted global L2 result, linked to the exact L1 corpus."""

    model_call_id = models.UUIDField(unique=True)
    corpus_hash = models.CharField(max_length=64)
    input_hash = models.CharField(max_length=64)
    prompt_version = models.CharField(max_length=100)
    config_version = models.CharField(max_length=100)
    asset_refs = models.JSONField()
    analysis_ids = models.JSONField()
    local_refs = models.JSONField()
    relation_ids = models.JSONField()
    request_refs = models.JSONField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["trip", "revision"], name="knowledge_topics_once"),
        ]

    def __str__(self):
        return f"Topic snapshot {self.pk}"


class Topic(models.Model):
    """A provisional model-proposed theme, not a predefined category or event."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    snapshot = models.ForeignKey(TopicSnapshot, on_delete=models.CASCADE, related_name="topics")
    title = models.CharField(max_length=200)
    summary = models.TextField()
    active = models.BooleanField(default=True)
    position = models.PositiveSmallIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["snapshot", "position"], name="knowledge_topic_position"
            ),
            models.CheckConstraint(
                condition=~Q(title="") & ~Q(summary=""), name="knowledge_topic_text"
            ),
        ]
        ordering = ["position", "pk"]

    def __str__(self):
        return self.title


class TopicMembership(models.Model):
    """The same asset or object may belong to multiple topics."""

    topic = models.ForeignKey(Topic, on_delete=models.CASCADE, related_name="members")
    member_ref = models.CharField(max_length=REF_MAX_LENGTH)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["topic", "member_ref"], name="knowledge_topic_member_once"
            ),
            models.CheckConstraint(
                condition=db.ref_syntax("member_ref", kinds=("asset", "object")),
                name="knowledge_topic_member_kind",
            ),
        ]

    def __str__(self):
        return self.member_ref


class GroupingRun(Stamped):
    """Durable L2 plan; every part is bound to the exact accepted corpus."""

    corpus_hash = models.CharField(max_length=64)
    config_version = models.CharField(max_length=100)
    max_bytes = models.PositiveIntegerField()
    manifest = models.JSONField()
    final_job_id = models.UUIDField(null=True, unique=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["trip", "revision"], name="knowledge_grouping_once"),
        ]

    def __str__(self):
        return f"Grouping run {self.pk}"


class GroupingPart(models.Model):
    """Private, provisional accepted chunk; never a published topic."""

    run = models.ForeignKey(GroupingRun, on_delete=models.CASCADE, related_name="parts")
    position = models.PositiveSmallIntegerField()
    job_id = models.UUIDField(unique=True)
    model_call_id = models.UUIDField(unique=True)
    response = models.JSONField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["run", "position"], name="knowledge_grouping_part"),
        ]

    def __str__(self):
        return f"Grouping part {self.position}"
