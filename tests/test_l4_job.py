"""The job of L4, end to end against the stand-ins: the input a boundary is
given, built from real records only; that a boundary of the interview names
its answers and asks for the one job of ``l4`` where a structured click
names none; that the same answers are asked for once whatever asks again;
that a revision that moved on is 409 and keeps nothing; that a refused call
leaves the answers pending and the job says why; that the output format the
provider's JSON mode needs is asked on every attempt of a paid call, and a
revision that moves between the attempts pays for no repair; that an
answer the checkpoint kept under other versions is asked again; that the
handler refuses to run inside a transaction; and where a page reads the
state of it all. Through the runner, once on the whole road: the job a
boundary enqueues runs the handler, the extraction is applied, and nothing
is asked twice; a budget refusal pauses the job and keeps no failure of the
extraction; and the answer of a paid call is kept with the job before the
write, so a worker that dies between the two pays nothing again.

The lease of a job, the attempts ending and the ends the runner writes are
the runner's on ``main``; the tests of the runner hold them
(``tests.test_jobs_services``, ``tests.test_jobs_worker``) and this file
does not rewrite them. One road of the extraction for a trip is this file's
own, said in its last section: a job of the trip waits only when ANOTHER
job of its trip and operation that started before it did -- ``started_at``
earlier, or the same moment with a smaller id, as the workers' clocks
wrote into the claims -- is running under a lease that has not run out. A
job that is no row of the database, or one not yet claimed, holds nothing
and is held by nothing. So the job that started first never waits, two jobs
never wait on each other, and of two jobs delivered at once the one claimed
later waits -- one wait costs ten to eighty seconds (the runner asks at the
wait the job named, at the reconciler's own period), and past the runner's
bound of waits the job pauses with the runner's own reason, which names
the gateway. The photos, their analyses, the grouping and the plan are
real, as the answers are (``tests.test_interview_kit``, ``tests.l4``). The
gateway is stood in for by ``tests.l1.Gateway``, which runs the validators
the layer gave it. No model is called.
"""

import json
import uuid

import pytest
from django.contrib.auth import get_user_model
from django.db import transaction
from django.test import override_settings
from django.utils import timezone

from tests import l4 as mine
from tests.l1 import Gateway
from tests.l2 import Model, runs_the_handler
from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l3 import move_on
from tests.test_gateway_completer import NOT_JSON, SNAPSHOT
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
from travelbook.interview.models import Answer, Extraction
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

# The job of a boundary is never handed to a worker by itself in a test
# (``tests.conftest``, ``HELD_BACK``): the handler under test is the test's
# stand-in, or the one the test registered. A test of the road hands the
# message to a worker itself (``mine.deliver(handed_over)``), or takes
# ``road_at_the_commit`` and has the profile deliver it at the commit.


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
    """A story given while the interview stands
    stopped is still a boundary: the extraction the story names is asked
    for -- exactly one job of ``l4`` stands on the trip, and it carries the
    stopped state in its own payload, not merely a ``pending`` count the
    state would show with no job at all. (Under the mutation "the boundary
    enqueues nothing" the unpack below finds no row.)"""
    services.stop(book.trip)
    kept = services.story(book.trip, text=STORY, idempotency_key=new_key())
    [job] = Job.objects.filter(trip=book.trip, operation="l4")
    assert (job.status, job.payload["stopped"], job.payload["finished"]) == (
        Status.QUEUED,
        True,
        False,
    )
    assert session_of(book).status == "stopped"
    payload = l4_job.payload_of(session_of(book))
    assert payload["stopped"] is True
    assert payload["finished"] is False
    assert kept["job_state"]["job"]["status"] == "queued"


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


def test_the_handler_refuses_to_run_inside_a_transaction(book):
    """(The twin of the plan's
    ``test_the_handler_refuses_to_pay_inside_a_transaction``) The paid call
    is made outside any transaction (spec/01): entered from inside one, the
    handler says so before any call, whoever entered it. The transaction of
    the caller is broken by the refusal, not used."""
    mine.walked(book)
    gateway = Gateway(mine.response())
    with pytest.raises(RuntimeError, match="outside any transaction"), transaction.atomic():
        mine.run(book.trip, mine.payload_of(book), gateway)
    assert gateway.calls == 0
    assert Extraction.objects.filter(trip=book.trip).count() == 0


def test_a_blank_model_is_refused_when_the_handler_is_made(book, settings):
    """(The twins of the plan's
    ``test_without_a_model_configured_the_handler_is_refused_when_it_is_made``
    and ``test_a_blank_model_id_is_refused_when_the_maker_is_made``) A blank
    ``RUNWARE_MODEL_L4`` is resolved when the handler is made, where the
    runner registers the handlers -- the deployment is refused at start,
    before any job, never a per-job retry of a start-up mistake; and an
    explicitly blank id is no model either. The stand-in was asked nothing,
    and nothing was kept."""
    gateway = Gateway(mine.response())
    settings.RUNWARE_MODEL_L4 = "  "
    with pytest.raises(ValueError, match="RUNWARE_MODEL_L4"):
        l4_job.make_handler(gateway)
    with pytest.raises(ValueError, match="blank"):
        l4_job.make_handler(gateway, model_id="")
    with pytest.raises(ValueError, match="blank"):
        l4_job.make_handler(gateway, model_id="   ")
    assert gateway.calls == 0
    assert Extraction.objects.filter(trip=book.trip).count() == 0


# --- What a page reads -------------------------------------------------------------


def test_the_state_of_the_extractions_as_it_moves(book):
    first = l4.extraction_state(book.trip)
    assert (first["pending"], first["failed"], first["last"], first["job"]) == (0, 0, None, None)
    mine.walked(book)
    state = l4.extraction_state(book.trip)
    # The four answers of the funnel and the story of the example; the job
    # of the last boundary is queued -- no worker received its message.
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


def test_a_two_funnel_walk_names_each_funnel_s_answers_and_the_state_reads_the_newest(
    trip,
):
    """The state of the extractions is read under the
    NEWEST boundary's job, one row: what waits is what the newest boundary
    named, never every answer the store holds. Two funnels asked for in one
    plan: the kitchen funnel's answers end it and its boundary names them
    (the state shows them pending); a first answer of the second funnel has
    a row in the store but no boundary named it yet -- four answers stand in
    the store, three wait. (The mutation ``newest_of -> None`` reads every
    answer of the store instead: four would wait, and the assert fails.)"""
    book = Book(trip).begin()  # a plan of its own, on a trip that has none
    funnels = book.funnels("transitions.json")
    book.plan(funnels["kitchen"], funnels["street"], active=["kitchen", "street"])
    say(book, current(book), option_ids=["k1_taste"])
    say(book, current(book), asset_id=current(book)["photos"][0]["ref"])
    say(book, current(book), text="Помню вкус.")  # the kitchen cue: one job, its answers
    [job] = Job.objects.filter(trip=book.trip, operation="l4")
    assert [entry["stage"] for entry in job.payload["answers"]] == [1, 3, 4]
    say(book, current(book), option_ids=["st1_seen"])  # the second funnel started
    assert Answer.objects.filter(trip=book.trip).count() == 4
    state = l4.extraction_state(book.trip)
    assert (state["pending"], state["failed"]) == (3, 0)


def test_a_retryable_gateway_error_fails_the_job_and_the_state_names_the_retry(
    book, registered, handed_over
):
    """The gateway's retryable refusal -- a 503, the
    provider is overloaded -- is a failure of the run: the job ends failed
    and retryable with the retry on the clock, and a failure row stands for
    it. The state keeps the answers merely waiting while the retry is
    scheduled (``failed == 0``), and a retry in the PAST keeps them waiting
    too -- a retry written is a retry scheduled, read as one. Only the
    row the runner writes with the attempts used up, retry_after None,
    leaves the four of them behind a failure (``failed == 4``)."""
    gateway = Gateway(
        ApiError(
            "provider_unavailable",
            "The provider is overloaded, try later.",
            503,
            retryable=True,
        )
    )
    registered(gateway)
    mine.walk(book)
    assert mine.deliver(handed_over) == ["failed"]
    [job] = Job.objects.filter(trip=book.trip, operation="l4")
    assert job.status == Status.FAILED
    assert job.retryable is True
    assert job.retry_after is not None
    state = l4.extraction_state(book.trip)
    assert (state["pending"], state["failed"]) == (4, 0)
    # A retry written to the PAST is still a retry scheduled -- the answer
    # keeps waiting (``failed == 0``) until the reconciler hands the job
    # over and it runs.
    Job.objects.filter(pk=job.pk).update(retry_after=timezone.now() - timezone.timedelta(seconds=1))
    state = l4.extraction_state(book.trip)
    assert (state["pending"], state["failed"]) == (4, 0)
    # Nothing scheduled now, the attempts spent -- the only row the runner
    # ever writes with ``retry_after`` None: the four fail.
    Job.objects.filter(pk=job.pk).update(retry_after=None, attempts=job.max_attempts)
    state = l4.extraction_state(book.trip)
    assert (state["pending"], state["failed"]) == (4, 4)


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


def test_a_boundary_enqueues_one_job_and_a_structured_click_enqueues_none(book):
    """The boundary asks for the one job of the operation ``l4`` inside the
    transaction that stored the answer; a structured click alone --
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


def test_the_budget_refusing_the_call_pauses_the_job_and_the_answers_stay_pending(
    book,
    registered,
    handed_over,
):
    """A budget refusal is no failure of the extraction: the runner
    pauses the job with its reason, and nothing is kept for it -- no row of a
    failure, and the answers wait for the resume. The pause happened on the
    one call the budget refused: the stand-in was asked exactly once, and
    never again."""
    budget_refusing = Gateway(
        ApiError(
            "budget_exhausted",
            "The project budget has no room for this call.",
            429,
            retryable=False,
        )
    )
    registered(budget_refusing)
    say(book, current(book), option_ids=["s1_taste"])
    say(book, current(book), option_ids=["s2_spicy"])
    say(book, current(book), asset_id=current(book)["photos"][0]["ref"])
    before = mine.counts(book.trip)
    mine.walk_rest(book)
    # The message of the boundary was held back: a worker receives it, runs
    # the job, and the budget refusal pauses it.
    assert mine.deliver(handed_over) == ["paused"]
    [job] = Job.objects.filter(trip=book.trip, operation="l4")
    assert job.status == Status.PAUSED
    assert "budget" in job.reason
    # Nothing was paid for and nothing was kept: the answers wait behind no
    # failure, and the state shows nothing failed.
    assert mine.counts(book.trip) == before
    assert budget_refusing.calls == 1
    state = l4.extraction_state(book.trip)
    assert (state["pending"], state["failed"]) == (4, 0)
    assert state["last"] is None


def test_the_whole_road_through_the_real_runner(book, registered, road_at_the_commit):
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
    # job it asked for stands queued. The message left at the commit and the
    # worker's run applied the extraction; the page reads the state again
    # after.
    state = ended["job_state"]
    assert state["job"]["status"] == "queued"
    assert (state["pending"], state["failed"]) == (4, 0)
    assert gateway.calls == 1
    now = l4.extraction_state(book.trip)
    assert (now["pending"], now["failed"]) == (0, 0)
    assert now["job"]["status"] == "succeeded"
    assert now["last"]["status"] == "applied"
    assert now["last"]["covered"] == 4
    extraction = mine.applied(book.trip)
    [row] = Job.objects.filter(trip=book.trip, operation="l4")
    assert extraction.answer_refs == [entry["ref"] for entry in row.payload["answers"]]
    assert extraction.action["reason"] == "Эпизод сохранён; дальше не нужно."


def test_a_job_delivered_twice_after_the_model_answered_stores_one_extraction(
    book,
    registered,
    handed_over,
):
    """(Not the plan's delivered-twice twin: that one is one job claimed
    once.) Here the second delivery arrives AFTER the first ended -- the
    job is succeeded, and a succeeded job is nothing to claim: the runner
    refuses it at the claim, runs nothing and asks nothing. The extraction
    the first stored is the only one. The message delivered is the one of
    the LAST boundary: the story names every answer, so the run covered
    all five of them."""
    gateway = Gateway(mine.response())
    registered(gateway)
    mine.walked(book)
    [cue_job, story_job] = Job.objects.filter(trip=book.trip, operation="l4").order_by(
        "created_at", "pk"
    )
    # A worker receives the message of the last boundary: the job runs, the
    # extraction covers everything both boundaries named, and one attempt
    # was spent.
    assert mine.deliver(handed_over[-1:]) == ["succeeded"]
    job = Job.objects.get(pk=story_job.pk)
    assert job.status == Status.SUCCEEDED
    assert job.attempts == 1
    assert gateway.calls == 1
    assert len(mine.applied(book.trip).answer_refs) == 5
    # Delivered once more after it ended: nothing to claim, nothing asked.
    assert runner.execute(job.id) is None
    assert gateway.calls == 1
    assert Extraction.objects.filter(trip=book.trip).count() == 1
    assert Job.objects.get(pk=cue_job.pk).status == Status.QUEUED


# --- The checkpoint of a paid call --------------------------------------------------


def test_a_worker_that_dies_between_the_call_and_the_apply_pays_nothing_again(book, monkeypatch):
    """(The twin of L3's checkpoint test) The answer of the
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
    """A failure row is true: when the answer the
    checkpoint kept is refused at the write, the row names the chunk that was
    sent -- by the attempt before it -- and the call that produced it, as the
    row of a run that was sent names its own. The run that dies is staged by
    a flag that lets the redelivery apply for real -- no
    ``monkeypatch.undo`` -- and the two failure rows that stand are named,
    the newest being the refusal, code ``invalid_contract``."""
    from travelbook.jobs import services as jobs

    mine.walked(book)
    payload = mine.payload_of(book)
    gateway = Gateway(mine.response())
    real_apply = l4.apply
    died = {"apply": 0}

    def dies_once(*args, **kwargs):
        died["apply"] += 1
        if died["apply"] == 1:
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
    with pytest.raises(RuntimeError):
        handler(job)
    row = Job.objects.get(pk=job.pk)
    [(hash_, kept)] = (row.result or {}).get(l4_job.ANSWERS_KEY, {}).items()

    def refusing_apply(*args, **kwargs):
        raise refusal([Problem("$.claims[0]", "ref", "the claim does not hold")])

    monkeypatch.setattr(l4, "apply", refusing_apply)
    with pytest.raises(ApiError):
        handler(row)
    # The redelivery asked nothing: the call the first attempt paid is the
    # only one.
    assert gateway.calls == 1
    # Two failure rows stand: the attempt that died, and the refusal of the
    # redelivery. The newest is the refusal -- the same hash, the same call.
    assert Extraction.objects.filter(trip=book.trip, status="failed").count() == 2
    failure = (
        Extraction.objects.filter(trip=book.trip, status="failed")
        .order_by("-created_at", "-pk")
        .first()
    )
    assert failure.failure["code"] == "invalid_contract"
    assert failure.input_hash == hash_
    assert failure.model_call_ids == [kept["model_call_id"]]


@override_settings(MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L4="deepseek:v4@flash")
def test_the_output_format_is_asked_of_every_attempt_of_a_call(book):
    """(The twin of the plan's
    ``test_the_l3_call_is_asked_in_the_json_output_format_on_every_attempt``,
    the live probe of 2026-12-09) The provider answers bare JSON only when
    the request carries the JSON output format; without it the answer comes
    back inside a Markdown fence, the parser refuses it, and every paid
    attempt is spent for nothing. The handler asks the logical call inside
    the gateway's own frame, so the first attempt AND the repair carry the
    format -- it is part of what the logical call is."""
    from tests.test_gateway_transport import Scripted, answer
    from travelbook.gateway.completer import make_completer
    from travelbook.gateway.transport import Usage
    from travelbook.jobs.models import Job as JobRow

    mine.walked(book)
    payload = mine.payload_of(book)
    script = Scripted(
        answer(NOT_JSON),
        answer(json.dumps(mine.response()), usage=Usage(1000, 200)),
    )
    handler = l4_job.make_handler(make_completer(transport=script))
    job = JobRow.objects.create(
        trip=book.trip,
        revision=book.trip.current_revision,
        operation="l4",
        input_hash="0" * 64,
        payload=dict(payload),
        max_attempts=3,
    )
    result = handler(job)

    assert len(script.requests) == 2  # the call and its one repair
    asked = {"type": "json_object"}
    assert script.requests[0].response_format == asked
    assert script.requests[1].response_format == asked
    assert result["covered"] == 5


@override_settings(MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L4="deepseek:v4@flash")
def test_a_moved_revision_pays_for_no_repair(book):
    """(The twin of the plan's
    ``test_a_revision_that_moves_between_the_attempts_costs_no_second_attempt``)
    The ``still_held`` the handler hands the real completer is the same read
    of the revision in force as the one the call is opened with, run before
    every paid attempt -- the repair included. The first answer is not one
    JSON object; while the repair is prepared the revision moves on: the
    repair asks nothing -- one request, one row of the call, 409, and no
    extraction stored."""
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

    mine.walked(book)
    transport = MovesRevision(
        answer(NOT_JSON),
        answer(json.dumps(mine.response()), usage=Usage(100, 20)),
        trip=book.trip,
    )
    handler = l4_job.make_handler(make_completer(transport=transport))
    job = JobRow.objects.create(
        trip=book.trip,
        revision=book.trip.current_revision,
        operation="l4",
        input_hash="0" * 64,
        payload=dict(mine.payload_of(book)),
        max_attempts=3,
    )
    with pytest.raises(ApiError) as caught:
        handler(job)
    assert (caught.value.code, caught.value.status) == ("conflict", 409)
    # The repair was never asked: the revision moved on before it was paid.
    assert len(transport.requests) == 1
    assert ModelCall.objects.count() == 1
    # Nothing was stored: the 409 kept no extraction.
    assert Extraction.objects.filter(trip=book.trip).count() == 0


def test_an_answer_kept_under_other_versions_is_asked_again(book, monkeypatch):
    """(The twin of the plan's
    ``test_an_answer_kept_under_another_model_is_not_kept``) The checkpoint
    of a paid call is bound to the versions it was asked under -- the model,
    the prompt version and the configuration. The model changed between two
    attempts, so what the first attempt paid for under model A is not kept
    for the second, which asks again under model B: the chunk is asked once
    more, and the checkpoint that follows holds the new answer under the
    run's versions -- the extraction is never built over an answer model A
    gave."""
    from travelbook.jobs import services as jobs

    mine.walked(book)
    payload = mine.payload_of(book)
    real_apply = l4.apply
    paid = {"apply": 0}

    def dies_once(*args, **kwargs):
        paid["apply"] += 1
        if paid["apply"] == 1:
            raise RuntimeError("the worker died after the call was paid")
        return real_apply(*args, **kwargs)

    monkeypatch.setattr(l4, "apply", dies_once)
    gateway_a = Gateway(mine.response())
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
    with pytest.raises(RuntimeError):
        l4_job.make_handler(gateway_a, model_id="model-a", checkpoint=jobs.checkpoint)(job)
    row = Job.objects.get(pk=job.pk)
    kept = (row.result or {}).get(l4_job.ANSWERS_KEY) or {}
    assert len(kept) == 1

    # The model changed under the same job: nothing of model A is kept.
    gateway_b = Gateway(mine.response())
    handler_b = l4_job.make_handler(gateway_b, model_id="model-b", checkpoint=jobs.checkpoint)
    result = handler_b(row)
    assert result["covered"] == 5
    # The chunk was asked again under model B; the extraction is model B's.
    assert gateway_b.calls == 1
    extraction = mine.applied(book.trip)
    assert extraction.model_id == "model-b"
    assert extraction.model_call_ids == [str(gateway_b.answers[0].model_call_id)]


@override_settings(LLM_MODE="offline")
def test_the_checkpoint_is_proved_on_the_road_the_runner_runs(book, monkeypatch, handed_over):
    """(The twin of the plan's
    ``test_the_checkpoint_of_a_plan_is_proved_on_the_road_the_runner_runs``)
    The answer of a paid call is kept with the job by the runner's own
    checkpoint service, wired into the handler at the START
    (``apps.ready()``, ``l4_job.register(..., checkpoint=
    job_services.checkpoint)``) -- not a checkpoint the test passes by hand.
    The boundary walks the funnel, the worker receives the job's message and
    dies between the call and the write; the redelivered message runs the
    same registered handler, reads the kept answer and applies it -- one
    call, one extraction, nothing asked twice."""
    from django.apps import apps

    from travelbook.gateway import runtime
    from travelbook.jobs import registry as job_registry
    from travelbook.jobs import services as job_services

    assert runtime.mode() == "offline"
    monkeypatch.setattr(job_registry, "_handlers", {})
    gateway = Gateway(mine.response())
    monkeypatch.setattr(runtime, "default_completer", lambda **given: gateway)
    apps.get_app_config("interview").ready()
    assert sorted(job_registry.registered()) == ["l3", "l3_targeted", "l4"]

    real_apply = l4.apply
    committed = {"apply": 0}

    def dies_once(*args, **kwargs):
        committed["apply"] += 1
        if committed["apply"] == 1:
            raise RuntimeError("the worker died before the extraction was committed")
        return real_apply(*args, **kwargs)

    monkeypatch.setattr(l4, "apply", dies_once)
    mine.walk(book)
    # A worker receives the message of the boundary: the job runs and the
    # worker dies between the paid call and the write -- the answer is kept
    # under the job, which ends FAILED.
    assert mine.deliver(handed_over) == ["failed"]
    [job] = Job.objects.filter(trip=book.trip, operation="l4")
    row = Job.objects.get(pk=job.pk)
    kept = (row.result or {}).get(l4_job.ANSWERS_KEY) or {}
    assert len(kept) == 1
    # The retry runs the same registered handler; the checkpoint is complete
    # and is committed -- one call, one extraction, nothing asked twice.
    job_services.retry(book.trip, job.pk)
    assert mine.deliver(handed_over) == ["succeeded"]
    assert gateway.calls == 1
    assert len(mine.applied(book.trip).answer_refs) == 4


# --- One road of the extraction for a trip ------------------------------------------


def test_an_extraction_of_the_trip_in_flight_makes_the_job_wait_and_nothing_is_asked(
    book, settings
):
    """The road of a trip's extraction is one attempt: a job of ``l4`` that
    finds ANOTHER job of its trip, started before it, running under a lease
    that has not run out raises the runner's own ``busy`` wait before any
    call -- the stand-in of the gateway was asked nothing, no extraction
    stands, and no failure row is kept (``_keep_failure`` is never reached).
    When the other job has ended, the same handler asks once and stores one
    extraction. (Trued for F7: every job asked about is a claimed row --
    ``runner.claim`` -- so the order of the two exists in their
    ``started_at``; on this head any other running job holds the road, so
    the trued test is GREEN here. Its RED is the old shape's: a handler run
    by hand on a stand-in job that is no row of the database never waits --
    say so in the report.)"""
    mine.walked(book)
    [earlier, later] = Job.objects.filter(trip=book.trip, operation="l4").order_by(
        "created_at", "pk"
    )
    held = runner.claim(earlier.id)
    record = runner.claim(later.id)
    assert held is not None and record is not None
    gateway = Gateway(mine.response())
    handler = l4_job.make_handler(gateway, model_id=mine.MODEL)
    with pytest.raises(ApiError) as caught:
        handler(record)
    error = caught.value
    assert (error.code, error.status, error.retryable) == ("busy", THROTTLED, True)
    assert error.details["retry_after_seconds"] == l4_job.IN_FLIGHT_RETRY_AFTER_SECONDS
    assert 0 < l4_job.IN_FLIGHT_RETRY_AFTER_SECONDS <= settings.JOBS_RETRY_MAX_SECONDS
    assert gateway.calls == 0
    assert Extraction.objects.filter(trip=book.trip).count() == 0
    assert Extraction.objects.filter(trip=book.trip, status="failed").count() == 0
    # The other job no longer runs: the road is free -- one call, and one
    # applied extraction covering everything the boundary named.
    assert runner.finish(held, {"ok": True}) == Status.SUCCEEDED
    result = handler(record)
    assert gateway.calls == 1
    assert result["covered"] == 5
    assert len(mine.applied(book.trip).answer_refs) == 5


def test_only_another_live_extraction_of_the_same_trip_holds_the_road(book):
    """One read decides what holds the road:
    ``another_extraction_in_flight`` answers for the trip and the operation
    of the job asked about, and is True only for ANOTHER job of the trip
    and of the operation ``l4`` that STARTED BEFORE the job asked about and
    runs under a lease that has not run out: the stranger's live job holds
    nothing of this trip (1), the live job of another operation holds
    nothing (2), the same-trip job that started before and ENDED holds
    nothing (3), and one whose lease ran out holds nothing (4) -- that same
    row with its lease written in the future again holds the road (5, the
    one positive: the rows were real holders). The asked job itself holds
    nothing (6), an id that is no row holds nothing (7), and the same-trip
    job that started AFTER the asked one holds nothing either, live (8).

    The read is the table of the road of the job the read is about -- the
    asked job -- and every row of the table is a row the RUNNER claimed,
    with its own moment after one reading of the clock: the rows were made
    first, then each claim a millisecond apart, the asked job's after every
    one but the later job's (8), so the starts are ordered by the claims
    and each lease runs from its own claim's moment (sixty seconds; the
    table stays inside them). A row nobody claimed has no ``started_at``:
    it reads no road, whoever runs (9), and proves nothing as a holder."""
    stranger = trips.create_trip(
        get_user_model().objects.create_user("stranger-of-l4", password="a passphrase for a test"),
        language="ru",
        consent=True,
    )

    def row(trip=book.trip, operation="l4", **given):
        return Job.objects.create(
            trip=trip,
            revision=given.pop("revision", trip.current_revision),
            operation=operation,
            input_hash=uuid.uuid4().hex * 2,
            payload={},
            max_attempts=1,
            status=Status.QUEUED,
            **given,
        )

    # Every row is made first; the asked job is claimed after every one but
    # the job that starts after it.
    stranger_live = row(trip=stranger, revision=stranger.current_revision)
    other_op = row(operation="l3")
    to_end = row()
    lease_back = row()
    asked = row()
    later = row()
    now = timezone.now()
    # Row 9, before any claim: the asked job exists and was never claimed --
    # it reads no road while nothing runs.
    assert l4_job.another_extraction_in_flight(book.trip, asked.pk) is False
    assert runner.claim(stranger_live.pk, now=now + timezone.timedelta(milliseconds=1)) is not None
    assert runner.claim(other_op.pk, now=now + timezone.timedelta(milliseconds=2)) is not None
    held_ended = runner.claim(to_end.pk, now=now + timezone.timedelta(milliseconds=3))
    assert held_ended is not None
    # Row 9, once more: the same-trip job that started before runs, and the
    # asked job, not claimed yet, still reads no road.
    assert l4_job.another_extraction_in_flight(book.trip, asked.pk) is False
    assert runner.claim(lease_back.pk, now=now + timezone.timedelta(milliseconds=4)) is not None
    assert runner.claim(asked.pk, now=now + timezone.timedelta(milliseconds=5)) is not None
    assert runner.claim(later.pk, now=now + timezone.timedelta(milliseconds=6)) is not None
    # Row 3: the same-trip job that started before the asked job ends.
    assert runner.finish(held_ended, {}) == Status.SUCCEEDED
    # Row 4: the lease of a same-trip job runs out (written in the past;
    # nobody finishes it).
    Job.objects.filter(pk=lease_back.pk).update(
        lease_expires_at=now - timezone.timedelta(seconds=1)
    )
    # Rows 1, 2, 3, 4, 6, 8: nothing of the trip and of the operation holds
    # the road -- the stranger's live job is of another trip, the live job
    # of another operation, the same-trip job ended, the lease ran out, the
    # asked job itself, and the same-trip job that started AFTER it, live.
    assert l4_job.another_extraction_in_flight(book.trip, asked.pk) is False
    # Row 5, the one positive: the same row whose lease ran out holds the
    # road again with its lease written in the future -- the rows were real
    # holders.
    Job.objects.filter(pk=lease_back.pk).update(
        lease_expires_at=now + timezone.timedelta(seconds=60)
    )
    assert l4_job.another_extraction_in_flight(book.trip, asked.pk) is True
    # Row 7: an id that is no row is held by nothing.
    assert l4_job.another_extraction_in_flight(book.trip, uuid.uuid4()) is False


def test_a_job_that_waits_for_an_extraction_in_flight_costs_no_attempt_through_the_real_runner(
    book, registered
):
    """Through the real runner: two boundaries of
    one trip leave two queued jobs of ``l4``. The first is claimed and not
    run -- it is in flight and started before the second. The second is
    executed and raises the runner's ``busy`` wait: it ends failed and
    retryable, with one wait and no attempt spent -- one read of the rows
    decided it -- the gateway was asked nothing and no extraction stands.
    Asked again while the first still runs (its wait put in the past, the
    reconciler hands it over, it is executed): it waits a second time --
    ``waits == 2``, an attempt was still not spent. Then the FIRST's lease
    runs out (written in the past, nobody finishes it) and the second is
    asked again by the service's own ``retry`` -- the handler's read frees
    the road by the lease alone, no end wrote it -- it runs once for
    everything both boundaries named: one paid call, one applied
    extraction."""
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
    # The second's wait has passed; the reconciler hands it over while the
    # first still runs: it waits a second time, and still pays nothing.
    Job.objects.filter(pk=second.pk).update(
        retry_after=timezone.now() - timezone.timedelta(seconds=1)
    )
    assert reconcile.reconcile(now=timezone.now())["resumed"] == 1
    assert runner.execute(second.id) == Status.FAILED
    row = Job.objects.get(pk=second.pk)
    assert (row.attempts, row.waits) == (1, 2)
    assert gateway.calls == 0
    # The first's lease runs out; nobody finishes it. The road is free.
    Job.objects.filter(pk=first.pk).update(
        lease_expires_at=timezone.now() - timezone.timedelta(seconds=1)
    )
    Job.objects.filter(pk=second.pk).update(
        retry_after=timezone.now() - timezone.timedelta(seconds=1)
    )
    # No reconciler: the service's own ``retry`` asks the second again, from
    # its failed row, and the handler's read frees the road by the lease
    # alone -- the first stays RUNNING under an expired lease, and that is
    # what the handler's read sees.
    from travelbook.jobs import services as jobs

    first_row = Job.objects.get(pk=first.pk)
    assert first_row.status == Status.RUNNING
    assert first_row.lease_expires_at < timezone.now()
    assert jobs.retry(book.trip, second.pk) is not None
    assert runner.execute(second.id) == Status.SUCCEEDED
    assert gateway.calls == 1
    assert len(mine.applied(book.trip).answer_refs) == 5
    # And the first was never ended: it is RUNNING still, under the lease
    # that ran out -- the road was freed by the lease alone.
    first_row = Job.objects.get(pk=first.pk)
    assert (first_row.status, first_row.lease_expires_at < timezone.now()) == (
        Status.RUNNING,
        True,
    )


def test_a_job_whose_boundary_has_nothing_left_to_cover_reads_no_road(
    book, registered, monkeypatch
):
    """A job whose boundary has NOTHING left to cover -- an applied
    extraction already lists every answer its payload names -- answers
    ``asked = False`` without the read that decides the road: even while a
    job of the trip that started before it still runs under a lease that
    has not run out, the empty boundary is answered before the road is
    read (``bool(found.entries) and another_extraction_in_flight(...)`` in
    ``extract``) and the gateway is asked nothing. The row of the job that
    would hold the road is real, claimed by the runner before the asked
    one was."""
    gateway = Gateway(mine.response())
    registered(gateway)
    mine.walked(book)
    payload = mine.payload_of(book)
    # The story job runs once and applies an extraction that covers every
    # answer the payload names.
    [cue, story] = Job.objects.filter(trip=book.trip, operation="l4").order_by("created_at", "pk")
    assert runner.execute(story.id) == Status.SUCCEEDED
    assert gateway.calls == 1
    assert len(mine.applied(book.trip).answer_refs) == 5
    # The road is held by a row the runner claimed: the cue job, claimed
    # before the asked job is, under a live lease.
    now = timezone.now()
    assert runner.claim(cue.id, now=now + timezone.timedelta(milliseconds=1)) is not None
    asked = Job.objects.create(
        trip=book.trip,
        revision=book.trip.current_revision,
        operation="l4",
        input_hash=uuid.uuid4().hex * 2,
        payload=dict(payload),
        max_attempts=1,
        status=Status.QUEUED,
    )
    assert runner.claim(asked.id, now=now + timezone.timedelta(milliseconds=2)) is not None
    reads = {"calls": 0}

    def read_the_road(*args, **kwargs):
        reads["calls"] += 1
        return False

    monkeypatch.setattr(l4_job, "another_extraction_in_flight", read_the_road)
    result = l4_job.make_handler(gateway, model_id=mine.MODEL)(asked)
    # The boundary had nothing left to cover: answered immediately, nothing
    # asked, and the road was not even read.
    assert reads["calls"] == 0
    assert result["asked"] is False
    assert result["extractions"] == []
    assert gateway.calls == 1


def test_a_job_that_waits_past_the_bound_is_paused_with_the_reason_of_the_runner(book, registered):
    """(Driven as the runner's own
    ``test_a_job_that_waits_past_the_bound_is_paused_with_a_reason``) A job
    whose road is held is asked twenty-one times: the first claimed, its
    lease written anew in the future before each ask so that it never runs
    out. After the twenty-first the job is paused, ``attempts == 1`` (no
    attempt was spent), its ``reason`` names ``busy`` and the gateway, and
    the stand-in was asked nothing. One wait costs ten to eighty seconds as
    the runner times it -- the reconciler hands the job over when its wait
    has passed -- and past the runner's bound the job pauses with the
    runner's own reason, which names the gateway."""
    gateway = Gateway(mine.response())
    registered(gateway)
    mine.walk(book)
    services.story(book.trip, text=STORY, idempotency_key=new_key())
    [holder, waiter] = Job.objects.filter(trip=book.trip, operation="l4").order_by(
        "created_at", "pk"
    )
    held = runner.claim(holder.id)
    assert held is not None
    assert runner.execute(waiter.id) == Status.FAILED
    row = Job.objects.get(pk=waiter.pk)
    assert (row.status, row.retryable, row.attempts, row.waits) == (Status.FAILED, True, 1, 1)
    assert gateway.calls == 0
    for _ in range(runner.MAX_WAITS - 1):
        # The holder's lease is written anew so that it never runs out; the
        # waiter's wait has passed, the reconciler hands it over, and the
        # road is still held: it waits again.
        Job.objects.filter(pk=holder.pk).update(
            lease_expires_at=timezone.now() + timezone.timedelta(seconds=60)
        )
        Job.objects.filter(pk=waiter.pk).update(
            retry_after=timezone.now() - timezone.timedelta(seconds=1)
        )
        assert reconcile.reconcile(now=timezone.now())["resumed"] == 1
        assert runner.execute(waiter.id) == Status.FAILED
    row = Job.objects.get(pk=waiter.pk)
    assert (row.attempts, row.waits) == (1, runner.MAX_WAITS)
    assert gateway.calls == 0
    # The holder's lease is still live; the waiter's wait has passed, and
    # the reconciler hands it over for the ask after the bound.
    Job.objects.filter(pk=waiter.pk).update(
        retry_after=timezone.now() - timezone.timedelta(seconds=1)
    )
    assert reconcile.reconcile(now=timezone.now())["resumed"] == 1
    # The wait after the bound pauses the job with the runner's own reason.
    assert runner.execute(waiter.id) == Status.PAUSED
    row = Job.objects.get(pk=waiter.pk)
    assert (row.status, row.attempts, row.waits) == (Status.PAUSED, 1, runner.MAX_WAITS)
    assert "busy" in row.reason and "gateway" in row.reason
    assert gateway.calls == 0
