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

import pytest
from django.db import connection, transaction

from tests.test_interview_kit import book as book
from tests.test_interview_kit import (
    counts,
    current,
    delta,
    first_option,
    new_key,
    refused,
    session_of,
    skip,
    walk,
)
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_interview_kit import spicy as spicy
from travelbook.core.errors import ApiError
from travelbook.interview import services
from travelbook.interview.models import Answer, Interaction, Session
from travelbook.knowledge import planning
from travelbook.knowledge.models import Claim
from travelbook.trips import services as trips

pytestmark = pytest.mark.django_db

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


def test_at_the_cap_of_funnels_the_interview_ends_like_at_the_steps_cap(book):
    """A plan may hold more active funnels than the cap of initial funnels of
    the revision (the validation of L3 counts steps only): the funnel past
    the cap starts no more. The walk answers the cap the way it answers the
    steps cap -- the interview finishes, with everything it answered --, and
    ``state`` reports it the same way. ``start_funnel`` itself, the way a
    branch of PR-14 starts a funnel, refuses with a readable 422."""
    cap = trips.limits_of(book.trip).max_initial_funnels
    funnels = book.funnels("transitions.json")
    book.plan(first_funnel(book), funnels["kitchen"], active=["f01", "kitchen"])
    services.story(book.trip, text=SPENT_BEFORE, idempotency_key=new_key())
    Session.objects.filter(trip=book.trip).update(funnels_started=cap, steps_displayed=4)
    before = counts(book.trip)

    assert current(book) is None

    session = session_of(book)
    assert (session.status, session.funnels_started) == (FINISHED, cap)
    state = services.state(book.trip)
    assert (state["finished"], state["stopped"], state["resume_allowed"]) == (True, False, False)
    assert state["progress"] == {"answered": 4, "remaining": 0, "stage": ""}
    assert delta(before, counts(book.trip)) == (0, 0, 0, 0, 0, 0)

    with transaction.atomic():
        revision, held = services._locked(book.trip, None)
        plan = planning.in_force(book.trip)
        funnel = plan.funnels.get(local_id="kitchen")
        first = services._prompt_from(funnel, 1, ())
        error = refused(
            services.start_funnel,
            "invalid_contract",
            422,
            book.trip,
            revision,
            trips.limits_of(book.trip),
            held,
            plan,
            funnel,
            first,
        )
    assert error.details == {"reason": "funnel_limit"}
    assert "budget of funnels" in error.message
    assert services.state(book.trip)["finished"] is True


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
