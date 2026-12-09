"""Ownership everywhere and the redacted log (PR-30).

Two people, their own trips, and every route and service ``main`` has: what
one of them can do about the other's trip, photo, job and stored file — and
the answer is always the one 404 that says neither "not there" nor "not
yours", changing nothing. Then the log: the records the code emits name the
kind of a failure alone — never a key, a name, a broker address, a sentence
written for a person, or an internal text of a refusal.
"""

import logging
import uuid

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

import travelbook
from tests import test_jobs_support as support
from tests.tools import make_photos as m
from travelbook.core.errors import ApiError
from travelbook.core.storage import LocalStorage
from travelbook.jobs import tasks
from travelbook.trips import services
from travelbook.trips.models import Asset

pytestmark = pytest.mark.django_db

PHRASE = "a passphrase chosen for a test account"
User = get_user_model()
JSON = "application/json"

# The fixtures of the jobs tests, found in this module's namespace: the broker
# of the test and the handler registry (``tests/test_jobs_support``).
broker, frozen, handlers = support.broker, support.frozen, support.handlers

NOT_FOUND = {"code": "not_found", "message": "Not found.", "details": None, "retryable": False}


class Sent:
    """A file as a service reads it: a name, a size and bytes."""

    def __init__(self, name, data):
        self.name, self.size, self._data = name, len(data), data

    def read(self, count=-1):
        return self._data if count < 0 else self._data[:count]


def api(user=None) -> Client:
    client = Client(enforce_csrf_checks=True)
    if user is not None:
        client.force_login(user)
    return client


def token(client) -> str:
    assert client.get("/api/v1/trips").status_code in (200, 401)
    return client.cookies[settings.CSRF_COOKIE_NAME].value


def upload(user, trip, name="landscape.jpg") -> dict:
    answer = services.add_assets(
        user, trip.id, [Sent(name, m.fixture(name))], idempotency_key=str(uuid.uuid4())
    )
    assert answer.status == 201
    return answer.body["accepted"][0]


@pytest.fixture
def pair():
    """Maria with a trip and one photo, and Peter with a trip of his own."""
    maria = User.objects.create_user("maria", password=PHRASE)
    peter = User.objects.create_user("peter", password=PHRASE)
    hers = services.create_trip(maria, language="en", consent=True)
    his = services.create_trip(peter, language="en", consent=True)
    photo = upload(maria, hers)
    return maria, peter, hers, his, photo


# --- Nobody but the owner reaches a trip ---------------------------------------------


def test_the_routes_of_another_owners_trip_are_404_and_change_nothing(pair):
    maria, peter, hers, _his, photo = pair
    client = api(peter)
    csrf = token(client)
    headers = {"HTTP_X_CSRFTOKEN": csrf, "HTTP_IDEMPOTENCY_KEY": str(uuid.uuid4())}

    assert client.get(f"/api/v1/trips/{hers.id}").status_code == 404
    assert client.get(reverse("api_assets", args=[hers.id])).status_code == 404
    assert (
        client.post(
            reverse("api_assets", args=[hers.id]),
            {"files": Sent("intruder.jpg", m.fixture("landscape.jpg"))},
            **headers,
        ).status_code
        == 404
    )
    asset_path = reverse("api_asset", args=[hers.id, photo["asset_id"]])
    assert client.delete(asset_path, **headers).status_code == 404
    assert client.get(reverse("api_jobs", args=[hers.id])).status_code == 404
    body = '{"job_id": "' + str(uuid.uuid4()) + '"}'
    assert (
        client.post(
            reverse("api_jobs_retry", args=[hers.id]), body, content_type=JSON, **headers
        ).status_code
        == 404
    )
    cancel_path = reverse("api_job_cancel", args=[hers.id, uuid.uuid4()])
    assert client.post(cancel_path, "{}", content_type=JSON, **headers).status_code == 404
    assert Asset.objects.filter(trip_id=hers.id, active=True).count() == 1
    assert services.get_trip(maria, hers.id).id == hers.id  # hers, untouched


def test_the_stored_file_of_another_trip_is_404_for_another_owner(pair):
    maria, peter, hers, his, photo = pair
    asset = Asset.objects.get(pk=photo["asset_id"])
    client = api(peter)
    for key_of in (asset.original_key, asset.proxy_key, asset.thumbnail_key):
        assert client.get(f"/trips/{hers.id}/files/{key_of}").status_code == 404
        # The key of the other trip under the address of his own: still not his.
        assert client.get(f"/trips/{his.id}/files/{key_of}").status_code == 404
    # The owner reads her thumbnail, with the headers of a private file.
    hers_client = api(maria)
    served = hers_client.get(f"/trips/{hers.id}/files/{asset.thumbnail_key}")
    assert served.status_code == 200
    assert served["Content-Type"] == "image/jpeg"
    assert served["Content-Disposition"].startswith("attachment")
    assert served["X-Content-Type-Options"] == "nosniff"
    assert served["Content-Security-Policy"] == "default-src 'none'"
    assert served["Cache-Control"] == "private, no-store"


def test_the_services_answer_404_for_another_owners_objects(pair):
    _maria, peter, hers, _his, photo = pair
    asset = Asset.objects.get(pk=photo["asset_id"])
    for call in (
        lambda: services.get_trip(peter, hers.id),
        lambda: services.assets_page(peter, hers.id),
        lambda: services.add_assets(
            peter, hers.id, [Sent("x.jpg", m.fixture("landscape.jpg"))], idempotency_key="k"
        ),
        lambda: services.remove_asset(peter, hers.id, photo["asset_id"], idempotency_key="k"),
        lambda: services.open_private_file(peter, hers.id, asset.thumbnail_key),
        lambda: services.answer_request(peter, hers.id, "k", "f", lambda trip: None),
    ):
        with pytest.raises(ApiError) as caught:
            call()
        assert caught.value.status == 404
    # The list of a person is theirs alone: the other's trip is not in it.
    assert services.trips_of(peter).filter(pk=hers.id).exists() is False


def test_the_answer_to_a_foreign_trip_is_the_answer_to_a_missing_one(pair):
    """The answer never tells whether somebody else's trip exists."""
    _maria, peter, hers, _his, _photo = pair
    client = api(peter)
    absent = str(uuid.uuid4())
    foreign = client.get(f"/api/v1/trips/{hers.id}")
    missing = client.get(f"/api/v1/trips/{absent}")
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json() == NOT_FOUND
    foreign_assets = client.get(reverse("api_assets", args=[hers.id]))
    missing_assets = client.get(reverse("api_assets", args=[absent]))
    assert foreign_assets.json() == missing_assets.json() == NOT_FOUND


def test_the_list_of_a_person_names_their_trips_alone(pair):
    maria, peter, hers, his, _photo = pair
    assert [str(trip.id) for trip in services.trips_of(peter)] == [str(his.id)]
    assert [str(trip.id) for trip in services.trips_of(maria)] == [str(hers.id)]


# --- What the log carries -------------------------------------------------------------

# The stem of a key that says what it holds — the kind of text that must
# never be in a log line, whatever the log is about.
SECRET_KEY_TEXT = "deadbeef-0000-4000-8000-000000000001"


def records(caplog, name: str) -> list:
    return [record for record in caplog.records if record.name == name]


def test_a_file_that_cannot_be_opened_is_logged_by_the_kind_of_failure_alone(trip, caplog):
    """A key of the owner's own trip whose file is not on the disk: the
    service logs the class of the failure and nothing else — the key it was
    asked for is in nobody's log."""
    key_of = f"{trip.id}/original/{SECRET_KEY_TEXT}.jpg"
    client = api(trip.owner)
    with caplog.at_level(logging.WARNING, logger="travelbook"):
        response = client.get(f"/trips/{trip.id}/files/{key_of}")
    assert response.status_code == 404
    (record,) = records(caplog, "travelbook.trips.services")
    assert record.levelno == logging.WARNING
    assert record.getMessage() == "A private file could not be opened (FileNotFoundError)."
    assert key_of not in record.getMessage()
    assert "deadbeef" not in record.getMessage()
    for argument in record.args:
        assert "deadbeef" not in str(argument)


def test_a_file_that_cannot_be_removed_is_logged_by_the_kind_of_failure_alone(
    trip, private_media, caplog, monkeypatch
):
    """A photo removed, its file gone missing on the disk: the row says
    removed, the refusal of the disk is one class name in the log."""
    answer = services.add_assets(
        trip.owner,
        trip.id,
        [Sent("doomed.jpg", m.fixture("landscape.jpg"))],
        idempotency_key=str(uuid.uuid4()),
    )
    asset = Asset.objects.get(pk=answer.body["accepted"][0]["asset_id"])
    monkeypatch.setattr(
        LocalStorage, "delete", lambda self, key: (_ for _ in ()).throw(PermissionError())
    )
    with caplog.at_level(logging.WARNING, logger="travelbook"):
        services.remove_asset(trip.owner, trip.id, asset.id, idempotency_key=str(uuid.uuid4()))
    written = records(caplog, "travelbook.trips.services")
    assert len(written) == 3  # the original, the proxy and the thumbnail
    for record in written:
        assert record.getMessage() == "A stored file could not be removed (PermissionError)."
        assert "doomed" not in record.getMessage()
        for argument in record.args:
            assert "doomed" not in str(argument)
            assert str(asset.id) not in str(argument)


def test_a_photo_that_cannot_be_stored_is_logged_by_the_kind_of_failure_alone(
    trip, private_media, caplog, monkeypatch
):
    monkeypatch.setattr(
        LocalStorage, "save", lambda self, *args: (_ for _ in ()).throw(OSError("disk full"))
    )
    with caplog.at_level(logging.WARNING, logger="travelbook"):
        answer = services.add_assets(
            trip.owner,
            trip.id,
            [Sent("photo.jpg", m.fixture("landscape.jpg"))],
            idempotency_key=str(uuid.uuid4()),
        )
    assert answer.status == 200
    (record,) = records(caplog, "travelbook.trips.services")
    assert record.getMessage() == "A photo could not be stored (OSError)."
    assert "disk full" not in record.getMessage()
    assert "photo.jpg" not in record.getMessage()


def test_a_job_that_failed_names_its_row_and_never_its_message(trip, broker, handlers, caplog):
    """A refusal of the gateway is written for the person on the row; the log
    carries the id, the operation and the class of the failure — the sentence
    of the refusal, which may name a cap and its numbers, is the row's alone."""

    def refused(job):
        raise ApiError(
            "outcome_unknown",
            "The fate of the paid call is unknown; 0.00750000 USD stay charged.",
            504,
            {"model_call_id": "call-1"},
        )

    operation = handlers(refused)
    job = support.queued(trip, operation)
    with caplog.at_level(logging.ERROR, logger="travelbook"):
        tasks.run(str(job.pk))
    row = support.fresh(job)
    assert row.status == "failed" and row.retryable is False
    assert "0.00750000" in row.error  # the person reads the sentence on the row
    (record,) = records(caplog, "travelbook.jobs.runner")
    line = record.getMessage()
    assert str(job.pk) in line and operation in line
    assert "outcome_unknown" not in line
    assert "0.00750000" not in line
    assert "call-1" not in line
    assert record.exc_info is False  # an ApiError is named, not traced


def test_a_job_the_broker_lost_is_logged_by_the_kind_of_failure_alone(
    trip, broker, handlers, caplog, monkeypatch
):
    """The message of a queued job that cannot be handed over: the job stays
    queued for the reconciler, and the log names the class of the failure —
    never the address the broker library put in its message."""
    job = support.queued(trip, handlers(support.ok))

    def broken(args, kwargs=None, **options):
        raise ConnectionError("redis://:password@broker-host:6379/0 refused")

    monkeypatch.setattr(travelbook.celery_app.tasks[support.TASK], "apply_async", broken)
    with caplog.at_level(logging.WARNING, logger="travelbook"):
        handed = tasks.deliver(str(job.pk))
    assert handed is False
    assert broker == []  # no message of the test's broker: the delivery failed
    (record,) = records(caplog, "travelbook.jobs.tasks")
    assert (
        record.getMessage() == f"Job {job.pk} could not be handed to the broker (ConnectionError)."
    )
    assert "redis" not in record.getMessage()
    assert "password" not in record.getMessage()
    assert "broker-host" not in record.getMessage()
    row = support.fresh(job)
    assert row.status == "queued"  # the reconciler's case, nothing lost


def test_no_storage_key_reaches_the_payload_the_api_sends(trip, private_media):
    """The original and the proxy are never named in an answer: only the
    thumbnail is, under the owner-checked route of the page — a public media
    path does not exist."""
    answer = services.add_assets(
        trip.owner,
        trip.id,
        [Sent("landscape.jpg", m.fixture("landscape.jpg"))],
        idempotency_key=str(uuid.uuid4()),
    )
    (photo,) = answer.body["accepted"]
    asset = Asset.objects.get(pk=photo["asset_id"])
    for secret in (asset.original_key, asset.proxy_key):
        assert secret not in str(answer.body)
    assert photo["thumbnail_url"] == f"/trips/{trip.id}/files/{asset.thumbnail_key}"
    assert photo["thumbnail_url"].startswith("/trips/")
