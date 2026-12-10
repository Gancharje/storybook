"""The session of the interview (``interview.services``): what is shown, how
the walk goes on, and that a display and an answer are made once -- whatever a
reload, a second tab or a duplicate click does.

The photos are real uploads, analysed and grouped by the real jobs against
stand-ins of the gateway; the plan is made through ``planning.apply`` from the
synthetic outputs of the fixtures (``tests.test_interview_kit``). No model is
called.
"""

import uuid

import pytest
from django.test import override_settings

from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.l3 import MODEL as L3_MODEL
from tests.l3 import answer as l3_answer
from tests.l3 import move_on
from tests.l3 import visual as l3_visual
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
    waiting,
    walk,
)
from tests.test_interview_kit import (
    book as book,
)
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_interview_kit import (
    spicy as spicy,
)
from travelbook.interview import l3, planning, services
from travelbook.interview.models import Answer, Interaction, Session
from travelbook.knowledge import analysis

# The fixtures of these tests pay the stand-in calls of L2 through the real
# job's path, and the handler refuses a paid call inside a transaction: the
# tests run outside one, as the tests of L1 and L2 do.
pytestmark = [pytest.mark.django_db, runs_the_handler]

STAGES = [(1, "impression"), (2, "attributes"), (3, "hero"), (4, "memory")]
LABELS = ["Первое впечатление", "Детали", "Главное фото", "Воспоминание"]


def held(book) -> Session:
    """The session of the trip, as the database holds it now."""
    return Session.objects.get(trip=book.trip)


# --- The walk ---------------------------------------------------------------


def test_a_person_walks_through_a_funnel_of_its_four_stages(spicy):
    seen = walk(spicy, first_option)

    assert [(shown["stage"], shown["kind"]) for shown in seen] == STAGES
    # Every version a page may be handed is a whole number a browser carries.
    assert all(shown["question_version"] < 2**53 for shown in seen)
    assert [(shown["multiple"], shown["free_text"]) for shown in seen] == [
        (False, False),
        (True, False),
        (False, False),
        (False, True),
    ]
    # The screen is written in the language of the trip and says where it is.
    assert [shown["stage_label"] for shown in seen] == LABELS
    assert [shown["progress"] for shown in seen] == [
        {
            "answered": number - 1,
            "remaining": 5 - number,
            "stage": f"Тема 1 из 1 · этап {number} из 4",
        }
        for number in (1, 2, 3, 4)
    ]
    assert all(shown["skip"] == "skip" for shown in seen)
    assert [shown["story_open"] for shown in seen] == [False, False, False, True]

    session = held(spicy)
    assert (session.status, session.position, session.funnels_started) == ("finished", 1, 1)
    # Four prompts shown, each charged once; nothing is reserved once all is done.
    assert (session.steps_displayed, session.steps_reserved) == (4, 0)
    assert (session.funnel_id, session.stage) == (None, None)
    assert not session.interactions.filter(pending=True).exists()
    assert services.state(spicy.trip) == {
        "stopped": False,
        "finished": True,
        "resume_allowed": False,
        "progress": {"answered": 4, "remaining": 0, "stage": ""},
        "revision": spicy.trip.current_revision,
    }
    assert current(spicy) is None


def test_the_options_and_the_photos_are_what_the_plan_holds_in_its_order(spicy):
    first = current(spicy)
    assert [(offered["id"], offered["label"]) for offered in first["options"]] == [
        ("s1_taste", "Вкус"),
        ("s1_prices", "Цены"),
        ("s1_not_tried", "Не пробовал"),
        ("s1_unknown", "Не помню"),
    ]
    assert (first["photos"], first["question"]) == ([], "Что запомнилось в этой теме?")

    option(spicy, "s1_taste")
    option(spicy, "s2_spicy")
    shown = current(spicy)
    # Both photos of the topic are offered, by the reference the plan wrote,
    # each with the thumbnail of the real photo behind an owner-checked path
    # and with what the analysis of L1 saw in it.
    photos = list(spicy.photos_of().values())
    described = analysis.accepted_in_force(spicy.trip, analysis.versions_in_force())
    assert shown["photos"] == [
        {
            "ref": f"asset:{photo.id}",
            "thumb_url": f"/trips/{spicy.trip.id}/files/{photo.thumbnail_key}",
            "alt": described[f"asset:{photo.id}"].description,
        }
        for photo in photos
    ]
    assert (shown["multiple"], shown["free_text"], shown["options"]) == (False, False, [])


def test_the_result_of_an_answer_names_what_comes_next(spicy):
    first = current(spicy)
    result = option(spicy, "s1_taste")

    assert set(result) == {"answer_id", "next", "job_state"}
    assert result["job_state"] is None
    assert result["next"] == current(spicy)
    assert result["next"]["stage"] == 2
    assert result["next"]["interaction_id"] != first["interaction_id"]
    kept = Answer.objects.get(pk=result["answer_id"])
    assert (kept.kind, kept.status, kept.option_ids) == ("question", "answered", ["s1_taste"])
    assert kept.interaction_id == uuid.UUID(first["interaction_id"])


def test_the_last_answer_ends_the_interview_and_nothing_comes_next(spicy):
    for _ in range(3):
        say(spicy, **first_option(current(spicy)))
    last = say(spicy, text="Помню свет.")
    # The words of the last answer end the funnel: their extraction waits
    # (PR-13), and nothing comes next.
    assert last["next"] is None
    assert last["job_state"]["pending"] == 4
    assert services.state(spicy.trip)["finished"] is True
    assert current(spicy) is None


# --- Once -------------------------------------------------------------------


def test_a_page_reloaded_ten_times_shows_one_interaction_and_charges_one_display(
    spicy,
):
    first = current(spicy)
    for _ in range(10):
        assert current(spicy) == first
    session = held(spicy)
    assert session.interactions.count() == 1
    # The funnel reserved its four stages when its first prompt was displayed.
    assert (session.steps_reserved, session.steps_displayed) == (3, 1)
    assert (session.funnels_started, session.position) == (1, 1)
    # A display is not an answer.
    assert Answer.objects.filter(trip=spicy.trip).count() == 0


def test_two_tabs_answering_the_same_interaction_the_second_is_stale(spicy):
    shown = current(spicy)
    say(spicy, shown, option_ids=["s1_taste"], key=new_key())
    before = counts(spicy.trip)
    error = refused(
        lambda: say(spicy, shown, option_ids=["s1_prices"], key=new_key()),
        "stale_interaction",
    )
    # The refusal names what is current, so the second tab can come back to it.
    now = current(spicy)
    assert error.details == {
        "interaction_id": now["interaction_id"],
        "question_version": now["question_version"],
    }
    assert error.details["interaction_id"] != shown["interaction_id"]
    assert counts(spicy.trip) == before
    assert (before[2], before[3]) == (1, 1)  # one answer, one claim


def test_the_same_command_sent_again_is_answered_as_before_and_stores_nothing_twice(
    spicy,
):
    shown = current(spicy)
    key = new_key()
    before = counts(spicy.trip)
    first = say(spicy, shown, option_ids=["s1_taste"], key=key)
    after = counts(spicy.trip)
    again = say(spicy, shown, option_ids=["s1_taste"], key=key)

    assert again == {**first, "replayed": True}
    assert current(spicy)["stage"] == 2
    # The first command stored one answer, one claim and the evidence row
    # behind it, and displayed the next prompt; the second stored nothing on
    # top.
    assert delta(before, after) == (0, 1, 1, 1, 0, 1)
    assert counts(spicy.trip) == after


def test_the_same_key_with_another_body_is_conflict_and_stores_nothing(spicy):
    shown = current(spicy)
    key = new_key()
    say(spicy, shown, option_ids=["s1_taste"], key=key)
    before = counts(spicy.trip)
    error = refused(
        lambda: say(spicy, shown, option_ids=["s1_prices"], key=key),
        "conflict",
    )
    assert error.details is None
    assert counts(spicy.trip) == before


def test_a_replay_is_answered_as_before_after_the_interview_moved_on(spicy):
    """A command sent again under its key gets its first result again: the
    interview has moved on since, and nothing moves further."""
    shown = current(spicy)
    key = new_key()
    first = say(spicy, shown, option_ids=["s1_taste"], key=key)
    say(spicy, option_ids=["s2_spicy"], key=new_key())
    before = counts(spicy.trip)

    assert say(spicy, shown, option_ids=["s1_taste"], key=key) == {**first, "replayed": True}
    assert current(spicy)["stage"] == 3
    assert counts(spicy.trip) == before


def test_a_prompt_that_waits_is_served_under_the_revision_in_force(spicy):
    """The trip moves to its next revision and keeps its plan (the grouping is
    the one the plan was made for): the prompt that waits is shown again,
    frozen, and the revision it carries is the new one -- so an answer with it
    is taken."""
    shown = current(spicy)
    moved = move_on(spicy.trip)
    assert moved == spicy.trip.current_revision

    again = current(spicy)
    assert again["interaction_id"] == shown["interaction_id"]
    assert again["question_version"] == shown["question_version"]
    assert again["revision"] == moved

    say(spicy, again, option_ids=["s1_taste"])
    assert current(spicy)["stage"] == 2
    (answered,) = Answer.objects.filter(trip=spicy.trip)
    assert answered.revision.number == moved


def test_a_replay_hands_back_next_under_the_revision_in_force(spicy):
    """A command sent again gets its first result again, and the prompt its
    ``next`` names -- still waiting where the plan is in force -- is served
    under the revision in force, so the page that lost the first answer goes
    on from it."""
    shown = current(spicy)
    key = new_key()
    first = say(spicy, shown, option_ids=["s1_taste"], key=key)
    assert first["next"]["revision"] == shown["revision"]
    moved = move_on(spicy.trip)

    again = say(spicy, shown, option_ids=["s1_taste"], key=key)

    assert again["replayed"] is True
    assert again["next"]["interaction_id"] == first["next"]["interaction_id"]
    assert again["next"]["revision"] == moved
    assert again["next"] == current(spicy)
    say(spicy, again["next"], option_ids=["s2_spicy"], key=new_key())
    assert current(spicy)["stage"] == 3


# --- Nothing is shown before the plan is in force ---------------------------


def test_nothing_is_shown_before_the_trip_is_planned(book):
    error = refused(lambda: current(book), "not_planned")
    assert error.details == {"reason": "missing"}
    assert Interaction.objects.filter(trip=book.trip).count() == 0
    assert not Session.objects.filter(trip=book.trip).exists()


def test_a_trip_without_photos_shows_nothing_either(trip):
    """No photo, so no analysis to wait for and nothing to group or plan: the
    barrier of L1 says the trip is not ready."""
    error = refused(lambda: current(trip), "analysis_incomplete")
    assert error.details == {"total": 0, "accepted": 0, "failed": [], "pending": []}
    assert not Session.objects.filter(trip=trip).exists()


def test_each_barrier_in_turn_refuses_the_display_and_nothing_is_shown(book):
    """A photo added under way: the analysis of L1, the grouping of L2 and the
    plan each say in turn that the trip is not as it was, and nothing new is
    shown -- the display and the answer of the prompt that waited alike --
    until all three are ready."""
    book.plan(book.fixtured("pe-07.json")["funnels"][0], active=["f01"])
    shown = current(book)
    assert shown is not None

    def answer():
        # The revision moved with the photo, so the answer names none: the
        # barrier is what refuses it, and nothing is stored.
        return services.answer(
            book.trip,
            interaction_id=shown["interaction_id"],
            question_version=shown["question_version"],
            option_ids=["s1_taste"],
            idempotency_key=new_key(),
        )

    added = book.add_photos(PHOTOS[2])
    refused(lambda: current(book), "analysis_incomplete")
    before = counts(book.trip)
    refused(answer, "analysis_incomplete")
    assert counts(book.trip) == before
    book.analyse(added)
    refused(lambda: current(book), "grouping_stale")
    before = counts(book.trip)
    refused(answer, "grouping_stale")
    assert counts(book.trip) == before
    book.group([book.uploads])
    refused(lambda: current(book), "plan_stale")
    before = counts(book.trip)
    refused(answer, "plan_stale")
    assert counts(book.trip) == before

    # The prompt that waited is still the only one, and it still waits,
    # unanswered.
    assert [row.id for row in Interaction.objects.filter(trip=book.trip)] == [
        uuid.UUID(shown["interaction_id"])
    ]
    kept = waiting(book)
    assert (kept.pending, kept.answered_at) == (True, None)


# --- A stale revision, another plan -----------------------------------------


def test_a_stale_expected_revision_is_409_conflict_and_nothing_is_stored(spicy):
    shown = current(spicy)
    before = counts(spicy.trip)
    error = refused(
        lambda: services.answer(
            spicy.trip,
            interaction_id=shown["interaction_id"],
            question_version=shown["question_version"],
            option_ids=["s1_taste"],
            idempotency_key=new_key(),
            expected_revision=99,
        ),
        "conflict",
    )
    assert error.details == {
        "revision": shown["revision"],
        "expected_revision": 99,
    }
    assert counts(spicy.trip) == before
    assert current(spicy) == shown


def test_another_plan_under_way_makes_the_old_interaction_stale(spicy):
    shown = current(spicy)
    say(spicy, shown, option_ids=["s1_taste"], key=new_key())
    waiting = current(spicy)
    assert waiting["stage"] == 2
    # A photo is added and analysed; the photos are grouped again, and the
    # trip is planned again: another plan is in force.
    spicy.extend(PHOTOS[2])
    spicy.group([spicy.uploads])
    new = spicy.plan(spicy.fixtured("pe-07.json")["funnels"][0], active=["f01"])
    before = counts(spicy.trip)

    error = refused(
        lambda: services.answer(
            spicy.trip,
            interaction_id=waiting["interaction_id"],
            question_version=waiting["question_version"],
            option_ids=["s2_spicy"],
            idempotency_key=new_key(),
        ),
        "stale_interaction",
    )
    assert error.details is None
    assert counts(spicy.trip) == before

    # The interview goes on under the new plan, from its first prompt; the
    # answer given under the old one is kept, and nothing of the old one waits.
    fresh = current(spicy)
    assert (fresh["stage"], fresh["kind"]) == (1, "impression")
    assert fresh["interaction_id"] not in {shown["interaction_id"], waiting["interaction_id"]}
    session = held(spicy)
    assert (session.plan_id, session.status) == (new.id, "open")
    # Two prompts were displayed under the old plan and are not refunded; the
    # hold of the old funnel was released and the new funnel reserved four.
    assert (session.steps_displayed, session.steps_reserved) == (3, 3)
    assert Interaction.objects.filter(trip=spicy.trip, pending=True).count() == 1
    # The prompt that waited under the old plan is stale for good: it stopped
    # waiting and was never answered.
    stale = Interaction.objects.get(id=waiting["interaction_id"])
    assert (stale.pending, stale.answered_at) == (False, None)
    assert Answer.objects.filter(trip=spicy.trip).count() == 1


def test_a_plan_replaced_under_the_same_identity_takes_the_session_over(book):
    """A plan that is out of force by the cap of the revision in force is
    replaced by a plan of the same identity -- the grouping did not change,
    only the budget. The interview answers nothing while the plan that stood
    is out of force (``plan_stale``, cause ``cap``); when the replacement
    stands, the prompt that waited is stale for good, the session follows the
    replacement from its first funnel, and what the person answered under the
    plan that stood is kept."""
    trip = book.trip
    context = book.fixtured("context.json")["funnels"][0]
    funnel = book.fixtured("pe-07.json")["funnels"][0]
    other = l3_visual("f02", book.aliases[STREET], [book.aliases[P02]])
    # Twelve steps: two funnels of four and the trip context of four.
    book.plan(context, funnel, other, active=["f01", "f02"])
    shown = current(book)
    waiting = say(book, shown, option_ids=["s1_taste"], key=new_key())["next"]
    assert waiting["stage"] == 2
    first = held(book).plan
    assert first.input_hash

    # The revision moves and keeps eleven steps: the plan that stood does not
    # fit any more, and nothing is answered or shown until a plan stands.
    before = counts(trip)
    was = trip.current_revision
    with override_settings(MAX_SYSTEM_STEPS=11):
        assert move_on(trip) == was + 1
    error = refused(lambda: current(book), "plan_stale")
    assert error.details == {"reason": "stale", "cause": "cap"}
    assert counts(trip) == before

    # The replacement: one funnel and the context, eight steps, of the same
    # identity -- the topics, the scope and the language of the call did not
    # change. It is a new row that names the plan it took the place of, and
    # is not a reuse.
    versions = l3.Versions.current(L3_MODEL)
    applied = planning.apply(
        trip,
        l3_answer([context, funnel], active=["f01"]),
        model_call_ids=[uuid.uuid4()],
        model_id=versions.model_id,
        prompt_version=versions.prompt_version,
        config_version=versions.config_version,
    )
    assert applied.reused is False
    second = applied.plan
    assert (second.replacement, second.supersedes_id) == (1, first.pk)
    assert second.input_hash == first.input_hash

    # The person answers the prompt that waited under the plan that stood:
    # stale, and nothing of it is stored.
    before = counts(trip)
    error = refused(
        lambda: services.answer(
            book.trip,
            interaction_id=waiting["interaction_id"],
            question_version=waiting["question_version"],
            option_ids=["s2_spicy"],
            idempotency_key=new_key(),
        ),
        "stale_interaction",
    )
    assert error.details is None
    assert counts(trip) == before

    # The interview goes on under the replacement, from its first prompt; the
    # two prompts displayed under the plan that stood are not refunded, its
    # hold was released and the replacement's funnel reserved four.
    fresh = current(book)
    assert (fresh["stage"], fresh["kind"]) == (1, "impression")
    session = held(book)
    assert (session.plan_id, session.status) == (second.id, "open")
    assert (session.steps_displayed, session.steps_reserved) == (3, 3)
    assert (session.position, session.funnels_started) == (1, 1)
    assert Interaction.objects.filter(trip=trip, pending=True).count() == 1
    assert Answer.objects.filter(trip=trip).count() == 1
