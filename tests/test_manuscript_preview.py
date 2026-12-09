"""The manuscript preview: the read-only endpoint of the API and the page.

The books are those of ``test_editorial_written.py``: synthetic plans written
by the outputs of the handoff's own example and by a synthetic fixture, never
by a live model. Both the endpoint and the page ask the trip service who may
see the trip, and the editorial service what the manuscript is; neither
writes anything, and both say "not found" for a trip that is not the
caller's -- in the one error shape of the API, and as the 404 page.
"""

import json
import uuid

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from tests import handoff, jobs_standin
from tests import test_editorial_written as written
from tests.test_editorial_write_input import fixture
from travelbook.catalog.refs import component_ref
from travelbook.editorial.write_handlers import write_handler
from travelbook.trips import services as trips
from travelbook.trips.models import Trip

pytestmark = pytest.mark.django_db

PHRASE = "a passphrase chosen for a test account"
JSON = "application/json"
NO_STORE = "private, no-store"
NOT_FOUND = {"code": "not_found", "message": "Not found.", "details": None, "retryable": False}
UNAUTHENTICATED = {
    "code": "unauthenticated",
    "message": "Sign in to use the API.",
    "details": None,
    "retryable": False,
}
NO_PLAN = {"plan": None, "complete": False, "units": []}
# What PR-18 adds to the answer: the state of the manuscript around the text.
# A trip without a plan has no review, nothing is ready, no job ran, and
# nothing stands blocked.
STATE = {
    "phase": "draft",
    "status": "empty",
    "review": None,
    "ready": False,
    "blocked": None,
    "rounds": {"repairs": {"limit": 1, "units": {}}, "replans": {"used": 0, "limit": 1}},
    "flow": {
        "status": "idle",
        "step": None,
        "pending": 0,
        "failed": None,
        "paused": None,
    },
    "approval": None,
}
PLAN = handoff.example("l5_plan")
BLOCK = {
    "order",
    "spec_local_id",
    "type",
    "role",
    "text",
    "source_refs",
    "exact_quote",
    "visual_links",
    "component_ref",
}
UNIT = {
    "unit_ref",
    "order",
    "kind",
    "scope_ref",
    "text_specs",
    "written",
    "manuscript_id",
    "number",
    "blocks",
}


@pytest.fixture(autouse=True)
def stands(monkeypatch):
    """The job runner (PR-05) and the request record (PR-04) as stand-ins: the
    state of a manuscript reads what the runner reports."""
    return jobs_standin.install(monkeypatch)


@pytest.fixture
def en_trip(db):
    """A trip in English: the page shows the words of the language of a trip."""
    user = get_user_model().objects.create_user("author", password=PHRASE)
    return trips.create_trip(user, language="en", consent=True)


@pytest.fixture
def sparse_book(world, trip):
    """The sparse book of ``test_editorial_written.py``: the plan of the
    handoff's example over the sparse snapshot."""
    return written.Book(world, trip, written.sparse_plan(), written.a_sparse_snapshot())


@pytest.fixture
def en_book(world, en_trip):
    """The sparse book of an English trip, for the page."""
    return written.Book(world, en_trip, written.sparse_plan(), written.a_sparse_snapshot())


@pytest.fixture
def rich_book(world, trip):
    return written.Book(world, trip, fixture("rich_plan"), fixture("rich_snapshot"))


def api(user=None) -> Client:
    client = Client(enforce_csrf_checks=True)
    if user is not None:
        client.force_login(user)
    return client


def page(user=None) -> Client:
    client = Client()
    if user is not None:
        client.force_login(user)
    return client


def owner_of(trip):
    return get_user_model().objects.get(pk=trip.owner_id)


def strangers_page() -> Client:
    """The page client of a person who owns nothing of this book."""
    return page(get_user_model().objects.create_user("stranger", password=PHRASE))


def api_paths(trip) -> list[str]:
    """The endpoint as the specification writes it, and with a trailing slash."""
    return [f"/api/v1/trips/{trip.id}/manuscript", f"/api/v1/trips/{trip.id}/manuscript/"]


def page_path(trip) -> str:
    return f"/trips/{trip.id}/manuscript/"


def sparse_plan_with_motif() -> dict:
    plan = written.sparse_plan()
    plan["motif"] = "Тихие радости пути"
    return plan


def write_the_book_with(book, **others: dict) -> None:
    """Both units of ``book`` as the handoff wrote them; a unit named in
    ``others`` as given instead."""
    completer = written.Completer(written.sparse_writings(book, **others))
    write_handler(completer, lambda *_: book.snapshot)(written.stand_in_job(book.trip))


def write_the_book(book, *, one_unit=None):
    """Both units of ``book``, or one unit alone."""
    completer = written.Completer(written.sparse_writings(book))
    payload = {} if one_unit is None else {"unit_ref": book.units_as[one_unit]}
    write_handler(completer, lambda *_: book.snapshot)(written.stand_in_job(book.trip, payload))


# --- The endpoint -----------------------------------------------------------------------------


def test_without_a_session_both_forms_answer_401_in_the_error_shape(trip):
    for path in api_paths(trip):
        response = api().get(path)
        assert response.status_code == 401, path
        assert response["Content-Type"].split(";")[0] == JSON
        assert response.json() == UNAUTHENTICATED
        assert response["Cache-Control"] == NO_STORE


def test_a_trip_without_a_plan_has_no_manuscript_and_that_is_an_answer(trip):
    for path in api_paths(trip):
        response = api(owner_of(trip)).get(path)
        assert (response.status_code, response["Cache-Control"]) == (200, NO_STORE), path
        assert response.json() == {"trip_id": str(trip.id), "revision": 1} | NO_PLAN | STATE


@pytest.mark.django_db(transaction=True)
def test_the_owner_reads_the_manuscript_in_the_order_of_the_plan(sparse_book):
    book = sparse_book
    trip = book.trip
    write_the_book(book)
    later = written.the_second()
    later["blocks"][0]["text"] = "Еда и улицы"
    second_write = book.write(later, "u02")
    component = second_write.blocks.all()[0].component

    bodies = []
    for path in api_paths(trip):
        response = api(owner_of(trip)).get(path)
        assert (response.status_code, response["Cache-Control"]) == (200, NO_STORE), path
        bodies.append(response.json())
    assert bodies[0] == bodies[1]
    body = bodies[0]
    assert set(body) == {"trip_id", "revision", "plan", "complete", "units"} | set(STATE)
    # Written by the handler of PR-17 and never reviewed: nothing says it is ready.
    assert (body["ready"], body["review"], body["status"]) == (False, None, "waiting")
    assert body["rounds"]["repairs"]["units"] == dict.fromkeys(
        [unit["unit_ref"] for unit in body["units"]], 0
    )
    assert (body["trip_id"], body["revision"], body["complete"]) == (str(trip.id), 1, True)
    assert body["plan"] == {
        "id": str(book.plan.id),
        "number": 1,
        "title": PLAN["title"],
        "motif": PLAN["motif"],
        "voice": PLAN["voice"],
        "concept": PLAN["concept"],
    }
    # The number of the write in force is the version of the text of the
    # unit: written once, then once more.
    units = body["units"]
    assert [(unit["order"], unit["kind"], unit["written"], unit["number"]) for unit in units] == [
        (0, "topic", True, 1),
        (1, "episode", True, 2),
    ]
    assert [unit["unit_ref"] for unit in units] == list(book.units_as.values())
    assert [unit["scope_ref"] for unit in units] == [
        "topic:food",
        book.plan_output["units"][1]["scope_ref"],
    ]
    assert [unit["text_specs"] for unit in units] == [["title", "note"], ["title2", "story"]]
    assert [unit["manuscript_id"] for unit in units[1:]] == [str(second_write.id)]
    title, story = units[1]["blocks"]
    assert set(title) == set(story) == BLOCK
    assert (title["order"], title["spec_local_id"], title["type"], title["role"]) == (
        0,
        "title2",
        "T10",
        "title",
    )
    assert (title["text"], title["source_refs"], title["exact_quote"]) == (
        "Еда и улицы",
        ["answer:a05"],
        False,
    )
    assert title["component_ref"] == str(component_ref(component))
    # The story is the text as it was written, whole.
    assert (story["text"], story["source_refs"], story["visual_links"]) == (
        written.the_second()["blocks"][1]["text"],
        ["answer:a05"],
        [],
    )
    assert (story["type"], story["role"], story["spec_local_id"], story["order"]) == (
        "T07",
        "story",
        "story",
        1,
    )
    assert [(block["spec_local_id"], block["type"]) for block in units[0]["blocks"]] == [
        ("title", "T01"),
        ("note", "T05"),
    ]


@pytest.mark.django_db(transaction=True)
def test_a_unit_that_was_not_written_is_said_so_and_the_book_is_not_complete(sparse_book):
    book = sparse_book
    write_the_book(book, one_unit="u02")
    body = api(owner_of(book.trip)).get(api_paths(book.trip)[0]).json()
    assert body["complete"] is False
    unwritten, written = body["units"]
    assert (unwritten["order"], unwritten["written"], unwritten["blocks"]) == (0, False, [])
    assert (unwritten["manuscript_id"], unwritten["number"]) == (None, None)
    assert unwritten["text_specs"] == ["title", "note"]  # what the unit expects
    assert (
        written["written"],
        written["number"],
        len(written["blocks"]),
    ) == (True, 1, 2)


@pytest.mark.django_db(transaction=True)
def test_after_the_trip_moved_on_the_manuscript_is_read_in_the_revision_in_force(sparse_book):
    """The manuscript is that of the plan in force of the revision in force. A
    new revision has no plan until the plan job makes one; what was written
    before stays stored and is not shown as the text in force."""
    book = sparse_book
    write_the_book(book, one_unit="u02")
    assert written.next_revision(book.trip) == 2
    body = api(owner_of(book.trip)).get(api_paths(book.trip)[0]).json()
    assert body == {"trip_id": str(book.trip.id), "revision": 2} | NO_PLAN | STATE
    assert written.everything_stored(book.trip) == written.ONE_UNIT  # still stored


@pytest.mark.django_db(transaction=True)
def test_a_trip_that_is_not_for_the_caller_is_404_in_the_error_shape(sparse_book):
    book = sparse_book
    write_the_book(book)
    theirs = api(get_user_model().objects.create_user("stranger", password=PHRASE))
    for path in [
        *api_paths(book.trip),
        f"/api/v1/trips/{uuid.uuid4()}/manuscript",
        "/api/v1/trips/not-an-id/manuscript",
    ]:
        response = theirs.get(path)
        assert (response.status_code, response["Cache-Control"]) == (404, NO_STORE), path
        assert response.json() == NOT_FOUND, path

    # Deleted by its owner: out of every answer, for the owner too.
    Trip.objects.filter(pk=book.trip.pk).update(active=False, deleted_at=timezone.now())
    response = api(owner_of(book.trip)).get(api_paths(book.trip)[0])
    assert (response.status_code, response.json()) == (404, NOT_FOUND)
    assert (
        written.everything_stored(book.trip) == written.BOTH_UNITS
    )  # reading and deleting write nothing


@pytest.mark.django_db(transaction=True)
def test_the_endpoint_reads_only_and_its_methods_are_named(sparse_book):
    book = sparse_book
    write_the_book(book)
    client = api(owner_of(book.trip))
    assert client.get("/api/v1/trips").status_code == 200  # sets the CSRF cookie
    csrf = client.cookies[settings.CSRF_COOKIE_NAME].value
    for path in api_paths(book.trip):
        for method in ("post", "put", "patch", "delete"):
            response = getattr(client, method)(path, **{"HTTP_X_CSRFTOKEN": csrf})
            assert response.status_code == 405, (method, path)
            assert response.json()["code"] == "method_not_allowed"
            assert response.json()["message"] == "Method not allowed. Allowed: GET, HEAD, OPTIONS."
            assert response["Allow"] == "GET, HEAD, OPTIONS"
        assert client.head(path).status_code == 200
        assert client.options(path)["Allow"] == "GET, HEAD, OPTIONS"
    assert written.everything_stored(book.trip) == written.BOTH_UNITS


@pytest.mark.django_db(transaction=True)
def test_reading_shows_what_was_written_and_nothing_of_how_it_was_made(sparse_book):
    book = sparse_book
    write_the_book(book)
    client = api(owner_of(book.trip))
    responses = [client.get(path) for path in api_paths(book.trip) for _ in range(2)]
    assert len({response.content for response in responses}) == 1  # the same answer always
    shown = json.dumps(responses[0].json(), ensure_ascii=False)
    assert shown.count("answer:a01") == 1  # the source of the note, as a reference
    for internal in ("input_hash", "prompt_version", "schema_digest", "model_call", "You are"):
        assert internal not in shown
    # The original answers are sources of the book, never text of it.
    assert "Смешанные впечатления" not in shown
    assert written.everything_stored(book.trip) == written.BOTH_UNITS


@pytest.mark.django_db(transaction=True)
def test_reading_a_whole_book_asks_a_bounded_number_of_queries(rich_book):
    book = rich_book
    writes = fixture("rich_writes")["writes"]
    completer = written.Completer(
        {
            book.units_as[local_id]: [book.output(output, local_id)]
            for local_id, output in writes.items()
        }
    )
    write_handler(completer, lambda *_: book.snapshot)(written.stand_in_job(book.trip))
    client = api(owner_of(book.trip))
    client.get(api_paths(book.trip)[0])  # the session is read once
    with CaptureQueriesContext(connection) as captured:
        response = client.get(api_paths(book.trip)[0])
    body = response.json()
    assert body["complete"] and len(body["units"]) == 6
    assert sum(len(unit["blocks"]) for unit in body["units"]) == 10
    # Three more than PR-17 asked, whatever the number of units: the repairs,
    # the last review and the approval. None is asked once per unit.
    # The state reads what stands around the text in a bounded number of
    # questions: the plan's rows, the review of the words in force, what the
    # reviews of the trip found missing, the approval and the jobs.
    assert len(captured) <= 14, [query["sql"][:90] for query in captured.captured_queries]


# --- The page ---------------------------------------------------------------------------------


def test_a_visitor_is_sent_to_the_sign_in_page(trip):
    response = Client().get(page_path(trip))
    assert (response.status_code, response.url) == (302, f"/accounts/login/?next={page_path(trip)}")


def test_the_owner_without_a_plan_sees_that_there_is_no_text_yet(en_trip):
    response = page(owner_of(en_trip)).get(page_path(en_trip))
    assert (response.status_code, response["Cache-Control"]) == (200, NO_STORE)
    content = response.content.decode("utf-8")
    assert "This trip has no literary plan yet, so there is no text to show." in content
    assert "Not written yet." not in content and "revision 1 · not complete" in content
    assert "text version" not in content  # no plan, no version of a text


@pytest.mark.django_db(transaction=True)
def test_the_owner_sees_the_manuscript_in_the_order_of_the_plan(en_book):
    book = en_book
    write_the_book(book)
    response = page(owner_of(book.trip)).get(page_path(book.trip))
    assert (response.status_code, response["Cache-Control"]) == (200, NO_STORE)
    content = response.content.decode("utf-8")
    assert f"<h1>{PLAN['title']}</h1>" in content
    assert "revision 1 · complete" in content
    # Each unit states the version of its text: both written once.
    assert content.count("· text version 1</h2>") == 2
    assert "Not written yet." not in content and "Motif:" not in content
    first, second = written.the_first(), written.the_second()
    texts = [block["text"] for writing in (first, second) for block in writing["blocks"]]
    # Unit 1, then unit 2; in each the order of its text specs.
    places = [content.index(text) for text in texts]
    assert places == sorted(places)
    # A part is named by its number and a word for its kind, never by the name of the kind.
    assert content.index("1. Theme") < content.index("2. Episode") < places[2]
    assert "topic" not in content and "episode" not in content
    assert content.count('<section class="panel">') == 2
    for text in texts:  # the text of each spec, once, and whole
        assert content.count(text) == 1
    assert f'<a href="/trips/{book.trip.id}/">Back to the trip</a>' in content
    # Nothing of how the text was made, and no source reference.
    for internal in ("input_hash", "prompt_version", "answer:", "unit:"):
        assert internal not in content


@pytest.mark.django_db(transaction=True)
def test_a_plan_with_a_motif_shows_it(world, en_trip):
    plan = sparse_plan_with_motif()
    book = written.Book(world, en_trip, plan, written.a_sparse_snapshot())
    write_the_book(book, one_unit="u02")
    content = page(owner_of(book.trip)).get(page_path(book.trip)).content.decode("utf-8")
    assert '<p class="meta">Motif: Тихие радости пути</p>' in content
    body = api(owner_of(book.trip)).get(api_paths(book.trip)[0]).json()
    assert body["plan"]["motif"] == "Тихие радости пути"


@pytest.mark.django_db(transaction=True)
def test_a_unit_that_was_not_written_is_said_on_the_page(en_book):
    book = en_book
    write_the_book(book, one_unit="u02")
    content = page(owner_of(book.trip)).get(page_path(book.trip)).content.decode("utf-8")
    assert "revision 1 · not complete" in content
    assert content.count("Not written yet.") == 1  # one unit of two
    assert content.index("Not written yet.") < content.index(
        written.the_second()["blocks"][0]["text"]
    )
    assert content.count('<section class="panel">') == 2


@pytest.mark.django_db(transaction=True)
def test_the_page_shows_the_write_in_force(en_book):
    book = en_book
    write_the_book(book, one_unit="u02")
    earlier = written.the_second()["blocks"][0]["text"]
    later = written.the_second()
    later["blocks"][0]["text"] = "Еда и улицы"
    book.write(later, "u02")
    content = page(owner_of(book.trip)).get(page_path(book.trip)).content.decode("utf-8")
    assert "Еда и улицы" in content and earlier not in content


@pytest.mark.django_db(transaction=True)
def test_the_text_is_shown_as_text_never_as_markup(en_book):
    """The text is the output of a model; the page escapes it."""
    book = en_book
    writing = written.the_second()
    writing["blocks"][0]["text"] = "<script>alert(1)</script> и ещё два слова"
    write_the_book_with(book, u02=writing)
    content = page(owner_of(book.trip)).get(page_path(book.trip)).content.decode("utf-8")
    assert "&lt;script&gt;alert(1)&lt;/script&gt; и ещё два слова" in content
    assert "<script>" not in content
    # The endpoint sends the text as it is, for a client to show as it wants.
    body = api(owner_of(book.trip)).get(api_paths(book.trip)[0]).json()
    assert body["units"][1]["blocks"][0]["text"] == "<script>alert(1)</script> и ещё два слова"


@pytest.mark.django_db(transaction=True)
def test_a_line_break_in_a_text_is_kept_by_the_endpoint_and_shown_by_the_page(en_book):
    book = en_book
    writing = written.the_second()
    writing["blocks"][0]["text"] = "строка одна\nстрока две"
    write_the_book_with(book, u02=writing)
    body = api(owner_of(book.trip)).get(api_paths(book.trip)[0]).json()
    assert body["units"][1]["blocks"][0]["text"] == "строка одна\nстрока две"
    content = page(owner_of(book.trip)).get(page_path(book.trip)).content.decode("utf-8")
    assert '<div class="text text-T10"><p>строка одна<br>строка две</p></div>' in content


@pytest.mark.django_db(transaction=True)
def test_a_trip_that_is_not_for_the_caller_is_the_404_page(sparse_book):
    book = sparse_book
    write_the_book(book)
    owner = owner_of(book.trip)
    theirs = strangers_page().get(page_path(book.trip))
    absent = page(owner).get(f"/trips/{uuid.uuid4()}/manuscript/")
    assert (theirs.status_code, absent.status_code) == (404, 404)
    assert b"Not found" in theirs.content and theirs.content == absent.content
    assert PLAN["title"] not in theirs.content.decode("utf-8")
    # Deleted by its owner: out of every answer, for the owner too.
    Trip.objects.filter(pk=book.trip.pk).update(active=False, deleted_at=timezone.now())
    response = page(owner).get(page_path(book.trip))
    assert (response.status_code, response.content) == (404, theirs.content)


@pytest.mark.django_db(transaction=True)
def test_the_page_names_its_methods_and_a_post_that_is_no_form_writes_nothing(sparse_book):
    """The page reads, and its three forms post. Any other method is refused,
    and a post that is not one of the forms changes nothing."""
    book = sparse_book
    write_the_book(book)
    client = page(owner_of(book.trip))
    for method in ("put", "patch", "delete"):
        response = getattr(client, method)(page_path(book.trip))
        assert (response.status_code, response["Allow"]) == (405, "GET, HEAD, POST"), method
    assert client.head(page_path(book.trip)).status_code == 200
    assert client.options(page_path(book.trip))["Allow"] == "GET, HEAD, POST"
    refused = client.post(page_path(book.trip), {"action": "approve"})
    assert refused.status_code == 400  # not a complete form: nothing is approved
    assert b'value="approve"' not in refused.content  # and the text is not ready
    assert written.everything_stored(book.trip) == written.BOTH_UNITS
