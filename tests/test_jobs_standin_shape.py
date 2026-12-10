"""The stand-in of the jobs mirrors the runner of PR-05 where the lane
depends on it (T7, the rebase of PR-18) -- and, the runner being on this
base now, the shape of the services is held against BOTH: the stand-in and
the real ``travelbook.jobs`` services, with the five assertions of the
review. The runner's own flow with its automatic retry, and the race of a
job with the revision, stay pinned on the stand-in: the first is the ground
of PR-05's own tests, and the race against the real runner is the flow's
(``tests/test_editorial_real_runner.py``).
"""

from __future__ import annotations

import typing
import uuid

import pytest
from django.contrib.auth import get_user_model

from tests import jobs_standin as stands
from tests import test_jobs_support as support
from travelbook.core import errors
from travelbook.jobs import services as job_services
from travelbook.jobs import tasks
from travelbook.jobs.models import Job, Status
from travelbook.trips.models import Revision, Trip

# The fixtures of the jobs tests (``tests/test_jobs_support``), found by pytest
# in the namespace of this module.
broker, handlers = support.broker, support.handlers

FAILED_CODE = "provider_error"

THE_SEVEN = {"queued", "running", "succeeded", "failed", "paused", "canceled", "stale"}


class TheStandIn:
    """The stand-in queue, asked with one surface."""

    def __init__(self):
        self.inner = stands.Queue()

    def register(self, operation, handler):
        self.inner.register(operation, handler)

    def made(self, trip, operation, *, revision=None, payload=None):
        return self.inner.enqueue(trip, operation=operation, payload=payload, revision=revision)

    def run(self, job):
        self.inner.run(job)
        return job.status

    def fresh(self, job):
        return job

    def progress(self, trip):
        return self.inner.progress(trip)

    def jobs_of(self, trip):
        return self.inner.jobs_of(trip)

    def retry(self, trip, job):
        return self.inner.retry(trip, getattr(job, "id", job))

    def pause(self, trip, job, reason="held"):
        job.status, job.reason = stands.PAUSED, reason
        return job

    def resume(self, trip, job):
        return self.inner.resume(trip, job.id)

    def end(self, job, when):
        job.finished_at = when

    def made_at(self, job, when):
        job.created_at = when

    def tied(self, first, second):
        """The order rows that ended together keep: the making order, as
        main's ``pk`` is (the stand-in carries the sequence beside it)."""
        return [str(first.id), str(second.id)]

    def revise(self, trip, number):
        self.inner.revision_advanced(trip, number)

    statuses = stands.STATUSES


class TheRunner:
    """The real services of PR-05, asked with the same surface: the rows of
    the database, the registry of the process, and the runner's own
    ``tasks.run``."""

    def register(self, operation, handler):
        from travelbook.jobs import registry as module

        module.register(operation, handler)

    def made(self, trip, operation, *, revision=None, payload=None):
        return job_services.enqueue(trip, operation=operation, payload=payload, revision=revision)

    def run(self, job):
        tasks.run(str(job.id))
        return self.fresh(job).status

    def fresh(self, job):
        return Job.objects.get(pk=job.pk)

    def progress(self, trip):
        return job_services.progress(trip)

    def jobs_of(self, trip):
        return job_services.jobs_of(trip)

    def retry(self, trip, job):
        return job_services.retry(trip, str(getattr(job, "pk", job)))

    def pause(self, trip, job, reason="held"):
        return job_services.pause(trip, str(job.pk), reason)

    def resume(self, trip, job):
        return job_services.resume(trip, str(job.pk))

    def end(self, job, when):
        Job.objects.filter(pk=job.pk).update(finished_at=when)

    def made_at(self, job, when):
        Job.objects.filter(pk=job.pk).update(created_at=when)

    def tied(self, first, second):
        """The order rows that ended together keep: this base's ``pk`` is a
        uuid, and the SQL keeps its own order; on main the ``pk`` is the
        order of the making, which the stand-in mirrors."""
        return sorted([str(first.id), str(second.id)])

    def revise(self, trip, number):
        job_services.revision_advanced(trip, number)

    statuses: typing.ClassVar[list[str]] = list(Status.values)


@pytest.fixture(params=["stand-in", "runner"])
def both(request, db):
    """The same five assertions of the review, against the stand-in and
    against the real services of PR-05."""
    if request.param == "stand-in":
        return TheStandIn()
    return TheRunner()


@pytest.fixture
def queue(db):
    """A bare queue with no handlers of its own: a test registers what it
    runs."""
    return stands.Queue()


@pytest.fixture
def stranger(db):
    """A second person, for a trip of another owner."""
    return get_user_model().objects.create_user("stranger", password="trial-not-a-secret")


def next_revision(trip) -> int:
    """Move a trip to its next revision, as the services will."""
    number = trip.current_revision + 1
    Revision.objects.create(trip=trip, number=number, reason=Revision.Reason.CREATED, limits={})
    Trip.objects.filter(pk=trip.pk).update(current_revision=number)
    trip.refresh_from_db(fields=["current_revision"])
    return number


def a_failure(message="The provider did not answer.") -> errors.ApiError:
    """A failure the runner asks again on its own: not a refusal of the
    contract (422) and not a stale writer (409)."""
    return errors.ApiError(FAILED_CODE, message, 503, retryable=True)


def a_refusal() -> errors.ApiError:
    """A refused output: asking again would give the same answer."""
    return errors.ApiError("invalid_contract", "The output does not satisfy the contract.", 422)


# --- The shape of the services ----------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_the_shape_of_the_services_is_one_shape(both, trip, stranger, broker, handlers):
    """The five assertions of the review (E4), against the stand-in and the
    real services of PR-05 alike: ``progress`` answers its four keys and
    nothing more; the jobs are newest first, and rows that ended together
    keep the order they were made in (the ``pk``); a stale job holds its
    key, and its retry is accepted while its revision is in force; the
    paused state is kept for the person -- the retry refuses it, the resume
    of the runner moves it; and the names of the statuses are the seven of
    the runner."""
    both.register("shape_ok", lambda _job: {"done": True})
    both.register("shape_down", lambda _job: (_ for _ in ()).throw(a_failure()))

    # The names of the statuses (E4): the seven the runner spells.
    assert set(both.statuses) == THE_SEVEN

    first, _ = both.made(trip, "shape_down", revision=1, payload={"unit": "u01"})
    second, _ = both.made(trip, "shape_down", revision=1, payload={"unit": "u02"})
    # The moments are the test's, not the clock's: the second was made later.
    both.made_at(first, "2026-12-09T10:00:00.000000Z")
    both.made_at(second, "2026-12-09T10:00:01.000000Z")
    assert both.run(first) == "failed"
    assert both.run(second) == "failed"
    # The moments are the test's, not the clock's: the second ended later.
    both.end(first, "2026-12-09T10:00:00.000000Z")
    both.end(second, "2026-12-09T10:00:01.000000Z")
    report = both.progress(trip)
    # The shape of the report (E4): the four keys of the runner, no payload,
    # no result, nothing else.
    assert set(report) == {"revision", "counts", "running", "failed", "latest"}
    assert report["counts"]["failed"] == 2 and report["failed"][0]["retryable"] is True
    # Newest first (E4).
    assert [row["id"] for row in report["failed"]] == [str(second.id), str(first.id)]
    assert [row["id"] for row in both.jobs_of(trip)][:2] == [str(second.id), str(first.id)]
    # Rows that ended together keep the order of their ``pk``: the making
    # order where the pk is one (main's, mirrored by the stand-in's
    # sequence), the pk's own where it is a uuid (this base).
    both.end(first, "2026-12-09T10:00:01.000000Z")
    again = both.progress(trip)
    assert [row["id"] for row in again["failed"]] == both.tied(first, second)

    # A stale job holds its key (E4/E1): the enqueue answers it as it is,
    # and the retry accepts a stale writer of the revision in force.
    both.register(
        "shape_stale",
        lambda _job: (_ for _ in ()).throw(
            errors.conflict("what it made cannot be written"),
        ),
    )
    third, made = both.made(trip, "shape_stale", revision=1)
    assert made is True
    assert both.run(third) == "stale"
    once_more, made = both.made(trip, "shape_stale", revision=1)
    assert (once_more.id, made) == (third.id, False)
    retried = both.retry(trip, third)
    assert retried.status == "queued"

    # The paused state (E4): the runner keeps the job for the person; the
    # retry refuses it (it is resumed); the resume queues it again.
    fourth, _ = both.made(trip, "shape_ok", revision=1)
    both.pause(trip, fourth, "The budget has no room for this model call.")
    assert both.progress(trip)["counts"]["paused"] == 1
    with pytest.raises(errors.ApiError) as caught:
        both.retry(trip, fourth)
    assert caught.value.status == 409
    assert both.resume(trip, fourth).status == "queued"

    # No job at all is 404, and so is a job of another trip (main's ``_locked``).
    other = trips_of(stranger)
    with pytest.raises(errors.ApiError) as caught:
        both.retry(trip, uuid.uuid4())
    assert (caught.value.status, caught.value.code) == (404, "not_found")
    with pytest.raises(errors.ApiError) as caught:
        both.retry(other, first)
    assert caught.value.status == 404

    # The revision moves: what still waits for the older revision goes
    # stale -- a failure that waited and a queued one alike.
    left_behind, _ = both.made(trip, "shape_ok", revision=1)
    next_revision(trip)
    both.revise(trip, trip.current_revision)
    assert both.fresh(first).status == "stale"
    assert both.fresh(left_behind).status == "stale"


def trips_of(owner):
    """A trip of ``owner``, in its first revision."""
    from travelbook.trips import services

    return services.create_trip(owner, language="ru", consent=True)


# --- The runner's flow: the automatic retry -----------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_the_runner_asks_a_retryable_failure_again_on_its_own(trip):
    """A failure that is not a refusal costs one attempt and is asked again
    by the runner itself (main's runner: ``retry_after`` and a new attempt)
    while the attempts last; a refused output is not asked again on its own
    -- it is the person's to retry -- and ends the job with what it said."""
    queue = stands.Queue()
    answers = iter(["once", "twice"])

    def flaky(job):
        if attempt := next(answers, None):
            raise a_failure(attempt)
        return {"done": True}

    queue.register("l5_plan", flaky)
    job, _ = queue.enqueue(trip, operation="l5_plan", revision=1)
    ran = queue.drain()
    assert (job.status, job.result, job.attempts) == (stands.SUCCEEDED, {"done": True}, 3)
    assert ran == 3  # the two failures were asked again on the runner's own

    # A refused output is the person's: the runner stops at it.
    def refusing(job):
        raise a_refusal()

    queue.register("l5_write", refusing)
    refused, _ = queue.enqueue(trip, operation="l5_write", revision=1)
    ran = queue.drain()
    assert (refused.status, refused.attempts, refused.retryable) == (stands.FAILED, 1, False)
    assert ran == 1 and queue.drain() == 0  # it is not asked again on its own
    queue.retry(trip, refused.id)  # the person asks it once more
    assert refused.status == stands.QUEUED and refused.attempts == 1


# --- The paused state and the resume ------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_the_resume_of_the_standin_mirrors_main(trip, stranger):
    """``resume`` queues the paused job again and clears what the pause kept;
    a job that is not paused is 409 (it is resumed, nothing else); a job of
    another trip, or no job at all, is 404 (main's ``_locked``); the retry
    refuses a paused one."""
    queue = stands.Queue()
    left, _ = queue.enqueue(trip, operation="l5_plan", revision=1)
    left.status = stands.PAUSED
    next_revision(trip)  # the older revision's held job is stale from now on
    held, _ = queue.enqueue(trip, operation="l5_write", revision=trip.current_revision)
    held.status = stands.PAUSED
    waiting, _ = queue.enqueue(trip, operation="l5_review", revision=trip.current_revision)

    # Nothing but a paused job resumes.
    with pytest.raises(errors.ApiError) as caught:
        queue.resume(trip, waiting.id)
    assert caught.value.status == 409
    with pytest.raises(errors.ApiError) as caught:
        queue.resume(trip, left.id)  # stale, by the revision that moved on
    assert caught.value.status == 409
    # A job of another trip, or no job at all, is 404.
    other = trips_of(stranger)
    with pytest.raises(errors.ApiError) as caught:
        queue.resume(trip, uuid.uuid4())
    assert (caught.value.status, caught.value.code) == (404, "not_found")
    with pytest.raises(errors.ApiError) as caught:
        queue.resume(other, held.id)
    assert caught.value.status == 404
    # The retry refuses a paused one (it is resumed).
    with pytest.raises(errors.ApiError) as caught:
        queue.retry(trip, held.id)
    assert caught.value.status == 409
    # The held one comes back queued, with nothing the pause kept.
    queue.resume(trip, held.id)
    assert (held.status, held.retryable, held.error, held.error_code) == (
        stands.QUEUED,
        False,
        None,
        "",
    )


# --- The race: the revision moves under a running job -------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_a_job_that_runs_when_the_revision_moves_ends_stale_by_the_fence(trip):
    """``revision_advanced`` does not touch a running job; the fence of the
    runner -- the trip read again at the end of the attempt -- ends it stale
    and keeps nothing, whatever the handler answered."""
    queue = stands.Queue()

    # The move before the run: what is queued for the older revision is stale.
    job, _ = queue.enqueue(trip, operation="l5_write", revision=1)
    assert job.status == stands.QUEUED
    next_revision(trip)
    queue.revision_advanced(trip, trip.current_revision)
    assert job.status == stands.STALE

    moved = {"moved": False}

    def handler(job):
        moved["moved"] = True
        queue.revision_advanced(job.trip, next_revision(job.trip))
        assert job.status == stands.RUNNING  # the running row is not touched
        return {"paid": True}

    queue.register("l5_write", handler)
    job2, _ = queue.enqueue(trip, operation="l5_write", revision=trip.current_revision)
    queue.run(job2)
    assert moved["moved"] is True
    assert (job2.status, job2.result) == (stands.STALE, None)
