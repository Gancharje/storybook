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

import pytest

from tests import test_jobs_support as support
from travelbook.editorial import flow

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
