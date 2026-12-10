"""The handler of the job that makes the plan of a trip.

A handler is what the job runner (PR-05) calls: ``handle(job)`` reads the
trip, the revision and the payload of the job, asks the model through the
completer and commits the result through the services of this module. The
runner owns the lease, the attempts, the pause and the compare-and-set of
the commit; the registration of the handler is the work of ``l5_job``
(called from the ``ready`` of the app).

One job makes one plan, and one paid call serves it on every delivery:

* a job that already stored its plan is answered from the database;
* a paid call an earlier attempt made and kept (``jobs.services.checkpoint``)
  is applied without a second call -- a worker that died between the call
  and the write never pays twice;
* the trip's revision is checked before anything is built or asked, and the
  lease is checked before the call and before the write (``_held``, on the
  ``jobs.services.lease_is_ours`` the base keeps -- a read that answers,
  and the handler that raises); what the gateway answers is kept with the
  job before it is written, so that the write is the only step that can be
  redone for free.

The snapshot of a revision is built by ``editorial.snapshot.build`` (PR-15).
The handler takes its builder as an argument: a callable
``(trip, revision) -> snapshot``. ``l5_job.register`` binds it.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any
from uuid import UUID

from django.db import connection

from travelbook.core.errors import conflict
from travelbook.editorial.assembly import INPUT_CHAR_BUDGET, build_input
from travelbook.editorial.services import apply_plan, plan_for_job, plan_result
from travelbook.editorial.snapshot import Snapshot
from travelbook.editorial.validation import SCHEMA
from travelbook.gateway.interface import Completer
from travelbook.jobs import services as jobs
from travelbook.jobs.interface import Handler, Job
from travelbook.trips import services as trips

# ``(trip, revision) -> snapshot``: what PR-15 provides for a revision.
SnapshotSource = Callable[[Any, int], Mapping]

# What a kept paid call is stored under in ``job.result`` (the checkpoint of
# the plan): the answer as the gateway accepted it, the id of the call, and
# the input it was made for.
KEPT = "plan_answer"


def _held(job: Job) -> None:
    """The fence of a paid call: it holds only when the lease is ours AND the
    trip stands in the revision the job was made for (F6) -- not the lease
    alone. 409 when either says no, before the money and not only after the
    write: the jobs services answer whether the lease is ours (the words are
    the fence's own, ``LOST_MESSAGE``), the trips service answers whether the
    revision is the one in force."""
    if not jobs.lease_is_ours(job):
        raise conflict(jobs.LOST_MESSAGE, {"job_id": str(job.id)})
    trips.revision_in_force(job.trip, expected_revision=job.revision)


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
        kept = _kept_answer(job, source)
        if kept is not None:
            # A call this job already paid for: applied, never asked again.
            _held(job)
            return _store(job, source, kept["data"], UUID(kept["model_call_id"]))
        # The lease is ours before the call; ``still_held`` is what the
        # completer runs before every attempt of the call, the repair
        # included, when it takes one.
        _held(job)
        answer = complete(
            source.prompt(),
            trip=job.trip,
            job=job,
            schema=SCHEMA,
            validate=source.problems,
            still_held=_held,
        )
        # What the call gave is kept with the job before it is written: a
        # worker that stops here is answered from the checkpoint, and a
        # redelivery asks once.
        jobs.checkpoint(
            job,
            {
                KEPT: {
                    "data": answer.data,
                    "model_call_id": str(answer.model_call_id),
                    "input_hash": source.input_hash,
                    "prompt_version": source.prompt_version,
                }
            },
        )
        # The lease once more before the write: the checkpoint would already
        # have refused a lost one, and a worker that loses the job between
        # the two stops here instead of writing over the next worker.
        _held(job)
        return _store(job, source, answer.data, answer.model_call_id)

    return handle


def _kept_answer(job: Job, source) -> Mapping[str, Any] | None:
    """What an earlier attempt of this job kept of its paid call, when it was
    made for this input under this version of the prompt. A kept answer of
    another version of the prompt, or of another input, is not kept (F4, F5):
    the version rides in the system message, not in the hash of the input,
    and a 422 for a moved input would repeat on every retry and dead-end the
    job -- the model is asked again, from the input the job has now."""
    kept = (job.result or {}).get(KEPT)
    if kept is None:
        return None
    if (
        not isinstance(kept, Mapping)
        or kept.get("input_hash") != source.input_hash
        or kept.get("prompt_version") != source.prompt_version
    ):
        return None
    return kept


def _store(job: Job, source, data: Mapping, model_call_id: UUID) -> Mapping[str, Any]:
    """The write of the plan: one transaction of the service, the revision
    checked again under the lock."""
    plan = apply_plan(
        job.trip,
        data,
        source=source,
        model_call_id=model_call_id,
        expected_revision=job.revision,
        job_id=job.id,
    )
    return plan_result(plan)


__all__ = ["KEPT", "SnapshotSource", "plan_handler"]
