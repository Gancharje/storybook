"""The handler of the job that makes the plan of a trip.

A handler is what the job runner (PR-05) calls: ``handle(job)`` reads the
trip, the revision and the payload of the job, asks the model through the
completer and commits the result through the services of this module. The
runner owns the lease, the attempts, the pause and the compare-and-set of
the commit; the registration of the handler is made where the registry of
the jobs exists.

The snapshot of a revision is built by ``knowledge.snapshots.build``
(PR-15). It does not exist yet, so the handler takes its builder as an
argument: a callable ``(trip, revision) -> snapshot``. Until the runner
exists a test calls the handler with a stand-in job.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from django.db import connection

from travelbook.editorial.assembly import INPUT_CHAR_BUDGET, build_input
from travelbook.editorial.services import make_plan, plan_for_job, plan_result
from travelbook.editorial.snapshot import Snapshot
from travelbook.gateway.interface import Completer
from travelbook.jobs.interface import Handler, Job
from travelbook.trips import services as trips

# ``(trip, revision) -> snapshot``: what PR-15 provides for a revision.
SnapshotSource = Callable[[Any, int], Mapping]


def plan_handler(
    complete: Completer, build_snapshot: SnapshotSource, *, input_budget: int = INPUT_CHAR_BUDGET
) -> Handler:
    """The handler of the plan job for one way of asking the model and one
    way of reading the snapshot of a revision.

    ``complete`` is the gateway's in production and a stand-in in a test.
    ``build_snapshot`` supplies the input; a snapshot no plan can be made
    from raises 422 ``invalid_input`` before anything is asked of the model.
    """

    def handle(job: Job) -> Mapping[str, Any]:
        if connection.in_atomic_block:
            # The runner (PR-05) holds no transaction around a handler: a
            # paid call inside one would hold the row of the trip across the
            # call, and a failure would roll back what was paid for.
            raise RuntimeError("A handler of the plan runs outside a transaction.")
        # One job, one plan: a job that already made its plan is answered from
        # the database -- no snapshot is built, no call is paid.
        earlier = plan_for_job(job.id)
        if earlier is not None:
            return plan_result(earlier)
        # Check first, pay second: a trip that moved on, or was deleted since
        # the job was made, is refused before the snapshot is read and before
        # anything is asked of the model. The service keeps the authoritative
        # check inside its own transaction, under the row lock.
        trips.revision_in_force(job.trip, expected_revision=job.revision)
        # The snapshot is stamped with what it was built for, so that the
        # service can refuse one made for another trip or revision.
        view = Snapshot(
            build_snapshot(job.trip, job.revision),
            trip_id=job.trip.pk,
            revision=job.revision,
        )
        source = build_input(view, budget=input_budget)
        plan = make_plan(job.trip, source, complete, job=job, expected_revision=job.revision)
        return plan_result(plan)

    return handle


__all__ = ["SnapshotSource", "plan_handler"]
