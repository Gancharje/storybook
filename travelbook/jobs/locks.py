"""The locks of the jobs, in one order: the trip's row, then the job's row.

``jobs`` imports nothing of ``trips`` (docs/architecture-review.md, section 2),
and still needs the trip's row locked and its revision: both are reached
through ``Job.trip``. A query on jobs joined with trips locks the trip's row
alone — one statement, ``FOR UPDATE OF`` the table behind ``trip`` — and reads
the two columns the jobs need: the revision in force (``job.trip
.current_revision``) and whether the trip is active (``job.trip.active``).

Every transaction of this package that locks a job row locks the trip's row
first, which is the order ``trips.services`` keeps when it advances a revision
and marks the jobs of older revisions. Two transactions that keep one order
cannot wait for each other forever.

There is a job row to lock the trip's row through only when the trip has a
job: ``trip_of`` answers None for a trip without any (``services.enqueue``
says what it does then).
"""

from __future__ import annotations

from django.db.models import QuerySet

from travelbook.jobs.models import Job

# What a lock or a read of the trip's row answers: its revision in force and
# whether it is active. None when there is no job to reach the trip through.
TripState = tuple[int, bool] | None

# The two columns of the trip that the jobs read, and no other.
TRIP_STATE = ("trip__current_revision", "trip__active")


def _locked(jobs: QuerySet) -> TripState:
    """The state of the trip reached through the first of ``jobs``, its row
    locked until the transaction ends; None when there is none.

    The trip's columns are selected through the join, so the statement is one
    and the lock is on the trip's row alone: no job row is locked here. Call
    it inside a transaction.
    """
    job = jobs.select_for_update(of=("trip",)).select_related("trip").only(*TRIP_STATE).first()
    return state_of(job)


def state_of(job: Job | None) -> TripState:
    """The state of the trip of a job that has its trip loaded."""
    return None if job is None else (job.trip.current_revision, job.trip.active)


def trip_of_job(trip_id, job_id) -> TripState:
    """Lock the row of the trip ``trip_id`` reached through the job ``job_id``
    of that trip, and answer the trip's state. None when ``job_id`` is no job
    of that trip — and then nothing is locked.

    Only the trip named is reached, through the job as one of its own: a
    request that names the job of another trip locks nobody's row on its way
    to a 404. Before, the trip of whoever owned the job was locked first.

    Call it inside a transaction, before the job's row is locked.
    """
    return _locked(Job.objects.filter(pk=job_id, trip_id=trip_id))


def trip_of(trip_id) -> TripState:
    """Lock the row of the trip ``trip_id``, reached through any one of its
    jobs, and answer its state. None — and nothing locked — when the trip has
    no job."""
    return _locked(Job.objects.filter(trip_id=trip_id))


def read_trip(trip_id) -> TripState:
    """The state of the trip ``trip_id`` as it is now, without any lock."""
    row = Job.objects.filter(trip_id=trip_id).values_list(*TRIP_STATE).first()
    return (row[0], row[1]) if row is not None else None


def job_of(trip_id, job_id) -> Job | None:
    """The job ``job_id`` of the trip ``trip_id`` with its row locked until the
    transaction ends; None when it is not a job of that trip.

    The trip's row is locked first (``trip_of_job``).
    """
    return Job.objects.select_for_update().filter(pk=job_id, trip_id=trip_id).first()
