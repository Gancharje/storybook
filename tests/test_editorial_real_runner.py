"""The flow of PR-18 against the runner of PR-05 as the base has it now:
the real ``travelbook.jobs`` services and the real runner (``tasks.run``),
with the handlers of the flow registered in the real registry. The model is
a scripted stand-in, as everywhere in this lane: nothing here calls a live
provider.

The lane's other flow tests run against the stand-in of the runner
(``tests/jobs_standin.py``), which mirrors main where the lane depends on
it; these take the real runner, so that the drift the stand-in cannot show
shows here.
"""

from types import SimpleNamespace

import pytest

from tests import test_jobs_support as support
from travelbook.core.errors import ApiError, unprocessable
from travelbook.editorial import flow
from travelbook.jobs import registry, tasks
from travelbook.jobs import services as job_services
from travelbook.jobs.models import Status

# The fixtures of the jobs tests (``tests/test_jobs_support``), found by pytest
# in the namespace of this module.
broker, handlers = support.broker, support.handlers

pytestmark = pytest.mark.django_db(transaction=True)


def test_flow_status_reads_the_runner_without_an_operation_argument(trip, broker):
    """U7 on the real runner: ``jobs_of`` of PR-05 takes no filter by
    operation, and the flow narrows the rows itself -- the ask for a filter
    in the query stands recorded for the sync of PR-05."""
    support.queued(trip, flow.WRITE, revision=trip.current_revision)
    state = flow.flow_status(trip)
    assert (state["status"], state["step"], state["pending"]) == (flow.RUNNING, flow.WRITE, 1)


def test_the_flow_handlers_are_registered_at_start_up(trip):
    """The three handlers of the flow are registered with the registry of the
    jobs from the ``ready`` of the app, in every process -- ``l5_write``
    among them, which nobody registered before the flow came -- and the one
    for ``l5_write`` is the flow's own unit handler, not the plan-only
    writing handler of PR-17 (its refusal names the revision of the job)."""
    for operation in flow.OPERATIONS:
        assert operation in registry.registered(), operation
    job = SimpleNamespace(trip=trip, payload={}, revision=trip.current_revision)
    with pytest.raises(ApiError) as caught:
        registry.handler_for(flow.WRITE)(job)
    assert caught.value.message == flow.NO_PLAN


def test_a_paused_step_is_the_flow_s_state_on_the_real_runner(trip, broker):
    """The runner holds a job for the person -- the budget refused the call,
    and the runner paused it with the reason a person acts on (PR-07). The
    flow names it a state of its own, with the runner's reason, and the one
    action that moves it is the resume of the runner."""
    job = support.queued(trip, flow.WRITE, revision=trip.current_revision)
    job_services.pause(trip, job.id, "The budget has no room for this model call.")
    state = flow.flow_status(trip)
    assert (state["status"], state["step"]) == (flow.PAUSED, flow.WRITE)
    assert state["paused"]["reason"] == "The budget has no room for this model call."
    answer = flow.resume_paused(trip)
    assert answer["job_id"] == str(job.id)
    assert support.fresh(job).status == "queued"


def test_the_person_s_retry_of_a_refused_output_is_never_the_runner_s_flag(trip, broker, handlers):
    """A refused output ends the job failed, and the runner's row says
    ``retryable: False`` -- its own asking stops there (E3, recorded as
    cb04bea). The person's retry is not taken from that flag: the gate is
    what the refusal said, and the retry of the runner makes a new run, so
    the asking again pays a new call. The handler of the step is this
    test's: it is registered in the place the flow's own stood."""
    from travelbook.jobs import registry as jobs_registry

    def refused_output(_job):
        raise unprocessable("invalid_contract", "The output does not satisfy the contract.")

    jobs_registry._handlers.pop(flow.REVIEW, None)
    handlers(refused_output, name=flow.REVIEW)
    job = support.queued(trip, flow.REVIEW, revision=trip.current_revision)
    assert tasks.run(str(job.pk)) == Status.FAILED
    row = support.fresh(job)
    assert (row.status, row.retryable, row.error_code) == (
        Status.FAILED,
        False,
        "invalid_contract",
    )
    answer = flow.retry_failed(trip)
    assert answer["job_id"] == str(job.id)
    assert support.fresh(job).status == Status.QUEUED


def test_a_refusal_that_says_what_the_input_was_is_not_the_person_s_to_ask_again(
    trip, broker, handlers
):
    """The one refusal no retry can cure is the one that says what the input
    was: with the input unchanged it would be refused again, so the flow
    offers nothing (409, the reason named) -- on the real runner as the
    stand-in pinned it."""
    from travelbook.jobs import registry as jobs_registry

    def refused_input(_job):
        raise unprocessable("invalid_input", "The input makes no plan.")

    jobs_registry._handlers.pop(flow.PLAN, None)
    handlers(refused_input, name=flow.PLAN)
    job = support.queued(trip, flow.PLAN, revision=trip.current_revision)
    assert tasks.run(str(job.pk)) == Status.FAILED
    assert support.fresh(job).error_code == "invalid_input"
    with pytest.raises(ApiError) as caught:
        flow.retry_failed(trip)
    assert (caught.value.status, caught.value.details.get("reason")) == (
        409,
        "nothing_to_retry",
    )
