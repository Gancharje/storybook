"""The progress of L1 as a person reads it: the API route and the page.

Both are read-only and for the owner of the trip alone, and both say what
``knowledge.analysis`` counts: per photo accepted, failed -- with why -- or
pending. The photos are the real road of PR-04: real bytes through the
services, real ``Asset`` rows, nothing stood in for; no model is called. The
clients here enforce the CSRF check, as the middleware does outside tests.
"""

import re
import uuid
from html import unescape

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client, override_settings
from django.urls import reverse

from tests.l1 import Upload, add_photos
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


def analysed(trip, *statuses: str, failure=REFUSED) -> list[dict]:
    """As many photos of the trip as ``statuses``, in the order of arrival,
    each with one analysis of that status under the versions in force;
    ``failure`` is why a failed one failed."""
    files = [Upload(*make_photos.photo(number)) for number in range(len(statuses))]
    added = []
    for start in range(0, len(files), 10):  # the batch limit of the upload
        added.extend(add_photos(trip, *files[start : start + 10]))
    versions = analysis.versions_in_force()
    for asset, status in zip(added, statuses, strict=True):
        PhotoAnalysis.objects.create(
            trip=trip,
            revision=trips.revision_in_force(trip),
            asset_ref=asset["ref"],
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
    return added


def api(user=None) -> Client:
    client = Client(enforce_csrf_checks=True)
    if user is not None:
        client.force_login(user)
    return client


def api_route(trip) -> str:
    return API_ROUTE.format(trip_id=trip.id)


def page_route(trip) -> str:
    return PAGE_ROUTE.format(trip_id=trip.id)


def expected(trip, added, *statuses: str, failure=REFUSED) -> dict:
    """What the route answers for these photos with these states."""
    assets = []
    for asset, status in zip(added, statuses, strict=True):
        entry = {"asset_id": asset["ref"], "status": status}
        if status == "failed":
            entry["error"] = {"code": failure["code"], "message": failure["message"]}
        assets.append(entry)
    return {
        "total": len(added),
        "accepted": statuses.count("accepted"),
        "failed": statuses.count("failed"),
        "pending": len(added) - len(statuses),
        "complete": False,
        "assets": assets,
        "trip_id": str(trip.id),
        "revision": trips.revision_in_force(trip).number,
        "prompt_version": l1.PROMPT_VERSION,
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


@override_settings(RUNWARE_MODEL_L1="")
def test_nobody_else_reads_the_progress_even_without_a_model(trip):
    """The 503 of a deployment without a model is not a way to learn whether
    a trip exists: a person who is not the owner still gets the 404, on the
    route and on the page, as they would with a model configured."""
    add_photos(trip, Upload(*make_photos.photo(1)))
    peter = User.objects.create_user("peter", password="a passphrase for the test")
    assert api(peter).get(api_route(trip)).status_code == 404
    assert api(peter).get(page_route(trip)).status_code == 404
    # The owner's answer is the 503: the two are told apart where it is theirs.
    assert api(trip.owner).get(api_route(trip)).status_code == 503


# --- The route -------------------------------------------------------------------


def test_without_a_session_the_answer_is_401_in_the_error_shape():
    response = api().get(API_ROUTE.format(trip_id=uuid.uuid4()))
    assert response.status_code == 401
    assert response.json() == UNAUTHENTICATED
    assert response["Cache-Control"] == NO_STORE


def test_the_owner_reads_the_progress_of_every_photo(trip):
    added = analysed(trip, "accepted", "accepted", "failed")

    response = api(trip.owner).get(api_route(trip))

    assert response.status_code == 200
    assert response["Content-Type"].startswith("application/json")
    assert response["Cache-Control"] == NO_STORE
    assert response.json() == expected(trip, added, "accepted", "accepted", "failed")


def test_the_route_answers_with_a_trailing_slash_as_well(trip):
    analysed(trip, "accepted")
    client = api(trip.owner)
    with_slash = client.get(api_route(trip) + "/")
    assert with_slash.status_code == 200
    assert with_slash.json() == client.get(api_route(trip)).json()


def test_a_photo_nobody_has_got_to_is_waiting_and_the_trip_is_not_complete(trip):
    added = analysed(trip, "accepted")
    [waiting] = add_photos(trip, Upload(*make_photos.photo(99)))

    found = api(trip.owner).get(api_route(trip)).json()

    assert (found["total"], found["accepted"], found["pending"], found["complete"]) == (
        2,
        1,
        1,
        False,
    )
    assert found["assets"][1] == {"asset_id": waiting["ref"], "status": "pending"}
    assert found["assets"][0]["asset_id"] == added[0]["ref"]


def test_a_trip_whose_every_photo_is_analysed_is_complete(trip):
    analysed(trip, "accepted", "accepted")
    found = api(trip.owner).get(api_route(trip)).json()
    assert (found["complete"], found["failed"], found["pending"]) == (True, 0, 0)


def test_nobody_else_reads_the_progress(trip):
    analysed(trip, "accepted", "failed")
    peter = User.objects.create_user("peter", password="a passphrase for the test")

    response = api(peter).get(api_route(trip))

    assert response.status_code == 404
    assert response.json()["code"] == "not_found"
    # Absent and not theirs are not told apart.
    assert response.json() == api(trip.owner).get(API_ROUTE.format(trip_id=uuid.uuid4())).json()


def test_a_route_that_names_no_trip_is_404(trip):
    analysed(trip, "accepted")
    response = api(trip.owner).get("/api/v1/trips/not-an-id/analysis/l1")
    assert response.status_code == 404


def test_the_route_is_read_only(trip):
    analysed(trip, "accepted")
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


def test_the_owner_sees_every_photo_with_its_state(trip):
    added = analysed(trip, "accepted", "accepted", "failed")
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
    assert cells(content) == [[asset["ref"], "accepted", ""] for asset in added[:2]] + [
        [added[2]["ref"], "failed", "Refused."]
    ]
    # A page links to the trip; it links to no stored file.
    assert f'href="{reverse("trip", args=[trip.id])}"' in content
    assert "/files/" not in content


def test_a_trip_whose_every_photo_is_analysed_says_so(trip):
    analysed(trip, "accepted", "accepted")
    content = api(trip.owner).get(page_route(trip)).content.decode("utf-8")
    assert "Every photo is analysed." in content
    assert "Not every photo" not in content


def test_a_trip_without_a_photo_says_so(trip):
    content = api(trip.owner).get(page_route(trip)).content.decode("utf-8")
    assert "This trip has no photo yet." in content
    assert "Not every photo is analysed yet." in content  # nothing is not everything


def test_why_a_photo_failed_is_shown_as_text_and_never_as_markup(trip):
    analysed(
        trip,
        "failed",
        failure={"code": "x", "message": "<script>alert(1)</script>", "problems": []},
    )
    content = api(trip.owner).get(page_route(trip)).content.decode("utf-8")
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in content
    assert "<script>alert(1)</script>" not in content


def test_a_trip_of_somebody_else_is_a_404_page(trip):
    added = analysed(trip, "accepted", "failed")
    Trip.objects.filter(pk=trip.pk).update(name="Shanghai")
    peter = User.objects.create_user("peter", password="a passphrase for the test")

    response = api(peter).get(page_route(trip))

    assert response.status_code == 404
    assert b"Not found" in response.content
    assert b"Shanghai" not in response.content
    assert added[0]["ref"].encode() not in response.content
