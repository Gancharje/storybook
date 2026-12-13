"""What is known about a trip: the records, their evidence, and what refuses
them.

The services are where the rules of the data hold, so they are where the rules
are tested -- against the handoff's synthetic example: the two analyses of L1,
the extraction of L4, a reference of another trip, a result made for an earlier
revision, a quote that is not exact. The evidence table is written once: the
model says so, and the database says so again when a service is bypassed.

``apply_l1`` and ``apply_l4`` do here what the pipelines of PR-08 and PR-13
will do: they are not the pipelines. The photos, answers and topics of the
example exist through resolvers a test registers; a record with a model is
made for real.
"""

import contextlib
import hashlib
import uuid

import psycopg
import pytest
from django.contrib.auth import get_user_model
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.utils import timezone

from tests import handoff
from travelbook.catalog import lifecycle
from travelbook.catalog import services as catalog
from travelbook.catalog.models import (
    Component,
    ComponentRequest,
    Origin,
    RequestStatus,
    ReviewStatus,
)
from travelbook.catalog.refs import component_ref
from travelbook.contracts.checks import envelope_problems
from travelbook.core import refs
from travelbook.core.errors import ApiError
from travelbook.core.refs import DuplicateLocalId, LocalIds, Ref, Verdict
from travelbook.knowledge import models as knowledge
from travelbook.knowledge import refs as knowledge_refs
from travelbook.knowledge import services
from travelbook.knowledge.models import (
    Claim,
    Evidence,
    Memory,
    ObjectCandidate,
    Observation,
    Relation,
)
from travelbook.trips import services as trips_services
from travelbook.trips.models import Revision, Trip

pytestmark = pytest.mark.django_db

A05 = "Продавец предложил самому приготовить блинчик."
L1 = {"producer": "L1"}
L4 = {"producer": "L4"}
PHRASE = "a passphrase chosen for a test account"


def refused(function, *args, **kwargs) -> list[dict]:
    """The problems of the 422 the function raises."""
    with pytest.raises(ApiError) as caught:
        function(*args, **kwargs)
    error = caught.value
    assert (error.code, error.status) == ("invalid_contract", 422), error.payload()
    return error.details["problems"]


def codes(problems) -> list[tuple[str, str]]:
    return [(problem["path"], problem["code"]) for problem in problems]


def item_of(component_type="V01", role="hero", payload=None, **changes) -> dict:
    """A request item on the wire, complete; anything may be changed."""
    item = {
        "local_id": "r",
        "type": component_type,
        "role": role,
        "subject_ref": "asset:p01",
        "scope_ref": "asset:p01",
        "source_refs": ["asset:p01"],
        "description": "A photo of the example.",
        "visual_constraints": [],
        "priority": "normal",
        "payload": {"asset_id": "asset:p01"} if payload is None else payload,
    }
    return item | changes


def next_revision(trip) -> int:
    """Move a trip to its next revision, as the services of PR-05 will."""
    with transaction.atomic():
        number = trip.current_revision + 1
        Revision.objects.create(trip=trip, number=number, reason=Revision.Reason.CREATED, limits={})
        Trip.objects.filter(pk=trip.pk).update(current_revision=number)
    return trips_services.revision_in_force(trip).number


def count_records(trip) -> tuple:
    return (
        trip.observation_set.count(),
        trip.objectcandidate_set.count(),
        trip.claim_set.count(),
        trip.memory_set.count(),
        trip.component_requests.count(),
        Evidence.objects.filter(trip=trip).count(),
    )


def reference_of(record) -> str:
    for model, kind in (
        (Observation, "observation"),
        (ObjectCandidate, "object"),
        (Claim, "claim"),
        (Memory, "memory"),
        (ComponentRequest, "request"),
        (Component, "component"),
    ):
        if isinstance(record, model):
            return f"{kind}:{record.id}"
    raise TypeError(type(record))


def apply_l1(world, trip, name) -> LocalIds:
    """What the pipeline of L1 does with one analysis of the example."""
    response = handoff.example(name)
    assert envelope_problems("l1", response) == []
    local = LocalIds()
    photo = response["asset_id"]
    for item in response["observations"]:
        record = services.record_observation(
            trip,
            asset_ref=photo,
            text=item["text"],
            certainty=item["certainty"],
            provenance_value=L1,
        )
        local.declare("observation", item["local_id"], knowledge_refs.observation_ref(record))
    for item in response["objects"]:
        record = services.record_object(
            trip,
            asset_ref=photo,
            label=item["label"],
            bbox=item["bbox_xyxy"],
            attributes=item["attributes"],
            certainty=item["certainty"],
            provenance_value=L1,
        )
        local.declare("object", item["local_id"], knowledge_refs.object_ref(record))
    for index, item in enumerate(response["requests"]):
        record = services.create_request(
            trip,
            item,
            producer="L1",
            local=local,
            original_text=world.original_text,
            path=f"$.requests[{index}]",
        )
        local.declare("request", item["local_id"], services.ref_of(record))
    return local


def apply_l4(world, trip, aliases) -> tuple[Claim, Memory, ComponentRequest]:
    """What L4 does with the example: a memory, the claim scoped to it, and
    the request for a scene of it. The readable ids of records the analyses
    made are replaced by the canonical ones first."""
    response = handoff.substitute(handoff.example("l4"), aliases)
    assert envelope_problems("l4", response) == []
    local = LocalIds()
    memory_item, claim_item, scene = (
        response["memories"][0],
        response["claims"][0],
        response["requests"][0],
    )
    memory = services.record_memory(
        trip,
        summary=memory_item["summary"],
        answer_refs=memory_item["original_answer_refs"],
        claims=[],
        topic_refs=memory_item["topic_refs"],
        event_asset_ids=memory_item["event_asset_ids"],
        context_asset_ids=memory_item["context_asset_ids"],
        visual_constraints=memory_item["visual_constraints"],
        priority=memory_item["priority"],
        provenance_value=L4,
        original_text=world.original_text,
    )
    local.declare("memory", memory_item["local_id"], knowledge_refs.memory_ref(memory))
    claim = services.record_claim(
        trip,
        subject_ref=claim_item["subject_ref"],
        scope_ref=str(knowledge_refs.memory_ref(memory)),
        predicate=claim_item["predicate"],
        value=claim_item["value"],
        certainty=claim_item["certainty"],
        source_refs=claim_item["source_refs"],
        excerpt=claim_item["exact_excerpt"],
        provenance_value=L4,
        original_text=world.original_text,
    )
    services.add_claims(trip, memory, claim)
    local.declare("claim", claim_item["local_id"], knowledge_refs.claim_ref(claim))
    made = services.create_request(
        trip, scene, producer="L4", local=local, original_text=world.original_text
    )
    return claim, memory, made


def extract(world, trip, **changes) -> Claim:
    """The claim of the example: stated, from answer a05, with its excerpt."""
    fields = {
        "subject_ref": "asset:p02",
        "scope_ref": "topic:food",
        "predicate": "offered_to_cook",
        "value": True,
        "certainty": "stated",
        "source_refs": ["answer:a05"],
        "excerpt": A05,
        "provenance_value": L4,
        "original_text": world.original_text,
    }
    return services.record_claim(trip, **(fields | changes))


def memorise(world, trip, **changes) -> Memory:
    """The memory of the example, without a claim."""
    fields = {
        "summary": "Продавец предложил приготовить блинчик; неизвестно, "
        "согласился ли путешественник.",
        "answer_refs": ["answer:a05"],
        "claims": [],
        "topic_refs": ["topic:food"],
        "event_asset_ids": [],
        "context_asset_ids": ["asset:p02"],
        "visual_constraints": ["Не изображать приготовление пользователем как факт"],
        "priority": "high",
        "provenance_value": L4,
        "original_text": world.original_text,
    }
    return services.record_memory(trip, **(fields | changes))


def evidence_row(world, trip, **changes) -> Evidence:
    fields = {
        "source_ref": "asset:p01",
        "target_ref": "asset:p02",
        "provenance_value": L1,
        "original_text": "Чашка кофе",
    }
    return services.append_evidence(trip, **(fields | changes))


def another_trip():
    """A trip of another person."""
    user = get_user_model().objects.create_user("someone", password=PHRASE)
    return trips_services.create_trip(user, language="ru", consent=True)


@pytest.fixture
def analysed(world, trip) -> dict[str, str]:
    """The two photos of the example analysed. The value is what the analyses
    declared: readable id -> canonical reference."""
    handoff.context(world, trip)
    return apply_l1(world, trip, "l1").mapping() | apply_l1(world, trip, "l1_second").mapping()


# --- The synthetic example, applied ---------------------------------------


def test_the_first_analysis_is_stored_with_its_evidence(world, trip, analysed):
    cup = Ref.parse(analysed["object:cup"])
    seen = trip.observation_set.get(asset_ref="asset:p01")
    assert (seen.certainty, seen.text, seen.active) == ("visible", "Чашка кофе на столе", True)

    candidate = ObjectCandidate.objects.get(pk=cup.id)
    assert (candidate.asset_ref, candidate.label) == ("asset:p01", "чашка кофе")
    assert (candidate.bbox_xmin, candidate.bbox_ymin, candidate.bbox_xmax, candidate.bbox_ymax) == (
        0.2,
        0.25,
        0.7,
        0.8,
    )
    assert candidate.attributes == ["чашка"] and candidate.active

    scene = trip.component_requests.get()
    assert (scene.type, scene.role, scene.producer, scene.status) == (
        "V03",
        "detail",
        "L1",
        "candidate",
    )
    assert scene.subject_ref == analysed["object:cup"] == scene.payload["subject_ref"]
    assert (scene.scope_ref, scene.source_refs) == ("asset:p01", ["asset:p01"])
    assert scene.payload["reference_asset_ids"] == ["asset:p01"]
    assert (scene.revision.number, scene.spec_version, scene.activation) == (1, "v1", None)
    assert scene.dependencies == [] and scene.variant == "" and scene.allowed_representation == ""

    # Four evidence rows: what each analysis saw, and where it located it.
    vendor_seen = trip.observation_set.get(asset_ref="asset:p02")
    vendor = trip.objectcandidate_set.get(asset_ref="asset:p02")
    kept = {(row.source_ref, row.target_ref): row for row in Evidence.objects.all()}
    assert set(kept) == {
        ("asset:p01", f"observation:{seen.id}"),
        ("asset:p01", f"object:{candidate.id}"),
        ("asset:p02", f"observation:{vendor_seen.id}"),
        ("asset:p02", f"object:{vendor.id}"),
    }
    saw = kept[("asset:p01", f"observation:{seen.id}")]
    assert (saw.original_text, saw.original_data, saw.status) == (
        "Чашка кофе на столе",
        None,
        "recorded",
    )
    assert saw.provenance == {"producer": "L1"} and saw.supersedes is None
    located = kept[("asset:p01", f"object:{candidate.id}")]
    assert located.original_data == {
        "label": "чашка кофе",
        "bbox_xyxy": [0.2, 0.25, 0.7, 0.8],
        "attributes": ["чашка"],
        "certainty": "visible",
    }


def test_the_extraction_of_the_example_makes_a_memory_a_claim_and_a_scene(world, trip, analysed):
    claim, memory, scene = apply_l4(world, trip, analysed)

    assert (claim.predicate, claim.value, claim.status) == (
        "offered_to_cook",
        True,
        "user_confirmed",
    )
    assert claim.subject_ref == analysed["object:vendor"]
    assert (claim.scope_ref, claim.source_refs, claim.excerpt) == (
        str(knowledge_refs.memory_ref(memory)),
        ["answer:a05"],
        A05,
    )
    assert (memory.original_answer_refs, memory.priority, memory.context_asset_ids) == (
        ["answer:a05"],
        "high",
        ["asset:p02"],
    )
    assert list(memory.claims.all()) == [claim]
    assert (scene.type, scene.role, scene.producer) == ("V08", "scene", "L4")
    assert (
        scene.subject_ref
        == scene.scope_ref
        == scene.payload["memory_ref"]
        == (str(knowledge_refs.memory_ref(memory)))
    )

    kept = {(row.source_ref, row.target_ref): row for row in Evidence.objects.all()}
    of_claim = kept[("answer:a05", str(knowledge_refs.claim_ref(claim)))]
    assert (of_claim.original_text, of_claim.status) == (A05, "verified")
    of_memory = kept[("answer:a05", str(knowledge_refs.memory_ref(memory)))]
    assert (of_memory.original_text, of_memory.status) == (A05, "recorded")


def test_the_draft_of_the_example_waits_for_its_option(world, trip, analysed):
    l3 = handoff.example("l3")
    option = l3["funnels"][0]["steps"][1]["variants"][0]["options"][0]
    draft = option["request_drafts"][0]
    assert draft["payload"]["claim_ref"] == "claim:option0"
    waiting = {"funnel": "funnel:" + str(uuid.uuid4()), "option": option["id"]}

    made = services.create_request(trip, draft, producer="L3", draft=True, activation=waiting)
    assert (made.type, made.role, made.status) == ("I02", "sensory", "candidate")
    assert made.payload["claim_ref"] == "claim:option0" and made.activation == waiting
    assert made.source_refs == []  # the evidence comes with the choice

    problem = refused(services.create_request, trip, draft, producer="L3")[0]
    assert (problem["path"], problem["code"]) == ("$.payload.claim_ref", "placeholder")


def test_the_host_asks_for_the_photo_a_person_chose(world, trip):
    handoff.context(world, trip)
    hero = services.create_request(
        trip, item_of("V01", "hero", priority="high", source_refs=["answer:a03"]), producer="host"
    )
    assert (hero.type, hero.role, hero.priority, hero.producer) == ("V01", "hero", "high", "host")
    assert refused(services.create_request, trip, item_of("V01", "title"), producer="host") == [
        {
            "path": "$.role",
            "code": "role",
            "message": "'title' is not a role of V01; "
            "it is one of: hero, detail, context, collection",
        }
    ]


# --- References: another trip, an earlier revision, out of force -----------


def test_n12_a_record_of_another_trip_might_as_well_not_exist(world, trip, analysed):
    other = another_trip()
    handoff.context(world, other)
    theirs = apply_l1(world, other, "l1")
    foreign = theirs.mapping()["object:cup"]

    assert refs.resolve(trip.id, Ref.parse(foreign), revision=1).verdict is Verdict.DANGLING
    portrait = {"asset_id": "asset:p01", "object_ref": foreign}
    problem = refused(
        services.create_request, trip, item_of("V02", "detail", portrait), producer="L1"
    )[0]
    assert (problem["path"], problem["message"]) == (
        "$.payload.object_ref",
        f"{foreign} is not a record of this trip",
    )
    claim = extract(world, other)
    problem = refused(
        services.append_evidence,
        trip,
        source_ref=knowledge_refs.claim_ref(claim),
        target_ref="asset:p01",
        provenance_value=L4,
    )[0]
    assert problem["message"] == f"{knowledge_refs.claim_ref(claim)} is not a record of this trip"
    # And the same words for an id that was never issued.
    nobody = Ref("object", str(uuid.uuid4()))
    assert (
        refs.reason(refs.resolve(trip.id, nobody, revision=1))
        == f"{nobody} is not a record of this trip"
    )


def test_a_local_id_the_response_did_not_declare_is_no_record(world, trip):
    handoff.context(world, trip)
    portrait = {"asset_id": "asset:p01", "object_ref": "object:cup"}
    problem = refused(
        services.create_request, trip, item_of("V02", "detail", portrait), producer="L1"
    )[0]
    assert problem["message"] == "object:cup is not a record of this trip"


def test_a_record_made_in_a_later_revision_is_stale_for_an_earlier_one(world, trip):
    handoff.context(world, trip)
    seen = services.record_observation(
        trip, asset_ref="asset:p01", text="Раннее", certainty="visible", provenance_value=L1
    )
    number = next_revision(trip)
    newest = services.record_observation(
        trip, asset_ref="asset:p01", text="Новое", certainty="visible", provenance_value=L1
    )

    assert (trip.observation_set.get(pk=seen.pk).revision.number, newest.revision.number) == (
        1,
        number,
    )
    early = refs.resolve(trip.id, knowledge_refs.observation_ref(seen), revision=1)
    assert early.verdict is Verdict.RESOLVED and early.record == seen
    late = refs.resolve(trip.id, knowledge_refs.observation_ref(newest), revision=1)
    assert late.verdict is Verdict.STALE and late.record is None and not late.ok
    expected = (
        f"{knowledge_refs.observation_ref(newest)} was made in a later revision "
        "than the one this result was made for"
    )
    assert refs.reason(late) == expected
    assert refs.resolve(trip.id, knowledge_refs.observation_ref(newest), revision=number).ok


def observation_write(world, trip):
    return services.record_observation(
        trip,
        asset_ref="asset:p01",
        text="t",
        certainty="visible",
        provenance_value=L1,
        expected_revision=1,
    )


STALE_WRITERS = [
    pytest.param(observation_write, id="observation"),
    pytest.param(
        lambda world, trip: services.record_object(
            trip,
            asset_ref="asset:p01",
            label="l",
            bbox=None,
            attributes=[],
            certainty="visible",
            provenance_value=L1,
            expected_revision=1,
        ),
        id="object",
    ),
    pytest.param(
        lambda world, trip: services.record_relation(
            trip,
            kind="contrast",
            left_ref="topic:food",
            right_ref="topic:food",
            source_refs=["asset:p01"],
            description="d",
            provenance_value=L1,
            expected_revision=1,
        ),
        id="relation",
    ),
    pytest.param(lambda world, trip: extract(world, trip, expected_revision=1), id="claim"),
    pytest.param(lambda world, trip: memorise(world, trip, expected_revision=1), id="memory"),
    pytest.param(lambda world, trip: evidence_row(world, trip, expected_revision=1), id="evidence"),
    pytest.param(
        lambda world, trip: services.create_request(
            trip, item_of(), producer="host", expected_revision=1
        ),
        id="request-through-knowledge",
    ),
    pytest.param(
        lambda world, trip: catalog.create_request(
            trip, item_of(), producer="host", expected_revision=1
        ),
        id="request-through-catalog",
    ),
]


@pytest.mark.parametrize("write", STALE_WRITERS)
def test_a_result_made_for_an_earlier_revision_is_not_written(world, trip, write):
    handoff.context(world, trip)
    next_revision(trip)
    with pytest.raises(ApiError) as caught:
        write(world, trip)
    error = caught.value
    assert (error.code, error.status, error.retryable) == ("conflict", 409, False)
    assert error.details == {"revision": 2, "expected_revision": 1}
    assert count_records(trip) == (0, 0, 0, 0, 0, 0)


def test_the_revision_in_force_is_read_again_and_brought_into_the_instance(world, trip):
    stale = Trip.objects.get(pk=trip.pk)  # holds the number it was read with
    number = next_revision(trip)
    assert stale.current_revision == 1
    revision = trips_services.revision_in_force(stale)
    assert (revision.number, stale.current_revision, revision.trip_id) == (number, number, trip.pk)
    assert trips_services.revision_in_force(stale, expected_revision=number) == revision


def test_a_result_for_the_revision_in_force_is_written(world, trip):
    handoff.context(world, trip)
    number = next_revision(trip)
    record = services.record_observation(
        trip,
        asset_ref="asset:p01",
        text="Новое",
        certainty="visible",
        provenance_value=L1,
        expected_revision=number,
    )
    assert record.revision.number == number


def test_an_inactive_record_is_no_longer_in_force(world, trip, analysed):
    claim, memory, scene = apply_l4(world, trip, analysed)
    seen = trip.observation_set.get(asset_ref="asset:p01")
    candidate = trip.objectcandidate_set.get(asset_ref="asset:p02")
    # A host text request is independently eligible; L5 writing requires a
    # current manuscript (tested below and in test_l5_manuscript.py).
    spec = services.create_request(
        trip, item_of("T01", "title", {"source_refs": ["answer:a05"], "text": "x"}), producer="host"
    )
    component = catalog.add_text(spec, "Вкусы путешествия", provenance_value={"producer": "host"})
    everything = [seen, candidate, claim, memory, scene, component]

    def read(record):
        return refs.resolve(trip.id, Ref.parse(reference_of(record)), revision=1)

    for record in everything:
        assert read(record).verdict is Verdict.RESOLVED, record

    # What the host does when a person excludes, retracts or refuses something.
    # No service changes a status yet; that comes with the pull requests that
    # give the person those actions.
    Observation.objects.filter(pk=seen.pk).update(active=False)
    ObjectCandidate.objects.filter(pk=candidate.pk).update(active=False)
    Claim.objects.filter(pk=claim.pk).update(status=Claim.Status.RETRACTED)
    Memory.objects.filter(pk=memory.pk).update(active=False)
    lifecycle.transition(
        trip, scene.pk, RequestStatus.EXCLUDED, expected_revision=trip.current_revision
    )
    Component.objects.filter(pk=component.pk).update(review_status=ReviewStatus.REJECTED)

    for record in everything:
        outcome = read(record)
        assert outcome.verdict is Verdict.INACTIVE and not outcome.ok, record
    portrait = {"asset_id": "asset:p02", "object_ref": reference_of(candidate)}
    problem = refused(
        services.create_request, trip, item_of("V02", "detail", portrait), producer="L1"
    )[0]
    assert problem["message"] == f"{reference_of(candidate)} is no longer in force"


def test_a_component_that_was_switched_off_is_no_longer_in_force(world, trip):
    handoff.context(world, trip)
    spec = services.create_request(
        trip, item_of("T01", "title", {"source_refs": ["answer:a05"], "text": "x"}), producer="host"
    )
    component = catalog.add_text(spec, "Вкусы путешествия", provenance_value={"producer": "host"})
    assert refs.resolve(trip.id, component_ref(component), revision=1).verdict is Verdict.RESOLVED
    Component.objects.filter(pk=component.pk).update(active=False)
    assert refs.resolve(trip.id, component_ref(component), revision=1).verdict is Verdict.INACTIVE


def test_the_trip_scope_is_the_reserved_reference(world, trip):
    handoff.context(world, trip)
    assert (
        services.create_request(
            trip, item_of(scope_ref="funnel:trip_context"), producer="host"
        ).scope_ref
        == "funnel:trip_context"
    )
    made = services.create_request(
        trip, item_of(scope_ref="topic:food", subject_ref="topic:food"), producer="host"
    )
    assert made.scope_ref == "topic:food"
    problem = refused(
        services.create_request,
        trip,
        item_of(scope_ref="funnel:" + str(uuid.uuid4())),
        producer="host",
    )[0]
    assert (problem["path"], problem["code"]) == ("$.scope_ref", "ref")


# --- The bounding box -------------------------------------------------------


def test_n01_a_box_with_its_corners_inverted_is_refused(world, trip):
    handoff.context(world, trip)
    problem = refused(
        services.record_object,
        trip,
        asset_ref="asset:p01",
        label="чашка",
        bbox=[0.8, 0.2, 0.1, 0.7],
        attributes=[],
        certainty="visible",
        provenance_value=L1,
    )[0]
    assert (problem["path"], problem["code"]) == ("$.bbox_xyxy", "bbox")
    assert "xmin must be smaller than xmax" in problem["message"]


def test_a_photo_the_analysis_could_not_locate_an_object_in_has_no_box(world, trip):
    handoff.context(world, trip)
    candidate = services.record_object(
        trip,
        asset_ref="asset:p01",
        label="стол",
        bbox=None,
        attributes=["дерево"],
        certainty="uncertain",
        provenance_value=L1,
    )
    assert (candidate.bbox_xmin, candidate.bbox_ymin, candidate.bbox_xmax, candidate.bbox_ymax) == (
        None,
        None,
        None,
        None,
    )
    assert candidate.certainty == "uncertain"


def test_an_observation_text_may_hold_a_carriage_return(world, trip):
    """A carriage return is a line break like a line feed: a text may hold
    CRLF, and neither of the two is refused (ADR-0037, item 4)."""
    handoff.context(world, trip)
    seen = services.record_observation(
        trip,
        asset_ref="asset:p01",
        text="Первая строка\r\nВторая строка",
        certainty="visible",
        provenance_value=L1,
    )
    assert seen.text == "Первая строка\r\nВторая строка"


def test_a_bidi_control_is_refused_and_named_by_the_writer(world, trip):
    """The one character of Cf that cannot be stored -- a bidi control -- is
    refused by the writer of the records, and named: reverting this side to
    another rule fails here."""
    handoff.context(world, trip)
    problems = refused(
        services.record_observation,
        trip,
        asset_ref="asset:p01",
        text="текст\u202e",
        certainty="visible",
        provenance_value=L1,
    )
    assert [(problem["path"], problem["code"]) for problem in problems] == [("$.text", "text")]
    assert problems[0]["message"] == "text holds U+202E, a character that cannot be stored"


def test_the_text_of_a_component_holds_crlf_and_refuses_a_bidi_control():
    """The catalog applies the same rule to the text of a component: CRLF is
    text, a bidi control is refused and named; reverting this side to another
    rule fails here."""
    assert catalog.text_problems("первая строка\r\nвторая строка") == []
    assert catalog.text_problems("текст\u202e") == [
        "the text holds U+202E, a character that cannot be stored"
    ]


@pytest.mark.parametrize(
    "box",
    [
        (0.8, 0.2, 0.1, 0.7),
        (0.2, 0.7, 0.7, 0.2),
        (0.2, 0.2, 1.2, 0.8),
        (-0.1, 0.2, 0.7, 0.8),
        (float("nan"), 0.2, 0.7, 0.8),
        (float("inf"), 0.2, 0.7, 0.8),
        (None, 0.2, 0.7, None),
    ],
)
def test_the_database_refuses_a_box_without_order_or_outside_the_photo(world, trip, box):
    handoff.context(world, trip)
    revision = trips_services.revision_in_force(trip)
    with pytest.raises(IntegrityError), transaction.atomic():
        ObjectCandidate.objects.create(
            trip=trip,
            revision=revision,
            asset_ref="asset:p01",
            label="чашка",
            bbox_xmin=box[0],
            bbox_ymin=box[1],
            bbox_xmax=box[2],
            bbox_ymax=box[3],
            attributes=[],
            certainty="visible",
        )
    assert trip.objectcandidate_set.count() == 0


# --- Local identifiers ------------------------------------------------------


def test_a_local_id_is_declared_once_whatever_its_kind(world, trip, analysed):
    local = LocalIds()
    local.declare("object", "cup", Ref.parse(analysed["object:cup"]))
    with pytest.raises(DuplicateLocalId):
        local.declare("observation", "cup", Ref.parse(analysed["observation:ob1"]))
    assert local.mapping() == {"object:cup": analysed["object:cup"]}


def test_the_mappings_of_a_response_name_canonical_records(world, trip, analysed):
    assert set(analysed) == {
        "observation:ob1",
        "object:cup",
        "request:r01",
        "observation:ob2",
        "object:vendor",
    }
    for alias, canonical in analysed.items():
        assert Ref.parse(canonical).kind == Ref.parse(alias).kind
        assert Ref.parse(canonical).id != Ref.parse(alias).id
    assert ObjectCandidate.objects.filter(pk=Ref.parse(analysed["object:cup"]).id).exists()


# --- Exact quotes and the source of a stated claim ----------------------------


def test_an_excerpt_that_paraphrases_is_refused(world, trip):
    handoff.context(world, trip)
    paraphrase = "Продавец предложил приготовить блинчик."
    problem = refused(extract, world, trip, excerpt=paraphrase)[0]
    assert (problem["path"], problem["code"]) == ("$.excerpt", "excerpt")
    assert "not word for word" in problem["message"]
    assert trip.claim_set.count() == 0


def test_an_excerpt_may_differ_only_in_whitespace_and_unicode_form(world, trip):
    handoff.context(world, trip)
    quote = "Продавец  предложил самому приготовить блинчик. "
    claim = extract(world, trip, excerpt=quote)
    assert claim.excerpt == quote
    kept = Evidence.objects.get(target_ref=str(knowledge_refs.claim_ref(claim)))
    # Compared with the answer, so verified; the answer itself is kept as it was.
    assert (kept.status, kept.original_text) == ("verified", A05)


def test_a_claim_the_person_stated_must_cite_the_answer_it_comes_from(world, trip):
    handoff.context(world, trip)
    problem = refused(extract, world, trip, source_refs=["asset:p02"])[0]
    assert (problem["path"], problem["code"]) == ("$.source_refs", "source")
    # An answer whose original cannot be read has nothing to keep.
    world.add("answer", "mute", trip)
    problems = refused(extract, world, trip, source_refs=["answer:mute"])
    assert (problems[0]["path"], problems[0]["code"]) == ("$.source_refs", "source")
    assert problems[0]["message"] == "the original of answer:mute cannot be read"


def test_a_claim_from_an_analysis_is_observed_and_needs_no_answer(world, trip):
    handoff.context(world, trip)
    claim = extract(world, trip, certainty="observed", source_refs=["asset:p02"], excerpt=None)
    assert claim.status == "observed" and claim.excerpt == ""
    assert Evidence.objects.filter(target_ref=str(knowledge_refs.claim_ref(claim))).count() == 0
    # An excerpt with no cited answer to compare it with is refused, whatever
    # the certainty: a quote nobody can check is not kept as exact.
    for certainty in ("observed", "uncertain"):
        problem = refused(extract, world, trip, certainty=certainty, source_refs=["asset:p02"])[0]
        assert (problem["path"], problem["code"]) == ("$.excerpt", "excerpt")
    seen = extract(world, trip, certainty="uncertain", source_refs=["asset:p02"], excerpt=None)
    assert seen.status == "uncertain"
    problem = refused(extract, world, trip, certainty="retracted")[0]
    assert problem["path"] == "$.certainty"


def test_a_memory_keeps_the_original_of_every_answer_it_was_made_from(world, trip):
    handoff.context(world, trip)
    memory = memorise(world, trip, answer_refs=["answer:a04", "answer:a05"])
    kept = Evidence.objects.filter(target_ref=str(knowledge_refs.memory_ref(memory))).order_by(
        "source_ref"
    )
    assert [(row.source_ref, row.original_text) for row in kept] == [
        ("answer:a04", "Вспоминается продавец"),
        ("answer:a05", A05),
    ]
    world.add("answer", "mute", trip)
    problem = refused(memorise, world, trip, answer_refs=["answer:mute"])[0]
    assert (problem["path"], problem["code"]) == ("$.original_answer_refs", "source")


def test_event_photos_and_context_photos_do_not_overlap(world, trip):
    handoff.context(world, trip)
    problem = refused(memorise, world, trip, event_asset_ids=["asset:p02"])[0]
    assert (problem["path"], problem["code"]) == ("$.event_asset_ids", "overlap")


def test_the_claims_of_a_memory_belong_to_the_trip_and_stand(world, trip):
    handoff.context(world, trip)
    other = another_trip()
    handoff.context(world, other)
    memory = memorise(world, trip)
    assert (
        refused(services.add_claims, trip, memory, extract(world, other))[0]["path"]
        == "$.claims[0]"
    )
    claim = extract(world, trip)
    services.add_claims(trip, memory, claim)
    assert list(memory.claims.all()) == [claim]
    Claim.objects.filter(pk=claim.pk).update(status=Claim.Status.RETRACTED)
    assert "retracted" in refused(services.add_claims, trip, memory, claim)[0]["message"]
    assert (
        refused(services.add_claims, trip, memorise(world, other), claim)[0]["path"] == "$.memory"
    )


def test_a_relation_links_two_topics_with_its_evidence(world, trip):
    handoff.context(world, trip)
    world.add("topic", "coffee", trip)

    def link(**changes):
        fields = {
            "kind": "contrast",
            "left_ref": "topic:food",
            "right_ref": "topic:coffee",
            "source_refs": ["asset:p01", "answer:a01"],
            "description": "Кофе и уличная еда",
            "provenance_value": L1,
        }
        return services.record_relation(trip, **(fields | changes))

    relation = link()
    assert (relation.kind, relation.left_ref, relation.right_ref) == (
        "contrast",
        "topic:food",
        "topic:coffee",
    )
    assert relation.source_refs == ["asset:p01", "answer:a01"]
    assert refused(link, right_ref="topic:food")[0]["code"] == "ref"
    assert refused(link, kind="link")[0]["path"] == "$.kind"
    assert refused(link, source_refs=[])[0]["path"] == "$.source_refs"


# --- What a request says about the evidence -------------------------------------


def test_a_number_shown_must_equal_the_claim_it_cites(world, trip):
    handoff.context(world, trip)
    price = extract(
        world,
        trip,
        predicate="price",
        value=4,
        certainty="observed",
        source_refs=["asset:p02"],
        excerpt=None,
    )
    cited = str(knowledge_refs.claim_ref(price))

    number = {"claim_ref": cited, "label": "Цена", "unit": "EUR", "value": 12.5}
    assert (
        refused(services.create_request, trip, item_of("I04", "number", number), producer="L4")[0][
            "path"
        ]
        == "$.payload.value"
    )
    number["value"] = 4.0
    assert (
        services.create_request(trip, item_of("I04", "number", number), producer="L4").payload[
            "value"
        ]
        == 4.0
    )

    marker = {
        "claim_ref": cited,
        "label": "Цена",
        "numeric_value": 5,
        "scale_min": None,
        "scale_max": None,
        "unit": None,
    }
    assert (
        refused(services.create_request, trip, item_of("I01", "rating", marker), producer="L4")[0][
            "path"
        ]
        == "$.payload.numeric_value"
    )
    marker["numeric_value"] = None
    assert (
        services.create_request(trip, item_of("I01", "rating", marker), producer="L4").payload[
            "numeric_value"
        ]
        is None
    )

    chart = {
        "items": [
            {"claim_ref": cited, "label": "Цена", "value": 4},
            {"claim_ref": cited, "label": "Цена", "value": 5},
        ],
        "period": "весь день",
        "unit": "EUR",
    }
    assert (
        refused(services.create_request, trip, item_of("I07", "chart", chart), producer="L4")[0][
            "path"
        ]
        == "$.payload.items[1].value"
    )

    flag = extract(
        world,
        trip,
        predicate="was_open",
        value=True,
        certainty="observed",
        source_refs=["asset:p02"],
        excerpt=None,
    )
    table = {
        "basis": "b",
        "unit": None,
        "items": [
            {"claim_ref": str(knowledge_refs.claim_ref(flag)), "label": "Открыт", "value": True},
            {"claim_ref": str(knowledge_refs.claim_ref(flag)), "label": "Открыт", "value": 1},
        ],
    }
    assert (
        refused(services.create_request, trip, item_of("I09", "comparison", table), producer="L4")[
            0
        ]["path"]
        == "$.payload.items[1].value"
    )


def test_an_object_shown_must_lie_in_the_photo_the_payload_names(world, trip, analysed):
    portrait = {"asset_id": "asset:p02", "object_ref": analysed["object:cup"]}
    problem = refused(
        services.create_request, trip, item_of("V02", "detail", portrait), producer="L1"
    )[0]
    assert (problem["path"], problem["code"]) == ("$.payload.object_ref", "evidence")
    portrait["asset_id"] = "asset:p01"
    made = services.create_request(trip, item_of("V02", "detail", portrait), producer="L1")
    assert made.subject_ref == "asset:p01" and made.payload == portrait
    loose = {"asset_id": "asset:p01", "object_ref": None}
    assert (
        services.create_request(trip, item_of("V12", "artifact", loose), producer="L1").payload
        == loose
    )


def test_a_text_asked_for_by_l1_to_l4_must_quote_or_repeat_a_claim(world, trip):
    handoff.context(world, trip)
    text = {"source_refs": ["answer:a05"], "text": "Продавец предложил приготовить блинчик."}

    for producer in ("L1", "L2", "L3", "L4"):
        problem = refused(
            services.create_request, trip, item_of("T03", "caption", text), producer=producer
        )[0]
        assert (problem["path"], problem["code"]) == ("$.payload.text", "text"), producer
    text["text"] = A05
    made = services.create_request(trip, item_of("T06", "quote", text), producer="L4")
    assert made.payload["text"] == A05

    impression = "Некоторые блюда слишком острые"
    claim = extract(
        world,
        trip,
        predicate="impression",
        value=impression,
        certainty="stated",
        source_refs=["answer:a02"],
        excerpt=None,
    )
    repeated = {"source_refs": [str(knowledge_refs.claim_ref(claim))], "text": impression}
    made = services.create_request(trip, item_of("T05", "impression", repeated), producer="L4")
    assert made.payload["text"] == impression

    # Model-written prose exists only from L5.
    prose = {
        "source_refs": ["answer:a05"],
        "text": "Запомнилось предложение: мне предложили приготовить блинчик.",
    }
    made = services.create_request(trip, item_of("T07", "story", prose), producer="L5")
    assert made.producer == "L5" and made.payload["text"] == prose["text"]


def test_type_and_role_go_together(world, trip):
    handoff.context(world, trip)
    assert codes(refused(services.create_request, trip, item_of("X99"), producer="host")) == [
        ("$.type", "unknown_type"),
        ("$.payload", "unknown_type"),
    ]
    problem = refused(services.create_request, trip, item_of("V11", "title"), producer="host")[0]
    assert (problem["path"], problem["code"]) == ("$.role", "role")


def test_payload_problems_are_named_inside_the_request(world, trip):
    handoff.context(world, trip)
    header = {
        "topic_ref": "topic:food",
        "asset_ids": ["asset:p01", "asset:none"],
        "description": "Коллаж",
    }
    problems = refused(
        services.create_request,
        trip,
        item_of("V06", "header_art", header, subject_ref="topic:food", scope_ref="topic:food"),
        producer="L2",
        path="$.requests[0]",
    )
    assert problems == [
        {
            "path": "$.requests[0].payload.asset_ids[1]",
            "code": "ref",
            "message": "asset:none is not a record of this trip",
        }
    ]

    unknown = {"asset_id": "asset:p01", "extra": 1}
    assert codes(
        refused(services.create_request, trip, item_of("V01", "hero", unknown), producer="host")
    ) == [("$.payload.extra", "unknown_field")]


def test_a_request_may_depend_on_other_requests(world, trip):
    handoff.context(world, trip)
    first = services.create_request(trip, item_of(), producer="host")
    detail = {"subject_ref": "asset:p01", "reference_asset_ids": ["asset:p01"], "description": "d"}
    second = services.create_request(
        trip, item_of("V03", "detail", detail), producer="host", dependencies=(reference_of(first),)
    )
    assert second.dependencies == [reference_of(first)]
    missing = "request:" + str(uuid.uuid4())
    assert refused(
        catalog.create_request, trip, item_of(), producer="host", dependencies=(missing,)
    )[0] == {
        "path": "$.dependencies[0]",
        "code": "ref",
        "message": f"{missing} is not a record of this trip",
    }


# --- Components -----------------------------------------------------------------


@pytest.mark.parametrize("producer", ["host", "L5"])
def test_a_text_component_is_made_for_a_text_request(world, trip, producer):
    handoff.context(world, trip)
    spec = services.create_request(
        trip,
        item_of("T07", "story", {"source_refs": ["answer:a05"], "text": "x"}),
        producer=producer,
    )
    text = "Запомнилось предложение продавца.\nЯ так и не решился."
    provenance_value = {"producer": producer}
    if producer == "L5":
        provenance_value["model_call"] = str(uuid.uuid4())
    component = catalog.add_text(spec, text, provenance_value=provenance_value)

    assert (component.type, component.role, component.origin) == ("T07", "story", Origin.TEXT)
    assert component.text == text and component.file_key == ""
    assert (
        component.content_hash
        == catalog.hash_text(text)
        == hashlib.sha256(text.encode()).hexdigest()
    )
    assert (component.review_status, component.active) == ("pending", True)
    assert spec.component == component
    outcome = refs.resolve(trip.id, component_ref(component), revision=1)
    request_ref = services.ref_of(spec)
    request_outcome = refs.resolve(trip.id, request_ref, revision=1)
    planner_refs = {item["ref"] for item in services.request_inputs(trip)}
    if producer == "host":
        assert outcome.verdict is Verdict.RESOLVED and outcome.record == component
        assert outcome.record.request_id == spec.pk
        assert request_outcome.verdict is Verdict.RESOLVED
        assert str(request_ref) in planner_refs
    else:
        # A standalone L5 text is stored, but is not a published manuscript.
        # It is neither eligible downstream nor selectable by the upstream planner.
        assert outcome.verdict is Verdict.INACTIVE and not outcome.ok
        assert request_outcome.verdict is Verdict.INACTIVE and not request_outcome.ok
        assert str(request_ref) not in planner_refs


def test_only_a_text_request_takes_a_text(world, trip):
    handoff.context(world, trip)
    visual = services.create_request(trip, item_of(), producer="host")
    with pytest.raises(ValueError, match="only a text request"):
        catalog.add_text(visual, "text", provenance_value=L1)
    spec = services.create_request(
        trip, item_of("T01", "title", {"source_refs": ["answer:a05"], "text": "x"}), producer="L5"
    )

    def add(text, provenance_value=L1):
        return refused(catalog.add_text, spec, text, provenance_value=provenance_value)[0][
            "message"
        ]

    assert add("") == "text: the text is empty"
    assert add("x" * (catalog.TEXT_MAX_LENGTH + 1)) == (
        f"text: the text is longer than {catalog.TEXT_MAX_LENGTH} characters"
    )
    assert add("текст\x00") == "text: the text holds U+0000, a character that cannot be stored"
    assert add("текст\u202e") == "text: the text holds U+202E, a character that cannot be stored"
    assert add("text", {"producer": "L5", "prompt": "You are …"}) == (
        "provenance.'prompt' is not part of a provenance"
    )

    # A format character is a person's text as typed (PR-09, ADR-0038): it is
    # kept as it was written, and a CRLF ending with it -- the rule of PR-03
    # refused the carriage return.
    def a_text_request():
        return services.create_request(
            trip,
            item_of("T01", "title", {"source_refs": ["answer:a05"], "text": "x"}),
            producer="L5",
        )

    family = "семья 👨\u200d👩\u200d👧"
    assert catalog.add_text(a_text_request(), family, provenance_value=L1).text == family
    assert (
        catalog.add_text(a_text_request(), "первая строка\r\nвторая", provenance_value=L1).text
        == "первая строка\r\nвторая"
    )


def test_the_database_wants_either_a_text_or_a_file(world, trip):
    handoff.context(world, trip)
    spec = services.create_request(
        trip, item_of("T01", "title", {"source_refs": ["answer:a05"], "text": "x"}), producer="L5"
    )
    visual = services.create_request(trip, item_of(), producer="host")
    base = {
        "request": visual,
        "type": "V01",
        "role": "hero",
        "subject_ref": "asset:p01",
        "content_hash": "a" * 64,
        "provenance": {},
        "review_status": "pending",
    }
    file = base | {"origin": Origin.DOCUMENT, "file_key": "trip/art/x.png"}
    text = {
        "request": spec,
        "type": "T01",
        "role": "title",
        "subject_ref": "asset:p01",
        "content_hash": "b" * 64,
        "provenance": {},
        "review_status": "pending",
        "origin": Origin.TEXT,
        "text": "Вкусы",
    }
    with transaction.atomic():
        assert Component.objects.create(**file).pk and Component.objects.create(**text).pk

    bad = [
        {"origin": Origin.DOCUMENT},
        {"origin": Origin.DOCUMENT, "file_key": "k", "text": "t"},
        {"origin": Origin.TEXT, "text": "t", "file_key": "k"},
        {"origin": Origin.DOCUMENT, "text": "t"},
        {"origin": Origin.DOCUMENT, "file_key": "k", "content_hash": "xyz"},
        {"origin": Origin.DOCUMENT, "file_key": "k", "review_status": "fine"},
        {"origin": Origin.DOCUMENT, "file_key": "k", "type": "X99"},
        {"origin": Origin.DOCUMENT, "file_key": "k", "subject_ref": "photo p01"},
        {"origin": Origin.DOCUMENT, "file_key": "k", "provenance": []},
    ]
    for fields in bad:
        with pytest.raises(IntegrityError), transaction.atomic():
            Component.objects.create(**(base | fields))
    assert Component.objects.count() == 2


def test_the_database_refuses_a_request_that_is_not_shaped(world, trip):
    handoff.context(world, trip)
    good = services.create_request(trip, item_of(), producer="host")
    base = {
        "trip": trip,
        "revision": good.revision,
        "producer": "host",
        "type": "V01",
        "role": "hero",
        "subject_ref": "asset:p01",
        "scope_ref": "asset:p01",
        "source_refs": ["asset:p01"],
        "payload": {},
        "description": "d",
        "visual_constraints": [],
        "priority": "normal",
        "dependencies": [],
        "status": "candidate",
        "spec_version": "v1",
    }
    bad = [
        {"producer": "L9"},
        {"status": "done"},
        {"priority": "urgent"},
        {"type": "V1"},
        {"subject_ref": "asset p01"},
        {"scope_ref": "photo:p01"},
        {"source_refs": "asset:p01"},
        {"payload": []},
        {"activation": "later"},
    ]
    for change in bad:
        with pytest.raises(IntegrityError), transaction.atomic():
            ComponentRequest.objects.create(**(base | change))
    assert trip.component_requests.count() == 1


def test_the_database_refuses_a_record_that_is_not_shaped(world, trip):
    handoff.context(world, trip)
    revision = trips_services.revision_in_force(trip)
    claim = extract(world, trip)
    observation = {
        "trip": trip,
        "revision": revision,
        "asset_ref": "asset:p01",
        "text": "t",
        "certainty": "visible",
    }
    for change in ({"asset_ref": "photo:p01"}, {"certainty": "sure"}, {"text": ""}):
        with pytest.raises(IntegrityError), transaction.atomic():
            Observation.objects.create(**(observation | change))
    stored = Observation.objects.create(**observation)

    claims = {
        "trip": trip,
        "revision": revision,
        "subject_ref": "asset:p01",
        "scope_ref": "topic:food",
        "predicate": "p",
        "value": "v",
        "status": "observed",
        "source_refs": ["asset:p01"],
    }
    for change in (
        {"status": "confirmed"},
        {"value": {"a": 1}},
        {"source_refs": []},
        {"scope_ref": "object:" + str(uuid.uuid4())},
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            Claim.objects.create(**(claims | change))
    memory = memorise(world, trip)
    with pytest.raises(IntegrityError), transaction.atomic():
        Memory.objects.create(
            trip=trip,
            revision=revision,
            summary="s",
            original_answer_refs=[],
            topic_refs=[],
            event_asset_ids=[],
            context_asset_ids=[],
            visual_constraints=[],
            priority="high",
        )
    with pytest.raises(IntegrityError), transaction.atomic():
        Relation.objects.create(
            trip=trip,
            revision=revision,
            kind="contrast",
            left_ref="topic:food",
            right_ref="topic:food",
            source_refs=["asset:p01"],
            description="d",
        )
    assert stored.pk and claim.pk and memory.pk


# --- The evidence table is written once ------------------------------------------


def test_evidence_is_written_once_by_the_model(world, trip):
    handoff.context(world, trip)
    row = evidence_row(world, trip)
    row.status = Evidence.Status.VERIFIED
    with pytest.raises(RuntimeError, match="written once"):
        row.save()
    with pytest.raises(RuntimeError, match="not removed on its own"):
        row.delete()
    with pytest.raises(RuntimeError, match="written once"):
        Evidence.objects.filter(pk=row.pk).update(status=Evidence.Status.VERIFIED)
    with pytest.raises(RuntimeError, match="written once"):
        Evidence.objects.bulk_update([row], ["status"])
    assert Evidence.objects.get(pk=row.pk).status == "recorded"


def test_the_database_refuses_to_change_or_remove_evidence(world, trip):
    handoff.context(world, trip)
    row = evidence_row(world, trip)

    with (
        pytest.raises(DatabaseError, match="evidence"),
        transaction.atomic(),
        connection.cursor() as cursor,
    ):
        cursor.execute(
            "UPDATE knowledge_evidence SET status = %s WHERE id = %s", ["verified", row.pk]
        )
    assert Evidence.objects.get(pk=row.pk).status == "recorded"

    # An insert that turns into an update changes a row all the same.
    with (
        pytest.raises(DatabaseError, match="evidence is written once"),
        transaction.atomic(),
        connection.cursor() as cursor,
    ):
        cursor.execute(
            "INSERT INTO knowledge_evidence (id, trip_id, revision_id, source_ref, target_ref, "
            "original_text, original_data, status, provenance, supersedes_id, created_at) "
            "SELECT id, trip_id, revision_id, source_ref, target_ref, original_text, "
            "original_data, %s, provenance, supersedes_id, created_at "
            "FROM knowledge_evidence WHERE id = %s "
            "ON CONFLICT (id) DO UPDATE SET status = EXCLUDED.status",
            ["verified", row.pk],
        )
    assert Evidence.objects.get(pk=row.pk).status == "recorded"

    with (
        pytest.raises(DatabaseError, match="evidence"),
        transaction.atomic(),
        connection.cursor() as cursor,
    ):
        cursor.execute("DELETE FROM knowledge_evidence WHERE id = %s", [row.pk])
    with pytest.raises(DatabaseError, match="evidence"), transaction.atomic():
        Evidence.objects.filter(pk=row.pk).delete()
    assert Evidence.objects.filter(pk=row.pk).count() == 1


def test_an_evidence_row_needs_a_source_a_target_and_an_original(world, trip):
    handoff.context(world, trip)
    for changes, path in (
        ({"source_ref": "object:" + str(uuid.uuid4())}, "$.source_ref"),
        ({"source_ref": "topic:food"}, "$.source_ref"),
        ({"target_ref": "nobody:1"}, "$.target_ref"),
        ({"original_text": None}, "$"),
        ({"status": "checked"}, "$.status"),
        ({"provenance_value": {"api_key": "not-one"}}, "$.provenance"),
        ({"original_data": float("nan"), "original_text": None}, "$.original_data"),
    ):
        assert refused(evidence_row, world, trip, **changes)[0]["path"] == path, changes
    kept = evidence_row(
        world,
        trip,
        status=Evidence.Status.VERIFIED,
        original_text=None,
        original_data={"width": 800, "height": 600},
    )
    assert (kept.status, kept.original_text, kept.original_data) == (
        "verified",
        "",
        {"width": 800, "height": 600},
    )


def test_a_correction_is_a_new_row_that_names_the_one_it_replaces(world, trip):
    handoff.context(world, trip)
    first = evidence_row(world, trip, original_text="Продавец предложил приготовить блинчик.")
    second = evidence_row(
        world, trip, original_text=A05, supersedes=first, status=Evidence.Status.VERIFIED
    )
    assert second.supersedes == first
    assert list(
        Evidence.objects.order_by("created_at").values_list("original_text", flat=True)
    ) == [
        "Продавец предложил приготовить блинчик.",
        A05,
    ]
    other = another_trip()
    handoff.context(world, other)
    theirs = evidence_row(world, other)
    assert refused(evidence_row, world, trip, supersedes=theirs)[0]["path"] == "$.supersedes"


def test_evidence_leaves_only_with_a_trip_that_was_deleted(world, trip):
    handoff.context(world, trip)
    evidence_row(world, trip)
    # A trip that still exists is not removed while it holds evidence. The
    # database refuses, and the whole deletion is rolled back.
    with pytest.raises(DatabaseError, match="evidence"), transaction.atomic():
        Trip.objects.filter(pk=trip.pk).delete()
    assert Trip.objects.filter(pk=trip.pk).exists() and Evidence.objects.count() == 1

    # Deleted by its owner: a tombstone. Its evidence may go now.
    Trip.objects.filter(pk=trip.pk).update(active=False, deleted_at=timezone.now())
    Trip.objects.filter(pk=trip.pk).delete()
    assert not Trip.objects.filter(pk=trip.pk).exists() and Evidence.objects.count() == 0


def test_a_provenance_holds_no_prompt_anywhere(world, trip):
    handoff.context(world, trip)
    talkative = {"producer": "L4", "prompt": "You are L4 …"}
    problem = refused(extract, world, trip, provenance_value=talkative)[0]
    assert (problem["path"], problem["message"]) == (
        "$.provenance",
        "'prompt' is not part of a provenance",
    )
    assert refused(memorise, world, trip, provenance_value=talkative)[0]["path"] == "$.provenance"
    seen = refused(
        services.record_observation,
        trip,
        asset_ref="asset:p01",
        text="t",
        certainty="visible",
        provenance_value=talkative,
    )[0]
    assert seen["path"] == "$.provenance"
    located = refused(
        services.record_object,
        trip,
        asset_ref="asset:p01",
        label="l",
        bbox=None,
        attributes=[],
        certainty="visible",
        provenance_value=talkative,
    )[0]
    assert located["path"] == "$.provenance"
    assert Evidence.objects.count() == 0


def test_the_limits_of_the_wire_are_the_limits_of_the_records(world, trip):
    handoff.context(world, trip)
    problems = refused(
        services.record_observation,
        trip,
        asset_ref="asset:p01",
        text="д" * (knowledge.OBSERVATION_TEXT_MAX_LENGTH + 1),
        certainty="visible",
        provenance_value=L1,
    )
    assert problems[0]["code"] == "length"
    problems = refused(
        services.record_object,
        trip,
        asset_ref="asset:p01",
        label="чашка",
        bbox=None,
        attributes=["x"] * (knowledge.ATTRIBUTES_MAX + 1),
        certainty="visible",
        provenance_value=L1,
    )
    assert problems[0]["message"] == "attributes has more than 12 items"
    assert refused(extract, world, trip, value=["a", 5])[0]["path"] == "$.value[1]"
    assert "finite" in refused(extract, world, trip, value=float("nan"))[0]["message"]


def test_a_deleted_trip_takes_no_result(world, trip):
    handoff.context(world, trip)
    Trip.objects.filter(pk=trip.pk).update(active=False, deleted_at=timezone.now())
    writes = [
        observation_write,
        lambda world, trip: services.create_request(trip, item_of(), producer="host"),
        evidence_row,
        memorise,
    ]
    for write in writes:
        with pytest.raises(ApiError) as caught:
            write(world, trip)
        assert (caught.value.code, caught.value.status) == ("conflict", 409)
    assert count_records(trip) == (0, 0, 0, 0, 0, 0)


def test_a_producer_that_does_not_exist_is_a_mistake_of_the_caller(world, trip):
    handoff.context(world, trip)
    with pytest.raises(ValueError, match="no such producer"):
        catalog.create_request(trip, item_of(), producer="L9")
    with pytest.raises(ValueError, match="no such producer"):
        services.create_request(trip, item_of(), producer="L9")


# --- Found by the independent review ---------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_a_writer_holds_the_row_of_its_trip_until_it_commits(trip):
    """The check of the revision and the write are one: from the check to the
    end of its transaction nobody else takes the row of the trip."""
    take = "SELECT active FROM trips_trip WHERE id = %s FOR UPDATE"
    watcher = psycopg.connect(**connection.get_connection_params(), autocommit=True)
    with contextlib.closing(watcher):
        watcher.execute("SET lock_timeout = '300ms'")
        with transaction.atomic():
            held = trips_services.revision_in_force(trip)
            with pytest.raises(psycopg.errors.LockNotAvailable):
                watcher.execute(take, [trip.pk])
            assert trips_services.revision_in_force(trip) == held
        assert watcher.execute(take, [trip.pk]).fetchone() is not None


def test_a_trip_that_was_corrected_and_produced_can_be_removed(world, trip):
    """A correction and a component do not keep a deleted trip alive."""
    handoff.context(world, trip)
    evidence_row(world, trip, supersedes=evidence_row(world, trip))
    claim = extract(world, trip)
    extract(world, trip, supersedes=claim)
    request = services.create_request(
        trip,
        item_of("T01", "title", {"source_refs": ["answer:a05"], "text": "Вкусы"}),
        producer="L5",
    )
    catalog.add_text(request, "Вкусы", provenance_value={"producer": "L5"})
    Trip.objects.filter(pk=trip.pk).update(active=False, deleted_at=timezone.now())
    Trip.objects.filter(pk=trip.pk).delete()
    assert not Trip.objects.filter(pk=trip.pk).exists()
    for model in (Evidence, knowledge.Claim, ComponentRequest):
        assert not model.objects.filter(trip_id=trip.id).exists(), model
    assert not Component.objects.exists()


@pytest.mark.parametrize(
    "column", ["topic_refs", "event_asset_ids", "context_asset_ids", "visual_constraints"]
)
def test_the_database_wants_a_list_in_every_list_of_a_memory(world, trip, column):
    handoff.context(world, trip)
    broken = memorise(world, trip)
    broken.pk = uuid.uuid4()
    setattr(broken, column, "not a list")
    with pytest.raises(IntegrityError), transaction.atomic():
        broken.save()


def test_a_whole_number_too_long_for_a_float_is_stored_as_it_is(world, trip):
    """Found by the independent review: the check of the value used to raise
    on it instead of letting a finite whole number through."""
    handoff.context(world, trip)
    claim = extract(
        world,
        trip,
        predicate="count",
        value=10**400,
        certainty="observed",
        source_refs=["asset:p02"],
        excerpt=None,
    )
    assert claim.value == 10**400
    infinite = refused(extract, world, trip, value=float("inf"), **{"excerpt": None})[0]
    assert (infinite["path"], infinite["code"]) == ("$.value", "value")


def test_the_text_of_an_answer_is_verified_by_comparison_only(world, trip):
    handoff.context(world, trip)
    fields = {"source_ref": "answer:a05", "target_ref": "asset:p02", "provenance_value": L4}
    problem = refused(evidence_row, world, trip, status=Evidence.Status.VERIFIED, **fields)[0]
    assert problem["path"] == "$.status"
    kept = evidence_row(world, trip, status=Evidence.Status.VERIFIED, original_text=A05, **fields)
    assert kept.status == "verified"


def test_an_evidence_row_replaces_one_for_the_same_record_of_the_trip(world, trip):
    handoff.context(world, trip)
    first = evidence_row(world, trip)
    for changes in ({"target_ref": "asset:p01"}, {"supersedes": Evidence(pk=uuid.uuid4())}):
        problem = refused(evidence_row, world, trip, **({"supersedes": first} | changes))[0]
        assert (problem["path"], problem["code"]) == ("$.supersedes", "ref"), changes


def test_a_request_made_by_the_host_meets_the_contract_of_its_item(world, trip):
    handoff.context(world, trip)
    for changes, at in (
        ({"priority": "urgent"}, "$.priority"),
        ({"description": ""}, "$.description"),
        ({"visual_constraints": [1]}, "$.visual_constraints[0]"),
        ({"unmentioned": True}, "$.unmentioned"),
    ):
        problem = refused(catalog.create_request, trip, item_of(**changes), producer="host")[0]
        assert problem["path"] == at, changes
    picture = item_of("V01", "hero", {"asset_id": "asset:p01"})
    refused_activation = refused(
        catalog.create_request, trip, picture, producer="host", activation="later"
    )
    # ``activation`` is not on the wire: the problem names the request itself.
    assert (refused_activation[0]["path"], refused_activation[0]["code"]) == ("$", "activation")
    assert catalog.create_request(trip, picture, producer="host").status == RequestStatus.CANDIDATE
    # A request the host makes is not part of a model response: it has no
    # local ID, and that is not a missing member.
    del picture["local_id"]
    made = catalog.create_request(trip, picture, producer="host")
    assert made.status == RequestStatus.CANDIDATE and made.subject_ref == "asset:p01"
    # A request of a model response without its local ID is still refused.
    problem = refused(catalog.create_request, trip, picture, producer="L1")[0]
    assert (problem["path"], problem["code"]) == ("$.local_id", "local_id")


def test_a_text_asked_for_by_l1_to_l4_is_stored_only_through_knowledge(world, trip):
    handoff.context(world, trip)
    quote = item_of("T06", "quote", {"source_refs": ["answer:a05"], "text": A05})
    problem = refused(catalog.create_request, trip, quote, producer="L4")[0]
    assert (problem["path"], problem["code"]) == ("$.type", "text")
    checked = services.create_request(trip, quote, producer="L4")
    own = refused(catalog.add_text, checked, "Свой текст", provenance_value=L4)[0]
    assert own["path"] == "$"
    assert catalog.add_text(checked, A05, provenance_value=L4).text == A05
