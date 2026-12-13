"""Independent local reconstruction and bounded currentness authentication.

The producer runs outside database locks. Admission reconstructs its proposed
bytes again from the knowledge owner's exact source/geometry contract; only
then may catalog persist the proof. Locked reads rederive geometry and compare
the authenticated input/output digests, not re-run a model or decode a raster.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from functools import partial
from io import BytesIO
from pathlib import Path

from django.conf import settings
from django.db import connection, transaction
from PIL import Image

from travelbook.artwork import interface, local, photos, segmentation
from travelbook.catalog import capabilities, lifecycle, verified
from travelbook.catalog import services as catalog
from travelbook.core.errors import ApiError, conflict
from travelbook.core.storage import InvalidKey, LocalStorage, key_belongs_to, parse_key
from travelbook.knowledge import services as knowledge
from travelbook.trips import corpus as trip_corpus
from travelbook.trips import services as trips

PRODUCTION_VERSION = "pr20-local-v1"
VERIFIER_VERSION = "artwork-verifier-v1"


@dataclass(frozen=True)
class Proposal:
    data: bytes = field(repr=False)
    mask_data: bytes | None = field(repr=False)
    origin: str
    request_digest: str
    corpus_generation: int
    evidence_hashes: dict
    configuration_hash: str
    manifest: dict
    production_version: str = PRODUCTION_VERSION
    verifier_version: str = VERIFIER_VERSION


def _json(value):
    """JSONField round-trips tuples as lists; compare canonical shapes."""
    return json.loads(json.dumps(value, allow_nan=False))


def _sources(trip, refs):
    storage = LocalStorage(settings.MEDIA_ROOT_PRIVATE)
    sources = []
    for ref in refs:
        asset = trips.verified_original(trip, ref.split(":", 1)[1])
        if asset is None:
            raise verified.unavailable()
        try:
            if (
                not key_belongs_to(asset.proxy_key, trip.pk)
                or parse_key(asset.proxy_key)[1] != "proxy"
                or asset.byte_size > interface.MAX_INPUT_BYTES
            ):
                raise verified.unavailable()
            with storage.open(asset.proxy_key) as stream:
                proxy = stream.read(interface.MAX_INPUT_BYTES + 1)
            if not 0 < len(proxy) <= interface.MAX_INPUT_BYTES:
                raise verified.unavailable()
        except (OSError, InvalidKey):
            raise verified.unavailable() from None
        sources.append(
            interface.SourceAsset(
                asset_ref=ref,
                original_hash=asset.content_hash,
                proxy_hash=hashlib.sha256(proxy).hexdigest(),
                oriented_size=(asset.width, asset.height),
                open_original=partial(storage.open, asset.original_key),
                open_proxy=partial(storage.open, asset.proxy_key),
            )
        )
    return tuple(sources)


def _source_manifest(assets):
    return [
        {
            "asset_ref": asset.asset_ref,
            "original_hash": asset.original_hash,
            "proxy_hash": asset.proxy_hash,
            "oriented_size": list(asset.oriented_size),
        }
        for asset in assets
    ]


def _constraints(requirements):
    return tuple(
        interface.PhotoConstraints(
            fit=item["fit"],
            protected_boxes=tuple(
                None if box is None else tuple(box) for box in item["protected_boxes"]
            ),
            detail_box=None if item["detail_box"] is None else tuple(item["detail_box"]),
        )
        for item in requirements["constraints"]
    )


@transaction.atomic
def _snapshot(trip, request_id, revision, *, hashes=None):
    trips.revision_in_force(trip, expected_revision=revision)
    generation = trip_corpus.generation(trip)
    requirements = knowledge.local_preparation_requirements(
        trip, request_id, expected_revision=revision, hashes=hashes
    )
    assets = _sources(trip, requirements["source_refs"])
    return generation, requirements, assets


def _config(target, constraints):
    return interface.effective_configuration(target, target, constraints)


def _model_fields(model):
    return {key: value for key, value in asdict(model).items() if key != "cache_root"}


def _segmentation_config(target, constraints, requirements, model, backend):
    return verified.digest(
        {
            "adapter": interface.configuration_identity(_config(target, constraints)),
            "segmentation": segmentation.configuration_identity(model, backend),
            "bbox": requirements["bbox"],
        }
    )


def _request(trip, request_id, revision):
    current = trips.revision_in_force(trip, expected_revision=revision)
    request = catalog.request_for_materialization(trip, request_id, current)
    if request is None:
        raise verified.unavailable()
    return request


def configuration_for(
    trip, request_id, revision, target, *, model=None, backend=None, displayed=None
):
    target = interface.validate_target(target)
    request = _request(trip, request_id, revision)
    if request.type in capabilities.GRAPHIC_TYPES:
        if request.status == "ready":
            return _graphic_reuse_configuration(trip, request_id, revision, target, displayed)
        return _graphic_prepare(trip, request_id, revision, target, displayed).configuration_hash
    if displayed is not None:
        raise verified.unavailable()
    _, requirements, _ = _snapshot(trip, request_id, revision)
    constraints = _constraints(requirements)
    if requirements["type"] == "V02":
        try:
            segmentation._approved_cache(model, backend)
        except segmentation._Unavailable:
            raise verified.unavailable() from None
        return _segmentation_config(target, constraints, requirements, model, backend)
    return interface.configuration_identity(_config(target, constraints))


def _mask_geometry(size):
    return interface.Geometry((0, 0, *size), (0, 0, *size), size, size, "mask", interface.PADDING)


def _safe_cutout(data):
    """Erase invisible RGB before any durable derivative is published.

    Alpha remains the validated mask; soft edges keep their genuine source
    color. A fully transparent source pixel is not recoverable from the PNG.
    """
    with (
        Image.open(BytesIO(data)) as original,
        original.getchannel("A") as alpha,
        alpha.point([0] + [255] * 255) as visible,
        Image.new("RGBA", original.size, (0, 0, 0, 0)) as public,
    ):
        public.paste(original, (0, 0), visible)
        return photos.encode_canvas(public)


@transaction.atomic
def _graphic_reuse_configuration(trip, request_id, revision, target, displayed):
    request = _request(trip, request_id, revision)
    _, production = lifecycle.current_production(
        trip,
        "request",
        request.pk,
        lambda row, origin, data, **kw: knowledge._materialization_evidence(
            trip, row, origin, data=data, **kw
        ),
        require_review=False,
        allowed_types=capabilities.GRAPHIC_TYPES,
    )
    if not verified.graphics_version(production["production_version"]):
        raise verified.unavailable()
    manifest = production["verification"]["manifest"]
    if manifest["target_pixels"] != list(target) or manifest["displayed"] != displayed:
        raise conflict("Different artwork inputs require an owner-authorized replacement.")
    return production["configuration_hash"]


def _graphic_dimensions(target):
    # Fixed 300 ppi proof scale, rounded once to integer micrometres.
    return tuple(round(n * 25400 / 300) / 1000 for n in target)


def _graphic_request_digest(request):
    return verified.digest(
        {
            "request": str(request.pk),
            "payload": request.payload,
            "type": request.type,
            "role": request.role,
            "subject": request.subject_ref,
            "scope": request.scope_ref,
            "producer": request.producer,
            "sources": request.source_refs,
            "dependencies": request.dependencies,
            "description": request.description,
            "visual_constraints": request.visual_constraints,
            "variant": request.variant,
            "allowed_representation": request.allowed_representation,
            "priority": request.priority,
            "spec_version": request.spec_version,
        }
    )


@transaction.atomic
def _graphic_snapshot(trip, request_id, revision):
    request = _request(trip, request_id, revision)
    hashes = knowledge._materialization_evidence(trip, request, "diagram", local=True)
    return request, trip_corpus.generation(trip), hashes


def _graphic_prepare(trip, request_id, revision, target, displayed):
    from travelbook.artwork.graphics import preparation, svg

    request, generation, hashes = _graphic_snapshot(trip, request_id, revision)
    if request.type != "I05" and displayed is not None:
        raise verified.unavailable()
    width, height = _graphic_dimensions(target)
    try:
        graphic = preparation.prepare(
            trip, request_id, revision, width=width, height=height, displayed=displayed
        )
        if graphic.data is None:
            raise verified.unavailable()
        svg.validate(graphic.data)
        after, current_generation, current_hashes = _graphic_snapshot(trip, request_id, revision)
        request_digest = _graphic_request_digest(request)
        if (
            current_generation != generation
            or current_hashes != hashes
            or _graphic_request_digest(after) != request_digest
        ):
            raise verified.unavailable()
        sources = (
            graphic.manifest["renderer_options"]["facts"]["sources"]
            if request.type == "I06"
            else []
        )
        manifest = {
            "type": request.type,
            "payload": request.payload,
            "producer": request.producer,
            "geometry": {"width": target[0], "height": target[1], "alpha": False},
            "target_pixels": list(target),
            "graphic": graphic.manifest,
            "sources": sources,
            "displayed": displayed,
        }
        return Proposal(
            data=graphic.data,
            mask_data=None,
            origin="diagram",
            request_digest=request_digest,
            corpus_generation=generation,
            evidence_hashes=hashes,
            configuration_hash=graphic.manifest["configuration_hash"],
            manifest=_json(manifest),
            production_version=graphic.manifest["version"],
            verifier_version="graphics-verifier-v1",
        )
    except svg.GraphicUnavailable as error:
        raise verified.unavailable() from error


def prepare(trip, request_id, revision, target, *, model=None, backend=None, displayed=None):
    if connection.in_atomic_block:
        raise conflict("Artwork reconstruction must run outside database locks.")
    target = interface.validate_target(target)
    request = _request(trip, request_id, revision)
    if request.type in capabilities.GRAPHIC_TYPES:
        return _graphic_prepare(trip, request_id, revision, target, displayed)
    if displayed is not None:
        raise verified.unavailable()
    generation, requirements, assets = _snapshot(trip, request_id, revision)
    constraints = _constraints(requirements)
    kind = requirements["type"]
    anchor = requirements["anchor_ref"]
    manifest = {
        "type": kind,
        "target_pixels": list(target),
        "sources": _source_manifest(assets),
        "constraints": requirements["constraints"],
        "bbox": requirements["bbox"],
        "requested_anchor": anchor,
        "producer": requirements["producer"],
        "permissions": requirements["permissions"],
    }
    mask = None
    if kind == "V02":
        if target != assets[0].oriented_size or requirements["bbox"] is None:
            raise verified.unavailable()
        try:
            segmentation._approved_cache(model, backend)
        except segmentation._Unavailable:
            raise verified.unavailable() from None
        configuration = _segmentation_config(target, constraints, requirements, model, backend)
        pinned = lifecycle.pinned_cutout(
            trip, request_id, expected_revision=revision, configuration=configuration
        )
        if pinned is not None and (
            pinned.corpus_generation != generation
            or pinned.request_digest != requirements["request_digest"]
            or pinned.source_hashes != manifest["sources"]
            or pinned.semantic_hash != verified.digest(requirements["evidence_hashes"])
            or pinned.origin != requirements["origin"]
            or pinned.production_version != PRODUCTION_VERSION
            or pinned.verifier_version != VERIFIER_VERSION
        ):
            raise verified.unavailable()
        with photos.decoded_source(assets[0], target_pixels=target) as decoded:
            cutout = segmentation.segment(
                decoded.image,
                tuple(requirements["bbox"]),
                constraints[0],
                model=model,
                backend=backend,
                trip=trip,
                _pinned_mask=None if pinned is None else bytes(pinned.mask_data),
            )
            if cutout.status != "prepared":
                raise interface.refused("component_unavailable", "The local cutout is unavailable.")
            artifact = cutout.artifact
            mask = artifact.review_mask()
            data = _safe_cutout(artifact.data)
            cells = (local._placement(assets[0], decoded, (0, 0, *target), _mask_geometry(target)),)
            manifest.update(
                {
                    "mask_hash": artifact.mask_hash,
                    "source_pixel_hash": artifact.source_pixel_hash,
                    "model": _model_fields(model),
                }
            )
        representation = "cutout"
    else:
        request = interface.ProductionRequest(
            trip_id=str(trip.pk),
            request_id=str(request_id),
            revision=revision,
            corpus_generation=generation,
            component_type=kind,
            source_refs=tuple(requirements["source_refs"]),
            request_digest=requirements["request_digest"],
            anchor_ref=anchor if kind == "V10" else None,
            evidence_trip=trip if kind == "V12" else None,
        )
        artifact = interface.produce(
            request, target, target, assets, constraints, requirements["request_digest"]
        )
        data, cells = artifact.data, artifact.cells
        representation, anchor = artifact.representation, artifact.anchor_ref
        configuration = artifact.configuration_hash
        # A full-frame V10 fallback is a suggestion for V01, not a ready detail.
        if representation == "original_fallback":
            raise interface.refused(
                "component_unavailable", "The anchored detail needs a photo fallback."
            )
    manifest.update(
        {
            "representation": representation,
            "anchor_ref": anchor,
            "geometry": {"width": target[0], "height": target[1], "alpha": kind == "V02"},
            "cells": [
                asdict(cell) | {"destination_rectangle": cell.destination_rectangle}
                for cell in cells
            ],
        }
    )
    if (
        kind == "V02"
        and pinned is not None
        and (
            pinned.manifest != _json(manifest)
            or pinned.output_hash != hashlib.sha256(data).hexdigest()
            or pinned.mask_hash != hashlib.sha256(mask).hexdigest()
        )
    ):
        raise verified.unavailable()
    return Proposal(
        data=data,
        mask_data=mask,
        origin=requirements["origin"],
        request_digest=requirements["request_digest"],
        corpus_generation=generation,
        evidence_hashes=requirements["evidence_hashes"],
        configuration_hash=configuration,
        manifest=_json(manifest),
    )


def reconstruct(
    trip, request_id, revision, target, proposal, *, model=None, backend=None, displayed=None
):
    """Do not trust the producer's self-reported manifest, bytes or mask."""
    if not isinstance(proposal, Proposal):
        raise verified.unavailable()
    actual = prepare(
        trip, request_id, revision, target, model=model, backend=backend, displayed=displayed
    )
    if actual != proposal:
        raise verified.unavailable()
    return actual


def _expected_geometry(kind, asset, target, constraint, permissions, anchor):
    if kind == "V02":
        if asset.oriented_size != target:
            raise verified.unavailable()
        return _mask_geometry(target)
    if kind == "V10":
        geometry = photos.detail_geometry(
            asset.oriented_size, target, constraint, anchor_ref=anchor
        )
        if geometry.fit_mode != "cover" or geometry.fallback_reason is not None:
            raise verified.unavailable()
        return geometry
    if kind == "V12":
        return local._document_geometry(asset.oriented_size, target, constraint, permissions)
    return photos.plan_geometry(asset.oriented_size, target, constraint)


def _check_graphic(trip, request, row, hashes):
    """Authenticate the immutable, independently reconstructed SVG proof.

    No rasterization or quantization under locks. Recover all current semantic
    inputs, the displayed crop if any, the exact source bytes and environment.
    """
    from travelbook.artwork.graphics import callouts, diagrams, identity, ratings, typography

    try:
        manifest = row.manifest
        graphic = manifest["graphic"]
        target = interface.validate_target(manifest["target_pixels"])
        width, height = _graphic_dimensions(target)
        current = knowledge.graphics_preparation_requirements(
            trip,
            request.pk,
            expected_revision=request.revision.number,
            displayed=manifest["displayed"],
        )
        binding = {
            "request_id": str(request.pk),
            "revision": request.revision.number,
            "trip_id": str(trip.pk),
        }
        options = {"serialization": "closed-xml-v1", "proof_scale": 1}
        style = ratings.STYLE if request.type in ("I01", "I02", "I03") else diagrams.STYLE
        asset_hashes = {}
        if request.type in ("I01", "I02", "I03"):
            options.update(claim_predicate=current["predicate"], claim_value=current["value"])
            icon = {"I02": "spicy", "I03": "favorite"}.get(request.type)
            if icon:
                asset_hashes[icon] = hashlib.sha256(ratings.ICONS[icon].encode()).hexdigest()
        else:
            binding["request_digest"] = current["request_digest"]
            facts = current["facts"]
            if request.type == "V11" and facts.get("supported") is not True:
                raise verified.unavailable()
            if request.type == "I05":
                callouts.project(facts["anchor"], width=width, height=height)
            if request.type == "I06":
                # Palette facts were independently measured at admission.
                # Reauthenticate ordered original/proxy identities, not colors.
                facts = graphic["renderer_options"]["facts"]
                sources = _source_manifest(_sources(trip, request.payload["asset_ids"]))
                if len(sources) != len(row.source_hashes) or any(
                    any(saved.get(key) != value for key, value in expected.items())
                    for saved, expected in zip(row.source_hashes, sources, strict=True)
                ):
                    raise verified.unavailable()
                if facts["sources"] != row.source_hashes:
                    raise verified.unavailable()
            options["facts"] = facts
        font_hashes = (
            {}
            if request.type == "I06"
            else {style["family"]: typography.face(style["family"]).digest}
        )
        expected = {
            "type": request.type,
            "version": ratings.VERSION,
            "geometry": identity.geometry(width, height),
            "font_hashes": font_hashes,
            "style": dict(style),
            "asset_hashes": asset_hashes,
            "payload_digest": identity.digest(request.payload),
            "evidence_hashes": current["evidence_hashes"],
            "request_binding": binding,
            "library_versions": identity.library_versions(),
            "renderer_options": options,
            "output_hash": row.output_hash,
        }
        expected["configuration_hash"] = identity.configuration_hash(expected)
        if (
            request.type not in capabilities.GRAPHIC_TYPES
            or row.production_version != ratings.VERSION
            or row.verifier_version != "graphics-verifier-v1"
            or row.request_digest != _graphic_request_digest(request)
            or row.origin != "diagram"
            or row.configuration_hash != expected["configuration_hash"]
            or graphic != expected
            or manifest["type"] != request.type
            or manifest["payload"] != request.payload
            or manifest["producer"] != request.producer
            or manifest["sources"] != row.source_hashes
            or (request.type != "I06" and row.source_hashes != [])
            or manifest["geometry"] != {"width": target[0], "height": target[1], "alpha": False}
            or any(
                current["evidence_hashes"].get(key) != value
                for key, value in hashes.items()
                if request.type != "I05" or key != current["facts"]["anchor"]["component_ref"]
            )
        ):
            raise verified.unavailable()
    except (KeyError, TypeError, ValueError, ApiError) as error:
        raise verified.unavailable() from error


def check_current(trip, request, row, hashes):
    """Independent source/constraint/geometry recovery under the trip fence.

    The record is immutable and was compared against a second render. With
    identical authenticated original and proxy bytes, effective configuration
    and evidence, its measured output digest is a sufficient raster pin.
    Never decode full raster or run segmentation under these locks.
    """
    if verified.graphics_version(row.production_version):
        return _check_graphic(trip, request, row, hashes)
    if row.verifier_version != VERIFIER_VERSION or row.production_version != PRODUCTION_VERSION:
        raise verified.unavailable()
    generation, requirements, assets = _snapshot(
        trip, request.pk, request.revision.number, hashes=hashes
    )
    manifest = row.manifest
    kind = requirements["type"]
    constraints = _constraints(requirements)
    try:
        target = interface.validate_target(manifest["target_pixels"])
        if (
            row.corpus_generation != generation
            or row.request_digest != requirements["request_digest"]
            or row.origin != requirements["origin"]
            or row.source_hashes != _source_manifest(assets)
            or manifest["sources"] != row.source_hashes
            or manifest["type"] != kind
            or manifest["producer"] != requirements["producer"]
            or manifest["constraints"] != requirements["constraints"]
            or manifest["bbox"] != requirements["bbox"]
            or manifest["requested_anchor"] != requirements["anchor_ref"]
            or manifest["permissions"] != _json(requirements["permissions"])
            or manifest["geometry"]
            != {"width": target[0], "height": target[1], "alpha": kind == "V02"}
        ):
            raise verified.unavailable()
        if kind == "V02":
            # The cache/license was independently verified at admission.
            # Recover its recorded configuration (never a filesystem path or
            # executable). Unsupported policy/codec versions fail closed.
            model = segmentation.ModelApproval(cache_root=Path("/"), **manifest["model"])
            backend = segmentation.LocalBackend(model.backend_id, model.backend_version, None)
            if (
                model.approved is not True
                or model.redistribution_verified is not True
                or model.commercial_use_verified is not True
                or model.license_id not in segmentation.LICENSES
                or requirements["bbox"] is None
            ):
                raise verified.unavailable()
            configuration = _segmentation_config(target, constraints, requirements, model, backend)
        else:
            configuration = interface.configuration_identity(_config(target, constraints))
        if configuration != row.configuration_hash:
            raise verified.unavailable()
        expected_representation = {
            "V02": "cutout",
            "V06": "montage",
            "V10": "detail",
            "V12": "artifact",
        }.get(kind, "photo")
        if manifest["representation"] != expected_representation or manifest["anchor_ref"] != (
            requirements["anchor_ref"] if kind in ("V02", "V10") else None
        ):
            raise verified.unavailable()
        rectangles = local.validate_montage(assets, target) if kind == "V06" else ((0, 0, *target),)
        for asset, constraint, rect, cell in zip(
            assets, constraints, rectangles, manifest["cells"], strict=True
        ):
            size = (rect[2] - rect[0], rect[3] - rect[1])
            geometry = _expected_geometry(
                kind,
                asset,
                size,
                constraint,
                requirements["permissions"],
                requirements["anchor_ref"],
            )
            # Source orientation and color interpretation were measured at
            # admission and are bound by the exact original/proxy digests.
            if cell["orientation"] not in range(1, 9) or cell["color_policy"] not in (
                "icc_to_srgb",
                "untagged_to_srgb",
            ):
                raise verified.unavailable()
            expected = interface.SourcePlacement(
                asset.asset_ref,
                asset.original_hash,
                asset.proxy_hash,
                asset.oriented_size,
                cell["orientation"],
                cell["color_policy"],
                rect,
                geometry,
            )
            if cell != _json(
                asdict(expected) | {"destination_rectangle": expected.destination_rectangle}
            ):
                raise verified.unavailable()
    except (KeyError, TypeError, ValueError, ApiError) as error:
        raise verified.unavailable() from error
