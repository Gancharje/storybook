"""The locks of the jobs, in one order: the trip's row, then the job's row.

``jobs`` imports nothing of ``trips`` (docs/architecture-review.md, section 2),
and still needs the trip's row locked and its revision: both are reached
through ``Job.trip``. A query on jobs joined with trips locks the trip's row
alone (``select_for_update(of=("trip",))``) and reads the two columns the
jobs need — the revision in force and whether the trip is active.

Every transaction of this package that locks a job row locks the trip's row
first, which is the order ``trips.services`` keeps when it advances a revision
and marks the jobs of older revisions. Two transactions that keep one order
cannot wait for each other forever.

There is one job row to lock the trip's row through only when the trip has a
job: ``trip_of`` answers None for a trip without any (``services.enqueue``
says what it does then).
"""

from __future__ import annotations

from django.db.models import QuerySet

from travelbook.jobs.models import Job

# What a lock or a read of the trip's row answers: its revision in force and
# whether it is active. None when the trip has no job to be reached through.
TripState = tuple[int, bool] | None


def _state(jobs: QuerySet) -> TripState:
    row = jobs.values_list("trip__current_revision", "trip__active").first()
    return (row[0], row[1]) if row is not None else None


def trip_of_job(job_id) -> TripState:
    """Lock the row of the trip of the job ``job_id`` — until the transaction
    ends — and answer its state. None when there is no such job.

    Call it inside a transaction, before the job's row is locked.
    """
    return _state(Job.objects.filter(pk=job_id).select_for_update(of=("trip",)))


def trip_of(trip_id) -> TripState:
    """Lock the row of the trip ``trip_id``, reached through any one of its
    jobs, and answer its state. None — and nothing locked — when the trip has
    no job."""
    return _state(Job.objects.filter(trip_id=trip_id).select_for_update(of=("trip",)))


def read_trip(trip_id) -> TripState:
    """The state of the trip ``trip_id`` as it is now, without any lock."""
    return _state(Job.objects.filter(trip_id=trip_id))


def job_of(trip_id, job_id) -> Job | None:
    """The job ``job_id`` of the trip ``trip_id`` with its row locked until the
    transaction ends; None when it is not a job of that trip.

    The trip's row is locked first (``trip_of_job``).
    """
    return Job.objects.select_for_update().filter(pk=job_id, trip_id=trip_id).first()
