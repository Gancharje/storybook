"""Catalog-owned downstream proof storage and registered verifier boundary."""

import hashlib
import json

from travelbook.catalog.models import ProductionVerification
from travelbook.core.errors import conflict, unprocessable
from travelbook.trips import corpus as trip_corpus

LOCAL_PREFIX = "pr20-local-"
GRAPHICS_PREFIX = "local-pr21-svg-"
MAX_SVG_BYTES = 256 * 1024
MAX_ART_BYTES = 64 * 1024 * 1024
_reconstruct = None
_check = None


def register_verifier(reconstruct, check):
    global _reconstruct, _check
    if (_reconstruct is not None and _reconstruct is not reconstruct) or (
        _check is not None and _check is not check
    ):
        raise RuntimeError("The downstream artwork verifier is already registered.")
    _reconstruct, _check = reconstruct, check


def local_version(version):
    return isinstance(version, str) and version.startswith((LOCAL_PREFIX, "local-"))


def graphics_version(version):
    return isinstance(version, str) and version.startswith(GRAPHICS_PREFIX)


def digest(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode("utf-8")
    ).hexdigest()


def unavailable():
    return unprocessable(
        "component_unavailable", "The downstream production verification is unavailable."
    )


def reconstruct(
    trip, request_id, revision, target, proposal, *, model=None, backend=None, displayed=None
):
    if _reconstruct is None:
        raise unavailable()
    return _reconstruct(
        trip,
        request_id,
        revision,
        target,
        proposal,
        model=model,
        backend=backend,
        **({"displayed": displayed} if displayed is not None else {}),
    )


def for_key(request, key):
    return ProductionVerification.objects.filter(request=request, admitted_key=key).first()


def values(request, key, proposal):
    return {
        "request": request,
        "revision_id": request.revision_id,
        "corpus_generation": proposal.corpus_generation,
        "admitted_key": key,
        "origin": proposal.origin,
        "request_digest": proposal.request_digest,
        "source_hashes": proposal.manifest["sources"],
        "semantic_hash": digest(proposal.evidence_hashes),
        "configuration_hash": proposal.configuration_hash,
        "manifest": proposal.manifest,
        "output_hash": hashlib.sha256(proposal.data).hexdigest(),
        "verifier_version": proposal.verifier_version,
        "production_version": proposal.production_version,
        "mask_hash": hashlib.sha256(proposal.mask_data).hexdigest() if proposal.mask_data else "",
        "mask_data": proposal.mask_data,
    }


def persist(request, key, proposal):
    """Reuse an immutable proof only if every pinned field is identical."""
    fields = values(request, key, proposal)
    row = for_key(request, key)
    if row is not None:
        if any(getattr(row, name) != value for name, value in fields.items()):
            raise conflict("The previously admitted verification differs.")
        return row
    return ProductionVerification.objects.create(**fields)


def authenticate(trip, request, row, origin, version, configuration, hashes, data):
    if (
        row is None
        or _check is None
        or row.request_id != request.pk
        or row.revision_id != request.revision_id
        or row.corpus_generation != trip_corpus.generation(trip)
        or row.origin != origin
        or row.production_version != version
        or row.configuration_hash != configuration
        or row.semantic_hash != digest(hashes)
        or not local_version(version)
        or not isinstance(data, bytes)
        or not 0 < len(data) <= (MAX_SVG_BYTES if graphics_version(version) else MAX_ART_BYTES)
        or hashlib.sha256(data).hexdigest() != row.output_hash
    ):
        raise unavailable()
    if request.type == "V02":
        if (
            row.mask_data is None
            or not 0 < len(row.mask_data) <= MAX_ART_BYTES
            or hashlib.sha256(row.mask_data).hexdigest() != row.mask_hash
            or row.manifest.get("mask_hash") != row.mask_hash
        ):
            raise unavailable()
    elif row.mask_data is not None or row.mask_hash:
        raise unavailable()
    # The registered owner independently checks current source identities and
    # authorized geometry. No raster reconstruction is done under this lock.
    _check(trip, request, row, hashes)
    return row.manifest["geometry"]
