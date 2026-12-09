"""The job of L4, end to end against the stand-ins: the input a boundary is
given, built from real records only; that a boundary of the interview asks for
one extraction and a structured click for none; that the same answers are
asked for once whatever asks again; that a revision that moved on is 409 and
keeps nothing; that a refused call leaves the answers pending and the job
says why; and where a page reads the state of it all.

The photos, their analyses, the grouping and the plan are real, as the
answers are (``tests.test_interview_kit``, ``tests.l4``). The gateway is stood
in for by ``tests.l1.Gateway``, which runs the validators the layer gave it.
No model is called.
"""

import uuid
from datetime import timedelta

import pytest
from django.utils import timezone

from tests import l4 as mine
from tests.l1 import Gateway
from tests.l2 import Model
from tests.l3 import move_on
from tests.test_interview_kit import (
    Book,
    current,
    new_key,
    say,
    session_of,
)
from tests.test_interview_kit import models_in_settings as models_in_settings
from travelbook.contracts.problems import Problem, refusal
from travelbook.core.errors import ApiError
from travelbook.interview import services
from travelbook.jobs import registry, runner
from travelbook.jobs import services as jobs
from travelbook.jobs.models import Job, Status
from travelbook.knowledge import l4, l4_job
from travelbook.knowledge.models import Claim, Extraction

pytestmark = pytest.mark.django_db

CUE = mine.CUE_TEXT
STORY = mine.STORY_TEXT


@pytest.fixture
def book(trip):
    """The trip of the kit with the plan of ``pe-07`` in force: the trip these
    tests walk through, whose answers a boundary covers."""
    planned = Book(trip).begin()
    planned.plan(planned.fixtured("pe-07.json")["funnels"][0], active=["f01"])
    return planned


@pytest.fixture
def registered(monkeypatch):
    """The handler the runner runs for ``l4``, answered by the registry's own
    lookup -- the public way in; the app's registration stands untouched, and
    the test's handler is what ``handler_for("l4")`` says for as long as the
    test runs."""
    real = registry.handler_for

    def with_gateway(gateway):
        handler = l4_job.make_handler(gateway, model_id=mine.MODEL)
        monkeypatch.setattr(
            registry,
            "handler_for",
            lambda operation: handler if operation == "l4" else real(operation),
        )
        return handler

    yield with_gateway


# --- What a call is given ------------------------------------------------------


def test_the_input_is_what_the_stores_hold(book):
    mine.walked(book)
    mine.remember(book)
    found = l4.pending(book.trip, mine.payload_of(book), book.trip.current_revision)
    context = found.context()
    entries = {entry["id"]: entry for entry in context["answers"]}
    # Four answers of the funnel, the story of the example, and the story the
    # memory was made from.
    assert len(entries) == 6
    by_text = {entry["text"]: entry for entry in context["answers"] if entry["text"]}
    taste = by_text["Вкус"]
    assert (taste["kind"], taste["status"], taste["funnel"], taste["stage"]) == (
        "question",
        "answered",
        "f01",
        1,
    )
    spicy_choice = by_text["Некоторые блюда слишком острые"]
    assert (spicy_choice["stage"], spicy_choice["funnel"]) == (2, "f01")
    hero = next(entry for entry in context["answers"] if entry["text"] is None)
    assert (hero["kind"], hero["status"], hero["stage"]) == ("question", "answered", 3)
    cue = by_text[CUE]
    assert (cue["stage"], cue["funnel"], cue["kind"]) == (4, "f01", "question")
    story = by_text[STORY]
    assert (story["kind"], story["funnel"], story["stage"]) == ("story", None, None)
    station = by_text["Долго ждали на вокзале"]
    assert (station["kind"], station["funnel"]) == ("story", None)
    # What the trip knows: the claims the person stated (the taste at the
    # first stage, the spicy dishes at the second), the memory it holds, and
    # what L1 saw of its photos.
    assert [claim["predicate"] for claim in context["known_claims"]] == ["impression", "sensory"], (
        context["known_claims"]
    )
    assert context["known_claims"][1]["value"] == "some_dishes_too_spicy"
    assert [memory["summary"] for memory in context["memories"]] == ["Дорога домой"]
    assert context["memories"][0]["topic_refs"] == [book.aliases["topic:food"]]
    described = [
        photo["description"] for topic in context["relevant_topics"] for photo in topic["photos"]
    ]
    assert described and all(described)
    # The plan in force, the session's budget and the stop state, as the
    # boundary reported them. ``pe-07`` is the plan: one funnel.
    assert [funnel["local_id"] for funnel in context["available_funnels"]] == ["f01"]
    assert context["current_funnel"] is None
    assert context["budget"]["spent_steps"] == session_of(book).steps_displayed
    assert context["budget"]["remaining_steps"] == (
        context["budget"]["max_system_steps"] - context["budget"]["spent_steps"]
    )
    assert context["stop"] == {"stopped": False, "finished": True}
    assert set(context["constraints"]) >= {"references_are_what_this_call_was_shown"}
    assert [allowed["type"] for allowed in context["allowed_component_types"]] == list(
        l4.OFFERED_TYPES
    )
    # What identifies the input: the covered answers' ids, and nothing else.
    assert found.input_hash() == l4.input_hash(found.entries)
    assert found.shown.originals == {entry.ref: entry.text for entry in found.entries if entry.text}


def test_the_whole_input_fits_one_call_when_the_budget_holds(book):
    mine.walked(book)
    found = l4.pending(book.trip, mine.payload_of(book), book.trip.current_revision)
    split = l4.chunks(found)
    assert split.refused == ()
    [chunk] = split.chunks
    # One call for everything: the answers of the funnel and the story
    # together, which name no single funnel as the current one.
    assert len(chunk.entries) == 5
    assert chunk.funnel is None


# --- What a boundary covers ------------------------------------------------------


def test_the_uncovered_answers_are_exactly_those_no_extraction_lists(book):
    mine.walked(book)
    payload = mine.payload_of(book)
    gateway = Gateway(mine.response())
    mine.run(book.trip, payload, gateway)
    found = l4.pending(book.trip, payload, book.trip.current_revision)
    assert found.entries == ()
    # A story arrives after the run: the boundary names everything again, and
    # the run covers only what no applied extraction lists.
    services.story(book.trip, text="Ещё рассказ.", idempotency_key=new_key())
    later = l4.pending(book.trip, mine.payload_of(book), book.trip.current_revision)
    assert [entry.kind for entry in later.entries] == ["story"]
    assert len(later.entries) == 1


def test_a_boundary_enqueues_one_job_and_a_structured_click_enqueues_none(book):
    shown = current(book)
    answered = say(book, shown, option_ids=["s1_taste"])
    assert answered["job_state"] is None
    assert not Job.objects.filter(trip=book.trip, operation="l4").exists()
    # The choice of the second stage, and the photo picked at the third, are
    # structured clicks too.
    say(book, current(book), option_ids=["s2_spicy"])
    assert not Job.objects.filter(trip=book.trip, operation="l4").exists()
    say(book, current(book), asset_id=current(book)["photos"][0]["ref"])
    assert not Job.objects.filter(trip=book.trip, operation="l4").exists()
    # The words of the fourth stage end the funnel: one boundary, one job.
    ended = say(book, current(book), text=CUE)
    assert ended["job_state"]["pending"] == 4
    [job] = Job.objects.filter(trip=book.trip, operation="l4")
    assert (job.status, job.payload["finished"]) == (Status.QUEUED, True)
    assert [entry["stage"] for entry in job.payload["answers"]] == [1, 2, 3, 4]
    # The same answers named again are the same job.
    state = mine.boundary(book)
    assert state["pending"] == 4
    assert Job.objects.filter(trip=book.trip, operation="l4").count() == 1
    # A story is a boundary of its own: it names every answer, and the job is
    # another one.
    services.story(book.trip, text=STORY, idempotency_key=new_key())
    assert Job.objects.filter(trip=book.trip, operation="l4").count() == 2


def test_a_story_is_a_boundary_while_the_interview_stands_stopped(book):
    services.stop(book.trip)
    kept = services.story(book.trip, text=STORY, idempotency_key=new_key())
    assert kept["job_state"]["pending"] == 1
    assert session_of(book).status == "stopped"
    payload = mine.payload_of(book)
    assert payload["stopped"] is True
    assert payload["finished"] is False


def test_what_the_boundary_names_is_references_only(book):
    services.story(book.trip, text=STORY, idempotency_key=new_key())
    payload = mine.payload_of(book)
    [entry] = payload["answers"]
    assert set(entry) == {"ref", "funnel", "stage"}
    assert entry["ref"].startswith("answer:")
    assert STORY not in str(payload)


# --- The handler -----------------------------------------------------------------


def test_the_same_input_asked_twice_makes_one_call(book):
    mine.walked(book)
    payload = mine.payload_of(book)
    gateway = Gateway(mine.response())
    mine.run(book.trip, payload, gateway)
    assert gateway.calls == 1
    again = Gateway(mine.response(act=mine.action(reason="Другая причина.")))
    second = mine.run(book.trip, payload, again)
    assert again.calls == 0
    # Nothing of the boundary is left to cover: no call, no row, no second
    # answer asked for -- the run that applied before is the one there is.
    assert second == {
        "operation": "l4",
        "asked": False,
        "covered": 0,
        "claims_duplicate": 0,
        "extractions": [],
    }
    assert Extraction.objects.filter(trip=book.trip).count() == 1


def test_an_answer_the_twin_covered_is_skipped_never_refused(book):
    """Two overlapping jobs, one at the model while the other applies (N1):
    the younger's answer is validated against the chunk AS SHOWN -- the
    answers the payload names, the ones the twin covered included -- and what
    is applied is what is new alone. The answer the twin stored is skipped,
    never refused."""
    mine.walked(book)
    read = mine.pending_of(book)
    twin_payload = {
        "answers": [
            {"ref": entry.ref, "funnel": entry.funnel, "stage": entry.stage}
            for entry in read.entries
            if entry.funnel
        ],
        "spent_steps": 0,
        "stopped": False,
        "finished": True,
    }
    payload = mine.payload_of(book)
    cue = next(entry for entry in read.entries if entry.text == CUE)
    story = next(entry for entry in read.entries if entry.kind == "story")
    shared = mine.claim_entry(
        "k01",
        book.aliases["topic:food"],
        book.aliases["topic:food"],
        "led_to_quiet",
        "yes",
        sources=[story.ref, cue.ref],
    )
    fired: list = []

    def at_the_model(prompt):
        if fired:
            return mine.response()
        fired.append(prompt)
        # While the younger job waits for its answer, the twin -- the older
        # job, of the boundary that ended the funnel first -- runs and
        # applies the answers of the funnel.
        mine.run(
            book.trip,
            twin_payload,
            Gateway(mine.response()),
            created_at=timezone.now() - timedelta(seconds=30),
        )
        return mine.response(claims=[shared])

    result = mine.run(book.trip, payload, Model(at_the_model))
    assert result["covered"] == 1, "only what is new is applied"
    rows = list(Extraction.objects.filter(trip=book.trip, status="applied").order_by("created_at"))
    assert [row.answer_refs for row in rows] == [
        [entry.ref for entry in read.entries if entry.funnel],
        [story.ref],
    ]
    claim = Claim.objects.get(trip=book.trip, predicate="led_to_quiet")
    assert claim.source_refs == [story.ref, cue.ref]


def test_a_worker_that_dies_between_the_call_and_the_apply_pays_nothing_again(book, monkeypatch):
    """The answer of the chunk is kept with the job before it is written: a
    worker that dies there is followed by a redelivery that reads the
    checkpoint and applies it -- one paid call, one stored chunk."""
    mine.walked(book)
    payload = mine.payload_of(book)
    gateway = Gateway(mine.response())

    def dying_apply(*args, **kwargs):
        raise RuntimeError("the worker died here")

    monkeypatch.setattr(l4, "apply", dying_apply)
    with pytest.raises(RuntimeError):
        mine.run(book.trip, payload, gateway)
    monkeypatch.undo()
    row = Job.objects.get(trip=book.trip, operation="l4", status=Status.RUNNING)
    kept = (row.result or {}).get("answers", {})
    assert kept, "the answer of the chunk stands with the job"
    assert gateway.calls == 1
    # The redelivery reads the checkpoint and writes what was paid for.
    again = Gateway(mine.response())
    handler = l4_job.make_handler(again, model_id=mine.MODEL)
    row = Job.objects.get(pk=row.pk)
    result = handler(
        mine.Job(trip=book.trip, payload=payload, revision=book.trip.current_revision).backed(row)
    )
    assert again.calls == 0
    assert result["covered"] == 5
    extraction = mine.applied(book.trip)
    assert len(extraction.answer_refs) == 5


def test_a_lost_lease_stops_the_run(monkeypatch, book):
    """The lease is checked before every call: lost, the run stops -- nothing
    more is paid, nothing is written by the worker that lost it."""
    mine.walked(book)
    gateway = Gateway(mine.response())
    monkeypatch.setattr(jobs, "lease_is_ours", lambda job: False)
    result = mine.run(book.trip, mine.payload_of(book), gateway)
    assert result.get("stopped") == "lease_lost"
    assert gateway.calls == 0
    assert Extraction.objects.filter(trip=book.trip).exists() is False


def test_a_lost_lease_writes_nothing_a_checkpoint_kept(book, monkeypatch):
    """The lease is honoured before every write as well (N3): the run's first
    ask finds the lease held, and the ask before the write finds it lost --
    the checkpointed answer an earlier attempt paid for is not written by the
    worker that lost the lease; it waits for the worker that holds the job."""
    mine.walked(book)
    payload = mine.payload_of(book)
    gateway = Gateway(mine.response())

    def dying_apply(*args, **kwargs):
        raise RuntimeError("the worker died here")

    monkeypatch.setattr(l4, "apply", dying_apply)
    with pytest.raises(RuntimeError):
        mine.run(book.trip, payload, gateway)
    monkeypatch.undo()
    row = Job.objects.get(trip=book.trip, operation="l4", status=Status.RUNNING)
    kept = (row.result or {}).get("answers", {})
    assert kept and gateway.calls == 1
    before = mine.counts(book.trip)
    asked = {"n": 0}

    def lease(job):
        asked["n"] += 1
        # The lease held while the run began and was lost at the ask before
        # the write.
        return asked["n"] <= 1

    monkeypatch.setattr(jobs, "lease_is_ours", lease)
    result = l4_job.make_handler(Gateway(mine.response()), model_id=mine.MODEL)(
        mine.Job(trip=book.trip, payload=payload, revision=book.trip.current_revision).backed(row)
    )
    assert asked["n"] == 2, "the lease was asked before the run and before the write"
    assert result.get("stopped") == "lease_lost"
    assert result["asked"] is True and result["extractions"] == []
    assert mine.counts(book.trip) == before


def test_a_lost_lease_records_no_refused_group(book, settings, monkeypatch):
    """The rows of a refused group are written by the lease holder alone (N3):
    a worker that lost the lease pays nothing and keeps nothing -- not even
    the refusal of a group that fits no call."""
    settings.L4_INPUT_TOKENS = l4.output_reserve() + 100
    mine.walked(book)
    before = mine.counts(book.trip)
    gateway = Gateway(mine.response())
    monkeypatch.setattr(jobs, "lease_is_ours", lambda job: False)
    result = mine.run(book.trip, mine.payload_of(book), gateway)
    assert result.get("stopped") == "lease_lost"
    assert gateway.calls == 0
    assert mine.counts(book.trip) == before


def test_a_lost_lease_keeps_no_failure_row(book, monkeypatch):
    """The failure row is a write like any other (N3): a worker that lost the
    lease while the call ran keeps no row of its own -- the error still goes
    to the runner, which fences the finish."""
    mine.walked(book)
    asked = {"n": 0}

    def lease(job):
        asked["n"] += 1
        # The lease held while the run began and was lost while the call ran.
        return asked["n"] <= 2

    monkeypatch.setattr(jobs, "lease_is_ours", lease)
    gateway = Gateway(ApiError("provider_unavailable", "The provider did not answer.", 503))
    with pytest.raises(ApiError):
        mine.run(book.trip, mine.payload_of(book), gateway)
    assert asked["n"] >= 2, "the lease was asked before the call and before the write"
    assert Extraction.objects.filter(trip=book.trip).exists() is False


def test_a_moved_revision_is_409_and_keeps_nothing(book):
    mine.walked(book)
    payload = mine.payload_of(book)
    move_on(book.trip)
    before = mine.counts(book.trip)
    with pytest.raises(ApiError) as caught:
        mine.run(book.trip, payload, Gateway(mine.response()), revision=1)
    assert (caught.value.status, caught.value.code) == (409, "conflict")
    # Nothing was kept, and no failure stands behind the answers: a revision
    # that moved on is not a failure of the extraction.
    assert mine.counts(book.trip) == before
    assert Extraction.objects.filter(trip=book.trip).count() == 0


def test_the_handler_uses_the_completer_it_was_given_and_keeps_the_call(book):
    mine.walked(book)
    payload = mine.payload_of(book)
    gateway = Gateway(mine.response())
    mine.run(book.trip, payload, gateway)
    [prompt] = gateway.asked
    assert (prompt.operation, prompt.selector, prompt.prompt_version) == (
        "l4",
        "answers",
        l4.PROMPT_VERSION,
    )
    assert gateway.schemas == ["l4"]
    extraction = mine.applied(book.trip)
    assert extraction.model_call_ids == [str(gateway.answers[0].model_call_id)]
    assert (extraction.model_id, extraction.prompt_version) == (mine.MODEL, l4.PROMPT_VERSION)


# --- What a page reads -------------------------------------------------------------


def test_the_state_of_the_extractions_as_it_moves(book):
    first = l4.extraction_state(book.trip)
    assert (first["pending"], first["failed"], first["last"], first["job"]) == (0, 0, None, None)
    mine.walked(book)
    state = l4.extraction_state(book.trip)
    # The four answers of the funnel and the story of the example.
    assert state["pending"] == 5
    assert (state["failed"], state["last"]) == (0, None)
    payload = mine.payload_of(book)
    gateway = Gateway(mine.response())
    mine.run(book.trip, payload, gateway)
    state = l4.extraction_state(book.trip)
    assert (state["pending"], state["failed"]) == (0, 0)
    assert (state["last"]["status"], state["last"]["covered"]) == ("applied", 5)
    assert state["last"]["failure"] is None
    # The runner wrote the end of the attempt that came back.
    assert state["job"]["status"] == "succeeded"
    # A story after the run waits; a failed run after it leaves it waiting
    # behind a failure -- and an attempt on the clock keeps it merely
    # waiting (A13 of the review).
    services.story(book.trip, text="Ещё.", idempotency_key=new_key())
    gateway = Gateway(ApiError("provider_unavailable", "The provider did not answer.", 503))
    with pytest.raises(ApiError):
        mine.run(book.trip, mine.payload_of(book), gateway)
    state = l4.extraction_state(book.trip)
    assert (state["pending"], state["failed"]) == (1, 1)
    assert state["last"]["status"] == "failed"
    assert state["last"]["failure"]["code"] == "provider_unavailable"
    # The runner has put the retry on the clock: the job row of the attempt
    # stands failed with a retry_after, as it does when the attempts are not
    # used up.
    Job.objects.filter(trip=book.trip, operation="l4", status=Status.RUNNING).update(
        status=Status.FAILED,
        retryable=True,
        retry_after=timezone.now() + timedelta(minutes=5),
        error="The provider did not answer.",
        error_code="provider_unavailable",
        lease_owner="",
        lease_expires_at=None,
        finished_at=timezone.now(),
    )
    state = l4.extraction_state(book.trip)
    assert (state["pending"], state["failed"]) == (1, 0)
    assert state["job"]["status"] == "failed" and state["job"]["retry_after"] is not None
    Job.objects.filter(trip=book.trip, operation="l4", status=Status.FAILED).update(
        retry_after=None
    )
    # The run that applies after the failure leaves nothing behind it.
    gateway = Gateway(mine.response())
    mine.run(book.trip, mine.payload_of(book), gateway)
    state = l4.extraction_state(book.trip)
    assert (state["pending"], state["failed"]) == (0, 0)
    assert state["last"]["status"] == "applied"


def test_the_state_of_a_stopped_interview_names_the_waiting_story(book):
    services.stop(book.trip)
    services.story(book.trip, text=STORY, idempotency_key=new_key())
    assert l4.extraction_state(book.trip)["pending"] == 1


# --- The boundary holds whatever the configuration says (A12 of the review) ----------


def test_a_boundary_without_a_model_stores_the_answers_and_says_why(book, settings):
    settings.RUNWARE_MODEL_L4 = ""
    mine.walked(book)
    before = mine.counts(book.trip)
    state = mine.boundary(book)
    # The raw answers stand, and no job was made: the state says why.
    assert "RUNWARE_MODEL_L4" in state["reason"]
    assert state["pending"] == 0
    assert not Job.objects.filter(trip=book.trip, operation="l4").exists()
    assert mine.counts(book.trip) == before
    # With the model configured, the next boundary asks normally.
    settings.RUNWARE_MODEL_L4 = "deepseek:v4@flash"
    state = mine.boundary(book)
    assert "reason" not in state
    assert state["pending"] == 5


def test_the_maker_builds_the_completer_once_lazily(book):
    """The registry is given a maker: the completer is built at the first job
    and once -- nothing of the gateway exists before a job asks for it."""

    class Registry:
        """The registry of the runner, as its docstring has it."""

        def __init__(self):
            self.handlers = {}

        def register(self, operation, handler):
            self.handlers[operation] = handler

        def handler_for(self, operation):
            return self.handlers[operation]

    registry = Registry()
    made = []

    def make():
        made.append(1)
        return Gateway(mine.response())

    l4_job.register_maker(registry, make, model_id=mine.MODEL)
    assert made == [], "nothing is built at the registration"
    handler = registry.handler_for("l4")
    empty = {"answers": [], "spent_steps": 0, "stopped": False, "finished": True}
    handler(mine.Job(trip=book.trip, payload=empty, revision=book.trip.current_revision))
    assert len(made) == 1
    handler(mine.Job(trip=book.trip, payload=empty, revision=book.trip.current_revision))
    assert len(made) == 1


def test_a_failed_row_names_the_attempt_and_the_sent_chunk(book):
    mine.walked(book)
    payload = mine.payload_of(book)
    read = mine.pending_of(book)
    sent = l4.input_hash(read.entries)
    gateway = Gateway(ApiError("provider_unavailable", "The provider did not answer.", 503))
    with pytest.raises(ApiError):
        mine.run(book.trip, payload, gateway)
    failure = mine.failed(book.trip)
    # The hash names the chunk that was sent; the attempt names which call of
    # the gateway's ledger was the refused one.
    assert failure.input_hash == sent
    assert failure.failure["attempt"] == 1
    assert failure.failure["code"] == "provider_unavailable"


def test_a_refused_call_keeps_the_id_the_gateway_answered(book):
    """A call that gave no accepted answer is paid for all the same, and the
    refusal the gateway raises carries its id in the details (N6c): the row of
    the failure names it, as it names the calls that were answered."""
    mine.walked(book)
    payload = mine.payload_of(book)
    read = mine.pending_of(book)
    sent = l4.input_hash(read.entries)
    refused = refusal([Problem("$.memories[0]", "ref", "the claim does not hold")])
    refused.details["model_call_id"] = str(uuid.uuid4())
    gateway = Gateway(refused)
    with pytest.raises(ApiError):
        mine.run(book.trip, payload, gateway)
    failure = mine.failed(book.trip)
    assert failure.input_hash == sent
    assert failure.model_call_ids == [refused.details["model_call_id"]]
    assert failure.failure["problems"] != []


def test_a_refused_checkpointed_answer_keeps_its_hash_and_its_call(book, monkeypatch):
    """A failure row is true (N6): when the answer a checkpoint kept is
    refused at the write, the row names the chunk that was sent -- by the
    attempt before it -- and the call that produced it, as the row of a run
    that was sent names its own."""
    mine.walked(book)
    payload = mine.payload_of(book)
    gateway = Gateway(mine.response())

    def dying_apply(*args, **kwargs):
        raise RuntimeError("the worker died here")

    monkeypatch.setattr(l4, "apply", dying_apply)
    with pytest.raises(RuntimeError):
        mine.run(book.trip, payload, gateway)
    monkeypatch.undo()
    row = Job.objects.get(trip=book.trip, operation="l4", status=Status.RUNNING)
    [(hash_, answer_of)] = (row.result or {})["answers"].items()

    def refusing_apply(*args, **kwargs):
        raise refusal([Problem("$.claims[0]", "ref", "the claim does not hold")])

    monkeypatch.setattr(l4, "apply", refusing_apply)
    with pytest.raises(ApiError):
        mine.run(book.trip, payload, Gateway(mine.response()))
    # The newest failed row is the refusal of the redelivery; the first stands
    # for the attempt that died.
    failure = (
        Extraction.objects.filter(trip=book.trip, status="failed").order_by("-created_at").first()
    )
    assert failure.input_hash == hash_
    assert failure.model_call_ids == [answer_of["call"]]


def test_the_split_of_the_answers_is_computed_once(book, monkeypatch):
    """The split of the answers into chunks is computed once for a run (N10):
    the groups that fit no call and the plan of the calls read one ``Split``;
    the budget is measured once, whatever the shape of the input."""
    mine.walked(book)
    real = l4.chunks
    asked = {"n": 0}

    def counted(read):
        asked["n"] += 1
        return real(read)

    monkeypatch.setattr(l4, "chunks", counted)
    mine.run(book.trip, mine.payload_of(book), Gateway(mine.response()))
    assert asked["n"] == 1


def test_the_newest_job_of_the_state_is_read_once(book):
    """The newest job that ``extraction_state`` reads is one row read once
    (N12): its fields and its payload in one query."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    mine.walked(book)
    with CaptureQueriesContext(connection) as found:
        l4.extraction_state(book.trip)
    reads = [row["sql"] for row in found.captured_queries if "jobs_job" in row["sql"]]
    assert len(reads) == 1, reads


def test_the_state_when_the_newest_job_went_stale(book):
    """A job of a revision the trip left never runs again (A13, N12): the
    answers it named wait behind the failure that stands, and no retry is on
    the clock for it."""
    mine.walked(book)
    gateway = Gateway(ApiError("provider_unavailable", "The provider did not answer.", 503))
    with pytest.raises(ApiError):
        mine.run(book.trip, mine.payload_of(book), gateway)
    move_on(book.trip)
    # The runner ends a running job of a revision the trip left when it
    # finishes; its row is written so here.
    Job.objects.filter(trip=book.trip, operation="l4").update(
        status=Status.STALE,
        lease_owner="",
        lease_expires_at=None,
        retry_after=None,
        retryable=False,
        error="",
        error_code="",
        finished_at=timezone.now(),
    )
    state = l4.extraction_state(book.trip)
    assert (state["job"]["status"], state["job"]["retry_after"]) == ("stale", None)
    assert (state["pending"], state["failed"]) == (5, 5)


# --- The runner: what a refused call and a second delivery mean ----------------------


@pytest.mark.django_db(transaction=True)
def test_the_budget_refusing_the_call_pauses_the_job_and_the_answers_stay_pending(book, registered):
    registered(
        Gateway(
            ApiError(
                "budget_exhausted",
                "The project budget has no room for this call.",
                429,
                retryable=False,
            )
        )
    )
    say(book, current(book), option_ids=["s1_taste"])
    say(book, current(book), option_ids=["s2_spicy"])
    say(book, current(book), asset_id=current(book)["photos"][0]["ref"])
    before = mine.counts(book.trip)
    mine.walk_rest(book)
    [job] = Job.objects.filter(trip=book.trip, operation="l4")
    assert job.status == Status.PAUSED
    assert "budget" in job.reason
    # Nothing was paid for and nothing was kept: the answers wait, and the run
    # added only the failed row that says why.
    assert mine.counts(book.trip) == (*before[:4], 1, before[5])
    state = l4.extraction_state(book.trip)
    assert state["pending"] == 4
    assert state["last"]["failure"]["code"] == "budget_exhausted"


@pytest.mark.django_db(transaction=True)
def test_the_attempts_ending_fails_the_job_and_the_answers_stay_pending(book, registered, settings):
    settings.JOBS_MAX_ATTEMPTS = 1
    never = ApiError("provider_unavailable", "The provider did not answer.", 503, retryable=True)
    registered(Gateway(never))
    mine.walk(book)
    [job] = Job.objects.filter(trip=book.trip, operation="l4")
    assert (job.status, job.retryable, job.retry_after) == (Status.FAILED, True, None)
    assert job.error_code == "provider_unavailable"
    assert l4.extraction_state(book.trip)["pending"] == 4


@pytest.mark.django_db(transaction=True)
def test_a_younger_job_defers_while_an_older_one_runs_and_keeps_its_attempts(book, registered):
    """The younger of two overlapping jobs says "not now" while the older one
    runs (N1): the runner queues it again and the attempt is not consumed.
    When it runs after the twin, its pending set is recomputed -- the shared
    answers were paid for once, and the story answer applies after the twin."""
    fired: list = []

    def at_the_model(prompt):
        if fired:
            return mine.response()
        fired.append(prompt)
        # While the older job -- the boundary that ended the funnel -- waits
        # for its answer, the person tells the story: the younger job is made
        # and delivered, and defers behind the older one.
        services.story(book.trip, text=STORY, idempotency_key=new_key())
        younger = Job.objects.get(trip=book.trip, operation="l4", status=Status.QUEUED)
        assert gateway.calls == 1, "the younger paid nothing behind the older one"
        assert (younger.status, younger.attempts) == (Status.QUEUED, 0), (
            "a deferral keeps the attempts the job had"
        )
        return mine.response()

    gateway = Model(at_the_model)
    registered(gateway)
    mine.walk(book)
    twin, younger = Job.objects.filter(trip=book.trip, operation="l4").order_by("created_at")
    assert twin.status == Status.SUCCEEDED
    assert (younger.status, younger.attempts) == (Status.QUEUED, 0)
    assert gateway.calls == 1, "the shared answers were asked for once"
    assert Extraction.objects.get(trip=book.trip, status="applied").answer_refs == [
        entry["ref"] for entry in twin.payload["answers"]
    ]
    # The wait of the deferral has passed: the younger runs after the twin.
    Job.objects.filter(pk=younger.pk).update(run_after=None)
    assert runner.execute(younger.pk) == Status.SUCCEEDED
    younger = Job.objects.get(pk=younger.pk)
    assert (younger.status, younger.attempts) == (Status.SUCCEEDED, 1)
    assert gateway.calls == 2
    rows = list(Extraction.objects.filter(trip=book.trip, status="applied").order_by("created_at"))
    assert rows[-1].answer_refs == [
        entry["ref"]
        for entry in younger.payload["answers"]
        if entry["ref"] not in rows[0].answer_refs
    ]


@pytest.mark.django_db(transaction=True)
def test_a_redelivered_job_asks_once(book, registered):
    gateway = Gateway(mine.response())
    registered(gateway)
    mine.walk(book)
    [job] = Job.objects.filter(trip=book.trip, operation="l4")
    assert job.status == Status.SUCCEEDED
    assert gateway.calls == 1
    # The same message delivered again is one job, claimed once.
    assert runner.execute(job.id) is None
    assert gateway.calls == 1
    assert Job.objects.filter(trip=book.trip, operation="l4").count() == 1


@pytest.mark.django_db(transaction=True)
def test_the_whole_road_through_the_real_runner(book, registered):
    """One answer that ends a funnel, the job it enqueues at the commit, the
    extraction it applies, and what the answer then reports: the road a
    person's evening takes, once, with nothing asked twice."""
    gateway = Gateway(mine.response(act=mine.action(reason="Эпизод сохранён; дальше не нужно.")))
    registered(gateway)
    shown = current(book)
    assert say(book, shown, option_ids=["s1_taste"])["job_state"] is None
    say(book, current(book), option_ids=["s2_spicy"])
    say(book, current(book), asset_id=current(book)["photos"][0]["ref"])
    assert gateway.calls == 0
    ended = say(book, text=CUE)
    # What the answer reports is the state as its own transaction saw it: the
    # extraction runs at the commit, and the page reads it again after.
    state = ended["job_state"]
    assert (state["pending"], state["failed"]) == (4, 0)
    assert gateway.calls == 1
    now = l4.extraction_state(book.trip)
    assert (now["pending"], now["failed"]) == (0, 0)
    assert now["last"]["status"] == "applied"
    assert now["last"]["covered"] == 4
    extraction = mine.applied(book.trip)
    assert extraction.answer_refs == [
        entry["ref"] for entry in jobs.payload_of_latest(book.trip, "l4")["answers"]
    ]
    assert extraction.action["reason"] == "Эпизод сохранён; дальше не нужно."
