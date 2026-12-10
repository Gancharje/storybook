"""The topics of a trip as a person reads them: the API route and the page.

Both are read-only and for the owner of the trip alone, and both say what
``travelbook.knowledge`` says is in force. The photos, their analyses and the
outputs are synthetic (``tests.l2``); the assets service and the gateway are
stood in for (``tests.l1``). No model is called. The clients here enforce the
CSRF check, as the middleware does outside tests.
"""

import uuid

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client, override_settings
from django.urls import reverse

from tests.l1 import Photos
from tests.l2 import (
    MODEL,
    Corpus,
    Model,
    answering,
    budget_of,
    counts,
    cover,
    held,
    in_threes,
    ref_of,
    run,
    runs_the_handler,
    the_accepted,
)
from tests.l2 import models_in_settings as models_in_settings
from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from travelbook.core.errors import ApiError
from travelbook.knowledge import grouping, l2
from travelbook.trips.models import Trip

pytestmark = pytest.mark.django_db

API_ROUTE = "/api/v1/trips/{trip_id}/topics"
PAGE_ROUTE = "/trips/{trip_id}/topics/"
NO_STORE = "private, no-store"
NOT_KEPT = "max-age=0, no-cache, no-store, must-revalidate, private"
UNAUTHENTICATED = {
    "code": "unauthenticated",
    "message": "Sign in to use the API.",
    "details": None,
    "retryable": False,
}
SENT = {
    "trip_id",
    "revision",
    "prompt_version",
    "config_version",
    "state",
    "grouping_id",
    "mode",
    "made_in_revision",
    "up_to_date",
    "photos",
    "topics",
    "relations",
    "failure",
}
User = get_user_model()


@pytest.fixture
def photos(monkeypatch):
    """The active photos of the test, and the stand-in for the assets service."""
    book = Photos()
    book.install(monkeypatch)
    return book


def api(user=None) -> Client:
    client = Client(enforce_csrf_checks=True)
    if user is not None:
        client.force_login(user)
    return client


def api_route(trip) -> str:
    return API_ROUTE.format(trip_id=trip.id)


def page_route(trip) -> str:
    return PAGE_ROUTE.format(trip_id=trip.id)


def grouped(world, trip, photos, total=3, **changes) -> str:
    """A trip of ``total`` analysed photos, grouped by the stand-in model; the
    route of its topics page."""
    Corpus(world, trip, photos, total, **changes)
    run(trip, Model(in_threes))
    return page_route(trip)


def page_of(trip) -> str:
    return api(trip.owner).get(page_route(trip)).content.decode("utf-8")


# --- The route -------------------------------------------------------------------


def test_without_a_session_the_answer_is_401_in_the_error_shape():
    response = api().get(API_ROUTE.format(trip_id=uuid.uuid4()))
    assert response.status_code == 401
    assert response.json() == UNAUTHENTICATED
    assert response["Cache-Control"] == NO_STORE


@runs_the_handler
def test_the_owner_reads_the_topics_in_force(world, trip, photos):
    grouped(world, trip, photos, 4)
    kept = the_accepted(trip)
    first, second = kept.topics.order_by("position")

    response = api(trip.owner).get(api_route(trip))

    assert response.status_code == 200
    assert response["Content-Type"].startswith("application/json")
    assert response["Cache-Control"] == NO_STORE
    found = response.json()
    assert set(found) == SENT
    assert (found["trip_id"], found["revision"], found["state"]) == (str(trip.id), 1, "current")
    assert (found["grouping_id"], found["mode"], found["made_in_revision"]) == (
        str(kept.id),
        "whole",
        1,
    )
    assert (found["up_to_date"], found["prompt_version"], found["config_version"]) == (
        True,
        l2.PROMPT_VERSION,
        l2.config_version(MODEL),
    )
    assert found["photos"] == {"total": 4, "analysed": 4, "covered": 4}
    assert [
        (topic["topic_id"], topic["title"], [asset["asset_id"] for asset in topic["assets"]])
        for topic in found["topics"]
    ] == [
        (f"topic:{first.id}", "Тема 0", [ref_of(0), ref_of(1), ref_of(2)]),
        (f"topic:{second.id}", "Тема 1", [ref_of(3)]),
    ]
    assert (found["relations"], found["failure"]) == ([], None)
    assert counts(trip) == (2, 4, 0, 0, 1, 0)  # reading wrote nothing


@runs_the_handler
def test_the_route_answers_with_a_trailing_slash_as_well(world, trip, photos):
    grouped(world, trip, photos, 3)
    client = api(trip.owner)
    with_slash = client.get(api_route(trip) + "/")
    assert with_slash.status_code == 200
    assert with_slash.json() == client.get(api_route(trip)).json()


def test_before_any_grouping_the_route_says_so(world, trip, photos):
    Corpus(world, trip, photos, 3)
    found = api(trip.owner).get(api_route(trip)).json()
    assert set(found) == SENT
    assert (found["state"], found["grouping_id"], found["topics"], found["failure"]) == (
        "none",
        None,
        [],
        None,
    )
    assert found["photos"] == {"total": 3, "analysed": 3, "covered": 0}


@runs_the_handler
def test_a_grouping_that_is_not_about_the_photos_of_now_is_stale(world, trip, photos):
    corpus = Corpus(world, trip, photos, 3)
    run(trip, Model(in_threes))
    corpus.add(world, trip, photos, 3)  # analysed, but not grouped with the others
    found = api(trip.owner).get(api_route(trip)).json()
    assert (found["state"], found["photos"], len(found["topics"])) == (
        "stale",
        {"total": 4, "analysed": 4, "covered": 3},
        1,
    )
    assert "out of date" in page_of(trip)


@runs_the_handler
def test_why_the_latest_attempt_failed_is_sent_as_a_code_and_a_sentence(world, trip, photos):
    Corpus(world, trip, photos, 3)

    def losing(prompt):
        return cover(held(prompt)[:-1])

    with pytest.raises(ApiError):
        run(trip, Model(losing))
    found = api(trip.owner).get(api_route(trip)).json()
    assert found["failure"] == {
        "code": "invalid_contract",
        "message": "The output does not satisfy the contract.",
    }
    assert (found["state"], found["topics"]) == ("none", [])


@runs_the_handler
def test_nobody_else_reads_the_topics(world, trip, photos):
    grouped(world, trip, photos, 3)
    peter = User.objects.create_user("peter", password="a passphrase for the test")

    response = api(peter).get(api_route(trip))

    assert response.status_code == 404
    assert response.json()["code"] == "not_found"
    # Absent and not theirs are not told apart.
    assert response.json() == api(trip.owner).get(API_ROUTE.format(trip_id=uuid.uuid4())).json()


@runs_the_handler
def test_a_route_that_names_no_trip_is_404(world, trip, photos):
    grouped(world, trip, photos, 3)
    assert api(trip.owner).get("/api/v1/trips/not-an-id/topics").status_code == 404


@runs_the_handler
def test_the_route_is_read_only(world, trip, photos):
    grouped(world, trip, photos, 3)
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


def test_a_visitor_is_asked_to_sign_in_before_the_topics_page():
    response = Client().get(PAGE_ROUTE.format(trip_id=uuid.uuid4()))
    assert response.status_code == 302
    assert response.url.startswith("/accounts/login/?next=")


@runs_the_handler
def test_the_owner_sees_each_topic_with_its_photos(world, trip, photos):
    route = grouped(world, trip, photos, 4)
    Trip.objects.filter(pk=trip.pk).update(name="Shanghai")

    page = api(trip.owner).get(route)

    assert page.status_code == 200
    assert page["Cache-Control"] == NOT_KEPT
    content = page.content.decode("utf-8")
    assert "Topics" in content and "Shanghai" in content
    assert "Every photo is in at least one topic." in content
    for fact in (
        "<dt>Photos</dt><dd>4</dd>",
        "<dt>Analysed</dt><dd>4</dd>",
        "<dt>In a topic</dt><dd>4</dd>",
    ):
        assert fact in content, fact
    # The topics in the order of the output, each with the photos it holds.
    assert content.index("<h2>Тема 0</h2>") < content.index("<h2>Тема 1</h2>")
    for number in range(4):
        assert f"<li>{ref_of(number)}</li>" in content
    # A page links to the trip; it links to no stored file.
    assert f'href="{reverse("trip", args=[trip.id])}"' in content
    assert "/files/" not in content


@runs_the_handler
def test_a_photo_whose_analysis_saw_uncertainly_says_so(world, trip, photos):
    grouped(world, trip, photos, 3, uncertain=(1,))
    content = page_of(trip)
    marker = '<span class="note">(what the analysis saw here is uncertain)</span>'
    assert content.count(marker) == 1
    assert f"<li>{ref_of(1)} {marker}</li>" in content
    assert f"<li>{ref_of(0)}</li>" in content and f"<li>{ref_of(2)}</li>" in content


def test_a_trip_that_is_not_grouped_yet_says_so(world, trip, photos):
    Corpus(world, trip, photos, 3)
    content = page_of(trip)
    assert "The photos are not grouped yet." in content
    assert "No topic yet." in content
    assert "<dt>In a topic</dt><dd>0</dd>" in content


@runs_the_handler
def test_the_text_of_the_model_is_shown_as_text_and_never_as_markup(world, trip, photos):
    def titled(prompt):
        answer = in_threes(prompt)
        answer["topics"][0]["title"] = "<script>alert(1)</script>"
        return answer

    Corpus(world, trip, photos, 3)
    run(trip, Model(titled))
    content = page_of(trip)
    assert "<h2>&lt;script&gt;alert(1)&lt;/script&gt;</h2>" in content
    assert "<script>alert(1)</script>" not in content


def test_why_the_latest_attempt_failed_is_shown_as_text_and_never_as_markup(world, trip, photos):
    Corpus(world, trip, photos, 3)
    grouping.record_failure(
        trip,
        model_id=MODEL,
        prompt_version="a" * 64,
        config_version="b" * 64,
        failure={"code": "x", "message": "<script>alert(2)</script>", "problems": []},
    )
    content = page_of(trip)
    assert "The last attempt to group the photos failed: &lt;script&gt;alert(2)&lt;/script&gt;" in (
        content
    )
    assert "<script>alert(2)</script>" not in content


@runs_the_handler
def test_the_relations_between_the_topics_are_listed(world, trip, photos):
    Corpus(world, trip, photos, 6)
    with override_settings(L2_INPUT_TOKENS=budget_of(trip, parts=2)):
        run(trip, Model(answering()))
    before, last = list(the_accepted(trip).topics.order_by("position"))[-2:]

    content = page_of(trip)

    assert "<h2>Relations</h2>" in content
    assert f"<td>topic:{before.id} \u00b7 topic:{last.id}</td>" in content
    assert "<td>context</td>" in content
    assert "<td>Последний снимок снят там же</td>" in content


@runs_the_handler
def test_a_trip_of_somebody_else_is_a_404_page(world, trip, photos):
    route = grouped(world, trip, photos, 3)
    Trip.objects.filter(pk=trip.pk).update(name="Shanghai")
    peter = User.objects.create_user("peter", password="a passphrase for the test")

    response = api(peter).get(route)
    text = response.content.decode("utf-8")

    assert response.status_code == 404
    assert "Not found" in text
    assert "Shanghai" not in text and "asset:a" not in text and "Тема" not in text


@runs_the_handler
def test_a_trip_that_does_not_exist_is_a_404_page(world, trip, photos):
    grouped(world, trip, photos, 3)
    owner = Client()
    owner.force_login(trip.owner)
    assert owner.get(PAGE_ROUTE.format(trip_id=uuid.uuid4())).status_code == 404
    assert owner.get("/trips/not-an-id/topics/").status_code == 404


@runs_the_handler
def test_the_page_is_read_only(world, trip, photos):
    route = grouped(world, trip, photos, 3)
    owner = Client()  # the token of the session is not what is tested here
    owner.force_login(trip.owner)
    for method in ("post", "put", "patch", "delete"):
        sent = getattr(owner, method)(route)
        assert sent.status_code == 405, method
        assert sent["Allow"] == "GET, HEAD"
    head = owner.head(route)
    assert head.status_code == 200 and head.content == b""
