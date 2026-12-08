"""The endpoints of the jobs (PR-05): ``GET /api/v1/trips/{id}/jobs``,
``POST /api/v1/trips/{id}/retry`` and ``POST /api/v1/trips/{id}/jobs/{job_id}/cancel``.

Through the real routes and the real services, with a client that enforces
the CSRF check: a session for everything, nobody else's trip or job, 202 with
the job for a change, 409 where the service refuses it, and a request sent
again under the same key answered with the first answer.
"""

import json
import uuid

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client

from tests import test_jobs_support as support
from travelbook.jobs import runner, services, tasks
from travelbook.jobs.models import Job, Status
from travelbook.trips import services as trips

# The fixtures of the jobs tests (``tests/test_jobs_support``), found by pytest
# in the namespace of this module; the rest is reached through ``support``.
broker, frozen, handlers = support.broker, support.frozen, support.handlers
pytestmark = support.TRANSACTIONAL

PHRASE = "a passphrase chosen for a test account"
JSON = "application/json"
User = get_user_model()
JOBS = "/api/v1/trips/{trip}/jobs"
RETRY = "/api/v1/trips/{trip}/retry"
CANCEL = "/api/v1/trips/{trip}/jobs/{job}/cancel"
NO_STORE = "private, no-store"


def api(user=None) -> Client:
    client = Client(enforce_csrf_checks=True)
    if user is not None:
        client.force_login(user)
    return client


def token(client) -> str:
    """The CSRF token as the script of a page gets it: from the cookie."""
    assert client.get("/api/v1/trips").status_code in (200, 401)
    return client.cookies[settings.CSRF_COOKIE_NAME].value


def change(client, path, csrf, body=None, key="a-key-of-this-request"):
    """A state change with the CSRF token and the ``Idempotency-Key`` header."""
    headers = {"HTTP_X_CSRFTOKEN": csrf}
    if key is not None:
        headers["HTTP_IDEMPOTENCY_KEY"] = key
    if body is None:
        return client.post(path, **headers)
    return client.post(path, data=json.dumps(body), content_type=JSON, **headers)


def failed(trip, operation, payload=None) -> Status:
    """A job that failed and is not asked again by itself."""
    job = support.queued(trip, operation, payload)
    assert tasks.run(str(job.pk)) == Status.FAILED
    return job


@pytest.fixture
def one_attempt(settings):
    settings.JOBS_MAX_ATTEMPTS = 1


# --- Reading -----------------------------------------------------------------------


def test_the_jobs_of_the_revision_in_force_are_listed_with_where_the_trip_is(
    trip, broker, frozen, handlers, one_attempt
):
    operation = handlers(support.ok)
    broken = handlers(support.boom)
    done = support.queued(trip, operation, {"s": "done"})
    waiting = support.queued(trip, operation, {"s": "waiting"})
    failed(trip, broken)
    assert tasks.run(str(done.pk)) == Status.SUCCEEDED
    client = api(trip.owner)

    response = client.get(JOBS.format(trip=trip.id))
    assert response.status_code == 200
    assert response["Cache-Control"] == NO_STORE
    body = response.json()
    assert set(body) == {"trip_id", "revision", "jobs", "progress"}
    assert (body["trip_id"], body["revision"]) == (str(trip.id), 1)
    assert body["progress"] == services.progress(trip)
    assert body["progress"]["counts"] == support.counts(queued=1, succeeded=1, failed=1)
    assert {row["id"] for row in body["jobs"]} == {str(job.pk) for job in Job.objects.all()}
    by_id = {row["id"]: row for row in body["jobs"]}
    assert by_id[str(done.pk)]["status"] == "succeeded"
    assert by_id[str(waiting.pk)]["status"] == "queued"
    # A job as the API sends it: its status and nothing of what it works on.
    for row in body["jobs"]:
        assert set(row) == set(services.FIELDS)
    assert client.get(JOBS.format(trip=trip.id) + "/").status_code == 200


def test_the_jobs_of_a_revision_the_trip_left_are_not_listed(trip, broker, handlers):
    operation = handlers(support.ok)
    old = support.queued(trip, operation)
    support.moved_on(trip, 2)
    assert support.fresh(old).status == Status.STALE
    new = support.queued(trip, operation, {"s": "new"})
    body = api(trip.owner).get(JOBS.format(trip=trip.id)).json()
    assert [row["id"] for row in body["jobs"]] == [str(new.pk)]
    assert body["revision"] == 2


def test_nobody_else_sees_the_jobs_of_a_trip(trip, broker, handlers):
    support.queued(trip, handlers(support.ok))
    stranger = User.objects.create_user("stranger", password=PHRASE)
    response = api(stranger).get(JOBS.format(trip=trip.id))
    assert response.status_code == 404
    assert response.json() == {
        "code": "not_found",
        "message": "Not found.",
        "details": None,
        "retryable": False,
    }
    assert api().get(JOBS.format(trip=trip.id)).status_code == 401
    # A state change without the token of a session is refused before the view.
    anonymous = api()
    response = anonymous.post(RETRY.format(trip=trip.id), data="{}", content_type=JSON)
    assert (response.status_code, response.json()["code"]) == (403, "csrf_failed")


def test_a_failed_job_is_shown_with_a_text_that_holds_no_path_no_secret_and_no_traceback(
    trip, broker, frozen, handlers, one_attempt
):
    def handler(job):
        raise RuntimeError("key sk-live-0123456789 in C:/Users/someone/private/photo.jpg")

    job = support.queued(trip, handlers(handler))
    assert tasks.run(str(job.pk)) == Status.FAILED
    response = api(trip.owner).get(JOBS.format(trip=trip.id))
    text = response.content.decode("utf-8")
    for secret in ("sk-live", "C:/", "Users", "photo.jpg", "Traceback", "RuntimeError"):
        assert secret not in text, secret
    shown = next(row for row in response.json()["jobs"] if row["id"] == str(job.pk))
    assert shown["error"] == runner.FAILED_MESSAGE
    assert (shown["retryable"], shown["attempts"], shown["status"]) == (True, 1, "failed")
    assert response.json()["progress"]["failed"][0]["id"] == str(job.pk)


def test_the_methods_a_route_has_are_named_in_the_405(trip, broker, handlers):
    job = support.queued(trip, handlers(support.ok))
    client = api(trip.owner)
    csrf = token(client)
    for path, allowed in (
        (RETRY.format(trip=trip.id), "OPTIONS, POST"),
        (CANCEL.format(trip=trip.id, job=job.pk), "OPTIONS, POST"),
        (JOBS.format(trip=trip.id), "GET, HEAD, OPTIONS"),
    ):
        response = (
            client.post(path, **{"HTTP_X_CSRFTOKEN": csrf})
            if allowed.startswith("GET")
            else client.get(path)
        )
        assert response.status_code == 405
        assert response["Allow"] == allowed
        assert response.json()["code"] == "method_not_allowed"


def test_a_path_that_names_no_job_is_404_in_the_shape(trip, broker, handlers):
    path = CANCEL.format(trip=trip.id, job="not-a-uuid")
    response = api(trip.owner).get(path)
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


# --- Changing ----------------------------------------------------------------------


def test_the_changes_need_the_csrf_token_and_the_idempotency_key(
    trip, broker, handlers, one_attempt
):
    job = failed(trip, handlers(support.boom))
    client = api(trip.owner)
    csrf = token(client)
    body = json.dumps({"job_id": str(job.pk)})
    for path in (RETRY.format(trip=trip.id), CANCEL.format(trip=trip.id, job=job.pk)):
        # Without the token of the session: refused by the middleware, in the shape.
        response = client.post(
            path,
            data=body,
            content_type=JSON,
            HTTP_IDEMPOTENCY_KEY="a-key-of-this-request",
        )
        assert response.status_code == 403
        assert response.json()["code"] == "csrf_failed"
        # With the token, without the key: 400, the header named.
        response = client.post(path, data=body, content_type=JSON, **{"HTTP_X_CSRFTOKEN": csrf})
        assert response.status_code == 400
        assert response.json()["code"] == "invalid"
        assert "Idempotency-Key" in response.json()["details"]
    assert support.fresh(job).status == Status.FAILED  # nothing was done
    assert Job.objects.count() == 1


def test_retry_needs_a_json_object_that_names_the_job(trip, broker, handlers, one_attempt):
    job = failed(trip, handlers(support.boom))
    client = api(trip.owner)
    csrf = token(client)
    path = RETRY.format(trip=trip.id)
    for content_type, data in (("text/plain", "{}"), (JSON, "not json"), (JSON, "[1]")):
        response = client.post(
            path,
            data=data,
            content_type=content_type,
            HTTP_X_CSRFTOKEN=csrf,
            HTTP_IDEMPOTENCY_KEY="k",
        )
        assert response.status_code == 400, (content_type, data)
    for payload in ({}, {"job_id": ""}, {"job_id": 5}, {"job": str(job.pk)}):
        response = change(client, path, csrf, payload)
        assert response.status_code == 400
        assert response.json()["details"] == {"job_id": ["Name the job to run again in job_id."]}
    assert support.fresh(job).status == Status.FAILED


def test_retry_answers_202_with_the_job_and_queues_that_job_alone(
    trip, broker, frozen, handlers, one_attempt
):
    operation = handlers(support.boom)
    first = failed(trip, operation, {"n": 1})
    second = failed(trip, operation, {"n": 2})
    broker.clear()
    client = api(trip.owner)
    response = change(client, RETRY.format(trip=trip.id), token(client), {"job_id": str(first.pk)})
    assert response.status_code == 202
    assert "Idempotency-Key-Replayed" not in response.headers
    assert response["Cache-Control"] == NO_STORE
    shown = response.json()["job"]
    assert response.json()["trip_id"] == str(trip.id)
    assert (shown["id"], shown["status"], shown["attempts"]) == (str(first.pk), "queued", 1)
    assert shown == services.job_payload(first)
    assert broker == [str(first.pk)]
    assert support.fresh(second).status == Status.FAILED
    # The same route under its trailing slash.
    other = failed(trip, operation, {"n": 3})
    response = change(
        client,
        RETRY.format(trip=trip.id) + "/",
        token(client),
        {"job_id": str(other.pk)},
        key="another-key-of-another-request",
    )
    assert response.status_code == 202


def test_a_replay_of_the_same_request_returns_the_first_answer_and_changes_nothing(
    trip, broker, frozen, handlers, settings
):
    settings.JOBS_MAX_ATTEMPTS = 2
    calls = []

    def once(job):
        calls.append(job.attempts)
        if job.attempts == 1:
            raise RuntimeError("the first attempt fails")
        return {"ok": True}

    job = support.queued(trip, handlers(once))
    assert tasks.run(str(job.pk)) == Status.FAILED
    client = api(trip.owner)
    path, body = RETRY.format(trip=trip.id), {"job_id": str(job.pk)}
    first = change(client, path, token(client), body, key="the-same-key")
    assert first.status_code == 202
    assert tasks.run(str(job.pk)) == Status.SUCCEEDED  # the job ran and worked
    broker.clear()

    again = change(client, path, token(client), body, key="the-same-key")
    assert again.status_code == 202
    assert again.json() == first.json()  # the answer of the first time
    assert again["Idempotency-Key-Replayed"] == "true"
    assert broker == []  # nothing was handed over again
    assert support.fresh(job).status == Status.SUCCEEDED
    assert calls == [1, 2]

    # The same key for another request: a conflict, and nothing is done.
    other = support.queued(trip, handlers(support.boom), {"s": "other"})
    assert tasks.run(str(other.pk)) == Status.FAILED
    broker.clear()  # its message is not the conflict's
    conflict = change(client, path, token(client), {"job_id": str(other.pk)}, key="the-same-key")
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "conflict"
    assert support.fresh(other).status == Status.FAILED
    assert broker == []


def test_retry_is_404_for_a_job_of_another_trip_and_for_no_job(trip, broker, handlers, one_attempt):
    job = failed(trip, handlers(support.boom))
    stranger = User.objects.create_user("stranger", password=PHRASE)
    theirs = trips.create_trip(stranger, language="en", consent=True)
    client = api(trip.owner)
    csrf = token(client)
    for trip_id, job_id in (
        (trip.id, uuid.uuid4()),  # a job that is not
        (uuid.uuid4(), job.pk),  # a trip that is not
    ):
        response = change(client, RETRY.format(trip=trip_id), csrf, {"job_id": str(job_id)})
        assert response.status_code == 404
        assert response.json()["code"] == "not_found"
    # The other person may ask in their own trip for this job: it is not theirs.
    theirs_client = api(stranger)
    response = change(
        theirs_client, RETRY.format(trip=theirs.id), token(theirs_client), {"job_id": str(job.pk)}
    )
    assert response.status_code == 404
    assert support.fresh(job).status == Status.FAILED


def test_retry_is_409_for_a_job_that_cannot_be_retried(trip, broker, frozen, handlers):
    operation = handlers(support.ok)
    states = {
        "queued": support.queued(trip, operation, {"s": "queued"}),
        "running": support.queued(trip, operation, {"s": "running"}),
        "succeeded": support.queued(trip, operation, {"s": "succeeded"}),
        "paused": support.queued(trip, operation, {"s": "paused"}),
    }
    runner.claim(states["running"].pk, "worker")
    assert tasks.run(str(states["succeeded"].pk)) == Status.SUCCEEDED
    services.pause(trip, states["paused"].pk, "no budget")
    client = api(trip.owner)
    csrf = token(client)
    for status, job in states.items():
        response = change(client, RETRY.format(trip=trip.id), csrf, {"job_id": str(job.pk)})
        assert response.status_code == 409, status
        body = response.json()
        assert (body["code"], body["retryable"], body["job_id"]) == ("conflict", False, str(job.pk))
        assert body["details"] == {"status": status}
    assert [support.fresh(job).status for job in states.values()] == list(states)


def test_cancel_answers_202_with_the_job_and_the_job_never_runs(trip, broker, handlers):
    ran = []

    def counting(job):
        ran.append(job.pk)
        return {"ok": True}

    job = support.queued(trip, handlers(counting))
    client = api(trip.owner)
    path = CANCEL.format(trip=trip.id, job=job.pk)
    first = change(client, path, token(client))
    assert first.status_code == 202
    assert first.json()["job"]["status"] == "canceled"
    assert first.json()["job"]["id"] == str(job.pk)
    assert tasks.run(str(job.pk)) is None  # the message that was handed over before
    assert ran == []

    again = change(client, path, token(client))
    assert (again.status_code, again.json()) == (202, first.json())
    assert again["Idempotency-Key-Replayed"] == "true"


def test_cancel_is_409_for_a_job_that_ended_and_404_for_a_job_of_another_trip(
    trip, broker, handlers
):
    operation = handlers(support.ok)
    done = support.queued(trip, operation, {"s": "done"})
    assert tasks.run(str(done.pk)) == Status.SUCCEEDED
    other = support.queued(trip, operation, {"s": "other"})
    client = api(trip.owner)
    csrf = token(client)
    response = change(client, CANCEL.format(trip=trip.id, job=done.pk), csrf)
    assert response.status_code == 409
    assert response.json()["job_id"] == str(done.pk)
    stranger = User.objects.create_user("stranger", password=PHRASE)
    theirs = trips.create_trip(stranger, language="en", consent=True)
    stranger_client = api(stranger)
    response = change(
        stranger_client, CANCEL.format(trip=theirs.id, job=other.pk), token(stranger_client)
    )
    assert response.status_code == 404
    refused = change(client, CANCEL.format(trip=trip.id, job=other.pk), token(client), key=None)
    assert refused.status_code == 400  # the key is required
    assert support.fresh(other).status == Status.QUEUED


def test_the_trip_detail_carries_the_jobs_of_the_revision_in_force(trip, broker, handlers):
    job = support.queued(trip, handlers(support.ok), {"s": "queued"})
    assert trips.trip_detail(trip)["jobs"]["latest"][job.operation]["id"] == str(job.pk)
    detail = trips.trip_detail(trip)
    assert detail == {**trips.trip_payload(trip), "jobs": services.progress(trip)}
    assert detail["jobs"]["counts"] == support.counts(queued=1)
    # The list and the creation answer send the payload alone.
    assert "jobs" not in trips.trip_payload(trip)
