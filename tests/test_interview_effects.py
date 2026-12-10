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

from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.l3 import MODEL as L3_MODEL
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
    waiting,
)
from tests.test_interview_kit import (
    book as book,
)
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_interview_kit import spicy as spicy
from travelbook.core.refs import Ref
from travelbook.interview import l3, planning, rules
from travelbook.interview import services as interview
from travelbook.interview.models import Answer, Funnel, Plan, QuestionVariant, Stage
from travelbook.knowledge import grouping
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

# The fixtures of these tests pay the stand-in calls of L2 through the real
# job's path, and the handler refuses a paid call inside a transaction: the
# tests run outside one, as the tests of L1 and L2 do.
pytestmark = [pytest.mark.django_db, runs_the_handler]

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


def hand_written(book, funnel: dict, *options) -> Plan:
    """The rows of one funnel written as the trip's plan by hand, with the
    input and the versions in force, so that the barrier takes the plan: the
    state the session's own scope gate exists for, since a plan row is never
    assumed to be what the validation of an output would have written."""
    versions = l3.Versions.current(L3_MODEL)
    found = planning.snapshot(book.trip, grouping.versions_in_force())
    plan = Plan.objects.create(
        trip=book.trip,
        revision=trips.revision_in_force(book.trip),
        status="accepted",
        input_hash=found.input_hash(),
        model_call_ids=[str(uuid.uuid4())],
        model_id=versions.model_id,
        prompt_version=versions.prompt_version,
        config_version=versions.config_version,
        active_order=[funnel["local_id"]],
        backlog_order=[],
    )
    row = Funnel.objects.create(
        trip=book.trip,
        revision=plan.revision,
        plan=plan,
        local_id=funnel["local_id"],
        scope_kind=funnel["scope_kind"],
        scope_ref=str(Ref.parse(funnel["scope_ref"])),
        title=funnel["title"],
        information_goal=funnel["information_goal"],
        position=0,
    )
    for step in funnel["steps"]:
        stage = Stage.objects.create(
            trip=book.trip,
            revision=plan.revision,
            funnel=row,
            stage=step["stage"],
            question=step["variants"][0]["question"] or "",
        )
        for place, variant in enumerate(step["variants"]):
            if step["stage"] == 1 and place == 0 and options:
                variant = {**variant, "options": list(options)}
            QuestionVariant.objects.create(
                trip=book.trip,
                revision=plan.revision,
                funnel=row,
                stage=stage,
                position=place,
                local_id=variant["id"],
                guard_option_ids=list(variant["guard_option_ids"]),
                kind=variant["kind"],
                question=variant["question"] or "",
                options=list(variant["options"]),
                photo_ids=list(variant["photo_ids"]),
                photo_context_only=variant["photo_context_only"],
                next_stage=variant["next_stage"],
            )
    return plan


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
    """N11: the photo is the whole answer to a stage that shows photos. The
    output that carries a chip of options on it is refused before a plan is
    written, and a plan row that carries one makes nothing of the choice:
    choosing the chip is refused, and the photo alone is taken as it was."""
    scope = book.aliases[TOPIC]
    chip = {
        "id": "chip",
        "label": "chip",
        "status": "answered",
        "claim_drafts": [
            {"subject_ref": scope, "scope_ref": scope, "predicate": "chip", "value": 1}
        ],
        "request_drafts": [],
    }

    # The plan gate: the output with the chip on the hero stage is refused.
    funnel = food(book)
    funnel["steps"][2]["variants"][0]["options"] = [chip]
    before = counts(book.trip)
    error = refused(lambda: book.plan(funnel, active=["n"]), "invalid_contract", 422)
    assert error.details["problems"][0]["path"] == (
        "$.funnels[0].steps[2].variants[0].options[0].claim_drafts"
    )
    assert counts(book.trip) == before

    # The session gate: rows written by hand carry the chip; the walk reaches
    # the hero stage, the chip is shown, and cannot be chosen.
    hand_written(book, funnel)
    option(book, "n_yes")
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
    """A claim of a topic funnel never becomes a claim about the whole trip:
    the output is refused before a plan is written (one rule judges the scope
    on both sides), and a plan row that carries a request scoped to the whole
    trip makes nothing of it -- the answer that chose it is refused, and the
    claim of the option is not made either."""
    funnel = book.fixtured("pe-07.json")["funnels"][0]
    taste = funnel["steps"][0]["variants"][0]["options"][0]["claim_drafts"][0]
    taste.update(subject_ref=WHOLE_TRIP, scope_ref=WHOLE_TRIP)

    before = counts(book.trip)
    error = refused(lambda: book.plan(funnel, active=["f01"]), "invalid_contract", 422)
    assert error.details["problems"][0]["path"] == (
        "$.funnels[0].steps[0].variants[0].options[0].claim_drafts[0].subject_ref"
    )
    assert "lies outside the scope" in error.details["problems"][0]["message"]
    assert counts(book.trip) == before
    assert not Claim.objects.filter(trip=book.trip).exists()

    # The claims of the stages are about the topic, and the plan stands -- a
    # row written by hand, for a request the validation would refuse to
    # write; its scope is the whole trip.
    funnel = book.fixtured("pe-07.json")["funnels"][0]
    funnel["steps"][1]["variants"][0]["options"][0]["request_drafts"][0]["scope_ref"] = WHOLE_TRIP
    hand_written(book, funnel)
    assert current(book)["stage"] == 1
    option(book, "s1_prices")
    before = counts(book.trip)
    error = refused(lambda: option(book, "s2_spicy"), "invalid_contract", 422)
    assert error.details["problems"][0]["path"] == "$.options[0].request_drafts[0].scope_ref"
    assert counts(book.trip) == before
    assert not Claim.objects.filter(trip=book.trip, predicate="sensory").exists()


def test_a_draft_whose_subject_is_outside_the_funnel_refuses_the_answer(book):
    """The scope rule covers the subject: the session does not make a claim
    about the reserved trip scope, about another topic or about a memory
    outside the funnel, whatever a plan row says -- the rows here are written
    by hand, since the validation of an output refuses such a draft before a
    plan exists. Nothing is stored for the option chosen, and the refusal
    names what was wrong."""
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

    hand_written(
        book,
        food(book),
        chip("out_there", WHOLE_TRIP),
        chip("out_other_topic", book.aliases[STREET]),
        chip("out_memory", outside_memory),
    )
    assert current(book)["stage"] == 1

    for ident, path, cause in (
        ("out_there", "$.options[0].claim_drafts[0].subject_ref", "the whole trip"),
        ("out_other_topic", "$.options[1].claim_drafts[0].subject_ref", "another topic"),
        ("out_memory", "$.options[2].claim_drafts[0].subject_ref", "another memory"),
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


def test_a_chip_about_another_memory_inside_a_memory_funnel_refuses_the_answer(book):
    """The scope rule covers a memory funnel as well: a funnel that stands on
    one memory never makes a claim about another one, whatever a plan row
    says. The rows here are written by hand, since the validation of an
    output refuses such a draft before a plan exists -- the refusal of the
    output itself is asserted where a memory funnel admits what it stands on.
    Nothing is stored for the option chosen, and the refusal names what was
    wrong."""
    book.remember()  # the memory the funnel stands on
    stood = book.aliases[MEMORY]
    told = interview.story(book.trip, text="Улица и жаровня.", idempotency_key=new_key())
    other = knowledge.record_memory(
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
    chip = {
        "id": "out_memory",
        "label": "Об другой памяти",
        "status": "answered",
        "claim_drafts": [
            {
                "subject_ref": str(known.memory_ref(other)),
                "scope_ref": stood,
                "predicate": "about",
                "value": True,
            }
        ],
        "request_drafts": [],
    }
    hand_written(book, visual("m", stood, [book.aliases[P01]]), chip)
    assert current(book)["stage"] == 1

    before = counts(book.trip)
    error = refused(lambda: option(book, "out_memory"), "invalid_contract", 422)
    assert error.details["option_id"] == "out_memory"
    assert error.details["problems"][0]["path"] == "$.options[0].claim_drafts[0].subject_ref"
    # The message names what was wrong.
    assert "another memory" in error.details["problems"][0]["message"]
    assert counts(book.trip) == before
    assert not Claim.objects.filter(trip=book.trip).exists()
    assert current(book)["stage"] == 1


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
    """For a memory funnel the memory itself, the photos it stands on -- its
    own, and the member photos of the topic it stands on -- with the objects
    that lie in them and the observations made on them are inside. Another
    memory of the trip is not: the output that drafts it is refused before a
    plan is written."""
    scope = book.aliases[TOPIC]
    book.remember()  # a memory that is about the topic, not this funnel's
    photo = book.uploads[0]
    member = book.uploads[1]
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
    on_member = ObjectCandidate.objects.filter(
        trip=book.trip, active=True, asset_ref=member
    ).first()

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

    # A chip about another memory lies outside: the output is refused before
    # a plan is written, and nothing is stored. The refusal names the draft
    # and says what is outside the scope of the funnel.
    before = counts(book.trip)
    error = refused(lambda: book.plan(funnel, active=["m"]), "invalid_contract", 422)
    assert error.details["problems"][0]["path"] == (
        "$.funnels[0].steps[1].variants[0].options[0].claim_drafts[0].subject_ref"
    )
    assert "lies outside the scope" in error.details["problems"][0]["message"]
    assert counts(book.trip) == before

    # The funnel that stands on the memory is written: the memory itself, the
    # photos it stands on -- its own, and the member photos of the topic it
    # stands on -- with the objects that lie in them and the observations made
    # on them.
    funnel["steps"][1]["variants"][0]["options"] = []
    staged(
        book,
        funnel,
        chip("in_itself", stood_ref),
        chip("in_photo", photo),
        chip("in_object", str(known.object_ref(candidate))),
        chip("in_observation", str(known.observation_ref(seen))),
        chip("in_object_member", str(known.object_ref(on_member))),
    )
    assert current(book)["stage"] == 1
    say(
        book,
        option_ids=[
            "in_itself",
            "in_photo",
            "in_object",
            "in_observation",
            "in_object_member",
        ],
    )

    made = {claim.predicate: claim for claim in claims_of(book)}
    assert set(made) == {
        "in_itself",
        "in_photo",
        "in_object",
        "in_observation",
        "in_object_member",
    }
    assert all(claim.scope_ref == stood_ref for claim in made.values())


def excluding(book, memory) -> None:
    """Take the memory out of force, as a person may exclude one."""
    Memory.objects.filter(pk=memory.pk).update(active=False)


def test_a_memory_a_draft_names_gone_takes_the_plan_out_of_force(book):
    """A memory a draft of the plan names goes out of force: the plan stands
    on it, and the interview is refused as a whole -- the display and the
    answer of the prompt that waits alike. Nothing is answered, the refusal
    says why (``plan_stale``, cause ``memory``), and the prompt still waits,
    unanswered."""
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
    shown = current(book)
    assert shown is not None
    excluding(book, memory)
    before = counts(book.trip)

    error = refused(lambda: current(book), "plan_stale")
    assert error.details == {"reason": "stale", "cause": "memory"}
    error = refused(lambda: say(book, shown, option_ids=["m_about"]), "plan_stale")
    assert error.details == {"reason": "stale", "cause": "memory"}
    assert counts(book.trip) == before
    assert not Claim.objects.filter(trip=book.trip).exists()
    # The prompt that waited is the one that still waits, and no answer was
    # written on it.
    kept = waiting(book)
    assert (kept.id, kept.pending, kept.answered_at) == (
        uuid.UUID(shown["interaction_id"]),
        True,
        None,
    )


def test_what_an_earlier_draft_made_is_taken_back_when_a_later_one_is_refused(book):
    """A draft that cannot be stored refuses the answer as a whole: the claim
    an earlier draft of the same option made goes with the refusal, and
    nothing is stored. The rows here are written by hand, with a request that
    cites a claim draft the option does not have -- the state the session's
    own gate exists for, since a plan row is never assumed to be one the
    validation of an output would have written."""
    scope = book.aliases[TOPIC]
    hand_written(
        book,
        food(book),
        {
            "id": "o_both",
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
                    "subject_ref": scope,
                    "scope_ref": scope,
                    "description": "Пиктограмма о том, чего больше нет",
                    "visual_constraints": [],
                    "priority": "normal",
                    "payload": {"claim_ref": "claim:option9", "icon_key": "x", "label": "x"},
                }
            ],
        },
    )
    assert current(book)["stage"] == 1
    before = counts(book.trip)

    error = refused(lambda: option(book, "o_both"), "invalid_contract", 422)
    assert error.details["problems"][0] == {"path": "$", "code": "placeholder"}
    # The claim was made first and went with the refusal: nothing is stored.
    assert counts(book.trip) == before
    assert not Claim.objects.filter(trip=book.trip).exists()


def test_a_request_knowledge_refuses_refuses_the_answer_naming_the_option(book):
    """A draft ``knowledge.services`` refuses to store -- here a rating that
    does not repeat the value of the claim of the same option -- refuses the
    answer as a whole, 422 ``invalid_contract`` naming the option that drafted
    it: the claim the option made first goes with the refusal, and nothing is
    stored. The rows here are written by hand: in a draft the placeholder of a
    claim is not compared with the claim it cites, so the session meets the
    claim it made only when the request is stored."""
    scope = book.aliases[TOPIC]
    hand_written(
        book,
        food(book),
        {
            "id": "o_rating",
            "label": "Сколько блюд",
            "status": "answered",
            "claim_drafts": [
                {"subject_ref": scope, "scope_ref": scope, "predicate": "dishes", "value": 3}
            ],
            "request_drafts": [
                {
                    "local_id": "rating",
                    "type": "I01",
                    "role": "rating",
                    "subject_ref": scope,
                    "scope_ref": scope,
                    "description": "Сколько блюд было",
                    "visual_constraints": [],
                    "priority": "normal",
                    "payload": {
                        "claim_ref": "claim:option0",
                        "label": "Блюда",
                        "numeric_value": 5,
                        "scale_min": None,
                        "scale_max": None,
                        "unit": None,
                    },
                }
            ],
        },
    )
    assert current(book)["stage"] == 1

    before = counts(book.trip)
    error = refused(lambda: option(book, "o_rating"), "invalid_contract", 422)
    assert error.details["option_id"] == "o_rating"
    assert error.details["problems"][0]["path"] == (
        "$.options[0].request_drafts[0].payload.numeric_value"
    )
    assert counts(book.trip) == before
    assert not Claim.objects.filter(trip=book.trip).exists()
