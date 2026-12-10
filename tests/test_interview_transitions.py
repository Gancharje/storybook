"""How the interview goes on (``interview.services``): which variant is asked
after what was chosen, the stages the plan passes over or that do not apply,
where a funnel ends, what follows it, and where the whole interview ends.

The photos are real uploads; the plan is made through ``planning.apply`` from
the synthetic fixtures (``pe-08`` and ``context`` of the handoff, and
``transitions`` of this lane). No model is called.
"""

import pytest

from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.l3 import not_applicable, visual
from tests.test_interview_kit import (
    P01,
    TOPIC,
    current,
    first_option,
    option,
    say,
    session_of,
    skip,
    waiting,
    walk,
)
from tests.test_interview_kit import (
    book as book,
)
from tests.test_interview_kit import models_in_settings as models_in_settings
from travelbook.interview import services
from travelbook.interview.models import Funnel, Interaction

# The fixtures of these tests pay the stand-in calls of L2 through the real
# job's path, and the handler refuses a paid call inside a transaction: the
# tests run outside one, as the tests of L1 and L2 do.
pytestmark = [pytest.mark.django_db, runs_the_handler]


def variant_of(book) -> str:
    """The variant of the prompt that waits: which question is the current one."""
    return waiting(book).variant.local_id


def stages_shown(book) -> list[int]:
    """The stages of which a prompt was displayed, in order."""
    rows = Interaction.objects.filter(trip=book.trip).select_related("stage")
    return [row.stage.stage for row in rows.order_by("created_at", "id")]


def budget_of(book) -> tuple[int, int]:
    """``(reserved, displayed)`` steps of the trip's session."""
    session = session_of(book)
    return session.steps_reserved, session.steps_displayed


def finished(book, answered: int) -> dict:
    return {
        "stopped": False,
        "finished": True,
        "resume_allowed": False,
        "progress": {"answered": answered, "remaining": 0, "stage": ""},
        "revision": book.trip.current_revision,
    }


# --- Which variant is asked --------------------------------------------------


@pytest.mark.parametrize(
    ("chosen", "asked", "offered"),
    [
        ("s1_ate", "s2_ate", ["s2_dish"]),
        ("s1_walked", "s2_walked", ["s2_seen"]),
        ("s1_not_tried", "s2", ["s2_details"]),
        ("s1_declined", "s2", ["s2_details"]),
    ],
)
def test_the_variant_whose_guard_the_choice_satisfies_is_asked(book, chosen, asked, offered):
    book.plan(book.fixtured("pe-08.json")["funnels"][0], active=["f01"])
    assert current(book)["stage"] == 1
    assert variant_of(book) == "s1"

    option(book, chosen)

    assert variant_of(book) == asked
    assert [entry["id"] for entry in current(book)["options"]] == offered


def test_the_default_is_asked_when_nothing_matches(book):
    book.plan(book.fixtured("pe-08.json")["funnels"][0], active=["f01"])
    assert current(book)["stage"] == 1
    skip(book)
    assert variant_of(book) == "s2"
    assert [entry["id"] for entry in current(book)["options"]] == ["s2_details"]


def test_what_was_chosen_in_one_funnel_selects_nothing_in_another(book):
    """Two funnels that offer the same option ids: what was chosen in the
    first selects no variant in the second; only what is chosen there does."""
    scope = book.aliases[TOPIC]
    photo = [book.aliases[P01]]
    first = visual("a", scope, photo)
    # The same questions under another name, and one more variant at its
    # second stage for whoever chose ``a_yes`` -- in this funnel.
    other = {**visual("a", scope, photo), "local_id": "other"}
    other["steps"][1]["variants"].append(
        {**not_applicable("late", 3), "guard_option_ids": ["a_yes"]}
    )
    book.plan(first, other, active=["a", "other"])
    assert current(book)["progress"]["stage"] == "Тема 1 из 2 · этап 1 из 4"

    option(book, "a_yes")
    option(book, "a_detail")
    say(book, asset_id=current(book)["photos"][0]["ref"])
    say(book, text="Свет.")
    assert waiting(book).funnel.local_id == "other"

    option(book, "a_no")
    # ``a_yes`` was chosen, but in another funnel: the default is asked.
    assert waiting(book).variant.local_id == "a_s2"
    assert waiting(book).funnel.local_id == "other"


# --- Stages the plan does not show ------------------------------------------


def test_a_stage_the_plan_passes_over_is_never_shown_and_its_step_is_released(book):
    book.planned("transitions.json", "kitchen")
    assert current(book)["stage"] == 1
    assert budget_of(book) == (3, 1)

    option(book, "k1_taste")

    # The first stage passes straight to the photo: the second is never shown.
    assert (current(book)["stage"], current(book)["kind"]) == (3, "hero")
    assert stages_shown(book) == [1, 3]
    # Three stages were reserved after the first; the one passed over is released.
    assert budget_of(book) == (1, 2)


def test_a_stage_that_does_not_apply_is_not_shown_and_charged_nothing(book):
    book.planned("transitions.json", "street")
    assert current(book)["stage"] == 1
    option(book, "st1_seen")
    option(book, "st2_walked")

    # The third stage of this funnel does not apply: the cue follows at once.
    shown = current(book)
    assert (shown["stage"], shown["kind"], shown["free_text"]) == (4, "memory", True)
    assert budget_of(book) == (0, 3)
    assert 3 not in stages_shown(book)


def test_the_stages_passed_over_before_the_first_prompt_count_no_steps(book):
    """A funnel whose first stage does not apply starts at its second: the
    stage passed over is charged nothing from the reservation on, and
    ``remaining`` counts the prompts the plan still holds."""
    scope = book.aliases[TOPIC]
    late = visual("late", scope, [book.aliases[P01]])
    late["steps"][0]["variants"] = [not_applicable("late_none", 2)]
    book.plan(late, active=["late"])

    shown = current(book)

    assert (shown["stage"], shown["kind"]) == (2, "attributes")
    # Three stages were reserved, and the one passed over was released at
    # once: two prompts follow, and with the one shown ``remaining`` counts
    # three, not four.
    assert budget_of(book) == (2, 1)
    assert shown["progress"]["remaining"] == 3
    assert services.state(book.trip)["progress"]["remaining"] == 3


def test_a_funnel_ends_where_its_variant_says_even_before_its_last_stage(book):
    book.remember()
    book.planned("transitions.json", "homeward")
    option(book, "h1_waited")

    assert current(book) is None
    assert services.state(book.trip) == finished(book, 1)
    session = session_of(book)
    # One prompt shown and charged; the three stages the funnel reserved and
    # never reached are released with it.
    assert (session.steps_displayed, session.steps_reserved, session.funnels_started) == (
        1,
        0,
        1,
    )
    assert stages_shown(book) == [1]


def test_a_funnel_that_shows_nothing_is_not_started_and_costs_nothing(book):
    scope = book.aliases[TOPIC]
    empty = visual("empty", scope, [book.aliases[P01]])
    # Its first and only reached stage does not apply, and ends the funnel.
    empty["steps"][0]["variants"] = [not_applicable("empty_none", None)]
    kitchen = book.funnels("transitions.json")["kitchen"]
    book.plan(empty, kitchen, active=["empty", "kitchen"])

    assert current(book)["stage"] == 1
    assert waiting(book).funnel.local_id == "kitchen"
    assert current(book)["progress"]["stage"] == "Тема 2 из 2 · этап 1 из 4"
    assert budget_of(book) == (3, 1)
    assert session_of(book).funnels_started == 1
    assert session_of(book).position == 2


# --- What follows a funnel ---------------------------------------------------


def test_one_funnel_follows_the_other_and_then_the_interview_is_finished(book):
    book.planned("transitions.json", "kitchen", "street")
    first = current(book)
    assert first["progress"] == {
        "answered": 0,
        "remaining": 8,
        "stage": "Тема 1 из 2 · этап 1 из 4",
    }

    option(book, "k1_taste")
    say(book, asset_id=current(book)["photos"][0]["ref"])
    say(book, text="Помню вкус.")

    # The next funnel of the active order, from its first stage.
    assert current(book)["stage"] == 1
    assert current(book)["progress"] == {
        "answered": 3,
        "remaining": 4,
        "stage": "Тема 2 из 2 · этап 1 из 4",
    }
    walk(book, first_option)
    assert services.state(book.trip) == finished(book, 6)
    assert stages_shown(book) == [1, 3, 4, 1, 2, 4]


def test_a_funnel_of_the_backlog_is_not_shown(book):
    funnels = book.funnels("transitions.json")
    book.plan(funnels["kitchen"], funnels["street"], active=["kitchen"], backlog=["street"])
    walk(book, first_option)
    assert stages_shown(book) == [1, 3, 4]
    assert services.state(book.trip) == finished(book, 3)


def test_the_trip_context_is_not_a_funnel_the_interview_shows(book):
    """The trip context is stored under the reserved scope and stands in no
    order: the interview walks the displayed funnels alone."""
    context, food = book.fixtured("context.json")["funnels"]
    book.plan(context, food, active=["f01"])
    walk(book, first_option)
    assert stages_shown(book) == [1, 2, 3, 4]
    shown = Funnel.objects.filter(trip=book.trip, interactions__isnull=False).distinct()
    assert [funnel.local_id for funnel in shown] == ["f01"]
