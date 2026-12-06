"""The versioned API: one error shape, a session for everything, CSRF for
every state change, and nobody else's trip.

The clients here enforce the CSRF check, as the middleware does outside tests.
A token is taken from the cookie the first answer sets, which is what the
script of a page does.
"""

import io
import json
import logging
import uuid

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.staticfiles import finders
from django.test import Client
from django.utils.log import configure_logging

from travelbook.core.errors import ApiError
from travelbook.trips import services
from travelbook.trips.models import Trip

pytestmark = pytest.mark.django_db

PHRASE = "a passphrase chosen for a test account"
JSON = "application/json"
User = get_user_model()

UNAUTHENTICATED = {
    "code": "unauthenticated",
    "message": "Sign in to use the API.",
    "details": None,
    "retryable": False,
}


@pytest.fixture
def people():
    maria = User.objects.create_user("maria", password=PHRASE)
    peter = User.objects.create_user("peter", password=PHRASE)
    return maria, peter


def api(user=None) -> Client:
    client = Client(enforce_csrf_checks=True)
    if user is not None:
        client.force_login(user)
    return client


def token(client) -> str:
    """The CSRF token as the script of a page gets it: from the cookie."""
    assert client.get("/api/v1/trips").status_code in (200, 401)
    return client.cookies[settings.CSRF_COOKIE_NAME].value


def post(client, path, data, *, csrf=None, content_type=JSON):
    headers = {"HTTP_X_CSRFTOKEN": csrf} if csrf else {}
    return client.post(path, data=data, content_type=content_type, **headers)


def create(client, payload, *, csrf="auto", path="/api/v1/trips"):
    if csrf == "auto":
        csrf = token(client)
    return post(client, path, json.dumps(payload), csrf=csrf)


def test_without_a_session_the_answer_is_401_in_the_error_shape():
    response = api().get("/api/v1/trips")
    assert response.status_code == 401
    assert response["Content-Type"].startswith(JSON)
    assert response.json() == UNAUTHENTICATED
    assert response["Cache-Control"] == "private, no-store"


def test_without_a_session_a_state_change_is_refused_as_well():
    client = api()
    response = create(client, {"language": "en", "consent": True})
    assert response.status_code == 401
    assert response.json() == UNAUTHENTICATED
    assert Trip.objects.count() == 0


def test_the_first_answer_carries_the_csrf_cookie():
    client = api()
    assert client.get("/api/v1/trips").cookies[settings.CSRF_COOKIE_NAME].value


def test_a_state_change_without_the_csrf_token_is_refused_in_the_error_shape(people):
    maria, _peter = people
    response = create(api(maria), {"language": "en", "consent": True}, csrf=None)
    assert response.status_code == 403
    body = response.json()
    assert body["code"] == "csrf_failed" and body["retryable"] is False
    assert body["message"] == "The request lacks a valid CSRF token."
    assert Trip.objects.count() == 0


def test_a_trip_is_created_and_answered_with_its_id_and_revision(people):
    maria, peter = people
    response = create(api(maria), {"name": "Shanghai", "language": "en", "consent": True})
    assert response.status_code == 201
    body = response.json()
    trip = Trip.objects.get()
    assert uuid.UUID(body["trip_id"]) == trip.id
    assert body["revision"] == 1 and body["phase"] == "draft"
    assert (body["name"], body["language"]) == ("Shanghai", "en")
    assert body["consent_at"].endswith("Z")
    assert response["Cache-Control"] == "private, no-store"
    # The other person has gained nothing.
    with pytest.raises(ApiError) as caught:
        services.get_trip(peter, trip.id)
    assert caught.value.status == 404


def test_the_route_answers_with_a_trailing_slash_as_well(people):
    maria, _peter = people
    response = create(api(maria), {"language": "ru", "consent": True}, path="/api/v1/trips/")
    assert response.status_code == 201
    trip = Trip.objects.get()
    for path in (f"/api/v1/trips/{trip.id}", f"/api/v1/trips/{trip.id}/"):
        assert api(maria).get(path).json()["trip_id"] == str(trip.id)


@pytest.mark.parametrize(
    ("payload", "field"),
    [
        ({"language": "en"}, "consent"),
        ({"language": "en", "consent": "yes"}, "consent"),
        ({"consent": True}, "language"),
        ({"language": "de", "consent": True}, "language"),
        ({"language": "en", "consent": True, "name": "x" * 121}, "name"),
    ],
)
def test_an_invalid_trip_is_refused_with_the_field_named(people, payload, field):
    maria, _peter = people
    response = create(api(maria), payload)
    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "invalid" and body["retryable"] is False
    assert list(body["details"]) == [field] and body["details"][field]
    assert Trip.objects.count() == 0


@pytest.mark.parametrize("content_type", ["text/plain", "application/x-www-form-urlencoded"])
def test_a_body_that_is_not_json_is_refused(people, content_type):
    maria, _peter = people
    client = api(maria)
    response = post(
        client, "/api/v1/trips", "language=en", content_type=content_type, csrf=token(client)
    )
    assert response.status_code == 400
    assert response.json()["code"] == "invalid"


@pytest.mark.parametrize("body", ["{not json", "", "[1, 2]", '"a string"', "null"])
def test_a_body_that_is_not_a_json_object_is_refused(people, body):
    maria, _peter = people
    client = api(maria)
    response = post(client, "/api/v1/trips", body, csrf=token(client))
    assert response.status_code == 400
    assert response.json()["code"] == "invalid"


def test_the_list_holds_the_callers_trips_alone(people):
    maria, peter = people
    mine = services.create_trip(maria, language="en", name="mine", consent=True)
    services.create_trip(peter, language="en", name="not mine", consent=True)

    body = api(maria).get("/api/v1/trips").json()
    assert [trip["trip_id"] for trip in body["trips"]] == [str(mine.id)]
    assert body["trips"][0]["name"] == "mine"


def test_a_trip_is_read_by_its_owner_and_is_404_for_anybody_else(people):
    maria, peter = people
    trip = services.create_trip(maria, language="en", consent=True)

    assert api(maria).get(f"/api/v1/trips/{trip.id}").status_code == 200

    stranger = api(peter).get(f"/api/v1/trips/{trip.id}")
    missing = api(peter).get("/api/v1/trips/00000000-0000-4000-8000-000000000000")
    nonsense = api(peter).get("/api/v1/trips/not-a-uuid")
    for response in (stranger, missing, nonsense):
        assert response.status_code == 404
        assert response.json() == {
            "code": "not_found",
            "message": "Not found.",
            "details": None,
            "retryable": False,
        }
    # The two answers cannot be told apart, down to the body.
    assert stranger.content == missing.content == nonsense.content


def test_an_unknown_api_path_is_404_in_the_error_shape(people):
    maria, _peter = people
    for client in (api(maria), api()):
        response = client.get("/api/v1/nothing-here")
        assert response.status_code == 404
        assert response.json()["code"] == "not_found"


def test_a_method_the_route_does_not_have_is_405_and_names_the_allowed_ones(people):
    maria, _peter = people
    trip = services.create_trip(maria, language="en", consent=True)
    client = api(maria)
    response = client.delete(f"/api/v1/trips/{trip.id}", **{"HTTP_X_CSRFTOKEN": token(client)})
    assert response.status_code == 405
    # ``HEAD`` and ``OPTIONS`` are answered by the base class of every view.
    assert response["Allow"] == "GET, HEAD, OPTIONS"
    assert response.json()["code"] == "method_not_allowed"
    assert Trip.objects.count() == 1


def test_an_unknown_page_is_404_in_html():
    response = Client().get("/nowhere")
    assert response.status_code == 404
    assert response["Content-Type"].startswith("text/html")
    assert b"Not found" in response.content


def fail(*_args, **_kwargs):
    raise RuntimeError("a deliberate failure for the test")


def test_an_unexpected_failure_is_500_in_the_error_shape_and_says_nothing(
    people, monkeypatch, caplog
):
    """Through the real route and the real handler: a service that breaks.

    The person is told nothing about the cause; the log is told everything.
    """
    maria, _peter = people
    monkeypatch.setattr(services, "trips_of", fail)
    client = api(maria)
    client.raise_request_exception = False
    with caplog.at_level(logging.ERROR, logger="django.request"):
        response = client.get("/api/v1/trips")
    assert response.status_code == 500
    assert response.json() == {
        "code": "internal_error",
        "message": "The server could not complete the request.",
        "details": None,
        "retryable": True,
    }
    assert b"deliberate" not in response.content

    (record,) = [entry for entry in caplog.records if entry.name == "django.request"]
    assert record.levelno == logging.ERROR
    assert isinstance(record.exc_info[1], RuntimeError)
    assert (record.status_code, record.request.path) == (500, "/api/v1/trips")


def test_the_log_configuration_of_the_settings_writes_a_failure_to_the_console(people, monkeypatch):
    """The configuration applied as Django applies it at start-up, with the
    console handler writing into a string instead of the error stream."""
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    configure_logging(settings.LOGGING_CONFIG, settings.LOGGING)
    written = io.StringIO()
    streams = []
    for handler in root.handlers:
        if isinstance(handler, logging.StreamHandler):
            streams.append((handler, handler.stream))
            handler.stream = written
    try:
        maria, _peter = people
        client = api(maria)
        client.raise_request_exception = False
        # A refusal the person asked for is not written.
        assert client.get("/api/v1/nowhere").status_code == 404
        assert written.getvalue() == ""

        # A failed readiness probe (a test run has no broker) has written its
        # reason itself; its answer is not written again as an error.
        assert client.get("/readyz").status_code == 503
        probe = written.getvalue()
        assert "readiness: broker unavailable" in probe
        assert "Service Unavailable" not in probe

        monkeypatch.setattr(services, "trips_of", fail)
        assert client.get("/api/v1/trips").status_code == 500
        text = written.getvalue()[len(probe) :]
        assert "ERROR django.request: Internal Server Error: /api/v1/trips" in text
        assert "Traceback (most recent call last)" in text
        assert "RuntimeError: a deliberate failure for the test" in text
    finally:
        for handler, stream in streams:
            handler.stream = stream
        root.handlers[:] = handlers
        root.setLevel(level)


def test_an_unexpected_failure_on_a_page_is_500_in_html(people, monkeypatch):
    maria, _peter = people
    monkeypatch.setattr(services, "trips_of", fail)
    client = api(maria)
    client.raise_request_exception = False
    response = client.get("/trips/")
    assert response.status_code == 500
    assert b"deliberate" not in response.content
    assert b"could not complete the request" in response.content


def test_the_root_configuration_names_the_error_handlers():
    from travelbook import urls as root

    assert root.handler403 == "travelbook.web.errors.permission_denied"
    assert root.handler404 == "travelbook.web.errors.not_found"
    assert root.handler500 == "travelbook.web.errors.server_error"


def test_the_stylesheet_is_found_by_the_static_files_application():
    assert finders.find("web/screen.css") is not None
