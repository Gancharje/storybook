"""The plan as it is written (``knowledge.planning``): what is stored when an
answer is accepted and that nothing of it is evidence; what is checked against
the trip that the output alone cannot show; the records the database refuses;
the barriers; what is in force; and that a plan leaves only with its trip, or
with the plan it replaced.

The photos, their analyses, the groupings and the outputs are synthetic
(``tests.l3``). The assets service and the gateway do not exist on this lane:
``tests.l1`` and ``tests.l2`` stand in for them. No model is called.
"""

import dataclasses
import json
import uuid

import pytest
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.utils import timezone

from tests.l1 import Photos, codes, delete_trip
from tests.l2 import Model, cover
from tests.l2 import run as run_l2
from tests.l3 import (
    MEMORY,
    MODEL,
    P01,
    P02,
    PROVENANCE,
    STREET,
    TOPIC,
    Grouped,
    about,
    answer,
    counts,
    move_on,
    visual,
)
from tests.l3 import models_in_settings as models_in_settings
from travelbook.core import refs as core
from travelbook.core.errors import CONFLICT, UNPROCESSABLE, ApiError
from travelbook.core.refs import Ref, Verdict
from travelbook.knowledge import analysis, grouping, l3, planning, refs, services
from travelbook.knowledge.models import Claim, Funnel, Plan, Stage, Variant
from travelbook.trips import services as trips_services
from travelbook.trips.models import Trip

pytestmark = pytest.mark.django_db

ACCEPTED, FAILED = "accepted", "failed"
THE = "$.funnels[0]"
TOPIC_FUNNEL = "$.funnels[1]"
FIRST_OPTION = f"{TOPIC_FUNNEL}.steps[0].variants[0].options[0]"
SPICY_OPTION = f"{TOPIC_FUNNEL}.steps[1].variants[0].options[0]"


@pytest.fixture
def photos(monkeypatch):
    """The active photos of the test, and the stand-in for the assets service."""
    book = Photos()
    book.install(monkeypatch)
    return book


@pytest.fixture
def book(world, trip, photos) -> Grouped:
    """A trip of two analysed photos, grouped into the topics ``food`` and
    ``street``: what L3 is given."""
    return Grouped(world, trip, photos)


def applied(book, response, **given):
    """``planning.apply`` under the versions in force, with one call."""
    versions = book.versions()
    return planning.apply(
        book.trip,
        response,
        model_call_ids=[uuid.uuid4()],
        model_id=versions.model_id,
        prompt_version=versions.prompt_version,
        config_version=versions.config_version,
        **given,
    )


def refused(call, *where: tuple[str, str]) -> None:
    """``call`` is refused with 422 ``invalid_contract``, naming each of ``where``."""
    with pytest.raises(ApiError) as caught:
        call()
    assert (caught.value.code, caught.value.status) == ("invalid_contract", UNPROCESSABLE)
    for problem in where:
        assert problem in codes(caught.value.details["problems"]), problem


def planned(book) -> dict:
    """The trip context, a topic funnel and a memory funnel: the topic funnel
    active, the memory funnel in the backlog, the trip context in neither."""
    context = book.fixtured("context.json")
    memory = book.fixtured("pe-09.json")["funnels"][0]
    return answer(
        [context["funnels"][0], context["funnels"][1], memory], active=["f01"], backlog=["m01"]
    )


def about_prompt(book) -> dict:
    """What the stand-in model answers for the input in force of the trip:
    the trip context, ``t0`` about food (active) and ``t1`` about street
    (backlog)."""
    return about(type("Prompt", (), {"user": l3.serialize(book.snapshot().context)})())


def variants_of(response: dict) -> list:
    return [
        variant
        for funnel in response["funnels"]
        for step in funnel["steps"]
        for variant in step["variants"]
    ]


def regroup(book, monkeypatch, output=None) -> None:
    """Another grouping takes the place of the one before it: the photos are
    grouped once more under another prompt."""
    monkeypatch.setattr("travelbook.knowledge.l2.PROMPT_VERSION", "f" * 64)
    if output is None:
        output = cover(book.corpus.refs, [book.corpus.refs, book.corpus.refs[1:]])
    run_l2(book.trip, Model(lambda prompt: output))


# --- What is stored when an answer is accepted ---------------------------------


def test_the_plan_is_stored_exactly_as_the_answer_gave_it(book):
    memory = book.remember()
    response = planned(book)
    before = counts(book.trip)

    result = applied(book, response)

    plan, trip = result.plan, book.trip
    found = book.snapshot()
    versions = book.versions()
    assert result.reused is False
    assert (plan.status, plan.revision.number, plan.failure, plan.supersedes) == (
        ACCEPTED,
        1,
        None,
        None,
    )
    assert (plan.model_id, plan.prompt_version, plan.config_version) == (
        versions.model_id,
        versions.prompt_version,
        versions.config_version,
    )
    assert len(plan.model_call_ids) == 1
    assert plan.input_hash == found.input_hash() == l3.input_hash(found.context)
    assert (plan.active_order, plan.backlog_order) == (["f01"], ["m01"])

    funnels = list(plan.funnels.order_by("position"))
    assert [(funnel.position, funnel.local_id) for funnel in funnels] == [
        (0, "context"),
        (1, "f01"),
        (2, "m01"),
    ]
    assert [(funnel.scope_kind, funnel.scope_ref) for funnel in funnels] == [
        ("trip", "funnel:trip_context"),
        ("topic", book.aliases[TOPIC]),
        ("memory", str(refs.memory_ref(memory))),
    ]
    for funnel, item in zip(funnels, response["funnels"], strict=True):
        assert (funnel.title, funnel.information_goal) == (
            item["title"],
            item["information_goal"],
        )
        assert (funnel.plan, funnel.trip, funnel.revision.number) == (plan, trip, 1)
        stages = list(funnel.stages.order_by("stage"))
        assert [stage.stage for stage in stages] == [1, 2, 3, 4]
        steps = sorted(item["steps"], key=lambda step: step["stage"])
        for stage, step in zip(stages, steps, strict=True):
            default = next(v for v in step["variants"] if not v["guard_option_ids"])
            # The question of the stage is the one of its default variant.
            assert stage.question == (default["question"] or "")
            kept = list(stage.variants.order_by("position"))
            assert [variant.position for variant in kept] == list(range(len(kept)))
            assert [variant.local_id for variant in kept] == [v["id"] for v in step["variants"]]
            for variant, given in zip(kept, step["variants"], strict=True):
                assert (variant.funnel, variant.stage, variant.trip) == (funnel, stage, trip)
                assert (
                    variant.guard_option_ids,
                    variant.kind,
                    variant.question or None,
                    variant.photo_ids,
                    variant.photo_context_only,
                    variant.next_stage,
                ) == (
                    given["guard_option_ids"],
                    given["kind"],
                    given["question"],
                    given["photo_ids"],
                    given["photo_context_only"],
                    given["next_stage"],
                )
                # The options exactly as the validated response gave them.
                assert variant.options == given["options"]
                for kept_option in variant.options:
                    assert set(kept_option) == {
                        "id",
                        "label",
                        "status",
                        "claim_drafts",
                        "request_drafts",
                    }

    after = counts(trip)
    assert after[:5] == (1, 0, 3, 12, len(variants_of(response)))

    # The drafts sit inside their options, under the placeholder they were
    # given: nothing was mapped and nothing was written.
    pictogram = Variant.objects.get(funnel=funnels[1], local_id="s2").options[0]
    assert pictogram["request_drafts"][0]["payload"]["claim_ref"] == "claim:option0"
    assert pictogram["claim_drafts"][0]["value"] == "some_dishes_too_spicy"
    # Nothing of a plan is evidence: no claim, no memory, no evidence row and
    # no request was written.
    assert after[5:] == before[5:]
    assert not Claim.objects.filter(trip=trip).exists()


# --- What is checked against the trip ------------------------------------------


def with_draft(book, draft: dict) -> dict:
    """What the stand-in model answers, with ``draft`` as the one request
    draft of the first option of stage 2 of the topic funnel."""
    response = about_prompt(book)
    response["funnels"][1]["steps"][1]["variants"][0]["options"][0]["request_drafts"] = [draft]
    return response


def test_a_request_draft_naming_a_record_of_another_trip_is_refused_and_nothing_is_stored(book):
    elsewhere = trips_services.create_trip(book.trip.owner, language="ru", consent=True)
    book.world.add("topic", "theirs", elsewhere)
    response = with_draft(
        book,
        {
            "local_id": "foreign",
            "type": "V03",
            "role": "detail",
            "subject_ref": "topic:theirs",
            "scope_ref": book.aliases[TOPIC],
            "description": "Иллюстрация",
            "visual_constraints": [],
            "priority": "normal",
            "payload": {
                "subject_ref": "topic:theirs",
                "reference_asset_ids": [book.aliases[P01]],
                "description": "Иллюстрация",
            },
        },
    )
    before = counts(book.trip)
    refused(
        lambda: applied(book, response),
        (f"{SPICY_OPTION}.request_drafts[0].subject_ref", "ref"),
        (f"{SPICY_OPTION}.request_drafts[0].payload.subject_ref", "ref"),
    )
    assert counts(book.trip) == before


def test_a_request_draft_whose_payload_names_a_photo_outside_the_trip_is_refused(book):
    response = with_draft(
        book,
        {
            "local_id": "elsewhere",
            "type": "V12",
            "role": "artifact",
            "subject_ref": book.aliases[P01],
            "scope_ref": book.aliases[P01],
            "description": "Билет",
            "visual_constraints": [],
            "priority": "normal",
            "payload": {"asset_id": "asset:somewhere_else", "object_ref": None},
        },
    )
    refused(
        lambda: applied(book, response),
        (f"{SPICY_OPTION}.request_drafts[0].payload.asset_id", "ref"),
    )


def test_a_claim_draft_scoped_to_no_record_of_the_trip_is_refused(book):
    response = about_prompt(book)
    response["funnels"][1]["steps"][0]["variants"][0]["options"][0]["claim_drafts"][0][
        "scope_ref"
    ] = "memory:nowhere"
    refused(
        lambda: applied(book, response),
        (f"{FIRST_OPTION}.claim_drafts[0].scope_ref", "ref"),
    )


def test_a_topic_of_another_trip_is_no_scope(book):
    elsewhere = trips_services.create_trip(book.trip.owner, language="ru", consent=True)
    book.world.add("topic", "theirs", elsewhere)
    response = about_prompt(book)
    response["funnels"][1]["scope_ref"] = "topic:theirs"
    refused(lambda: applied(book, response), (f"{TOPIC_FUNNEL}.scope_ref", "ref"))


def test_a_local_id_is_no_topic_of_the_trip(book):
    """A topic is a record of the trip under its canonical reference; a name
    the model makes up is none."""
    response = about_prompt(book)
    response["funnels"][1]["scope_ref"] = "topic:food"
    refused(lambda: applied(book, response), (f"{TOPIC_FUNNEL}.scope_ref", "ref"))


def test_a_topic_taken_out_of_force_by_a_new_grouping_is_no_scope(book, monkeypatch):
    regroup(book, monkeypatch)
    response = answer([visual("old", book.aliases[TOPIC], [book.aliases[P01]])])
    refused(lambda: applied(book, response), (f"{THE}.scope_ref", "ref"))


def test_what_the_person_excluded_stands_out_of_the_input_of_l3(book):
    """The input of L3 leaves out what the person excluded (W2): a photo
    excluded stands out of the photos of every topic, a claim excluded stands
    out of the known claims, and a memory excluded is no memory of the input --
    and no scope of a branch, for it stands for a corpus the person barred from
    the book."""
    from travelbook.knowledge import corrections

    memory = book.remember()
    memory_ref = str(refs.memory_ref(memory))
    claim = services.record_claim(
        book.trip,
        subject_ref=book.aliases[TOPIC],
        scope_ref=book.aliases[TOPIC],
        predicate="taste",
        value="кислое",
        certainty="observed",
        source_refs=[book.aliases[P01]],
        provenance_value=PROVENANCE,
    )
    claim_ref = str(refs.claim_ref(claim))
    standing = book.snapshot()
    assert memory_ref in standing.memories
    assert claim_ref in {row["id"] for row in standing.source.known_claims}
    assert book.aliases[P01] in {
        photo["asset_id"] for topic in standing.source.topics for photo in topic["photos"]
    }
    assert book.snapshot(scope=l3.Scope("memory", memory_ref)).memories  # in force: a scope
    for target in (memory_ref, claim_ref, book.aliases[P01]):
        corrections.create(
            book.trip,
            action="exclude",
            target_ref=target,
            idempotency_key=uuid.uuid4(),
            request_hash="a" * 64,
        )
    barred = book.snapshot()
    assert memory_ref not in barred.memories
    assert claim_ref not in {row["id"] for row in barred.source.known_claims}
    assert book.aliases[P01] not in {
        photo["asset_id"] for topic in barred.source.topics for photo in topic["photos"]
    }
    with pytest.raises(ValueError):
        book.snapshot(scope=l3.Scope("memory", memory_ref))


def test_an_excluded_photo_is_no_asset_of_the_input_and_no_hero_of_a_variant(book):
    """A photo the person excluded is not an asset the call may name, and its
    observations are no related ones (F2): the call is shown a corpus the book
    may use, so a variant that offers the photo is refused before anything is
    stored."""
    from travelbook.knowledge import corrections

    standing = book.snapshot()
    assert book.aliases[P01] in standing.shown.assets
    assert book.aliases[P01] in {row["asset_id"] for row in standing.source.related_observations}
    corrections.create(
        book.trip,
        action="exclude",
        target_ref=book.aliases[P01],
        idempotency_key=uuid.uuid4(),
        request_hash="a" * 64,
    )
    barred = book.snapshot()
    assert book.aliases[P01] not in barred.shown.assets
    assert book.aliases[P01] not in {row["asset_id"] for row in barred.source.related_observations}
    # A variant that offers the photo names what the call was not shown.
    response = answer([visual("f", book.aliases[TOPIC], [book.aliases[P01]])])
    assert codes(planning.validate(book.trip, 1, response, barred.shown)) == [
        (f"{THE}.steps[2].variants[0].photo_ids[0]", "photo")
    ]


def a_request_of(trip, *, subject_ref, scope_ref, source_refs=(), status="candidate"):
    """A request row as a producer stands it (PR-19 owns the lifecycle): the
    row the input of a call must tell apart."""
    from travelbook.catalog.models import ComponentRequest

    return ComponentRequest.objects.create(
        trip=trip,
        revision=trip.revisions.get(number=trip.current_revision),
        producer="L4",
        type="V08",
        role="scene",
        subject_ref=subject_ref,
        scope_ref=scope_ref,
        source_refs=list(source_refs),
        payload={"description": "Сцена вокзала"},
        visual_constraints=[],
        dependencies=[],
        allowed_representation="",
        status=status,
        spec_version="1.0",
        priority="normal",
        description="Вокзал ночью",
    )


def test_the_inputs_of_l3_carry_no_claim_or_request_the_exclusion_bars(book):
    """What the person excluded stands out of the two inputs of L3 (L2): a
    claim that names the excluded photo as its subject or its scope is no
    known claim, and a request that names it is no available one -- the call
    is shown nothing the command barred. The request stands after the command
    (the eighth round, N1): the closure took nothing of a request that did not
    exist yet, so the legs of ``planning._requests`` alone keep it out."""
    from travelbook.knowledge import corrections

    claim = services.record_claim(
        book.trip,
        subject_ref=book.aliases[P01],
        scope_ref=book.aliases[P01],
        predicate="weather",
        value="sunny",
        certainty="observed",
        source_refs=[book.aliases[P01]],
        provenance_value=PROVENANCE,
    )
    standing = book.snapshot()
    assert str(refs.claim_ref(claim)) in {row["id"] for row in standing.source.known_claims}
    corrections.create(
        book.trip,
        action="exclude",
        target_ref=book.aliases[P01],
        idempotency_key=uuid.uuid4(),
        request_hash="a" * 64,
    )
    barred = book.snapshot()
    assert str(refs.claim_ref(claim)) not in {row["id"] for row in barred.source.known_claims}
    asked = a_request_of(
        book.trip,
        subject_ref=book.aliases[P01],
        scope_ref=book.aliases[P01],
        source_refs=[book.aliases[P01]],
    )
    assert asked.status == "candidate"
    ids = {row["id"] for row in book.snapshot().source.available_requests}
    assert str(services.ref_of(asked)) not in ids


def test_a_request_whose_subject_the_exclusion_bars_is_no_available_one(book):
    """The subject leg of the available requests (N1): the person excludes the
    photo first, and the request that names it as its subject stands after the
    command -- the closure took nothing of a request that did not exist yet,
    so it is still a candidate, and the leg alone keeps it out of the input."""
    from travelbook.knowledge import corrections

    corrections.create(
        book.trip,
        action="exclude",
        target_ref=book.aliases[P01],
        idempotency_key=uuid.uuid4(),
        request_hash="a" * 64,
    )
    asked = a_request_of(book.trip, subject_ref=book.aliases[P01], scope_ref=book.aliases[TOPIC])
    assert asked.status == "candidate"
    ids = {row["id"] for row in book.snapshot().source.available_requests}
    assert str(services.ref_of(asked)) not in ids


def test_a_request_whose_scope_the_exclusion_bars_is_no_available_one(book):
    """The scope leg (N1): the person excludes the photo first, and the
    request that names it as its scope stands after the command -- still a
    candidate, the closure took nothing of it --, and the leg alone keeps it
    out of the input."""
    from travelbook.knowledge import corrections

    corrections.create(
        book.trip,
        action="exclude",
        target_ref=book.aliases[P01],
        idempotency_key=uuid.uuid4(),
        request_hash="a" * 64,
    )
    asked = a_request_of(book.trip, subject_ref=book.aliases[P02], scope_ref=book.aliases[P01])
    assert asked.status == "candidate"
    ids = {row["id"] for row in book.snapshot().source.available_requests}
    assert str(services.ref_of(asked)) not in ids


def test_a_request_whose_sources_the_exclusion_bars_is_no_available_one(book):
    """A request's sources are all the evidence it has (F4): a request whose
    ``source_refs`` name the excluded photo is no available one, whatever its
    subject and its scope stand at. The request stands after the command (the
    eighth round, N1): the closure took nothing of it, so the sources leg
    alone keeps it out of the input."""
    from travelbook.knowledge import corrections

    corrections.create(
        book.trip,
        action="exclude",
        target_ref=book.aliases[P01],
        idempotency_key=uuid.uuid4(),
        request_hash="a" * 64,
    )
    asked = a_request_of(
        book.trip,
        subject_ref=book.aliases[P02],
        scope_ref=book.aliases[TOPIC],
        source_refs=[book.aliases[P01]],
    )
    assert asked.status == "candidate"
    ids = {row["id"] for row in book.snapshot().source.available_requests}
    assert str(services.ref_of(asked)) not in ids


def test_a_request_the_closure_took_out_of_the_book_is_no_available_one(book):
    """A request the closure of a command stood ``excluded`` rides to the model
    no more (F1): the catalog's own definition of what can still be chosen is
    the one the input reads, and the receipt of the command names what it took
    (the plans that cite the request are F2's)."""
    from travelbook.knowledge import corrections

    memory = book.remember()
    memory_ref = str(refs.memory_ref(memory))
    asked = a_request_of(book.trip, subject_ref=memory_ref, scope_ref=book.aliases[TOPIC])
    standing = book.snapshot()
    assert str(services.ref_of(asked)) in {row["id"] for row in standing.source.available_requests}
    receipt = corrections.create(
        book.trip,
        action="exclude",
        target_ref=memory.original_answer_refs[0],
        idempotency_key=uuid.uuid4(),
        request_hash="a" * 64,
    )
    barred = book.snapshot()
    assert str(services.ref_of(asked)) not in {
        row["id"] for row in barred.source.available_requests
    }
    assert str(services.ref_of(asked)) in receipt["invalidated"]["requests"]


def test_a_draft_about_a_record_the_person_excluded_is_refused(book):
    """A draft of an option names records the book may still use (L2): the
    claim draft about the excluded photo is refused, and so is the request
    whose payload names it -- and apply stores nothing."""
    from travelbook.knowledge import corrections

    corrections.create(
        book.trip,
        action="exclude",
        target_ref=book.aliases[P01],
        idempotency_key=uuid.uuid4(),
        request_hash="a" * 64,
    )
    before = counts(book.trip)
    response = about_prompt(book)
    response["funnels"][1]["steps"][0]["variants"][0]["options"][0]["claim_drafts"][0][
        "subject_ref"
    ] = book.aliases[P01]
    refused(
        lambda: applied(book, response),
        (f"{FIRST_OPTION}.claim_drafts[0].subject_ref", "ref"),
    )
    assert counts(book.trip) == before
    response = with_draft(
        book,
        {
            "local_id": "held",
            "type": "V12",
            "role": "artifact",
            "subject_ref": book.aliases[P02],
            "scope_ref": book.aliases[P02],
            "description": "Билет",
            "visual_constraints": [],
            "priority": "normal",
            "payload": {"asset_id": book.aliases[P01], "object_ref": None},
        },
    )
    refused(
        lambda: applied(book, response),
        (f"{SPICY_OPTION}.request_drafts[0].payload.asset_id", "ref"),
    )
    assert counts(book.trip) == before


def test_a_text_draft_whose_source_does_not_exist_is_refused_and_nothing_is_stored(book):
    response = with_draft(
        book,
        {
            "local_id": "comment",
            "type": "T05",
            "role": "impression",
            "subject_ref": book.aliases[TOPIC],
            "scope_ref": book.aliases[TOPIC],
            "description": "Личный комментарий",
            "visual_constraints": [],
            "priority": "normal",
            "payload": {"text": "Слишком остро", "source_refs": ["answer:never_given"]},
        },
    )
    before = counts(book.trip)
    refused(
        lambda: applied(book, response),
        (f"{SPICY_OPTION}.request_drafts[0].payload.source_refs[0]", "ref"),
    )
    assert counts(book.trip)[:2] == before[:2]


def test_a_text_draft_citing_an_existing_claim_is_accepted(book):
    """A ``T`` type only with a source that is existing evidence: the text
    repeats the value of the claim it cites (ADR-0015)."""
    claim = services.record_claim(
        book.trip,
        subject_ref=book.aliases[TOPIC],
        scope_ref=book.aliases[TOPIC],
        predicate="spice",
        value="Слишком остро",
        certainty="observed",
        source_refs=[book.aliases[P01]],
        provenance_value=PROVENANCE,
    )
    response = with_draft(
        book,
        {
            "local_id": "comment",
            "type": "T05",
            "role": "impression",
            "subject_ref": book.aliases[TOPIC],
            "scope_ref": book.aliases[TOPIC],
            "description": "Личный комментарий",
            "visual_constraints": [],
            "priority": "normal",
            "payload": {"text": "Слишком остро", "source_refs": [str(refs.claim_ref(claim))]},
        },
    )
    # The claim the trip holds is part of what the model is shown.
    assert str(refs.claim_ref(claim)) == book.snapshot().context["known_claims"][0]["id"]
    assert applied(book, response).reused is False
    # And the plan added no claim of its own.
    assert Claim.objects.filter(trip=book.trip).count() == 1


def test_a_photo_the_trip_no_longer_holds_is_refused_as_a_hero(book):
    """Removed from the trip: the ID still exists, but it is no longer an
    active photo, so it is not among the photos a variant may show."""
    gone = book.aliases[P02]
    found = book.snapshot()
    assert gone in found.assets
    book.world.add("asset", book.corpus.assets[1]["id"], book.trip, active=False)
    assert core.resolve(book.trip.id, Ref.parse(gone), revision=1).verdict is Verdict.INACTIVE
    response = answer([visual("f", book.aliases[TOPIC], [book.aliases[P01], gone])])
    shown = dataclasses.replace(found.shown, assets=found.assets - {gone})
    assert codes(planning.validate(book.trip, 1, response, shown)) == [
        (f"{THE}.steps[2].variants[0].photo_ids[1]", "photo")
    ]


def test_a_made_up_answer_is_no_subject_of_a_claim_draft(book):
    """``no made-up answer IDs``: an answer nobody gave is not a record."""
    response = about_prompt(book)
    response["funnels"][1]["steps"][0]["variants"][0]["options"][0]["claim_drafts"][0][
        "subject_ref"
    ] = "answer:invented"
    refused(
        lambda: applied(book, response),
        (f"{FIRST_OPTION}.claim_drafts[0].subject_ref", "ref"),
    )


def test_a_scope_of_kind_funnel_other_than_the_trip_context_names_nothing(book):
    draft = {
        "local_id": "scoped",
        "type": "V03",
        "role": "detail",
        "subject_ref": book.aliases[TOPIC],
        "scope_ref": "funnel:t0",
        "description": "Иллюстрация",
        "visual_constraints": [],
        "priority": "normal",
        "payload": {
            "subject_ref": book.aliases[TOPIC],
            "reference_asset_ids": [book.aliases[P01]],
            "description": "Иллюстрация",
        },
    }
    refused(
        lambda: applied(book, with_draft(book, draft)),
        (f"{SPICY_OPTION}.request_drafts[0].scope_ref", "ref"),
    )


# --- The records the database refuses ------------------------------------------


def a_plan(trip, **change) -> Plan:
    """A plan row as the service writes one, with ``change`` made to it."""
    values = {
        "trip": trip,
        "revision": trip.revisions.get(number=trip.current_revision),
        "status": ACCEPTED,
        "input_hash": "d" * 64,
        "model_call_ids": [str(uuid.uuid4())],
        "model_id": MODEL,
        "prompt_version": "a" * 64,
        "config_version": "b" * 64,
        "active_order": ["f01"],
        "backlog_order": [],
    }
    return Plan.objects.create(**(values | change))


REFUSED_OUTPUT = {"code": "invalid_output", "message": "Refused.", "problems": []}


def test_the_database_refuses_a_plan_that_is_not_shaped(world, trip):
    a_plan(trip)
    for change in (
        {"status": "done"},
        {"input_hash": "xyz"},
        {"input_hash": ""},
        {"prompt_version": "xyz"},
        {"config_version": "xyz"},
        {"model_id": ""},
        {"active_order": {}},
        {"backlog_order": "f01"},
        {"model_call_ids": {}},
        {"model_call_ids": []},
        {"failure": {"code": "x"}},
        {"failure": []},
        {"status": FAILED},
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            a_plan(trip, **change)

    # A failed attempt is a row of its own: a reason, and no call or input
    # when nothing was sent.
    failed = a_plan(trip, status=FAILED, input_hash="", model_call_ids=[], failure=REFUSED_OUTPUT)
    assert (failed.status, failed.failure) == (FAILED, REFUSED_OUTPUT)


def test_the_database_allows_one_accepted_plan_for_an_input_and_its_versions(world, trip):
    a_plan(trip)
    with pytest.raises(IntegrityError), transaction.atomic():
        a_plan(trip)
    # Another input, other versions, or a failure: rows of their own.
    assert a_plan(trip, input_hash="e" * 64).status == ACCEPTED
    assert a_plan(trip, prompt_version="c" * 64).status == ACCEPTED
    assert a_plan(trip, config_version="c" * 64).status == ACCEPTED
    failed = a_plan(trip, status=FAILED, input_hash="", model_call_ids=[], failure=REFUSED_OUTPUT)
    assert failed.status == FAILED


def test_the_database_refuses_a_funnel_a_stage_or_a_variant_that_is_not_shaped(book):
    plan = applied(book, about_prompt(book)).plan
    trip, revision = book.trip, plan.revision
    funnel = plan.funnels.get(local_id="t0")
    stage = funnel.stages.get(stage=1)

    def a_funnel(**change):
        values = {
            "trip": trip,
            "revision": revision,
            "plan": plan,
            "local_id": "another",
            "scope_kind": "topic",
            "scope_ref": book.aliases[TOPIC],
            "title": "Тема",
            "information_goal": "Цель",
            "position": 7,
        }
        return Funnel.objects.create(**(values | change))

    with pytest.raises(IntegrityError), transaction.atomic():
        a_funnel(local_id="t0")  # the local ID of a funnel is unique in its plan
    for change in (
        {"local_id": "bad id"},
        {"scope_kind": "trip"},
        {"scope_kind": "topic", "scope_ref": "memory:x"},
        {"scope_kind": "memory", "scope_ref": "topic:x"},
        {"scope_kind": "funnel", "scope_ref": "funnel:trip_context"},
        {"scope_ref": "funnel:other"},
        {"title": ""},
        {"information_goal": ""},
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            a_funnel(**change)
    assert a_funnel().position == 7

    def a_stage(**change):
        values = {"trip": trip, "revision": revision, "funnel": funnel, "stage": 5, "question": ""}
        return Stage.objects.create(**(values | change))

    with pytest.raises(IntegrityError), transaction.atomic():
        a_stage(stage=1)  # each stage once in a funnel
    with pytest.raises(IntegrityError), transaction.atomic():
        a_stage(stage=0)

    def a_variant(**change):
        values = {
            "trip": trip,
            "revision": revision,
            "funnel": funnel,
            "stage": stage,
            "position": 9,
            "local_id": "another",
            "guard_option_ids": [],
            "kind": "cue",
            "question": "",
            "options": [],
            "photo_ids": [],
            "photo_context_only": False,
            "next_stage": None,
        }
        return Variant.objects.create(**(values | change))

    with pytest.raises(IntegrityError), transaction.atomic():
        a_variant(local_id="t0_s1")  # the ID of a variant is unique in its funnel
    for change in (
        {"local_id": "bad id"},
        {"kind": "essay"},
        {"guard_option_ids": {}},
        {"options": "none"},
        {"photo_ids": "none"},
        {"next_stage": 1},
        {"next_stage": 5},
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            a_variant(**change)


def test_the_database_refuses_to_change_or_remove_a_plan(book):
    book.remember()
    plan = applied(book, planned(book)).plan
    for statement, given in (
        ("UPDATE knowledge_plan SET status = %s WHERE id = %s", [FAILED, plan.pk]),
        ("DELETE FROM knowledge_plan WHERE id = %s", [plan.pk]),
    ):
        with (
            pytest.raises(DatabaseError, match="evidence"),
            transaction.atomic(),
            connection.cursor() as cursor,
        ):
            cursor.execute(statement, given)
    assert Plan.objects.get(pk=plan.pk).status == ACCEPTED
    with pytest.raises(RuntimeError, match="written once"):
        plan.save()
    with pytest.raises(RuntimeError, match="not removed"):
        plan.delete()


# --- Leaving ------------------------------------------------------------------


def test_plans_leave_only_with_a_trip_that_was_deleted(book):
    book.remember()
    applied(book, planned(book))
    trip = book.trip
    assert counts(trip)[:3] == (1, 0, 3)
    with pytest.raises(DatabaseError, match="evidence"), transaction.atomic():
        Trip.objects.filter(pk=trip.pk).delete()  # the trip still exists
    delete_trip(trip)
    assert counts(trip)[:5] == (0, 0, 0, 0, 0)


def test_a_plan_goes_with_the_plan_it_replaced(book, monkeypatch):
    book.remember()
    old = applied(book, planned(book)).plan
    # The same trip under another prompt of L3: another plan takes its place.
    monkeypatch.setattr(l3, "PROMPT_VERSION", "f" * 64)
    new = applied(book, planned(book)).plan
    assert (new.supersedes, new.supersedes_id) == (old, old.pk)
    assert list(old.superseded_by.all()) == [new]
    assert (counts(book.trip)[0], counts(book.trip)[2]) == (2, 6)

    trip, ids = book.trip, [old.pk, new.pk]
    # The trip is removed: the tombstone first, as the service does; the plan
    # that was replaced goes, and the one that replaced it goes with it.
    Trip.objects.filter(pk=trip.pk).update(active=False, deleted_at=timezone.now())
    Plan.objects.filter(pk=old.pk).delete()
    assert Plan.objects.filter(pk__in=ids).count() == 0
    assert counts(trip)[:5] == (0, 0, 0, 0, 0)


def test_a_plan_is_not_removed_on_its_own_while_the_trip_exists(book):
    book.remember()
    plan = applied(book, planned(book)).plan
    with pytest.raises(DatabaseError, match="evidence"), transaction.atomic():
        Plan.objects.filter(pk=plan.pk).delete()
    assert Plan.objects.get(pk=plan.pk) == plan


# --- The revision -------------------------------------------------------------


def test_a_result_made_for_a_revision_that_moved_is_refused_and_nothing_is_stored(book):
    book.remember()
    response = planned(book)
    move_on(book.trip)
    with pytest.raises(ApiError) as caught:
        applied(book, response, expected_revision=1)
    assert (caught.value.code, caught.value.status) == ("conflict", CONFLICT)
    assert counts(book.trip)[:2] == (0, 0)
    # In the revision in force it is stored, under that revision.
    assert applied(book, response).plan.revision.number == 2


def test_a_result_for_a_trip_that_was_deleted_is_refused(book):
    book.remember()
    response = planned(book)
    delete_trip(book.trip)
    with pytest.raises(ApiError) as caught:
        applied(book, response)
    assert caught.value.status == CONFLICT


# --- The barriers -------------------------------------------------------------


def test_the_plan_waits_for_every_photo_to_be_analysed(book, monkeypatch):
    """No analysis counts under other versions of L1: the barrier of L1 is
    what L3 waits for first."""
    monkeypatch.setattr("travelbook.knowledge.l1.PROMPT_VERSION", "e" * 64)
    trip = book.trip
    for call in (
        lambda: planning.snapshot(trip, grouping.versions_in_force()),
        lambda: planning.barrier(trip, book.versions()),
    ):
        with pytest.raises(analysis.AnalysisBlocked):
            call()
    assert planning.in_force(trip) is None
    assert planning.overview(trip, book.versions())["grouping"] == "blocked"


def test_the_plan_waits_for_the_grouping_of_the_photos_as_they_are_now(book, monkeypatch):
    applied(book, about_prompt(book))
    # L2 got another prompt: no grouping counts under the versions in force.
    monkeypatch.setattr("travelbook.knowledge.l2.PROMPT_VERSION", "f" * 64)
    trip = book.trip
    with pytest.raises(grouping.GroupingBlocked):
        planning.barrier(trip, book.versions())
    assert planning.in_force(trip) is None


def test_the_interview_waits_for_the_plan_of_the_grouping_in_force(book, monkeypatch):
    trip, versions = book.trip, book.versions()
    assert planning.in_force(trip) is None
    with pytest.raises(planning.PlanningBlocked) as caught:
        planning.barrier(trip, versions)
    assert (caught.value.code, caught.value.status, caught.value.details) == (
        "not_planned",
        CONFLICT,
        {"reason": "missing"},
    )
    assert caught.value.retryable is False

    assert applied(book, about_prompt(book)).reused is False
    first = planning.barrier(trip, versions)
    assert planning.in_force(trip) == first
    with pytest.raises(ApiError) as caught:
        planning.in_force(trip, expected_revision=2)
    assert caught.value.status == CONFLICT

    # Another grouping is in force: the plan made for the one before it is
    # out of force, and nothing was changed in its rows.
    regroup(book, monkeypatch)
    with pytest.raises(planning.PlanningBlocked) as caught:
        planning.barrier(trip, versions)
    assert (caught.value.code, caught.value.details) == ("plan_stale", {"reason": "stale"})
    assert planning.in_force(trip) is None
    assert Plan.objects.get(pk=first.pk).status == ACCEPTED


# --- What is in force ---------------------------------------------------------


def test_a_second_plan_takes_the_place_of_the_first_without_a_row_being_changed(book, monkeypatch):
    book.remember()
    first = applied(book, planned(book)).plan
    regroup(book, monkeypatch)
    second = applied(book, about_prompt(book)).plan
    assert second.supersedes == first
    assert planning.in_force(book.trip) == second
    assert planning.latest(book.trip) == second
    assert (first.status, first.active_order) == (ACCEPTED, ["f01"])

    # Under the versions the first was made with, it would be the one in
    # force again for its grouping; for the grouping in force it is not.
    assert (
        planning.find_accepted(
            book.trip,
            input_hash=first.input_hash,
            prompt_version=first.prompt_version,
            config_version=first.config_version,
        )
        == first
    )


def test_the_same_plan_is_applied_once_for_its_grouping_and_its_versions(book):
    book.remember()
    response = planned(book)
    first = applied(book, response).plan
    again = applied(book, response)
    assert (again.reused, again.plan) == (True, first)
    assert counts(book.trip)[:3] == (1, 0, 3)


def test_the_overview_says_what_is_in_force(book):
    trip, versions = book.trip, book.versions()
    none = planning.overview(trip, versions)
    assert (none["state"], none["grouping"], none["plan_id"], none["funnels"]) == (
        "none",
        "ok",
        None,
        0,
    )
    assert (none["budget"]["max_system_steps"], none["budget"]["remaining_steps"]) == (40, 40)
    assert none["failure"] is None

    book.remember()
    plan = applied(book, planned(book)).plan
    current = planning.overview(trip, versions)
    assert (
        current["state"],
        current["plan_id"],
        current["made_in_revision"],
        current["up_to_date"],
        current["funnels"],
        current["active_order"],
        current["backlog_order"],
    ) == ("current", str(plan.id), 1, True, 3, ["f01"], ["m01"])
    assert [scope["local_id"] for scope in current["scopes"]] == ["context", "f01", "m01"]
    assert [scope["scope_kind"] for scope in current["scopes"]] == ["trip", "topic", "memory"]

    # A failure kept after the plan is shown; one kept before it is not.
    planning.record_failure(
        trip,
        model_id=versions.model_id,
        prompt_version=versions.prompt_version,
        config_version=versions.config_version,
        failure={"code": "invalid_output", "message": "Refused.", "problems": []},
    )
    late = planning.overview(trip, versions)
    assert late["failure"] == {"code": "invalid_output", "message": "Refused."}
    assert (late["state"], late["plan_id"]) == ("current", str(plan.id))


def test_two_rows_of_one_moment_are_read_in_the_same_order_twice(world, trip, monkeypatch):
    """Where a read takes the newest row and the store holds two of one
    moment, the id breaks the tie (F9): the newest by ``created_at``, then by
    ``pk`` -- the same row twice, for the plan that was applied last, for the
    failure a page is told of, and for the extraction a page counts. The rows
    are written under one frozen moment, the way the store stamps them."""
    from django.utils import timezone as django_timezone

    from travelbook.knowledge import l4

    written = django_timezone.now()
    monkeypatch.setattr(django_timezone, "now", lambda: written)
    plans = [a_plan(trip, input_hash=f"{index:064x}") for index in range(2)]
    newest_plan = max(plan.pk for plan in plans)
    assert planning.latest(trip).pk == newest_plan
    assert planning.latest(trip).pk == planning.latest(trip).pk

    failures = [
        planning.record_failure(
            trip,
            model_id=MODEL,
            prompt_version="a" * 64,
            config_version="b" * 64,
            failure={"code": f"code_{index}", "message": "Refused.", "problems": []},
        )
        for index in range(2)
    ]
    codes_of = {row.pk: row.failure["code"] for row in failures}
    newest_failure = max(row.pk for row in failures)
    said = planning._why(trip, None)
    assert said == planning._why(trip, None)
    assert said == {"code": codes_of[newest_failure], "message": "Refused."}

    extractions = [
        l4.record_failure(
            trip,
            model_id=MODEL,
            prompt_version="a" * 64,
            config_version="b" * 64,
            failure={"code": f"case_{index}", "message": "The provider did not answer."},
        )
        for index in range(2)
    ]
    named = {row.pk: row.failure["code"] for row in extractions}
    newest_extraction = max(row.pk for row in extractions)
    state = l4.extraction_state(trip)
    assert state["last"]["failure"]["code"] == named[newest_extraction]
    assert state["last"]["extraction_id"] == l4.extraction_state(trip)["last"]["extraction_id"]


def test_a_failure_of_one_moment_with_the_plan_is_shown_by_the_id(book, monkeypatch):
    """The failure the page is told of is newer than the plan applied last by
    the same order the newest-row reads take (F7): the moment first, the id
    breaking the tie of one moment. A failure written under the frozen moment
    of the plan itself, with the greater id, is shown; by the moment alone it
    would be swallowed."""
    from django.utils import timezone as django_timezone

    written = django_timezone.now()
    monkeypatch.setattr(django_timezone, "now", lambda: written)
    plan = a_plan(book.trip, id=uuid.UUID(int=1))
    a_plan(
        book.trip,
        status=FAILED,
        failure=REFUSED_OUTPUT,
        input_hash="e" * 64,
        id=uuid.UUID(int=2),
    )
    assert planning.latest(book.trip) == plan
    said = planning.overview(book.trip, book.versions())["failure"]
    assert said == {"code": REFUSED_OUTPUT["code"], "message": REFUSED_OUTPUT["message"]}
    assert planning._why(book.trip, plan) == said


# --- The input of a call ------------------------------------------------------


def test_the_input_of_a_call_is_data_under_the_keys_the_specification_names(book):
    book.remember()
    trip = book.trip
    context = planning.request_input(trip, grouping.versions_in_force())
    assert list(context) == [
        "language",
        "scope",
        "topics",
        "related_observations",
        "known_claims",
        "selected_heroes",
        "available_requests",
        "allowed_components",
        "budget",
        "constraints",
        "output_schema",
    ]
    assert context["language"] == "ru"
    assert context["scope"] == {"kind": "trip", "ref": "funnel:trip_context"}
    assert [topic["id"] for topic in context["topics"]] == [
        book.aliases[TOPIC],
        book.aliases[STREET],
    ]
    assert [photo["asset_id"] for photo in context["topics"][0]["photos"]] == [
        book.aliases[P01],
        book.aliases[P02],
    ]
    assert context["topics"][0]["photos"][0]["description"].startswith("Снимок 0")
    assert context["topics"][0]["photos"][0]["objects"][0]["label"] == "чашка"
    assert [found["asset_id"] for found in context["related_observations"]] == [
        book.aliases[P01],
        book.aliases[P02],
    ]
    # What the analyses and the grouping asked for already is known.
    assert [asked["type"] for asked in context["available_requests"]] == sorted(
        trip.component_requests.values_list("type", flat=True)
    )
    assert context["selected_heroes"] == [] and context["known_claims"] == []
    # It is data: the same after a round trip through the message.
    assert json.loads(l3.serialize(context)) == context
    assert "current_plan" not in context


def test_the_input_names_the_heroes_chosen_so_far_and_the_budget_that_remains(book):
    trip = book.trip
    found = planning.snapshot(
        trip,
        grouping.versions_in_force(),
        spent_steps=4,
        selected_heroes=[book.aliases[P02]],
    )
    context = found.context
    assert context["selected_heroes"] == [book.aliases[P02]]
    assert (context["budget"]["remaining_steps"], context["budget"]["max_active_funnels"]) == (
        36,
        9,
    )
    assert book.aliases[P02] in found.shown.heroes
    # A hero is an active photo of the trip: nothing else is one. The refusal
    # is the named one (L6) -- a runner does not ask the same input again.
    for hero in ("asset:ghost", MEMORY):
        with pytest.raises(ApiError) as caught:
            planning.snapshot(trip, grouping.versions_in_force(), selected_heroes=[hero])
        assert (caught.value.code, caught.value.status, caught.value.retryable) == (
            "plan_input",
            UNPROCESSABLE,
            False,
        )


def test_a_hero_the_person_excluded_later_is_a_named_refusal(book):
    """A hero the person excluded after it was chosen is no asset of the input
    (L6): the refusal is the named ``plan_input``, not retryable -- what the
    runner answers is FAILED with ``retryable: False``: the interview has no
    path that plans again, it refuses through ``planning.barrier``."""
    from travelbook.knowledge import corrections

    found = planning.snapshot(
        book.trip,
        grouping.versions_in_force(),
        selected_heroes=[book.aliases[P02]],
    )
    assert book.aliases[P02] in found.shown.assets  # the setup: a hero the trip shows
    corrections.create(
        book.trip,
        action="exclude",
        target_ref=book.aliases[P02],
        idempotency_key=uuid.uuid4(),
        request_hash="a" * 64,
    )
    with pytest.raises(ApiError) as caught:
        planning.snapshot(
            book.trip,
            grouping.versions_in_force(),
            selected_heroes=[book.aliases[P02]],
        )
    assert (caught.value.code, caught.value.status, caught.value.retryable) == (
        "plan_input",
        UNPROCESSABLE,
        False,
    )
    assert caught.value.details == {"heroes": [book.aliases[P02]]}


def test_the_refusal_names_the_unknown_heroes_bounded(book):
    """The ``plan_input`` message joins the caller's strings, and it is
    caller-visible (F9): a fixed count of the heroes is named, each cut to a
    fixed length, the rest counted -- the details carry them whole."""
    heroes = [f"asset:{index:03d}" + "x" * 200 for index in range(7)]
    with pytest.raises(ApiError) as caught:
        planning.snapshot(
            book.trip,
            grouping.versions_in_force(),
            selected_heroes=heroes,
        )
    assert (caught.value.code, caught.value.status, caught.value.retryable) == (
        "plan_input",
        UNPROCESSABLE,
        False,
    )
    assert caught.value.details == {"heroes": heroes}
    named = caught.value.message.removeprefix("a hero chosen is an active photo of the trip: ")
    assert named.endswith("; and 2 more")
    listed = named.removesuffix("; and 2 more").split(", ")
    assert len(listed) == planning.HEROES_NAMED
    assert [hero[: planning.HERO_NAMED_MAX_LENGTH] for hero in heroes[: planning.HEROES_NAMED]] == (
        listed
    )
    # A literal ceiling besides the constants (N3): the message is bounded
    # for whoever reads it, whatever the module says of its parts.
    assert len(caught.value.message) <= 500


def test_a_call_about_a_branch_names_its_scope_and_the_plan_it_hangs_on(book):
    book.remember()
    trip = book.trip
    memory = book.aliases[MEMORY]
    context = planning.request_input(
        trip,
        scope=l3.Scope.of("memory", memory),
        current_plan={"active_order": ["f01"]},
    )
    assert context["scope"] == {"kind": "memory", "ref": memory}
    assert context["current_plan"] == {"active_order": ["f01"]}
    call = book.snapshot(scope=l3.Scope.of("memory", memory)).call()
    assert call.selector == f"branch:{memory}"
    assert book.snapshot().call().selector == l3.PLAN
    # A scope is a topic in force or a memory of the trip: anything else is a
    # mistake of the caller.
    for scope in (l3.Scope.of("memory", "memory:ghost"), l3.Scope.of("topic", "topic:food")):
        with pytest.raises(ValueError):
            planning.snapshot(trip, grouping.versions_in_force(), scope=scope)


def test_a_scope_that_is_not_written_for_its_kind_is_no_scope():
    for kind, ref in (
        ("trip", "funnel:other"),
        ("memory", "topic:x"),
        ("topic", "asset:x"),
        ("funnel", "funnel:x"),
    ):
        with pytest.raises(ValueError):
            l3.Scope.of(kind, ref)
    assert l3.Scope.of("topic", "topic:ABC").data() == {"kind": "topic", "ref": "topic:ABC"}


def test_several_topic_funnels_a_memory_funnel_and_the_trip_context_are_stored_exactly(book):
    """One plan with two topic funnels, a memory funnel and the trip context:
    the orders as the model gave them, the trip context in neither, four
    stages in each, and the hero choices among the photos of their own
    topic."""
    memory = book.remember()
    context = book.fixtured("context.json")
    response = answer(
        [
            context["funnels"][0],
            context["funnels"][1],
            visual("street", book.aliases[STREET], [book.aliases[P02]]),
            book.fixtured("pe-09.json")["funnels"][0],
        ],
        active=["f01", "street"],
        backlog=["m01"],
    )
    before = counts(book.trip)

    plan = applied(book, response).plan

    funnels = list(plan.funnels.order_by("position"))
    assert [(funnel.position, funnel.local_id, funnel.scope_kind) for funnel in funnels] == [
        (0, "context", "trip"),
        (1, "f01", "topic"),
        (2, "street", "topic"),
        (3, "m01", "memory"),
    ]
    assert (funnels[2].scope_ref, funnels[3].scope_ref) == (
        book.aliases[STREET],
        str(refs.memory_ref(memory)),
    )
    assert (plan.active_order, plan.backlog_order) == (["f01", "street"], ["m01"])
    for funnel in funnels:
        assert [stage.stage for stage in funnel.stages.order_by("stage")] == [1, 2, 3, 4]
    heroes = [
        Variant.objects.get(funnel=funnel, stage__stage=3).photo_ids for funnel in funnels[1:3]
    ]
    assert heroes == [
        [book.aliases[P01], book.aliases[P02]],
        [book.aliases[P02]],
    ]
    without = Variant.objects.get(funnel=funnels[3], stage__stage=3)
    assert (without.kind, without.photo_ids, without.question) == ("not_applicable", [], "")
    assert counts(book.trip)[:5] == (1, 0, 4, 16, 16)
    assert counts(book.trip)[5:] == before[5:]
