"""The interview endpoints of the versioned API: one error shape, a session for
everything, CSRF for every state change, nobody else's trip, and the body
members of the contract handed to the session under their own names.

The session is the stand-in of ``tests/interview_standin.py``, put in place of
the six functions of the contract. The clients here enforce the CSRF check, as
the middleware does outside tests; a token is taken from the cookie the first
answer sets, which is what the script of a page does.
"""

import json
import logging
import uuid

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client

from tests import interview_standin as standin
from travelbook.interview import services
from travelbook.trips import services as trips
from travelbook.trips.models import Trip

pytestmark = pytest.mark.django_db

PHRASE = "a passphrase chosen for a test account"
JSON = "application/json"
User = get_user_model()
KEY = "a-key-made-for-one-command"

UNAUTHENTICATED = {
    "code": "unauthenticated",
    "message": "Sign in to use the API.",
    "details": None,
    "retryable": False,
}
NOT_FOUND = {"code": "not_found", "message": "Not found.", "details": None, "retryable": False}

# Every route, with and without the trailing slash (as the trips of the API answer both).
READ = ("/api/v1/trips/{trip}/interview", "/api/v1/trips/{trip}/interview/")
COMMANDS = {
    name: (f"/api/v1/trips/{{trip}}/interview/{name}", f"/api/v1/trips/{{trip}}/interview/{name}/")
    for name in ("answer", "story", "stop", "resume")
}


def api(user=None) -> Client:
    client = Client(enforce_csrf_checks=True)
    if user is not None:
        client.force_login(user)
    return client


def token(client) -> str:
    """The CSRF token as the script of a page gets it: from the cookie."""
    assert client.get("/api/v1/trips").status_code in (200, 401)
    return client.cookies[settings.CSRF_COOKIE_NAME].value


def post(client, path, payload=None, *, key=KEY, csrf="auto", content_type=JSON):
    """POST ``payload`` as JSON with the CSRF token and the idempotency key;
    ``key=None`` sends no key, ``csrf=None`` no token."""
    headers = {}
    if csrf == "auto":
        headers["HTTP_X_CSRFTOKEN"] = token(client)
    elif csrf:
        headers["HTTP_X_CSRFTOKEN"] = csrf
    if key is not None:
        headers["HTTP_IDEMPOTENCY_KEY"] = key
    data = json.dumps(payload) if isinstance(payload, dict | list) else payload
    return client.post(path, data=data, content_type=content_type, **headers)


def installed(monkeypatch, **options) -> standin.Session:
    return standin.install(monkeypatch, standin.Session(**options))


def shown(client, trip) -> dict | None:
    """What the API shows now."""
    response = client.get(READ[0].format(trip=trip.id))
    assert response.status_code == 200
    return response.json()["interaction"]


def a_choice(current: dict) -> dict:
    """Something the question offers: its first option, its first photo, or words."""
    if current["options"]:
        return {"option_ids": [current["options"][0]["id"]]}
    if current["photos"]:
        return {"asset_id": current["photos"][0]["ref"]}
    return {"text": "A memory in my own words."}


def answer_body(**choice) -> dict:
    return {"interaction_id": standin.FIRST, "question_version": 1, **choice}


def refused(error):
    def raise_it(*_args, **_kwargs):
        raise error

    return raise_it


@pytest.fixture
def session(monkeypatch):
    return installed(monkeypatch)


@pytest.fixture
def owner(db):
    return User.objects.create_user("maria", password=PHRASE)


@pytest.fixture
def en_trip(owner):
    return trips.create_trip(owner, language="en", consent=True)


# ------------------------------------------------------------- who may call --


def test_without_a_session_the_answer_is_401_in_the_error_shape_on_every_route(session, en_trip):
    client = api()
    for path in READ:
        response = client.get(path.format(trip=en_trip.id))
        assert response.status_code == 401
        assert response.json() == UNAUTHENTICATED
        assert response["Content-Type"].startswith(JSON)
        assert response["Cache-Control"] == "private, no-store"
    for paths in COMMANDS.values():
        for path in paths:
            response = post(client, path.format(trip=en_trip.id), {"text": "A story."})
            assert response.status_code == 401 and response.json() == UNAUTHENTICATED
    assert not session.stored


def test_a_state_change_without_the_csrf_token_is_refused_in_the_error_shape(session, en_trip):
    client = api(en_trip.owner)
    for paths in COMMANDS.values():
        response = post(client, paths[0].format(trip=en_trip.id), {}, csrf=None)
        assert response.status_code == 403
        body = response.json()
        assert body["code"] == "csrf_failed" and body["retryable"] is False
        assert body["message"] == "The request lacks a valid CSRF token."
    assert not session.stored and not session.stopped


def test_a_trip_of_somebody_else_is_404_on_every_route_and_the_session_is_not_asked(
    session, en_trip
):
    """Every route: for somebody else's trip the same 404, down to the bytes, as
    for a trip that does not exist; and the session is never asked."""
    stranger = api(User.objects.create_user("peter", password=PHRASE))
    headers = {"HTTP_X_CSRFTOKEN": token(stranger), "HTTP_IDEMPOTENCY_KEY": KEY}
    absent = uuid.uuid4()
    calls = len(session.calls)
    body = answer_body(option_ids=["light"])

    for path in READ:
        theirs = stranger.get(path.format(trip=en_trip.id))
        missing = stranger.get(path.format(trip=absent))
        nonsense = stranger.get(path.format(trip="not-a-uuid"))
        for response in (theirs, missing, nonsense):
            assert response.status_code == 404 and response.json() == NOT_FOUND
        assert theirs.content == missing.content == nonsense.content
    for paths in COMMANDS.values():
        for path in paths:
            theirs = stranger.post(path.format(trip=en_trip.id), body, content_type=JSON, **headers)
            missing = stranger.post(path.format(trip=absent), body, content_type=JSON, **headers)
            assert theirs.status_code == missing.status_code == 404, path
            assert theirs.content == missing.content
            assert theirs.json() == NOT_FOUND
    assert len(session.calls) == calls


# --------------------------------------------------------------- what is read --


def test_what_is_read_is_what_the_session_shows_and_the_state_it_is_in(session, en_trip):
    client = api(en_trip.owner)
    calls = len(session.calls)
    response = client.get(READ[0].format(trip=en_trip.id))
    assert response.status_code == 200
    assert response["Content-Type"].startswith(JSON)
    assert response["Cache-Control"] == "private, no-store"
    current = standin.Session().interaction(en_trip)
    assert response.json() == {
        "interaction": current,
        "state": {
            "stopped": False,
            "finished": False,
            "resume_allowed": False,
            "progress": current["progress"],
            "revision": 1,
        },
    }
    # The session was asked for the trip of the caller, once for each.
    assert session.calls[calls:] == [
        ("interaction", {"trip": en_trip.pk}),
        ("state", {"trip": en_trip.pk}),
    ]
    # A retrieval is idempotent: read again, and nothing is stored and nothing moves.
    again = client.get(READ[1].format(trip=en_trip.id))
    assert again.json() == response.json()
    assert not session.stored
    assert shown(client, en_trip)["interaction_id"] == standin.FIRST


def test_when_nothing_is_shown_the_state_says_why(session, en_trip):
    client = api(en_trip.owner)
    assert post(client, COMMANDS["stop"][0].format(trip=en_trip.id), {}).status_code == 200
    body = client.get(READ[0].format(trip=en_trip.id)).json()
    assert body["interaction"] is None
    assert body["state"]["stopped"] is True and body["state"]["resume_allowed"] is True


def test_the_members_of_the_contract_alone_reach_the_answer(monkeypatch, en_trip):
    """An internal member the session adds to its answers stays with the
    session. A thumbnail that is not a path of this site is dropped, and the
    photo keeps its reference and its alt text. A context-only stage reaches
    the answer as the contract names it."""
    # The member ``context_only`` is the contract's for the stage that carries
    # it. The plan's hero step no longer does: the test gives its step the flag.
    steps = tuple(
        {**step, "context_only": True} if step["id"] == standin.THIRD else step
        for step in standin.PLAN
    )
    session = installed(
        monkeypatch,
        steps=steps,
        thumbs={standin.ONE: "https://elsewhere.example/someone.jpg"},
    )
    client = api(en_trip.owner)
    for number in range(2):
        current = shown(client, en_trip)
        walked = post(
            client,
            COMMANDS["answer"][0].format(trip=en_trip.id),
            {
                "interaction_id": current["interaction_id"],
                "question_version": current["question_version"],
                **a_choice(current),
            },
            key=f"walk-{number}",
        )
        assert walked.status_code == 201

    def leaky(trip):
        return {
            **session.interaction(trip),
            "storage_key": "trips/x/originals/y.jpg",
            "cost_eur": 1,
        }

    monkeypatch.setattr(services, "interaction", leaky)
    current = shown(client, en_trip)
    assert "storage_key" not in current and "cost_eur" not in current
    assert current["context_only"] is True
    assert "thumb_url" not in current["photos"][0]
    assert current["photos"][1]["thumb_url"].startswith(f"/trips/{en_trip.id}/files/")
    assert current["photos"][0]["ref"] and current["photos"][0]["alt"]


# -------------------------------------------------------------------- answer --


def test_an_answer_is_stored_under_the_names_of_the_contract_and_answered_with_its_id(
    session, en_trip
):
    client = api(en_trip.owner)
    response = post(
        client,
        COMMANDS["answer"][0].format(trip=en_trip.id),
        answer_body(option_ids=["light"], expected_revision=1),
    )
    assert response.status_code == 201
    assert response["Cache-Control"] == "private, no-store"
    # Exactly what the body and the header held, under the names of the signature.
    assert session.calls[-1] == (
        "answer",
        {
            "trip": en_trip.pk,
            "idempotency_key": KEY,
            "interaction_id": standin.FIRST,
            "question_version": 1,
            "option_ids": ["light"],
            "asset_id": None,
            "text": None,
            "status": None,
            "expected_revision": 1,
        },
    )
    uuid.UUID(session.stored[-1]["answer_id"])
    assert response.json() == {
        "answer_id": session.stored[-1]["answer_id"],
        "next": shown(client, en_trip),
        "job_state": None,
    }
    assert response.json()["next"]["interaction_id"] == standin.SECOND


def test_the_members_a_body_leaves_out_reach_the_session_empty(session, en_trip):
    client = api(en_trip.owner)
    response = post(client, COMMANDS["answer"][0].format(trip=en_trip.id), answer_body())
    # Nothing chosen: refused. What the session was given is the two, and nothing else.
    assert response.status_code == 422
    given = session.calls[-1][1]
    assert given["option_ids"] == [] and given["expected_revision"] is None
    assert (given["asset_id"], given["text"], given["status"]) == (None, None, None)
    assert not session.stored


def test_the_next_screen_of_an_answer_is_the_contract_s_members_alone(
    monkeypatch, session, en_trip
):
    """``next`` of a stored answer is the interaction that follows: what the
    read of this endpoint gives, the contract's members alone — a replay's
    ``next`` included."""
    client = api(en_trip.owner)
    real = services.answer

    def leaky(trip, **command):
        result = real(trip, **command)
        if isinstance(result.get("next"), dict):
            result["next"] = {**result["next"], "storage_key": "trips/x/originals/y.jpg"}
        return result

    monkeypatch.setattr(services, "answer", leaky)
    current = shown(client, en_trip)
    response = post(
        client,
        COMMANDS["answer"][0].format(trip=en_trip.id),
        {
            "interaction_id": current["interaction_id"],
            "question_version": current["question_version"],
            **a_choice(current),
        },
        key="next-key",
    )
    assert response.status_code == 201
    nxt = response.json()["next"]
    assert nxt is not None
    assert "storage_key" not in nxt
    assert nxt["interaction_id"] == standin.SECOND


@pytest.mark.parametrize(
    "key",
    [None, "", "x" * 129, "x" * 200, "x" * 201, "a key with spaces", "clé"],
    ids=["absent", "empty", "129 characters", "200 characters", "too long", "a space", "not ASCII"],
)
def test_the_idempotency_key_header_is_required_and_must_be_a_key(session, en_trip, key):
    client = api(en_trip.owner)
    calls = len(session.calls)
    response = post(
        client,
        COMMANDS["answer"][0].format(trip=en_trip.id),
        answer_body(option_ids=["light"]),
        key=key,
    )
    assert response.status_code == 400
    # The session's ``_key`` refused it, as it refuses every member: the 400
    # the endpoint used to show has the session's word now.
    assert response.json() == {
        "code": "invalid",
        "message": standin.KEY_MESSAGE,
        "details": {"Idempotency-Key": [standin.KEY_MESSAGE]},
        "retryable": False,
    }
    # The refusal came before anything was recorded or stored.
    assert len(session.calls) == calls
    assert not session.stored


# ---------------------------------------------------------- a second request --


def test_the_same_key_and_body_answer_the_first_result_again_and_store_once(session, en_trip):
    client = api(en_trip.owner)
    path = COMMANDS["answer"][0].format(trip=en_trip.id)
    body = answer_body(option_ids=["light"])
    first = post(client, path, body)
    again = post(client, path, body)
    assert first.status_code == again.status_code == 201
    assert again.content == first.content
    # The replay is named as one, as the trips API names it; a first answer
    # carries no such header.
    assert "Idempotency-Key-Replayed" not in first
    assert again["Idempotency-Key-Replayed"] == "true"
    assert len(session.stored) == 1
    # Both reached the session; the second was answered from the receipt.
    assert [name for name, _given in session.calls].count("answer") == 2


def test_the_same_key_with_another_body_is_409_and_stores_nothing(session, en_trip):
    client = api(en_trip.owner)
    path = COMMANDS["answer"][0].format(trip=en_trip.id)
    assert post(client, path, answer_body(option_ids=["light"])).status_code == 201
    response = post(client, path, answer_body(option_ids=["walks"]))
    assert response.status_code == 409
    assert response.json() == {
        "code": "conflict",
        "message": standin.KEY_REUSE,
        "details": None,
        "retryable": False,
    }
    assert [item["option_ids"] for item in session.stored] == [["light"]]


def test_the_session_may_answer_a_repeated_command_with_409_instead(monkeypatch, en_trip):
    """A replay or a 409: the contract lets the session answer either way."""
    session = installed(monkeypatch, replay="conflict")
    client = api(en_trip.owner)
    path = COMMANDS["answer"][0].format(trip=en_trip.id)
    body = answer_body(option_ids=["light"])
    assert post(client, path, body).status_code == 201
    assert post(client, path, body).status_code == 409
    assert len(session.stored) == 1


def test_a_second_story_under_the_same_key_is_one_story(session, en_trip):
    client = api(en_trip.owner)
    path = COMMANDS["story"][0].format(trip=en_trip.id)
    for _ in range(2):
        assert post(client, path, {"text": "Told once."}).status_code == 201
    stories = [item["text"] for item in session.stored if item["function"] == "story"]
    assert stories == ["Told once."]


# ----------------------------------------------------------------- refusals --


def test_a_stale_interaction_is_409_with_its_code_and_nothing_is_stored(session, en_trip):
    client = api(en_trip.owner)
    path = COMMANDS["answer"][0].format(trip=en_trip.id)
    assert post(client, path, answer_body(option_ids=["light"])).status_code == 201
    response = post(client, path, answer_body(option_ids=["walks"]), key="another-key")
    assert response.status_code == 409
    assert response.json() == {
        "code": "stale_interaction",
        "message": standin.STALE,
        "details": {"interaction_id": standin.SECOND, "question_version": 3},
        "retryable": False,
    }
    assert [item["option_ids"] for item in session.stored] == [["light"]]


def test_a_stale_version_of_the_question_is_409_stale_as_well(session, en_trip):
    client = api(en_trip.owner)
    response = post(
        client,
        COMMANDS["answer"][0].format(trip=en_trip.id),
        answer_body(question_version=9, option_ids=["light"]),
    )
    assert response.status_code == 409 and response.json()["code"] == "stale_interaction"
    assert not session.stored


def test_a_stale_revision_of_the_trip_is_409_with_the_details_of_the_trips_services(
    session, en_trip
):
    client = api(en_trip.owner)
    Trip.objects.filter(pk=en_trip.pk).update(current_revision=2)
    response = post(
        client,
        COMMANDS["answer"][0].format(trip=en_trip.id),
        answer_body(option_ids=["light"], expected_revision=1),
    )
    assert response.status_code == 409
    assert response.json() == {
        "code": "conflict",
        "message": standin.TRIP_CHANGED,
        "details": {"revision": 2, "expected_revision": 1},
        "retryable": False,
    }
    assert not session.stored


def test_an_unknown_choice_is_422_invalid_input_naming_the_member(session, en_trip):
    client = api(en_trip.owner)
    response = post(
        client,
        COMMANDS["answer"][0].format(trip=en_trip.id),
        answer_body(option_ids=["made-up-by-a-client"]),
    )
    assert response.status_code == 422
    assert response.json() == {
        "code": "invalid_input",
        "message": standin.NOT_OFFERED,
        "details": {"option_ids": [standin.NOT_OFFERED]},
        "retryable": False,
    }
    assert not session.stored


@pytest.mark.parametrize(
    "choice",
    [
        {"asset_id": "asset:not-in-the-plan"},
        {"text": "Words the question did not ask for."},
        {"status": "finish"},
        {"status": "skip", "option_ids": ["light"]},
        {"option_ids": ["light", "walks"]},
    ],
    ids=[
        "a photo it does not offer",
        "text it did not ask for",
        "a status that is no way to leave a question",
        "a skip with an answer",
        "two options for one",
    ],
)
def test_what_the_question_does_not_offer_is_422(session, en_trip, choice):
    client = api(en_trip.owner)
    response = post(client, COMMANDS["answer"][0].format(trip=en_trip.id), answer_body(**choice))
    assert response.status_code == 422
    assert response.json()["code"] == "invalid_input" and response.json()["retryable"] is False
    assert not session.stored


def test_an_answer_for_a_stopped_interview_is_409_stopped(session, en_trip):
    client = api(en_trip.owner)
    assert post(client, COMMANDS["stop"][0].format(trip=en_trip.id), {}).status_code == 200
    response = post(
        client,
        COMMANDS["answer"][0].format(trip=en_trip.id),
        answer_body(option_ids=["light"]),
    )
    assert response.status_code == 409
    assert response.json() == {
        "code": "stopped",
        "message": standin.STOPPED,
        "details": None,
        "retryable": False,
    }
    assert not session.stored


def test_any_of_the_five_skips_is_a_way_to_leave_any_question(monkeypatch, en_trip):
    """The skip a question names is the plan's suggestion alone; the session
    takes any of the five as the answer to any question, stored as its own
    status."""
    session = installed(
        monkeypatch,
        steps=tuple(
            {**standin.PLAN[0], "id": f"00000000-0000-4000-8000-00000000010{number}", "skip": kind}
            for number, kind in enumerate(standin.SKIPS, start=1)
        ),
    )
    client = api(en_trip.owner)
    for status in standin.SKIPS:
        current = shown(client, en_trip)
        response = post(
            client,
            COMMANDS["answer"][0].format(trip=en_trip.id),
            {
                "interaction_id": current["interaction_id"],
                "question_version": current["question_version"],
                "status": status,
            },
            key=f"skip-{status}",
        )
        assert response.status_code == 201, status
    # The session stores a skip as its own status (``rules.STATUS_OF_SKIP``),
    # as the row of an answer has it: ``skipped`` is the word of a stage that
    # was passed over, and the other four are stored as they are.
    assert [item["status"] for item in session.stored] == [
        "skipped",
        "unknown",
        "declined",
        "not_tried",
        "not_applicable",
    ]
    for item in session.stored:
        assert (item["option_ids"], item["asset_id"], item["text"]) == ([], None, None)


# -------------------------------------------------------------------- story --


def test_a_story_is_kept_verbatim_and_answered_with_its_id(session, en_trip):
    client = api(en_trip.owner)
    story = "  We sat by the water\nuntil the light went.  "
    response = post(
        client,
        COMMANDS["story"][0].format(trip=en_trip.id),
        {"text": story, "expected_revision": 1},
    )
    assert response.status_code == 201
    assert response.json() == {"answer_id": session.stored[-1]["answer_id"]}
    assert session.calls[-1] == (
        "story",
        {
            "trip": en_trip.pk,
            "idempotency_key": KEY,
            "text": story,
            "topic_ref": None,
            "memory_ref": None,
            "expected_revision": 1,
        },
    )
    assert session.stored[-1]["text"] == story


def test_a_story_may_name_a_topic_and_a_memory_and_they_reach_the_session(session, en_trip):
    client = api(en_trip.owner)
    response = post(
        client,
        COMMANDS["story"][0].format(trip=en_trip.id),
        {"text": "A story.", "topic_ref": "topic:evenings", "memory_ref": "memory:one"},
    )
    assert response.status_code == 201
    given = session.calls[-1][1]
    assert (given["topic_ref"], given["memory_ref"], given["expected_revision"]) == (
        "topic:evenings",
        "memory:one",
        None,
    )


def test_a_story_after_stop_is_saved_and_does_not_resume_the_interview(session, en_trip):
    client = api(en_trip.owner)
    assert post(client, COMMANDS["stop"][0].format(trip=en_trip.id), {}).status_code == 200
    response = post(client, COMMANDS["story"][0].format(trip=en_trip.id), {"text": "Told later."})
    assert response.status_code == 201
    assert session.stopped is True
    assert shown(client, en_trip) is None


@pytest.mark.parametrize(
    ("text", "status", "code"),
    [
        (None, 400, "invalid"),
        ("", 422, "invalid_input"),
        ("   \n ", 422, "invalid_input"),
        (5, 400, "invalid"),
    ],
    ids=["absent", "empty", "blank", "not a string"],
)
def test_a_story_without_words_is_refused(session, en_trip, text, status, code):
    client = api(en_trip.owner)
    response = post(
        client,
        COMMANDS["story"][0].format(trip=en_trip.id),
        {"text": text} if text is not None else {},
    )
    assert response.status_code == status
    body = response.json()
    assert body["code"] == code and list(body["details"]) == ["text"]
    assert not session.stored


# ------------------------------------------------------------ stop and resume --


def test_stop_and_resume_answer_200_with_the_state_of_the_session(session, en_trip):
    client = api(en_trip.owner)
    progress = {"answered": 0, "remaining": 4, "stage": "Theme 1 of 1 · stage 1 of 4"}
    stopped = post(client, COMMANDS["stop"][0].format(trip=en_trip.id), {"expected_revision": 1})
    assert stopped.status_code == 200
    assert stopped.json() == {
        "state": {
            "stopped": True,
            "finished": False,
            "resume_allowed": True,
            "progress": progress,
            "revision": 1,
        }
    }
    assert session.calls[-1] == ("stop", {"trip": en_trip.pk, "expected_revision": 1})
    resumed = post(client, COMMANDS["resume"][0].format(trip=en_trip.id), {"expected_revision": 1})
    assert resumed.status_code == 200
    assert resumed.json() == {
        "state": {
            "stopped": False,
            "finished": False,
            "resume_allowed": False,
            "progress": progress,
            "revision": 1,
        }
    }
    assert session.calls[-1] == ("resume", {"trip": en_trip.pk, "expected_revision": 1})
    # An empty body is an empty command: the revision is optional.
    for name in ("stop", "resume"):
        assert post(client, COMMANDS[name][0].format(trip=en_trip.id), {}).status_code == 200


def test_a_resume_of_an_interview_that_is_not_stopped_is_409_and_a_stop_may_come_twice(
    session, en_trip
):
    client = api(en_trip.owner)
    response = post(client, COMMANDS["resume"][0].format(trip=en_trip.id), {})
    assert response.status_code == 409
    assert response.json() == {
        "code": "conflict",
        "message": standin.NOT_STOPPED,
        "details": None,
        "retryable": False,
    }
    for _ in range(2):
        assert post(client, COMMANDS["stop"][0].format(trip=en_trip.id), {}).status_code == 200
    assert session.stopped is True and not session.stored


# ------------------------------------------------------------ malformed bodies --


@pytest.mark.parametrize(
    ("member", "value"),
    [
        ("interaction_id", 5),
        ("interaction_id", None),
        ("question_version", "3"),
        ("question_version", 0),
        ("question_version", True),
        ("option_ids", "light"),
        ("option_ids", [5]),
        ("option_ids", ""),
        ("asset_id", 7),
        ("text", 5),
        ("status", 5),
        ("expected_revision", "1"),
        ("expected_revision", True),
    ],
)
def test_a_member_of_the_wrong_type_is_400_naming_the_member(session, en_trip, member, value):
    """A member of the wrong type is 400 ``invalid``, with the member named —
    the request is malformed, not a choice the question refuses."""
    client = api(en_trip.owner)
    response = post(
        client,
        COMMANDS["answer"][0].format(trip=en_trip.id),
        answer_body(**{member: value}),
    )
    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "invalid" and body["message"] == standin.MALFORMED
    assert list(body["details"]) == [member] and body["retryable"] is False
    assert not session.stored


@pytest.mark.parametrize(
    "body",
    ["{not json", "", "[1, 2]", '"a string"', "null"],
    ids=["not JSON", "empty", "an array", "a string", "null"],
)
def test_a_body_that_is_not_a_json_object_is_400(session, en_trip, body):
    client = api(en_trip.owner)
    for name, paths in COMMANDS.items():
        response = post(client, paths[0].format(trip=en_trip.id), body)
        assert response.status_code == 400 and response.json()["code"] == "invalid", name
    assert not session.stored and not session.stopped


def test_a_body_that_is_not_sent_as_json_is_400(session, en_trip):
    client = api(en_trip.owner)
    response = post(
        client,
        COMMANDS["story"][0].format(trip=en_trip.id),
        "text=A+story.",
        content_type="text/plain",
    )
    assert response.status_code == 400 and response.json()["code"] == "invalid"
    assert not session.stored


# ------------------------------------------------------- shape of the routes --


def test_every_route_answers_with_and_without_the_trailing_slash(session, en_trip):
    client = api(en_trip.owner)
    for path in READ:
        assert client.get(path.format(trip=en_trip.id)).status_code == 200
    number = 0
    for name in ("answer", "story"):
        for path in COMMANDS[name]:
            number += 1
            if name == "answer":
                current = shown(client, en_trip)
                body = {
                    "interaction_id": current["interaction_id"],
                    "question_version": current["question_version"],
                    **a_choice(current),
                }
            else:
                body = {"text": f"Story number {number}."}
            response = post(client, path.format(trip=en_trip.id), body, key=f"key-{number}")
            assert response.status_code == 201, (name, path)
    # A stop and then a resume, each through both forms of its route.
    for stop_path, resume_path in zip(COMMANDS["stop"], COMMANDS["resume"], strict=True):
        number += 1
        stopped = post(client, stop_path.format(trip=en_trip.id), {}, key=f"key-{number}")
        assert stopped.status_code == 200, stop_path
        number += 1
        resumed = post(client, resume_path.format(trip=en_trip.id), {}, key=f"key-{number}")
        assert resumed.status_code == 200, resume_path
    assert len(session.stored) == 4


def test_a_method_a_route_does_not_have_is_405_and_names_the_allowed_ones(session, en_trip):
    client = api(en_trip.owner)
    headers = {"HTTP_X_CSRFTOKEN": token(client), "HTTP_IDEMPOTENCY_KEY": KEY}
    read = client.delete(READ[0].format(trip=en_trip.id), **headers)
    assert (read.status_code, read["Allow"]) == (405, "GET, HEAD, OPTIONS")
    assert read.json()["code"] == "method_not_allowed"
    for name, paths in COMMANDS.items():
        got = client.get(paths[0].format(trip=en_trip.id))
        deleted = client.delete(paths[0].format(trip=en_trip.id), **headers)
        for response in (got, deleted):
            assert (response.status_code, response["Allow"]) == (405, "OPTIONS, POST"), name
            assert response.json()["code"] == "method_not_allowed"
    assert not session.stored and not session.stopped


def test_a_failure_of_the_server_is_500_in_the_shape_and_says_nothing(
    monkeypatch, session, en_trip, caplog
):
    """Through the real route: the person is told nothing about the cause; the
    log is told everything."""
    monkeypatch.setattr(
        services, "interaction", refused(RuntimeError("a deliberate failure for the test"))
    )
    client = api(en_trip.owner)
    client.raise_request_exception = False
    with caplog.at_level(logging.ERROR, logger="django.request"):
        response = client.get(READ[0].format(trip=en_trip.id))
    assert response.status_code == 500
    assert response.json() == {
        "code": "internal_error",
        "message": "The server could not complete the request.",
        "details": None,
        "retryable": True,
    }
    assert b"deliberate" not in response.content
    (record,) = [entry for entry in caplog.records if entry.name == "django.request"]
    assert isinstance(record.exc_info[1], RuntimeError)


# ----------------------------------------------------------------- the whole --


def test_a_walk_through_the_four_stages_the_story_stop_and_resume_by_the_api_alone(
    session, en_trip
):
    client = api(en_trip.owner)
    hero = f"asset:{standin.THREE}"
    seen = []
    number = 0
    while (current := shown(client, en_trip)) is not None:
        number += 1
        seen.append(current["interaction_id"])
        choice = {"asset_id": hero} if current["stage"] == 3 else a_choice(current)
        response = post(
            client,
            COMMANDS["answer"][0].format(trip=en_trip.id),
            {
                "interaction_id": current["interaction_id"],
                "question_version": current["question_version"],
                "expected_revision": current["revision"],
                **choice,
            },
            key=f"answer-{number}",
        )
        assert response.status_code == 201
    assert seen == [standin.FIRST, standin.SECOND, standin.THIRD, standin.FOURTH]
    answers = [item for item in session.stored if item["function"] == "answer"]
    assert [item["asset_id"] for item in answers] == [None, None, hero, None]
    assert answers[3]["text"] == "A memory in my own words."

    state = client.get(READ[0].format(trip=en_trip.id)).json()["state"]
    assert state["finished"] is True and state["stopped"] is False
    assert state["progress"] == {"answered": 4, "remaining": 0, "stage": ""}

    story = post(client, COMMANDS["story"][0].format(trip=en_trip.id), {"text": "And then."})
    assert story.status_code == 201
    assert post(client, COMMANDS["stop"][0].format(trip=en_trip.id), {}).status_code == 200
    state = client.get(READ[0].format(trip=en_trip.id)).json()["state"]
    # A finished interview is not stopped: the stop of one changes nothing.
    assert state["finished"] is True and state["stopped"] is False
    assert state["resume_allowed"] is False
    # And not being stopped, it is refused as not stopped.
    response = post(client, COMMANDS["resume"][0].format(trip=en_trip.id), {})
    assert response.status_code == 409
    assert response.json() == {
        "code": "conflict",
        "message": standin.NOT_STOPPED,
        "details": None,
        "retryable": False,
    }
    assert len(session.stored) == 5


def test_a_replay_of_an_answer_after_a_stop_is_409_stopped(session, en_trip):
    """Only invitation answers have the H4 exception to spec/01's stop-first rule."""
    client = api(en_trip.owner)
    path = COMMANDS["answer"][0].format(trip=en_trip.id)
    body = answer_body(option_ids=["light"])
    assert post(client, path, body).status_code == 201
    assert post(client, COMMANDS["stop"][0].format(trip=en_trip.id), {}).status_code == 200
    for sent in (body, {**body, "option_ids": ["other"]}):
        response = post(client, path, sent)
        assert response.status_code == 409
        assert response.json() == {
            "code": "stopped",
            "message": standin.STOPPED,
            "details": None,
            "retryable": False,
        }
        assert "Idempotency-Key-Replayed" not in response
    assert len(session.stored) == 1
