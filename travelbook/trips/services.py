"""Trips: what a signed-in person may do with their own trips, and nothing else.

Every function takes the user and applies the ownership itself; an entry point
never filters. A trip that is not the caller's, that was deleted or that does
not exist is one answer — 404 — so that the answer never tells whether
somebody else's trip exists.

Private files are reached only through ``open_private_file``: it checks the
owner, then that the key lies in the namespace of that trip, and only then
opens it. There is no public media path. The backend that opens the file is
chosen here, in this one function; a second backend (ADR-0029) is a change of
this line and of the lines that write, not of any rule above them.

Photos (PR-04) are added and removed through ``add_assets`` and
``remove_asset``. Both take the key that makes a request sent again the same
request and the revision the caller saw; both change the trip inside one
transaction that first locks its row, so that two requests to one trip take
turns and the second sees what the first did.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import unicodedata
import uuid
from dataclasses import dataclass
from typing import BinaryIO

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Max, Q, Sum
from django.utils import timezone

from travelbook.core.clock import iso
from travelbook.core.errors import (
    CONFLICT,
    INTERNAL_ERROR,
    INVALID,
    TOO_LARGE,
    UNPROCESSABLE,
    ApiError,
    conflict,
    forbidden,
    invalid,
    not_found,
    throttled,
    unauthenticated,
)
from travelbook.core.storage import (
    InvalidKey,
    LocalStorage,
    content_type,
    key_belongs_to,
    parse_key,
)
from travelbook.jobs import services as jobs
from travelbook.trips import cleanup, images
from travelbook.trips.limits import Limits, as_json, current, load
from travelbook.trips.models import (
    PHASE_MOVES,
    ApiRequest,
    Asset,
    AssetStatus,
    Language,
    Phase,
    Revision,
    Trip,
)
from travelbook.trips.rules import (
    ASSETS_PAGE_DEFAULT,
    ASSETS_PAGE_MAX,
    IDEMPOTENCY_KEY_SYNTAX,
    NAME_MAX_LENGTH,
    TRIPS_PER_OWNER,
    UPLOAD_BATCH_MAX_FILES,
    UPLOAD_NAME_MAX_LENGTH,
)

logger = logging.getLogger(__name__)

# The codes of ``Language``, as a form lists them and a request may send them.
LANGUAGE_CHOICES = tuple(Language.choices)
LANGUAGE_CODES = tuple(code for code, _label in LANGUAGE_CHOICES)
TRIP_MESSAGE = "The trip could not be created."
CONSENT_MESSAGE = "Consent to processing is required to create a trip."
LANGUAGE_MESSAGE = "Choose one of: " + ", ".join(LANGUAGE_CODES) + "."
NAME_MESSAGE = f"Use at most {NAME_MAX_LENGTH} characters, without control characters."
TRIPS_QUOTA_MESSAGE = "This account already holds its {limit} trips."


@dataclass(frozen=True)
class PrivateFile:
    """A stored file opened for reading, with the name and type it is sent as."""

    name: str
    content_type: str
    handle: BinaryIO


def _require_user(user) -> None:
    if not getattr(user, "is_authenticated", False):
        raise unauthenticated()
    if not getattr(user, "is_active", False):
        raise forbidden("This account is not active.")


def _name(value) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise invalid(TRIP_MESSAGE, {"name": [NAME_MESSAGE]})
    name = value.strip()
    # No control character, and nothing that cannot be stored as UTF-8: a
    # lone surrogate (the category ``Cs``) passes JSON decoding and would fail
    # on the way to the database.
    if len(name) > NAME_MAX_LENGTH or any(
        unicodedata.category(char) in ("Cc", "Cs") for char in name
    ):
        raise invalid(TRIP_MESSAGE, {"name": [NAME_MESSAGE]})
    return name


def _language(value) -> str:
    if not isinstance(value, str) or value not in LANGUAGE_CODES:
        raise invalid(TRIP_MESSAGE, {"language": [LANGUAGE_MESSAGE]})
    return value


def _consent(value) -> None:
    # Only the JSON value ``true`` is consent: a string, a number or a missing
    # field is not.
    if value is not True:
        raise invalid(TRIP_MESSAGE, {"consent": [CONSENT_MESSAGE]})


def _lock_owner(user) -> None:
    """The account's row, locked until the caller's transaction ends, so that
    two requests of one account that each make a trip take turns and the
    quota is checked against what the other did. The row is reached through
    the relation the trip declares — never by importing the model of another
    module (the import rules, ADR-0024)."""
    owner = Trip._meta.get_field("owner").remote_field.model
    owner.objects.select_for_update().get(pk=user.pk)


def create_trip(user, *, language, name="", consent=False) -> Trip:
    """Create a trip in phase ``draft`` with its first revision — at most the
    account's quota of them (PR-30): the check and the insert are one step
    under the account's row lock, so two requests at once cannot pass it
    together. A trip that was deleted does not count: its place is free."""
    _require_user(user)
    name = _name(name)
    language = _language(language)
    _consent(consent)
    with transaction.atomic():
        _lock_owner(user)
        held = Trip.objects.filter(owner=user, active=True).count()
        if held >= TRIPS_PER_OWNER:
            raise throttled(TRIPS_QUOTA_MESSAGE.format(limit=TRIPS_PER_OWNER))
        trip = Trip.objects.create(
            owner=user,
            name=name,
            language=language,
            consent_at=timezone.now(),
        )
        Revision.objects.create(
            trip=trip, number=1, reason=Revision.Reason.CREATED, limits=as_json(current())
        )
    return trip


def trips_of(user):
    """The caller's trips that are not deleted, most recently changed first.

    The database is told the order: without it the order is whatever the
    query plan gives. The index ``trips_trip_owner_list`` covers the three
    columns; the id only decides between two trips changed in the same moment.
    """
    _require_user(user)
    return Trip.objects.filter(owner=user, active=True).order_by("-updated_at", "pk")


def get_trip(user, trip_id) -> Trip:
    """The caller's trip, or 404."""
    _require_user(user)
    try:
        return Trip.objects.get(pk=trip_id, owner=user, active=True)
    except (ValidationError, ValueError, TypeError):
        # Not a UUID: the same answer as everything else that is not found.
        raise not_found() from None
    except Trip.DoesNotExist:
        raise not_found() from None


def trip_payload(trip: Trip) -> dict:
    """A trip as the API sends it."""
    return {
        "trip_id": str(trip.id),
        "name": trip.name,
        "language": trip.language,
        "phase": trip.phase,
        "stage_status": trip.stage_status,
        "revision": trip.current_revision,
        "consent_at": iso(trip.consent_at),
        "created_at": iso(trip.created_at),
        "updated_at": iso(trip.updated_at),
    }


def trip_detail(trip: Trip) -> dict:
    """A trip as its detail answer sends it: the payload, and where the jobs of
    the revision in force are (PR-05). The list and the creation answer send
    the payload alone: the jobs of every trip of a list would be a query each."""
    payload = trip_payload(trip)
    payload["jobs"] = jobs.progress(trip)
    return payload


def revision_in_force(trip: Trip, *, expected_revision: int | None = None) -> Revision:
    """The revision the trip is in now, read from the database.

    For a service of another module that stamps its result with a revision. A
    result that was made for another revision gets 409 with the number in
    force, and so does a write on a trip that was deleted or removed: nothing
    is stamped with a revision that is not the trip's. The instance given is
    brought up to date.

    The row of the trip is locked, until the transaction of the caller ends: a
    change of revision either came before this read -- and is refused -- or
    waits until the caller has committed. The check and the write are one. A
    caller that works outside a transaction gets the check without the lock.
    """
    with transaction.atomic():
        try:
            current = (
                Trip.objects.select_for_update().only("active", "current_revision").get(pk=trip.pk)
            )
        except (ValidationError, ValueError, TypeError):
            raise conflict("The trip could not be found.") from None
        except Trip.DoesNotExist:
            raise conflict("The trip was deleted.") from None
        if not current.active:
            raise conflict("The trip was deleted.")
        if expected_revision is not None and current.current_revision != expected_revision:
            raise conflict(
                "The trip changed since this result was made.",
                {"revision": current.current_revision, "expected_revision": expected_revision},
            )
        trip.active = current.active
        trip.current_revision = current.current_revision
        try:
            return Revision.objects.get(trip_id=trip.pk, number=current.current_revision)
        except Revision.DoesNotExist:
            raise conflict("The trip has no revision to write into.") from None


def open_private_file(user, trip_id, key: str) -> PrivateFile:
    """Open a stored file of the caller's trip; 404 for anything else.

    The caller closes ``handle``.
    """
    trip = get_trip(user, trip_id)
    if not key_belongs_to(key, trip.id):
        raise not_found()
    storage = LocalStorage(settings.MEDIA_ROOT_PRIVATE)
    try:
        handle = storage.open(key)
    except InvalidKey:
        raise not_found() from None
    except OSError as error:
        # Absent, or a directory in the way. The class name is all that is logged.
        logger.warning("A private file could not be opened (%s).", type(error).__name__)
        raise not_found() from None
    _trip, _category, stem, suffix = parse_key(key)
    return PrivateFile(name=f"{stem}.{suffix}", content_type=content_type(suffix), handle=handle)


# --- Photos (PR-04) ---------------------------------------------------------------

KEY_MESSAGE = (
    "Send an Idempotency-Key header with 1 to 128 characters: no spaces and no control characters."
)
KEY_USED_MESSAGE = "This Idempotency-Key was used for another request."
EXPECTED_REVISION_MESSAGE = "expected_revision is the number of a revision: a whole number from 1."
NO_FILES_MESSAGE = f"Send 1 to {UPLOAD_BATCH_MAX_FILES} photos in one request."
LIMIT_MESSAGE = f"Send at most {UPLOAD_BATCH_MAX_FILES} photos in one request."
CURSOR_MESSAGE = "The cursor names no photo of this trip."
PAGE_MESSAGE = f"limit is a whole number from 1 to {ASSETS_PAGE_MAX}."

TOO_LARGE_MESSAGE = "This file is larger than the {limit} a photo may have."
DUPLICATE_MESSAGE = "This photo is already in this trip."
PHOTO_LIMIT_MESSAGE = "This trip already has its {limit} photos. Remove one to add another."
QUOTA_MESSAGE = "This file would exceed the storage of this trip ({limit} in all)."
UNSAFE_NAME_MESSAGE = "The file name has a path or a character that cannot be used."
NOT_STORED_MESSAGE = "The photo could not be saved. Try again."

# The codes of the refusals of one file, as an answer carries them.
FILE_REFUSALS = frozenset(
    {
        "unsafe_name",
        "too_large",
        "not_a_photo",
        "corrupt",
        "too_many_pixels",
        "duplicate",
        "photo_limit",
        "byte_quota",
        "not_stored",
    }
)


@dataclass(frozen=True)
class Answer:
    """What a request that changes a trip is answered with: a status and a body
    of JSON. The body is kept whole for the day the request is sent again."""

    status: int
    body: dict
    replayed: bool = False


@dataclass
class _Incoming:
    """One file of a batch on its way through the service.

    ``data`` holds the file up to the limit of a photo and one byte more: that
    byte says that the file is over the limit, and no more of it is ever read.
    ``refusal`` says why the file is not a photo of the trip.
    """

    name: str
    data: bytes
    digest: str
    refusal: ApiError | None = None
    photo: images.Photo | None = None


def _size(count: int) -> str:
    """A number of bytes as a person reads it: MiB, KiB or bytes, with one
    decimal at most."""
    for size, unit in ((1_048_576, "MiB"), (1024, "KiB")):
        if count >= size:
            number = f"{count / size:.1f}".rstrip("0").rstrip(".")
            return f"{number} {unit}"
    return f"{count} bytes"


def _refused(code: str, message: str, status: int = UNPROCESSABLE, retryable=False) -> ApiError:
    return ApiError(code, message, status, None, retryable)


def _idempotency_key(value) -> str:
    if not isinstance(value, str) or re.fullmatch(IDEMPOTENCY_KEY_SYNTAX, value) is None:
        raise invalid(KEY_MESSAGE, {"Idempotency-Key": [KEY_MESSAGE]})
    return value


def _expected_revision(value) -> int | None:
    """The revision the caller saw, as a number; None when the caller names none."""
    if value is None or value == "":
        return None
    text = str(value)
    if not re.fullmatch(r"[0-9]{1,5}", text) or int(text) < 1:
        raise invalid(EXPECTED_REVISION_MESSAGE, {"expected_revision": [EXPECTED_REVISION_MESSAGE]})
    return int(text)


def _fingerprint(*parts) -> str:
    """The SHA-256 of what a request asked, in one fixed form: what is compared
    when the request is sent again under the same key."""
    text = json.dumps(parts, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def _answered(user, trip: Trip, key: str) -> ApiRequest | None:
    try:
        return ApiRequest.objects.get(owner=user, trip=trip, key=key)
    except ApiRequest.DoesNotExist:
        return None


def _replayed(earlier: ApiRequest, fingerprint: str) -> Answer:
    """The answer kept for a request sent again: the same one, if it asked the
    same; 409 if it asked something else under the same key."""
    if earlier.fingerprint != fingerprint:
        raise conflict(KEY_USED_MESSAGE, {"Idempotency-Key": [KEY_USED_MESSAGE]})
    return Answer(earlier.status, earlier.response, replayed=True)


def _remember(user, trip: Trip, key: str, fingerprint: str, answer: Answer) -> None:
    ApiRequest.objects.create(
        owner=user,
        trip=trip,
        key=key,
        fingerprint=fingerprint,
        status=answer.status,
        response=answer.body,
    )


# --- Requests of other modules (PR-05) ---------------------------------------------
# The record of a request is this module's (``ApiRequest``) and ``jobs`` does
# not reach it. An entry point that changes the jobs of a trip and must not do
# it twice — a retry, a cancel — asks here, in one transaction under the lock
# of the trip, and does the work through ``change``.


def idempotency_key(value) -> str:
    """The ``Idempotency-Key`` header of a request as it must be written, or 400."""
    return _idempotency_key(value)


def request_fingerprint(*parts) -> str:
    """The SHA-256 of what a request asked, in the form every request uses."""
    return _fingerprint(*parts)


def answer_request(user, trip_id, key: str, fingerprint: str, change) -> Answer:
    """Answer a request that changes something of the caller's trip and must
    not be done twice (spec/02: ``Idempotency-Key``).

    Inside one transaction, with the row of the trip locked: the answer kept
    for the key is returned when the request was made before (409 when the key
    was used for another request); otherwise ``change(trip)`` makes the change
    and answers, and its answer is kept for the day the request comes again.
    The trip is 404 for anybody but its owner.
    """
    with transaction.atomic():
        trip = _locked_trip(user, trip_id)
        earlier = _answered(user, trip, key)
        if earlier is not None:
            return _replayed(earlier, fingerprint)
        answer = change(trip)
        _remember(user, trip, key, fingerprint, answer)
    return answer


def limits_of(trip: Trip) -> Limits:
    """The limits of the revision a trip is in, as they were when that revision
    was made. Work on the trip is checked against them, not against whatever
    the configuration says by then."""
    return load(trip.revisions.get(number=trip.current_revision).limits)


def move_phase(trip: Trip, service: str, phase: str) -> None:
    """Move ``trip`` to ``phase`` as the service ``service`` may (the table of
    ``trips.models``). A move the table does not have is a mistake of the
    service, and stops it: the trip is saved by the service, not here."""
    if (trip.phase, phase) not in PHASE_MOVES[service]:
        raise RuntimeError(f"{service} does not move a trip from {trip.phase} to {phase}")
    trip.phase = phase


def _advance(trip: Trip, reason: str, moves: tuple[tuple[str, str], ...]) -> Revision:
    """Write the next revision of a trip, with the limits in force now, and
    bring the trip into it — inside the transaction that holds its row."""
    for service, phase in moves:
        move_phase(trip, service, phase)
    number = trip.current_revision + 1
    revision = Revision.objects.create(
        trip=trip, number=number, reason=reason, limits=as_json(current())
    )
    trip.current_revision = number
    trip.save(update_fields=["current_revision", "phase", "updated_at"])
    # What was queued for the revision the trip left is stale from this
    # moment, in the same transaction and under the same lock (PR-05): a job
    # queued before this change is marked here, one made after is made for
    # the new revision.
    jobs.revision_advanced(trip, number)
    return revision


def _locked_trip(user, trip_id) -> Trip:
    """The caller's trip with its row locked until the transaction ends: every
    other request to the trip waits, and then finds what this one did."""
    _require_user(user)
    try:
        return Trip.objects.select_for_update().get(pk=trip_id, owner=user, active=True)
    except Trip.DoesNotExist:
        raise not_found() from None


def _check_revision(trip: Trip, expected: int | None) -> None:
    if expected is not None and trip.current_revision != expected:
        raise conflict(
            "The trip changed since this request was made.",
            {"revision": trip.current_revision, "expected_revision": expected},
        )


def _bare_name(name) -> str:
    """What a file is called in an answer: its base name, without a control
    character, and short enough to be shown. The name is never used for a key."""
    if not isinstance(name, str):
        return ""
    bare = name.replace("\\", "/").rsplit("/", 1)[-1]
    bare = "".join(char for char in bare if unicodedata.category(char) not in ("Cc", "Cs"))
    return bare[:UPLOAD_NAME_MAX_LENGTH]


def _file_name(name) -> ApiError | None:
    """Why the name of a file cannot be kept as it is, or None.

    A bare file name is kept. A path — a separator, a ``..``, a drive — is
    not: nothing a client sends is ever resolved against the storage, and a
    name that tries is refused for the file, as a file with a character that
    cannot be shown or stored.
    """
    if not isinstance(name, str) or not 1 <= len(name) <= UPLOAD_NAME_MAX_LENGTH:
        return _refused("unsafe_name", UNSAFE_NAME_MESSAGE, INVALID)
    if (
        name in (".", "..")
        or any(char in "/\\" for char in name)
        or any(unicodedata.category(char) in ("Cc", "Cs") for char in name)
    ):
        return _refused("unsafe_name", UNSAFE_NAME_MESSAGE, INVALID)
    return None


def _read(upload, max_bytes: int) -> _Incoming:
    """Look at one file before anything is decoded: its name, its size and its
    bytes — read no further than the limit and one byte more."""
    name = _bare_name(upload.name)
    refusal = _file_name(upload.name)
    declared = getattr(upload, "size", None)
    if refusal is None and isinstance(declared, int) and declared > max_bytes:
        refusal = _refused("too_large", TOO_LARGE_MESSAGE.format(limit=_size(max_bytes)), TOO_LARGE)
    try:
        data = upload.read(max_bytes + 1)
    except (OSError, ValueError):
        return _Incoming(
            name, b"", "", _refused("not_stored", NOT_STORED_MESSAGE, INTERNAL_ERROR, True)
        )
    data = bytes(data)
    if len(data) > max_bytes and refusal is None:
        refusal = _refused("too_large", TOO_LARGE_MESSAGE.format(limit=_size(max_bytes)), TOO_LARGE)
    return _Incoming(name, data, hashlib.sha256(data).hexdigest(), refusal)


def _discard(storage: LocalStorage, keys: list[str]) -> None:
    """Take away files written on the way; what cannot be taken away is logged
    by the kind of failure alone."""
    for key in keys:
        try:
            storage.delete(key)
        except OSError as error:
            logger.warning("A stored file could not be removed (%s).", type(error).__name__)


def _store(storage: LocalStorage, trip_id, file: _Incoming, written: list[str]) -> tuple[str, ...]:
    """Write the original exactly as it was sent, and what was made from it.
    Every key is noted in ``written`` as soon as it is made, so that a failure
    of the request takes its files away again."""
    keys = []
    for category, data, suffix in (
        ("original", file.data, images.SUFFIXES[file.photo.format]),
        ("proxy", file.photo.proxy, "jpg"),
        ("thumbnail", file.photo.thumbnail, "jpg"),
    ):
        key = storage.save(trip_id, category, data, suffix)
        written.append(key)
        keys.append(key)
    return tuple(keys)


def _quota() -> int:
    return settings.MAX_PROJECT_BYTES


def file_url(trip_id, key: str) -> str:
    """Where the page route reads a stored file of a trip: an owner-checked
    path (``web.urls``, ``trip_file``), never a public address."""
    return f"/trips/{trip_id}/files/{key}"


def asset_payload(asset: Asset) -> dict:
    """A photo as the API sends it. It names the thumbnail, for the page to
    show; the original and the proxy are not named (spec/02)."""
    return {
        "asset_id": str(asset.id),
        "ref": f"asset:{asset.id}",
        "name": asset.name,
        "format": asset.format,
        "width": asset.width,
        "height": asset.height,
        "byte_size": asset.byte_size,
        "content_hash": asset.content_hash,
        "status": asset.status,
        "created_at": iso(asset.created_at),
        "thumbnail_url": file_url(asset.trip_id, asset.thumbnail_key),
    }


def progress_of(trip: Trip) -> dict:
    """How many photos a trip has, and how far they are: for every answer."""
    limits = limits_of(trip)
    counted = trip.assets.filter(active=True).aggregate(
        active=Count("id"),
        ready=Count("id", filter=Q(status=AssetStatus.READY)),
        stored_bytes=Sum("byte_size"),
    )
    return {
        "active": counted["active"],
        "ready": counted["ready"],
        "pending": counted["active"] - counted["ready"],
        "max_photos": limits.max_photos,
        "bytes": counted["stored_bytes"] or 0,
        "max_bytes": _quota(),
        "max_image_bytes": limits.max_image_bytes,
    }


def assets_ready(trip: Trip):
    """The photos of a trip that are ready — not removed, and with their proxy
    and their thumbnail — oldest first: in the order in which they arrived.

    A query, to be asked by the pipeline that analyses every photo (L1). A
    trip that was deleted has none.
    """
    if not trip.active:
        return Asset.objects.none()
    return trip.assets.filter(active=True, status=AssetStatus.READY).order_by("ordinal")


def add_assets(user, trip_id, uploads, *, idempotency_key, expected_revision=None) -> Answer:
    """Add photos to the caller's trip, one file at a time: a batch of 1 to
    ``UPLOAD_BATCH_MAX_FILES`` files. Each file is judged alone and gets its
    own verdict; a file that is refused does not touch the others.

    The request is answered 201 when at least one photo was added and 200 when
    none was (every file refused); a request that is malformed, that names a
    trip that is not the caller's or a revision that is not the current one is
    refused whole, and nothing is written.

    What a file must pass, in order: a bare name, the size limit, the decoder
    (``trips.images``) — all before the transaction; then, inside it and under
    the lock on the trip, the trip itself: no other active photo with the same
    content, the photo limit, the storage quota. The transaction writes the
    files, the rows, the next revision and the kept answer, or none of them.
    """
    key = _idempotency_key(idempotency_key)
    expected = _expected_revision(expected_revision)
    uploads = list(uploads)
    if len(uploads) > UPLOAD_BATCH_MAX_FILES:
        raise invalid(LIMIT_MESSAGE)
    if not uploads:
        raise invalid(NO_FILES_MESSAGE)
    trip = get_trip(user, trip_id)
    limits = limits_of(trip)
    incoming = [_read(upload, limits.max_image_bytes) for upload in uploads]
    fingerprint = _fingerprint(
        "add_assets", expected, [(file.name, file.digest) for file in incoming]
    )
    earlier = _answered(user, trip, key)
    if earlier is not None:
        return _replayed(earlier, fingerprint)
    for file in incoming:
        if file.refusal is None:
            try:
                file.photo = images.normalize(file.data, max_pixels=limits.max_image_pixels)
            except images.Refused as refusal:
                file.refusal = _refused(refusal.code, refusal.message)

    storage = LocalStorage(settings.MEDIA_ROOT_PRIVATE)
    written: list[str] = []
    with transaction.atomic():
        try:
            trip = _locked_trip(user, trip.id)
            earlier = _answered(user, trip, key)  # answered while this one read its files
            if earlier is not None:
                return _replayed(earlier, fingerprint)
            _check_revision(trip, expected)
            limits = limits_of(trip)
            quota = _quota()
            # What the trip holds today: among its active photos, no two have
            # the same content, so the hashes are as many as the photos.
            hashes = set()
            used_bytes = 0
            for digest, byte_size in trip.assets.filter(active=True).values_list(
                "content_hash", "byte_size"
            ):
                hashes.add(digest)
                used_bytes += byte_size
            count = len(hashes)
            last = trip.assets.aggregate(last=Max("ordinal"))["last"] or 0

            accepted, rejected, rows = [], [], []
            for file in incoming:
                if file.refusal is None:
                    if file.digest in hashes:
                        file.refusal = _refused("duplicate", DUPLICATE_MESSAGE, CONFLICT)
                    elif count >= limits.max_photos:
                        file.refusal = _refused(
                            "photo_limit",
                            PHOTO_LIMIT_MESSAGE.format(limit=limits.max_photos),
                            CONFLICT,
                        )
                    elif used_bytes + len(file.data) > quota:
                        file.refusal = _refused(
                            "byte_quota", QUOTA_MESSAGE.format(limit=_size(quota)), TOO_LARGE
                        )
                if file.refusal is not None:
                    rejected.append({"name": file.name, **file.refusal.payload()})
                    continue
                mine: list[str] = []
                try:
                    original, proxy, thumbnail = _store(storage, trip.id, file, mine)
                except (OSError, InvalidKey) as error:
                    # What was written of this photo goes again; the others
                    # of the batch are not touched by it.
                    _discard(storage, mine)
                    logger.warning("A photo could not be stored (%s).", type(error).__name__)
                    refusal = _refused("not_stored", NOT_STORED_MESSAGE, INTERNAL_ERROR, True)
                    rejected.append({"name": file.name, **refusal.payload()})
                    continue
                written.extend(mine)
                last += 1
                count += 1
                used_bytes += len(file.data)
                hashes.add(file.digest)
                row = Asset(
                    trip=trip,
                    ordinal=last,
                    name=file.name,
                    original_key=original,
                    proxy_key=proxy,
                    thumbnail_key=thumbnail,
                    width=file.photo.width,
                    height=file.photo.height,
                    byte_size=len(file.data),
                    content_hash=file.digest,
                    format=file.photo.format,
                )
                rows.append(row)
            if rows:
                # The photos were normalised before this transaction: the trip
                # went to ``ingesting`` when they were stored and is a draft
                # again now that nothing is pending.
                revision = _advance(
                    trip,
                    Revision.Reason.ASSETS_ADDED,
                    (("add_assets", Phase.INGESTING), ("normalisation_settled", Phase.DRAFT)),
                )
                for row in rows:
                    row.revision = revision
                Asset.objects.bulk_create(rows)
                accepted = [asset_payload(row) for row in rows]
            answer = Answer(
                201 if accepted else 200,
                {
                    "trip_id": str(trip.id),
                    "revision": trip.current_revision,
                    "accepted": accepted,
                    "rejected": rejected,
                    "progress": progress_of(trip),
                },
            )
            # An answer that stored nothing and refused every file for a reason
            # that may pass another time is not kept: the same key then asks
            # again for real instead of replaying the refusal (found by the
            # review of this change).
            if accepted or not all(item["retryable"] for item in rejected):
                _remember(user, trip, key, fingerprint, answer)
        except BaseException:
            # The transaction is rolled back with its rows, so what was written
            # goes again. A failure of the commit itself is outside this: the
            # rows may exist then, and the files stay with them.
            _discard(storage, written)
            raise
    return answer


def _asset_id(value) -> str | None:
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        return None


def remove_asset(user, trip_id, asset_id, *, idempotency_key, expected_revision=None) -> Answer:
    """Remove one photo of the caller's trip: the row stays and says removed,
    the trip gets its next revision, and the files of the photo are deleted
    once that is committed. A photo that is not there, that was removed or
    that belongs to another trip is 404."""
    key = _idempotency_key(idempotency_key)
    expected = _expected_revision(expected_revision)
    ident = _asset_id(asset_id)
    fingerprint = _fingerprint("remove_asset", ident, expected)
    trip = get_trip(user, trip_id)
    earlier = _answered(user, trip, key)
    if earlier is not None:
        return _replayed(earlier, fingerprint)
    with transaction.atomic():
        trip = _locked_trip(user, trip.id)
        earlier = _answered(user, trip, key)
        if earlier is not None:
            return _replayed(earlier, fingerprint)
        _check_revision(trip, expected)
        if ident is None:
            raise not_found()
        try:
            asset = trip.assets.get(pk=ident, active=True)
        except Asset.DoesNotExist:
            raise not_found() from None
        asset.remove(timezone.now())
        # What was made from the photos is stale from now on: the trip is a
        # draft again, whatever phase it was in.
        _advance(trip, Revision.Reason.ASSET_REMOVED, (("remove_asset", Phase.DRAFT),))
        answer = Answer(
            200,
            {
                "trip_id": str(trip.id),
                "asset_id": ident,
                "removed": True,
                "revision": trip.current_revision,
                "progress": progress_of(trip),
            },
        )
        _remember(user, trip, key, fingerprint, answer)
    # The row says removed and will not be undone: the files go now. A file
    # that cannot be deleted is logged by the kind of failure alone; its row
    # says removed, and its key opens it to the owner alone.
    _discard(
        LocalStorage(settings.MEDIA_ROOT_PRIVATE),
        [asset.original_key, asset.proxy_key, asset.thumbnail_key],
    )
    return answer


def _page_limit(value) -> int:
    if value in (None, ""):
        return ASSETS_PAGE_DEFAULT
    text = str(value)
    if not re.fullmatch(r"[0-9]{1,6}", text) or not 1 <= int(text) <= ASSETS_PAGE_MAX:
        raise invalid(PAGE_MESSAGE, {"limit": [PAGE_MESSAGE]})
    return int(text)


def assets_page(user, trip_id, *, limit=None, cursor=None) -> dict:
    """One page of the ready photos of the caller's trip, oldest first, with
    what tells where the next page starts (spec/02: cursor and limit). The
    cursor is the id of the last photo of the page before."""
    trip = get_trip(user, trip_id)
    size = _page_limit(limit)
    ready = assets_ready(trip)
    if cursor not in (None, ""):
        ident = _asset_id(cursor)
        try:
            after = ready.filter(pk=ident).values_list("ordinal", flat=True).get()
        except (Asset.DoesNotExist, TypeError, ValueError):
            raise invalid(CURSOR_MESSAGE, {"cursor": [CURSOR_MESSAGE]}) from None
        ready = ready.filter(ordinal__gt=after)
    page = list(ready[: size + 1])
    return {
        "trip_id": str(trip.id),
        "revision": trip.current_revision,
        "progress": progress_of(trip),
        "assets": [asset_payload(asset) for asset in page[:size]],
        "next_cursor": str(page[size - 1].id) if len(page) > size else None,
    }


# --- The end of a trip (PR-30) -------------------------------------------------------

DELETION_MESSAGE = "The trip was deleted and is gone for everybody, including you."


def _deleted(trip: Trip) -> Answer:
    """The change of a deletion, in the order the contract words it (spec/02:
    tombstone, cancel, cleanup): the trip is tombstoned — without its name —
    first, then the jobs it left are stopped and blanked of what they held,
    then the keys of its private files are collected and its rows of story —
    the photo rows and the answers of its requests — are taken away. One
    transaction under the lock of the trip: what it is made of is committed
    at once, and an upload or another change either came before it and is
    swept with the rest, or waits and then finds the trip gone."""
    now = timezone.now()
    trip.active = False
    trip.deleted_at = now
    trip.name = ""
    trip.save(update_fields=["active", "deleted_at", "name", "updated_at"])
    stopped = jobs.cancel_all(trip)
    jobs.forget(trip)
    keys = cleanup.files_of(trip.pk)
    cleanup.purge_rows_of(trip.pk)
    transaction.on_commit(
        lambda: cleanup.take_down(LocalStorage(settings.MEDIA_ROOT_PRIVATE), trip.pk, keys)
    )
    return Answer(200, {"trip_id": str(trip.id), "deleted": True, "jobs_canceled": stopped})


def delete_trip(user, trip_id, *, idempotency_key) -> Answer:
    """Delete the caller's trip (spec/02: ``DELETE /trips/{id}`` — tombstone,
    cancel, cleanup).

    The deletion is the contract's, in its order: the trip is tombstoned
    first — out of every answer from that moment, for its owner as well, and
    without its name — then its jobs that have not ended are stopped (a
    queued one never runs, a paused one stays stopped, a running one is
    fenced — its worker's checkpoints and its finish are refused from the
    moment of the deletion, and its result, if any comes, is not kept), and
    every job of the trip is blanked of what it held, the checkpoint of a
    paid call included: the rows stay as the tombstone's history and hold
    nothing of the story. The answers of the trip's requests and its photo
    rows are taken away with it. The specification asks for nothing of what
    a deletion removes (spec/06); what the rows of the modules of PR-09 to
    PR-29 still hold is part two of this work, taken away module by module.
    The files the rows and every registered collector of another module
    listed are taken out of the private storage once the deletion is
    committed. The money the ledger recorded stays: the totals of the ledger
    are never recomputed, and what a call's row holds leaves only with the
    trip it was made for.

    The request names the ``Idempotency-Key`` header, as every change of a
    trip does, and its answer is kept like any other: sent again by its owner,
    under the same key and the same content, it is answered with the answer
    that was kept (spec/02: a replay returns the prior result) — the trip is
    gone, so the kept answer is what the owner reads. Under another key, or
    from another person, there is no answer to replay: the one 404 that says
    nothing — the trip of nobody. A key that made another request of the trip
    conflicts, as a replay with other content does anywhere.
    """
    key = _idempotency_key(idempotency_key)
    fingerprint = _fingerprint("delete_trip")
    # The trip is gone once the deletion stands, so a replay is read before
    # the trip is looked up: under the caller's own key alone, and never a
    # sign that anybody else's trip existed. Not a UUID, no row: the answer
    # is the same 404 the trip lookup gives.
    try:
        earlier = ApiRequest.objects.get(owner=user, trip_id=trip_id, key=key)
    except (ApiRequest.DoesNotExist, ValidationError, ValueError, TypeError):
        earlier = None
    if earlier is not None:
        return _replayed(earlier, fingerprint)
    return answer_request(user, trip_id, key, fingerprint, _deleted)


__all__ = [
    "CONSENT_MESSAGE",
    "LANGUAGE_CODES",
    "LANGUAGE_MESSAGE",
    "NAME_MESSAGE",
    "TRIP_MESSAGE",
    "Answer",
    "PrivateFile",
    "add_assets",
    "answer_request",
    "asset_payload",
    "assets_page",
    "assets_ready",
    "create_trip",
    "delete_trip",
    "file_url",
    "get_trip",
    "idempotency_key",
    "limits_of",
    "move_phase",
    "open_private_file",
    "progress_of",
    "remove_asset",
    "request_fingerprint",
    "revision_in_force",
    "trip_detail",
    "trip_payload",
    "trips_of",
]
