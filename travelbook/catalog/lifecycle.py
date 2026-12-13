"""Server-only lifecycle operations. Every mutation holds the trip/revision lock."""

from __future__ import annotations

import hashlib
from contextlib import nullcontext
from io import BytesIO

from django.conf import settings
from django.db import connection, transaction
from PIL import Image, UnidentifiedImageError

from travelbook.catalog import capabilities, services, verified
from travelbook.catalog.models import (
    Component,
    ComponentRequest,
    LifecycleEvent,
    Origin,
    ProductionRecord,
    Replacement,
    RequestStatus,
    ReviewStatus,
)
from travelbook.core import provenance
from travelbook.core.errors import ApiError, conflict, not_found, unprocessable
from travelbook.core.storage import InvalidKey, LocalStorage, key_belongs_to, parse_key
from travelbook.core.text import unstorable
from travelbook.trips import corpus as trip_corpus
from travelbook.trips import services as trips

# The complete owner-approved matrix. Same-state writes are not transitions.
TRANSITIONS = frozenset(
    {
        ("candidate", "approved"),
        ("candidate", "excluded"),
        ("approved", "queued"),
        ("approved", "excluded"),
        ("queued", "ready"),
        ("queued", "failed"),
        ("queued", "excluded"),
        ("ready", "excluded"),
        ("failed", "queued"),
        ("failed", "excluded"),
        ("excluded", "candidate"),
    }
)


# Knowledge owns semantic evidence. Registration avoids a reverse module import.
_evidence_owner = None


def register_evidence_owner(check):
    global _evidence_owner
    if _evidence_owner is not None and _evidence_owner is not check:
        raise RuntimeError("The materialization evidence owner is already registered.")
    _evidence_owner = check


def _authenticate_evidence(trip, request, origin, supplied_hashes, *, data=None, local=False):
    if _evidence_owner is None:
        raise conflict("The materialization evidence owner is unavailable.")
    actual = _evidence_owner(trip, request, origin, data=data, **({"local": True} if local else {}))
    if actual != supplied_hashes:
        raise conflict("Production evidence no longer matches the admitted identity.")


def permits(before: str, after: str) -> bool:
    return (before, after) in TRANSITIONS


def _locked(trip, request_id, expected_revision):
    revision = trips.revision_in_force(trip, expected_revision=expected_revision)
    try:
        return ComponentRequest.objects.select_for_update().get(
            pk=request_id, trip_id=trip.pk, revision_id=revision.pk
        )
    except ComponentRequest.DoesNotExist:
        raise not_found() from None


def _last(request):
    return request.events.order_by("-sequence").first()


def _queued(request, attempt_id):
    attempt = _last(request)
    if (
        request.status != RequestStatus.QUEUED
        or attempt is None
        or attempt.after != RequestStatus.QUEUED
        or attempt.pk != attempt_id
    ):
        raise conflict("This production attempt is no longer current.")
    return attempt


def _move(trip, request, after, *, attempt=None, admitted_key=None):
    if not permits(request.status, after):
        raise conflict("This component lifecycle transition is not permitted.")
    previous = _last(request)
    before = request.status
    event = LifecycleEvent.objects.create(
        request=request,
        before=before,
        after=after,
        sequence=1 if previous is None else previous.sequence + 1,
        attempt=attempt,
        admitted_key=admitted_key,
    )
    request.status = after
    request.save(update_fields=["status", "updated_at"])
    if (before == RequestStatus.EXCLUDED or after == RequestStatus.EXCLUDED) and not (
        request.producer == "L5" and request.type.startswith("T")
    ):
        trip_corpus.changed(trip)
    return event


@transaction.atomic
def transition(
    trip, request_id, after, *, expected_revision, attempt_id=None, production_inputs=None
):
    """Ordinary server transitions; ready and reactivation have dedicated admission."""
    request = _locked(trip, request_id, expected_revision)
    if after in (RequestStatus.READY, RequestStatus.CANDIDATE):
        raise conflict("Use the dedicated content or owner admission.")
    if not permits(request.status, after):
        raise conflict("This component lifecycle transition is not permitted.")
    if after in (RequestStatus.APPROVED, RequestStatus.QUEUED):
        if request.activation is not None:
            raise conflict("The request is conditional.")
        if Replacement.objects.filter(predecessor=request).exists():
            raise conflict("This request has a successor.")
    admitted_key = None
    if after == RequestStatus.QUEUED:
        if not isinstance(production_inputs, dict) or set(production_inputs) != {
            "origin",
            "production_version",
            "configuration_hash",
            "evidence_hashes",
        }:
            raise conflict("Queue admission requires the complete production input.")
        if verified.local_version(production_inputs["production_version"]):
            raise conflict("Local artwork requires fenced downstream verification.")
        _authenticate_evidence(
            trip, request, production_inputs["origin"], production_inputs["evidence_hashes"]
        )
        admitted_key = _identity(trip, request, **production_inputs)
    elif production_inputs is not None:
        raise conflict("Production inputs belong to queue admission.")
    attempt = None
    if after == RequestStatus.FAILED:
        attempt = _queued(request, attempt_id)
    elif request.status == RequestStatus.QUEUED:
        attempt = _last(request)
        # A pre-history queue can be excluded, but cannot claim a failed
        # or completed attempt. Owner reactivation starts a fresh admission.
        if attempt is None and (after != RequestStatus.EXCLUDED or attempt_id is not None):
            raise conflict("An untracked legacy queue may only be excluded.")
    return _move(trip, request, after, attempt=attempt, admitted_key=admitted_key)


@transaction.atomic
def reactivate(user, trip_id, request_id, *, expected_revision):
    """An authenticated owner explicitly restores an excluded request to candidate."""
    trip = trips.get_trip(user, trip_id)
    request = _locked(trip, request_id, expected_revision)
    if Replacement.objects.filter(predecessor=request).exists():
        raise conflict("A successor already represents this request.")
    return _move(trip, request, RequestStatus.CANDIDATE)


@transaction.atomic
def replace_excluded(user, trip_id, request_id, *, expected_revision):
    """Copy the exact immutable specification to a fresh request, never move its content."""
    trip = trips.get_trip(user, trip_id)
    request = _locked(trip, request_id, expected_revision)
    if (
        request.status != RequestStatus.EXCLUDED
        or not Component.objects.filter(request=request).exists()
        or Replacement.objects.filter(predecessor=request).exists()
        or request.producer == "L5"
    ):
        raise conflict("This request cannot be replaced.")
    # L5 replacements remain the editorial publication/rewrite service's work.
    fields = (
        "trip_id",
        "revision_id",
        "producer",
        "type",
        "role",
        "subject_ref",
        "scope_ref",
        "source_refs",
        "payload",
        "description",
        "visual_constraints",
        "priority",
        "activation",
        "dependencies",
        "allowed_representation",
        "variant",
        "spec_version",
    )
    successor = ComponentRequest.objects.create(
        **{name: getattr(request, name) for name in fields}, status=RequestStatus.CANDIDATE
    )
    Replacement.objects.create(predecessor=request, successor=successor)
    trip_corpus.changed(trip)
    return successor


def _invalid():
    return unprocessable("invalid_component", "The actual component content is invalid.")


def _measure(data, component_type):
    """Measure decoded raster bytes rather than accepting producer geometry or paths."""
    if not isinstance(data, bytes) or not data:
        raise _invalid()
    formats = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}
    try:
        with Image.open(BytesIO(data)) as probe:
            suffix = formats.get(probe.format)
            if suffix is None or getattr(probe, "n_frames", 1) != 1:
                raise _invalid()
            probe.verify()
        with Image.open(BytesIO(data)) as image:
            image.load()
            width, height = image.size
            if width < 1 or height < 1:
                raise _invalid()
            low, high = image.convert("RGBA").getchannel("A").getextrema()
            alpha = low < 255 and high > 0
            if high == 0 or (component_type == "V02" and (suffix != "png" or not alpha)):
                raise _invalid()
    except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
        raise _invalid() from None
    return suffix, {"width": width, "height": height, "alpha": alpha}


def _identity(trip, request, origin, production_version, configuration_hash, evidence_hashes):
    """The materialization owner supplies validated evidence closure and effective configuration.

    Batch C owns semantic evidence validation; these hashes are server-only inputs.
    """
    return capabilities.cache_identity(
        trip_id=trip.pk,
        revision=request.revision.number,
        corpus_generation=trip_corpus.generation(trip),
        component_type=request.type,
        role=request.role,
        origin=origin,
        subject_ref=request.subject_ref,
        scope_ref=request.scope_ref,
        payload=request.payload,
        description=request.description,
        visual_constraints=request.visual_constraints,
        allowed_representation=request.allowed_representation,
        source_refs=tuple(request.source_refs),
        dependencies=tuple(request.dependencies),
        evidence_hashes=evidence_hashes,
        production_version=production_version,
        configuration_hash=configuration_hash,
    )


def current_production(trip, kind, ident, authenticate, *, require_review=True, allowed_types=None):
    """Authenticate actual content and its CURRENT identity through the evidence owner.

    Internal read under the caller's trip lock. The callback validates the
    dependency's own specification, not that of the downstream request, and
    carries the dependency traversal's ancestor fence. No legacy row can
    substitute for the latest ready attempt.
    """

    def unavailable():
        return unprocessable(
            "component_unavailable", "The dependent production is no longer valid."
        )

    revision = trips.revision_in_force(trip)
    rows = (
        Component.objects.select_related("request__revision")
        .filter(
            request__trip_id=trip.pk,
            request__revision_id=revision.pk,
            request__status=RequestStatus.READY,
            request__activation__isnull=True,
            active=True,
        )
        .exclude(review_status=ReviewStatus.REJECTED)
    )
    if allowed_types is not None:
        rows = rows.filter(type__in=allowed_types)
    if kind == "request":
        component = rows.filter(request_id=ident).first()
    elif kind == "component":
        component = rows.filter(pk=ident).first()
    else:
        raise unavailable()
    if component is None:
        raise unavailable()
    request = component.request
    latest = _last(request)
    if latest is None or latest.after != RequestStatus.READY or latest.attempt_id is None:
        raise unavailable()
    record = (
        ProductionRecord.objects.select_related("attempt")
        .filter(
            component=component,
            attempt_id=latest.attempt_id,
            attempt__request=request,
            attempt__after=RequestStatus.QUEUED,
        )
        .first()
    )
    if (
        record is None
        or record.cache_key != record.attempt.admitted_key
        or component.type != request.type
        or component.role != request.role
        or component.subject_ref != request.subject_ref
        or not capabilities.allows_origin(request.type, component.origin)
        or provenance.problems(component.provenance)
        or component.provenance.get("producer") != request.producer
    ):
        raise unavailable()
    local_production = verified.local_version(record.production_version)
    proof = verified.for_key(request, record.cache_key) if local_production else None
    if local_production and (
        proof is None
        or (
            request.type == "V02"
            and require_review
            and component.review_status != ReviewStatus.ACCEPTED
        )
    ):
        raise unavailable()
    if component.origin == Origin.TEXT:
        data = component.text
        if (
            services.text_problems(data)
            or data != request.payload.get("text")
            or services.hash_text(data) != component.content_hash
        ):
            raise unavailable()
    else:
        key = component.file_key
        try:
            if not key_belongs_to(key, trip.pk) or parse_key(key)[1] != "art":
                raise unavailable()
            if verified.graphics_version(record.production_version) != (parse_key(key)[3] == "svg"):
                raise unavailable()
            limit = (
                verified.MAX_SVG_BYTES
                if verified.graphics_version(record.production_version)
                else verified.MAX_ART_BYTES
            )
            with LocalStorage(settings.MEDIA_ROOT_PRIVATE).open(key) as stored:
                data = stored.read(limit + 1) if local_production else stored.read()
            if hashlib.sha256(data).hexdigest() != component.content_hash:
                raise unavailable()
            if not local_production:
                _, geometry = _measure(data, request.type)
                if geometry != component.geometry:
                    raise unavailable()
        except (OSError, InvalidKey, ApiError) as error:
            raise unavailable() from error
    hashes = authenticate(
        request, component.origin, data, **({"local": True} if local_production else {})
    )
    if local_production:
        geometry = verified.authenticate(
            trip,
            request,
            proof,
            component.origin,
            record.production_version,
            record.configuration_hash,
            hashes,
            data,
        )
        if geometry != component.geometry:
            raise unavailable()
    try:
        current_key = _identity(
            trip,
            request,
            component.origin,
            record.production_version,
            record.configuration_hash,
            hashes,
        )
    except ValueError:
        raise unavailable() from None
    if current_key != record.cache_key:
        raise unavailable()
    return request, {
        "content_hash": component.content_hash,
        "origin": component.origin,
        "geometry": component.geometry,
        "provenance": component.provenance,
        "cache_key": record.cache_key,
        "production_version": record.production_version,
        "configuration_hash": record.configuration_hash,
        **(
            {
                "verification": {
                    "output_hash": proof.output_hash,
                    "manifest": proof.manifest,
                    "mask_hash": proof.mask_hash,
                    "verifier_version": proof.verifier_version,
                }
            }
            if local_production
            else {}
        ),
    }


def _outermost():
    if connection.in_atomic_block or not connection.get_autocommit():
        raise conflict("Component publication cannot run inside an outer transaction.")


def admit_local(
    trip,
    request_id,
    *,
    expected_revision,
    target,
    proposal,
    acquisition,
    model=None,
    backend=None,
    displayed=None,
):
    """Independently reconstruct before the transaction; then fence admission.

    acquisition is an internal trusted context factory. Its entry locks trip
    then job; its yielded recheck runs before the durable commit.
    """
    _outermost()
    proposal = verified.reconstruct(
        trip,
        request_id,
        expected_revision,
        target,
        proposal,
        model=model,
        backend=backend,
        displayed=displayed,
    )
    with transaction.atomic(durable=True), acquisition() as recheck:
        request = _locked(trip, request_id, expected_revision)
        if (
            request.activation is not None
            or request.status
            not in (RequestStatus.APPROVED, RequestStatus.QUEUED, RequestStatus.FAILED)
            or Replacement.objects.filter(predecessor=request).exists()
            or Component.objects.filter(request=request).exists()
            or not capabilities.allows_origin(request.type, proposal.origin)
        ):
            raise conflict("The local artwork request cannot be admitted.")
        _authenticate_evidence(trip, request, proposal.origin, proposal.evidence_hashes, local=True)
        key = _identity(
            trip,
            request,
            proposal.origin,
            proposal.production_version,
            proposal.configuration_hash,
            proposal.evidence_hashes,
        )
        if request.status == RequestStatus.QUEUED:
            attempt = _last(request)
            if (
                attempt is None
                or attempt.admitted_key != key
                or verified.for_key(request, key) is None
            ):
                raise conflict("The current queued verification differs or is missing.")
        else:
            attempt = _move(trip, request, RequestStatus.QUEUED, admitted_key=key)
        proof = verified.persist(request, key, proposal)
        verified.authenticate(
            trip,
            request,
            proof,
            proposal.origin,
            proposal.production_version,
            proposal.configuration_hash,
            proposal.evidence_hashes,
            proposal.data,
        )
        recheck()
        return attempt


def _current_local(trip, request, *, require_review):
    if _evidence_owner is None:
        raise verified.unavailable()

    def authenticate(request, origin, data, *, local=False):
        if not local:
            raise verified.unavailable()
        return _evidence_owner(trip, request, origin, data=data, local=True)

    return current_production(
        trip, "request", request.pk, authenticate, require_review=require_review
    )


@transaction.atomic
def pinned_cutout(trip, request_id, *, expected_revision, configuration):
    """The immutable mask of an interrupted admission, not a new inference."""
    request = _locked(trip, request_id, expected_revision)
    if request.type != "V02" or request.status not in (RequestStatus.QUEUED, RequestStatus.FAILED):
        return None
    attempt = request.events.filter(after=RequestStatus.QUEUED).order_by("-sequence").first()
    proof = None if attempt is None else verified.for_key(request, attempt.admitted_key)
    if proof is None:
        if attempt is not None:
            raise verified.unavailable()
        return None
    if (
        proof.configuration_hash != configuration
        or proof.mask_data is None
        or not 0 < len(proof.mask_data) <= verified.MAX_ART_BYTES
        or hashlib.sha256(proof.mask_data).hexdigest() != proof.mask_hash
        or proof.manifest.get("mask_hash") != proof.mask_hash
    ):
        raise verified.unavailable()
    return proof


def reuse_local(trip, request_id, *, expected_revision, target, configuration, acquisition):
    """Authenticate an already published result instead of republishing it."""
    _outermost()
    with transaction.atomic(durable=True), acquisition() as recheck:
        request = _locked(trip, request_id, expected_revision)
        if request.status != RequestStatus.READY:
            recheck()
            return None
        _, production = _current_local(trip, request, require_review=False)
        if (
            production["verification"]["manifest"]["target_pixels"] != list(target)
            or production["configuration_hash"] != configuration
        ):
            raise conflict("Different artwork inputs require an owner-authorized replacement.")
        component = Component.objects.get(request=request)
        recheck()
        return component


@transaction.atomic
def review_mask(user, trip_id, request_id):
    """Private review retrieval; never return a mask from a different trip."""
    trip = trips.get_trip(user, trip_id)
    request = _locked(trip, request_id, None)
    if request.type != "V02":
        raise verified.unavailable()
    _, production = _current_local(trip, request, require_review=False)
    proof = verified.for_key(request, production["cache_key"])
    return bytes(proof.mask_data)


@transaction.atomic
def review_cutout(user, trip_id, request_id, *, expected_revision, mask_hash, accepted):
    """An explicit owner review of this exact mask, independent of production."""
    trip = trips.get_trip(user, trip_id)
    request = _locked(trip, request_id, expected_revision)
    if request.type != "V02" or type(accepted) is not bool:
        raise verified.unavailable()
    _, production = _current_local(trip, request, require_review=False)
    if production["verification"]["mask_hash"] != mask_hash:
        raise conflict("The reviewed mask differs from the stored verification.")
    component = Component.objects.select_for_update().get(request=request)
    if component.review_status != ReviewStatus.PENDING:
        raise conflict("This cutout already has a review decision.")
    component.review_status = ReviewStatus.ACCEPTED if accepted else ReviewStatus.REJECTED
    component.save(update_fields=["review_status", "updated_at"])
    return component


def referenced_art_keys(trip):
    """All committed keys, including historical/excluded/inactive components."""
    return set(
        Component.objects.filter(request__trip=trip)
        .exclude(file_key="")
        .values_list("file_key", flat=True)
    )


def complete(
    trip,
    request_id,
    *,
    attempt_id,
    expected_revision,
    origin,
    data,
    production_version,
    configuration_hash,
    evidence_hashes,
    provenance_value,
    acquisition=None,
):
    """Validate actual bytes/text and publish once; review is independently pending.

    Trusted server producer only. No provider or client file keys, geometry,
    status, cache keys or review decisions are accepted by this service.
    Own the outermost transaction: a later caller rollback must never strand
    a stored file. The same rule applies to text completion for consistency.
    """
    if connection.in_atomic_block or not connection.get_autocommit():
        raise conflict("Component completion cannot run inside an outer transaction.")
    local_production = verified.local_version(production_version)
    if local_production and acquisition is None:
        raise conflict("Local artwork completion requires a live acquisition.")
    storage = LocalStorage(settings.MEDIA_ROOT_PRIVATE)
    written = None
    try:
        with (
            transaction.atomic(durable=True),
            acquisition() if acquisition is not None else nullcontext(None) as recheck,
        ):
            request = _locked(trip, request_id, expected_revision)
            attempt = _queued(request, attempt_id)
            if request.activation is not None or not capabilities.allows_origin(
                request.type, origin
            ):
                raise _invalid()
            if (
                not isinstance(production_version, str)
                or not production_version.strip()
                or len(production_version) > 100
                or unstorable(production_version)
                or provenance.problems(provenance_value)
                or provenance_value.get("producer") != request.producer
            ):
                raise _invalid()
            if local_production:
                _authenticate_evidence(
                    trip, request, origin, evidence_hashes, data=data, local=True
                )
            else:
                _authenticate_evidence(trip, request, origin, evidence_hashes, data=data)
            try:
                current_key = _identity(
                    trip, request, origin, production_version, configuration_hash, evidence_hashes
                )
            except ValueError:
                raise conflict(
                    "Production input no longer matches the admitted identity."
                ) from None
            if not attempt.admitted_key or current_key != attempt.admitted_key:
                raise conflict("Production input no longer matches the admitted identity.")
            key = attempt.admitted_key
            proof = verified.for_key(request, key) if local_production else None
            if local_production:
                geometry = verified.authenticate(
                    trip,
                    request,
                    proof,
                    origin,
                    production_version,
                    configuration_hash,
                    evidence_hashes,
                    data,
                )
            existing = Component.objects.select_for_update().filter(request=request).first()
            if local_production and existing is not None:
                raise conflict(
                    "Existing immutable artwork requires authenticated reuse or replacement."
                )
            if origin == Origin.TEXT:
                if services.text_problems(data) or data != request.payload.get("text"):
                    raise _invalid()
                digest = services.hash_text(data)
                if existing is not None:
                    if (
                        existing.origin != origin
                        or existing.text != data
                        or existing.content_hash != digest
                        or existing.provenance != provenance_value
                        or not existing.active
                        or existing.review_status == ReviewStatus.REJECTED
                    ):
                        raise conflict("Existing content cannot be overwritten.")
                    component = existing
                else:
                    component = Component.objects.create(
                        request=request,
                        type=request.type,
                        role=request.role,
                        subject_ref=request.subject_ref,
                        origin=origin,
                        text=data,
                        content_hash=digest,
                        provenance=dict(provenance_value),
                        review_status=ReviewStatus.PENDING,
                    )
            else:
                if local_production:
                    suffix = "svg" if verified.graphics_version(production_version) else "png"
                else:
                    suffix, geometry = _measure(data, request.type)
                digest = hashlib.sha256(data).hexdigest()
                if existing is not None:
                    if (
                        existing.origin != origin
                        or existing.content_hash != digest
                        or existing.geometry != geometry
                        or existing.provenance != provenance_value
                        or not existing.active
                        or existing.review_status == ReviewStatus.REJECTED
                        or not ProductionRecord.objects.filter(component=existing).exists()
                    ):
                        raise conflict("Existing content cannot be overwritten.")
                    with storage.open(existing.file_key) as stored:
                        if stored.read() != data:
                            raise _invalid()
                    component = existing
                else:
                    written = storage.save(trip.pk, "art", data, suffix)
                    component = Component.objects.create(
                        request=request,
                        type=request.type,
                        role=request.role,
                        subject_ref=request.subject_ref,
                        origin=origin,
                        file_key=written,
                        geometry=geometry,
                        content_hash=digest,
                        provenance=dict(provenance_value),
                        review_status=ReviewStatus.PENDING,
                    )
            ProductionRecord.objects.create(
                component=component,
                attempt=attempt,
                cache_key=key,
                production_version=production_version,
                configuration_hash=configuration_hash,
            )
            _move(trip, request, RequestStatus.READY, attempt=attempt)
            if recheck is not None:
                recheck()
            return component
    except Exception:
        # A local publication may have an ambiguous database commit outcome.
        # Leave its unique file for the trip-fenced orphan reconciler rather
        # than deleting a possibly committed artifact outside that fence.
        if written is not None and not local_production:
            storage.delete(written)
        raise
