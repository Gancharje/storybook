"""What an answer makes (``interview.services``): a claim and a request only
for the option the person chose, with the answer as their source and inside
the scope of the funnel; nothing for a photo chosen, for a way of not
answering, or for an option left alone; and a draft that cannot be stored
refuses the answer as a whole.

The photos are real uploads; the plans are made through ``planning.apply``
from ``pe-07`` of the handoff and from funnels built here on ``tests.l3``. No
model is called.
"""

import json
import uuid
from functools import partial

import pytest
from django.contrib.auth import get_user_model

from tests.l3 import PROVENANCE, visual
from tests.l3 import option as drafting
from tests.test_interview_kit import (
    MEMORY,
    P01,
    PHOTOS,
    STREET,
    TOPIC,
    Book,
    counts,
    current,
    new_key,
    option,
    refused,
    say,
    skip,
)
from tests.test_interview_kit import (
    book as book,
)
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_interview_kit import spicy as spicy
from travelbook.interview import rules
from travelbook.interview import services as interview
from travelbook.interview.models import Answer
from travelbook.knowledge import refs as known
from travelbook.knowledge import services as knowledge
from travelbook.knowledge.models import (
    Claim,
    Evidence,
    Memory,
    ObjectCandidate,
    Observation,
    TopicMembership,
)
from travelbook.trips import services as trips

pytestmark = pytest.mark.django_db

WHOLE_TRIP = "funnel:trip_context"


def claims_of(book) -> list[Claim]:
    return list(Claim.objects.filter(trip=book.trip).order_by("created_at", "id"))


def drafted(book):
    """The requests the interview made from drafts: the ones L3 is the producer of."""
    return list(book.trip.component_requests.filter(producer="L3").order_by("created_at", "id"))


def evidence_of(book, answer: Answer) -> list[Evidence]:
    return list(Evidence.objects.filter(trip=book.trip, source_ref=f"answer:{answer.id}"))


def staged(book, funnel: dict, *options) -> None:
    """Apply a plan of one funnel about food, active, whose first stage offers
    ``options`` and only them."""
    funnel["steps"][0]["variants"][0]["options"] = list(options)
    book.plan(funnel, active=[funnel["local_id"]])


def food(book) -> dict:
    """A visual funnel about the topic ``food`` of the trip, as ``tests.l3`` builds it."""
    return visual("n", book.aliases[TOPIC], [book.aliases[P01]])


def to_the_photo(book) -> dict:
    """Answer the two first stages of ``pe-07`` without stating anything, and
    return the prompt that chooses the photo."""
    option(book, "s1_not_tried")
    skip(book)
    shown = current(book)
    assert (shown["stage"], shown["kind"]) == (3, "hero")
    return shown


def numbered(scope: str) -> dict:
    """An option whose drafts lean on each other: two claims with numbers, a
    chart whose every bar cites one of them (``claim:option<N>`` inside a
    list), and a pictogram whose subject and payload cite the second."""
    return {
        "id": "n_all",
        "label": "Всё вместе",
        "status": "answered",
        "claim_drafts": [
            {"subject_ref": scope, "scope_ref": scope, "predicate": "dishes", "value": 3},
            {"subject_ref": scope, "scope_ref": scope, "predicate": "evenings", "value": 5},
        ],
        "request_drafts": [
            {
                "local_id": "chart",
                "type": "I07",
                "role": "chart",
                "subject_ref": scope,
                "scope_ref": scope,
                "description": "Сколько было блюд и вечеров",
                "visual_constraints": [],
                "priority": "normal",
                "payload": {
                    "unit": "шт",
                    "period": "поездка",
                    "items": [
                        {"label": "Блюда", "value": 3, "claim_ref": "claim:option0"},
                        {"label": "Вечера", "value": 5, "claim_ref": "claim:option1"},
                    ],
                },
            },
            {
                "local_id": "about_evenings",
                "type": "I02",
                "role": "sensory",
                "subject_ref": "claim:option1",
                "scope_ref": scope,
                "description": "Пиктограмма о вечерах",
                "visual_constraints": [],
                "priority": "normal",
                "payload": {"claim_ref": "claim:option1", "icon_key": "evening", "label": "Вечера"},
            },
        ],
    }


# --- The hero is not a favorite ---------------------------------------------


@pytest.mark.parametrize("place", [0, 1])
def test_the_hero_is_the_photo_chosen_and_nothing_is_made_of_it(spicy, place):
    shown = to_the_photo(spicy)
    result = say(spicy, asset_id=shown["photos"][place]["ref"])

    kept = Answer.objects.get(pk=result["answer_id"])
    assert (kept.hero_ref, kept.option_ids, kept.text, kept.status) == (
        spicy.uploads[place],
        [],
        "",
        "answered",
    )
    # The hero of what the funnel is about: the photo, kept on the answer.
    assert kept.interaction.funnel.scope_ref == spicy.aliases[TOPIC]
    # Not a favorite and not a claim of liking: nothing is made of it.
    assert (claims_of(spicy), drafted(spicy), evidence_of(spicy, kept)) == ([], [], [])
    assert current(spicy)["stage"] == 4


def test_a_photo_offered_on_a_question_is_a_context_choice_never_the_hero(book):
    """A photo shown on a stage that asks something is there for the context:
    chosen, it is kept as a context reference on the answer and never as the
    hero of the funnel; the leading photo of the funnel stays the hero."""
    funnel = food(book)
    funnel["steps"][1]["variants"][0]["photo_ids"] = [book.aliases[P01]]
    staged(book, funnel, drafting("n_one", "Один", scope=book.aliases[TOPIC]))

    option(book, "n_one")
    shown = current(book)
    assert (shown["stage"], shown["kind"]) == (2, "attributes")
    after_first = counts(book.trip)
    result = say(book, shown, asset_id=shown["photos"][0]["ref"])

    kept = Answer.objects.get(pk=result["answer_id"])
    assert (kept.context_ref, kept.hero_ref, kept.status) == (book.aliases[P01], "", "answered")
    # The photo chosen made nothing: no claim, no request, no evidence row --
    # only its answer row, and the prompt displayed after it.
    after = counts(book.trip)
    assert tuple(
        later - earlier for later, earlier in zip(after[2:], after_first[2:], strict=True)
    ) == (1, 0, 0, 0)
    assert evidence_of(book, kept) == []

    # The leading photo of the funnel is still a hero, and only it is.
    hero = current(book)
    assert (hero["stage"], hero["kind"]) == (3, "hero")
    say(book, hero, asset_id=hero["photos"][0]["ref"])
    answers = Answer.objects.filter(trip=book.trip).order_by("created_at", "id")
    # The option, the context choice, the hero: one photo is a context
    # reference and one is the hero, and they never trade places.
    assert [row.context_ref for row in answers] == ["", book.aliases[P01], ""]
    assert [row.hero_ref for row in answers] == ["", "", book.aliases[P01]]


def test_a_photo_that_is_not_one_of_the_stage_is_refused(spicy):
    """A photo that is not of the stage, a photo of somebody else's trip (a
    real one), and something that is not a reference: none is a hero."""
    stranger = get_user_model().objects.create_user("stranger", password="a passphrase for a test")
    other = Book(trips.create_trip(stranger, language="en", consent=True)).extend(PHOTOS[0])
    shown = to_the_photo(spicy)
    before = counts(spicy.trip)
    offered = [photo["ref"] for photo in shown["photos"]]
    for bad in (f"asset:{uuid.uuid4()}", other.uploads[0], spicy.aliases[TOPIC], "landscape.jpg"):
        assert bad not in offered
        error = refused(say, "invalid_input", 422, spicy, shown, asset_id=bad)
        assert list(error.details) == ["asset_id"]
    assert counts(spicy.trip) == before
    assert current(spicy) == shown


def test_a_context_only_frame_is_marked_and_makes_no_hero(book):
    """The explicitly marked context-only frame (spec/01) shows the real
    photos the funnel is built on, under its own stage word and with the flag
    the screen reads. A photo chosen there is a context choice: no hero is
    set, and nothing is made of it."""
    funnel = food(book)
    funnel["steps"][2]["variants"][0]["photo_context_only"] = True
    staged(book, funnel, drafting("n_one", "Один", scope=book.aliases[TOPIC]))

    option(book, "n_one")
    skip(book)
    shown = current(book)
    assert (shown["stage"], shown["kind"]) == (3, "context")
    assert (shown["stage_label"], shown["context_only"]) == ("Фото для контекста", True)
    assert len(shown["photos"]) == 1

    result = say(book, shown, asset_id=shown["photos"][0]["ref"])
    kept = Answer.objects.get(pk=result["answer_id"])
    assert (kept.context_ref, kept.hero_ref, kept.status) == (book.aliases[P01], "", "answered")
    # No hero anywhere, and nothing made of the photo chosen.
    assert not Answer.objects.filter(trip=book.trip).exclude(hero_ref="").exists()
    assert evidence_of(book, kept) == []
    assert current(book)["stage"] == 4


def test_options_of_a_photo_variant_cannot_be_chosen(book):
    """N11: the plan may carry options on a variant that shows photos (the
    refusal of the plan itself is PR-10's), and the interview stores nothing
    for one chosen -- the photo is the whole answer to that stage, and the
    photo alone is taken as it was."""
    scope = book.aliases[TOPIC]
    funnel = food(book)
    funnel["steps"][2]["variants"][0]["options"] = [
        {
            "id": "chip",
            "label": "chip",
            "status": "answered",
            "claim_drafts": [
                {"subject_ref": scope, "scope_ref": scope, "predicate": "chip", "value": 1}
            ],
            "request_drafts": [],
        }
    ]
    staged(book, funnel, drafting("n_one", "Один", scope=scope))

    option(book, "n_one")
    skip(book)
    shown = current(book)
    assert (shown["stage"], shown["kind"]) == (3, "hero")
    assert [entry["id"] for entry in shown["options"]] == ["chip"]
    before = counts(book.trip)

    error = refused(lambda: option(book, "chip"), "invalid_contract", 422)
    assert error.details["option_id"] == "chip"
    assert counts(book.trip) == before
    assert not Claim.objects.filter(trip=book.trip, predicate="chip").exists()
    assert current(book) == shown

    # The photo alone is taken, and nothing of the chip comes with it.
    result = say(book, shown, asset_id=shown["photos"][0]["ref"])
    kept = Answer.objects.get(pk=result["answer_id"])
    assert (kept.hero_ref, kept.option_ids) == (shown["photos"][0]["ref"], [])
    assert current(book)["stage"] == 4


# --- A claim stays in the scope of its topic --------------------------------


def test_a_claim_made_from_an_option_is_about_the_topic_and_cites_the_answer(spicy):
    result = option(spicy, "s1_taste")

    (answer,) = Answer.objects.filter(trip=spicy.trip)
    assert answer.id == uuid.UUID(result["answer_id"])
    topic = spicy.aliases[TOPIC]
    (claim,) = claims_of(spicy)
    assert (claim.subject_ref, claim.scope_ref, claim.predicate, claim.value) == (
        topic,
        topic,
        "impression",
        "taste",
    )
    # The person chose it: it is stated by the person, and the answer is its source.
    assert (claim.status, claim.source_refs, claim.excerpt) == (
        "user_confirmed",
        [f"answer:{answer.id}"],
        "",
    )
    (row,) = evidence_of(spicy, answer)
    assert (row.target_ref, row.original_text, row.status) == (
        f"claim:{claim.id}",
        "Вкус",
        "recorded",
    )
    # Where it came from: the person, shown exactly what the prompt held.
    assert row.provenance == {"producer": "person", "input_hash": answer.interaction.digest}


def test_too_spicy_stays_about_the_whole_topic(spicy):
    """``some_dishes_too_spicy`` is about the topic, not about a dish: the
    claim and the pictogram drafted for it are scoped to the topic."""
    option(spicy, "s1_prices")
    option(spicy, "s2_spicy")

    topic = spicy.aliases[TOPIC]
    (claim,) = [found for found in claims_of(spicy) if found.predicate == "sensory"]
    assert (claim.scope_ref, claim.value) == (topic, "some_dishes_too_spicy")
    (request,) = drafted(spicy)
    assert (request.type, request.role, request.producer, request.scope_ref) == (
        "I02",
        "sensory",
        "L3",
        topic,
    )
    # The placeholder of the draft became the claim that was made from it, and
    # the answer is among the sources of the request.
    assert request.payload["claim_ref"] == f"claim:{claim.id}"
    (answer,) = Answer.objects.filter(trip=spicy.trip, option_ids=["s2_spicy"])
    assert request.source_refs == [f"answer:{answer.id}"]
    assert request.status == "candidate"


def test_every_placeholder_is_replaced_by_the_claim_made_from_that_draft(book):
    staged(book, food(book), numbered(book.aliases[TOPIC]))

    result = option(book, "n_all")

    dishes, evenings = claims_of(book)
    assert (dishes.predicate, dishes.value, evenings.predicate, evenings.value) == (
        "dishes",
        3,
        "evenings",
        5,
    )
    chart, about = drafted(book)
    assert [bar["claim_ref"] for bar in chart.payload["items"]] == [
        f"claim:{dishes.id}",
        f"claim:{evenings.id}",
    ]
    # The subject of a draft may be a claim that did not exist yet.
    assert (about.subject_ref, about.payload["claim_ref"]) == (
        f"claim:{evenings.id}",
        f"claim:{evenings.id}",
    )
    answer = Answer.objects.get(pk=result["answer_id"])
    assert chart.source_refs == about.source_refs == [f"answer:{answer.id}"]

    # A placeholder that survives anywhere is a defect.
    for request in book.trip.component_requests.all():
        stored = json.dumps(
            {
                "payload": request.payload,
                "subject": request.subject_ref,
                "scope": request.scope_ref,
                "sources": request.source_refs,
                "dependencies": request.dependencies,
            },
            ensure_ascii=False,
        )
        assert "claim:option" not in stored, request.type
    claims = list(
        Claim.objects.filter(trip=book.trip).values("source_refs", "subject_ref", "scope_ref")
    )
    assert "claim:option" not in json.dumps(claims)


# --- Only the option chosen -------------------------------------------------


def test_an_option_left_alone_leaves_nothing(spicy):
    option(spicy, "s1_taste")

    (claim,) = claims_of(spicy)
    assert claim.value == "taste"  # and nothing of ``s1_prices``
    # The drafts of the stages not reached were not touched either.
    assert drafted(spicy) == []
    assert not Claim.objects.filter(trip=spicy.trip, predicate="sensory").exists()


def test_each_option_chosen_makes_its_own_and_only_its_own(book):
    scope = book.aliases[TOPIC]
    funnel = food(book)
    funnel["steps"][0]["variants"][0]["kind"] = "multiple"
    staged(book, funnel, numbered(scope), drafting("n_more", "Ещё", scope=scope, predicate="more"))

    say(book, option_ids=["n_all", "n_more"])

    assert [(claim.predicate, claim.value) for claim in claims_of(book)] == [
        ("dishes", 3),
        ("evenings", 5),
        ("more", "yes"),
    ]
    assert [request.type for request in drafted(book)] == ["I07", "I02"]
    (answer,) = Answer.objects.filter(trip=book.trip)
    assert {row.target_ref for row in evidence_of(book, answer)} == {
        f"claim:{claim.id}" for claim in claims_of(book)
    }


def test_none_and_unknown_stand_alone_in_a_multiple_choice(book):
    """``none`` and ``unknown`` are exclusive where several may be chosen: one
    of them is chosen alone or not at all."""
    scope = book.aliases[TOPIC]
    funnel = food(book)
    funnel["steps"][0]["variants"][0]["kind"] = "multiple"
    staged(
        book,
        funnel,
        drafting("n_yes", "Да", scope=scope),
        drafting("n_nothing", "Ничего", "none"),
        drafting("n_no_idea", "Не помню", "unknown"),
    )
    assert current(book)["multiple"] is True
    before = counts(book.trip)
    for ids in (["n_yes", "n_nothing"], ["n_yes", "n_no_idea"], ["n_nothing", "n_no_idea"]):
        error = refused(say, "invalid_input", 422, book, option_ids=ids)
        assert list(error.details) == ["option_ids"]
    assert counts(book.trip) == before

    say(book, option_ids=["n_nothing"])
    # ``none`` is the answer of the person that states nothing, and keeps its
    # own status: it is not an answer that states something.
    (answer,) = Answer.objects.filter(trip=book.trip)
    assert (answer.status, answer.option_ids) == ("none", ["n_nothing"])
    assert claims_of(book) == []


def test_the_same_scope_in_another_spelling_of_its_uuid_is_inside(book):
    """The scope rule compares the references drafts and funnels write, not
    the strings: a funnel whose scope is written in another spelling of the
    UUID takes the drafts that name the same scope the way the records write
    it, and the other way round."""
    scope = book.aliases[TOPIC]
    ident = scope.partition(":")[2]
    respelled = "topic:" + str(uuid.UUID(ident)).upper()
    assert respelled != scope

    funnel = food(book)
    funnel["scope_ref"] = respelled
    staged(book, funnel, drafting("n_yes", "Да", scope=scope))

    option(book, "n_yes")
    (claim,) = claims_of(book)
    assert (claim.subject_ref, claim.scope_ref) == (scope, scope)
    assert (drafted(book), evidence_of(book, Answer.objects.get(trip=book.trip))) != ([], [])


# --- A way of not answering -------------------------------------------------


@pytest.mark.parametrize("status", rules.SKIPS)
def test_a_way_of_not_answering_makes_nothing_and_carries_nothing(spicy, status):
    before = counts(spicy.trip)
    result = skip(spicy, status)

    kept = Answer.objects.get(pk=result["answer_id"])
    assert (kept.status, kept.option_ids, kept.hero_ref, kept.text) == (
        rules.STATUS_OF_SKIP[status],
        [],
        "",
        "",
    )
    # No claim, no request, no evidence row.
    assert counts(spicy.trip)[3:] == before[3:]
    assert evidence_of(spicy, kept) == []
    # The question is left behind all the same.
    assert current(spicy)["stage"] == 2


@pytest.mark.parametrize(
    "given",
    [
        {"option_ids": ["s1_taste"]},
        {"text": "words"},
        {"asset_id": "asset:p01"},
        {"option_ids": ["s1_taste"], "text": "words"},
    ],
)
def test_a_way_of_not_answering_sent_with_anything_else_is_refused(spicy, given):
    assert current(spicy)["stage"] == 1
    before = counts(spicy.trip)
    error = refused(lambda: say(spicy, status="skip", **given), "invalid_input", 422)
    assert list(error.details) == ["status"]
    assert counts(spicy.trip) == before


def test_a_status_that_is_no_way_of_the_contract_is_refused(spicy):
    assert current(spicy)["stage"] == 1
    before = counts(spicy.trip)
    for status in ("answered", "none", "passed", ""):
        error = refused(partial(say, spicy, status=status), "invalid_input", 422)
        assert list(error.details) == ["status"]
    assert counts(spicy.trip) == before


@pytest.mark.parametrize(
    ("chosen", "stored"), [("s1_not_tried", "not_tried"), ("s1_unknown", "unknown")]
)
def test_an_option_that_states_nothing_makes_nothing_and_says_why(spicy, chosen, stored):
    option(spicy, chosen)

    (answer,) = Answer.objects.filter(trip=spicy.trip)
    # The person chose it, so its id is kept; it states nothing, so nothing is made.
    assert (answer.status, answer.option_ids) == (stored, [chosen])
    assert (claims_of(spicy), drafted(spicy), evidence_of(spicy, answer)) == ([], [], [])


# --- What the prompt does not offer ----------------------------------------


def test_what_the_prompt_does_not_offer_is_refused_and_nothing_is_stored(spicy):
    shown = current(spicy)
    before = counts(spicy.trip)
    for given in (
        {"option_ids": ["made-up-by-a-client"]},
        {"option_ids": ["s1_taste", "s1_prices"]},
        {"option_ids": ["s1_taste", "s1_taste"]},
        {"text": "Words the question did not ask for."},
        {"asset_id": spicy.uploads[0]},
    ):
        error = refused(say, "invalid_input", 422, spicy, shown, **given)
        assert list(error.details) == list(given)[:1]
    error = refused(lambda: say(spicy, shown), "invalid_input", 422)
    assert list(error.details) == ["option_ids"]  # an answer with nothing in it
    assert counts(spicy.trip) == before
    assert current(spicy) == shown


# --- A draft that cannot be stored -----------------------------------------


def test_a_draft_scoped_to_the_whole_trip_inside_a_topic_funnel_refuses_the_answer(book):
    """L3 may write the reserved trip scope inside a topic funnel (the plan
    accepts it); the interview does not make it a claim: a claim of a topic
    funnel never becomes a claim about the whole trip."""
    funnel = book.fixtured("pe-07.json")["funnels"][0]
    taste = funnel["steps"][0]["variants"][0]["options"][0]["claim_drafts"][0]
    taste.update(subject_ref=WHOLE_TRIP, scope_ref=WHOLE_TRIP)
    funnel["steps"][1]["variants"][0]["options"][0]["request_drafts"][0]["scope_ref"] = WHOLE_TRIP
    book.plan(funnel, active=["f01"])
    assert current(book)["stage"] == 1

    before = counts(book.trip)
    error = refused(lambda: option(book, "s1_taste"), "invalid_contract", 422)
    assert error.details == {
        "option_id": "s1_taste",
        "problems": [
            {
                "path": "$.options[0].claim_drafts[0].scope_ref",
                "code": "scope",
                "message": error.details["problems"][0]["message"],
            }
        ],
    }
    # The message names the cause: it is the whole trip the draft is about.
    assert "the whole trip" in error.details["problems"][0]["message"]
    assert counts(book.trip) == before

    # The claim of the second stage is about the topic, but its request is
    # not: the whole answer is refused, and the claim is not made either.
    option(book, "s1_prices")
    before = counts(book.trip)
    error = refused(lambda: option(book, "s2_spicy"), "invalid_contract", 422)
    assert error.details["problems"][0]["path"] == "$.options[0].request_drafts[0].scope_ref"
    assert counts(book.trip) == before
    assert not Claim.objects.filter(trip=book.trip, predicate="sensory").exists()


def test_a_draft_whose_subject_is_outside_the_funnel_refuses_the_answer(book):
    """The scope rule covers the subject: the plan may write a subject that
    names the reserved trip scope, another topic or a memory outside the
    funnel (it is accepted for the plan), and the interview does not make it a
    claim or a request -- a claim of a topic funnel is never about anything
    beyond the funnel. Nothing is stored for the option chosen."""
    scope = book.aliases[TOPIC]
    book.remember()
    # A memory of the trip that is not about this topic: it lies outside the
    # funnel, as another topic does.
    told = interview.story(book.trip, text="Улица и жаровня.", idempotency_key=new_key())
    street_memory = knowledge.record_memory(
        book.trip,
        summary="Улица",
        answer_refs=[f"answer:{told['answer_id']}"],
        claims=[],
        topic_refs=[book.aliases[STREET]],
        event_asset_ids=[],
        context_asset_ids=[],
        visual_constraints=[],
        priority="normal",
        provenance_value=PROVENANCE,
    )
    outside_memory = str(known.memory_ref(street_memory))
    funnel = food(book)
    staged(
        book,
        funnel,
        {
            "id": "out_there",
            "label": "О всей поездке",
            "status": "answered",
            "claim_drafts": [
                {
                    "subject_ref": WHOLE_TRIP,
                    "scope_ref": scope,
                    "predicate": "company",
                    "value": "alone",
                }
            ],
            "request_drafts": [],
        },
        {
            "id": "out_other_topic",
            "label": "О другой теме",
            "status": "answered",
            "claim_drafts": [
                {
                    "subject_ref": book.aliases[STREET],
                    "scope_ref": scope,
                    "predicate": "x",
                    "value": 1,
                }
            ],
            "request_drafts": [],
        },
        {
            "id": "out_memory",
            "label": "О другой памяти",
            "status": "answered",
            "claim_drafts": [
                {
                    "subject_ref": outside_memory,
                    "scope_ref": scope,
                    "predicate": "x",
                    "value": 1,
                }
            ],
            "request_drafts": [],
        },
        {
            "id": "out_request",
            "label": "О поездке в просьбе",
            "status": "answered",
            "claim_drafts": [
                {"subject_ref": scope, "scope_ref": scope, "predicate": "fine", "value": True}
            ],
            "request_drafts": [
                {
                    "local_id": "whole",
                    "type": "I02",
                    "role": "sensory",
                    "subject_ref": WHOLE_TRIP,
                    "scope_ref": scope,
                    "description": "Пиктограмма о всей поездке",
                    "visual_constraints": [],
                    "priority": "normal",
                    "payload": {"claim_ref": "claim:option0", "icon_key": "x", "label": "x"},
                }
            ],
        },
    )
    assert current(book)["stage"] == 1

    for ident, path, cause in (
        ("out_there", "$.options[0].claim_drafts[0].subject_ref", "the whole trip"),
        ("out_other_topic", "$.options[1].claim_drafts[0].subject_ref", "another topic"),
        ("out_memory", "$.options[2].claim_drafts[0].subject_ref", "another memory"),
        ("out_request", "$.options[3].request_drafts[0].subject_ref", "the whole trip"),
    ):
        before = counts(book.trip)
        error = refused(lambda ident=ident: option(book, ident), "invalid_contract", 422)
        assert error.details["option_id"] == ident
        assert error.details["problems"][0]["path"] == path
        # The message names what was wrong.
        assert cause in error.details["problems"][0]["message"]
        # Nothing was stored, and the question still waits for an answer.
        assert counts(book.trip) == before
        assert current(book)["stage"] == 1
    assert not Claim.objects.filter(trip=book.trip).exists()


def test_a_subject_that_lies_inside_a_topic_funnel_is_made(book):
    """The scope rule admits what lies inside the funnel: a member photo, an
    object that is a member of the topic, an object that lies in a member
    photo, an observation made on a member photo. Each becomes the claim the
    plan drafted, about exactly what the plan named."""
    scope = book.aliases[TOPIC]
    photo = book.uploads[0]
    candidate = ObjectCandidate.objects.filter(trip=book.trip, active=True, asset_ref=photo).first()
    seen = Observation.objects.filter(trip=book.trip, active=True, asset_ref=photo).first()
    # The object becomes a member of the topic, as the grouping writes it.
    TopicMembership.objects.create(
        trip=book.trip,
        revision=trips.revision_in_force(book.trip),
        topic=book.topics[0],
        asset_ref=photo,
        object_ref=str(known.object_ref(candidate)),
    )

    def chip(ident: str, subject: str) -> dict:
        return {
            "id": ident,
            "label": ident,
            "status": "answered",
            "claim_drafts": [
                {"subject_ref": subject, "scope_ref": scope, "predicate": ident, "value": 1}
            ],
            "request_drafts": [],
        }

    funnel = food(book)
    funnel["steps"][0]["variants"][0]["kind"] = "multiple"
    staged(
        book,
        funnel,
        chip("in_photo", photo),
        chip("in_object_member", str(known.object_ref(candidate))),
        chip("in_observation", str(known.observation_ref(seen))),
    )
    assert current(book)["stage"] == 1
    say(book, option_ids=["in_photo", "in_object_member", "in_observation"])

    made = {claim.predicate: claim for claim in claims_of(book)}
    assert set(made) == {"in_photo", "in_object_member", "in_observation"}
    assert made["in_photo"].subject_ref == photo
    assert made["in_object_member"].subject_ref == str(known.object_ref(candidate))
    assert made["in_observation"].subject_ref == str(known.observation_ref(seen))


def test_a_memory_funnel_admits_what_it_stands_on(book):
    """For a memory funnel the memory itself, the photos it stands on, the
    objects that lie in them and the observations made on them are inside;
    another memory of the trip is not, and the refusal names it."""
    scope = book.aliases[TOPIC]
    book.remember()  # a memory that is about the topic, not this funnel's
    photo = book.uploads[0]
    told = interview.story(book.trip, text="Улица и жаровня.", idempotency_key=new_key())
    stood = knowledge.record_memory(
        book.trip,
        summary="Дорога",
        answer_refs=[f"answer:{told['answer_id']}"],
        claims=[],
        topic_refs=[scope],
        event_asset_ids=[photo],
        context_asset_ids=[],
        visual_constraints=[],
        priority="normal",
        provenance_value=PROVENANCE,
    )
    stood_ref = str(known.memory_ref(stood))
    candidate = ObjectCandidate.objects.filter(trip=book.trip, active=True, asset_ref=photo).first()
    seen = Observation.objects.filter(trip=book.trip, active=True, asset_ref=photo).first()

    def chip(ident: str, subject: str) -> dict:
        return {
            "id": ident,
            "label": ident,
            "status": "answered",
            "claim_drafts": [
                {"subject_ref": subject, "scope_ref": stood_ref, "predicate": ident, "value": 1}
            ],
            "request_drafts": [],
        }

    funnel = visual("m", stood_ref, [photo])
    funnel["steps"][0]["variants"][0]["kind"] = "multiple"
    funnel["steps"][1]["variants"][0]["options"] = [chip("out_memory", book.aliases[MEMORY])]
    staged(
        book,
        funnel,
        chip("in_itself", stood_ref),
        chip("in_photo", photo),
        chip("in_object", str(known.object_ref(candidate))),
        chip("in_observation", str(known.observation_ref(seen))),
    )
    assert current(book)["stage"] == 1
    say(book, option_ids=["in_itself", "in_photo", "in_object", "in_observation"])

    made = {claim.predicate: claim for claim in claims_of(book)}
    assert set(made) == {"in_itself", "in_photo", "in_object", "in_observation"}
    assert all(claim.scope_ref == stood_ref for claim in made.values())

    # The second stage offers the chip about the other memory: refused, and
    # nothing is stored.
    assert current(book)["stage"] == 2
    before = counts(book.trip)
    error = refused(lambda: option(book, "out_memory"), "invalid_contract", 422)
    assert "another memory" in error.details["problems"][0]["message"]
    assert counts(book.trip) == before


def excluding(book, memory) -> None:
    """Take the memory out of force, as a person may exclude one: the plan
    made while it existed is still the plan in force (a plan is known by the
    topics of the trip, not by its memories)."""
    Memory.objects.filter(pk=memory.pk).update(active=False)


def test_a_draft_that_no_longer_names_a_record_refuses_the_whole_answer(book):
    memory = book.remember()
    scope = book.aliases[TOPIC]
    gone = book.aliases[MEMORY]
    staged(
        book,
        food(book),
        {
            "id": "m_about",
            "label": "О дороге",
            "status": "answered",
            "claim_drafts": [
                {"subject_ref": gone, "scope_ref": scope, "predicate": "about", "value": True}
            ],
            "request_drafts": [],
        },
    )
    # The plan was made while the memory existed; it goes out of force after.
    excluding(book, memory)
    assert current(book) is not None
    before = counts(book.trip)

    error = refused(lambda: option(book, "m_about"), "invalid_contract", 422)
    assert error.details["option_id"] == "m_about"
    # The scope rule of the interview reads the subject first now: a subject
    # that no longer names a record is outside the funnel, and the refusal
    # names the draft where the plan wrote it.
    assert error.details["problems"][0]["path"] == "$.options[0].claim_drafts[0].subject_ref"
    assert counts(book.trip) == before


def test_what_an_earlier_draft_made_is_taken_back_when_a_later_one_is_refused(book):
    memory = book.remember()
    scope = book.aliases[TOPIC]
    gone = book.aliases[MEMORY]
    staged(
        book,
        food(book),
        {
            "id": "m_both",
            "label": "И то и другое",
            "status": "answered",
            "claim_drafts": [
                {"subject_ref": scope, "scope_ref": scope, "predicate": "fine", "value": True}
            ],
            "request_drafts": [
                {
                    "local_id": "gone",
                    "type": "I02",
                    "role": "sensory",
                    "subject_ref": gone,
                    "scope_ref": scope,
                    "description": "Пиктограмма о том, чего больше нет",
                    "visual_constraints": [],
                    "priority": "normal",
                    "payload": {"claim_ref": "claim:option0", "icon_key": "x", "label": "x"},
                }
            ],
        },
    )
    excluding(book, memory)
    assert current(book) is not None
    before = counts(book.trip)

    error = refused(lambda: option(book, "m_both"), "invalid_contract", 422)
    assert error.details["problems"][0]["path"] == "$.options[0].request_drafts[0].subject_ref"
    # The claim was made first and went with the refusal: nothing is stored.
    assert counts(book.trip) == before
    assert not Claim.objects.filter(trip=book.trip).exists()
