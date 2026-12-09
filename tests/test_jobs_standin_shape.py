"""The stand-in of the jobs mirrors the runner of main where the lane
depends on it (T7, the rebase of PR-18).

This checkout holds only the interface of PR-05 (``travelbook/jobs/
interface.py``); the runner itself is main's, and nothing of ``storybook/``
may be imported here. The three tests the round owed -- the shape of the
services, the runner's flow with its automatic retry, and the race of a job
with the revision -- are held against the stand-in, pinned to main's
behaviour by literals read from ``travelbook/jobs/services.py`` and
``travelbook/jobs/runner.py`` on ``main``. They land against the real runner
in CI when the lane meets it.
"""

from __future__ import annotations

import uuid

import pytest
from django.contrib.auth import get_user_model

from tests import jobs_standin as stands
from travelbook.core import errors
from travelbook.trips.models import Revision, Trip

FAILED_CODE = "provider_error"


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
def test_the_standin_mirrors_main_where_the_lane_depends_on_it(trip, stranger):
    """The report of ``progress`` is ordered as main's is -- running by
    ``started_at`` and id, failed by newest ``finished_at`` with rows that
    ended together in the order of their ids (main's ``-finished_at, pk``) --
    and ``retry`` refuses the way main refuses: another trip's job, or no job
    at all, is 404; a paused one is 409 (it is resumed); one of a revision
    the trip left is 409. ``revision_advanced`` stales what still waits --
    queued, paused, a failure that waited to be asked again -- and leaves a
    running job alone: it ends stale by the fence of the runner."""
    queue = stands.Queue()

    def ok(job):
        return {}

    def down(job):
        raise a_failure()

    queue.register("l5_plan", ok)
    queue.register("l5_write", down)
    first, _ = queue.enqueue(trip, operation="l5_write", payload={"unit": "u01"}, revision=1)
    second, _ = queue.enqueue(trip, operation="l5_write", payload={"unit": "u02"}, revision=1)
    queue.run(first)
    queue.run(second)  # attempt 1 of the failing handler
    # The moments are the test's, not the clock's: the second ended later.
    first.finished_at = "2026-12-09T10:00:00.000000Z"
    second.finished_at = "2026-12-09T10:00:01.000000Z"
    report = queue.progress(trip)
    assert [row["id"] for row in report["failed"]] == [str(second.id), str(first.id)]
    assert report["counts"]["failed"] == 2 and report["failed"][0]["retryable"] is True

    # Rows that ended together keep the order of their ids (main's ``pk``).
    second.finished_at = first.finished_at
    again = queue.progress(trip)
    assert [row["id"] for row in again["failed"]] == [str(first.id), str(second.id)]

    # No job at all is 404, and so is a job of another trip (main's ``_locked``).
    other = trips_of(stranger)
    with pytest.raises(errors.ApiError) as caught:
        queue.retry(trip, uuid.uuid4())
    assert (caught.value.status, caught.value.code) == (404, "not_found")
    with pytest.raises(errors.ApiError) as caught:
        queue.retry(other, first.id)
    assert caught.value.status == 404

    # ``revision_advanced`` leaves the running row alone; the waiting failure
    # and a queued job of the older revision go stale.
    third, _ = queue.enqueue(trip, operation="l5_plan", revision=1)
    first.status = stands.RUNNING  # a job that runs while the revision moves
    queue.revision_advanced(trip, 2)
    assert first.status == stands.RUNNING
    assert {job.status for job in (second, third)} == {stands.STALE}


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
