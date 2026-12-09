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
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model

from tests import handoff, jobs_standin
from tests import test_editorial_flow as flow_tests
from tests import test_editorial_written as written
from tests import test_jobs_support as support
from tests.test_editorial_review import CLEAN, issue, review
from travelbook.core.errors import ApiError, unprocessable
from travelbook.editorial import flow, services
from travelbook.editorial.models import Approval, Review
from travelbook.editorial.refs import unit_ref
from travelbook.jobs import registry, tasks
from travelbook.jobs import services as job_services
from travelbook.jobs.models import Job, Status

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


# --- The flow on the runner ---------------------------------------------------------------------


def _planned(world, trip, handlers, model):
    """The plan made on the runner: the three handlers of the flow
    registered under their own operations, the plan job run, and the two
    write jobs it queued answered -- fed, and ready to be run, in the order
    of the plan. What comes back is the material, the names of the units and
    the rows of the writes."""
    from travelbook.jobs import registry as jobs_registry

    material = flow_tests.Material(world, trip)
    build = lambda *_: material.snapshot  # noqa: E731 - the builder of PR-15, as a stand-in
    # The operations are the app's own; this test runs its instances of the
    # same handlers in their place (the fixture restores what stood).
    for operation in flow.OPERATIONS:
        jobs_registry._handlers.pop(operation, None)
    handlers(flow.plan_flow_handler(model, build), name=flow.PLAN)
    handlers(flow.unit_flow_handler(model, build), name=flow.WRITE)
    handlers(flow.review_flow_handler(model, build), name=flow.REVIEW)
    model.feed("l5_plan", "global", material.plan)
    planned = support.queued(trip, flow.PLAN, revision=trip.current_revision)
    assert tasks.run(str(planned.id)) == Status.SUCCEEDED
    units = services.ordered_units(services.current_plan(trip))
    names = {f"unit:u{index + 1:02d}": str(unit_ref(unit)) for index, unit in enumerate(units)}
    writes = [Job.objects.get(pk=job_id) for job_id in support.fresh(planned).result["writes"]]
    for write, output in zip(writes, [written.the_first(), written.the_second()], strict=True):
        ref = write.payload["unit_ref"]
        local = next(local for local, value in names.items() if value == ref)
        model.feed("l5_write", ref, handoff.substitute(output, {local: ref}))
    return material, names, writes


def test_the_flow_from_the_plan_to_the_approval_runs_on_the_runner(world, trip, broker, handlers):
    """T7's owed flow test: the plan, both writes and the review each run on
    the runner of PR-05 (``tasks.run``), under the operations the app
    registers, with the model a scripted stand-in. One paid call per step,
    the text ready, and the owner approves it."""
    model = jobs_standin.Scripted()
    _material, names, writes = _planned(world, trip, handlers, model)
    for write in writes:
        assert tasks.run(str(write.id)) == Status.SUCCEEDED
    (review_job,) = Job.objects.filter(trip_id=trip.pk, operation=flow.REVIEW, status=Status.QUEUED)
    model.feed("l5_review", "global", handoff.substitute(CLEAN, names))
    assert tasks.run(str(review_job.id)) == Status.SUCCEEDED
    assert model.asked == [
        ("l5_plan", "global"),
        ("l5_write", writes[0].payload["unit_ref"]),
        ("l5_write", writes[1].payload["unit_ref"]),
        ("l5_review", "global"),
    ]
    assert Review.objects.count() == 1
    owner = get_user_model().objects.get(pk=trip.owner_id)
    services.approve(trip, user=owner, idempotency_key=str(uuid4()))
    assert Approval.objects.count() == 1
    state = services.manuscript_state(trip)
    assert (state["status"], state["ready"]) == ("approved", True)


def test_two_overlapping_first_writes_still_ask_for_the_review_on_the_runner(
    world, trip, broker, handlers
):
    """The race of T1 on the runner: the worker of the second unit decides
    the round's end on the rows as they stand after its own write -- the
    first unit's write landed while it was with the model -- and the review
    is asked for exactly once."""
    model = jobs_standin.Scripted()
    _material, names, writes = _planned(world, trip, handlers, model)
    first, second = writes

    def the_other_worker_finishes(_prompt, _job):
        model.on_call = None  # the interleaved ask does not re-enter
        assert tasks.run(str(first.id)) == Status.SUCCEEDED

    model.on_call = the_other_worker_finishes
    assert tasks.run(str(second.id)) == Status.SUCCEEDED
    model.on_call = None
    (review_job,) = Job.objects.filter(trip_id=trip.pk, operation=flow.REVIEW, status=Status.QUEUED)
    model.feed("l5_review", "global", handoff.substitute(CLEAN, names))
    assert tasks.run(str(review_job.id)) == Status.SUCCEEDED
    assert [row for row in model.asked if row[0] == "l5_review"] == [("l5_review", "global")]
    state = services.manuscript_state(trip)
    assert (state["status"], state["ready"]) == ("ready", True)
    assert Job.objects.filter(trip_id=trip.pk, operation=flow.REVIEW).count() == 1


def test_two_overlapping_repairs_still_ask_for_the_round_s_review_on_the_runner(
    world, trip, broker, handlers
):
    """The race of T1 on the runner, the repairs of one round: the worker of
    the second unit decides on the rows as they stand after its own write --
    the first unit's repair landed while it was with the model -- and the
    round's review is asked for once, over both repairs."""
    model = jobs_standin.Scripted()
    _material, names, writes = _planned(world, trip, handlers, model)
    for write in writes:
        assert tasks.run(str(write.id)) == Status.SUCCEEDED
    said = for_the_round(
        names,
        review(
            issue("generic_filler", unit="u01", spec="note", severity="major"),
            issue("repetition", severity="major"),
        ),
    )
    model.feed("l5_review", "global", said)
    (first_review,) = Job.objects.filter(
        trip_id=trip.pk, operation=flow.REVIEW, status=Status.QUEUED
    )
    assert tasks.run(str(first_review.id)) == Status.SUCCEEDED
    repairs = sorted(
        Job.objects.filter(trip_id=trip.pk, operation=flow.WRITE, status=Status.QUEUED),
        key=lambda job: sorted(names).index(
            next(local for local, value in names.items() if value == job.payload["unit_ref"])
        ),
    )
    changed = written.the_first()
    changed["blocks"][0]["text"] = "Другое название"
    model.feed(
        "l5_write",
        repairs[0].payload["unit_ref"],
        handoff.substitute(changed, {"unit:u01": repairs[0].payload["unit_ref"]}),
    )
    model.feed(
        "l5_write",
        repairs[1].payload["unit_ref"],
        handoff.substitute(
            flow_tests.a_third_title(), {"unit:u02": repairs[1].payload["unit_ref"]}
        ),
    )

    def the_other_repair_finishes(_prompt, _job):
        model.on_call = None  # the interleaved ask does not re-enter
        assert tasks.run(str(repairs[0].id)) == Status.SUCCEEDED

    model.on_call = the_other_repair_finishes
    assert tasks.run(str(repairs[1].id)) == Status.SUCCEEDED
    model.on_call = None
    model.feed("l5_review", "global", handoff.substitute(CLEAN, names))
    (round_review,) = Job.objects.filter(
        trip_id=trip.pk, operation=flow.REVIEW, status=Status.QUEUED
    )
    assert tasks.run(str(round_review.id)) == Status.SUCCEEDED
    assert [row for row in model.asked if row[0] == "l5_review"] == [
        ("l5_review", "global"),
        ("l5_review", "global"),
    ]
    assert Review.objects.count() == 2
    state = services.manuscript_state(trip)
    assert (state["status"], state["ready"]) == ("ready", True)


def for_the_round(names, response: dict) -> dict:
    """A review answer with the units of this trip named by the references
    they received."""
    return handoff.substitute(response, names)
