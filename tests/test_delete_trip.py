"""The end of a trip (PR-30): ``DELETE /api/v1/trips/{id}`` — the tombstone,
the cancellation of its jobs, and the cleanup of its private files — and the
races of a deletion with what is still running.

The order is the contract's (spec/02: tombstone, cancel, cleanup): the trip
is tombstoned and is out of every answer — for its owner as well — its jobs
that have not ended are stopped (a queued one never runs, a running one is
fenced, its worker keeps nothing), and once the deletion is committed, its
files go, the photos' and whatever a collector of a later pull request
lists. What the ledger recorded stays. The trips of the same person and of
everybody else are untouched, and a second owner can delete and stop nothing
of the first.
"""

import logging
import threading
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.test import Client

from tests import test_jobs_support as support
from tests.tools import make_photos as m
from travelbook.core.storage import LocalStorage
from travelbook.gateway.models import BudgetLedger, ModelCall, Status
from travelbook.jobs import reconcile, runner, tasks
from travelbook.jobs import services as jobs
from travelbook.jobs.models import Job
from travelbook.jobs.models import Status as JobStatus
from travelbook.trips import cleanup, services
from travelbook.trips.models import ApiRequest, Asset, Trip

pytestmark = pytest.mark.django_db(transaction=True)

PHRASE = "a passphrase chosen for a test account"
User = get_user_model()
JSON = "application/json"

# The fixtures of the jobs tests, found in this module's namespace.
broker, frozen, handlers = support.broker, support.frozen, support.handlers

NOTHING = {"requeued": 0, "failed": 0, "resumed": 0, "resent": 0, "stale": 0}


@pytest.fixture
def cleanup_registry(monkeypatch):
    """The collectors a test registers are gone when the test ends."""
    before = dict(cleanup._collectors)
    yield cleanup
    cleanup._collectors.clear()
    cleanup._collectors.update(before)


def api(user=None) -> Client:
    client = Client(enforce_csrf_checks=True)
    if user is not None:
        client.force_login(user)
    return client


def token(client) -> str:
    assert client.get("/api/v1/trips").status_code in (200, 401)
    return client.cookies[settings.CSRF_COOKIE_NAME].value


def photo(user, trip, name="landscape.jpg") -> dict:
    answer = services.add_assets(
        user, trip.id, [_File(name, m.fixture(name))], idempotency_key=str(uuid.uuid4())
    )
    assert answer.status == 201
    return answer.body["accepted"][0]


class _File:
    def __init__(self, name, data):
        self.name, self.size, self._data = name, len(data), data

    def read(self, count=-1):
        return self._data if count < 0 else self._data[:count]


def stored(root):
    return sorted(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file())


def rules_limit():
    from travelbook.trips import rules

    return rules.TRIPS_PER_OWNER


# --- The deletion of one's own trip ---------------------------------------------------


def test_the_owner_deletes_the_trip_and_nothing_of_it_answers_anymore(trip, private_media):
    owner = trip.owner
    photo(owner, trip, "landscape.jpg")
    photo(owner, trip, "portrait.png")
    assert len(stored(private_media)) == 6  # two photos, three files each
    key_of = Asset.objects.filter(trip=trip).first().thumbnail_key
    client = api(owner)
    csrf = token(client)
    response = client.delete(
        f"/api/v1/trips/{trip.id}",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
    )
    assert response.status_code == 200
    body = response.json()
    assert body == {"trip_id": str(trip.id), "deleted": True, "jobs_canceled": 0}

    # The tombstone: out of every answer, for the owner as well.
    row = Trip.objects.get(pk=trip.id)
    assert (row.active, row.deleted_at is not None) == (False, True)
    assert client.get(f"/api/v1/trips/{trip.id}").status_code == 404
    assert client.get(f"/api/v1/trips/{trip.id}/assets").status_code == 404
    assert client.get(f"/api/v1/trips/{trip.id}/jobs").status_code == 404
    assert client.get(f"/trips/{trip.id}/").status_code == 404
    assert client.get(f"/trips/{trip.id}/files/{key_of}").status_code == 404

    # The photos went with the deletion: their rows are taken away, and their
    # files were taken from the storage at the commit.
    assert Asset.objects.filter(trip=trip).count() == 0
    assert stored(private_media) == []


def test_a_deleted_trip_does_not_count_at_the_quota_of_its_owner(trip):
    owner = trip.owner
    for _ in range(rules_limit() - 1):
        services.create_trip(owner, language="en", consent=True)
    assert Trip.objects.filter(owner=owner, active=True).count() == rules_limit()
    services.delete_trip(owner, trip.id, idempotency_key=str(uuid.uuid4()))
    # The tombstone does not count: the place it held is free at once.
    fresh = services.create_trip(owner, language="en", consent=True)
    assert Trip.objects.filter(owner=owner, active=True).count() == rules_limit()
    assert fresh.active is True


def test_the_deletion_needs_the_token_and_the_key_of_a_change(trip):
    owner = trip.owner
    client = api(owner)
    assert (
        client.delete(f"/api/v1/trips/{trip.id}", HTTP_X_CSRFTOKEN=token(client)).status_code == 400
    )
    without_token = Client(enforce_csrf_checks=True)
    without_token.force_login(owner)
    assert (
        without_token.delete(
            f"/api/v1/trips/{trip.id}", HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4())
        ).status_code
        == 403
    )
    assert Trip.objects.get(pk=trip.id).active is True


def test_the_deletion_is_answered_once_and_its_replay_reads_the_kept_answer(trip):
    """A deletion's answer is kept like any change's, and sent again under the
    same key and the same content it is answered with what was kept (spec/02:
    a replay returns the prior result) — the trip is gone, so the kept answer
    is what the owner reads. Under another key there is no answer to replay:
    the one 404 that says nothing."""
    owner = trip.owner
    client = api(owner)
    csrf = token(client)
    first = client.delete(
        f"/api/v1/trips/{trip.id}",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_IDEMPOTENCY_KEY="the-only-deletion",
    )
    assert first.status_code == 200
    again = client.delete(
        f"/api/v1/trips/{trip.id}",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_IDEMPOTENCY_KEY="the-only-deletion",
    )
    other_key = client.delete(
        f"/api/v1/trips/{trip.id}",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
    )
    assert again.status_code == 200
    assert again.json() == first.json()
    assert other_key.status_code == 404
    assert other_key.json() == {
        "code": "not_found",
        "message": "Not found.",
        "details": None,
        "retryable": False,
    }


# --- The jobs of the trip are stopped ------------------------------------------------------


def test_the_deletion_stops_the_jobs_of_the_trip_whatever_their_state(
    trip, broker, frozen, handlers
):
    owner = trip.owner
    queued_job = support.queued(trip, handlers(support.ok))
    paused_job = support.queued(trip, handlers(support.ok))
    jobs.pause(trip, paused_job.pk, "The budget has no room for this call.")
    waiting = support.queued(trip, handlers(support.boom))
    tasks.run(str(waiting.pk))  # fails once, waits for another attempt
    assert support.fresh(waiting).status == "failed"

    answer = services.delete_trip(owner, trip.id, idempotency_key=str(uuid.uuid4()))
    assert answer.body["jobs_canceled"] == 3
    for job in (queued_job, paused_job, waiting):
        assert support.fresh(job).status == "canceled"
    # A message that was already on its way delivers nothing: the worker
    # claims nothing of a deleted trip.
    assert broker
    for job_id in broker:
        assert tasks.run(job_id) is None
    assert reconcile.reconcile(now=frozen.at) == NOTHING


def test_a_running_job_is_fenced_by_the_deletion_and_keeps_nothing(
    trip, private_media, broker, handlers
):
    """The stop/deletion race: the worker is in the middle of its handler
    when the owner deletes the trip. The deletion does not wait for it — the
    worker is fenced: it can keep nothing, finish nothing, and the trip stays
    deleted whatever the handler does afterwards."""
    started = threading.Event()
    release = threading.Event()

    def mid_run(job):
        started.set()
        release.wait(timeout=30)
        # What the fence says to a worker that lost its job: the checkpoint
        # is refused, and the conflict stops the handler.
        jobs.checkpoint(job, {"partial": "what the paid call gave"})

    operation = handlers(mid_run)
    job = support.queued(trip, operation)
    worker = support.in_background(lambda: tasks.run(str(job.pk)))
    assert started.wait(timeout=30)
    assert support.fresh(job).status == "running"

    answer = services.delete_trip(trip.owner, trip.id, idempotency_key=str(uuid.uuid4()))
    assert answer.body["jobs_canceled"] == 1
    canceled = support.fresh(job)
    assert canceled.status == "canceled" and canceled.result == {}

    release.set()
    worker.join(60)
    assert not worker.is_alive()
    assert worker.outcome == runner.FENCED
    # Nothing was kept, nothing was retried, and the trip stays deleted.
    assert support.fresh(job).status == "canceled"
    assert support.fresh(job).result == {}
    assert Trip.objects.get(pk=trip.pk).active is False
    assert stored(private_media) == []


# --- The deletion and an upload race ------------------------------------------------------


def test_an_upload_that_runs_after_the_deletion_stores_nothing_and_leaves_no_file(
    trip, private_media
):
    """An upload that reaches the trip after the deletion finds it gone: 404,
    no row, no file — the request leaves nothing behind to clean up. (The
    other order — the upload commits, then the deletion takes its files — is
    the first test of this module.)"""
    arrived = threading.Event()
    proceed = threading.Event()

    def late_upload():
        arrived.set()
        proceed.wait(timeout=30)
        try:
            return services.add_assets(
                trip.owner,
                trip.id,
                [_File("late.jpg", m.fixture("landscape.jpg"))],
                idempotency_key=str(uuid.uuid4()),
            )
        except Exception as error:
            return error

    worker = support.in_background(late_upload)
    assert arrived.wait(timeout=30)
    services.delete_trip(trip.owner, trip.id, idempotency_key=str(uuid.uuid4()))
    proceed.set()
    worker.join(60)
    assert not worker.is_alive()
    outcome = worker.outcome
    assert isinstance(outcome, services.ApiError) and outcome.status == 404
    assert Trip.objects.get(pk=trip.pk).active is False
    assert Asset.objects.count() == 0
    assert stored(private_media) == []


def test_a_file_a_handler_writes_after_the_collection_is_removed(
    trip, private_media, broker, handlers
):
    """The rows are fenced, files are not: a handler runs outside any
    transaction, and a file it writes after the deletion collected its keys is
    in no list. The rule the ADR states for handlers: write, then commit
    through ``revision_in_force``, and remove the file when the commit is
    refused. A handler that follows it leaves nothing behind — the tombstone
    makes whatever it wrote unreachable, and the sweep of part two will find
    nothing of the kind."""
    storage = LocalStorage(private_media)
    started = threading.Event()
    release = threading.Event()
    state: dict = {}

    def mid_run(job):
        started.set()
        release.wait(timeout=30)
        # The deletion has committed by now; its collection never saw this
        # file, and its sweep has run. The handler commits its records first —
        # and removes the file when the commit is refused.
        state["key"] = storage.save(job.trip_id, "derivative", b"a handler's file", "jpg")
        try:
            services.revision_in_force(job.trip, expected_revision=job.revision)
        except services.ApiError:
            storage.delete(state["key"])
            raise

    operation = handlers(mid_run)
    job = support.queued(trip, operation)
    worker = support.in_background(lambda: tasks.run(str(job.pk)))
    assert started.wait(timeout=30)
    answer = services.delete_trip(trip.owner, trip.id, idempotency_key=str(uuid.uuid4()))
    assert answer.body["jobs_canceled"] == 1
    release.set()
    worker.join(60)
    assert not worker.is_alive()
    assert worker.outcome == runner.FENCED
    assert Trip.objects.get(pk=trip.pk).active is False
    assert stored(private_media) == []


def test_an_upload_inside_its_transaction_makes_the_deletion_wait_and_is_swept(
    trip, private_media
):
    """The other order of the race: the upload holds the trip's row inside its
    transaction, so the deletion waits on the lock and collects only after the
    upload committed. The late photo's rows and its files are swept with the
    rest — whatever arrived first, nothing of the trip is left."""
    locked = threading.Event()
    proceed = threading.Event()

    def uploading():
        with transaction.atomic():
            Trip.objects.select_for_update().get(pk=trip.pk)  # the upload holds the lock
            locked.set()
            proceed.wait(timeout=30)
            return services.add_assets(
                trip.owner,
                trip.id,
                [_File("late.jpg", m.fixture("landscape.jpg"))],
                idempotency_key=str(uuid.uuid4()),
            )

    worker = support.in_background(uploading)
    assert locked.wait(timeout=30)
    deleter = support.in_background(
        lambda: services.delete_trip(trip.owner, trip.id, idempotency_key=str(uuid.uuid4()))
    )
    proceed.set()
    worker.join(60)
    deleter.join(60)
    assert not worker.is_alive() and not deleter.is_alive()
    answer = worker.outcome
    deletion = deleter.outcome
    assert isinstance(answer, services.Answer) and answer.status == 201
    assert isinstance(deletion, services.Answer) and deletion.status == 200
    assert Trip.objects.get(pk=trip.pk).active is False
    assert Asset.objects.count() == 0
    assert stored(private_media) == []


# --- What the ledger recorded stays -------------------------------------------------------


def test_the_ledger_keeps_what_the_trip_spent(trip, frozen):
    moment = frozen.at
    job = Job.objects.create(
        trip=trip,
        revision=1,
        operation="l5_review",
        input_hash="a" * 64,
        max_attempts=3,
        status="succeeded",
        attempts=1,
        started_at=moment,
        finished_at=moment,
    )
    call = ModelCall.objects.create(
        job=job,
        operation="l5_review",
        attempt=1,
        model="deepseek:v4@flash",
        request_fingerprint="b" * 64,
        prompt_version="c" * 64,
        config_version="synthetic-test-snapshot-1",
        estimated_cost_usd=Decimal("0.01000000"),
        actual_cost_usd=Decimal("0.00800000"),
        status=Status.SUCCEEDED,
        reserved_at=moment,
        settled_at=moment,
    )
    ledger = BudgetLedger.objects.create(
        pk=1, singleton=1, spent_usd=Decimal("0.00800000"), paid_attempts=1, logical_calls=1
    )

    services.delete_trip(trip.owner, trip.id, idempotency_key=str(uuid.uuid4()))

    kept = BudgetLedger.objects.get(pk=1)
    assert kept.spent_usd == ledger.spent_usd
    assert kept.paid_attempts == ledger.paid_attempts
    assert kept.logical_calls == ledger.logical_calls
    # The rows of the trip's calls leave only with the trip they were made
    # for, and the tombstone is not that: they stay, with the money they
    # settled at.
    assert ModelCall.objects.get(pk=call.pk).actual_cost_usd == Decimal("0.00800000")
    assert Job.objects.filter(pk=job.pk).exists()


# --- The deletion keeps no story content ---------------------------------------------------


def test_the_deletion_blanks_the_jobs_takes_the_answers_and_the_photos_and_the_name(
    trip, private_media, frozen
):
    """The specification asks for nothing of a deleted trip (spec/06: what the
    cleanup removes holds the story content as well). What remains is asserted
    by table and column: every job of the trip keeps neither what it was asked
    nor what its attempts kept — the checkpoint of a paid call included; the
    answers of its requests are gone, the tombstone's own kept answer alone
    stays; the photo rows are gone and the tombstone carries no name. The rows
    of the calls and the ledger stay, with the money they settled at."""
    owner = trip.owner
    moment = frozen.at
    photo(owner, trip)  # one photo: its rows, its three files, one kept answer

    checkpointed = Job.objects.create(
        trip=trip,
        revision=trip.current_revision,
        operation="l5_review",
        input_hash="1" * 64,
        max_attempts=3,
        status=JobStatus.RUNNING,
        attempts=1,
        lease_owner="worker-one",
        lease_expires_at=moment + timedelta(seconds=60),
        payload={"asked": "the request, as the job was made for it"},
    )
    jobs.checkpoint(checkpointed, {"partial": "what the paid call gave"})
    succeeded = Job.objects.create(
        trip=trip,
        revision=trip.current_revision,
        operation="l1",
        input_hash="2" * 64,
        max_attempts=3,
        status=JobStatus.SUCCEEDED,
        attempts=1,
        payload={"asked": "for a description of one photo"},
        result={"answer": "the story the job kept"},
        started_at=moment,
        finished_at=moment,
    )
    call = ModelCall.objects.create(
        job=succeeded,
        operation="l1",
        attempt=1,
        model="deepseek:v4@flash",
        request_fingerprint="b" * 64,
        prompt_version="c" * 64,
        config_version="synthetic-test-snapshot-1",
        estimated_cost_usd=Decimal("0.01000000"),
        actual_cost_usd=Decimal("0.00800000"),
        status=Status.SUCCEEDED,
        reserved_at=moment,
        settled_at=moment,
    )
    ledger = BudgetLedger.objects.create(
        pk=1, singleton=1, spent_usd=Decimal("0.00800000"), paid_attempts=1, logical_calls=1
    )

    answer = services.delete_trip(owner, trip.id, idempotency_key=str(uuid.uuid4()))
    assert answer.status == 200

    row = Trip.objects.get(pk=trip.id)
    assert (row.active, row.deleted_at is not None) == (False, True)
    assert row.name == ""
    for job in (checkpointed, succeeded):
        kept = Job.objects.get(pk=job.pk)
        assert kept.payload == {} and kept.result == {}
    assert Asset.objects.filter(trip=trip).count() == 0
    answers = ApiRequest.objects.filter(trip=trip)
    assert answers.count() == 1  # the deletion's own kept answer alone
    assert answers.get().status == 200
    assert stored(private_media) == []
    assert ModelCall.objects.get(pk=call.pk).actual_cost_usd == Decimal("0.00800000")
    kept_ledger = BudgetLedger.objects.get(pk=1)
    assert (kept_ledger.spent_usd, kept_ledger.paid_attempts) == (Decimal("0.00800000"), 1)


# --- The others are untouched --------------------------------------------------------------


def test_the_trips_of_the_person_and_of_everybody_else_are_untouched(trip, private_media):
    owner = trip.owner
    photo(owner, trip)
    other_trip = services.create_trip(owner, language="en", consent=True)
    kept_photo = photo(owner, other_trip, "portrait.png")
    stranger = User.objects.create_user("stranger", password=PHRASE)
    strangers_trip = services.create_trip(stranger, language="en", consent=True)
    strangers_photo = photo(stranger, strangers_trip)

    services.delete_trip(owner, trip.id, idempotency_key=str(uuid.uuid4()))

    assert [str(item.id) for item in services.trips_of(owner)] == [str(other_trip.id)]
    assert (
        services.assets_page(owner, other_trip.id)["assets"][0]["asset_id"]
        == kept_photo["asset_id"]
    )
    assert Trip.objects.get(pk=strangers_trip.pk).active is True
    assert (
        services.assets_page(stranger, strangers_trip.id)["assets"][0]["asset_id"]
        == (strangers_photo["asset_id"])
    )
    assert len(stored(private_media)) == 6  # the two surviving trips' photos


def test_a_second_owner_cannot_delete_or_stop_anything_of_the_first(trip, broker, handlers):
    peter = User.objects.create_user("peter", password=PHRASE)
    job = support.queued(trip, handlers(support.ok))
    client = api(peter)
    csrf = token(client)
    response = client.delete(
        f"/api/v1/trips/{trip.id}",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
    )
    assert response.status_code == 404
    assert Trip.objects.get(pk=trip.pk).active is True
    assert support.fresh(job).status == "queued"


# --- The one extension point of the cleanup ------------------------------------------------


def test_a_collector_of_a_later_pull_request_lists_its_files_too(
    trip, private_media, cleanup_registry
):
    """PR-20's art and PR-29's proof PDF do not exist yet. The one extension
    point they will fill is a collector: registered under a name, it lists
    the keys of the trip it owns, and the purge takes them with the photos."""
    owner = trip.owner
    photo(owner, trip)
    storage = LocalStorage(private_media)
    proof = storage.save(trip.id, "pdf", b"%PDF-1.7 proof", "pdf")
    cleanup_registry.register_files_of("publication", lambda trip_id: [proof])

    answer = services.delete_trip(owner, trip.id, idempotency_key=str(uuid.uuid4()))
    assert answer.status == 200
    assert stored(private_media) == []  # the photos' three files and the proof


def test_a_file_no_collector_listed_is_taken_from_the_namespace(trip, private_media):
    """(PR-30, second round) The collectors of the later pull requests can
    forget a file, and a module can keep one without registering at all. The
    deletion therefore does not trust the lists alone: after the listed keys
    are taken, whatever else lies under the trip's namespace — the structure
    every key has — goes with them. Nothing of the trip is left to wait for
    part two."""
    owner = trip.owner
    photo(owner, trip)
    storage = LocalStorage(private_media)
    stray = storage.save(trip.id, "derivative", b"a file no row and no collector names", "jpg")
    assert stray in stored(private_media) and len(stored(private_media)) == 4

    answer = services.delete_trip(owner, trip.id, idempotency_key=str(uuid.uuid4()))
    assert answer.status == 200
    assert stored(private_media) == []


def test_a_collector_that_answers_badly_is_named_in_the_log_and_stops_nothing(
    trip, private_media, cleanup_registry, caplog
):
    """A collector that raises, or answers with a key of another trip, no
    longer aborts the deletion — that left the person a 500 marked retryable
    and the trip undeleted for a mistake of another module. One ERROR line
    names the collector, the deletion goes on, and whatever the failed
    collector kept under this trip's namespace is taken by the sweep. The
    file of another trip is not touched."""
    owner = trip.owner
    photo(owner, trip)
    stranger_trip = services.create_trip(
        User.objects.create_user("stranger", password=PHRASE), language="en", consent=True
    )
    stranger_storage = LocalStorage(private_media)
    foreign = stranger_storage.save(stranger_trip.id, "pdf", b"%PDF-1.7 proof", "pdf")

    def broken(trip_id):
        raise RuntimeError("the collector of the proof blew up")

    cleanup_registry.register_files_of("publication", broken)
    with caplog.at_level(logging.ERROR, logger="travelbook.trips.cleanup"):
        answer = services.delete_trip(owner, trip.id, idempotency_key=str(uuid.uuid4()))

    assert answer.status == 200
    assert Trip.objects.get(pk=trip.pk).active is False
    assert "publication" in caplog.text and "RuntimeError" in caplog.text
    assert stored(private_media) == [foreign]  # the stranger's proof: not this trip's namespace
    assert stranger_storage.exists(foreign)


def test_one_name_has_one_collector(cleanup_registry):
    def collector(trip_id):
        return []

    cleanup_registry.register_files_of("publication", collector)
    with pytest.raises(ValueError):
        cleanup_registry.register_files_of("publication", lambda trip_id: [])
    cleanup_registry.register_files_of("publication", collector)  # the same again: fine
    assert cleanup.collectors() == ("publication",)


# --- What a purge that cannot finish leaves behind ---------------------------------------


def test_what_the_storage_refuses_to_remove_is_counted_in_one_line(trip, private_media, caplog):
    """A storage that refuses a delete: the take-away goes on — the tombstone
    makes what stays unreachable — and ONE summary line names how many files
    are left. What is left is not lost: the keys of the trip's files are in
    its rows, and the next pass takes them (the purge is idempotent, an
    absent file is no error)."""

    class OnceRefusing(LocalStorage):
        """A backend that refuses the first removal it is asked for."""

        def __init__(self, root):
            super().__init__(root)
            self.refused = 0

        def delete(self, key):
            if self.refused == 0:
                self.refused = 1
                raise OSError("the disk refused once")
            super().delete(key)

    owner = trip.owner
    photo(owner, trip)
    keys = cleanup.files_of(trip.id)
    assert len(keys) == 3
    storage = OnceRefusing(private_media)

    with caplog.at_level(logging.WARNING, logger="travelbook.trips.cleanup"):
        cleanup.take_down(storage, trip.id, keys)
    first = caplog.records
    summaries = [record.getMessage() for record in first if "left" in record.getMessage()]
    assert len(summaries) == 1  # ONE summary line, whatever the per-file warnings
    assert "1 file(s)" in summaries[0]
    assert storage.exists(keys[0])  # the refused file is the one that stayed

    caplog.records.clear()
    with caplog.at_level(logging.WARNING, logger="travelbook.trips.cleanup"):
        cleanup.take_down(storage, trip.id, keys)  # the next pass
    assert caplog.records == []  # nothing refused, nothing left, nothing logged
    assert stored(private_media) == []
