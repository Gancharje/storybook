"""The L5 plan of a trip: what the book is about, in which order, and what it
must not lose.

``EditorialPlan`` is one answer of the literary plan (PR-16): a title, a
voice, an optional motif, the concept, and the candidates the plan left out.
``NarrativeUnit`` is one unit of the order the model fixed before the layout,
with the visual requests it allows and the protected content it must carry.
``NarrativeText`` is one text spec of a unit; the writing of L5 (PR-17) turns
it into a text component.

Every row names its trip through the plan and the revision the plan was made
in. A later plan supersedes an earlier one; nothing here is changed once it
is written. No template ID and no coordinates are stored: the layout is
decided by the deterministic planner from the units (spec/02, spec/04).

The limits of the text fields are those of the contract of L5, so that
nothing that passes the contract is refused by a column.
"""

import uuid

from django.db import models

from travelbook.core import db
from travelbook.core.refs import ID_MAX_LENGTH, REF_MAX_LENGTH

TITLE_MAX_LENGTH = 200
MOTIF_MAX_LENGTH = 500
CONCEPT_MAX_LENGTH = 1500
INTENT_MAX_LENGTH = 800
PURPOSE_MAX_LENGTH = 500
REASON_MAX_LENGTH = 500
HASH_LENGTH = 64
# The versions of the two prompt files of the plan, joined by a ``+``.
PROMPT_VERSION_MAX_LENGTH = 2 * HASH_LENGTH + 1
TYPE_MAX_LENGTH = 4
ROLE_MAX_LENGTH = 16

# The kinds a unit may be scoped to (the contract of L5): a topic, a memory,
# a funnel, or another unit of the same plan.
UNIT_SCOPE_KINDS = ("topic", "memory", "funnel", "unit")
# The kinds a text spec may be scoped to: those of a request, the unit of the
# text spec included and a photo instead of a unit.
TEXT_SCOPE_KINDS = ("topic", "memory", "asset", "funnel", "unit")
# The kinds a unit may mark as must-use.
PROTECTED_KINDS = ("asset", "memory", "claim", "request", "component")


class Voice(models.TextChoices):
    """Who speaks in the book: chosen by the model from what the person said."""

    FIRST_PERSON = "first_person", "First person"
    FIRST_PERSON_PLURAL = "first_person_plural", "First person plural"
    THIRD_PERSON = "third_person", "Third person"
    NEUTRAL = "neutral", "Neutral"


class UnitKind(models.TextChoices):
    OPENING = "opening", "Opening"
    TOPIC = "topic", "Topic"
    EPISODE = "episode", "Episode"
    EPISODE_GROUP = "episode_group", "Group of episodes"
    CLOSING = "closing", "Closing"


class Representation(models.TextChoices):
    """How a unit prefers to be shown; ``auto`` leaves it to the planner."""

    AUTO = "auto", "Automatic"
    DOCUMENTARY = "documentary", "Documentary"
    SCENE = "scene", "Scene"
    COMIC = "comic", "Comic"
    LITERARY = "literary", "Literary"
    COLLECTION = "collection", "Collection"
    MAP = "map", "Map"
    ARTIFACT = "artifact", "Artifact"


class WordBand(models.TextChoices):
    """The size a text is written to: one of the bands the snapshot offers."""

    MICRO = "micro", "Micro"
    SHORT = "short", "Short"
    MEDIUM = "medium", "Medium"
    LONG = "long", "Long"


class InputMode(models.TextChoices):
    """How much of the snapshot the model was shown. ``complete``: all of it.
    ``manifest``: every record, with long texts cut to their beginning and
    said so; the plan keeps what was cut (spec/01, spec/03)."""

    COMPLETE = "complete", "Complete"
    MANIFEST = "manifest", "Compact manifest"


class _WrittenOnce(models.QuerySet):
    """The query set of a plan, a unit or a text spec: no update, no removal
    of its own. A plan is superseded by a later one; the rows leave with the
    trip, which Django deletes without asking the query set. The one counter
    a write of the manuscript advances -- the version of the text of the plan
    -- is advanced through this query set, and through nothing else."""

    def update(self, **kwargs):
        if set(kwargs) != {"text_version"}:
            raise RuntimeError("A plan is written once and is not changed.")
        return super().update(**kwargs)

    def bulk_update(self, *args, **kwargs):
        raise RuntimeError("A plan is written once and is not changed.")

    def delete(self):
        raise RuntimeError("A plan is not removed on its own: it goes with a deleted trip.")


class _PlanRecord(models.Model):
    """What the three tables share: a server-made id, and the refusal to be
    changed or removed on its own."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    objects = _WrittenOnce.as_manager()

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("A plan is written once and is not changed.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError("A plan is not removed on its own: it goes with a deleted trip.")


class EditorialPlan(_PlanRecord):
    """One literary plan, made in one revision of a trip by one model call.

    ``number`` counts the plans of that revision: a replan is the next one and
    names the plan it replaces in ``supersedes``; the earlier plan stays as it
    was. The plan no later plan supersedes is the current one. ``motif`` is
    empty when the plan has none: a motif is never forced. ``exclusions`` holds
    the candidates the plan left out, each with its reason. ``input_hash`` is
    the SHA-256 of what was sent to the model as data, and ``prompt_version``
    the versions of the two prompt files it was sent with.

    ``job_id`` names the job the plan was made for: one job makes one plan,
    and a job delivered twice is answered from the database, without a second
    call. ``model_call_id`` names the call the gateway made (PR-06); one call
    makes at most one plan, which is the second guard.

    ``text_version`` is the version of the manuscript as a whole (ADR-0046):
    the number of unit writes stored for this plan. It is 0 until the first
    write, one more after each, and it is the only field of a plan that
    changes after the plan is made; only the writing of a unit changes it.
    """

    trip = models.ForeignKey("trips.Trip", on_delete=models.CASCADE, related_name="editorial_plans")
    revision = models.ForeignKey(
        "trips.Revision", on_delete=models.CASCADE, related_name="editorial_plans"
    )
    number = models.PositiveSmallIntegerField()
    # The id of the job of the plan; None for a plan made outside a job.
    job_id = models.UUIDField(null=True, unique=True)
    text_version = models.PositiveSmallIntegerField(default=0)
    model_call_id = models.UUIDField()
    title = models.CharField(max_length=TITLE_MAX_LENGTH)
    motif = models.CharField(max_length=MOTIF_MAX_LENGTH, blank=True)
    voice = models.CharField(max_length=19, choices=Voice.choices)
    concept = models.TextField()
    # ``[{"ref": "asset:…", "reason": "…"}]``, as the plan wrote it.
    exclusions = models.JSONField()
    input_mode = models.CharField(max_length=8, choices=InputMode.choices)
    # In manifest mode, what the compact input cut; the records the owners
    # refused and the snapshot left out, in either mode; None when the
    # snapshot was sent complete and nothing was omitted.
    compaction = models.JSONField(null=True)
    input_hash = models.CharField(max_length=HASH_LENGTH)
    prompt_version = models.CharField(max_length=PROMPT_VERSION_MAX_LENGTH)
    # The version of the contract the plan was validated against.
    schema_digest = models.CharField(max_length=HASH_LENGTH)
    # RESTRICT, not PROTECT: a replaced plan stays as long as its successor,
    # and both still leave with a deleted trip (spec/02: DELETE /trips/{id}).
    supersedes = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.RESTRICT, related_name="superseded_by"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(number__gte=1), name="editorial_plan_number_gte_1"
            ),
            models.CheckConstraint(
                condition=models.Q(text_version__gte=0), name="editorial_plan_text_version"
            ),
            models.CheckConstraint(condition=~models.Q(title=""), name="editorial_plan_title"),
            models.CheckConstraint(
                condition=models.Q(voice__in=Voice.values), name="editorial_plan_voice"
            ),
            models.CheckConstraint(
                condition=models.Q(input_mode__in=InputMode.values),
                name="editorial_plan_input_mode",
            ),
            models.CheckConstraint(
                condition=models.Q(input_hash__regex=r"^[0-9a-f]{64}$"),
                name="editorial_plan_input_hash",
            ),
            models.CheckConstraint(
                condition=models.Q(prompt_version__regex=r"^[0-9a-f]{64}\+[0-9a-f]{64}$"),
                name="editorial_plan_prompt_version",
            ),
            models.CheckConstraint(
                condition=models.Q(schema_digest__regex=r"^[0-9a-f]{64}$"),
                name="editorial_plan_schema_digest",
            ),
            models.CheckConstraint(
                condition=db.json_is("exclusions", "array")
                & db.json_is("compaction", "object", "null"),
                name="editorial_plan_json",
            ),
            # Plans of one revision are numbered without a gap, and one call
            # makes one plan.
            models.UniqueConstraint(
                fields=["trip", "revision", "number"], name="editorial_plan_number"
            ),
            models.UniqueConstraint(fields=["model_call_id"], name="editorial_plan_call"),
            # One successor at most: the plans of a revision form a line.
            models.UniqueConstraint(fields=["supersedes"], name="editorial_plan_chain"),
        ]

    def __str__(self) -> str:
        return f"Plan {self.number} of revision {self.revision.number}: {self.title}"


class NarrativeUnit(_PlanRecord):
    """One unit of the order of a plan.

    ``order`` is the place the model gave it; nothing sorts the units after
    that. ``scope_ref`` names what the unit is about. ``source_refs``,
    ``visual_request_refs`` and ``protected_refs`` hold typed references, each
    one the snapshot supplied or the plan itself declared.
    """

    plan = models.ForeignKey(EditorialPlan, on_delete=models.CASCADE, related_name="units")
    order = models.PositiveSmallIntegerField()
    kind = models.CharField(max_length=13, choices=UnitKind.choices)
    scope_ref = models.CharField(max_length=REF_MAX_LENGTH)
    source_refs = models.JSONField()
    visual_request_refs = models.JSONField()
    protected_refs = models.JSONField()
    representation_preference = models.CharField(max_length=12, choices=Representation.choices)
    intent = models.TextField()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(kind__in=UnitKind.values), name="editorial_unit_kind"
            ),
            models.CheckConstraint(
                condition=db.ref_syntax("scope_ref", kinds=UNIT_SCOPE_KINDS),
                name="editorial_unit_scope",
            ),
            models.CheckConstraint(
                condition=db.json_is("source_refs", "array")
                & db.json_has_at_least("source_refs", 1)
                & db.json_is("visual_request_refs", "array")
                & db.json_is("protected_refs", "array"),
                name="editorial_unit_refs",
            ),
            models.CheckConstraint(
                condition=models.Q(representation_preference__in=Representation.values),
                name="editorial_unit_representation",
            ),
            models.CheckConstraint(condition=~models.Q(intent=""), name="editorial_unit_intent"),
            models.UniqueConstraint(fields=["plan", "order"], name="editorial_unit_order"),
        ]
        ordering = ["order"]

    def __str__(self) -> str:
        return f"Unit {self.order} ({self.kind}) of {self.plan}"


class NarrativeText(_PlanRecord):
    """One text spec of a unit: the type and the semantic role of a text
    component, what it is about, the evidence it rests on, the size it is
    written to and what it is for. ``local_id`` is the temporary ID of the
    plan's response, kept because the writing of L5 names the spec by it."""

    unit = models.ForeignKey(NarrativeUnit, on_delete=models.CASCADE, related_name="texts")
    order = models.PositiveSmallIntegerField()
    local_id = models.CharField(max_length=ID_MAX_LENGTH)
    type = models.CharField(max_length=TYPE_MAX_LENGTH)
    role = models.CharField(max_length=ROLE_MAX_LENGTH)
    subject_ref = models.CharField(max_length=REF_MAX_LENGTH)
    scope_ref = models.CharField(max_length=REF_MAX_LENGTH)
    source_refs = models.JSONField()
    word_band = models.CharField(max_length=6, choices=WordBand.choices)
    purpose = models.TextField()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(type__regex=r"^T[0-9]{2}$"), name="editorial_text_type"
            ),
            models.CheckConstraint(
                condition=db.ref_syntax("subject_ref"), name="editorial_text_subject"
            ),
            models.CheckConstraint(
                condition=db.ref_syntax("scope_ref", kinds=TEXT_SCOPE_KINDS),
                name="editorial_text_scope",
            ),
            models.CheckConstraint(
                condition=db.json_is("source_refs", "array")
                & db.json_has_at_least("source_refs", 1),
                name="editorial_text_sources",
            ),
            models.CheckConstraint(
                condition=models.Q(word_band__in=WordBand.values), name="editorial_text_band"
            ),
            models.CheckConstraint(condition=~models.Q(purpose=""), name="editorial_text_purpose"),
            models.UniqueConstraint(fields=["unit", "order"], name="editorial_text_order"),
            models.UniqueConstraint(fields=["unit", "local_id"], name="editorial_text_local_id"),
        ]
        ordering = ["order"]

    def __str__(self) -> str:
        return f"{self.type} {self.role} ({self.word_band}) of unit {self.unit.order}"


# --- The manuscript (PR-17) ------------------------------------------------------


class Manuscript(_PlanRecord):
    """What one model call of the writing of L5 wrote for one unit of a plan.

    One row per call: the text components it made, in the order of the text
    specs of the unit. ``number`` counts the writes of that unit: a later write
    supersedes the earlier one and names it in ``supersedes``; the earlier one
    stays as it was. The write no later write supersedes is the one in force,
    and only while no later plan supersedes the plan of its unit. ``input_hash``
    is the SHA-256 of what was sent to the model as data, and ``prompt_version``
    the versions of the two prompt files it was sent with. ``model_call_id``
    names the call the gateway made: one call makes at most one manuscript,
    which is what makes a repeated delivery harmless.
    """

    unit = models.ForeignKey(NarrativeUnit, on_delete=models.CASCADE, related_name="manuscripts")
    number = models.PositiveSmallIntegerField()
    model_call_id = models.UUIDField()
    input_hash = models.CharField(max_length=HASH_LENGTH)
    prompt_version = models.CharField(max_length=PROMPT_VERSION_MAX_LENGTH)
    # The version of the contract the output was validated against.
    schema_digest = models.CharField(max_length=HASH_LENGTH)
    # RESTRICT, not PROTECT: PROTECT would also refuse the trip itself, as
    # soon as one unit was written twice, and nothing else may remove a
    # manuscript. RESTRICT keeps the earlier write as long as its successor
    # stands, and lets both go with a deleted trip.
    supersedes = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.RESTRICT, related_name="superseded_by"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(number__gte=1), name="editorial_manuscript_number_gte_1"
            ),
            models.CheckConstraint(
                condition=models.Q(input_hash__regex=r"^[0-9a-f]{64}$"),
                name="editorial_manuscript_input_hash",
            ),
            models.CheckConstraint(
                condition=models.Q(prompt_version__regex=r"^[0-9a-f]{64}\+[0-9a-f]{64}$"),
                name="editorial_manuscript_prompt_version",
            ),
            models.CheckConstraint(
                condition=models.Q(schema_digest__regex=r"^[0-9a-f]{64}$"),
                name="editorial_manuscript_schema_digest",
            ),
            # The writes of a unit are numbered without a gap, and one call
            # makes one manuscript.
            models.UniqueConstraint(fields=["unit", "number"], name="editorial_manuscript_number"),
            models.UniqueConstraint(fields=["model_call_id"], name="editorial_manuscript_call"),
            # One successor at most: the writes of a unit form a line.
            models.UniqueConstraint(fields=["supersedes"], name="editorial_manuscript_chain"),
        ]

    def __str__(self) -> str:
        return f"Manuscript {self.number} of unit {self.unit.order}"


class ManuscriptBlock(_PlanRecord):
    """One block of a manuscript: the text component made for one text spec
    of its unit. The text itself is the component's (the catalog owns it); the
    block says which spec it fills, in which place, and what the writing said
    of it: that it is an exact quote, and which visuals it belongs to.

    For an exact quote that was verified, ``quote_start`` and ``quote_end``
    keep where the text lies in the original it was compared with: the first
    place of the text in the answer's, as both are normalised
    (``contracts.quotes.normalize``). From the stored rows a later reader can
    compare the quote with its original again. For a block that is no exact
    quote, both are None.
    """

    manuscript = models.ForeignKey(Manuscript, on_delete=models.CASCADE, related_name="blocks")
    order = models.PositiveSmallIntegerField()
    spec = models.ForeignKey(NarrativeText, on_delete=models.CASCADE, related_name="blocks")
    # RESTRICT, not PROTECT: a component a manuscript cites is not deleted on
    # its own, but PROTECT would refuse the deletion of the trip itself (the
    # trip's revisions lead to its requests and components), and a trip that
    # was deleted must take its manuscript with it (spec/02: ``DELETE
    # /trips/{id}``). The component goes with the manuscript that cites it.
    component = models.ForeignKey(
        "catalog.Component", on_delete=models.RESTRICT, related_name="manuscript_blocks"
    )
    exact_quote = models.BooleanField()
    quote_start = models.PositiveIntegerField(null=True, blank=True)
    quote_end = models.PositiveIntegerField(null=True, blank=True)
    visual_links = models.JSONField()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=db.json_is("visual_links", "array"), name="editorial_block_links"
            ),
            # An exact quote is stored with its place in the original; a
            # place, when there is one, runs forwards.
            models.CheckConstraint(
                condition=~models.Q(exact_quote=True)
                | models.Q(quote_start__isnull=False, quote_end__isnull=False),
                name="editorial_block_quote",
            ),
            models.CheckConstraint(
                condition=models.Q(quote_start__isnull=True)
                | models.Q(quote_end__isnull=True)
                | models.Q(quote_start__lte=models.F("quote_end")),
                name="editorial_block_quote_range",
            ),
            # One place per block, and every text spec filled exactly once.
            models.UniqueConstraint(fields=["manuscript", "order"], name="editorial_block_order"),
            models.UniqueConstraint(fields=["manuscript", "spec"], name="editorial_block_spec"),
        ]
        ordering = ["order"]

    def __str__(self) -> str:
        return f"Block {self.order} ({self.spec.type} {self.spec.role}): {self.spec.local_id}"
