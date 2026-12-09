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
from travelbook.core.errors import ApiError
from travelbook.editorial import flow
from travelbook.jobs import registry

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
