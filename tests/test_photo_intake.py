"""PostgreSQL integration tests for independent PR-04 intake."""

import io

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from travelbook.core.errors import ApiError
from travelbook.core.storage import LocalStorage
from travelbook.trips import assets, services
from travelbook.trips.models import Asset, UploadBatch

pytestmark = pytest.mark.django_db


def upload(name="photo.jpg", color="blue"):
    out = io.BytesIO()
    Image.new("RGB", (40, 30), color).save(out, "JPEG")
    return SimpleUploadedFile(name, out.getvalue(), content_type="image/jpeg")


def submit(trip, files, key="batch-1", revision=1):
    return assets.upload_batch(trip.owner, trip.id, files, key=key, revision=revision)


def test_persistence_replay_and_original(trip, private_media):
    image = upload()
    original = image.read()
    image.seek(0)
    first = submit(trip, [image])
    assert first["active_count"] == 1
    assert submit(trip, [upload()]) == first
    assert Asset.objects.filter(trip=trip).count() == 1
    row = Asset.objects.get(trip=trip)
    storage = LocalStorage(private_media)
    with storage.open(row.original_key) as handle:
        assert handle.read() == original
    assert storage.exists(row.proxy_key)
    assert storage.exists(row.thumbnail_key)
    assert UploadBatch.objects.filter(trip=trip).count() == 1


def test_replay_conflict(trip):
    submit(trip, [upload()])
    with pytest.raises(ApiError) as error:
        submit(trip, [upload(color="red")])
    assert error.value.status == 409


def test_per_file_error_and_duplicate_retained(trip):
    result = submit(trip, [
        upload(), SimpleUploadedFile("bad.jpg", b"bad"), upload(),
    ])
    assert [entry["status"] for entry in result["items"]] == [
        "accepted", "rejected", "accepted",
    ]
    assert result["active_count"] == 2
    assert Asset.objects.filter(trip=trip).count() == 2


def test_photo_cap_and_project_quota(trip, settings):
    settings.MAX_PHOTOS = 1
    result = submit(trip, [upload(), upload()])
    assert result["items"][1]["code"] == "photo_limit"
    assert result["active_count"] == 1
    settings.MAX_PHOTOS = 200
    settings.MAX_PROJECT_BYTES = 1
    result = submit(trip, [upload()], key="batch-2")
    assert result["items"][0]["code"] == "project_byte_limit"


def test_owner_scope_and_cursor(trip, django_user_model):
    stranger = django_user_model.objects.create_user("stranger")
    foreign = services.create_trip(stranger, language="en", consent=True)
    submit(trip, [upload(), upload()])
    first = assets.list_assets(trip.owner, trip.id, limit=1)
    second = assets.list_assets(trip.owner, trip.id, after=first["next"], limit=1)
    assert first["assets"][0]["asset_id"] != second["assets"][0]["asset_id"]
    assert second["next"] is None
    with pytest.raises(ApiError) as error:
        assets.list_assets(stranger, trip.id)
    assert error.value.status == 404
    assert assets.list_assets(stranger, foreign.id)["assets"] == []


def test_remove_bumps_revision(trip):
    result = submit(trip, [upload()])
    asset_id = result["items"][0]["asset"]["asset_id"]
    removed = assets.remove_asset(trip.owner, trip.id, asset_id, revision=1)
    assert removed["revision"] == 2
    assert not Asset.objects.get(pk=asset_id).active
    assert assets.list_assets(trip.owner, trip.id)["assets"] == []
    with pytest.raises(ApiError) as error:
        submit(trip, [upload()], key="new")
    assert error.value.status == 409
