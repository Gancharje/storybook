"""Fenced, atomic publication of a complete manuscript.

The gateway's raw responses are the provenance; canonical block metadata is
derived again from the immutable plan. No model is called by this service.
The writing runner owns creation and incremental authentication of checkpoints.
"""

import hashlib
from contextlib import contextmanager
from copy import deepcopy
from uuid import UUID

from django.db import transaction
from django.db.models import Max

from travelbook.catalog import services as catalog
from travelbook.contracts import loader
from travelbook.contracts.problems import refusal
from travelbook.core.errors import ApiError, conflict, not_found
from travelbook.core.refs import LocalIds, Ref
from travelbook.editorial import l5_plan, l5_write, l5_write_validation, plans
from travelbook.editorial.models import Manuscript, ManuscriptBlock
from travelbook.gateway import runtime
from travelbook.jobs import services as jobs
from travelbook.trips import services as trips

CHECKPOINT = "l5_write_units"


def identity_of(plan, *, band_ranges=None, band_pin=None):
    """The immutable writing road, including the approved capacity pin."""
    context = l5_plan.context_of(plan.snapshot)
    pin = l5_write_validation.pin_bands(context, band_ranges=band_ranges, band_pin=band_pin)
    budget = runtime.text_budget(l5_write.OPERATION)
    return {
        "plan_id": str(plan.pk),
        "plan_input_hash": plan.input_hash,
        "revision": plan.revision,
        "model_id": budget.model,
        "prompt_version": hashlib.sha256(l5_write.system_prompt().encode("utf-8")).hexdigest(),
        "schema_digest": loader.digest(l5_write.SCHEMA),
        "config_version": budget.config_version,
        "assembly_version": l5_write.ASSEMBLY_VERSION,
        "output_tokens": budget.output_tokens,
        "context_tokens": budget.context_tokens,
        "repair_bytes": budget.repair_bytes,
        "response_format": dict(l5_write.REQUEST_FORMAT),
        "execution_mode": runtime.mode(),
        "band_pin": pin.as_json(),
    }


# Admission ceilings affect whether a call fits, not the logical work paid for.
# Keep the complete pinned road for audit, but never allocate a new accepted
# identity merely because those two limits changed.
def accepted_identity(identity):
    return {
        key: value
        for key, value in identity.items()
        if key not in ("context_tokens", "repair_bytes")
    }


def accepted_input_hash(identity):
    return jobs.input_hash(accepted_identity(identity))


def _pin(identity):
    try:
        return l5_write_validation.BandPin.from_json(identity["band_pin"])
    except (KeyError, ValueError, TypeError):
        raise conflict("The writing configuration pin is invalid.") from None


def _validated(plan, row, identity):
    checkpoints = row.result.get(CHECKPOINT)
    if not isinstance(checkpoints, list) or len(checkpoints) != len(plan.document["units"]):
        raise conflict("The job does not hold a complete manuscript checkpoint.")
    outputs = []
    calls = set()
    pin = _pin(identity)
    accepted = {}
    for position, checkpoint in enumerate(checkpoints):
        prepared = l5_write.preflight(plan, band_pin=pin, accepted_outputs=accepted)[position]
        if not isinstance(checkpoint, dict):
            raise conflict("The manuscript checkpoint has an invalid shape.")
        output = checkpoint.get("output")
        found = l5_write_validation.problems(plan, prepared.unit_ref, output, band_pin=pin)
        if found:
            raise refusal(found)
        digest = runtime.response_digest(output)
        ids = checkpoint.get("model_call_ids")
        if not isinstance(ids, list) or checkpoint.get("response_digest") != digest:
            raise conflict("The manuscript checkpoint provenance changed.")
        if prepared.prompt is None:
            if output != prepared.empty_record["output"] or ids:
                raise conflict("An empty unit cannot have model provenance.")
        else:
            if not prepared.payment_ready or len(ids) != 1:
                raise conflict("A written unit must have one successful call.")
            try:
                ident = str(UUID(ids[0]))
            except (TypeError, ValueError, AttributeError):
                raise conflict("The manuscript call identity is invalid.") from None
            if ident != ids[0] or ident in calls:
                raise conflict("The manuscript call identity is repeated or noncanonical.")
            with l5_write.request_frame():
                runtime.require_successful_calls(
                    row.pk,
                    prepared.prompt,
                    schema=l5_write.SCHEMA,
                    model_call_ids=ids,
                    response_hash=digest,
                )
            calls.add(ident)
        accepted[prepared.unit_ref] = output
        outputs.append(output)
    result = l5_write_validation.validate_manuscript(plan, outputs, band_pin=pin)
    return checkpoints, result.acceptance_record()


def _write_blocks(manuscript, plan, identity):
    units = list(plan.units.all())
    local = LocalIds()
    for unit in units:
        local.declare("unit", unit.local_id, Ref("unit", str(unit.pk)))
    for unit, record, checkpoint in zip(
        units, manuscript.acceptance["units"], manuscript.checkpoints, strict=True
    ):
        for position, block in enumerate(record["blocks"]):
            sources = block["source_refs"]
            request = catalog.create_request(
                plan.trip,
                {
                    "local_id": block["spec_local_id"],
                    "type": block["type"],
                    "role": block["role"],
                    "subject_ref": block["subject_ref"],
                    "scope_ref": block["scope_ref"],
                    "source_refs": sources,
                    "payload": {"text": block["text"], "source_refs": sources},
                    "description": "Structurally accepted literary text.",
                    "visual_constraints": [],
                    "priority": "normal",
                },
                producer="L5",
                local=local,
                dependencies=tuple(block["visual_links"]),
                expected_revision=plan.revision,
            )
            component = catalog.add_text(
                request,
                block["text"],
                provenance_value={
                    "producer": "L5",
                    "model_call": checkpoint["model_call_ids"][0],
                    "input_hash": jobs.input_hash(identity),
                    "prompt_version": identity["prompt_version"],
                    "model_id": identity["model_id"],
                },
            )
            ManuscriptBlock.objects.create(
                manuscript=manuscript,
                unit=unit,
                position=position,
                spec_local_id=block["spec_local_id"],
                document=block,
                component_id=component.pk,
            )


@contextmanager
def _fences(job, identity):
    with (
        plans.consumption_guard(job.trip, identity["plan_id"]) as plan,
        jobs.lease_fence(job) as row,
    ):
        current_identity = identity_of(plan, band_pin=_pin(identity))
        if (
            row.operation != l5_write.OPERATION
            or row.payload != identity
            or row.input_hash != jobs.input_hash(identity)
            or row.prompt_version != identity["prompt_version"]
            or row.config_version != identity["config_version"]
            or row.revision != identity["revision"]
            or identity.keys() != current_identity.keys()
            or accepted_identity(current_identity) != accepted_identity(identity)
        ):
            raise conflict("The job does not name this manuscript input.")
        yield plan, row


def _find(plan, row, identity):
    input_hash = accepted_input_hash(identity)
    existing = Manuscript.objects.filter(job_id=row.pk).first()
    if existing is None:
        existing = Manuscript.objects.filter(trip=plan.trip, input_hash=input_hash).first()
    if existing is not None and (
        existing.trip_id != plan.trip_id
        or existing.plan_id != plan.pk
        or existing.input_hash != input_hash
        or accepted_identity(existing.identity) != accepted_identity(identity)
    ):
        raise conflict("The accepted manuscript does not match this input.")
    return existing


def reuse(job, identity):
    """Read under the input and acquisition fences before any paid attempt."""
    with _fences(job, identity) as (plan, row):
        return _find(plan, row, identity)


@transaction.atomic(durable=True)
def publish(job, identity):
    """Publish once under the input and acquisition fences, or roll back all.

    A failed publication never erases checkpoints already committed by the
    worker. A deferred database constraint checks every expected block.
    """
    with _fences(job, identity) as (plan, row):
        existing = _find(plan, row, identity)
        if existing is not None:
            return existing
        checkpoints, acceptance = _validated(plan, row, identity)
        latest = Manuscript.objects.filter(trip=job.trip).aggregate(maximum=Max("version"))
        manuscript = Manuscript.objects.create(
            trip=job.trip,
            plan=plan,
            version=(latest["maximum"] or 0) + 1,
            job_id=row.pk,
            input_hash=accepted_input_hash(identity),
            identity=identity,
            checkpoints=checkpoints,
            acceptance=acceptance,
        )
        _write_blocks(manuscript, plan, identity)
        if not jobs.lease_is_ours(job):
            raise conflict("The writing acquisition is no longer held.")
        return manuscript


@transaction.atomic
def current(trip):
    """Only the newest publication of the current plan/configuration qualifies."""
    plan = plans.current(trip)
    if plan is None:
        return None
    latest = Manuscript.objects.filter(trip=trip).order_by("-version").first()
    if latest is None or latest.plan_id != plan.pk:
        return None
    try:
        effective = identity_of(plan, band_pin=_pin(latest.identity))
        if (
            accepted_identity(effective) != accepted_identity(latest.identity)
            or latest.input_hash != accepted_input_hash(effective)
        ):
            return None
    except ApiError:
        return None
    return latest


def component_is_current(trip, *, request_id):
    """Catalog's registered downstream eligibility check; fail closed."""
    try:
        manuscript = current(trip)
    except ApiError:
        return False
    return (
        manuscript is not None
        and manuscript.blocks.filter(component__request_id=request_id).exists()
    )


@transaction.atomic
def preview(user, trip_id, manuscript_id=None):
    """Owner-only history or current preview, with explicit eligibility."""
    trip = trips.get_trip(user, trip_id)
    active = current(trip)
    if manuscript_id is None:
        written = active
    else:
        written = Manuscript.objects.filter(trip=trip, pk=manuscript_id).first()
    if written is None:
        raise not_found()
    is_current = active is not None and active.pk == written.pk
    units = deepcopy(written.acceptance["units"])
    if is_current:
        eligible = set(
            written.blocks.filter(component__active=True)
            .exclude(component__review_status="rejected")
            .exclude(component__request__status="excluded")
            .filter(component__request__activation__isnull=True)
            .values_list("spec_local_id", flat=True)
        )
        for unit in units:
            unit["blocks"] = [
                block for block in unit["blocks"] if block["spec_local_id"] in eligible
            ]
    return {
        "trip": trip,
        "manuscript": written,
        "title": written.plan.document["title"],
        "current": is_current,
        "units": units,
        "acceptance_limit": written.acceptance["acceptance_limit"],
    }
