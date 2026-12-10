"""The plan as it is written (``interview.planning``): what is stored when an
answer is accepted and that nothing of it is evidence; what is checked against
the trip that the output alone cannot show; the records the database refuses;
the barriers; what is in force; and that a plan leaves only with its trip, or
with the plan it replaced.

The photos, their analyses, the groupings and the outputs are synthetic
(``tests.l3``). The gateway of PR-06/07 does not exist on this lane and
``tests.l2`` stands in for it; the assets service of PR-04 exists, and
``tests.l1`` stands in for the one function of it a planner reads
(``trips.services.assets_ready``). No model is called.
"""

import dataclasses
import json
import uuid

import pytest
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from tests.l1 import Photos, codes, delete_trip
from tests.l2 import Model, cover, runs_the_handler
from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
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
from tests.l3 import (
    run as run_l3,
)
from travelbook.core import refs as core
from travelbook.core.errors import CONFLICT, UNPROCESSABLE, ApiError
from travelbook.core.refs import Ref, Verdict
from travelbook.interview import l3, planning
from travelbook.interview.models import Funnel, Plan, QuestionVariant, Stage
from travelbook.knowledge import analysis, grouping, refs, services
from travelbook.knowledge.models import Claim, Memory
from travelbook.trips import models as trips_models
from travelbook.trips import services as trips_services
from travelbook.trips.models import Trip

# The fixtures of these tests pay the stand-in calls of L2 through the real
# job's path, and the handler refuses a paid call inside a transaction: the
# tests run outside one, as the tests of L1 and L2 do.
pytestmark = [pytest.mark.django_db, runs_the_handler]

ACCEPTED, FAILED = "accepted", "failed"
# The bounds of the readers on the hot path (``in_force``, ``barrier``): the
# trip, its revision, the grouping's snapshot and topics with their
# memberships, the plan, its funnels with the stages and the variants, the
# limits and the memories it stands on.
IN_FORCE_QUERIES = 33
BARRIER_QUERIES = 40


def reads_of(captured) -> int:
    """The statements the readers issue: the SELECTs alone, without the
    ``BEGIN``, ``COMMIT``, ``SAVEPOINT`` and ``RELEASE`` entries the database
    logs around the handlers' own transactions -- the tests of the handler
    run outside a transaction, and the count the bounds pin is the count of
    the reads, not of the transaction control around them."""
    return sum(
        1
        for query in captured.captured_queries
        if not query["sql"].startswith(("BEGIN", "COMMIT", "SAVEPOINT", "RELEASE"))
    )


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
    pictogram = QuestionVariant.objects.get(funnel=funnels[1], local_id="s2").options[0]
    assert pictogram["request_drafts"][0]["payload"]["claim_ref"] == "claim:option0"
    assert pictogram["claim_drafts"][0]["value"] == "some_dishes_too_spicy"
    # Nothing of a plan is evidence: no claim, no memory, no evidence row and
    # no request was written.
    assert after[5:] == before[5:]
    assert not Claim.objects.filter(trip=trip).exists()


def shouted(reference: str) -> str:
    """The same reference in the other accepted spelling: upper-case, no
    hyphens. ``core.refs.Ref.parse`` reads it as the one canonical one."""
    kind, _, ident = reference.partition(":")
    return f"{kind}:{ident.replace('-', '').upper()}"


def test_what_is_stored_is_canonical_whatever_the_spelling_of_the_answer(book):
    """The answer was matched on the references it named, read through
    ``Ref.parse``; what is stored is those references, not the spelling the
    model happened to write -- the scope of a funnel, the photos of a stage,
    and the references inside the drafts of an option, which PR-11 reads as
    they are kept here. The topic is a record with a UUID id, so its
    reference has the two spellings; the photos of the synthetic trip are
    named by readable ids, for which ``Ref.parse`` is the identity -- the
    stored photo IDs are the same one mapping."""
    response = about_prompt(book)
    response["funnels"][1]["scope_ref"] = shouted(book.aliases[TOPIC])
    response["funnels"][1]["steps"][2]["variants"][0]["photo_ids"] = [book.aliases[P01]]
    draft = response["funnels"][1]["steps"][0]["variants"][0]["options"][0]["claim_drafts"][0]
    draft["scope_ref"] = shouted(book.aliases[TOPIC])

    plan = applied(book, response).plan

    funnel = plan.funnels.get(local_id="t0")
    assert shouted(book.aliases[TOPIC]) != book.aliases[TOPIC]  # another spelling came in
    assert funnel.scope_ref == book.aliases[TOPIC]
    assert funnel.stages.get(stage=3).variants.get().photo_ids == [book.aliases[P01]]
    kept = funnel.stages.get(stage=1).variants.get().options[0]
    assert kept["claim_drafts"][0]["scope_ref"] == book.aliases[TOPIC]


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


def test_a_standing_plan_moves_the_trip_on_the_reuse_paths_too(book):
    """A trip that re-enters planning_interview with a standing plan -- the
    photos removed and added again, so L1, L2 and L3 are all reused -- is
    moved to the interview by both reuse paths: the writer's and the job's.
    Without it the trip waits in planning_interview for a plan it already
    has."""
    trip = book.trip
    first = applied(book, about_prompt(book))
    assert first.reused is False

    # The writer's reuse path: the same input delivered again.
    Trip.objects.filter(pk=trip.pk).update(phase=trips_models.Phase.PLANNING_INTERVIEW)
    again = applied(book, about_prompt(book))
    assert (again.reused, again.plan) == (True, first.plan)
    trip.refresh_from_db()
    assert trip.phase == trips_models.Phase.INTERVIEWING

    # The job's reuse path: the handler finds the plan before any call.
    Trip.objects.filter(pk=trip.pk).update(phase=trips_models.Phase.PLANNING_INTERVIEW)
    result = run_l3(trip, Model(about))
    assert result["reused"] is True
    trip.refresh_from_db()
    assert trip.phase == trips_models.Phase.INTERVIEWING


def test_the_reuse_after_a_collision_moves_the_trip_too(book, monkeypatch):
    """The database's own refusal is a reuse path too: another writer wrote
    the accepted plan of the identity between this run's read and its insert,
    the insert collides with it, and the run keeps what the other wrote --
    the trip leaves planning_interview on this path as on every other."""
    trip = book.trip
    versions = book.versions()
    Trip.objects.filter(pk=trip.pk).update(phase=trips_models.Phase.PLANNING_INTERVIEW)
    # The other writer's plan: accepted for the identity in force, committed
    # while this run was on its way.
    found = planning.snapshot(trip, grouping.versions_in_force())
    other = Plan.objects.create(
        trip=trip,
        revision=trips_services.revision_in_force(trip),
        status=ACCEPTED,
        input_hash=found.input_hash(),
        model_call_ids=[str(uuid.uuid4())],
        model_id=versions.model_id,
        prompt_version=versions.prompt_version,
        config_version=versions.config_version,
    )
    original = planning.find_accepted
    first_read = True

    def blind_read(t, **again):
        # The first read ran before the other writer committed and saw
        # nothing; the second -- under the database's refusal -- sees the row.
        nonlocal first_read
        if first_read:
            first_read = False
            return None
        return original(t, **again)

    monkeypatch.setattr(planning, "find_accepted", blind_read)

    result = applied(book, about_prompt(book))

    assert (result.reused, result.plan) == (True, other)
    trip.refresh_from_db()
    assert trip.phase == trips_models.Phase.INTERVIEWING  # completed as a new plan is
    assert Plan.objects.filter(trip=trip, status=ACCEPTED).count() == 1
    assert counts(trip)[:2] == (1, 0)


def test_a_plan_stale_for_a_memory_gone_is_replaced_not_reused(book):
    """A plan that went out of force because the memory it stands on was
    corrected is replaced, never reused: the next delivery of the same
    input -- standing on the corrected memory -- writes a replacement that
    names the plan it replaced, and the barrier passes for the
    replacement."""
    trip = book.trip
    memory = book.remember("m01")
    first = applied(book, planned(book)).plan
    assert planning.in_force(trip) == first
    # The memory is corrected: the old one leaves, the corrected one arrives.
    Memory.objects.filter(pk=memory.pk).update(active=False)
    corrected = book.remember("m02")
    corrected_ref = str(refs.memory_ref(corrected))
    assert planning.in_force(trip) is None

    response = planned(book)
    funnel = next(item for item in response["funnels"] if item["scope_kind"] == "memory")
    funnel["scope_ref"] = corrected_ref
    for step in funnel["steps"]:
        for variant in step["variants"]:
            for option in variant["options"]:
                for draft in [*option["claim_drafts"], *option["request_drafts"]]:
                    for member in ("subject_ref", "scope_ref"):
                        if draft.get(member) == book.aliases["memory:m01"]:
                            draft[member] = corrected_ref

    again = applied(book, response)

    assert again.reused is False
    assert (again.plan.replacement, again.plan.supersedes_id) == (1, first.pk)
    assert planning.barrier(trip, book.versions()) == again.plan


def test_a_claim_draft_is_refused_when_its_subject_lies_outside_the_funnel(book):
    """One rule judges the subject of a claim draft on both sides: the
    validation of a plan (here) and the storing of a chosen answer (the
    session of PR-11) call the same ``planning.subject_in_scope``. The
    funnel's own topic, a member photo of it and a memory that stands on it
    are inside; the reserved trip scope and a topic or a memory the funnel
    is not about are outside."""
    trip = book.trip
    response = about_prompt(book)
    draft = response["funnels"][1]["steps"][0]["variants"][0]["options"][0]["claim_drafts"][0]
    book.remember("m01")  # a memory that stands on this topic
    about_street = book.remember("m02")  # a memory that stands on the other topic
    Memory.objects.filter(pk=about_street.pk).update(topic_refs=[book.aliases[STREET]])
    shown = book.snapshot().shown
    where = f"{TOPIC_FUNNEL}.steps[0].variants[0].options[0].claim_drafts[0].subject_ref"

    # The funnel's own topic, a member photo of it, and a memory about it
    # are inside.
    assert planning.validate(trip, 1, response, shown) == []
    draft["subject_ref"] = book.aliases[P01]
    assert planning.validate(trip, 1, response, shown) == []
    draft["subject_ref"] = book.aliases["memory:m01"]
    assert planning.validate(trip, 1, response, shown) == []

    # The reserved trip scope, another topic, and a memory about the other
    # topic: outside.
    for outside in ("funnel:trip_context", book.aliases[STREET], book.aliases["memory:m02"]):
        draft["subject_ref"] = outside
        found = codes(planning.validate(trip, 1, response, shown))
        assert (where, "scope") in found, (outside, found)


def test_a_claim_draft_of_a_memory_funnel_names_what_the_memory_stands_on(book):
    """The memory itself, the photos it stands on -- its event photos and
    the member photos of its topics -- and the observations on them are
    inside; a photo of no topic of the trip and another memory are
    outside."""
    trip = book.trip
    memory = book.remember("m01")
    # The memory stands on its event photo and on the food topic: its event
    # photo, the member photos of the topic, and the objects and the
    # observations on those photos are inside with it.
    Memory.objects.filter(pk=memory.pk).update(
        event_asset_ids=[book.aliases[P01]], topic_refs=[book.aliases[TOPIC]]
    )
    book.remember("m02")  # another memory: outside this funnel
    response = planned(book)
    funnel = response["funnels"][2]
    draft = funnel["steps"][0]["variants"][0]["options"][0]["claim_drafts"][0]
    shown = book.snapshot().shown
    where = "$.funnels[2].steps[0].variants[0].options[0].claim_drafts[0].subject_ref"
    object_ref = book.corpus.objects_of(trip)[book.aliases[P02]]
    observation_ref = book.corpus.observations_of(trip)[book.aliases[P02]]

    # The memory itself, its event photo, a member photo of its topic, an
    # object and an observation on such a photo, and the topic itself: all
    # inside. The scope follows the same rule.
    assert planning.validate(trip, 1, response, shown) == []
    for inside in (
        book.aliases[P01],
        book.aliases[P02],
        object_ref,
        observation_ref,
        book.aliases[TOPIC],
    ):
        draft["subject_ref"] = inside
        assert planning.validate(trip, 1, response, shown) == [], inside
    draft["scope_ref"] = book.aliases[TOPIC]
    assert planning.validate(trip, 1, response, shown) == []

    # The memory no longer stands on the topic: the topic it stood on is
    # outside now, and so is the scope of another topic.
    Memory.objects.filter(pk=memory.pk).update(topic_refs=[])
    assert (where, "scope") in codes(planning.validate(trip, 1, response, shown))
    draft["scope_ref"] = book.aliases[STREET]
    assert (
        "$.funnels[2].steps[0].variants[0].options[0].claim_drafts[0].scope_ref",
        "scope",
    ) in codes(planning.validate(trip, 1, response, shown))

    # Another memory: outside.
    draft["subject_ref"] = book.aliases["memory:m02"]
    assert (where, "scope") in codes(planning.validate(trip, 1, response, shown))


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
        return QuestionVariant.objects.create(**(values | change))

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
        ("UPDATE interview_plan SET status = %s WHERE id = %s", [FAILED, plan.pk]),
        ("DELETE FROM interview_plan WHERE id = %s", [plan.pk]),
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


def test_the_written_once_proof_of_the_plan_tables_covers_every_path(book):
    """The written-once rule of the four tables of a plan is proven on every
    path the query sets and the trigger name: an instance change and delete,
    the query set's ``update`` and ``bulk_update``, a query-set delete, and
    an upsert -- which is an update once the row is there."""
    plan = applied(book, about_prompt(book)).plan  # the rows the proof walks
    trip = book.trip
    assert plan.status == ACCEPTED
    for model, column in (
        (Plan, "input_hash"),
        (Funnel, "title"),
        (Stage, "question"),
        (QuestionVariant, "question"),
    ):
        rows = model.objects.filter(trip=trip)
        assert rows.exists()
        with pytest.raises(RuntimeError, match="written once"), transaction.atomic():
            rows.update(**{column: "x"})
        with pytest.raises(RuntimeError, match="written once"), transaction.atomic():
            rows.bulk_update([rows.first()], [column])
        # The upsert: an insert that conflicts does an UPDATE, and the
        # trigger refuses it as any other.
        if model is Funnel:
            unique, updates = ["plan", "local_id"], ["title"]
        elif model is Stage:
            unique, updates = ["funnel", "stage"], ["question"]
        elif model is QuestionVariant:
            unique, updates = ["funnel", "local_id"], ["question"]
        else:
            # The primary key is the one unique index of a Plan row that is
            # not conditional (the accepted-plan constraint is partial).
            unique, updates = ["id"], ["status"]
        with (
            pytest.raises((RuntimeError, DatabaseError), match=r"written once|evidence"),
            transaction.atomic(),
        ):
            model.objects.bulk_create(
                [rows.first()], update_conflicts=True, unique_fields=unique, update_fields=updates
            )
        with (
            pytest.raises(DatabaseError, match="evidence"),
            transaction.atomic(),
            connection.cursor() as cursor,
        ):
            cursor.execute(f"DELETE FROM {model._meta.db_table} WHERE trip_id = %s", [trip.pk])


def test_the_database_refuses_to_change_or_remove_a_funnel_a_stage_or_a_variant(book):
    """The trigger of migration 0002 of the interview repeats what the model refuses, for
    every path: no UPDATE of a stored funnel, stage or variant, and no
    DELETE while the trip of the row stands."""
    plan = applied(book, about_prompt(book)).plan
    funnel = plan.funnels.get(local_id="t0")
    stage = funnel.stages.get(stage=1)
    variant = stage.variants.get()
    for table, column, pk in (
        ("interview_funnel", "title", funnel.pk),
        ("interview_stage", "question", stage.pk),
        ("interview_questionvariant", "question", variant.pk),
    ):
        for statement, given in (
            (f"UPDATE {table} SET {column} = %s WHERE id = %s", ["x", pk]),
            (f"DELETE FROM {table} WHERE id = %s", [pk]),
        ):
            with (
                pytest.raises(DatabaseError, match="evidence"),
                transaction.atomic(),
                connection.cursor() as cursor,
            ):
                cursor.execute(statement, given)
    assert Funnel.objects.get(pk=funnel.pk).title == funnel.title
    assert QuestionVariant.objects.get(pk=variant.pk).question == variant.question


def test_a_funnel_a_stage_and_a_variant_are_written_once_in_the_model(book):
    plan = applied(book, about_prompt(book)).plan
    funnel = plan.funnels.get(local_id="t0")
    stage = funnel.stages.get(stage=1)
    variant = stage.variants.get()
    for row in (funnel, stage, variant):
        with pytest.raises(RuntimeError, match="written once"):
            row.save()
        with pytest.raises(RuntimeError, match="not removed"):
            row.delete()


# --- The phase of the trip ----------------------------------------------------


def test_a_plan_over_the_cap_of_the_revision_in_force_is_out_of_force(book):
    """A plan made under a richer revision -- eight active funnels -- is out
    of force when the revision the trip moves into keeps a lower cap: the
    interview starts only from a plan that fits the budget its revision
    keeps (ADR-0039). The rows stay as they were."""
    trip, versions = book.trip, book.versions()
    response = answer(
        [visual(f"f{number}", book.aliases[TOPIC], [book.aliases[P01]]) for number in range(8)],
        active=[f"f{number}" for number in range(8)],
    )
    plan = applied(book, response).plan
    assert planning.in_force(trip) == plan  # revision 1 admits the eight

    with override_settings(MAX_INITIAL_FUNNELS=3):
        assert move_on(trip) == 2  # revision 2 keeps three
    assert planning.in_force(trip) is None
    with pytest.raises(planning.PlanningBlocked) as caught:
        planning.barrier(trip, versions)
    assert caught.value.details == {"reason": "stale", "cause": "cap"}
    assert "budget" in caught.value.message
    assert planning.overview(trip, versions)["state"] == "stale"
    assert Plan.objects.get(pk=plan.pk).status == ACCEPTED
    # In the revision that admits them, the eight are in force again.
    with override_settings(MAX_INITIAL_FUNNELS=8):
        assert move_on(trip) == 3
    assert planning.in_force(trip) == plan


def test_only_the_trip_contexts_four_steps_take_a_plan_out_of_force(book):
    """The cap counts the trip context the way the write counted it: nine
    active funnels plus the context -- forty steps, the nine admitted by a
    cap of nine -- stand while the revision keeps forty steps, and go out of
    force when it keeps thirty-six: the nine funnels of thirty-six steps
    still fit, so only the context's four take the plan out of force
    (``cap``)."""
    trip, versions = book.trip, book.versions()
    context = book.fixtured("context.json")["funnels"][0]
    response = answer(
        [
            context,
            *(
                visual(f"f{number}", book.aliases[TOPIC], [book.aliases[P01]])
                for number in range(1, 10)
            ),
        ],
        active=[f"f{number}" for number in range(1, 10)],
        backlog=[],
    )

    with override_settings(MAX_SYSTEM_STEPS=40, MAX_INITIAL_FUNNELS=9):
        assert move_on(trip) == 2  # written under forty steps and a cap that admits the nine
        plan = applied(book, response).plan
        assert planning.in_force(trip) == plan

    with override_settings(MAX_SYSTEM_STEPS=36, MAX_INITIAL_FUNNELS=9):
        assert move_on(trip) == 3  # the funnels alone still fit; the context tips it over

    assert planning.in_force(trip) is None
    with pytest.raises(planning.PlanningBlocked) as caught:
        planning.barrier(trip, versions)
    assert caught.value.details == {"reason": "stale", "cause": "cap"}
    assert Plan.objects.get(pk=plan.pk).status == ACCEPTED  # the rows stay as they were written


def test_the_persisted_plan_moves_the_trip_into_the_interview(book):
    """``planning.complete`` is the authority of the phase move (the
    architecture review, section 4): the trip that was waiting for its plan
    is in the interview once the plan stands, inside the transaction that
    wrote it. A trip that is not waiting for its plan -- the interview has
    begun, or a replan is written while a person answers -- stays where it
    is: no phase moves twice."""
    trip = book.trip
    Trip.objects.filter(pk=trip.pk).update(phase=trips_models.Phase.PLANNING_INTERVIEW)

    applied(book, about_prompt(book))

    trip.refresh_from_db()
    assert trip.phase == trips_models.Phase.INTERVIEWING
    planning.complete(trip)  # the interview has begun: no move, no error
    trip.refresh_from_db()
    assert trip.phase == trips_models.Phase.INTERVIEWING


def test_the_move_is_the_planning_service_alone(book):
    trip = book.trip
    Trip.objects.filter(pk=trip.pk).update(phase=trips_models.Phase.PLANNING_INTERVIEW)
    planning.complete(trip)
    trip.refresh_from_db()
    assert trip.phase == trips_models.Phase.INTERVIEWING
    # The table has the one move of the planning service: nothing repeats it,
    # and no other service makes it.
    with pytest.raises(RuntimeError), transaction.atomic():
        trips_services.move_phase(trip, "planning", trips_models.Phase.INTERVIEWING)
    trip.refresh_from_db()
    assert trip.phase == trips_models.Phase.INTERVIEWING
    with pytest.raises(RuntimeError), transaction.atomic():
        trips_services.move_phase(trip, "remove_asset", trips_models.Phase.INTERVIEWING)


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
    assert (caught.value.code, caught.value.details) == (
        "plan_stale",
        {"reason": "stale", "cause": "grouping"},
    )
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


def test_a_delivery_whose_answer_is_refused_keeps_the_plan_that_stands(book):
    """A redelivered job comes back to a trip that has its plan already: the
    plan is found under the lock before the answer is read, so a refused
    answer raises nothing and leaves no failure over the plan in force."""
    book.remember()
    good = applied(book, planned(book))
    before = counts(book.trip)
    late = planned(book)
    late["funnels"][1]["steps"][2]["variants"][0]["next_stage"] = 2  # refused, had it been read

    again = applied(book, late)

    assert (again.reused, again.plan) == (True, good.plan)
    assert counts(book.trip) == before
    assert Plan.objects.filter(trip=book.trip, status=FAILED).exists() is False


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


def test_a_memory_the_plan_does_not_stand_on_leaves_it_in_force(book):
    """The interview records memories at its own boundaries while the plan
    stands -- that is by design (spec/01) -- and a plan is not replanned
    after every boundary. A memory the plan does not stand on, arriving or
    leaving, leaves it in force: this plan names no memory at all."""
    trip = book.trip
    plain = applied(book, about_prompt(book)).plan
    memory = book.remember("m01")
    assert planning.in_force(trip) == plain
    Memory.objects.filter(pk=memory.pk).update(active=False)
    assert planning.in_force(trip) == plain
    assert planning.barrier(trip, book.versions()) == plain


def test_a_memory_the_plan_stands_on_takes_it_out_of_force_when_it_is_gone(book):
    """A funnel scoped to a memory, or a draft that names one, stands the
    plan on it: when that memory is gone or was corrected, the plan is out
    of force and the interview waits for a new one -- instead of asking
    about a memory that is not there. A memory the plan does not stand on
    does not, and the rows stay as they were."""
    trip = book.trip
    memory = book.remember("m01")
    plan = applied(book, planned(book)).plan
    assert planning.in_force(trip) == plan
    # Another memory arrives at a boundary: the plan stands.
    book.remember("m02")
    assert planning.in_force(trip) == plan

    Memory.objects.filter(pk=memory.pk).update(active=False)

    assert planning.in_force(trip) is None
    with pytest.raises(planning.PlanningBlocked) as caught:
        planning.barrier(trip, book.versions())
    assert caught.value.details == {"reason": "stale", "cause": "memory"}
    # Nothing was deleted: the plan stands as a record of what was planned.
    assert Plan.objects.get(pk=plan.pk).status == ACCEPTED


def test_the_barrier_and_the_overview_read_the_revision_the_trip_is_in_now(book):
    """A caller may hold an instance of the trip from before a revision
    moved: the revision is read from the database first, so the budget the
    overview reports and the input the barrier takes are the ones of the
    revision the trip is in now."""
    trip, versions = book.trip, book.versions()
    plan = applied(book, about_prompt(book)).plan
    stale = Trip.objects.get(pk=trip.pk)
    with override_settings(MAX_SYSTEM_STEPS=60, MAX_INITIAL_FUNNELS=12):
        assert move_on(trip) == 2
    assert stale.current_revision == 1

    found = planning.overview(stale, versions)
    assert found["revision"] == 2
    # The revision of now keeps sixty steps, not the forty the stale
    # instance would have read.
    assert found["budget"]["max_system_steps"] == 60
    assert (found["state"], found["plan_id"]) == ("current", str(plan.id))
    assert planning.barrier(stale, versions) == plan
    assert stale.current_revision == 2


def test_the_readers_of_a_plan_are_bounded_in_queries(book):
    """``in_force`` and ``barrier`` read the trip, the grouping in force, the
    plan and its funnels with their stages and variants in a bounded number
    of queries: the interview barrier sits on the hot path. The measured
    counts are printed, as the sizes of the scale tests are."""
    trip = book.trip
    book.remember("m01")  # the memory funnel of the planned example stands on it
    plan = applied(book, planned(book)).plan
    versions = book.versions()
    with CaptureQueriesContext(connection) as captured:
        assert planning.in_force(trip) == plan
    in_force = reads_of(captured)
    assert in_force <= IN_FORCE_QUERIES, in_force
    with CaptureQueriesContext(connection) as captured:
        assert planning.barrier(trip, versions) == plan
    barrier = reads_of(captured)
    assert barrier <= BARRIER_QUERIES, barrier
    print(f"L3 READERS OF A PLAN: in_force {in_force} queries, barrier {barrier} queries")


def test_the_orders_of_a_plan_are_read_as_the_rows_they_name(book):
    """The seam the interview (PR-11) reads: each local ID of the two orders
    is the funnel of the plan it names, in the order of the order; the trip
    context is in neither."""
    book.remember()
    plan = applied(book, planned(book)).plan

    held = planning.funnels_of(plan)

    assert [funnel.local_id for funnel in held["active"]] == ["f01"]
    assert [funnel.local_id for funnel in held["backlog"]] == ["m01"]
    assert [funnel.scope_kind for funnel in held["active"] + held["backlog"]] == [
        "topic",
        "memory",
    ]
    assert all(funnel.plan == plan for funnel in held["active"] + held["backlog"])


def test_an_order_that_names_no_funnel_of_the_plan_is_refused_not_skipped(book):
    """A plan of the service never does this; a row written any other way
    is a broken plan, and the reader refuses instead of skipping a funnel."""
    plan = a_plan(book.trip, active_order=["ghost"])

    with pytest.raises(ValueError, match="ghost"):
        planning.funnels_of(plan)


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
        8,
    )
    # The count the steps admit (9) is capped by the plan's own limit (8).
    assert context["budget"]["max_initial_funnels"] == 8
    assert book.aliases[P02] in found.shown.heroes
    # A hero is an active photo of the trip: nothing else is one.
    with pytest.raises(ValueError, match="active photo"):
        planning.snapshot(trip, grouping.versions_in_force(), selected_heroes=["asset:ghost"])
    with pytest.raises(ValueError, match="active photo"):
        planning.snapshot(trip, grouping.versions_in_force(), selected_heroes=[MEMORY])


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
        QuestionVariant.objects.get(funnel=funnel, stage__stage=3).photo_ids
        for funnel in funnels[1:3]
    ]
    assert heroes == [
        [book.aliases[P01], book.aliases[P02]],
        [book.aliases[P02]],
    ]
    without = QuestionVariant.objects.get(funnel=funnels[3], stage__stage=3)
    assert (without.kind, without.photo_ids, without.question) == ("not_applicable", [], "")
    assert counts(book.trip)[:5] == (1, 0, 4, 16, 16)
    assert counts(book.trip)[5:] == before[5:]
