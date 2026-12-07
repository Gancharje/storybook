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
"""

from __future__ import annotations

import logging
import unicodedata
from dataclasses import dataclass
from typing import BinaryIO

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from travelbook.core.clock import iso
from travelbook.core.errors import conflict, forbidden, invalid, not_found, unauthenticated
from travelbook.core.storage import (
    InvalidKey,
    LocalStorage,
    content_type,
    key_belongs_to,
    parse_key,
)
from travelbook.trips.limits import as_json, current
from travelbook.trips.models import Asset, Language, Phase, Revision, StageStatus, Trip
from travelbook.trips.rules import NAME_MAX_LENGTH

logger = logging.getLogger(__name__)

# The codes of ``Language``, as a form lists them and a request may send them.
LANGUAGE_CHOICES = tuple(Language.choices)
LANGUAGE_CODES = tuple(code for code, _label in LANGUAGE_CHOICES)
TRIP_MESSAGE = "The trip could not be created."
CONSENT_MESSAGE = "Consent to processing is required to create a trip."
LANGUAGE_MESSAGE = "Choose one of: " + ", ".join(LANGUAGE_CODES) + "."
NAME_MESSAGE = f"Use at most {NAME_MAX_LENGTH} characters, without control characters."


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


def create_trip(user, *, language, name="", consent=False) -> Trip:
    """Create a trip in phase ``draft`` with its first revision."""
    _require_user(user)
    name = _name(name)
    language = _language(language)
    _consent(consent)
    with transaction.atomic():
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
    if (
        Asset.objects.filter(trip=trip, active=False)
        .filter(Q(original_key=key) | Q(proxy_key=key) | Q(thumbnail_key=key))
        .exists()
    ):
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


__all__ = [
    "CONSENT_MESSAGE",
    "LANGUAGE_CODES",
    "LANGUAGE_MESSAGE",
    "NAME_MESSAGE",
    "TRIP_MESSAGE",
    "PrivateFile",
    "create_trip",
    "get_trip",
    "open_private_file",
    "revision_in_force",
    "trip_payload",
    "trips_of",
]


@transaction.atomic
def seal_for_analysis(trip, *, revision):
    """Transition once under the same row lock as photo upload/removal."""
    stamp = revision_in_force(trip, expected_revision=revision)
    trip.refresh_from_db(fields=["phase", "stage_status", "consent_at"])
    if trip.phase not in {Phase.DRAFT, Phase.INGESTING} or not trip.consent_at:
        raise conflict("The photo snapshot is not open for analysis.")
    trip.phase = Phase.ANALYZING
    trip.stage_status = StageStatus.OK
    trip.save(update_fields=["phase", "stage_status", "updated_at"])
    return stamp


@transaction.atomic
def advance_after_analysis(trip, *, revision):
    """Only the L1 barrier calls this after proving exact coverage."""
    revision_in_force(trip, expected_revision=revision)
    trip.refresh_from_db(fields=["phase"])
    if trip.phase != Phase.ANALYZING:
        raise conflict("The trip is not analyzing.")
    trip.phase = Phase.GROUPING
    trip.stage_status = StageStatus.OK
    trip.save(update_fields=["phase", "stage_status", "updated_at"])


@transaction.atomic
def advance_after_grouping(trip, *, revision):
    revision_in_force(trip, expected_revision=revision)
    trip.refresh_from_db(fields=["phase"])
    if trip.phase != Phase.GROUPING:
        raise conflict("The trip is not grouping.")
    trip.phase = Phase.PLANNING_INTERVIEW
    trip.stage_status = StageStatus.OK
    trip.save(update_fields=["phase", "stage_status", "updated_at"])


@transaction.atomic
def advance_after_interview_plan(trip, *, revision):
    revision_in_force(trip, expected_revision=revision)
    trip.refresh_from_db(fields=["phase"])
    if trip.phase != Phase.PLANNING_INTERVIEW:
        raise conflict("The trip is not planning its interview.")
    trip.phase = Phase.INTERVIEWING
    trip.stage_status = StageStatus.OK
    trip.save(update_fields=["phase", "stage_status", "updated_at"])


@transaction.atomic
def hold_interview(trip, *, revision):
    revision_in_force(trip, expected_revision=revision)
    trip.refresh_from_db(fields=["phase"])
    if trip.phase != Phase.INTERVIEWING:
        raise conflict("The trip is not interviewing.")
    trip.phase = Phase.INTERVIEW_CLOSED
    trip.save(update_fields=["phase", "updated_at"])


@transaction.atomic
def resume_interview(trip, *, revision):
    revision_in_force(trip, expected_revision=revision)
    trip.refresh_from_db(fields=["phase"])
    if trip.phase != Phase.INTERVIEW_CLOSED:
        raise conflict("The interview cannot resume in this phase.")
    trip.phase = Phase.INTERVIEWING
    trip.save(update_fields=["phase", "updated_at"])


@transaction.atomic
def advance_for_editorial_edit(trip, *, revision):
    """Advance the output revision; the editorial owner persists its new snapshot.

    Source acquisition is closed. The caller must persist the matching snapshot
    and edit receipt in the same outer transaction.
    """
    stamp = revision_in_force(trip, expected_revision=revision)
    trip.refresh_from_db(fields=["phase"])
    if trip.phase not in {Phase.INTERVIEW_CLOSED, Phase.EDITING}:
        raise conflict("Close the interview before applying an editorial edit.")
    if revision >= 32767:
        raise conflict("The revision limit is reached.")
    following = Revision.objects.create(
        trip=trip,
        number=revision + 1,
        reason=Revision.Reason.EDITORIAL_EDIT,
        limits=stamp.limits,
    )
    trip.current_revision = following.number
    trip.phase = Phase.EDITING
    trip.stage_status = StageStatus.STALE
    trip.save(update_fields=["current_revision", "phase", "stage_status", "updated_at"])
    return following
