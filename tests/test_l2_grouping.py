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
from tests.l2 import (
    MODEL,
    Corpus,
    Model,
    answering,
    budget_of,
    case,
    counts,
    cover,
    failed_of,
    held,
    ref_of,
    run,
    runs_the_handler,
)
from tests.l2 import models_in_settings as models_in_settings
from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from travelbook.catalog.models import Producer
from travelbook.contracts.loader import PROMPT_DIR
from travelbook.core import refs as registry
from travelbook.core.errors import ApiError
from travelbook.core.refs import Verdict
from travelbook.knowledge import analysis, grouping, l1_job, l2, l2_job, refs, services
from travelbook.knowledge.models import Grouping, PhotoAnalysis
from travelbook.trips import services as trips_services
from travelbook.trips.models import Trip

pytestmark = pytest.mark.django_db

ACCEPTED, FAILED = "accepted", "failed"
REFUSED = {"code": "invalid_output", "message": "Refused.", "problems": []}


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


@runs_the_handler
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


@runs_the_handler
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


@runs_the_handler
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
@runs_the_handler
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
    with pytest.raises(ApiError) as caught:
        run(trip, gateway)
    assert gateway.calls == 1
    [kept] = Grouping.objects.filter(trip=trip)
    assert kept.status == FAILED and kept.snapshot is None
    assert kept.input_hash == grouping.snapshot(trip, analysis.versions_in_force()).input_hash("ru")
    assert kept.model_call_ids == []  # nothing that counts was answered
    if refused is None:
        # An output that is not one JSON object is a refusal, not a failure to
        # run again: the runner is given the 422 a refused answer is given, so
        # that it does not pay for the same cut output once more.
        error = caught.value
        assert (error.code, error.status, error.retryable) == ("invalid_output", 422, False)
        assert kept.failure["code"] == "invalid_output"
        assert kept.failure["problems"] == error.details["problems"]
    else:
        error = caught.value
        assert (error.code, error.status) == ("invalid_contract", 422)
        assert kept.failure["code"] == "invalid_contract"
        assert refused in codes(kept.failure["problems"])
    assert counts(trip) == (0, 0, 0, 0, 0, 1)


@runs_the_handler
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


@runs_the_handler
def test_the_service_does_not_trust_a_caller_to_have_validated_the_output(analysed, trip):
    with pytest.raises(ApiError) as caught:
        apply_directly(trip, omitted(grouped(analysed)))
    assert (caught.value.code, caught.value.status) == ("invalid_contract", 422)
    assert ("$.topics", "coverage") in codes(caught.value.details["problems"])
    assert counts(trip) == (0, 0, 0, 0, 0, 0)


@runs_the_handler
def test_the_output_is_checked_against_what_the_trip_holds(analysed, trip):
    """Not against a corpus a caller claims: the grouping of the example is
    refused for another corpus, whoever says it was shown."""
    response = handoff.substitute(grouped(analysed), {P01: "asset:nobody", P02: "asset:noone"})
    with pytest.raises(ApiError) as caught:
        apply_directly(trip, response)
    found = {(problem["path"], problem["code"]) for problem in caught.value.details["problems"]}
    assert ("$.topics", "coverage") in found and ("$.topics[0].asset_ids[0]", "ref") in found
    assert counts(trip) == (0, 0, 0, 0, 0, 0)


@runs_the_handler
def test_a_grouping_names_the_calls_that_made_it(analysed, trip):
    with pytest.raises(ValueError, match="names the calls"):
        apply_directly(trip, grouped(analysed), model_call_ids=[])
    assert Grouping.objects.count() == 0


@runs_the_handler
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


@runs_the_handler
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


@runs_the_handler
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


@runs_the_handler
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


@runs_the_handler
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


@runs_the_handler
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


@runs_the_handler
def test_a_job_made_for_a_revision_that_is_not_in_force_makes_no_call(analysed, trip):
    gateway = Gateway(grouped(analysed))
    with pytest.raises(ApiError) as caught:
        run(trip, gateway, revision=2)
    assert (caught.value.code, caught.value.details) == (
        "conflict",
        {"revision": 1, "expected_revision": 2},
    )
    assert gateway.calls == 0 and Grouping.objects.count() == 0


# --- Between two paid calls -------------------------------------------------------


@runs_the_handler
def test_an_edit_between_two_chunks_stops_the_job_before_the_next_call(world, trip, photos):
    """The revision is read again under the lock of the trip row before every
    call: an edit of the trip while a chunk was on its way stops the job
    before the second call is paid for, and nothing is kept (ADR-0038)."""
    Corpus(world, trip, photos, 12)
    moved = False

    def edit_meanwhile(prompt):
        nonlocal moved
        if not moved:
            move_on(trip)
            moved = True
        return cover(held(prompt))

    gateway = Model(answering(chunk=edit_meanwhile))
    with (
        override_settings(L2_INPUT_TOKENS=budget_of(trip, parts=3)),
        pytest.raises(ApiError) as caught,
    ):
        run(trip, gateway)
    assert (caught.value.code, caught.value.status, caught.value.retryable) == (
        "conflict",
        409,
        False,
    )
    assert caught.value.details == {"revision": 2, "expected_revision": 1}
    assert gateway.calls == 1
    assert Grouping.objects.filter(trip=trip).count() == 0


@runs_the_handler
def test_a_plan_of_more_chunks_than_allowed_is_refused_before_the_first_call(world, trip, photos):
    """Nothing caps the number of calls a plan would be paid for but
    ``L2_MAX_CHUNKS``: a corpus that needs more chunks than it allows fails
    with that reason before the first call, and nothing is cut to fit."""
    Corpus(world, trip, photos, 12)
    gateway = Gateway()
    with (
        override_settings(L2_INPUT_TOKENS=budget_of(trip, parts=3), L2_MAX_CHUNKS=2),
        pytest.raises(l2_job.TooManyChunks) as caught,
    ):
        run(trip, gateway)
    assert (caught.value.code, caught.value.status, caught.value.retryable) == (
        "too_many_chunks",
        422,
        False,
    )
    assert caught.value.details == {"chunks": 3, "allowed": 2}
    assert gateway.calls == 0
    kept = failed_of(trip)
    assert (kept.failure["code"], kept.model_call_ids, kept.input_hash == "") == (
        "too_many_chunks",
        [],
        True,
    )
    assert counts(trip) == (0, 0, 0, 0, 0, 1)


@runs_the_handler
def test_a_deleted_trip_takes_no_result(analysed, trip):
    Trip.objects.filter(pk=trip.pk).update(active=False, deleted_at=timezone.now())
    gateway = Gateway(grouped(analysed))
    with pytest.raises(ApiError) as caught:
        run(trip, gateway)
    assert caught.value.status == 409 and gateway.calls == 0
    assert Grouping.objects.count() == 0


@runs_the_handler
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


@runs_the_handler
def test_a_removed_photo_drops_out_of_the_barrier(world, trip, photos):
    """A photo the person removed is no longer one the barrier waits for, and
    no longer one the corpus holds: what is grouped is what the trip holds
    now."""
    corpus = Corpus(world, trip, photos, 3)
    run(trip, Gateway(cover([ref_of(0), ref_of(1), ref_of(2)])))
    photos.remove(trip, corpus.assets[1])
    # The barrier of L1 passes without it: a removed photo waits no more.
    found = grouping.snapshot(trip, analysis.versions_in_force())
    assert [entry["asset_id"] for entry in found.photos] == [ref_of(0), ref_of(2)]
    # And the grouping of three is not the one in force: a later role waits.
    with pytest.raises(grouping.GroupingBlocked) as caught:
        grouping.barrier(trip, in_force(trip))
    assert caught.value.details == {"reason": "stale", "photos": 2}
    # The two that are left are grouped as a corpus of two.
    run(trip, Gateway(cover([ref_of(0), ref_of(2)])))
    [old, kept] = Grouping.objects.filter(trip=trip, status=ACCEPTED).order_by("created_at")
    assert [item["asset_id"] for item in kept.snapshot["assets"]] == [ref_of(0), ref_of(2)]
    assert [topic.retracted for topic in (old.topics.first(), kept.topics.first())] == [
        True,
        False,
    ]
    assert counts(trip) == (2, 5, 0, 0, 2, 0)


@runs_the_handler
def test_a_corpus_that_fits_no_call_fails_with_that_reason_and_nothing_is_stored(analysed, trip):
    """Fail rather than silent truncation: the photos are not shortened and
    not left out; nothing is paid, and the attempt fails, saying the setting
    that caused it."""
    gateway = Gateway(grouped(analysed))
    with override_settings(L2_INPUT_TOKENS=600), pytest.raises(l2.DoesNotFit) as caught:
        run(trip, gateway)
    assert gateway.calls == 0
    assert (caught.value.code, caught.value.status) == ("context_exceeded", 422)
    assert "L2_INPUT_TOKENS" in caught.value.message
    [kept] = Grouping.objects.filter(trip=trip)
    assert kept.status == FAILED and kept.failure == {
        "code": "context_exceeded",
        "message": caught.value.message,
        "problems": [],
    }
    assert counts(trip) == (0, 0, 0, 0, 0, 1)


@runs_the_handler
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


@runs_the_handler
def test_the_handler_refuses_to_pay_inside_a_transaction(analysed, trip):
    """The paid calls are made outside any transaction (spec/01): asked from
    inside one, the handler says so before any call, whoever entered it. The
    transaction of the caller is broken by the refusal, not used."""
    gateway = Gateway(grouped(analysed))
    with pytest.raises(RuntimeError, match="outside any transaction"), transaction.atomic():
        run(trip, gateway)
    assert gateway.calls == 0
    assert Grouping.objects.count() == 0


@runs_the_handler
def test_a_second_attempt_is_kept_on_the_grouping(
    analysed, trip, monkeypatch, photos, world, private_media
):
    """``attempts > 1``: the attempt of the job is what the service is given,
    the grouping keeps it on its row when there was more than one -- not as
    part of what identifies a grouping --, and the first attempt is not kept
    (ADR-0038)."""
    seen = {}
    real = grouping.apply

    def apply_spy(trip_, response, **given):
        seen["attempt"] = given.get("attempt")
        return real(trip_, response, **given)

    monkeypatch.setattr(grouping, "apply", apply_spy)
    first = run(trip, Gateway(grouped(analysed)), attempts=3)
    assert seen["attempt"] == 3
    [kept] = Grouping.objects.filter(trip=trip, status=ACCEPTED)
    assert (str(kept.id), kept.attempt) == (first["grouping_id"], 3)
    named = grouping._provenance(
        model_call_id=uuid.uuid4(),
        model_id=MODEL,
        prompt_version="a" * 64,
        input_hash="b" * 64,
        attempt=3,
    )
    assert named["attempt"] == "3"
    assert "attempt" not in grouping._provenance(
        model_call_id=uuid.uuid4(),
        model_id=MODEL,
        prompt_version="a" * 64,
        input_hash="b" * 64,
        attempt=1,
    )
    # Another input, made in the first attempt: its grouping names no attempt.
    world.add("asset", "p03", trip)
    photos.add(trip, "p03", root=private_media)
    l1_job.make_handler(Gateway(for_photo(handoff.example("l1"), "asset:p03")), model_id=L1_MODEL)(
        Task(trip, "asset:p03")
    )
    second = run(trip, Gateway(cover([P01, P02, "asset:p03"])))
    assert seen["attempt"] == 1
    other = Grouping.objects.get(pk=second["grouping_id"])
    assert other.pk != kept.pk and other.attempt is None


@runs_the_handler
def test_a_failed_attempt_keeps_its_number(analysed, trip):
    """A failed attempt is a row of its own that keeps the number of the
    attempt that failed, as an accepted grouping keeps its: a third failed
    attempt does not read like a first (ADR-0038)."""
    with pytest.raises(ApiError):
        run(trip, Gateway(omitted(grouped(analysed))), attempts=3)
    [kept] = Grouping.objects.filter(trip=trip, status=FAILED)
    assert (kept.status, kept.attempt, kept.failure["code"]) == (FAILED, 3, "invalid_contract")
    with pytest.raises(ApiError):
        run(trip, Gateway(omitted(grouped(analysed))))
    [first] = Grouping.objects.filter(trip=trip, status=FAILED).order_by("created_at")[1:]
    assert first.attempt is None


@runs_the_handler
def test_an_attempt_number_the_column_cannot_hold_is_not_kept(analysed, trip):
    """A number past what the ``attempt`` column holds is not kept, on an
    accepted grouping as on a failed one, and not in the provenance either
    (review v4, Q2); the last number the column holds is kept."""
    assert grouping.attempt_kept(2) == 2
    assert grouping.attempt_kept(grouping.MAX_KEPT_ATTEMPT) == grouping.MAX_KEPT_ATTEMPT
    assert grouping.attempt_kept(1) is None
    assert grouping.attempt_kept(0) is None
    assert grouping.attempt_kept(grouping.MAX_KEPT_ATTEMPT + 1) is None
    assert grouping.attempt_kept(True) is None
    assert grouping.attempt_kept(None) is None
    versions = {
        "model_id": MODEL,
        "prompt_version": "a" * 64,
        "config_version": "c" * 64,
    }
    kept = grouping.record_failure(
        trip,
        failure={"code": "invalid_output", "message": "Refused.", "problems": []},
        attempt=grouping.MAX_KEPT_ATTEMPT + 1,
        **versions,
    )
    assert kept.attempt is None
    over = grouping.MAX_KEPT_ATTEMPT + 1
    with pytest.raises(ApiError):
        run(trip, Gateway(omitted(grouped(analysed))), attempts=over, max_attempts=over + 1)
    [failed] = Grouping.objects.filter(trip=trip, status=FAILED, failure__code="invalid_contract")
    assert (failed.attempt, failed.failure["code"]) == (None, "invalid_contract")
    second = run(trip, Gateway(grouped(analysed)), attempts=over, max_attempts=over + 1)
    accepted = Grouping.objects.get(pk=second["grouping_id"])
    assert accepted.attempt is None


@runs_the_handler
def test_a_job_past_the_cap_of_attempts_pays_for_no_new_call(analysed, trip):
    """The runner caps the delivered attempts of a job (``max_attempts``): a
    delivery past it is not the runner's own, and the handler pays for no new
    call there (review v4, Q2). Nothing is kept for it: it is not a failure of
    the grouping."""
    gateway = Gateway(omitted(grouped(analysed)))
    with pytest.raises(ApiError) as caught:
        run(trip, gateway, attempts=5, max_attempts=4)
    assert (caught.value.code, caught.value.status) == ("attempt_over_cap", 422)
    assert caught.value.details == {"attempts": 5, "max_attempts": 4}
    assert gateway.calls == 0
    assert counts(trip) == (0, 0, 0, 0, 0, 0)


@runs_the_handler
def test_what_the_validators_accept_is_what_the_services_store(analysed, trip):
    """An artifact asked from a photo for an object that lies in another: the
    validators say so on the answer, and the failure kept names the same
    problems."""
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


@runs_the_handler
def test_the_text_rule_of_the_records_is_what_the_validators_of_the_answer_say(analysed, trip):
    """A title, a summary or a relation description that a record refuses is
    refused by the validator the gateway runs on the answer, before anything
    is written or another call is paid for: what ``apply`` refuses when it
    writes, the validator says first, word for word (ADR-0038)."""
    shown = l2.shown_of(grouping.snapshot(trip, analysis.versions_in_force()).photos)

    def with_title() -> dict:
        response = grouped(analysed)
        response["topics"][0]["title"] = "Еда\x00"
        return response

    def with_summary() -> dict:
        response = grouped(analysed)
        response["topics"][0]["summary"] = "Кофе и уличная еда\x1f"
        return response

    def with_description() -> dict:
        response = fixtured(analysed, "pe-04.json")  # the fixture with a relation
        response["relations"][0]["description"] = "Одна чашка\x1f"
        return response

    for response in (with_title(), with_summary(), with_description()):
        problems = list(l2_job.make_validator(trip, 1, shown)(response))
        assert [problem.code for problem in problems] == ["text"], problems
        with pytest.raises(ApiError) as caught:
            apply_directly(trip, response)
        assert (caught.value.code, caught.value.status) == ("invalid_contract", 422)
        # Parity: the validator and `apply` refuse the same output with the
        # same problems; either alone would fail this test.
        assert [problem.as_json() for problem in problems] == caught.value.details["problems"]


@pytest.mark.parametrize(("field",), [("title",), ("summary",), ("description",)])
@pytest.mark.parametrize(("character",), [("\x1f",), ("\x00",)], ids=["u001f", "u0000"])
@runs_the_handler
def test_the_validators_text_rule_is_what_the_writers_of_the_records_refuse(
    analysed, trip, field, character
):
    """The rule the validators say is compared with the writers of the records
    themselves -- ``record_topic`` and ``record_relation`` called directly --
    and not with a function of the same rule: for \\x1f and \\x00 in a title,
    a summary and a relation description, the code and the words are the
    validator's (the places differ: an answer names its item, a record its
    field)."""
    shown = l2.shown_of(grouping.snapshot(trip, analysis.versions_in_force()).photos)
    kept = apply_directly(trip, grouped(analysed)).grouping
    provenance = {
        "producer": "L2",
        "model_call": str(uuid.uuid4()),
        "model_id": MODEL,
        "prompt_version": "a" * 64,
        "input_hash": "b" * 64,
    }
    [food] = kept.topics.order_by("position")
    street = grouping.record_topic(
        trip,
        kept,
        title="Улица",
        summary="Продавец у жаровни",
        position=1,
        provenance_value=provenance,
    )
    if field == "title":
        response = grouped(analysed)
        response["topics"][0]["title"] = f"Еда и напитки{character}"

        def written():
            return grouping.record_topic(
                trip,
                kept,
                title=f"Еда и напитки{character}",
                summary="Кофе и уличная еда",
                position=2,
                provenance_value=provenance,
            )

        where = "$.title"
    elif field == "summary":
        response = grouped(analysed)
        response["topics"][0]["summary"] = f"Кофе и уличная еда{character}"

        def written():
            return grouping.record_topic(
                trip,
                kept,
                title="Еда и напитки",
                summary=f"Кофе и уличная еда{character}",
                position=2,
                provenance_value=provenance,
            )

        where = "$.summary"
    else:
        response = fixtured(analysed, "pe-04.json")  # the fixture with a relation
        response["relations"][0]["description"] = f"Одна чашка{character}"

        def written():
            return services.record_relation(
                trip,
                kind="shared_subject",
                left_ref=refs.topic_ref(food),
                right_ref=refs.topic_ref(street),
                source_refs=[P01],
                description=f"Одна чашка{character}",
                provenance_value=provenance,
            )

        where = "$.description"

    said = list(l2_job.make_validator(trip, 1, shown)(response))
    [problem] = [found for found in said if found.code == "text"]
    with pytest.raises(ApiError) as caught:
        written()
    [refused] = caught.value.details["problems"]
    assert (refused["code"], refused["message"]) == (problem.code, problem.message)
    assert (refused["code"], refused["message"]) == (
        "text",
        f"{field} holds U+{ord(character):04X}, a character that cannot be stored",
    )
    assert refused["path"] == where


# --- What is in force ------------------------------------------------------------


@runs_the_handler
def test_nothing_is_in_force_before_the_first_grouping_and_the_barrier_says_so(analysed, trip):
    assert grouping.grouping_in_force(trip, in_force(trip)) is None
    with pytest.raises(grouping.GroupingBlocked) as caught:
        grouping.barrier(trip, in_force(trip))
    assert (caught.value.code, caught.value.details) == (
        "not_grouped",
        {"reason": "missing", "photos": 2},
    )


@runs_the_handler
def test_the_barrier_reads_the_revision_under_the_lock_of_the_trip_row(analysed, trip):
    """A later role waits for the grouping at the revision it was made for:
    the barrier reads the revision under the lock of the trip row, and 409
    with both numbers when the trip is not there."""
    first = run(trip, Gateway(grouped(analysed)))
    with pytest.raises(ApiError) as caught:
        grouping.barrier(trip, in_force(trip), expected_revision=2)
    assert (caught.value.code, caught.value.status) == ("conflict", 409)
    assert caught.value.details == {"revision": 1, "expected_revision": 2}
    number = move_on(trip)
    # The same photos and analyses in the later revision: the grouping of the
    # first is the one the barrier passes at it.
    assert grouping.barrier(trip, in_force(trip), expected_revision=number).pk == uuid.UUID(
        first["grouping_id"]
    )


def sqlstate_of(error: Exception) -> str | None:
    """The SQLSTATE a database error carries -- the wrapper's own, or the
    cause's (the driver's)."""
    state = getattr(error, "sqlstate", None)
    if state is None and error.__cause__ is not None:
        state = getattr(error.__cause__, "sqlstate", None)
    return state


def take_the_row(trip_id: str) -> str | None:
    """The SQLSTATE a ``FOR UPDATE NOWAIT`` of the trip's row was refused
    with, or None when the row was taken: the probe of the barrier's lock,
    on this thread's own connection."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT id FROM trips_trip WHERE id = %s FOR UPDATE NOWAIT", [trip_id])
        return None
    except DatabaseError as error:
        return sqlstate_of(error)
    finally:
        connection.close()


@pytest.mark.django_db(transaction=True)
def test_the_barrier_waits_for_the_lock_of_the_trip_row_while_it_looks(analysed, trip, monkeypatch):
    """The barrier holds the row of the trip from the revision read to the
    look for the grouping: once the look has started, a third connection that
    probes the row with ``FOR UPDATE NOWAIT`` there is refused -- with the
    SQLSTATE a lock refused at once carries, ``55P03``, not any database
    error (W5 of the integration review) -- the lock is still the barrier's
    while it looks for the grouping, so no writer can come between the
    revision and the grouping it read (ADR-0038, review v4 Q1). When the
    barrier is done the row is free again: the same probe now succeeds, and
    the barrier answers with the grouping of the photos and analyses of now."""
    first = run(trip, Gateway(grouped(analysed)))
    versions = in_force(trip)
    look_started = threading.Event()
    probe_finished = threading.Event()
    probe = {"refused": False, "sqlstate": None}
    real_find_accepted = grouping.find_accepted

    def look_under_the_lock(*given, **named):
        # The look announces itself before it waits: the probe is started
        # only once the look holds the transaction, so the probe always sees
        # the barrier's lock.
        look_started.set()
        assert probe_finished.wait(30), "the probe never tried the row of the trip"
        return real_find_accepted(*given, **named)

    monkeypatch.setattr(grouping, "find_accepted", look_under_the_lock)
    found = {}
    looker_done = threading.Event()

    def look():
        try:
            found["grouping"] = grouping.barrier(trip, versions)
        finally:
            looker_done.set()

    looker = threading.Thread(target=look)
    looker.start()

    def try_the_row():
        # Another connection, of this thread's own: the row is taken without
        # waiting -- refused while the barrier holds it.
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT id FROM trips_trip WHERE id = %s FOR UPDATE NOWAIT", [str(trip.id)]
                )
        except DatabaseError as error:
            probe["refused"] = True
            probe["sqlstate"] = sqlstate_of(error)
        finally:
            connection.close()
            probe_finished.set()

    prober = threading.Thread(target=try_the_row)
    assert look_started.wait(30), "the barrier never looked for the grouping"
    prober.start()
    prober.join(30)
    assert probe["refused"], (
        "a third connection took the row of the trip while the barrier looked for the grouping"
    )
    assert probe["sqlstate"] == "55P03", probe
    looker.join(30)
    assert looker_done.is_set()
    assert look_started.is_set()
    grouping_found = found["grouping"]
    assert not isinstance(grouping_found, BaseException), found
    assert grouping_found.pk == uuid.UUID(first["grouping_id"])
    # Once the looker is done the row is free again: the same probe now
    # succeeds -- the barrier left no lock behind.
    assert take_the_row(str(trip.id)) is None, "the barrier left the row of the trip locked"


@runs_the_handler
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
    assert (caught.value.code, caught.value.details) == (
        "grouping_stale",
        {"reason": "stale", "photos": 3},
    )
    # Grouped again, for the three photos this time: the grouping of two stays
    # on record and takes no part.
    third = run(trip, Gateway(cover([P01, P02, "asset:p03"])), revision=number)
    assert third["grouping_id"] != first["grouping_id"] and third["reused"] is False
    regrouped = Grouping.objects.get(pk=third["grouping_id"])
    assert grouping.barrier(trip, versions) == regrouped
    assert grouping.grouping_in_force(trip, versions) == regrouped
    assert [topic.retracted for topic in trip.topic_set.order_by("created_at")] == [True, False]


@runs_the_handler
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
@runs_the_handler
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


@runs_the_handler
def test_groupings_leave_only_with_a_trip_that_was_deleted(analysed, trip):
    run(trip, Gateway(grouped(analysed)))
    assert counts(trip) == (1, 3, 0, 1, 1, 0)
    with pytest.raises(DatabaseError, match="evidence"), transaction.atomic():
        Trip.objects.filter(pk=trip.pk).delete()  # the trip still exists
    delete_trip(trip)
    assert Grouping.objects.count() == 0 and trip.topic_set.count() == 0


@runs_the_handler
def test_a_request_text_that_cannot_be_stored_is_refused_by_apply_and_not_by_the_database(
    analysed, trip
):
    """The description of a request that holds a character no record can keep
    -- a NUL byte would be refused by the database only when the answer was
    already stored -- is named by the validators of the answer, and `apply`
    refuses with the same problems, without reaching the database."""
    shown = l2.shown_of(grouping.snapshot(trip, analysis.versions_in_force()).photos)
    for character, code_point in (("\x1f", "U+001F"), ("\x00", "U+0000")):
        response = grouped(analysed)
        response["requests"][0]["description"] = f"Коллаж из двух исходных фото{character}"
        problems = list(l2_job.make_validator(trip, 1, shown)(response))
        assert [problem.as_json() for problem in problems] == [
            {
                "path": "$.requests[0].description",
                "code": "text",
                "message": f"description holds {code_point}, a character that cannot be stored",
            }
        ]
        with pytest.raises(ApiError) as caught:
            apply_directly(trip, response)
        assert (caught.value.code, caught.value.status) == ("invalid_contract", 422)
        assert caught.value.details["problems"] == [problem.as_json() for problem in problems]
    assert Grouping.objects.filter(trip=trip, status=ACCEPTED).count() == 0


@runs_the_handler
def test_a_grouping_with_relations_and_memberships_in_force_leaves_with_the_trip(
    world, trip, photos
):
    """The deletion of the trip takes the topics, their members, the relations
    between them and the requests with it, whatever is in force."""
    Corpus(world, trip, photos, 6)
    with override_settings(L2_INPUT_TOKENS=budget_of(trip, parts=2)):
        run(trip, Model(answering()))
    assert counts(trip) == (3, 6, 1, 1, 1, 0)
    delete_trip(trip)
    assert Grouping.objects.count() == 0
    assert trip.topic_set.count() == 0
    assert trip.topicmembership_set.count() == 0
    assert trip.relation_set.count() == 0
    assert trip.component_requests.count() == 0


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
