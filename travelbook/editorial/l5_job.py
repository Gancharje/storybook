"""The runner's L5 plan operation; the gateway owns every paid attempt."""

from django.db import connection

from travelbook.editorial import l5_plan, l5_validation, plans
from travelbook.gateway import runtime
from travelbook.jobs import registry
from travelbook.jobs.interface import Job


def _result(plan, *, reused):
    return {
        "operation": l5_plan.OPERATION,
        "plan_id": str(plan.pk),
        "reused": reused,
        "structural_status": plan.structural_status,
        "acceptance_limit": plan.acceptance_limit,
    }


def handler(job: Job):
    """Recover an accepted plan or a durable checkpoint before buying an answer.

    The snapshot was materialized at enqueue. Revalidate its complete pin
    and the effective execution identity under trip-before-job fences.
    Never change input to the latest revision on a retry. The gateway's
    result_accepted policy pauses an uncheckpointed successful paid call:
    only the existing owner decision can release that key for another attempt.
    """
    if connection.in_atomic_block:
        raise RuntimeError("The L5 plan handler must run outside a transaction.")
    identity = dict(job.payload)
    kept, existing, checkpointed = plans.prepare(job, identity)
    if existing is not None:
        return _result(existing, reused=True)
    if checkpointed:
        return _result(plans.apply_checkpoint(job, identity), reused=True)

    def still_held(acquisition):
        plans.before_attempt(acquisition, identity)

    with plans.request_frame():
        prompt = plans.build_request(kept)
        answer = runtime.default_completer()(
            prompt,
            trip=job.trip,
            job=job,
            schema=l5_plan.SCHEMA,
            validate=lambda output: l5_validation.problems(kept, output),
            still_held=still_held,
        )
    # Two distinct committed transactions. Both independently revalidate the
    # input, the response and its gateway provenance under both row locks.
    plans.checkpoint(job, identity, answer.data, [answer.model_call_id])
    return _result(plans.apply_checkpoint(job, identity), reused=False)


def register():
    registry.register(l5_plan.OPERATION, handler)
