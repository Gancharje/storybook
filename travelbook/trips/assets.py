"""Transactional intake; no provider call, selection or public media URL."""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import uuid

from django.conf import settings
from django.db import transaction
from django.db.models import Sum

from travelbook.core.errors import conflict, invalid, not_found, too_large
from travelbook.core.storage import LocalStorage
from travelbook.trips import limits, services
from travelbook.trips.models import Asset, Phase, Revision, Trip, UploadBatch
from travelbook.trips.photo_normalization import PhotoError, normalize_photo

MAX_BATCH_FILES = 8
DEFAULT_PROJECT_BYTES = 2 * 1024**3
KEY = re.compile(r"[A-Za-z0-9_-]{1,100}")


def _fingerprint(files, revision, byte_cap):
    """Hash the exact ordered upload bodies without trusting client MIME."""
    entries = []
    total = 0
    for upload in files:
        digest = hashlib.sha256()
        size = 0
        for chunk in upload.chunks():
            total += len(chunk)
            size += len(chunk)
            if total > byte_cap:
                raise too_large("Upload batch exceeds its byte limit.")
            digest.update(chunk)
        upload.seek(0)
        entries.append([upload.name, size, digest.hexdigest()])
    material = json.dumps([revision, entries], ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(material.encode()).hexdigest()


def _owned_locked(user, trip_id):
    owned = services.get_trip(user, trip_id)
    try:
        return Trip.objects.select_for_update().get(pk=owned.pk, owner=user, active=True)
    except Trip.DoesNotExist:
        raise not_found() from None


def _current(trip, revision):
    if type(revision) is not int or revision != trip.current_revision:
        raise conflict("The trip changed.", {"revision": trip.current_revision})
    if trip.phase not in (Phase.DRAFT, Phase.INGESTING):
        raise conflict("The photo snapshot is sealed.")
    return Revision.objects.get(trip=trip, number=revision)


def asset_payload(asset):
    return {
        "asset_id": str(asset.id),
        "name": asset.name,
        "width": asset.width,
        "height": asset.height,
        "mime": asset.mime,
        "bytes": asset.byte_count,
        "revision": asset.revision,
        "status": "normalized",
        "thumbnail_url": f"/trips/{asset.trip_id}/assets/{asset.id}/thumbnail/",
    }


def upload_batch(user, trip_id, files, *, key, revision):
    """1–8 files, exact replay, per-file errors, no silent duplicate removal.

    The trip row serializes all writers. Files are staged in private storage
    before the database commit; on an ordinary failure remove new files.
    Crash-orphan reconciliation is a later PR-30 responsibility.
    """
    services.get_trip(user, trip_id)
    if not isinstance(key, str) or not KEY.fullmatch(key):
        raise invalid("Provide a valid Idempotency-Key.")
    if type(revision) is not int or revision < 1:
        raise invalid("Provide expected_revision.")
    if not 1 <= len(files) <= MAX_BATCH_FILES:
        raise invalid("Upload between one and eight photos in each batch.")
    fingerprint = _fingerprint(files, revision, MAX_BATCH_FILES * settings.MAX_IMAGE_BYTES)
    storage = LocalStorage(settings.MEDIA_ROOT_PRIVATE)
    written = []
    try:
        with transaction.atomic(durable=True):
            trip = _owned_locked(user, trip_id)
            prior = UploadBatch.objects.filter(trip=trip, key=key).first()
            if prior is not None:
                if prior.fingerprint != fingerprint:
                    raise conflict("Idempotency key was already used for a different request.")
                return prior.result

            snapshot = _current(trip, revision)
            caps = limits.load(snapshot.limits)
            photo_cap = min(200, settings.MAX_PHOTOS, caps.max_photos)
            max_bytes = min(settings.MAX_IMAGE_BYTES, caps.max_image_bytes)
            max_pixels = min(settings.MAX_IMAGE_PIXELS, caps.max_image_pixels)
            project_bytes = getattr(settings, "MAX_PROJECT_BYTES", DEFAULT_PROJECT_BYTES)
            if type(project_bytes) is not int or project_bytes <= 0:
                raise RuntimeError("Invalid project storage limit")
            count = Asset.objects.filter(trip=trip, active=True).count()
            used = (
                Asset.objects.filter(trip=trip).aggregate(total=Sum("stored_bytes"))["total"] or 0
            )
            items = []
            for index, upload in enumerate(files):
                try:
                    if count >= photo_cap:
                        raise PhotoError("photo_limit")
                    photo = normalize_photo(
                        upload,
                        name=upload.name,
                        max_bytes=max_bytes,
                        max_pixels=max_pixels,
                    )
                    if used + photo.storage_bytes > project_bytes:
                        raise PhotoError("project_byte_limit")
                except PhotoError as error:
                    items.append({"index": index, "status": "rejected", "code": error.code})
                    continue

                original = storage.save(trip.id, "original", photo.original, photo.suffix)
                written.append(original)
                proxy = storage.save(trip.id, "proxy", photo.proxy, "jpg")
                written.append(proxy)
                thumb = storage.save(trip.id, "thumbnail", photo.thumbnail, "jpg")
                written.append(thumb)
                asset = Asset.objects.create(
                    trip=trip,
                    revision=revision,
                    name=photo.name,
                    mime=photo.mime,
                    sha256=photo.sha256,
                    proxy_sha256=photo.proxy_sha256,
                    width=photo.width,
                    height=photo.height,
                    byte_count=len(photo.original),
                    stored_bytes=photo.storage_bytes,
                    original_key=original,
                    proxy_key=proxy,
                    thumbnail_key=thumb,
                )
                count += 1
                used += photo.storage_bytes
                items.append({"index": index, "status": "accepted", "asset": asset_payload(asset)})
            if written and trip.phase == Phase.DRAFT:
                trip.phase = Phase.INGESTING
                trip.save(update_fields=["phase", "updated_at"])
            result = {"items": items, "revision": revision, "active_count": count}
            UploadBatch.objects.create(
                trip=trip,
                key=key,
                fingerprint=fingerprint,
                result=result,
            )
        return result
    except Exception:
        for path in written:
            with contextlib.suppress(OSError):
                storage.delete(path)
        raise


def list_assets(user, trip_id, *, after=None, limit=50):
    trip = services.get_trip(user, trip_id)
    if type(limit) is not int or not 1 <= limit <= 100:
        raise invalid("limit must be between 1 and 100.")
    rows = Asset.objects.filter(trip=trip, active=True).order_by("id")
    if after:
        try:
            rows = rows.filter(id__gt=uuid.UUID(after))
        except (ValueError, TypeError, AttributeError):
            raise invalid("Invalid asset cursor.") from None
    page = list(rows[: limit + 1])
    return {
        "assets": [asset_payload(asset) for asset in page[:limit]],
        "next": str(page[limit - 1].id) if len(page) > limit else None,
        "revision": trip.current_revision,
    }


def remove_asset(user, trip_id, asset_id, *, revision, key):
    """Idempotent removal before analysis; later corrections belong to PR-15."""
    if not isinstance(key, str) or not KEY.fullmatch(key):
        raise invalid("Provide a valid Idempotency-Key.")
    if type(revision) is not int or revision < 1:
        raise invalid("Provide expected_revision.")
    try:
        asset_id = uuid.UUID(str(asset_id))
    except (ValueError, TypeError):
        raise not_found() from None
    fingerprint = hashlib.sha256(f"remove:{asset_id}:{revision}".encode()).hexdigest()
    with transaction.atomic():
        trip = _owned_locked(user, trip_id)
        prior = UploadBatch.objects.filter(trip=trip, key=key).first()
        if prior is not None:
            if prior.fingerprint != fingerprint:
                raise conflict("Idempotency key was already used for a different request.")
            return prior.result
        snapshot = _current(trip, revision)
        try:
            asset = Asset.objects.get(trip=trip, pk=asset_id, active=True)
        except Asset.DoesNotExist:
            raise not_found() from None
        asset.active = False
        asset.save(update_fields=["active"])
        trip.current_revision += 1
        Revision.objects.create(
            trip=trip,
            number=trip.current_revision,
            reason=Revision.Reason.ASSET_REMOVED,
            limits=snapshot.limits,
        )
        trip.save(update_fields=["current_revision", "updated_at"])
        result = {"revision": trip.current_revision, "removed": str(asset.id)}
        UploadBatch.objects.create(trip=trip, key=key, fingerprint=fingerprint, result=result)
        return result


def open_thumbnail(user, trip_id, asset_id):
    """Only active, generated JPEG thumbnails; not arbitrary file keys."""
    trip = services.get_trip(user, trip_id)
    try:
        asset = Asset.objects.get(trip=trip, pk=asset_id, active=True)
    except Asset.DoesNotExist:
        raise not_found() from None
    return services.open_private_file(user, trip_id, asset.thumbnail_key)


def active_assets_for_revision(trip, *, revision):
    """Worker service: retain every active asset ID in the current snapshot.

    Caller owns the transaction; revision_in_force locks the trip while the
    snapshot is read. No image bytes or semantic selection here.
    """
    services.revision_in_force(trip, expected_revision=revision)
    return list(Asset.objects.filter(trip=trip, active=True, revision__lte=revision).order_by("id"))
