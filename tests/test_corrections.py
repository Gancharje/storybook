"""The commands of the person over the records of a trip (PR-15):
``knowledge.corrections`` -- what it stores, what it refuses, and what it
names as out of force.

The trip is real (``tests.test_interview_kit``): its photos analysed and
grouped by the real jobs of L1 and L2, its plan applied from the synthetic
fixtures, its memory made from a story the person gave through the interview
itself. The request rows a correction excludes are written as the tests' own
stand-in for the producers (PR-19 owns their lifecycle). No model is called.
"""

import uuid
from datetime import timedelta

import pytest

from tests import l4 as mine
from tests.l3 import PROVENANCE
from tests.test_interview_kit import Book, new_key
from tests.test_interview_kit import models_in_settings as models_in_settings
from travelbook.catalog.models import ComponentRequest
from travelbook.core.errors import ApiError
from travelbook.interview import services as interview
from travelbook.interview.models import Answer
from travelbook.knowledge import corrections
from travelbook.knowledge import refs as knowledge_refs
from travelbook.knowledge import services as knowledge
from travelbook.knowledge.models import Correction, Funnel, Memory, Plan, Stage, Variant
from travelbook.trips import services as trips

pytestmark = pytest.mark.django_db

STORY = "Долго ждали на вокзале, и поезд пришёл ночью."
FIX = "На самом деле мы уехали только утром следующего дня."


@pytest.fixture
def book(trip):
    """The trip of the kit, with the plan of ``pe-07`` in force."""
    planned = Book(trip).begin()
    planned.plan(planned.fixtured("pe-07.json")["funnels"][0], active=["f01"])
    return planned


@pytest.fixture
def fresh(trip):
    """The trip of the kit with no plan yet: a plan of the test's own is the
    first one, and is written as the model answered it."""
    return Book(trip).begin()


def story_of(book, text: str = STORY) -> str:
    """A story the person gave through the interview itself; its reference."""
    kept = interview.story(book.trip, text=text, idempotency_key=new_key())
    return f"answer:{kept['answer_id']}"


def memory_of(book, answer_ref: str, claims=(), **given) -> Memory:
    """A memory in force made from that story, the way L4 records one. It is
    the memory the fixtures name ``memory:m01``: the first of the trip."""
    memory = knowledge.record_memory(
        book.trip,
        summary=given.pop("summary", "Дорога домой"),
        answer_refs=given.pop("answer_refs", [answer_ref]),
        claims=list(claims),
        topic_refs=[book.aliases["topic:food"]],
        event_asset_ids=[],
        context_asset_ids=[],
        visual_constraints=[],
        priority="normal",
        provenance_value=PROVENANCE,
    )
    book.aliases.setdefault("memory:m01", str(knowledge_refs.memory_ref(memory)))
    return memory


def memory_ref(memory) -> str:
    return str(knowledge_refs.memory_ref(memory))


def refused(call, code: str, status: int):
    """The call is refused with the code and the status named."""
    with pytest.raises(ApiError) as caught:
        call()
    assert (caught.value.code, caught.value.status) == (code, status), caught.value.payload()
    return caught.value


def held(book_or_trip):
    """The trip, whether the test named the trip or the kit's ``Book``."""
    return getattr(book_or_trip, "trip", book_or_trip)


def correct(book_or_trip, target_ref: str, text: str = FIX, **given) -> dict:
    return corrections.create(
        held(book_or_trip),
        action="correct",
        target_ref=target_ref,
        text=text,
        idempotency_key=new_key(),
        request_hash="a" * 64,
        **given,
    )


def exclude(book_or_trip, target_ref: str) -> dict:
    return corrections.create(
        held(book_or_trip),
        action="exclude",
        target_ref=target_ref,
        idempotency_key=new_key(),
        request_hash="a" * 64,
    )


def protect(book_or_trip, target_ref: str) -> dict:
    """A protection, which takes nothing out of force and names the jobs it
    takes stale."""
    return corrections.create(
        held(book_or_trip),
        action="protect",
        target_ref=target_ref,
        idempotency_key=new_key(),
        request_hash="a" * 64,
    )


# --- What a command stores -------------------------------------------------------


def test_a_correction_is_written_once_in_the_revision_it_makes(book):
    answer_ref = story_of(book)
    memory = memory_of(book, answer_ref)
    at = book.trip.current_revision
    receipt = correct(book, memory_ref(memory))
    assert receipt["revision"] == at + 1
    book.trip.refresh_from_db()
    assert book.trip.current_revision == at + 1
    row = Correction.objects.get(trip=book.trip)
    assert (row.action, row.target_ref, row.text) == ("correct", memory_ref(memory), FIX)
    assert row.revision.number == at + 1
    # Written once, like every word of the person.
    with pytest.raises(RuntimeError):
        row.text = "другие слова"
        row.save()


def test_a_correction_is_written_once_by_the_database(book):
    """Every path the model does not guard is refused by the database: an
    ``UPDATE`` always, a ``DELETE`` of a row whose trip stands (SN9)."""
    from django.db import DataError, IntegrityError, connection, transaction

    answer_ref = story_of(book)
    correct(book, answer_ref)
    row = Correction.objects.get(trip=book.trip)

    def refused(call):
        with pytest.raises((IntegrityError, DataError)), transaction.atomic():
            call()

    with connection.cursor() as cursor:
        refused(
            lambda: cursor.execute(
                "UPDATE knowledge_correction SET text = 'x' WHERE id = %s", [row.id]
            )
        )
        refused(lambda: cursor.execute("DELETE FROM knowledge_correction WHERE id = %s", [row.id]))
    kept = Correction.objects.get(trip=book.trip)
    assert kept.text == FIX  # the words of the person, exactly as they were stored


def test_the_original_stands_and_the_correction_rides_alongside(book):
    answer_ref = story_of(book)
    correct(book, answer_ref)
    stored = Answer.objects.get(pk=answer_ref.removeprefix("answer:"), trip=book.trip)
    assert stored.text == STORY  # the words of the person, exactly as they were given


# --- What a command refuses --------------------------------------------------------


def test_a_correction_carries_words_and_the_other_commands_say_nothing(book):
    answer_ref = story_of(book)
    refused(
        lambda: corrections.create(
            book.trip,
            action="correct",
            target_ref=answer_ref,
            text="   ",
            idempotency_key=new_key(),
            request_hash="a" * 64,
        ),
        "invalid_input",
        422,
    )
    refused(
        lambda: corrections.create(
            book.trip,
            action="exclude",
            target_ref=answer_ref,
            text="прочь",
            idempotency_key=new_key(),
            request_hash="a" * 64,
        ),
        "invalid",
        400,
    )


def test_a_command_of_no_kind_is_refused(book):
    story_of(book)  # a record of the trip stands, so that a legal command exists too
    refused(
        lambda: correct(book, book.uploads[0]),  # a photo: nothing to correct in it
        "invalid",
        400,
    )
    refused(
        lambda: corrections.create(
            book.trip,
            action="expunge",
            target_ref=book.uploads[0],
            idempotency_key=new_key(),
            request_hash="a" * 64,
        ),
        "invalid",
        400,
    )
    refused(
        lambda: corrections.create(
            book.trip,
            action="exclude",
            target_ref="not-a-ref",
            idempotency_key=new_key(),
            request_hash="a" * 64,
        ),
        "invalid",
        400,
    )


def test_a_claim_may_be_protected_and_the_protection_withdrawn(fresh):
    """The spec admits a referenced fact as a protection (spec/02, SN14): the
    person keeps a fact of the trip in the book by naming it, and withdraws
    the protection by naming it again."""
    book = fresh
    answer_ref = story_of(book)
    claim = knowledge.record_claim(
        book.trip,
        subject_ref=book.aliases["topic:food"],
        scope_ref=book.aliases["topic:food"],
        predicate="taste",
        value="кислое",
        certainty="stated",
        source_refs=[answer_ref],
        provenance_value=PROVENANCE,
    )
    ref = str(knowledge_refs.claim_ref(claim))
    kept = corrections.create(
        book.trip,
        action="protect",
        target_ref=ref,
        idempotency_key=new_key(),
        request_hash="a" * 64,
    )
    assert kept["invalidated"] == {
        "requests": [],
        "memories": [],
        "plans": [],
        "claims": [],
    }  # a protection takes nothing out of force
    assert ref in corrections.state(book.trip).protected
    corrections.create(
        book.trip,
        action="unprotect",
        target_ref=ref,
        idempotency_key=new_key(),
        request_hash="a" * 64,
    )
    state = corrections.state(book.trip)
    assert ref in state.withdrawn
    assert ref not in state.protected


def test_the_words_must_be_storable_and_short_enough(book):
    answer_ref = story_of(book)
    caught = refused(
        lambda: corrections.create(
            book.trip,
            action="correct",
            target_ref=answer_ref,
            text="не было\u0000такого",
            idempotency_key=new_key(),
            request_hash="a" * 64,
        ),
        "invalid_input",
        422,
    )
    assert "U+0000" in caught.details["text"][0]
    limit = trips.limits_of(book.trip).max_story_chars
    refused(
        lambda: corrections.create(
            book.trip,
            action="correct",
            target_ref=answer_ref,
            text="слово " * (limit // 6 + 2),
            idempotency_key=new_key(),
            request_hash="a" * 64,
        ),
        "invalid_input",
        422,
    )


def test_a_record_of_another_trip_is_not_found(trip):
    """The trip of another person holds records of its own; from this trip the
    command names nothing at all (404), whoever owns the other trip."""
    other = Book(trips.create_trip(trip.owner, language="ru", consent=True)).begin()
    memory = knowledge.record_memory(
        other.trip,
        summary="Чужая дорога",
        answer_refs=[story_of(other)],
        claims=[],
        topic_refs=[other.aliases["topic:food"]],
        event_asset_ids=[],
        context_asset_ids=[],
        visual_constraints=[],
        priority="normal",
        provenance_value=PROVENANCE,
    )
    refused(lambda: correct(trip, memory_ref(memory)), "not_found", 404)


def test_a_record_out_of_force_is_conflict(book):
    answer_ref = story_of(book)
    memory = memory_of(book, answer_ref)
    exclude(book, answer_ref)
    refused(lambda: correct(book, memory_ref(memory)), "conflict", 409)


def test_a_stale_revision_is_conflict_and_writes_nothing(book):
    answer_ref = story_of(book)
    at = book.trip.current_revision
    refused(lambda: correct(book, answer_ref, expected_revision=1), "conflict", 409)
    assert book.trip.current_revision == at
    assert Correction.objects.filter(trip=book.trip).count() == 0


# --- What a command takes out of force ----------------------------------------------


def test_a_corrected_answer_takes_its_memories_out_of_force(book):
    answer_ref = story_of(book)
    memory = memory_of(book, answer_ref)
    other = memory_of(book, story_of(book))  # a memory of another story stands
    receipt = correct(book, answer_ref)
    memory.refresh_from_db()
    other.refresh_from_db()
    assert memory.active is False
    assert other.active is True
    assert receipt["invalidated"]["memories"] == [memory_ref(memory)]


def test_an_excluded_answer_takes_its_memories_out_of_force(book):
    answer_ref = story_of(book)
    memory = memory_of(book, answer_ref)
    exclude(book, answer_ref)
    memory.refresh_from_db()
    assert memory.active is False


def test_a_merge_does_not_extend_a_memory_the_person_excluded(book):
    """A story the person gives about an excluded memory is kept -- the words
    of the person stand --, but the store does not extend the memory the
    exclusion bars (L1): the extraction of that story is refused when it
    reaches for the memory as its ``existing_ref``. The row keeps its state;
    the exclusion is the set the readers honour."""
    answer_ref = story_of(book)
    memory = memory_of(book, answer_ref)
    exclude(book, memory_ref(memory))
    story_ref = story_of(book, "Это было у той же реки, где мы ждали поезд.")
    refused(
        lambda: knowledge.merge_memory(
            book.trip,
            memory,
            answer_refs=[story_ref],
            claims=[],
            topic_refs=[book.aliases["topic:food"]],
            event_asset_ids=[],
            context_asset_ids=[],
            provenance_value=PROVENANCE,
        ),
        "invalid_contract",
        422,
    )


def request_of(trip, *, subject_ref, scope_ref, source_refs, status="candidate"):
    """A request as a producer stands it (PR-19 owns the lifecycle; here the
    test writes the rows a correction must find)."""
    return ComponentRequest.objects.create(
        trip=trip,
        revision=trip.revisions.get(number=trip.current_revision),
        producer="L4",
        type="V08",
        role="scene",
        subject_ref=subject_ref,
        scope_ref=scope_ref,
        source_refs=source_refs,
        payload={"description": "Сцена вокзала"},
        visual_constraints=[],
        dependencies=[],
        allowed_representation="",
        status=status,
        spec_version="1.0",
        priority="normal",
        description="Вокзал ночью",
    )


def test_a_correction_excludes_the_requests_that_cited_it(book):
    answer_ref = story_of(book)
    memory = memory_of(book, answer_ref)
    citation = request_of(
        book.trip,
        subject_ref=memory_ref(memory),
        scope_ref=memory_ref(memory),
        source_refs=[answer_ref],
    )
    kept = request_of(
        book.trip,
        subject_ref=book.uploads[0],
        scope_ref=book.aliases["topic:food"],
        source_refs=[book.uploads[0]],
    )
    receipt = correct(book, memory_ref(memory))
    citation.refresh_from_db()
    kept.refresh_from_db()
    assert citation.status == "excluded"
    assert kept.status == "candidate"
    assert len(receipt["invalidated"]["requests"]) == 1


def test_a_request_scoped_to_a_memory_taken_out_of_force_is_excluded(book):
    """The reach of a memory the command closed follows the scope too: a
    request scoped to it names nothing the book can still use (Q6)."""
    answer_ref = story_of(book)
    memory = memory_of(book, answer_ref)
    scoped = request_of(
        book.trip,
        subject_ref=book.uploads[0],
        scope_ref=memory_ref(memory),
        source_refs=[book.uploads[0]],
    )
    receipt = correct(book, answer_ref)
    scoped.refresh_from_db()
    assert scoped.status == "excluded"
    assert receipt["invalidated"]["requests"] == [str(knowledge.ref_of(scoped))]


def test_a_corrected_memory_takes_the_plans_that_used_it_out_of_force(fresh):
    """A funnel about the memory stands in a plan made for the corpus the
    memory was part of; corrected, the memory makes that plan one for a corpus
    that no longer stands (the acceptance of the card)."""
    book = fresh
    memory = memory_of(book, story_of(book))
    context = book.fixtured("context.json")
    book.plan(
        context["funnels"][0],
        context["funnels"][1],
        book.fixtured("pe-09.json")["funnels"][0],
        active=["f01"],
        backlog=["m01"],
    )
    plan = Plan.objects.get(trip=book.trip, funnels__local_id="m01")
    assert plan.status == "accepted"
    receipt = correct(book, memory_ref(memory))
    assert receipt["invalidated"]["plans"] == [str(plan.id)]
    assert corrections.invalidated_plans(book.trip) == [plan]


def test_a_plan_is_named_through_a_variant_that_holds_the_photo(fresh):
    """A photo only a variant of the plan offers names the plan through the
    variant (Q1, L2): excluded from the book, the plan stands for a corpus
    that no longer stands. The funnel is about no record the command names;
    the variant's photo choice is."""
    book = fresh
    _memory, plan = a_memory_plan(book)
    funnel = Funnel.objects.get(plan=plan, local_id="f01")
    stage = Stage.objects.get(funnel=funnel, stage=1)
    Variant.objects.create(
        trip=book.trip,
        revision=funnel.revision,
        funnel=funnel,
        stage=stage,
        position=99,
        local_id="photo_pick",
        guard_option_ids=[],
        kind="single",
        question="Который снимок?",
        options=[],
        photo_ids=[book.uploads[0]],
        photo_context_only=False,
        next_stage=None,
    )
    assert corrections.invalidated_plans(book.trip) == []
    exclude(book, book.uploads[0])
    assert corrections.invalidated_plans(book.trip) == [plan]


def test_a_protection_and_its_withdrawal_take_nothing_out_of_force(book):
    memory = memory_of(book, story_of(book))
    ref = memory_ref(memory)
    citation = request_of(
        book.trip,
        subject_ref=ref,
        scope_ref=book.aliases["topic:food"],
        source_refs=[book.uploads[0]],
    )
    for action in ("protect", "unprotect"):
        corrections.create(
            book.trip,
            action=action,
            target_ref=ref,
            idempotency_key=new_key(),
            request_hash="a" * 64,
        )
    assert corrections.invalidated_plans(book.trip) == []
    citation.refresh_from_db()
    assert citation.status == "candidate"  # a protection bars nothing (ADR-0044)
    state = corrections.state(book.trip)
    assert ref not in state.protected
    assert ref in state.withdrawn


def test_the_state_folds_the_rows_in_the_order_they_were_written(book):
    memory = memory_of(book, story_of(book))
    ref = memory_ref(memory)
    corrections.create(
        book.trip,
        action="protect",
        target_ref=ref,
        idempotency_key=new_key(),
        request_hash="a" * 64,
    )
    corrections.create(
        book.trip,
        action="unprotect",
        target_ref=ref,
        idempotency_key=new_key(),
        request_hash="a" * 64,
    )
    corrections.create(
        book.trip,
        action="protect",
        target_ref=ref,
        idempotency_key=new_key(),
        request_hash="a" * 64,
    )
    exclude(book, ref)
    state = corrections.state(book.trip)
    assert ref in state.protected  # the last protection stands
    assert ref in state.excluded  # an exclusion has no way back
    assert state.corrected == {}


def test_the_state_folds_by_the_revision_each_command_made(book, monkeypatch):
    """A wall clock that steps back does not let an earlier protection win
    over a later withdrawal: the fold goes by the revision each command made
    (SN12). The withdrawal here is written after the protection, and carries
    an earlier moment of the day."""
    from django.utils import timezone as django_timezone

    memory = memory_of(book, story_of(book))
    ref = memory_ref(memory)
    corrections.create(
        book.trip,
        action="protect",
        target_ref=ref,
        idempotency_key=new_key(),
        request_hash="a" * 64,
    )
    written = django_timezone.now()
    monkeypatch.setattr(django_timezone, "now", lambda: written - timedelta(hours=1))
    corrections.create(
        book.trip,
        action="unprotect",
        target_ref=ref,
        idempotency_key=new_key(),
        request_hash="a" * 64,
    )
    state = corrections.state(book.trip)
    assert ref in state.withdrawn  # the later command wins, by its revision
    assert ref not in state.protected


def test_a_hero_is_withdrawn_by_name(book):
    """A hero the person chose is protected by the choosing alone; the
    withdrawal names the photo, and the protection is gone (AC13)."""
    mine.walk(book)
    heroes = [row.hero_ref for row in Answer.objects.filter(trip=book.trip) if row.hero_ref]
    assert len(heroes) == 1
    corrections.create(
        book.trip,
        action="unprotect",
        target_ref=heroes[0],
        idempotency_key=new_key(),
        request_hash="a" * 64,
    )
    assert corrections.state(book.trip).withdrawn == frozenset({heroes[0]})


def test_an_already_excluded_request_is_not_taken_again(book):
    answer_ref = story_of(book)
    memory = memory_of(book, answer_ref)
    citation = request_of(
        book.trip,
        subject_ref=memory_ref(memory),
        scope_ref=memory_ref(memory),
        source_refs=[answer_ref],
        status="excluded",
    )
    receipt = correct(book, memory_ref(memory))
    assert receipt["invalidated"]["requests"] == []
    citation.refresh_from_db()
    assert citation.status == "excluded"


# --- A plan a command named is out of force (SN2) ---------------------------------


def a_memory_plan(book):
    """The plan with the trip context, the topic funnel of ``f01`` and the
    memory funnel of ``pe-09``, applied; the memory the funnel is about."""
    memory = memory_of(book, story_of(book))
    context = book.fixtured("context.json")
    book.plan(
        context["funnels"][0],
        context["funnels"][1],
        book.fixtured("pe-09.json")["funnels"][0],
        active=["f01"],
        backlog=["m01"],
    )
    plan = Plan.objects.get(trip=book.trip, funnels__local_id="m01")
    return memory, plan


def test_a_plan_a_command_named_is_out_of_force(fresh):
    """The plan stands for the corpus the command changed: it is in force no
    more, and the barrier names the cause (the acceptance of the card)."""
    from travelbook.knowledge import planning

    book = fresh
    memory, plan = a_memory_plan(book)
    assert planning.in_force(book.trip) == plan
    correct(book, memory_ref(memory))
    assert planning.in_force(book.trip) is None
    with pytest.raises(ApiError) as caught:
        planning.barrier(book.trip, planning.versions_in_force())
    assert caught.value.code == "plan_stale"
    assert caught.value.details["reason"] == "corrected"


def test_a_plan_citing_a_memory_of_a_corrected_answer_is_out_of_force(fresh):
    """The funnel of the plan is about the memory; the answer the memory was
    made from is corrected: the memory left force with the command, and the
    plan that cites it stands for a corpus that no longer stands. The receipt
    names it, and what ``planning`` reads names the same plan (Q1)."""
    from travelbook.knowledge import planning

    book = fresh
    memory, plan = a_memory_plan(book)
    answer_ref = memory.original_answer_refs[0]
    assert planning.in_force(book.trip) == plan
    receipt = correct(book, answer_ref)
    assert receipt["invalidated"]["plans"] == [str(plan.id)]
    assert corrections.invalidated_plans(book.trip) == [plan]
    assert planning.in_force(book.trip) is None


def test_a_plan_citing_a_request_the_closure_excluded_is_out_of_force(fresh):
    """The closure stands the request that cited the record ``excluded``; a
    plan whose draft names that request cites what the command took out of
    force all the same (F2): the receipt names it, and what ``planning`` reads
    takes the plan out of force. The funnel is about no record the command
    names; the draft's subject is."""
    from travelbook.knowledge import planning

    book = fresh
    answer_ref = story_of(book)
    memory = memory_of(book, answer_ref)
    citation = request_of(
        book.trip,
        subject_ref=memory_ref(memory),
        scope_ref=memory_ref(memory),
        source_refs=[answer_ref],
    )
    gone = str(knowledge.ref_of(citation))
    funnel = book.fixtured("context.json")["funnels"][1]
    funnel["steps"][0]["variants"][0]["options"] = [
        {
            "id": "m_about",
            "label": "О дороге",
            "status": "answered",
            "claim_drafts": [
                {
                    "subject_ref": gone,
                    "scope_ref": book.aliases["topic:food"],
                    "predicate": "about",
                    "value": True,
                }
            ],
            "request_drafts": [],
        }
    ]
    plan = book.plan(funnel, active=[funnel["local_id"]])
    assert planning.in_force(book.trip) == plan
    receipt = exclude(book, answer_ref)
    assert receipt["invalidated"]["requests"] == [gone]
    assert receipt["invalidated"]["plans"] == [str(plan.id)]
    assert planning.in_force(book.trip) is None


def test_the_overview_of_a_named_plan_names_the_named_plan(fresh):
    """A named plan that is not the newest accepted one is described by its
    own fields (L7): the plan_id, the revision it was made in and the scopes
    are the named plan's, with the cause ``corrected`` -- not the newest's."""
    from travelbook.knowledge import planning

    book = fresh
    memory, plan = a_memory_plan(book)
    versions = planning.versions_in_force()
    revision = book.trip.revisions.get(number=book.trip.current_revision)
    Plan.objects.create(
        trip=book.trip,
        revision=revision,
        status="accepted",
        input_hash="f" * 64,
        model_call_ids=[str(uuid.uuid4())],
        model_id="test-model",
        prompt_version="a" * 64,
        config_version="b" * 64,
    )
    correct(book, memory_ref(memory))
    said = planning.overview(book.trip, versions)
    assert said["state"] == "stale"
    assert said["cause"] == "corrected"
    assert said["plan_id"] == str(plan.id)
    assert said["made_in_revision"] == plan.revision.number
    assert "m01" in {scope["local_id"] for scope in said["scopes"]}


def test_a_plan_a_command_named_is_never_reused(fresh):
    """A second output of L3 for the same input finds no plan to reuse: the
    one that stood was named, and the store allows no second accepted plan for
    the same input until PR-10's replacement arrives."""
    from travelbook.knowledge import planning

    book = fresh
    memory, _plan = a_memory_plan(book)
    correct(book, memory_ref(memory))
    assert planning.in_force(book.trip) is None  # the setup: out of force
    context = book.fixtured("context.json")
    refused(
        lambda: book.plan(
            context["funnels"][0],
            context["funnels"][1],
            book.fixtured("pe-09.json")["funnels"][0],
            active=["f01"],
            backlog=["m01"],
        ),
        "plan_stale",
        409,
    )


def test_the_job_of_l3_does_not_return_a_named_plan_as_reused(fresh):
    """The job of L3 asks the same gate before it hands back a plan as reused:
    a plan a command named is in force no more, and no call is made for it
    (Q4; PR-10's gate replaces this at the integration)."""
    from tests.l1 import Gateway
    from tests.l3 import MODEL
    from travelbook.knowledge import l3_job

    book = fresh
    memory, _plan = a_memory_plan(book)
    correct(book, memory_ref(memory))
    gateway = Gateway()  # no answer left: a call would fail the test
    handler = l3_job.make_handler(gateway, model_id=MODEL)
    job = type(
        "Job", (), {"trip": book.trip, "revision": book.trip.current_revision, "payload": {}}
    )()
    refused(lambda: handler(job), "plan_stale", 409)
    assert gateway.calls == 0  # the gate stands in front of the paid call


def test_a_plan_about_a_memory_the_chain_took_out_of_force_is_named(fresh):
    """A memory deactivated through the demotion chain -- holding a claim whose
    every source left force with the command -- names the plans that cite it
    all the same (W1): the funnel about it stands for a corpus that no longer
    stands, the receipt names it, and ``planning`` takes it out of force."""
    from travelbook.knowledge import planning

    book = fresh
    answer_ref = story_of(book)
    other_ref = story_of(book, "Мы ели каждый день на улице.")
    memory_of(book, answer_ref)
    claim = knowledge.record_claim(
        book.trip,
        subject_ref=book.aliases["topic:food"],
        scope_ref=book.aliases["topic:food"],
        predicate="taste",
        value="кислое",
        certainty="stated",
        source_refs=[answer_ref],
        provenance_value=PROVENANCE,
    )
    memory_second = memory_of(
        book, other_ref, claims=[claim], summary="Уличные обеды", answer_refs=[other_ref]
    )
    # The funnel of ``pe-09`` is about the second memory: the alias of the
    # fixtures names it, and the plan is applied for the corpus as it stands.
    book.aliases["memory:m01"] = memory_ref(memory_second)
    context = book.fixtured("context.json")
    book.plan(
        context["funnels"][0],
        context["funnels"][1],
        book.fixtured("pe-09.json")["funnels"][0],
        active=["f01"],
        backlog=["m01"],
    )
    plan = Plan.objects.get(trip=book.trip, funnels__local_id="m01")
    assert planning.in_force(book.trip) == plan
    receipt = correct(book, answer_ref)
    memory_second.refresh_from_db()
    assert memory_second.active is False  # the demotion chain reached it
    assert receipt["invalidated"]["plans"] == [str(plan.id)]
    assert corrections.invalidated_plans(book.trip) == [plan]
    assert planning.in_force(book.trip) is None


def test_a_second_command_names_only_its_own_plans(fresh):
    """The receipt of a command names the plans that cite what THAT command
    took out of force (F6): a second command names its own plans, not the ones
    an earlier command named -- what the whole trip holds out of force is the
    one read the planning makes (W3), and it still names both."""
    book = fresh
    memory_first, plan_first = a_memory_plan(book)
    memory_second = memory_of(
        book, story_of(book, "Мы ели каждый день на улице."), summary="Уличные обеды"
    )
    revision = book.trip.revisions.get(number=book.trip.current_revision)
    plan_second = Plan.objects.create(
        trip=book.trip,
        revision=revision,
        status="accepted",
        input_hash="e" * 64,
        model_call_ids=[str(uuid.uuid4())],
        model_id="test-model",
        prompt_version="a" * 64,
        config_version="b" * 64,
    )
    Funnel.objects.create(
        trip=book.trip,
        revision=revision,
        plan=plan_second,
        local_id="g01",
        scope_kind="memory",
        scope_ref=memory_ref(memory_second),
        title="Уличные обеды",
        information_goal="Вспомнить, где ели",
        position=1,
    )
    first = correct(book, memory_ref(memory_first))
    assert first["invalidated"]["plans"] == [str(plan_first.id)]
    second = exclude(book, memory_ref(memory_second))
    assert second["invalidated"]["plans"] == [str(plan_second.id)]  # its own alone (F6)
    assert corrections.invalidated_plans(book.trip) == [plan_first, plan_second]


def test_the_overview_of_a_named_plan_names_the_cause(fresh):
    """A plan the command named is out of force with the cause ``corrected``
    (Q9): the overview of the trip does not report it as current."""
    from travelbook.knowledge import planning

    book = fresh
    memory, plan = a_memory_plan(book)
    versions = planning.versions_in_force()
    assert planning.overview(book.trip, versions)["state"] == "current"
    correct(book, memory_ref(memory))
    said = planning.overview(book.trip, versions)
    assert said["state"] == "stale"
    assert said["cause"] == "corrected"
    assert said["plan_id"] == str(plan.id)


# --- What the reads cost (Q14) --------------------------------------------------------


def test_the_reach_of_a_command_costs_the_same_whatever_the_requests(fresh):
    """The requests a command excludes are read by one query, filtered by the
    references (Q14): the count of queries does not grow with them, and the
    filtering is the database's own (L1) -- the statuses an ``IN`` of the
    selectable ones, the sources a containment, not rows loaded and sifted in
    Python. A second command row costs what the first cost (F6): the plans of
    a receipt are read for what the command itself took out of force, so the
    cost does not grow with the command rows either."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    book = fresh
    memory = memory_of(book, story_of(book))
    request_of(
        book.trip,
        subject_ref=memory_ref(memory),
        scope_ref=book.aliases["topic:food"],
        source_refs=[book.uploads[0]],
    )
    with CaptureQueriesContext(connection) as first:
        correct(book, memory_ref(memory))
    reach = [
        query["sql"]
        for query in first.captured_queries
        if "catalog_componentrequest" in query["sql"] and "@>" in query["sql"]
    ]
    assert reach, "the reach of the command is one query filtered in the database"
    assert "IN (" in reach[0] and "candidate" in reach[0]

    second_memory = memory_of(
        book, story_of(book, "Мы ели каждый день на улице."), summary="Ели на улице"
    )
    # Its own citation, so that the second command takes as much out of force
    # as the first did: one memory flipped, one request excluded.
    request_of(
        book.trip,
        subject_ref=memory_ref(second_memory),
        scope_ref=book.aliases["topic:food"],
        source_refs=[book.uploads[0]],
    )
    with CaptureQueriesContext(connection) as again:
        correct(book, memory_ref(second_memory))
    assert len(again.captured_queries) == len(first.captured_queries)

    other = Book(trips.create_trip(book.trip.owner, language="ru", consent=True)).begin()
    memory = memory_of(other, story_of(other))
    for _ in range(50):
        request_of(
            other.trip,
            subject_ref=memory_ref(memory),
            scope_ref=other.aliases["topic:food"],
            source_refs=[other.uploads[0]],
        )
    with CaptureQueriesContext(connection) as second:
        correct(other, memory_ref(memory))
    assert len(second.captured_queries) == len(first.captured_queries)


def test_the_named_plans_cost_the_same_whatever_the_plans(fresh):
    """The plans a command named are read without loading every plan's
    variants (Q14), and the command rows are read once for the trip (W3): the
    count of queries does not grow with the plans, and not with the commands --
    one command row and fifty, the same number of queries."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    from travelbook.knowledge import planning

    book = fresh
    memory, plan = a_memory_plan(book)
    assert planning.in_force(book.trip) == plan  # one accepted plan in force
    answer_ref = memory.original_answer_refs[0]
    claim = knowledge.record_claim(
        book.trip,
        subject_ref=book.aliases["topic:food"],
        scope_ref=book.aliases["topic:food"],
        predicate="taste",
        value="кислое",
        certainty="stated",
        source_refs=[answer_ref],
        provenance_value=PROVENANCE,
    )
    # One command row of each kind the read folds: the answer, whose memories
    # it made are named, and the claim, whose memories it holds are named.
    correct(book, answer_ref)
    correct(book, str(knowledge_refs.claim_ref(claim)))
    with CaptureQueriesContext(connection) as first:
        corrections.invalidated_plans(book.trip)

    revision = book.trip.revisions.get(number=book.trip.current_revision)
    Plan.objects.bulk_create(
        Plan(
            trip=book.trip,
            revision=revision,
            status="accepted",
            input_hash=f"{index:064x}",
            model_call_ids=[str(uuid.uuid4())],
            model_id="test-model",
            prompt_version="a" * 64,
            config_version="b" * 64,
        )
        for index in range(50)
    )
    # Fifty command rows besides, as the rows stand in the store: written by
    # hand here (the rows are what the read folds; PR-19 owns the producers'
    # rows the same way). Their targets are the tests' own stand-ins.
    Correction.objects.bulk_create(
        Correction(
            trip=book.trip,
            revision=revision,
            action="exclude",
            target_ref=f"answer:{uuid.uuid4()}",
            text="",
            idempotency_key=str(uuid.uuid4()),
            request_hash="a" * 64,
        )
        for _index in range(50)
    )
    with CaptureQueriesContext(connection) as second:
        corrections.invalidated_plans(book.trip)
    assert len(second.captured_queries) == len(first.captured_queries)


# --- A command names the jobs it took stale (SN3) ----------------------------------


def live_job(trip, operation: str, status: str):
    """A job of one layer, as the runner holds it in that state: the rows are
    the runner's, written by hand here because the test writes them directly
    and does not exercise the runner (the runner exists on this lane; its own
    tests run it)."""
    from django.utils import timezone as django_timezone

    from travelbook.jobs.models import Job

    fields = {
        "trip": trip,
        "revision": trip.current_revision,
        "operation": operation,
        "input_hash": "a" * 64,
        "max_attempts": 3,
    }
    if status == "running":
        fields.update(
            status="running",
            attempts=1,
            lease_owner="worker-1",
            lease_expires_at=django_timezone.now() + timedelta(minutes=10),
        )
    elif status == "retry-waiting":
        fields.update(
            status="failed",
            attempts=1,
            error="the model refused the answer",
            error_code="invalid_output",
            retryable=True,
            retry_after=django_timezone.now() + timedelta(minutes=1),
            finished_at=django_timezone.now(),
        )
    else:
        fields.update(status=status)
    return Job.objects.create(**fields)


def test_a_command_names_the_jobs_it_took_stale(book):
    """The command that ends the pending extraction names it, and the job is
    stale from the command's revision on (AC23)."""
    from travelbook.jobs.models import Job

    mine.walk(book)  # the funnel's end asked for the extraction of the answers
    job = Job.objects.get(trip=book.trip, operation="l4", status="queued")
    receipt = corrections.create(
        book.trip,
        action="protect",
        target_ref=book.uploads[0],
        idempotency_key=new_key(),
        request_hash="a" * 64,
    )
    assert receipt["jobs"] == [str(job.id)]
    job.refresh_from_db()
    assert job.status == "stale"


def test_a_command_names_a_running_job_and_asks_the_boundary_again(book):
    """A job that the command did not queue but that runs is live: the command
    names it, and the interview asks its boundary again (Q3)."""
    from django.utils import timezone as django_timezone

    from travelbook.jobs.models import Job

    mine.walk(book)  # the funnel's end asked for the extraction of the answers
    row = Job.objects.get(trip=book.trip, operation="l4", status="queued")
    Job.objects.filter(pk=row.pk).update(
        status="running",
        attempts=1,
        lease_owner="worker-1",
        lease_expires_at=django_timezone.now() + timedelta(minutes=10),
    )
    running = Job.objects.get(pk=row.pk)
    receipt = protect(book, book.uploads[0])
    assert receipt["jobs"] == [str(running.id)]
    # What the route does with the receipt: the boundary of the interview is
    # asked again for the answers the job covered (SN3, AC23).
    asked = interview.boundary_again(book.trip, receipt)
    assert "extraction" in asked


def test_a_command_names_a_job_that_waits_for_its_retry(book):
    """A job that failed and waits to be asked again is live: the command
    names it, and the job is stale from the command's revision on (Q3)."""
    from django.utils import timezone as django_timezone

    from travelbook.jobs.models import Job

    mine.walk(book)
    row = Job.objects.get(trip=book.trip, operation="l4", status="queued")
    Job.objects.filter(pk=row.pk).update(
        status="failed",
        attempts=1,
        error="the model refused the answer",
        error_code="invalid_output",
        retryable=True,
        retry_after=django_timezone.now() + timedelta(minutes=1),
        finished_at=django_timezone.now(),
    )
    waiting = Job.objects.get(pk=row.pk)
    receipt = protect(book, book.uploads[0])
    assert receipt["jobs"] == [str(waiting.id)]
    waiting.refresh_from_db()
    assert waiting.status == "stale"


def test_a_command_names_the_live_jobs_of_every_layer(book):
    """The receipt names every live job the command takes stale, of L1 to L4;
    only the interview's boundary is asked again for them (Q5)."""
    from travelbook.jobs.models import Job

    mine.walk(book)  # the funnel's end asked for the extraction of the answers
    extraction = Job.objects.get(trip=book.trip, operation="l4", status="queued")
    l1 = live_job(book.trip, "l1", "queued")
    l2 = live_job(book.trip, "l2", "running")
    l3 = live_job(book.trip, "l3", "retry-waiting")
    receipt = protect(book, book.uploads[0])
    assert set(receipt["jobs"]) == {str(extraction.id), str(l1.id), str(l2.id), str(l3.id)}
    assert len(receipt["jobs"]) == 4
    # The only thing asked again is the interview's boundary.
    asked = interview.boundary_again(book.trip, receipt)
    assert "extraction" in asked


def test_the_re_ask_takes_the_interview_of_the_trip_and_fires_for_any_layer(book):
    """The boundary is asked again through the interview of the trip the
    command named, whatever layer the named job runs (SN3, Q5, L6): the state
    of the extractions answers for the trip's own answers. A job of another
    layer alone is named all the same -- it costs one row and one worker run,
    and no call, for nothing of the boundary is left uncovered when nothing
    was given."""
    from travelbook.interview.models import Session
    from travelbook.jobs.models import Job

    Session.objects.create(trip=book.trip)  # the interview the trip stands in
    l1 = live_job(book.trip, "l1", "queued")
    receipt = protect(book, book.uploads[0])
    assert receipt["jobs"] == [str(l1.id)]
    asked = interview.boundary_again(book.trip, receipt)
    assert "extraction" in asked
    assert asked["extraction"]["pending"] == 0  # nothing uncovered: no call
    [made] = Job.objects.filter(trip=book.trip, operation="l4")
    assert made.payload["answers"] == []  # the boundary of the trip's interview


def test_the_waiting_jobs_are_read_after_the_revision_is_taken(book, monkeypatch):
    """The live jobs are named under the lock of the trip: read after the
    revision in force is taken, so that a job asked for between the two reads
    is named too (Q5)."""
    order = []
    real_revision = corrections.trips.revision_in_force
    real_waiting = corrections.jobs.waiting_of

    def revision(trip, **given):
        order.append("revision")
        return real_revision(trip, **given)

    def waiting(trip, operation=None):
        order.append("waiting")
        return real_waiting(trip, operation)

    monkeypatch.setattr(corrections.trips, "revision_in_force", revision)
    monkeypatch.setattr(corrections.jobs, "waiting_of", waiting)
    protect(book, book.uploads[0])
    assert order == ["revision", "waiting"]


def test_a_command_without_queued_jobs_names_none(book):
    receipt = corrections.create(
        book.trip,
        action="protect",
        target_ref=book.uploads[0],
        idempotency_key=new_key(),
        request_hash="a" * 64,
    )
    assert receipt["jobs"] == []


# --- The closure of one command (SN6) -----------------------------------------------


def test_a_memory_holding_a_corrected_claim_is_taken_out_of_force(fresh):
    """A memory citing a corrected claim is deactivated with its reason, and
    what cites the memory is named after it (SN6, item four and item one)."""
    book = fresh
    answer_ref = story_of(book)
    claim = knowledge.record_claim(
        book.trip,
        subject_ref=book.aliases["topic:food"],
        scope_ref=book.aliases["topic:food"],
        predicate="taste",
        value="кислое",
        certainty="stated",
        source_refs=[answer_ref],
        provenance_value=PROVENANCE,
    )
    memory = memory_of(book, answer_ref, claims=[claim])
    citation = request_of(
        book.trip,
        subject_ref=memory_ref(memory),
        scope_ref=memory_ref(memory),
        source_refs=[answer_ref],
    )
    receipt = correct(book, str(knowledge_refs.claim_ref(claim)), text="Не кислое, а горькое")
    memory.refresh_from_db()
    citation.refresh_from_db()
    assert memory.active is False
    assert citation.status == "excluded"
    assert receipt["invalidated"]["memories"] == [memory_ref(memory)]
    assert receipt["invalidated"]["requests"] == [str(knowledge.ref_of(citation))]


def test_a_claim_whose_only_source_left_force_is_uncertain(fresh):
    """A claim confirmed by the person through a corrected answer alone can
    claim that confirmation no more (SN6, item three)."""
    book = fresh
    answer_ref = story_of(book)
    claim = knowledge.record_claim(
        book.trip,
        subject_ref=book.aliases["topic:food"],
        scope_ref=book.aliases["topic:food"],
        predicate="taste",
        value="кислое",
        certainty="stated",
        source_refs=[answer_ref],
        provenance_value=PROVENANCE,
    )
    receipt = correct(book, answer_ref)
    claim.refresh_from_db()
    assert claim.status == "uncertain"
    assert receipt["invalidated"]["claims"] == [str(knowledge_refs.claim_ref(claim))]


def test_a_claim_whose_other_source_stands_keeps_its_confirmation(fresh):
    book = fresh
    answer_ref = story_of(book)
    other_ref = story_of(book, "Мы ели каждый день на улице.")
    claim = knowledge.record_claim(
        book.trip,
        subject_ref=book.aliases["topic:food"],
        scope_ref=book.aliases["topic:food"],
        predicate="taste",
        value="кислое",
        certainty="stated",
        source_refs=[answer_ref, other_ref],
        provenance_value=PROVENANCE,
    )
    correct(book, answer_ref)
    claim.refresh_from_db()
    assert claim.status == "user_confirmed"


def test_a_claim_confirmed_on_a_corrected_answer_and_a_corrected_memory_stands(fresh):
    """A corrected memory keeps its force (F7): the demotion of the closure
    compares with what the ``exclude`` commands name, with the ``correct``
    commands of an answer or a claim, and with the memories that stand in
    force no more -- not with the target of a ``correct memory``, which is a
    memory with a correction. A claim that stands on a corrected answer and on
    a corrected memory loses no confirmation while the memory stands."""
    book = fresh
    answer_ref = story_of(book)
    other_ref = story_of(book, "Мы ели каждый день на улице.")
    memory = memory_of(book, other_ref, summary="Уличные обеды")
    claim = knowledge.record_claim(
        book.trip,
        subject_ref=book.aliases["topic:food"],
        scope_ref=book.aliases["topic:food"],
        predicate="taste",
        value="кислое",
        certainty="stated",
        source_refs=[answer_ref, memory_ref(memory)],
        provenance_value=PROVENANCE,
    )
    correct(book, answer_ref)
    claim.refresh_from_db()
    assert claim.status == "user_confirmed"  # the corrected memory stands
    correct(book, memory_ref(memory), text="Память с поправкой")
    claim.refresh_from_db()
    assert claim.status == "user_confirmed"  # a corrected memory keeps its force (F7)


def test_a_claim_confirmed_on_two_answers_is_demoted_when_the_second_follows(fresh):
    """A claim the person confirmed on two answers stands when one of them is
    corrected alone -- its other source stands --, and loses the confirmation
    when the other is corrected as well (L3): the demotion compares with every
    reference out of force in the trip, not with one command's reach alone."""
    book = fresh
    answer_ref = story_of(book)
    other_ref = story_of(book, "Мы ели каждый день на улице.")
    claim = knowledge.record_claim(
        book.trip,
        subject_ref=book.aliases["topic:food"],
        scope_ref=book.aliases["topic:food"],
        predicate="taste",
        value="кислое",
        certainty="stated",
        source_refs=[answer_ref, other_ref],
        provenance_value=PROVENANCE,
    )
    correct(book, answer_ref)
    claim.refresh_from_db()
    assert claim.status == "user_confirmed"  # the other source stands
    correct(book, other_ref)
    claim.refresh_from_db()
    assert claim.status == "uncertain"
    assert corrections.state(book.trip).corrected == {
        answer_ref: Correction.objects.get(trip=book.trip, target_ref=answer_ref),
        other_ref: Correction.objects.get(trip=book.trip, target_ref=other_ref),
    }


def test_the_closure_runs_down_the_whole_chain(fresh):
    """A corrected answer deactivates the memory made from it; the claim that
    quoted the answer alone loses its confirmation; the memory holding that
    claim is deactivated with its reason; and the request that cited it is
    excluded -- the set closed once, memories first (SN6)."""
    book = fresh
    answer_ref = story_of(book)
    other_ref = story_of(book, "Мы ели каждый день на улице.")
    memory_first = memory_of(book, answer_ref)
    claim = knowledge.record_claim(
        book.trip,
        subject_ref=book.aliases["topic:food"],
        scope_ref=book.aliases["topic:food"],
        predicate="taste",
        value="кислое",
        certainty="stated",
        source_refs=[answer_ref],
        provenance_value=PROVENANCE,
    )
    memory_second = memory_of(
        book, other_ref, claims=[claim], summary="Уличные обеды", answer_refs=[other_ref]
    )
    citation = request_of(
        book.trip,
        subject_ref=memory_ref(memory_second),
        scope_ref=memory_ref(memory_second),
        source_refs=[other_ref],
    )
    receipt = correct(book, answer_ref)
    memory_first.refresh_from_db()
    memory_second.refresh_from_db()
    claim.refresh_from_db()
    citation.refresh_from_db()
    assert memory_first.active is False  # the memory of the corrected answer
    assert claim.status == "uncertain"  # its only source left force
    assert memory_second.active is False  # the memory holding the claim
    assert citation.status == "excluded"  # the request that cited it
    assert receipt["invalidated"]["memories"] == [
        memory_ref(memory_first),
        memory_ref(memory_second),
    ]
    # The deactivation keeps its reason (Q2): the first names the command; the
    # second -- made from the untouched answer -- names the corrected claim and
    # the command.
    assert memory_first.inactive_reason == f"correct {answer_ref}"
    assert memory_second.inactive_reason == (
        f"correct {answer_ref}; {knowledge_refs.claim_ref(claim)} no longer confirmed"
    )
    assert receipt["invalidated"]["claims"] == [str(knowledge_refs.claim_ref(claim))]
    assert receipt["invalidated"]["requests"] == [str(knowledge.ref_of(citation))]


def test_a_claim_confirmed_on_a_corrected_answer_and_on_a_memory_the_chain_takes_later(
    fresh,
):
    """The demotion repeats until nothing flips (L4): a claim confirmed on a
    corrected answer and on a memory that still stands when the demotion first
    runs is demoted when the chain takes that memory later -- a claim stays
    ``user_confirmed`` with no source out of force no more."""
    book = fresh
    answer_ref = story_of(book)
    other_ref = story_of(book, "Мы ели каждый день на улице.")
    memory_first = memory_of(book, answer_ref)
    claim = knowledge.record_claim(
        book.trip,
        subject_ref=book.aliases["topic:food"],
        scope_ref=book.aliases["topic:food"],
        predicate="taste",
        value="кислое",
        certainty="stated",
        source_refs=[answer_ref],
        provenance_value=PROVENANCE,
    )
    memory_second = memory_of(
        book, other_ref, claims=[claim], summary="Уличные обеды", answer_refs=[other_ref]
    )
    later = knowledge.record_claim(
        book.trip,
        subject_ref=book.aliases["topic:food"],
        scope_ref=book.aliases["topic:food"],
        predicate="schedule",
        value="morning",
        certainty="stated",
        source_refs=[answer_ref, memory_ref(memory_second)],
        provenance_value=PROVENANCE,
    )
    receipt = correct(book, answer_ref)
    memory_second.refresh_from_db()
    claim.refresh_from_db()
    later.refresh_from_db()
    assert memory_second.active is False  # the chain took it: it holds the demoted claim
    assert claim.status == "uncertain"
    assert later.status == "uncertain"  # its memory source left force after the first pass
    assert receipt["invalidated"]["claims"] == [
        str(knowledge_refs.claim_ref(claim)),
        str(knowledge_refs.claim_ref(later)),
    ]
    assert receipt["invalidated"]["memories"] == [
        memory_ref(memory_first),
        memory_ref(memory_second),
    ]
