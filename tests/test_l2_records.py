"""The records of a grouping -- the grouping, its topics, their members -- and
the reference of a topic: what the database refuses, what the services refuse,
what is in force, and what a person is told of it (``grouping.overview``).

The photos, their analyses and the outputs are synthetic (``tests.l2``). The
assets service and the gateway do not exist on this lane: ``tests.l1`` stands
in for them. No model is called.
"""

import uuid

import pytest
from django.db import IntegrityError, transaction
from django.test import override_settings

from tests.l1 import Photos, codes, move_on
from tests.l2 import (
    MODEL,
    Corpus,
    Model,
    answering,
    budget_of,
    counts,
    cover,
    every_photo,
    held,
    in_threes,
    ref_of,
    run,
    runs_the_handler,
    the_accepted,
)
from tests.l2 import models_in_settings as models_in_settings
from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from travelbook.core import refs as core
from travelbook.core.errors import ApiError
from travelbook.core.refs import Ref, Verdict
from travelbook.knowledge import grouping, l2, refs
from travelbook.knowledge.models import Grouping, Topic, TopicMembership
from travelbook.trips import services as trips_services

pytestmark = pytest.mark.django_db

PROVENANCE = {
    "producer": "L2",
    "model_call": str(uuid.uuid4()),
    "model_id": MODEL,
    "prompt_version": "a" * 64,
    "input_hash": "b" * 64,
}
FAILURE = {"code": "invalid_output", "message": "Refused.", "problems": []}


@pytest.fixture
def photos(monkeypatch):
    """The active photos of the test, and the stand-in for the assets service."""
    book = Photos()
    book.install(monkeypatch)
    return book


def grouped(world, trip, photos, total=3) -> tuple[Grouping, Corpus]:
    """A trip of ``total`` analysed photos, grouped by the stand-in model: its
    accepted grouping, and the corpus, to add photos to."""
    corpus = Corpus(world, trip, photos, total)
    return Grouping.objects.get(pk=run(trip, Model(in_threes))["grouping_id"]), corpus


def newest(trip) -> Grouping:
    """The accepted grouping of the trip that was made last."""
    return Grouping.objects.filter(trip=trip, status="accepted").order_by("-created_at").first()


def refused(call, *where: tuple[str, str]) -> None:
    """``call`` is refused with 422 ``invalid_contract``, naming each of ``where``."""
    with pytest.raises(ApiError) as caught:
        call()
    assert (caught.value.code, caught.value.status) == ("invalid_contract", 422)
    for problem in where:
        assert problem in codes(caught.value.details["problems"]), problem


def overview_of(trip) -> dict:
    return grouping.overview(trip, grouping.versions_in_force())


# --- The reference of a topic ----------------------------------------------------


@runs_the_handler
def test_a_topic_in_force_resolves_to_its_record(world, trip, photos):
    kept, _ = grouped(world, trip, photos, 6)
    [first, second] = kept.topics.order_by("position")

    assert refs.topic_ref(first) == Ref("topic", str(first.id))
    assert str(refs.topic_ref(first)) == f"topic:{first.id}"
    for topic in (first, second):
        found = core.resolve(trip.id, Ref.parse(f"topic:{topic.id}"), revision=1)
        assert found.verdict is Verdict.RESOLVED and found.ok
        assert found.record == topic


@runs_the_handler
def test_a_topic_that_is_no_record_of_the_trip_is_dangling(world, trip, photos):
    kept, _ = grouped(world, trip, photos, 3)
    [topic] = kept.topics.all()
    elsewhere = trips_services.create_trip(trip.owner, language="ru", consent=True)
    # The topic of this trip named for another trip, a topic that never was,
    # and a local ID of an answer.
    for ref in (refs.topic_ref(topic), Ref("topic", str(uuid.uuid4())), Ref("topic", "food")):
        for trip_id in (elsewhere.id, uuid.uuid4()):
            found = core.resolve(trip_id, ref, revision=1)
            assert found.verdict is Verdict.DANGLING and found.record is None, ref
    absent = Ref("topic", str(uuid.uuid4()))
    found = core.resolve(trip.id, absent, revision=1)
    assert found.verdict is Verdict.DANGLING and not found.ok
    assert core.reason(found) == f"{absent} is not a record of this trip"


@runs_the_handler
def test_a_topic_taken_out_of_force_is_inactive(world, trip, photos, monkeypatch):
    first, _ = grouped(world, trip, photos, 3)
    [old] = first.topics.all()
    monkeypatch.setattr(l2, "PROMPT_VERSION", "f" * 64)
    run(trip, Model(in_threes))
    [new] = newest(trip).topics.all()

    found = core.resolve(trip.id, refs.topic_ref(old), revision=1)
    # Out of force: said so, and nothing is handed on to a caller.
    assert found.verdict is Verdict.INACTIVE and not found.ok and found.record is None
    assert core.reason(found) == f"topic:{old.id} is no longer in force"
    assert core.resolve(trip.id, refs.topic_ref(new), revision=1).verdict is Verdict.RESOLVED


@runs_the_handler
def test_a_topic_made_in_a_later_revision_is_stale_for_an_earlier_one(world, trip, photos):
    first, corpus = grouped(world, trip, photos, 3)
    [old] = first.topics.all()
    number = move_on(trip)
    corpus.add(world, trip, photos, 3)
    result = run(trip, Model(in_threes), revision=number)
    second = Grouping.objects.get(pk=result["grouping_id"])
    new = second.topics.order_by("position").last()
    assert second.revision.number == 2

    found = core.resolve(trip.id, refs.topic_ref(new), revision=1)
    assert found.verdict is Verdict.STALE and not found.ok and found.record is None
    assert core.reason(found) == (
        f"topic:{new.id} was made in a later revision than the one this result was made for"
    )
    assert core.resolve(trip.id, refs.topic_ref(new), revision=2).verdict is Verdict.RESOLVED
    assert core.resolve(trip.id, refs.topic_ref(old), revision=2).verdict is Verdict.INACTIVE


def test_the_kind_of_a_topic_has_one_owner_and_a_relation_is_no_kind():
    # The registry as the application left it at start-up: the ``registry``
    # fixture lends tests a ``register`` of their own (since PR-04), so the
    # rule of one owner is asked of the real one here, with no fixture.
    assert "topic" in core.KINDS and "relation" not in core.KINDS
    assert "topic" in core.registered()
    with pytest.raises(ValueError, match="another resolver already answers for topic"):
        core.register("topic", lambda trip_id, ref_id: None)
    with pytest.raises(ValueError, match="unknown kind"):
        Ref.parse(f"relation:{uuid.uuid4()}")


# --- What the services refuse ----------------------------------------------------


@runs_the_handler
def test_a_topic_is_written_only_as_the_contract_allows(world, trip, photos):
    kept, _ = grouped(world, trip, photos, 3)
    given = {
        "title": "Еда",
        "summary": "Что объединяет снимки",
        "position": 1,
        "provenance_value": PROVENANCE,
    }

    def make(**changes):
        return grouping.record_topic(trip, kept, **(given | changes))

    refused(lambda: make(title=""), ("$.title", "text"))
    refused(lambda: make(title="Д" * 201), ("$.title", "length"))
    refused(lambda: make(title="Еда\x00"), ("$.title", "text"))
    refused(lambda: make(summary=""), ("$.summary", "text"))
    refused(lambda: make(summary="Д" * 1001), ("$.summary", "length"))
    refused(lambda: make(position=-1), ("$.position", "value"))
    refused(lambda: make(position=True), ("$.position", "value"))
    refused(
        lambda: make(provenance_value=PROVENANCE | {"prompt": "the prompt"}),
        ("$.provenance", "provenance"),
    )
    # Not a grouping of this trip, and one that was not accepted.
    refused(
        lambda: grouping.record_topic(trip, Grouping(id=uuid.uuid4()), **given),
        ("$.grouping", "ref"),
    )
    elsewhere = trips_services.create_trip(trip.owner, language="ru", consent=True)
    stranger, _ = grouped(world, elsewhere, photos, 1)
    refused(lambda: grouping.record_topic(trip, stranger, **given), ("$.grouping", "ref"))
    failed = grouping.record_failure(
        trip, model_id=MODEL, prompt_version="a" * 64, config_version="b" * 64, failure=FAILURE
    )
    refused(lambda: grouping.record_topic(trip, failed, **given), ("$.grouping", "ref"))
    assert counts(trip) == (1, 3, 0, 0, 1, 1)  # nothing but the failure was written

    # The limits themselves are allowed.
    topic = make(title="Д" * 200, summary="Д" * 1000, position=7)
    assert (topic.title, topic.summary, topic.position, topic.retracted) == (
        "Д" * 200,
        "Д" * 1000,
        7,
        False,
    )
    assert (topic.trip, topic.revision, topic.grouping) == (trip, kept.revision, kept)
    assert counts(trip) == (2, 3, 0, 0, 1, 1)


@runs_the_handler
def test_what_is_made_for_a_revision_that_moved_on_is_not_written(world, trip, photos):
    kept, _ = grouped(world, trip, photos, 3)
    [topic] = kept.topics.all()
    before = counts(trip)
    move_on(trip)
    for call in (
        lambda: grouping.record_topic(
            trip,
            kept,
            title="Еда",
            summary="О чём",
            position=3,
            provenance_value=PROVENANCE,
            expected_revision=1,
        ),
        lambda: grouping.add_member(trip, topic, asset_ref=ref_of(2), expected_revision=1),
        lambda: grouping.record_failure(
            trip,
            model_id=MODEL,
            prompt_version="a" * 64,
            config_version="b" * 64,
            failure=FAILURE,
            expected_revision=1,
        ),
    ):
        with pytest.raises(ApiError) as caught:
            call()
        assert (caught.value.code, caught.value.status) == ("conflict", 409)
    assert counts(trip) == before


@runs_the_handler
def test_a_member_is_a_photo_of_the_grouping_and_an_object_lies_in_a_member_photo(
    world, trip, photos
):
    kept, corpus = grouped(world, trip, photos, 4)
    [first, second] = kept.topics.order_by("position")  # [a000 a001 a002], [a003]
    outsider = corpus.add(world, trip, photos, 4)  # analysed, but not grouped
    objects = corpus.objects_of(trip)
    seen = corpus.observations_of(trip)
    before = counts(trip)

    # A photo the grouping was not made from, and one that is not.
    refused(lambda: grouping.add_member(trip, first, asset_ref=outsider), ("$.asset_ref", "ref"))
    refused(
        lambda: grouping.add_member(trip, first, asset_ref="asset:nobody"), ("$.asset_ref", "ref")
    )
    # An object that lies in another photo, that is not, or that is no object.
    refused(
        lambda: grouping.add_member(
            trip, first, asset_ref=ref_of(0), object_ref=objects[ref_of(2)]
        ),
        ("$.object_ref", "object"),
    )
    refused(
        lambda: grouping.add_member(trip, first, asset_ref=ref_of(0), object_ref=objects[outsider]),
        ("$.object_ref", "object"),
    )
    refused(
        lambda: grouping.add_member(trip, first, asset_ref=ref_of(0), object_ref="object:nobody"),
        ("$.object_ref", "ref"),
    )
    refused(
        lambda: grouping.add_member(trip, first, asset_ref=ref_of(0), object_ref=seen[ref_of(0)]),
        ("$.object_ref", "ref_kind"),
    )
    # An object is a member through its photo: that photo is one first.
    refused(
        lambda: grouping.add_member(
            trip, second, asset_ref=ref_of(0), object_ref=objects[ref_of(0)]
        ),
        ("$.object_ref", "object"),
    )
    # A topic that is not one of this trip.
    refused(lambda: grouping.add_member(trip, Topic(), asset_ref=ref_of(0)), ("$.topic", "ref"))
    assert counts(trip) == before

    # The same member is not written twice.
    refused(
        lambda: grouping.add_member(trip, first, asset_ref=ref_of(1)), ("$.asset_ref", "duplicate")
    )
    member = grouping.add_member(trip, first, asset_ref=ref_of(1), object_ref=objects[ref_of(1)])
    assert (member.topic, member.asset_ref, member.object_ref, member.revision) == (
        first,
        ref_of(1),
        objects[ref_of(1)],
        kept.revision,
    )
    refused(
        lambda: grouping.add_member(
            trip, first, asset_ref=ref_of(1), object_ref=objects[ref_of(1)]
        ),
        ("$.object_ref", "duplicate"),
    )
    # Another topic may hold the same photo: a photo may be in several topics.
    grouping.add_member(trip, second, asset_ref=ref_of(0))
    assert counts(trip) == (2, 6, 0, 0, 1, 0)


# --- What the database refuses ---------------------------------------------------


@runs_the_handler
def test_the_database_refuses_a_topic_without_text(world, trip, photos):
    kept, _ = grouped(world, trip, photos, 3)
    given = {"trip": trip, "revision": kept.revision, "grouping": kept, "position": 9}
    for change in ({"title": "", "summary": "О чём"}, {"title": "Еда", "summary": ""}):
        with pytest.raises(IntegrityError, match="knowledge_topic_text"), transaction.atomic():
            Topic.objects.create(**(given | change))
    assert trip.topic_set.count() == 1


@runs_the_handler
def test_the_database_refuses_a_member_that_is_not_shaped(world, trip, photos):
    kept, corpus = grouped(world, trip, photos, 3)
    [topic] = kept.topics.all()
    objects = corpus.objects_of(trip)
    seen = corpus.observations_of(trip)
    given = {"trip": trip, "revision": kept.revision, "topic": topic, "asset_ref": ref_of(0)}
    for change, constraint in (
        ({"asset_ref": "photo:a000"}, "knowledge_membership_photo"),
        ({"asset_ref": ""}, "knowledge_membership_photo"),
        ({"object_ref": seen[ref_of(0)]}, "knowledge_membership_object"),
        ({"object_ref": "object:"}, "knowledge_membership_object"),
        ({"object_ref": ref_of(0)}, "knowledge_membership_object"),
    ):
        with pytest.raises(IntegrityError, match=constraint), transaction.atomic():
            TopicMembership.objects.create(**(given | change))
    with pytest.raises(IntegrityError), transaction.atomic():
        TopicMembership.objects.create(**given, object_ref=None)  # never NULL: "" is the photo
    # Each member of a topic once.
    with pytest.raises(IntegrityError, match="knowledge_membership_once"), transaction.atomic():
        TopicMembership.objects.create(**given)
    # A photo and an object lying in it are two members.
    TopicMembership.objects.create(**given, object_ref=objects[ref_of(0)])
    assert sorted((m.asset_ref, m.object_ref) for m in topic.memberships.all()) == sorted(
        [(ref_of(0), ""), (ref_of(1), ""), (ref_of(2), ""), (ref_of(0), objects[ref_of(0)])]
    )


# --- What is in force ------------------------------------------------------------


@runs_the_handler
def test_the_topics_in_force_are_the_ones_of_the_grouping_applied_last(
    world, trip, photos, monkeypatch
):
    first, _ = grouped(world, trip, photos, 6)
    old = list(first.topics.order_by("position"))
    baseline = l2.PROMPT_VERSION

    in_force = grouping.topics_in_force(trip)
    assert in_force == old
    assert [len(topic.members) for topic in in_force] == [3, 3]
    assert {member.asset_ref for member in in_force[1].members} == set(every_photo(6)[3:])

    monkeypatch.setattr(l2, "PROMPT_VERSION", "f" * 64)
    run(trip, Model(in_threes))
    new = list(newest(trip).topics.order_by("position"))
    assert grouping.topics_in_force(trip) == new
    assert [topic.title for topic in grouping.topics_in_force(trip)] == ["Тема 0", "Тема 1"]

    # Back under the first version, that grouping is the one in force again.
    monkeypatch.setattr(l2, "PROMPT_VERSION", baseline)
    again = run(trip, Model(in_threes))
    assert (again["grouping_id"], again["reused"]) == (str(first.id), True)
    assert grouping.topics_in_force(trip) == old
    assert [topic.retracted for topic in first.topics.order_by("position")] == [False, False]


@runs_the_handler
def test_a_grouping_whose_topics_are_all_retracted_is_not_the_one_in_force(
    world, trip, photos, monkeypatch
):
    """The grouping that is found again under its versions is not the one in
    force while another grouping holds the topics of the trip: it counts again
    when it is put back in force (ADR-0038)."""
    first, _ = grouped(world, trip, photos, 3)
    baseline = l2.PROMPT_VERSION
    old_versions = l2.Versions(MODEL, baseline, l2.config_version(MODEL))
    assert grouping.grouping_in_force(trip, old_versions) == first

    monkeypatch.setattr(l2, "PROMPT_VERSION", "f" * 64)
    run(trip, Model(in_threes))
    second = newest(trip)
    # Under the first versions the grouping of the first versions is found --
    # and is not in force, for the topics of the second are the only ones held.
    assert grouping.grouping_in_force(trip, old_versions) is None
    assert [topic.grouping for topic in grouping.topics_in_force(trip)] == [second] * len(
        grouping.topics_in_force(trip)
    )
    with pytest.raises(grouping.GroupingBlocked) as caught:
        grouping.barrier(trip, old_versions)
    assert caught.value.details == {"reason": "stale", "photos": 3}

    # Back under the first versions, it is found again and in force again.
    monkeypatch.setattr(l2, "PROMPT_VERSION", baseline)
    again = run(trip, Model(in_threes))
    assert (again["grouping_id"], again["reused"]) == (str(first.id), True)
    assert grouping.grouping_in_force(trip, old_versions) == first


# --- What a person is told -------------------------------------------------------


def test_before_any_grouping_the_overview_says_so(world, trip, photos):
    Corpus(world, trip, photos, 3)
    assert overview_of(trip) == {
        "trip_id": str(trip.id),
        "revision": 1,
        "prompt_version": l2.PROMPT_VERSION,
        "config_version": l2.config_version(MODEL),
        "state": "none",
        "grouping_id": None,
        "mode": None,
        "made_in_revision": None,
        "up_to_date": False,
        "photos": {"total": 3, "analysed": 3, "covered": 0},
        "topics": [],
        "relations": [],
        "failure": None,
    }


@runs_the_handler
def test_the_overview_tells_each_topic_with_its_photos_and_which_saw_uncertainly(
    world, trip, photos
):
    Corpus(world, trip, photos, 4, uncertain=(1,))
    run(trip, Model(in_threes))
    first, second = the_accepted(trip).topics.order_by("position")

    found = overview_of(trip)
    assert (found["state"], found["grouping_id"], found["mode"], found["made_in_revision"]) == (
        "current",
        str(first.grouping_id),
        "whole",
        1,
    )
    assert (found["up_to_date"], found["photos"], found["relations"], found["failure"]) == (
        True,
        {"total": 4, "analysed": 4, "covered": 4},
        [],
        None,
    )
    assert found["topics"] == [
        {
            "topic_id": f"topic:{first.id}",
            "title": "Тема 0",
            "summary": first.summary,
            "assets": [
                {"asset_id": ref_of(0), "uncertain": False},
                {"asset_id": ref_of(1), "uncertain": True},
                {"asset_id": ref_of(2), "uncertain": False},
            ],
            "objects": [],
        },
        {
            "topic_id": f"topic:{second.id}",
            "title": "Тема 1",
            "summary": second.summary,
            "assets": [{"asset_id": ref_of(3), "uncertain": False}],
            "objects": [],
        },
    ]


@runs_the_handler
def test_the_overview_names_the_objects_a_topic_holds(world, trip, photos):
    corpus = Corpus(world, trip, photos, 3)
    objects = corpus.objects_of(trip)

    def with_objects(prompt):
        answer = in_threes(prompt)
        for topic in answer["topics"]:
            topic["object_ids"] = [objects[asset] for asset in topic["asset_ids"]]
        return answer

    run(trip, Model(with_objects))
    [found] = overview_of(trip)["topics"]
    assert found["objects"] == [objects[ref_of(number)] for number in range(3)]
    assert counts(trip) == (1, 6, 0, 0, 1, 0)


@runs_the_handler
def test_the_overview_of_a_topic_of_each_photo(world, trip, photos):
    """Each topic of the overview holds its own members alone, whatever the
    number of the topics, and the relations between them are listed."""
    Corpus(world, trip, photos, 4)
    every = [ref_of(number) for number in range(4)]

    def one_topic_each(prompt):
        return cover(
            held(prompt),
            [[asset] for asset in held(prompt)],
            relations=[
                {
                    "left_ref": "topic:t0",
                    "right_ref": "topic:t1",
                    "kind": "shared_subject",
                    "source_refs": [every[0]],
                    "description": "Together",
                }
            ],
        )

    run(trip, Model(one_topic_each))
    found = overview_of(trip)
    assert [topic["assets"] for topic in found["topics"]] == [
        [{"asset_id": asset, "uncertain": False}] for asset in every
    ]
    assert [topic["objects"] for topic in found["topics"]] == [[], [], [], []]
    assert len(found["relations"]) == 1


@runs_the_handler
def test_a_grouping_that_is_not_about_the_photos_of_now_is_stale(world, trip, photos):
    _, corpus = grouped(world, trip, photos, 3)
    assert overview_of(trip)["state"] == "current"
    number = move_on(trip)
    # The same photos and their analyses in a later revision: still current.
    assert overview_of(trip)["state"] == "current"
    assert overview_of(trip)["made_in_revision"] == 1

    corpus.add(world, trip, photos, 3)
    found = overview_of(trip)
    assert (found["state"], found["photos"], found["up_to_date"]) == (
        "stale",
        {"total": 4, "analysed": 4, "covered": 3},
        True,
    )
    run(trip, Model(in_threes), revision=number)
    found = overview_of(trip)
    assert (found["state"], found["photos"]["covered"], found["made_in_revision"]) == (
        "current",
        4,
        2,
    )
    assert len(found["topics"]) == 2


@runs_the_handler
def test_under_other_versions_the_grouping_is_not_up_to_date(world, trip, photos, monkeypatch):
    grouped(world, trip, photos, 3)
    monkeypatch.setattr(l2, "PROMPT_VERSION", "f" * 64)
    found = overview_of(trip)
    assert (found["state"], found["up_to_date"], found["prompt_version"]) == (
        "current",
        False,
        "f" * 64,
    )


@runs_the_handler
def test_the_overview_is_about_the_grouping_in_force(world, trip, photos, monkeypatch):
    """Put back in force under its versions again, a grouping made before
    another one is the one the person is told of."""
    first, _ = grouped(world, trip, photos, 3)
    baseline = l2.PROMPT_VERSION
    monkeypatch.setattr(l2, "PROMPT_VERSION", "f" * 64)
    run(trip, Model(in_threes))
    assert overview_of(trip)["grouping_id"] == str(newest(trip).id)
    monkeypatch.setattr(l2, "PROMPT_VERSION", baseline)
    again = run(trip, Model(in_threes))
    assert (again["grouping_id"], again["reused"]) == (str(first.id), True)

    found = overview_of(trip)
    assert (found["grouping_id"], found["up_to_date"], found["state"]) == (
        str(first.id),
        True,
        "current",
    )
    assert [item["topic_id"] for item in found["topics"]] == [
        f"topic:{topic.id}" for topic in first.topics.order_by("position")
    ]


@runs_the_handler
def test_the_overview_says_why_the_latest_attempt_failed_and_only_then(world, trip, photos):
    _, corpus = grouped(world, trip, photos, 3)
    assert overview_of(trip)["failure"] is None
    # Another photo makes another input: the photos are grouped again.
    corpus.add(world, trip, photos, 3)

    def losing(prompt):
        return cover(held(prompt)[:-1])

    with pytest.raises(ApiError):
        run(trip, Model(losing))
    found = overview_of(trip)
    # The code and the sentence, never the problems or the output; the grouping
    # before the failure still stands, about the photos it was made from.
    assert found["failure"] == {
        "code": "invalid_contract",
        "message": "The output does not satisfy the contract.",
    }
    assert (found["state"], found["photos"]["covered"], len(found["topics"])) == (
        "stale",
        3,
        1,
    )

    # A failure older than the grouping in force is not told.
    run(trip, Model(in_threes))
    found = overview_of(trip)
    assert (found["failure"], found["state"], found["photos"]["covered"]) == (None, "current", 4)


@runs_the_handler
def test_the_overview_of_a_grouping_made_in_chunks(world, trip, photos):
    Corpus(world, trip, photos, 6)
    with override_settings(L2_INPUT_TOKENS=budget_of(trip, parts=2)):
        run(trip, Model(answering()))
    kept = the_accepted(trip)
    before, last = list(kept.topics.order_by("position"))[-2:]

    found = overview_of(trip)
    assert (found["state"], found["mode"], found["photos"]) == (
        "current",
        "chunked",
        {"total": 6, "analysed": 6, "covered": 6},
    )
    assert found["relations"] == [
        {
            "kind": "context",
            "left_ref": f"topic:{before.id}",
            "right_ref": f"topic:{last.id}",
            "description": "Последний снимок снят там же",
            "source_refs": [ref_of(5)],
        }
    ]
    assert [topic["title"] for topic in found["topics"]] == ["Тема 0", "Тема 1", "Тема 2"]
