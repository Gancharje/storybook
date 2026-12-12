"""Review publication under the draft and acquisition fences.

Batch D supplies the runner's authoritative separately committed checkpoint.
The acceptance boundary here independently authenticates the settled answer.
"""

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from uuid import UUID

from django.db import transaction

from travelbook.core.errors import ApiError, conflict
from travelbook.editorial import l5_review, lineage, manuscripts
from travelbook.editorial.lineage import content_digest as content_digest
from travelbook.editorial.lineage import identity_of as identity_of
from travelbook.editorial.models import ManuscriptReview
from travelbook.gateway import runtime
from travelbook.jobs import services as jobs


def current(manuscript):
    """Return the latest authenticated review of this exact manuscript version."""
    try:
        with manuscripts.consumption_guard(manuscript.trip, manuscript.pk) as active:
            return lineage.current_review(active)
    except ApiError:
        return None


def prepare_request(manuscript):
    """Assemble a prospective request only from a lifecycle-eligible draft."""
    with manuscripts.consumption_guard(manuscript.trip, manuscript.pk) as active:
        prompt = l5_review.build_prompt(active)
        return prompt, identity_of(active, prompt=prompt)


@contextmanager
def _fences(job, identity):
    with (
        manuscripts.consumption_guard(job.trip, identity["manuscript_id"]) as manuscript,
        jobs.lease_fence(job) as row,
    ):
        if (
            row.operation != l5_review.OPERATION
            or row.payload != identity
            or row.input_hash != jobs.input_hash(identity)
            or row.revision != identity["revision"]
            or row.prompt_version != identity["prompt_version"]
            or row.config_version != identity["config_version"]
        ):
            raise conflict("The job does not name this manuscript review.")
        yield manuscript, row


def before_attempt(job, identity, prompt):
    """Recheck the whole draft at both gateway admission fences."""
    with _fences(job, identity) as (manuscript, _):
        expected = l5_review.build_prompt(manuscript, budget=prompt.text_budget)
        if expected != prompt or identity_of(manuscript, prompt=expected) != identity:
            raise conflict("The review request identity changed.")
        runtime.verify_text_request(prompt, response_format=l5_review.REQUEST_FORMAT)
        if not jobs.lease_is_ours(job):
            raise conflict("The review acquisition is no longer held.")


@transaction.atomic(durable=True)
def publish(job, identity, prompt, output, model_call_id):
    """Keep only an exact, settled review of the still-current draft."""
    with _fences(job, identity) as (manuscript, row):
        limits = prompt.text_budget
        if limits is None:
            raise conflict("The review admission limits are missing.")
        historical = replace(
            runtime.text_budget(l5_review.OPERATION),
            context_tokens=limits.context_tokens,
            repair_bytes=limits.repair_bytes,
        )
        expected = l5_review.build_prompt(manuscript, budget=historical)
        if expected != prompt or identity_of(manuscript, prompt=expected) != identity:
            raise conflict("The review request identity changed.")
        digest = runtime.response_digest(output)
        call = str(UUID(str(model_call_id)))
        with l5_review.request_frame():
            runtime.require_successful_calls(
                row.pk,
                expected,
                schema=l5_review.SCHEMA,
                model_call_ids=[call],
                response_hash=digest,
                historical=True,
            )
        acceptance = lineage.acceptance_of(manuscript, output)
        existing = ManuscriptReview.objects.filter(
            manuscript=manuscript, input_hash=jobs.input_hash(identity)
        ).first()
        if existing is not None:
            return lineage.authenticate(existing)
        kept = ManuscriptReview.objects.create(
            manuscript=manuscript,
            job_id=row.pk,
            identity=identity,
            input_hash=jobs.input_hash(identity),
            admission={
                "context_tokens": limits.context_tokens,
                "repair_bytes": limits.repair_bytes,
            },
            model_call_id=call,
            response_digest=digest,
            output=deepcopy(output),
            acceptance=acceptance,
        )
        if not jobs.lease_is_ours(job):
            raise conflict("The review acquisition is no longer held.")
        return kept
