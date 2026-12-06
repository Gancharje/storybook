"""The job of L2 for a trip, end to end against the stand-ins: on top of the
real job of L1 for the two photos of the handoff's example, what is stored
when an answer is accepted (the grouping with its snapshot of the input, the
topics, their members, the relations, the requests), and that a refused
answer, a moved revision or a photo without its analysis leave nothing behind.
The grouping itself is written once, down to a trigger.

The assets service and the gateway do not exist on this lane: ``tests.l1`` and
``tests.l2`` stand in for them. No model is called.
"""

import json
import threading
import uuid

import pytest
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.test import override_settings
from django.utils import timezone

from tests import handoff
from tests.l1 import MODEL as L1_MODEL
from tests.l1 import (
    P01,
    P02,
    Gateway,
    Photos,
    Task,
    codes,
    delete_trip,
    for_photo,
    move_on,
)
from tests.l2 import MODEL, Corpus, case, counts, cover, run
from travelbook.catalog.models import Producer
from travelbook.contracts.loader import PROMPT_DIR
from travelbook.contracts.parsing import NotAnObject
from travelbook.core import refs as registry
from travelbook.core.errors import ApiError
from travelbook.core.refs import Verdict
from travelbook.knowledge import analysis, grouping, l1_job, l2, l2_job, refs
from travelbook.knowledge.models import Grouping, PhotoAnalysis
from travelbook.trips import services as trips_services
from travelbook.trips.models import Trip

pytestmark = pytest.mark.django_db

ACCEPTED, FAILED = "accepted", "failed"
REFUSED = {"code": "invalid_output", "message": "Refused.", "problems": []}


@pytest.fixture(autouse=True)
def models_in_settings():
    """The settings name the models the stand-ins run under, as they name real
    ones: what the versions in force say is what the analyses were made under."""
    with override_settings(RUNWARE_MODEL_L1=L1_MODEL, RUNWARE_MODEL_L2=MODEL):
        yield


@pytest.fixture
def photos(monkeypatch):
    """The active photos of the test, and the stand-in for the assets service."""
    book = Photos()
    book.install(monkeypatch)
    return book


@pytest.fixture
def analysed(world, trip, photos, private_media):
    """The two photos of the handoff's example, each analysed by the real job
    of L1: what each analysis made, by local ID."""
    handoff.context(world, trip)
    made = []
    for ident, name in (("p01", "l1"), ("p02", "l1_second")):
        photos.add(trip, ident, root=private_media)
        made.append(
            l1_job.make_handler(Gateway(handoff.example(name)), model_id=L1_MODEL)(
                Task(trip, f"asset:{ident}")
            )
        )
    return made


def aliases(analysed) -> dict[str, str]:
    """The readable ids of the examples as the canonical ones of this trip."""
    return {
        local: canonical for result in analysed for local, canonical in result["local_ids"].items()
    }


def grouped(analysed) -> dict:
    """The grouping of the handoff's example, with the canonical references of
    the analyses of the trip."""
    return handoff.substitute(handoff.example("l2"), aliases(analysed))


def fixtured(analysed, name: str) -> dict:
    """A fixture of ``fixtures/handoff/l2`` with the canonical references."""
    return handoff.substitute(case(name), aliases(analysed))


def kept_of(trip) -> Grouping:
    """The accepted grouping of the trip."""
    return Grouping.objects.get(trip=trip, status=ACCEPTED)


def in_force(trip) -> l2.Versions:
    return l2.Versions.current(MODEL)


# --- What is stored when an answer is accepted ---------------------------------


def test_the_grouping_of_the_example_is_applied_on_top_of_the_two_analyses(analysed, trip):
    gateway = Gateway(grouped(analysed))
    result = run(trip, gateway)
    versions = l2.Versions.current(MODEL)
    kept = kept_of(trip)
    first, second = (PhotoAnalysis.objects.get(pk=item["analysis_id"]) for item in analysed)

    assert (kept.status, kept.revision.number, kept.failure) == (ACCEPTED, 1, None)
    assert (kept.model_id, kept.prompt_version, kept.config_version) == (
        versions.model_id,
        versions.prompt_version,
        versions.config_version,
    )
    assert kept.model_call_ids == [str(gateway.answers[0].model_call_id)]
    # The snapshot of the input, versioned: which accepted analysis each photo
    # was taken from -- identifiers only, never what was sent.
    found = grouping.snapshot(trip, analysis.versions_in_force())
    assert (
        kept.input_hash
        == found.input_hash(trip.language)
        == l2.snapshot_hash(found.photos, language="ru")
    )
    assert kept.snapshot == {
        "assets": [
            {"asset_id": P01, "analysis_id": str(first.id), "content_hash": first.content_hash},
            {"asset_id": P02, "analysis_id": str(second.id), "content_hash": second.content_hash},
        ],
        "mode": "whole",
        "chunks": [],
    }
    assert "Чашка" not in json.dumps(kept.snapshot)

    [food] = kept.topics.all()
    assert (food.title, food.summary, food.position, food.retracted) == (
        "Еда и напитки",
        "Кофе и уличная еда",
        0,
        False,
    )
    assert (food.trip, food.revision.number, food.grouping) == (trip, 1, kept)
    cup = aliases(analysed)["object:cup"]
    assert {(m.asset_ref, m.object_ref) for m in food.memberships.all()} == {
        (P01, ""),
        (P02, ""),
        (P01, cup),
    }
    assert {member.revision.number for member in food.memberships.all()} == {1}

    # The visual group request, with the local topic made canonical.
    asked = trip.component_requests.get(producer=Producer.L2)
    assert (asked.type, asked.role, asked.status, asked.revision.number) == (
        "V06",
        "header_art",
        "candidate",
        1,
    )
    assert asked.subject_ref == asked.scope_ref == asked.payload["topic_ref"] == f"topic:{food.id}"
    assert asked.payload["asset_ids"] == [P01, P02]
    assert (asked.source_refs, asked.description, asked.priority) == (
        [P01, P02],
        "Коллаж из двух исходных фото",
        "normal",
    )
    assert trip.component_requests.filter(producer=Producer.HOST).count() == 2  # the photos' own

    assert result == {
        "operation": "l2",
        "grouping_id": str(kept.id),
        "reused": False,
        "mode": "whole",
        "local_ids": {"topic:food": f"topic:{food.id}", "request:header": f"request:{asked.id}"},
    }
    assert "Еда" not in json.dumps(result)  # the job keeps identifiers, no text
    assert counts(trip) == (1, 3, 0, 1, 1, 0)


def test_what_the_model_is_asked_for_the_whole_corpus(analysed, trip):
    gateway = Gateway(grouped(analysed))
    run(trip, gateway)
    (asked,) = gateway.asked
    # The prompt sent is the two copied files, one after the other, and that is all.
    files = (PROMPT_DIR / "common.md").read_bytes() + (PROMPT_DIR / "l2.md").read_bytes()
    assert asked.system.encode("utf-8") == files
    assert "do not enforce a fixed taxonomy or chronology" in asked.system
    assert (asked.operation, asked.prompt_version, asked.selector, asked.images) == (
        "l2",
        l2.PROMPT_VERSION,
        l2.CORPUS,
        (),
    )
    context = json.loads(asked.user)
    assert context["language"] == "ru"
    assert [photo["asset_id"] for photo in context["photos"]] == [P01, P02]
    # What L1 saw of each photo, under the canonical references L1 made.
    known = aliases(analysed)
    [first, second] = context["photos"]
    assert first["observations"][0]["id"] == known["observation:ob1"]
    assert first["objects"][0]["id"] == known["object:cup"]
    assert second["objects"][0]["id"] == known["object:vendor"]
    assert "object:cup" not in asked.user  # a local ID of L1 is nobody's reference
    assert gateway.schemas == ["l2"]


def test_overlapping_topics_their_relation_and_two_requests_are_stored(analysed, trip):
    """AC06, PE-04: a photo in two topics, a relation between them that rests
    on what L1 saw, and the two requests the answer asked for."""
    gateway = Gateway(fixtured(analysed, "pe-04.json"))
    result = run(trip, gateway)
    kept = kept_of(trip)
    known = aliases(analysed)
    food, street = kept.topics.order_by("position")

    assert [(topic.title, topic.position) for topic in (food, street)] == [
        ("Еда и напитки", 0),
        ("Улица", 1),
    ]
    assert {(m.asset_ref, m.object_ref) for m in food.memberships.all()} == {
        (P01, ""),
        (P02, ""),
        (P01, known["object:cup"]),
    }
    assert {(m.asset_ref, m.object_ref) for m in street.memberships.all()} == {
        (P02, ""),
        (P02, known["object:vendor"]),
    }

    [relation] = trip.relation_set.all()
    assert (relation.kind, relation.left_ref, relation.right_ref) == (
        "context",
        f"topic:{food.id}",
        f"topic:{street.id}",
    )
    assert relation.source_refs == [P02, known["observation:ob2"]]
    assert (relation.description, relation.active, relation.grouping) == (
        "Уличная еда показана вместе с продавцом",
        True,
        kept,
    )

    header, vendor = trip.component_requests.filter(producer=Producer.L2).order_by(
        "created_at", "pk"
    )
    assert [(made.type, made.role, made.scope_ref) for made in (header, vendor)] == [
        ("V06", "header_art", f"topic:{food.id}"),
        ("V03", "detail", f"topic:{street.id}"),
    ]
    assert header.payload["topic_ref"] == f"topic:{food.id}"
    assert (vendor.subject_ref, vendor.payload["subject_ref"]) == (
        known["object:vendor"],
        known["object:vendor"],
    )
    assert set(result["local_ids"]) == {
        "topic:food",
        "topic:street",
        "request:header",
        "request:vendor",
    }
    assert counts(trip) == (2, 5, 1, 2, 1, 0)


# --- What is refused, and that nothing is stored then ---------------------------


def omitted(response: dict) -> dict:
    """``negative_cases.json`` N02 on the grouping of the example."""
    response["topics"][0]["asset_ids"] = [P01]
    return response


def outside(response: dict) -> dict:
    response["topics"][0]["asset_ids"].append("asset:somewhere_else")
    return response


def too_large(response: dict) -> dict:
    """201 topics: more than the contract allows."""
    response["topics"].extend(cover([P01], [[P01]] * 201)["topics"][1:])
    return response


REFUSED_OUTPUTS = [
    pytest.param(omitted, ("$.topics", "coverage"), id="N02-photo-in-no-topic"),
    pytest.param("pe-04_refused_uncovered.json", ("$.topics", "coverage"), id="PE-04-uncovered"),
    pytest.param(
        "pe-05_refused_foreign_object.json",
        ("$.topics[1].object_ids[0]", "object"),
        id="PE-05-object",
    ),
    pytest.param(
        "pe-05_refused_invented_place.json", ("$.requests[0].type", "type"), id="PE-05-place"
    ),
    pytest.param(
        "pe-05_refused_unshown_source.json",
        ("$.relations[0].source_refs[0]", "ref"),
        id="PE-05-answer-as-source",
    ),
    pytest.param(
        "pe-05_refused_outside_topic.json",
        ("$.requests[0].payload.asset_ids[0]", "scope"),
        id="PE-05-outside-topic",
    ),
    pytest.param(outside, ("$.topics[0].asset_ids[2]", "ref"), id="photo-outside-corpus"),
    pytest.param(too_large, ("$.topics", "length"), id="too-large-to-be-complete"),
    pytest.param(b'{"topics": [{"local_id": "food", "title": "Eda', None, id="cut-json"),
]


@pytest.mark.parametrize(("output", "refused"), REFUSED_OUTPUTS)
def test_a_refused_output_is_rejected_and_nothing_is_stored(analysed, trip, output, refused):
    """AC06: a missing photo, an out-of-scope object, invented metadata and an
    output too large to be complete each fail safely: the whole output is
    refused, a failure is kept for the trip, and no topic exists."""
    if isinstance(output, str):
        output = fixtured(analysed, output)
    elif isinstance(output, bytes):
        pass
    else:
        output = output(grouped(analysed))
    gateway = Gateway(output)
    with pytest.raises((ApiError, NotAnObject)) as caught:
        run(trip, gateway)
    assert gateway.calls == 1
    [kept] = Grouping.objects.filter(trip=trip)
    assert kept.status == FAILED and kept.snapshot is None
    assert kept.input_hash == grouping.snapshot(trip, analysis.versions_in_force()).input_hash("ru")
    assert kept.model_call_ids == []  # nothing that counts was answered
    if refused is None:
        assert isinstance(caught.value, NotAnObject)
        assert kept.failure["code"] == "invalid_output"
        assert kept.failure["problems"] == [problem.as_json() for problem in caught.value.problems]
    else:
        error = caught.value
        assert (error.code, error.status) == ("invalid_contract", 422)
        assert kept.failure["code"] == "invalid_contract"
        assert refused in codes(kept.failure["problems"])
    assert counts(trip) == (0, 0, 0, 0, 0, 1)


def test_a_refused_output_keeps_nothing_of_the_topics(analysed, trip):
    """The kept failure names where the output was wrong, never the output."""
    with pytest.raises(ApiError):
        run(trip, Gateway(omitted(grouped(analysed))))
    [kept] = Grouping.objects.filter(trip=trip)
    assert codes(kept.failure["problems"]) == [
        ("$.topics", "coverage"),
        ("$.requests[0].source_refs[1]", "scope"),
        ("$.requests[0].payload.asset_ids[1]", "scope"),
    ]
    assert kept.failure["problems"][0]["message"].endswith("asset:p02")
    assert "Еда" not in json.dumps(kept.failure) and "Коллаж" not in json.dumps(kept.failure)


# --- Nothing is paid for a result that could not be written ----------------------


def apply_directly(trip, response, **changes) -> grouping.Applied:
    """``knowledge.grouping.apply`` as the job calls it, without the job;
    ``changes`` replace what the job would have given."""
    given = {
        "model_call_ids": [uuid.uuid4()],
        "model_id": MODEL,
        "prompt_version": l2.PROMPT_VERSION,
        "config_version": l2.config_version(MODEL),
    } | changes
    return grouping.apply(trip, response, **given)


def test_the_service_does_not_trust_a_caller_to_have_validated_the_output(analysed, trip):
    with pytest.raises(ApiError) as caught:
        apply_directly(trip, omitted(grouped(analysed)))
    assert (caught.value.code, caught.value.status) == ("invalid_contract", 422)
    assert ("$.topics", "coverage") in codes(caught.value.details["problems"])
    assert counts(trip) == (0, 0, 0, 0, 0, 0)


def test_the_output_is_checked_against_what_the_trip_holds(analysed, trip):
    """Not against a corpus a caller claims: the grouping of the example is
    refused for another corpus, whoever says it was shown."""
    response = handoff.substitute(grouped(analysed), {P01: "asset:nobody", P02: "asset:noone"})
    with pytest.raises(ApiError) as caught:
        apply_directly(trip, response)
    found = {(problem["path"], problem["code"]) for problem in caught.value.details["problems"]}
    assert ("$.topics", "coverage") in found and ("$.topics[0].asset_ids[0]", "ref") in found
    assert counts(trip) == (0, 0, 0, 0, 0, 0)


def test_a_grouping_names_the_calls_that_made_it(analysed, trip):
    with pytest.raises(ValueError, match="names the calls"):
        apply_directly(trip, grouped(analysed), model_call_ids=[])
    assert Grouping.objects.count() == 0


def test_a_second_run_for_the_same_photos_and_versions_makes_no_call_and_no_second_record(
    analysed, trip
):
    """AC04: a duplicate delivery creates no duplicate grouping."""
    gateway = Gateway(grouped(analysed))
    first = run(trip, gateway)
    before = counts(trip)
    second = run(trip, gateway)
    assert gateway.calls == 1
    assert second["grouping_id"] == first["grouping_id"]
    assert (first["reused"], second["reused"]) == (False, True)
    assert second["local_ids"] == {} and second["mode"] == "whole"
    assert counts(trip) == before == (1, 3, 0, 1, 1, 0)
    assert Grouping.objects.filter(trip=trip).count() == 1


def test_a_grouping_of_an_earlier_revision_counts_for_a_later_one(analysed, trip):
    """The trip moves on and the photos and their analyses are the same: the
    grouping of the first revision is the one in force, and nothing is paid."""
    gateway = Gateway(grouped(analysed))
    first = run(trip, gateway)
    number = move_on(trip)
    again = run(trip, gateway, revision=number)
    assert gateway.calls == 1 and again["grouping_id"] == first["grouping_id"]
    assert Grouping.objects.get(pk=first["grouping_id"]).revision.number == 1
    [topic] = grouping.topics_in_force(trip)
    assert topic.revision.number == 1
    assert registry.resolve(trip.id, refs.topic_ref(topic), revision=number).verdict is (
        Verdict.RESOLVED
    )


def test_under_other_versions_the_photos_are_grouped_again_and_the_new_topics_take_the_place(
    analysed, trip, monkeypatch
):
    """A correction is a new record: another prompt version groups the photos
    again; the topics and the relation of the earlier grouping are no longer in
    force, and their records stay."""
    baseline = l2.PROMPT_VERSION
    first = run(trip, Gateway(fixtured(analysed, "pe-04.json")))
    monkeypatch.setattr(l2, "PROMPT_VERSION", "f" * 64)
    second = run(trip, Gateway(fixtured(analysed, "pe-04.json")))
    assert second["grouping_id"] != first["grouping_id"] and second["reused"] is False
    old, new = (Grouping.objects.get(pk=item["grouping_id"]) for item in (first, second))
    assert (old.prompt_version, new.prompt_version) == (baseline, "f" * 64)
    assert [
        (topic.retracted, topic.grouping) for topic in trip.topic_set.order_by("created_at")
    ] == [
        (True, old),
        (True, old),
        (False, new),
        (False, new),
    ]
    assert [(r.active, r.grouping) for r in trip.relation_set.order_by("created_at")] == [
        (False, old),
        (True, new),
    ]
    assert {topic.pk for topic in grouping.topics_in_force(trip)} == {
        topic.pk for topic in new.topics.all()
    }
    assert registry.resolve(trip.id, refs.topic_ref(old.topics.first()), revision=1).verdict is (
        Verdict.INACTIVE
    )
    assert registry.resolve(trip.id, refs.topic_ref(new.topics.first()), revision=1).verdict is (
        Verdict.RESOLVED
    )
    assert counts(trip) == (4, 10, 2, 4, 2, 0)

    # Back under the first version, that grouping is found again: no call, and
    # its topics and its relation are the ones in force.
    monkeypatch.setattr(l2, "PROMPT_VERSION", baseline)
    third = run(trip, Gateway())
    assert third["grouping_id"] == first["grouping_id"] and third["reused"] is True
    assert [topic.retracted for topic in trip.topic_set.order_by("created_at")] == [
        False,
        False,
        True,
        True,
    ]
    assert [r.active for r in trip.relation_set.order_by("created_at")] == [True, False]
    assert counts(trip) == (4, 10, 2, 4, 2, 0)


def test_a_changed_corpus_is_grouped_again_and_the_earlier_topics_take_no_part(
    analysed, trip, photos, world, private_media
):
    """A photo is added and analysed: the corpus is another input, and the
    grouping of the three photos takes the place of the grouping of two."""
    first = run(trip, Gateway(grouped(analysed)))
    world.add("asset", "p03", trip)
    photos.add(trip, "p03", root=private_media)
    l1_job.make_handler(Gateway(for_photo(handoff.example("l1"), "asset:p03")), model_id=L1_MODEL)(
        Task(trip, "asset:p03")
    )
    second = run(trip, Gateway(cover([P01, P02, "asset:p03"])))
    assert second["grouping_id"] != first["grouping_id"]
    in_force = grouping.topics_in_force(trip)
    assert [(topic.title, len(topic.members)) for topic in in_force] == [("Тема 0", 3)]
    assert {member.asset_ref for member in in_force[0].members} == {P01, P02, "asset:p03"}
    assert [topic.retracted for topic in trip.topic_set.order_by("created_at")] == [True, False]
    assert grouping.latest(trip).snapshot["assets"][2]["asset_id"] == "asset:p03"
    assert Grouping.objects.filter(trip=trip, status=ACCEPTED).count() == 2


def test_the_database_refuses_a_second_accepted_grouping_for_the_same_input_and_versions(
    analysed, trip
):
    run(trip, Gateway(grouped(analysed)))
    [kept] = Grouping.objects.filter(trip=trip)
    with pytest.raises(IntegrityError), transaction.atomic():
        Grouping.objects.create(
            trip=trip,
            revision=kept.revision,
            status=ACCEPTED,
            input_hash=kept.input_hash,
            model_call_ids=[str(uuid.uuid4())],
            model_id=MODEL,
            prompt_version=kept.prompt_version,
            config_version=kept.config_version,
            snapshot=kept.snapshot,
        )
    assert counts(trip) == (1, 3, 0, 1, 1, 0)


def test_a_result_made_for_a_revision_that_moved_on_is_discarded(analysed, trip):
    """The person changed the trip while the model was working: the answer is
    not stored, not even as a failure."""

    def edit_meanwhile(prompt):
        move_on(trip)
        return grouped(analysed)

    gateway = Gateway(edit_meanwhile)
    with pytest.raises(ApiError) as caught:
        run(trip, gateway)
    assert (caught.value.code, caught.value.status, caught.value.retryable) == (
        "conflict",
        409,
        False,
    )
    assert caught.value.details == {"revision": 2, "expected_revision": 1}
    assert gateway.calls == 1
    assert Grouping.objects.filter(trip=trip).count() == 0


def test_a_job_made_for_a_revision_that_is_not_in_force_makes_no_call(analysed, trip):
    gateway = Gateway(grouped(analysed))
    with pytest.raises(ApiError) as caught:
        run(trip, gateway, revision=2)
    assert (caught.value.code, caught.value.details) == (
        "conflict",
        {"revision": 1, "expected_revision": 2},
    )
    assert gateway.calls == 0 and Grouping.objects.count() == 0


def test_a_deleted_trip_takes_no_result(analysed, trip):
    Trip.objects.filter(pk=trip.pk).update(active=False, deleted_at=timezone.now())
    gateway = Gateway(grouped(analysed))
    with pytest.raises(ApiError) as caught:
        run(trip, gateway)
    assert caught.value.status == 409 and gateway.calls == 0
    assert Grouping.objects.count() == 0


def test_the_barrier_of_l1_blocks_l2_when_an_analysis_is_missing(world, trip, photos):
    """AC04: 17 of 18 do not go on. The job of L2 makes no call and keeps
    nothing: what has to run is the analysis of the photo that lacks one."""
    Corpus(world, trip, photos, 17)
    photos.add(trip, "a017")  # the eighteenth photo, not analysed
    world.add("asset", "a017", trip)
    gateway = Gateway(cover([f"asset:a{number:03d}" for number in range(18)]))
    with pytest.raises(analysis.AnalysisBlocked) as caught:
        run(trip, gateway)
    assert (caught.value.code, caught.value.status) == ("analysis_incomplete", 409)
    assert (caught.value.details["total"], caught.value.details["accepted"]) == (18, 17)
    assert caught.value.details["pending"] == ["asset:a017"]
    assert gateway.calls == 0
    assert Grouping.objects.filter(trip=trip).count() == 0


def test_a_corpus_that_fits_no_call_fails_with_that_reason_and_nothing_is_stored(analysed, trip):
    """Fail rather than silent truncation: the photos are not shortened and
    not left out; the attempt fails, and says why."""
    with override_settings(L2_INPUT_TOKENS=600), pytest.raises(l2.DoesNotFit) as caught:
        run(trip, Gateway(grouped(analysed)))
    assert (caught.value.code, caught.value.status) == ("context_exceeded", 422)
    [kept] = Grouping.objects.filter(trip=trip)
    assert kept.status == FAILED and kept.failure == {
        "code": "context_exceeded",
        "message": caught.value.message,
        "problems": [],
    }
    assert counts(trip) == (0, 0, 0, 0, 0, 1)


def test_the_reason_of_an_unexpected_failure_names_its_class_and_never_its_text(analysed, trip):
    with pytest.raises(RuntimeError):
        run(trip, Gateway(RuntimeError("a secret-key-abc in the message")))
    [kept] = Grouping.objects.filter(trip=trip)
    assert kept.failure == {
        "code": "internal_error",
        "message": "The photos could not be grouped.",
        "problems": [],
        "exception": "RuntimeError",
    }
    assert "secret-key" not in json.dumps(kept.failure)


def test_what_the_validators_accept_is_what_the_services_store(analysed, trip):
    """An artifact asked from a photo for an object that lies in another: the
    validators say so before the call counts, and the failure kept names the
    same problems."""
    response = grouped(analysed)
    cup = aliases(analysed)["object:cup"]
    response["requests"] = [
        {
            "local_id": "r1",
            "type": "V12",
            "role": "artifact",
            "subject_ref": cup,
            "scope_ref": P02,
            "source_refs": [P02],
            "description": "Артефакт",
            "visual_constraints": [],
            "priority": "normal",
            "payload": {"asset_id": P02, "object_ref": cup},
        }
    ]
    shown = l2.shown_of(grouping.snapshot(trip, analysis.versions_in_force()).photos)
    problems = list(l2_job.make_validator(trip, 1, shown)(response))
    assert problems
    with pytest.raises(ApiError):
        run(trip, Gateway(response))
    [kept] = Grouping.objects.filter(trip=trip)
    assert [(problem.path, problem.code) for problem in problems] == codes(kept.failure["problems"])
    assert counts(trip) == (0, 0, 0, 0, 0, 1)


# --- What is in force ------------------------------------------------------------


def test_nothing_is_in_force_before_the_first_grouping_and_the_barrier_says_so(analysed, trip):
    assert grouping.grouping_in_force(trip, in_force(trip)) is None
    with pytest.raises(grouping.GroupingBlocked) as caught:
        grouping.barrier(trip, in_force(trip))
    assert (caught.value.code, caught.value.details) == ("not_grouped", {"reason": "missing"})


def test_after_a_photo_is_added_the_grouping_is_stale_until_the_photos_are_grouped_again(
    analysed, trip, photos, world, private_media
):
    first = run(trip, Gateway(grouped(analysed)))
    number = move_on(trip)
    versions = in_force(trip)
    # The same photos and analyses in a later revision: still the one in force.
    assert grouping.barrier(trip, versions).pk == uuid.UUID(first["grouping_id"])
    # A photo is added: its analysis comes first.
    photos.add(trip, "p03", root=private_media)
    world.add("asset", "p03", trip)
    with pytest.raises(analysis.AnalysisBlocked):
        grouping.barrier(trip, versions)
    l1_job.make_handler(Gateway(for_photo(handoff.example("l1"), "asset:p03")), model_id=L1_MODEL)(
        Task(trip, "asset:p03", revision=number)
    )
    # Analysed, but not grouped with the others: a later role does not start.
    assert grouping.grouping_in_force(trip, versions) is None
    with pytest.raises(grouping.GroupingBlocked) as caught:
        grouping.barrier(trip, versions)
    assert (caught.value.code, caught.value.details) == ("grouping_stale", {"reason": "stale"})
    # Grouped again, for the three photos this time: the grouping of two stays
    # on record and takes no part.
    third = run(trip, Gateway(cover([P01, P02, "asset:p03"])), revision=number)
    assert third["grouping_id"] != first["grouping_id"] and third["reused"] is False
    regrouped = Grouping.objects.get(pk=third["grouping_id"])
    assert grouping.barrier(trip, versions) == regrouped
    assert grouping.grouping_in_force(trip, versions) == regrouped
    assert [topic.retracted for topic in trip.topic_set.order_by("created_at")] == [True, False]


def test_only_an_accepted_grouping_of_the_trip_is_put_in_force(analysed, trip):
    kept = apply_directly(trip, grouped(analysed)).grouping
    failed = grouping.record_failure(
        trip, model_id=MODEL, prompt_version="a" * 64, config_version="b" * 64, failure=REFUSED
    )
    for wrong in (failed, Grouping(id=uuid.uuid4())):
        with pytest.raises(ValueError, match="only an accepted grouping"):
            grouping.in_force(trip, wrong)
    assert grouping.in_force(trip, kept) is False  # already the one in force: nothing written


# --- Two writers at once ----------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_a_job_delivered_twice_after_the_model_answered_stores_one_grouping(world, trip, photos):
    """AC04: duplicate delivery, with both workers already back from the
    model with the same answer. One grouping is stored, once."""
    Corpus(world, trip, photos, 3)
    both_back = threading.Barrier(2)

    def answer(prompt):
        both_back.wait(timeout=30)
        return cover([photo["asset_id"] for photo in json.loads(prompt.user)["photos"]])

    outcome = {}

    def attempt(name):
        try:
            outcome[name] = run(trip, Gateway(answer))
        except Exception as error:  # reported by the assertions below
            outcome[name] = error
        finally:
            # Each thread has its own connection; the test's teardown needs them closed.
            connection.close()

    workers = [threading.Thread(target=attempt, args=(name,)) for name in ("first", "second")]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(60)
    assert not any(worker.is_alive() for worker in workers)

    [kept, other] = outcome.values()
    assert not isinstance(kept, BaseException), outcome
    assert kept["grouping_id"] == other["grouping_id"]
    assert sorted([kept["reused"], other["reused"]]) == [False, True]
    assert counts(trip) == (1, 3, 0, 0, 1, 0)


# --- The grouping is written once --------------------------------------------------


def a_row(trip, revision=None, **changes) -> Grouping:
    fields = {
        "trip": trip,
        "revision": revision or trips_services.revision_in_force(trip),
        "status": ACCEPTED,
        "input_hash": "a" * 64,
        "model_call_ids": [str(uuid.uuid4())],
        "model_id": MODEL,
        "prompt_version": l2.PROMPT_VERSION,
        "config_version": l2.config_version(MODEL),
        "snapshot": {"assets": [], "mode": "whole", "chunks": []},
    }
    return Grouping.objects.create(**(fields | changes))


def test_a_grouping_is_written_once_by_the_model(world, trip):
    row = a_row(trip)
    row.status = FAILED
    with pytest.raises(RuntimeError, match="written once"):
        row.save()
    with pytest.raises(RuntimeError, match="not removed on its own"):
        row.delete()
    with pytest.raises(RuntimeError, match="written once"):
        Grouping.objects.filter(pk=row.pk).update(status=FAILED)
    with pytest.raises(RuntimeError, match="written once"):
        Grouping.objects.bulk_update([row], ["status"])
    assert Grouping.objects.get(pk=row.pk).status == ACCEPTED


def test_the_database_refuses_to_change_or_remove_a_grouping(world, trip):
    row = a_row(trip)
    with (
        pytest.raises(DatabaseError, match="evidence"),
        transaction.atomic(),
        connection.cursor() as cursor,
    ):
        cursor.execute(
            "UPDATE knowledge_grouping SET status = %s WHERE id = %s", ["failed", row.pk]
        )
    with (
        pytest.raises(DatabaseError, match="evidence"),
        transaction.atomic(),
        connection.cursor() as cursor,
    ):
        cursor.execute("DELETE FROM knowledge_grouping WHERE id = %s", [row.pk])
    assert Grouping.objects.get(pk=row.pk).status == ACCEPTED


def test_groupings_leave_only_with_a_trip_that_was_deleted(analysed, trip):
    run(trip, Gateway(grouped(analysed)))
    assert counts(trip) == (1, 3, 0, 1, 1, 0)
    with pytest.raises(DatabaseError, match="evidence"), transaction.atomic():
        Trip.objects.filter(pk=trip.pk).delete()  # the trip still exists
    delete_trip(trip)
    assert Grouping.objects.count() == 0 and trip.topic_set.count() == 0


def test_the_database_refuses_a_grouping_that_is_not_shaped(world, trip):
    good = a_row(trip)
    base = {field.name: getattr(good, field.name) for field in Grouping._meta.fields}
    for name in ("id", "created_at"):
        base.pop(name)
    for change in (
        {"status": "done"},
        {"input_hash": "xyz"},
        {"prompt_version": "xyz"},
        {"config_version": "xyz"},
        {"model_id": ""},
        {"snapshot": None},
        {"snapshot": []},
        {"failure": {"code": "x"}},
        {"failure": []},
        {"model_call_ids": {}},
        {"model_call_ids": []},
        {"status": FAILED, "failure": None},
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            Grouping.objects.create(**(base | change))

    # A failed attempt is a row of its own: a reason, and no call or input
    # when nothing was sent.
    failed = a_row(
        trip,
        status=FAILED,
        snapshot=None,
        model_call_ids=[],
        input_hash="",
        failure={"code": "invalid_output", "message": "…", "problems": []},
    )
    assert (failed.status, failed.failure["code"]) == (FAILED, "invalid_output")
    assert Grouping.objects.count() == 2
