"""The job of L4, end to end against the stand-ins: the input a boundary is
given, built from real records only; that a boundary of the interview names
its answers where a structured click names none; that the same answers are
asked for once whatever asks again; that a revision that moved on is 409 and
keeps nothing; that a refused call leaves the answers pending and the job
says why; and where a page reads the state of it all.

The runner of PR-05 is not in this base: the lease of a job, the checkpoint of
a paid call, the deferral behind an older live one and the ends the runner
writes are the jobs sync's, and their tests run there. The photos, their
analyses, the grouping and the plan are real, as the answers are
(``tests.test_interview_kit``, ``tests.l4``). The gateway is stood in for by
``tests.l1.Gateway``, which runs the validators the layer gave it. No model is
called.
"""

import uuid

import pytest

from tests import l4 as mine
from tests.l1 import Gateway
from tests.l2 import Model
from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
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
from travelbook.interview import l4, l4_job, services
from travelbook.interview.models import Extraction
from travelbook.knowledge import analysis
from travelbook.knowledge.models import Claim, ObjectCandidate, PhotoAnalysis
from travelbook.trips import services as trips

# The fixtures of these tests pay the stand-in calls of L2 through the real
# job's path, and the handler refuses a paid call inside a transaction: the
# tests run outside one, as the tests of L1 and L2 do.
pytestmark = [pytest.mark.django_db, runs_the_handler]

CUE = mine.CUE_TEXT
STORY = mine.STORY_TEXT


@pytest.fixture
def book(trip):
    """The trip of the kit with the plan of ``pe-07`` in force: the trip these
    tests walk through, whose answers a boundary covers."""
    planned = Book(trip).begin()
    planned.plan(planned.fixtured("pe-07.json")["funnels"][0], active=["f01"])
    return planned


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
    answers' ids, and the last row read once, its revision joined -- three
    queries, ``made_in_revision`` costing no fetch of its own, the last row
    a failed attempt included."""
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
