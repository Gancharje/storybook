"""L1: one oriented proxy, one accepted analysis, no semantic preselection."""

import hashlib
import json
from collections.abc import Mapping

from django.db import transaction

from travelbook.catalog import registry
from travelbook.contracts.checks import REF_KEYS, envelope_problems, members
from travelbook.contracts.loader import payload_problems, schema
from travelbook.contracts.problems import Problem
from travelbook.core.refs import LocalIds, Ref, resolve
from travelbook.gateway.interface import Image
from travelbook.gateway.prompts import build_prompt
from travelbook.gateway.services import accepted_provenance, complete
from travelbook.jobs import services as jobs
from travelbook.jobs.interface import JobFailure, PreparedResult
from travelbook.knowledge import refs, services
from travelbook.knowledge.models import PhotoAnalysis
from travelbook.trips import assets
from travelbook.trips import services as trips

ALLOWED_TYPES = ("V02", "V03", "V04", "V05", "V07", "V10", "V12")
MAX_BYTES = 8 * 1024 * 1024


def _asset(trip, asset_ref, revision):
    try:
        ref = Ref.parse(asset_ref)
    except (TypeError, ValueError):
        raise JobFailure("invalid_contract") from None
    if ref.kind != "asset":
        raise JobFailure("invalid_contract")
    found = resolve(trip.id, ref, revision=revision)
    if not found.ok:
        raise JobFailure("not_dispatched")
    return found.record


def request_for(trip, asset, *, image):
    """Metadata is intentionally empty: no EXIF, filename, location or date."""
    definitions = {}
    for branch in schema("component_payloads")["oneOf"]:
        properties = branch["properties"]
        kind = properties["type"]["const"]
        if kind in ALLOWED_TYPES:
            definitions[kind] = {
                "roles": list(registry.get(kind).slot_roles),
                "payload": properties["payload"],
            }
    asset_ref = str(Ref("asset", str(asset.pk)))
    return build_prompt(
        "l1",
        {
            "asset_id": asset_ref,
            "language": trip.language,
            "dimensions_px": [asset.width, asset.height],
            "metadata": {},
            "allowed_component_types": list(ALLOWED_TYPES),
            "component_payloads": definitions,
        },
        selector=asset_ref,
        images=(Image(image, "image/jpeg"),),
    )


def problems(asset_ref, response):
    """Reject references outside this single input and its newly declared records."""
    if not isinstance(response, Mapping):
        return [Problem("$", "type", "L1 must return an object")]
    found = envelope_problems("l1", dict(response))
    if found:
        return found
    if response["asset_id"] != asset_ref:
        found.append(Problem("$.asset_id", "ref", "must be the supplied photo"))
    allowed = {asset_ref}
    allowed.update("observation:" + row["local_id"] for row in response["observations"])
    allowed.update("object:" + row["local_id"] for row in response["objects"])
    for index, item in enumerate(response["requests"]):
        path = f"$.requests[{index}]"
        if item["type"] not in ALLOWED_TYPES or not registry.allows(item["type"], item["role"]):
            found.append(Problem(path, "type", "unsupported L1 candidate or role"))
        if item["scope_ref"] != asset_ref or asset_ref not in item["source_refs"]:
            found.append(Problem(path, "scope", "candidate must cite and belong to this photo"))
        found.extend(payload_problems(item["type"], item["payload"], path=path + ".payload"))
        for key, value, where, _, _ in members(item, path):
            if key not in REF_KEYS or value is None:
                continue
            values = value if isinstance(value, list) else [value]
            if any(not isinstance(ref, str) or ref not in allowed for ref in values):
                found.append(Problem(where, "ref", "reference is outside this L1 response"))
        if item["type"] == "V05" and item["payload"].get("identity_known") is not False:
            found.append(Problem(path, "identity", "L1 cannot establish a person's identity"))
    return found


def _photo_request(asset_ref):
    return {
        "type": "V01",
        "role": "context",
        "subject_ref": asset_ref,
        "scope_ref": asset_ref,
        "source_refs": [asset_ref],
        "description": "Original photograph",
        "visual_constraints": [],
        "priority": "normal",
        "payload": {"asset_id": asset_ref},
    }


@transaction.atomic
def accept(trip, *, revision, asset_ref, answer, job_id):
    """Write all canonical records together, only under the current revision CAS."""
    stamp = trips.revision_in_force(trip, expected_revision=revision)
    _asset(trip, asset_ref, revision)
    if problems(asset_ref, answer.data):
        raise JobFailure("invalid_contract")
    previous = PhotoAnalysis.objects.filter(
        trip=trip, revision=stamp, asset_ref=asset_ref
    ).first()
    if previous:
        if previous.model_call_id != answer.model_call_id:
            raise JobFailure("invalid_contract")
        return previous
    provenance = accepted_provenance(
        trip, answer.model_call_id, revision=revision, operation="l1", job_id=job_id
    )
    local = LocalIds()
    for item in answer.data["observations"]:
        row = services.record_observation(
            trip,
            asset_ref=asset_ref,
            text=item["text"],
            certainty=item["certainty"],
            provenance_value=provenance,
            expected_revision=revision,
        )
        local.declare("observation", item["local_id"], refs.observation_ref(row))
    for item in answer.data["objects"]:
        row = services.record_object(
            trip,
            asset_ref=asset_ref,
            label=item["label"],
            bbox=item["bbox_xyxy"],
            attributes=item["attributes"],
            certainty=item["certainty"],
            provenance_value=provenance,
            expected_revision=revision,
        )
        local.declare("object", item["local_id"], refs.object_ref(row))
    photo = services.create_request(
        trip, _photo_request(asset_ref), producer="host", expected_revision=revision
    )
    requests = [str(services.ref_of(photo))]
    for item in answer.data["requests"]:
        row = services.create_request(
            trip, item, producer="L1", local=local, expected_revision=revision
        )
        ref = services.ref_of(row)
        local.declare("request", item["local_id"], ref)
        requests.append(str(ref))
    return PhotoAnalysis.objects.create(
        trip=trip,
        revision=stamp,
        asset_ref=asset_ref,
        description=answer.data["description"],
        model_call_id=answer.model_call_id,
        input_hash=provenance["input_hash"],
        local_refs=local.mapping(),
        request_refs=requests,
    )


def prepare(job, *, completer=complete):
    """Read only the private proxy outside the final job transaction."""
    trip = job.trip
    asset_ref = job.payload.get("asset_ref")
    asset = _asset(trip, asset_ref, job.revision)
    with trips.open_private_file(trip.owner, trip.id, asset.proxy_key).handle as handle:
        image = handle.read(MAX_BYTES + 1)
    if len(image) > MAX_BYTES or hashlib.sha256(image).hexdigest() != asset.proxy_sha256:
        raise JobFailure("invalid_contract")
    request = request_for(trip, asset, image=image)
    if request.prompt_version != job.prompt_version:
        raise JobFailure("invalid_contract")
    answer = completer(
        request,
        trip=trip,
        job=job,
        schema="l1",
        validate=lambda output: problems(asset_ref, output),
    )

    def apply():
        result = accept(
            trip, revision=job.revision, asset_ref=asset_ref, answer=answer, job_id=job.id
        )
        return {"analysis_id": str(result.pk), "asset_ref": asset_ref}

    return PreparedResult(apply)


@transaction.atomic
def coverage(trip, *, revision):
    active = {
        str(Ref("asset", str(asset.pk)))
        for asset in assets.active_assets_for_revision(trip, revision=revision)
    }
    accepted = set(
        PhotoAnalysis.objects.filter(trip=trip, revision__number=revision).values_list(
            "asset_ref", flat=True
        )
    )
    missing = sorted(active - accepted)
    extra = sorted(accepted - active)
    return {
        "total": len(active),
        "accepted": len(active & accepted),
        "missing": missing,
        "extra": extra,
        "ready": bool(active) and not missing and not extra,
    }


@transaction.atomic
def enqueue_all(trip, *, revision, config_version):
    """One deterministic job per active ID. Never filter low-quality photos."""
    snapshot = assets.active_assets_for_revision(trip, revision=revision)
    if not snapshot:
        raise JobFailure("invalid_contract")
    queued = []
    for asset in snapshot:
        ref = str(Ref("asset", str(asset.pk)))
        # The system prompt hash is independent of the bytes of this proxy.
        version = request_for(trip, asset, image=b"").prompt_version
        key = hashlib.sha256(
            json.dumps([ref, asset.proxy_sha256, trip.language]).encode()
        ).hexdigest()
        queued.append(
            jobs.enqueue(
                trip,
                revision=revision,
                operation="l1",
                input_hash=key,
                prompt_version=version,
                config_version=config_version,
                payload={"asset_ref": ref},
            )
        )
    return queued
