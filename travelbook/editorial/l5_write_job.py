"""The runner's L5 writing operation, with independently committed unit answers."""

from django.db import connection

from travelbook.editorial import l5_write, manuscripts, reviews
from travelbook.gateway import runtime
from travelbook.jobs import registry
from travelbook.jobs.interface import Job


def _result(job, identity, manuscript, *, reused):
    result = {
        "operation": l5_write.OPERATION,
        "manuscript_id": str(manuscript.pk),
        "reused": reused,
        "structural_status": manuscript.acceptance["structural_status"],
        "acceptance_limit": manuscript.acceptance["acceptance_limit"],
    }
    if "rewrite" in manuscript.identity:
        return reviews.schedule_replacement_review(job, identity, manuscript, reused=reused)
    return result


def handler(job: Job):
    """Authenticate and resume the prefix; never pay with database locks held."""
    if connection.in_atomic_block:
        raise RuntimeError("The L5 writing handler must run outside a transaction.")
    identity = dict(job.payload)
    if "rewrite" in identity:
        transition = reviews.recover_replacement_transition(job, identity)
        if transition is not None:
            return transition
    purchased = False
    while True:
        plan, existing, unit = manuscripts.prepare(job, identity)
        if existing is not None:
            return _result(job, identity, existing, reused=True)
        if unit is None:
            return _result(job, identity, manuscripts.publish(job, identity), reused=not purchased)
        if unit.prompt is None:
            manuscripts.checkpoint(job, identity, unit, unit.empty_record["output"], [])
            continue
        if not unit.payment_ready:
            raise RuntimeError("The writing handler received a unit not ready for payment.")

        def still_held(acquisition, _unit=unit):
            manuscripts.before_attempt(acquisition, identity, _unit)

        with l5_write.request_frame():
            answer = runtime.default_completer()(
                unit.prompt,
                trip=job.trip,
                job=job,
                schema=l5_write.SCHEMA,
                validate=lambda output, _plan=plan, _unit=unit: manuscripts.writing_problems(
                    _plan, _unit, output
                ),
                still_held=still_held,
            )
        purchased = True
        manuscripts.checkpoint(job, identity, unit, answer.data, [answer.model_call_id])


def register():
    registry.register(l5_write.OPERATION, handler)
