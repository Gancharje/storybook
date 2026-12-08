"""The API of the photos of a trip: ``/api/v1/trips/{id}/assets`` (list, add)
and ``/api/v1/trips/{id}/assets/{asset_id}`` (remove).

The clients here enforce the CSRF check, as the middleware does outside tests;
a token is taken from the cookie the first answer sets, which is what the
script of a page does. What is decided is the service's, and is tested there
(``tests/test_assets_services.py``): here it is what travels — the multipart
request, the headers, the shapes of the answers, and what the API does with a
file as the server hands it on. Every picture is drawn by
``tests/tools/make_photos.py``; the storage is a temporary directory.
"""

import hashlib
import io
import json
import uuid

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client, override_settings
from django.urls import reverse
from PIL import Image

from tests.tools import make_photos as m
from travelbook.core.storage import LocalStorage
from travelbook.trips import services
from travelbook.trips.models import ApiRequest, Asset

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
NOT_READ = {
    "code": "invalid",
    "message": "The request could not be read.",
    "details": None,
    "retryable": False,
}
PHOTO = {
    "asset_id",
    "ref",
    "name",
    "format",
    "width",
    "height",
    "byte_size",
    "content_hash",
    "status",
    "created_at",
    "thumbnail_url",
}
ANSWER = {"trip_id", "revision", "accepted", "rejected", "progress"}
VERDICT = {"name", "code", "message", "details", "retryable"}
BOUNDARY = "TravelBookBoundary9f3c"


def api(user=None) -> Client:
    client = Client(enforce_csrf_checks=True)
    if user is not None:
        client.force_login(user)
    return client


def token(client) -> str:
    """The CSRF token as the script of a page gets it: from the cookie."""
    assert client.get("/api/v1/trips").status_code in (200, 401)
    return client.cookies[settings.CSRF_COOKIE_NAME].value


def key() -> str:
    return str(uuid.uuid4())


class Sent(io.BytesIO):
    """A file as the test client sends it: bytes with a name and a type."""

    def __init__(self, name, data):
        super().__init__(data)
        self.name = name


def file(name, data=None) -> Sent:
    return Sent(name, m.fixture(name) if data is None else data)


def send(client, path, files, *, csrf, key=None, fields=None):
    """``POST`` the files in the field ``files``, as the page does."""
    headers = {"HTTP_X_CSRFTOKEN": csrf}
    if key is not None:
        headers["HTTP_IDEMPOTENCY_KEY"] = key
    return client.post(path, {**(fields or {}), "files": files}, **headers)


def assets_of(trip) -> str:
    return reverse("api_assets", args=[trip.id])


def assets_of_id(trip_id) -> str:
    return reverse("api_assets", args=[trip_id])


def asset_at(trip, asset_id) -> str:
    return reverse("api_asset", args=[trip.id, asset_id])


def asset_at_ids(trip_id, asset_id) -> str:
    return reverse("api_asset", args=[trip_id, asset_id])


def stored(root) -> list[str]:
    """Every file below the storage root, as its key."""
    return sorted(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file())


def stored_files(root) -> list:
    return [path for path in root.rglob("*") if path.is_file()]


def keys_of(asset) -> tuple[str, str, str]:
    return asset.original_key, asset.proxy_key, asset.thumbnail_key


def stored_bytes(key_of: str) -> bytes:
    with LocalStorage(settings.MEDIA_ROOT_PRIVATE).open(key_of) as handle:
        return handle.read()


def added_by_the_service(user, trip, *names) -> list[dict]:
    """Photos put in the trip without the API, for a test that is about
    another request."""
    answer = services.add_assets(
        user, trip.id, [file(name) for name in names], idempotency_key=key()
    )
    assert answer.status == 201
    return answer.body["accepted"]


def multipart(fields=(), files=(), boundary=BOUNDARY):
    """A multipart body by hand, and its content type: what the test client
    would not make — a file name with a path, files under other field names,
    more files than the server reads."""
    parts = []
    for name, value in fields:
        head = f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'
        parts.append(head.encode() + value.encode() + b"\r\n")
    for field, filename, data, kind in files:
        head = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'
            f"Content-Type: {kind}\r\n"
            "\r\n"
        )
        parts.append(head.encode() + data + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def noise(width=1800, height=1800) -> bytes:
    """A picture of noise: it does not compress, so its file is as large as a
    photo of a camera and does not fit what the server keeps in memory.
    The bytes come from a chain of sums: the same on every machine, and no
    source of random numbers is needed for a picture."""
    size = width * height
    raw = bytearray()
    block = b"noise of one test"
    while len(raw) < size:
        block = hashlib.sha256(block).digest()
        raw += block
    return m.encode(Image.frombytes("L", (width, height), bytes(raw[:size])), "PNG")


# --- One photo ----------------------------------------------------------------------


def test_a_photo_is_added_and_answered_with_what_it_is_and_where_the_trip_is(trip, private_media):
    maria = trip.owner
    client = api(maria)
    response = send(client, assets_of(trip), [file("landscape.jpg")], csrf=token(client), key=key())
    assert response.status_code == 201
    assert response["Content-Type"].startswith(JSON)
    assert response["Cache-Control"] == "private, no-store"
    assert "Idempotency-Key-Replayed" not in response
    body = response.json()
    assert set(body) == ANSWER
    assert (body["trip_id"], body["revision"], body["rejected"]) == (str(trip.id), 2, [])
    (photo,) = body["accepted"]
    assert set(photo) == PHOTO
    assert uuid.UUID(photo["asset_id"]) == Asset.objects.get().pk
    assert (photo["ref"], photo["name"], photo["format"]) == (
        f"asset:{photo['asset_id']}",
        "landscape.jpg",
        "jpeg",
    )
    assert (photo["width"], photo["height"], photo["status"]) == (960, 640, "ready")
    assert photo["byte_size"] == len(m.fixture("landscape.jpg")) == Asset.objects.get().byte_size
    assert photo["content_hash"] == hashlib.sha256(m.fixture("landscape.jpg")).hexdigest()
    assert photo["thumbnail_url"] == f"/trips/{trip.id}/files/{Asset.objects.get().thumbnail_key}"
    # The original and the proxy are not named anywhere in the answer.
    said = response.content.decode()
    assert "/original/" not in said and "/proxy/" not in said
    assert "original_key" not in said and "proxy_key" not in said
    assert body["progress"]["active"] == 1
    trip.refresh_from_db()
    assert (trip.current_revision, trip.phase) == (2, "draft")
    assert len(stored(private_media)) == 3


def test_the_original_is_what_was_sent_and_what_was_made_of_it_has_no_metadata(trip, private_media):
    sent = m.fixture("with_exif.jpg")
    camera = m.CAMERA.encode()
    assert camera in sent
    maria = trip.owner
    client = api(maria)
    response = send(
        client, assets_of(trip), [file("holiday.jpg", sent)], csrf=token(client), key=key()
    )
    assert response.status_code == 201
    asset = Asset.objects.get()
    original, proxy, thumbnail = keys_of(asset)
    # A key names its trip, its kind, and nothing the client sent.
    assert all(
        one.startswith(f"{trip.id}/{kind}/")
        for one, kind in zip(
            (original, proxy, thumbnail), ("original", "proxy", "thumbnail"), strict=True
        )
    )
    assert stored_bytes(original) == sent
    for made in (proxy, thumbnail):
        data = stored_bytes(made)
        assert data.startswith(b"\xff\xd8")
        assert camera not in data and m.COMMENT not in data and m.XMP not in data
        with Image.open(io.BytesIO(data)) as picture:
            assert not picture.getexif()
            # Only the writer's own JFIF header is there, and nothing of the
            # original: no EXIF, no colour profile, no comment, no XMP.
            assert not {"exif", "icc_profile", "comment", "xmp", "photoshop"} & set(picture.info)


def test_a_photo_taken_upright_is_answered_with_its_size_as_taken(trip, private_media):
    maria = trip.owner
    client = api(maria)
    response = send(client, assets_of(trip), [file("rotated.jpg")], csrf=token(client), key=key())
    assert response.status_code == 201
    photo = response.json()["accepted"][0]
    assert (photo["width"], photo["height"]) == (640, 960)
    asset = Asset.objects.get()
    assert (asset.width, asset.height) == (640, 960)
    with Image.open(io.BytesIO(stored_bytes(asset.thumbnail_key))) as picture:
        # The long side is the thumbnail's edge; the short one follows it.
        assert picture.format == "JPEG" and picture.size == (213, 320)


def test_a_photo_as_large_as_one_of_a_camera_arrives_whole(trip, private_media):
    """A file over what the server keeps in memory comes in through a
    temporary file; it is the same photo when it is stored."""
    big = noise()
    assert settings.FILE_UPLOAD_MAX_MEMORY_SIZE < len(big) < 4 * 1024 * 1024
    maria = trip.owner
    client = api(maria)
    response = send(
        client, assets_of(trip), [file("large.png", big)], csrf=token(client), key=key()
    )
    assert response.status_code == 201
    asset = Asset.objects.get()
    assert (asset.byte_size, asset.width, asset.height) == (len(big), 1800, 1800)
    assert stored_bytes(asset.original_key) == big


def test_a_route_answers_with_a_trailing_slash_as_well(trip):
    maria = trip.owner
    client = api(maria)
    csrf = token(client)
    path = assets_of(trip)
    assert send(client, path + "/", [file("tiny.png")], csrf=csrf, key=key()).status_code == 201
    (asset,) = Asset.objects.all()
    one = asset_at(trip, asset.id)
    both = client.delete(one + "/", HTTP_X_CSRFTOKEN=csrf, HTTP_IDEMPOTENCY_KEY=key())
    assert both.status_code == 200
    assert client.delete(one, HTTP_X_CSRFTOKEN=csrf, HTTP_IDEMPOTENCY_KEY=key()).status_code == 404


# --- A batch ------------------------------------------------------------------------


def test_the_files_of_a_batch_keep_their_order_and_each_is_answered_on_its_own(trip, private_media):
    maria = trip.owner
    client = api(maria)
    files = [
        file("landscape.jpg"),
        file("broken.png", m.damaged(m.fixture("portrait.png"))),
        file("drawing.jpg", m.svg()),
        file("portrait.png"),
    ]
    response = send(client, assets_of(trip), files, csrf=token(client), key=key())
    assert response.status_code == 201
    body = response.json()
    assert [photo["name"] for photo in body["accepted"]] == ["landscape.jpg", "portrait.png"]
    assert [photo["name"] for photo in body["rejected"]] == ["broken.png", "drawing.jpg"]
    assert [verdict["code"] for verdict in body["rejected"]] == ["corrupt", "not_a_photo"]
    for verdict in body["rejected"]:
        assert set(verdict) == VERDICT
        assert verdict["message"] and verdict["details"] is None
        assert verdict["retryable"] is False
    # The two that were taken stand in the order in which they came.
    assert [asset.name for asset in services.assets_ready(trip)] == [
        "landscape.jpg",
        "portrait.png",
    ]
    assert len(stored(private_media)) == 6


def test_a_file_over_the_size_limit_is_refused_on_its_own_and_the_rest_is_taken(
    trip, private_media
):
    with override_settings(MAX_IMAGE_BYTES=4000):
        maria = User.objects.create_user("maria", password=PHRASE)
        small = services.create_trip(maria, language="en", consent=True)
        client = api(maria)
        files = [file("landscape.jpg"), file("tiny.png"), file("portrait.png")]
        response = send(client, assets_of(small), files, csrf=token(client), key=key())
    assert response.status_code == 201
    body = response.json()
    assert [photo["name"] for photo in body["accepted"]] == ["tiny.png"]
    assert [(one["name"], one["code"], one["retryable"]) for one in body["rejected"]] == [
        ("landscape.jpg", "too_large", False),
        ("portrait.png", "too_large", False),
    ]
    assert (
        body["rejected"][0]["message"] == "This file is larger than the 3.9 KiB a photo may have."
    )
    assert body["progress"]["max_image_bytes"] == 4000
    assert len(stored(private_media)) == 3


def test_more_files_than_a_batch_holds_are_refused_whole(trip, private_media):
    maria = trip.owner
    client = api(maria)
    response = send(
        client,
        assets_of(trip),
        [file("tiny.png")] * (services.UPLOAD_BATCH_MAX_FILES + 1),
        csrf=token(client),
        key=key(),
    )
    assert response.status_code == 400
    assert (response.json()["code"], response.json()["message"]) == (
        "invalid",
        services.LIMIT_MESSAGE,
    )
    assert Asset.objects.count() == 0 and stored(private_media) == []


def test_a_request_without_a_file_is_refused(trip):
    maria = trip.owner
    client = api(maria)
    response = client.post(
        assets_of(trip),
        {"expected_revision": "1"},
        HTTP_X_CSRFTOKEN=token(client),
        HTTP_IDEMPOTENCY_KEY=key(),
    )
    assert response.status_code == 400
    assert (response.json()["code"], response.json()["message"]) == (
        "invalid",
        services.NO_FILES_MESSAGE,
    )
    assert Asset.objects.count() == 0


def test_every_file_of_the_body_is_taken_whatever_its_field_was_named(trip, private_media):
    maria = trip.owner
    client = api(maria)
    same = key()
    body, content_type = multipart(
        fields=[("expected_revision", "1")],
        files=[
            ("files", "landscape.jpg", m.fixture("landscape.jpg"), "image/jpeg"),
            ("photo", "portrait.png", m.fixture("portrait.png"), "image/png"),
            ("a", "tiny.png", m.fixture("tiny.png"), "image/png"),
        ],
    )
    response = client.post(
        assets_of(trip),
        body,
        content_type=content_type,
        HTTP_X_CSRFTOKEN=token(client),
        HTTP_IDEMPOTENCY_KEY=same,
    )
    assert response.status_code == 201
    assert [photo["name"] for photo in response.json()["accepted"]] == [
        "landscape.jpg",
        "portrait.png",
        "tiny.png",
    ]
    assert len(stored(private_media)) == 9


def test_a_file_name_with_a_path_is_kept_as_its_base_name_and_nothing_is_written_outside(
    trip, private_media, tmp_path
):
    """The server takes the path out of a file name before the API sees it:
    the photo is kept under its base name, under a key the server made, and no
    file of the request is written anywhere but in the storage of the trip."""
    maria = trip.owner
    client = api(maria)
    sent = m.fixture("landscape.jpg")
    body, content_type = multipart(
        files=[("files", "../../outside.jpg", sent, "image/jpeg")],
    )
    response = client.post(
        assets_of(trip),
        body,
        content_type=content_type,
        HTTP_X_CSRFTOKEN=token(client),
        HTTP_IDEMPOTENCY_KEY=key(),
    )
    assert response.status_code == 201
    (photo,) = response.json()["accepted"]
    assert photo["name"] == "outside.jpg"
    asset = Asset.objects.get()
    assert stored_bytes(asset.original_key) == sent
    written = [path for path in tmp_path.rglob("*") if path.is_file()]
    assert len(written) == 3
    assert all(private_media in path.parents for path in written)
    assert not (tmp_path / "outside.jpg").exists()
    assert not (tmp_path.parent / "outside.jpg").exists()


def test_a_file_part_that_names_no_file_is_dropped_by_the_server_before_the_api(
    trip, private_media
):
    maria = trip.owner
    client = api(maria)
    body, content_type = multipart(
        files=[
            ("files", "landscape.jpg", m.fixture("landscape.jpg"), "image/jpeg"),
            ("files", "..", m.fixture("portrait.png"), "image/png"),
        ],
    )
    response = client.post(
        assets_of(trip),
        body,
        content_type=content_type,
        HTTP_X_CSRFTOKEN=token(client),
        HTTP_IDEMPOTENCY_KEY=key(),
    )
    assert response.status_code == 201
    assert [photo["name"] for photo in response.json()["accepted"]] == ["landscape.jpg"]
    assert len(stored(private_media)) == 3


def test_a_body_that_is_not_multipart_is_refused(trip, private_media):
    maria = trip.owner
    client = api(maria)
    path = assets_of(trip)
    csrf = token(client)
    for data, content_type in (
        (json.dumps({"files": "landscape.jpg"}), JSON),
        ("files=landscape.jpg", "application/x-www-form-urlencoded"),
        (b"", "text/plain"),
    ):
        response = client.post(
            path, data, content_type=content_type, HTTP_X_CSRFTOKEN=csrf, HTTP_IDEMPOTENCY_KEY=key()
        )
        assert response.status_code == 400
        assert response.json()["message"] == "Send the photos as multipart/form-data."
    assert Asset.objects.count() == 0 and stored(private_media) == []


MALFORMED = [
    pytest.param(b"not a multipart body at all", id="no boundary"),
    pytest.param(
        b'--OtherBoundary\r\nContent-Disposition: form-data; name="files"; '
        b'filename="a.jpg"\r\n\r\nx\r\n--OtherBoundary--\r\n',
        id="another boundary",
    ),
    pytest.param(
        f"--{BOUNDARY}\r\nno disposition here\r\n\r\nx\r\n--{BOUNDARY}--\r\n".encode(),
        id="no disposition",
    ),
    pytest.param(
        f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="files"\r\n\r\n'.encode(),
        id="cut off",
    ),
    pytest.param(b"\xff\xfe\x00\x01\x02", id="not text"),
]


@pytest.mark.parametrize("body", MALFORMED)
def test_a_body_that_is_not_a_well_formed_multipart_is_refused_and_nothing_is_stored(
    trip, private_media, body
):
    """The server finds no file in such a body; the API says so as it does for
    a request without a file."""
    maria = trip.owner
    client = api(maria)
    response = client.post(
        assets_of(trip),
        body,
        content_type=f"multipart/form-data; boundary={BOUNDARY}",
        HTTP_X_CSRFTOKEN=token(client),
        HTTP_IDEMPOTENCY_KEY=key(),
    )
    assert response.status_code == 400
    assert (response.json()["code"], response.json()["message"]) == (
        "invalid",
        services.NO_FILES_MESSAGE,
    )
    assert Asset.objects.count() == 0 and stored(private_media) == []


def test_more_files_than_the_server_reads_are_refused_by_the_server(trip):
    maria = trip.owner
    client = api(maria)
    tiny = m.fixture("tiny.png")
    body, content_type = multipart(
        files=[("files", f"tiny-{number}.png", tiny, "image/png") for number in range(101)]
    )
    response = client.post(
        assets_of(trip),
        body,
        content_type=content_type,
        HTTP_X_CSRFTOKEN=token(client),
        HTTP_IDEMPOTENCY_KEY=key(),
    )
    assert response.status_code == 400
    assert response.json() == NOT_READ
    assert Asset.objects.count() == 0


# --- The key of a request ------------------------------------------------------------


MISSING = object()


@pytest.mark.parametrize(
    "bad", [MISSING, "", "a b", "x" * 129], ids=["none", "empty", "space", "long"]
)
def test_a_request_without_a_well_formed_key_is_refused_and_nothing_is_stored(
    trip, private_media, bad
):
    maria = trip.owner
    client = api(maria)
    headers = {"HTTP_X_CSRFTOKEN": token(client)}
    if bad is not MISSING:
        headers["HTTP_IDEMPOTENCY_KEY"] = bad
    response = client.post(assets_of(trip), {"files": [file("landscape.jpg")]}, **headers)
    assert response.status_code == 400
    body = response.json()
    assert (body["code"], body["message"]) == ("invalid", services.KEY_MESSAGE)
    assert list(body["details"]) == ["Idempotency-Key"]
    assert Asset.objects.count() == 0 and stored(private_media) == []


def test_a_request_sent_again_under_its_key_is_answered_as_before_and_marked(trip, private_media):
    maria = trip.owner
    client = api(maria)
    csrf, same = token(client), key()
    path = assets_of(trip)
    first = send(client, path, [file("landscape.jpg")], csrf=csrf, key=same)
    again = send(client, path, [file("landscape.jpg")], csrf=csrf, key=same)
    assert (first.status_code, again.status_code) == (201, 201)
    assert again.json() == first.json()
    assert again["Idempotency-Key-Replayed"] == "true"
    assert "Idempotency-Key-Replayed" not in first
    assert Asset.objects.count() == 1 and ApiRequest.objects.count() == 1
    assert len(stored(private_media)) == 3


def test_a_key_used_again_for_another_request_is_a_conflict(trip, private_media):
    maria = trip.owner
    client = api(maria)
    csrf, same = token(client), key()
    path = assets_of(trip)
    assert send(client, path, [file("landscape.jpg")], csrf=csrf, key=same).status_code == 201
    other = send(client, path, [file("portrait.png")], csrf=csrf, key=same)
    assert other.status_code == 409
    body = other.json()
    assert (body["code"], body["message"]) == (
        "conflict",
        "This Idempotency-Key was used for another request.",
    )
    assert list(body["details"]) == ["Idempotency-Key"]
    assert Asset.objects.count() == 1 and len(stored(private_media)) == 3


# --- The revision the caller saw ----------------------------------------------------


def test_the_revision_the_caller_saw_is_sent_as_a_field_of_the_body(trip, private_media):
    maria = trip.owner
    client = api(maria)
    csrf = token(client)
    path = assets_of(trip)
    first = send(
        client,
        path,
        [file("landscape.jpg")],
        csrf=csrf,
        key=key(),
        fields={"expected_revision": "1"},
    )
    assert first.status_code == 201
    stale = send(
        client,
        path,
        [file("portrait.png")],
        csrf=csrf,
        key=key(),
        fields={"expected_revision": "1"},
    )
    assert stale.status_code == 409
    body = stale.json()
    assert (body["code"], body["message"]) == (
        "conflict",
        "The trip changed since this request was made.",
    )
    assert body["details"] == {"revision": 2, "expected_revision": 1}
    assert Asset.objects.count() == 1 and len(stored(private_media)) == 3


@pytest.mark.parametrize("bad", ["abc", "0", "1.5", " 1", "1 ", "999999", "x" * 400])
def test_a_revision_that_is_not_a_revision_number_is_refused(trip, bad):
    maria = trip.owner
    client = api(maria)
    response = send(
        client,
        assets_of(trip),
        [file("landscape.jpg")],
        csrf=token(client),
        key=key(),
        fields={"expected_revision": bad},
    )
    assert response.status_code == 400
    body = response.json()
    assert (body["code"], body["message"]) == ("invalid", services.EXPECTED_REVISION_MESSAGE)
    assert list(body["details"]) == ["expected_revision"]
    assert Asset.objects.count() == 0


# --- Who may ------------------------------------------------------------------------


def test_without_a_session_the_answer_is_401_in_the_error_shape(trip):
    """The server asks for the CSRF token of a session before the API asks for
    the session: a visitor without the cookie of a session is answered 403, a
    visitor with it — 401. Neither adds a photo."""
    client = api()
    without_cookie = client.post(assets_of(trip), {"files": [file("landscape.jpg")]})
    assert (without_cookie.status_code, without_cookie.json()["code"]) == (403, "csrf_failed")
    response = client.post(
        assets_of(trip),
        {"files": [file("landscape.jpg")]},
        HTTP_X_CSRFTOKEN=token(client),
        HTTP_IDEMPOTENCY_KEY=key(),
    )
    assert response.status_code == 401
    assert response.json() == UNAUTHENTICATED
    assert Asset.objects.count() == 0


def test_a_state_change_without_the_csrf_token_is_refused_in_the_error_shape(trip):
    response = api(trip.owner).post(
        assets_of(trip),
        {"files": [file("landscape.jpg")]},
        HTTP_IDEMPOTENCY_KEY=key(),
    )
    assert response.status_code == 403
    body = response.json()
    assert (body["code"], body["retryable"]) == ("csrf_failed", False)
    assert Asset.objects.count() == 0


def test_the_trip_of_nobody_else_is_404_and_not_told_from_a_trip_that_is_not(trip):
    maria = trip.owner
    peter = User.objects.create_user("peter", password=PHRASE)
    client = api(peter)
    csrf = token(client)
    asset = added_by_the_service(maria, trip, "landscape.jpg")[0]
    no_trip = uuid.uuid4()
    no_photo = uuid.uuid4()
    for trip_id, asset_id in ((trip.id, asset["asset_id"]), (no_trip, no_photo)):
        path = assets_of_id(trip_id)
        one = asset_at_ids(trip_id, asset_id)
        listed = client.get(path)
        added = send(client, path, [file("portrait.png")], csrf=csrf, key=key())
        removed = client.delete(one, HTTP_X_CSRFTOKEN=csrf, HTTP_IDEMPOTENCY_KEY=key())
        # One answer for "somebody else's" and "not there", the same every time.
        assert (listed.status_code, added.status_code, removed.status_code) == (404, 404, 404)
        assert listed.content == added.content == removed.content
        assert json.loads(listed.content) == {
            "code": "not_found",
            "message": "Not found.",
            "details": None,
            "retryable": False,
        }
        assert client.get(asset["thumbnail_url"]).status_code == 404
    assert Asset.objects.filter(active=True).count() == 1


# --- The list -----------------------------------------------------------------------


def test_the_photos_are_listed_oldest_first_with_a_thumbnail_and_never_the_original(trip):
    maria = trip.owner
    added_by_the_service(maria, trip, "landscape.jpg", "rotated.jpg", "tiny.png")
    client = api(maria)
    response = client.get(assets_of(trip))
    assert response.status_code == 200
    assert response["Cache-Control"] == "private, no-store"
    body = response.json()
    assert set(body) == {"trip_id", "revision", "progress", "assets", "next_cursor"}
    assert (body["trip_id"], body["revision"], body["next_cursor"]) == (str(trip.id), 2, None)
    assert [set(photo) for photo in body["assets"]] == [PHOTO] * 3
    assert [photo["name"] for photo in body["assets"]] == [
        "landscape.jpg",
        "rotated.jpg",
        "tiny.png",
    ]
    said = response.content.decode()
    assert "/original/" not in said and "/proxy/" not in said
    for photo in body["assets"]:
        assert photo["thumbnail_url"].startswith(f"/trips/{trip.id}/files/")
        assert "/thumbnail/" in photo["thumbnail_url"]


def test_the_thumbnail_the_list_names_is_served_to_its_owner_alone(trip):
    maria = trip.owner
    photo = added_by_the_service(maria, trip, "landscape.jpg")[0]
    response = api(maria).get(photo["thumbnail_url"])
    assert response.status_code == 200
    assert response["Content-Type"] == "image/jpeg"
    assert response["Content-Disposition"].startswith("attachment; ")
    assert response["X-Content-Type-Options"] == "nosniff"
    with Image.open(io.BytesIO(b"".join(response.streaming_content))) as picture:
        assert picture.format == "JPEG" and max(picture.size) == 320


def test_the_list_takes_a_limit_and_a_cursor(trip):
    maria = trip.owner
    added_by_the_service(maria, trip, "landscape.jpg", "rotated.jpg", "tiny.png")
    client = api(maria)
    path = assets_of(trip)
    page = client.get(path, {"limit": 2}).json()
    assert [photo["name"] for photo in page["assets"]] == ["landscape.jpg", "rotated.jpg"]
    assert page["next_cursor"] == page["assets"][-1]["asset_id"]
    rest = client.get(path, {"limit": 2, "cursor": page["next_cursor"]}).json()
    assert ([photo["name"] for photo in rest["assets"]], rest["next_cursor"]) == (
        ["tiny.png"],
        None,
    )


@pytest.mark.parametrize(
    ("query", "field"),
    [
        ({"limit": "0"}, "limit"),
        ({"limit": "201"}, "limit"),
        ({"limit": "abc"}, "limit"),
        ({"cursor": "not-a-uuid"}, "cursor"),
        ({"cursor": str(uuid.uuid4())}, "cursor"),
    ],
)
def test_a_limit_or_a_cursor_outside_its_bounds_is_refused(trip, query, field):
    client = api(trip.owner)
    response = client.get(assets_of(trip), query)
    assert response.status_code == 400
    assert list(response.json()["details"]) == [field]


def test_the_list_says_nothing_of_an_empty_trip(trip):
    response = api(trip.owner).get(assets_of(trip))
    assert response.status_code == 200
    assert response.json()["assets"] == []


# --- Removal ------------------------------------------------------------------------


def test_a_photo_is_removed_by_delete_and_answered_with_the_trip(trip, private_media):
    maria = trip.owner
    asset = added_by_the_service(maria, trip, "landscape.jpg")[0]
    client = api(maria)
    csrf, same = token(client), key()
    path = asset_at(trip, asset["asset_id"])
    response = client.delete(path, HTTP_X_CSRFTOKEN=csrf, HTTP_IDEMPOTENCY_KEY=same)
    assert response.status_code == 200
    assert response["Cache-Control"] == "private, no-store"
    body = response.json()
    assert body == {
        "trip_id": str(trip.id),
        "asset_id": asset["asset_id"],
        "removed": True,
        "revision": 3,
        "progress": body["progress"],
    }
    assert body["progress"]["active"] == 0
    stored = Asset.objects.get()
    assert (stored.active, stored.removed_at is not None) == (False, True)
    # The row stays and says removed; its three files are gone.
    assert stored_files(private_media) == []
    assert client.get(assets_of(trip)).json()["assets"] == []
    # Sent again under its key: the same answer, marked, and no other change.
    again = client.delete(path, HTTP_X_CSRFTOKEN=csrf, HTTP_IDEMPOTENCY_KEY=same)
    assert (again.status_code, again.json(), again["Idempotency-Key-Replayed"]) == (
        200,
        body,
        "true",
    )
    # Under another key it is a photo that is not there any more.
    assert client.delete(path, HTTP_X_CSRFTOKEN=csrf, HTTP_IDEMPOTENCY_KEY=key()).status_code == 404


def test_the_revision_the_caller_saw_is_sent_as_a_header_of_a_removal(trip, private_media):
    maria = trip.owner
    photos = added_by_the_service(maria, trip, "landscape.jpg", "portrait.png")
    client = api(maria)
    csrf = token(client)
    path = asset_at(trip, photos[0]["asset_id"])
    headers = {"HTTP_X_CSRFTOKEN": csrf, "HTTP_IDEMPOTENCY_KEY": key()}
    stale = client.delete(path, HTTP_EXPECTED_REVISION="1", **headers)
    assert stale.status_code == 409
    assert stale.json()["details"] == {"revision": 2, "expected_revision": 1}
    bad = client.delete(path, HTTP_EXPECTED_REVISION="soon", **headers)
    assert bad.status_code == 400
    assert list(bad.json()["details"]) == ["expected_revision"]
    assert Asset.objects.filter(active=True).count() == 2
    assert len(stored_files(private_media)) == 6
    taken = client.delete(path, HTTP_EXPECTED_REVISION="2", **headers)
    assert taken.status_code == 200
    assert taken.json()["revision"] == 3


def test_a_removal_without_the_csrf_token_or_a_key_is_refused(trip, private_media):
    maria = trip.owner
    photos = added_by_the_service(maria, trip, "landscape.jpg")
    client = api(maria)
    path = asset_at(trip, photos[0]["asset_id"])
    without_token = client.delete(path, HTTP_IDEMPOTENCY_KEY=key())
    assert (without_token.status_code, without_token.json()["code"]) == (403, "csrf_failed")
    without_key = client.delete(path, HTTP_X_CSRFTOKEN=token(client))
    assert without_key.status_code == 400
    assert list(without_key.json()["details"]) == ["Idempotency-Key"]
    assert Asset.objects.filter(active=True).count() == 1
    assert len(stored_files(private_media)) == 3


def test_without_a_session_a_removal_is_401_in_the_error_shape(trip):
    maria = trip.owner
    photos = added_by_the_service(maria, trip, "landscape.jpg")
    client = api()
    path = asset_at(trip, photos[0]["asset_id"])
    without_cookie = client.delete(path, HTTP_IDEMPOTENCY_KEY=key())
    assert (without_cookie.status_code, without_cookie.json()["code"]) == (403, "csrf_failed")
    response = client.delete(path, HTTP_X_CSRFTOKEN=token(client), HTTP_IDEMPOTENCY_KEY=key())
    assert (response.status_code, response.json()) == (401, UNAUTHENTICATED)
    assert Asset.objects.filter(active=True).count() == 1


# --- What the routes do not do ------------------------------------------------------


def test_what_the_routes_do_not_do_is_405_with_what_they_do(trip):
    client = api(trip.owner)
    csrf = token(client)
    headers = {"HTTP_X_CSRFTOKEN": csrf, "HTTP_IDEMPOTENCY_KEY": key()}
    for method in ("put", "patch", "delete"):
        response = getattr(client, method)(assets_of(trip), **headers)
        assert response.status_code == 405
        assert response["Allow"] == "GET, HEAD, OPTIONS, POST"
        assert response.json() == {
            "code": "method_not_allowed",
            "message": "Method not allowed. Allowed: GET, HEAD, OPTIONS, POST.",
            "details": None,
            "retryable": False,
        }
    photo = uuid.uuid4()
    for method in ("get", "post", "put", "patch"):
        path = asset_at(trip, photo)
        response = getattr(client, method)(path, **headers)
        assert response.status_code == 405
        assert response["Allow"] == "DELETE, OPTIONS"
        assert response.json()["message"] == "Method not allowed. Allowed: DELETE, OPTIONS."
    assert Asset.objects.count() == 0
