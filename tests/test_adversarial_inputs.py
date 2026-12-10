"""Adversarial uploads and references (PR-30): what a hostile client sends,
and what the product does with it.

Every case of the brief is answered here from the contract, through the same
service and routes everybody uses. What is not a photo is refused per file and
nothing of it is stored, whatever its name and whatever its declared type; a
picture is judged by its bytes alone, so a right photo under a wrong name is
kept and stored under the form its bytes say; a bomb is refused before a
pixel is decoded; a damaged file is refused and does not touch the others of
its batch. A name is only a name: it never chooses where anything is written.
A reference is read only within one trip: another owner's photo is not there
to be found, and a reference of another shape is refused before anything is
looked up. The storage keys are the server's: no input of the client is ever
resolved against the storage.
"""

import uuid

import pytest
from django.conf import settings
from django.test import Client

from tests.test_assets_services import stored
from tests.tools import make_photos as m
from travelbook.core import refs
from travelbook.core.refs import Verdict
from travelbook.core.storage import LocalStorage, content_type, parse_key
from travelbook.trips import services
from travelbook.trips.models import Asset

pytestmark = pytest.mark.django_db

JSON = "application/json"
HTML = b"<!doctype html><html><body><script>fetch('/api/v1/trips')</script></body></html>"


class Upload:
    def __init__(self, name, data, content_type="application/octet-stream"):
        self.name = name
        self.size = len(data)
        self.content_type = content_type
        self._data = data

    def read(self, count=-1):
        return self._data if count < 0 else self._data[:count]


def add(user, trip, *files) -> services.Answer:
    return services.add_assets(user, trip.id, files, idempotency_key=str(uuid.uuid4()))


def verdicts(answer: services.Answer) -> dict[str, str]:
    """``{file name: refusal code}`` of a request that changed a trip."""
    return {item["name"]: item["code"] for item in answer.body["rejected"]}


# --- What is not a photo, under whatever name ---------------------------------------


@pytest.mark.parametrize(
    ("data", "name"),
    [
        (m.svg(), "vector.jpg"),
        (m.svg(), "vector.png"),
        (HTML, "report.jpg"),
        (m.gif(), "animated.jpg"),
        (m.bmp(), "bitmap.png"),
        (m.tiff(), "camera.jpg"),
        (b"", "empty.jpg"),
    ],
)
def test_what_is_not_a_photo_is_refused_whatever_it_is_named(trip, data, name):
    refused = verdicts(add(trip.owner, trip, Upload(name, data)))
    assert refused == {name: "not_a_photo"}
    assert Asset.objects.count() == 0


def test_a_batch_keeps_its_good_photo_and_refuses_the_rest_by_name(trip, private_media):
    answer = add(
        trip.owner,
        trip,
        Upload("good.jpg", m.fixture("landscape.jpg")),
        Upload("page.html", HTML),
        Upload("drawing.svg", m.svg()),
    )
    assert [photo["name"] for photo in answer.body["accepted"]] == ["good.jpg"]
    assert set(verdicts(answer).values()) == {"not_a_photo"}
    assert len(stored(private_media)) == 3


def test_a_payload_that_declares_itself_html_is_judged_by_its_bytes(trip, private_media):
    """A JPEG with the multipart part declaring ``text/html``: the declared
    type of a file is never looked at."""
    answer = add(trip.owner, trip, Upload("photo.jpg", m.fixture("landscape.jpg"), "text/html"))
    assert answer.status == 201
    assert verdicts(answer) == {}


# --- A right photo under a wrong name -------------------------------------------------


def test_a_jpeg_sent_under_a_png_name_is_kept_as_the_jpeg_it_is(trip, private_media):
    answer = add(trip.owner, trip, Upload("looking-like.png", m.fixture("landscape.jpg")))
    assert answer.status == 201
    (photo,) = answer.body["accepted"]
    assert photo["format"] == "jpeg"
    asset = Asset.objects.get()
    assert asset.original_key.endswith(".jpg")
    trip_id, category, _stem, suffix = parse_key(asset.original_key)
    assert (trip_id, category, suffix) == (str(trip.id), "original", "jpg")
    # And it is served as what it is, by the key the server made.
    assert content_type(suffix) == "image/jpeg"


def test_bytes_appended_to_a_photo_stay_with_the_original_alone(trip, private_media):
    """A PNG that carries a script behind its picture: the original keeps what
    was sent; nothing derived carries any of it (ADR-0033)."""
    payload = m.fixture("blocks.png") + b"\n<script>document.location</script>"
    answer = add(trip.owner, trip, Upload("blocks.png", payload))
    assert answer.status == 201
    asset = Asset.objects.get()
    with LocalStorage(settings.MEDIA_ROOT_PRIVATE).open(asset.proxy_key) as handle:
        proxy = handle.read()
    assert b"script" not in proxy.lower()
    with LocalStorage(settings.MEDIA_ROOT_PRIVATE).open(asset.original_key) as handle:
        assert handle.read() == payload


# --- The bomb, and the damaged file ----------------------------------------------------


def test_an_image_bomb_is_refused_before_anything_is_decoded(trip, private_media):
    """A header that promises a hundred million pixels: the size is read from
    the header alone and the file is refused without being decoded."""
    answer = add(trip.owner, trip, Upload("bomb.png", m.bomb()))
    assert verdicts(answer) == {"bomb.png": "too_many_pixels"}
    assert Asset.objects.count() == 0
    assert stored(private_media) == []


def test_a_truncated_photo_is_refused_and_the_rest_of_its_batch_is_kept(trip, private_media):
    cut = m.truncated(m.fixture("wide.jpg"))
    answer = add(
        trip.owner,
        trip,
        Upload("whole.jpg", m.fixture("landscape.jpg")),
        Upload("cut.jpg", cut),
    )
    assert [photo["name"] for photo in answer.body["accepted"]] == ["whole.jpg"]
    assert verdicts(answer) == {"cut.jpg": "corrupt"}


# --- The name of a file is never where anything is written ----------------------------


@pytest.mark.parametrize(
    "name", ["dir/../../escape.jpg", "..\\..\\escape.jpg", "/absolute.jpg", ".."]
)
def test_a_name_that_carries_a_path_is_refused_for_the_file(trip, name):
    """Whatever the client calls a file, the server never resolves it: a name
    that carries a path is refused for the file it came with, and nothing is
    stored."""
    answer = add(trip.owner, trip, Upload(name, m.fixture("landscape.jpg")))
    assert set(verdicts(answer).values()) == {"unsafe_name"}
    assert answer.body["accepted"] == []
    assert Asset.objects.count() == 0


@pytest.mark.parametrize("name", ["....jpg", "a..b.jpg", "con.jpg", "NUL.png"])
def test_a_flat_name_of_dots_or_a_device_is_a_name_alone_and_is_kept_safely(
    trip, private_media, name
):
    """Dots inside a name are not a traversal: the name is kept as the display
    name it is, and the file lives under a key the server made, of the grammar
    of the storage. The name never chooses where anything is written."""
    answer = add(trip.owner, trip, Upload(name, m.fixture("landscape.jpg")))
    assert answer.status == 201
    assert answer.body["accepted"][0]["name"] == name
    (asset,) = Asset.objects.all()
    for key_of in (asset.original_key, asset.proxy_key, asset.thumbnail_key):
        trip_id, _category, stem, _suffix = parse_key(key_of)
        assert trip_id == str(trip.id)
        assert uuid.UUID(stem)  # the name of the file is the server's, a UUID
    assert [entry.split("/", 2)[-1].rsplit(".", 1)[-1] for entry in stored(private_media)] == [
        "jpg",
        "jpg",
        "jpg",
    ]


def _raw_upload(trip, body):
    """A multipart body sent by hand, as a broken client writes it."""
    client = Client(enforce_csrf_checks=True)
    client.force_login(trip.owner)
    assert client.get("/api/v1/trips").status_code == 200
    csrf = client.cookies[settings.CSRF_COOKIE_NAME].value
    return client.post(
        f"/api/v1/trips/{trip.id}/assets",
        body,
        content_type="multipart/form-data; boundary=TravelBookBoundary9f3c",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
    )


def test_a_name_that_cannot_be_read_as_text_is_dropped_by_the_parser_and_answered(
    trip, private_media
):
    """A filename that carries a byte that is no UTF-8 at all — what a broken
    client sends by hand. The multipart parser of Django 5.2 skips a header
    line it cannot decode (``django/http/multipartparser.py``), so the whole
    part never becomes a file: alone in its request, the upload is answered
    400 as a request that carried no photos at all, and nothing is stored.
    Pinned as the code answers it; the silent drop in a batch is the open
    item of the evidence README."""
    body = (
        b"--TravelBookBoundary9f3c\r\n"
        b'Content-Disposition: form-data; name="files"; filename="ph\xffoto.jpg"\r\n'
        b"Content-Type: image/jpeg\r\n\r\n"
        + m.jpeg(77)
        + b"\r\n--TravelBookBoundary9f3c--\r\n"
    )
    response = _raw_upload(trip, body)
    assert response.status_code == 400
    assert response.json()["code"] == "invalid"
    assert Asset.objects.count() == 0
    assert stored(private_media) == []


def test_in_a_batch_the_dropped_part_gets_no_verdict_and_the_others_are_stored(
    trip, private_media
):
    """The same name inside a batch: the parser drops its part silently, so
    the dropped file gets no verdict — it is in neither the accepted nor the
    rejected — while the other files of the batch are stored as usual. That
    is against "accepted/rejected per file" (spec/02) and is recorded as an
    open item for the Lead, who rules it with the upload PR's owner in view
    (docs/evidence/pr-30/README.md, the open items)."""
    body = (
        b"--TravelBookBoundary9f3c\r\n"
        b'Content-Disposition: form-data; name="files"; filename="good.jpg"\r\n'
        b"Content-Type: image/jpeg\r\n\r\n"
        + m.fixture("landscape.jpg")
        + b"\r\n--TravelBookBoundary9f3c\r\n"
        b'Content-Disposition: form-data; name="files"; filename="ph\xffoto.jpg"\r\n'
        b"Content-Type: image/jpeg\r\n\r\n"
        + m.jpeg(77)
        + b"\r\n--TravelBookBoundary9f3c--\r\n"
    )
    response = _raw_upload(trip, body)
    assert response.status_code == 201
    answer = response.json()
    assert [photo["name"] for photo in answer["accepted"]] == ["good.jpg"]
    assert answer["rejected"] == []  # the dropped part: no verdict at all
    assert len(stored(private_media)) == 3
    (asset,) = Asset.objects.all()
    for key_of in (asset.original_key, asset.proxy_key, asset.thumbnail_key):
        parse_key(key_of)  # of the grammar, under this trip
        assert key_of.startswith(f"{trip.id}/")


# --- References: another owner's photo is not there to be found ------------------------


def another_trip_with_photo():
    """A second person, their trip, and one photo in it: the answer carries
    the photo's reference."""
    from django.contrib.auth import get_user_model

    other = get_user_model().objects.create_user("other-owner", password="x" * 12 + "y")
    foreign = services.create_trip(other, language="en", consent=True)
    answer = add(other, foreign, Upload("theirs.jpg", m.fixture("portrait.png")))
    (photo,) = answer.body["accepted"]
    return foreign, photo


def test_a_reference_to_another_owners_photo_is_not_a_record_of_this_trip(trip):
    _foreign, photo = another_trip_with_photo()
    resolution = refs.resolve(trip.id, refs.Ref.parse(photo["ref"]), revision=trip.current_revision)
    assert resolution.verdict is Verdict.DANGLING
    assert resolution.record is None


def test_a_reference_to_a_removed_photo_is_inactive_and_names_no_record(trip, private_media):
    answer = add(trip.owner, trip, Upload("gone.jpg", m.fixture("landscape.jpg")))
    (photo,) = answer.body["accepted"]
    services.remove_asset(trip.owner, trip.id, photo["asset_id"], idempotency_key=str(uuid.uuid4()))
    trip.refresh_from_db()
    resolution = refs.resolve(trip.id, refs.Ref.parse(photo["ref"]), revision=trip.current_revision)
    assert resolution.verdict is Verdict.INACTIVE


def test_a_photo_of_this_trip_resolves_for_its_owner_alone(trip, private_media):
    answer = add(trip.owner, trip, Upload("mine.jpg", m.fixture("landscape.jpg")))
    (photo,) = answer.body["accepted"]
    trip.refresh_from_db()
    resolution = refs.resolve(trip.id, refs.Ref.parse(photo["ref"]), revision=trip.current_revision)
    assert resolution.verdict is Verdict.RESOLVED
    assert resolution.record.id == uuid.UUID(photo["asset_id"])


# --- Malformed references in the inputs the API takes ----------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "asset:",
        "asset:" + "../..",
        "asset:" + "x" * 101,
        "plant:fern",
        "::",
        "asset",
        "asset:" + str(uuid.uuid4()) + "/traversal",
    ],
)
def test_a_reference_of_another_shape_is_refused_before_anything_is_looked_up(text):
    with pytest.raises(ValueError):
        refs.Ref.parse(text)


@pytest.mark.parametrize("path", ["../../secret.pdf", "asset:1234", f"{uuid.uuid4()}/pdf/x.pdf"])
def test_the_file_route_answers_404_for_a_key_of_another_shape(trip, path):
    client = Client(enforce_csrf_checks=True)
    client.force_login(trip.owner)
    response = client.get(f"/trips/{trip.id}/files/{path}")
    assert response.status_code == 404


def test_a_valid_key_of_another_trip_is_404_for_this_owner(trip, private_media):
    _foreign, photo = another_trip_with_photo()
    foreign_asset = Asset.objects.get(pk=photo["asset_id"])
    client = Client(enforce_csrf_checks=True)
    client.force_login(trip.owner)
    for key_of in (
        foreign_asset.original_key,
        foreign_asset.proxy_key,
        foreign_asset.thumbnail_key,
    ):
        response = client.get(f"/trips/{trip.id}/files/{key_of}")
        assert response.status_code == 404


def test_an_asset_or_job_id_that_is_a_reference_is_404_and_changes_nothing(trip):
    """``asset:<id>`` is not an id: the routes that name a record by its id
    refuse the reference shape, as everything else that is not there."""
    client = Client(enforce_csrf_checks=True)
    client.force_login(trip.owner)
    assert client.get("/api/v1/trips").status_code == 200
    csrf = client.cookies[settings.CSRF_COOKIE_NAME].value
    ident = f"asset:{uuid.uuid4()}"
    response = client.delete(
        f"/api/v1/trips/{trip.id}/assets/{ident}",
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
    )
    assert response.status_code == 404
    body = '{"job_id": "asset:' + str(uuid.uuid4()) + '"}'
    response = client.post(
        f"/api/v1/trips/{trip.id}/retry",
        body,
        content_type=JSON,
        HTTP_X_CSRFTOKEN=csrf,
        HTTP_IDEMPOTENCY_KEY=str(uuid.uuid4()),
    )
    assert response.status_code == 404
    response = client.get(f"/api/v1/trips/{trip.id}/assets?cursor=asset:{uuid.uuid4()}")
    assert response.status_code == 400
    assert response.json()["code"] == "invalid"
    assert Asset.objects.count() == 0


def test_a_trip_name_is_a_name_and_never_a_reference(trip):
    """``asset:...`` as the name of a trip is stored as the name it is: no
    input of a trip is resolved as a reference, so nothing can be injected
    through one."""
    named = services.create_trip(trip.owner, language="en", consent=True, name="asset:1234")
    assert named.name == "asset:1234"
