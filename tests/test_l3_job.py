"""The job of L3 for a trip, end to end against the stand-ins: what is stored
when the model answers, that nothing is asked twice while the plan matches
the grouping and the versions in force, that a new grouping supersedes, that
a late answer is refused, and that a failed call keeps its reason and makes no
plan.

Most tests run against the dict stand-ins of ``tests.l1`` and ``tests.l2``;
the tests of the payload on real rows create ``trips.Asset`` rows directly
(no stand-in installed). No model is called.
"""

import json
import threading
import uuid

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.test import override_settings
from django.utils import timezone

from tests import test_jobs_support as support
from tests.l1 import Gateway, Photos, codes, delete_trip, key_of
from tests.l2 import Job, Model, in_threes, runs_the_handler
from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import run as run_l2
from tests.l3 import (
    MODEL,
    P02,
    Grouped,
    Repairing,
    about,
    answer,
    counts,
    kept_plan,
    move_on,
    run,
)
from tests.l3 import models_in_settings as models_in_settings
from tests.test_gateway_completer import NOT_JSON, SNAPSHOT
from travelbook.contracts.parsing import NotAnObject
from travelbook.contracts.problems import Problem
from travelbook.core.errors import CONFLICT, UNPROCESSABLE, ApiError
from travelbook.interview import l3, l3_job, l3_targeted, planning
from travelbook.interview.models import Plan
from travelbook.knowledge import analysis, grouping
from travelbook.knowledge.models import Grouping, PhotoAnalysis, Topic, TopicMembership
from travelbook.trips import services as trips_services
from travelbook.trips.models import Asset, Trip

# The fixtures of these tests pay the stand-in calls of L2 through the real
# job's path, and the handler refuses a paid call inside a transaction: the
# tests run outside one, as the tests of L1 and L2 do.
pytestmark = [pytest.mark.django_db, runs_the_handler]

# The broker of a test, the fixed clock of the jobs and the registration of
# a handler of a test, as the tests of the jobs share them
# (`tests.test_jobs_support`).
broker, frozen, handlers = support.broker, support.frozen, support.handlers

ACCEPTED, FAILED = "accepted", "failed"
BACK = "$.funnels[1].steps[2].variants[0].next_stage"


@pytest.fixture
def photos(monkeypatch):
    """The active photos of the test, and the stand-in for the assets service."""
    book = Photos()
    book.install(monkeypatch)
    return book


@pytest.fixture
def book(world, trip, photos) -> Grouped:
    """A trip of two analysed photos, grouped into the topics ``food`` and
    ``street``: what L3 is given."""
    return Grouped(world, trip, photos)


def versions(book):
    return book.versions()


def a_plan(trip, **change) -> Plan:
    """A plan row as the service writes one, with ``change`` made to it."""
    values = {
        "trip": trip,
        "revision": trip.revisions.get(number=trip.current_revision),
        "status": ACCEPTED,
        "input_hash": "d" * 64,
        "model_call_ids": [str(uuid.uuid4())],
        "model_id": MODEL,
        "prompt_version": "a" * 64,
        "config_version": "b" * 64,
        "active_order": ["f01"],
        "backlog_order": [],
    }
    return Plan.objects.create(**(values | change))


class Real:
    """A trip whose photos are real ``trips.Asset`` rows, analysed and
    grouped by the rows the pipeline writes -- no stand-in installed. What
    the handler reads when it runs for a trip of the application."""

    def __init__(self, trip, *, total: int = 2):
        self.trip = trip
        revision = trip.revisions.get(number=trip.current_revision)
        l1_versions = analysis.versions_in_force()
        self.assets = []
        analyses = []
        for number in range(total):
            asset = Asset.objects.create(
                trip=trip,
                revision=revision,
                ordinal=number + 1,
                name=f"a{number}.jpg",
                original_key=key_of(trip.id, "original", "jpg"),
                proxy_key=key_of(trip.id, "proxy", "jpg"),
                thumbnail_key=key_of(trip.id, "thumbnail", "jpg"),
                width=10,
                height=10,
                byte_size=10,
                content_hash=f"{number:064x}",
                format="jpeg",
            )
            self.assets.append(asset)
            analyses.append(
                PhotoAnalysis(
                    trip=trip,
                    revision=revision,
                    asset_ref=f"asset:{asset.id}",
                    content_hash=asset.content_hash,
                    status="accepted",
                    description=f"Снимок {number}",
                    model_call_id=uuid.uuid4(),
                    model_id=l1_versions.model_id,
                    prompt_version=l1_versions.prompt_version,
                    config_version=l1_versions.config_version,
                    input_hash="d" * 64,
                )
            )
        PhotoAnalysis.objects.bulk_create(analyses)
        l2_versions = grouping.versions_in_force()
        found = grouping.snapshot(trip, l1_versions)
        self.grouping = Grouping.objects.create(
            trip=trip,
            revision=revision,
            status="accepted",
            input_hash=found.input_hash(trip.language),
            model_call_ids=[str(uuid.uuid4())],
            model_id="fixture:l2",
            prompt_version=l2_versions.prompt_version,
            config_version=l2_versions.config_version,
            snapshot={"mode": "whole", "chunks": [], "assets": []},
        )
        self.topic = Topic.objects.create(
            trip=trip,
            revision=revision,
            grouping=self.grouping,
            position=0,
            title="Тема 0",
            summary="Что объединяет снимки темы 0",
        )
        for asset in self.assets:
            TopicMembership.objects.create(
                trip=trip,
                revision=revision,
                topic=self.topic,
                asset_ref=f"asset:{asset.id}",
            )

    @property
    def hero_ref(self) -> str:
        """The reference of the first photo: a hero the trip holds."""
        return f"asset:{self.assets[0].id}"

    def snapshot(self):
        """The input in force of a call of L3 on this trip."""
        return planning.snapshot(self.trip, grouping.versions_in_force())


def failing(trip) -> Plan:
    """The failed attempt of the trip, when it is the only one."""
    [found] = Plan.objects.filter(trip=trip, status=FAILED)
    return found


def wrong(prompt) -> dict:
    """An answer the host refuses for a step back: the variant of stage 3 of
    the topic funnel passes on to stage 2."""
    response = about(prompt)
    response["funnels"][1]["steps"][2]["variants"][0]["next_stage"] = 2
    return response


# --- What the job stores ------------------------------------------------------


def test_the_job_plans_the_trip_once_and_keeps_the_plan_and_the_orders(book):
    trip = book.trip
    gateway = Model(about)

    result = run(trip, gateway)

    plan = Plan.objects.get(pk=result["plan_id"])
    assert result == {
        "operation": "l3",
        "plan_id": str(plan.id),
        "reused": False,
        "funnels": 3,
        "active_order": ["t0"],
        "backlog_order": ["t1"],
    }
    assert (gateway.calls, gateway.schemas) == (1, ["l3"])
    prompt = gateway.asked[0]
    assert (prompt.operation, prompt.selector, prompt.prompt_version) == (
        "l3",
        l3.PLAN,
        l3.PROMPT_VERSION,
    )
    assert plan.model_call_ids == [str(gateway.answers[0].model_call_id)]
    assert (plan.status, plan.revision.number, plan.supersedes) == (ACCEPTED, 1, None)
    assert counts(trip)[:3] == (1, 0, 3)
    assert planning.in_force(trip) == plan


def test_nothing_of_the_plan_the_job_made_is_evidence(book):
    trip = book.trip
    before = counts(trip)
    run(trip, Model(about))
    after = counts(trip)
    # Plans accepted, funnels, stages and variants were written; no claim, no
    # memory, no evidence row and no request.
    assert after[:2] == (1, 0)
    assert after[2:5] == (3, 12, 12) and after[5:] == before[5:]


def test_a_second_run_for_the_same_grouping_and_versions_makes_no_call(book):
    trip = book.trip
    first = run(trip, Model(about))
    gateway = Gateway()  # no answer left: a call would fail the test

    again = run(trip, gateway)

    assert (again["reused"], again["plan_id"]) == (True, first["plan_id"])
    assert gateway.calls == 0
    assert counts(trip)[:3] == (1, 0, 3)


def test_a_plan_counts_for_a_later_revision_while_its_grouping_stands(book):
    """As an analysis of L1 counts for a later revision (spec/01)."""
    trip = book.trip
    first = run(trip, Model(about))
    assert move_on(trip) == 2

    again = run(trip, Gateway(), revision=2)

    assert (again["reused"], again["plan_id"]) == (True, first["plan_id"])
    assert Plan.objects.get(pk=first["plan_id"]).revision.number == 1


def test_what_the_interview_recorded_since_does_not_make_the_model_call_again(book):
    """A plan is used again while its grouping and its versions are in force:
    the steps spent and the heroes chosen since -- what a replan names in
    its payload -- are context, not another plan."""
    trip = book.trip
    first = run(trip, Model(about))
    gateway = Gateway()
    handler = l3_job.make_handler(gateway, model_id=MODEL)

    again = handler(
        type(
            "Job",
            (),
            {
                "trip": trip,
                "revision": 1,
                "payload": {"spent_steps": 4, "selected_heroes": [book.aliases[P02]]},
                "attempts": 1,
                "result": {},
            },
        )()
    )

    assert (again["reused"], again["plan_id"]) == (True, first["plan_id"])
    assert gateway.calls == 0


def test_the_payload_of_a_replan_reaches_the_input(book):
    """The steps spent and the heroes chosen -- what PR-11 hands over at a
    replan -- reach the input the model is given: the budget is what
    remains, and the heroes are named."""
    trip = book.trip
    gateway = Model(about)

    result = run(trip, gateway, payload={"spent_steps": 4, "selected_heroes": [book.aliases[P02]]})

    told = json.loads(gateway.asked[0].user)
    assert told["budget"]["spent_steps"] == 4
    assert told["budget"]["remaining_steps"] == 36
    assert told["selected_heroes"] == [book.aliases[P02]]
    assert (result["reused"], counts(trip)[:2]) == (False, (1, 0))


def test_a_plan_that_is_out_of_force_is_replaced_never_reused(world, trip, photos):
    """A plan that is out of force is replaced, never reused (the Lead's
    ruling): seven active funnels under a revision of forty steps, the trip
    moved into a revision of twenty-five -- the job calls the model again
    and stores a replacement, and the replaced plan stands as it was
    written."""
    user = get_user_model().objects.create_user("replaced", password="a passphrase for a test")
    with override_settings(MAX_SYSTEM_STEPS=40, MAX_INITIAL_FUNNELS=10):
        trip = trips_services.create_trip(user, language="ru", consent=True)
    wide(world, trip, photos)

    old = run(trip, Model(lambda prompt: about(prompt, active=7)))
    old_row = Plan.objects.get(pk=old["plan_id"])
    assert (old_row.replacement, len(old_row.active_order)) == (0, 7)
    active_before = list(old_row.active_order)

    with override_settings(MAX_SYSTEM_STEPS=25, MAX_INITIAL_FUNNELS=10):
        assert move_on(trip) == 2
        gateway = Model(lambda prompt: about(prompt, active=5))
        result = run(trip, gateway, payload={}, revision=2)

    assert gateway.calls == 1  # the model was asked again
    assert result["reused"] is False
    new_row = Plan.objects.get(pk=result["plan_id"])
    assert new_row is not old_row
    assert (new_row.replacement, new_row.supersedes_id) == (1, old_row.pk)
    assert new_row.supersedes == old_row
    # The replaced plan stands as it was written.
    old_row.refresh_from_db()
    assert (old_row.status, old_row.active_order) == (ACCEPTED, active_before)
    assert new_row.active_order != old_row.active_order
    # And the barrier passes for the replacement.
    assert planning.barrier(trip, planning.versions_in_force()) == new_row
    assert counts(trip)[:2] == (2, 0)


def test_two_accepted_plans_of_one_replacement_are_refused(world, trip):
    """Two first plans of one identity still collide: the database allows
    one accepted plan per identity and replacement number."""
    a_plan(trip)
    with pytest.raises(IntegrityError), transaction.atomic():
        a_plan(trip)
    assert a_plan(trip, replacement=1).status == ACCEPTED


def test_the_reuse_block_rechecks_the_trip_under_the_row_lock(book, monkeypatch):
    """A trip that is deleted between the caller's read of the revision and
    the reuse block is refused with 409 when the block reads the row again
    under the lock, and no phase moves: no replacement is written, and the
    trip does not leave planning_interview."""
    trip = book.trip
    run(trip, Model(about))  # a standing, in-force plan
    Trip.objects.filter(pk=trip.pk).update(phase="planning_interview")

    def tombstones_between_reads(t):
        # The trip is tombstoned after the caller's read of the revision: it
        # is no longer active, and its rows are gone.
        Trip.objects.filter(pk=t.pk).update(active=False, deleted_at=timezone.now())
        return []

    monkeypatch.setattr(analysis, "active_assets", tombstones_between_reads)

    with pytest.raises(ApiError) as caught:
        run(trip, Gateway())

    # The 409 of the re-read itself, not of a barrier later on: without the
    # re-read the run goes on to the grouping and the refusal there is
    # ``grouping_stale``, not ``conflict``.
    assert (caught.value.code, caught.value.status) == ("conflict", CONFLICT)
    trip.refresh_from_db()
    assert trip.phase == "planning_interview"  # no phase moved
    assert trip.active is False  # the tombstone stands
    assert Plan.objects.filter(trip=trip).count() == 1  # the standing plan; no replacement


def test_a_payload_that_makes_no_valid_request_is_refused_before_the_call(book):
    """A step count that is not a whole number of steps, zero or more, and
    heroes that are not a list of references: refused with 422
    ``invalid_input``, the model asked for nothing, and nothing is written --
    a payload refusal is the caller's, and no failure row stands for it."""
    trip = book.trip
    payloads = (
        {"spent_steps": -1},
        {"spent_steps": "four"},
        {"spent_steps": True},
        {"selected_heroes": "asset:p02"},
    )
    for payload in payloads:
        gateway = Model(about)  # asked once, it fails the test
        with pytest.raises(ApiError) as caught:
            run(trip, gateway, payload=payload)
        assert (caught.value.code, caught.value.status) == ("invalid_input", UNPROCESSABLE)
        assert gateway.asked == []
    assert counts(trip)[:2] == (0, 0)
    assert planning.overview(trip, planning.versions_in_force())["failure"] is None


def test_a_new_grouping_supersedes_the_plan(book):
    trip = book.trip
    run(trip, Model(about))
    old = kept_plan(trip)

    # A photo is added and analysed: the photos are grouped again, and the
    # plan made for the grouping before is out of force.
    book.corpus.add(book.world, trip, book.photos, 2)
    run_l2(trip, Model(in_threes))
    assert planning.in_force(trip) is None
    with pytest.raises(planning.PlanningBlocked):
        planning.barrier(trip, versions(book))

    second = run(trip, Model(about))

    new = Plan.objects.get(pk=second["plan_id"])
    assert second["reused"] is False
    assert (new.supersedes, new.supersedes_id) == (old, old.pk)
    assert (planning.in_force(trip), planning.latest(trip)) == (new, new)
    # The plan replaced stays as it was, a record of what was planned from
    # which grouping; it is in no force.
    assert (old.status, old.superseded_by.count()) == (ACCEPTED, 1)
    assert counts(trip)[:3] == (2, 0, 5)


# --- A late answer, a deleted trip, the barriers ------------------------------


def test_a_revision_that_moved_during_the_call_refuses_the_late_answer(book):
    trip = book.trip

    def late(prompt):
        assert move_on(trip) == 2
        return about(prompt)

    with pytest.raises(ApiError) as caught:
        run(trip, Model(late), revision=1)

    assert (caught.value.code, caught.value.status) == ("conflict", CONFLICT)
    # No plan, and no failure kept: a conflict is not a failure of the plan.
    assert counts(trip)[:2] == (0, 0)


def test_a_job_for_a_revision_that_is_not_in_force_makes_no_call(book):
    trip = book.trip
    gateway = Gateway()
    with pytest.raises(ApiError) as caught:
        run(trip, gateway, revision=2)
    assert caught.value.status == CONFLICT
    assert gateway.calls == 0
    assert counts(trip)[:2] == (0, 0)


def test_a_job_for_a_trip_that_was_deleted_makes_no_call(book):
    trip = book.trip
    gateway = Gateway()
    delete_trip(trip)
    with pytest.raises(ApiError) as caught:
        run(trip, gateway)
    assert caught.value.status == CONFLICT
    assert gateway.calls == 0


def test_the_job_waits_for_every_photo_to_be_analysed_and_keeps_no_failure(book, monkeypatch):
    trip = book.trip
    gateway = Gateway()
    monkeypatch.setattr("travelbook.knowledge.l1.PROMPT_VERSION", "e" * 64)
    with pytest.raises(analysis.AnalysisBlocked):
        run(trip, gateway)
    assert gateway.calls == 0
    assert counts(trip)[:2] == (0, 0)


def test_the_job_waits_for_the_grouping_of_the_photos_as_they_are_now(book, monkeypatch):
    trip = book.trip
    gateway = Gateway()
    run(trip, Model(about))
    monkeypatch.setattr("travelbook.knowledge.l2.PROMPT_VERSION", "f" * 64)
    with pytest.raises(grouping.GroupingBlocked):
        run(trip, gateway)
    assert gateway.calls == 0
    assert counts(trip)[:2] == (1, 0)


# --- Why an attempt failed ----------------------------------------------------


def test_a_failed_call_keeps_its_reason_and_makes_no_plan(book):
    trip = book.trip
    with pytest.raises(RuntimeError):
        run(trip, Gateway(RuntimeError("transport down for key=DO-NOT-KEEP")))

    found = failing(trip)
    assert found.failure == {
        "code": "internal_error",
        "message": "The interview of the trip could not be planned.",
        "problems": [],
        "exception": "RuntimeError",
    }
    # What was sent is kept (the input), and nothing came back: no call.
    assert (found.model_call_ids, len(found.input_hash)) == ([], 64)
    assert "DO-NOT-KEEP" not in json.dumps(found.failure)
    assert (planning.latest(trip), planning.in_force(trip)) == (None, None)
    assert counts(trip)[:2] == (0, 1)


def test_an_invalid_answer_repaired_once_and_then_refused_makes_no_plan(book):
    """The one repair of the runtime protocol (spec/03), through the completer:
    the second attempt is given what was wrong, and refused for good."""
    trip = book.trip
    gateway = Repairing(wrong, wrong)

    with pytest.raises(ApiError) as caught:
        run(trip, gateway)

    assert (caught.value.code, caught.value.status) == ("invalid_contract", UNPROCESSABLE)
    assert gateway.calls == 2
    assert codes(gateway.repairs[0]) == [(BACK, "next_stage")]
    found = failing(trip)
    [problem] = caught.value.details["problems"]
    assert (found.failure["code"], found.failure["problems"]) == ("invalid_contract", [problem])
    assert (len(found.model_call_ids), counts(trip)[:2]) == (0, (0, 1))
    assert planning.latest(trip) is None


def test_an_invalid_answer_repaired_once_well_is_stored(book):
    trip = book.trip
    gateway = Repairing(wrong, about)

    result = run(trip, gateway)

    assert (gateway.calls, len(gateway.repairs)) == (2, 1)
    assert (result["reused"], counts(trip)[:2]) == (False, (1, 0))


def test_a_refused_answer_keeps_its_problems_and_nothing_is_stored(book):
    trip = book.trip
    before = counts(trip)
    gateway = Gateway(wrong)  # the stand-in refuses as the gateway does after its repair

    with pytest.raises(ApiError) as caught:
        run(trip, gateway)

    assert caught.value.status == UNPROCESSABLE
    assert codes(caught.value.details["problems"]) == [(BACK, "next_stage")]
    found = failing(trip)
    assert (found.failure["code"], found.failure["message"]) == (
        "invalid_contract",
        "The output does not satisfy the contract.",
    )
    assert codes(found.failure["problems"]) == [(BACK, "next_stage")]
    assert counts(trip)[:2] == (0, 1)
    assert counts(trip)[5:] == before[5:]


def test_an_answer_without_a_displayed_funnel_is_refused_twice_and_nothing_is_stored(book):
    """The one repair is spent on the empty answer too, and the refusal is
    kept: an interview that would ask nothing is not planned, and no barrier
    passes on an empty plan."""
    trip = book.trip
    empty = lambda prompt: answer([])  # noqa: E731 - the stand-in takes the prompt
    gateway = Repairing(empty, empty)

    with pytest.raises(ApiError) as caught:
        run(trip, gateway)

    assert (caught.value.code, caught.value.status) == ("invalid_contract", UNPROCESSABLE)
    assert gateway.calls == 2
    assert codes(caught.value.details["problems"]) == [("$.funnels", "empty_plan")]
    found = failing(trip)
    assert [problem["code"] for problem in found.failure["problems"]] == ["empty_plan"]
    assert (counts(trip)[:2], planning.latest(trip)) == ((0, 1), None)


def test_an_answer_that_is_not_one_json_object_is_refused_and_kept(book):
    trip = book.trip

    with pytest.raises(NotAnObject):
        cut_off = '{"funnels": [{"local_id": "f01", "title": "Вку'
        run(trip, Gateway(cut_off))

    found = failing(trip)
    assert (found.failure["code"], found.failure["message"]) == (
        "invalid_output",
        "The output is not one JSON object.",
    )
    assert [problem["code"] for problem in found.failure["problems"]] == ["not_json"]
    assert counts(trip)[:2] == (0, 1)


@override_settings(MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L3="google:gemma@4-31b")
def test_the_l3_call_is_asked_in_the_json_output_format_on_every_attempt(book):
    """(the twin of the base's tests of L1 and L2, the live probe of
    2026-12-09) The provider answers bare JSON only when the request carries
    the JSON output format; without it the answer comes back inside a
    Markdown fence, the parser refuses it, and every paid attempt is spent
    for nothing. The handler asks the logical call inside the gateway's own
    frame, so the first attempt AND the repair carry the format -- it is part
    of what the logical call is."""
    from tests.test_gateway_transport import Scripted, answer
    from travelbook.gateway.completer import make_completer
    from travelbook.gateway.transport import Usage
    from travelbook.jobs.models import Job as JobRow

    script = Scripted(
        answer(NOT_JSON),
        answer(json.dumps(about_prompt_of(book)), usage=Usage(1000, 200)),
    )
    handler = l3_job.make_handler(make_completer(transport=script))
    job = JobRow.objects.create(
        trip=book.trip,
        revision=1,
        operation="l3",
        input_hash="0" * 64,
        payload={},
        max_attempts=3,
    )
    result = handler(job)

    assert result["reused"] is False
    assert len(script.requests) == 2  # the call and its one repair
    asked = {"type": "json_object"}
    assert script.requests[0].response_format == asked
    assert script.requests[1].response_format == asked
    assert counts(book.trip)[:2] == (1, 0)


@override_settings(MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L3="google:gemma@4-31b")
def test_a_revision_that_moves_between_the_attempts_costs_no_second_attempt(world, trip, photos):
    """(M1 of review v6, the twin of the base's tests of L1 and L2) The
    ``still_held`` the handler hands the real completer is the same read of
    the revision in force as the one the call is opened with, run before
    every paid attempt -- the repair included. The first answer is not one
    JSON object; while the repair is prepared the revision moves on: the
    repair asks nothing -- one request, one row of the call, 409, and no
    plan stored."""
    from tests.test_gateway_transport import Scripted, answer
    from travelbook.gateway.completer import make_completer
    from travelbook.gateway.models import ModelCall
    from travelbook.gateway.transport import Usage
    from travelbook.jobs.models import Job as JobRow

    class MovesRevision(Scripted):
        """A scripted transport that moves the trip on while it serves its
        answer: the revision the job was made for is no longer in force by
        the time the call's repair is prepared."""

        def __init__(self, *script, trip):
            super().__init__(*script)
            self._trip = trip

        def complete(self, request):
            move_on(self._trip)
            return super().complete(request)

    book = Grouped(world, trip, photos)
    transport = MovesRevision(
        answer(NOT_JSON),
        answer(json.dumps(about_prompt_of(book)), usage=Usage(100, 20)),
        trip=trip,
    )
    handler = l3_job.make_handler(make_completer(transport=transport))
    job = JobRow.objects.create(
        trip=trip,
        revision=1,
        operation="l3",
        input_hash="0" * 64,
        payload={},
        max_attempts=3,
    )
    with pytest.raises(ApiError) as caught:
        handler(job)
    assert (caught.value.code, caught.value.status) == ("conflict", 409)
    # The 409 is the hook's (L1's assertion): the details name the revision
    # in force and the one the job was made for.
    assert caught.value.details == {"revision": 2, "expected_revision": 1}
    # The repair was never asked: the revision moved on before it was paid.
    assert len(transport.requests) == 1
    assert ModelCall.objects.count() == 1
    assert counts(trip)[:2] == (0, 0)


def test_an_answer_the_job_paid_for_is_used_again_when_the_commit_raises(book, monkeypatch):
    """(M2 of review v6, the twin of L2's checkpoint tests) The answer of the
    call is kept with the job (``services.checkpoint``) the moment it is paid
    for -- before the plan is committed. A run that lost the commit after it
    paid asks nothing again: the next run commits what the first paid for,
    and the completer is asked once, never twice (PR-07's note (c), as L2
    keeps a chunk it paid for)."""
    from travelbook.jobs import services as job_services
    from travelbook.jobs.models import Job as JobRow
    from travelbook.jobs.models import Status

    trip = book.trip
    real_apply = planning.apply
    committed = {"apply": 0}

    def raises_once(trip_, response, **given):
        committed["apply"] += 1
        if committed["apply"] == 1:
            raise RuntimeError("the worker died before the plan was committed")
        return real_apply(trip_, response, **given)

    monkeypatch.setattr(planning, "apply", raises_once)
    gateway = Model(about)
    handler = l3_job.make_handler(gateway, model_id=MODEL, checkpoint=job_services.checkpoint)
    job = JobRow.objects.create(
        trip=trip,
        revision=1,
        operation="l3",
        input_hash="0" * 64,
        payload={},
        max_attempts=3,
        attempts=1,
        status=Status.RUNNING,
        lease_owner="worker-of-the-test",
        lease_expires_at=timezone.now() + timezone.timedelta(seconds=60),
    )

    with pytest.raises(RuntimeError, match="died before"):
        handler(job)
    assert gateway.calls == 1

    result = handler(job)
    assert (result["reused"], counts(trip)[:2]) == (False, (1, 1))
    assert gateway.calls == 1  # the second run asked nothing again


def test_an_answer_kept_under_another_model_is_not_kept(
    world, trip, photos, broker, frozen, handlers, monkeypatch
):
    """(M1 of review v7, the twin of L2's binding test) The checkpoint of a
    paid call is bound to the model, the prompt version and the configuration
    (``_prompt_key``): the model changed between two attempts, so what the
    first attempt paid for under model A is not kept for the second, which
    asks again under model B -- the plan is never stamped with model B over
    an answer model A gave."""
    from travelbook.jobs import registry as job_registry
    from travelbook.jobs import services, tasks
    from travelbook.jobs.models import Status

    Grouped(world, trip, photos)
    real_apply = planning.apply
    paid = {"apply": 0}

    def dies_once(trip_, response, **given):
        paid["apply"] += 1
        if paid["apply"] == 1:
            raise RuntimeError("the worker died after the call was paid")
        return real_apply(trip_, response, **given)

    monkeypatch.setattr(planning, "apply", dies_once)
    first = Model(about)
    # The start registered l3; this test runs its own handler under the name.
    job_registry._handlers.pop("l3", None)
    handlers(l3_job.make_handler(first, model_id="model-a", checkpoint=services.checkpoint), "l3")
    job, made = services.enqueue(trip, operation="l3")
    assert made
    assert tasks.run(str(job.pk)) == Status.FAILED
    row = support.fresh(job)
    kept = row.result.get(l3_job.ANSWERS_KEY) or {}
    assert len(kept) == 1

    # The model changed under the same job: nothing of model A is kept.
    second = Model(about)
    job_registry._handlers.pop("l3", None)
    handlers(l3_job.make_handler(second, model_id="model-b", checkpoint=services.checkpoint), "l3")
    services.retry(trip, job.pk)
    assert tasks.run(str(job.pk)) == Status.SUCCEEDED, support.fresh(job).reason
    assert len(second.asked) == 1  # the kept answer of model A was not reused
    plan = kept_plan(trip)
    assert plan.model_id == "model-b"
    assert plan.model_call_ids == [str(second.answers[0].model_call_id)]


def test_an_unreadable_stored_answer_is_not_kept_and_the_call_is_asked_again(
    world, trip, photos, broker, frozen, handlers, monkeypatch
):
    """(M1 of review v7, the twin of L2's W4 test) An entry of the job's
    checkpoints that cannot be read again is treated as not kept: the call is
    asked again -- the damaged entry never blocked the job -- and the answer
    then written takes its place on the checkpoint."""
    from travelbook.jobs import registry as job_registry
    from travelbook.jobs import services, tasks
    from travelbook.jobs.models import Job as JobRow
    from travelbook.jobs.models import Status

    Grouped(world, trip, photos)
    real_apply = planning.apply
    paid = {"apply": 0}

    def dies_once(trip_, response, **given):
        paid["apply"] += 1
        if paid["apply"] == 1:
            raise RuntimeError("the worker died after the call was paid")
        return real_apply(trip_, response, **given)

    monkeypatch.setattr(planning, "apply", dies_once)
    gateway = Model(about)
    # The start registered l3; this test runs its own handler under the name.
    job_registry._handlers.pop("l3", None)
    handlers(l3_job.make_handler(gateway, model_id=MODEL, checkpoint=services.checkpoint), "l3")
    job, made = services.enqueue(trip, operation="l3")
    assert made
    assert tasks.run(str(job.pk)) == Status.FAILED
    row = support.fresh(job)
    kept = row.result.get(l3_job.ANSWERS_KEY) or {}
    [first_key] = kept

    # The stored answer of the call is damaged on the row: its model call id
    # is a list, no uuid -- the shape the read of a kept entry raised on with
    # an AttributeError the old guard did not catch.
    JobRow.objects.filter(pk=job.pk).update(
        result={
            l3_job.ANSWERS_KEY: {first_key: {"data": kept[first_key]["data"], "model_call_id": []}}
        }
    )
    services.retry(trip, job.pk)
    assert tasks.run(str(job.pk)) == Status.SUCCEEDED, support.fresh(job).reason
    # The damaged entry was not kept: the call was asked again (once), and
    # the accepted plan names the fresh answer alone -- never the damaged
    # entry's.
    assert len(gateway.asked) == 2
    plan = kept_plan(trip)
    assert plan.model_call_ids == [str(gateway.answers[1].model_call_id)]


def test_an_answers_container_that_is_a_list_is_treated_as_empty(
    world, trip, photos, broker, frozen, handlers, monkeypatch
):
    """(N1 of review v8, the sibling of the twin) An answers container of the
    job's checkpoints that is a list, not a mapping, is treated as empty:
    nothing is kept from it, the call is asked again -- two asks in all --
    and the accepted plan names the fresh answer alone; the read escapes no
    exception to the runner. A list that is not empty, because the read ends
    in ``or {}`` and would absorb an empty one before the guard is reached."""
    from travelbook.jobs import registry as job_registry
    from travelbook.jobs import services, tasks
    from travelbook.jobs.models import Job as JobRow
    from travelbook.jobs.models import Status

    Grouped(world, trip, photos)
    real_apply = planning.apply
    paid = {"apply": 0}

    def dies_once(trip_, response, **given):
        paid["apply"] += 1
        if paid["apply"] == 1:
            raise RuntimeError("the worker died after the call was paid")
        return real_apply(trip_, response, **given)

    monkeypatch.setattr(planning, "apply", dies_once)
    gateway = Model(about)
    # The start registered l3; this test runs its own handler under the name.
    job_registry._handlers.pop("l3", None)
    handlers(l3_job.make_handler(gateway, model_id=MODEL, checkpoint=services.checkpoint), "l3")
    job, made = services.enqueue(trip, operation="l3")
    assert made
    assert tasks.run(str(job.pk)) == Status.FAILED
    row = support.fresh(job)
    kept = row.result.get(l3_job.ANSWERS_KEY) or {}
    assert len(kept) == 1

    # The answers container of the job is damaged on the row: a list that is
    # not empty, not the mapping the read of the kept answers expects (an
    # empty list would be absorbed by the read's own `or {}` before the
    # guard).
    JobRow.objects.filter(pk=job.pk).update(result={l3_job.ANSWERS_KEY: ["damaged"]})
    services.retry(trip, job.pk)
    assert tasks.run(str(job.pk)) == Status.SUCCEEDED, support.fresh(job).reason
    # Nothing was kept from the damaged container: the one call was asked
    # again, and the accepted plan names the fresh answer alone.
    assert len(gateway.asked) == 2
    plan = kept_plan(trip)
    assert plan.model_call_ids == [str(gateway.answers[1].model_call_id)]


def test_a_failure_names_at_most_twenty_problems(world, trip, photos):
    """A wide plan that is wrong in every funnel: the failure kept names
    twenty problems, as a failure of L2 does."""
    every = [f"asset:a{number:03d}" for number in range(11)]
    Grouped(world, trip, photos, total=11, groups=[[asset] for asset in every])

    def cut(prompt):
        # Every funnel of the plan is left without its fourth stage.
        response = about(prompt)
        for funnel in response["funnels"]:
            funnel["steps"].pop()
        return response

    with pytest.raises(ApiError) as caught:
        run(trip, Model(cut))
    # Twelve funnels: one step too few and one stage missing, for each --
    # but the one repair is handed at most MAX_REPAIR_PROBLEMS of them.
    assert len(caught.value.details["problems"]) == l3_job.MAX_REPAIR_PROBLEMS == 20
    assert len(failing(trip).failure["problems"]) == l3_job.MAX_KEPT_PROBLEMS == 20


def test_a_failure_is_a_row_of_the_trip_under_the_versions_in_force(book):
    trip = book.trip
    with pytest.raises(ApiError):
        run(trip, Gateway(wrong))
    found = failing(trip)
    kept = versions(book)
    assert (found.trip, found.revision.number, found.status) == (trip, 1, FAILED)
    assert (found.model_id, found.prompt_version, found.config_version) == (
        kept.model_id,
        kept.prompt_version,
        kept.config_version,
    )
    # The failure is shown with the plan, and a failure kept before the plan
    # is not.
    assert planning.overview(trip, kept)["failure"]["code"] == "invalid_contract"
    run(trip, Model(about))
    assert planning.overview(trip, kept)["state"] == "current"


# --- The budget, through the job ---------------------------------------------


def wide(world, trip, photos, total=11) -> Grouped:
    """A trip of ``total`` analysed photos, each one a topic of its own."""
    every = [f"asset:a{number:03d}" for number in range(total)]
    return Grouped(world, trip, photos, total=total, groups=[[asset] for asset in every])


def all_active(prompt) -> dict:
    return about(prompt, active=11)


def test_eight_funnels_are_active_by_default_and_the_rest_waits_in_the_backlog(world, trip, photos):
    """spec/00: the base plan holds at most ``MAX_INITIAL_FUNNELS`` (8)
    funnels active, whatever the steps would still admit."""
    wide(world, trip, photos)

    result = run(trip, Model(lambda prompt: about(prompt, active=8)))

    assert (result["funnels"], len(result["active_order"])) == (12, 8)
    assert (result["backlog_order"], counts(trip)[:2]) == (["t8", "t9", "t10"], (1, 0))
    # The result the job keeps names the plan and the orders, and no text.
    assert "Тема" not in json.dumps(result, ensure_ascii=False)


def test_more_than_max_initial_funnels_are_refused_and_the_failure_says_why(world, trip, photos):
    """A trip whose revision keeps ``MAX_INITIAL_FUNNELS=3``: ten active
    funnels are refused though the forty steps would hold them, and three
    are accepted."""
    user = get_user_model().objects.create_user("capped", password="a passphrase for a test")
    with override_settings(MAX_INITIAL_FUNNELS=3):
        trip = trips_services.create_trip(user, language="ru", consent=True)
    wide(world, trip, photos)

    def ten_active(prompt) -> dict:
        # Ten displayed funnels alone: forty steps, within the budget, over
        # the count.
        response = about(prompt, active=10)
        response["funnels"].pop(0)  # the trip context, which this plan has none of
        return response

    with pytest.raises(ApiError) as caught:
        run(trip, Model(ten_active))

    assert codes(caught.value.details["problems"]) == [("$.active_order", "too_many_funnels")]
    assert counts(trip)[:2] == (0, 1)
    assert codes(failing(trip).failure["problems"]) == [("$.active_order", "too_many_funnels")]
    result = run(trip, Model(lambda prompt: about(prompt, active=3)))
    assert (len(result["active_order"]), len(result["backlog_order"])) == (3, 8)
    assert counts(trip)[:2] == (1, 1)


def test_eleven_active_funnels_are_refused_by_the_job_and_the_failure_says_why(world, trip, photos):
    wide(world, trip, photos)

    with pytest.raises(ApiError) as caught:
        run(trip, Model(all_active))

    assert codes(caught.value.details["problems"]) == [
        ("$.active_order", "too_many_funnels"),
        ("$.active_order", "budget_exceeded"),
    ]
    assert counts(trip)[:2] == (0, 1)
    assert codes(failing(trip).failure["problems"]) == [
        ("$.active_order", "too_many_funnels"),
        ("$.active_order", "budget_exceeded"),
    ]
    # The same funnels may all wait in the backlog: nothing was reordered to
    # make them fit, and none was cut.
    result = run(trip, Model(lambda prompt: about(prompt, active=0)))
    assert result["active_order"] == []
    assert result["backlog_order"] == [f"t{number}" for number in range(11)]


def test_the_budget_is_the_one_the_revision_of_the_trip_keeps(world, photos):
    """The limits a revision was made under rule the work on that revision,
    not whatever the configuration says by then."""
    user = get_user_model().objects.create_user("owner", password="a passphrase for a test")
    with override_settings(MAX_SYSTEM_STEPS=36, MAX_INITIAL_FUNNELS=12):
        trip = trips_services.create_trip(user, language="ru", consent=True)
    wide(world, trip, photos)

    with override_settings(MAX_SYSTEM_STEPS=60, MAX_INITIAL_FUNNELS=12):
        # Ten funnels and the trip context need forty-four steps: more than
        # the revision holds.
        with pytest.raises(ApiError) as caught:
            run(trip, Model(lambda prompt: about(prompt, active=10)))
        # Eight funnels and the trip context fill the thirty-six steps.
        result = run(trip, Model(lambda prompt: about(prompt, active=8)))

    assert codes(caught.value.details["problems"]) == [
        ("$.active_order", "too_many_funnels"),
        ("$.active_order", "budget_exceeded"),
    ]
    message = caught.value.details["problems"][1]["message"]
    assert message.endswith("and 36 of 36 remain")  # the revision's steps, not the settings' 60
    assert (len(result["active_order"]), result["backlog_order"]) == (8, ["t8", "t9", "t10"])
    assert counts(trip)[:2] == (1, 1)


def test_a_plan_over_the_steps_of_the_revision_in_force_is_stale(world, trip, photos):
    """The staleness of a plan counts the active list against the revision's
    ``max_system_steps`` as well: seven funnels of four steps fit a revision
    of forty but not one of twenty-five, though the funnel cap alone would
    admit them."""
    user = get_user_model().objects.create_user("stepped", password="a passphrase for a test")
    with override_settings(MAX_SYSTEM_STEPS=40, MAX_INITIAL_FUNNELS=10):
        trip = trips_services.create_trip(user, language="ru", consent=True)
    wide(world, trip, photos)

    first = run(trip, Model(lambda prompt: about(prompt, active=7)))
    assert (len(first["active_order"]), counts(trip)[:2]) == (7, (1, 0))

    with override_settings(MAX_SYSTEM_STEPS=25, MAX_INITIAL_FUNNELS=10):
        assert move_on(trip) == 2  # seven funnels of four steps over twenty-five

    assert planning.in_force(trip) is None
    with pytest.raises(planning.PlanningBlocked) as caught:
        planning.barrier(trip, planning.versions_in_force())
    assert caught.value.details == {"reason": "stale", "cause": "cap"}
    # The funnel cap alone would admit the seven: it was the steps that
    # made the plan stale.
    limits = trips_services.limits_of(trip)
    assert limits.max_initial_funnels >= 7 and limits.max_system_steps < 7 * 4


def test_the_payload_is_validated_against_the_trip(book):
    """The payload is validated against the trip, not only against its shape:
    steps over the budget the revision keeps, and a hero the trip does not
    hold, are refused with 422 ``invalid_input`` -- the model asked for
    nothing, and no failure row stands for a caller's mistake."""
    trip = book.trip
    payloads = (
        {"spent_steps": 41},
        {"selected_heroes": ["asset:nowhere"]},
    )
    for payload in payloads:
        gateway = Model(about)  # asked once, it fails the test
        with pytest.raises(ApiError) as caught:
            run(trip, gateway, payload=payload)
        assert (caught.value.code, caught.value.status) == ("invalid_input", UNPROCESSABLE)
        assert gateway.asked == []
    assert counts(trip)[:2] == (0, 0)
    assert planning.overview(trip, planning.versions_in_force())["failure"] is None


# --- The handler on real rows (no stand-in) ------------------------------------


def test_on_real_rows_the_handler_accepts_the_payload_members(trip):
    """On real ``Asset`` rows -- no stand-in installed -- the handler runs:
    the heroes are read the way ``snapshot`` reads them, the steps spent and
    the hero chosen reach the input, and the plan is stored."""
    real = Real(trip)
    gateway = Model(about)

    result = run(trip, gateway, payload={"spent_steps": 4, "selected_heroes": [real.hero_ref]})

    told = json.loads(gateway.asked[0].user)
    assert told["selected_heroes"] == [real.hero_ref]
    assert told["budget"]["remaining_steps"] == 36
    assert (result["reused"], counts(trip)[:2]) == (False, (1, 0))
    assert planning.overview(trip, planning.versions_in_force())["failure"] is None


def test_on_real_rows_an_unknown_hero_is_refused(trip):
    """On real ``Asset`` rows, a hero the trip does not hold is 422
    ``invalid_input`` with no call: its name travels in the details, and no
    failure row stands for the caller's mistake."""
    Real(trip)
    gateway = Model(about)

    with pytest.raises(ApiError) as caught:
        run(trip, gateway, payload={"selected_heroes": ["asset:nowhere"]})

    assert (caught.value.code, caught.value.status) == ("invalid_input", UNPROCESSABLE)
    assert caught.value.details["selected_heroes"] == ["asset:nowhere"]
    assert "asset:nowhere" not in caught.value.message
    assert gateway.asked == []
    assert counts(trip)[:2] == (0, 0)
    assert planning.overview(trip, planning.versions_in_force())["failure"] is None


# --- Twice, and under no lock --------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_a_job_delivered_twice_after_the_model_answered_stores_one_plan(world, trip, photos):
    """Duplicate delivery, with both workers already back from the model with
    an answer: one plan is stored, and one job finds it."""
    Grouped(world, trip, photos)
    both_back = threading.Barrier(2)
    outcome = {}

    def answer(prompt):
        both_back.wait(timeout=30)
        return about(prompt)

    def attempt(name):
        try:
            outcome[name] = run(trip, Model(answer))
        except Exception as error:  # reported by the assertions below
            outcome[name] = error
        finally:
            # Each thread has its own connection; the test's teardown needs them closed.
            connection.close()

    workers = [threading.Thread(target=attempt, args=(name,)) for name in ("first", "second")]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(60)
    assert not any(worker.is_alive() for worker in workers)

    [kept, other] = outcome.values()
    assert not isinstance(kept, BaseException), outcome
    assert kept["plan_id"] == other["plan_id"]
    assert sorted([kept["reused"], other["reused"]]) == [False, True]
    assert counts(trip)[:3] == (1, 0, 3)


@pytest.mark.django_db(transaction=True)
def test_the_paid_call_is_made_outside_any_transaction_and_under_no_lock(world, trip, photos):
    """While the model is asked, the database holds no transaction of this
    worker: neither the row of the trip nor the lock of the planner is held."""
    Grouped(world, trip, photos)
    held = {}

    def answer(prompt):
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_try_advisory_xact_lock(hashtextextended(%s, 0))",
                [f"travelbook:l3-plan:{trip.id}"],
            )
            held["planner"] = cursor.fetchone()[0]
            cursor.execute("SELECT 1 FROM trips_trip WHERE id = %s FOR UPDATE NOWAIT", [trip.id])
            held["trip"] = True
        held["atomic"] = connection.in_atomic_block
        return about(prompt)

    result = run(trip, Model(answer))

    assert held == {"planner": True, "trip": True, "atomic": False}
    assert (result["reused"], counts(trip)[:2]) == (False, (1, 0))


# --- The seam the runner will use ----------------------------------------------


class Registry:
    """A registry of the runner as PR-05 has it: ``register(operation, handler)``,
    and nothing else is asked of it."""

    def __init__(self):
        self.handlers: dict = {}

    def register(self, operation, handler):
        self.handlers[operation] = handler


def test_the_handler_is_registered_with_the_registry_of_the_runner_under_l3(book):
    registry = Registry()
    l3_job.register(registry, Model(about), model_id=MODEL)

    assert list(registry.handlers) == [l3_job.OPERATION] == ["l3"]
    # What is registered is the handler itself: it plans the trip.
    result = registry.handlers["l3"](Job(book.trip))
    assert (result["operation"], counts(book.trip)[:2]) == ("l3", (1, 0))
    # The branch of an interview is an operation of the runner too; its
    # handler lives in a module of its own since the third round, and the
    # interview app registers it -- nothing runs it from here.
    assert l3_targeted.TARGETED_OPERATION == "l3_targeted"
    assert l3_targeted.TARGETED_OPERATION not in registry.handlers


@override_settings(LLM_MODE="offline")
def test_the_plan_is_registered_at_the_worker_start(monkeypatch):
    """The interview app's ``ready`` registers the handler of the plan, as the
    knowledge app's start registers L1 and L2: after it, the registry holds a
    handler for ``l3`` -- and, beside it, for ``l4`` the extraction of a
    boundary and ``l3_targeted`` the branch of an interview (PR-14), which
    the same start registers (``tests/test_l4_start.py``).
    Offline the completer exists when the start ends, and
    the start builds no network client. What is registered runs through the
    real runner: the delivered job of
    ``test_an_l3_job_runs_through_the_real_runner_on_the_registered_handler``
    is its proof (a stand-in job has no row for the runner's checkpoint)."""
    from django.apps import apps

    from travelbook.gateway import runtime
    from travelbook.jobs import registry as job_registry

    assert runtime.mode() == "offline"

    # The start that ran when the application was set up.
    assert "l3" in job_registry.registered()
    assert job_registry.handler_for("l3") is not None

    # A start of its own, on a cleared registry, with the completer of the
    # mode stood in for.
    monkeypatch.setattr(job_registry, "_handlers", {})
    monkeypatch.setattr(runtime, "default_completer", lambda **given: Model(about))
    apps.get_app_config("interview").ready()
    assert sorted(job_registry.registered()) == ["l3", "l3_targeted", "l4"]


@override_settings(LLM_MODE="offline")
def test_a_blank_runware_model_l3_ends_the_start_with_nothing_registered(monkeypatch):
    """A blank ``RUNWARE_MODEL_L3`` ends the START here -- never a per-job
    retry of a start-up mistake: ``ready`` raises naming the setting and the
    registry holds nothing. (The twin of the blank-setting half of L2's
    ``test_the_grouping_is_registered_at_the_worker_start``.)"""
    from django.apps import apps

    from travelbook.gateway import runtime
    from travelbook.jobs import registry as job_registry

    monkeypatch.setattr(job_registry, "_handlers", {})
    monkeypatch.setattr(runtime, "default_completer", lambda **given: Model(about))
    with (
        override_settings(RUNWARE_MODEL_L3=""),
        pytest.raises(ValueError, match="RUNWARE_MODEL_L3"),
    ):
        apps.get_app_config("interview").ready()
    assert job_registry.registered() == ()


@override_settings(LLM_MODE="live")
def test_in_live_mode_the_start_registers_the_plan_without_asking_for_the_completer(
    monkeypatch,
):
    """Live, the completer of the mode is resolved when the first job asks
    for it: the start itself asks nothing of the gateway (the stand-in named
    raises if it is asked), and ``l3`` is registered. (The twin of L2's
    ``test_in_live_mode_the_start_registers_l2_without_asking_for_the_completer``.)"""
    from django.apps import apps

    from travelbook.gateway import runtime
    from travelbook.jobs import registry as job_registry

    def refuse(*args, **kwargs):
        raise AssertionError("default_completer was called while registering")

    monkeypatch.setattr(runtime, "default_completer", refuse)
    monkeypatch.setattr(job_registry, "_handlers", {})
    apps.get_app_config("interview").ready()
    assert sorted(job_registry.registered()) == ["l3", "l3_targeted", "l4"]


@override_settings(LLM_MODE="offline")
def test_an_l3_job_runs_through_the_real_runner_on_the_registered_handler(
    world, trip, photos, broker, frozen, monkeypatch
):
    """The paid path, end to end: the start's ``ready`` registers the handler
    with the completer of the mode (stood in for by the fixture ``Model``), a
    job the runner delivers runs it -- the checkpoint of a paid call is the
    runner's own service -- and the plan is written from what the completer
    answered: one call, one plan row. (The twin of L2's
    ``test_in_live_mode_one_job_runs_through_register_and_the_runner``, on
    the offline completer.)"""
    from django.apps import apps

    from travelbook.gateway import runtime
    from travelbook.jobs import registry as job_registry
    from travelbook.jobs import services, tasks
    from travelbook.jobs.models import Status

    assert runtime.mode() == "offline"

    monkeypatch.setattr(job_registry, "_handlers", {})
    gateway = Model(about)
    monkeypatch.setattr(runtime, "default_completer", lambda **given: gateway)
    apps.get_app_config("interview").ready()
    assert sorted(job_registry.registered()) == ["l3", "l3_targeted", "l4"]

    Grouped(world, trip, photos)
    job, made = services.enqueue(trip, operation="l3")
    assert made
    assert tasks.run(str(job.pk)) == Status.SUCCEEDED
    assert len(gateway.asked) == 1
    assert counts(trip)[:3] == (1, 0, 3)


@override_settings(LLM_MODE="offline")
def test_the_checkpoint_of_a_plan_is_proved_on_the_road_the_runner_runs(
    world, trip, photos, broker, frozen, monkeypatch
):
    """(M1 of review v7) The answer of a paid call is kept with the job by
    the runner's own checkpoint service, wired into the handler at the start:
    a run that lost the commit after it paid ends the job FAILED with the
    answer under ``l3_answers`` on the job; the next run the runner delivers
    on the retried job commits it -- the completer is asked once in total,
    never a second call (PR-07's note (c), as L2 keeps a chunk it paid for)."""
    from django.apps import apps

    from travelbook.gateway import runtime
    from travelbook.jobs import registry as job_registry
    from travelbook.jobs import services, tasks
    from travelbook.jobs.models import Status

    monkeypatch.setattr(job_registry, "_handlers", {})
    gateway = Model(about)
    monkeypatch.setattr(runtime, "default_completer", lambda **given: gateway)
    apps.get_app_config("interview").ready()
    assert sorted(job_registry.registered()) == ["l3", "l3_targeted", "l4"]

    Grouped(world, trip, photos)
    real_apply = planning.apply
    committed = {"apply": 0}

    def dies_once(trip_, response, **given):
        committed["apply"] += 1
        if committed["apply"] == 1:
            raise RuntimeError("the worker died before the plan was committed")
        return real_apply(trip_, response, **given)

    monkeypatch.setattr(planning, "apply", dies_once)
    job, made = services.enqueue(trip, operation="l3")
    assert made
    assert tasks.run(str(job.pk)) == Status.FAILED
    row = support.fresh(job)
    kept = row.result.get(l3_job.ANSWERS_KEY) or {}
    assert len(kept) == 1

    services.retry(trip, job.pk)
    assert tasks.run(str(job.pk)) == Status.SUCCEEDED, support.fresh(job).reason
    assert len(gateway.asked) == 1  # the second run asked nothing again
    # One accepted plan, the failed row the first attempt kept for the trip,
    # and the three funnels of the accepted plan.
    assert counts(trip)[:3] == (1, 1, 3)


@override_settings(MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L3="google:gemma@4-31b")
def test_a_wait_of_the_gateway_is_no_failure_of_the_plan_and_costs_no_attempt(
    world, trip, photos, broker, frozen, handlers
):
    """(L1 of the fourth round) The gateway had no place for the call
    (``busy``): nothing was asked, nothing was written. The runner counts a
    wait, not an attempt, and asks the job again at the wait it names -- so
    the plan keeps no failed row for it, and the page and the API may not say
    the plan failed. (The twin of L2's
    ``test_a_wait_of_the_gateway_is_no_failure_of_the_grouping_and_costs_no_attempt``.)"""
    from tests.test_gateway_transport import Scripted
    from travelbook.gateway import limiter
    from travelbook.gateway.completer import make_completer
    from travelbook.jobs import registry as job_registry
    from travelbook.jobs import services, tasks
    from travelbook.jobs.models import Status

    never_asked = Scripted()  # asked, it would fail loudly: no place, no call
    gate = limiter.Limiter(vision=1, text=1, art=1)
    with gate.place("text", seconds=30):  # the one place of the kind is taken
        # The start registered l3; this test runs its own handler under the name.
        job_registry._handlers.pop("l3", None)
        handlers(l3_job.make_handler(make_completer(transport=never_asked, limiter=gate)), "l3")
        Grouped(world, trip, photos)
        job, made = services.enqueue(trip, operation="l3")
        assert made
        assert tasks.run(str(job.pk)) == Status.FAILED

        row = support.fresh(job)
        # The wait costs no attempt: the count stands, and the wait is counted
        # on the job; the job is asked again at the wait it was named.
        assert (row.status, row.attempts, row.waits, row.retryable) == (
            Status.FAILED,
            1,
            1,
            True,
        )
        assert row.error_code == "busy"
        assert row.retry_after is not None
        assert Plan.objects.filter(trip=trip).count() == 0
        assert never_asked.requests == []


@override_settings(RUNWARE_MODEL_L3="  ")
def test_without_a_model_configured_the_handler_is_refused_when_it_is_made(trip):
    """A blank ``RUNWARE_MODEL_L3`` used to be resolved at the first job,
    with nothing kept to say why -- and a failed attempt could not honestly
    name a model that was never configured. The handler maker resolves the
    setting when it is made, where the runner registers the handlers: the
    deployment is refused at start, before any job. (The twin of L1's
    ``test_without_a_model_configured_the_handlers_are_refused_when_they_are_made``.)"""
    gateway = Model(about)
    with pytest.raises(ValueError, match="RUNWARE_MODEL_L3"):
        l3_job.make_handler(gateway)
    assert gateway.calls == 0
    assert Plan.objects.count() == 0


def test_a_blank_model_id_is_refused_when_the_maker_is_made(trip):
    """An explicitly blank id is no model: the maker refuses it when it is
    made, so the job is never run, nothing is paid and nothing is kept.
    (The twin of L1's ``test_a_blank_model_id_is_refused_when_the_maker_is_made``.)"""
    gateway = Model(about)
    with pytest.raises(ValueError, match="blank"):
        l3_job.make_handler(gateway, model_id="")
    with pytest.raises(ValueError, match="blank"):
        l3_job.make_handler(gateway, model_id="   ")
    assert gateway.calls == 0
    assert Plan.objects.count() == 0


def test_the_handler_refuses_to_pay_inside_a_transaction(book):
    """The paid call is made outside any transaction (spec/01): entered from
    inside one, the handler says so before any call, whoever entered it. The
    transaction of the caller is broken by the refusal, not used. (The twin
    of L2's ``test_the_handler_refuses_to_pay_inside_a_transaction``.)"""
    gateway = Model(about)
    with pytest.raises(RuntimeError, match="outside any transaction"), transaction.atomic():
        run(book.trip, gateway)
    assert gateway.calls == 0
    assert Plan.objects.count() == 0


def test_the_service_validators_of_the_job_check_the_trip_too(book):
    trip = book.trip
    validate = l3_job.make_validator(trip, 1, book.snapshot().shown)

    assert validate(about_prompt_of(book)) == []
    response = about_prompt_of(book)
    response["funnels"][1]["steps"][0]["variants"][0]["options"][0]["claim_drafts"][0][
        "scope_ref"
    ] = "topic:nowhere"
    assert codes(validate(response)) == [
        ("$.funnels[1].steps[0].variants[0].options[0].claim_drafts[0].scope_ref", "ref")
    ]


def about_prompt_of(book) -> dict:
    return about(type("Prompt", (), {"user": l3.serialize(book.snapshot().context)})())


def test_why_an_attempt_failed_is_shown_in_a_shape_that_is_safe():
    refused = ApiError(
        "invalid_contract",
        "Refused.",
        UNPROCESSABLE,
        {
            "problems": [
                {"path": "$.active_order", "code": "budget_exceeded", "message": "Too much."},
                {"path": 7, "code": "x", "message": "not kept: no text"},
                "a string",
            ]
        },
    )
    assert l3_job.failure_of(refused) == {
        "code": "invalid_contract",
        "message": "Refused.",
        "problems": [{"path": "$.active_order", "code": "budget_exceeded", "message": "Too much."}],
    }
    cut = NotAnObject([Problem("$", "not_json", "The output is not JSON.")])
    assert l3_job.failure_of(cut) == {
        "code": "invalid_output",
        "message": "The output is not one JSON object.",
        "problems": [{"path": "$", "code": "not_json", "message": "The output is not JSON."}],
    }
    failure = l3_job.failure_of(OSError("C:/secrets/key.txt is locked"))
    assert (failure["code"], failure["exception"]) == ("internal_error", "OSError")
    assert "secrets" not in json.dumps(failure)


def test_the_operations_are_named_as_the_runner_names_them():
    assert (l3_job.OPERATION, l3_targeted.TARGETED_OPERATION) == ("l3", "l3_targeted")
