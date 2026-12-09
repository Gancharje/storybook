"""The handler of the job that writes the units of a plan.

A handler is what the job runner (PR-05) calls: ``handle(job)`` reads the
plan in force for the revision of the job, asks the model for one unit after
the other, in the order of the plan, and stores each through the services of
this module. The runner owns the lease, the attempts, the pause and the
compare-and-set of the commit. Nothing registers the handler yet: no
operation of the registry carries it, so a job of the writing cannot be
queued -- the registration, under ``l5_write``'s operation and payload, is
PR-18's item.

One call writes one unit (``writing``). The payload of the job may name one
unit (``unit_ref``) to write; without it every unit that has a text is
written, up to the cap the ``WRITE_UNITS_PER_JOB`` setting puts on one job --
a plan over the cap is refused before the first call, and is written one
unit or one range of units per job. A unit already written from the very
same input is not asked again: a job delivered again, or retried after a
later unit failed, asks only for what is missing.

The single repair of an invalid output is the completer's: the validator it
is given is the one of the writing. This module asks nothing twice on its
own.

The snapshot of a revision is built by ``knowledge.snapshots.build``
(PR-15). It does not exist yet, so the handler takes its builder as an
argument: a callable ``(trip, revision) -> snapshot``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from django.conf import settings
from django.db import connection

from travelbook.core.errors import conflict, unprocessable
from travelbook.editorial.handlers import SnapshotSource
from travelbook.editorial.manuscript import (
    PLANNED,
    PROTECTED_MESSAGE,
    brief_of,
    manuscript_result,
    manuscripts_in_force,
    uncited_protected,
    with_blocks,
    write_unit,
    written_before,
)
from travelbook.editorial.refs import unit_ref
from travelbook.editorial.services import current_plan, ordered_units, plan_in_force
from travelbook.editorial.snapshot import Snapshot
from travelbook.editorial.writing import CITED_KINDS, INPUT_CHAR_BUDGET, build_write_input
from travelbook.gateway.interface import Completer
from travelbook.jobs.interface import Handler, Job
from travelbook.trips import services as trips

NO_PLAN = "The trip has no literary plan to write from."
NO_UNIT = "The job names no unit of the plan in force that has a text to write."
PROTECTED_LOST = "A source the user protected can be cited by no unit this job writes."
# The cap is a setting (``WRITE_UNITS_PER_JOB``), validated at start-up with
# the neighbouring limits. Its default here is the configured default.
UNITS_PER_JOB = 40
UNITS_MESSAGE = (
    "One job writes a bounded number of units of the plan; a plan with more"
    " units that have a text is written one unit, or one range of units, per"
    " job."
)


def write_handler(
    complete: Completer, build_snapshot: SnapshotSource, *, budget: int = INPUT_CHAR_BUDGET
) -> Handler:
    """The handler of the writing job for one way of asking the model and one
    way of reading the snapshot of a revision.

    ``complete`` is the gateway's in production and a stand-in in a test.
    A trip that was deleted, or that has moved to another revision since the
    job was made, gets 409 ``conflict`` before anything is asked of the model
    -- the trip is checked first, so that nothing is paid for a job that
    cannot be stored, and checked again before every unit is paid for: a trip
    that moves, or a plan that is replaced while the earlier units are being
    written, stops the job before the next call. Every unit the job writes is
    made to prove, before the first paid call, that an input can be built for
    it at all: a unit whose turn comes late and that makes no input fails the
    job before anything is paid for it. So does a source the user protected
    that no unit of the job may cite: the protection could not be kept,
    whatever the model wrote. A trip without a plan for the revision of the
    job gets 422 ``invalid_input`` before anything is asked of the model.
    When the whole plan was written and a source the user protected is cited
    by no text, the job fails with 422 ``missing_protected``: what was
    written stays stored, and the omission is not silent.
    """

    def handle(job: Job) -> Mapping[str, Any]:
        if connection.in_atomic_block:
            # The runner (PR-05) holds no transaction around a handler: a
            # paid call inside one would hold the row of the trip across the
            # call, and a failure would roll back what was paid for.
            raise RuntimeError("A handler of the writing runs outside a transaction.")
        # Check first, pay second: the trip in force is read first, as the
        # plan handler reads it, so that a trip that was deleted, removed or
        # moved since the job was made is 409 ``conflict`` before the plan is
        # read and before anything is asked of the model. The plan in force
        # is read after it, without a lock of its own, for the revision of
        # the job.
        trips.revision_in_force(job.trip, expected_revision=job.revision)
        plan = current_plan(job.trip, revision=job.revision)
        if plan is None:
            raise unprocessable("invalid_input", NO_PLAN, {"revision": job.revision})
        # The snapshot is stamped with what it was built for, as the plan
        # handler stamps its: the store refuses a view built for another trip
        # or revision.
        snapshot = Snapshot(
            build_snapshot(job.trip, job.revision),
            trip_id=job.trip.pk,
            revision=job.revision,
        )
        units = ordered_units(plan)
        wanted = [unit for unit in units if unit.texts.all()]
        named = job.payload.get("unit_ref") if isinstance(job.payload, Mapping) else None
        if named is not None:
            wanted = [unit for unit in wanted if str(unit_ref(unit)) == named]
            if not wanted:
                raise unprocessable("invalid_input", NO_UNIT, {"unit_ref": named})
        # Check first, pay second: a plan over the cap is written as several
        # jobs, never as one boundless delivery.
        cap = getattr(settings, "WRITE_UNITS_PER_JOB", UNITS_PER_JOB)
        if len(wanted) > cap:
            raise unprocessable("invalid_input", UNITS_MESSAGE, {"units": len(wanted), "cap": cap})
        in_force = manuscripts_in_force(plan)
        # The pre-flight: every unit is made to build its input once, dry --
        # with nothing written before it and the hash ignored, since only the
        # writability is checked here. What cannot make an input fails the
        # job here, before the first call is paid for.
        may_cite: set = set()
        for unit in wanted:
            source = build_write_input(
                brief_of(plan, unit, units=units, written_before=()),
                snapshot,
                budget=budget,
            )
            may_cite |= source.citable
        if named is None:
            # The plan's own check of a protected source, repeated here on the
            # snapshot of this job: a source the user protected that no unit
            # of this job may cite would be lost whatever the model writes.
            # Refused before anything is paid for. When the units may cite it
            # and none did, the job fails ``missing_protected`` after the
            # book is written.
            lost = sorted(
                str(ref)
                for ref in snapshot.protected
                if ref.kind in CITED_KINDS and ref not in may_cite
            )
            if lost:
                raise unprocessable("invalid_input", PROTECTED_LOST, {"not_citable": lost})
        for unit in wanted:
            source = build_write_input(
                brief_of(
                    plan, unit, units=units, written_before=written_before(units, unit, in_force)
                ),
                snapshot,
                budget=budget,
            )
            stored = in_force.get(unit.pk)
            if stored is not None and (stored.input_hash, stored.prompt_version) == (
                source.input_hash,
                source.prompt_version,
            ):
                continue  # written from this very input already
            # Check first, pay second, again for this unit: the trip must
            # still be in the revision of the job, and the plan in force must
            # still be this plan. A trip that moved, or a plan that was
            # replaced while the earlier units were being written, stops the
            # job before the next call is paid for. (``apply_write`` checks
            # the same again at the store; this one keeps the call from being
            # made at all.)
            trips.revision_in_force(job.trip, expected_revision=job.revision)
            if not plan_in_force(plan, revision=job.revision):
                raise conflict(PLANNED, {"plan_id": str(plan.id)})
            in_force[unit.pk] = with_blocks(
                write_unit(job.trip, source, complete, job=job, expected_revision=job.revision)
            )
        if named is None:
            missing = uncited_protected(plan, snapshot, in_force=in_force)
            if missing:
                raise unprocessable(
                    "missing_protected",
                    PROTECTED_MESSAGE,
                    {"missing": [str(ref) for ref in missing]},
                )
        return manuscript_result(plan, wanted, in_force)

    return handle


__all__ = [
    "NO_PLAN",
    "NO_UNIT",
    "PROTECTED_LOST",
    "UNITS_MESSAGE",
    "UNITS_PER_JOB",
    "write_handler",
]
