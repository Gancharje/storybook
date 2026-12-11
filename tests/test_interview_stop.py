"""Stop and resume (``interview.services``), and the story.

A stop is written before anything else is answered or shown: an answer or a
display that comes after it is refused until a person resumes, explicitly, and
only while the plan of the trip is in force. A story is what the person typed,
kept as typed: it counts as no question, and it is kept while the interview is
stopped.

The photos are real uploads and the plan is made through ``planning.apply``
from the synthetic ``pe-07`` of the handoff. No model is called.
"""

from __future__ import annotations

import contextlib
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from functools import partial

import psycopg
import pytest
from django.db import connection, transaction

from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.test_assets_services import WAITING_FOR_A_LOCK
from tests.test_interview_kit import (
    MEMORY,
    PHOTOS,
    TOPIC,
    counts,
    current,
    delta,
    first_option,
    new_key,
    option,
    refused,
    say,
    session_of,
    waiting,
    walk,
)
from tests.test_interview_kit import book as book
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_interview_kit import spicy as spicy
from travelbook.core.errors import ApiError
from travelbook.interview import services
from travelbook.interview.models import Answer, Session
from travelbook.trips import services as trips

# The fixtures of these tests pay the stand-in calls of L2 through the real
# job's path, and the handler refuses a paid call inside a transaction: the
# tests run outside one, as the tests of L1 and L2 do.
pytestmark = [pytest.mark.django_db, runs_the_handler]

OPEN, STOPPED, FINISHED = Session.Status.values
STEPS = services.STEPS
STORY = "  We sat by the water\nuntil the light went.  "


def state_of(book, *, stopped: bool, finished: bool, allowed: bool, progress: dict) -> dict:
    """The state of the trip's interview as the services answer it."""
    return {
        "stopped": stopped,
        "finished": finished,
        "resume_allowed": allowed,
        "progress": progress,
        "revision": book.trip.current_revision,
    }


NOTHING = {"answered": 0, "remaining": 0, "stage": ""}
FIRST = {"answered": 0, "remaining": 4, "stage": "Тема 1 из 1 · этап 1 из 4"}


# --- A stop -------------------------------------------------------------------


def test_a_stop_before_anything_was_shown_begins_the_session_stopped(book):
    """Stopped before the trip has a plan: the session of the trip is what the
    stop wrote, and the plan that arrives later shows nothing."""
    stopped = services.stop(book.trip)
    assert stopped == {
        "state": state_of(book, stopped=True, finished=False, allowed=False, progress=NOTHING)
    }

    book.plan(book.fixtured("pe-07.json")["funnels"][0], active=["f01"])
    before = counts(book.trip)
    for _ in range(3):
        assert current(book) is None
    session = session_of(book)
    assert (session.status, session.funnel_id, session.stage) == (STOPPED, None, None)
    assert (session.steps_reserved, session.steps_displayed) == (0, 0)
    assert counts(book.trip) == before


def test_after_a_stop_nothing_is_answered_and_nothing_is_displayed(spicy):
    shown = current(spicy)
    before = counts(spicy.trip)
    stopped = services.stop(spicy.trip, expected_revision=shown["revision"])
    assert stopped == {
        "state": state_of(book=spicy, stopped=True, finished=False, allowed=True, progress=FIRST)
    }

    # The screen asks again, ten times: nothing, and nothing charged.
    for _ in range(10):
        assert services.interaction(spicy.trip) is None
    error = refused(say, "stopped", 409, spicy, shown, option_ids=["s1_taste"])
    assert error.details is None
    assert counts(spicy.trip) == before
    session = session_of(spicy)
    assert (session.steps_reserved, session.steps_displayed) == (3, 1)
    # The prompt that waited still waits: nothing moved past it.
    assert waiting(spicy).question_version == shown["question_version"]


def test_an_old_page_cannot_open_the_interview_again_only_a_resume_does(spicy):
    shown = current(spicy)
    before = counts(spicy.trip)
    services.stop(spicy.trip)

    # The page that still shows the prompt sends its answer, twice, and asks
    # for its screen again: refused, and nothing is shown.
    for _ in range(2):
        refused(say, "stopped", 409, spicy, shown, option_ids=["s1_taste"])
        assert services.interaction(spicy.trip) is None
    assert session_of(spicy).status == STOPPED
    assert counts(spicy.trip) == before

    resumed = services.resume(spicy.trip, expected_revision=shown["revision"])
    assert resumed == {
        "state": state_of(book=spicy, stopped=False, finished=False, allowed=False, progress=FIRST)
    }
    # The prompt that waited is the one shown again: the same interaction,
    # displayed once and charged once.
    again = current(spicy)
    assert again == shown
    assert counts(spicy.trip) == before
    assert waiting(spicy).question_version == shown["question_version"]
    say(spicy, again, option_ids=["s1_taste"])
    assert current(spicy)["stage"] == 2


def test_a_replay_after_a_stop_is_409_stopped_with_no_receipt_and_no_next(spicy):
    """Spec/01: an ordinary prompt answer is refused by stop, replay included."""
    shown = current(spicy)
    key = new_key()
    say(spicy, shown, option_ids=["s1_taste"], key=key)
    services.stop(spicy.trip)
    before = counts(spicy.trip)

    error = refused(say, "stopped", 409, spicy, shown, option_ids=["s1_taste"], key=key)
    assert (error.message, error.details) == (services.STOPPED_MESSAGE, None)
    refused(say, "stopped", 409, spicy, shown, option_ids=["other"], key=key)
    refused(say, "stopped", 409, spicy, shown, option_ids=["s1_taste"], key=new_key())
    assert counts(spicy.trip) == before
    assert session_of(spicy).status == STOPPED


def test_a_stopped_interview_is_not_resumed_while_no_plan_is_in_force(book):
    services.stop(book.trip)
    assert services.state(book.trip)["resume_allowed"] is False
    error = refused(services.resume, "conflict", 409, book.trip)
    assert error.details == {"reason": "not_allowed_now"}
    assert session_of(book).status == STOPPED

    # A plan is in force now: allowed, and still nothing is shown until asked.
    book.plan(book.fixtured("pe-07.json")["funnels"][0], active=["f01"])
    assert services.state(book.trip)["resume_allowed"] is True
    assert current(book) is None
    opened = services.resume(book.trip)
    assert opened["state"]["stopped"] is False
    assert current(book)["stage"] == 1


def test_a_stopped_interview_is_not_resumed_once_its_plan_is_stale(spicy):
    current(spicy)
    services.stop(spicy.trip)
    # A photo is added: the trip moves on, and the plan it had is stale.
    spicy.extend(PHOTOS[2])
    state = services.state(spicy.trip)
    assert (state["stopped"], state["resume_allowed"]) == (True, False)
    error = refused(services.resume, "conflict", 409, spicy.trip)
    assert error.details == {"reason": "not_allowed_now"}
    assert session_of(spicy).status == STOPPED
    assert services.interaction(spicy.trip) is None


def test_a_resume_of_an_interview_whose_budget_is_spent_changes_nothing(spicy):
    """The plan is in force and the interview is stopped, but the walk has
    nothing left to show: the prompt that waited is stale for good and the
    budget of steps is spent. Resuming it would end the interview at once, so
    it is refused -- by the walk's own answer, the room test, with the plan
    in force -- and changes nothing."""
    shown = current(spicy)
    say(spicy, shown, option_ids=["s1_taste"])
    services.stop(spicy.trip)
    # A photo is added: the trip is grouped and planned again, and the budget
    # of the revision is spent.
    spicy.extend(PHOTOS[2])
    spicy.group(spicy.uploads)
    spicy.plan(spicy.fixtured("pe-07.json")["funnels"][0], active=["f01"])
    revisions = spicy.trip.revisions
    tighter = {
        **revisions.get(number=spicy.trip.current_revision).limits,
        "max_system_steps": 5,
    }
    revisions.filter(number=spicy.trip.current_revision).update(limits=tighter)
    # Pinned premise: the plan holds its one funnel under the tightened
    # budget, so the refusal below is the room test, not a missing plan.
    assert services.planning.in_force(spicy.trip) is not None
    before = counts(spicy.trip)

    error = refused(services.resume, "conflict", 409, spicy.trip)

    assert error.details == {"reason": "not_allowed_now"}
    assert session_of(spicy).status == STOPPED
    assert counts(spicy.trip) == before
    # With the budget of the revision as it was, the resume is taken.
    revisions.filter(number=spicy.trip.current_revision).update(
        limits=revisions.get(number=spicy.trip.current_revision - 1).limits
    )
    opened = services.resume(spicy.trip)
    assert opened["state"]["stopped"] is False


def test_the_state_does_not_offer_a_resume_the_walk_has_no_room_for(spicy):
    """The plan is in force and the interview is stopped, but the session
    cannot fit under it: what was displayed and the four steps of the next
    funnel are past the budget of the revision. ``resume`` refuses such a
    resume, and ``state`` refuses to offer it: ``resume_allowed`` is the very
    test ``resume`` refuses by, so a resume button never promises a 409."""
    shown = current(spicy)
    assert shown is not None
    # Another plan takes the place of the one the prompt waited under: the
    # prompt is stale for good, and the walk would start the replacement from
    # its first funnel. The budget of the revision keeps four steps -- the
    # funnel fits, the one displayed step and the funnel together do not.
    spicy.extend(PHOTOS[2])
    spicy.group(spicy.uploads)
    spicy.plan(spicy.fixtured("pe-07.json")["funnels"][0], active=["f01"])
    revisions = spicy.trip.revisions
    tighter = {
        **revisions.get(number=spicy.trip.current_revision).limits,
        "max_system_steps": STEPS,
    }
    revisions.filter(number=spicy.trip.current_revision).update(limits=tighter)
    # Pinned premise: "no plan in force" refuses the same way "no room" does;
    # here the plan is in force, and the refusal below is the room's.
    assert services.planning.in_force(spicy.trip) is not None
    services.stop(spicy.trip)

    state = services.state(spicy.trip)
    assert (state["stopped"], state["resume_allowed"]) == (True, False)
    before = counts(spicy.trip)
    error = refused(services.resume, "conflict", 409, spicy.trip)
    assert error.details == {"reason": "not_allowed_now"}
    assert session_of(spicy).status == STOPPED
    assert counts(spicy.trip) == before

    # With the budget of the revision as it was, the resume is worth it, and
    # the state says so before it is asked.
    revisions.filter(number=spicy.trip.current_revision).update(
        limits=revisions.get(number=spicy.trip.current_revision - 1).limits
    )
    assert services.state(spicy.trip)["resume_allowed"] is True
    opened = services.resume(spicy.trip)
    assert opened["state"]["stopped"] is False
    assert current(spicy)["stage"] == 1


def test_a_resume_of_an_interview_that_is_not_stopped_is_409_and_a_stop_may_come_twice(spicy):
    current(spicy)
    before = counts(spicy.trip)
    error = refused(services.resume, "conflict", 409, spicy.trip)
    assert error.details is None
    assert session_of(spicy).status == OPEN

    first = services.stop(spicy.trip)
    assert services.stop(spicy.trip) == first
    assert services.interaction(spicy.trip) is None
    assert counts(spicy.trip) == before


def test_a_finished_interview_is_not_stopped_and_cannot_be_resumed(spicy):
    """A session has one status: once finished, a stop changes nothing, and
    nothing is left to resume."""
    walk(spicy, first_option)
    finished = services.state(spicy.trip)
    assert (finished["finished"], finished["stopped"], finished["resume_allowed"]) == (
        True,
        False,
        False,
    )
    assert services.stop(spicy.trip) == {"state": finished}
    refused(services.resume, "conflict", 409, spicy.trip)
    assert services.state(spicy.trip) == finished
    assert session_of(spicy).status == FINISHED


def test_a_stop_or_a_resume_that_names_a_revision_the_trip_has_left_changes_nothing(spicy):
    shown = current(spicy)
    spicy.extend(PHOTOS[2])
    moved = spicy.trip.current_revision
    for command in (services.stop, services.resume):
        error = refused(
            partial(command, spicy.trip, expected_revision=shown["revision"]), "conflict", 409
        )
        assert error.details == {"revision": moved, "expected_revision": shown["revision"]}
    assert session_of(spicy).status == OPEN


def test_the_moments_of_a_stop_and_of_a_resume_are_written(spicy, monkeypatch):
    """The actual transitions write their moments; repeated commands do not."""
    current(spicy)
    first = datetime(2026, 1, 1, tzinfo=UTC)
    clock = [first]
    monkeypatch.setattr(services.timezone, "now", lambda: clock[0])

    stopped = services.stop(spicy.trip)
    session = session_of(spicy)
    assert (session.status, session.stopped_at, session.resumed_at) == (STOPPED, first, None)

    clock[0] += timedelta(seconds=1)
    assert services.stop(spicy.trip) == stopped
    session.refresh_from_db()
    assert (session.status, session.stopped_at, session.resumed_at) == (STOPPED, first, None)

    clock[0] += timedelta(seconds=1)
    resumed = clock[0]
    services.resume(spicy.trip)
    session.refresh_from_db()
    assert (session.status, session.stopped_at, session.resumed_at) == (OPEN, first, resumed)

    clock[0] += timedelta(seconds=1)
    refused(services.resume, "conflict", 409, spicy.trip)
    session.refresh_from_db()
    assert (session.status, session.stopped_at, session.resumed_at) == (OPEN, first, resumed)

    clock[0] += timedelta(seconds=1)
    stopped_again = clock[0]
    services.stop(spicy.trip)
    session.refresh_from_db()
    assert (session.status, session.stopped_at, session.resumed_at) == (
        STOPPED,
        stopped_again,
        resumed,
    )

    clock[0] += timedelta(seconds=1)
    services.resume(spicy.trip)
    session.refresh_from_db()
    assert (session.status, session.stopped_at, session.resumed_at) == (
        OPEN,
        stopped_again,
        clock[0],
    )


@pytest.mark.parametrize("command", (services.stop, services.resume))
@pytest.mark.parametrize("value", ("1", True, 0), ids=["a string", "a flag", "zero"])
def test_a_revision_that_is_not_a_whole_number_is_400(spicy, command, value):
    current(spicy)
    error = refused(partial(command, spicy.trip, expected_revision=value), "invalid", 400)
    assert error.details == {"expected_revision": ["Send a whole number of 1 or more."]}
    assert session_of(spicy).status == OPEN


@pytest.mark.django_db(transaction=True)
def test_an_answer_that_waits_while_a_stop_is_written_is_refused_when_the_stop_lands(spicy):
    """The order forced: one request holds the row of the trip and writes the
    stop; an answer to the prompt that was current arrives and waits for the
    lock; when the stop is committed, the answer finds the interview stopped."""
    shown = current(spicy)
    outcome = {}

    def attempt():
        try:
            outcome["answer"] = services.answer(
                spicy.trip,
                interaction_id=shown["interaction_id"],
                question_version=shown["question_version"],
                option_ids=["s1_taste"],
                idempotency_key=new_key(),
            )
        except ApiError as error:
            outcome["refused"] = (error.status, error.code, error.details)
        finally:
            # Each thread has its own connection; the teardown needs it closed.
            connection.close()

    # Asked through a connection of its own: inside a transaction that began
    # earlier, pg_stat_activity does not list a session that started later.
    watcher = psycopg.connect(**connection.get_connection_params(), autocommit=True)
    with contextlib.closing(watcher):
        other = threading.Thread(target=attempt)
        try:
            with transaction.atomic():
                services.stop(spicy.trip)
                other.start()
                deadline = time.monotonic() + 60
                while not watcher.execute(WAITING_FOR_A_LOCK).fetchone()[0]:
                    assert other.is_alive() and time.monotonic() < deadline, outcome
                    time.sleep(0.05)
        finally:
            # Committed: the thread ends.
            if other.ident is not None:
                other.join(60)
    assert not other.is_alive()
    assert outcome == {"refused": (409, "stopped", None)}
    session = session_of(spicy)
    assert (session.status, session.steps_displayed) == (STOPPED, 1)
    assert Answer.objects.filter(trip=spicy.trip).count() == 0


# --- A story ------------------------------------------------------------------


def test_a_story_is_kept_as_typed_and_counts_as_no_question(book):
    """Before the plan: kept verbatim -- the spaces and the line break too --
    and nothing reserved, nothing displayed."""
    before = counts(book.trip)
    kept = services.story(book.trip, text=STORY, idempotency_key=new_key())
    uuid.UUID(kept["answer_id"])
    assert set(kept) == {"answer_id", "job_state"}
    assert kept["job_state"]["pending"] == 1
    (row,) = Answer.objects.filter(trip=book.trip)
    assert (row.kind, row.status, row.text) == ("story", "answered", STORY)
    assert (row.interaction_id, row.hero_ref, row.option_ids) == (None, "", [])
    assert (row.topic_ref, row.memory_ref) == ("", "")
    assert delta(before, counts(book.trip)) == (1, 0, 1, 0, 0, 0)
    session = session_of(book)
    assert (session.status, session.steps_reserved, session.steps_displayed) == (OPEN, 0, 0)
    assert services.state(book.trip) == state_of(
        book, stopped=False, finished=False, allowed=False, progress=NOTHING
    )

    # The plan arrives: the interview begins at its first question.
    book.plan(book.fixtured("pe-07.json")["funnels"][0], active=["f01"])
    shown = current(book)
    assert shown["progress"]["answered"] == 0
    assert (session_of(book).steps_reserved, session_of(book).steps_displayed) == (3, 1)


def test_a_story_does_not_move_the_interview(spicy):
    shown = current(spicy)
    before = counts(spicy.trip)
    kept = services.story(spicy.trip, text="A story in my own words.", idempotency_key=new_key())
    assert current(spicy) == shown
    assert delta(before, counts(spicy.trip)) == (0, 0, 1, 0, 0, 0)
    assert Answer.objects.get(id=kept["answer_id"]).session_id == session_of(spicy).pk


def test_a_story_may_say_what_it_is_about_and_nothing_else(book):
    book.remember()
    topic, memory = book.aliases[TOPIC], book.aliases[MEMORY]
    kept = services.story(
        book.trip,
        text="О еде и о дороге.",
        topic_ref=topic,
        memory_ref=memory,
        idempotency_key=new_key(),
    )
    (row,) = Answer.objects.filter(id=kept["answer_id"])
    assert (row.topic_ref, row.memory_ref) == (topic, memory)

    before = counts(book.trip)
    for member, bad in (
        ("topic_ref", "topic:made-up"),
        ("topic_ref", memory),
        ("memory_ref", "memory:made-up"),
        ("memory_ref", topic),
    ):
        error = refused(
            services.story,
            "invalid_input",
            422,
            book.trip,
            text="Своими словами.",
            idempotency_key=new_key(),
            **{member: bad},
        )
        assert list(error.details) == [member], error.payload()
    error = refused(
        services.story,
        "invalid",
        400,
        book.trip,
        text="Своими словами.",
        topic_ref=5,
        idempotency_key=new_key(),
    )
    assert error.details == {"topic_ref": ["Send a string."]}
    assert counts(book.trip) == before


@pytest.mark.parametrize(
    ("text", "status", "code"),
    [
        (None, 400, "invalid"),
        ("", 422, "invalid_input"),
        ("   \n ", 422, "invalid_input"),
        (chr(0x200B), 422, "invalid_input"),
        (5, 400, "invalid"),
    ],
    ids=["absent", "empty", "blank", "format characters only", "not a string"],
)
def test_a_story_without_words_is_refused(book, text, status, code):
    before = counts(book.trip)
    error = refused(services.story, code, status, book.trip, text=text, idempotency_key=new_key())
    assert list(error.details) == ["text"]
    assert counts(book.trip) == before


def test_a_story_is_no_longer_than_the_revision_of_the_trip_keeps(book):
    limit = trips.limits_of(book.trip).max_story_chars
    edge = "с" * limit
    services.story(book.trip, text=edge, idempotency_key=new_key())
    too_long = services.TEXT_TOO_LONG.format(limit=limit)
    error = refused(
        services.story, "invalid_input", 422, book.trip, text=f"{edge}с", idempotency_key=new_key()
    )
    assert (error.message, error.details) == (too_long, {"text": [too_long]})
    assert Answer.objects.filter(trip=book.trip).count() == 1


def test_a_story_that_cannot_be_stored_is_refused_and_line_breaks_are_words(book):
    for bad, code_point in (
        ("\ud800", "U+D800"),
        ("a\x00b", "U+0000"),
        ("a\x07b", "U+0007"),
        ("a\u202eb", "U+202E"),
        # Every format character: the soft hyphen and the zero-width ones too.
        # And of two refused in one text, the first is named.
        ("a\u00adb", "U+00AD"),
        ("a\u200bb", "U+200B"),
        ("a\u200cb", "U+200C"),
        ("a\u202eb\u00adc", "U+202E"),
        ("a\u00adb\u202ec", "U+00AD"),
    ):
        error = refused(
            services.story, "invalid_input", 422, book.trip, text=bad, idempotency_key=new_key()
        )
        assert error.details == {"text": [f"{services.TEXT_UNSTORABLE} ({code_point})"]}
    kept = services.story(book.trip, text="Строка\nтаб\tвозврат\r", idempotency_key=new_key())
    assert Answer.objects.get(id=kept["answer_id"]).text == "Строка\nтаб\tвозврат\r"
    # The session refuses every format character, as the base does (PR-12):
    # the joiners that hold a family emoji together, by name.
    error = refused(
        services.story,
        "invalid_input",
        422,
        book.trip,
        text="семья 👨\u200d👩\u200d👧 у воды",
        idempotency_key=new_key(),
    )
    assert error.details == {"text": [f"{services.TEXT_UNSTORABLE} (U+200D)"]}


# The cue of the last stage answers with free text too: one rule for both.


def to_the_cue(spicy) -> dict:
    """Answer the three stages before the cue and return the prompt that asks
    for words."""
    option(spicy, "s1_taste")
    option(spicy, "s2_spicy")
    say(spicy, asset_id=current(spicy)["photos"][0]["ref"])
    shown = current(spicy)
    assert (shown["stage"], shown["free_text"]) == (4, True)
    return shown


def test_a_cue_is_no_longer_than_the_revision_of_the_trip_keeps(spicy):
    shown = to_the_cue(spicy)
    limit = trips.limits_of(spicy.trip).max_story_chars
    before = counts(spicy.trip)
    error = refused(say, "invalid_input", 422, spicy, shown, text="с" * (limit + 1))
    too_long = services.TEXT_TOO_LONG.format(limit=limit)
    assert (error.message, error.details) == (too_long, {"text": [too_long]})
    assert counts(spicy.trip) == before
    # The prompt still waits: nothing was stored and nothing moved.
    assert current(spicy) == shown


def test_a_cue_that_cannot_be_stored_is_refused(spicy):
    shown = to_the_cue(spicy)
    before = counts(spicy.trip)
    for bad, code_point in (
        ("\ud800", "U+D800"),
        ("a\x00b", "U+0000"),
        ("a\u202eb", "U+202E"),
    ):
        error = refused(say, "invalid_input", 422, spicy, shown, text=bad)
        assert error.details == {"text": [f"{services.TEXT_UNSTORABLE} ({code_point})"]}
    error = refused(say, "invalid_input", 422, spicy, shown, text=chr(0x200B))
    assert error.details == {"text": [services.EMPTY_TEXT]}
    assert counts(spicy.trip) == before
    assert current(spicy) == shown


def test_no_more_stories_than_the_revision_of_the_trip_keeps(book):
    """The cap is the one the revision was made under, not the configuration."""
    revisions = book.trip.revisions
    tighter = {
        **revisions.get(number=book.trip.current_revision).limits,
        "max_story_submissions": 2,
    }
    revisions.filter(number=book.trip.current_revision).update(limits=tighter)
    for number in range(2):
        services.story(book.trip, text=f"Рассказ {number}.", idempotency_key=new_key())
    error = refused(
        services.story, "invalid_input", 422, book.trip, text="Ещё один.", idempotency_key=new_key()
    )
    assert (error.message, error.details) == (
        "This trip already keeps its 2 stories.",
        {"text": ["This trip already keeps its 2 stories."]},
    )
    assert Answer.objects.filter(trip=book.trip).count() == 2


def test_a_story_sent_again_under_its_key_is_one_story_and_another_body_under_it_is_409(book):
    key = new_key()
    first = services.story(book.trip, text="Told once.", idempotency_key=key)
    assert services.story(book.trip, text="Told once.", idempotency_key=key) == {
        **first,
        "replayed": True,
    }
    error = refused(
        services.story, "conflict", 409, book.trip, text="Told twice.", idempotency_key=key
    )
    assert error.details is None
    assert [row.text for row in Answer.objects.filter(trip=book.trip)] == ["Told once."]


def test_a_key_is_one_key_for_the_whole_trip_whatever_it_was_used_for(spicy):
    key = new_key()
    first = say(spicy, option_ids=["s1_taste"], key=key)
    error = refused(
        services.story, "conflict", 409, spicy.trip, text="Своими словами.", idempotency_key=key
    )
    assert error.details is None
    # And the other way round: the key of a story is not the key of an answer.
    other = new_key()
    kept = services.story(spicy.trip, text="Своими словами.", idempotency_key=other)
    refused(say, "conflict", 409, spicy, option_ids=["s2_spicy"], key=other)
    assert services.story(spicy.trip, text="Своими словами.", idempotency_key=other) == {
        **kept,
        "replayed": True,
    }
    uuid.UUID(first["answer_id"])
    uuid.UUID(kept["answer_id"])


def test_a_story_that_names_a_revision_the_trip_has_left_is_409_and_keeps_nothing(spicy):
    shown = current(spicy)
    spicy.extend(PHOTOS[2])
    before = counts(spicy.trip)
    error = refused(
        services.story,
        "conflict",
        409,
        spicy.trip,
        text="Своими словами.",
        idempotency_key=new_key(),
        expected_revision=shown["revision"],
    )
    assert error.details == {
        "revision": spicy.trip.current_revision,
        "expected_revision": shown["revision"],
    }
    assert counts(spicy.trip) == before


def test_a_story_after_a_stop_is_kept_and_does_not_resume_the_interview(spicy):
    shown = current(spicy)
    services.stop(spicy.trip)
    before = counts(spicy.trip)
    kept = services.story(spicy.trip, text="Told later.", idempotency_key=new_key())
    assert delta(before, counts(spicy.trip)) == (0, 0, 1, 0, 0, 0)
    state = services.state(spicy.trip)
    assert (state["stopped"], state["resume_allowed"]) == (True, True)
    assert current(spicy) is None
    assert Answer.objects.get(id=kept["answer_id"]).session_id == session_of(spicy).pk
    # The prompt that waited still waits for the resume.
    assert waiting(spicy).question_version == shown["question_version"]


def test_a_story_is_kept_after_the_interview_is_finished_and_does_not_reopen_it(spicy):
    walk(spicy, first_option)
    before = counts(spicy.trip)
    services.story(spicy.trip, text="And afterwards.", idempotency_key=new_key())
    assert delta(before, counts(spicy.trip)) == (0, 0, 1, 0, 0, 0)
    assert session_of(spicy).status == FINISHED
    assert services.state(spicy.trip)["finished"] is True
    assert current(spicy) is None
