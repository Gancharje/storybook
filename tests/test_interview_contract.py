"""The shape PR-12 reads: the cases of ``tests/test_api_interview.py`` (lane E,
written against its stand-in of the six functions) that need no LLM, run
against the functions themselves. What is the API's own is not repeated here:
401, the CSRF check, the 404 for somebody else's trip, 405, a body that is not
a JSON object.

Where the functions part ways with the stand-in, the test follows the spec of
PR-11 and says so:

* ``interaction`` raises the barrier of the plan (409) for a trip that is not
  planned; the stand-in shows nothing and says so in the state.
* Every way of not answering (skip, unknown, declined, not tried, not
  applicable) is taken on any question; the stand-in takes the one of the step.
* A session has one status: an interview that is finished is not stopped by a
  stop and is not resumed; the stand-in lets a stop and a resume follow.

The photos are real uploads and the plan is made through ``planning.apply``
from the synthetic ``pe-07`` of the handoff. No model is called.
"""

from __future__ import annotations

import uuid

import pytest

from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.test_interview_kit import (
    MEMORY,
    PHOTOS,
    TOPIC,
    counts,
    current,
    delta,
    first_option,
    new_key,
    refused,
    say,
    session_of,
)
from tests.test_interview_kit import book as book
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_interview_kit import spicy as spicy
from travelbook.interview import services
from travelbook.interview.models import Answer, Interaction, Session

# The fixtures of these tests pay the stand-in calls of L2 through the real
# job's path, and the handler refuses a paid call inside a transaction: the
# tests run outside one, as the tests of L1 and L2 do.
pytestmark = [pytest.mark.django_db, runs_the_handler]

KEY = "a-key-made-for-one-command"
OPEN, STOPPED, FINISHED = Session.Status.values

# What the screen reads, key by key.
SHOWN = {
    "interaction_id",
    "question_version",
    "stage",
    "stage_label",
    "kind",
    "question",
    "options",
    "photos",
    "context_only",
    "multiple",
    "skip",
    "free_text",
    "progress",
    "stopped",
    "story_open",
    "revision",
}
STATE = {"stopped", "finished", "resume_allowed", "progress", "revision"}


def answer(trip, key=KEY, **body) -> dict:
    """``services.answer`` with what a body holds; what it leaves out is left out."""
    return services.answer(trip, idempotency_key=key, **body)


def story(trip, key=KEY, **body) -> dict:
    """``services.story`` the same way."""
    return services.story(trip, idempotency_key=key, **body)


def sent(shown: dict) -> dict:
    """The members of a body that name the prompt ``shown``."""
    return {
        "interaction_id": shown["interaction_id"],
        "question_version": shown["question_version"],
    }


# --------------------------------------------------------------- what is read --


def test_what_is_read_is_what_the_session_shows_and_the_state_it_is_in(spicy):
    current_ = services.interaction(spicy.trip)
    before = counts(spicy.trip)
    assert set(current_) == SHOWN
    assert services.state(spicy.trip) == {
        "stopped": False,
        "finished": False,
        "resume_allowed": False,
        "progress": current_["progress"],
        "revision": spicy.trip.current_revision,
    }
    # A retrieval is idempotent: read again, and nothing is stored and nothing moves.
    assert services.interaction(spicy.trip) == current_
    assert counts(spicy.trip) == before

    # What the screen reads out of it, member by member.
    uuid.UUID(current_["interaction_id"])
    # A whole number a JavaScript number carries whole: below 2**53.
    assert type(current_["question_version"]) is int
    assert 1 <= current_["question_version"] < 2**53
    assert set(current_["progress"]) == {"answered", "remaining", "stage"}
    assert [set(entry) for entry in current_["options"]] == [{"id", "label"}] * len(
        current_["options"]
    )
    assert (current_["skip"], current_["stopped"], current_["story_open"]) == ("skip", False, False)
    assert (current_["multiple"], current_["free_text"], current_["revision"]) == (
        False,
        False,
        spicy.trip.current_revision,
    )
    assert (current_["stage"], current_["stage_label"], current_["kind"]) == (
        1,
        "Первое впечатление",
        "impression",
    )
    say(spicy, current_, option_ids=["s1_taste"])
    say(spicy, option_ids=["s2_spicy"])
    hero = current(spicy)
    assert (hero["stage"], hero["stage_label"], hero["kind"]) == (3, "Главное фото", "hero")
    # A leading-photo stage is not a context-only frame.
    assert hero["context_only"] is False
    assert len(hero["photos"]) >= 1
    assert [set(photo) for photo in hero["photos"]] == [{"ref", "thumb_url", "alt"}] * len(
        hero["photos"]
    )
    say(spicy, asset_id=hero["photos"][0]["ref"])
    memory = current(spicy)
    assert (memory["stage"], memory["kind"], memory["free_text"], memory["story_open"]) == (
        4,
        "memory",
        True,
        True,
    )
    assert memory["question"]


def test_when_nothing_is_shown_the_state_says_why(spicy):
    services.stop(spicy.trip)
    assert services.interaction(spicy.trip) is None
    state = services.state(spicy.trip)
    assert set(state) == STATE
    assert state["stopped"] is True and state["resume_allowed"] is True


def test_nothing_is_shown_before_the_plan_of_the_trip_is_in_force(book):
    """Here the functions part ways with the stand-in, which shows nothing and
    says so in the state: the barrier of the plan is the answer, and nothing
    is stored. ``state`` raises no barrier: it says what the session holds."""
    before = counts(book.trip)
    refused(services.interaction, "not_planned", 409, book.trip)
    assert counts(book.trip) == before
    assert services.state(book.trip) == {
        "stopped": False,
        "finished": False,
        "resume_allowed": False,
        "progress": {"answered": 0, "remaining": 0, "stage": ""},
        "revision": book.trip.current_revision,
    }


# -------------------------------------------------------------------- answer --


def test_an_answer_is_stored_and_answered_with_its_id_and_what_is_shown_next(spicy):
    shown = current(spicy)
    result = answer(
        spicy.trip, **sent(shown), option_ids=["s1_taste"], expected_revision=shown["revision"]
    )
    uuid.UUID(result["answer_id"])
    assert result == {"answer_id": result["answer_id"], "next": current(spicy), "job_state": None}
    assert result["next"]["interaction_id"] != shown["interaction_id"]
    # The prompt stopped waiting when its answer was written; the next one waits.
    (stored,) = Answer.objects.filter(id=result["answer_id"])
    assert (stored.interaction_id, stored.interaction.answered_at) == (
        uuid.UUID(shown["interaction_id"]),
        stored.created_at,
    )
    assert not stored.interaction.pending
    (next_,) = Interaction.objects.filter(trip=spicy.trip, pending=True)
    assert next_.answered_at is None


def test_the_members_a_command_leaves_out_reach_the_service_empty(spicy):
    shown = current(spicy)
    before = counts(spicy.trip)
    # Nothing chosen: refused, and nothing stored.
    error = refused(answer, "invalid_input", 422, spicy.trip, **sent(shown))
    assert error.details == {"option_ids": [services.EMPTY_ANSWER]}
    assert counts(spicy.trip) == before


@pytest.mark.parametrize(
    "key",
    [None, "", "x" * 129, "a key with spaces", "clé"],
    ids=["absent", "empty", "too long", "a space", "not ASCII"],
)
def test_the_idempotency_key_must_be_a_key(spicy, key):
    shown = current(spicy)
    before = counts(spicy.trip)
    for call, body in ((answer, sent(shown)), (story, {"text": "A story."})):
        error = refused(call, "invalid", 400, spicy.trip, key=key, **body)
        assert (error.message, error.details) == (
            services.KEY_MESSAGE,
            {"Idempotency-Key": [services.KEY_MESSAGE]},
        )
    assert counts(spicy.trip) == before


def test_a_key_of_128_characters_is_a_key_and_one_command(spicy):
    """The cap is the one of the whole project (``trips.rules``): a key of
    exactly 128 characters is taken, and is the same command sent again."""
    shown = current(spicy)
    key = "k" * 128
    body = {**sent(shown), "option_ids": ["s1_taste"], "expected_revision": shown["revision"]}
    first = answer(spicy.trip, key=key, **body)
    assert answer(spicy.trip, key=key, **body) == {**first, "replayed": True}
    (stored,) = Answer.objects.filter(trip=spicy.trip)
    assert stored.idempotency_key == key


# ---------------------------------------------------------- a second request --


def test_the_same_key_and_body_answer_the_first_result_again_and_store_once(spicy):
    shown = current(spicy)
    body = {**sent(shown), "option_ids": ["s1_taste"]}
    before = counts(spicy.trip)
    first = answer(spicy.trip, **body)
    assert answer(spicy.trip, **body) == {**first, "replayed": True}
    assert delta(before, counts(spicy.trip))[:3] == (0, 1, 1)


def test_the_same_key_with_another_body_is_409_and_stores_nothing(spicy):
    shown = current(spicy)
    key = new_key()
    answer(spicy.trip, key=key, **sent(shown), option_ids=["s1_taste"])
    before = counts(spicy.trip)
    error = refused(
        answer, "conflict", 409, spicy.trip, key=key, **sent(shown), option_ids=["s1_prices"]
    )
    assert (error.message, error.details) == (services.KEY_REUSE, None)
    assert counts(spicy.trip) == before


def test_a_replay_is_marked_and_a_first_result_is_not(spicy):
    """A command sent again under its key is answered with its first result,
    marked ``"replayed": True`` -- the header the API sets for the page comes
    from this member. A first result carries no marker."""
    shown = current(spicy)
    key = new_key()
    first = answer(spicy.trip, key=key, **sent(shown), option_ids=["s1_taste"])
    assert "replayed" not in first
    again = answer(spicy.trip, key=key, **sent(shown), option_ids=["s1_taste"])
    assert again == {**first, "replayed": True}

    story_key = new_key()
    told = story(spicy.trip, key=story_key, text="Told once.")
    assert "replayed" not in told
    assert story(spicy.trip, key=story_key, text="Told once.") == {**told, "replayed": True}


def test_a_second_story_under_the_same_key_is_one_story(spicy):
    first = story(spicy.trip, text="Told once.")
    assert story(spicy.trip, text="Told once.") == {**first, "replayed": True}
    assert [row.text for row in Answer.objects.filter(trip=spicy.trip)] == ["Told once."]


def test_an_expected_revision_of_the_empty_text_names_no_revision(spicy):
    """``""`` names no revision, the way the trips service reads it: the
    command is taken, in the revision the trip is in."""
    shown = current(spicy)
    given = answer(spicy.trip, **sent(shown), option_ids=["s1_taste"], expected_revision="")
    kept = Answer.objects.get(pk=uuid.UUID(given["answer_id"]))
    assert kept.revision.number == spicy.trip.current_revision

    kept_story = story(
        spicy.trip, key=new_key(), text="Told without a revision.", expected_revision=""
    )
    assert Answer.objects.get(pk=uuid.UUID(kept_story["answer_id"])).text.startswith("Told")


def test_a_replay_answers_with_the_state_where_the_first_answer_made_a_job(spicy):
    """A command sent again answers as the first one did: where the first
    answer asked for an extraction, the replay carries the state of the
    extractions as it stands now (PR-13); where it was a click, None.
    (T12 of the fix round) The state the replay carries is read under the
    NEWEST boundary's job: a story told after the cue is a boundary of its
    own that names every answer, so the replay of the cue carries the
    story's five pending answers, not the cue's four."""
    shown = current(spicy)
    key = new_key()
    first = say(spicy, shown, option_ids=["s1_taste"], key=key)
    assert first["job_state"] is None
    assert say(spicy, shown, option_ids=["s1_taste"], key=key)["job_state"] is None
    # The words of the last stage end the funnel: a job, and a state with it.
    say(spicy, current(spicy), option_ids=["s2_spicy"])
    say(spicy, current(spicy), asset_id=current(spicy)["photos"][0]["ref"])
    cue = current(spicy)
    key = new_key()
    ended = say(spicy, cue, text="Помню свет.", key=key)
    assert ended["job_state"]["pending"] == 4
    # A story is a boundary of its own, after the interview is over: it asks
    # for the one job that names every answer -- the newest one.
    services.story(spicy.trip, text="Ещё рассказ.", idempotency_key=new_key())
    # The replay names the interaction the cue had, and the state as the
    # newest boundary left it.
    replay = services.answer(
        spicy.trip,
        interaction_id=cue["interaction_id"],
        question_version=cue["question_version"],
        expected_revision=cue["revision"],
        text="Помню свет.",
        idempotency_key=key,
    )
    assert replay["answer_id"] == ended["answer_id"]
    assert replay["job_state"] is not None
    assert replay["job_state"]["pending"] == 5
    # The replay of a boundary carries the state and the replayed marker, and
    # no ``next``: what is shown next is the boundary's decision, and PR-15
    # builds on the shape being exactly these three members.
    assert set(replay) == {"answer_id", "job_state", "replayed"}


# ----------------------------------------------------------------- refusals --


def test_a_stale_interaction_is_409_with_its_code_and_nothing_is_stored(spicy):
    old = current(spicy)
    say(spicy, old, option_ids=["s1_taste"])
    second = current(spicy)
    before = counts(spicy.trip)
    error = refused(
        answer,
        "stale_interaction",
        409,
        spicy.trip,
        key=new_key(),
        **sent(old),
        option_ids=["s1_prices"],
    )
    assert error.details == {
        "interaction_id": second["interaction_id"],
        "question_version": second["question_version"],
    }
    assert counts(spicy.trip) == before


def test_a_stale_version_of_the_question_is_409_stale_as_well(spicy):
    shown = current(spicy)
    before = counts(spicy.trip)
    error = refused(
        answer, "stale_interaction", 409, spicy.trip, **{**sent(shown), "question_version": 9}
    )
    assert error.details == {
        "interaction_id": shown["interaction_id"],
        "question_version": shown["question_version"],
    }
    assert counts(spicy.trip) == before


def test_a_stale_revision_of_the_trip_is_409_with_the_details_of_the_trips_services(spicy):
    shown = current(spicy)
    spicy.extend(PHOTOS[2])  # the photo moves the trip to its next revision
    before = counts(spicy.trip)
    error = refused(
        answer,
        "conflict",
        409,
        spicy.trip,
        key=new_key(),
        **sent(shown),
        option_ids=["s1_taste"],
        expected_revision=shown["revision"],
    )
    assert error.details == {
        "revision": spicy.trip.current_revision,
        "expected_revision": shown["revision"],
    }
    assert counts(spicy.trip) == before


def test_an_unknown_choice_is_422_invalid_input_naming_the_member(spicy):
    shown = current(spicy)
    before = counts(spicy.trip)
    error = refused(
        answer, "invalid_input", 422, spicy.trip, **sent(shown), option_ids=["made-up-by-a-client"]
    )
    assert (error.message, error.details) == (
        services.NOT_OFFERED,
        {"option_ids": [services.NOT_OFFERED]},
    )
    assert counts(spicy.trip) == before


@pytest.mark.parametrize(
    ("choice", "member"),
    [
        ({"asset_id": "asset:not-in-the-plan"}, "asset_id"),
        ({"text": "Words the question did not ask for."}, "text"),
        ({"status": "answered"}, "status"),
        ({"status": "skip", "option_ids": ["s1_taste"]}, "status"),
        ({"option_ids": ["s1_taste", "s1_prices"]}, "option_ids"),
    ],
    ids=[
        "a photo it does not offer",
        "text it did not ask for",
        "a status that is no way of not answering",
        "a skip with an answer",
        "two options for one",
    ],
)
def test_what_the_question_does_not_offer_is_422(spicy, choice, member):
    shown = current(spicy)
    before = counts(spicy.trip)
    error = refused(answer, "invalid_input", 422, spicy.trip, **sent(shown), **choice)
    assert list(error.details) == [member]
    assert counts(spicy.trip) == before


@pytest.mark.parametrize(
    ("choice", "second"),
    [
        ({"option_ids": ["s1_taste"], "asset_id": "asset:p01"}, "asset_id"),
        ({"asset_id": "asset:p01", "option_ids": ["s1_taste"]}, "asset_id"),
        ({"option_ids": ["s1_taste"], "text": "Words."}, "text"),
        ({"text": "Words.", "option_ids": ["s1_taste"]}, "text"),
        ({"asset_id": "asset:p01", "text": "Words."}, "text"),
        ({"text": "Words.", "asset_id": "asset:p01"}, "text"),
    ],
    ids=[
        "options and a photo",
        "a photo and options",
        "options and words",
        "words and options",
        "a photo and words",
        "words and a photo",
    ],
)
def test_two_kinds_in_one_answer_are_422_naming_the_second(spicy, choice, second):
    """One kind in one answer (spec/02): options, or a photo, or words. The
    second kind given is named, in this order: options, photo, words."""
    shown = current(spicy)
    before = counts(spicy.trip)
    error = refused(answer, "invalid_input", 422, spicy.trip, **sent(shown), **choice)
    assert error.message == services.ONE_KIND
    assert list(error.details) == [second]
    assert counts(spicy.trip) == before


def test_an_answer_for_a_stopped_interview_is_409_stopped(spicy):
    shown = current(spicy)
    services.stop(spicy.trip)
    before = counts(spicy.trip)
    error = refused(answer, "stopped", 409, spicy.trip, **sent(shown), option_ids=["s1_taste"])
    # The 409 carries the sentence, not the bare code (the constant was
    # shadowed by the status value before).
    assert (error.message, error.details) == ("The interview is stopped.", None)
    assert counts(spicy.trip) == before


# -------------------------------------------------------------------- story --


def test_a_story_is_kept_verbatim_and_answered_with_its_id(spicy):
    text = "  We sat by the water\nuntil the light went.  "
    kept = story(spicy.trip, text=text, expected_revision=spicy.trip.current_revision)
    # The story is kept and named, and the state of the extractions comes with
    # it (PR-13): the story itself is what waits to be extracted.
    assert set(kept) == {"answer_id", "job_state"}
    assert kept["job_state"]["pending"] == 1
    assert Answer.objects.get(id=kept["answer_id"]).text == text


def test_a_story_may_name_a_topic_and_a_memory(book):
    book.remember()
    topic, memory = book.aliases[TOPIC], book.aliases[MEMORY]
    kept = story(book.trip, text="A story.", topic_ref=topic, memory_ref=memory)
    (row,) = Answer.objects.filter(id=kept["answer_id"])
    assert (row.topic_ref, row.memory_ref) == (topic, memory)


def test_a_story_after_stop_is_kept_and_does_not_resume_the_interview(spicy):
    services.stop(spicy.trip)
    kept = story(spicy.trip, text="Told later.")
    assert set(kept) == {"answer_id", "job_state"}
    assert session_of(spicy).status == STOPPED
    assert services.interaction(spicy.trip) is None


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
def test_a_story_without_words_is_refused(spicy, text, status, code):
    before = counts(spicy.trip)
    error = refused(story, code, status, spicy.trip, text=text)
    assert list(error.details) == ["text"]
    assert counts(spicy.trip) == before


# ------------------------------------------------------------ stop and resume --


def test_stop_and_resume_answer_with_the_state_and_the_revision_is_optional(spicy):
    current(spicy)
    revision = spicy.trip.current_revision
    progress = {"answered": 0, "remaining": 4, "stage": "Тема 1 из 1 · этап 1 из 4"}
    stopped = services.stop(spicy.trip, expected_revision=revision)
    assert stopped == {
        "state": {
            "stopped": True,
            "finished": False,
            "resume_allowed": True,
            "progress": progress,
            "revision": revision,
        }
    }
    resumed = services.resume(spicy.trip, expected_revision=revision)
    assert resumed == {
        "state": {
            "stopped": False,
            "finished": False,
            "resume_allowed": False,
            "progress": progress,
            "revision": revision,
        }
    }
    # An empty body is an empty command: the revision is optional.
    services.stop(spicy.trip)
    services.resume(spicy.trip)
    assert session_of(spicy).status == OPEN
    assert current(spicy)["stage"] == 1


def test_a_resume_of_an_interview_that_is_not_stopped_is_409_and_a_stop_may_come_twice(spicy):
    before = counts(spicy.trip)
    error = refused(services.resume, "conflict", 409, spicy.trip)
    assert (error.message, error.details) == (services.NOT_STOPPED, None)
    for _ in range(2):
        assert services.stop(spicy.trip)["state"]["stopped"] is True
    assert session_of(spicy).status == STOPPED
    # The stop is what began the session; nothing else was stored.
    assert counts(spicy.trip)[1:] == before[1:]


# ------------------------------------------------------------ malformed members --


@pytest.mark.parametrize(
    ("member", "value"),
    [
        ("interaction_id", 5),
        ("interaction_id", None),
        ("question_version", "3"),
        ("question_version", 0),
        ("question_version", True),
        ("option_ids", "s1_taste"),
        ("option_ids", [5]),
        ("option_ids", ""),
        ("asset_id", 7),
        ("text", 5),
        ("status", 5),
        ("expected_revision", "1"),
        ("expected_revision", True),
    ],
)
def test_a_member_of_the_wrong_type_is_400_naming_the_member(spicy, member, value):
    shown = current(spicy)
    before = counts(spicy.trip)
    error = refused(answer, "invalid", 400, spicy.trip, **{**sent(shown), member: value})
    assert error.message == services.MALFORMED
    assert list(error.details) == [member]
    assert counts(spicy.trip) == before


# ----------------------------------------------------------------- the whole --


def test_a_walk_through_the_four_stages_then_a_story(spicy):
    seen, heroes = [], []
    while (shown := current(spicy)) is not None:
        seen.append(shown["interaction_id"])
        if shown["stage"] == 3:
            heroes.append(shown["photos"][0]["ref"])
            choice = {"asset_id": heroes[-1]}
        else:
            choice = first_option(shown)
        # A structured click starts no extraction (PR-13); the words of the
        # last stage, and the funnel they end, do.
        if shown["free_text"]:
            assert say(spicy, shown, **choice)["job_state"]["pending"] == 4
        else:
            assert say(spicy, shown, **choice)["job_state"] is None
    assert len(seen) == len(set(seen)) == 4

    answers = Answer.objects.filter(trip=spicy.trip, kind=Answer.Kind.QUESTION).order_by(
        "created_at"
    )
    assert [answer.hero_ref for answer in answers] == ["", "", *heroes, ""]
    assert answers[3].text == "Своими словами."
    state = services.state(spicy.trip)
    assert (state["finished"], state["stopped"]) == (True, False)
    assert state["progress"] == {"answered": 4, "remaining": 0, "stage": ""}

    kept = story(spicy.trip, text="And then.")
    assert set(kept) == {"answer_id", "job_state"}
    assert kept["job_state"]["pending"] == 5
    assert Answer.objects.filter(trip=spicy.trip).count() == 5

    # Here the functions part ways with the stand-in, which lets a stop and a
    # resume follow the end: an interview that is finished stays finished.
    assert services.stop(spicy.trip) == {"state": state}
    refused(services.resume, "conflict", 409, spicy.trip)
    assert services.state(spicy.trip) == state
