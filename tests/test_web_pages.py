"""The pages: signing up, in and out; the trips; and a stored file of a trip.

The clients here enforce the CSRF check; a token is read from the form of the
page it belongs to, as a browser sends it.
"""

import logging
import os
import re
import uuid
from importlib import import_module

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.contrib.staticfiles.storage import staticfiles_storage
from django.test import Client, override_settings

from travelbook.accounts import services as accounts
from travelbook.core.errors import ApiError
from travelbook.core.storage import LocalStorage
from travelbook.trips import services
from travelbook.trips.models import Trip
from travelbook.web import trips as trip_pages
from travelbook.web.forms import TripForm

pytestmark = pytest.mark.django_db

SessionStore = import_module(settings.SESSION_ENGINE).SessionStore

PHRASE = "a passphrase chosen for a test account"
User = get_user_model()
TOKEN = re.compile(r'name="csrfmiddlewaretoken" value="([^"]+)"')
PDF = b"%PDF-1.4 a proof stored for the test"
ONE_ANSWER = b"Please enter a correct username and password."


def page_client(user=None) -> Client:
    client = Client(enforce_csrf_checks=True)
    if user is not None:
        client.force_login(user)
    return client


def form_of(client, path) -> dict:
    """The hidden token of the form on a page."""
    response = client.get(path)
    assert response.status_code == 200, response.status_code
    match = TOKEN.search(response.content.decode("utf-8"))
    assert match, response.content[:300]
    return {"csrfmiddlewaretoken": match.group(1)}


def submit(client, path, fields, *, source=None):
    """POST a form with the token of the page it came from."""
    return client.post(path, {**form_of(client, source or path), **fields})


def sign_up_fields(name, phrase=PHRASE, code=""):
    return {"username": name, "email": "", "password": phrase, "invite_code": code}


def sign_in_fields(name, phrase=PHRASE, **extra):
    return {"username": name, "password": phrase, **extra}


def test_the_root_leads_a_visitor_to_the_sign_in_page():
    response = Client().get("/", follow=True)
    assert response.redirect_chain == [("/trips/", 302), ("/accounts/login/?next=/trips/", 302)]
    assert b"Sign in" in response.content


def test_a_person_creates_an_account_with_their_own_passphrase_and_is_signed_in():
    client = page_client()
    response = submit(client, "/accounts/signup/", sign_up_fields("maria"))
    assert response.status_code == 302 and response.url == "/trips/"
    user = User.objects.get()
    assert user.username == "maria" and user.check_password(PHRASE)
    assert client.get("/trips/").status_code == 200
    assert client.session["_auth_user_id"] == str(user.id)


def test_a_weak_passphrase_is_refused_and_no_account_is_made():
    client = page_client()
    response = submit(client, "/accounts/signup/", sign_up_fields("maria", "short"))
    assert response.status_code == 200
    assert User.objects.count() == 0
    page = response.content.decode("utf-8")
    assert "at least 8 characters" in page
    # What was typed as a passphrase is not written back into the page.
    assert 'value="short"' not in page


def test_a_field_the_browser_got_wrong_stops_the_account_before_anything_is_made():
    """The form is found valid first; only then is the account made. A code
    too long for its field is refused by the form, and no half-made account
    is left behind for the next attempt."""
    response = submit(page_client(), "/accounts/signup/", sign_up_fields("maria", code="x" * 65))
    assert response.status_code == 200 and User.objects.count() == 0
    assert b"at most 64 characters (it has 65)" in response.content
    assert submit(page_client(), "/accounts/signup/", sign_up_fields("maria")).status_code == 302


def test_spaces_belong_to_the_passphrase_as_it_was_typed():
    phrase = "  a passphrase with spaces around  "
    client = page_client()
    assert submit(client, "/accounts/signup/", sign_up_fields("maria", phrase)).status_code == 302
    user = User.objects.get()
    assert user.check_password(phrase)
    assert not user.check_password(phrase.strip())


def test_the_sign_up_page_is_not_kept_by_a_cache_and_shows_no_passphrase_back():
    client = page_client()
    page = client.get("/accounts/signup/")
    assert page["Cache-Control"] == "max-age=0, no-cache, no-store, must-revalidate, private"
    User.objects.create_user("maria", password=PHRASE)
    phrase = "another passphrase of the same person"
    refused = submit(client, "/accounts/signup/", sign_up_fields("maria", phrase))
    assert refused.status_code == 200 and User.objects.count() == 1
    assert b"already taken" in refused.content
    assert phrase.encode() not in refused.content
    assert refused["Cache-Control"] == page["Cache-Control"]


def test_signing_up_gives_the_visitor_a_new_session_key():
    """Session fixation: the key a visitor arrived with does not survive sign-up."""
    client = page_client()
    arrival = SessionStore()
    arrival["something"] = "kept across the sign-up"
    arrival.create()
    before = arrival.session_key
    client.cookies[settings.SESSION_COOKIE_NAME] = before

    response = submit(client, "/accounts/signup/", sign_up_fields("maria"))
    assert response.status_code == 302
    after = client.cookies[settings.SESSION_COOKIE_NAME].value
    assert after and after != before
    assert client.session["_auth_user_id"] == str(User.objects.get().id)
    assert client.session["something"] == "kept across the sign-up"
    assert not Session.objects.filter(session_key=before).exists()


def test_sign_up_without_the_csrf_token_is_refused():
    client = page_client()
    response = client.post("/accounts/signup/", sign_up_fields("maria"))
    assert response.status_code == 403
    assert b"could not be verified" in response.content
    assert User.objects.count() == 0


@override_settings(SIGNUP_MODE="invite")
def test_with_the_gate_closed_the_sign_up_page_asks_for_an_invitation():
    client = page_client()
    assert "needs an invitation" in client.get("/accounts/signup/").content.decode("utf-8")
    refused = submit(client, "/accounts/signup/", sign_up_fields("maria"))
    assert refused.status_code == 200 and User.objects.count() == 0
    assert "An invitation is required" in refused.content.decode("utf-8")

    # A code the service does not know: refused by the service, after the form
    # was found valid, and said on the field.
    unknown = submit(
        client, "/accounts/signup/", sign_up_fields("maria", code="not-an-issued-code")
    )
    assert unknown.status_code == 200 and User.objects.count() == 0
    assert b"This invitation is not valid." in unknown.content

    accepted = submit(
        client, "/accounts/signup/", sign_up_fields("maria", code=accounts.issue_invite())
    )
    assert accepted.status_code == 302 and User.objects.count() == 1


def test_a_signed_in_person_is_sent_on_from_the_account_pages():
    maria = User.objects.create_user("maria", password=PHRASE)
    client = page_client(maria)
    assert client.get("/accounts/signup/", follow=True).redirect_chain[-1][0] == "/trips/"
    assert client.get("/accounts/login/", follow=True).redirect_chain[-1][0] == "/trips/"


def test_signing_in_and_out():
    maria = User.objects.create_user("maria", password=PHRASE)
    client = page_client()

    wrong = submit(client, "/accounts/login/", sign_in_fields("maria", PHRASE + "?"))
    assert wrong.status_code == 200 and ONE_ANSWER in wrong.content
    assert "_auth_user_id" not in client.session

    right = submit(client, "/accounts/login/", sign_in_fields("maria"))
    assert right.status_code == 302 and right.url == "/trips/"
    assert client.session["_auth_user_id"] == str(maria.id)

    assert client.get("/accounts/logout/").status_code == 405
    out = submit(client, "/accounts/logout/", {}, source="/trips/")
    assert out.status_code == 302 and out.url == "/accounts/login/"
    assert "_auth_user_id" not in client.session
    assert client.get("/trips/").status_code == 302


def test_an_unknown_name_and_a_wrong_passphrase_give_one_answer():
    client = page_client()
    unknown = submit(client, "/accounts/login/", sign_in_fields("nobody"))
    assert unknown.status_code == 200 and ONE_ANSWER in unknown.content


def test_a_next_address_of_another_site_is_not_followed():
    User.objects.create_user("maria", password=PHRASE)
    client = page_client()
    response = submit(
        client, "/accounts/login/", sign_in_fields("maria", next="https://elsewhere.example/")
    )
    assert response.status_code == 302 and response.url == "/trips/"


def test_a_next_address_of_this_site_is_followed():
    User.objects.create_user("maria", password=PHRASE)
    client = page_client()
    response = submit(client, "/accounts/login/", sign_in_fields("maria", next="/healthz"))
    assert response.status_code == 302 and response.url == "/healthz"


def test_signing_in_gives_the_visitor_a_new_session_key():
    """Session fixation: the key a visitor arrived with does not survive sign-in."""
    maria = User.objects.create_user("maria", password=PHRASE)
    client = page_client()
    # The visitor already has a session, as after any answer that wrote to it.
    arrival = SessionStore()
    arrival["something"] = "kept across the sign-in"
    arrival.create()
    before = arrival.session_key
    client.cookies[settings.SESSION_COOKIE_NAME] = before

    response = submit(client, "/accounts/login/", sign_in_fields("maria"))
    assert response.status_code == 302
    after = client.cookies[settings.SESSION_COOKIE_NAME].value
    assert after and after != before
    assert client.session["_auth_user_id"] == str(maria.id)
    # The data of the visit is kept; the old key opens nothing.
    assert client.session["something"] == "kept across the sign-in"
    assert not Session.objects.filter(session_key=before).exists()


def test_a_signed_in_person_posting_the_sign_in_form_stays_themselves():
    maria = User.objects.create_user("maria", password=PHRASE)
    User.objects.create_user("peter", password=PHRASE)
    client = page_client(maria)
    before = client.cookies[settings.SESSION_COOKIE_NAME].value
    # Django's sign-in view sends a signed-in person on without reading the form.
    response = submit(client, "/accounts/login/", sign_in_fields("peter"), source="/trips/")
    assert response.status_code == 302 and response.url == "/trips/"
    assert client.session["_auth_user_id"] == str(maria.id)
    assert client.cookies[settings.SESSION_COOKIE_NAME].value == before


def test_the_trips_page_shows_the_persons_trips_alone():
    maria = User.objects.create_user("maria", password=PHRASE)
    peter = User.objects.create_user("peter", password=PHRASE)
    services.create_trip(maria, language="en", name="Lisbon", consent=True)
    services.create_trip(peter, language="en", name="a trip of peter", consent=True)

    page = page_client(maria).get("/trips/")
    assert page.status_code == 200
    assert b"Lisbon" in page.content and b"maria" in page.content
    assert b"a trip of peter" not in page.content and b"peter" not in page.content


def test_a_trip_is_created_from_the_page():
    maria = User.objects.create_user("maria", password=PHRASE)
    client = page_client(maria)
    response = submit(client, "/trips/", {"name": "Kyoto", "language": "ru", "consent": "on"})
    trip = Trip.objects.get()
    assert trip.owner == maria and trip.language == "ru"
    assert response.status_code == 302 and response.url == f"/trips/{trip.id}/"
    page = client.get(response.url)
    assert page.status_code == 200
    assert b"Kyoto" in page.content and b"Russian" in page.content


def test_the_consent_box_is_required_to_create_a_trip_from_the_page():
    maria = User.objects.create_user("maria", password=PHRASE)
    response = submit(page_client(maria), "/trips/", {"name": "Kyoto", "language": "ru"})
    assert response.status_code == 200 and Trip.objects.count() == 0


def raising(error):
    """A service that raises ``error`` instead of answering."""

    def refuse(*_args, **_kwargs):
        raise error

    return refuse


@pytest.mark.parametrize(
    ("refusal", "shown"),
    [
        (
            ApiError(
                "invalid",
                "The trip could not be created.",
                400,
                {"name": ["This name cannot be used."]},
            ),
            {"name": ["This name cannot be used."]},
        ),
        (
            ApiError("forbidden", "This request is not allowed.", 403),
            {"__all__": ["This request is not allowed."]},
        ),
        (
            # A field it named without saying anything: nothing to show for it there.
            ApiError("invalid", "The trip could not be created.", 400, {"name": []}),
            {"__all__": ["The trip could not be created."]},
        ),
    ],
    ids=["on a field", "above the form", "a field named with nothing to say"],
)
def test_what_the_trip_service_refuses_comes_back_where_it_said(monkeypatch, refusal, shown):
    """The form checks what the browser sent and the service decides. What
    the service refuses is shown on the field it named, or above the form
    when it said nothing for a field; no trip is made."""
    monkeypatch.setattr(services, "create_trip", raising(refusal))
    maria = User.objects.create_user("maria", password=PHRASE)
    form = TripForm({"name": "Shanghai", "language": "en", "consent": "on"})
    assert form.is_valid(), form.errors
    assert form.create(maria) is None
    assert form.errors == shown
    assert Trip.objects.count() == 0


def test_an_address_longer_than_the_record_holds_is_refused_before_anything_is_made():
    """Valid for the validator of Django (it takes up to 320 characters), too
    long for the record: refused on the page, and not a 500 at the insert."""
    address = "a" * 64 + "@" + ("b" * 30 + ".") * 7 + "com"  # 285 characters
    response = submit(
        page_client(), "/accounts/signup/", {**sign_up_fields("maria"), "email": address}
    )
    assert response.status_code == 200 and User.objects.count() == 0
    assert b"at most 254 characters (it has 285)" in response.content


def test_a_refusal_of_the_trips_service_on_the_list_page_is_a_404_page(monkeypatch):
    """The list page answers like the other pages: what the service refuses
    as "not for you" is one 404 page, never a 500."""
    maria = User.objects.create_user("maria", password=PHRASE)
    client = page_client(maria)
    client.raise_request_exception = False
    monkeypatch.setattr(
        services, "trips_of", raising(ApiError("forbidden", "This account is not active.", 403))
    )
    response = client.get("/trips/")
    assert response.status_code == 404
    assert b"could not complete the request" not in response.content


def test_an_account_switched_off_loses_what_its_session_gave_at_once():
    """The operator switches an account off while it has a session: at the
    next request the session is nobody's, and the page of the trips asks to
    sign in."""
    maria = User.objects.create_user("maria", password=PHRASE)
    client = page_client(maria)
    assert client.get("/trips/").status_code == 200
    maria.is_active = False
    maria.save(update_fields=["is_active"])
    response = client.get("/trips/")
    assert response.status_code == 302 and response.url.startswith("/accounts/login/")


def test_the_trips_page_cannot_be_posted_to_without_the_csrf_token():
    maria = User.objects.create_user("maria", password=PHRASE)
    response = page_client(maria).post(
        "/trips/", {"name": "Kyoto", "language": "ru", "consent": "on"}
    )
    assert response.status_code == 403 and Trip.objects.count() == 0


def test_a_visitor_is_asked_to_sign_in_before_a_trip_page():
    maria = User.objects.create_user("maria", password=PHRASE)
    trip = services.create_trip(maria, language="en", name="Shanghai", consent=True)
    response = Client().get(f"/trips/{trip.id}/")
    assert response.status_code == 302
    assert response.url.startswith("/accounts/login/?next=")


def test_a_trip_of_somebody_else_is_a_404_page():
    maria = User.objects.create_user("maria", password=PHRASE)
    peter = User.objects.create_user("peter", password=PHRASE)
    trip = services.create_trip(maria, language="en", name="Shanghai", consent=True)
    response = page_client(peter).get(f"/trips/{trip.id}/")
    assert response.status_code == 404
    assert b"Not found" in response.content and b"Shanghai" not in response.content


def stored(root, trip, data=PDF, category="pdf", suffix="pdf") -> str:
    return LocalStorage(root).save(trip.id, category, data, suffix)


@pytest.fixture
def proof(private_media):
    """A trip of Maria with one stored file; the file belongs to her alone."""
    maria = User.objects.create_user("maria", password=PHRASE)
    peter = User.objects.create_user("peter", password=PHRASE)
    trip = services.create_trip(maria, language="en", consent=True)
    key = stored(private_media, trip)
    return maria, peter, trip, key, f"/trips/{trip.id}/files/{key}"


def test_the_owner_downloads_a_stored_file_as_an_attachment(proof):
    maria, _peter, _trip, key, url = proof
    response = page_client(maria).get(url)
    assert response.status_code == 200
    assert b"".join(response.streaming_content) == PDF
    assert response["Content-Type"] == "application/pdf"
    assert response["Content-Disposition"] == f'attachment; filename="{key.rsplit("/", 1)[1]}"'
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["Content-Security-Policy"] == "default-src 'none'"
    assert response["Cache-Control"] == "private, no-store"


def test_an_image_is_sent_with_its_own_content_type(private_media):
    maria = User.objects.create_user("maria", password=PHRASE)
    trip = services.create_trip(maria, language="en", consent=True)
    key = stored(private_media, trip, b"\xff\xd8\xff\xe0 image bytes", "original", "jpg")
    response = page_client(maria).get(f"/trips/{trip.id}/files/{key}")
    assert (response.status_code, response["Content-Type"]) == (200, "image/jpeg")


def test_a_stored_svg_is_an_attachment_no_browser_runs(private_media):
    """A stored vector drawing (the system-made svg of a V11/I09) is never
    served as a page a browser would run: it is an attachment, under the
    policy that runs no script of its own (F1c)."""
    maria = User.objects.create_user("maria", password=PHRASE)
    trip = services.create_trip(maria, language="en", consent=True)
    drawing = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="120mm" height="92mm" '
        'viewBox="0 0 120 92"><rect x="1" y="1" width="118" height="90" '
        'fill="#f7f4ee"/></svg>'
    ).encode("utf-8")
    key = stored(private_media, trip, drawing, "art", "svg")
    response = page_client(maria).get(f"/trips/{trip.id}/files/{key}")
    assert response.status_code == 200
    assert b"".join(response.streaming_content) == drawing
    assert response["Content-Type"] == "image/svg+xml"
    assert response["Content-Disposition"] == f'attachment; filename="{key.rsplit("/", 1)[1]}"'
    assert response["Content-Security-Policy"] == "default-src 'none'"
    assert response["X-Content-Type-Options"] == "nosniff"


def test_nobody_else_gets_the_file_and_the_answers_are_indistinguishable(proof):
    maria, peter, trip, _key, url = proof
    stranger = page_client(peter).get(url)
    visitor = Client().get(url)
    absent = page_client(maria).get(f"/trips/{trip.id}/files/{trip.id}/pdf/{uuid.uuid4()}.pdf")
    assert page_client(maria).get(url).status_code == 200
    # One answer for the three, down to the bytes: no redirect either.
    assert stranger.content == visitor.content == absent.content
    for response in (stranger, visitor, absent):
        assert response.status_code == 404
        assert b"%PDF" not in response.content


def test_a_stored_file_is_read_through_the_route_and_never_written(proof):
    maria, _peter, _trip, _key, url = proof
    client = page_client(maria)
    csrf = form_of(client, "/trips/")["csrfmiddlewaretoken"]
    for method in ("post", "put", "patch", "delete"):
        response = getattr(client, method)(url, **{"HTTP_X_CSRFTOKEN": csrf})
        assert response.status_code == 405, method
        assert response["Allow"] == "GET, HEAD"
    # Read, with or without a body asked for; and the file is still there.
    assert client.head(url).status_code == 200
    assert client.get(url).status_code == 200


def test_a_key_of_another_trip_or_a_path_outside_the_storage_is_404(private_media):
    maria = User.objects.create_user("maria", password=PHRASE)
    trip = services.create_trip(maria, language="en", consent=True)
    other = services.create_trip(maria, language="en", consent=True)
    client = page_client(maria)
    foreign_key = stored(private_media, other)
    # Maria owns both trips, but a file is reached only under the trip of its key.
    assert client.get(f"/trips/{trip.id}/files/{foreign_key}").status_code == 404
    stem = uuid.uuid4()
    for bad in (
        "../../etc/passwd",
        f"{trip.id}/pdf/../../../etc/passwd",
        "%2e%2e%2f%2e%2e%2fetc%2fpasswd",
        f"{trip.id}/pdf/{stem}",  # no suffix
        f"{trip.id}/pdf/{stem}.svg",
        f"{trip.id}/pdf/not-a-uuid.pdf",
        f"{trip.id}/pdf/{stem}.pdf/extra",
    ):
        assert client.get(f"/trips/{trip.id}/files/{bad}").status_code == 404, bad


def test_a_file_that_cannot_be_read_is_logged_by_the_kind_of_failure_alone(
    proof, private_media, caplog
):
    maria, _peter, trip, key, _url = proof
    services.open_private_file(maria, trip.id, key).handle.close()
    (private_media / key).unlink()
    with (
        caplog.at_level(logging.WARNING, logger="travelbook.trips.services"),
        pytest.raises(ApiError) as caught,
    ):
        services.open_private_file(maria, trip.id, key)
    assert caught.value.status == 404
    (record,) = caplog.records
    # The class name and nothing else: no path, no key.
    assert record.getMessage() == "A private file could not be opened (FileNotFoundError)."
    assert key not in record.getMessage()


def test_a_file_that_cannot_be_sent_is_closed_and_the_failure_is_a_500(proof, monkeypatch):
    """If the answer itself cannot be built, the file that was opened for it
    is not left open; the failure is a 500 like any other."""
    maria, _peter, trip, key, _url = proof
    opened = services.open_private_file(maria, trip.id, key)
    monkeypatch.setattr(services, "open_private_file", lambda *_args, **_kwargs: opened)

    def cannot_send(*_args, **_kwargs):
        raise OSError("a deliberate failure for the test")

    monkeypatch.setattr(trip_pages, "FileResponse", cannot_send)
    client = page_client(maria)
    client.raise_request_exception = False
    response = client.get(f"/trips/{trip.id}/files/{key}")
    assert response.status_code == 500
    assert b"deliberate" not in response.content
    assert opened.handle.closed


def test_a_file_that_is_a_link_out_of_the_storage_is_404_through_the_route(
    proof, private_media, tmp_path
):
    """A link put where a stored file should be, pointing out of the storage:
    the service refuses it before anything is opened, and the route answers
    404 as for an absent file."""
    maria, _peter, trip, key, url = proof
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    target = elsewhere / "not-for-the-application.pdf"
    target.write_bytes(b"behind a link")
    real = private_media / key
    real.unlink()
    try:
        os.symlink(os.fspath(target), os.fspath(real))
    except (NotImplementedError, OSError) as error:
        pytest.skip(f"symbolic links cannot be made here: {type(error).__name__}")

    with pytest.raises(ApiError) as caught:
        services.open_private_file(maria, trip.id, key)
    assert caught.value.status == 404
    response = page_client(maria).get(url)
    assert response.status_code == 404
    assert b"behind a link" not in response.content


def test_an_error_page_renders_when_the_stylesheet_cannot_be_looked_up(monkeypatch):
    """In production the stylesheet is found through a manifest that a broken
    release can leave stale. An error page brings its own style and asks for
    nothing; an ordinary page depends on the manifest."""

    def no_manifest(name, *_args, **_kwargs):
        raise ValueError(f"Missing staticfiles manifest entry for '{name}'")

    monkeypatch.setattr(staticfiles_storage, "url", no_manifest)
    visitor = Client()
    page = visitor.get("/nowhere")
    assert page.status_code == 404 and b"Not found" in page.content
    assert b"screen.css" not in page.content and b"<style>" in page.content
    with pytest.raises(ValueError):
        visitor.get("/accounts/login/")


def fail(*_args, **_kwargs):
    raise RuntimeError("a deliberate failure for the test")


def test_an_error_page_is_the_same_for_everybody_and_reads_nothing_from_the_database(
    proof, django_assert_num_queries
):
    maria, _peter, _trip, _key, _url = proof
    client = page_client(maria)
    with django_assert_num_queries(0):
        signed_in = client.get("/nowhere")
        visitor = Client().get("/nowhere")
    assert signed_in.status_code == visitor.status_code == 404
    # No name, no way to sign out: nothing that tells the two answers apart.
    assert signed_in.content == visitor.content
    assert b"Sign out" not in signed_in.content


def test_the_server_error_page_renders_when_the_database_is_the_failure(monkeypatch):
    maria = User.objects.create_user("maria", password=PHRASE)
    client = page_client(maria)
    client.raise_request_exception = False
    monkeypatch.setattr(services, "trips_of", fail)
    # No session can be read: whatever would ask who is signed in breaks too.
    monkeypatch.setattr(SessionStore, "load", fail)
    response = client.get("/trips/")
    assert response.status_code == 500
    assert b"could not complete the request" in response.content
    assert b"deliberate" not in response.content


def test_the_storage_is_served_by_no_public_path(proof):
    maria, _peter, _trip, key, _url = proof
    client = page_client(maria)
    for prefix in ("private-media", "media", "static", "files"):
        assert client.get(f"/{prefix}/{key}").status_code == 404, prefix
