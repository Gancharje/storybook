"""The records of the interview of a trip: its session, what it displayed and
what the person answered.

``Session`` is one per trip: open, stopped or finished, and the counters of
the budget of steps. It is the one record here that changes, and only under
the lock of the trip's row (``interview.services``).

``Interaction`` is one displayed prompt: the funnel, the stage and the variant
it was made from, and exactly what was shown. What was shown does not change
afterwards -- the model refuses, and the database refuses again (migration
``0001``): only whether the prompt still waits for an answer may change.

``Answer`` is what the person answered, written once and never edited, as a
row of evidence is. It is its own receipt: the idempotency key of the command
that stored it is on the row, one key being one command for one trip.

Every record names its trip and the revision it was made in.
"""

import uuid

from django.db import models
from django.db.models import Q
from django.utils import timezone

from travelbook.contracts.status import ANSWER_STATUSES
from travelbook.core import db
from travelbook.core.refs import REF_MAX_LENGTH
from travelbook.interview import rules

# A SHA-256 in hexadecimal: the digest of what was shown, the hash of a command.
HASH_MAX_LENGTH = 64
_HEX = r"^[0-9a-f]{64}$"


class _OfTrip(models.Model):
    """What the records of a session have: their trip, their revision, their
    moment. Reached from a trip as ``trip.answer_set`` and ``trip.interaction_set``."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trip = models.ForeignKey("trips.Trip", on_delete=models.CASCADE)
    revision = models.ForeignKey("trips.Revision", on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True


class _AppendOnly(models.QuerySet):
    """The query set of a table that is written once: no update, no bulk update."""

    def update(self, **kwargs):
        raise RuntimeError("An answer is written once and is not changed.")

    def bulk_update(self, *args, **kwargs):
        raise RuntimeError("An answer is written once and is not changed.")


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
    whose first prompt was displayed. The counters of branches, depth, extra
    steps and clarifications exist and are checked; nothing raises them before
    the branches of PR-14.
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
        "knowledge.Plan", null=True, on_delete=models.CASCADE, related_name="sessions"
    )
    position = models.PositiveSmallIntegerField(default=0)
    funnel = models.ForeignKey(
        "knowledge.Funnel", null=True, on_delete=models.CASCADE, related_name="sessions"
    )
    stage = models.PositiveSmallIntegerField(null=True)
    steps_reserved = models.PositiveIntegerField(default=0)
    steps_displayed = models.PositiveIntegerField(default=0)
    funnels_started = models.PositiveSmallIntegerField(default=0)
    branches_started = models.PositiveSmallIntegerField(default=0)
    branch_depth = models.PositiveSmallIntegerField(default=0)
    extra_steps_started = models.PositiveSmallIntegerField(default=0)
    clarifications_started = models.PositiveSmallIntegerField(default=0)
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


class Interaction(_OfTrip):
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
        "knowledge.Funnel", on_delete=models.CASCADE, related_name="interactions"
    )
    stage = models.ForeignKey(
        "knowledge.Stage", on_delete=models.CASCADE, related_name="interactions"
    )
    variant = models.ForeignKey(
        "knowledge.Variant", on_delete=models.CASCADE, related_name="interactions"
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


class Answer(_OfTrip):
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
    ``DELETE`` of a row whose trip still exists. A correction is a new answer
    (PR-13), never a change of this one.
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
