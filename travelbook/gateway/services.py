"""Explicit fixture adapter. The live application entry point is fail-closed."""

import hashlib
import json
from decimal import Decimal
from time import monotonic

from django.conf import settings

from travelbook.core.errors import conflict
from travelbook.gateway.budget import BudgetDenied
from travelbook.gateway.interface import Answer
from travelbook.gateway.live import complete_live
from travelbook.gateway.live_policy import load_live_plan
from travelbook.gateway.models import ModelCall
from travelbook.gateway.prompts import input_digest
from travelbook.gateway.transport import OPERATIONS, Receipt, TransportError, decode
from travelbook.jobs.interface import JobFailure


def complete(prompt, *, trip, job=None, schema, validate=None):
    """No implicit fixtures; verified live policy and budget are mandatory."""
    if settings.LLM_MODE == "live":
        return complete_live(prompt, trip=trip, job=job, schema=schema, validate=validate)
    raise JobFailure("missing_handler")


class FixtureCompleter:
    """Explicit synthetic fixture session, scoped to one trip, not a fallback.

    The offline demo supplies approved fixtures and canonical aliases. No
    runtime model routing or automatic selection of another fixture.
    """

    def __init__(self, trip_id, fixtures):
        self.trip_id = trip_id
        self.fixtures = {
            key: json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True)
            for key, value in fixtures.items()
        }

    def __call__(self, prompt, *, trip, job=None, schema, validate=None):
        if settings.LLM_MODE != "offline" or trip.pk != self.trip_id or not trip.active:
            raise JobFailure("invalid_contract")
        if (
            prompt.operation not in OPERATIONS
            or schema != prompt.operation
            or (job is not None and job.revision != trip.current_revision)
        ):
            raise JobFailure("invalid_contract")
        started = monotonic()
        text = self.fixtures.get((prompt.operation, prompt.selector))
        row = ModelCall.objects.create(
            trip=trip,
            revision=trip.current_revision,
            job_id=job.id if job is not None else None,
            operation=prompt.operation,
            mode="offline",
            model="synthetic-fixture",
            prompt_version=prompt.prompt_version,
            input_hash=input_digest(prompt),
            config_hash=hashlib.sha256((text or "").encode()).hexdigest(),
            status="started",
            cost_usd=Decimal("0"),
        )
        try:
            if text is None:
                raise TransportError("missing_fixture")
            result = Receipt(None, None, "stop", {}, Decimal("0"), text)
            data = decode(result, schema, validate)
        except TransportError as error:
            row.status = "failed"
            row.error_code = error.code
            raise JobFailure("invalid_contract") from None
        except Exception:
            row.status = "failed"
            row.error_code = "internal_error"
            raise JobFailure("internal_error") from None
        else:
            row.status = "accepted"
            return Answer(data, row.id, {}, Decimal("0"))
        finally:
            row.latency_ms = int((monotonic() - started) * 1000)
            row.save(update_fields=["status", "error_code", "latency_ms"])


def accepted_provenance(trip, call_id, *, revision, operation, job_id):
    """Only accepted calls in this exact scope can support domain evidence."""
    row = ModelCall.objects.filter(
        pk=call_id,
        trip=trip,
        revision=revision,
        operation=operation,
        job_id=job_id,
        status="accepted",
    ).first()
    if row is None:
        raise JobFailure("invalid_contract")
    return {
        "producer": operation.upper(),
        "model_call": str(row.pk),
        "input_hash": row.input_hash,
        "prompt_version": row.prompt_version,
        "model_id": row.model,
    }


def visual_config_version():
    """Seal the configured route, never accept model selection from the browser."""
    if settings.LLM_MODE == "offline":
        return "offline-fixture-v1"
    if settings.LLM_MODE != "live":
        raise conflict("Analysis configuration is unavailable.")
    try:
        plan = load_live_plan("l1")
    except BudgetDenied:
        raise conflict("The live analysis configuration is not verified.") from None
    return "live-" + plan.quote.snapshot_hash


def grouping_context_limit(config_version):
    return text_context_limit("l2", config_version)


def text_context_limit(operation, config_version):
    """Conservative text-byte ceiling under the exact sealed configuration."""
    if settings.LLM_MODE == "offline" and config_version == "offline-fixture-v1":
        return 128 * 1024
    if settings.LLM_MODE == "live":
        try:
            plan = load_live_plan(operation)
        except BudgetDenied:
            pass
        else:
            if config_version == "live-" + plan.quote.snapshot_hash:
                # Bound serialized text by the approved input token allowance
                # and worst-case JSON escaping. Gateway checks actual wire size too.
                return min(
                    plan.quote.token_bound - plan.route.output_limit,
                    plan.max_wire_bytes // 6,
                )
    raise JobFailure("budget_paused", safe_to_retry=True, paused=True)
