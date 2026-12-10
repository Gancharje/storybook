"""The endpoints of the generation: ``POST /trips/{id}/generate``,
``POST /trips/{id}/manuscript/approve``, and the state the manuscript endpoint
answers since PR-18.

Ownership is the trip service's and the work is the editorial service's; an
endpoint parses and answers. The job runner and the request record are the
stand-ins of ``tests/jobs_standin.py`` (PR-05, PR-04). The model is the
scripted completer of the flow tests: nothing live is asked.
"""

import uuid

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client

from tests import jobs_standin
from tests import test_editorial_flow as flow_tests
from tests.test_editorial_review import CLEAN, issue, review
from travelbook.core.clock import iso
from travelbook.editorial.models import Approval
from travelbook.editorial.services import INTERVIEW_OPEN_MESSAGE, NOT_READY_MESSAGE
from travelbook.trips.models import Trip

pytestmark = pytest.mark.django_db(transaction=True)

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
KEY_USED = "This Idempotency-Key was used for another request."
KEY = {"Idempotency-Key": "a-key-the-client-chose"}


@pytest.fixture(autouse=True)
def stands(monkeypatch):
    return jobs_standin.install(monkeypatch)


@pytest.fixture
def run(world, trip, stands) -> flow_tests.Run:
    """The flow of a trip that is past its interview."""
    Trip.objects.filter(pk=trip.pk).update(phase="interview_closed")
    return flow_tests.Run(stands, flow_tests.Material(world, trip))


@pytest.fixture
def ready(run) -> flow_tests.Run:
    """The same, with its text written, reviewed and ready."""
    run.to_the_review()
    run.review(CLEAN)
    run.drain()
    assert run.state()["ready"] is True
    return run


def owner_of(trip):
    return get_user_model().objects.get(pk=trip.owner_id)


def api(user=None) -> Client:
    client = Client(enforce_csrf_checks=True)
    if user is not None:
        client.force_login(user)
    return client


def paths(trip, name: str) -> list[str]:
    """The endpoint as the specification writes it, and with a trailing slash."""
    return [f"/api/v1/trips/{trip.id}/{name}", f"/api/v1/trips/{trip.id}/{name}/"]


def post(client, path, body=None, headers=None, **extra):
    """A state change with the token of the session, as a client sends it."""
    client.get("/api/v1/trips")  # sets the CSRF cookie
    token = {"HTTP_X_CSRFTOKEN": client.cookies[settings.CSRF_COOKIE_NAME].value}
    if body is None:
        return client.post(path, headers=headers, **token, **extra)
    return client.post(path, body, content_type=JSON, headers=headers, **token, **extra)


def manuscript_of(client, trip) -> dict:
    return client.get(f"/api/v1/trips/{trip.id}/manuscript").json()


# --- Without a session, and for a trip that is not the caller's --------------------------------


def test_without_a_session_both_endpoints_answer_401_in_the_error_shape(run):
    for path in paths(run.trip, "generate") + paths(run.trip, "manuscript/approve"):
        # Without the token of a session the middleware refuses first, in the
        # same error shape; with it, the endpoint asks for a session.
        no_token = api().post(path, content_type=JSON)
        assert (no_token.status_code, no_token.json()["code"]) == (403, "csrf_failed"), path
        response = post(api(), path, {}, headers=KEY)
        assert (response.status_code, response.json()) == (401, UNAUTHENTICATED), path
        assert response["Cache-Control"] == NO_STORE
    assert run.jobs() == []


def test_a_trip_that_is_not_for_the_caller_is_404_and_nothing_starts(run):
    trip = run.trip
    theirs = api(get_user_model().objects.create_user("stranger", password=PHRASE))
    for path in paths(trip, "generate") + paths(trip, "manuscript/approve"):
        response = post(theirs, path, {"close_interview": False}, headers=KEY)
        assert (response.status_code, response.json()) == (404, NOT_FOUND), path
    for path in [
        f"/api/v1/trips/{uuid.uuid4()}/generate",
        "/api/v1/trips/not-an-id/generate",
        "/api/v1/trips/not-an-id/manuscript/approve",
    ]:
        assert post(theirs, path, {}).status_code == 404, path
    assert run.jobs() == [] and run.stands.requests.rows == {}


def test_a_state_change_needs_the_token_of_the_session(run):
    client = api(owner_of(run.trip))
    client.get("/api/v1/trips")  # the session is known, the token is not sent
    response = client.post(
        paths(run.trip, "generate")[0], {"close_interview": False}, content_type=JSON, headers=KEY
    )
    assert (response.status_code, response.json()["code"]) == (403, "csrf_failed")
    assert run.jobs() == []


def test_the_methods_of_the_endpoints_are_named(run):
    client = api(owner_of(run.trip))
    client.get("/api/v1/trips")  # sets the CSRF cookie
    token = {"HTTP_X_CSRFTOKEN": client.cookies[settings.CSRF_COOKIE_NAME].value}
    for path in paths(run.trip, "generate") + paths(run.trip, "manuscript/approve"):
        for method in ("get", "put", "patch", "delete"):
            response = getattr(client, method)(path, **token)
            assert response.status_code == 405, (method, path)
            assert response.json()["message"] == "Method not allowed. Allowed: OPTIONS, POST."
        assert client.options(path)["Allow"] == "POST, OPTIONS"


# --- Generate ------------------------------------------------------------------------------------


def test_generate_answers_202_with_the_job_of_the_revision_in_force_in_both_forms(run):
    client = api(owner_of(run.trip))
    answers = []
    for path in paths(run.trip, "generate"):
        response = post(client, path, {"close_interview": False}, headers=KEY)
        assert (response.status_code, response["Cache-Control"]) == (202, NO_STORE), path
        answers.append(response.json())
    (job,) = run.jobs("l5_plan")
    assert answers == [{"job_id": str(job.id), "revision": 1, "phase": "interview_closed"}] * 2
    assert (job.status, job.payload, len(run.jobs())) == ("queued", {}, 1)


def test_generate_refuses_an_open_interview_and_a_stale_revision_with_what_was_asked(world, trip):
    Trip.objects.filter(pk=trip.pk).update(phase="interviewing")
    client = api(owner_of(trip))
    path = paths(trip, "generate")[0]
    open_interview = post(client, path, {"close_interview": True}, headers=KEY)
    assert (open_interview.status_code, open_interview.json()) == (
        409,
        {
            "code": "interview_open",
            "message": INTERVIEW_OPEN_MESSAGE,
            "details": {"revision": 1, "phase": "interviewing"},
            "retryable": False,
        },
    )
    Trip.objects.filter(pk=trip.pk).update(phase="interview_closed")
    stale = post(client, path, {"close_interview": False}, headers=KEY, HTTP_EXPECTED_REVISION="2")
    assert (stale.status_code, stale.json()) == (
        409,
        {
            "code": "conflict",
            "message": "The trip changed since this result was made.",
            "details": {"revision": 1, "expected_revision": 2},
            "retryable": False,
        },
    )
    broken = post(
        client, path, {"close_interview": False}, headers=KEY, HTTP_EXPECTED_REVISION="two"
    )
    assert (broken.status_code, list(broken.json()["details"])) == (400, ["expected_revision"])
    assert manuscript_of(client, trip)["flow"] == {
        "status": "idle",
        "step": None,
        "pending": 0,
        "failed": None,
        "paused": None,
    }


def test_generate_needs_a_key_a_json_object_and_a_boolean(world, trip, stands):
    Trip.objects.filter(pk=trip.pk).update(phase="interview_closed")
    client = api(owner_of(trip))
    path = paths(trip, "generate")[0]
    client.get("/api/v1/trips")
    token = {"HTTP_X_CSRFTOKEN": client.cookies[settings.CSRF_COOKIE_NAME].value}
    not_json = client.post(path, "close_interview=true", content_type=JSON, **token, headers=KEY)
    assert (not_json.status_code, not_json.json()["code"]) == (400, "invalid")
    not_an_object = client.post(path, [], content_type=JSON, **token, headers=KEY)
    assert (not_an_object.status_code, not_an_object.json()["code"]) == (400, "invalid")
    for body in ({"close_interview": "true"}, {"close_interview": 1}):
        wrong = client.post(path, body, content_type=JSON, **token, headers=KEY)
        assert (wrong.status_code, wrong.json()["details"]) == (
            400,
            {"close_interview": ["close_interview is true or false."]},
        )
    no_key = client.post(path, {"close_interview": False}, content_type=JSON, **token)
    assert (no_key.status_code, no_key.json()["details"]) == (
        400,
        {"Idempotency-Key": [jobs_standin.KEY_MESSAGE]},
    )
    bad_key = client.post(
        path,
        {"close_interview": False},
        content_type=JSON,
        **token,
        headers={"Idempotency-Key": "a b"},
    )
    assert bad_key.status_code == 400
    assert stands.queue.jobs == [] and stands.requests.rows == {}
    # An absent close_interview is false: the interview is not closed by a silence.
    absent = client.post(path, {}, content_type=JSON, **token, headers=KEY)
    assert (absent.status_code, len(stands.queue.jobs)) == (202, 1)


def test_generate_sent_again_under_its_key_gets_the_kept_answer_and_under_it_another_request_is_409(
    run,
):
    client = api(owner_of(run.trip))
    path = paths(run.trip, "generate")[0]
    first = post(client, path, {"close_interview": False}, headers=KEY)
    again = post(client, path, {"close_interview": False}, headers=KEY)
    assert (first.status_code, again.status_code, again.json()) == (202, 202, first.json())
    assert len(run.jobs("l5_plan")) == 1
    other = post(client, path, {"close_interview": True}, headers=KEY)
    assert (other.status_code, other.json()) == (
        409,
        {
            "code": "conflict",
            "message": KEY_USED,
            "details": {"Idempotency-Key": [KEY_USED]},
            "retryable": False,
        },
    )


# --- The state of the manuscript --------------------------------------------------------------


def test_the_manuscript_is_answered_with_the_text_and_the_state_around_it(ready):
    client = api(owner_of(ready.trip))
    body = manuscript_of(client, ready.trip)
    assert (body["status"], body["ready"], body["complete"], body["phase"]) == (
        "ready",
        True,
        True,
        "interview_closed",
    )
    assert (body["approval"], body["review"]["issues"], body["review"]["missing_protected"]) == (
        None,
        [],
        [],
    )
    assert body["flow"] == {
        "status": "done",
        "step": None,
        "pending": 0,
        "failed": None,
        "paused": None,
    }
    assert body["rounds"] == {
        "repairs": {"limit": 1, "units": {unit["unit_ref"]: 0 for unit in body["units"]}},
        "replans": {"used": 0, "limit": 1},
    }
    assert [unit["blocks"] for unit in body["units"]] != [[], []]
    shown = str(body)
    for internal in ("input_hash", "prompt_version", "schema_digest", "model_call", "proof"):
        assert internal not in shown  # how it was made stays out; the state says what was found


def test_a_review_that_blocks_the_text_is_answered_with_its_issues_and_no_failed_step(run):
    run.to_the_review()
    run.review(review(issue("unsupported_fact")), review(issue("contradiction")))
    run.write("u02", flow_tests.another_title())
    run.drain()
    last = run.reviews()[-1]
    assert last.status == "succeeded"
    body = manuscript_of(api(owner_of(run.trip)), run.trip)
    assert (body["status"], body["ready"], body["blocked"]["proven"]) == ("blocked", False, False)
    assert body["flow"] == {
        "status": "done",
        "step": None,
        "pending": 0,
        "failed": None,
        "paused": None,
    }
    [only] = body["review"]["issues"]
    assert (only["code"], only["severity"], only["proven"], only["unit_ref"]) == (
        "contradiction",
        "critical",
        False,
        run.ref("u02"),
    )
    assert body["blocked"]["review_id"] == body["review"]["id"]
    assert [remark["code"] for remark in body["review"]["remarks"]] == ["contradiction"]
    assert body["rounds"]["repairs"]["units"][run.ref("u02")] == 1
    assert set(only) == {
        "origin",
        "code",
        "severity",
        "unit_ref",
        "text_spec_local_id",
        "source_refs",
        "explanation",
        "suggestion",
        "proven",
        "proof",
        "id",
        "cured",
    }


def test_a_running_flow_says_what_is_being_done_and_what_remains(run):
    client = api(owner_of(run.trip))
    post(client, paths(run.trip, "generate")[0], {}, headers=KEY)
    body = manuscript_of(client, run.trip)
    assert (body["status"], body["ready"], body["plan"]) == ("running", False, None)
    assert body["flow"] == {
        "status": "running",
        "step": "l5_plan",
        "pending": 1,
        "failed": None,
        "paused": None,
    }
    assert body["review"] is None and body["approval"] is None


# --- Approve -------------------------------------------------------------------------------------


def test_approve_is_refused_with_409_not_ready_until_the_text_is_ready_and_is_never_a_review(run):
    client = api(owner_of(run.trip))
    path = paths(run.trip, "manuscript/approve")[0]
    refused = post(client, path, headers=KEY)
    assert (refused.status_code, refused.json()) == (
        409,
        {
            "code": "not_ready",
            "message": NOT_READY_MESSAGE,
            "details": {
                "revision": 1,
                "complete": False,
                "reviewed": False,
                "missing_protected": [],
                "status": "empty",
            },
            "retryable": False,
        },
    )
    # Written and reviewed into a block on the word of the model alone: the
    # endpoint answers what it must be told before it records an approval.
    run.to_the_review()
    run.review(review(issue("unsupported_fact")), review(issue("contradiction")))
    run.write("u02", flow_tests.another_title())
    run.drain()
    blocked = post(client, path, headers=KEY)
    assert blocked.status_code == 409
    body = blocked.json()
    assert (body["code"], body["details"]["revision"]) == ("critical_unacknowledged", 1)
    assert body["details"]["acknowledge_issues"] == [0]
    assert body["details"]["acknowledge_review"] == manuscript_of(client, run.trip)["review"]["id"]
    assert manuscript_of(client, run.trip)["approval"] is None and Approval.objects.count() == 0
    # A place that is not a whole number is refused for what it is: no
    # decimal, no other shape a number might wear, no boolean dressed as
    # one -- and not a bare number at the top level either.
    for bad_issues in ([1.5], [True], ["²"], 1.5):
        wrong = post(
            client,
            path,
            {
                "acknowledge_review": body["details"]["acknowledge_review"],
                "acknowledge_issues": bad_issues,
            },
            headers={"Idempotency-Key": f"the-key-of-{bad_issues}"},
        )
        assert (wrong.status_code, wrong.json()["code"]) == (400, "invalid"), bad_issues
    assert Approval.objects.count() == 0
    # With the review in force and its open remarks named, the approval is
    # recorded with exactly what was named.
    confirmed = post(
        client,
        path,
        {
            "acknowledge_review": body["details"]["acknowledge_review"],
            "acknowledge_issues": body["details"]["acknowledge_issues"],
        },
        headers={"Idempotency-Key": "the-key-of-the-acknowledged-approval"},
    )
    assert (confirmed.status_code, confirmed.json()["revision"]) == (200, 1)
    approval = Approval.objects.get()
    assert approval.acknowledged_issues == ["0"]
    assert approval.acknowledged_review_id is not None


def test_approve_records_who_approved_which_text_and_answers_the_same_when_sent_again(ready):
    run = ready
    client = api(owner_of(run.trip))
    path = paths(run.trip, "manuscript/approve")[0]
    stale = post(client, path, headers=KEY, HTTP_EXPECTED_REVISION="2")
    assert (stale.status_code, stale.json()["details"]) == (
        409,
        {"revision": 1, "expected_revision": 2},
    )
    first = post(client, path, headers=KEY)
    assert first.status_code == 200
    approval = Approval.objects.get()
    review_found = run.state()["review"]
    assert (approval.user_id, approval.revision.number, str(approval.review_id)) == (
        run.trip.owner_id,
        1,
        review_found["id"],
    )
    # A ready text needs no acknowledgement: both inputs stay empty.
    assert (approval.acknowledged_review, approval.acknowledged_issues) == (None, [])
    assert first.json() == {
        "trip_id": str(run.trip.id),
        "revision": 1,
        "review_id": review_found["id"],
        "approved_at": iso(approval.approved_at),
    }
    again = post(client, path, headers=KEY)
    assert (again.status_code, again.json()) == (200, first.json())
    other_key = post(client, path, headers={"Idempotency-Key": "another-key-the-client-chose"})
    assert (other_key.status_code, other_key.json()["code"]) == (409, "already_approved")
    assert Approval.objects.count() == 1
    body = manuscript_of(client, run.trip)
    assert (body["status"], body["approval"]["revision"]) == ("approved", 1)
    assert body["approval"]["approved_at"] == first.json()["approved_at"]
