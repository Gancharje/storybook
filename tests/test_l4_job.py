"""The job of L4, end to end against the stand-ins: the input a boundary is
given, built from real records only; that a boundary of the interview names
its answers and asks for the one job of ``l4`` where a structured click
names none; that the same answers are asked for once whatever asks again;
that a revision that moved on is 409 and keeps nothing; that a refused call
leaves the answers pending and the job says why; and where a page reads the
state of it all. Through the runner, once on the whole road: the job a
boundary enqueues runs the handler, the extraction is applied, and nothing
is asked twice; a budget refusal pauses the job and keeps no failure of the
extraction; and the answer of a paid call is kept with the job before the
write, so a worker that dies between the two pays nothing again.

The lease of a job, the attempts ending and the ends the runner writes are
the runner's on ``main``; the tests of the runner hold them
(``tests.test_jobs_services``, ``tests.test_jobs_worker``) and this file
does not rewrite them. One road of the extraction for a trip -- a job that
finds another extraction of its trip in flight waits and asks nothing -- is
this file's own, said in its last section. The photos, their analyses, the
grouping and the plan are real, as the answers are
(``tests.test_interview_kit``, ``tests.l4``). The gateway is stood in for by
``tests.l1.Gateway``, which runs the validators the layer gave it. No model
is called.
"""

import uuid

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from tests import l4 as mine
from tests import test_jobs_support as support
from tests.l1 import Gateway
from tests.l2 import Model, runs_the_handler
from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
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
from travelbook.core.errors import THROTTLED, ApiError
from travelbook.interview import l4, l4_job, services
from travelbook.interview.models import Extraction
from travelbook.jobs import reconcile, registry, runner
from travelbook.jobs.models import Job, Status
from travelbook.knowledge import analysis
from travelbook.knowledge.models import Claim, ObjectCandidate, PhotoAnalysis
from travelbook.trips import services as trips

# The fixtures of these tests pay the stand-in calls of L2 through the real
# job's path, and the handler refuses a paid call inside a transaction: the
# tests run outside one, as the tests of L1 and L2 do.
pytestmark = [pytest.mark.django_db, runs_the_handler]

CUE = mine.CUE_TEXT
STORY = mine.STORY_TEXT

# The broker of a test, from the base the jobs' tests share: the fence of
# the enqueue test of J1-3, where a boundary's message must not run by
# itself (the eager delivery of the test profile would end the job before
# the test reads its row).
broker = support.broker


@pytest.fixture(autouse=True)
def nothing_runs_by_itself(broker):
    """The handler under test is the test's stand-in (``mine.run``), and the
    eager delivery of the test profile would run the app's registered handler
    at every boundary of a walk, leaving rows the test never asked for; a
    test of the real road hands the message to a worker itself
    (``mine.deliver``)."""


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


def test_the_objects_of_a_photo_are_what_the_analyses_in_force_saw(book):
    """The context bounds a photo's objects by the accepted analyses in
    force: a candidate of another analysis of the same photo -- one not in
    force -- is not what L1 located in it now."""
    versions = analysis.versions_in_force()
    ghost = PhotoAnalysis.objects.create(
        trip=book.trip,
        revision=trips.revision_in_force(book.trip),
        asset_ref=book.aliases["asset:p01"],
        content_hash="e" * 64,
        status="accepted",
        description="Другой разбор той же фотографии.",
        model_call_id=uuid.uuid4(),
        model_id=versions.model_id,
        prompt_version="f" * 64,
        config_version=versions.config_version,
        input_hash="d" * 64,
    )
    ObjectCandidate.objects.create(
        trip=book.trip,
        revision=ghost.revision,
        asset_ref=ghost.asset_ref,
        label="призрак",
        attributes=[],
        certainty="visible",
        analysis=ghost,
    )
    mine.walked(book)
    found = l4.pending(book.trip, mine.payload_of(book), book.trip.current_revision)
    photos = [photo for topic in found.context()["relevant_topics"] for photo in topic["photos"]]
    [p01] = [photo for photo in photos if photo["asset_id"] == book.aliases["asset:p01"]]
    assert [row["label"] for row in p01["objects"]] == ["чашка кофе"]


def test_a_photo_whose_analyses_exist_but_none_in_force_brings_no_object(book, settings):
    """A photo whose analyses exist but none is accepted in force contributes
    no object to the input: the objects are what the accepted analyses in
    force located (``object_inputs`` is given exactly those analyses), so the
    candidates of an analysis out of force are not what the input carries."""
    mine.walked(book)
    # The versions in force move after the walk -- a model configured anew is
    # how an analysis falls out of force: the photo's analyses stand, none is
    # accepted in force now. The read raises no barrier (the extraction reads
    # what the trip holds); the interview's walk before it did.
    settings.RUNWARE_MODEL_L1 = "another:model"
    found = l4.pending(book.trip, mine.payload_of(book), book.trip.current_revision)
    photos = [photo for topic in found.context()["relevant_topics"] for photo in topic["photos"]]
    [p01] = [photo for photo in photos if photo["asset_id"] == book.aliases["asset:p01"]]
    assert p01["objects"] == []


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


def test_a_boundary_names_its_answers_and_a_structured_click_names_none(book):
    shown = current(book)
    answered = say(book, shown, option_ids=["s1_taste"])
    assert answered["job_state"] is None
    # The choice of the second stage, and the photo picked at the third, are
    # structured clicks too: no boundary of their own, and none asked for.
    say(book, current(book), option_ids=["s2_spicy"])
    say(book, current(book), asset_id=current(book)["photos"][0]["ref"])
    # The words of the fourth stage end the funnel: one boundary, and the
    # state its answer sees counts the four answers as waiting.
    ended = say(book, current(book), text=CUE)
    assert ended["job_state"]["pending"] == 4
    assert [entry["stage"] for entry in l4_job.entries_of(session_of(book))] == [1, 2, 3, 4]
    # A story is a boundary of its own: it names every answer.
    services.story(book.trip, text=STORY, idempotency_key=new_key())
    assert [entry["stage"] for entry in l4_job.entries_of(session_of(book))] == [
        1,
        2,
        3,
        4,
        None,
    ]


def test_a_story_is_a_boundary_while_the_interview_stands_stopped(book):
    services.stop(book.trip)
    kept = services.story(book.trip, text=STORY, idempotency_key=new_key())
    assert kept["job_state"]["pending"] == 1
    assert session_of(book).status == "stopped"
    payload = l4_job.payload_of(session_of(book))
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
        # While the younger job waits for its answer, the twin -- the job of
        # the boundary that ended the funnel first -- runs and applies the
        # answers of the funnel.
        mine.run(book.trip, twin_payload, Gateway(mine.response()))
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
    # The four answers of the funnel and the story of the example; the job
    # of the boundary is queued -- handed to the broker, not run.
    assert state["pending"] == 5
    assert (state["failed"], state["last"]) == (0, None)
    assert state["job"]["status"] == "queued"
    payload = mine.payload_of(book)
    gateway = Gateway(mine.response())
    mine.run(book.trip, payload, gateway)
    state = l4.extraction_state(book.trip)
    assert (state["pending"], state["failed"]) == (0, 0)
    assert (state["last"]["status"], state["last"]["covered"]) == ("applied", 5)
    assert state["last"]["failure"] is None
    # A story after the run waits; a failed run after it leaves it waiting
    # behind a failure (A13 of the review).
    services.story(book.trip, text="Ещё.", idempotency_key=new_key())
    gateway = Gateway(ApiError("provider_unavailable", "The provider did not answer.", 503))
    with pytest.raises(ApiError):
        mine.run(book.trip, mine.payload_of(book), gateway)
    state = l4.extraction_state(book.trip)
    assert (state["pending"], state["failed"]) == (1, 1)
    assert state["last"]["status"] == "failed"
    assert state["last"]["failure"]["code"] == "provider_unavailable"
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


def test_the_state_of_a_failed_last_row_is_read_in_three_queries(book):
    """The state is what a page reads at every answer: the applied rows, the
    newest job of the operation (its payload names the answers), and the last
    row read once, its revision joined -- three queries, ``made_in_revision``
    costing no fetch of its own, the last row a failed attempt included."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    mine.walked(book)
    gateway = Gateway(ApiError("provider_unavailable", "The provider did not answer.", 503))
    with pytest.raises(ApiError):
        mine.run(book.trip, mine.payload_of(book), gateway)
    assert mine.failed(book.trip).status == "failed"
    with CaptureQueriesContext(connection) as found:
        state = l4.extraction_state(book.trip)
    assert len(found.captured_queries) == 3, [row["sql"] for row in found.captured_queries]
    assert (state["pending"], state["failed"]) == (5, 5)
    assert state["last"]["status"] == "failed"
    assert state["last"]["made_in_revision"] == book.trip.current_revision


def test_two_rows_of_one_moment_the_id_breaks_the_tie(book):
    """Two rows of one moment: the state's reads order them by ``(created_at,
    pk)``, as the project's newest-row reads do -- of two rows written in the
    same instant the greater id is the one written behind, and the state shows
    it as ``last``. The rows are staged by INSERT with the moment and the ids
    pinned: a row of this table is written once (the trigger of ``0012``
    refuses the UPDATE that would equalise two moments), and ``created_at``
    stamps each insert -- so this is the only road to two rows of one
    moment."""
    from django.db import connection
    from django.utils import timezone

    mine.walked(book)
    found = mine.pending_of(book)
    [covered] = found.entries[:1]
    moment = timezone.now()
    written_first = uuid.UUID(int=1)
    written_behind = uuid.UUID(int=2)
    revision = trips.revision_in_force(book.trip)
    with connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO interview_extraction
                (id, created_at, trip_id, revision_id, input_hash, status,
                 answer_refs, model_call_ids, model_id, prompt_version,
                 config_version, counts, action, fallback_actions, failure)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s),
                   (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            [
                str(written_first),
                moment,
                book.trip.id,
                revision.id,
                "",
                "failed",
                "[]",
                "[]",
                mine.MODEL,
                l4.PROMPT_VERSION,
                l4.config_version(mine.MODEL),
                "{}",
                None,
                "[]",
                '{"code": "context_exceeded", "message": "no call fits this group of answers"}',
                str(written_behind),
                moment,
                book.trip.id,
                revision.id,
                l4.input_hash([covered]),
                "applied",
                f'["{covered.ref}"]',
                f'["{uuid.uuid4()}"]',
                mine.MODEL,
                l4.PROMPT_VERSION,
                l4.config_version(mine.MODEL),
                "{}",
                None,
                "[]",
                None,
            ],
        )
    state = l4.extraction_state(book.trip)
    # The applied row covers one of the five answers; the failed one covered
    # nothing when it was refused before any call.
    assert state["pending"] == 4
    assert state["failed"] == 0
    # The tie of the moment goes to the greater id: the applied row, written
    # behind the failed one, is what the state shows as last.
    assert state["last"]["extraction_id"] == str(written_behind)
    assert (state["last"]["status"], state["last"]["covered"]) == ("applied", 1)


# --- The boundary holds whatever the configuration says (A12 of the review) ----------


def test_a_boundary_without_a_model_stores_the_answers_and_says_why(book, settings):
    settings.RUNWARE_MODEL_L4 = ""
    mine.walked(book)
    before = mine.counts(book.trip)
    state = mine.boundary(book)
    # The raw answers stand, and no job was made: the state says why. What
    # waits is read from the store alone here -- the five answers no
    # extraction covers, whatever the configuration says.
    assert "RUNWARE_MODEL_L4" in state["reason"]
    assert state["pending"] == 5
    assert mine.counts(book.trip) == before
    # With the model configured, the next boundary answers the state alone.
    settings.RUNWARE_MODEL_L4 = "deepseek:v4@flash"
    state = mine.boundary(book)
    assert "reason" not in state
    assert state["pending"] == 5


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


# --- The jobs sync: a boundary asks, the runner runs, nothing is paid twice --------


def test_a_boundary_enqueues_one_job_and_a_structured_click_enqueues_none(book, broker):
    """The boundary asks for the one job of the operation ``l4`` inside the
    transaction that stored the answer (J1-3); a structured click alone --
    an option chosen, a photo picked -- enqueues none. The same answers
    named again are the same job, and a story is a boundary of its own."""
    shown = current(book)
    answered = say(book, shown, option_ids=["s1_taste"])
    assert answered["job_state"] is None
    assert not Job.objects.filter(trip=book.trip, operation="l4").exists()
    # The choice of the second stage, and the photo picked at the third, are
    # structured clicks too: no boundary of their own, and none asked for.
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


@pytest.mark.django_db(transaction=True)
def test_the_budget_refusing_the_call_pauses_the_job_and_the_answers_stay_pending(
    book,
    registered,
    broker,
):
    """A budget refusal is no failure of the extraction (J1-2): the runner
    pauses the job with its reason, and nothing is kept for it -- no row of a
    failure, and the answers wait for the resume."""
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
    # The message of the boundary is with the broker: a worker runs the job
    # and the budget refusal pauses it.
    assert mine.deliver(broker) == ["paused"]
    [job] = Job.objects.filter(trip=book.trip, operation="l4")
    assert job.status == Status.PAUSED
    assert "budget" in job.reason
    # Nothing was paid for and nothing was kept: the answers wait behind no
    # failure, and the state shows nothing failed.
    assert mine.counts(book.trip) == before
    state = l4.extraction_state(book.trip)
    assert (state["pending"], state["failed"]) == (4, 0)
    assert state["last"] is None


@pytest.mark.django_db(transaction=True)
def test_the_whole_road_through_the_real_runner(book, registered, broker):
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
    # What the answer reports is the state its own transaction saw: the job
    # it asked for is queued, its message with the broker, and nothing was
    # asked yet. The worker's run applies the extraction, and the page reads
    # the state again after.
    state = ended["job_state"]
    assert state["job"]["status"] == "queued"
    assert (state["pending"], state["failed"]) == (4, 0)
    assert gateway.calls == 0
    assert mine.deliver(broker) == ["succeeded"]
    assert gateway.calls == 1
    now = l4.extraction_state(book.trip)
    assert (now["pending"], now["failed"]) == (0, 0)
    assert now["last"]["status"] == "applied"
    assert now["last"]["covered"] == 4
    extraction = mine.applied(book.trip)
    [row] = Job.objects.filter(trip=book.trip, operation="l4")
    assert extraction.answer_refs == [entry["ref"] for entry in row.payload["answers"]]
    assert extraction.action["reason"] == "Эпизод сохранён; дальше не нужно."


@pytest.mark.django_db(transaction=True)
def test_a_job_delivered_twice_after_the_model_answered_stores_one_extraction(
    book,
    registered,
    broker,
):
    """A message delivered twice is one job, claimed once (the twin of the
    plan's delivered-twice test): the second delivery runs nothing and asks
    nothing -- the extraction the first stored is the only one."""
    gateway = Gateway(mine.response())
    registered(gateway)
    mine.walk(book)
    # The message of the boundary is with the broker: a worker runs the job
    # and the extraction is stored.
    assert mine.deliver(broker) == ["succeeded"]
    [job] = Job.objects.filter(trip=book.trip, operation="l4")
    assert job.status == Status.SUCCEEDED
    assert gateway.calls == 1
    # Delivered once more after it ended: nothing to claim, nothing asked.
    assert runner.execute(job.id) is None
    assert gateway.calls == 1
    assert Extraction.objects.filter(trip=book.trip).count() == 1


# --- The checkpoint of a paid call (J1-1) -------------------------------------------


def test_a_worker_that_dies_between_the_call_and_the_apply_pays_nothing_again(book, monkeypatch):
    """(M2 of the review, the twin of L3's checkpoint test) The answer of the
    call is kept with the job (``checkpoint``) the moment it is paid for --
    before the extraction is applied. A worker that dies there is followed by
    a redelivery that reads the checkpoint and applies it -- one paid call,
    one stored chunk."""
    from travelbook.jobs import services as jobs

    mine.walked(book)
    payload = mine.payload_of(book)
    gateway = Gateway(mine.response())
    real_apply = l4.apply
    committed = {"apply": 0}

    def dies_once(*args, **kwargs):
        committed["apply"] += 1
        if committed["apply"] == 1:
            raise RuntimeError("the worker died here")
        return real_apply(*args, **kwargs)

    monkeypatch.setattr(l4, "apply", dies_once)
    job = Job.objects.create(
        trip=book.trip,
        revision=book.trip.current_revision,
        operation="l4",
        input_hash="0" * 64,
        payload=dict(payload),
        max_attempts=3,
        attempts=1,
        status=Status.RUNNING,
        lease_owner="worker-of-the-test",
        lease_expires_at=timezone.now() + timezone.timedelta(seconds=60),
    )
    handler = l4_job.make_handler(gateway, model_id=mine.MODEL, checkpoint=jobs.checkpoint)
    with pytest.raises(RuntimeError, match="the worker died here"):
        handler(job)
    row = Job.objects.get(pk=job.pk)
    kept = row.result.get(l4_job.ANSWERS_KEY) or {}
    assert kept, "the answer of the chunk stands with the job"
    assert gateway.calls == 1
    # The redelivery reads the checkpoint and writes what was paid for.
    again = Gateway(mine.response())
    result = l4_job.make_handler(again, model_id=mine.MODEL, checkpoint=jobs.checkpoint)(row)
    assert again.calls == 0
    assert result["covered"] == 5
    extraction = mine.applied(book.trip)
    assert len(extraction.answer_refs) == 5


def test_a_refused_checkpointed_answer_keeps_its_hash_and_its_call(book, monkeypatch):
    """(N6 of the review) A failure row is true: when the answer the
    checkpoint kept is refused at the write, the row names the chunk that was
    sent -- by the attempt before it -- and the call that produced it, as the
    row of a run that was sent names its own."""
    from travelbook.jobs import services as jobs

    mine.walked(book)
    payload = mine.payload_of(book)
    gateway = Gateway(mine.response())

    def dying_apply(*args, **kwargs):
        raise RuntimeError("the worker died here")

    monkeypatch.setattr(l4, "apply", dying_apply)
    job = Job.objects.create(
        trip=book.trip,
        revision=book.trip.current_revision,
        operation="l4",
        input_hash="0" * 64,
        payload=dict(payload),
        max_attempts=3,
        attempts=1,
        status=Status.RUNNING,
        lease_owner="worker-of-the-test",
        lease_expires_at=timezone.now() + timezone.timedelta(seconds=60),
    )
    handler = l4_job.make_handler(gateway, model_id=mine.MODEL, checkpoint=jobs.checkpoint)
    with pytest.raises(RuntimeError):
        handler(job)
    monkeypatch.undo()
    row = Job.objects.get(pk=job.pk)
    [(hash_, kept)] = (row.result or {}).get(l4_job.ANSWERS_KEY, {}).items()

    def refusing_apply(*args, **kwargs):
        raise refusal([Problem("$.claims[0]", "ref", "the claim does not hold")])

    monkeypatch.setattr(l4, "apply", refusing_apply)
    with pytest.raises(ApiError):
        handler(row)
    # The newest failed row is the refusal of the redelivery; the first stands
    # for the attempt that died.
    failure = (
        Extraction.objects.filter(trip=book.trip, status="failed")
        .order_by("-created_at", "-pk")
        .first()
    )
    assert failure.input_hash == hash_
    assert failure.model_call_ids == [kept["model_call_id"]]


# --- One road of the extraction for a trip (J3) -------------------------------------


def test_an_extraction_of_the_trip_in_flight_makes_the_job_wait_and_nothing_is_asked(
    book, broker, settings
):
    """The road of a trip's extraction is one attempt: a job of ``l4`` that
    finds another job of its trip running under a lease that has not run out
    raises the runner's own ``busy`` wait before any call -- the stand-in of
    the gateway was asked nothing, no extraction stands, and no failure row
    is kept (``_keep_failure`` is never reached). When the other job has
    ended, the same handler asks once and stores one extraction."""
    mine.walked(book)
    [other] = Job.objects.filter(trip=book.trip, operation="l4").order_by("created_at")[:1]
    assert runner.claim(other.id) is not None
    gateway = Gateway(mine.response())
    with pytest.raises(ApiError) as caught:
        mine.run(book.trip, mine.payload_of(book), gateway)
    error = caught.value
    assert (error.code, error.status, error.retryable) == ("busy", THROTTLED, True)
    assert error.details["retry_after_seconds"] == l4_job.IN_FLIGHT_RETRY_AFTER_SECONDS
    assert 0 < l4_job.IN_FLIGHT_RETRY_AFTER_SECONDS <= settings.JOBS_RETRY_MAX_SECONDS
    assert gateway.calls == 0
    assert Extraction.objects.filter(trip=book.trip).count() == 0
    assert Extraction.objects.filter(trip=book.trip, status="failed").count() == 0
    # The other job no longer runs: the road is free -- one call, and one
    # applied extraction covering everything the boundary named.
    Job.objects.filter(pk=other.pk).update(
        status=Status.SUCCEEDED,
        lease_owner="",
        lease_expires_at=None,
        finished_at=timezone.now(),
    )
    gateway = Gateway(mine.response())
    mine.run(book.trip, mine.payload_of(book), gateway)
    assert gateway.calls == 1
    assert len(mine.applied(book.trip).answer_refs) == 5


def test_only_another_live_extraction_of_the_same_trip_holds_the_road(book, broker):
    """One query decides what holds the road:
    ``another_extraction_in_flight`` is True only for ANOTHER job of the trip
    and of the operation ``l4``, running under a lease that has not run out.
    A job that ended, one whose lease ran out, one of another operation, one
    of another trip, and the job whose id is given hold nothing."""
    now = timezone.now()
    lease = now + timezone.timedelta(seconds=60)

    def row(**given):
        fields = {
            "trip": book.trip,
            "revision": book.trip.current_revision,
            "operation": "l4",
            "input_hash": uuid.uuid4().hex * 2,
            "payload": {},
            "max_attempts": 1,
            "attempts": 1,
            "status": Status.RUNNING,
            "lease_owner": "worker-of-the-test",
            "lease_expires_at": lease,
        }
        return Job.objects.create(**{**fields, **given})

    row(status=Status.SUCCEEDED, lease_owner="", lease_expires_at=None, finished_at=now)
    assert l4_job.another_extraction_in_flight(book.trip, uuid.uuid4()) is False
    row(lease_expires_at=now - timezone.timedelta(seconds=1))
    assert l4_job.another_extraction_in_flight(book.trip, uuid.uuid4()) is False
    row(operation="l3")
    assert l4_job.another_extraction_in_flight(book.trip, uuid.uuid4()) is False
    stranger = trips.create_trip(
        get_user_model().objects.create_user("stranger-of-l4", password="a passphrase for a test"),
        language="ru",
        consent=True,
    )
    row(trip=stranger)
    assert l4_job.another_extraction_in_flight(book.trip, uuid.uuid4()) is False
    itself = row()
    assert l4_job.another_extraction_in_flight(book.trip, itself.id) is False
    row()
    assert l4_job.another_extraction_in_flight(book.trip, uuid.uuid4()) is True


@pytest.mark.django_db(transaction=True)
def test_a_job_that_waits_for_an_extraction_in_flight_costs_no_attempt_through_the_real_runner(
    book, registered, broker
):
    """Through the real runner: two boundaries of one trip leave two queued
    jobs of ``l4``. The first is claimed and not run -- it is in flight. The
    second is executed and raises the runner's ``busy`` wait: it ends failed
    and retryable, with one wait and no attempt spent, the gateway was asked
    nothing and no extraction stands. The first ends; the second's wait
    passes, the reconciler hands it over, and it runs once for everything
    both boundaries named -- one paid call, one applied extraction."""
    gateway = Gateway(mine.response(act=mine.action(reason="Эпизод сохранён; дальше не нужно.")))
    registered(gateway)
    mine.walk(book)
    services.story(book.trip, text=STORY, idempotency_key=new_key())
    [first, second] = Job.objects.filter(trip=book.trip, operation="l4").order_by(
        "created_at", "pk"
    )
    held = runner.claim(first.id)
    assert held is not None
    assert runner.execute(second.id) == Status.FAILED
    row = Job.objects.get(pk=second.pk)
    assert (row.status, row.retryable, row.attempts, row.waits) == (Status.FAILED, True, 1, 1)
    assert row.retry_after is not None
    assert gateway.calls == 0
    assert Extraction.objects.filter(trip=book.trip).count() == 0
    # The first ends as succeeded; the road is free.
    assert runner.finish(held, {"ok": True}) == Status.SUCCEEDED
    # The second's wait has passed; the reconciler queues it again.
    Job.objects.filter(pk=second.pk).update(
        retry_after=timezone.now() - timezone.timedelta(seconds=1)
    )
    assert reconcile.reconcile(now=timezone.now())["resumed"] == 1
    assert runner.execute(second.id) == Status.SUCCEEDED
    assert gateway.calls == 1
    assert len(mine.applied(book.trip).answer_refs) == 5
