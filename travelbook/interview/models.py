"""The records of the plan of the interview, and nothing else yet.

``Plan`` is what L3 made for the interview of a trip -- the versioned plan of
funnels -- and ``Funnel``, ``Stage`` and ``QuestionVariant`` are its result;
``interview.planning`` writes them. Nothing of a plan is evidence: no claim,
no memory and no request is written from it, and what an option would make
sits inside that option until a person chooses it (PR-11). The claims, the
memories and the analyses stay in ``knowledge``: this module reaches their
records only through that app's services.

The limits of the text fields are those of the wire contract of L3, so that
nothing that passes the contract is refused by a column. The column lengths
of the versions and of the status are this app's own copies of the shapes the
records share (a SHA-256 in hexadecimal, a model id, a status of at most
eight letters): the rows here are not rows of another app's tables.
"""

import uuid

from django.db import models
from django.db.models import Q

from travelbook.core import db
from travelbook.core.refs import REF_MAX_LENGTH, TRIP_CONTEXT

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
# A SHA-256 in hexadecimal; a status of at most eight letters; the longest
# model id. The lengths of this app's own columns.
HEX_LENGTH = 64
_HEX = r"^[0-9a-f]{64}$"
STATUS_MAX_LENGTH = 8
MODEL_ID_MAX_LENGTH = 200


class Stamped(models.Model):
    """What every record of a trip has: its trip, its revision, its moment.
    Reached from a trip as ``trip.<record>_set``."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trip = models.ForeignKey("trips.Trip", on_delete=models.CASCADE)
    revision = models.ForeignKey("trips.Revision", on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True


class _AppendOnly(models.QuerySet):
    """The query set of a written-once table: no update, no bulk update."""

    def update(self, **kwargs):
        raise RuntimeError("A record of the plan is written once and is not changed.")

    def bulk_update(self, *args, **kwargs):
        raise RuntimeError("A record of the plan is written once and is not changed.")


class Plan(Stamped):
    """One attempt of L3 for a trip: the plan of the interview, accepted, or
    failed with the reason.

    A plan is versioned as a grouping is. It is known by the hash of its
    input -- the topics in force with their photos, and the scope and the
    language of the call -- and by the versions it was made under: the
    prompt, and the configuration of the contract, the catalog, the rules of
    the host and the model. The database allows one accepted plan for each of
    these together. The plan in force is the accepted one whose input is what
    the trip holds now, under the versions in force (``interview.planning``):
    a second run for the same input finds it, calls nothing and stores
    nothing, and a plan made for other photos or another grouping is out of
    force from then on, without a row being changed. ``supersedes`` names the
    plan that was in force before this one took its place.

    ``active_order`` and ``backlog_order`` are the two orders of the model, as
    lists of the local IDs of the displayed funnels: what the interview shows
    first, and what it may show when budget is left. The trip context stands
    in neither. ``model_call_ids`` names the calls the plan took.

    Nothing of a plan is evidence. The drafts of an option are kept inside
    that option (``QuestionVariant.options``) and nowhere else; a claim, a
    memory or a request is written only when a person chooses the option
    (PR-11).

    A row is written once and never changed: the model refuses, and the
    database refuses again (migration ``0002``). A failed attempt is a row of
    its own with ``failure`` saying why in words that are safe to show; its
    ``input_hash`` and its calls are empty when nothing was sent. A plan
    leaves with its trip, and with the plan it replaced.
    """

    class Status(models.TextChoices):
        ACCEPTED = "accepted", "Accepted"
        FAILED = "failed", "Failed"

    input_hash = models.CharField(max_length=HEX_LENGTH, blank=True)
    status = models.CharField(max_length=STATUS_MAX_LENGTH, choices=Status.choices)
    model_call_ids = models.JSONField(default=list)
    model_id = models.CharField(max_length=MODEL_ID_MAX_LENGTH)
    prompt_version = models.CharField(max_length=HEX_LENGTH)
    config_version = models.CharField(max_length=HEX_LENGTH)
    active_order = models.JSONField(default=list)
    backlog_order = models.JSONField(default=list)
    # The number of accepted plans of this identity (the input and the
    # versions) that were written before this one: 0 for the first, and one
    # more for every replacement that took its place because it went out of
    # force. The identity itself is never changed, and a replacement is a new
    # row -- a plan is written once.
    replacement = models.PositiveSmallIntegerField(default=0)
    # What the input was sent as (spec/07: nothing is silently truncated):
    # how far the rungs of the compaction went -- 0 when the message fitted
    # whole -- and the three sizes in bytes, what the input was whole, what
    # was sent, and the budget of one call. None for a failed attempt and
    # for a plan that answered instead of being written.
    compaction = models.JSONField(null=True, blank=True)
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
                fields=[
                    "trip",
                    "input_hash",
                    "prompt_version",
                    "config_version",
                    "replacement",
                ],
                # The value, not ``Status``: a nested class is not in scope in ``Meta``.
                condition=Q(status="accepted"),
                name="interview_plan_accepted",
            ),
            models.CheckConstraint(
                condition=Q(status__in=("accepted", "failed")), name="interview_plan_status"
            ),
            models.CheckConstraint(condition=~Q(model_id=""), name="interview_plan_model"),
            models.CheckConstraint(
                condition=Q(prompt_version__regex=_HEX)
                & Q(config_version__regex=_HEX)
                & (Q(input_hash="") | Q(input_hash__regex=_HEX)),
                name="interview_plan_hashes",
            ),
            models.CheckConstraint(
                condition=db.json_is("model_call_ids", "array")
                & db.json_is("active_order", "array")
                & db.json_is("backlog_order", "array")
                & db.json_is("failure", "object", "null"),
                name="interview_plan_json",
            ),
            models.CheckConstraint(
                condition=Q(
                    status="accepted",
                    failure__isnull=True,
                )
                & ~Q(input_hash="")
                & db.json_has_at_least("model_call_ids", 1)
                | Q(status="failed", failure__isnull=False),
                name="interview_plan_shape",
            ),
        ]
        indexes = [
            models.Index(fields=["trip", "status", "-created_at"], name="interview_plan_latest"),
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

    A row is written once and never changed: the model refuses, and the
    database refuses again (migration ``0002``). A funnel leaves with its
    plan, and with the trip.
    """

    plan = models.ForeignKey("interview.Plan", on_delete=models.CASCADE, related_name="funnels")
    local_id = models.CharField(max_length=PLAN_LOCAL_ID_MAX_LENGTH)
    scope_kind = models.CharField(max_length=6, choices=[(kind, kind) for kind in SCOPE_KINDS])
    scope_ref = models.CharField(max_length=REF_MAX_LENGTH)
    title = models.CharField(max_length=FUNNEL_TITLE_MAX_LENGTH)
    information_goal = models.CharField(max_length=INFORMATION_GOAL_MAX_LENGTH)
    # Where the funnel stood in the output: the order it is listed in.
    position = models.PositiveSmallIntegerField()

    objects = _AppendOnly.as_manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["plan", "local_id"], name="interview_funnel_local"),
            models.CheckConstraint(
                condition=Q(local_id__regex=rf"^{_LOCAL}$"), name="interview_funnel_local_id"
            ),
            models.CheckConstraint(
                condition=Q(scope_kind__in=SCOPE_KINDS)
                & (
                    Q(scope_kind="topic", scope_ref__regex=rf"^(topic):{_LOCAL}$")
                    | Q(scope_kind="memory", scope_ref__regex=rf"^(memory):{_LOCAL}$")
                    | Q(scope_kind="trip", scope_ref=TRIP_SCOPE)
                ),
                name="interview_funnel_scope",
            ),
            models.CheckConstraint(
                condition=~Q(title="") & ~Q(information_goal=""), name="interview_funnel_text"
            ),
        ]
        indexes = [
            models.Index(fields=["plan", "position"], name="interview_funnel_order"),
        ]

    def __str__(self) -> str:
        return self.title

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("A funnel of a plan is written once and is not changed.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError(
            "A funnel is not removed on its own: it goes with its plan or a deleted trip."
        )


class Stage(Stamped):
    """One stage of a funnel, 1 to 4, each once. ``question`` is the question
    of the default variant of the stage; empty when the default has none (a
    stage that does not apply asks nothing). The variants of the stage are
    its ``variants``, in the order of the output.

    A row is written once and never changed: the model refuses, and the
    database refuses again (migration ``0002``). A stage leaves with its
    funnel, and with the trip.
    """

    funnel = models.ForeignKey("interview.Funnel", on_delete=models.CASCADE, related_name="stages")
    stage = models.PositiveSmallIntegerField()
    question = models.TextField(blank=True)

    objects = _AppendOnly.as_manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["funnel", "stage"], name="interview_stage_once"),
            models.CheckConstraint(
                condition=Q(stage__gte=1, stage__lte=STAGES), name="interview_stage_number"
            ),
        ]

    def __str__(self) -> str:
        return f"Stage {self.stage} of {self.funnel}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("A stage of a funnel is written once and is not changed.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError(
            "A stage is not removed on its own: it goes with its funnel or a deleted trip."
        )


class QuestionVariant(Stamped):
    """One variant of the question of a stage.

    The variant without a guard is the default of its stage; any other guards
    on option IDs (``guard_option_ids``) of strictly earlier stages of the same
    funnel, and the first variant whose guard is satisfied is the one asked
    (``interview.planning.variant_for``). ``local_id`` is the model's own ID of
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

    A row is written once and never changed: the model refuses, and the
    database refuses again (migration ``0002``). A variant leaves with its
    funnel, and with the trip.
    """

    funnel = models.ForeignKey(
        "interview.Funnel", on_delete=models.CASCADE, related_name="all_variants"
    )
    stage = models.ForeignKey("interview.Stage", on_delete=models.CASCADE, related_name="variants")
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

    objects = _AppendOnly.as_manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["funnel", "local_id"], name="interview_variant_once"),
            models.CheckConstraint(
                condition=Q(local_id__regex=rf"^{_LOCAL}$"), name="interview_variant_local_id"
            ),
            models.CheckConstraint(
                condition=Q(kind__in=VARIANT_KINDS), name="interview_variant_kind"
            ),
            models.CheckConstraint(
                condition=db.json_is("guard_option_ids", "array")
                & db.json_is("options", "array")
                & db.json_is("photo_ids", "array"),
                name="interview_variant_json",
            ),
            models.CheckConstraint(
                condition=Q(next_stage__isnull=True) | Q(next_stage__gte=2, next_stage__lte=STAGES),
                name="interview_variant_next",
            ),
        ]
        indexes = [
            models.Index(fields=["stage", "position"], name="interview_variant_order"),
        ]

    def __str__(self) -> str:
        return f"{self.kind} {self.local_id} (stage {self.stage.stage})"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("A variant of a stage is written once and is not changed.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError(
            "A variant is not removed on its own: it goes with its funnel or a deleted trip."
        )
