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
from django.core.exceptions import PermissionDenied, SuspiciousOperation
from django.http import Http404
from django.http.request import RawPostDataException
from django.test import Client, RequestFactory, override_settings
from django.utils.log import DEFAULT_LOGGING, configure_logging

from travelbook.api.trips import TripsView
from travelbook.core.errors import ApiError
from travelbook.trips import services
from travelbook.trips.models import Trip
from travelbook.web.errors import permission_denied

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
NOT_READ = {
    "code": "invalid",
    "message": "The request could not be read.",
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
    assert response["Location"] == f"/api/v1/trips/{trip.id}"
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


@pytest.mark.parametrize(
    "body", ["{not json", "", "[1, 2]", '"a string"', "null", "[" * 5000 + "]" * 5000]
)
def test_a_body_that_is_not_a_json_object_is_refused(people, body):
    maria, _peter = people
    client = api(maria)
    response = post(client, "/api/v1/trips", body, csrf=token(client))
    assert response.status_code == 400
    assert response.json()["code"] == "invalid"


def test_a_name_that_cannot_be_stored_is_refused_not_a_failure(people):
    """The JSON escape of a lone surrogate decodes; it cannot go to the database."""
    maria, _peter = people
    client = api(maria)
    response = post(
        client,
        "/api/v1/trips",
        '{"language": "en", "consent": true, "name": "x\\ud800y"}',
        csrf=token(client),
    )
    assert response.status_code == 400
    assert list(response.json()["details"]) == ["name"]
    assert Trip.objects.count() == 0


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
    # From the prefix of the API on, with a version or without: never HTML.
    for path in ("/api/v1/nothing-here", "/api/v9/trips", "/api", "/api/"):
        for client in (api(maria), api()):
            response = client.get(path)
            assert response.status_code == 404, path
            assert response.json()["code"] == "not_found", path


def test_a_body_over_the_limit_of_the_server_is_413_in_the_error_shape(people, caplog):
    """A JSON body is read by the view. The endpoint does not answer it
    itself: what the server refuses is answered by the handler of the 400, in
    the shape — and written to the log as one line, like every body over the
    limit."""
    maria, _peter = people
    client = api(maria)
    csrf = token(client)
    with (
        override_settings(DATA_UPLOAD_MAX_MEMORY_SIZE=1024),
        caplog.at_level(logging.ERROR, logger="django.security"),
    ):
        response = post(
            client,
            "/api/v1/trips",
            json.dumps({"language": "en", "consent": True, "name": "x" * 2000}),
            csrf=csrf,
        )
    assert response.status_code == 413
    assert response.json() == {
        "code": "too_large",
        "message": "The request body is larger than the server reads.",
        "details": None,
        "retryable": False,
    }
    assert response["Cache-Control"] == "private, no-store"
    assert Trip.objects.count() == 0
    (written,) = [entry for entry in caplog.records if entry.name.startswith("django.security")]
    assert written.name == "django.security.RequestDataTooBig"


def test_an_integer_with_more_digits_than_the_decoder_reads_is_400(people):
    """Well-formed JSON, and still not read: the decoder of Python limits how
    many digits an integer may have, and says so with a ``ValueError`` that is
    neither a ``JSONDecodeError`` nor an encoding error."""
    maria, _peter = people
    client = api(maria)
    response = post(
        client,
        "/api/v1/trips",
        '{"language": "en", "consent": true, "count": ' + "1" * 5000 + "}",
        csrf=token(client),
    )
    assert response.status_code == 400
    assert response.json() == {
        "code": "invalid",
        "message": "The request body is not valid JSON.",
        "details": None,
        "retryable": False,
    }
    assert Trip.objects.count() == 0


def test_a_form_body_over_the_limit_is_413_in_the_error_shape_as_well(people):
    """A form body is read by the CSRF middleware — it looks for its token
    there — before any view runs: the handler of the 400 answers, in the same
    shape."""
    maria, _peter = people
    client = api(maria)
    token(client)  # the cookie; the form itself carries no token yet
    with override_settings(DATA_UPLOAD_MAX_MEMORY_SIZE=1024):
        response = client.post(
            "/api/v1/trips",
            data="name=" + "x" * 2000,
            content_type="application/x-www-form-urlencoded",
        )
    assert response.status_code == 413
    assert response.json()["code"] == "too_large"
    assert response["Cache-Control"] == "private, no-store"


def test_a_host_that_is_not_allowed_is_400_in_the_error_shape_under_the_api(people):
    maria, _peter = people
    response = api(maria).get("/api/v1/trips", HTTP_HOST="elsewhere.example")
    assert response.status_code == 400
    assert response.json() == {
        "code": "invalid",
        "message": "The request could not be read.",
        "details": None,
        "retryable": False,
    }
    assert response["Cache-Control"] == "private, no-store"
    # Outside the API, the same refusal is a page.
    page = api(maria).get("/trips/", HTTP_HOST="elsewhere.example")
    assert page.status_code == 400
    assert page["Content-Type"].startswith("text/html") and page["Cache-Control"] == "no-store"
    assert b"elsewhere.example" not in page.content


def test_a_method_the_route_does_not_have_is_405_and_names_the_allowed_ones(people):
    maria, _peter = people
    trip = services.create_trip(maria, language="en", consent=True)
    client = api(maria)
    csrf = {"HTTP_X_CSRFTOKEN": token(client), "HTTP_IDEMPOTENCY_KEY": "any-change"}
    # The route of one trip reads it and deletes it (PR-30); the rest is 405.
    for method in ("put", "patch", "post"):
        response = getattr(client, method)(
            f"/api/v1/trips/{trip.id}", data="", content_type="application/json", **csrf
        )
        assert response.status_code == 405
        # ``HEAD`` and ``OPTIONS`` are answered by the base class of every view.
        assert response["Allow"] == "DELETE, GET, HEAD, OPTIONS"
        assert response.json()["code"] == "method_not_allowed"
    assert Trip.objects.count() == 1
    assert Trip.objects.get(pk=trip.id).active is True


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
        # A refusal the person asked for is not written: a 404, a 401, a 405.
        assert client.get("/api/v1/nowhere").status_code == 404
        assert api().get("/api/v1/trips").status_code == 401
        assert client.delete("/api/v1/trips", HTTP_X_CSRFTOKEN=token(client)).status_code == 405
        assert written.getvalue() == ""

        # A failed readiness probe (a test run has no broker) has written its
        # reason itself; its answer is not written again as an error.
        assert client.get("/readyz").status_code == 503
        probe = written.getvalue()
        assert "readiness: broker unavailable" in probe
        assert "Service Unavailable" not in probe

        # What Django reports as a security event is written: a host that is
        # not allowed, as an error; a state change without the token, as a
        # warning; a body over the limit of the server, as an error — read by
        # the CSRF middleware or by the view alike. One line each: what
        # Django refused in one of its own middlewares carries the stack of
        # that middleware, which says no more than the line. The lines of the
        # request log for those refusals are not written.
        refused_host = client.get("/api/v1/trips", HTTP_HOST="elsewhere.example")
        without_token = client.post("/api/v1/trips", content_type=JSON)
        with override_settings(DATA_UPLOAD_MAX_MEMORY_SIZE=1024):
            too_big_form = client.post(
                "/api/v1/trips",
                data="name=" + "x" * 2000,
                content_type="application/x-www-form-urlencoded",
            )
            too_big_json = post(
                client, "/api/v1/trips", json.dumps({"name": "x" * 2000}), csrf=token(client)
            )
        assert (refused_host.status_code, without_token.status_code) == (400, 403)
        assert (too_big_form.status_code, too_big_json.status_code) == (413, 413)
        security = written.getvalue()[len(probe) :]
        limit = (
            "ERROR django.security.RequestDataTooBig: Request body exceeded "
            "settings.DATA_UPLOAD_MAX_MEMORY_SIZE."
        )
        # The timestamp is cut off each line.
        assert [line.split(" ", 2)[2] for line in security.splitlines()] == [
            "ERROR django.security.DisallowedHost: Invalid HTTP_HOST header: "
            "'elsewhere.example'. You may need to add 'elsewhere.example' to ALLOWED_HOSTS.",
            "WARNING django.security.csrf: Forbidden (CSRF token missing.): /api/v1/trips",
            limit,
            limit,
        ]

        monkeypatch.setattr(services, "trips_of", fail)
        assert client.get("/api/v1/trips").status_code == 500
        failure = written.getvalue()[len(probe) + len(security) :]
        assert "ERROR django.request: Internal Server Error: /api/v1/trips" in failure
        assert "Traceback (most recent call last)" in failure
        assert "RuntimeError: a deliberate failure for the test" in failure

        # A security event raised in the code of the application keeps its
        # traceback: that is what says where it happened. Only the four
        # refusals Django makes in its own middlewares lose theirs.
        monkeypatch.setattr(
            services,
            "trips_of",
            raising(SuspiciousOperation("a request the server would not read")),
        )
        assert client.get("/api/v1/trips").status_code == 400
        event = written.getvalue()[len(probe) + len(security) + len(failure) :]
        assert (
            "ERROR django.security.SuspiciousOperation: a request the server would not read"
            in event
        )
        assert "Traceback (most recent call last)" in event
        assert event.rstrip().endswith(
            "django.core.exceptions.SuspiciousOperation: a request the server would not read"
        )
    finally:
        for handler, stream in streams:
            handler.stream = stream
        root.handlers[:] = handlers
        root.setLevel(level)


@pytest.mark.parametrize("debug", [False, True])
def test_a_record_of_django_is_written_once_by_the_one_handler_in_debug_mode_too(
    monkeypatch, debug
):
    """At start-up Django applies its own default before the configuration of
    the project. That default puts a console handler on the ``django`` logger,
    which writes wherever debug mode is on — without the filters of the
    project. The project takes it away: one handler, the one of the project,
    in the local profile as well."""
    monkeypatch.setattr(settings, "DEBUG", debug)
    root = logging.getLogger()
    django_logger = logging.getLogger("django")
    keep = (root.handlers[:], root.level, django_logger.handlers[:])
    try:
        configure_logging(settings.LOGGING_CONFIG, DEFAULT_LOGGING)
        configure_logging(settings.LOGGING_CONFIG, settings.LOGGING)
        written = io.StringIO()
        replaced = []
        for holder in (root, django_logger):
            for handler in holder.handlers:
                if isinstance(handler, logging.StreamHandler):
                    replaced.append((handler, handler.stream))
                    handler.stream = written
        logging.getLogger("django.security.Probe").error("one event")
        logging.getLogger("django").error("another event")
        assert written.getvalue().count("one event") == 1
        assert written.getvalue().count("another event") == 1
        (the_handler,) = [h for h in root.handlers if isinstance(h, logging.StreamHandler)]
        assert [type(f).__name__ for f in the_handler.filters] == [
            "NoTracebackOfAMiddlewareRefusal"
        ]
    finally:
        for handler, stream in replaced:
            handler.stream = stream
        root.handlers[:] = keep[0]
        root.setLevel(keep[1])
        django_logger.handlers[:] = keep[2]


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

    assert root.handler400 == "travelbook.web.errors.bad_request"
    assert root.handler403 == "travelbook.web.errors.permission_denied"
    assert root.handler404 == "travelbook.web.errors.not_found"
    assert root.handler500 == "travelbook.web.errors.server_error"


def raising(error):
    """A service that raises ``error`` instead of answering."""

    def refuse(*_args, **_kwargs):
        raise error

    return refuse


@pytest.mark.parametrize(
    ("raised", "status", "body"),
    [
        (
            Http404(),
            404,
            {"code": "not_found", "message": "Not found.", "details": None, "retryable": False},
        ),
        (
            PermissionDenied(),
            403,
            {
                "code": "forbidden",
                "message": "This request is not allowed.",
                "details": None,
                "retryable": False,
            },
        ),
    ],
    ids=["Http404", "PermissionDenied"],
)
def test_what_an_endpoint_lets_escape_of_djangos_refusals_is_the_shape_wherever_it_is(
    people, monkeypatch, raised, status, body
):
    """The base class of the endpoints, called at a path outside the prefix of
    the API with no handler of the root configuration in between: the shape
    is the endpoint's own, not a page of Django's."""
    maria, _peter = people
    monkeypatch.setattr(services, "trips_of", raising(raised))
    request = RequestFactory().get("/beside/")
    request.user = maria
    response = TripsView.as_view()(request)
    assert response.status_code == status
    assert json.loads(response.content) == body
    assert response["Content-Type"].startswith("application/json")
    assert response["Cache-Control"] == "private, no-store"


def test_a_security_event_raised_inside_an_endpoint_is_400_in_the_shape_and_is_written(
    people, monkeypatch, caplog
):
    """Not caught by the endpoint: Django answers it with the handler of the
    400 and reports it, with the place in the code where it happened."""
    maria, _peter = people
    monkeypatch.setattr(
        services, "trips_of", raising(SuspiciousOperation("a request the server would not read"))
    )
    client = api(maria)
    client.raise_request_exception = False
    with caplog.at_level(logging.ERROR, logger="django.security"):
        response = client.get("/api/v1/trips")
    assert response.status_code == 400
    assert response.json() == NOT_READ
    (record,) = [entry for entry in caplog.records if entry.name.startswith("django.security")]
    assert record.name == "django.security.SuspiciousOperation"
    assert isinstance(record.exc_info[1], SuspiciousOperation)


def test_a_mistake_of_the_server_inside_an_endpoint_is_500_and_tells_the_operator(
    people, monkeypatch, caplog
):
    """A body read after its stream was read is the server's own mistake: a
    500 with the traceback, not a 400 that would hide it."""
    maria, _peter = people
    monkeypatch.setattr(
        services, "trips_of", raising(RawPostDataException("read after the stream"))
    )
    client = api(maria)
    client.raise_request_exception = False
    with caplog.at_level(logging.ERROR, logger="django.request"):
        response = client.get("/api/v1/trips")
    assert response.status_code == 500
    assert response.json()["code"] == "internal_error"
    (record,) = [entry for entry in caplog.records if entry.name == "django.request"]
    assert isinstance(record.exc_info[1], RawPostDataException)


def test_the_page_of_a_403_is_not_the_page_of_a_failed_csrf_check(people, monkeypatch):
    """Through the real route and the real handler for a 403."""
    maria, _peter = people
    monkeypatch.setattr(services, "trips_of", raising(PermissionDenied()))
    client = api(maria)
    client.raise_request_exception = False
    response = client.get("/trips/")
    assert response.status_code == 403
    assert response["Content-Type"].startswith("text/html")
    assert response["Cache-Control"] == "no-store"
    assert b"You are not allowed to do that." in response.content
    assert b"could not be verified" not in response.content


def test_under_a_script_name_the_api_still_gets_the_shape():
    """Mounted under a script name, ``path`` carries it and ``path_info``
    does not. The router matches ``path_info``; the handlers read the same,
    so a path of the API is never answered with a page."""
    response = Client(raise_request_exception=False).get("/api/v1/nowhere", SCRIPT_NAME="/mounted")
    assert response.wsgi_request.path == "/mounted/api/v1/nowhere"
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


def test_the_handler_of_a_403_answers_in_the_shape_from_the_prefix_of_the_api_on():
    """No route outside the base class of the endpoints raises ``PermissionDenied``
    today; the handler is ready for one that does."""
    for path in ("/api", "/api/", "/api/v1/nowhere", "/api/nowhere"):
        response = permission_denied(RequestFactory().get(path))
        assert response.status_code == 403, path
        assert json.loads(response.content) == {
            "code": "forbidden",
            "message": "This request is not allowed.",
            "details": None,
            "retryable": False,
        }
        assert response["Cache-Control"] == "private, no-store"


def test_the_stylesheet_is_found_by_the_static_files_application():
    assert finders.find("web/screen.css") is not None
