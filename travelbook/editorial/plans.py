"""Fenced persistence of L5's structurally accepted plans.

Enqueue pins the complete input and the execution road. The job key is the
hash of that identity. Before buying an answer the handler checks for a
plan or a committed checkpoint. A reclaim can apply the checkpoint without
another call. No paid work belongs inside these fences.
"""

import hashlib
from contextlib import contextmanager
from copy import deepcopy
from uuid import UUID

from django.db import transaction

from travelbook.contracts import loader
from travelbook.contracts.problems import refusal
from travelbook.core.errors import THROTTLED, ApiError, conflict, unprocessable
from travelbook.editorial import l5_plan, l5_validation, snapshot
from travelbook.editorial.models import PLAN_IDENTITY_FIELDS, EditorialPlan, EditorialUnit
from travelbook.gateway import runtime
from travelbook.gateway.interface import response_format
from travelbook.jobs import services as jobs

CHECKPOINT = "l5_plan_answer"
REQUEST_FORMAT = {"type": "json_object"}


def request_frame():
    """The operation's format, not a caller's ambient gateway frame."""
    return response_format(REQUEST_FORMAT)


def build_request(kept):
    with request_frame():
        return l5_plan.build_prompt(kept)


def identity_of(kept):
    """The snapshot pin and effective request identity, not a payment attempt."""
    prompt = build_request(kept)
    limits = prompt.text_budget
    format_ = REQUEST_FORMAT
    return {
        "snapshot_id": str(kept.pk),
        "snapshot_version": kept.version,
        "snapshot_digest": kept.digest,
        "corpus_generation": kept.corpus_generation,
        "snapshot_schema_version": kept.schema_version,
        "revision": kept.revision.number,
        "model_id": limits.model,
        "prompt_version": prompt.prompt_version,
        "schema_digest": loader.digest("l5_plan"),
        "config_version": limits.config_version,
        "assembly_version": l5_plan.ASSEMBLY_VERSION,
        "output_tokens": limits.output_tokens,
        "response_format": dict(format_) if format_ is not None else None,
        "execution_mode": runtime.mode(),
        "request_digest": hashlib.sha256(prompt.user.encode("utf-8")).hexdigest(),
    }


@transaction.atomic
def enqueue(trip, *, expected_revision):
    """Materialize and enqueue exactly one logical job for the pinned input."""
    kept = snapshot.materialize(trip, expected_revision=expected_revision)
    identity = identity_of(kept)
    return jobs.enqueue(
        trip,
        operation=l5_plan.OPERATION,
        payload=identity,
        revision=identity["revision"],
        prompt_version=identity["prompt_version"],
        config_version=identity["config_version"],
    )


def _pin(identity):
    if set(identity) != {"snapshot_id", *PLAN_IDENTITY_FIELDS}:
        raise conflict("The editorial plan input identity is incomplete.")
    return {
        "snapshot_id": identity["snapshot_id"],
        "version": identity["snapshot_version"],
        "digest": identity["snapshot_digest"],
        "expected_revision": identity["revision"],
        "expected_corpus_generation": identity["corpus_generation"],
    }


def _check_identity(kept, identity):
    if identity_of(kept) != identity:
        raise conflict("The editorial plan input or effective configuration has changed.")


@contextmanager
def _fences(job, identity):
    # Trip before job, and retain BOTH locks through validation and writes.
    with (
        snapshot.publication_guard(job.trip, **_pin(identity)) as kept,
        jobs.lease_fence(job) as row,
    ):
        if (
            row.operation != "l5_plan"
            or row.payload != identity
            or row.input_hash != jobs.input_hash(identity)
            or row.revision != identity["revision"]
            or row.prompt_version != identity["prompt_version"]
            or row.config_version != identity["config_version"]
        ):
            raise conflict("The job does not name this editorial plan input.")
        _check_identity(kept, identity)
        yield kept, row


def _find(trip, identity):
    plan = EditorialPlan.objects.filter(trip=trip, input_hash=jobs.input_hash(identity)).first()
    if plan is not None and plan.identity != identity:
        raise conflict("The accepted editorial plan does not match this input.")
    return plan


def reuse(job, identity):
    """Check under the same fences before any paid attempt (no new writes)."""
    with _fences(job, identity):
        return _find(job.trip, identity)


def prepare(job, identity):
    """Read the authoritative recovery state under both fences.

    The current snapshot is already materialized by enqueue; an old pin
    cannot be replaced with a newer input in a worker's delivery.
    """
    with _fences(job, identity) as (kept, row):
        return kept, _find(job.trip, identity), CHECKPOINT in row.result


def before_attempt(job, identity):
    """Recheck acquisition, revision, corpus and execution road for each attempt."""
    with _fences(job, identity) as (_, row):
        if jobs.running_before(job.trip, l5_plan.OPERATION, row.pk):
            raise ApiError(
                "busy",
                "An earlier literary plan job on this trip is still running.",
                THROTTLED,
                {"retry_after_seconds": 1.0},
                retryable=True,
                job_id=str(row.pk),
            )
        if CHECKPOINT in row.result or _find(job.trip, identity) is not None:
            raise conflict("An editorial answer is already kept for this input.")
        if not jobs.lease_is_ours(job):
            raise conflict("The editorial plan acquisition is no longer held.")


def _validated(job, kept, output, model_call_ids):
    found = l5_validation.problems(kept, output)
    if found:
        raise refusal(found)
    if not isinstance(model_call_ids, (list, tuple)) or not model_call_ids:
        raise unprocessable("invalid_call_provenance", "The editorial answer has no call identity.")
    try:
        calls = [str(UUID(str(ident))) for ident in model_call_ids]
    except (ValueError, TypeError, AttributeError):
        raise unprocessable(
            "invalid_call_provenance", "The editorial answer has an invalid call identity."
        ) from None
    if len(calls) != len(set(calls)):
        raise unprocessable("invalid_call_provenance", "The editorial answer repeats a call ID.")
    digest = runtime.response_digest(output)
    with request_frame():
        runtime.require_successful_calls(
            job.pk,
            build_request(kept),
            schema=l5_plan.SCHEMA,
            model_call_ids=calls,
            response_hash=digest,
        )
    return calls, digest


@transaction.atomic(durable=True)
def checkpoint(job, identity, output, model_call_ids):
    """Validate and commit the paid response separately from its application.

    Called by the handler after the gateway returned, outside any outer
    transaction. A later write failure cannot erase this checkpoint.
    """
    with _fences(job, identity) as (kept, row):
        calls, digest = _validated(row, kept, output, model_call_ids)
        answer = {
            "identity": identity,
            "output": deepcopy(output),
            "model_call_ids": calls,
            "response_digest": digest,
        }
        previous = row.result.get(CHECKPOINT)
        if previous is not None and previous != answer:
            raise conflict("This job already holds a different editorial answer.")
        jobs.checkpoint(job, {CHECKPOINT: answer})


def _write_units(rows):
    EditorialUnit.objects.bulk_create(rows)


@transaction.atomic(durable=True)
def apply_checkpoint(job, identity):
    """Revalidate the authoritative checkpoint and publish it atomically.

    Never use a worker's stale in-memory result. Existing accepted results
    can be returned without a checkpoint; otherwise the committed checkpoint
    must match the complete input identity and pass validation again.
    """
    with _fences(job, identity) as (kept, row):
        existing = _find(job.trip, identity)
        if existing is not None:
            return existing
        answer = row.result.get(CHECKPOINT)
        if not isinstance(answer, dict) or answer.get("identity") != identity:
            raise conflict("The job has no matching checkpointed editorial answer.")
        output = answer.get("output")
        calls, digest = _validated(row, kept, output, answer.get("model_call_ids"))
        if answer.get("response_digest") != digest:
            raise unprocessable(
                "invalid_response_digest", "The checkpoint response digest changed."
            )
        plan = EditorialPlan.objects.create(
            trip=job.trip,
            snapshot=kept,
            **{name: value for name, value in identity.items() if name != "snapshot_id"},
            input_hash=jobs.input_hash(identity),
            model_call_ids=calls,
            structural_status="accepted",
            acceptance_limit=l5_validation.ACCEPTANCE_LIMIT,
            document=output,
        )
        _write_units(
            [
                EditorialUnit(plan=plan, position=i, local_id=unit["local_id"], document=unit)
                for i, unit in enumerate(output["units"])
            ]
        )
        # A long write must not commit for an acquisition whose lease expired
        # while it held the rows. The trip and job locks are still held here.
        if not jobs.lease_is_ours(job):
            raise conflict("The editorial plan acquisition is no longer held.")
        return plan


@transaction.atomic
def current(trip):
    """Point-in-time eligibility; historical rows are never changed by a read."""
    kept = snapshot.current(trip)
    if kept is None:
        return None
    try:
        identity = identity_of(kept)
    except ApiError:
        return None
    return _find(trip, identity)


@contextmanager
def consumption_guard(trip, plan_id):
    """Hold the input fence through a downstream write, never through payment."""
    plan = EditorialPlan.objects.filter(trip=trip, pk=plan_id).first()
    if plan is None:
        raise conflict("No such accepted editorial plan.")
    with snapshot.publication_guard(trip, **_pin(plan.identity)) as kept:
        _check_identity(kept, plan.identity)
        yield plan
