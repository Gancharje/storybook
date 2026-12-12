"""Fenced, atomic publication of a complete manuscript.

The gateway's raw responses are the provenance; canonical block metadata is
derived again from the immutable plan. No model is called by this service.
The writing runner owns creation and incremental authentication of checkpoints.
"""

import hashlib
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from uuid import UUID

from django.db import transaction
from django.db.models import Max

from travelbook.catalog import services as catalog
from travelbook.contracts import loader
from travelbook.contracts.problems import refusal
from travelbook.core.errors import THROTTLED, ApiError, conflict, not_found, unprocessable
from travelbook.core.refs import LocalIds, Ref
from travelbook.editorial import l5_plan, l5_review, l5_write, l5_write_validation, lineage, plans
from travelbook.editorial.models import (
    Manuscript,
    ManuscriptBlock,
    ManuscriptReview,
    RewriteAllowance,
)
from travelbook.gateway import runtime
from travelbook.jobs import services as jobs
from travelbook.trips import services as trips

CHECKPOINT = "l5_write_units"
PENDING = "l5_write_pending"
ADMISSION_FIELDS = ("context_tokens", "repair_bytes")


def identity_of(plan, *, band_ranges=None, band_pin=None, allowance=None):
    """The immutable writing road, including the approved capacity pin."""
    context = l5_plan.context_of(plan.snapshot)
    pin = l5_write_validation.pin_bands(context, band_ranges=band_ranges, band_pin=band_pin)
    budget = runtime.text_budget(l5_write.OPERATION)
    return {
        **({"rewrite": lineage.pin(allowance)} if allowance is not None else {}),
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
    return {key: value for key, value in identity.items() if key not in ADMISSION_FIELDS}


def accepted_input_hash(identity):
    return jobs.input_hash(accepted_identity(identity))


def _pin(identity):
    try:
        return l5_write_validation.BandPin.from_json(identity["band_pin"])
    except (KeyError, ValueError, TypeError):
        raise conflict("The writing configuration pin is invalid.") from None


def _checkpoint_error(message):
    return unprocessable("invalid_write_checkpoint", message)


def _fingerprint(prepared):
    if prepared.prompt is None:
        return None
    return runtime.request_fingerprint(
        prepared.prompt, schema=l5_write.SCHEMA, response_format=l5_write.REQUEST_FORMAT
    )


def _pending(identity, prefix, prepared):
    if prepared is None or prepared.prompt is None:
        return None
    if not prepared.payment_ready:
        raise _checkpoint_error("The writing unit has incomplete predecessors.")
    return {
        "input_hash": accepted_input_hash(identity),
        "position": prepared.position,
        "unit_ref": prepared.unit_ref,
        "request_fingerprint": _fingerprint(prepared),
        "prefix_digest": runtime.response_digest({"units": prefix}),
    }


def writing_problems(plan, prepared, output):
    found = l5_write_validation.problems(
        plan,
        prepared.unit_ref,
        output,
        band_pin=prepared.band_pin,
        prior_outputs=prepared.prior_outputs,
    )
    if not found:
        found = lineage.protected_rewrite_problems(plan, prepared.rewrite, output)
    return found


def _record(plan, row, identity, prepared, output, ids):
    """Authenticate against the authoritative successful settlement, not a local hash."""
    found = writing_problems(plan, prepared, output)
    if found:
        raise refusal(found)
    if not isinstance(ids, (list, tuple)):
        raise _checkpoint_error("The writing checkpoint call identities must be a list.")
    try:
        calls = [str(UUID(str(ident))) for ident in ids]
    except (TypeError, ValueError, AttributeError):
        raise _checkpoint_error("The writing checkpoint call identity is invalid.") from None
    digest = runtime.response_digest(output)
    if prepared.prompt is None:
        if output != prepared.empty_record["output"] or calls:
            raise _checkpoint_error("An empty unit cannot have model provenance.")
    else:
        if not prepared.payment_ready or len(calls) != 1:
            raise _checkpoint_error("A written unit must have one successful call in order.")
        with l5_write.request_frame():
            runtime.require_successful_calls(
                row.pk,
                prepared.prompt,
                schema=l5_write.SCHEMA,
                model_call_ids=calls,
                response_hash=digest,
                historical=True,
            )
    return {
        "input_hash": accepted_input_hash(identity),
        "position": prepared.position,
        "unit_ref": prepared.unit_ref,
        "request_fingerprint": _fingerprint(prepared),
        "admission": _admission(prepared),
        "response_digest": digest,
        "model_call_ids": calls,
        "output": deepcopy(output),
    }


def _admission(prepared):
    if prepared.prompt is None:
        return None
    limits = prepared.prompt.text_budget
    return {key: getattr(limits, key) for key in ADMISSION_FIELDS}


def _historical_budget(current, checkpoint, *, has_text):
    if not isinstance(checkpoint, dict):
        raise _checkpoint_error("The writing checkpoint is not an object.")
    bounds = checkpoint.get("admission")
    if not has_text:
        if bounds is not None:
            raise _checkpoint_error("An empty unit has no admission limits.")
        return None
    if not isinstance(bounds, dict) or set(bounds) != set(ADMISSION_FIELDS):
        raise _checkpoint_error("The writing checkpoint has no recorded admission limits.")
    try:
        return replace(current, **bounds)
    except (TypeError, ValueError):
        raise _checkpoint_error("The writing checkpoint admission limits are invalid.") from None


def _recover(plan, row, identity, *, prospective=True, expected=None):
    """One incremental reconstruction pass, then one preflight of the unpaid suffix.

    A completed request uses its recorded ceilings, not today's admission
    ceilings. Only authenticated outputs may contribute to later requests.
    Checkpointing a paid answer never requires a future request to fit.
    """
    prefix = row.result.get(CHECKPOINT, [])
    total = len(plan.document["units"])
    if not isinstance(prefix, list) or len(prefix) > total:
        raise _checkpoint_error("The writing checkpoint is not an ordered unit prefix.")
    assembly = l5_write.Assembly(
        plan, band_pin=_pin(identity), rewrite=rewrite_context(plan, identity)
    )
    current = runtime.text_budget(l5_write.OPERATION)
    accepted = []
    seen = set()
    for position, checkpoint in enumerate(prefix):
        limits = _historical_budget(
            current, checkpoint, has_text=bool(assembly.units[position]["texts"])
        )
        unit = replace(assembly.build(limits), prior_outputs=tuple(accepted))
        if (
            checkpoint.get("position") != position
            or checkpoint.get("unit_ref") != unit.unit_ref
            or checkpoint.get("input_hash") != accepted_input_hash(identity)
            or checkpoint.get("request_fingerprint") != _fingerprint(unit)
        ):
            raise _checkpoint_error("The writing checkpoint unit or request identity changed.")
        output = checkpoint.get("output")
        record = _record(plan, row, identity, unit, output, checkpoint.get("model_call_ids"))
        if record != checkpoint or seen.intersection(record["model_call_ids"]):
            raise _checkpoint_error("The writing checkpoint provenance changed.")
        seen.update(record["model_call_ids"])
        accepted.append(output)
        assembly.advance(unit, output)

    next_unit = None
    if len(prefix) < total:
        # At checkpoint time reconstruct only the answered unit, using the
        # exact request that was sent; admission is already in its past.
        limits = current
        if not prospective and expected is not None and expected.prompt is not None:
            limits = expected.prompt.text_budget
        next_unit = replace(assembly.build(limits), prior_outputs=tuple(accepted))
        if prospective:
            assembly.advance(next_unit)
            while len(assembly.history) < total:
                future = assembly.build(current)
                assembly.advance(future)
    if prospective and next_unit is not None and "rewrite" in identity:
        # A future review must fit before any unpaid suffix is purchased.
        # This is not a historical condition on already settled answers.
        parent = lineage.allowance_of(plan, identity).review.manuscript
        l5_review.preflight_replacement(parent)
    pending = row.result.get(PENDING)
    if pending is not None and pending != _pending(identity, prefix, next_unit):
        raise _checkpoint_error("The pending writing request or its accepted prefix changed.")
    return prefix, next_unit


def _validated(plan, row, identity):
    prefix = row.result.get(CHECKPOINT)
    if not isinstance(prefix, list) or len(prefix) != len(plan.document["units"]):
        raise _checkpoint_error("The job does not hold a complete manuscript checkpoint.")
    checkpoints, _ = _recover(plan, row, identity, prospective=False)
    outputs = [record["output"] for record in checkpoints]
    result = l5_write_validation.validate_manuscript(plan, outputs, band_pin=_pin(identity))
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
        allowance = lineage.allowance_of(plan, identity) if "rewrite" in identity else None
        current_identity = identity_of(plan, band_pin=_pin(identity), allowance=allowance)
        if (
            row.operation != l5_write.OPERATION
            or row.payload != identity
            or row.input_hash != jobs.input_hash(identity)
            or row.prompt_version != identity["prompt_version"]
            or row.config_version != identity["config_version"]
            or row.revision != identity["revision"]
            or set(identity)
            not in (set(current_identity), set(accepted_identity(current_identity)))
            or accepted_identity(current_identity) != accepted_identity(identity)
        ):
            raise conflict("The job does not name this manuscript input.")
        if allowance is not None:
            latest = Manuscript.objects.filter(trip=job.trip).order_by("-version").first()
            if latest is None or (
                latest.pk != allowance.generation_id
                and latest.input_hash != accepted_input_hash(identity)
            ):
                raise conflict("The parent manuscript is no longer current.")
            if latest.pk == allowance.generation_id:
                _require_lifecycle(latest)
            rewrite_context(plan, identity)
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


@transaction.atomic
def enqueue(trip, *, plan_id, band_ranges=None):
    """Enqueue one logical writing job, independent of local admission ceilings."""
    with plans.consumption_guard(trip, plan_id) as plan:
        identity = accepted_identity(identity_of(plan, band_ranges=band_ranges))
        existing = jobs.first_equivalent(
            trip, l5_write.OPERATION, identity, ignored_fields=ADMISSION_FIELDS
        )
        if existing is not None:
            return existing, False
        return jobs.enqueue(
            trip,
            operation=l5_write.OPERATION,
            payload=identity,
            revision=identity["revision"],
            prompt_version=identity["prompt_version"],
            config_version=identity["config_version"],
        )


def rewrite_context(plan, identity):
    return lineage.context_of(plan, identity)


@transaction.atomic
def enqueue_rewrite(trip, *, review_id):
    """Spend the one automatic round before queueing, under the trip fence."""
    review = (
        ManuscriptReview.objects.filter(pk=review_id, manuscript__trip=trip)
        .select_related("manuscript__plan")
        .first()
    )
    if review is None:
        raise not_found()
    parent = review.manuscript
    with plans.consumption_guard(trip, parent.plan_id) as plan:
        if "rewrite" in parent.identity:
            raise unprocessable("rewrite_exhausted", "The automatic rewrite round is spent.")
        lineage.authenticate(review)
        if not review.acceptance["blocked"]:
            raise conflict("A clear manuscript review does not require automatic rewriting.")
        allowance = RewriteAllowance.objects.filter(generation=parent, round=1).first()
        if allowance is not None:
            if allowance.review_id != review.pk:
                raise unprocessable("rewrite_exhausted", "The automatic rewrite round is spent.")
        else:
            active = current(trip)
            if active is None or active.pk != parent.pk:
                raise conflict("The reviewed manuscript is no longer current.")
            _require_lifecycle(active)
            current_review = lineage.current_review(parent)
            if current_review is None or current_review.pk != review.pk:
                raise conflict("The review is no longer current.")
            allowance = RewriteAllowance(generation=parent, review=review)
            allowance.writing_identity = accepted_identity(
                identity_of(plan, band_pin=_pin(parent.identity), allowance=allowance)
            )
            allowance.save()
        identity = allowance.writing_identity
        existing = jobs.first_equivalent(
            trip, l5_write.OPERATION, identity, ignored_fields=ADMISSION_FIELDS
        )
        if existing is not None:
            return existing, False
        active = current(trip)
        if active is None or active.pk != parent.pk:
            raise conflict("The reviewed manuscript is no longer current.")
        if (
            accepted_identity(
                identity_of(plan, band_pin=_pin(parent.identity), allowance=allowance)
            )
            != identity
        ):
            raise conflict("The automatic rewrite execution identity changed.")
        _require_lifecycle(active)
        # Whole-writing and prospective review preflight before queueing.
        l5_review.preflight_replacement(parent)
        l5_write.preflight(plan, band_pin=_pin(identity), rewrite=rewrite_context(plan, identity))
        return jobs.enqueue(
            trip,
            operation=l5_write.OPERATION,
            payload=identity,
            revision=identity["revision"],
            prompt_version=identity["prompt_version"],
            config_version=identity["config_version"],
        )


def _serial(job, row):
    authority = jobs.first_equivalent(
        job.trip,
        l5_write.OPERATION,
        accepted_identity(row.payload),
        ignored_fields=ADMISSION_FIELDS,
    )
    if (authority is not None and authority.pk != row.pk) or jobs.running_before(
        job.trip, l5_write.OPERATION, row.pk
    ):
        raise ApiError(
            "busy",
            "An earlier literary writing job on this trip owns unfinished work.",
            THROTTLED,
            {"retry_after_seconds": 1.0},
            retryable=True,
            job_id=str(row.pk),
        )


@transaction.atomic(durable=True)
def prepare(job, identity):
    """Read/recover under both fences; commit the next request pin before transport."""
    with _fences(job, identity) as (plan, row):
        existing = _find(plan, row, identity)
        if existing is not None:
            return plan, existing, None
        _serial(job, row)
        prefix, unit = _recover(plan, row, identity)
        pending = _pending(identity, prefix, unit)
        if pending is not None and row.result.get(PENDING) is None:
            jobs.checkpoint(job, {PENDING: pending})
        return plan, None, unit


def _next_matches(identity, prefix, unit, expected, row):
    if unit is None or (
        unit.position != expected.position
        or unit.unit_ref != expected.unit_ref
        or _fingerprint(unit) != _fingerprint(expected)
    ):
        raise _checkpoint_error("The next writing request changed.")
    if row.result.get(PENDING) != _pending(identity, prefix, unit):
        raise _checkpoint_error("The next writing request was not pinned before payment.")


def before_attempt(job, identity, expected):
    """Called inside gateway admission, after the limiter and after reservation."""
    with _fences(job, identity) as (plan, row):
        _serial(job, row)
        if _find(plan, row, identity) is not None:
            raise conflict("A manuscript is already kept for this input.")
        prefix, unit = _recover(plan, row, identity)
        _next_matches(identity, prefix, unit, expected, row)
        if not unit.payment_ready or not expected.payment_ready:
            raise _checkpoint_error("The writing unit is not ready for payment.")
        # The request in the gateway must still fit its actual current bounds.
        with l5_write.request_frame():
            runtime.verify_text_request(expected.prompt, response_format=l5_write.REQUEST_FORMAT)
        if not jobs.lease_is_ours(job):
            raise conflict("The writing acquisition is no longer held.")


@transaction.atomic(durable=True)
def checkpoint(job, identity, expected, output, model_call_ids):
    """Commit one validated response independently from final publication."""
    with _fences(job, identity) as (plan, row):
        if _find(plan, row, identity) is not None:
            raise conflict("A manuscript is already kept for this input.")
        _serial(job, row)
        prefix, unit = _recover(plan, row, identity, prospective=False, expected=expected)
        _next_matches(identity, prefix, unit, expected, row)
        record = _record(plan, row, identity, unit, output, model_call_ids)
        if any(set(record["model_call_ids"]) & set(cp["model_call_ids"]) for cp in prefix):
            raise _checkpoint_error("The writing checkpoint repeats a call identity.")
        if not jobs.lease_is_ours(job):
            raise conflict("The writing acquisition is no longer held.")
        jobs.checkpoint(job, {CHECKPOINT: [*prefix, record], PENDING: None})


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
        _serial(job, row)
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
        allowance = (
            lineage.allowance_of(plan, latest.identity) if "rewrite" in latest.identity else None
        )
        effective = identity_of(plan, band_pin=_pin(latest.identity), allowance=allowance)
        if allowance is not None:
            rewrite_context(plan, latest.identity)
        if accepted_identity(effective) != accepted_identity(
            latest.identity
        ) or latest.input_hash != accepted_input_hash(effective):
            return None
    except ApiError:
        return None
    return latest


def _lifecycle_blocks(manuscript):
    return list(
        manuscript.blocks.select_related("component__request")
        .order_by("pk")
        .select_for_update(of=("component", "component__request"))
    )


def _block_eligible(block):
    component = block.component
    request = component.request
    return (
        component.active
        and component.review_status != "rejected"
        and request.status != "excluded"
        and request.activation is None
    )


def _require_lifecycle(manuscript):
    """Lock every realized component and request until the caller commits.

    The caller already holds the trip fence. L5 text is excluded from corpus
    generation, so its independent mutable lifecycle needs these row locks.
    They serialize even direct catalog updates with review publication and
    production eligibility, without holding locks during model transport.
    """
    if not all(_block_eligible(block) for block in _lifecycle_blocks(manuscript)):
        raise conflict("The manuscript lifecycle has an ineligible block.")


def preview_units(manuscript):
    """Filter ordinary previews with the very same locked lifecycle predicate."""
    units = deepcopy(manuscript.acceptance["units"])
    blocks = _lifecycle_blocks(manuscript)
    eligible = {block.spec_local_id for block in blocks if _block_eligible(block)}
    for unit in units:
        unit["blocks"] = [
            block for block in unit["blocks"] if block["spec_local_id"] in eligible
        ]
    return units, len(eligible) == len(blocks)


@contextmanager
def consumption_guard(trip, manuscript_id):
    """Read the current draft under its plan/snapshot fence, before review eligibility."""
    draft = Manuscript.objects.filter(trip=trip, pk=manuscript_id).first()
    if draft is None:
        raise conflict("No such manuscript draft.")
    with plans.consumption_guard(trip, draft.plan_id):
        active = current(trip)
        if active is None or active.pk != draft.pk:
            raise conflict("The manuscript draft is no longer current.")
        _require_lifecycle(active)
        yield active


@transaction.atomic
def component_is_current(trip, *, request_id):
    """Catalog's registered downstream eligibility check; fail closed."""
    try:
        manuscript = current(trip)
        if manuscript is None:
            return False
        with consumption_guard(trip, manuscript.pk) as active:
            if not active.blocks.filter(component__request_id=request_id).exists():
                return False
            review = lineage.current_review(active)
            return review is not None and not review.acceptance["blocked"]
    except ApiError:
        return False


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
    historical = manuscript_id is not None
    if historical:
        # Explicit version history is never the ordinary production preview.
        units = deepcopy(written.acceptance["units"])
        lifecycle_eligible = False
    else:
        units, lifecycle_eligible = preview_units(written)
    return {
        "trip": trip,
        "manuscript": written,
        "title": written.plan.document["title"],
        "current": is_current,
        "historical": historical,
        "lifecycle_eligible": lifecycle_eligible,
        "units": units,
        "acceptance_limit": written.acceptance["acceptance_limit"],
    }
