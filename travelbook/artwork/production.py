"""Making the file of a request: the records read, the file written, the
component registered.

The pure work is in ``images``, ``photos`` and ``segmentation``; none of them
knows a record. This is where the two meet, in this order:

1. the request is read again as the database holds it, against its records, in
   the revision in force (``services.availability``): what is no longer true,
   or has no producer here, is not made;
2. the photos it names are looked up by their typed references -- the owner of
   the kind answers (``trips``, PR-04) -- and each is opened by its key
   (``core.storage``). The bytes are hashed here and must be the hash the
   record names, and the picture must be the size the record names: a photo is
   never replaced by another that looks like it;
3. the file is made in memory and written once under a key the storage made;
4. the component is registered through ``catalog.lifecycle.register_file``,
   which opens, hashes and measures the file itself and moves the request to
   ready -- or refuses, and the file just written is removed again.

The image work holds no lock and no transaction: the file is written before
anything is locked, and the last look at the request is taken under the lock
by ``register_file``. A result made for another revision gets 409, and nothing
stays in the storage. A job that cannot make its request fails it
(``handle``); a job that finds the request stale or excluded leaves it as it
is.

The photos of a trip are ``trips.Asset`` rows (PR-04), read through the
reference convention -- ``photo_of`` asks whoever answers for the kind
``asset`` -- and a montage decodes and reduces its photos one at a time, so
a header of twelve keeps one photo's pixels in the worker, not twelve's.
"""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.conf import settings
from django.db import InterfaceError, OperationalError, transaction
from django.db.models import Exists, Q
from django.utils import timezone

from travelbook.artwork import capabilities, evidence, images, photos, segmentation, services
from travelbook.artwork.images import Refused
from travelbook.catalog import lifecycle
from travelbook.contracts.problems import MAX_REPORTED
from travelbook.core import refs
from travelbook.core.errors import CONFLICT, UNPROCESSABLE, ApiError, conflict
from travelbook.core.refs import Ref
from travelbook.core.storage import InvalidKey, LocalStorage, key_belongs_to, parse_key
from travelbook.jobs import services as jobs
from travelbook.trips import services as trips

if TYPE_CHECKING:
    from collections.abc import Sequence

    from travelbook.catalog.models import Component, ComponentRequest
    from travelbook.jobs.interface import Job
    from travelbook.trips.models import Trip

logger = logging.getLogger(__name__)

# The origins a file of a photo type may have, as ``catalog.models.Origin``
# names them (reached by their value: the models of another module are not
# imported here).
DOCUMENT, CROP = "document", "photo_crop"
# The least a located subject spans of the photo, in pixels, on either side.
# Under it the box is a speck of the analysis, not a subject: nothing is cut
# around it, and a detail of it is not made.
SUBJECT_MIN_PIXELS = 8

# What made a file, and in which version of its rules.
MADE_BY = {
    "V01": "photo@1",
    "V02": "cutout@1",
    "V06": "montage@1",
    "V07": "photo@1",
    "V10": "photo@1",
    "V12": "photo@1",
}
# Where a file is written. A file made of one photo is a derivative of it; a
# montage is composed, and is art.
DERIVATIVE, ART = "derivative", "art"

# What the job payload holds: the request and the place its file is made for.
REQUEST = "request"
TARGET = "target"
# This module's operation of the job runner (``travelbook.jobs.registry``).
OPERATION = "produce_component"
_HASH = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True, slots=True)
class Photo:
    """A photo of a trip as a request names it: the shape agreed for
    ``trips.Asset`` (PR-04), and nothing more than what is made here."""

    ref: str
    # The key of the original in the private storage.
    key: str
    # After orientation: the boxes of the objects of the photo are relative to it.
    width: int
    height: int
    content_hash: str
    # The suffix of the stored original.
    format: str


@dataclass(frozen=True, slots=True)
class Source:
    """A photo as it was read: the record, the bytes, and the picture."""

    photo: Photo
    data: bytes
    picture: images.Decoded


# --- The photos a request names ---------------------------------------------------


def photo_of(trip_id, asset_ref: str, revision: int) -> Photo:
    """The photo ``asset_ref`` names, as its record says.

    The record is asked for through the reference convention: whoever answers
    for the kind ``asset`` (PR-04). Only the original of a photo is made into
    a file of a book, never its proxy -- the proxy is what a model is shown.
    A photo that is not a record of this trip in force, or whose record is not
    one a file can be made from, is refused.
    """
    try:
        ref = Ref.parse(asset_ref)
    except ValueError:
        ref = None
    if ref is None or ref.kind != "asset":
        raise Refused("a photo is named by an asset reference")
    outcome = refs.resolve(trip_id, ref, revision=revision)
    record = outcome.record if outcome.ok else None
    if record is None:
        raise Refused(f"{ref} is not a photo of this trip that is in force")

    key = getattr(record, "original_key", None)
    width, height = getattr(record, "width", None), getattr(record, "height", None)
    content_hash = getattr(record, "content_hash", None)
    if not isinstance(key, str) or not key:
        raise Refused(f"{ref} has no original to make a file from")
    try:
        _trip, category, _stem, suffix = parse_key(key)
    except InvalidKey:
        raise Refused(f"{ref} names no file of the private storage") from None
    if category != "original" or not key_belongs_to(key, trip_id):
        raise Refused(f"{ref} does not name the original of a photo of this trip")
    if type(width) is not int or type(height) is not int or min(width, height) < 1:
        raise Refused(f"{ref} has no size after orientation")
    if not isinstance(content_hash, str) or not _HASH.fullmatch(content_hash):
        raise Refused(f"{ref} has no content hash")
    return Photo(str(ref), key, width, height, content_hash, suffix)


def read(trip_id, photo: Photo, *, limit: images.Size | None = None) -> Source:
    """Open a photo by its key, check that it is the file its record names,
    and decode it.

    The key must be one of this trip's namespace, the bytes must have the
    hash the record names -- a file that was changed or swapped is not the
    photo -- and the picture must be the size the record names after
    orientation: the boxes of its objects were found relative to that
    picture. ``Refused`` names what is wrong.
    """
    if not key_belongs_to(photo.key, trip_id):
        raise Refused(f"{photo.ref} does not name a file of this trip")
    try:
        with LocalStorage(settings.MEDIA_ROOT_PRIVATE).open(photo.key) as handle:
            data = handle.read()
    except InvalidKey as error:
        raise Refused(f"{photo.ref} names no file of the private storage") from error
    # What the storage raises beside a bad key -- a disk that did not answer,
    # a file that vanished mid-read -- is its own trouble, and the next
    # attempt may pass where this one failed: it is never a refusal. It
    # leaves the handler as the retryable failure it is, and the runner asks
    # again; the request waits, queued.
    if images.digest(data) != photo.content_hash:
        raise Refused(f"{photo.ref} is not the file its record names: the bytes differ")
    try:
        picture = images.decode(data, limit=limit, max_pixels=settings.MAX_IMAGE_PIXELS)
    except images.Refused as error:
        raise Refused(f"{photo.ref} cannot be read: {error}") from error
    if (picture.size.width, picture.size.height) != (photo.width, photo.height):
        raise Refused(
            f"{photo.ref} is a picture of {picture.size.width} × {picture.size.height} pixels "
            f"after orientation, not of {photo.width} × {photo.height} as its record says"
        )
    # What a header declares and what a decoder delivers can disagree, and
    # the caps a photo is taken within are read again over what arrived.
    if picture.image.width * picture.image.height > settings.MAX_IMAGE_PIXELS:
        raise Refused(f"{photo.ref} has more pixels than this build reads")
    if len(data) > settings.MAX_IMAGE_BYTES:
        raise Refused(
            f"{photo.ref} is larger than the {settings.MAX_IMAGE_BYTES} bytes an image may take"
        )
    return Source(photo, data, picture)


def subjects_of(trip_id, revision: int, request: ComponentRequest) -> tuple[images.Region, ...]:
    """The subjects a file of the photo must keep: the objects the request
    names -- what it is about and what it asks for -- each as it was located
    in the photo. They are protected.

    An object the request names that was not located -- no box, or one the
    analysis only supposes -- has no region here; the materialization says of
    a detail or a cutout that it cannot be made for it. Every other object
    located in the photo is not read here: knowledge has no read for them in
    this build, so a caller that knows them hands them to ``produce`` as
    ``subjects``.
    """
    found: list[images.Region] = []
    payload = request.payload if isinstance(request.payload, dict) else {}
    for value in (request.subject_ref, payload.get("object_ref")):
        if not isinstance(value, str) or any(region.name == value for region in found):
            continue
        try:
            ref = Ref.parse(value)
        except ValueError:
            continue
        if ref.kind != "object":
            continue
        record = evidence.read(trip_id, [ref], revision).get(str(ref))
        box = record.get("bbox_xyxy") if record is not None else None
        if record is not None and record.get("certainty") != "visible":
            # What the analysis only supposes is not located: nothing is cut
            # around a guess.
            box = None
        if box is None:
            continue
        try:
            found.append(images.Region(*box, name=str(ref), protected=True))
        except (TypeError, ValueError):
            # A box outside the picture, or one with no area, is not located.
            continue
    return tuple(found)


def _located(regions: Sequence[images.Region], size: images.Size) -> tuple[images.Region, ...]:
    """The subjects a frame must keep: those a file can see. A box that spans
    less than ``SUBJECT_MIN_PIXELS`` of the photo on a side is a speck, not a
    located subject: nothing is cut around it, and a detail of it is refused
    like one of an object that was not located at all."""
    kept = []
    for region in regions:
        box = images.pixels(region, size)
        if min(box[2] - box[0], box[3] - box[1]) >= SUBJECT_MIN_PIXELS:
            kept.append(region)
    return tuple(kept)


def _asset_refs(request: ComponentRequest) -> tuple[str, ...]:
    payload = request.payload if isinstance(request.payload, dict) else {}
    if request.type == "V06":
        found = payload.get("asset_ids")
        if isinstance(found, list) and all(isinstance(item, str) for item in found):
            return tuple(found)
        return ()
    one = payload.get("asset_id")
    return (one,) if isinstance(one, str) else ()


# --- The request as it is, and what was made for it --------------------------------


def _request_of(trip_id, ident: str, revision: int) -> ComponentRequest | None:
    """The request ``ident`` as the database holds it now, asked for by its
    reference: the owner of the kind ``request`` says whether it is in force.

    A request that was excluded gets the answer the lifecycle gives (409), and
    so does one that was made in a later revision than ``revision``: it is not
    this job's to make. None when it is no request of this trip.
    """
    outcome = refs.resolve(trip_id, Ref("request", ident), revision=revision)
    if outcome.ok:
        return outcome.record
    if outcome.verdict is refs.Verdict.INACTIVE:
        raise conflict(
            f"The request is {lifecycle.EXCLUDED}; it cannot be made now.",
            {"status": lifecycle.EXCLUDED},
        )
    if outcome.verdict is refs.Verdict.STALE:
        raise conflict(
            "The request was made in a later revision than the one this result is made for.",
            {"revision": revision},
        )
    return None


def _held(trip: Trip, request: ComponentRequest, revision: int) -> ComponentRequest:
    """The request as the database holds it now, or the mistake of a caller
    that hands in a request of another trip or none."""
    current = _request_of(trip.id, str(request.pk), revision)
    if current is None:
        raise ValueError("the request is not a request of this trip")
    return current


def _made(request: ComponentRequest) -> Component | None:
    """The component of a request that is ready and in force; None otherwise."""
    if request.status != lifecycle.READY:
        return None
    component = lifecycle.component_of(request)
    if component is None or not lifecycle.component_in_force(request):
        return None
    return component


def _same_place(component: Component, place: images.Size) -> bool:
    geometry = component.geometry if isinstance(component.geometry, dict) else {}
    return geometry.get("target") == [place.width, place.height]


# --- Making the file --------------------------------------------------------------


def produce(
    trip: Trip,
    request: ComponentRequest,
    *,
    target: images.Size | tuple[int, int] | None = None,
    subjects: Sequence[images.Region] = (),
    profile: capabilities.Profile | None = None,
    expected_revision: int | None = None,
) -> Component:
    """Make the file of a request and register it: the request is then ready.

    ``target`` is the place the file is made for, in pixels -- the slot of the
    page at the print resolution -- or None for the largest place the type
    takes. ``subjects`` are the located objects of the photo that the request
    does not name itself, with the protected ones marked. ``profile`` is the
    ways of making a component that have a producer; the one of this build is
    used when none is given.

    A request that is ready already is not made twice: its component is
    returned when it was made for the same place. A request that is stale, was
    excluded, rests on something out of force, or is of a type that has no
    producer here, gets 409 and nothing is made. A photo that is changed or
    not what its record says refuses the file (``Refused``): it is never
    replaced by another. A photo the storage cannot hand over right now is
    not a refusal: the trouble of the storage is raised as it is, and the
    attempt is asked again.

    Nothing is made for a candidate: the request must have been selected --
    the ask (``enqueue``) schedules an approved one itself, by
    ``services._schedule``, its own private move.
    """
    if request.trip_id != trip.id:
        raise ValueError("the request is not a request of this trip")
    if request.type not in MADE_BY:
        # A type this build does not make is the handler's refusal, not a
        # mistake of the caller: produce is called by ``handle`` with whatever
        # the job names.
        raise ValueError(f"{request.type} is not made by this module")
    if trip.consent_at is None:
        # The consent of the trip (spec/02) is on record before a photo of it
        # is made into a file. The photos of PR-04 carry no flag of their own;
        # the consent of the trip is what this build can verify (ADR-0049).
        raise Refused("the consent to process the photos of this trip is not on record", path="$")
    way = profile if profile is not None else capabilities.current()
    revision = trips.revision_in_force(trip, expected_revision=expected_revision)
    current = _held(trip, request, revision.number)
    # The place is refused here, before anything is read: a place the type
    # does not take makes nothing, and no file is opened for it.
    try:
        place = photos.place_of(request.type, target)[1]
    except Refused as error:
        raise Refused(str(error), path=f"$.payload.{TARGET}") from error

    existing = _made(current)
    if existing is not None:
        if not _same_place(existing, place):
            raise conflict(
                "The request was already made for another place.",
                {"place": existing.geometry.get("target") if existing.geometry else None},
            )
        return existing

    found = services.availability(trip, current, profile=way, expected_revision=revision.number)
    if current.status not in lifecycle.FILE_FROM:
        # The same answer the lifecycle gives: selected is what a file is made for.
        raise conflict(
            f"The request is {current.status}; it cannot be made now.", {"status": current.status}
        )
    if not found.inputs_ok or not found.capability:
        problems = services._reasons(found, current)
        raise conflict(
            "The request cannot be made here and now.",
            {
                "status": current.status,
                "problems": [problem.as_json() for problem in problems[:MAX_REPORTED]],
            },
        )

    asset_path = "$.payload.asset_ids" if current.type == "V06" else "$.payload.asset_id"
    asset_refs = _asset_refs(current)
    if not asset_refs:
        raise Refused("the request names no photo", path=asset_path)
    if len(set(asset_refs)) != len(asset_refs):
        # One photo named twice would be one photo shown twice in a header
        # that reads as separate photos: the request is not made.
        raise Refused("the same photo is named twice", path="$.payload.asset_ids")
    try:
        records = [photo_of(trip.id, asset_ref, revision.number) for asset_ref in asset_refs]
    except Refused as error:
        raise Refused(str(error), path=asset_path) from error
    hashes = [record.content_hash for record in records]

    if current.type == "V06":
        # A header's photos arrive one at a time: each is decoded, drawn onto
        # the canvas and let go before the next is decoded -- a header of
        # twelve keeps one photo's pixels in the worker, not twelve's. One
        # helper holds one tile's source and is let go with it, so the
        # previous picture is gone before the next one decodes. A refusal of
        # one photo is about the photos the payload names.
        def tile(record: Photo):
            try:
                source = read(trip.id, record, limit=place)
            except Refused as error:
                raise Refused(str(error), path=asset_path) from error
            yield source.picture, record.ref

        def tiles():
            for record in records:
                yield from tile(record)

        rendered = photos.montage(tiles(), place, count=len(records))
        geometry_assets = [
            {"ref": record.ref, "content_hash": record.content_hash} for record in records
        ]
        input_hashes = hashes
    else:
        try:
            sources = [read(trip.id, record, limit=None) for record in records]
        except Refused as error:
            raise Refused(str(error), path=asset_path) from error
        picture = sources[0].picture
        geometry_assets = [
            {"ref": source.photo.ref, "content_hash": source.photo.content_hash}
            for source in sources
        ]
        input_hashes = [source.photo.content_hash for source in sources]
        held = (*subjects_of(trip.id, revision.number, current), *subjects)
        held = _located(held, images.Size(picture.image.width, picture.image.height))
        seed = next(
            (region for region in held if region.name == current.payload.get("object_ref")), None
        )

    if current.type == "V01":
        rendered = photos.photo(picture, place)
    elif current.type == "V07":
        rendered = photos.wide(picture, place, hold=held)
    elif current.type == "V10":
        if seed is None:
            raise Refused(
                "the detail names an object that was not located in the photo",
                path="$.payload.object_ref",
            )
        try:
            rendered = photos.inset(
                picture, seed, place, hold=tuple(r for r in held if r is not seed)
            )
        except Refused as error:
            # The detail is made for the object it names: what refuses it is
            # about that object.
            raise Refused(str(error), path="$.payload.object_ref") from error
    elif current.type == "V12":
        rendered = photos.artifact(
            picture, seed, place, hold=tuple(r for r in held if r is not seed)
        )
    elif current.type == "V02":
        segmenter = segmentation.available()
        if seed is None:
            raise Refused(
                "the cutout names an object that was not located in the photo",
                path="$.payload.object_ref",
            )
        if segmenter is None:
            raise Refused(
                "no segmenter is available here, so the cutout is not made", path="$.type"
            )
        try:
            rendered = segmentation.cutout(picture, segmenter, seed, place)
        except Refused as error:
            raise Refused(str(error), path="$.payload.object_ref") from error

    if len(rendered.data) > settings.MAX_IMAGE_BYTES:
        # What an upload may take, a file made of one may not exceed either.
        raise Refused(
            f"the file is larger than the {settings.MAX_IMAGE_BYTES} bytes an image may take",
            path="$",
        )

    geometry = dict(rendered.geometry)
    geometry["assets"] = geometry_assets
    # What the file takes, as the producer measured it. The component has no
    # byte column of its own (catalog.models): it is stored here, with the
    # geometry, until one exists.
    geometry["byte_size"] = rendered.byte_size
    origin = (
        DOCUMENT
        if current.type == "V01" or (current.type in ("V07", "V12") and geometry["crop"] is None)
        else CROP
    )
    provenance = {"producer": "host", "input_hash": _input_hash(input_hashes)}
    if current.type == "V02":
        provenance["model_id"] = f"local/{segmenter.model}@{segmenter.version}"

    storage = LocalStorage(settings.MEDIA_ROOT_PRIVATE)
    key = storage.save(
        trip.id, ART if current.type == "V06" else DERIVATIVE, rendered.data, rendered.suffix
    )
    try:
        component = lifecycle.register_file(
            trip,
            current,
            key,
            origin=origin,
            made_by=MADE_BY[current.type],
            provenance_value=provenance,
            geometry=geometry,
            expected_revision=revision.number,
            profile=way,
        )
    except (OperationalError, InterfaceError):
        # The outcome of the registration is unknown: the commit may have
        # stood, and a component of this trip may name this file. A file a
        # component names is never taken away -- the file stays, and what no
        # component names is an orphan that the cleanup of PR-30 finds.
        logger.warning("The registration of a file ended in a database error; its file stays.")
        raise
    except BaseException as error:
        # Nothing of a file that is no component stays in the storage.
        try:
            storage.delete(key)
        except OSError as failure:
            logger.warning("A file could not be removed (%s).", type(failure).__name__)
        if (
            isinstance(error, ApiError)
            and error.status == CONFLICT
            and error.details == {"status": lifecycle.READY}
        ):
            # Made meanwhile by another run of the same job: that one counts.
            try:
                again = _held(trip, request, revision.number)
            except ApiError:
                again = None  # excluded or stale meanwhile: the error stands
            existing = _made(again) if again is not None else None
            if existing is not None and _same_place(existing, place):
                request.status = again.status
                return existing
        raise
    request.status = current.status
    return component


def _input_hash(hashes: Sequence[str]) -> str:
    """``input_hash`` of the provenance: the SHA-256 of the source file, or,
    of a montage, of the hashes of its sources in their order."""
    return hashes[0] if len(hashes) == 1 else images.digest("".join(hashes).encode("ascii"))


# --- The job ----------------------------------------------------------------------


def enqueue(
    trip: Trip,
    request: ComponentRequest,
    target: images.Size | tuple[int, int] | None = None,
    *,
    skip: ComponentRequest | None = None,
) -> tuple[jobs.Job, bool]:
    """The production of one request as a job of the runner, through
    ``jobs.services.enqueue``: the logical key is the trip, the operation, the
    request and the place -- two asks for the same work of one revision are
    one row, and the message to a worker goes at the commit that made it.

    This ask is the one door: it takes a request that is approved -- and
    schedules it here, in its own transaction -- or one that is queued
    already, always of the revision in force (anything else is 409), and
    passes that revision to the job, so a job is never made for a revision
    the trip has left. A place the type does not take is 422, decided before
    any row is locked: a job is not made for a corner. Before the job is
    made the trip's requests are reconciled -- a queued request whose job
    ended outside the handler does not wait for a new one; ``skip`` leaves
    one request out of the reconciliation, for the door that re-queues a
    request whose job it is about to ask for again. The job is made BEFORE
    the request's row is locked: a refusal of the state under the lock rolls
    the job back with the transaction, and nothing is left queued without
    the job that makes it. The place of a component comes from the layout of
    a book, which no lane of this build computes yet: the first caller is an
    integration item of the layout PRs.
    """
    with transaction.atomic():
        revision = trips.revision_in_force(trip)
        if request.revision_id != revision.pk:
            raise conflict(
                "The request was made for another revision than the one in force.",
                {"revision": revision.number, "request_revision": request.revision.number},
            )
        try:
            place = photos.place_of(request.type, target)[1]
        except Refused as error:
            raise ApiError(
                "invalid_input",
                str(error),
                UNPROCESSABLE,
                {"reason": str(error), "path": "$.target"},
                retryable=False,
            ) from error
        reconcile(trip, skip=skip)
        payload = {REQUEST: str(request.pk), TARGET: [place.width, place.height]}
        job, made = jobs.enqueue(
            trip, operation=OPERATION, payload=payload, revision=revision.number
        )
        current = lifecycle.locked(trip, request, revision)
        if current.status == lifecycle.APPROVED:
            current = services._schedule(trip, current, expected_revision=revision.number)
        if current.status != lifecycle.QUEUED:
            raise conflict(
                "The production of a request is asked for when it is queued.",
                {"status": current.status},
            )
        return job, made


def retry(
    trip: Trip,
    request: ComponentRequest,
    target: images.Size | tuple[int, int] | None = None,
) -> tuple[jobs.Job, bool]:
    """The one door back in: a production that failed cannot be made to run
    again by the runner -- a retry of its job would find its request failed
    and refuse it. Here the request moves to queued (``services._retry``,
    which says again what can be made) and the job of the place asked for is
    looked up first -- by the place as ``photos.place_of`` gives it, for a
    place above the type's longest side is stored reduced (a header asked as
    (1800, 600) is a job of [1795, 598]); with no place given, the newest
    job of the request. The one it failed for is re-queued, its attempts
    kept: the ask would otherwise be answered with that dead row and the
    next reconciliation would fail the request again. Another place makes a
    new job, and a place the type does not take is 422. In one transaction
    that holds the one order of the locks -- the trip's row, then the
    request's, then the job's -- with the reconciliation leaving this
    request out: its dead job is why the door exists."""
    with transaction.atomic():
        revision = trips.revision_in_force(trip)
        if request.revision_id != revision.pk:
            raise conflict(
                "The request was made for another revision than the one in force.",
                {"revision": revision.number, "request_revision": request.revision.number},
            )
        current = lifecycle.locked(trip, request, revision)
        if current.status != lifecycle.FAILED:
            raise conflict(
                "A production is asked again when its request is failed.",
                {"status": current.status},
            )
        services._retry(trip, current, expected_revision=revision.number)
        earlier = jobs.Job.objects.filter(
            trip_id=trip.pk,
            operation=OPERATION,
            revision=revision.number,
            payload__contains={REQUEST: str(current.pk)},
        ).order_by("-created_at")
        if target is not None:
            # The place as ``place_of`` gives it: the stored target is the
            # reduced one, so a raw ask above the longest side would miss its
            # job and answer the dead row as it is.
            try:
                place = photos.place_of(current.type, target)[1]
            except Refused as error:
                raise ApiError(
                    "invalid_input",
                    str(error),
                    UNPROCESSABLE,
                    {"reason": str(error), "path": "$.target"},
                    retryable=False,
                ) from error
            earlier = earlier.filter(payload__contains={TARGET: [place.width, place.height]})
        earlier = earlier.first()
        if earlier is not None:
            if earlier.status in (jobs.Status.QUEUED, jobs.Status.RUNNING, jobs.Status.PAUSED):
                return earlier, False  # already on its way: the ask is answered
            return jobs.retry(trip, earlier.id), False
        return enqueue(trip, current, target, skip=current.pk)


def _target(payload: Mapping) -> tuple[int, int] | None:
    """The place the job names, checked before anything is read: exactly two
    whole numbers of at least one pixel. Anything else is refused. Whether the
    place is one the type takes is ``photos.place_of``'s to refuse, also
    before any file is read."""
    asked = payload.get(TARGET)
    if asked is None:
        return None
    where = f"$.payload.{TARGET}"
    if not isinstance(asked, list | tuple) or len(asked) != 2:
        raise Refused("the place of the file is a width and a height in pixels", path=where)
    width, height = asked
    for value in (width, height):
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise Refused(
                "the place of the file is two whole numbers of one pixel or more", path=where
            )
    return (width, height)


def _unacceptable(error: Refused) -> ApiError:
    """A refusal is the end of the job, not a failure to be asked about again:
    the same payload would be refused the same way. It leaves as 422, under
    the refusal's own code, with its reason and the path that is wrong."""
    return ApiError(
        error.code,
        str(error),
        UNPROCESSABLE,
        {"reason": str(error), "path": error.path or "$.payload"},
        retryable=False,
    )


def _settle_failed(job: Job, request: ComponentRequest) -> None:
    """The job of a request ended without its file: the request does not wait
    for it any more. queued → failed, with a compare-and-set on the request's
    revision: only a request that is still queued of the revision it was made
    in moves. One that was excluded, made or retried meanwhile stays as it is,
    and so does a request of a revision this job is not for.

    The fence is in the statement's own WHERE: the settle lands only while
    this worker still holds the job -- the row running under its lease. A
    worker that lost the job -- it was cancelled, paused, or its lease ran
    out and another worker took it -- settles nothing; the one that holds it,
    or the reconciliation, decides. A job that no row carries -- the handler
    asked directly, as a test does -- is fenced by nobody.

    One statement, and no lock: the one order of the locks (ADR-0048, item
    10) is held by the moves that lock, and an update of one row closes no
    cycle. A request that a deleted trip took with it matches nothing, and
    nothing is written."""
    owner = getattr(job, "lease_owner", "")
    held = Q(
        Exists(jobs.Job.objects.filter(pk=job.id, status=jobs.Status.RUNNING, lease_owner=owner))
    )
    absent = ~Q(Exists(jobs.Job.objects.filter(pk=job.id)))
    moved = (
        lifecycle.ComponentRequest.objects.filter(
            pk=request.pk,
            status=lifecycle.QUEUED,
            revision_id=request.revision_id,
        )
        .filter(held | absent)
        .update(status=lifecycle.FAILED, updated_at=timezone.now())
    )
    if moved:
        request.status = lifecycle.FAILED


def reconcile(trip: Trip, skip: ComponentRequest | None = None) -> int:
    """The owner's settle for the ends that happen without the handler: a
    job staled by an advance of the revision, cancelled, ended by the
    reconciler, its attempts used up -- its request does not wait for it.
    Every queued request of the trip whose `produce_component` job is no
    longer live is failed, by compare-and-set on the request's own revision;
    the end itself is named in the job's own row. A request that no job was
    asked for yet is left alone: its job is on its way. Called where the
    trip is read for production -- after the revision check of
    ``artwork.services.availability``, and inside ``enqueue`` before a job
    is made. ``skip`` names one request the reconciliation leaves alone: the
    door that re-queues its dead job (``retry``) answers to it. The trip's
    jobs are read once and the decision is made here, in Python; the settle
    is one statement, whatever the number of requests. Answers how many
    requests were failed."""
    waiting = lifecycle.ComponentRequest.objects.filter(trip_id=trip.pk, status=lifecycle.QUEUED)
    if skip is not None:
        waiting = waiting.exclude(pk=getattr(skip, "pk", skip))
    waiting = list(waiting.only("pk", "revision_id"))
    if not waiting:
        return 0
    known: set[str] = set()
    live_by_request: dict[str, bool] = {}
    for row in jobs.Job.objects.filter(trip_id=trip.pk, operation=OPERATION).only(
        "payload", "status", "retry_after"
    ):
        named = (row.payload or {}).get(REQUEST)
        known.add(named)
        live = row.status in (jobs.Status.QUEUED, jobs.Status.RUNNING, jobs.Status.PAUSED) or (
            row.status == jobs.Status.FAILED and row.retry_after is not None
        )
        live_by_request[named] = live_by_request.get(named, False) or live
    gone = [
        request
        for request in waiting
        if str(request.pk) in known and not live_by_request.get(str(request.pk), False)
    ]
    if not gone:
        return 0
    return lifecycle.ComponentRequest.objects.filter(
        pk__in=[request.pk for request in gone],
        status=lifecycle.QUEUED,
        revision_id__in={request.revision_id for request in gone},
    ).update(status=lifecycle.FAILED, updated_at=timezone.now())


def _kept(job: Job, request: ComponentRequest) -> dict | None:
    """What an earlier attempt of this job kept (``jobs.services.checkpoint``):
    the component it made -- what a redelivery must not pay for twice. A job
    delivered twice answers what it kept and makes nothing twice. What it
    kept counts only while it is still the component of this request, and
    the request is ready: anything else is a checkpoint of an attempt whose
    end did not stand, and the job makes its request again (``produce``
    decides what that comes to)."""
    kept = job.result if isinstance(job.result, Mapping) else {}
    named = kept.get("component")
    if not isinstance(named, str) or request.status != lifecycle.READY:
        return None
    component = lifecycle.component_of(request)
    if component is None or str(component.pk) != named:
        return None
    return dict(kept)


def handle(job: Job) -> dict:
    """The handler of the job runner for the production of one request
    (``jobs.interface``): ``job.payload`` names the request and the place its
    file is made for, ``{"request": <id>, "target": [width, height]}``.

    The payload is read before any work, and a job whose payload names no
    request, or a place that is not two whole numbers of a pixel or more, is
    refused: it leaves as a 422 that is never asked again -- the same payload
    would be refused the same way. A type this build does not make is
    refused the same way, at the first attempt.

    Every end this handler meets settles its request -- a refusal of its
    material or of its place, a 422, a 409 that says the trip moved on or
    the request is out of force -- by a compare-and-set on the request's own
    revision, fenced by the lease: a worker that lost the job settles
    nothing. The ends that happen without the handler are the
    reconciliation's (``reconcile``). A failure that another attempt may
    pass is not final: the request waits, queued, for the runner's retry.

    A job delivered twice (``job.result`` holds what an earlier attempt kept)
    answers what it kept, and makes nothing twice.
    """
    payload = job.payload if isinstance(job.payload, Mapping) else {}
    try:
        ident = str(uuid.UUID(str(payload.get(REQUEST))))
    except (ValueError, TypeError, AttributeError):
        raise _unacceptable(
            Refused("the job names no request", path=f"$.payload.{REQUEST}")
        ) from None
    request = _request_of(job.trip.id, ident, job.revision)
    if request is None:
        raise _unacceptable(
            Refused("the job names no request of this trip", path=f"$.payload.{REQUEST}")
        ) from None
    kept = _kept(job, request)
    if kept is not None:
        return kept
    if request.type not in MADE_BY:
        _settle_failed(job, request)
        raise _unacceptable(
            Refused(
                f"{request.type} is not made by this module", code="invalid_input", path="$.type"
            )
        ) from None
    try:
        target = _target(payload)
    except Refused as error:
        _settle_failed(job, request)
        raise _unacceptable(error) from None
    try:
        component = produce(job.trip, request, target=target, expected_revision=job.revision)
    except Refused as error:
        _settle_failed(job, request)
        raise _unacceptable(error) from error
    except ApiError as error:
        # A final end settles it; one that another attempt may pass -- a
        # provider that did not answer, a transient trouble of the storage --
        # leaves the request queued for the runner's retry.
        if not error.retryable:
            _settle_failed(job, request)
        raise
    return {"component": str(component.id), "content_hash": component.content_hash}


__all__ = [
    "ART",
    "CROP",
    "DERIVATIVE",
    "DOCUMENT",
    "MADE_BY",
    "OPERATION",
    "SUBJECT_MIN_PIXELS",
    "Photo",
    "Refused",
    "Source",
    "enqueue",
    "handle",
    "photo_of",
    "produce",
    "read",
    "reconcile",
    "retry",
    "subjects_of",
]
