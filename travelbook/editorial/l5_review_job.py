"""The runner's L5 review operation and bounded successor selection."""

from django.db import connection

from travelbook.editorial import l5_review, l5_review_validation, reviews
from travelbook.gateway import runtime
from travelbook.jobs import registry
from travelbook.jobs.interface import Job


def handler(job: Job):
    if connection.in_atomic_block:
        raise RuntimeError("The L5 review handler must run outside a transaction.")
    identity = dict(job.payload)
    transition = reviews.recover_transition(job, identity)
    if transition is not None:
        return transition
    manuscript, accepted, prompt = reviews.prepare(job, identity)
    if accepted is None:
        if prompt is not None:

            def still_held(acquisition):
                reviews.before_attempt(acquisition, identity, prompt)

            with l5_review.request_frame():
                answer = runtime.default_completer()(
                    prompt,
                    trip=job.trip,
                    job=job,
                    schema=l5_review.SCHEMA,
                    validate=lambda output: l5_review_validation.problems(
                        manuscript.plan, manuscript.acceptance["units"], output
                    ),
                    still_held=still_held,
                )
            reviews.checkpoint(job, identity, prompt, answer.data, [answer.model_call_id])
        accepted = reviews.apply_checkpoint(job, identity)
    return reviews.advance(job, identity, accepted)


def register():
    registry.register(l5_review.OPERATION, handler)
