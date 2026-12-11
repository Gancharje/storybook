"""The records of the interview of a trip: the plan of L3 and its result, and
the session that walks it -- what is displayed and what the person answered.

``Plan`` is what L3 made for the interview of a trip -- the versioned plan of
funnels -- and ``Funnel``, ``Stage`` and ``QuestionVariant`` are its result;
``interview.planning`` writes them. Nothing of a plan is evidence: no claim,
no memory and no request is written from it, and what an option would make
sits inside that option until a person chooses it (PR-11). The claims, the
memories and the analyses stay in ``knowledge``: this module reaches their
records only through that app's services.

``Session`` is one per trip: open, stopped or finished, and the counters of
the budget of steps. It is the one record here that changes, and only under
the lock of the trip's row (``interview.services``).

``Interaction`` is one displayed prompt: the funnel, the stage and the variant
it was made from, and exactly what was shown. What was shown does not change
afterwards -- the model refuses, and the database refuses again (migration
``0005``): only whether the prompt still waits for an answer may change.

``Answer`` is what the person answered, written once and never edited, as a
row of evidence is. It is its own receipt: the idempotency key of the command
that stored it is on the row, one key being one command for one trip.

``Extraction`` is one run of L4 (PR-13): the answers it covered, the calls it
made, the counts of what it applied, and the action it proposes -- kept, not
executed (PR-14 reads it). ``interview.l4`` writes it, through the services
of ``knowledge`` for what the trip knows.

``Dispatch`` is one action of one extraction, as the interview took it
(PR-14): which item of the extraction it displays, switches, branches, skips
or answers with an invitation, and what its effect became. ``Invite`` is a
prompt the dispatch displayed of its own -- the invitation to tell a story,
or the short question that clarifies a memory -- and the words that answered
it. ``interview.actions`` writes both, under the lock of the session.

The limits of the text fields are those of the wire contract of L3, so that
nothing that passes the contract is refused by a column. The column lengths
of the versions and of the status are this app's own copies of the shapes the
records share (a SHA-256 in hexadecimal, a model id, a status of at most
eight letters): the rows here are not rows of another app's tables.

Every record names its trip and the revision it was made in.
"""

import uuid

from django.db import models
from django.db.models import Q
from django.utils import timezone

from travelbook.contracts.status import ANSWER_STATUSES
from travelbook.core import db
from travelbook.core.refs import REF_MAX_LENGTH, TRIP_CONTEXT
from travelbook.interview import rules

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
# A SHA-256 in hexadecimal: the versions of a plan, the digest of what was
# shown, the hash of a command; a status of at most eight letters; the longest
# model id. The lengths of this app's own columns.
HEX_LENGTH = 64
HASH_MAX_LENGTH = 64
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
    """The query set of a table that is written once: no update, no bulk
    update -- a plan and its result, and an answer, are never changed."""

    def update(self, **kwargs):
        raise RuntimeError("A record here is written once and is not changed.")

    def bulk_update(self, *args, **kwargs):
        raise RuntimeError("A record here is written once and is not changed.")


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

    A plan of the whole trip is ``kind`` ``root``; the branch an action of the
    interview asked for (PR-14) is ``kind`` ``branch`` and names, in
    ``branched_from``, the plan of the trip it departed from. A branch is
    nobody's plan in force: what is in force, what the page reads and what a
    later plan takes the place of are the plans of the whole trip alone
    (``interview.planning``). The mark is written by ``apply_branch`` alone.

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

    class Kind(models.TextChoices):
        ROOT = "root", "The plan of the whole trip"
        BRANCH = "branch", "A branch an action of the interview asked for"

    input_hash = models.CharField(max_length=HEX_LENGTH, blank=True)
    status = models.CharField(max_length=STATUS_MAX_LENGTH, choices=Status.choices)
    # ``root`` for a plan of the whole trip -- and for a failed attempt on
    # it; a branch -- accepted, or a failed targeted attempt (third round) --
    # is written by the branch's paths alone (``planning.apply_branch``,
    # ``planning.record_failure``).
    kind = models.CharField(max_length=8, choices=Kind.choices, default=Kind.ROOT)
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
    # For a branch: the plan of the trip it departed from -- the plan in force
    # when the branch was applied. A root plan names none.
    branched_from = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.CASCADE, related_name="branches"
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
            models.CheckConstraint(
                condition=Q(kind__in=("root", "branch")), name="interview_plan_kind"
            ),
            # A branch names the plan it departed from; a root plan names
            # none. A failed targeted attempt is stamped as a branch (third
            # round): it names no plan, for its call was never the plan of
            # the trip.
            models.CheckConstraint(
                condition=Q(kind="root", branched_from__isnull=True)
                | Q(kind="branch", branched_from__isnull=False)
                | Q(kind="branch", status="failed", branched_from__isnull=True),
                name="interview_plan_branch",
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


class Session(models.Model):
    """The interview of one trip, and where it stands.

    ``status`` is ``open``, ``stopped`` or ``finished``. ``plan`` is the plan
    the session runs on: the plan in force when a prompt was last displayed.
    ``position`` is how many funnels of the active order of that plan are
    behind the session -- started, or passed over because they show nothing.
    ``funnel`` and ``stage`` name the funnel in progress and the stage that
    comes next in it; both are empty between two funnels. The prompt that
    waits for an answer is the one pending interaction of the session.

    The counters of the budget (spec/01) are changed in one transaction with
    what they count. ``steps_reserved`` is what is reserved for the funnel in
    progress and not shown yet; ``steps_displayed`` counts every prompt shown,
    once, and never gives one back. ``funnels_started`` counts the funnels
    whose first prompt was displayed. ``branches_started`` counts the branches
    reserved and started; ``branch_depth`` is how deep a branch has reached;
    ``extra_steps_started`` counts the steps the branches and the
    clarifications have taken beyond the plan's own; ``clarifications_started``
    counts the clarifications. They are raised and released by the dispatch
    (``interview.actions``, PR-14), under the same lock as the rest.

    ``stopped_at`` and ``resumed_at`` record the last stop and resume.
    ``stop_generation`` advances only on a real stop. Every answer carries
    the generation in which it was given; a covered answer from an older
    generation or given while stopped defeats the extraction's actions,
    without losing the words or the extracted evidence.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trip = models.OneToOneField("trips.Trip", on_delete=models.CASCADE, related_name="interview")

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        STOPPED = "stopped", "Stopped"
        FINISHED = "finished", "Finished"

    status = models.CharField(max_length=8, choices=Status.choices, default=Status.OPEN)
    # The plan goes with its trip; so does the session.
    plan = models.ForeignKey(
        "interview.Plan", null=True, on_delete=models.CASCADE, related_name="sessions"
    )
    position = models.PositiveSmallIntegerField(default=0)
    funnel = models.ForeignKey(
        "interview.Funnel", null=True, on_delete=models.CASCADE, related_name="sessions"
    )
    stage = models.PositiveSmallIntegerField(null=True)
    steps_reserved = models.PositiveIntegerField(default=0)
    steps_displayed = models.PositiveIntegerField(default=0)
    funnels_started = models.PositiveSmallIntegerField(default=0)
    branches_started = models.PositiveSmallIntegerField(default=0)
    branch_depth = models.PositiveSmallIntegerField(default=0)
    extra_steps_started = models.PositiveSmallIntegerField(default=0)
    clarifications_started = models.PositiveSmallIntegerField(default=0)
    stopped_at = models.DateTimeField(null=True, blank=True)
    resumed_at = models.DateTimeField(null=True, blank=True)
    stop_generation = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            # The values, not ``Status``: a nested class is not in scope in ``Meta``.
            models.CheckConstraint(
                condition=Q(status__in=("open", "stopped", "finished")),
                name="interview_session_status",
            ),
            models.CheckConstraint(
                condition=Q(stage__isnull=True) | Q(stage__gte=1, stage__lte=rules.STAGES),
                name="interview_session_stage",
            ),
            # A funnel is in progress exactly when a stage is next in it.
            models.CheckConstraint(
                condition=Q(funnel__isnull=True, stage__isnull=True)
                | Q(funnel__isnull=False, stage__isnull=False),
                name="interview_session_funnel",
            ),
        ]
        indexes = [
            # The sessions a plan has: the plan goes with its trip, never alone.
            models.Index(fields=["plan"], name="interview_session_plan"),
        ]

    def __str__(self) -> str:
        return f"Interview of {self.trip} ({self.status})"


class Interaction(Stamped):
    """One displayed prompt.

    ``funnel``, ``stage`` and ``variant`` are what it was made from. ``shown``
    is exactly what the screen was given. ``digest`` is the SHA-256 of that
    document without its own version, and ``question_version`` is that digest
    as a positive whole number: what an answer must name to be an answer to
    this prompt and to no other. ``after`` is the answer after which the
    prompt was displayed -- what that answer's ``next`` was --, and empty when
    ``interaction`` displayed it.

    ``pending`` says whether the prompt still waits for its answer. A session
    has at most one pending prompt (the database refuses a second), and that
    one is the current interaction. It stays pending through a stop and is
    answered after the resume; under another plan it is stale for good.
    ``answered_at`` is when its answer was written, and is written once, as
    the prompt stops waiting; it stays empty for a prompt that was passed
    over -- one that went stale -- and for one that waits still.

    Written at the display. The changes a row takes are ``pending`` and, once
    and with it, ``answered_at``: the model refuses any other, and the
    database refuses again.
    """

    session = models.ForeignKey(
        "interview.Session", on_delete=models.CASCADE, related_name="interactions"
    )
    funnel = models.ForeignKey(
        "interview.Funnel", on_delete=models.CASCADE, related_name="interactions"
    )
    stage = models.ForeignKey(
        "interview.Stage", on_delete=models.CASCADE, related_name="interactions"
    )
    variant = models.ForeignKey(
        "interview.QuestionVariant", on_delete=models.CASCADE, related_name="interactions"
    )
    question_version = models.PositiveBigIntegerField()
    digest = models.CharField(max_length=HASH_MAX_LENGTH)
    shown = models.JSONField()
    shown_at = models.DateTimeField(default=timezone.now)
    answered_at = models.DateTimeField(null=True, blank=True)
    after = models.ForeignKey(
        "interview.Answer", null=True, on_delete=models.CASCADE, related_name="led_to"
    )
    pending = models.BooleanField(default=True)

    # What may be written to a row that exists: whether it is still pending,
    # alone (a prompt that went stale) or with the moment it was answered.
    _CHANGEABLE = frozenset({"pending"})
    _ANSWERED = frozenset({"pending", "answered_at"})

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(question_version__gte=1), name="interview_prompt_version"
            ),
            models.CheckConstraint(condition=Q(digest__regex=_HEX), name="interview_prompt_digest"),
            models.CheckConstraint(
                condition=db.json_is("shown", "object"), name="interview_prompt_shown"
            ),
            # One answer leads to one prompt, and one prompt waits at a time.
            models.UniqueConstraint(fields=["after"], name="interview_prompt_after_once"),
            models.UniqueConstraint(
                fields=["session"], condition=Q(pending=True), name="interview_prompt_pending_once"
            ),
            # A prompt that waits was not answered.
            models.CheckConstraint(
                condition=Q(pending=False) | Q(answered_at__isnull=True),
                name="interview_prompt_waiting_unanswered",
            ),
        ]
        indexes = [
            models.Index(fields=["funnel"], name="interview_prompt_funnel"),
        ]

    def __str__(self) -> str:
        return f"Stage {self.stage.stage} of {self.funnel}, shown {self.shown_at:%Y-%m-%d %H:%M}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            fields = kwargs.get("update_fields")
            # Only whether the prompt is still pending is written -- and once,
            # as it stops waiting, when it was answered; nothing else.
            if fields is None or set(fields) not in (self._CHANGEABLE, self._ANSWERED):
                raise RuntimeError("What was shown does not change; only whether it is pending.")
            if set(fields) == self._ANSWERED and (self.pending or self.answered_at is None):
                raise RuntimeError("A prompt is answered as it stops waiting, and only once.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError("A prompt that was shown is not removed on its own.")


class Answer(Stamped):
    """One answer of the person: to a question, or a story given freely.

    A question names the interaction it answers (``interaction``); a story
    names none and holds its words in ``text``, as they were typed. ``status``
    is ``answered``, or one of the ways of not answering: a way sent on its own
    (``skip`` and the others), or an option that states nothing, which keeps
    its id in ``option_ids``. A status that is not ``answered`` carries no
    photo and no words, and makes no claim and no request. A photo chosen on
    the leading-photo stage is ``hero_ref``, a reference to a real photo of
    the trip: the hero of what the funnel is about, never a favorite and never
    a claim. A photo chosen on any other stage -- or on a context-only frame
    -- is ``context_ref``: a context choice, never the hero.

    ``idempotency_key`` and ``request_hash`` make the row the receipt of its
    command: sent again under the key with the same body, the first result is
    answered again; with another body, 409.

    Written once. The model refuses to change a row, the query set refuses an
    update, and a trigger of the database refuses every ``UPDATE`` and any
    ``DELETE`` of a row whose trip still exists. A correction is a separate
    editorial operation (PR-15), never another answer or a change of this one.
    """

    class Kind(models.TextChoices):
        QUESTION = "question", "Answer to a question"
        STORY = "story", "A story given freely"

    session = models.ForeignKey(
        "interview.Session", on_delete=models.CASCADE, related_name="answers"
    )
    interaction = models.ForeignKey(
        "interview.Interaction", null=True, on_delete=models.CASCADE, related_name="answer"
    )
    kind = models.CharField(max_length=8, choices=Kind.choices)
    status = models.CharField(
        max_length=14, choices=[(status, status) for status in ANSWER_STATUSES]
    )
    option_ids = models.JSONField()
    # Empty means "no photo was chosen".
    hero_ref = models.CharField(max_length=REF_MAX_LENGTH, blank=True)
    # A photo chosen for the context, on a stage that asks something or on a
    # context-only frame; empty means none was chosen. Never the hero.
    context_ref = models.CharField(max_length=REF_MAX_LENGTH, blank=True)
    # Empty means "no text was given".
    text = models.TextField(blank=True)
    # A story may say what it is about; empty when it does not.
    topic_ref = models.CharField(max_length=REF_MAX_LENGTH, blank=True)
    memory_ref = models.CharField(max_length=REF_MAX_LENGTH, blank=True)
    # Whether the words were given while the interview was stopped: written
    # where they were stored (``services.story`` holds the lock and reads the
    # session as it is at that moment), never guessed from moments afterwards.
    # The dispatch of what the extraction of such words proposes is refused
    # (PR-14); a question cannot be answered while stopped, so the mark is
    # False for every answer to a prompt.
    given_while_stopped = models.BooleanField(default=False)
    # Captured with the answer, under the same lock as the session.
    stop_generation = models.PositiveIntegerField(default=0)
    idempotency_key = models.CharField(max_length=rules.KEY_MAX_LENGTH)
    request_hash = models.CharField(max_length=HASH_MAX_LENGTH)

    objects = _AppendOnly.as_manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["trip", "idempotency_key"], name="interview_answer_key_once"
            ),
            # One prompt, one answer.
            models.UniqueConstraint(fields=["interaction"], name="interview_answer_once"),
            # The values, not ``Kind``: a nested class is not in scope in ``Meta``.
            models.CheckConstraint(
                condition=Q(kind__in=("question", "story")), name="interview_answer_kind"
            ),
            models.CheckConstraint(
                condition=Q(status__in=ANSWER_STATUSES), name="interview_answer_status"
            ),
            models.CheckConstraint(
                condition=db.json_is("option_ids", "array"), name="interview_answer_options"
            ),
            models.CheckConstraint(
                condition=Q(hero_ref="") | db.ref_syntax("hero_ref", kinds=("asset",)),
                name="interview_answer_hero",
            ),
            models.CheckConstraint(
                condition=Q(context_ref="") | db.ref_syntax("context_ref", kinds=("asset",)),
                name="interview_answer_context",
            ),
            models.CheckConstraint(
                condition=Q(topic_ref="") | db.ref_syntax("topic_ref", kinds=("topic",)),
                name="interview_answer_topic",
            ),
            models.CheckConstraint(
                condition=Q(memory_ref="") | db.ref_syntax("memory_ref", kinds=("memory",)),
                name="interview_answer_memory",
            ),
            models.CheckConstraint(
                condition=Q(idempotency_key__regex=rules.KEY_SYNTAX), name="interview_answer_key"
            ),
            models.CheckConstraint(
                condition=Q(request_hash__regex=_HEX), name="interview_answer_hash"
            ),
            # A story is words and names no question; an answer to a question
            # names it, and carries no photo of either kind.
            models.CheckConstraint(
                condition=(
                    Q(
                        kind="story",
                        interaction__isnull=True,
                        status="answered",
                        hero_ref="",
                        context_ref="",
                    )
                    & ~Q(text="")
                    & ~db.json_has_at_least("option_ids", 1)
                    | Q(kind="question", interaction__isnull=False)
                ),
                name="interview_answer_shape",
            ),
            # One photo in one answer: the hero of the funnel, or the context
            # choice, never both.
            models.CheckConstraint(
                condition=Q(hero_ref="") | Q(context_ref=""),
                name="interview_answer_one_photo",
            ),
            # A status that is not ``answered`` carries no photo and no words
            # (the option that states nothing keeps its id).
            models.CheckConstraint(
                condition=Q(status="answered") | (Q(hero_ref="") & Q(text="") & Q(context_ref="")),
                name="interview_answer_nothing_else",
            ),
        ]
        indexes = [
            models.Index(fields=["session"], name="interview_answer_session"),
        ]

    def __str__(self) -> str:
        return f"{self.kind} {self.status} ({self.created_at:%Y-%m-%d %H:%M})"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("An answer is written once and is not changed.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError("An answer is not removed on its own: it goes with a deleted trip.")

    def original(self) -> str | None:
        """What the person gave with this answer, as a text: the words as
        typed; for a choice among options, the label of each option chosen, as
        it was shown. None when the answer holds neither -- a photo chosen on
        its own, or a way of not answering."""
        if self.text:
            return self.text
        shown = self.interaction.shown if self.interaction_id else {}
        labels = [
            option["label"]
            for option in shown.get("options", ())
            if option["id"] in self.option_ids
        ]
        return "\n".join(labels) or None


# --- The extraction of a boundary (PR-13) ---------------------------------------

EXTRACTION_STATUS_MAX_LENGTH = 8


class Extraction(Stamped):
    """One run of L4 at a boundary of the interview: what it covered, what it
    asked, what it made, and what it proposes next.

    A run covers every answer of the trip that no applied extraction lists
    (``answer_refs``, canonical references of ``Answer`` rows of this app). It
    is known by the hash of those references -- ``input_hash`` -- together
    with the versions it was made under (the prompt, and the configuration of
    the contract, the catalog and the model): the database allows one applied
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
    database refuses again (migration ``0012``). A failed attempt is a row of
    its own with ``failure`` saying why in words that are safe to show: a
    refused answer with its problems and the attempt that was refused, a group
    that fits no call with its code alone. What was sent stands in
    ``input_hash`` with the calls that sent it -- the chunk an earlier attempt
    paid for included; a group refused before anything was sent carries no
    call, and its ``input_hash`` is the identity of the group, which the run
    reads to find the refusal again. An extraction leaves with its trip.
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
                name="interview_extraction_applied",
            ),
            models.CheckConstraint(
                condition=Q(status__in=("applied", "failed")), name="interview_extraction_status"
            ),
            models.CheckConstraint(condition=~Q(model_id=""), name="interview_extraction_model"),
            models.CheckConstraint(
                condition=Q(prompt_version__regex=_HEX)
                & Q(config_version__regex=_HEX)
                & (Q(input_hash="") | Q(input_hash__regex=_HEX)),
                name="interview_extraction_hashes",
            ),
            models.CheckConstraint(
                condition=db.json_is("answer_refs", "array")
                & db.json_is("model_call_ids", "array")
                & db.json_is("counts", "object")
                & db.json_is("action", "object", "null")
                & db.json_is("fallback_actions", "array")
                & db.json_is("failure", "object", "null"),
                name="interview_extraction_json",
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
                name="interview_extraction_shape",
            ),
        ]
        indexes = [
            models.Index(
                fields=["trip", "status", "-created_at"], name="interview_extraction_latest"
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


# --- The dispatch of an extraction (PR-14) ----------------------------------

DISPATCH_KIND_MAX_LENGTH = 16
DISPATCH_STATE_MAX_LENGTH = 8


class Dispatch(Stamped):
    """One action of one extraction, as the interview took it (PR-14).

    The actions of L4 are finite, and each extraction proposes one, with the
    fallbacks to take instead when the first is not allowed here. A dispatch
    is the interview's row about them: which extraction it read (``extraction``,
    one row for it -- the interview takes an extraction once, whatever asks
    again), which of the items it took (``position``; None when none was
    allowed and the walk goes on as the plan has it), and the item itself
    (``action``), with ``kind`` its type and ``target_ref`` the target as the
    action named it.

    ``state`` says what the item's effect is: ``waiting`` while an effect has
    still to be taken (an invitation not yet displayed, a branch whose
    targeted call is on its way) and ``done`` once it has been taken or has
    been given up for good. ``invalidated`` says a stop took the effect away:
    an invitation that never was displayed, a branch that will never start.

    A branch carries its ``funnel`` (the funnel its targeted call planned,
    once it is there), its ``depth`` and the steps it took from the extra
    budget (``extra``), and the ``job`` it asked for. The exact unstarted root
    it replaces is ``replaced_funnel``, not a name shared by later plans.
    A skip of a stage names
    the stage it passed over (``stage``). ``refusals`` keeps why each item was
    refused -- the trace of what the interview did with what the extraction
    proposed.

    Written when the dispatch takes the extraction; changed afterwards only in
    the fields its state machine moves, under the lock of the trip and of the
    session, as the session itself is.
    """

    class Kind(models.TextChoices):
        CONTINUE_FUNNEL = "continue_funnel", "Continue the funnel"
        SKIP_STAGE = "skip_stage", "Skip a stage"
        INVITE_STORY = "invite_story", "Invite a story"
        CLARIFY_MEMORY = "clarify_memory", "Clarify a memory"
        SWITCH_FUNNEL = "switch_funnel", "Switch to a funnel"
        CREATE_FUNNEL = "create_funnel", "Create a branch"
        CLOSE_TOPIC = "close_topic", "Close the topic"
        FINISH_INTERVIEW = "finish_interview", "Finish the interview"

    class State(models.TextChoices):
        WAITING = "waiting", "Its effect is still to be taken"
        DONE = "done", "Its effect was taken or given up"

    session = models.ForeignKey(
        "interview.Session", on_delete=models.CASCADE, related_name="dispatches"
    )
    extraction = models.ForeignKey(
        "interview.Extraction", on_delete=models.CASCADE, related_name="dispatches"
    )
    position = models.PositiveSmallIntegerField(null=True, blank=True)
    kind = models.CharField(max_length=DISPATCH_KIND_MAX_LENGTH, choices=Kind.choices)
    action = models.JSONField()
    target_ref = models.CharField(max_length=REF_MAX_LENGTH, blank=True)
    state = models.CharField(max_length=DISPATCH_STATE_MAX_LENGTH, choices=State.choices)
    invalidated = models.BooleanField(default=False)
    stage = models.PositiveSmallIntegerField(null=True, blank=True)
    funnel = models.ForeignKey(
        "interview.Funnel",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="dispatches",
    )
    replaced_funnel = models.ForeignKey(
        "interview.Funnel",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="replacement_dispatches",
    )
    depth = models.PositiveSmallIntegerField(default=0)
    extra = models.PositiveSmallIntegerField(default=0)
    job = models.ForeignKey(
        "jobs.Job", null=True, blank=True, on_delete=models.SET_NULL, related_name="dispatches"
    )
    refusals = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            # One dispatch for one extraction: the interview takes it once.
            models.UniqueConstraint(fields=["extraction"], name="interview_dispatch_once"),
            # The values, not ``Kind``: a nested class is not in scope in ``Meta``.
            models.CheckConstraint(
                condition=Q(
                    kind__in=(
                        "continue_funnel",
                        "skip_stage",
                        "invite_story",
                        "clarify_memory",
                        "switch_funnel",
                        "create_funnel",
                        "close_topic",
                        "finish_interview",
                    )
                ),
                name="interview_dispatch_kind",
            ),
            models.CheckConstraint(
                condition=Q(state__in=("waiting", "done")), name="interview_dispatch_state"
            ),
            models.CheckConstraint(
                condition=db.json_is("action", "object") & db.json_is("refusals", "array"),
                name="interview_dispatch_json",
            ),
        ]
        indexes = [
            models.Index(fields=["session", "state"], name="interview_dispatch_turn"),
        ]

    def __str__(self) -> str:
        return f"{self.kind} of {self.extraction_id} ({self.state})"


class Invite(Stamped):
    """A prompt the dispatch displayed of its own (PR-14): the invitation to
    tell a story, or the short question that clarifies a memory.

    It is a prompt like an interaction is: exactly what was shown is on the
    row (``shown``, with its ``digest`` and its ``question_version``), it is
    displayed once, and it counts once (spec/01: every displayed prompt and
    separately initiated invitation counts once). It is answered with words,
    as the person's own text always is: only a command naming this prompt
    and version can become its ``answer``. It remains current until answered
    or invalidated through the dispatch, without a second display charge.

    Written once. The changes a row takes are ``answer`` and, with it and
    once, ``answered_at``; the model refuses any other.
    """

    session = models.ForeignKey(
        "interview.Session", on_delete=models.CASCADE, related_name="invites"
    )
    dispatch = models.OneToOneField(
        "interview.Dispatch", on_delete=models.CASCADE, related_name="invite"
    )
    kind = models.CharField(
        max_length=DISPATCH_KIND_MAX_LENGTH,
        choices=[(kind, kind) for kind in Dispatch.Kind.values],
    )
    question = models.TextField()
    digest = models.CharField(max_length=HASH_MAX_LENGTH)
    question_version = models.PositiveBigIntegerField()
    shown = models.JSONField()
    answer = models.ForeignKey(
        "interview.Answer", null=True, blank=True, on_delete=models.SET_NULL, related_name="invites"
    )
    answered_at = models.DateTimeField(null=True, blank=True)

    _ANSWERED = frozenset({"answer", "answered_at"})

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(question_version__gte=1), name="interview_invite_version"
            ),
            models.CheckConstraint(condition=Q(digest__regex=_HEX), name="interview_invite_digest"),
            models.CheckConstraint(
                condition=db.json_is("shown", "object"), name="interview_invite_shown"
            ),
            models.CheckConstraint(
                condition=Q(kind__in=("invite_story", "clarify_memory")),
                name="interview_invite_kind",
            ),
            # The words came, and with them the moment, or neither did.
            models.CheckConstraint(
                condition=Q(answer__isnull=True, answered_at__isnull=True)
                | Q(answer__isnull=False, answered_at__isnull=False),
                name="interview_invite_answered",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.kind} ({self.answered_at or 'shown'})"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            fields = kwargs.get("update_fields")
            if fields is None or set(fields) != self._ANSWERED:
                raise RuntimeError("What was shown does not change; only its answer is written.")
            if self.answer_id is None or self.answered_at is None:
                raise RuntimeError("An invite is answered as its story is written, and only once.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError("A prompt that was shown is not removed on its own.")

    @classmethod
    def pending_for(cls, session):
        """Displayed, unanswered and not invalidated, under the session lock."""
        return cls.objects.filter(
            session_id=session.pk, answer__isnull=True, dispatch__invalidated=False
        )

    @classmethod
    def invalidate_pending(cls, session, code, *, include_waiting=False):
        """Keep the immutable screens; invalidate their dispatches, not their words.

        Called with the trip and session locked. Displayed steps are never refunded.
        """
        pending = Q(invite__isnull=False, invite__answer__isnull=True)
        if include_waiting:
            pending |= Q(state=Dispatch.State.WAITING)
        for holder in Dispatch.objects.filter(
            pending,
            session=session,
            invalidated=False,
            kind__in=(Dispatch.Kind.INVITE_STORY, Dispatch.Kind.CLARIFY_MEMORY),
        ):
            holder.invalidated = True
            holder.state = Dispatch.State.DONE
            holder.refusals = [
                *holder.refusals,
                {"index": holder.position, "type": holder.kind, "code": code},
            ]
            holder.save(update_fields=["invalidated", "state", "refusals", "updated_at"])
