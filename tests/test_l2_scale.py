"""A whole corpus in one grouping: 18 photos and 200 photos, each covered by
the union of the topics of one call; and a corpus that does not fit one call,
given in chunks and reconciled in one more call (PE-06) -- every photo in
exactly one chunk, every photo of the index in a topic of the final answer or
the whole output refused, and nothing invented by the host to fill a gap.

The photos, their analyses and the outputs are synthetic (``tests.l2``). The
assets service and the gateway do not exist on this lane: ``tests.l1`` stands
in for them. No model is called.
"""

import json
import uuid

import pytest
from django.test import override_settings

from tests.l1 import Gateway, Photos, codes
from tests.l2 import (
    MODEL,
    RARE,
    Corpus,
    Model,
    answering,
    budget_of,
    cases,
    counts,
    cover,
    every_photo,
    failed_of,
    groups_of,
    held,
    in_threes,
    members_of,
    one_long_topic_per_photo,
    reconciled,
    run,
    runs_the_handler,
    split_of,
    union,
)
from tests.l2 import models_in_settings as models_in_settings
from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from travelbook.core.errors import ApiError
from travelbook.knowledge import grouping, l2
from travelbook.knowledge.models import Grouping

pytestmark = pytest.mark.django_db


@pytest.fixture
def photos(monkeypatch):
    """The active photos of the test, and the stand-in for the assets service."""
    book = Photos()
    book.install(monkeypatch)
    return book


# --- The whole corpus in one call ----------------------------------------------


@pytest.mark.parametrize("total", [18, 200])
@runs_the_handler
def test_every_photo_of_the_corpus_is_in_a_topic_of_one_call(world, trip, photos, total):
    """AC04: the union of the topics covers all 18, and all 200, in one call."""
    Corpus(world, trip, photos, total)
    every = every_photo(total)
    gateway = Model(answering())
    result = run(trip, gateway)

    assert gateway.calls == 1
    (asked,) = gateway.asked
    assert asked.selector == l2.CORPUS
    assert held(asked) == every
    assert union(trip) == set(every)
    kept = Grouping.objects.get(pk=result["grouping_id"])
    assert (result["mode"], kept.snapshot["mode"], kept.snapshot["chunks"]) == (
        "whole",
        "whole",
        [],
    )
    groups = groups_of(every)
    assert [(topic.position, topic.title) for topic in kept.topics.order_by("position")] == [
        (number, f"Тема {number}") for number in range(len(groups))
    ]
    assert members_of(kept) == [set(group) for group in groups]
    assert kept.model_call_ids == [str(gateway.answers[0].model_call_id)]
    assert counts(trip) == (len(groups), total, 0, 0, 1, 0)


# --- Chunks and the call that reconciles them ---------------------------------


@runs_the_handler
def test_a_corpus_that_fits_no_call_is_given_in_chunks_and_reconciled(world, trip, photos):
    """AC04, PE-06 accepted: 200 photos in four chunks and one more call; the
    last photo is in a topic of the final answer, and every other one too. The
    index is what the chunks answered: the host adds no topic and drops none."""
    Corpus(world, trip, photos, 200)
    every = every_photo(200)
    gateway = Model(answering())
    with override_settings(L2_INPUT_TOKENS=budget_of(trip, parts=4)):
        split = split_of(trip)
        assert len(split) == 4
        result = run(trip, gateway)

    assert [prompt.selector for prompt in gateway.asked] == [
        "chunk:1/4",
        "chunk:2/4",
        "chunk:3/4",
        "chunk:4/4",
        l2.RECONCILIATION,
    ]
    # Every photo in exactly one chunk, in the order of the photos, and
    # nothing else in any chunk.
    assert [held(prompt) for prompt in gateway.asked[:4]] == split
    assert [asset for chunk in split for asset in chunk] == every

    # What the call that reconciles is given: the complete index, and nothing
    # the chunks did not answer.
    index = json.loads(gateway.asked[4].user)["reconciliation"]
    assert index["asset_ids"] == every
    # Each topic of the index is a topic a chunk answered, word for word,
    # under an ID that says which chunk proposed it.
    assert [chunk["topics"] for chunk in index["chunks"]] == [
        [
            {
                "id": f"topic:c{number}_{topic['local_id']}",
                **{name: topic[name] for name in ("title", "summary", "asset_ids", "object_ids")},
            }
            for topic in answer.data["topics"]
        ]
        for number, answer in enumerate(gateway.answers[:4], start=1)
    ]
    assert [len(answer.data["topics"]) for answer in gateway.answers[:4]] == [
        len(groups_of(chunk)) for chunk in split
    ]
    assert [chunk["topics"][0]["id"] for chunk in index["chunks"]] == [
        "topic:c1_t0",
        "topic:c2_t0",
        "topic:c3_t0",
        "topic:c4_t0",
    ]
    # No photo is in a topic of two chunks, and none is in none.
    proposed = [
        asset
        for chunk in index["chunks"]
        for topic in chunk["topics"]
        for asset in topic["asset_ids"]
    ]
    assert len(proposed) == len(every) and sorted(proposed) == sorted(every)
    assert [(chunk["relations"], chunk["requests"]) for chunk in index["chunks"]] == [([], [])] * 4
    # The index and the contract, and nothing of what L1 saw a second time.
    assert set(json.loads(gateway.asked[4].user)) == {
        "language",
        "reconciliation",
        "allowed_component_types",
        "constraints",
        "output_schema",
    }
    assert "description" not in index["chunks"][0]["topics"][0]

    # What is stored is the reconciled answer, whole.
    kept = Grouping.objects.get(pk=result["grouping_id"])
    assert (result["mode"], kept.snapshot["mode"], kept.snapshot["chunks"]) == (
        "chunked",
        "chunked",
        split,
    )
    assert [item["asset_id"] for item in kept.snapshot["assets"]] == every
    assert kept.model_call_ids == [str(answer.model_call_id) for answer in gateway.answers]
    assert len(gateway.answers) == 5
    assert union(trip) == set(every)
    groups = [*groups_of(every[:-1]), [RARE]]
    topics = list(kept.topics.order_by("position"))
    assert members_of(kept) == [set(group) for group in groups]
    assert {member.asset_ref for member in topics[-1].memberships.all()} == {RARE}
    [relation] = trip.relation_set.all()
    assert (relation.kind, relation.left_ref, relation.right_ref, relation.active) == (
        "context",
        f"topic:{topics[-2].id}",
        f"topic:{topics[-1].id}",
        True,
    )
    assert (relation.source_refs, relation.grouping) == ([RARE], kept)
    [header] = trip.component_requests.filter(producer="L2")
    assert (
        header.type,
        header.scope_ref,
        header.payload["topic_ref"],
        header.payload["asset_ids"],
    ) == (
        "V06",
        f"topic:{topics[-1].id}",
        f"topic:{topics[-1].id}",
        [RARE],
    )
    assert set(result["local_ids"]) == {f"topic:t{n}" for n in range(len(groups))} | {
        "request:header"
    }
    assert result["local_ids"]["topic:t67"] == f"topic:{topics[-1].id}"
    assert counts(trip) == (len(groups), 200, 1, 1, 1, 0)


@runs_the_handler
def test_a_grouping_made_in_chunks_is_not_made_again(world, trip, photos):
    """A second run for the same photos and versions makes no call: not a
    chunk, not the reconciliation, and no record."""
    Corpus(world, trip, photos, 200)
    with override_settings(L2_INPUT_TOKENS=budget_of(trip, parts=4)):
        first = run(trip, Model(answering()))
        before = counts(trip)
        second = run(trip, Gateway())  # asked once, it fails the test
    assert second["grouping_id"] == first["grouping_id"]
    assert (second["reused"], second["mode"], second["local_ids"]) == (True, "chunked", {})
    assert counts(trip) == before


@runs_the_handler
def test_the_reconciliation_leaves_the_last_photo_in_no_topic_and_nothing_is_stored(
    world, trip, photos
):
    """PE-06 refused: the rare last photo is in no topic of the final answer.
    The whole output is refused, after the four chunks were paid for."""

    def losing(index):
        return cover(index["asset_ids"][:-1], groups_of(index["asset_ids"][:-1]))

    [case] = [item for item in cases() if item["id"] == "PE-06"]
    [refused] = case["refused"]
    assert (refused["path"], refused["code"]) == ("$.topics", "coverage")
    Corpus(world, trip, photos, 200)
    gateway = Model(answering(reconciliation=losing))
    with (
        override_settings(L2_INPUT_TOKENS=budget_of(trip, parts=4)),
        pytest.raises(ApiError) as caught,
    ):
        run(trip, gateway)
    assert (caught.value.code, caught.value.status) == ("invalid_contract", 422)
    assert [prompt.selector for prompt in gateway.asked] == [
        "chunk:1/4",
        "chunk:2/4",
        "chunk:3/4",
        "chunk:4/4",
        l2.RECONCILIATION,
    ]
    kept = failed_of(trip)
    assert kept.failure["code"] == "invalid_contract"
    [problem] = [item for item in kept.failure["problems"] if item["path"] == "$.topics"]
    assert problem["code"] == "coverage" and problem["message"].endswith("(1 of 200): asset:a199")
    # The four chunks answered are named; the call that was refused is not.
    assert kept.model_call_ids == [str(answer.model_call_id) for answer in gateway.answers]
    assert counts(trip) == (0, 0, 0, 0, 0, 1)


@runs_the_handler
def test_a_chunk_that_leaves_one_of_its_photos_out_is_refused_before_any_reconciliation(
    world, trip, photos
):
    """The photo is lost in no chunk: the answer of the first chunk is refused
    as it comes back, and the chunks after it and the reconciliation are not
    paid for."""
    Corpus(world, trip, photos, 200)

    def first_without_its_last(prompt):
        shown = held(prompt)
        return cover(shown[:-1] if prompt.selector == "chunk:1/4" else shown)

    gateway = Model(answering(chunk=first_without_its_last))
    with override_settings(L2_INPUT_TOKENS=budget_of(trip, parts=4)):
        first = split_of(trip)[0]
        with pytest.raises(ApiError) as caught:
            run(trip, gateway)
    assert (caught.value.code, caught.value.status) == ("invalid_contract", 422)
    assert gateway.calls == 1
    [problem] = [item for item in failed_of(trip).failure["problems"] if item["path"] == "$.topics"]
    assert problem["code"] == "coverage"
    assert problem["message"].endswith(f"(1 of {len(first)}): {first[-1]}")
    assert counts(trip) == (0, 0, 0, 0, 0, 1)


@runs_the_handler
def test_a_chunk_that_names_a_photo_of_another_chunk_is_refused(world, trip, photos):
    Corpus(world, trip, photos, 200)

    def with_the_last_photo(prompt):
        return cover([*held(prompt), RARE])

    gateway = Model(answering(chunk=with_the_last_photo))
    with override_settings(L2_INPUT_TOKENS=budget_of(trip, parts=4)):
        size = len(split_of(trip)[0])
        with pytest.raises(ApiError) as caught:
            run(trip, gateway)
    assert (caught.value.code, caught.value.status) == ("invalid_contract", 422)
    assert gateway.calls == 1
    assert (f"$.topics[0].asset_ids[{size}]", "ref") in codes(failed_of(trip).failure["problems"])
    assert counts(trip) == (0, 0, 0, 0, 0, 1)


@runs_the_handler
def test_an_index_that_fits_no_call_fails_and_the_corpus_is_not_grouped_in_parts(
    world, trip, photos
):
    """The reconciliation needs the complete index: when it does not fit one
    call the corpus is not grouped, rather than from an index cut down. The
    fit is checked after the first chunk, so the job stops before the second
    chunk is paid for."""

    def long_topics(prompt):
        assert prompt.selector != l2.RECONCILIATION  # never reached now
        return one_long_topic_per_photo(held(prompt))

    Corpus(world, trip, photos, 40)
    gateway = Model(long_topics)
    budget = budget_of(trip, parts=2)
    with override_settings(L2_INPUT_TOKENS=budget), pytest.raises(l2.DoesNotFit) as caught:
        run(trip, gateway)
    assert (caught.value.code, caught.value.status) == ("context_exceeded", 422)
    assert caught.value.message == l2.INDEX_TOO_LARGE
    assert gateway.calls == 1
    kept = failed_of(trip)
    assert (kept.failure["code"], len(kept.model_call_ids)) == ("context_exceeded", 1)
    assert counts(trip) == (0, 0, 0, 0, 0, 1)


@runs_the_handler
def test_an_index_that_grows_over_the_budget_after_the_first_chunk_stops_the_job(
    world, trip, photos
):
    """The index is estimated after every chunk: only the first of three
    chunks answers long topics, and the job stops there -- the second and the
    third chunk and the reconciliation are not paid for."""
    Corpus(world, trip, photos, 40)

    def long_first_chunk(prompt):
        if prompt.selector == "chunk:1/3":
            return one_long_topic_per_photo(held(prompt))
        return in_threes(prompt)

    gateway = Model(answering(chunk=long_first_chunk))
    with override_settings(L2_INPUT_TOKENS=budget_of(trip, parts=3)):
        assert len(split_of(trip)) == 3
        with pytest.raises(l2.DoesNotFit) as caught:
            run(trip, gateway)
    assert (caught.value.code, caught.value.status) == ("context_exceeded", 422)
    assert caught.value.message == l2.INDEX_TOO_LARGE
    assert [prompt.selector for prompt in gateway.asked] == ["chunk:1/3"]
    kept = failed_of(trip)
    assert (kept.failure["code"], len(kept.model_call_ids)) == ("context_exceeded", 1)
    assert counts(trip) == (0, 0, 0, 0, 0, 1)


@runs_the_handler
def test_the_final_answer_names_no_topic_of_a_chunk(world, trip, photos):
    """A topic a chunk proposed is not one the final answer declares: a
    relation to it is refused."""
    Corpus(world, trip, photos, 12)

    def to_a_chunk(index):
        answer = reconciled(index)
        answer["relations"][0]["left_ref"] = "topic:c1_t0"
        return answer

    gateway = Model(answering(reconciliation=to_a_chunk))
    with (
        override_settings(L2_INPUT_TOKENS=budget_of(trip, parts=3)),
        pytest.raises(ApiError) as caught,
    ):
        run(trip, gateway)
    assert ("$.relations[0].left_ref", "ref") in codes(caught.value.details["problems"])
    assert gateway.calls == 4
    assert counts(trip) == (0, 0, 0, 0, 0, 1)


# --- The service does not trust a caller about the chunks ---------------------


def applied(trip, final, chunks) -> grouping.Applied:
    return grouping.apply(
        trip,
        final,
        model_call_ids=[uuid.uuid4() for _ in range(len(chunks) + 1)],
        model_id=MODEL,
        prompt_version=l2.PROMPT_VERSION,
        config_version=l2.config_version(MODEL),
        chunks=chunks,
    )


def test_the_chunks_a_caller_hands_over_are_checked_against_the_plan(world, trip, photos):
    Corpus(world, trip, photos, 12)
    every = every_photo(12)
    final = reconciled({"asset_ids": every})
    with override_settings(L2_INPUT_TOKENS=budget_of(trip, parts=3)):
        split = split_of(trip)
        assert len(split) == 3
        outputs = [cover(chunk) for chunk in split]
        first, third = outputs[0], outputs[2]

        # Not the chunks the plan makes: a mistake of the caller, and not a
        # refusal of the model.
        for wrong in ([], outputs[:2], [*outputs, third]):
            with pytest.raises(ValueError, match="not the chunks"):
                applied(trip, final, wrong)
        # The right number, but not what each chunk was shown.
        for wrong in ([first, first, third], [*outputs[:2], cover(every)]):
            with pytest.raises(ApiError) as caught:
                applied(trip, final, wrong)
            assert (caught.value.code, caught.value.status) == ("invalid_contract", 422)
        assert counts(trip) == (0, 0, 0, 0, 0, 0)

        done = applied(trip, final, outputs)
        assert (done.reused, done.grouping.snapshot["mode"]) == (False, "chunked")
        assert union(trip) == set(every)
        assert counts(trip) == (len(final["topics"]), 12, 1, 1, 1, 0)

    # Chunk answers handed over for a corpus that now fits one call are a
    # mistake of the caller as well.
    with pytest.raises(ValueError, match="not the chunks"):
        applied(trip, final, outputs)
    # The grouping that was made is the one in force for this input, whatever
    # the budget is now: nothing is made or written a second time.
    again = applied(trip, final, [])
    assert again.reused is True and again.grouping == done.grouping
    assert counts(trip) == (len(final["topics"]), 12, 1, 1, 1, 0)
