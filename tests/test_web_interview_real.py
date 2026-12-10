"""The interview pages against the real session (``travelbook.interview.services``).

Everything else in this pull request talks to ``tests/interview_standin.py``;
these tests talk to the session itself — the module PR-11 wrote, on this
branch since the integration, with no stand-in installed. A fresh trip gives
what the contract pins for a trip whose questions are not ready: the barrier
and its waiting screen, the story, the way back from the commands. The
stages of a real interview are walked with the kit of PR-11's lane
(``tests/test_interview_kit.py``): real photos, analysed and grouped, and a
plan applied from hand-authored fixtures — a question per screen, the photo
chosen by its reference, skip, stop, resume and the story, the way the
stand-in tests walk them in ``tests/test_web_interview.py``.

No model is called: the analysis and the grouping run as real jobs against
stand-ins of the gateway, and the plan is applied from synthetic outputs.
"""

import pytest
from django.contrib.auth import get_user_model
from django.test import Client

from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.test_interview_kit import book as book
from tests.test_interview_kit import current
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_interview_kit import new_key as new_key
from tests.test_interview_kit import spicy as spicy
from tests.test_web_interview import (
    PAGE_ROUTES,
    Screen,
    WORDS,
    csrf,
    first_choice,
    page_client,
    page_url,
    route_of,
    screen,
    send,
)
from travelbook.core.errors import ApiError
from travelbook.interview import services
from travelbook.interview.models import Answer, Session
from travelbook.trips import services as trips

PHRASE = "a passphrase chosen for a test account"
User = get_user_model()

# The fixtures of these tests pay the stand-in calls of L1 and L2 through the
# real jobs' path, and the handler refuses a paid call inside a transaction:
# the tests run outside one, as the tests of L1 and L2 do.
pytestmark = [pytest.mark.django_db, runs_the_handler]


@pytest.fixture
def en_trip(db):
    user = User.objects.create_user("maria", password=PHRASE)
    return trips.create_trip(user, language="en", consent=True)


def screen_of(client, trip, suffix="") -> Screen:
    return Screen(client.get(page_url(trip, suffix)).content.decode("utf-8"))


def test_the_barrier_of_the_session_is_the_waiting_screen(en_trip):
    """A trip whose questions are not ready: the waiting screen, with the
    notice, the way back to the trip and the plain check again — and no form
    of the interview. Answered 409, once."""
    client = page_client(en_trip.owner)
    response = client.get(page_url(en_trip))
    assert response.status_code == 409
    page = Screen(response.content.decode("utf-8"))
    assert page.said(WORDS["en"]["waiting"], "h1")
    assert page.notices() == [WORDS["en"]["not_analysed"]]
    assert page.said(WORDS["en"]["again"], "a", href=page_url(en_trip))
    assert page.said(WORDS["en"]["back"], "a", href=f"/trips/{en_trip.id}/")
    assert not page.asking() and not page.has("stop") and not page.has("resume")
    assert page.story() == "open" and page.form("story")


def test_a_story_is_saved_on_a_trip_whose_questions_are_not_ready(en_trip):
    """The story stands open where there is no question; saved, the screen
    says so — and it is still the waiting screen of the barrier, whose own
    notice is said above the story's."""
    client = page_client(en_trip.owner)
    fields = screen_of(client, en_trip).fields("story")
    response = client.post(
        page_url(en_trip, "story"), {**fields, "text": "A story told before any question."}
    )
    assert response.status_code == 302
    assert response.url == page_url(en_trip, "?after=saved")
    followed = client.get(response.url)
    assert followed.status_code == 409
    page = Screen(followed.content.decode("utf-8"))
    assert page.notices() == [WORDS["en"]["not_analysed"], WORDS["en"]["saved"]]
    assert page.said(WORDS["en"]["waiting"], "h1")


def test_invisible_characters_are_stripped_on_the_page_and_refused_by_the_session(en_trip):
    """The page follows the SESSION's refusal and strips on its own: the
    shared ``unstorable()`` (``travelbook/core/text.py``) keeps a soft hyphen
    (U+00AD) and a zero-width space (U+200B) as typed, so the session refuses
    them and names ``text``; the page removes them from a story before it is
    sent, comes back to ``?after=saved&note=stripped``, and the story that is
    kept holds neither character."""
    raw = "A story\u00ad with\u200b a zero-width space and a soft hyphen."
    client = page_client(en_trip.owner)
    fields = screen_of(client, en_trip).fields("story")
    posted = client.post(page_url(en_trip, "story"), {**fields, "text": raw})
    assert posted.status_code == 302
    assert posted.url == page_url(en_trip, "?after=saved&note=stripped")
    followed = client.get(posted.url)
    assert followed.status_code == 409
    page = Screen(followed.content.decode("utf-8"))
    assert page.notices() == [
        WORDS["en"]["not_analysed"],
        f'{WORDS["en"]["saved"]} {WORDS["en"]["stripped"]}',
    ]
    kept = Answer.objects.get(trip=en_trip, kind=Answer.Kind.STORY).text
    assert "\u00ad" not in kept and "\u200b" not in kept
    # The very same words, given straight to the session: 422, naming ``text``.
    with pytest.raises(ApiError) as caught:
        services.story(en_trip, text=raw, idempotency_key=new_key())
    error = caught.value
    assert (error.code, error.status) == ("invalid_input", 422)
    assert "text" in (error.details or {})


def test_every_command_comes_back_to_a_screen_that_renders(en_trip):
    """The four commands posted on a trip whose questions are not ready, each
    with the hidden fields its form carries on a screen that has one: each is
    answered with a redirect to the screen its command lands on
    (`?after=not_analysed`, `?after=saved`, plain, `?after=cannot_now`) —
    never to a 500 page (ADR-0041)."""
    client = page_client(en_trip.owner)
    token_ = csrf(client)
    for command, body, landed in (
        (
            "answer",
            {
                "interaction_id": "00000000-0000-4000-8000-000000000001",
                "question_version": "1",
                "revision": "1",
                "nonce": "a-nonce-of-this-rendering",
                "option_ids": "light",
            },
            "?after=not_analysed",
        ),
        (
            "story",
            {
                "text": "A story beside the commands.",
                "revision": "1",
                "nonce": "a-nonce-of-this-rendering",
            },
            "?after=saved",
        ),
        ("stop", {"revision": "1"}, ""),
        ("resume", {"revision": "1"}, "?after=cannot_now"),
    ):
        posted = client.post(page_url(en_trip, command), body, HTTP_X_CSRFTOKEN=token_)
        assert posted.status_code == 302, command
        assert posted.url == page_url(en_trip, landed), command
        followed = client.get(posted.url)
        assert followed.status_code in (200, 409), command
        assert b"could not complete the request" not in followed.content, command


def test_a_trip_of_somebody_else_is_the_one_404_page_and_the_session_is_not_asked(en_trip):
    """The same word the page gives with the stand-in: for somebody else's
    trip the same 404, down to the bytes, as for a trip that is not there —
    on the page and on the four commands, and none of the requests opens a
    session of the trip."""
    stranger = Client(enforce_csrf_checks=True)
    stranger.force_login(User.objects.create_user("peter", password=PHRASE))
    token_ = csrf(stranger)
    absent = "00000000-0000-4000-8000-0000000000ff"
    theirs = stranger.get(page_url(en_trip))
    gone = stranger.get(route_of(absent))
    assert theirs.status_code == gone.status_code == 404
    assert theirs.content == gone.content
    for command in PAGE_ROUTES[1:]:
        posted = stranger.post(
            page_url(en_trip, command), {"revision": "1"}, HTTP_X_CSRFTOKEN=token_
        )
        erased = stranger.post(
            route_of(absent, command), {"revision": "1"}, HTTP_X_CSRFTOKEN=token_
        )
        assert posted.status_code == erased.status_code == 404, command
        assert posted.content == erased.content
    assert not Session.objects.filter(trip=en_trip).exists()


# ---------------------------------------------------- the walk of a real plan --


def test_the_four_stages_of_the_page_walk_against_the_real_plan(spicy):
    """A question per screen, four of them, each answered as its screen
    offers: the options of the plan as real inputs, the photo chosen by the
    exact reference the plan gave it, the words kept as typed. The last
    screen is the complete one, with what was answered counted."""
    client = page_client(spicy.trip.owner)
    asked = []
    hero = ""
    while True:
        page = screen(spicy.trip, client)
        if not page.asking():
            break
        fields = page.fields("answer")
        assert fields["interaction_id"] not in [step["interaction_id"] for step in asked]
        photos = page.controls("answer", "input", "asset")
        shown = current(spicy)
        # The chips and the images of the screen are the interaction's own:
        # the options by their ids, and the images by their thumbnail and
        # their alt text — and the references of the photos in the plan's
        # order.
        assert [chip["value"] for chip in page.controls("answer", "input", "option_ids")] == [
            option["id"] for option in shown["options"]
        ]
        if photos:
            assert [radio["value"] for radio in photos] == [
                photo["ref"] for photo in shown["photos"]
            ]
            # The hero is answered with the second radio the stage shows.
            hero = photos[1]["value"]
        assert page.images() == [
            (photo["thumb_url"], photo["alt"]) for photo in shown["photos"]
        ]
        asked.append(fields)
        response = send(
            client, spicy.trip, "answer", **({"asset": hero} if photos else first_choice(page))
        )
        assert response.status_code == 302
        followed = client.get(response.url)
        assert followed.status_code == 200
    assert len(asked) == 4
    final = screen(spicy.trip, client)
    # The kit's trip is a Russian one: the screen is written in its language.
    assert final.said(WORDS["ru"]["complete"], "h1")
    assert final.said("Отвечено 4 · Осталось 0", "p", **{"class": "iv-progress"})
    assert not final.has("stop") and not final.has("resume")
    assert final.story() == "open"
    # The hero the walk chose is read back: the reference of the second
    # radio of the leading-photo stage is the one hero stored, and an answer
    # to a stage that asked no photo carries none.
    assert hero and [
        row.hero_ref for row in Answer.objects.filter(trip=spicy.trip).order_by("created_at")
    ] == ["", "", hero, ""]


def test_a_trip_that_changed_is_the_waiting_screen_and_a_new_plan_takes_its_place(spicy):
    """The trip changed after the questions were planned — a photo added:
    the waiting screen says the questions are prepared again, answered 409.
    Grouped and planned again, the plan of the new grouping is in force and
    the screen asks its first question: what was displayed stays counted,
    and the four stages of the new plan are what remains."""
    client = page_client(spicy.trip.owner)
    first = screen(spicy.trip, client)
    assert send(client, spicy.trip, "answer", **first_choice(first)).status_code == 302
    page = screen(spicy.trip, client)
    assert page.said("Отвечено 1 · Осталось 3", "p", **{"class": "iv-progress"})

    spicy.extend("blocks.png")
    response = client.get(page_url(spicy.trip))
    assert response.status_code == 409
    waiting = Screen(response.content.decode("utf-8"))
    assert waiting.said(WORDS["ru"]["waiting"], "h1")
    assert waiting.notices() == [WORDS["ru"]["regrouping"]]
    assert not waiting.asking() and not waiting.has("stop")

    spicy.group(spicy.topics_by_default())
    spicy.plan(spicy.fixtured("pe-07.json")["funnels"][0], active=["f01"])
    page = screen(spicy.trip, client)
    assert page.asking()
    assert page.said("Отвечено 2 · Осталось 4", "p", **{"class": "iv-progress"})
    assert page.fields("answer")["interaction_id"] == current(spicy)["interaction_id"]


def test_the_page_stops_and_resumes_in_the_middle_of_a_real_walk(spicy):
    """Stop after the first stage: the stopped screen with what was answered
    counted and the explicit resume; resume brings the current question
    back, and the walk goes on to the last screen."""
    client = page_client(spicy.trip.owner)
    first = screen(spicy.trip, client)
    assert send(client, spicy.trip, "answer", **first_choice(first)).status_code == 302
    assert send(client, spicy.trip, "stop").status_code == 302
    stopped = screen(spicy.trip, client)
    assert stopped.said(WORDS["ru"]["stopped"], "h1")
    assert stopped.said("Отвечено 1 · Осталось 3", "p", **{"class": "iv-progress"})
    assert not stopped.asking() and not stopped.has("stop")
    assert stopped.has("resume") and stopped.story() == "open"

    assert send(client, spicy.trip, "resume").status_code == 302
    page = screen(spicy.trip, client)
    assert page.asking()
    assert page.fields("answer")["interaction_id"] == current(spicy)["interaction_id"]
    while page.asking():
        assert send(client, spicy.trip, "answer", **first_choice(page)).status_code == 302
        page = screen(spicy.trip, client)
    assert page.said(WORDS["ru"]["complete"], "h1")


def test_the_page_skips_a_question_of_the_real_plan_and_tells_the_story(spicy):
    """The skip button of the plan is pressed and the question is left
    unanswered — the screen counts it as answered and goes on; the story is
    told on the finished screen and said to be saved."""
    client = page_client(spicy.trip.owner)
    page = screen(spicy.trip, client)
    skip = page.controls("answer", "button", "status")
    assert skip and skip[0]["value"] == "skip"
    response = send(client, spicy.trip, "answer", status=skip[0]["value"])
    assert response.status_code == 302
    followed = client.get(response.url)
    assert followed.status_code == 200
    page = Screen(followed.content.decode("utf-8"))
    assert page.asking()
    assert page.said("Отвечено 1 · Осталось 3", "p", **{"class": "iv-progress"})

    while page.asking():
        assert send(client, spicy.trip, "answer", **first_choice(page)).status_code == 302
        page = screen(spicy.trip, client)
    response = send(client, spicy.trip, "story", text="A story told at the end of the walk.")
    assert response.status_code == 302
    page = Screen(client.get(response.url).content.decode("utf-8"))
    assert page.said(WORDS["ru"]["saved"])
    assert page.said(WORDS["ru"]["complete"], "h1")
