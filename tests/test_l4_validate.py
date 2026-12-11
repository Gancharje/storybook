"""What an output of L4 must satisfy before anything is written: the exact
excerpt (compared after whitespace is collapsed), the references it may name
-- only what the call was shown, or what the same response declares --, the
memory it may update (of this trip, in force), the photos it must keep apart,
and the requests it may ask for, each with its stable code.

The answers are real (``tests.test_interview_kit``, ``tests.l4``); the outputs
are built here. Validation is read-only: the road the gateway gives the model
for its one repair (``l4_job.make_validator``). No model is called.
"""

import pytest

from tests import l4 as mine
from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.test_interview_kit import Book, new_key
from tests.test_interview_kit import models_in_settings as models_in_settings
from travelbook.interview import l4, services
from travelbook.knowledge import refs
from travelbook.knowledge import services as knowledge
from travelbook.knowledge.models import Claim, Memory
from travelbook.trips import services as trips

# The fixtures of these tests pay the stand-in calls of L2 through the real
# job's path, and the handler refuses a paid call inside a transaction: the
# tests run outside one, as the tests of L1 and L2 do.
pytestmark = [pytest.mark.django_db, runs_the_handler]

CUE = mine.CUE_TEXT
STORY = mine.STORY_TEXT


@pytest.fixture
def book(trip):
    """The trip of the kit with the plan of ``pe-07`` in force, as the tests
    of the job hold it."""
    planned = Book(trip).begin()
    planned.plan(planned.fixtured("pe-07.json")["funnels"][0], active=["f01"])
    return planned


@pytest.fixture
def world(book):
    """The walked trip, with a memory of its own and the references of its
    answers by their text."""
    mine.walked(book)
    mine.remember(book)
    book.read = mine.pending_of(book)
    book.entries = {entry.text: entry for entry in book.read.entries if entry.text}
    return book


def problems_of(world, response):
    """What the service validators of one call find (the road the gateway
    gives the model for its repair)."""
    found = mine.pending_of(world)
    return l4.validate(world.trip, world.trip.current_revision, response, found.shown)


def codes(problems) -> list[str]:
    return [problem.code for problem in problems]


def claim_of(world) -> dict:
    """A stated claim about the evening, citing the words of the cue, with an
    exact excerpt of them."""
    cue = world.entries[CUE]
    return mine.claim_entry(
        "k01",
        world.aliases["topic:food"],
        world.aliases["topic:food"],
        "led_to_quiet",
        "yes",
        sources=[cue.ref],
        excerpt="длинный вечер",
    )


def evening_memory(world) -> dict:
    """A memory of the evening, from the words of the cue, with no photo."""
    return mine.memory_entry(
        "m01",
        [world.entries[CUE].ref],
        "Вечер у воды, свет и тишина.",
        topic_refs=[world.aliases["topic:food"]],
    )


def memory_ref_of(memory) -> str:
    return str(refs.memory_ref(memory))


def other_memory_of(trip) -> str:
    """A memory of another trip, made the way a person's would be."""
    kept = services.story(trip, text="Чужой рассказ.", idempotency_key=new_key())
    memory = knowledge.record_memory(
        trip,
        summary="Чужая память",
        answer_refs=[f"answer:{kept['answer_id']}"],
        claims=[],
        topic_refs=[],
        event_asset_ids=[],
        context_asset_ids=[],
        visual_constraints=[],
        priority="normal",
        provenance_value=mine.PROVENANCE,
    )
    return memory_ref_of(memory)


# --- The exact excerpt ----------------------------------------------------------


def test_an_exact_excerpt_of_a_cited_answer_is_accepted(world):
    assert problems_of(world, mine.response(claims=[claim_of(world)])) == []


def test_an_excerpt_a_letter_off_is_refused(world):
    cue = world.entries[CUE]
    claim = mine.claim_entry(
        "k01",
        world.aliases["topic:food"],
        world.aliases["topic:food"],
        "led_to_quiet",
        "yes",
        sources=[cue.ref],
        excerpt="длинный вечир",
    )
    found = problems_of(world, mine.response(claims=[claim]))
    assert codes(found) == ["excerpt"]
    assert "word for word" in found[0].message


def test_an_excerpt_with_another_whitespace_still_passes(world):
    """A run of whitespace is one space on both sides: the person's line break
    stands where the excerpt writes one."""
    cue = world.entries[CUE]
    claim = mine.claim_entry(
        "k01",
        world.aliases["topic:food"],
        world.aliases["topic:food"],
        "led_to_quiet",
        "yes",
        sources=[cue.ref],
        excerpt="на воде\n и   длинный вечер",
    )
    assert problems_of(world, mine.response(claims=[claim])) == []


def test_an_excerpt_of_an_answer_the_claim_does_not_cite_is_refused(world):
    story = world.entries[STORY]
    claim = mine.claim_entry(
        "k01",
        world.aliases["topic:food"],
        world.aliases["topic:food"],
        "led_to_quiet",
        "yes",
        sources=[story.ref],
        excerpt="длинный вечер",
    )
    assert codes(problems_of(world, mine.response(claims=[claim]))) == ["excerpt"]


def test_an_excerpt_of_what_the_person_did_not_say_cannot_pass(world):
    """The originals are the answers the person chose or said; a sentence the
    person never wrote, however plausible, is not word for word in one."""
    cue = world.entries[CUE]
    claim = mine.claim_entry(
        "k01",
        world.aliases["topic:food"],
        world.aliases["topic:food"],
        "led_to_quiet",
        "yes",
        sources=[cue.ref],
        excerpt="Продавец предложил самому приготовить блинчик, и путешественник согласился.",
    )
    assert codes(problems_of(world, mine.response(claims=[claim]))) == ["excerpt"]


# --- What the answer may name ------------------------------------------------------


def test_a_reference_outside_what_the_call_was_shown_is_refused(world):
    cue = world.entries[CUE]
    claim = mine.claim_entry(
        "k01",
        "answer:not-this-trips",
        world.aliases["topic:food"],
        "led_to_quiet",
        "yes",
        sources=[cue.ref],
    )
    found = problems_of(world, mine.response(claims=[claim]))
    assert codes(found) == ["ref"]
    assert "what this call was shown" in found[0].message


def test_an_observation_is_not_what_this_call_was_shown(world):
    cue = world.entries[CUE]
    claim = mine.claim_entry(
        "k01",
        "observation:nope",
        world.aliases["topic:food"],
        "led_to_quiet",
        "yes",
        sources=[cue.ref],
    )
    assert codes(problems_of(world, mine.response(claims=[claim]))) == ["ref"]


def test_a_local_claim_the_response_declares_is_its_own(world):
    """``claim:k01`` resolves inside the response: the memory may cite the
    claim the same response makes."""
    claim = claim_of(world)
    memory = dict(evening_memory(world), claim_refs=["claim:k01"])
    assert problems_of(world, mine.response(claims=[claim], memories=[memory])) == []


def test_a_local_claim_nobody_declares_is_refused(world):
    memory = dict(evening_memory(world), claim_refs=["claim:ghost"])
    found = problems_of(world, mine.response(memories=[memory]))
    assert codes(found) == ["ref"]
    assert "what this call was shown" in found[0].message


def test_a_local_id_declared_twice_is_refused(world):
    claim = claim_of(world)
    twice = dict(claim, subject_ref=world.aliases["topic:street"])
    found = problems_of(world, mine.response(claims=[claim, twice]))
    assert "duplicate_local_id" in codes(found)


# --- The memory the answer may update -------------------------------------------------


def memory_updating(world, existing: str) -> dict:
    return dict(evening_memory(world), local_id="m02", existing_ref=existing)


def test_a_memory_of_another_trip_is_refused(world):
    """``existing_ref`` names a memory of this trip: one that belongs to
    another trip of the same person is refused, as any other memory nobody
    has."""
    other = trips.create_trip(world.trip.owner, language="ru", consent=True)
    found = problems_of(
        world, mine.response(memories=[memory_updating(world, other_memory_of(other))])
    )
    assert codes(found) == ["ref"]
    assert "not a memory of this trip" in found[0].message


def test_an_excluded_memory_is_refused(world):
    kept = mine.remember(world)
    Memory.objects.filter(pk=kept.pk).update(active=False)
    found = problems_of(
        world, mine.response(memories=[memory_updating(world, memory_ref_of(kept))])
    )
    assert codes(found) == ["ref"]
    assert "excluded" in found[0].message


def test_a_memory_of_this_trip_in_force_is_accepted(world):
    kept = mine.remember(world)
    found = problems_of(
        world, mine.response(memories=[memory_updating(world, memory_ref_of(kept))])
    )
    assert found == []


def test_a_retracted_claim_linked_to_a_memory_is_refused(world):
    """A memory that extends another and links a claim names a claim of this
    trip in force: a retracted one is refused by the validator -- what the
    store would refuse only after the call was paid for (N2). A retracted
    claim that a memory still links stands in the context (the claims of the
    memories in force are shown), so the universe check alone does not catch
    it; the verdict of the resolver does, as ``existing_ref``'s is: INACTIVE
    answers with no record, and the verdict alone says why."""
    kept = mine.remember(world)
    claim = mine.the_claim(world.trip)
    kept.claims.add(claim)
    Claim.objects.filter(pk=claim.pk).update(status=Claim.Status.RETRACTED)
    memory = dict(
        evening_memory(world),
        local_id="m02",
        existing_ref=memory_ref_of(kept),
        claim_refs=[str(refs.claim_ref(claim))],
    )
    found = problems_of(world, mine.response(memories=[memory]))
    assert codes(found) == ["ref"]
    assert "retracted" in found[0].message


# --- The photos a memory keeps apart ----------------------------------------------------


def test_event_and_context_photos_that_overlap_are_refused(world):
    photo = world.aliases["asset:p01"]
    memory = mine.memory_entry(
        "m01",
        [world.entries[CUE].ref],
        "Вечер у воды, свет и тишина.",
        events=[photo],
        contexts=[photo],
    )
    found = problems_of(world, mine.response(memories=[memory]))
    assert "overlap" in codes(found)


def test_an_event_photo_that_is_not_of_the_trip_is_refused(world):
    memory = mine.memory_entry(
        "m01",
        [world.entries[CUE].ref],
        "Вечер у воды, свет и тишина.",
        events=["asset:generated"],
    )
    found = problems_of(world, mine.response(memories=[memory]))
    assert codes(found) == ["photo"]
    assert "not an active photo" in found[0].message


def test_a_context_photo_of_the_trip_is_accepted(world):
    memory = mine.memory_entry(
        "m01",
        [world.entries[CUE].ref],
        "Вечер у воды, свет и тишина.",
        contexts=[world.aliases["asset:p02"]],
    )
    assert problems_of(world, mine.response(memories=[memory])) == []


# --- The requests the answer may ask for ---------------------------------------------------


def fragment_of(world, text: str) -> dict:
    """The verbatim fragment of T06, quoting (or not) the words of the cue."""
    cue = world.entries[CUE]
    return {
        "local_id": "r1",
        "type": "T06",
        "role": "quote",
        "subject_ref": cue.ref,
        "scope_ref": world.aliases["topic:food"],
        "source_refs": [cue.ref],
        "description": "Дословный фрагмент ответа",
        "visual_constraints": [],
        "priority": "normal",
        "payload": {"text": text, "source_refs": [cue.ref]},
    }


def test_a_request_of_a_type_the_call_is_not_allowed_is_refused(world):
    """A request of a type the call is not allowed to ask for is refused with
    the code `type`, and for that alone: a large phrase (T10) is a real type
    of the catalog that an extraction is not offered, and everything else
    about the request is what the catalog accepts."""
    asked = fragment_of(world, "длинный вечер")
    asked["type"] = "T10"
    asked["role"] = "title"  # a role of T10, so that the type alone is wrong
    found = problems_of(world, mine.response(requests=[asked]))
    assert codes(found) == ["type"]


def test_a_request_whose_text_is_not_a_quote_is_refused(world):
    """A text asked for by L4 quotes a cited answer word for word, or repeats
    the value of a cited claim (ADR-0015)."""
    found = problems_of(
        world, mine.response(requests=[fragment_of(world, "Продавец был добрый и всё разрешил.")])
    )
    assert "text" in codes(found)


def test_a_request_that_quotes_a_cited_answer_is_accepted(world):
    assert problems_of(world, mine.response(requests=[fragment_of(world, "длинный вечер")])) == []


# --- The rules the contract itself carries ----------------------------------------------------


def test_a_claim_marked_stated_cites_an_answer(world):
    claim = mine.claim_entry(
        "k01",
        world.aliases["topic:food"],
        world.aliases["topic:food"],
        "led_to_quiet",
        "yes",
        certainty="stated",
        sources=[world.aliases["asset:p01"]],
    )
    assert "source" in codes(problems_of(world, mine.response(claims=[claim])))
