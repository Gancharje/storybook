"""The targeted call of L3 (``l3_targeted``, PR-14): the branch an action of
L4 asks for -- its job, its input, what it may hold beyond the contract of a
plan, and the plan it writes.

The trip is the kit's (``tests.test_interview_kit``): real uploads, analysed
and grouped by the real jobs, the plan applied from the synthetic
``transitions`` fixture, a memory for the branch to be about. The gateway is
stood in for by ``tests.l1.Gateway``, which runs the validators the handler
gave it -- exactly as ``gateway.complete`` would. No model is called.
"""

import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import timedelta
from uuid import UUID

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from tests import handoff
from tests.l1 import Gateway
from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.l3 import MODEL, Repairing, context_funnel, move_on, visual
from tests.test_interview_kit import Book
from tests.test_interview_kit import book as book
from tests.test_interview_kit import models_in_settings as models_in_settings
from travelbook.core.errors import ApiError
from travelbook.core.refs import ID_MAX_LENGTH, REF_MAX_LENGTH, Ref
from travelbook.interview import l3, l3_targeted, planning
from travelbook.interview.models import Funnel, Plan
from travelbook.jobs import models as job_models
from travelbook.jobs import registry, runner
from travelbook.jobs import services as jobs
from travelbook.jobs.models import Status
from travelbook.trips import services as trips

# The kit's photos are analysed and grouped by the real jobs of L1 and L2,
# and the branch's targeted call is paid: the handler refuses a paid call
# inside a transaction, so the tests run outside one, as the tests of the
# interview do on main.
pytestmark = [pytest.mark.django_db, runs_the_handler]

BRANCH = "branch"


@pytest.fixture
def planned(trip):
    """The trip with the plan of the transitions fixture in force -- the funnel
    about food active, the one about the street behind it -- and a memory for
    the branch to be about."""
    book = Book(trip).begin()
    funnels = book.funnels("transitions.json")
    book.plan(funnels["kitchen"], funnels["street"], active=["kitchen"], backlog=["street"])
    book.remember()
    return book


@dataclass
class Job:
    """A job as its handler sees it (``jobs.interface.Job``): the payload,
    the revision, the attempt, and the lease the worker holds -- the handler
    honours the lease before it pays, and keeps its answer with the job
    (third round)."""

    trip: object
    payload: Mapping = field(default_factory=dict)
    revision: int = 1
    attempts: int = 1
    id: UUID = field(default_factory=uuid.uuid4)
    result: Mapping = field(default_factory=dict)
    lease_owner: str = ""

    @property
    def pk(self):
        """What the services read off the row the runner claimed."""
        return self.id

    def backed(self, row) -> "Job":
        """The job as the worker that claimed ``row`` holds it."""
        self.id = row.id
        self.lease_owner = row.lease_owner
        self.result = dict(row.result or {})
        return self


GOAL = "Каким был вечер, о котором рассказали?"


def branch_payload(
    book,
    *,
    scope: str = "memory:m01",
    depth: int = 1,
    spent: int = 4,
    heroes: list = (),
    goal: str = GOAL,
) -> dict:
    """The payload the dispatch of PR-14 sends for a branch: the scope, the
    memory parent, the goal it asks for, the depth it stands at, the steps
    spent so far and the heroes chosen so far."""
    reference = book.aliases[scope]
    return {
        "scope": {"kind": scope.partition(":")[0], "ref": reference},
        "parent_memory_ref": book.aliases.get("memory:m01", "memory:none"),
        "new_goal": goal,
        "depth": depth,
        "spent_steps": spent,
        "selected_heroes": list(heroes),
    }


def branch_answer(book, *, local: str = BRANCH, scope: str = "memory:m01") -> dict:
    """One output of the targeted call, built to be accepted: one funnel of
    four stages about the scope, and no stage of choosing a photo when the
    scope has none -- a branch needs no visual evidence."""
    answer = {
        "funnels": [visual(local, book.aliases[scope], [])],
        "active_order": [f"funnel:{local}"],
        "backlog_order": [],
    }
    return handoff.substitute(answer, book.aliases)


def row_of(book, payload: dict, *, revision=None):
    """A real row of the jobs table for the branch's job -- running, with this
    lane's lease: the handler honours the lease before it pays and keeps its
    answer with the job (third round, as the extraction's harness does)."""
    made_for = book.trip.current_revision if revision is None else revision
    versions = planning.versions_in_force(MODEL)
    held_until = timezone.now() + timedelta(seconds=3600)
    row, _made = job_models.Job.objects.update_or_create(
        trip=book.trip,
        revision=made_for,
        operation=l3_targeted.TARGETED_OPERATION,
        input_hash=jobs.input_hash(payload),
        prompt_version=versions.prompt_version,
        config_version=versions.config_version,
        defaults={
            "payload": dict(payload),
            "status": "running",
            "lease_owner": "lane-test",
            "lease_expires_at": held_until,
            "attempts": 1,
            "max_attempts": 4,
            "retryable": False,
            "error": "",
            "error_code": "",
            "reason": "",
            "retry_after": None,
            "finished_at": None,
        },
    )
    return row


def run(
    book, gateway, *, scope: str = "memory:m01", revision=None, heroes: list = (), goal=GOAL, **job
) -> dict:
    """The handler of the branch against a stand-in of the gateway, for the
    revision in force unless the test names another. The stand-in stands in a
    real row of the jobs table -- running, with this lane's lease -- because
    the handler honours the lease before it pays and keeps its answer with
    the job (third round)."""
    payload = branch_payload(book, scope=scope, heroes=heroes, goal=goal)
    row = row_of(book, payload, revision=revision)
    return l3_targeted.make_targeted_handler(gateway, model_id=MODEL)(
        Job(
            trip=book.trip,
            payload=payload,
            revision=row.revision,
            id=row.id,
            result=dict(row.result or {}),
            lease_owner=row.lease_owner,
            **job,
        )
    )


# --- What the branch writes ---------------------------------------------------


def test_the_branch_is_planned_as_its_own_plan(planned):
    result = run(planned, Gateway(branch_answer(planned)))

    assert (result["operation"], result["reused"]) == ("l3_targeted", False)
    assert result["funnel_local_id"] == BRANCH
    plan = Plan.objects.get(pk=result["plan_id"])
    assert (plan.status, plan.supersedes_id) == ("accepted", None)
    assert (plan.active_order, plan.backlog_order) == ([BRANCH], [])
    [funnel] = plan.funnels.all()
    assert (funnel.local_id, funnel.scope_kind) == (BRANCH, "memory")
    assert funnel.scope_ref == planned.aliases["memory:m01"]
    # The branch is nobody's plan in force: the interview runs on as it was.
    held = planning.in_force(planned.trip)
    assert held is not None and held.pk != plan.pk
    assert held.funnels.count() == 2


def test_a_branch_of_a_topic_is_planned_the_same_way(planned):
    result = run(
        planned, Gateway(branch_answer(planned, scope="topic:street")), scope="topic:street"
    )

    funnel = Funnel.objects.get(plan_id=result["plan_id"])
    assert (funnel.scope_kind, funnel.scope_ref) == ("topic", planned.aliases["topic:street"])


def test_a_branch_is_marked_and_the_page_reads_the_plans_of_the_trip_only(planned):
    """A branch plan is marked as a branch, by ``apply_branch`` alone, and
    names the plan of the trip it departed from; ``latest`` and ``overview``
    read the plans of the whole trip only -- after a branch, and after a failed
    targeted attempt, the page still says the trip's own plan (R7)."""
    versions = planning.versions_in_force(MODEL)
    root = planning.in_force(planned.trip)

    result = run(planned, Gateway(branch_answer(planned)))
    branch = Plan.objects.get(pk=result["plan_id"])
    assert (branch.kind, branch.branched_from_id) == ("branch", root.id)
    assert planning.latest(planned.trip) == root  # the branch is not it

    refused_answer = branch_answer(planned, scope="topic:street")
    refused_answer["funnels"][0]["steps"][1]["variants"][0]["options"][0]["claim_drafts"][0][
        "subject_ref"
    ] = "topic:nowhere"
    with pytest.raises(ApiError):
        # A failed targeted attempt, about another scope so that nothing is
        # reused: the call was made, and its answer was refused.
        run(planned, Gateway(refused_answer), scope="topic:street")

    view = planning.overview(planned.trip, versions)
    assert (view["state"], view["plan_id"]) == ("current", str(root.id))
    assert view["active_order"] == ["kitchen"]  # the trip's plan, not the branch's
    # The failed targeted attempt is stamped as one (third round): a branch
    # row that names no plan it departed from -- never the plan of the trip,
    # and not the failure the page names, for the page reads the plans of the
    # whole trip only.
    failure = (
        Plan.objects.filter(trip=planned.trip, status="failed").order_by("-created_at").first()
    )
    assert (failure.kind, failure.branched_from_id) == ("branch", None)
    assert view["failure"] is None


def test_a_redelivered_branch_asks_once(planned):
    gateway = Gateway(branch_answer(planned))

    first = run(planned, gateway)
    second = run(planned, gateway)

    assert (first["reused"], second["reused"]) == (False, True)
    assert second["plan_id"] == first["plan_id"]
    assert len(gateway.answers) == 1
    assert Plan.objects.filter(trip=planned.trip, status="accepted").count() == 2


def test_two_branches_about_one_scope_with_different_goals_ask_two_calls(planned):
    """The goal and the memory parent are part of what a branch plan is known
    by (third round): two branches about one scope whose goals differ are two
    calls and two plans -- the second is not answered with the first's plan,
    which would ask the person the first branch's questions again."""
    gateway = Gateway(branch_answer(planned), branch_answer(planned, local="second"))

    first = run(planned, gateway, goal="Каким был вечер у воды?")
    second = run(planned, gateway, goal="Что было после того вечера?")

    assert (first["reused"], second["reused"]) == (False, False)
    assert second["plan_id"] != first["plan_id"]
    assert len(gateway.answers) == 2
    funnels = sorted(
        Plan.objects.filter(trip=planned.trip, status="accepted", kind="branch").values_list(
            "funnels__local_id", flat=True
        )
    )
    assert funnels == ["branch", "second"]


def _a_plan_row(trip, *, kind, branched_from, status="accepted", failure=None) -> Plan:
    """A plan row made by hand, for what the database refuses: the model
    writes a row once, and these tests are about the table's own rules."""
    versions = planning.versions_in_force(MODEL)
    return Plan.objects.create(
        trip=trip,
        revision=trips.revision_in_force(trip),
        status=status,
        kind=kind,
        branched_from=branched_from,
        input_hash="a" * 64 if status == "accepted" else "",
        model_call_ids=[str(UUID(int=1))] if status == "accepted" else [],
        model_id=versions.model_id,
        prompt_version=versions.prompt_version,
        config_version=versions.config_version,
        active_order=["funnel:branch"],
        backlog_order=[],
        failure=failure,
    )


def test_the_database_refuses_an_accepted_branch_that_names_no_plan(planned):
    """``knowledge_plan_branch``: a branch names the plan of the trip it
    departed from; an accepted one that names none is refused."""
    assert planning.in_force(planned.trip) is not None
    with pytest.raises(IntegrityError):
        _a_plan_row(planned.trip, kind="branch", branched_from=None)


def test_the_database_refuses_a_root_plan_that_names_a_plan(planned):
    """``knowledge_plan_branch``, the other side: a plan of the whole trip
    names no plan it departed from."""
    root = planning.in_force(planned.trip)
    with pytest.raises(IntegrityError):
        _a_plan_row(planned.trip, kind="root", branched_from=root)


def test_a_failed_targeted_row_is_the_branch_that_names_no_plan(planned):
    """The one branch that names no plan it departed from is a failed
    targeted attempt (third round): stamped as a branch, never the plan of
    the trip."""
    row = _a_plan_row(
        planned.trip,
        kind="branch",
        branched_from=None,
        status="failed",
        failure={"code": "branch_input", "message": "named", "problems": []},
    )
    assert (row.kind, row.branched_from_id, row.status) == ("branch", None, "failed")


def test_the_database_refuses_a_kind_that_is_neither_root_nor_branch(planned):
    """``knowledge_plan_kind``: a plan is the trip's or a branch."""
    with pytest.raises(IntegrityError):
        _a_plan_row(planned.trip, kind="side", branched_from=None)


def test_a_branch_without_a_plan_to_depart_from_is_refused_with_a_name(book):
    """The store refuses a branch while the trip has no plan in force with a
    name (third round) -- the database would refuse the row, and a writer
    that arrives without the plan is not left to the database's error."""
    versions = planning.versions_in_force(MODEL)
    with pytest.raises(ApiError) as caught:
        planning.apply_branch(
            book.trip,
            branch_answer(book, scope="topic:food"),
            scope=l3.Scope.of("topic", book.aliases["topic:food"]),
            new_goal=GOAL,
            parent_memory_ref="memory:none",
            model_call_ids=[UUID(int=1)],
            model_id=versions.model_id,
            prompt_version=versions.prompt_version,
            config_version=versions.config_version,
            spent_steps=4,
        )
    assert (caught.value.status, caught.value.code) == (409, "branch_without_plan")
    assert Plan.objects.filter(trip=book.trip, status="accepted").count() == 0


def test_the_versions_decide_what_is_asked_again(planned):
    gateway = Gateway(branch_answer(planned))
    versions = planning.versions_in_force(MODEL)
    run(planned, gateway)

    # Under other versions the same scope is planned again: nothing is reused.
    result = planning.apply_branch(
        planned.trip,
        branch_answer(planned),
        scope=l3.Scope.of("memory", planned.aliases["memory:m01"]),
        new_goal=GOAL,
        parent_memory_ref=planned.aliases["memory:m01"],
        model_call_ids=[UUID(int=1)],
        model_id=versions.model_id,
        prompt_version="f" * 64,
        config_version="e" * 64,
        spent_steps=4,
    )
    assert result.reused is False
    assert len(gateway.answers) == 1


# --- The fence of the runner (third round) --------------------------------------


def test_a_canceled_job_pays_nothing(planned):
    """The lease is honoured before the call is paid for (third round), as the
    extraction's handler honours it before every call: the job a stop canceled
    is running no more -- its worker makes no call, writes nothing, and says
    the lease was lost."""
    payload = branch_payload(planned)
    row = row_of(planned, payload)
    jobs.cancel(planned.trip, row.id)
    row = job_models.Job.objects.get(pk=row.pk)
    gateway = Gateway(branch_answer(planned))

    result = l3_targeted.make_targeted_handler(gateway, model_id=MODEL)(
        Job(trip=planned.trip, payload=payload, revision=row.revision).backed(row)
    )

    assert result.get("stopped") == "lease_lost"
    assert gateway.asked == []  # nothing was sent to the model
    assert Plan.objects.filter(trip=planned.trip, status="accepted").count() == 1


def test_a_worker_that_dies_between_the_call_and_the_apply_pays_nothing_again(planned, monkeypatch):
    """The answer of the branch is kept with the job before it is written
    (third round), as the extraction keeps a chunk's answer: a worker that
    dies there is followed by a redelivery that reads the checkpoint and
    applies it -- one paid call, one stored branch."""
    gateway = Gateway(branch_answer(planned))

    def dying_apply(*args, **kwargs):
        raise RuntimeError("the worker died here")

    monkeypatch.setattr(planning, "apply_branch", dying_apply)
    with pytest.raises(RuntimeError):
        run(planned, gateway)
    monkeypatch.undo()
    row = job_models.Job.objects.get(
        trip=planned.trip, operation=l3_targeted.TARGETED_OPERATION, status=Status.RUNNING
    )
    kept = (row.result or {}).get("branch")
    assert kept, "the answer of the branch stands with the job"
    assert gateway.calls == 1

    # The redelivery reads the checkpoint and writes what was paid for.
    again = Gateway(branch_answer(planned))
    handler = l3_targeted.make_targeted_handler(again, model_id=MODEL)
    row = job_models.Job.objects.get(pk=row.pk)
    result = handler(
        Job(trip=planned.trip, payload=dict(row.payload), revision=row.revision).backed(row)
    )
    assert again.calls == 0
    assert result["funnel_local_id"] == BRANCH
    branch_plan = Plan.objects.get(pk=result["plan_id"])
    assert (branch_plan.status, branch_plan.kind) == ("accepted", "branch")


# --- What a branch may not hold -----------------------------------------------


def test_a_branch_is_one_funnel_and_the_repair_hears_why(planned):
    twice = branch_answer(planned)
    twice["funnels"].append(visual("other", planned.aliases["memory:m01"], []))
    twice["active_order"] = ["funnel:branch", "funnel:other"]
    gateway = Repairing(twice, branch_answer(planned))

    result = run(planned, gateway)

    assert result["reused"] is False
    assert [problem["code"] for problem in gateway.repairs[0]] == ["branch_scope"]


def test_a_funnel_about_another_scope_is_refused(planned):
    elsewhere = branch_answer(planned)
    elsewhere["funnels"] = [visual(BRANCH, planned.aliases["topic:street"], [])]
    with pytest.raises(ApiError) as caught:
        run(planned, Gateway(elsewhere))
    assert [problem["code"] for problem in caught.value.details["problems"]] == ["branch_scope"]


def test_a_branch_funnel_is_not_named_like_the_plans_funnel(planned):
    """A branch funnel of a local id the plan in force already holds is
    refused: ``funnel:<id>`` would name two funnels, and the branch's own
    would lose (R12)."""
    colliding = branch_answer(planned, local="kitchen")
    with pytest.raises(ApiError) as caught:
        run(planned, Gateway(colliding))

    assert "branch_local_id" in [problem["code"] for problem in caught.value.details["problems"]]
    assert Plan.objects.filter(trip=planned.trip, status="accepted").count() == 1


def test_no_backlog_and_no_trip_context_in_a_branch(planned):
    """A branch holds no backlog and no trip context: the contract of a plan
    refuses what stands in no order, and the rules of a branch refuse what it
    was not asked about."""
    with_backlog = branch_answer(planned)
    with_backlog["backlog_order"] = ["funnel:extra"]
    with_context = branch_answer(planned)
    with_context["funnels"] = [context_funnel()]
    refused = []
    for answer in (with_backlog, with_context):
        with pytest.raises(ApiError) as caught:
            run(planned, Gateway(answer))
        refused.append([problem["code"] for problem in caught.value.details["problems"]])
    # ``empty_plan`` is a rule of ``main`` the lane's base lacked: a plan
    # that displays no funnel is refused -- a branch that carries only the
    # trip context is such a plan (main's ``l3`` stands whole).
    assert refused == [
        ["ref", "branch_scope"],
        ["scope", "empty_plan", "ref", "branch_scope", "branch_scope"],
    ]


def test_the_answer_is_checked_against_the_trip_as_well(planned):
    elsewhere = branch_answer(planned)
    elsewhere["funnels"][0]["steps"][0]["variants"][0]["options"][0]["claim_drafts"][0][
        "subject_ref"
    ] = "topic:nowhere"
    with pytest.raises(ApiError) as caught:
        run(planned, Gateway(elsewhere))
    assert [problem["code"] for problem in caught.value.details["problems"]] == ["ref"]


# --- What the runner does with it ---------------------------------------------


def enqueue(book, gateway, *, scope: str = "memory:m01", heroes: list = (), payload=None):
    """The branch job, as the dispatch of PR-14 asks for it: the handler of the
    branch registered over the stand-in gateway (what was registered is back
    when the helper returns), enqueued under the versions of L3. Under the
    eager runner its message runs at the commit."""
    versions = planning.versions_in_force(MODEL)
    before = dict(registry._handlers)
    registry._handlers[l3_targeted.TARGETED_OPERATION] = l3_targeted.make_targeted_handler(
        gateway, model_id=MODEL
    )
    try:
        job, _made = jobs.enqueue(
            book.trip,
            operation=l3_targeted.TARGETED_OPERATION,
            payload=payload
            if payload is not None
            else branch_payload(book, scope=scope, heroes=heroes),
            revision=book.trip.current_revision,
            prompt_version=versions.prompt_version,
            config_version=versions.config_version,
        )
    finally:
        registry._handlers.clear()
        registry._handlers.update(before)
    return job


@pytest.mark.django_db(transaction=True)
def test_the_whole_road_through_the_real_runner(planned):
    job = enqueue(planned, Gateway(branch_answer(planned)))

    job.refresh_from_db()
    assert job.status == Status.SUCCEEDED
    assert job.result["funnel_local_id"] == BRANCH
    assert Plan.objects.filter(trip=planned.trip, status="accepted").count() == 2
    # The same message delivered again is one job: claimed by nobody.
    assert runner.execute(job.id) is None
    assert Plan.objects.filter(trip=planned.trip, status="accepted").count() == 2


@pytest.mark.django_db(transaction=True)
def test_the_budget_refusing_the_call_pauses_the_job(planned):
    exhausted = ApiError("budget_exhausted", "The budget of the trip has no room.", 429)
    job = enqueue(planned, Gateway(exhausted))

    job.refresh_from_db()
    assert (job.status, job.reason, job.retryable) == (Status.PAUSED, exhausted.message, False)
    assert Plan.objects.filter(trip=planned.trip, status="accepted").count() == 1


def test_a_branch_for_a_revision_the_trip_left_keeps_nothing(planned):
    gateway = Gateway(branch_answer(planned))
    earlier = planned.trip.current_revision
    move_on(planned.trip)

    with pytest.raises(ApiError) as caught:
        run(planned, gateway, revision=earlier)

    assert caught.value.status == 409
    assert gateway.answers == []
    assert Plan.objects.filter(trip=planned.trip, status="accepted").count() == 1


def test_a_branch_without_a_plan_in_force_is_refused(book):
    """The trip is grouped but unplanned: nothing is asked, and the runner is
    told the conflict -- the branch stood under a plan that is not there."""
    with pytest.raises(ApiError) as caught:
        run(book, Gateway(branch_answer(book, scope="topic:food")), scope="topic:food")

    assert (caught.value.code, caught.value.status) == ("conflict", 409)


def test_the_failure_of_an_attempt_is_kept_for_the_trip(planned):
    broken = branch_answer(planned)
    broken["funnels"][0]["steps"][1]["variants"][0]["options"][0]["claim_drafts"][0][
        "subject_ref"
    ] = "topic:nowhere"

    with pytest.raises(ApiError):
        run(planned, Gateway(broken))

    failure = (
        Plan.objects.filter(trip=planned.trip, status="failed").order_by("-created_at").first()
    )
    assert failure is not None
    assert [problem["code"] for problem in failure.failure["problems"]] == ["ref"]
    # The failure of a targeted attempt is stamped as one (third round).
    assert (failure.kind, failure.branched_from_id) == ("branch", None)
    assert Plan.objects.filter(trip=planned.trip, status="accepted").count() == 1


# --- A hero whose photo is gone (R11) -------------------------------------------


def test_the_call_is_sent_the_goal_and_the_parent_the_action_named(planned):
    """The targeted call is sent the branch's own new information goal and its
    memory parent -- an independent goal and a parent of its own are what
    spec/01 asks a branch to name (R13)."""
    gateway = Gateway(branch_answer(planned))
    run(planned, gateway)

    context = json.loads(gateway.asked[0].user)
    assert context["new_goal"] == "Каким был вечер, о котором рассказали?"
    assert context["parent_memory_ref"] == planned.aliases["memory:m01"]


def test_a_branch_without_a_scope_or_a_goal_or_a_parent_is_refused_before_anything_is_read(planned):
    """The payload of a branch names its scope, its goal and its memory
    parent; their absence is a mistake of the caller, refused with the named
    422 the file already carries for an input the trip has moved from (third
    round) -- before anything is read and before the model is asked
    (spec/01:27, R13)."""
    gateway = Gateway(branch_answer(planned))
    for name in ("scope", "new_goal", "parent_memory_ref"):
        missing = branch_payload(planned)
        del missing[name]
        with pytest.raises(ApiError) as caught:
            l3_targeted.make_targeted_handler(gateway, model_id=MODEL)(
                Job(
                    trip=planned.trip,
                    payload=missing,
                    revision=planned.trip.current_revision,
                )
            )
        assert (caught.value.status, caught.value.code) == (422, "branch_input")
        assert name in caught.value.message
    assert gateway.asked == []  # the model was never asked


def test_a_scope_that_names_nothing_is_refused_before_anything_is_read(planned):
    """A scope that is there and names nothing -- here a kind no scope has --
    is the same mistake of the caller: the named 422 ``branch_input``, and not
    the bare ``ValueError`` the scope's parser raises, which the runner would
    retry for a mistake asking again would end the same way (the lows
    round)."""
    payload = branch_payload(planned)
    payload["scope"] = {"kind": "funnel", "ref": "funnel:nowhere"}
    gateway = Gateway(branch_answer(planned))
    with pytest.raises(ApiError) as caught:
        l3_targeted.make_targeted_handler(gateway, model_id=MODEL)(
            Job(trip=planned.trip, payload=payload, revision=planned.trip.current_revision)
        )
    assert (caught.value.status, caught.value.code) == (422, "branch_input")
    assert "scope" in caught.value.message
    assert gateway.asked == []  # the model was never asked


@pytest.mark.django_db(transaction=True)
def test_the_job_of_a_scope_that_names_nothing_fails_once(planned):
    """The scope that names nothing is the named 422 (the lows round): the job
    fails once with ``branch_input`` and is not retried -- the runner does not
    pay attempts on a mistake asking again would end the same way."""
    payload = branch_payload(planned)
    payload["scope"] = {"kind": "funnel", "ref": "funnel:nowhere"}
    gateway = Gateway(branch_answer(planned))
    job = enqueue(planned, gateway, payload=payload)

    job.refresh_from_db()
    assert (job.status, job.error_code, job.retryable) == (Status.FAILED, "branch_input", False)
    assert job.attempts == 1
    assert gateway.asked == []  # the model was never asked


@pytest.mark.django_db(transaction=True)
def test_the_job_of_a_payload_without_the_askings_fails_once(planned):
    """The absence of the goal or of the parent is the named 422 (third
    round): the job fails once with ``branch_input`` and is not retried --
    the runner does not pay attempts on a mistake asking again would end the
    same way."""
    payload = branch_payload(planned)
    del payload["new_goal"]
    gateway = Gateway(branch_answer(planned))
    job = enqueue(planned, gateway, payload=payload)

    job.refresh_from_db()
    assert (job.status, job.error_code, job.retryable) == (Status.FAILED, "branch_input", False)
    assert job.attempts == 1
    assert gateway.asked == []  # the model was never asked


def test_a_hero_whose_photo_is_gone_is_refused_with_a_name(planned):
    """The branch's input names the heroes chosen so far; a photo the trip no
    longer holds refuses the call with a name, before anything is sent -- no
    traceback, and no attempt is paid for asking again (R11). The dispatch
    then takes the fallback, as it does for any job that has ended for good
    (R3, proven there)."""
    gateway = Gateway(branch_answer(planned))
    with pytest.raises(ApiError) as caught:
        run(planned, gateway, heroes=["asset:" + str(uuid.uuid4())])

    assert (caught.value.status, caught.value.code) == (422, "branch_input")
    assert gateway.answers == []  # nothing was sent to the model
    failure = (
        Plan.objects.filter(trip=planned.trip, status="failed").order_by("-created_at").first()
    )
    assert failure is not None
    assert failure.failure["code"] == "branch_input"


@pytest.mark.django_db(transaction=True)
def test_the_job_of_a_gone_hero_ends_failed_and_named(planned):
    job = enqueue(planned, Gateway(branch_answer(planned)), heroes=["asset:" + str(uuid.uuid4())])

    job.refresh_from_db()
    assert (job.status, job.error_code, job.retryable) == (Status.FAILED, "branch_input", False)
    assert Plan.objects.filter(trip=planned.trip, status="accepted").count() == 1


def test_malformed_first_branch_funnel_is_reported(planned):
    scope = l3.Scope.of("memory", planned.aliases["memory:m01"])
    malformed = {"funnels": [None], "active_order": ["funnel:branch"], "backlog_order": []}
    problems = planning.branch_problems(malformed, scope)
    assert any(problem.code == "branch_scope" for problem in problems)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("scope", {"kind": "trip", "ref": "funnel:trip_context"}),
        ("scope", {"kind": "memory", "ref": 42}),
        ("scope", {"kind": "memory", "ref": "memory:" + "x" * 101}),
        ("new_goal", "x" * 501),
        ("new_goal", "A goal\u200b"),
        ("new_goal", " "),
        ("parent_memory_ref", 1),
        ("parent_memory_ref", None),
        ("parent_memory_ref", "memory:" + "x" * 101),
        ("parent_memory_ref", "memory:missing"),
        ("depth", False),
        ("depth", 0),
        ("depth", -1),
        ("depth", 3),
        ("depth", "1"),
        ("spent_steps", True),
        ("spent_steps", -1),
        ("spent_steps", "4"),
        ("selected_heroes", "asset:p01"),
        ("selected_heroes", [False]),
        ("selected_heroes", ["asset:" + "x" * 101]),
    ],
)
def test_malformed_targeted_payload_is_refused_before_payment(planned, field, value):
    payload = branch_payload(planned)
    payload[field] = value
    row = row_of(planned, payload)
    gateway = Gateway(branch_answer(planned))

    with pytest.raises(ApiError) as caught:
        l3_targeted.make_targeted_handler(gateway, model_id=MODEL)(row)

    assert (caught.value.status, caught.value.code) == (422, "branch_input")
    assert gateway.calls == 0
    assert not Plan.objects.filter(trip=planned.trip, kind="branch", status="accepted").exists()


@pytest.mark.parametrize("field", ("depth", "spent_steps"))
def test_missing_targeted_counter_is_refused_before_payment(planned, field):
    payload = branch_payload(planned)
    del payload[field]
    row = row_of(planned, payload)
    gateway = Gateway(branch_answer(planned))

    with pytest.raises(ApiError) as caught:
        l3_targeted.make_targeted_handler(gateway, model_id=MODEL)(row)

    assert (caught.value.status, caught.value.code) == (422, "branch_input")
    assert gateway.calls == 0


def test_a_topic_is_not_a_memory_parent(planned):
    payload = branch_payload(planned)
    payload["parent_memory_ref"] = planned.aliases["topic:street"]
    row = row_of(planned, payload)
    gateway = Gateway(branch_answer(planned))

    with pytest.raises(ApiError) as caught:
        l3_targeted.make_targeted_handler(gateway, model_id=MODEL)(row)

    assert (caught.value.status, caught.value.code) == (422, "branch_input")
    assert gateway.calls == 0


@pytest.mark.parametrize("operation", (l3_targeted.TARGETED_OPERATION, "l3", "l4"))
def test_earlier_targeted_job_blocks_payment(planned, operation):
    earlier = row_of(planned, branch_payload(planned, goal="An earlier goal"))
    earlier.operation = operation
    earlier.save(update_fields=["operation"])
    later = row_of(planned, branch_payload(planned, goal="A later goal"))
    now = timezone.now()
    earlier.started_at = now - timedelta(seconds=1)
    earlier.save(update_fields=["started_at"])
    later.started_at = now
    later.save(update_fields=["started_at"])
    gateway = Gateway(branch_answer(planned))

    with pytest.raises(ApiError) as caught:
        l3_targeted.make_targeted_handler(gateway, model_id=MODEL)(later)

    assert (caught.value.code, caught.value.status, caught.value.retryable) == ("busy", 429, True)
    assert caught.value.details["retry_after_seconds"] > 0
    assert gateway.calls == 0
    assert not Plan.objects.filter(trip=planned.trip, kind="branch").exists()


def test_targeted_payment_is_never_inside_a_transaction(planned):
    row = row_of(planned, branch_payload(planned))
    gateway = Gateway(branch_answer(planned))
    with transaction.atomic(), pytest.raises(RuntimeError, match="outside any transaction"):
        l3_targeted.make_targeted_handler(gateway, model_id=MODEL)(row)
    assert gateway.calls == 0


@pytest.fixture
def gateway_planned(trip, settings):
    from tests.l3 import answer as plan_answer
    from tests.test_gateway_completer import SNAPSHOT

    settings.MODEL_CONFIG_PATH = SNAPSHOT
    settings.RUNWARE_MODEL_L3 = "google:gemma@4-31b"
    book = Book(trip).begin()
    funnels = book.funnels("transitions.json")
    versions = planning.versions_in_force()
    planning.apply(
        book.trip,
        plan_answer(
            [funnels["kitchen"], funnels["street"]], active=["kitchen"], backlog=["street"]
        ),
        model_call_ids=[uuid.uuid4()],
        model_id=versions.model_id,
        prompt_version=versions.prompt_version,
        config_version=versions.config_version,
    )
    book.remember()
    return book


def test_revision_changes_before_payment(gateway_planned):
    from tests.test_gateway_transport import Scripted, answer
    from travelbook.gateway.completer import make_completer
    from travelbook.gateway.models import ModelCall

    book = gateway_planned
    row = row_of(book, branch_payload(book))
    transport = Scripted(answer(json.dumps(branch_answer(book))))
    completer = make_completer(transport=transport)

    def after_snapshot(prompt, **kwargs):
        move_on(book.trip)
        return completer(prompt, **kwargs)

    with pytest.raises(ApiError) as caught:
        l3_targeted.make_targeted_handler(after_snapshot)(row)

    assert (caught.value.code, caught.value.status) == ("conflict", 409)
    assert caught.value.details["expected_revision"] == row.revision
    assert transport.requests == []
    assert not ModelCall.objects.filter(job=row).exists()
    assert not Plan.objects.filter(trip=book.trip, kind="branch").exists()


def test_revision_changes_before_repair(gateway_planned):
    from tests.test_gateway_completer import NOT_JSON
    from tests.test_gateway_transport import Scripted, answer
    from travelbook.gateway.completer import make_completer
    from travelbook.gateway.models import ModelCall

    book = gateway_planned
    row = row_of(book, branch_payload(book))

    class MovesRevision(Scripted):
        def complete(self, request):
            if not self.requests:
                move_on(book.trip)
            return super().complete(request)

    transport = MovesRevision(answer(NOT_JSON), answer(json.dumps(branch_answer(book))))
    with pytest.raises(ApiError) as caught:
        l3_targeted.make_targeted_handler(make_completer(transport=transport))(row)

    assert (caught.value.code, caught.value.status) == ("conflict", 409)
    assert caught.value.details["expected_revision"] == row.revision
    assert len(transport.requests) == 1
    assert ModelCall.objects.filter(job=row).count() == 1
    assert not Plan.objects.filter(trip=book.trip, kind="branch").exists()


def test_paid_refusal_is_terminal(gateway_planned, monkeypatch):
    from tests.test_gateway_completer import NOT_JSON
    from tests.test_gateway_transport import Scripted, answer
    from travelbook.gateway.completer import make_completer
    from travelbook.gateway.models import ModelCall

    book = gateway_planned
    payload = branch_payload(book)
    transport = Scripted(answer(NOT_JSON), answer(NOT_JSON))
    operation = l3_targeted.TARGETED_OPERATION
    versions = planning.versions_in_force()
    row = job_models.Job.objects.create(
        trip=book.trip,
        operation=operation,
        revision=book.trip.current_revision,
        input_hash=jobs.input_hash(payload),
        prompt_version=versions.prompt_version,
        config_version=versions.config_version,
        payload=payload,
        max_attempts=4,
    )
    refusals = []

    def recording(handler):
        def run_and_record(job):
            try:
                return handler(job)
            except ApiError as error:
                refusals.append((error.code, error.status, error.retryable))
                raise

        return run_and_record

    monkeypatch.setitem(
        registry._handlers,
        operation,
        recording(l3_targeted.make_targeted_handler(make_completer(transport=transport))),
    )
    assert runner.execute(row.pk) == Status.FAILED
    row.refresh_from_db()
    assert (row.status, row.error_code, row.retryable, row.retry_after) == (
        Status.FAILED,
        "invalid_contract",
        False,
        None,
    )
    assert len(transport.requests) == 2
    assert runner.execute(row.pk) is None

    again = Scripted(answer(json.dumps(branch_answer(book))))
    monkeypatch.setitem(
        registry._handlers,
        operation,
        recording(l3_targeted.make_targeted_handler(make_completer(transport=again))),
    )
    jobs.retry(book.trip, row.pk)
    row.refresh_from_db()
    assert (row.status, row.error_code, row.retryable, row.retry_after) == (
        Status.FAILED,
        "attempts_exhausted",
        False,
        None,
    )
    assert row.attempts == 2
    assert refusals == [
        ("invalid_contract", 422, False),
        ("attempts_exhausted", 422, False),
    ]
    assert again.requests == []
    assert ModelCall.objects.filter(job=row).count() == 2
    assert not Plan.objects.filter(trip=book.trip, kind="branch", status="accepted").exists()
    # Both paid attempts use the same JSON frame, also part of the call identity.
    assert [request.response_format for request in transport.requests] == [
        {"type": "json_object"},
        {"type": "json_object"},
    ]


@pytest.mark.parametrize("before", ("initial", "repair"))
@pytest.mark.parametrize("operation", ("l3", "l4", l3_targeted.TARGETED_OPERATION))
def test_earlier_job_appears_after_snapshot(gateway_planned, before, operation):
    from tests.test_gateway_completer import NOT_JSON
    from tests.test_gateway_transport import Scripted, answer
    from travelbook.gateway.completer import make_completer
    from travelbook.gateway.models import ModelCall

    book = gateway_planned
    row = row_of(book, branch_payload(book))
    earlier = row_of(book, branch_payload(book, goal="Earlier live job"))
    earlier.operation = operation
    earlier.save(update_fields=["operation"])
    now = timezone.now()
    row.started_at = now
    row.save(update_fields=["started_at"])
    # The earlier job is initially invisible to running_before.
    earlier.started_at = now + timedelta(seconds=1)
    earlier.save(update_fields=["started_at"])

    def appear():
        earlier.started_at = now - timedelta(seconds=1)
        earlier.save(update_fields=["started_at"])

    class AppearsDuringPayment(Scripted):
        def complete(self, request):
            if before == "repair" and not self.requests:
                appear()
            return super().complete(request)

    transport = AppearsDuringPayment(answer(NOT_JSON), answer(json.dumps(branch_answer(book))))
    completer = make_completer(transport=transport)

    def after_snapshot(prompt, **kwargs):
        if before == "initial":
            appear()
        return completer(prompt, **kwargs)

    with pytest.raises(ApiError) as caught:
        l3_targeted.make_targeted_handler(after_snapshot)(row)
    assert (caught.value.code, caught.value.status, caught.value.retryable) == ("busy", 429, True)
    expected = 0 if before == "initial" else 1
    assert len(transport.requests) == expected
    assert ModelCall.objects.filter(job=row).count() == expected
    assert not Plan.objects.filter(trip=book.trip, kind="branch").exists()


@pytest.mark.parametrize("value", (None, 42, False, [], "memory:" + "x" * 101))
def test_branch_reference_parsers_refuse_invalid_type_or_length(value):
    with pytest.raises(ValueError):
        Ref.parse(value)
    with pytest.raises(ValueError):
        l3.Scope.of("memory", value)


def test_branch_reference_parsers_accept_maximum_length():
    # The wire contract permits 100 identifier characters, not 101.
    assert ID_MAX_LENGTH == 100
    assert REF_MAX_LENGTH == 112
    value = "memory:" + "x" * 100
    assert len(value) == 107
    assert str(Ref.parse(value)) == value
    assert l3.Scope.of("memory", value).ref == value


def test_branch_parent_can_be_a_memory_outside_its_scope(planned):
    parent = planned.aliases["memory:m01"]
    gateway = Gateway(branch_answer(planned, scope="topic:street"))
    result = run(planned, gateway, scope="topic:street")
    assert result["funnel_local_id"] == BRANCH
    context = json.loads(gateway.asked[0].user)
    assert context["parent_memory_ref"] == parent
    assert context["scope"]["ref"] == planned.aliases["topic:street"]
    assert context["scope"]["ref"] != parent


def test_targeted_payload_accepts_positive_boundaries(planned):
    payload = branch_payload(planned, depth=2, spent=0, goal="g" * 500)
    row = row_of(planned, payload)
    gateway = Gateway(branch_answer(planned))
    result = l3_targeted.make_targeted_handler(gateway, model_id=MODEL)(row)
    assert result["funnel_local_id"] == BRANCH
    assert len(gateway.answers) == 1


@pytest.mark.parametrize("kind", ("memory", "topic", "funnel", "asset"))
def test_branch_reference_parser_contract_limits(kind):
    value = f"{kind}:" + "x" * 100
    assert str(Ref.parse(value)) == value
    with pytest.raises(ValueError):
        Ref.parse(value + "x")
    if kind in ("memory", "topic"):
        assert l3.Scope.of(kind, value).ref == value
        with pytest.raises(ValueError):
            l3.Scope.of(kind, value + "x")


@pytest.mark.parametrize("snapshot_includes_foreign", (False, True))
def test_targeted_parent_must_resolve_in_its_own_trip(
    planned, monkeypatch, snapshot_includes_foreign
):
    another = trips.create_trip(planned.trip.owner, language="ru", consent=True)
    foreign = Book(another).begin()
    memory = foreign.remember()
    parent = foreign.aliases["memory:m01"]
    assert memory.trip_id == another.pk
    assert another.pk != planned.trip.pk
    assert parent != planned.aliases["memory:m01"]

    if snapshot_includes_foreign:
        # Membership alone is not the ownership fence: independently check
        # the parent even if a future snapshot producer broadens its inputs.
        snapshot = planning.snapshot

        def contaminated(*args, **kwargs):
            found = snapshot(*args, **kwargs)
            return replace(found, memories=found.memories | {parent})

        monkeypatch.setattr(planning, "snapshot", contaminated)

    payload = branch_payload(planned)
    payload["parent_memory_ref"] = parent
    row = row_of(planned, payload)
    gateway = Gateway(branch_answer(planned))

    with pytest.raises(ApiError) as caught:
        l3_targeted.make_targeted_handler(gateway, model_id=MODEL)(row)

    assert (caught.value.code, caught.value.status) == ("branch_input", 422)
    assert gateway.calls == 0
    assert not Plan.objects.filter(trip=planned.trip, kind="branch", status="accepted").exists()
