"""The API of the commands of the person: ``/api/v1/trips/{id}/corrections``
(spec/02, ``POST``).

The clients here enforce the CSRF check, as the middleware does outside tests;
a token is taken from the cookie the first answer sets, which is what the
script of a page does. What is decided is the service's, and is tested there
(``tests.test_corrections``): here it is what travels — the JSON body, the
headers, the shapes of the answers, and whose trip is answered. The records a
command names are written as the tests' own stand-ins: a photo as a row (the
storage is never opened) and a story as the interview keeps one. No model is
called.
"""

import hashlib
import json
import uuid

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_interview_kit import new_key
from travelbook.core import storage
from travelbook.interview.models import Answer, Session
from travelbook.knowledge.models import Correction
from travelbook.trips import services
from travelbook.trips.models import Asset

pytestmark = pytest.mark.django_db

PHRASE = "a passphrase chosen for a test account"
User = get_user_model()
JSON = "application/json"
UNAUTHENTICATED = {
    "code": "unauthenticated",
    "message": "Sign in to use the API.",
    "details": None,
    "retryable": False,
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


@pytest.fixture
def owner(db):
    return User.objects.create_user("owner", password=PHRASE)


@pytest.fixture
def trip(owner):
    return services.create_trip(owner, language="ru", consent=True)


@pytest.fixture
def stranger(db):
    return User.objects.create_user("stranger", password=PHRASE)


def asset_of(trip) -> str:
    """A photo of the trip, as a row; its files are never opened here."""
    revision = trip.revisions.get(number=trip.current_revision)
    ordinal = trip.assets.count() + 1
    row = Asset.objects.create(
        trip=trip,
        revision=revision,
        ordinal=ordinal,
        name=f"street-{ordinal}.jpg",
        status="ready",
        active=True,
        original_key=storage.new_key(trip.id, "original", "jpg"),
        proxy_key=storage.new_key(trip.id, "proxy", "jpg"),
        thumbnail_key=storage.new_key(trip.id, "thumbnail", "jpg"),
        width=10,
        height=10,
        byte_size=100,
        content_hash=hashlib.sha256(f"{trip.id}-{ordinal}".encode()).hexdigest(),
        format="jpeg",
    )
    return f"asset:{row.id}"


def story_of(trip, text="Ждали поезд на вокзале") -> str:
    """A story the person gave, as a row of the interview (the session is its
    one record; a story names no prompt)."""
    session = Session.objects.create(trip=trip)
    row = Answer.objects.create(
        session=session,
        trip=trip,
        revision=trip.revisions.get(number=trip.current_revision),
        kind="story",
        status="answered",
        option_ids=[],
        hero_ref="",
        text=text,
        topic_ref="",
        memory_ref="",
        idempotency_key=new_key(),
        request_hash="d" * 64,
    )
    return f"answer:{row.id}"


def post(client, trip, body, *, key=None, csrf="", expected=None):
    headers = {"Content-Type": JSON}
    if key is not None:
        headers["Idempotency-Key"] = key
    if csrf:
        headers["X-CSRFToken"] = csrf
    if expected is not None:
        headers["Expected-Revision"] = str(expected)
    return client.post(
        reverse("api_corrections", args=[trip.id]),
        data=json.dumps(body),
        content_type=JSON,
        headers=headers,
    )


def test_the_route_without_a_session_is_unauthenticated(trip):
    # The CSRF middleware answers a POST without a token before the route is
    # reached (403 in the same shape); a read of the route is answered here.
    client = api()
    answer = client.get(reverse("api_corrections", args=[trip.id]))
    assert answer.status_code == 401
    assert answer.json() == UNAUTHENTICATED


def test_a_post_without_the_token_is_refused(trip):
    client = api()
    answer = post(client, trip, {"action": "exclude", "target_ref": asset_of(trip)}, key=new_key())
    assert answer.status_code == 403
    assert answer.json()["code"] == "csrf_failed"


def test_a_command_is_answered_with_what_it_took_out_of_force(owner, trip):
    client = api(owner)
    csrf = token(client)
    ref = asset_of(trip)
    at = trip.current_revision
    answer = post(client, trip, {"action": "exclude", "target_ref": ref}, key=new_key(), csrf=csrf)
    assert answer.status_code == 201, answer.json()
    body = answer.json()
    assert body["action"] == "exclude"
    assert body["target_ref"] == ref
    assert body["revision"] == at + 1
    assert body["invalidated"] == {"requests": [], "memories": [], "plans": [], "claims": []}
    trip.refresh_from_db()
    assert trip.current_revision == at + 1
    assert Correction.objects.filter(trip=trip).count() == 1


def test_a_command_sent_again_is_answered_with_its_first_answer(owner, trip):
    client = api(owner)
    csrf = token(client)
    ref = asset_of(trip)
    body = {"action": "exclude", "target_ref": ref}
    key = new_key()
    first = post(client, trip, body, key=key, csrf=csrf)
    assert first.status_code == 201
    again = post(client, trip, body, key=key, csrf=csrf)
    assert again.status_code == 201
    assert again.json() == first.json()
    assert again.headers["Idempotency-Key-Replayed"] == "true"
    assert Correction.objects.filter(trip=trip).count() == 1


def test_the_same_key_for_another_command_is_conflict(owner, trip):
    client = api(owner)
    csrf = token(client)
    key = new_key()
    first = post(
        client, trip, {"action": "protect", "target_ref": asset_of(trip)}, key=key, csrf=csrf
    )
    assert first.status_code == 201
    again = post(
        client,
        trip,
        {"action": "protect", "target_ref": asset_of(trip)},
        key=key,
        csrf=csrf,
    )
    assert again.status_code == 409


def test_a_correction_of_ones_own_words_goes_through_the_api(owner, trip):
    client = api(owner)
    csrf = token(client)
    ref = story_of(trip)
    answer = post(
        client,
        trip,
        {"action": "correct", "target_ref": ref, "text": "Пришёл только утром"},
        key=new_key(),
        csrf=csrf,
    )
    assert answer.status_code == 201, answer.json()
    body = answer.json()
    row = Correction.objects.get(trip=trip)
    assert (row.action, row.target_ref, row.text) == ("correct", ref, "Пришёл только утром")
    assert body["invalidated"] == {"requests": [], "memories": [], "plans": [], "claims": []}


def test_the_trip_of_another_is_not_found(owner, stranger, db):
    theirs = services.create_trip(stranger, language="ru", consent=True)
    ref = asset_of(theirs)
    client = api(owner)
    csrf = token(client)
    answer = post(
        client, theirs, {"action": "exclude", "target_ref": ref}, key=new_key(), csrf=csrf
    )
    assert answer.status_code == 404
    assert answer.json()["code"] == "not_found"
    # The stranger's own command works.
    own = api(stranger)
    own_csrf = token(own)
    ok = post(own, theirs, {"action": "exclude", "target_ref": ref}, key=new_key(), csrf=own_csrf)
    assert ok.status_code == 201


def test_a_command_the_trip_does_not_hold_is_not_found(owner, trip):
    client = api(owner)
    csrf = token(client)
    answer = post(
        client,
        trip,
        {"action": "exclude", "target_ref": f"asset:{uuid.uuid4()}"},
        key=new_key(),
        csrf=csrf,
    )
    assert answer.status_code == 404


def test_a_body_that_is_not_json_is_invalid(owner, trip):
    client = api(owner)
    csrf = token(client)
    answer = client.post(
        reverse("api_corrections", args=[trip.id]),
        data="{not json",
        content_type=JSON,
        headers={"Idempotency-Key": new_key(), "X-CSRFToken": csrf},
    )
    assert answer.status_code == 400
    assert answer.json()["code"] == "invalid"


def test_a_command_without_its_key_is_invalid(owner, trip):
    client = api(owner)
    csrf = token(client)
    answer = post(
        client,
        trip,
        {"action": "exclude", "target_ref": asset_of(trip)},
        key=None,
        csrf=csrf,
    )
    assert answer.status_code == 400
    assert "Idempotency-Key" in answer.json()["details"]


def test_a_stale_revision_is_conflict_and_writes_nothing(owner, trip):
    client = api(owner)
    csrf = token(client)
    answer = post(
        client,
        trip,
        {"action": "exclude", "target_ref": asset_of(trip)},
        key=new_key(),
        csrf=csrf,
        expected=trip.current_revision + 1,
    )
    assert answer.status_code == 409
    at = trip.current_revision
    trip.refresh_from_db()
    assert trip.current_revision == at
    assert Correction.objects.filter(trip=trip).count() == 0


def test_the_route_answers_no_other_method(owner, trip):
    client = api(owner)
    answer = client.get(reverse("api_corrections", args=[trip.id]))
    assert answer.status_code == 405


def test_a_command_asks_the_boundary_again(owner, trip):
    """The command that took the pending extraction stale asks the boundary
    again, at the revision the command made: the answers wait for the
    extraction they were promised (SN3, AC23)."""
    from tests import l4 as mine
    from tests.test_interview_kit import Book
    from travelbook.jobs.models import Job
    from travelbook.knowledge import l4

    book = Book(trip).begin()
    book.plan(book.fixtured("pe-07.json")["funnels"][0], active=["f01"])
    mine.walk(book)
    job = Job.objects.get(trip=trip, operation="l4", status="queued")
    client = api(owner)
    csrf = token(client)
    answer = post(
        client,
        trip,
        {"action": "protect", "target_ref": book.uploads[0]},
        key=new_key(),
        csrf=csrf,
    )
    assert answer.status_code == 201, answer.json()
    body = answer.json()
    assert body["jobs"] == [str(job.id)]
    job.refresh_from_db()
    assert job.status == "stale"
    again = Job.objects.filter(trip=trip, operation="l4", status="queued").exclude(pk=job.pk).get()
    trip.refresh_from_db()
    assert again.revision == trip.current_revision
    assert l4.extraction_state(trip)["pending"] >= 1


def test_a_command_on_a_trip_without_an_interview_asks_nothing(owner, trip):
    client = api(owner)
    csrf = token(client)
    answer = post(
        client,
        trip,
        {"action": "protect", "target_ref": asset_of(trip)},
        key=new_key(),
        csrf=csrf,
    )
    assert answer.status_code == 201
    assert "extraction" not in answer.json()
