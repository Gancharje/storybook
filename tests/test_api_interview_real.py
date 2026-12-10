"""The interview endpoints against the real session (``travelbook.interview.services``).

Everything else in this pull request talks to ``tests/interview_standin.py``;
these tests talk to the session itself — the module PR-11 wrote, on this
branch since the integration, with no stand-in installed. A fresh trip gives
what the contract pins for a trip whose questions are not ready: the barrier
and the commands around it. The commands across a real plan are walked with
the kit of PR-11's lane (``tests/test_interview_kit.py``): the resume of a
stopped interview with a plan in force, a stop that keeps every answer, and
the story replayed under its key.

No model is called: the analysis and the grouping run as real jobs against
stand-ins of the gateway, and the plan is applied from synthetic outputs.
"""

import json

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client

from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.test_interview_kit import book as book
from tests.test_interview_kit import current, first_option, new_key
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_interview_kit import spicy as spicy
from travelbook.interview.models import Answer, Interaction, Session
from travelbook.trips import services as trips

PHRASE = "a passphrase chosen for a test account"
JSON = "application/json"
User = get_user_model()
KEY = "a-key-made-for-one-command"

READ = ("/api/v1/trips/{trip}/interview", "/api/v1/trips/{trip}/interview/")
ANSWER = "/api/v1/trips/{trip}/interview/answer"
STORY = "/api/v1/trips/{trip}/interview/story"
STOP = "/api/v1/trips/{trip}/interview/stop"
RESUME = "/api/v1/trips/{trip}/interview/resume"

# The codes of a barrier, as the contract names them.
BARRIERS = ("analysis_incomplete", "not_grouped", "grouping_stale", "not_planned", "plan_stale")

# The fixtures of these tests pay the stand-in calls of L1 and L2 through the
# real jobs' path, and the handler refuses a paid call inside a transaction:
# the tests run outside one, as the tests of L1 and L2 do.
pytestmark = [pytest.mark.django_db, runs_the_handler]


@pytest.fixture
def en_trip(db):
    user = User.objects.create_user("maria", password=PHRASE)
    return trips.create_trip(user, language="en", consent=True)


def api(user) -> Client:
    client = Client(enforce_csrf_checks=True)
    client.force_login(user)
    return client


def token(client) -> str:
    """The CSRF token as the script of a page gets it: from the cookie."""
    assert client.get("/api/v1/trips").status_code == 200
    return client.cookies[settings.CSRF_COOKIE_NAME].value


def post(client, path, payload=None, *, key=KEY):
    headers = {"HTTP_X_CSRFTOKEN": token(client)}
    if key is not None:
        headers["HTTP_IDEMPOTENCY_KEY"] = key
    return client.post(path, data=json.dumps(payload), content_type=JSON, **headers)


def answer_now(client, book, *, key=None) -> dict:
    """Answer what is shown now through the endpoint, as its body carries it."""
    shown = current(book)
    choice = first_option(shown)
    response = post(
        client,
        ANSWER.format(trip=book.trip.id),
        {
            "interaction_id": shown["interaction_id"],
            "question_version": shown["question_version"],
            "expected_revision": shown["revision"],
            **choice,
        },
        key=key or new_key(),
    )
    assert response.status_code == 201, response.content
    return response.json()


def test_the_barrier_of_a_trip_whose_questions_are_not_ready(en_trip):
    """The contract's word for a trip whose analysis or plan is not there:
    a 4xx of the session, in the error shape, never a 500."""
    client = api(en_trip.owner)
    response = client.get(READ[0].format(trip=en_trip.id))
    assert response.status_code == 409
    body = response.json()
    # A fresh trip has no accepted analysis of a photo: the barrier of L1
    # (``knowledge.analysis``), and its exact code, before grouping and plan.
    assert body["code"] == "analysis_incomplete"
    assert body["retryable"] is False
    assert response["Cache-Control"] == "private, no-store"


def test_an_answer_on_a_trip_whose_questions_are_not_ready_is_the_barrier(en_trip):
    """Nothing is current, and the barrier comes before the stale one: on a
    trip whose questions are not ready, an answer is the barrier's 409, in
    the error shape — never 500, never 422."""
    client = api(en_trip.owner)
    response = post(
        client,
        ANSWER.format(trip=en_trip.id),
        {"interaction_id": "00000000-0000-4000-8000-000000000001", "question_version": 1},
    )
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "analysis_incomplete" and body["retryable"] is False


def test_an_answer_without_a_key_is_the_endpoint_s_400(en_trip):
    client = api(en_trip.owner)
    response = post(
        client,
        ANSWER.format(trip=en_trip.id),
        {"interaction_id": "00000000-0000-4000-8000-000000000001", "question_version": 1},
        key=None,
    )
    assert response.status_code == 400
    assert response.json()["code"] == "invalid"


def test_a_story_is_kept_verbatim_and_replayed_under_its_key(en_trip):
    """The one thing a trip without a plan can still keep: a voluntary story,
    as written, once per key — the same key with the same body answers the
    first result again, named by the header a replay carries."""
    client = api(en_trip.owner)
    story = "  Мы сидели у воды до темноты.  "
    first = post(client, STORY.format(trip=en_trip.id), {"text": story})
    assert first.status_code == 201, first.content
    assert first.json()["answer_id"]
    assert "Idempotency-Key-Replayed" not in first
    again = post(client, STORY.format(trip=en_trip.id), {"text": story})
    assert again.status_code == 201
    assert again["Idempotency-Key-Replayed"] == "true"
    assert again.json()["answer_id"] == first.json()["answer_id"]


def test_an_answer_is_replayed_under_its_key_with_the_header_and_the_first_body(spicy):
    """The replay header of an ANSWER: the same answer under the same key
    answers 201 with the first body again, named by the header a replay
    carries -- ``next`` included."""
    client = api(spicy.trip.owner)
    shown = current(spicy)
    body = {
        "interaction_id": shown["interaction_id"],
        "question_version": shown["question_version"],
        "expected_revision": shown["revision"],
        **first_option(shown),
    }
    first = post(client, ANSWER.format(trip=spicy.trip.id), body)
    assert first.status_code == 201, first.content
    assert first.json()["answer_id"]
    assert "Idempotency-Key-Replayed" not in first
    again = post(client, ANSWER.format(trip=spicy.trip.id), body)
    assert again.status_code == 201
    assert again["Idempotency-Key-Replayed"] == "true"
    assert again.json() == first.json()


def test_stop_and_resume_on_a_trip_without_a_plan_in_force(en_trip):
    """The two commands that take no key. A stop of an interview that never
    began is the stop that begins it: 200, with the state that says it is
    stopped and may not be resumed now — no plan of the trip is in force.
    The resume of it is 409 ``conflict``, saying why."""
    client = api(en_trip.owner)
    stopped = post(client, STOP.format(trip=en_trip.id), {})
    assert stopped.status_code == 200, stopped.content
    state = stopped.json()["state"]
    assert state["stopped"] is True and state["finished"] is False
    assert state["resume_allowed"] is False
    for member in ("progress", "revision"):
        assert member in state
    again = post(client, STOP.format(trip=en_trip.id), {})
    assert again.status_code == 200 and again.json()["state"]["stopped"] is True
    resumed = post(client, RESUME.format(trip=en_trip.id), {})
    assert resumed.status_code == 409, resumed.content
    body = resumed.json()
    assert body["code"] == "conflict" and body["retryable"] is False
    assert body["details"] == {"reason": "not_allowed_now"}


# ------------------------------------------------- the commands over a plan --


def test_a_resume_with_a_plan_in_force_answers_200_and_the_walk_goes_on(spicy):
    """A stopped interview whose plan is in force resumes: 200, with the
    state of a running interview, and the walk goes on from the prompt that
    waited, through the endpoint alone, to the end."""
    client = api(spicy.trip.owner)
    stopped = post(client, STOP.format(trip=spicy.trip.id), {})
    assert stopped.status_code == 200
    resumed = post(client, RESUME.format(trip=spicy.trip.id), {})
    assert resumed.status_code == 200, resumed.content
    state = resumed.json()["state"]
    assert state["stopped"] is False and state["finished"] is False
    assert state["resume_allowed"] is False
    assert state["progress"]["answered"] == 0
    assert state["progress"]["remaining"] == 4

    answered = 0
    while current(spicy) is not None:
        result = answer_now(client, spicy)
        answered += 1
        shown = result["next"]
        if shown is None:
            break
    assert answered == 4
    read = client.get(READ[0].format(trip=spicy.trip.id))
    body = read.json()
    assert body["interaction"] is None and body["state"]["finished"] is True


def test_a_stop_across_a_real_plan_keeps_every_answer_and_a_finished_one_stands(spicy):
    """A stop of a running interview stops it and keeps every answer: one
    answer stored, nothing more stored by the stop itself. A stop of a
    finished interview changes nothing and says the interview is finished."""
    client = api(spicy.trip.owner)
    kept = (
        Session.objects.filter(trip=spicy.trip).count(),
        Interaction.objects.filter(trip=spicy.trip).count(),
        Answer.objects.filter(trip=spicy.trip).count(),
    )
    result = answer_now(client, spicy)
    assert result["next"] is not None
    stopped = post(client, STOP.format(trip=spicy.trip.id), {})
    assert stopped.status_code == 200, stopped.content
    state = stopped.json()["state"]
    assert state["stopped"] is True and state["finished"] is False
    assert state["progress"]["answered"] == 1
    now = (
        Session.objects.filter(trip=spicy.trip).count(),
        Interaction.objects.filter(trip=spicy.trip).count(),
        Answer.objects.filter(trip=spicy.trip).count(),
    )
    # One session, and the two prompts the walk displayed so far: the one
    # answered and the one that waits.
    assert now == (kept[0] + 1, kept[1] + 2, kept[2] + 1)

    # An answer after the stop is refused, and nothing is stored by it.
    shown = current(spicy)
    assert shown is None
    refused_body = post(
        client,
        ANSWER.format(trip=spicy.trip.id),
        {"interaction_id": "00000000-0000-4000-8000-000000000001", "question_version": 1},
    )
    assert refused_body.status_code == 409
    assert refused_body.json()["code"] == "stopped"
    assert (
        Answer.objects.filter(trip=spicy.trip).count() == now[2]
        and Interaction.objects.filter(trip=spicy.trip).count() == now[1]
    )

    # The walk goes nowhere while stopped; a finished interview stands.
    resumed = post(client, RESUME.format(trip=spicy.trip.id), {})
    assert resumed.status_code == 200
    while current(spicy) is not None:
        answer_now(client, spicy)
    finished_stop = post(client, STOP.format(trip=spicy.trip.id), {})
    assert finished_stop.status_code == 200
    final = finished_stop.json()["state"]
    assert final["finished"] is True and final["stopped"] is False
    assert (
        Session.objects.filter(trip=spicy.trip).count() == now[0]
        and Interaction.objects.filter(trip=spicy.trip).count() == now[1] + 2
        and Answer.objects.filter(trip=spicy.trip).count() == now[2] + 3
    )
