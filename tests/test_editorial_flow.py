"""The flow of a generation: plan, every unit, the review, and what follows
it -- read from the rows, bounded by the settings, and asking nothing twice.

The handlers are registered with the stand-in registry of PR-05 and run by
the stand-in runner (``tests/jobs_standin.py``); the snapshot is the one the
builder of PR-15 will hand over, as a stand-in returns it; the model is the
scripted completer. The plan, the writings and the review answers are the
synthetic ones of the handoff's own example and hand-made issues: nobody's
memories, and never the output of a live model.
"""

import json
import uuid
from types import SimpleNamespace

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction

from tests import handoff, jobs_standin
from tests import test_editorial_written as written
from tests.test_editorial_review import (
    CLEAN,
    QUOTE_NOT_SAID,
    QUOTE_SAID,
    hand_said,
    issue,
    review,
)
from travelbook.core import config
from travelbook.core.clock import iso
from travelbook.core.errors import ApiError, throttled
from travelbook.editorial import flow, manuscript, reviewing, services, writing
from travelbook.editorial.assembly import build_input
from travelbook.editorial.models import Approval, EditorialPlan, Manuscript, Review
from travelbook.editorial.refs import unit_ref
from travelbook.editorial.snapshot import Snapshot
from travelbook.trips import services as trips_services
from travelbook.trips.models import Trip

pytestmark = pytest.mark.django_db(transaction=True)

DONE, FAILED, QUEUED, STALE, RUNNING, PAUSED = (
    "succeeded",
    "failed",
    "queued",
    "stale",
    "running",
    "paused",
)


@pytest.fixture(autouse=True)
def stands(monkeypatch):
    return jobs_standin.install(monkeypatch)


class Material:
    """A trip whose snapshot records exist, before anything is planned."""

    def __init__(self, world, trip, plan=None, snapshot=None):
        raw = snapshot if snapshot is not None else written.a_sparse_snapshot()
        self.trip = trip
        self.aliases = written.let_exist(world, trip, raw)
        self.snapshot = handoff.substitute(raw, self.aliases)
        self.plan = handoff.substitute(plan or written.sparse_plan(), self.aliases)


@pytest.fixture
def material(world, trip) -> Material:
    return Material(world, trip)


class Run:
    """The flow of one trip, driven through the registered handlers as the
    runner would run them."""

    def __init__(self, stands, material: Material):
        self.stands, self.queue, self.material = stands, stands.queue, material
        self.trip = material.trip
        self.model = jobs_standin.Scripted()
        flow.register_handlers(self.model, lambda *_: material.snapshot, registry=stands.registry)

    def start(self):
        job, _created = self.stands.jobs.enqueue(
            self.trip, operation="l5_plan", revision=self.trip.current_revision
        )
        return job

    def unit(self, local_id: str):
        """A unit of the plan in force, by its place in the plan of the fixture."""
        return services.ordered_units(services.current_plan(self.trip))[int(local_id[1:]) - 1]

    def ref(self, local_id: str) -> str:
        return str(unit_ref(self.unit(local_id)))

    def plan(self, *outputs: dict) -> None:
        self.model.feed("l5_plan", "global", *outputs)

    def write(self, local_id: str, *outputs) -> None:
        ref = self.ref(local_id)
        self.model.feed(
            "l5_write",
            ref,
            *[
                output
                if isinstance(output, BaseException)
                else handoff.substitute(output, {"unit:" + local_id: ref})
                for output in outputs
            ],
        )

    def review(self, *outputs: dict) -> None:
        units = services.ordered_units(services.current_plan(self.trip))
        names = {f"unit:u{index + 1:02d}": str(unit_ref(unit)) for index, unit in enumerate(units)}
        self.model.feed("l5_review", "global", *(handoff.substitute(one, names) for one in outputs))

    def jobs(self, operation=None) -> list:
        return self.queue.of(self.trip, operation)

    def repairs(self) -> list:
        return [job for job in self.jobs("l5_write") if "repair_of" in job.payload]

    def run(self, job):
        return self.queue.run(job)

    def drain(self) -> int:
        return self.queue.drain()

    def state(self) -> dict:
        return services.manuscript_state(self.trip)

    def asked(self, operation: str) -> list:
        return [selector for asked, selector in self.model.asked if asked == operation]

    def to_the_review(self, *, second=None, plan=None) -> None:
        """The plan is made, both units are written, the review is queued."""
        self.plan(plan or self.material.plan)
        self.run(self.start())
        self.write("u01", written.the_first())
        self.write("u02", second or written.the_second())
        for job in self.jobs("l5_write"):
            self.run(job)
        assert [job.status for job in self.jobs()[:3]] == [DONE] * 3
        assert len(self.jobs("l5_review")) == 1

    def reviews(self) -> list:
        return self.jobs("l5_review")


def another_title() -> dict:
    """The second unit as the handoff wrote it, with another title: a text
    that is not the one it replaces."""
    later = written.the_second()
    later["blocks"][0]["text"] = "Еда и улицы"
    return later


def a_third_title() -> dict:
    """The second unit with a third title: another text again, so that a
    second repair does not write the very words the first did -- the same
    words written again are not reviewed again."""
    later = written.the_second()
    later["blocks"][0]["text"] = "Еда, улицы и люди"
    return later


class Fresh:
    """A completer that answers every question anew: a new call with a new id
    each time, never a replay of a stored answer. A redelivered job that
    reaches it asks the model again and pays again -- exactly what the
    redelivery tests must not see."""

    def __init__(self, answer):
        self.answer = answer  # (prompt) -> the output dict of the call
        self.asked: list[tuple[str, str]] = []

    def __call__(self, prompt, *, trip, job=None, schema=None, validate=None, still_held=None):
        self.asked.append((prompt.operation, prompt.selector))
        output = self.answer(prompt)
        problems = list(validate(output))
        assert not problems, problems
        return SimpleNamespace(data=output, model_call_id=uuid.uuid4())


def citing_the_protected(output: dict | None = None) -> dict:
    """A writing whose last text cites the protected answer as well as what
    it cited before."""
    found = output if output is not None else written.the_second()
    found["blocks"][-1]["source_refs"] = [*found["blocks"][-1]["source_refs"], "answer:a04"]
    return found


def protected_by_both(world, trip, stands) -> Run:
    """A flow whose snapshot protects an answer both units may cite. The
    writer forces no text to cite it (PR-17: a source two units may cite is
    no unit's alone), so a text can leave it out and the review finds that."""
    snapshot = written.a_sparse_snapshot()
    snapshot["protected_refs"].append("answer:a04")
    plan = written.sparse_plan()
    for unit in plan["units"]:
        unit["source_refs"].append("answer:a04")
    return Run(stands, Material(world, trip, plan, snapshot))


@pytest.fixture
def runner(stands, material) -> Run:
    return Run(stands, material)


def test_the_flow_from_the_plan_to_a_ready_text_asks_each_step_once_and_nothing_twice(runner):
    run = runner
    run.plan(run.material.plan)
    run.run(run.start())
    first, second = run.ref("u01"), run.ref("u02")
    assert run.asked("l5_plan") == ["global"]
    assert [(job.operation, job.payload) for job in run.jobs("l5_write")] == [
        ("l5_write", {"unit_ref": first}),
        ("l5_write", {"unit_ref": second}),
    ]
    run.write("u01", written.the_first())
    run.write("u02", written.the_second())
    for job in run.jobs("l5_write"):
        run.run(job)
    assert run.asked("l5_write") == [first, second]
    plan = services.current_plan(run.trip)
    (review_job,) = run.reviews()
    assert review_job.payload == {"plan_id": str(plan.id), "after": 0}
    # The review is asked only now that every unit has its text.
    assert run.asked("l5_review") == []
    run.review(CLEAN)
    run.run(review_job)
    state = run.state()
    assert (state["status"], state["ready"], state["complete"]) == ("ready", True, True)
    assert state["review"]["issues"] == [] and state["review"]["missing_protected"] == []
    assert state["rounds"] == {
        "repairs": {"limit": 1, "units": {first: 0, second: 0}},
        "replans": {"used": 0, "limit": 1},
    }
    assert state["flow"] == {
        "status": "done",
        "step": None,
        "pending": 0,
        "failed": None,
        "paused": None,
    }
    assert review_job.result["state"] == "ready"
    assert (len(run.model.asked), len(run.jobs())) == (4, 4)

    # Every job delivered again -- against a completer that answers anew with
    # a different plan and different words, as a gateway that never replays a
    # stored answer would: the guards find the effects by their inputs, and
    # nothing is asked a second time and nothing is stored twice.
    fresh = Fresh(lambda prompt: a_different_answer(run, prompt))
    flow.register_handlers(fresh, lambda *_: run.material.snapshot, registry=run.stands.registry)
    for job in list(run.jobs()):
        run.run(job)
    assert fresh.asked == []
    assert len(run.jobs()) == 4 and [job.status for job in run.jobs()] == [DONE] * 4
    assert (EditorialPlan.objects.count(), Manuscript.objects.count()) == (1, 2)
    assert Review.objects.count() == 1
    assert written.everything_stored(run.trip) == written.BOTH_UNITS
    assert run.state()["ready"] is True


def a_different_answer(run, prompt) -> dict:
    """A different answer of each kind: a plan under another title, the units
    written differently, a review that finds a fault. A guard that lets one
    through asks the model again, and the counts of the rows show it."""
    if prompt.operation == "l5_plan":
        return {**run.material.plan, "title": "Другой план книги"}
    if prompt.operation == "l5_write":
        units = services.ordered_units(services.current_plan(run.trip))
        local = f"unit:u{[str(unit_ref(unit)) for unit in units].index(prompt.selector) + 1:02d}"
        output = written.the_first() if local == "unit:u01" else another_title()
        return handoff.substitute(output, {local: prompt.selector})
    return review(issue("voice", severity="minor"))


def test_a_plan_job_that_runs_again_pays_for_no_second_plan(runner):
    """The plan is found by its input before the completer is asked: a job
    that runs again -- with a completer that answers anew, as a gateway that
    never replays a stored answer would -- makes one paid call, one plan, and
    the same write jobs."""
    run = runner
    run.plan(run.material.plan)
    first = run.run(run.start())
    assert first.status == DONE and len(run.jobs("l5_write")) == 2
    writes = [job.id for job in run.jobs("l5_write")]
    assert (EditorialPlan.objects.count(), len(run.model.asked)) == (1, 1)

    fresh = Fresh(lambda _prompt: {**run.material.plan, "title": "Другой план книги"})
    flow.register_handlers(fresh, lambda *_: run.material.snapshot, registry=run.stands.registry)
    again = run.run(run.jobs("l5_plan")[0])
    assert again.result["plan_id"] == first.result["plan_id"]
    # The units have no text yet: their jobs are still the ones queued, and
    # asking for them again is one job, as it was.
    assert again.result["writes"] == [str(job.id) for job in run.jobs("l5_write")]
    assert fresh.asked == []  # the second plan was never asked for
    assert EditorialPlan.objects.count() == 1
    assert [job.id for job in run.jobs("l5_write")] == writes


def test_a_replan_job_that_runs_again_makes_no_third_plan(world, trip, stands):
    """The replan, too, is found by what it names before anything is asked:
    the plan that superseded the plan of the review the job names is the one
    it made, and nothing is paid and nothing queued twice."""
    run = protected_by_both(world, trip, stands)
    to_the_replan(run)
    plans_before = list(EditorialPlan.objects.order_by("number"))
    assert [plan.number for plan in plans_before] == [1, 2]
    (replan,) = [job for job in run.jobs("l5_plan") if "replan_of" in job.payload]
    fresh = Fresh(lambda _prompt: {**run.material.plan, "title": "Третий план книги"})
    flow.register_handlers(fresh, lambda *_: run.material.snapshot, registry=run.stands.registry)
    again = run.run(replan)
    assert again.result["replan_of"] == replan.payload["replan_of"]
    assert again.result["writes"] == []  # the units of the new plan have their text
    assert fresh.asked == []
    assert list(EditorialPlan.objects.order_by("number")) == plans_before


def test_the_review_is_one_job_for_one_text_and_a_text_is_reviewed_once(runner):
    """Both units ask for the review as the manuscript becomes complete, and
    a write job delivered again asks once more: for one text it is one job.
    Should a runner make a second job for that text all the same, the job
    finds the review and asks nothing."""
    run = runner
    run.to_the_review()
    (queued,) = run.reviews()
    again, created = run.stands.jobs.enqueue(
        run.trip, operation="l5_review", payload=dict(queued.payload), revision=1
    )
    assert created is False and again is queued
    (first,) = [job for job in run.jobs("l5_write") if job.payload["unit_ref"] == run.ref("u01")]
    run.run(first)  # delivered again, now that the text is complete
    assert len(run.reviews()) == 1 and run.asked("l5_review") == []
    run.review(CLEAN)
    run.stands.jobs.enqueue(  # the twin a runner that keys otherwise would make
        run.trip,
        operation="l5_review",
        payload={**queued.payload, "twin": "yes"},
        revision=1,
    )
    run.drain()
    assert run.asked("l5_review") == ["global"] and Review.objects.count() == 1
    assert [job.result["state"] for job in run.reviews()] == ["ready", "ready"]


# --- A curable issue: one repair, then the review again ---------------------------------------


def test_a_curable_issue_is_repaired_once_with_the_issues_and_reviewed_again(runner):
    run = runner
    run.to_the_review()
    first, second = run.ref("u01"), run.ref("u02")
    run.review(review(issue("repetition", severity="major")), CLEAN)
    run.write("u02", another_title())
    run.drain()
    state = run.state()
    assert (state["status"], state["ready"]) == ("ready", True)
    assert run.model.asked == [
        ("l5_plan", "global"),
        ("l5_write", first),
        ("l5_write", second),
        ("l5_review", "global"),
        ("l5_write", second),
        ("l5_review", "global"),
    ]
    (repair,) = run.repairs()
    review_one = Review.objects.order_by("number").first()
    assert repair.payload["repair_of"] == str(review_one.id)
    assert repair.payload["issues"][0]["code"] == "repetition"
    assert "must_cite" in repair.payload and repair.payload["must_cite"] == []
    # The writer was told the issue as data, under the text spec it is about.
    told = json.loads(run.model.prompts[4].user)
    assert [row["code"] for row in told["review_issues"]] == ["repetition"]
    assert told["review_issues"][0]["text_spec_local_id"] == "story"
    assert told["unit"]["unit_ref"] == second
    assert "review_issues" not in json.loads(run.model.prompts[1].user)
    written_again = manuscript_of(run.unit("u02"))
    assert (written_again.number, written_again.answers_id) == (2, review_one.id)
    assert state["rounds"]["repairs"]["units"] == {first: 0, second: 1}
    assert (state["review"]["number"], state["rounds"]["replans"]) == (2, {"used": 0, "limit": 1})
    assert Review.objects.count() == 2


def manuscript_of(unit):
    from travelbook.editorial.manuscript import manuscript_of as in_force

    return in_force(unit)


def test_a_first_write_delivered_after_the_repair_is_done_and_asks_nothing(runner):
    """The step is done when a write of the unit answers the review the job is
    for -- not when the write in force does: a first-write job redelivered
    after its unit was repaired must not write again, or it would pay twice
    and sweep the repair away."""
    run = runner
    run.to_the_review()
    run.review(review(issue("repetition", severity="major")), CLEAN)
    run.write("u02", another_title())
    run.drain()
    review_one = Review.objects.order_by("number").first()
    repaired = manuscript_of(run.unit("u02"))
    assert (repaired.number, repaired.answers_id) == (2, review_one.id)
    (first_write,) = [
        job
        for job in run.jobs("l5_write")
        if job.payload.get("unit_ref") == run.ref("u02") and "repair_of" not in job.payload
    ]
    fresh = Fresh(
        lambda _prompt: handoff.substitute(written.the_second(), {"unit:u02": run.ref("u02")})
    )
    flow.register_handlers(fresh, lambda *_: run.material.snapshot, registry=run.stands.registry)
    stored_before = Manuscript.objects.count()
    run.run(first_write)
    assert fresh.asked == []
    assert Manuscript.objects.count() == stored_before
    assert manuscript_of(run.unit("u02")) == repaired  # the repair is in force still


def test_a_second_critical_issue_on_the_same_unit_ends_the_review_done_and_the_text_blocked(
    runner,
):
    """A critical remark of the model that no repair left can cure does not
    fail the step: the review is kept, the text stands blocked on the word of
    the model alone, and the page and the approval answer for it."""
    run = runner
    run.to_the_review()
    run.review(review(issue("unsupported_fact")), review(issue("contradiction")))
    run.write("u02", another_title())
    run.drain()
    first, second = run.reviews()
    assert (first.status, second.status) == (DONE, DONE)
    assert second.result["state"] == "blocked" and second.result["proven"] is False
    state = run.state()
    assert (state["status"], state["ready"]) == ("blocked", False)
    assert state["blocked"]["proven"] is False
    assert state["blocked"]["review_id"] == str(Review.objects.order_by("-number").first().id)
    assert [(row["code"], row["unit_ref"]) for row in state["blocked"]["issues"]] == [
        ("contradiction", run.ref("u02"))
    ]
    # The remarks the approval must name, each with its place in the review.
    assert [(remark["id"], remark["code"]) for remark in state["review"]["remarks"]] == [
        (0, "contradiction")
    ]
    assert len(run.repairs()) == 1  # written again once, and no second time
    assert Manuscript.objects.count() == 3
    assert state["rounds"]["repairs"]["units"][run.ref("u02")] == 1
    # The step is not failed: nothing here is offered a retry.
    assert state["flow"]["failed"] is None
    # No acknowledgement, no approval.
    with pytest.raises(ApiError) as caught:
        services.approve(run.trip, user=run.trip.owner, idempotency_key="ok-1")
    assert (caught.value.code, caught.value.status) == ("critical_unacknowledged", 409)
    assert caught.value.details["acknowledge_issues"] == [0]
    assert Approval.objects.count() == 0


def test_an_issue_that_is_not_critical_and_cannot_be_repaired_any_more_stays_a_warning(runner):
    run = runner
    run.to_the_review()
    run.review(
        review(issue("generic_filler", severity="major")), review(issue("voice", severity="minor"))
    )
    run.write("u02", another_title())
    run.drain()
    state = run.state()
    assert (state["status"], state["ready"]) == ("ready", True)
    assert [(row["code"], row["severity"]) for row in state["review"]["issues"]] == [
        ("voice", "minor")
    ]
    assert len(run.repairs()) == 1 and [job.status for job in run.reviews()] == [DONE, DONE]


def test_a_review_with_minor_issues_alone_buys_no_rewrite_and_one_review(runner):
    """A minor remark never buys a rewrite of its unit: the text was ready
    already, with the remark left as a warning for the human gate."""
    run = runner
    run.to_the_review()
    run.review(review(issue("voice", severity="minor")))
    run.drain()
    assert run.repairs() == []
    assert run.asked("l5_review") == ["global"]
    state = run.state()
    assert (state["status"], state["ready"]) == ("ready", True)
    assert [row["severity"] for row in state["review"]["issues"]] == ["minor"]
    assert Manuscript.objects.count() == 2


def test_a_repair_that_writes_the_very_same_text_is_not_reviewed_again(runner):
    """text_hash names the text itself, not the write that holds it: the same
    words written again are the same text, and are not reviewed twice."""
    run = runner
    run.to_the_review()
    run.review(review(issue("repetition", severity="major")), CLEAN)
    run.write("u02", written.the_second())  # the repair writes the very same words
    run.drain()
    assert run.asked("l5_review") == ["global"] and Review.objects.count() == 1
    assert Manuscript.objects.count() == 3  # written once, written again the same way
    state = run.state()
    assert (state["status"], state["ready"], state["review"]["number"]) == ("ready", True, 1)


def test_a_reordering_of_a_block_s_citations_costs_no_review(runner):
    """What a block cites is part of what a review read; the ORDER of its
    references is not: the same text with the same citations in another order
    is the text its review read, and no second review is paid for it."""
    run = runner
    run.to_the_review()
    run.review(review(issue("repetition", unit="u01", spec="note", severity="major")), CLEAN)
    reordered = written.the_first()
    reordered["blocks"][1]["source_refs"] = ["answer:a02", "answer:a01"]
    run.write("u01", reordered)  # the repair cites the same answers, the other way round
    run.drain()
    assert run.asked("l5_review") == ["global"] and Review.objects.count() == 1
    state = run.state()
    assert (state["status"], state["ready"], state["review"]["number"]) == ("ready", True, 1)


# --- Protected content ------------------------------------------------------------------------


def to_a_written_book(run: Run, *, second=None) -> None:
    """The plan is made by the flow and both units are written, each by its
    own job; the review is queued."""
    run.plan(run.material.plan)
    run.run(run.start())
    run.write("u01", written.the_first())
    run.write("u02", second or written.the_second())
    for job in run.jobs("l5_write"):
        run.run(job)
    assert [job.status for job in run.jobs("l5_write")] == [DONE, DONE]


def both_repaired(run: Run) -> None:
    """The answers of the two repairs: the first unit keeps its text, the
    second is written again without the protected answer."""
    run.write("u01", written.the_first())
    run.write("u02", written.the_second())


def test_a_protected_source_no_text_cites_is_cited_by_the_repair_that_must_cite_it(
    world, trip, stands
):
    """The writer forces nothing on a source two units may cite, so a text can
    leave it out (PR-17). The review finds it, and the repair that carries it
    has to cite it."""
    run = protected_by_both(world, trip, stands)
    to_a_written_book(run)
    first = run.ref("u01")
    plan = services.current_plan(trip)
    assert manuscript.uncited_protected(plan, run.material.snapshot) != []
    run.review(CLEAN, CLEAN)
    before = run.state()
    assert before["review"] is None
    run.write("u01", citing_the_protected(written.the_first()))
    run.drain()
    state = run.state()
    assert (state["status"], state["ready"]) == ("ready", True)
    (repair,) = run.repairs()
    assert (repair.payload["unit_ref"], repair.payload["must_cite"]) == (first, ["answer:a04"])
    assert [row["code"] for row in repair.payload["issues"]] == ["missing_protected"]
    told = json.loads([row for row in run.model.prompts if row.operation == "l5_write"][-1].user)
    assert told["must_cite"] == ["answer:a04"]
    found = Review.objects.order_by("number").first()
    [issue_found] = found.issues
    assert (issue_found["origin"], issue_found["proven"], found.missing) == (
        "code",
        True,
        ["answer:a04"],
    )
    # The repair cites the answer without changing the words of the text: the
    # citations are part of what a review reads (PR-18, fourth round), so the
    # round asked its own review and the state reads that one -- nothing still
    # missing -- while the first row keeps what it said when it ran.
    assert state["review"]["missing_protected"] == [] and state["review"]["number"] == 2
    assert found.missing == ["answer:a04"] and before["ready"] is False


def test_a_repair_that_does_not_cite_what_it_must_fails_and_is_not_stored(world, trip, stands):
    run = protected_by_both(world, trip, stands)
    to_a_written_book(run)
    run.review(CLEAN)
    run.write("u01", written.the_first())  # the repair cites nothing new
    run.drain()
    (repair,) = run.repairs()
    assert repair.status == FAILED and repair.error["code"] == "invalid_contract"
    assert {row["code"] for row in repair.error["details"]["problems"]} == {"protected"}
    state = run.state()
    assert state["status"] == "failed" and state["flow"]["failed"]["operation"] == "l5_write"
    assert Manuscript.objects.count() == 2 and len(run.reviews()) == 1
    assert run.asked("l5_review") == ["global"]


def to_the_replan(run: Run) -> None:
    """Both units are repaired once for an issue of their own, and the repair
    of the second unit leaves the protected answer out. That repair drops the
    citation its review had read, so the text in force is another one and the
    round asks its own review (PR-18, fourth round); that review's decision,
    read with the repairs made, sends the protected answer to a new plan,
    which no unit may repair for."""
    run.plan(run.material.plan, run.material.plan)
    to_a_written_book(run, second=citing_the_protected())
    run.review(
        review(issue("unsupported_fact", unit="u01", spec="note"), issue("repetition")),
        CLEAN,  # the round's own review, after the citation changed
    )
    run.run(run.reviews()[0])
    both_repaired(run)
    for job in run.repairs():
        run.run(job)
    assert [job.status for job in run.repairs()] == [DONE, DONE]
    run.run(run.reviews()[-1])  # the answer is uncited and neither unit may be repaired
    (replan,) = [job for job in run.jobs("l5_plan") if "replan_of" in job.payload]
    run.run(replan)
    run.write("u01", written.the_first())
    run.write("u02", citing_the_protected())
    for job in run.jobs("l5_write"):
        if job.status == QUEUED:
            run.run(job)


def test_a_source_only_a_new_plan_can_cure_brings_one_replan_and_then_a_ready_text(
    world, trip, stands
):
    run = protected_by_both(world, trip, stands)
    to_the_replan(run)
    run.review(CLEAN)
    run.drain()
    first_plan, second_plan = EditorialPlan.objects.order_by("number")
    (replan,) = [job for job in run.jobs("l5_plan") if "replan_of" in job.payload]
    # The repair of the second unit dropped the citation its review had read:
    # that is another text, so the first plan's round asked its own review,
    # and the review that asked for the new plan is that round's.
    _first_review, replans_round = Review.objects.filter(plan=first_plan).order_by("number")
    assert replan.payload == {"replan_of": str(replans_round.id)}
    assert (second_plan.number, second_plan.supersedes_id) == (2, first_plan.id)
    assert replan.result["replan_of"] == replan.payload["replan_of"]
    state = run.state()
    assert (state["status"], state["ready"], state["plan"]["number"]) == ("ready", True, 2)
    assert state["rounds"]["replans"] == {"used": 1, "limit": 1}
    assert set(state["rounds"]["repairs"]["units"].values()) == {0}  # new units, none repaired
    assert Review.objects.count() == 3 and EditorialPlan.objects.count() == 2


def test_the_protection_removed_the_block_does_not_follow_to_the_next_revision(world, trip, stands):
    """Revision 1 stands blocked on a protected source; the user removes the
    protection and the trip moves on. The next revision's state reads its own
    review: what revision 1 found missing stays in revision 1, and the new
    text is ready."""
    run = protected_by_both(world, trip, stands)
    to_the_replan(run)
    # The round of the new plan leaves the protected answer out: the state
    # stands blocked, proven.
    run.review(
        review(issue("unsupported_fact", unit="u01", spec="note"), issue("repetition")),
        CLEAN,
    )
    changed = written.the_first()
    changed["blocks"][0]["text"] = "Другое название"
    run.write("u01", changed)
    run.write("u02", a_third_title())
    run.drain()
    state = run.state()
    assert (state["status"], state["blocked"]["proven"]) == ("blocked", True)
    written.next_revision(run.trip)
    # The snapshot of the new revision protects nothing beyond the fixture's
    # own; its plan cites nothing of the answer.
    fresh = Run(stands, Material(world, trip, written.sparse_plan(), written.a_sparse_snapshot()))
    fresh.plan(fresh.material.plan)
    job = fresh.stands.jobs.enqueue(fresh.trip, operation="l5_plan", revision=2)[0]
    fresh.run(job)
    fresh.write("u01", written.the_first())
    fresh.write("u02", written.the_second())
    for queued in fresh.jobs("l5_write"):
        if queued.status == QUEUED:
            fresh.run(queued)
    fresh.review(CLEAN)
    fresh.drain()
    state = fresh.state()
    assert (state["status"], state["ready"], state["blocked"]) == ("ready", True, None)
    assert state["revision"] == 2 and state["review"]["missing_protected"] == []


def test_the_second_time_only_a_replan_would_cure_it_the_text_stands_blocked(world, trip, stands):
    run = protected_by_both(world, trip, stands)
    to_the_replan(run)
    # In the new plan the same happens once more, and no replan is left: the
    # repairs are written differently, and leave the protected answer out.
    run.review(
        review(issue("unsupported_fact", unit="u01", spec="note"), issue("repetition")),
        CLEAN,
    )
    changed = written.the_first()
    changed["blocks"][0]["text"] = "Другое название"
    run.write("u01", changed)
    run.write("u02", a_third_title())
    run.drain()
    last = run.reviews()[-1]
    # A source the user protected and no text cites is a fact the code
    # checked: the block it makes is proven, and no acknowledgement carries
    # it -- the review ends done, and the state says the way out.
    assert last.status == DONE
    assert last.result["state"] == "blocked" and last.result["proven"] is True
    state = run.state()
    assert (state["status"], state["ready"]) == ("blocked", False)
    assert state["blocked"]["proven"] is True
    assert [row["source_refs"] for row in state["blocked"]["issues"]] == [["answer:a04"]]
    # The review ran and recorded the source as missing: the rows prove the
    # block, and the state says it without the step that made it.
    assert state["review"]["missing_protected"] == ["answer:a04"]
    assert state["review"]["remarks"] == []  # a fault of the code: nothing to acknowledge
    with pytest.raises(ApiError) as caught:
        services.approve(
            run.trip,
            user=run.trip.owner,
            idempotency_key="ok-blocked",
            acknowledge_review=state["review"]["id"],
            acknowledge_issues=[],
        )
    assert (caught.value.code, caught.value.status) == ("blocked", 409)
    assert (state["rounds"]["replans"]["used"], state["plan"]["number"]) == (1, 2)
    assert EditorialPlan.objects.count() == 2


# --- The revision moves, a step fails ------------------------------------


def test_when_the_revision_moves_while_a_unit_is_written_the_job_ends_stale(material, stands):
    run = Run(stands, material)
    run.plan(run.material.plan)
    run.run(run.start())
    run.write("u01", written.the_first())
    run.write("u02", written.the_second())
    first, second = run.jobs("l5_write")
    run.run(first)

    def correction(_prompt, _job):
        # The person changed the trip while the model was writing.
        assert written.next_revision(run.trip) == 2
        run.queue.revision_advanced(run.trip, 2)

    run.model.on_call = correction
    run.run(second)
    run.model.on_call = None
    assert (second.status, second.result) == (STALE, None)
    assert len(run.asked("l5_write")) == 2  # the model was asked; nothing was stored
    assert written.everything_stored(run.trip) == written.ONE_UNIT
    assert run.reviews() == []  # the stale job enqueued nothing
    state = run.state()
    assert (state["revision"], state["plan"], state["status"], state["units"]) == (
        2,
        None,
        "empty",
        [],
    )
    assert state["flow"] == {
        "status": "idle",
        "step": None,
        "pending": 0,
        "failed": None,
        "paused": None,
    }
    assert Manuscript.objects.count() == 1  # the first unit stays as it was written
    # The new revision starts its own flow; the old one is not restarted.
    job, created = stands.jobs.enqueue(run.trip, operation="l5_plan", revision=2)
    assert created and job.revision == 2 and second.status == STALE


def test_a_job_of_an_earlier_revision_is_stale_before_the_model_is_asked(material, stands):
    run = Run(stands, material)
    run.plan(run.material.plan)
    job = run.start()
    assert written.next_revision(run.trip) == 2
    run.run(job)
    assert (job.status, run.model.asked) == (STALE, [])


def test_one_repair_that_fails_does_not_block_the_others_and_the_round_asks_for_its_review(
    runner,
):
    run = runner
    run.to_the_review()
    first = run.ref("u01")
    unfinished = written.the_first()
    del unfinished["blocks"][1]  # a text spec nobody fills: refused and not stored
    run.review(
        review(
            issue("generic_filler", unit="u01", spec="note", severity="major"),
            issue("repetition", severity="major"),
        )
    )
    run.write("u01", unfinished)
    run.write("u02", another_title())
    run.drain()
    repairs = {job.payload["unit_ref"]: job for job in run.repairs()}
    assert (repairs[first].status, repairs[run.ref("u02")].status) == (FAILED, DONE)
    # The review of the round is asked for by the step that ends it: while
    # the repair of the first unit has no text, no review job exists at all.
    (first_review,) = run.reviews()
    assert first_review.status == DONE
    assert run.asked("l5_review") == ["global"]
    state = run.state()
    assert (state["status"], state["ready"]) == ("failed", False)
    assert state["flow"]["failed"]["operation"] == "l5_write"
    assert state["flow"]["failed"]["job_id"] == str(repairs[first].id)
    # The refusal is the person's to answer for: the runner does not ask a
    # refused output again on its own, and the retry of the trip makes a new
    # call -- the attempt of a logical call is numbered per run -- whose
    # words are stored this time.
    assert state["flow"]["failed"]["retryable"] is True
    assert state["flow"]["failed"]["error_code"] == "invalid_contract"
    answer = services.retry_failed(run.trip)
    assert answer == {"job_id": str(repairs[first].id), "operation": "l5_write"}
    run.write("u01", written.the_first())
    run.model.feed("l5_review", "global", CLEAN)  # the round's review, once its repairs stand
    run.drain()
    assert repairs[first].status == DONE and repairs[first].attempts == 2
    # The refused attempt was a call of its own, and the retry asked anew:
    # the attempt of a logical call is numbered per run (PR-06).
    assert run.asked("l5_write") == [
        first,
        run.ref("u02"),
        first,  # the refused attempt
        run.ref("u02"),
        first,  # the retry: a new call of its own
    ]
    assert run.asked("l5_review") == ["global", "global"]
    state = run.state()
    assert (state["status"], state["ready"], state["review"]["number"]) == ("ready", True, 2)


def test_a_review_delivered_before_its_round_is_over_ends_stale_and_the_round_reaches_it(
    runner,
):
    """Two repairs and two workers: the review is delivered while the first
    repair is still out, and ends stale -- and, the runner answering an ended
    job as it is, the step that ends the round is answered with that job and
    asks for its retry: the review runs, and a second review row exists."""
    run = runner
    run.to_the_review()
    run.review(
        review(
            issue("generic_filler", unit="u01", spec="note", severity="major"),
            issue("repetition", severity="major"),
        ),
        CLEAN,
    )
    run.run(run.reviews()[0])  # decides a repair for each unit
    plan = services.current_plan(run.trip)
    # The raced delivery of the round's review, while the repair of the first
    # unit is still out: the guard ends it stale, and nothing is asked.
    early, created = run.stands.jobs.enqueue(
        run.trip, operation="l5_review", payload={"plan_id": str(plan.id), "after": 1}, revision=1
    )
    assert created is True
    run.run(early)
    assert (early.status, early.result) == (STALE, None)
    assert run.asked("l5_review") == ["global"]
    # The second worker finishes the repair of the second unit first: the
    # round still waits for the first, and asks for nothing.
    run.write("u02", another_title())
    run.run(run.repairs()[1])
    (early,) = [job for job in run.jobs("l5_review") if job.payload.get("after") == 1]
    assert early.status == STALE  # the round's review is the one stale job
    # The last repair completes the round: its enqueue is answered with the
    # stale job, and the flow asks for its retry.
    changed = written.the_first()
    changed["blocks"][0]["text"] = "Другое название"
    run.write("u01", changed)
    run.run(run.repairs()[0])
    assert run.queue.retried == [early.id]
    assert early.status == QUEUED
    run.drain()
    assert (early.status, early.result["state"]) == (DONE, "ready")
    _first, again = Review.objects.order_by("number")
    assert (again.issues, again.missing) == ([], [])
    assert run.state()["ready"] is True
    assert run.asked("l5_review") == ["global", "global"]


def test_the_round_s_ask_tolerates_a_retry_another_step_won(runner, monkeypatch):
    """The stale review job the round asks for is retried by the flow. When
    the person's own retry won the race, the runner refuses a second one
    (409): the ask goes with the job as the runner holds it now, and the
    round still comes to its review."""
    run = runner
    run.to_the_review()
    run.review(
        review(
            issue("generic_filler", unit="u01", spec="note", severity="major"),
            issue("repetition", severity="major"),
        ),
        CLEAN,
    )
    run.run(run.reviews()[0])
    plan = services.current_plan(run.trip)
    early, _created = run.stands.jobs.enqueue(
        run.trip, operation="l5_review", payload={"plan_id": str(plan.id), "after": 1}, revision=1
    )
    run.run(early)
    assert early.status == STALE

    def the_person_won(_trip, job_id):
        found = next(job for job in run.queue.jobs if job.id == job_id)
        found.status, found.error, found.error_code = QUEUED, None, ""
        raise ApiError("conflict", "This job cannot be retried now.", 409)

    monkeypatch.setattr(run.stands.jobs, "retry", the_person_won)
    run.write("u02", another_title())
    run.run(run.repairs()[1])  # the round still waits for the first repair
    changed = written.the_first()
    changed["blocks"][0]["text"] = "Другое название"
    run.write("u01", changed)
    run.run(run.repairs()[0])  # the ask: the retry is refused -- another won -- and re-reads
    assert early.status == QUEUED
    run.drain()
    assert (early.status, early.result["state"]) == (DONE, "ready")
    assert run.state()["ready"] is True
    assert run.asked("l5_review") == ["global", "global"]


def test_the_round_s_ask_is_answered_when_the_revision_moved_under_the_retry(runner, monkeypatch):
    """The runner refuses the retry of a job that was made for a revision the
    trip has left (409), and its ``jobs_of`` -- the jobs of the revision in
    force -- no longer carries that job: the ask is answered with the job as
    the runner held it, and raises nothing."""
    run = runner
    run.to_the_review()
    run.review(
        review(
            issue("generic_filler", unit="u01", spec="note", severity="major"),
            issue("repetition", severity="major"),
        ),
        CLEAN,
    )
    run.run(run.reviews()[0])
    plan = services.current_plan(run.trip)
    early, _created = run.stands.jobs.enqueue(
        run.trip, operation="l5_review", payload={"plan_id": str(plan.id), "after": 1}, revision=1
    )
    run.run(early)
    assert early.status == STALE

    def the_revision_moved(_trip, job_id):
        # Another step's correction moved the trip while the ask was being
        # answered: the runner holds the retry for the revision it left, and
        # the trip, read again, is at the next one.
        written.next_revision(run.trip)
        asking = next(job for job in run.queue.jobs if job.status == RUNNING)
        asking.trip.refresh_from_db(fields=["current_revision"])
        run.queue.revision_advanced(asking.trip, 2)  # the runner stales what is still to run
        raise ApiError("conflict", "The job was made for another revision of the trip.", 409)

    monkeypatch.setattr(run.stands.jobs, "retry", the_revision_moved)
    run.write("u02", another_title())
    run.run(run.repairs()[1])  # the round still waits for the first repair
    changed = written.the_first()
    changed["blocks"][0]["text"] = "Другое название"
    run.write("u01", changed)
    ask = run.repairs()[0]
    run.run(ask)  # the ask: the retry is refused -- the revision moved -- and is answered
    assert early.status == STALE  # answered as the runner held it, not asked for again
    assert (ask.status, ask.result) == (STALE, None)  # the revision moved under the write


def test_a_same_words_second_repair_does_not_stall_the_round(runner, settings):
    """With two repairs allowed for a unit, the second repair of one may
    write the very words its review had read: that unit's write answers the
    review, so the review decides no second repair of it -- the job that
    would carry one exists already, and nothing would run. The round ends on
    that review, decided again from the rows, and the flow comes to its end."""
    settings.L5_MAX_REPAIRS_PER_UNIT = 2
    run = runner
    run.to_the_review()
    run.review(
        review(
            issue("repetition", unit="u01", spec="note", severity="major"),
            issue("repetition", severity="major"),
        )
    )
    run.run(run.reviews()[0])  # review 1: a major issue on each unit
    run.write("u01", written.the_first())  # each repair writes the very words
    run.write("u02", written.the_second())  # its review had read
    run.drain()  # the round's own ask ends on review 1: the same words, no second review
    assert [job.status for job in run.repairs()] == [DONE, DONE]
    assert [job.status for job in run.reviews()] == [DONE, DONE]
    assert Review.objects.count() == 1
    assert run.asked("l5_review") == ["global"]
    state = run.state()
    assert (state["status"], state["ready"]) == ("ready", True)
    assert state["review"]["number"] == 1
    assert state["rounds"]["repairs"] == {
        "limit": 2,
        "units": {run.ref("u01"): 1, run.ref("u02"): 1},
    }


def test_a_repair_that_moves_the_words_brings_the_round_its_own_review(runner, settings):
    """A round whose repair changes the words asks for the review of those
    words -- paid once -- and the same-words repair that answers it ends the
    round on that review."""
    settings.L5_MAX_REPAIRS_PER_UNIT = 2
    run = runner
    run.to_the_review()
    run.review(
        review(
            issue("repetition", unit="u01", spec="note", severity="major"),
            issue("repetition", severity="major"),
        ),
        review(issue("repetition", severity="major")),
    )
    run.run(run.reviews()[0])  # review 1: a major issue on each unit
    run.write("u01", written.the_first())  # the first repair: the very words
    run.write("u02", another_title(), another_title())  # the second changes them
    run.drain()  # review 2 runs on the new words and asks the second unit again
    assert [job.status for job in run.repairs()] == [DONE, DONE, DONE]
    assert [job.status for job in run.reviews()] == [DONE, DONE, DONE]
    assert Review.objects.count() == 2
    state = run.state()
    assert (state["status"], state["ready"]) == ("ready", True)
    assert state["rounds"]["repairs"] == {
        "limit": 2,
        "units": {run.ref("u01"): 1, run.ref("u02"): 2},
    }
    assert run.asked("l5_review") == ["global", "global"]


def test_the_approval_of_a_text_back_to_earlier_words_binds_that_review(runner, settings):
    """A repair that returns the words to what an earlier review had read
    makes that review the review in force. The gate follows the review of
    the words -- the state's own pick -- and binds its hash: not the hash of
    the last review, whose words are no longer the ones in force."""
    settings.L5_MAX_REPAIRS_PER_UNIT = 2
    run = runner
    run.to_the_review()
    run.review(
        review(issue("repetition", severity="major")),
        review(issue("repetition", severity="major")),
    )
    run.run(run.reviews()[0])  # review 1: a major issue on the second unit
    # The repair changes the words; the review of those words asks the unit
    # again, and the second repair returns them to what review 1 had read.
    run.write("u02", another_title(), written.the_second())
    run.drain()
    state = run.state()
    assert (state["status"], state["ready"], state["review"]["number"]) == ("ready", True, 1)
    services.approve(run.trip, user=run.trip.owner, idempotency_key="ok-back")
    first_review = Review.objects.get(number=1)
    approval = Approval.objects.get()
    assert (approval.review, approval.input_hash) == (first_review, first_review.manuscript_hash)
    assert run.state()["approval"]["current"] is True


def test_a_repair_whose_call_fails_ends_its_job_failed_and_the_step_can_be_tried_again(runner):
    run = runner
    run.to_the_review()
    run.review(review(issue("repetition", severity="major")), CLEAN)
    # The runner asks a retryable failure again on its own (main's runner):
    # three waits, and every attempt of its own fails -- the attempts are
    # used up, and the step is the person's to try again.
    run.write(
        "u02",
        throttled("The model is busy."),
        throttled("Still busy."),
        throttled("Busy again."),
        another_title(),
    )
    run.drain()
    (repair,) = run.repairs()
    assert (repair.status, repair.error["code"], repair.attempts) == (FAILED, "throttled", 3)
    assert len(run.reviews()) == 1  # the round is not over: nothing reviews it
    state = run.state()
    assert (state["status"], state["flow"]["failed"]["job_id"]) == ("failed", str(repair.id))
    # A call that failed for the moment is one a retry can cure.
    assert state["flow"]["failed"]["retryable"] is True
    services.retry_failed(run.trip)
    run.drain()
    assert (repair.status, repair.attempts, run.state()["ready"]) == (DONE, 4, True)


def test_the_state_reads_a_block_from_the_rows_when_the_runner_reports_as_main_does(
    world, trip, stands
):
    """The runner's report is main's shape -- the counts, the running, the
    failed, the newest job of each step, and nothing of payloads or results --
    and the state reads a block from the rows alone: a fault the code checked
    here, the word of the model there."""
    run = protected_by_both(world, trip, stands)
    to_the_replan(run)
    run.review(
        review(issue("unsupported_fact", unit="u01", spec="note"), issue("repetition")),
        CLEAN,
    )
    changed = written.the_first()
    changed["blocks"][0]["text"] = "Другое название"
    run.write("u01", changed)
    run.write("u02", a_third_title())
    run.drain()
    state = run.state()
    assert (state["status"], state["blocked"]["proven"]) == ("blocked", True)
    report = run.queue.progress(run.trip)
    assert set(report) == {"revision", "counts", "running", "failed", "latest"}
    assert report["failed"] == [] and report["running"] == []
    run.stands.queue.progress = lambda _trip: report
    state = services.manuscript_state(run.trip)
    assert (state["status"], state["blocked"]["proven"]) == ("blocked", True)
    assert [row["source_refs"] for row in state["blocked"]["issues"]] == [["answer:a04"]]
    # The word of the model alone, read from the same shape of report: the
    # critical remark no bounded step could cure, and no fault of the code.
    theirs = written.another_trip()
    Trip.objects.filter(pk=theirs.pk).update(phase="interview_closed")
    other = Run(stands, Material(world, theirs))
    other.to_the_review()
    other.review(review(issue("unsupported_fact")), review(issue("contradiction")))
    other.write("u02", another_title())
    other.drain()
    assert other.state()["blocked"]["proven"] is False
    other.stands.queue.progress = lambda _trip: other.queue.progress(other.trip)
    state = services.manuscript_state(theirs)
    assert (state["status"], state["blocked"]["proven"]) == ("blocked", False)
    assert [row["code"] for row in state["blocked"]["issues"]] == ["contradiction"]


def test_another_operation_s_jobs_are_not_the_manuscript_s(world, trip, stands):
    """The runner answers for every operation of the trip; the manuscript's
    state is this flow's alone: a foreign job that failed is no failed step,
    is not retried by the trip's retry, and a foreign job running beside the
    plan changes nothing of what the page says."""
    foreign = stands.queue.enqueue(trip, operation="analyze", revision=1)[0]
    foreign.status = FAILED
    foreign.error = {"code": "throttled", "message": "The model is busy."}
    foreign.error_code = "throttled"
    foreign.retryable = True
    foreign.finished_at = foreign.created_at
    state = flow.flow_status(trip)
    assert state == {
        "status": "idle",
        "step": None,
        "pending": 0,
        "failed": None,
        "paused": None,
    }
    with pytest.raises(ApiError) as caught:
        services.retry_failed(trip)
    assert (caught.value.status, caught.value.details.get("reason")) == (
        409,
        "nothing_to_retry",
    )
    assert stands.queue.retried == []
    # A foreign job running beside the plan: the plan is what the page names.
    run = Run(stands, Material(world, trip))
    run.plan(run.material.plan)
    job = run.start()
    job.status = RUNNING
    state = flow.flow_status(run.trip)
    assert (state["status"], state["step"], state["failed"]) == ("running", "l5_plan", None)


def test_the_ask_of_the_jobs_is_narrowed_to_this_layer_s_steps(runner, monkeypatch):
    """The runner holds every job of the trip; the manuscript's question
    keeps only this flow's operations of them. The ``jobs_of`` of PR-05
    takes no filter by operation -- the ask for one in the query stands
    recorded for the sync of PR-05 -- so the rows are narrowed where they
    are read: one reading of the jobs, and no operation outside the flow in
    what the state says."""
    run = runner
    seen = []
    real = run.stands.jobs.jobs_of

    def narrowed(trip, operation=None):
        seen.append(operation)
        return real(trip, operation)

    monkeypatch.setattr(run.stands.jobs, "jobs_of", narrowed)
    run.plan(run.material.plan)
    run.run(run.start())
    run.write("u01", written.the_first())
    run.write("u02", written.the_second())
    run.review(CLEAN)
    run.drain()
    foreign = run.stands.queue.enqueue(run.trip, operation="analyze", revision=1)[0]
    foreign.status = FAILED
    foreign.error_code = "throttled"
    foreign.finished_at = foreign.created_at
    state = run.state()
    assert len(seen) == 1 and seen[0] is None  # one ask, without an operation argument
    assert state["flow"]["failed"] is None  # the foreign failure is not the manuscript's


def test_a_paused_step_is_a_state_of_the_flow_with_the_reason_of_the_runner(runner):
    """A job the runner holds for the person -- the budget refused the call
    (PR-07) -- is a state of its own: the flow names the step, carries the
    reason the runner kept, and offers the one action that moves it, the
    resume of the runner."""
    job = runner.start()
    job.status = PAUSED
    job.reason = "The budget has no room for this model call, so it was not made."
    state = flow.flow_status(runner.trip)
    assert (state["status"], state["step"], state["failed"]) == (PAUSED, "l5_plan", None)
    assert state["paused"] == {
        "job_id": str(job.id),
        "operation": "l5_plan",
        "reason": "The budget has no room for this model call, so it was not made.",
    }
    answer = flow.resume_paused(runner.trip)
    assert (answer["job_id"], answer["operation"]) == (str(job.id), "l5_plan")
    assert (job.status, job.reason) == (QUEUED, "")


def test_a_resume_when_nothing_is_paused_is_refused_with_its_reason(runner):
    with pytest.raises(ApiError) as caught:
        flow.resume_paused(runner.trip)
    assert (caught.value.status, caught.value.details.get("reason")) == (409, "nothing_to_resume")


def test_the_flow_answers_for_the_revision_it_is_asked_of(world, trip, stands):
    """``flow_status`` honours the revision it is asked of: the jobs of the
    revision in force are nothing to a question about an earlier one, and
    the failure of an earlier revision is not this one's to retry."""
    foreign = stands.queue.enqueue(trip, operation="l5_plan", revision=1)[0]
    foreign.status = FAILED
    foreign.error = {"code": "throttled", "message": "The model is busy."}
    foreign.error_code = "throttled"
    foreign.retryable = True
    foreign.finished_at = foreign.created_at
    state = flow.flow_status(trip, revision=2)
    assert state == {
        "status": "idle",
        "step": None,
        "pending": 0,
        "failed": None,
        "paused": None,
    }
    state = flow.flow_status(trip, revision=1)
    assert state["status"] == "failed" and state["failed"]["job_id"] == str(foreign.id)


def test_a_running_job_counts_for_the_revision_the_ask_names(world, trip, stands):
    """The runner's running rows carry no revision: what runs now runs for
    the revision in force. ``flow_status`` asked for that revision keeps
    them -- the step and the pending count do not fall silent mid-run."""
    run = Run(stands, Material(world, trip))
    run.plan(run.material.plan)
    job = run.start()
    job.status = RUNNING
    state = flow.flow_status(run.trip, revision=1)
    assert (state["status"], state["step"], state["pending"]) == ("running", "l5_plan", 1)
    assert flow.flow_status(run.trip)["status"] == "running"


def test_a_paused_step_is_named_for_the_person_to_act_on(world, trip, stands):
    """A job the runner holds for a person is a state of its own, no longer
    reading as waiting (the rebase's ruling: the manuscript says what the
    runner holds and why): the step it holds is named, and no step failed."""
    run = Run(stands, Material(world, trip))
    run.plan(run.material.plan)
    job = run.start()
    job.status = PAUSED
    state = flow.flow_status(run.trip)
    assert (state["status"], state["step"], state["pending"]) == (PAUSED, "l5_plan", 0)
    assert (state["paused"]["job_id"], state["failed"]) == (str(job.id), None)


def test_a_repair_that_only_adds_its_citation_gets_its_own_review(world, trip, stands):
    """A repair whose words are the words its review read but which now cites
    what it had to: the words are no new text, and the citations are -- the
    review of the round is the review of words AND citations, and the
    approval binds that hash."""
    run = protected_by_both(world, trip, stands)
    to_a_written_book(run)
    run.review(CLEAN, CLEAN)  # the round asks its own review again after the repair
    first = run.ref("u01")
    run.write("u01", citing_the_protected(written.the_first()))
    run.drain()
    (repair,) = run.repairs()
    assert repair.status == DONE
    assert (repair.payload["unit_ref"], repair.payload["must_cite"]) == (first, ["answer:a04"])
    # The citations changed with no word moved: the review of the round is
    # its own, and the state reads it.
    found, again = Review.objects.order_by("number")
    assert again.manuscript_hash != found.manuscript_hash
    state = run.state()
    assert (state["status"], state["ready"]) == ("ready", True)
    assert state["review"]["number"] == 2
    assert state["review"]["missing_protected"] == []
    # The approval binds the hash of words and citations together: it names
    # the round's own review's hash, not the first review's. The request sent
    # again under its key is answered from the record, and nothing is
    # approved twice (another key would be 409 already_approved).
    answer = services.approve(run.trip, user=run.trip.owner, idempotency_key="ok-cite")
    assert services.approve(run.trip, user=run.trip.owner, idempotency_key="ok-cite") == answer
    approval = Approval.objects.get()
    assert (approval.review_id, approval.input_hash) == (again.id, again.manuscript_hash)
    assert approval.input_hash != found.manuscript_hash


def test_a_retry_of_a_job_is_answered_anew_even_when_a_run_stored_an_answer():
    """The stand-in replays per run, not per job: within one run of a job the
    answer that run already had comes back, and every other run -- a retry as
    much as a redelivery -- is asked and answered anew, for PR-06 numbers the
    attempts of a logical call per run. What one run paid is stored nowhere
    for the next; the handlers find their step's effect in the rows."""
    model = jobs_standin.Scripted({("l5_write", "global"): [written.the_first(), another_title()]})
    prompt = SimpleNamespace(operation="l5_write", selector="global")
    job = SimpleNamespace(id="job-1", attempts=1)

    def call():
        return model(prompt, trip=None, job=job, validate=lambda _output: [])

    first = call()
    assert call() is first  # re-entry inside one run: the run's own answer
    assert model.asked == [("l5_write", "global")]
    job.attempts = 2  # the runner numbers every run: the retry asks again
    second = call()
    assert second.data is not first.data
    assert model.asked == [("l5_write", "global"), ("l5_write", "global")]


# --- The stand-in, pinned to the runner of main -------------------------------------------------


def test_the_stand_in_carries_the_statuses_of_main():
    """The lane holds no ``travelbook.jobs.services`` to import, so the
    stand-in is pinned by literals copied from main (PR-05): the values of
    ``Status`` in their order, what a person or the gateway can act on, and
    what its retry may make to run again."""
    assert jobs_standin.STATUSES == (
        "queued",
        "running",
        "succeeded",
        "failed",
        "paused",
        "canceled",
        "stale",
    )
    assert jobs_standin.OPEN == ("queued", "running", "failed", "paused")
    assert jobs_standin.TO_RETRY == ("failed", "canceled", "stale")


def test_the_report_of_a_job_has_the_fields_of_main(world, trip, stands):
    """``travelbook.jobs.services.FIELDS`` of main, in its order: what the
    API and the page read of one job, and nothing of a payload or of what a
    paid call kept."""
    job = stands.queue.enqueue(trip, operation="analyze", revision=1)[0]
    assert tuple(job.report()) == (
        "id",
        "operation",
        "revision",
        "status",
        "attempts",
        "max_attempts",
        "retryable",
        "retry_after",
        "run_after",
        "error",
        "error_code",
        "reason",
        "created_at",
        "started_at",
        "finished_at",
    )


def test_the_retry_of_the_stand_in_answers_per_status(world, trip, stands):
    """``retry`` of main makes exactly a failed, a cancelled and a stale job
    run again; a paused one waits for its resume, and the rest are 409."""
    job = stands.queue.enqueue(trip, operation="analyze", revision=1)[0]
    for status in jobs_standin.STATUSES:
        job.status = status
        if status in ("failed", "canceled", "stale"):
            assert stands.queue.retry(trip, job.id).status == "queued"
            job.status = status  # as it was, for the next round
        else:
            with pytest.raises(ApiError) as caught:
                stands.queue.retry(trip, job.id)
            assert caught.value.status == 409
    assert stands.queue.retried == [job.id, job.id, job.id]


def test_the_enqueue_of_the_stand_in_answers_the_same_job_in_every_status(world, trip, stands):
    """One logical key is one job: the enqueue answers the job there is --
    ``made`` false -- whatever state it is in, and only its retry makes it
    run again, as the runner of main answers."""
    first, made = stands.queue.enqueue(trip, operation="analyze", revision=1)
    assert made is True
    for status in jobs_standin.STATUSES:
        first.status = status
        again, made = stands.queue.enqueue(trip, operation="analyze", revision=1)
        assert (again is first, made) == (True, False)


def test_two_overlapping_first_writes_still_ask_for_the_review(runner):
    """Two workers, the first writes: the worker of the second unit decides
    the round's end on the rows as they stand after its own write -- the
    first unit's write landed while it was with the model -- and the review
    is asked for exactly once."""
    run = runner
    run.plan(run.material.plan)
    run.run(run.start())
    run.write("u01", written.the_first())
    run.write("u02", written.the_second())
    first, second = run.jobs("l5_write")

    def the_other_worker_finishes(_prompt, _job):
        run.model.on_call = None  # the interleaved ask does not re-enter
        run.run(first)
        run.drain()

    run.model.on_call = the_other_worker_finishes
    run.run(second)
    run.model.on_call = None
    run.review(CLEAN)
    (review_job,) = run.jobs("l5_review")
    run.run(review_job)
    assert run.asked("l5_review") == ["global"]
    state = run.state()
    assert (state["status"], state["ready"]) == ("ready", True)
    assert len(run.jobs("l5_review")) == 1


def test_two_overlapping_repairs_still_ask_for_the_round_s_review(runner):
    """Two workers, the repairs of one round: the worker of the second unit
    decides on the rows as they stand after its own write -- the first unit's
    repair landed while it was with the model -- and the round's review is
    asked for once, over both repairs."""
    run = runner
    run.to_the_review()
    run.review(
        review(
            issue("generic_filler", unit="u01", spec="note", severity="major"),
            issue("repetition", severity="major"),
        )
    )
    run.run(run.reviews()[0])  # the round's repairs are decided and queued
    first, second = run.repairs()
    changed = written.the_first()
    changed["blocks"][0]["text"] = "Другое название"
    run.write("u01", changed)
    run.write("u02", a_third_title())

    def the_other_repair_finishes(_prompt, _job):
        run.model.on_call = None  # the interleaved ask does not re-enter
        run.run(first)
        run.drain()

    run.model.on_call = the_other_repair_finishes
    run.run(second)
    run.model.on_call = None
    run.review(CLEAN)
    (review_job,) = [job for job in run.jobs("l5_review") if job.payload.get("after") == 1]
    run.run(review_job)
    assert run.asked("l5_review") == ["global", "global"]
    state = run.state()
    assert (state["status"], state["ready"]) == ("ready", True)
    repairs_answered = {job.payload["unit_ref"] for job in run.repairs()}
    assert repairs_answered == {run.ref("u01"), run.ref("u02")}


def test_a_repair_refused_for_its_words_is_the_person_s_to_ask_again(runner):
    """The output the model brought was refused, and the runner does not ask
    it again on its own: the answer would be the same. The person can: the
    attempt of a logical call is numbered per run, so the retry makes a new
    paid call, and the words of this attempt are stored."""
    run = runner
    run.to_the_review()
    run.review(review(issue("repetition", severity="major")), CLEAN)
    refused = written.the_second()
    del refused["blocks"][1]  # a text spec nobody fills: refused, not stored
    run.write("u02", refused, another_title())
    run.drain()
    (repair,) = run.repairs()
    assert (repair.status, repair.error["code"]) == (FAILED, "invalid_contract")
    assert len(run.reviews()) == 1  # the round is not over: nothing reviews it
    state = run.state()
    assert state["flow"]["failed"]["retryable"] is True
    services.retry_failed(run.trip)
    run.drain()
    assert (repair.status, repair.attempts, run.state()["ready"]) == (DONE, 2, True)
    # The refused attempt was a call of its own, and the retry asked anew.
    assert run.asked("l5_write") == [run.ref("u01"), run.ref("u02"), run.ref("u02"), run.ref("u02")]


def test_a_failed_write_of_a_plan_no_longer_in_force_does_not_mask_the_flow(runner):
    """The latest job of each logical step decides: a write of a plan that a
    later plan replaced names a unit of the replaced plan, fails, and stays
    failed -- and its failure is of an earlier round, so the state the rows
    hold now stands, and no retry is offered for it."""
    run = runner
    run.plan(run.material.plan)
    run.run(run.start())
    (write_job,) = [
        job for job in run.jobs("l5_write") if job.payload["unit_ref"] == run.ref("u01")
    ]
    run.write("u01", written.the_first())
    run.run(write_job)
    later = services.apply_plan(
        run.trip,
        run.material.plan,
        source=build_input(
            Snapshot(run.material.snapshot, trip_id=run.trip.pk, revision=run.trip.current_revision)
        ),
        model_call_id=uuid.uuid4(),
        expected_revision=run.trip.current_revision,
    )
    assert later.number == 2
    run.run(write_job)  # delivered again: it names a unit of the replaced plan
    assert (write_job.status, write_job.error["code"]) == (FAILED, "invalid_input")
    state = run.state()
    # The failure is of an earlier round: the state of the plan in force
    # stands -- the write of the plan in force is still to come -- and no
    # retry is offered for a step that is not the one that failed.
    assert (state["status"], state["ready"]) == ("running", False)
    assert state["flow"]["failed"] is None
    with pytest.raises(ApiError) as caught:
        services.retry_failed(run.trip)
    assert caught.value.status == 409


# --- The bounds are settings --------------------------------------------------------------------


def test_the_bounds_are_the_values_of_the_specification_and_are_settings(runner, settings):
    assert (flow.repair_limit(), flow.replan_limit()) == (1, 1)
    settings.L5_MAX_REPAIRS_PER_UNIT = 2
    run = runner
    run.to_the_review()
    run.review(
        review(issue("unsupported_fact")),
        review(issue("contradiction")),
        review(issue("scope_error", severity="minor")),
    )
    run.write("u02", another_title(), a_third_title())
    run.drain()
    state = run.state()
    assert (state["status"], state["ready"]) == ("ready", True)
    assert state["rounds"]["repairs"] == {
        "limit": 2,
        "units": {run.ref("u01"): 0, run.ref("u02"): 2},
    }
    assert len(run.repairs()) == 2 and [job.status for job in run.reviews()] == [DONE, DONE, DONE]


def test_the_two_limits_are_validated_and_named_like_the_other_caps():
    assert {"L5_MAX_REPAIRS_PER_UNIT", "L5_MAX_REPLANS"} <= set(config._POSITIVE_CAPS)
    broken = SimpleNamespace(L5_MAX_REPAIRS_PER_UNIT=0, L5_MAX_REPLANS="2")
    found = [line for line in config.validate_settings(broken) if line.startswith("L5_MAX")]
    assert found == [
        "L5_MAX_REPAIRS_PER_UNIT: must be at least 1, got 0",
        "L5_MAX_REPLANS: must be an integer, got '2'",
    ]
    example = (handoff.ROOT / ".env.example").read_text(encoding="utf-8")
    assert "L5_MAX_REPAIRS_PER_UNIT=1" in example and "L5_MAX_REPLANS=1" in example


# --- The explicit Generate and the approval ----------------------------------------------------


def test_generate_starts_one_plan_job_for_the_revision_in_force_and_refuses_an_open_interview(
    material, stands
):
    trip = material.trip
    with pytest.raises(ApiError) as caught:
        services.generate(trip, close_interview=False, idempotency_key="ask-1")
    assert (caught.value.code, caught.value.status, caught.value.details) == (
        "interview_open",
        409,
        {"revision": 1, "phase": "draft"},
    )
    Trip.objects.filter(pk=trip.pk).update(phase="interviewing")
    with pytest.raises(ApiError) as caught:
        services.generate(trip, close_interview=True, idempotency_key="ask-2")
    assert caught.value.code == "interview_open"  # nothing closes the interview yet
    assert Trip.objects.get(pk=trip.pk).phase == "interviewing" and stands.queue.jobs == []

    Trip.objects.filter(pk=trip.pk).update(phase="interview_closed")
    answer = services.generate(trip, close_interview=False, idempotency_key="ask-3")
    (job,) = stands.queue.jobs
    assert answer == {"job_id": str(job.id), "revision": 1, "phase": "interview_closed"}
    assert (job.operation, job.status, job.payload) == ("l5_plan", QUEUED, {})
    # Sent again for the same revision, under the same key or another: the same job.
    assert services.generate(trip, close_interview=False, idempotency_key="ask-4") == answer
    assert services.generate(trip, close_interview=False, idempotency_key="ask-3") == answer
    assert len(stands.queue.jobs) == 1
    with pytest.raises(ApiError) as caught:  # the same key, another request
        services.generate(trip, close_interview=True, idempotency_key="ask-3")
    assert (caught.value.code, caught.value.status) == ("conflict", 409)
    for bad in (None, "", "has spaces"):
        with pytest.raises(ApiError) as caught:
            services.generate(trip, close_interview=False, idempotency_key=bad)
        assert caught.value.status == 400
    with pytest.raises(ApiError) as caught:
        services.generate(trip, close_interview="yes", idempotency_key="ask-5")
    assert caught.value.details == {"close_interview": [services.CLOSE_INTERVIEW_MESSAGE]}
    with pytest.raises(ApiError) as caught:
        services.generate(trip, close_interview=False, idempotency_key="ask-6", expected_revision=2)
    assert (caught.value.status, caught.value.details) == (
        409,
        {"revision": 1, "expected_revision": 2},
    )
    assert len(stands.queue.jobs) == 1


def test_generate_closes_the_interview_through_the_trips_service_where_there_is_one(
    material, stands, monkeypatch
):
    trip = material.trip
    Trip.objects.filter(pk=trip.pk).update(phase="interviewing")
    closed = []

    def close_interview(owned):
        closed.append(owned.phase)
        Trip.objects.filter(pk=owned.pk).update(phase="interview_closed")

    monkeypatch.setattr(trips_services, "close_interview", close_interview, raising=False)
    answer = services.generate(trip, close_interview=True, idempotency_key="ask-1")
    assert closed == ["interviewing"]
    assert (answer["phase"], Trip.objects.get(pk=trip.pk).phase) == ("interview_closed",) * 2
    assert len(stands.queue.jobs) == 1


def test_approve_is_the_human_gate_of_a_text_that_is_ready_and_is_read_from_its_own_row(runner):
    run = runner
    trip = run.trip
    with pytest.raises(ApiError) as caught:
        services.approve(trip, user=trip.owner, idempotency_key="ok-1")
    assert (caught.value.code, caught.value.status) == ("not_ready", 409)
    assert caught.value.details == {
        "revision": 1,
        "complete": False,
        "reviewed": False,
        "missing_protected": [],
        "status": "empty",
    }
    assert Approval.objects.count() == 0

    run.to_the_review()
    run.review(CLEAN)
    run.drain()
    with pytest.raises(ApiError) as caught:
        services.approve(trip, user=trip.owner, idempotency_key="ok-2", expected_revision=2)
    assert caught.value.status == 409 and Approval.objects.count() == 0
    answer = services.approve(trip, user=trip.owner, idempotency_key="ok-1")
    found = Review.objects.get()
    approval = Approval.objects.get()
    assert (approval.user_id, approval.revision.number) == (trip.owner_id, 1)
    assert (approval.review, approval.input_hash) == (found, found.manuscript_hash)
    assert answer == {
        "trip_id": str(trip.id),
        "revision": 1,
        "review_id": str(found.id),
        "approved_at": iso(approval.approved_at),
    }
    assert services.approve(trip, user=trip.owner, idempotency_key="ok-1") == answer  # sent again
    with pytest.raises(ApiError) as caught:
        services.approve(trip, user=trip.owner, idempotency_key="ok-3")
    assert (caught.value.code, caught.value.status) == ("already_approved", 409)
    assert Approval.objects.count() == 1

    state = run.state()
    assert (state["status"], state["ready"]) == ("approved", True)
    assert state["approval"] == {
        "revision": 1,
        "approved_at": iso(approval.approved_at),
        "user_id": str(trip.owner_id),
        "current": True,
    }
    # The approval is of one revision: it says nothing of the next, which is
    # approved on its own once its own text is ready.
    assert written.next_revision(trip) == 2
    assert run.state()["approval"] is None
    run.plan(run.material.plan)
    job = run.stands.jobs.enqueue(trip, operation="l5_plan", revision=2)[0]
    run.run(job)
    run.write("u01", written.the_first())
    run.write("u02", written.the_second())
    for queued in run.jobs("l5_write"):
        run.run(queued)
    run.review(CLEAN)
    run.drain()
    assert run.state()["ready"] is True
    second_answer = services.approve(trip, user=trip.owner, idempotency_key="ok-4")
    assert second_answer["revision"] == 2
    assert Approval.objects.count() == 2
    assert {row.revision.number for row in Approval.objects.all()} == {1, 2}
    assert run.state()["approval"]["revision"] == 2


def test_only_the_owner_of_the_trip_approves_it(runner):
    """The service is told who the request came from: anyone but the owner of
    the trip finds nothing here, whatever key they bring."""
    run = runner
    run.to_the_review()
    run.review(CLEAN)
    run.drain()
    stranger = get_user_model().objects.create_user(
        "someone-else", password="a passphrase chosen for a test account"
    )
    with pytest.raises(ApiError) as caught:
        services.approve(run.trip, user=stranger, idempotency_key="ok-theirs")
    assert caught.value.status == 404
    assert Approval.objects.count() == 0
    with pytest.raises(ApiError) as caught:
        services.approve(run.trip, user=None, idempotency_key="ok-nobody")
    assert caught.value.status == 404


def test_an_acknowledgement_of_another_shape_than_a_list_is_refused(runner):
    """The places of the remarks come as a list of whole numbers: a bare
    number with a decimal point is refused for what it is (400), not read
    as something else."""
    run = runner
    run.to_the_review()
    run.review(CLEAN)
    run.drain()
    with pytest.raises(ApiError) as caught:
        services.approve(
            run.trip, user=run.trip.owner, idempotency_key="ok-float", acknowledge_issues=1.5
        )
    assert (caught.value.code, caught.value.status) == ("invalid", 400)
    assert Approval.objects.count() == 0


def test_the_acknowledgement_records_an_array_of_texts(runner):
    """The places of the remarks are kept as texts -- the constraint of the
    rows says so whatever a service does: an array of strings is stored, an
    array of numbers is refused by the database."""
    run = runner
    run.to_the_review()
    run.review(CLEAN)
    run.drain()
    review = reviewing.latest_review(services.current_plan(run.trip))
    fields = {
        "trip": run.trip,
        "revision": trips_services.revision_in_force(run.trip),
        "user": run.trip.owner,
        "review": review,
        "input_hash": review.manuscript_hash,
    }
    kept = Approval.objects.create(
        acknowledged_review=review, acknowledged_issues=["0", "2"], **fields
    )
    assert kept.acknowledged_issues == ["0", "2"]
    # The reverse, for another trip of the same shape: the places as numbers.
    # Nothing else of the row differs, so the refusal can only be the
    # constraint's own: an array of texts is what the rows keep.
    theirs = written.another_trip()
    other = {
        **fields,
        "trip": theirs,
        "revision": trips_services.revision_in_force(theirs),
    }
    with pytest.raises(IntegrityError), transaction.atomic():
        # The failing insert gets its own atomic block: the refusal is the
        # constraint's, and the test's transaction stays usable after it.
        Approval.objects.create(acknowledged_review=review, acknowledged_issues=[0, 2], **other)


def test_the_approval_is_of_one_text_and_says_nothing_of_a_text_that_replaced_it(runner):
    run = runner
    trip = run.trip
    run.to_the_review()
    run.review(CLEAN)
    run.drain()
    services.approve(trip, user=trip.owner, idempotency_key="ok-1")
    assert run.state()["status"] == "approved"
    # A later write replaces the text in force: it is not the approved text,
    # and the state says so instead of calling it approved.
    plan = services.current_plan(trip)
    units = services.ordered_units(plan)
    changed = another_title()
    manuscript.apply_write(
        trip,
        handoff.substitute(changed, {"unit:u02": run.ref("u02")}),
        source=writing.build_write_input(
            manuscript.brief_of(plan, units[1], units=units),
            Snapshot(run.material.snapshot, trip_id=trip.pk, revision=trip.current_revision),
        ),
        model_call_id=uuid.uuid4(),
    )
    state = run.state()
    # The text in force is not the one the review read: it is not ready until
    # a review reads it, and the approval kept says nothing of it.
    assert (state["status"], state["ready"]) == ("waiting", False)
    assert state["approval"]["current"] is False
    with pytest.raises(ApiError) as caught:
        services.approve(trip, user=trip.owner, idempotency_key="ok-2")
    # This revision was approved already: whatever stands now, approving it
    # again is not what the second request would do.
    assert (caught.value.code, caught.value.status) == ("already_approved", 409)


def test_a_text_blocked_on_the_remarks_of_the_model_is_approved_only_when_they_are_named(runner):
    """The remarks of the model stop the automatic flow, not the person: the
    review ends done, the text stands blocked on what the model alone said,
    and the approval is recorded only when the owner names the review and
    every open remark in it. What they named is kept on the approval."""
    run = runner
    trip = run.trip
    run.to_the_review()
    run.review(
        review(issue("unsupported_fact", severity="major")), review(issue("unsupported_fact"))
    )
    run.write("u02", another_title())
    run.drain()
    state = run.state()
    assert (state["status"], state["ready"]) == ("blocked", False)
    assert state["blocked"]["proven"] is False
    assert state["review"]["issues"][0]["severity"] == "critical"
    review_in_force = Review.objects.order_by("-number").first()
    # Nothing approved without the acknowledgement.
    with pytest.raises(ApiError) as caught:
        services.approve(trip, user=trip.owner, idempotency_key="ok-1")
    assert (caught.value.code, caught.value.status) == ("critical_unacknowledged", 409)
    assert caught.value.details["acknowledge_review"] == str(review_in_force.id)
    assert caught.value.details["acknowledge_issues"] == [0]
    assert Approval.objects.count() == 0
    # The right review, the wrong remarks: refused, nothing kept.
    with pytest.raises(ApiError) as caught:
        services.approve(
            trip,
            user=trip.owner,
            idempotency_key="ok-2",
            acknowledge_review=str(review_in_force.id),
            acknowledge_issues=[],
        )
    assert caught.value.code == "critical_unacknowledged"
    # The review in force, remarks of another review: refused as well.
    with pytest.raises(ApiError) as caught:
        services.approve(
            trip,
            user=trip.owner,
            idempotency_key="ok-3",
            acknowledge_review=str(uuid.uuid4()),
            acknowledge_issues=[0],
        )
    assert caught.value.code == "critical_unacknowledged"
    # Exactly the review in force, exactly its open remarks: approved.
    answer = services.approve(
        trip,
        user=trip.owner,
        idempotency_key="ok-4",
        acknowledge_review=str(review_in_force.id),
        acknowledge_issues=[0],
    )
    approval = Approval.objects.get()
    assert approval.acknowledged_review == review_in_force
    assert approval.acknowledged_issues == ["0"]
    assert (
        services.approve(
            trip,
            user=trip.owner,
            idempotency_key="ok-4",
            acknowledge_review=str(review_in_force.id),
            acknowledge_issues=[0],
        )
        == answer
    )  # sent again under its key
    # One revision is approved once, whatever is named afterwards.
    with pytest.raises(ApiError) as caught:
        services.approve(trip, user=trip.owner, idempotency_key="ok-5")
    assert (caught.value.code, caught.value.status) == ("already_approved", 409)
    assert Approval.objects.count() == 1


# --- The three review cases of the handoff, offline --------------------------------------------
#
# PE-19, PE-20 and PE-21 of evals/prompt_cases.json are case specifications for
# the model and were never run. No model is called here: each test gives the
# answer the specification asks for through the scripted reviewer and asserts
# what the module does with it.


def test_a_quotation_nobody_said_is_found_by_the_code_when_the_reviewer_reports_nothing(runner):
    """The code reads every passage the text gives as a quotation, whether or
    not the reviewer said a word about it: what the code can prove is not left
    to a self-declaration of the model. The text is not ready until the words
    it quotes are the traveller's own, and one repair cures it."""
    run = runner
    run.to_the_review()
    # The row as a hand made it: the writer refuses an invented quotation at
    # the write, and the stored text holds one all the same.
    hand_said(run.material, QUOTE_NOT_SAID)
    run.review(CLEAN, CLEAN)
    run.run(run.reviews()[0])
    found = Review.objects.get()
    [only] = found.issues
    assert (only["origin"], only["code"], only["severity"], only["proven"]) == (
        "code",
        "invented_quote",
        "critical",
        True,
    )
    assert (only["unit_ref"], only["text_spec_local_id"], only["proof"]) == (
        run.ref("u02"),
        "story",
        reviewing.PROOF_QUOTED,
    )
    assert only["explanation"] == reviewing.QUOTE_FOUND.format(run="Приготовьте блинчик сами!")
    # Not ready while the invented words stand, and one repair is on its way.
    state = run.state()
    assert state["ready"] is False and state["status"] == "running"
    (repair,) = run.repairs()
    assert [row["code"] for row in repair.payload["issues"]] == ["invented_quote"]
    said = written.the_second()
    said["blocks"][1]["text"] = QUOTE_SAID  # the words of the answer, not the invented ones
    run.write("u02", said)
    run.drain()
    assert run.asked("l5_review") == ["global", "global"]
    found, again = Review.objects.order_by("number")
    assert (again.issues, again.missing) == ([], [])
    state = run.state()
    assert (state["status"], state["ready"], state["review"]["number"]) == ("ready", True, 2)


def test_pe19_an_invented_quote_and_a_missing_protected_story_are_both_found_and_both_repaired(
    world, trip, stands
):
    """The reviewer reports nothing, and the code finds both: the quotation
    the text gives as a quote is in no answer cited for it, and the protected
    story is in no part of the text. Both are proven without a word of the
    model, and both are repaired."""
    run = protected_by_both(world, trip, stands)
    to_a_written_book(run)
    # The row as a hand made it: the writer refuses an invented quotation at
    # the write, and the stored text holds one all the same.
    hand_said(run.material, QUOTE_NOT_SAID)
    first, second = run.ref("u01"), run.ref("u02")
    assert manuscript.uncited_protected(services.current_plan(run.trip), run.material.snapshot)
    run.review(CLEAN, CLEAN)
    said = written.the_second()
    said["blocks"][1]["text"] = QUOTE_SAID
    run.write("u01", citing_the_protected(written.the_first()))
    run.write("u02", said)
    run.drain()
    found, again = Review.objects.order_by("number")
    assert {row["code"] for row in found.issues} == {"invented_quote", "missing_protected"}
    assert all(row["origin"] == "code" and row["proven"] for row in found.issues)
    assert found.missing == ["answer:a04"]
    [quote_found] = [row for row in found.issues if row["code"] == "invented_quote"]
    assert (quote_found["unit_ref"], quote_found["text_spec_local_id"]) == (second, "story")
    assert "«" in quote_found["explanation"] and quote_found["source_refs"] == ["answer:a05"]
    repairs = {job.payload["unit_ref"]: job.payload for job in run.repairs()}
    assert [repairs[ref]["must_cite"] for ref in (first, second)] == [["answer:a04"], []]
    assert [row["code"] for row in repairs[first]["issues"]] == ["missing_protected"]
    assert [row["code"] for row in repairs[second]["issues"]] == ["invented_quote"]
    assert (again.issues, again.missing) == ([], [])
    state = run.state()
    assert (state["status"], state["ready"]) == ("ready", True)


def test_pe20_filler_and_a_caption_that_repeats_its_photo_are_made_precise_and_nothing_else_moves(
    runner,
):
    run = runner
    run.to_the_review()
    first, second = run.ref("u01"), run.ref("u02")
    plan_before = services.current_plan(run.trip).pk
    phase_before = Trip.objects.get(pk=run.trip.pk).phase
    run.review(
        review(issue("generic_filler"), issue("visual_duplication", unit="u01", spec="note")),
        CLEAN,
    )
    run.write("u01", written.the_first())
    run.write("u02", another_title())
    run.drain()
    # Precise: each issue goes to the one part and the one text spec it is about.
    carried = {job.payload["unit_ref"]: job.payload["issues"] for job in run.repairs()}
    assert [(row["code"], row["text_spec_local_id"]) for row in carried[first]] == [
        ("visual_duplication", "note")
    ]
    assert [(row["code"], row["text_spec_local_id"]) for row in carried[second]] == [
        ("generic_filler", "story")
    ]
    state = run.state()
    assert (state["status"], state["ready"], state["review"]["issues"]) == ("ready", True, [])
    # No question is put to the traveller and the layout is not made again: one
    # plan, the same phase, and nothing asked but the three steps of the text.
    assert (services.current_plan(run.trip).pk, EditorialPlan.objects.count()) == (plan_before, 1)
    assert Trip.objects.get(pk=run.trip.pk).phase == phase_before
    assert {asked for asked, _selector in run.model.asked} == {"l5_plan", "l5_write", "l5_review"}
    assert {job.operation for job in run.jobs()} == {"l5_plan", "l5_write", "l5_review"}


def test_pe21_a_sequence_the_sources_do_not_support_is_the_reviewers_word_the_code_cannot_prove(
    runner,
):
    run = runner
    run.to_the_review()
    twice = review(issue("contradiction", sources=["answer:a05"]))
    run.review(twice, twice)
    run.write("u02", another_title())
    run.drain()
    found, again = Review.objects.order_by("number")
    # The sources are valid and accepted; about an order of events they prove
    # nothing. The issue is stored as the word of the reviewer alone.
    for stored in (found, again):
        [row] = stored.issues
        assert (row["origin"], row["proven"], row["proof"]) == ("model", False, None)
        assert row["source_refs"] == ["answer:a05"]
    (repair,) = run.repairs()
    assert [row["code"] for row in repair.payload["issues"]] == ["contradiction"]
    # After the bound it is still the word of the reviewer alone: the step
    # ends done and the text stands blocked on it -- the owner can weigh it
    # and acknowledge it; nothing here calls that outcome a failure.
    last = run.reviews()[-1]
    assert last.status == DONE
    assert last.result["state"] == "blocked" and last.result["proven"] is False
    state = run.state()
    assert (state["status"], state["ready"]) == ("blocked", False)
    assert [(row["code"], row["proven"]) for row in state["review"]["issues"]] == [
        ("contradiction", False)
    ]
    assert state["flow"]["failed"] is None
