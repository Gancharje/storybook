"""The progress of L1 as a person reads it: the API route and the page.

Both are read-only and for the owner of the trip alone, and both say what
``knowledge.analysis`` counts: per photo accepted, failed -- with why -- or
pending. The photos are the real road of PR-04 (real bytes through the
services); no model is called. The clients here enforce the CSRF check, as
the middleware does outside tests.
"""

import re
import uuid
from html import unescape

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client, override_settings
from django.urls import reverse

from tests.l1 import Photos, Upload, add_photos
from tests.tools import make_photos
from travelbook.knowledge import analysis, l1
from travelbook.knowledge.models import PhotoAnalysis
from travelbook.trips import services as trips
from travelbook.trips.models import Trip

pytestmark = pytest.mark.django_db

API_ROUTE = "/api/v1/trips/{trip_id}/analysis/l1"
PAGE_ROUTE = "/trips/{trip_id}/analysis/l1/"
NO_STORE = "private, no-store"
NOT_KEPT = "max-age=0, no-cache, no-store, must-revalidate, private"
UNAUTHENTICATED = {
    "code": "unauthenticated",
    "message": "Sign in to use the API.",
    "details": None,
    "retryable": False,
}
NOT_CONFIGURED = {
    "code": "not_configured",
    "message": analysis.NOT_CONFIGURED,
    "details": None,
    "retryable": False,
}
REFUSED = {"code": "invalid_output", "message": "Refused.", "problems": []}
User = get_user_model()


@pytest.fixture
def photos(monkeypatch):
    """The active photos of the test, and the stand-in for the assets service."""
    book = Photos()
    book.install(monkeypatch)
    return book


def analysed(world, trip, photos, *statuses: str, failure=REFUSED) -> None:
    """As many photos of the trip as ``statuses``, oldest first, each with one
    analysis of that status under the versions in force; ``failure`` is why a
    failed one failed."""
    versions = analysis.versions_in_force()
    for number, status in enumerate(statuses):
        asset = photos.add(trip, f"a{number:03d}")
        world.add("asset", asset["id"], trip)
        PhotoAnalysis.objects.create(
            trip=trip,
            revision=trips.revision_in_force(trip),
            asset_ref=f"asset:{asset['id']}",
            content_hash=asset["content_hash"],
            status=status,
            description="Чашка" if status == "accepted" else "",
            model_call_id=uuid.uuid4() if status == "accepted" else None,
            model_id=versions.model_id,
            prompt_version=versions.prompt_version,
            config_version=versions.config_version,
            input_hash="d" * 64 if status == "accepted" else "",
            failure=dict(failure) if status == "failed" else None,
        )


def api(user=None) -> Client:
    client = Client(enforce_csrf_checks=True)
    if user is not None:
        client.force_login(user)
    return client


def api_route(trip) -> str:
    return API_ROUTE.format(trip_id=trip.id)


def page_route(trip) -> str:
    return PAGE_ROUTE.format(trip_id=trip.id)


EXPECTED = {
    "total": 3,
    "accepted": 2,
    "failed": 1,
    "pending": 0,
    "complete": False,
    "assets": [
        {"asset_id": "asset:a000", "status": "accepted"},
        {"asset_id": "asset:a001", "status": "accepted"},
        {
            "asset_id": "asset:a002",
            "status": "failed",
            "error": {"code": "invalid_output", "message": "Refused."},
        },
    ],
}


# --- Without a model configured ----------------------------------------------------


@override_settings(RUNWARE_MODEL_L1="    ")
def test_without_a_model_the_route_answers_not_configured(trip):
    """No model configured (a setting of blanks is a setting of nothing): a
    503 that says so -- not retryable, and not a 500 that hides it -- however
    many accepted analyses there are."""
    add_photos(trip, Upload(*make_photos.photo(1)))
    response = api(trip.owner).get(api_route(trip))
    assert response.status_code == 503
    assert response.json() == NOT_CONFIGURED
    assert response["Cache-Control"] == NO_STORE


@override_settings(RUNWARE_MODEL_L1="  ")
def test_without_a_model_the_page_answers_not_configured(trip):
    add_photos(trip, Upload(*make_photos.photo(1)))
    page = api(trip.owner).get(page_route(trip))
    assert page.status_code == 503
    content = page.content.decode("utf-8")
    assert "No model is configured for the analysis." in content
    assert "не настроена модель" in content
    # No counts are shown: nothing is counted.
    assert "Photo by photo" not in content and "Photos</dt>" not in content


# --- The route -------------------------------------------------------------------


def test_without_a_session_the_answer_is_401_in_the_error_shape():
    response = api().get(API_ROUTE.format(trip_id=uuid.uuid4()))
    assert response.status_code == 401
    assert response.json() == UNAUTHENTICATED
    assert response["Cache-Control"] == NO_STORE


def test_the_owner_reads_the_progress_of_every_photo(world, trip, photos):
    analysed(world, trip, photos, "accepted", "accepted", "failed")

    response = api(trip.owner).get(api_route(trip))

    assert response.status_code == 200
    assert response["Content-Type"].startswith("application/json")
    assert response["Cache-Control"] == NO_STORE
    assert response.json() == EXPECTED | {
        "trip_id": str(trip.id),
        "revision": 1,
        "prompt_version": l1.PROMPT_VERSION,
    }


def test_the_route_answers_with_a_trailing_slash_as_well(world, trip, photos):
    analysed(world, trip, photos, "accepted")
    client = api(trip.owner)
    with_slash = client.get(api_route(trip) + "/")
    assert with_slash.status_code == 200
    assert with_slash.json() == client.get(api_route(trip)).json()


def test_a_photo_nobody_has_got_to_is_waiting_and_the_trip_is_not_complete(world, trip, photos):
    analysed(world, trip, photos, "accepted")
    photos.add(trip, "a001")
    world.add("asset", "a001", trip)

    found = api(trip.owner).get(api_route(trip)).json()

    assert (found["total"], found["accepted"], found["pending"], found["complete"]) == (
        2,
        1,
        1,
        False,
    )
    assert found["assets"][1] == {"asset_id": "asset:a001", "status": "pending"}


def test_a_trip_whose_every_photo_is_analysed_is_complete(world, trip, photos):
    analysed(world, trip, photos, "accepted", "accepted")
    found = api(trip.owner).get(api_route(trip)).json()
    assert (found["complete"], found["failed"], found["pending"]) == (True, 0, 0)


def test_nobody_else_reads_the_progress(world, trip, photos):
    analysed(world, trip, photos, "accepted", "failed")
    peter = User.objects.create_user("peter", password="a passphrase for the test")

    response = api(peter).get(api_route(trip))

    assert response.status_code == 404
    assert response.json()["code"] == "not_found"
    # Absent and not theirs are not told apart.
    assert response.json() == api(trip.owner).get(API_ROUTE.format(trip_id=uuid.uuid4())).json()


def test_a_route_that_names_no_trip_is_404(world, trip, photos):
    analysed(world, trip, photos, "accepted")
    response = api(trip.owner).get("/api/v1/trips/not-an-id/analysis/l1")
    assert response.status_code == 404


def test_the_route_is_read_only(world, trip, photos):
    analysed(world, trip, photos, "accepted")
    client = api(trip.owner)
    route = api_route(trip)
    assert client.get(route).status_code == 200
    token = client.cookies[settings.CSRF_COOKIE_NAME].value
    for method in ("post", "put", "patch", "delete"):
        sent = getattr(client, method)(
            route, data="{}", content_type="application/json", HTTP_X_CSRFTOKEN=token
        )
        assert sent.status_code == 405, method
        assert sent["Allow"] == "GET, HEAD, OPTIONS"
        assert sent.json()["code"] == "method_not_allowed"
    # Without the token of the session the state change is refused before that.
    refused = api(trip.owner).post(route, data="{}", content_type="application/json")
    assert refused.status_code == 403 and refused.json()["code"] == "csrf_failed"


# --- The page --------------------------------------------------------------------


def cells(html: str) -> list[list[str]]:
    """The text of each cell of each row of the table of a page."""
    body = html.split("<tbody>")[1].split("</tbody>")[0]
    return [
        [
            unescape(re.sub(r"<[^>]+>", "", cell)).strip()
            for cell in re.findall(r"<td[^>]*>(.*?)</td>", row, flags=re.DOTALL)
        ]
        for row in re.findall(r"<tr>(.*?)</tr>", body, flags=re.DOTALL)
    ]


def test_a_visitor_is_asked_to_sign_in_before_the_progress_page():
    response = Client().get(PAGE_ROUTE.format(trip_id=uuid.uuid4()))
    assert response.status_code == 302
    assert response.url.startswith("/accounts/login/?next=")


def test_the_owner_sees_every_photo_with_its_state(world, trip, photos):
    analysed(world, trip, photos, "accepted", "accepted", "failed")
    Trip.objects.filter(pk=trip.pk).update(name="Shanghai")

    page = api(trip.owner).get(reverse("l1_progress", args=[trip.id]))

    assert page.status_code == 200
    assert page["Cache-Control"] == NOT_KEPT
    content = page.content.decode("utf-8")
    assert "Photo analysis" in content and "Shanghai" in content
    assert "Not every photo is analysed yet." in content
    for fact in (
        "<dt>Photos</dt><dd>3</dd>",
        "<dt>Analysed</dt><dd>2</dd>",
        "<dt>Failed</dt><dd>1</dd>",
        "<dt>Waiting</dt><dd>0</dd>",
    ):
        assert fact in content
    # Every photo, oldest first, with its state and why it failed.
    assert cells(content) == [
        ["asset:a000", "accepted", ""],
        ["asset:a001", "accepted", ""],
        ["asset:a002", "failed", "Refused."],
    ]
    # A page links to the trip; it links to no stored file.
    assert f'href="{reverse("trip", args=[trip.id])}"' in content
    assert "/files/" not in content


def test_a_trip_whose_every_photo_is_analysed_says_so(world, trip, photos):
    analysed(world, trip, photos, "accepted", "accepted")
    content = api(trip.owner).get(page_route(trip)).content.decode("utf-8")
    assert "Every photo is analysed." in content
    assert "Not every photo" not in content


def test_a_trip_without_a_photo_says_so(world, trip, photos):
    content = api(trip.owner).get(page_route(trip)).content.decode("utf-8")
    assert "This trip has no photo yet." in content
    assert "Not every photo is analysed yet." in content  # nothing is not everything


def test_why_a_photo_failed_is_shown_as_text_and_never_as_markup(world, trip, photos):
    analysed(
        world,
        trip,
        photos,
        "failed",
        failure={"code": "x", "message": "<script>alert(1)</script>", "problems": []},
    )
    content = api(trip.owner).get(page_route(trip)).content.decode("utf-8")
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in content
    assert "<script>alert(1)</script>" not in content


def test_a_trip_of_somebody_else_is_a_404_page(world, trip, photos):
    analysed(world, trip, photos, "accepted", "failed")
    Trip.objects.filter(pk=trip.pk).update(name="Shanghai")
    peter = User.objects.create_user("peter", password="a passphrase for the test")

    response = api(peter).get(page_route(trip))

    assert response.status_code == 404
    assert b"Not found" in response.content
    assert b"Shanghai" not in response.content and b"asset:a" not in response.content


def test_a_trip_that_does_not_exist_is_a_404_page(world, trip, photos):
    analysed(world, trip, photos, "accepted")
    owner = Client()
    owner.force_login(trip.owner)
    assert owner.get(PAGE_ROUTE.format(trip_id=uuid.uuid4())).status_code == 404
    assert owner.get("/trips/not-an-id/analysis/l1/").status_code == 404


def test_the_page_is_read_only(world, trip, photos):
    analysed(world, trip, photos, "accepted")
    owner = Client()  # the token of the session is not what is tested here
    owner.force_login(trip.owner)
    for method in ("post", "put", "patch", "delete"):
        sent = getattr(owner, method)(page_route(trip))
        assert sent.status_code == 405, method
        assert sent["Allow"] == "GET, HEAD"
    head = owner.head(page_route(trip))
    assert head.status_code == 200 and head.content == b""
