"""The interview pages against the real session (``PR-11``), with no stand-in
installed.

Everything else in this pull request talks to ``tests/interview_standin.py``;
these tests talk to ``travelbook.interview.services`` as it is on ``main``,
and they are skipped, with the reason below, for as long as that module is
the contract whose six functions raise ``NotImplementedError``. Once PR-11 is
merged they run unskipped, and the walk-through here is the check that the
page and the session agree.

What is walked is what the contract pins for a trip whose questions are not
ready — the barrier and its waiting screen, the story, the way back from the
commands. The stages of a real interview need the records of L1–L4; the
walk-through of the four stages of the page against a real plan is the
integration pull request, not something a fixture here can make.
"""

import inspect

import pytest
from django.contrib.auth import get_user_model
from django.test import Client

from tests.test_web_interview import WORDS, Screen, csrf, page_client, page_url
from travelbook.interview import services
from travelbook.trips import services as trips

PHRASE = "a passphrase chosen for a test account"
User = get_user_model()


def _raises_not_implemented(function) -> bool:
    """Whether the function of the contract is still the stub's: called, it
    says so by name. The trip is ``None``, and so is everything the signature
    demands besides it: the stub raises before it looks at either, and a real
    implementation raises before it touches anything else."""
    if function is None:
        return True
    required = {}
    for name, parameter in inspect.signature(function).parameters.items():
        if (
            name != "trip"
            and parameter.kind in (parameter.KEYWORD_ONLY, parameter.POSITIONAL_OR_KEYWORD)
            and parameter.default is parameter.empty
        ):
            required[name] = None
    try:
        function(None, **required)
    except NotImplementedError:
        return True
    except Exception:
        return False
    return False


NOT_WRITTEN = [
    name for name in services.__all__ if _raises_not_implemented(getattr(services, name, None))
]

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.skipif(
        bool(NOT_WRITTEN),
        reason=(
            "the interview session (PR-11) is not on this branch yet: "
            + ", ".join(NOT_WRITTEN)
            + " of its six functions raise NotImplementedError"
        ),
    ),
]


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


def test_every_command_comes_back_to_a_screen_that_renders(en_trip):
    """The four commands posted on a trip whose questions are not ready, each
    with the hidden fields its form carries on a screen that has one: each is
    answered with a redirect to a screen — the barrier, or the state it
    brought about — never to a 500 page (ADR-0041)."""
    client = page_client(en_trip.owner)
    token_ = csrf(client)
    for command, body in (
        (
            "answer",
            {
                "interaction_id": "00000000-0000-4000-8000-000000000001",
                "question_version": "1",
                "revision": "1",
                "nonce": "a-nonce-of-this-rendering",
                "option_ids": "light",
            },
        ),
        (
            "story",
            {
                "text": "A story beside the commands.",
                "revision": "1",
                "nonce": "a-nonce-of-this-rendering",
            },
        ),
        ("stop", {"revision": "1"}),
        ("resume", {"revision": "1"}),
    ):
        posted = client.post(page_url(en_trip, command), body, HTTP_X_CSRFTOKEN=token_)
        assert posted.status_code == 302, command
        followed = client.get(posted.url)
        assert followed.status_code in (200, 409), command
        assert b"could not complete the request" not in followed.content, command


def test_a_trip_of_somebody_else_is_the_one_404_page_and_the_session_is_not_asked(en_trip):
    """The same word the page gives with the stand-in: for somebody else's
    trip the same 404, down to the bytes, as for a trip that is not there."""
    stranger = Client(enforce_csrf_checks=True)
    stranger.force_login(User.objects.create_user("peter", password=PHRASE))
    theirs = stranger.get(page_url(en_trip))
    gone = stranger.get("/trips/00000000-0000-4000-8000-0000000000ff/interview/")
    assert theirs.status_code == gone.status_code == 404
    assert theirs.content == gone.content
