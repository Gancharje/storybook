"""The interview endpoints against the real session (``PR-11``), with no
stand-in installed.

Everything else in this pull request talks to ``tests/interview_standin.py``;
these tests talk to ``travelbook.interview.services`` as it is on ``main``,
and they are skipped, with the reason below, for as long as that module is
the contract whose six functions raise ``NotImplementedError``. Once PR-11 is
merged they run unskipped, and the walk-through here is the check that the
endpoint and the session agree.

What is walked is what the contract pins for a trip whose questions are not
ready — the barrier and the commands around it. The stages of a real
interview need the records of L1–L4; the walk-through of the four stages
against a real plan is the integration pull request, not something a fixture
here can make.
"""

import inspect
import json

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client

from travelbook.interview import services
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


def test_the_barrier_of_a_trip_whose_questions_are_not_ready(en_trip):
    """The contract's word for a trip whose analysis or plan is not there:
    a 4xx of the session, in the error shape, never a 500."""
    client = api(en_trip.owner)
    response = client.get(READ[0].format(trip=en_trip.id))
    assert response.status_code == 409
    body = response.json()
    assert body["code"] in BARRIERS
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
    assert body["code"] in BARRIERS and body["retryable"] is False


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
    first result again."""
    client = api(en_trip.owner)
    story = "  Мы сидели у воды до темноты.  "
    first = post(client, STORY.format(trip=en_trip.id), {"text": story})
    assert first.status_code == 201, first.content
    assert first.json()["answer_id"]
    again = post(client, STORY.format(trip=en_trip.id), {"text": story})
    assert again.status_code == 201
    assert again.json()["answer_id"] == first.json()["answer_id"]


def test_stop_and_resume_on_a_trip_without_a_plan_in_force(en_trip):
    """The two commands that take no key. A stop of an interview that never
    began is the stop that begins it: 200, with the state that says it is
    stopped and may not be resumed now — no plan of the trip is in force.
    The resume of it is 409 ``conflict``, saying why. What a resume answers
    with a plan in force waits for the rebase (the evidence file names it)."""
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
