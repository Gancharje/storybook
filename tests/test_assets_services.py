"""Photos of a trip through the services (``travelbook.trips.services``).

The services are where ownership, the limits and the transaction are, so they
are where these are tested: a photo is added by its owner alone, the limits of
a trip hold under two requests at once, a request sent again is one request,
and what was stored is what was sent. Every picture is drawn by
``tests/tools/make_photos.py``; the storage is a temporary directory.
"""

import contextlib
import hashlib
import io
import json
import logging
import threading
import time
import uuid
from datetime import timedelta
from pathlib import Path
from urllib.parse import quote

import psycopg
import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from tests import process
from tests.tools import make_photos as m
from travelbook.core import refs
from travelbook.core.errors import ApiError
from travelbook.core.refs import Ref, Verdict
from travelbook.core.storage import LocalStorage, new_key, parse_key
from travelbook.trips import services
from travelbook.trips.limits import as_json, current
from travelbook.trips.models import (
    PHASE_MOVES,
    ApiRequest,
    Asset,
    AssetFormat,
    AssetStatus,
    Revision,
    Trip,
)
from travelbook.trips.refs import asset as asset_resolver
from travelbook.trips.refs import asset_ref
from travelbook.trips.rules import UPLOAD_BATCH_MAX_FILES

pytestmark = pytest.mark.django_db

PHRASE = "a passphrase chosen for a test account"
User = get_user_model()
MIB = 1_048_576


class Upload:
    """An uploaded file as the service reads it: a name, a size and bytes. The
    name is whatever the client sent — a page or an endpoint hands it on."""

    def __init__(self, name, data, content_type="application/octet-stream"):
        self.name = name
        self.size = len(data)
        self.content_type = content_type
        self.reads = []
        self._data = data

    def read(self, count=-1):
        self.reads.append(count)
        return self._data if count < 0 else self._data[:count]


def picture(name) -> bytes:
    return m.fixture(name)


def upload(name, data=None) -> Upload:
    return Upload(name, picture(name) if data is None else data)


def key() -> str:
    return str(uuid.uuid4())


def add(user, trip, *files, expected=None, idempotency_key=None) -> services.Answer:
    return services.add_assets(
        user,
        trip.id,
        files,
        idempotency_key=idempotency_key or key(),
        expected_revision=expected,
    )


def remove(user, trip, asset_id, *, expected=None, idempotency_key=None) -> services.Answer:
    return services.remove_asset(
        user,
        trip.id,
        asset_id,
        idempotency_key=idempotency_key or key(),
        expected_revision=expected,
    )


def refused(function, *args, **kwargs) -> ApiError:
    with pytest.raises(ApiError) as caught:
        function(*args, **kwargs)
    return caught.value


def stored(root: Path) -> list[str]:
    """Every file below the storage root, as its key."""
    return sorted(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file())


def read(root: Path, key_of: str) -> bytes:
    with LocalStorage(root).open(key_of) as handle:
        return handle.read()


def opened(data: bytes) -> Image.Image:
    with Image.open(io.BytesIO(data)) as picture:
        picture.load()
        return picture


def many(count: int, start=1) -> list[Upload]:
    return [Upload(*m.photo(number)) for number in range(start, start + count)]


def in_batches(user, trip, files, size=UPLOAD_BATCH_MAX_FILES) -> list[services.Answer]:
    return [add(user, trip, *files[start : start + size]) for start in range(0, len(files), size)]


# --- One photo ----------------------------------------------------------------------


def test_one_photo_is_added_with_its_three_files_and_its_next_revision(trip, private_media):
    maria = trip.owner
    data = picture("landscape.jpg")

    answer = add(maria, trip, upload("landscape.jpg"))

    assert (answer.status, answer.replayed) == (201, False)
    assert set(answer.body) == {"trip_id", "revision", "accepted", "rejected", "progress"}
    assert answer.body["trip_id"] == str(trip.id) and answer.body["revision"] == 2
    assert answer.body["rejected"] == []
    (sent,) = answer.body["accepted"]
    asset = Asset.objects.get()
    assert sent == services.asset_payload(asset)
    assert sent["asset_id"] == str(asset.id) and sent["ref"] == f"asset:{asset.id}"
    assert (sent["name"], sent["format"], sent["status"]) == ("landscape.jpg", "jpeg", "ready")
    assert (sent["width"], sent["height"], sent["byte_size"]) == (960, 640, len(data))
    assert sent["created_at"].endswith("Z")
    assert sent["content_hash"] == hashlib.sha256(data).hexdigest() == asset.content_hash
    # The thumbnail is named for the page; the original and the proxy are not.
    assert sent["thumbnail_url"] == reverse("trip_file", args=[trip.id, asset.thumbnail_key])
    assert sent["thumbnail_url"] == services.file_url(trip.id, asset.thumbnail_key)
    written = json.dumps(answer.body)
    assert asset.original_key not in written and asset.proxy_key not in written

    assert (asset.trip, asset.revision, asset.ordinal, asset.active) == (
        trip,
        trip.revisions.get(number=2),
        1,
        True,
    )
    assert (asset.status, asset.format) == (AssetStatus.READY, AssetFormat.JPEG)
    assert asset.removed_at is None and asset.created_at is not None
    for field, category in (
        ("original_key", "original"),
        ("proxy_key", "proxy"),
        ("thumbnail_key", "thumbnail"),
    ):
        assert parse_key(getattr(asset, field))[1] == category

    # Three files, under the trip, with keys the server made.
    mine = [asset.original_key, asset.proxy_key, asset.thumbnail_key]
    assert stored(private_media) == sorted(mine)
    assert all(name.startswith(f"{trip.id}/") for name in mine)

    # The trip moved on: a revision written for the change, in the limits of now.
    trip.refresh_from_db()
    assert (trip.current_revision, trip.phase, trip.stage_status) == (2, "draft", "ok")
    assert trip.revisions.get(number=2).reason == Revision.Reason.ASSETS_ADDED
    assert trip.revisions.get(number=2).limits == as_json(current())
    assert trip.revisions.get(number=1).reason == Revision.Reason.CREATED
    assert ApiRequest.objects.count() == 1


def test_the_original_is_what_was_sent_byte_for_byte_and_its_checksum_names_it(trip, private_media):
    maria = trip.owner
    data = picture("with_exif.jpg")
    add(maria, trip, upload("with_exif.jpg"))
    asset = Asset.objects.get()

    assert read(private_media, asset.original_key) == data
    assert hashlib.sha256(data).hexdigest() == asset.content_hash

    # Reached as the owner alone reaches it, with the type its suffix says.
    mine = services.open_private_file(maria, trip.id, asset.original_key)
    with mine.handle:
        assert mine.handle.read() == data
    assert mine.name == f"{parse_key(asset.original_key)[2]}.jpg"
    assert mine.content_type == "image/jpeg"
    peter = User.objects.create_user("peter", password=PHRASE)
    assert refused(services.open_private_file, peter, trip.id, asset.original_key).status == 404
    assert refused(services.open_private_file, None, trip.id, asset.original_key).status == 401


@pytest.mark.parametrize(
    ("name", "format", "suffix", "size"),
    [
        ("landscape.jpg", "jpeg", "jpg", (960, 640)),
        ("portrait.png", "png", "png", (600, 900)),
        ("alpha.webp", "webp", "webp", (320, 240)),
        ("multi_picture.jpg", "jpeg", "jpg", (320, 240)),
        ("tiny.png", "png", "png", (1, 1)),
    ],
)
def test_a_photo_comes_in_any_of_the_three_forms_and_is_kept_in_its_own(
    trip, private_media, name, format, suffix, size
):
    add(trip.owner, trip, upload(name))
    asset = Asset.objects.get()
    assert (asset.format, asset.width, asset.height) == (format, *size)
    assert asset.original_key.endswith(f".{suffix}")
    assert asset.proxy_key.endswith(".jpg") and asset.thumbnail_key.endswith(".jpg")
    proxy = opened(read(private_media, asset.proxy_key))
    assert (proxy.format, proxy.size) == ("JPEG", size)


def test_a_photo_is_judged_by_what_it_holds_not_by_what_it_is_called(trip):
    add(trip.owner, trip, Upload("scan.png", picture("landscape.jpg"), content_type="image/png"))
    asset = Asset.objects.get()
    assert (asset.format, asset.name) == ("jpeg", "scan.png")
    assert asset.original_key.endswith(".jpg")


@pytest.mark.parametrize("name", ["rotated.jpg", "rotated.png", "rotated.webp"])
def test_a_photo_taken_upright_is_stored_on_its_side_and_served_upright(trip, private_media, name):
    add(trip.owner, trip, upload(name))
    asset = Asset.objects.get()
    # What is stored is what was sent: on its side, with its metadata.
    assert read(private_media, asset.original_key) == picture(name)
    assert opened(picture(name)).size == (960, 640)
    # What is said of it, and what was made from it: upright.
    assert (asset.width, asset.height) == (640, 960)
    proxy = opened(read(private_media, asset.proxy_key))
    assert proxy.size == (640, 960)
    assert opened(read(private_media, asset.thumbnail_key)).size == (213, 320)
    # The red block, at the top left as stored, is at the top right as taken;
    # the blue one, at the bottom left, is at the top left.
    colours = proxy.convert("RGB")
    assert colours.getpixel((620, 30))[0] > 150 and colours.getpixel((620, 30))[1] < 90
    assert colours.getpixel((20, 30))[2] > 150


def test_the_answers_progress_says_how_far_the_trip_is(trip):
    answer = add(trip.owner, trip, upload("landscape.jpg"), upload("portrait.png"))
    assert answer.body["progress"] == {
        "active": 2,
        "ready": 2,
        "pending": 0,
        "max_photos": 200,
        "bytes": len(picture("landscape.jpg")) + len(picture("portrait.png")),
        "max_bytes": 200 * 20 * MIB,
        "max_image_bytes": 20 * MIB,
    }


# --- 1, 18 and 200 photos -----------------------------------------------------------


def test_eighteen_photos_arrive_in_batches_and_stand_in_the_order_they_came(trip, private_media):
    files = many(18)
    answers = in_batches(trip.owner, trip, files, size=6)

    assert [answer.status for answer in answers] == [201, 201, 201]
    assert [len(answer.body["accepted"]) for answer in answers] == [6, 6, 6]
    ready = list(services.assets_ready(trip))
    assert [asset.name for asset in ready] == [file.name for file in files]
    assert [asset.ordinal for asset in ready] == list(range(1, 19))
    assert [asset.revision.number for asset in ready] == [2] * 6 + [3] * 6 + [4] * 6
    trip.refresh_from_db()
    assert trip.current_revision == 4
    assert len(stored(private_media)) == 18 * 3
    assert [str(asset.id) for asset in ready] == [
        item["asset_id"] for answer in answers for item in answer.body["accepted"]
    ]


def test_two_hundred_photos_are_taken_and_the_two_hundred_and_first_is_refused(trip, private_media):
    in_batches(trip.owner, trip, many(200))
    assert services.assets_ready(trip).count() == 200
    trip.refresh_from_db()
    assert trip.current_revision == 21

    (one_more,) = many(1, start=201)
    answer = add(trip.owner, trip, one_more)

    assert (answer.status, answer.replayed) == (200, False)
    assert answer.body["accepted"] == [] and answer.body["revision"] == 21
    (refusal,) = answer.body["rejected"]
    assert refusal == {
        "name": "photo-201.jpg",
        "code": "photo_limit",
        "message": "This trip already has its 200 photos. Remove one to add another.",
        "details": None,
        "retryable": False,
    }
    assert answer.body["progress"]["active"] == 200
    assert Asset.objects.count() == 200 and len(stored(private_media)) == 600
    # Nothing was written for a request that added nothing.
    trip.refresh_from_db()
    assert trip.current_revision == 21 and Revision.objects.count() == 21

    # One removed makes room for one.
    first = services.assets_ready(trip).first()
    remove(trip.owner, trip, first.id)
    assert add(trip.owner, trip, one_more).status == 201
    assert services.assets_ready(trip).count() == 200
    assert services.assets_ready(trip).get(name="photo-201.jpg").ordinal == 201


def test_a_batch_is_cut_at_the_photo_limit_and_the_rest_of_it_is_taken():
    # A revision keeps the limits in force when it is made, so the small limit
    # holds for the trip as long as the setting says so.
    with override_settings(MAX_PHOTOS=3):
        maria = User.objects.create_user("maria", password=PHRASE)
        small = services.create_trip(maria, language="en", consent=True)
        assert add(maria, small, *many(2)).status == 201
        answer = add(maria, small, *many(4, start=3))
    assert (answer.status, len(answer.body["accepted"]), len(answer.body["rejected"])) == (
        201,
        1,
        3,
    )
    assert {item["code"] for item in answer.body["rejected"]} == {"photo_limit"}
    names = [asset.name for asset in services.assets_ready(small)]
    assert names == ["photo-001.jpg", "photo-002.jpg", "photo-003.jpg"]
    assert answer.body["progress"]["max_photos"] == 3


def test_a_batch_of_more_than_ten_files_is_refused_whole(trip):
    files = many(UPLOAD_BATCH_MAX_FILES + 1)
    error = refused(add, trip.owner, trip, *files)
    assert (error.status, error.code, error.message) == (400, "invalid", services.LIMIT_MESSAGE)
    assert [file.reads for file in files] == [[]] * len(files)
    assert Asset.objects.count() == 0


def test_nothing_is_sent(trip):
    error = refused(services.add_assets, trip.owner, trip.id, [], idempotency_key=key())
    assert (error.status, error.code, error.message) == (400, "invalid", services.NO_FILES_MESSAGE)


def test_the_limit_is_that_of_the_revision_the_trip_is_in():
    maria = User.objects.create_user("maria", password=PHRASE)
    before = services.create_trip(maria, language="en", consent=True)
    with override_settings(MAX_PHOTOS=2):
        during = services.create_trip(maria, language="en", consent=True)
        # A trip that exists keeps the limits of its revision.
        assert len(add(maria, before, *many(3)).body["accepted"]) == 3
        answer = add(maria, during, *many(3, start=10))
    assert [len(answer.body["accepted"]), len(answer.body["rejected"])] == [2, 1]
    assert answer.body["rejected"][0]["code"] == "photo_limit"
    assert (services.limits_of(before).max_photos, services.limits_of(during).max_photos) == (
        200,
        2,
    )


def test_the_storage_quota_bounds_the_bytes_of_a_trip():
    first, second, third = (m.photo(number)[1] for number in (1, 2, 3))
    quota = len(first) + len(second) - 1
    with override_settings(MAX_PROJECT_BYTES=quota):
        maria = User.objects.create_user("maria", password=PHRASE)
        trip = services.create_trip(maria, language="en", consent=True)
        answer = add(maria, trip, Upload("one.jpg", first), Upload("two.jpg", second))
        assert (answer.status, [item["name"] for item in answer.body["accepted"]]) == (
            201,
            ["one.jpg"],
        )
        (refusal,) = answer.body["rejected"]
        assert (refusal["name"], refusal["code"]) == ("two.jpg", "byte_quota")
        assert refusal["message"] == (
            f"This file would exceed the storage of this trip ({services._size(quota)} in all)."
        )
        assert answer.body["progress"]["bytes"] == len(first)
        assert answer.body["progress"]["max_bytes"] == quota
        # A photo that still fits is taken, and another after it is not.
        fits = len(third) <= quota - len(first)
        later = add(maria, trip, Upload("three.jpg", third))
        assert (later.status, len(later.body["accepted"])) == (
            201 if fits else 200,
            1 if fits else 0,
        )
        # What is taken out frees its room.
        for asset in list(services.assets_ready(trip)):
            remove(maria, trip, asset.id)
        assert add(maria, trip, Upload("two.jpg", second)).status == 201


def test_the_quota_by_default_is_what_the_two_caps_already_allow():
    assert settings.MAX_PROJECT_BYTES == 200 * 20 * MIB


def test_the_quota_is_checked_inside_the_transaction():
    """The bytes of the trip are counted under the lock, with what the other
    requests added: not from a number read before the lock."""
    with override_settings(MAX_PROJECT_BYTES=5000):
        maria = User.objects.create_user("maria", password=PHRASE)
        trip = services.create_trip(maria, language="en", consent=True)
        size = len(m.photo(30)[1])
        assert size < 2500
        answer = add(maria, trip, *[Upload(*m.photo(number)) for number in range(30, 40)])
    assert len(answer.body["accepted"]) >= 1
    assert {item["code"] for item in answer.body["rejected"]} == {"byte_quota"}
    assert sum(asset.byte_size for asset in services.assets_ready(trip)) <= 5000


# --- Two requests at once -----------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_the_photo_limit_holds_when_two_requests_add_at_the_same_moment(private_media):
    maria = User.objects.create_user("maria", password=PHRASE)
    trip = services.create_trip(maria, language="en", consent=True)
    in_batches(maria, trip, many(199))
    outcome = {}
    both_here = threading.Barrier(2)

    def attempt(number):
        name, data = m.photo(number)
        try:
            both_here.wait(timeout=30)
            outcome[number] = add(maria, trip, Upload(name, data))
        except ApiError as error:
            outcome[number] = error
        finally:
            # Each thread has its own connection; the teardown needs them closed.
            connection.close()

    first = threading.Thread(target=attempt, args=(1001,))
    second = threading.Thread(target=attempt, args=(1002,))
    first.start()
    second.start()
    first.join(120)
    second.join(120)

    assert not first.is_alive() and not second.is_alive()
    assert [type(value).__name__ for value in outcome.values()] == ["Answer", "Answer"]
    assert sorted(len(value.body["accepted"]) for value in outcome.values()) == [0, 1]
    assert Asset.objects.filter(active=True).count() == 200
    assert len(stored(private_media)) == 600
    trip.refresh_from_db()
    assert trip.current_revision == 22  # created, twenty batches, and one of the two


# Whether any other session of this database is waiting for a lock right now.
WAITING_FOR_A_LOCK = (
    "select exists(select 1 from pg_stat_activity "
    "where wait_event_type = 'Lock' and backend_type = 'client backend' "
    "and datname = current_database() and pid <> pg_backend_pid())"
)


@pytest.mark.django_db(transaction=True)
def test_a_request_waits_while_another_holds_the_trip_and_then_finds_what_it_did():
    """The order forced: one transaction holds the row of the trip, another
    request to the trip waits for it on a lock of the database, and when the
    first ends — it deleted the trip — the second finds that, and writes
    nothing."""
    maria = User.objects.create_user("maria", password=PHRASE)
    trip = services.create_trip(maria, language="en", consent=True)
    name, data = m.photo(7)
    outcome = {}

    def attempt():
        try:
            outcome["answer"] = add(maria, trip, Upload(name, data))
        except ApiError as error:
            outcome["refused"] = (error.status, error.code)
        finally:
            connection.close()

    # Asked through a connection of its own: inside a transaction that began
    # earlier, pg_stat_activity does not list a session that started later.
    watcher = psycopg.connect(**connection.get_connection_params(), autocommit=True)
    with contextlib.closing(watcher):
        other = threading.Thread(target=attempt)
        try:
            with transaction.atomic():
                held = Trip.objects.select_for_update().get(pk=trip.pk)
                other.start()
                deadline = time.monotonic() + 60
                while not watcher.execute(WAITING_FOR_A_LOCK).fetchone()[0]:
                    assert other.is_alive() and time.monotonic() < deadline, (
                        "the second request did not wait for the first",
                        outcome,
                    )
                    time.sleep(0.05)
                Trip.objects.filter(pk=held.pk).update(active=False, deleted_at=timezone.now())
        finally:
            # Committed: the thread ends.
            if other.ident is not None:
                other.join(60)
    assert not other.is_alive()
    assert outcome == {"refused": (404, "not_found")}
    assert Asset.objects.count() == 0 and ApiRequest.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_a_request_that_waited_finds_the_photos_the_other_added():
    """The same, with the first request adding a photo under the lock: the
    second finds the trip one revision on, and what it expected is stale."""
    maria = User.objects.create_user("maria", password=PHRASE)
    trip = services.create_trip(maria, language="en", consent=True)
    outcome = {}
    name, data = m.photo(9)

    def attempt():
        try:
            outcome["answer"] = add(maria, trip, Upload(name, data), expected=1)
        except ApiError as error:
            outcome["refused"] = (error.status, error.code, error.details)
        finally:
            connection.close()

    watcher = psycopg.connect(**connection.get_connection_params(), autocommit=True)
    with contextlib.closing(watcher):
        other = threading.Thread(target=attempt)
        try:
            with transaction.atomic():
                held = Trip.objects.select_for_update().get(pk=trip.pk)
                other.start()
                deadline = time.monotonic() + 60
                while not watcher.execute(WAITING_FOR_A_LOCK).fetchone()[0]:
                    assert other.is_alive() and time.monotonic() < deadline, outcome
                    time.sleep(0.05)
                Trip.objects.filter(pk=held.pk).update(current_revision=2)
                Revision.objects.create(trip=held, number=2, reason="assets_added", limits={})
        finally:
            if other.ident is not None:
                other.join(60)
    assert not other.is_alive()
    assert outcome == {"refused": (409, "conflict", {"revision": 2, "expected_revision": 1})}
    assert Asset.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_two_requests_under_one_key_at_the_same_moment_add_one_photo():
    maria = User.objects.create_user("maria", password=PHRASE)
    trip = services.create_trip(maria, language="en", consent=True)
    name, data = m.photo(8)
    same = key()
    answers = []
    both_here = threading.Barrier(2)

    def attempt():
        try:
            both_here.wait(timeout=30)
            answers.append(add(maria, trip, Upload(name, data), idempotency_key=same))
        finally:
            connection.close()

    first = threading.Thread(target=attempt)
    second = threading.Thread(target=attempt)
    first.start()
    second.start()
    first.join(120)
    second.join(120)

    assert not first.is_alive() and not second.is_alive()
    assert [answer.body for answer in answers] == [answers[0].body] * 2
    assert sorted(answer.replayed for answer in answers) == [False, True]
    assert Asset.objects.count() == 1 and ApiRequest.objects.count() == 1
    trip.refresh_from_db()
    assert trip.current_revision == 2


# --- One file refused does not touch the others --------------------------------------

REFUSED_FILES = {
    "corrupt": lambda: upload("broken.jpg", m.truncated(picture("landscape.jpg"))),
    "damaged inside": lambda: upload("broken.png", m.damaged(picture("blocks.png"))),
    "svg": lambda: upload("drawing.svg", m.svg()),
    "archive": lambda: upload("photos.zip", m.zip_archive()),
    "decompression bomb": lambda: upload("bomb.png", m.bomb()),
    "not a picture": lambda: upload("notes.txt", b"not a photo at all"),
    "empty": lambda: upload("empty.jpg", b""),
    "a path": lambda: upload("../../etc/passwd.jpg", picture("landscape.jpg")),
    "a windows path": lambda: upload("C:\\Users\\somebody\\secret.jpg", picture("landscape.jpg")),
    "the parent": lambda: upload("..", picture("landscape.jpg")),
    "a control character": lambda: upload("line\nbreak.jpg", picture("landscape.jpg")),
    "too long a name": lambda: upload("x" * 256 + ".jpg", picture("landscape.jpg")),
}
REFUSED_AS = {
    "corrupt": "corrupt",
    "damaged inside": "corrupt",
    "svg": "not_a_photo",
    "archive": "not_a_photo",
    "decompression bomb": "too_many_pixels",
    "not a picture": "not_a_photo",
    "empty": "not_a_photo",
    "a path": "unsafe_name",
    "a windows path": "unsafe_name",
    "the parent": "unsafe_name",
    "a control character": "unsafe_name",
    "too long a name": "unsafe_name",
}


@pytest.mark.parametrize("bad", list(REFUSED_FILES), ids=list(REFUSED_FILES))
def test_a_file_that_is_refused_does_not_touch_the_others_of_its_batch(trip, private_media, bad):
    answer = add(
        trip.owner,
        trip,
        upload("one.jpg", m.photo(1)[1]),
        REFUSED_FILES[bad](),
        upload("two.jpg", m.photo(2)[1]),
    )

    assert answer.status == 201
    assert [item["name"] for item in answer.body["accepted"]] == ["one.jpg", "two.jpg"]
    (refusal,) = answer.body["rejected"]
    assert set(refusal) == {"name", "code", "message", "details", "retryable"}
    assert refusal["code"] == REFUSED_AS[bad] and refusal["code"] in services.FILE_REFUSALS
    assert refusal["message"] and refusal["details"] is None and refusal["retryable"] is False
    # The name says which file it was, and carries no path.
    assert not set(refusal["name"]) & {"/", "\\", "\n", "\x00"}
    assert Asset.objects.count() == 2 and len(stored(private_media)) == 6
    trip.refresh_from_db()
    assert trip.current_revision == 2


def test_a_file_over_the_size_limit_is_refused_and_read_no_further_than_the_limit():
    with override_settings(MAX_IMAGE_BYTES=4000):
        maria = User.objects.create_user("maria", password=PHRASE)
        trip = services.create_trip(maria, language="en", consent=True)
        too_big = upload("big.jpg", picture("landscape.jpg"))
        lying = upload("big.jpg", picture("landscape.jpg"))
        lying.size = 10  # what the client says of it is not what it is
        answer = add(maria, trip, too_big, lying, upload("small.jpg", m.photo(4)[1]))
    assert [item["name"] for item in answer.body["accepted"]] == ["small.jpg"]
    for refusal in answer.body["rejected"]:
        assert (refusal["code"], refusal["message"]) == (
            "too_large",
            "This file is larger than the 3.9 KiB a photo may have.",
        )
    # Up to the limit and one byte more: the byte that says it is over.
    assert too_big.reads == [4001] and lying.reads == [4001]
    assert Asset.objects.count() == 1


def test_a_photo_with_too_many_pixels_for_the_trip_is_refused():
    with override_settings(MAX_IMAGE_PIXELS=100_000):
        maria = User.objects.create_user("maria", password=PHRASE)
        trip = services.create_trip(maria, language="en", consent=True)
        answer = add(maria, trip, upload("wide.jpg"))
    (refusal,) = answer.body["rejected"]
    assert (refusal["code"], refusal["message"]) == (
        "too_many_pixels",
        "This photo has 1.44 megapixels; the limit is 0.1.",
    )


def test_the_same_photo_is_not_added_twice(trip):
    name, data = m.photo(11)
    answer = add(
        trip.owner,
        trip,
        upload(name, data),
        upload("copy of it.jpg", data),
        upload("other.jpg", m.photo(12)[1]),
    )
    assert [item["name"] for item in answer.body["accepted"]] == [name, "other.jpg"]
    (refusal,) = answer.body["rejected"]
    assert (refusal["name"], refusal["code"], refusal["message"]) == (
        "copy of it.jpg",
        "duplicate",
        "This photo is already in this trip.",
    )
    # Sent again, alone: the same answer, for the file.
    alone = add(trip.owner, trip, upload("renamed.jpg", data))
    assert (alone.status, [item["code"] for item in alone.body["rejected"]]) == (200, ["duplicate"])
    assert Asset.objects.count() == 2


def test_a_removed_photo_may_be_added_again_in_the_next_place(trip):
    name, data = m.photo(13)
    first = add(trip.owner, trip, upload(name, data)).body["accepted"][0]
    remove(trip.owner, trip, first["asset_id"])
    again = add(trip.owner, trip, upload(name, data))
    assert again.status == 201
    assert Asset.objects.count() == 2 and services.assets_ready(trip).count() == 1
    assert services.assets_ready(trip).get().ordinal == 2


def test_a_file_that_cannot_be_stored_is_refused_on_its_own_and_the_others_are_taken(
    trip, private_media, monkeypatch, caplog
):
    real_save = LocalStorage.save
    failing = {"left": 1}

    def save(self, trip_id, category, data, suffix):
        if category == "proxy" and failing["left"]:
            failing["left"] -= 1
            raise OSError("disk full")
        return real_save(self, trip_id, category, data, suffix)

    monkeypatch.setattr(LocalStorage, "save", save)
    with caplog.at_level(logging.WARNING, logger="travelbook.trips.services"):
        answer = add(
            trip.owner, trip, upload("one.jpg", m.photo(1)[1]), upload("two.jpg", m.photo(2)[1])
        )
    assert answer.status == 201
    assert [item["name"] for item in answer.body["accepted"]] == ["two.jpg"]
    (refusal,) = answer.body["rejected"]
    assert (refusal["name"], refusal["code"], refusal["retryable"]) == (
        "one.jpg",
        "not_stored",
        True,
    )
    assert refusal["message"] == "The photo could not be saved. Try again."
    # The original written before the failure was taken away again.
    assert Asset.objects.count() == 1 and len(stored(private_media)) == 3
    (record,) = caplog.records
    assert record.getMessage() == "A photo could not be stored (OSError)."


def test_a_request_that_fails_whole_leaves_neither_rows_nor_files_behind(
    trip, private_media, monkeypatch
):
    def cannot(*_args, **_kwargs):
        raise RuntimeError("a deliberate failure for the test")

    monkeypatch.setattr(ApiRequest.objects, "create", cannot)
    with pytest.raises(RuntimeError, match="deliberate"):
        add(trip.owner, trip, upload("landscape.jpg"))
    assert Asset.objects.count() == 0 and ApiRequest.objects.count() == 0
    assert stored(private_media) == []
    trip.refresh_from_db()
    assert trip.current_revision == 1


def test_the_same_key_after_a_refusal_that_may_pass_asks_again_for_real(
    trip, private_media, monkeypatch
):
    """Found by the review of this change: the refusal was kept under the key
    of the request, and asking again under that key replayed it for ever."""
    real_save = LocalStorage.save
    failing = {"left": 1}

    def save(self, trip_id, category, data, suffix):
        if category == "proxy" and failing["left"]:
            failing["left"] -= 1
            raise OSError("disk full")
        return real_save(self, trip_id, category, data, suffix)

    monkeypatch.setattr(LocalStorage, "save", save)
    same = key()
    data = m.photo(1)[1]
    refused = add(trip.owner, trip, upload("one.jpg", data), idempotency_key=same)
    assert refused.status == 200 and refused.replayed is False
    assert [item["code"] for item in refused.body["rejected"]] == ["not_stored"]
    assert ApiRequest.objects.count() == 0
    again = add(trip.owner, trip, upload("one.jpg", data), idempotency_key=same)
    assert again.status == 201 and again.replayed is False
    assert len(again.body["accepted"]) == 1 and Asset.objects.count() == 1


def test_an_answer_that_stored_a_photo_is_kept_with_its_retryable_refusal(
    trip, private_media, monkeypatch
):
    """A batch with one photo taken and one refused for a reason that may pass:
    the photo is stored, so the answer is kept and the same key replays it."""
    real_save = LocalStorage.save
    failing = {"left": 1}

    def save(self, trip_id, category, data, suffix):
        if category == "proxy" and failing["left"]:
            failing["left"] -= 1
            raise OSError("disk full")
        return real_save(self, trip_id, category, data, suffix)

    monkeypatch.setattr(LocalStorage, "save", save)
    same = key()
    first, second = m.photo(1)[1], m.photo(2)[1]
    answer = add(
        trip.owner,
        trip,
        upload("one.jpg", first),
        upload("two.jpg", second),
        idempotency_key=same,
    )
    assert answer.status == 201
    assert [item["name"] for item in answer.body["accepted"]] == ["two.jpg"]
    assert [item["code"] for item in answer.body["rejected"]] == ["not_stored"]
    replayed = add(
        trip.owner,
        trip,
        upload("one.jpg", first),
        upload("two.jpg", second),
        idempotency_key=same,
    )
    assert replayed.replayed is True and replayed.body == answer.body
    assert Asset.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_a_failure_at_the_commit_itself_keeps_the_files_with_their_rows(
    trip, private_media, monkeypatch
):
    """Found by the review of this change: when the database had committed and
    only its answer was lost, the files were taken away while the rows stayed."""
    real_atomic = transaction.atomic

    class LostAnswer:
        def __init__(self, context):
            self.context = context

        def __enter__(self):
            return self.context.__enter__()

        def __exit__(self, *exc_info):
            kept = self.context.__exit__(*exc_info)  # committed here
            if exc_info[0] is None:
                raise RuntimeError("the answer of the commit was lost")
            return kept

    def atomic(*args, **kwargs):
        context = real_atomic(*args, **kwargs)
        # Only the transaction of the service itself: the ones inside it are savepoints.
        return context if connection.in_atomic_block else LostAnswer(context)

    monkeypatch.setattr(transaction, "atomic", atomic)
    with pytest.raises(RuntimeError, match="answer of the commit was lost"):
        add(trip.owner, trip, upload("landscape.jpg"))
    assert Asset.objects.count() == 1 and ApiRequest.objects.count() == 1
    assert len(stored(private_media)) == 3
    trip.refresh_from_db()
    assert trip.current_revision == 2


# --- A request sent again ------------------------------------------------------------


def test_a_request_sent_again_under_its_key_is_answered_as_before_and_done_once(
    trip, private_media
):
    files = [upload("landscape.jpg"), upload("portrait.png")]
    same = key()
    first = add(trip.owner, trip, *files, expected=1, idempotency_key=same)
    second = add(trip.owner, trip, *files, expected=1, idempotency_key=same)

    assert (first.replayed, second.replayed) == (False, True)
    assert (second.status, second.body) == (first.status, first.body)
    assert Asset.objects.count() == 2 and len(stored(private_media)) == 6
    trip.refresh_from_db()
    assert trip.current_revision == 2
    (kept,) = ApiRequest.objects.all()
    assert (kept.owner, kept.trip, kept.key) == (trip.owner, trip, same)
    assert kept.fingerprint == services._fingerprint(
        "add_assets",
        1,
        [(file.name, hashlib.sha256(file._data).hexdigest()) for file in files],
    )
    assert (kept.status, kept.response) == (first.status, first.body)


def test_a_request_that_was_refused_file_by_file_is_answered_the_same_way_again(trip):
    same = key()
    files = [upload("broken.jpg", b"not a photo")]
    first = add(trip.owner, trip, *files, idempotency_key=same)
    second = add(trip.owner, trip, *files, idempotency_key=same)
    assert (first.status, second.status, second.replayed) == (200, 200, True)
    assert second.body["rejected"] == first.body["rejected"]


@pytest.mark.parametrize(
    "other",
    [
        [upload("portrait.png")],
        [upload("landscape.jpg"), upload("tiny.png")],
        [upload("renamed.jpg", picture("landscape.jpg"))],
    ],
    ids=["another file", "one more file", "the same file under another name"],
)
def test_a_key_used_again_for_another_request_conflicts_and_nothing_is_written(
    trip, private_media, other
):
    same = key()
    add(trip.owner, trip, upload("landscape.jpg"), idempotency_key=same)
    error = refused(services.add_assets, trip.owner, trip.id, other, idempotency_key=same)
    assert (error.status, error.code) == (409, "conflict")
    assert error.message == "This Idempotency-Key was used for another request."
    assert list(error.details) == ["Idempotency-Key"]
    assert Asset.objects.count() == 1 and len(stored(private_media)) == 3


def test_nothing_sent_under_a_key_that_was_used_is_refused_before_the_key_is_looked_at(trip):
    """A request without files is not a request at all: it does not reach the key,
    and so it neither replays nor conflicts; nothing is written either way."""
    same = key()
    add(trip.owner, trip, upload("landscape.jpg"), idempotency_key=same)
    error = refused(services.add_assets, trip.owner, trip.id, [], idempotency_key=same)
    assert (error.status, error.code) == (400, "invalid")
    assert Asset.objects.count() == 1


def test_the_revision_a_request_expected_is_part_of_what_it_asked(trip):
    same = key()
    add(trip.owner, trip, upload("landscape.jpg"), idempotency_key=same)
    error = refused(
        services.add_assets,
        trip.owner,
        trip.id,
        [upload("landscape.jpg")],
        idempotency_key=same,
        expected_revision=1,
    )
    assert (error.status, error.code) == (409, "conflict")
    assert error.message == "This Idempotency-Key was used for another request."


@pytest.mark.parametrize(
    "bad", [None, "", " ", "a b", "a\tb", "key\n", "x" * 129, "ключ", 7, ["k"]]
)
def test_a_request_without_a_well_formed_key_is_refused_before_anything_is_read(trip, bad):
    file = upload("landscape.jpg")
    error = refused(services.add_assets, trip.owner, trip.id, [file], idempotency_key=bad)
    assert (error.status, error.code, error.message) == (400, "invalid", services.KEY_MESSAGE)
    assert list(error.details) == ["Idempotency-Key"]
    assert file.reads == []
    assert Asset.objects.count() == 0


def test_a_key_is_one_request_for_one_person_and_one_trip():
    maria = User.objects.create_user("maria", password=PHRASE)
    peter = User.objects.create_user("peter", password=PHRASE)
    mine = services.create_trip(maria, language="en", consent=True)
    other = services.create_trip(maria, language="en", consent=True)
    theirs = services.create_trip(peter, language="en", consent=True)
    same = key()
    add(maria, mine, upload("landscape.jpg"), idempotency_key=same)
    # The same key elsewhere is another request, and is not a way in.
    assert add(maria, other, upload("portrait.png"), idempotency_key=same).replayed is False
    assert add(peter, theirs, upload("tiny.png"), idempotency_key=same).replayed is False
    assert refused(add, peter, mine, upload("tiny.png"), idempotency_key=same).status == 404
    assert Asset.objects.count() == 3


def test_the_answer_kept_for_a_request_is_not_changed_afterwards(trip):
    add(trip.owner, trip, upload("landscape.jpg"))
    kept = ApiRequest.objects.get()
    before = kept.response
    with pytest.raises(RuntimeError, match="not changed"):
        kept.response = {}
        kept.save()
    assert ApiRequest.objects.get().response == before


def test_another_answer_under_the_same_key_is_refused_by_the_database(trip):
    add(trip.owner, trip, upload("landscape.jpg"))
    (kept,) = ApiRequest.objects.values_list("owner", "trip", "key")
    with pytest.raises(IntegrityError), transaction.atomic():
        ApiRequest.objects.create(
            owner=trip.owner, trip=trip, key=kept[2], fingerprint="0" * 64, status=200, response={}
        )


@pytest.mark.parametrize("bad", ["abc", 0, -1, "1.5", True, " ", "999999", [], 1.0])
def test_a_revision_that_is_not_a_revision_number_is_refused(trip, bad):
    file = upload("landscape.jpg")
    error = refused(
        services.add_assets,
        trip.owner,
        trip.id,
        [file],
        idempotency_key=key(),
        expected_revision=bad,
    )
    assert (error.status, error.code, error.message) == (
        400,
        "invalid",
        services.EXPECTED_REVISION_MESSAGE,
    )
    assert list(error.details) == ["expected_revision"]
    assert file.reads == []


@pytest.mark.parametrize("expected", [None, "", "1", 1, "01"])
def test_a_request_that_names_the_revision_in_force_or_no_revision_is_taken(trip, expected):
    assert add(trip.owner, trip, upload("landscape.jpg"), expected=expected).status == 201


def test_a_request_made_for_another_revision_is_refused_whole(trip, private_media):
    add(trip.owner, trip, upload("landscape.jpg"))
    error = refused(
        services.add_assets,
        trip.owner,
        trip.id,
        [upload("portrait.png")],
        idempotency_key=key(),
        expected_revision=1,
    )
    assert (error.status, error.code) == (409, "conflict")
    assert error.message == "The trip changed since this request was made."
    assert error.details == {"revision": 2, "expected_revision": 1}
    assert Asset.objects.count() == 1 and len(stored(private_media)) == 3
    assert ApiRequest.objects.count() == 1


# --- Whose trip it is ----------------------------------------------------------------


@pytest.mark.parametrize("who", ["another person", "a stranger", "a deleted trip"])
def test_a_trip_that_is_not_the_callers_takes_no_photo(trip, private_media, who):
    maria = trip.owner
    status = 404
    if who == "another person":
        caller = User.objects.create_user("peter", password=PHRASE)
    elif who == "a stranger":
        caller, status = None, 401
    else:
        Trip.objects.filter(pk=trip.pk).update(active=False, deleted_at=timezone.now())
        caller = maria
    file = upload("landscape.jpg")
    error = refused(services.add_assets, caller, trip.id, [file], idempotency_key=key())
    assert (error.status, error.code) == (
        status,
        "not_found" if status == 404 else "unauthenticated",
    )
    assert file.reads == []
    assert Asset.objects.count() == 0 and stored(private_media) == []


def test_no_trip_is_found_by_an_id_that_is_no_trip(trip):
    maria = trip.owner
    file = Upload("a.jpg", b"not a photo")
    for ident in ("00000000-0000-4000-8000-000000000000", "not-a-uuid", "", None, 7):
        call = services.add_assets
        assert refused(call, maria, ident, [file], idempotency_key=key()).status == 404
    for caller in (None, User.objects.create_user("peter", password=PHRASE)):
        assert refused(services.assets_page, caller, trip.id).status == (
            401 if caller is None else 404
        )


# --- Removal ------------------------------------------------------------------------


def test_a_photo_is_removed_with_its_files_and_the_trip_moves_on(trip, private_media):
    maria = trip.owner
    first, second = add(
        maria, trip, upload("one.jpg", m.photo(1)[1]), upload("two.jpg", m.photo(2)[1])
    ).body["accepted"]

    answer = remove(maria, trip, first["asset_id"], expected=2)

    assert (answer.status, answer.replayed) == (200, False)
    assert set(answer.body) == {"trip_id", "asset_id", "removed", "revision", "progress"}
    assert (answer.body["trip_id"], answer.body["asset_id"], answer.body["removed"]) == (
        str(trip.id),
        first["asset_id"],
        True,
    )
    assert answer.body["revision"] == 3
    assert answer.body["progress"]["active"] == 1
    assert answer.body["progress"]["bytes"] == second["byte_size"]
    gone, kept = Asset.objects.order_by("ordinal")
    assert gone.active is False
    assert timezone.now() - gone.removed_at < timedelta(minutes=1)
    assert gone.original_key  # the row keeps saying which files were its
    assert kept.active is True
    assert [str(asset.id) for asset in services.assets_ready(trip)] == [second["asset_id"]]
    assert stored(private_media) == sorted([kept.original_key, kept.proxy_key, kept.thumbnail_key])
    trip.refresh_from_db()
    assert (trip.current_revision, trip.phase) == (3, "draft")
    assert trip.revisions.get(number=3).reason == Revision.Reason.ASSET_REMOVED
    assert ApiRequest.objects.count() == 2


def test_a_removed_photo_cannot_be_reached_and_its_place_is_not_reused(trip):
    maria = trip.owner
    name, data = m.photo(21)
    added = add(maria, trip, upload(name, data)).body["accepted"][0]
    remove(maria, trip, added["asset_id"])
    # Sent again under another key: there is no such photo any more.
    assert refused(remove, maria, trip, added["asset_id"]).status == 404
    gone = Asset.objects.get()
    assert refused(services.open_private_file, maria, trip.id, gone.original_key).status == 404
    again = add(maria, trip, upload(name, data)).body["accepted"][0]
    assert Asset.objects.get(pk=again["asset_id"]).ordinal == 2


def test_a_removal_sent_again_under_its_key_is_answered_as_before(trip):
    maria = trip.owner
    added = add(maria, trip, upload("landscape.jpg")).body["accepted"][0]
    same = key()
    first = remove(maria, trip, added["asset_id"], expected=2, idempotency_key=same)
    second = remove(maria, trip, added["asset_id"], expected=2, idempotency_key=same)
    assert (first.replayed, second.replayed) == (False, True)
    assert (second.status, second.body) == (first.status, first.body)
    trip.refresh_from_db()
    assert trip.current_revision == 3
    assert ApiRequest.objects.count() == 2


@pytest.mark.parametrize(
    "which",
    ["another photo", "another trip", "another person", "no photo", "a removed photo"],
)
def test_what_is_not_a_photo_of_the_callers_trip_is_not_removed(trip, which):
    maria = trip.owner
    mine = add(maria, trip, upload("mine.jpg", m.photo(1)[1])).body["accepted"][0]
    if which == "another photo":
        caller, trip_id, asset_id = maria, trip.id, str(uuid.uuid4())
    elif which == "another trip":
        other = services.create_trip(maria, language="en", consent=True)
        caller, trip_id, asset_id = maria, other.id, mine["asset_id"]
    elif which == "another person":
        caller = User.objects.create_user("peter", password=PHRASE)
        trip_id, asset_id = trip.id, mine["asset_id"]
    elif which == "no photo":
        caller, trip_id, asset_id = maria, trip.id, "not-a-uuid"
    else:
        remove(maria, trip, mine["asset_id"])
        caller, trip_id, asset_id = maria, trip.id, mine["asset_id"]
    call = services.remove_asset
    assert refused(call, caller, trip_id, asset_id, idempotency_key=key()).status == 404
    assert Asset.objects.count() == 1


def test_a_removal_made_for_another_revision_is_refused_and_keeps_the_photo(trip, private_media):
    maria = trip.owner
    added = add(maria, trip, upload("landscape.jpg")).body["accepted"][0]
    error = refused(remove, maria, trip, added["asset_id"], expected=7)
    assert (error.status, error.code) == (409, "conflict")
    assert error.details == {"revision": 2, "expected_revision": 7}
    assert Asset.objects.get().active is True and len(stored(private_media)) == 3


def test_a_file_that_cannot_be_deleted_is_logged_by_the_kind_of_failure_alone(
    trip, private_media, monkeypatch, caplog
):
    added = add(trip.owner, trip, upload("landscape.jpg")).body["accepted"][0]
    asset = Asset.objects.get()

    def cannot(self, key_of):
        raise PermissionError("the disk says no")

    monkeypatch.setattr(LocalStorage, "delete", cannot)
    with caplog.at_level(logging.WARNING, logger="travelbook.trips.services"):
        assert remove(trip.owner, trip, added["asset_id"]).status == 200
    assert Asset.objects.get().active is False
    lines = [record.getMessage() for record in caplog.records]
    assert lines == ["A stored file could not be removed (PermissionError)."] * 3
    assert all(asset.original_key not in line for line in lines)
    assert len(stored(private_media)) == 3  # still there: the row says removed


# --- Reading the photos -------------------------------------------------------------


def test_the_ready_photos_are_oldest_first_and_none_for_a_deleted_trip(trip):
    files = many(5)
    in_batches(trip.owner, trip, files, size=2)
    remove(trip.owner, trip, Asset.objects.get(ordinal=3).id)
    query = services.assets_ready(trip)
    assert 'ORDER BY "trips_asset"."ordinal" ASC' in str(query.query)
    assert [asset.ordinal for asset in query] == [1, 2, 4, 5]
    Trip.objects.filter(pk=trip.pk).update(active=False, deleted_at=timezone.now())
    trip.refresh_from_db()
    assert list(services.assets_ready(trip)) == []


def test_a_page_of_photos(trip):
    files = many(7)
    in_batches(trip.owner, trip, files, size=3)
    page = services.assets_page(trip.owner, trip.id, limit=3)
    assert set(page) == {"trip_id", "revision", "progress", "assets", "next_cursor"}
    names = [item["name"] for item in page["assets"]]
    assert names == ["photo-001.jpg", "photo-002.jpg", "photo-003.jpg"]
    assert page["next_cursor"] == page["assets"][-1]["asset_id"]
    rest = services.assets_page(trip.owner, trip.id, limit=3, cursor=page["next_cursor"])
    assert [item["name"] for item in rest["assets"]] == [
        "photo-004.jpg",
        "photo-005.jpg",
        "photo-006.jpg",
    ]
    last = services.assets_page(trip.owner, trip.id, limit=3, cursor=rest["next_cursor"])
    assert ([item["name"] for item in last["assets"]], last["next_cursor"]) == (
        ["photo-007.jpg"],
        None,
    )
    whole = services.assets_page(trip.owner, trip.id)
    assert [item["name"] for item in whole["assets"]] == [file.name for file in files]
    assert whole["next_cursor"] is None and whole["revision"] == 4  # made, and three batches


@pytest.mark.parametrize("cursor", ["not-a-uuid", "00000000-0000-4000-8000-000000000000", 7])
def test_a_cursor_that_names_no_photo_of_the_trip_is_refused(trip, cursor):
    add(trip.owner, trip, upload("landscape.jpg"))
    error = refused(services.assets_page, trip.owner, trip.id, cursor=cursor)
    assert (error.status, error.code, error.message) == (400, "invalid", services.CURSOR_MESSAGE)
    assert list(error.details) == ["cursor"]


def test_a_cursor_of_another_trip_names_no_photo_of_this_one():
    maria = User.objects.create_user("maria", password=PHRASE)
    mine = services.create_trip(maria, language="en", consent=True)
    other = services.create_trip(maria, language="en", consent=True)
    theirs = add(maria, other, upload("landscape.jpg")).body["accepted"][0]
    add(maria, mine, upload("portrait.png"))
    assert refused(services.assets_page, maria, mine.id, cursor=theirs["asset_id"]).status == 400


@pytest.mark.parametrize("limit", ["0", "201", "abc", "-1", "1.5", " ", "1000000"])
def test_a_limit_outside_its_bounds_is_refused(trip, limit):
    error = refused(services.assets_page, trip.owner, trip.id, limit=limit)
    assert (error.status, error.code, error.message) == (400, "invalid", services.PAGE_MESSAGE)
    assert list(error.details) == ["limit"]


@pytest.mark.parametrize(("limit", "taken"), [(None, 2), ("", 2), ("1", 1), ("200", 2), (60, 2)])
def test_a_limit_inside_its_bounds_is_taken(trip, limit, taken):
    add(trip.owner, trip, upload("landscape.jpg"), upload("portrait.png"))
    assert len(services.assets_page(trip.owner, trip.id, limit=limit)["assets"]) == taken


def test_the_list_of_photos_costs_what_it_costs_and_no_more(trip, django_assert_num_queries):
    in_batches(trip.owner, trip, many(12))
    with django_assert_num_queries(1):
        assert len(list(services.assets_ready(trip))) == 12
    with django_assert_num_queries(4):
        page = services.assets_page(trip.owner, trip.id)
    assert len(page["assets"]) == 12


def test_the_page_route_names_a_stored_file_where_the_service_says():
    trip_id = uuid.UUID(int=42)
    key_of = new_key(uuid.UUID(int=7), "thumbnail", "jpg")
    assert reverse("trip_file", args=[trip_id, key_of]) == services.file_url(trip_id, key_of)
    assert services.file_url(trip_id, key_of) == f"/trips/{trip_id}/files/{key_of}"


# --- The reference of a photo --------------------------------------------------------


def test_a_photo_answers_for_its_reference_while_it_is_in_force(trip):
    ident = add(trip.owner, trip, upload("landscape.jpg")).body["accepted"][0]["asset_id"]
    outcome = refs.resolve(trip.id, Ref("asset", ident), revision=2)
    assert (outcome.verdict, outcome.ok) == (Verdict.RESOLVED, True)
    assert outcome.record == Asset.objects.get()
    # Made in revision 2: stale for a result made for revision 1.
    assert refs.resolve(trip.id, Ref("asset", ident), revision=1).verdict is Verdict.STALE
    # Removed: no longer in force, and not "never there".
    remove(trip.owner, trip, ident)
    removed = refs.resolve(trip.id, Ref("asset", ident), revision=3)
    assert (removed.verdict, removed.ok, removed.record) == (Verdict.INACTIVE, False, None)
    assert refs.reason(removed) == f"asset:{ident} is no longer in force"
    for unknown in ("p01", "not-a-uuid", str(uuid.uuid4()), ""):
        assert refs.resolve(trip.id, Ref("asset", unknown), revision=9).verdict is Verdict.DANGLING


def test_a_photo_of_another_trip_is_as_absent_as_no_photo(trip):
    maria = trip.owner
    other = services.create_trip(maria, language="en", consent=True)
    added = add(maria, other, upload("landscape.jpg")).body["accepted"][0]
    assert (
        refs.resolve(trip.id, Ref("asset", added["asset_id"]), revision=9).verdict
        is Verdict.DANGLING
    )
    assert (
        refs.resolve(other.id, Ref("asset", added["asset_id"]), revision=2).verdict
        is Verdict.RESOLVED
    )


def test_the_application_answers_for_the_asset_kind_from_the_start():
    assert refs.registered()[0] == "asset"
    assert refs._resolvers["asset"] is asset_resolver
    refs.register("asset", asset_resolver)  # the same resolver again changes nothing
    assert asset_ref(Asset(id=uuid.UUID(int=5))) == Ref("asset", str(uuid.UUID(int=5)))


# --- The phase table -----------------------------------------------------------------


def test_a_trip_moves_only_along_the_table():
    assert PHASE_MOVES["normalisation_settled"] == {("ingesting", "draft")}
    assert ("producing", "ingesting") in PHASE_MOVES["add_assets"]
    assert ("approved", "draft") in PHASE_MOVES["remove_asset"]
    trip = Trip(phase="producing")
    services.move_phase(trip, "add_assets", "ingesting")
    assert trip.phase == "ingesting"
    with pytest.raises(
        RuntimeError, match="add_assets does not move a trip from ingesting to draft"
    ):
        services.move_phase(trip, "add_assets", "draft")
    with pytest.raises(RuntimeError, match="does not move a trip from ingesting to analyzing"):
        services.move_phase(trip, "normalisation_settled", "analyzing")


def test_a_photo_added_from_any_phase_leaves_the_trip_a_draft():
    maria = User.objects.create_user("maria", password=PHRASE)
    for phase in ("interviewing", "producing", "approved"):
        trip = services.create_trip(maria, language="en", consent=True)
        Trip.objects.filter(pk=trip.pk).update(phase=phase)
        add(maria, trip, upload("landscape.jpg"))
        trip.refresh_from_db()
        assert trip.phase == "draft", phase
    # A request that added nothing moves nothing.
    trip = services.create_trip(maria, language="en", consent=True)
    Trip.objects.filter(pk=trip.pk).update(phase="producing")
    add(maria, trip, upload("broken.jpg", b"no"))
    trip.refresh_from_db()
    assert (trip.phase, trip.current_revision) == ("producing", 1)


# --- What the database refuses ------------------------------------------------------


def a_row(trip, **changes) -> Asset:
    asset = Asset(
        trip=trip,
        revision=trip.revisions.get(),
        ordinal=1,
        name="a.jpg",
        original_key=new_key(trip.id, "original", "jpg"),
        proxy_key=new_key(trip.id, "proxy", "jpg"),
        thumbnail_key=new_key(trip.id, "thumbnail", "jpg"),
        width=10,
        height=10,
        byte_size=10,
        content_hash="a" * 64,
        format="jpeg",
    )
    for field, value in changes.items():
        setattr(asset, field, value)
    asset.save()
    return asset


OTHER_TRIP = uuid.UUID(int=99)
NOT_STORED = {
    "a key with a path": {"original_key": "../../etc/passwd"},
    "a key of another category": {"original_key": f"{OTHER_TRIP}/pdf/{uuid.uuid4()}.pdf"},
    "a key in capitals": {"original_key": lambda trip: new_key(trip.id, "original", "jpg").upper()},
    "a key that is no uuid": {"proxy_key": f"{OTHER_TRIP}/proxy/not-a-uuid.jpg"},
    "an original named jpeg": {"original_key": lambda trip: new_key(trip.id, "original", "jpeg")},
    "a proxy that is not a jpg": {"proxy_key": lambda trip: new_key(trip.id, "proxy", "png")},
    "a thumbnail in the place of the proxy": {
        "proxy_key": lambda trip: new_key(trip.id, "thumbnail", "jpg")
    },
    "no ordinal": {"ordinal": 0},
    "no width": {"width": 0},
    "no height": {"height": 0},
    "no bytes": {"byte_size": 0},
    "a hash that is not one": {"content_hash": "abc"},
    "a hash in capitals": {"content_hash": "A" * 64},
    "a form that is not admitted": {"format": "gif"},
    "a status that does not exist": {"status": "pending"},
    "removed without being inactive": {"removed_at": timezone.now()},
    "inactive without being removed": {"active": False},
}


def changes_of(trip, change: str) -> dict:
    ((field, value),) = NOT_STORED[change].items()
    return {field: value(trip) if callable(value) else value}


@pytest.mark.parametrize("change", list(NOT_STORED), ids=list(NOT_STORED))
def test_the_database_refuses_a_photo_that_breaks_its_rules(trip, change):
    with pytest.raises(IntegrityError), transaction.atomic():
        a_row(trip, **changes_of(trip, change))
    assert Asset.objects.count() == 0


def test_the_database_refuses_two_photos_in_one_place_and_two_with_one_content(trip):
    first = a_row(trip)
    with pytest.raises(IntegrityError), transaction.atomic():
        a_row(trip, content_hash="b" * 64)
    with pytest.raises(IntegrityError), transaction.atomic():
        a_row(trip, ordinal=2)
    # A removed photo frees its content: the same photo may come back.
    first.remove(timezone.now())
    assert a_row(trip, ordinal=2).content_hash == "a" * 64


def test_the_original_of_a_photo_is_written_once(trip):
    asset = a_row(trip)
    for change in (
        {"original_key": new_key(trip.id, "original", "jpg")},
        {"content_hash": "b" * 64},
        {"byte_size": 11},
        {"format": "png"},
    ):
        with pytest.raises(IntegrityError, match="stored once"), transaction.atomic():
            Asset.objects.filter(pk=asset.pk).update(**change)
    with pytest.raises(IntegrityError, match="deleted trip"), transaction.atomic():
        asset.delete()
    # Being removed is the one write a row takes (a name is not the original).
    Asset.objects.filter(pk=asset.pk).update(
        active=False, removed_at=timezone.now(), name="renamed.jpg"
    )
    asset.refresh_from_db()
    assert (asset.active, asset.name) == (False, "renamed.jpg")
    # A deleted trip takes its photos with it.
    Trip.objects.filter(pk=trip.pk).update(active=False, deleted_at=timezone.now())
    asset.delete()
    assert Asset.objects.count() == 0


def test_a_stored_photo_is_not_changed_by_its_model(trip):
    asset = a_row(trip)
    asset.name = "renamed.jpg"
    with pytest.raises(RuntimeError, match="not changed"):
        asset.save()
    with pytest.raises(RuntimeError, match="not changed"):
        asset.save(update_fields=["name"])
    with pytest.raises(RuntimeError, match="not changed"):
        asset.save(update_fields=["active"])  # half a removal is not one
    assert Asset.objects.get().name == "a.jpg"
    asset.remove(timezone.now())
    assert Asset.objects.get().active is False


def test_the_kept_answers_are_checked_by_the_database_too(trip):
    add(trip.owner, trip, upload("landscape.jpg"))
    broken = [
        {"key": "has a space"},
        {"key": "k2", "fingerprint": "xyz"},
        {"key": "k3", "status": 199},
        {"key": "k4", "response": []},
    ]
    for change in broken:
        fields = {"key": "k", "fingerprint": "0" * 64, "status": 200, "response": {}}
        with pytest.raises(IntegrityError), transaction.atomic():
            ApiRequest.objects.create(owner=trip.owner, trip=trip, **(fields | change))
    assert ApiRequest.objects.count() == 1


# --- Names --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "a.jpg",
        "photo 001.PNG",
        "фото.jpeg",
        "holiday 😀.webp",
        "a" * 255,
        ".hidden.jpg",
        "a..b.jpg",
        "x: y.jpg",
    ],
)
def test_a_bare_file_name_is_kept_as_it_is(trip, name):
    assert add(trip.owner, trip, upload(name, m.photo(1)[1])).status == 201
    assert Asset.objects.get().name == name


UNSAFE_NAMES = [
    "../x.jpg",
    "x/y.jpg",
    "x\\y.jpg",
    "/x.jpg",
    "..",
    ".",
    "C:\\x.jpg",
    "x\x00.jpg",
    "x\n.jpg",
    "x\ud800.jpg",
    "x" * 256,
    "",
    None,
    7,
]


@pytest.mark.parametrize(
    "name", UNSAFE_NAMES, ids=[f"{index}" for index in range(len(UNSAFE_NAMES))]
)
def test_a_name_that_is_a_path_or_cannot_be_shown_refuses_its_file(trip, name):
    answer = add(trip.owner, trip, upload(name, m.photo(1)[1]))
    (refusal,) = answer.body["rejected"]
    assert (refusal["code"], refusal["message"]) == (
        "unsafe_name",
        "The file name has a path or a character that cannot be used.",
    )
    assert Asset.objects.count() == 0


def test_how_a_file_is_named_in_an_answer():
    assert services._bare_name("../../etc/passwd.jpg") == "passwd.jpg"
    assert services._bare_name("C:\\Users\\somebody\\secret.jpg") == "secret.jpg"
    assert services._bare_name("line\nbreak.jpg") == "linebreak.jpg"
    assert services._bare_name("x" * 300) == "x" * 255
    assert services._bare_name(None) == "" and services._bare_name(7) == ""


def test_how_many_bytes_are_said():
    assert services._size(20 * MIB) == "20 MiB"
    assert services._size(4000) == "3.9 KiB"
    assert services._size(1024) == "1 KiB"
    assert services._size(10) == "10 bytes"


# --- Across a restart ---------------------------------------------------------------


NEXT_PROCESS = """
import hashlib, json, sys
from pathlib import Path
import django
django.setup()
from django.conf import settings
from django.contrib.auth import get_user_model
settings.MEDIA_ROOT_PRIVATE = Path(sys.argv[1])
from travelbook.trips import services

maria = get_user_model().objects.get(username="owner")
trip = services.get_trip(maria, sys.argv[2])
root = settings.MEDIA_ROOT_PRIVATE
whole = [
    [
        photo.name,
        photo.width,
        photo.height,
        hashlib.sha256((root / photo.original_key).read_bytes()).hexdigest() == photo.content_hash,
        (root / photo.proxy_key).is_file(),
        (root / photo.thumbnail_key).is_file(),
    ]
    for photo in services.assets_ready(trip)
]


class Upload:
    def __init__(self, name, path):
        self.name = name
        data = open(path, "rb").read()
        self.size = len(data)
        self.data = data

    def read(self, count=-1):
        return self.data if count < 0 else self.data[:count]


again = services.add_assets(
    maria,
    trip.id,
    [Upload("landscape.jpg", sys.argv[3]), Upload("rotated.jpg", sys.argv[4])],
    idempotency_key=sys.argv[5],
)
print(
    json.dumps(
        {
            "revision": trip.current_revision,
            "photos": whole,
            "replayed": again.replayed,
            "count": services.assets_ready(trip).count(),
        }
    )
)
"""


@pytest.mark.django_db(transaction=True)
def test_photos_and_their_answers_are_still_there_for_another_process(trip, private_media):
    """A process that starts after the upload finds the photos, their files and
    the kept answer, and sends the same request again as answered before."""
    maria = trip.owner
    same = key()
    first = add(maria, trip, upload("landscape.jpg"), upload("rotated.jpg"), idempotency_key=same)
    # The database of this test run, as this process reached it: the private
    # cluster of a development machine listens on another port than the
    # service of CI.
    settings_of = connection.settings_dict
    user = settings_of.get("USER") or "travelbook"
    if settings_of.get("PASSWORD"):
        user += ":" + quote(settings_of["PASSWORD"], safe="")
    host = settings_of.get("HOST") or "127.0.0.1"
    port = settings_of.get("PORT") or "5432"
    result = process.run_process(
        "travelbook.settings.test",
        {"DATABASE_URL": f"postgresql://{user}@{host}:{port}/{settings_of['NAME']}"},
        "-c",
        NEXT_PROCESS,
        str(private_media),
        str(trip.id),
        str(m.FIXTURES / "landscape.jpg"),
        str(m.FIXTURES / "rotated.jpg"),
        same,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(process.last_line(result)) == {
        "revision": 2,
        "photos": [
            ["landscape.jpg", 960, 640, True, True, True],
            ["rotated.jpg", 640, 960, True, True, True],
        ],
        "replayed": True,
        "count": 2,
    }
    assert first.replayed is False
