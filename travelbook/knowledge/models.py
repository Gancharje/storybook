"""The records of what is known about a trip, and the evidence behind them.

Every record names its trip and the revision it was made in. A service
(``knowledge.services``) writes it inside one transaction with the revision in
force. ``Evidence`` is written once and never changed. Nothing here decides
what a text means: an observation is what an analysis wrote, a claim is what
was extracted, and the status of each is the host's.

A photo is named by its typed reference ``asset:…``. The photo itself comes
with its own module, which registers who answers for that kind.

``PhotoAnalysis`` is what L1 left for one photo; ``knowledge.analysis`` writes
and counts them.

``Grouping`` is what L2 made of all the photos of a trip together -- the
snapshot of what it was shown, under which versions -- and ``Topic`` and
``TopicMembership`` are its result; ``knowledge.grouping`` writes them. A
relation between two topics is the ``Relation`` of PR-03, made by a grouping.

``Plan`` is what L3 made for the interview of a trip -- the versioned plan of
funnels -- and ``Funnel``, ``Stage`` and ``Variant`` are its result;
``knowledge.planning`` writes them. Nothing of a plan is evidence: no claim,
no memory and no request is written from it, and what an option would make
sits inside that option until a person chooses it (PR-11).

``Extraction`` is one run of L4 (PR-13): the answers it covered, the calls it
made, the counts of what it applied, and the action it proposes -- kept, not
executed (PR-14 reads it). ``knowledge.l4`` writes it.

``Correction`` is one command of the person that corrects a record, or takes
it out of the book, or protects it, or withdraws such a protection (PR-15):
written once, like the records it names; ``knowledge.corrections`` reads the
state of a record by folding its rows, and nothing is ever rewritten.

The limits of the text fields are those of the wire contracts of L1, L2, L3
and L4, so that nothing that passes a contract is refused by a column.
"""

import uuid

from django.db import models
from django.db.models import F, Q

from travelbook.contracts.checks import EVIDENCE_KINDS
from travelbook.contracts.status import CLAIM_STATUSES, EVIDENCE_STATUSES
from travelbook.core import db
from travelbook.core.refs import REF_MAX_LENGTH, TRIP_CONTEXT
from travelbook.trips import rules as trips_rules

OBSERVATION_TEXT_MAX_LENGTH = 800
OBJECT_LABEL_MAX_LENGTH = 200
ANALYSIS_STATUS_MAX_LENGTH = 8
# A SHA-256 in hexadecimal: the hashes and versions an analysis is known by.
HASH_MAX_LENGTH = 64
MODEL_ID_MAX_LENGTH = 200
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
    # The analysis of L1 this record came from; None for a record made any other way.
    analysis = models.ForeignKey(
        "knowledge.PhotoAnalysis",
        null=True,
        blank=True,
        on_delete=models.RESTRICT,
        related_name="observations",
    )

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
    # The analysis of L1 the candidate came from. Not ``objects`` as the
    # reverse name: that is the name of the manager of an analysis.
    analysis = models.ForeignKey(
        "knowledge.PhotoAnalysis",
        null=True,
        blank=True,
        on_delete=models.RESTRICT,
        related_name="object_candidates",
    )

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
    # The grouping of L2 that made the relation, since PR-09; None for a
    # relation written in any other way.
    grouping = models.ForeignKey(
        "knowledge.Grouping",
        null=True,
        blank=True,
        on_delete=models.RESTRICT,
        related_name="relations",
    )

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
    # Why ``active`` stands false, when it does: what the command of the person
    # was that took the memory out of force -- its action and its target, and,
    # when a claim that lost its confirmation took it, that claim. Written by
    # ``knowledge.services.invalidate`` alone, beside the flip it explains.
    inactive_reason = models.CharField(max_length=255, blank=True, default="")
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


_HEX = r"^[0-9a-f]{64}$"


class PhotoAnalysis(Stamped):
    """One attempt of L1 on one photo: accepted, or failed with the reason.

    An accepted analysis is known by the photo, the hash of its content and the
    versions it was made under -- the prompt and the configuration (the
    contract, the catalog, the model). The database allows one accepted
    analysis for each of these together: a second run makes none, and a
    correction is a new record under new versions. ``description`` is what the
    analysis said of the photo. The observations, the object candidates and the
    requests it made name it in ``analysis``; the evidence rows behind them
    carry the same provenance.

    A row is written once and never changed: the model refuses, and the
    database refuses again (migration ``0003``). A failed attempt is a row of
    its own, with ``failure`` saying why in words that are safe to show; its
    ``input_hash`` and ``model_call_id`` are empty when nothing was sent.
    """

    class Status(models.TextChoices):
        ACCEPTED = "accepted", "Accepted"
        FAILED = "failed", "Failed"

    asset_ref = models.CharField(max_length=REF_MAX_LENGTH)
    content_hash = models.CharField(max_length=HASH_MAX_LENGTH)
    status = models.CharField(max_length=ANALYSIS_STATUS_MAX_LENGTH, choices=Status.choices)
    # Empty for a failed attempt.
    description = models.TextField(blank=True)
    model_call_id = models.UUIDField(null=True, blank=True)
    model_id = models.CharField(max_length=MODEL_ID_MAX_LENGTH)
    prompt_version = models.CharField(max_length=HASH_MAX_LENGTH)
    config_version = models.CharField(max_length=HASH_MAX_LENGTH)
    # Empty -- ``""`` -- when nothing was sent to the model. Never NULL: what
    # stands there is a hash or nothing, and a constraint below says so.
    input_hash = models.CharField(max_length=HASH_MAX_LENGTH, blank=True)
    # Empty for an accepted analysis.
    failure = models.JSONField(null=True, blank=True)
    # The request for the photo itself (V01), made by the host with this
    # analysis; empty for a failed attempt or when the photo had one already.
    # ``RESTRICT``, not ``PROTECT``: a trip that is deleted takes its analyses
    # with it, and with them the records and the request that name one.
    photo_request = models.ForeignKey(
        "catalog.ComponentRequest",
        null=True,
        blank=True,
        on_delete=models.RESTRICT,
        related_name="photo_analyses",
    )

    objects = _AppendOnly.as_manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["trip", "asset_ref", "content_hash", "prompt_version", "config_version"],
                # The values, not ``Status``: a nested class is not in scope in ``Meta``.
                condition=Q(status="accepted"),
                name="knowledge_photo_analysis_accepted",
            ),
            models.CheckConstraint(
                condition=Q(status__in=("accepted", "failed")),
                name="knowledge_photo_analysis_status",
            ),
            models.CheckConstraint(
                condition=db.ref_syntax("asset_ref", kinds=("asset",)),
                name="knowledge_photo_analysis_photo",
            ),
            models.CheckConstraint(
                condition=~Q(model_id=""), name="knowledge_photo_analysis_model"
            ),
            models.CheckConstraint(
                condition=Q(content_hash__regex=_HEX)
                & Q(prompt_version__regex=_HEX)
                & Q(config_version__regex=_HEX)
                & (Q(input_hash="") | Q(input_hash__regex=_HEX)),
                name="knowledge_photo_analysis_hashes",
            ),
            models.CheckConstraint(
                condition=db.json_is("failure", "object", "null"),
                name="knowledge_photo_analysis_failure",
            ),
            models.CheckConstraint(
                condition=Q(
                    status="accepted",
                    model_call_id__isnull=False,
                    failure__isnull=True,
                )
                & ~Q(description="")
                & ~Q(input_hash="")
                | Q(status="failed", failure__isnull=False, description=""),
                name="knowledge_photo_analysis_shape",
            ),
        ]
        indexes = [
            models.Index(
                fields=["trip", "asset_ref", "-created_at"], name="knowledge_photo_analysis_photo"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.asset_ref} ({self.status})"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("A photo analysis is written once and is not changed.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError(
            "A photo analysis is not removed on its own: it goes with a deleted trip."
        )


TOPIC_TITLE_MAX_LENGTH = 200
TOPIC_SUMMARY_MAX_LENGTH = 1000


class Grouping(Stamped):
    """One attempt of L2 on all the photos of a trip: accepted, or failed with
    the reason.

    A grouping is the snapshot of the input of L2, versioned as an analysis of
    L1 is (PR-08): it is known by the hash of everything L1 saw of the active
    photos and by the versions it was made under -- the prompt, and the
    configuration of the contract, the catalog and the model. The database
    allows one accepted grouping for each of these together: a second run for
    the same input and the versions finds that one, calls nothing and stores
    nothing, whatever revision it was made in. A changed photo, a new analysis
    of L1, another prompt or another model is another input or another
    version, and therefore another grouping; its topics then take the place
    of the earlier ones (``knowledge.grouping``).

    ``snapshot`` is the coverage manifest of an accepted grouping -- which
    accepted analysis each photo was taken from, and how the photos were
    split when the corpus did not fit one call -- identifiers only, never
    what was sent or what came back. ``model_call_ids`` names every call the
    grouping took: one, or one per chunk and the reconciliation. A failed
    attempt is a row of its own with ``failure`` saying why in words that are
    safe to show; its ``input_hash`` and its calls are empty when nothing was
    sent.

    A row is written once and never changed: the model refuses, and the
    database refuses again (migration ``0004``).
    """

    class Status(models.TextChoices):
        ACCEPTED = "accepted", "Accepted"
        FAILED = "failed", "Failed"

    input_hash = models.CharField(max_length=HASH_MAX_LENGTH, blank=True)
    status = models.CharField(max_length=ANALYSIS_STATUS_MAX_LENGTH, choices=Status.choices)
    model_call_ids = models.JSONField(default=list)
    model_id = models.CharField(max_length=MODEL_ID_MAX_LENGTH)
    prompt_version = models.CharField(max_length=HASH_MAX_LENGTH)
    config_version = models.CharField(max_length=HASH_MAX_LENGTH)
    # None for a failed attempt.
    snapshot = models.JSONField(null=True, blank=True)
    # None for an accepted grouping.
    failure = models.JSONField(null=True, blank=True)

    objects = _AppendOnly.as_manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["trip", "input_hash", "prompt_version", "config_version"],
                # The value, not ``Status``: a nested class is not in scope in ``Meta``.
                condition=Q(status="accepted"),
                name="knowledge_grouping_accepted",
            ),
            models.CheckConstraint(
                condition=Q(status__in=("accepted", "failed")), name="knowledge_grouping_status"
            ),
            models.CheckConstraint(condition=~Q(model_id=""), name="knowledge_grouping_model"),
            models.CheckConstraint(
                condition=Q(prompt_version__regex=_HEX)
                & Q(config_version__regex=_HEX)
                & (Q(input_hash="") | Q(input_hash__regex=_HEX)),
                name="knowledge_grouping_hashes",
            ),
            models.CheckConstraint(
                condition=db.json_is("model_call_ids", "array")
                & db.json_is("snapshot", "object", "null")
                & db.json_is("failure", "object", "null"),
                name="knowledge_grouping_json",
            ),
            models.CheckConstraint(
                condition=Q(
                    status="accepted",
                    snapshot__isnull=False,
                    failure__isnull=True,
                )
                & ~Q(input_hash="")
                & db.json_has_at_least("model_call_ids", 1)
                | Q(status="failed", snapshot__isnull=True, failure__isnull=False),
                name="knowledge_grouping_shape",
            ),
        ]
        indexes = [
            models.Index(
                fields=["trip", "status", "-created_at"], name="knowledge_grouping_latest"
            ),
        ]

    def __str__(self) -> str:
        return f"Grouping of {self.trip} ({self.status})"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("A grouping is written once and is not changed.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError("A grouping is not removed on its own: it goes with a deleted trip.")


class Topic(Stamped):
    """One theme of a trip as the grouping of L2 made it: a provisional title
    (L5 may rewrite it), a summary of what unites the members, and the members
    themselves (``TopicMembership``).

    The topics come from the output of the model alone: the host adds none,
    names none and imposes no taxonomy, order of time or number of them. A
    topic may hold one photo, and a photo may be in several topics.

    ``retracted`` is the host's: a topic is in force while it is not
    retracted. What retracts one is the grouping that takes the place of the
    one that made it; the records stay, as history of what was grouped from
    which photos.
    """

    grouping = models.ForeignKey(
        "knowledge.Grouping", on_delete=models.RESTRICT, related_name="topics"
    )
    # Where the topic stood in the output: the order it is shown in.
    position = models.PositiveSmallIntegerField()
    title = models.CharField(max_length=TOPIC_TITLE_MAX_LENGTH)
    summary = models.TextField()
    retracted = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=~Q(title="") & ~Q(summary=""), name="knowledge_topic_text"
            ),
        ]
        indexes = [
            models.Index(fields=["trip", "retracted"], name="knowledge_topic_in_force"),
            models.Index(fields=["grouping", "position"], name="knowledge_topic_order"),
        ]

    def __str__(self) -> str:
        return self.title


class TopicMembership(Stamped):
    """A member of a topic: a photo, or an object that lies in a photo of the
    topic.

    ``asset_ref`` names the photo. ``object_ref`` names the object when the
    member is one, and is empty -- ``""``, never NULL -- when the member is
    the photo itself: the photo is a member exactly when a row without an
    object exists for it. A photo may be a member of several topics, and a
    topic lists each of its members once, which the database enforces. That an
    object lies in the photo the row names is what the service checks before
    the row is written (``knowledge.grouping``).
    """

    topic = models.ForeignKey(
        "knowledge.Topic", on_delete=models.RESTRICT, related_name="memberships"
    )
    asset_ref = models.CharField(max_length=REF_MAX_LENGTH)
    object_ref = models.CharField(max_length=REF_MAX_LENGTH, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=db.ref_syntax("asset_ref", kinds=("asset",)),
                name="knowledge_membership_photo",
            ),
            # Empty means "the photo itself"; anything else is an object.
            models.CheckConstraint(
                condition=Q(object_ref="") | db.ref_syntax("object_ref", kinds=("object",)),
                name="knowledge_membership_object",
            ),
            models.UniqueConstraint(
                fields=["topic", "asset_ref", "object_ref"], name="knowledge_membership_once"
            ),
        ]
        indexes = [
            models.Index(fields=["trip", "asset_ref"], name="knowledge_membership_photo"),
        ]

    def __str__(self) -> str:
        return f"{self.object_ref or 'the photo'} in {self.topic}"


# --- The plan of the interview ------------------------------------------------

# The limits of the contract of L3.
PLAN_LOCAL_ID_MAX_LENGTH = 100
FUNNEL_TITLE_MAX_LENGTH = 200
INFORMATION_GOAL_MAX_LENGTH = 500
SCOPE_KINDS = ("topic", "memory", "trip")
VARIANT_KINDS = ("single", "multiple", "photo", "cue", "not_applicable")
# A funnel has exactly these stages, each once.
STAGES = 4
# The one scope that is not a displayed funnel (spec/03): the host supplies
# it, the trip context is stored under it and it stands in no order.
TRIP_SCOPE = str(TRIP_CONTEXT)
_LOCAL = r"[A-Za-z0-9_-]{1,100}"


class Plan(Stamped):
    """One attempt of L3 for a trip: the plan of the interview, accepted, or
    failed with the reason.

    A plan is versioned as a grouping is. It is known by the hash of its input
    -- the topics in force with their photos, the observations, the claims,
    the heroes chosen so far, the existing requests, the allowed components
    and the budget -- and by the versions it was made under: the prompt, and
    the configuration of the contract, the catalog and the model. The database
    allows one accepted plan for each of these together. The plan in force is
    the accepted one whose input is what the trip holds now, under the
    versions in force (``knowledge.planning``): a second run for the same
    input finds it, calls nothing and stores nothing, and a plan made for
    other photos or another grouping is out of force from then on, without a
    row being changed. ``supersedes`` names the plan that was in force before
    this one took its place.

    ``active_order`` and ``backlog_order`` are the two orders of the model, as
    lists of the local IDs of the displayed funnels: what the interview shows
    first, and what it may show when budget is left. The trip context stands
    in neither. ``model_call_ids`` names the calls the plan took.

    Nothing of a plan is evidence. The drafts of an option are kept inside
    that option (``Variant.options``) and nowhere else; a claim, a memory or
    a request is written only when a person chooses the option (PR-11).

    A row is written once and never changed: the model refuses, and the
    database refuses again (migration ``0005``). A failed attempt is a row of
    its own with ``failure`` saying why in words that are safe to show; its
    ``input_hash`` and its calls are empty when nothing was sent. A plan
    leaves with its trip, and with the plan it replaced.
    """

    class Status(models.TextChoices):
        ACCEPTED = "accepted", "Accepted"
        FAILED = "failed", "Failed"

    input_hash = models.CharField(max_length=HASH_MAX_LENGTH, blank=True)
    status = models.CharField(max_length=ANALYSIS_STATUS_MAX_LENGTH, choices=Status.choices)
    model_call_ids = models.JSONField(default=list)
    model_id = models.CharField(max_length=MODEL_ID_MAX_LENGTH)
    prompt_version = models.CharField(max_length=HASH_MAX_LENGTH)
    config_version = models.CharField(max_length=HASH_MAX_LENGTH)
    active_order = models.JSONField(default=list)
    backlog_order = models.JSONField(default=list)
    # None for an accepted plan.
    failure = models.JSONField(null=True, blank=True)
    # The plan this one took the place of; None for the first plan. A plan
    # goes with the plan it replaced when the trip is removed, as a correcting
    # claim goes with the claim it corrects.
    supersedes = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.CASCADE, related_name="superseded_by"
    )

    objects = _AppendOnly.as_manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["trip", "input_hash", "prompt_version", "config_version"],
                # The value, not ``Status``: a nested class is not in scope in ``Meta``.
                condition=Q(status="accepted"),
                name="knowledge_plan_accepted",
            ),
            models.CheckConstraint(
                condition=Q(status__in=("accepted", "failed")), name="knowledge_plan_status"
            ),
            models.CheckConstraint(condition=~Q(model_id=""), name="knowledge_plan_model"),
            models.CheckConstraint(
                condition=Q(prompt_version__regex=_HEX)
                & Q(config_version__regex=_HEX)
                & (Q(input_hash="") | Q(input_hash__regex=_HEX)),
                name="knowledge_plan_hashes",
            ),
            models.CheckConstraint(
                condition=db.json_is("model_call_ids", "array")
                & db.json_is("active_order", "array")
                & db.json_is("backlog_order", "array")
                & db.json_is("failure", "object", "null"),
                name="knowledge_plan_json",
            ),
            models.CheckConstraint(
                condition=Q(
                    status="accepted",
                    failure__isnull=True,
                )
                & ~Q(input_hash="")
                & db.json_has_at_least("model_call_ids", 1)
                | Q(status="failed", failure__isnull=False),
                name="knowledge_plan_shape",
            ),
        ]
        indexes = [
            models.Index(fields=["trip", "status", "-created_at"], name="knowledge_plan_latest"),
        ]

    def __str__(self) -> str:
        return f"Plan of {self.trip} ({self.status})"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("A plan is written once and is not changed.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError("A plan is not removed on its own: it goes with a deleted trip.")


class Funnel(Stamped):
    """One funnel of a plan: what it is about, and where it stood in the output.

    ``scope_kind`` and ``scope_ref`` say what the funnel is about, as the
    contract writes them: a topic of the grouping in force, a memory of the
    trip, or the reserved scope of the trip itself (``TRIP_SCOPE``). The trip
    context is the one funnel under the reserved scope: it is stored, it is
    not a displayed visual funnel and it stands in no order. A local ID
    (``local_id``) is the model's own name for the funnel inside its plan.
    """

    plan = models.ForeignKey("knowledge.Plan", on_delete=models.CASCADE, related_name="funnels")
    local_id = models.CharField(max_length=PLAN_LOCAL_ID_MAX_LENGTH)
    scope_kind = models.CharField(max_length=6, choices=[(kind, kind) for kind in SCOPE_KINDS])
    scope_ref = models.CharField(max_length=REF_MAX_LENGTH)
    title = models.CharField(max_length=FUNNEL_TITLE_MAX_LENGTH)
    information_goal = models.CharField(max_length=INFORMATION_GOAL_MAX_LENGTH)
    # Where the funnel stood in the output: the order it is listed in.
    position = models.PositiveSmallIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["plan", "local_id"], name="knowledge_funnel_local"),
            models.CheckConstraint(
                condition=Q(local_id__regex=rf"^{_LOCAL}$"), name="knowledge_funnel_local_id"
            ),
            models.CheckConstraint(
                condition=Q(scope_kind__in=SCOPE_KINDS)
                & (
                    Q(scope_kind="topic", scope_ref__regex=rf"^(topic):{_LOCAL}$")
                    | Q(scope_kind="memory", scope_ref__regex=rf"^(memory):{_LOCAL}$")
                    | Q(scope_kind="trip", scope_ref=TRIP_SCOPE)
                ),
                name="knowledge_funnel_scope",
            ),
            models.CheckConstraint(
                condition=~Q(title="") & ~Q(information_goal=""), name="knowledge_funnel_text"
            ),
        ]
        indexes = [
            models.Index(fields=["plan", "position"], name="knowledge_funnel_order"),
        ]

    def __str__(self) -> str:
        return self.title


class Stage(Stamped):
    """One stage of a funnel, 1 to 4, each once. ``question`` is the question
    of the default variant of the stage; empty when the default has none (a
    stage that does not apply asks nothing). The variants of the stage are
    its ``variants``, in the order of the output."""

    funnel = models.ForeignKey("knowledge.Funnel", on_delete=models.CASCADE, related_name="stages")
    stage = models.PositiveSmallIntegerField()
    question = models.TextField(blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["funnel", "stage"], name="knowledge_stage_once"),
            models.CheckConstraint(
                condition=Q(stage__gte=1, stage__lte=STAGES), name="knowledge_stage_number"
            ),
        ]

    def __str__(self) -> str:
        return f"Stage {self.stage} of {self.funnel}"


class Variant(Stamped):
    """One variant of the question of a stage.

    The variant without a guard is the default of its stage; any other guards
    on option IDs (``guard_option_ids``) of strictly earlier stages of the same
    funnel, and the first variant whose guard is satisfied is the one asked
    (``knowledge.planning.variant_for``). ``local_id`` is the model's own ID of
    the variant, unique within the funnel -- which is why the variant names
    its funnel next to its stage: the database can then refuse a second
    variant of one ID in one funnel.

    ``options`` holds the options exactly as the validated response gave them:
    ``id``, ``label``, ``status``, ``claim_drafts`` and ``request_drafts``.
    The drafts are not evidence; they become records only through the choice
    of a person (PR-11). ``photo_ids`` names real, active photos of the trip.
    ``question`` is empty when the variant has none. ``next_stage`` is the
    stage that follows when this variant is asked -- a later one, or None for
    the end of the funnel.
    """

    funnel = models.ForeignKey(
        "knowledge.Funnel", on_delete=models.CASCADE, related_name="all_variants"
    )
    stage = models.ForeignKey("knowledge.Stage", on_delete=models.CASCADE, related_name="variants")
    # Where the variant stood in the output of its stage: the order it is
    # listed in, which is the order in which a guard is tried.
    position = models.PositiveSmallIntegerField()
    local_id = models.CharField(max_length=PLAN_LOCAL_ID_MAX_LENGTH)
    guard_option_ids = models.JSONField()
    kind = models.CharField(max_length=16, choices=[(kind, kind) for kind in VARIANT_KINDS])
    question = models.TextField(blank=True)
    options = models.JSONField()
    photo_ids = models.JSONField()
    photo_context_only = models.BooleanField()
    next_stage = models.PositiveSmallIntegerField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["funnel", "local_id"], name="knowledge_variant_once"),
            models.CheckConstraint(
                condition=Q(local_id__regex=rf"^{_LOCAL}$"), name="knowledge_variant_local_id"
            ),
            models.CheckConstraint(
                condition=Q(kind__in=VARIANT_KINDS), name="knowledge_variant_kind"
            ),
            models.CheckConstraint(
                condition=db.json_is("guard_option_ids", "array")
                & db.json_is("options", "array")
                & db.json_is("photo_ids", "array"),
                name="knowledge_variant_json",
            ),
            models.CheckConstraint(
                condition=Q(next_stage__isnull=True) | Q(next_stage__gte=2, next_stage__lte=STAGES),
                name="knowledge_variant_next",
            ),
        ]
        indexes = [
            models.Index(fields=["stage", "position"], name="knowledge_variant_order"),
        ]

    def __str__(self) -> str:
        return f"{self.kind} {self.local_id} (stage {self.stage.stage})"


# --- The extraction of a boundary (PR-13) ---------------------------------------

EXTRACTION_STATUS_MAX_LENGTH = 8


class Extraction(Stamped):
    """One run of L4 at a boundary of the interview: what it covered, what it
    asked, what it made, and what it proposes next.

    A run covers every answer of the trip that no applied extraction lists
    (``answer_refs``, canonical references of ``interview.Answer`` rows). It is
    known by the hash of those references -- ``input_hash`` -- together with
    the versions it was made under (the prompt, and the configuration of the
    contract, the catalog and the model): the database allows one applied
    extraction for each of these together, so a run that is asked twice finds
    the one that answered before and asks nothing. ``model_call_ids`` names
    the calls the run took (one per chunk). ``counts`` says what the run
    applied: claims stored, claims left out as duplicates of a stored
    selection, memories created and updated, requests stored. ``action`` and
    ``fallback_actions`` are the next step the model proposes, kept exactly as
    the validated response gave them: they are checked for their shape only
    here, and PR-14 validates and dispatches them -- nothing is executed by
    the run that proposes them.

    A row is written once and never changed: the model refuses, and the
    database refuses again (migration ``0006``). A failed attempt is a row of
    its own with ``failure`` saying why in words that are safe to show; its
    ``input_hash`` and its calls are empty when nothing was sent. An
    extraction leaves with its trip.
    """

    class Status(models.TextChoices):
        APPLIED = "applied", "Applied"
        FAILED = "failed", "Failed"

    input_hash = models.CharField(max_length=HASH_MAX_LENGTH, blank=True)
    status = models.CharField(max_length=EXTRACTION_STATUS_MAX_LENGTH, choices=Status.choices)
    answer_refs = models.JSONField(default=list)
    model_call_ids = models.JSONField(default=list)
    model_id = models.CharField(max_length=MODEL_ID_MAX_LENGTH)
    prompt_version = models.CharField(max_length=HASH_MAX_LENGTH)
    config_version = models.CharField(max_length=HASH_MAX_LENGTH)
    counts = models.JSONField(default=dict)
    # The proposed action and its fallbacks, as the response gave them: kept
    # for PR-14, never executed here.
    action = models.JSONField(null=True, blank=True)
    fallback_actions = models.JSONField(default=list)
    # None for an applied extraction.
    failure = models.JSONField(null=True, blank=True)

    objects = _AppendOnly.as_manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["trip", "input_hash", "prompt_version", "config_version"],
                # The value, not ``Status``: a nested class is not in scope in ``Meta``.
                condition=Q(status="applied"),
                name="knowledge_extraction_applied",
            ),
            models.CheckConstraint(
                condition=Q(status__in=("applied", "failed")), name="knowledge_extraction_status"
            ),
            models.CheckConstraint(condition=~Q(model_id=""), name="knowledge_extraction_model"),
            models.CheckConstraint(
                condition=Q(prompt_version__regex=_HEX)
                & Q(config_version__regex=_HEX)
                & (Q(input_hash="") | Q(input_hash__regex=_HEX)),
                name="knowledge_extraction_hashes",
            ),
            models.CheckConstraint(
                condition=db.json_is("answer_refs", "array")
                & db.json_is("model_call_ids", "array")
                & db.json_is("counts", "object")
                & db.json_is("action", "object", "null")
                & db.json_is("fallback_actions", "array")
                & db.json_is("failure", "object", "null"),
                name="knowledge_extraction_json",
            ),
            models.CheckConstraint(
                condition=Q(
                    status="applied",
                    failure__isnull=True,
                )
                & ~Q(input_hash="")
                & db.json_has_at_least("answer_refs", 1)
                & db.json_has_at_least("model_call_ids", 1)
                | Q(status="failed", failure__isnull=False),
                name="knowledge_extraction_shape",
            ),
        ]
        indexes = [
            models.Index(
                fields=["trip", "status", "-created_at"], name="knowledge_extraction_latest"
            ),
        ]

    def __str__(self) -> str:
        return f"Extraction of {self.trip} ({self.status})"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("An extraction is written once and is not changed.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError("An extraction is not removed on its own: it goes with a deleted trip.")


# --- What the person corrected, excluded, protected ------------------------------

CORRECTION_ACTION_MAX_LENGTH = 9
# The kinds a command of the person may name (spec/02: a referenced fact -- a
# claim --, an answer or a memory; the photo of an exclusion, a protection or
# a withdrawal is the card's own addition, not the spec's).
CORRECTION_TARGET_KINDS = ("asset", "answer", "claim", "memory")


class Correction(Stamped):
    """One command of the person that corrects a record, or takes it out of the
    book, or protects it, or withdraws such a protection.

    Written once, like every word of the person: the row is the history, and no
    service changes or removes it -- the state of a record is read by folding
    the rows of its reference in order (``knowledge.corrections``), never by
    rewriting one. A correction does not carry a new version of what the person
    said before: the original of the target stays exactly as it was stored, and
    the correction's words are kept here, on their own row. ``text`` holds words
    only with ``correct`` -- an exclusion, a protection and a withdrawal say
    nothing; what each command asked is compared again when the request is sent
    again, by the hash of the command the row keeps.

    The row names the revision the command made: the service bumps the
    revision of the trip before it writes (spec/01: a change of the source is a
    new revision), so everything built on the trip before is made for a
    revision that no longer stands, and nothing queued for the one that was
    publishes. Which records a command took out of force -- the requests and
    the plans that cited its target -- is named in the answer of the command
    and in what ``knowledge.corrections`` reads; the rows themselves are never
    rewritten.
    """

    class Action(models.TextChoices):
        CORRECT = "correct", "Corrected"
        EXCLUDE = "exclude", "Excluded"
        PROTECT = "protect", "Protected"
        UNPROTECT = "unprotect", "Protection withdrawn"

    action = models.CharField(max_length=CORRECTION_ACTION_MAX_LENGTH, choices=Action.choices)
    target_ref = models.CharField(max_length=REF_MAX_LENGTH)
    # The words of a correction; empty -- ``""``, never NULL -- for the
    # commands that carry no words.
    text = models.TextField(blank=True)
    # The receipt of the command: the key is answered again with what it
    # answered first, and never writes a second row.
    idempotency_key = models.CharField(max_length=trips_rules.IDEMPOTENCY_KEY_MAX_LENGTH)
    request_hash = models.CharField(max_length=HASH_MAX_LENGTH)

    objects = _AppendOnly.as_manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["trip", "idempotency_key"], name="knowledge_correction_key_once"
            ),
            models.CheckConstraint(
                # The values, not ``Action``: a nested class is not in scope in ``Meta``.
                condition=Q(action__in=("correct", "exclude", "protect", "unprotect")),
                name="knowledge_correction_action",
            ),
            models.CheckConstraint(
                condition=db.ref_syntax("target_ref", kinds=CORRECTION_TARGET_KINDS),
                name="knowledge_correction_target",
            ),
            # The words ride with a correction, and with it alone.
            models.CheckConstraint(
                condition=Q(action="correct", text__gt="") | ~Q(action="correct") & Q(text=""),
                name="knowledge_correction_text",
            ),
            models.CheckConstraint(
                condition=Q(idempotency_key__regex=trips_rules.IDEMPOTENCY_KEY_SYNTAX)
                & Q(request_hash__regex=_HEX),
                name="knowledge_correction_key",
            ),
        ]
        indexes = [
            models.Index(fields=["trip", "target_ref"], name="knowledge_correction_target_ix"),
        ]

    def __str__(self) -> str:
        return f"{self.action} {self.target_ref}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("A correction is written once and is not changed.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError("A correction is not removed on its own: it goes with a deleted trip.")
