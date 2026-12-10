"""The budget of the interview (``interview.services``).

A visual funnel reserves its four steps when it starts, in the transaction
that shows its first prompt. A step is charged when its prompt is displayed,
and steps reserved for stages that are never shown are released.
``max_system_steps`` of the revision bounds the reserved plus the displayed
steps; the counters are read and written under the lock of the trip, so two
funnels started at the same moment cannot exceed the cap. When the budget does
not admit the next funnel the interview finishes with what it has. A story
never counts.

Where a test needs a trip that has already spent steps, it sets the counter of
the session directly (``steps_displayed``): the steps of funnels answered
before, which this pull request does not otherwise reach with fewer than ten
funnels.

The photos are real uploads and the plans are made through ``planning.apply``
from synthetic outputs. No model is called.
"""

from __future__ import annotations

import threading
import uuid

import pytest
from django.db import connection, transaction
from django.test import override_settings

from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.l3 import MODEL as L3_MODEL
from tests.l3 import answer as l3_answer
from tests.l3 import move_on, visual
from tests.test_interview_kit import (
    P02,
    PHOTOS,
    STREET,
    counts,
    current,
    delta,
    first_option,
    new_key,
    option,
    refused,
    say,
    session_of,
    skip,
    walk,
)
from tests.test_interview_kit import book as book
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_interview_kit import spicy as spicy
from travelbook.core.errors import ApiError
from travelbook.core.refs import Ref
from travelbook.interview import l3, planning, services
from travelbook.interview.models import (
    Answer,
    Funnel,
    Interaction,
    Plan,
    QuestionVariant,
    Session,
    Stage,
)
from travelbook.knowledge import grouping
from travelbook.knowledge.models import Claim
from travelbook.trips import services as trips

# The fixtures of these tests pay the stand-in calls of L2 through the real
# job's path, and the handler refuses a paid call inside a transaction: the
# tests run outside one, as the tests of L1 and L2 do.
pytestmark = [pytest.mark.django_db, runs_the_handler]

OPEN, STOPPED, FINISHED = Session.Status.values
SPENT_BEFORE = "Рассказ до вопросов."
STEPS = services.STEPS


def budget_of(book) -> tuple[int, int]:
    """``(reserved, displayed)`` steps of the trip's session."""
    session = session_of(book)
    return session.steps_reserved, session.steps_displayed


def came_with_spent_steps(book, spent: int) -> None:
    """The session of the trip exists and has ``spent`` steps behind it, as
    after funnels that were answered before; nothing is in progress."""
    services.story(book.trip, text=SPENT_BEFORE, idempotency_key=new_key())
    Session.objects.filter(trip=book.trip).update(steps_displayed=spent, steps_reserved=0)
    assert budget_of(book) == (0, spent)


def first_funnel(book) -> dict:
    return book.fixtured("pe-07.json")["funnels"][0]


# --- What a funnel reserves and what it releases ------------------------------


def test_a_funnel_reserves_its_four_steps_when_it_starts_and_shows_its_first_prompt_at_once(spicy):
    assert not Session.objects.filter(trip=spicy.trip).exists()  # nothing reserved before
    plan = planning.in_force(spicy.trip)

    shown = current(spicy)

    session = session_of(spicy)
    assert (session.steps_reserved, session.steps_displayed) == (STEPS - 1, 1)
    assert (session.plan_id, session.funnel_id, session.stage, session.position) == (
        plan.id,
        plan.funnels.get(local_id="f01").id,
        1,
        1,
    )
    assert session.funnels_started == 1
    # The counters nothing raises in this pull request (PR-14 does).
    assert (session.branches_started, session.branch_depth) == (0, 0)
    assert (session.extra_steps_started, session.clarifications_started) == (0, 0)
    (prompt,) = Interaction.objects.filter(trip=spicy.trip)
    assert (prompt.session_id, prompt.shown) == (session.pk, shown)


def test_each_prompt_displayed_takes_one_step_and_the_rest_is_released_when_the_funnel_ends(book):
    book.plan(first_funnel(book), active=["f01"])
    before = counts(book.trip)
    assert not Session.objects.filter(trip=book.trip).exists()  # nothing reserved before
    assert current(book)["stage"] == 1
    budgets = [budget_of(book)]
    while current(book) is not None:
        skip(book)  # every stage left unanswered: charged, and it makes nothing
        budgets.append(budget_of(book))

    assert budgets == [(3, 1), (2, 2), (1, 3), (0, 4), (0, 4)]
    session = session_of(book)
    assert (session.status, session.funnel_id) == (FINISHED, None)
    assert delta(before, counts(book.trip)) == (1, 4, 4, 0, 0, 0)
    assert [answer.status for answer in Answer.objects.filter(trip=book.trip)] == ["skipped"] * 4


# --- The cap ------------------------------------------------------------------


@pytest.mark.parametrize("left", (STEPS, STEPS - 1), ids=["four steps left", "three steps left"])
def test_no_funnel_starts_unless_four_steps_are_left_and_the_interview_finishes(book, left):
    cap = trips.limits_of(book.trip).max_system_steps
    book.plan(first_funnel(book), active=["f01"])
    came_with_spent_steps(book, cap - left)
    before = counts(book.trip)

    shown = current(book)

    if left == STEPS:
        # Enough for exactly one funnel more.
        assert (shown is not None, shown["stage"]) == (True, 1)
        assert budget_of(book) == (STEPS - 1, cap - STEPS + 1)
        assert (shown["progress"]["answered"], shown["progress"]["remaining"]) == (
            cap - STEPS,
            STEPS,
        )
    else:
        # One step short: the funnel is not started, nothing is reserved or
        # displayed, and the interview finishes with what it has.
        assert shown is None
        assert services.interaction(book.trip) is None
        state = services.state(book.trip)
        assert (state["finished"], state["stopped"]) == (True, False)
        assert state["progress"] == {"answered": cap - STEPS + 1, "remaining": 0, "stage": ""}
        assert budget_of(book) == (0, cap - STEPS + 1)
        assert session_of(book).status == FINISHED
        assert delta(before, counts(book.trip)) == (0, 0, 0, 0, 0, 0)
        # A story is still kept: it takes no step.
        kept = services.story(book.trip, text="And one more.", idempotency_key=new_key())
        assert Answer.objects.get(id=kept["answer_id"]).kind == Answer.Kind.STORY
        assert budget_of(book) == (0, cap - STEPS + 1)
        assert session_of(book).status == FINISHED


def test_admits_checks_every_counter_of_the_budget_at_its_cap(book):
    """Every cap of the revision is one the budget asks at once: the steps,
    the funnels, the branches, the depth, the extra steps and the
    clarifications. Nothing in this pull request raises the branches, the
    depth, the extra steps or the clarifications; the branches of PR-14 do."""
    services.story(book.trip, text=SPENT_BEFORE, idempotency_key=new_key())
    limits = trips.limits_of(book.trip)
    held = session_of(book)
    assert services.admits(limits, held, funnels=1, branches=1, depth=1, extra=1, clarifications=1)

    for field, given, cap in (
        ("steps_displayed", "steps", limits.max_system_steps),
        ("funnels_started", "funnels", limits.max_initial_funnels),
        ("branches_started", "branches", limits.max_extra_branches),
        ("extra_steps_started", "extra", limits.max_extra_steps),
        ("clarifications_started", "clarifications", limits.max_clarifications),
    ):
        Session.objects.filter(trip=book.trip).update(**{field: cap})
        held = session_of(book)
        assert not services.admits(limits, held, **{given: 1}), field
        Session.objects.filter(trip=book.trip).update(**{field: cap - 1})
        held = session_of(book)
        assert services.admits(limits, held, **{given: 1}), field

    # The depth a branch would stand at is a maximum, not a sum.
    held = session_of(book)
    assert services.admits(limits, held, depth=limits.max_branch_depth)
    assert not services.admits(limits, held, depth=limits.max_branch_depth + 1)


def keep_two_funnels(book) -> None:
    """The revision keeps a budget of two funnels from now on: the cap is the
    one the revision was made under, as the caps of the stories are."""
    revisions = book.trip.revisions
    tighter = {
        **revisions.get(number=book.trip.current_revision).limits,
        "max_initial_funnels": 2,
    }
    revisions.filter(number=book.trip.current_revision).update(limits=tighter)


def hand_written(book, *funnels) -> Plan:
    """The rows of ``funnels`` written as the trip's plan by hand, active in
    the order given, with the input and the versions in force: a plan that
    holds more funnels than the budget of the revision keeps, which
    ``planning.apply`` refuses to write and the barrier takes out of force
    (``stale_cause``). The rows the walk's own cap exists for, since a plan
    row is never assumed to be one the validation of an output would have
    written."""
    versions = l3.Versions.current(L3_MODEL)
    found = planning.snapshot(book.trip, grouping.versions_in_force())
    plan = Plan.objects.create(
        trip=book.trip,
        revision=trips.revision_in_force(book.trip),
        status="accepted",
        input_hash=found.input_hash(),
        model_call_ids=[str(uuid.uuid4())],
        model_id=versions.model_id,
        prompt_version=versions.prompt_version,
        config_version=versions.config_version,
        active_order=[funnel["local_id"] for funnel in funnels],
        backlog_order=[],
    )
    for place, funnel in enumerate(funnels):
        row = Funnel.objects.create(
            trip=book.trip,
            revision=plan.revision,
            plan=plan,
            local_id=funnel["local_id"],
            scope_kind=funnel["scope_kind"],
            scope_ref=str(Ref.parse(funnel["scope_ref"])),
            title=funnel["title"],
            information_goal=funnel["information_goal"],
            position=place,
        )
        for step in funnel["steps"]:
            stage = Stage.objects.create(
                trip=book.trip,
                revision=plan.revision,
                funnel=row,
                stage=step["stage"],
                question=step["variants"][0]["question"] or "",
            )
            for order, variant in enumerate(step["variants"]):
                QuestionVariant.objects.create(
                    trip=book.trip,
                    revision=plan.revision,
                    funnel=row,
                    stage=stage,
                    position=order,
                    local_id=variant["id"],
                    guard_option_ids=list(variant["guard_option_ids"]),
                    kind=variant["kind"],
                    question=variant["question"] or "",
                    options=list(variant["options"]),
                    photo_ids=list(variant["photo_ids"]),
                    photo_context_only=variant["photo_context_only"],
                    next_stage=variant["next_stage"],
                )
    return plan


def hand_walk(book, plan) -> list:
    """Walk ``plan`` as the services walk it, on rows written by hand: start
    the next funnel, show its first prompt, and take it as answered -- the
    prompt stops waiting and the stage is over, what ``_store`` writes for an
    answer (``answer`` itself asks the barrier, which these rows cannot
    pass). The prompts shown, in order, until the walk shows nothing."""
    shown = []
    while True:
        with transaction.atomic():
            revision, session = services._locked(book.trip, None)
            prompt = services._next_prompt(
                book.trip, revision, trips.limits_of(book.trip), session, plan
            )
            if prompt is None:
                return shown
            shown.append(prompt)
            prompt.pending = False
            prompt.save(update_fields=["pending"])
            following = prompt.variant.next_stage
            if following is None:
                services._end_funnel(session)
            else:
                # The stage the variant passes over is released, as an answer
                # releases it.
                session.steps_reserved -= following - prompt.variant.stage.stage - 1
                session.stage = following
            session.save()


def test_at_the_cap_of_funnels_the_interview_ends_like_at_the_steps_cap(book):
    """A real plan over the cap: the revision keeps a budget of two funnels,
    and the plan holds three active ones -- it is out of force (``cap``), and
    a replacement carries the two funnels of the budget. The walk runs them
    whole; the funnel past the cap is never shown -- the interview ends the
    way it ends at the steps cap, with everything it answered, and ``state``
    reports it the same way."""
    funnels = book.funnels("transitions.json")
    book.plan(
        first_funnel(book),
        funnels["kitchen"],
        funnels["street"],
        active=["f01", "kitchen", "street"],
    )
    first = planning.latest(book.trip)
    keep_two_funnels(book)
    error = refused(lambda: current(book), "plan_stale")
    assert error.details == {"reason": "stale", "cause": "cap"}

    second = book.plan(first_funnel(book), funnels["kitchen"], active=["f01", "kitchen"])
    assert (second.replacement, second.supersedes_id) == (1, first.pk)

    seen = walk(book, first_option)

    # The two funnels of the budget ran their stages; the funnel past the cap
    # was never displayed.
    assert [
        row.stage.stage
        for row in Interaction.objects.filter(trip=book.trip)
        .select_related("stage")
        .order_by("created_at", "id")
    ] == [1, 2, 3, 4, 1, 3, 4]
    assert len(seen) == 7
    session = session_of(book)
    assert (session.status, session.funnels_started) == (FINISHED, 2)
    assert (session.steps_reserved, session.steps_displayed) == (0, 7)
    state = services.state(book.trip)
    assert (state["finished"], state["stopped"]) == (True, False)
    assert state["progress"] == {"answered": 7, "remaining": 0, "stage": ""}
    assert Interaction.objects.filter(trip=book.trip, funnel__local_id="street").count() == 0


def test_a_plan_whose_next_funnel_would_pass_the_cap_starts_no_funnel(book):
    """A plan whose third funnel would pass the cap of the budget stands only
    as rows written by hand: ``planning.apply`` refuses such a plan, and the
    barrier takes it out of force (``stale_cause``) -- so the walk's own cap
    is reached on this head only when funnels beyond the plan's own count are
    started, which a branch of PR-14 does. Driven here as the services drive
    it, the branch is proved: the funnel past the cap starts no funnel,
    nothing is reserved or displayed of it, and the interview ends with
    everything the two funnels before it showed."""
    funnels = book.funnels("transitions.json")
    keep_two_funnels(book)
    plan = hand_written(book, funnels["kitchen"], funnels["street"], first_funnel(book))
    # The premise the walk below bypasses, pinned: the barrier would take
    # these rows out of force by the cap -- over the budget of funnels, not
    # stale by a memory or anything else.
    assert planning.stale_cause(book.trip, plan) == "cap"
    Session.objects.create(trip=book.trip, plan=plan)

    seen = hand_walk(book, plan)

    # Two funnels ran their stages; the third was never started, and the
    # interview ends the way it ends at the steps cap.
    assert [
        row.stage.stage
        for row in Interaction.objects.filter(trip=book.trip)
        .select_related("stage")
        .order_by("created_at", "id")
    ] == [1, 3, 4, 1, 2, 4]
    assert len(seen) == 6
    held = session_of(book)
    assert (held.status, held.plan_id) == (FINISHED, plan.id)
    assert (held.funnels_started, held.position) == (2, 2)
    assert (held.steps_reserved, held.steps_displayed) == (0, 6)
    assert Interaction.objects.filter(trip=book.trip, funnel__local_id="f01").count() == 0
    assert services.state(book.trip)["finished"] is True


def test_start_funnel_refuses_a_funnel_past_the_cap_of_a_real_plan(book):
    """The way a branch of PR-14 starts a funnel: with the cap spent -- the
    two funnels of the budget were started by the walk, and one prompt still
    waits -- the start of a third funnel of the plan is refused with a
    readable 422, before anything is reserved. The walk itself ends with what
    it has."""
    funnels = book.funnels("transitions.json")
    book.plan(
        first_funnel(book),
        funnels["kitchen"],
        funnels["street"],
        active=["f01", "kitchen"],
        backlog=["street"],
    )
    keep_two_funnels(book)
    for _ in range(6):
        say(book, **first_option(current(book)))
    held = session_of(book)
    # f01 four, kitchen two (its second stage is passed over): the cap of the
    # revision is spent, and kitchen's cue still waits.
    assert (held.status, held.funnels_started) == (OPEN, 2)

    with transaction.atomic():
        revision, session = services._locked(book.trip, None)
        plan = planning.in_force(book.trip)
        funnel = plan.funnels.get(local_id="street")
        first = services._prompt_from(funnel, 1, ())
        error = refused(
            services.start_funnel,
            "invalid_contract",
            422,
            book.trip,
            revision,
            trips.limits_of(book.trip),
            session,
            plan,
            funnel,
            first,
        )
    assert error.details == {"reason": "funnel_limit"}
    assert "budget of funnels" in error.message

    # The prompt that waits is answered; nothing more is shown, and the
    # interview ends with what it has.
    say(book, **first_option(current(book)))
    assert current(book) is None
    assert session_of(book).status == FINISHED
    assert Interaction.objects.filter(trip=book.trip, funnel__local_id="street").count() == 0


def test_a_funnel_outside_the_active_order_is_refused_named_and_nothing_is_displayed(book):
    """The way a branch of PR-14 starts a funnel of its own: the funnel of the
    start stands beside the active order -- the walk itself only ever starts
    funnels of the order. The document of a prompt names the funnel's place in
    the order; a funnel the order does not hold is 409 ``funnel_not_active``,
    named, and nothing of it is displayed or kept: the refusal is raised
    before the session changes at all, and the session row is written only
    when a prompt is displayed -- nothing was reserved in the database."""
    funnels = book.funnels("transitions.json")
    book.plan(first_funnel(book), funnels["street"], active=["f01"], backlog=["street"])
    current(book)  # the session exists; the first funnel is in progress
    before = counts(book.trip)

    with transaction.atomic():
        revision, session = services._locked(book.trip, None)
        plan = planning.in_force(book.trip)
        funnel = plan.funnels.get(local_id="street")
        first = services._prompt_from(funnel, 1, ())
        error = refused(
            services.start_funnel,
            "funnel_not_active",
            409,
            book.trip,
            revision,
            trips.limits_of(book.trip),
            session,
            plan,
            funnel,
            first,
        )

    assert error.details == {"funnel": "street"}
    assert counts(book.trip) == before
    held = session_of(book)
    # The funnel in progress is the one the walk started, nothing reserved on
    # top, and the funnel beside the order counts as started by nobody.
    assert (held.funnel.local_id, held.funnels_started, held.steps_reserved) == ("f01", 1, 3)


def test_a_refused_start_leaves_the_session_row_exactly_as_it_was(book):
    """A caller that catches the named 409 and saves the session it holds in
    the same transaction -- the way a caller of PR-14 might -- writes nothing:
    the start asks for the funnel's place before it changes the session, so
    the save carries the row exactly as it was."""
    funnels = book.funnels("transitions.json")
    book.plan(first_funnel(book), funnels["street"], active=["f01"], backlog=["street"])
    current(book)  # the session exists; the first funnel is in progress
    was = session_of(book)
    before = counts(book.trip)

    with transaction.atomic():
        revision, session = services._locked(book.trip, None)
        plan = planning.in_force(book.trip)
        funnel = plan.funnels.get(local_id="street")
        first = services._prompt_from(funnel, 1, ())
        refused(
            services.start_funnel,
            "funnel_not_active",
            409,
            book.trip,
            revision,
            trips.limits_of(book.trip),
            session,
            plan,
            funnel,
            first,
        )
        session.save()  # the caller saves the session it holds

    held = session_of(book)
    assert (held.funnel.local_id, held.funnels_started, held.steps_reserved) == ("f01", 1, 3)
    assert (held.steps_displayed, held.position, held.stage) == (
        was.steps_displayed,
        was.position,
        was.stage,
    )
    assert counts(book.trip) == before


def test_funnels_started_counts_the_funnels_of_the_plan_in_force(book):
    """A new plan takes the place of the one the session ran on: the walk
    starts its funnels from the first, and ``funnels_started`` -- the counter
    the cap of funnels asks -- starts over with the plan. The next
    ``interaction()`` offers the new plan's funnel, not the end of the
    interview."""
    funnels = book.funnels("transitions.json")
    book.plan(funnels["kitchen"], funnels["street"], active=["kitchen", "street"])
    option(book, "k1_taste")
    say(book, asset_id=current(book)["photos"][0]["ref"])
    say(book, text="Помню вкус.")
    option(book, "st1_seen")  # the second funnel of the plan started
    assert session_of(book).funnels_started == 2

    book.extend(PHOTOS[2])
    book.group(book.uploads)
    book.plan(first_funnel(book), active=["f01"])

    shown = current(book)

    assert (shown["stage"], shown["kind"]) == (1, "impression")
    assert session_of(book).funnels_started == 1
    assert current(book)["progress"]["remaining"] == 4


def test_at_the_fortieth_step_no_new_funnel_starts_and_the_interview_finishes_with_its_answers(
    book,
):
    """The trip comes to what is left of its plan with 36 steps behind it: the
    funnel runs its four stages up to the fortieth, and the funnel after it
    does not start. Everything answered is intact."""
    cap = trips.limits_of(book.trip).max_system_steps
    spent = cap - STEPS
    kitchen = book.funnels("transitions.json")["kitchen"]
    book.plan(first_funnel(book), kitchen, active=["f01", "kitchen"])
    came_with_spent_steps(book, spent)
    before = counts(book.trip)

    seen = walk(book, first_option)

    assert [shown["stage"] for shown in seen] == [1, 2, 3, 4]
    session = session_of(book)
    assert (session.steps_reserved, session.steps_displayed) == (0, cap)
    assert (session.status, session.funnel_id, session.funnels_started) == (FINISHED, None, 1)
    state = services.state(book.trip)
    assert (state["finished"], state["stopped"], state["resume_allowed"]) == (True, False, False)
    assert state["progress"] == {"answered": cap, "remaining": 0, "stage": ""}
    # The four answers, and what the two options chosen made: as on a trip
    # that never came near the cap.
    assert delta(before, counts(book.trip))[:5] == (0, 4, 4, 2, 1)
    answers = Answer.objects.filter(trip=book.trip, kind=Answer.Kind.QUESTION).order_by(
        "created_at"
    )
    assert [answer.status for answer in answers] == ["answered"] * 4
    assert [answer.interaction.stage.stage for answer in answers] == [1, 2, 3, 4]
    # The funnel that did not fit was never started, and nothing waits.
    assert Interaction.objects.filter(trip=book.trip, funnel__local_id="kitchen").count() == 0
    assert current(book) is None
    assert Interaction.objects.filter(trip=book.trip, pending=True).count() == 0


def test_a_story_never_counts_toward_the_budget(book):
    for number in range(5):
        services.story(book.trip, text=f"Рассказ {number}.", idempotency_key=new_key())
    session = session_of(book)
    assert (session.status, session.funnels_started) == (OPEN, 0)
    assert budget_of(book) == (0, 0)
    assert services.state(book.trip)["progress"] == {"answered": 0, "remaining": 0, "stage": ""}

    # The first question is the first step charged, after five stories.
    book.plan(first_funnel(book), active=["f01"])
    shown = current(book)
    assert (shown["progress"]["answered"], budget_of(book)) == (0, (3, 1))
    for number in range(5, 8):
        services.story(book.trip, text=f"Рассказ {number}.", idempotency_key=new_key())
    assert current(book) == shown
    assert budget_of(book) == (3, 1)


# --- Two at the same moment ---------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_two_funnels_started_at_the_same_moment_cannot_exceed_the_cap(book):
    """The trip has 34 of its 40 steps behind it: one funnel still fits, two do
    not. Two funnels are started at the same moment, each in the transaction
    of its own request: the second waits for the lock of the trip, finds what
    the first reserved, and does not start."""
    cap = trips.limits_of(book.trip).max_system_steps
    funnels = book.funnels("transitions.json")
    book.plan(funnels["kitchen"], funnels["street"], active=["kitchen", "street"])
    came_with_spent_steps(book, cap - 6)
    outcome = {}
    both_here = threading.Barrier(2)

    def attempt(local: str):
        try:
            both_here.wait(timeout=30)
            with transaction.atomic():
                revision, session = services._locked(book.trip, None)
                plan = planning.in_force(book.trip)
                services._follow(session, plan)  # as _next_prompt does before it
                funnel = plan.funnels.get(local_id=local)
                first = services._prompt_from(funnel, 1, ())
                outcome[local] = services.start_funnel(
                    book.trip, revision, trips.limits_of(book.trip), session, plan, funnel, first
                )
        except ApiError as error:
            outcome[local] = error
        finally:
            # Each thread has its own connection; the teardown needs them closed.
            connection.close()

    first = threading.Thread(target=attempt, args=("kitchen",))
    second = threading.Thread(target=attempt, args=("street",))
    first.start()
    second.start()
    first.join(120)
    second.join(120)

    assert not first.is_alive() and not second.is_alive(), outcome
    assert [type(outcome[local]).__name__ for local in ("kitchen", "street")].count(
        "Interaction"
    ) == 1
    session = session_of(book)
    started = session.funnel.local_id
    (other,) = [local for local in ("kitchen", "street") if local != started]
    assert outcome[started] is not None and outcome[other] is None, outcome
    assert (session.steps_reserved, session.steps_displayed) == (STEPS - 1, cap - 5)
    assert session.steps_reserved + session.steps_displayed <= cap
    assert session.funnels_started == 1
    assert Interaction.objects.filter(trip=book.trip).count() == 1
    assert Interaction.objects.get(trip=book.trip).funnel_id == session.funnel_id
    # The interview goes on from the funnel that started, and nothing is
    # displayed a second time by asking what is shown.
    assert current(book) == dict(Interaction.objects.get(trip=book.trip).shown)
    assert budget_of(book) == (STEPS - 1, cap - 5)


@pytest.mark.django_db(transaction=True)
def test_two_screens_opened_at_the_same_moment_display_one_prompt(spicy):
    shown = []
    both_here = threading.Barrier(2)

    def attempt():
        try:
            both_here.wait(timeout=30)
            shown.append(services.interaction(spicy.trip))
        finally:
            connection.close()

    first = threading.Thread(target=attempt)
    second = threading.Thread(target=attempt)
    first.start()
    second.start()
    first.join(120)
    second.join(120)

    assert not first.is_alive() and not second.is_alive()
    assert len(shown) == 2 and shown[0] is not None
    assert shown[0] == shown[1]
    assert Interaction.objects.filter(trip=spicy.trip).count() == 1
    assert budget_of(spicy) == (3, 1)
    assert Claim.objects.filter(trip=spicy.trip).count() == 0


def test_a_replacement_in_force_starts_no_funnel_when_fewer_than_four_steps_are_left(book):
    """A plan replaced under the same identity is in force, and the budget of
    the revision keeps fewer than four steps: no funnel of the replacement is
    started -- the interview ends with everything that was answered, and
    nothing is reserved or displayed of the plan that took its place."""
    trip = book.trip
    context = book.fixtured("context.json")["funnels"][0]
    other = visual("f02", book.aliases[STREET], [book.aliases[P02]])
    # Twelve steps behind the plan that stands: two funnels and the context.
    book.plan(context, first_funnel(book), other, active=["f01", "f02"])
    # The revision moves and keeps eight steps: the plan that stood does not
    # fit any more, and its replacement -- one funnel and the context -- does.
    was = trip.current_revision
    with override_settings(MAX_SYSTEM_STEPS=8):
        assert move_on(trip) == was + 1
    assert trips.limits_of(trip).max_system_steps == 8
    versions = l3.Versions.current(L3_MODEL)
    applied = planning.apply(
        trip,
        l3_answer([context, first_funnel(book)], active=["f01"]),
        model_call_ids=[uuid.uuid4()],
        model_id=versions.model_id,
        prompt_version=versions.prompt_version,
        config_version=versions.config_version,
    )
    assert applied.reused is False
    assert planning.in_force(trip) == applied.plan

    # Five steps of the budget are spent: fewer than the four a funnel costs.
    came_with_spent_steps(book, 5)
    before = counts(book.trip)

    shown = current(book)

    assert shown is None
    assert services.interaction(book.trip) is None
    state = services.state(book.trip)
    assert (state["finished"], state["stopped"]) == (True, False)
    assert state["progress"]["remaining"] == 0
    session = session_of(book)
    assert (session.plan_id, session.status) == (applied.plan.id, FINISHED)
    assert (session.steps_reserved, session.steps_displayed) == (0, 5)
    assert (session.funnels_started, session.position) == (0, 0)
    assert Interaction.objects.filter(trip=book.trip).count() == 0
    assert counts(book.trip) == before
