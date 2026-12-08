"""What one call of L3 is given at the top of the range (spec/01): 200
photos in 20 topics, each photo with the description, the observation and
the object its accepted analysis holds, all in one data message -- and the
measure of that message, pinned with headroom: with the short texts of the
lane's corpus, and with the texts as long as the contract of L1 allows.

The photos, their analyses, the grouping and the outputs are synthetic
(``tests.l2``). The assets service and the gateway do not exist on this
lane: ``tests.l1`` stands in for them. No model is called.
"""

import uuid

import pytest
from django.test import override_settings

from tests.l1 import Photos
from tests.l2 import Corpus, Model, budget_of, cover, groups_of
from tests.l2 import run as grouped_by
from tests.l3 import Grouped, about, counts
from tests.l3 import models_in_settings as models_in_settings
from tests.l3 import run as run_l3
from travelbook.core.errors import UNPROCESSABLE, ApiError
from travelbook.interview import l3, planning
from travelbook.interview.models import Plan
from travelbook.knowledge import grouping
from travelbook.knowledge.models import ObjectCandidate, Observation, PhotoAnalysis

pytestmark = pytest.mark.django_db

# The whole range the MVP accepts, in equally large topics.
PHOTOS = 200
TOPICS = 20

# The bounds are headroom over what this lane measures (each test prints its
# number): they exist so that a change that grows the message is seen, not so
# that the size is exactly predicted. The decision of the Lead for finding 4
# (ADR-0039): one call stays, nothing is split; what does not fit is
# compacted, rung by rung (``travelbook.knowledge.l3``), and refused before
# the call when even the last rung leaves it over.
BOUND_SHORT = 400_000
BOUND_LONG = 1_000_000


class LongCorpus(Corpus):
    """The corpus of ``tests.l2``, with every text as long as the contract of
    L1 allows: the description 2000, the observation 800, the label 200. The
    rows are written once, so the length is chosen as they are made."""

    def _one(self, world, trip, asset, number, revision, versions, uncertain) -> None:
        world.add("asset", asset["id"], trip)
        certainty = "uncertain" if uncertain else "visible"
        ref = f"asset:{asset['id']}"
        analysis = PhotoAnalysis(
            trip=trip,
            revision=revision,
            asset_ref=ref,
            content_hash=asset["content_hash"],
            status="accepted",
            description="С" * 2000,
            model_call_id=uuid.uuid4(),
            model_id=versions.model_id,
            prompt_version=versions.prompt_version,
            config_version=versions.config_version,
            input_hash="d" * 64,
        )
        self.analyses.append(analysis)
        self.observations.append(
            Observation(
                trip=trip,
                revision=revision,
                asset_ref=ref,
                text="В" * 800,
                certainty=certainty,
                analysis=analysis,
            )
        )
        self.objects.append(
            ObjectCandidate(
                trip=trip,
                revision=revision,
                asset_ref=ref,
                label="ч" * 200,
                attributes=["чашка"],
                certainty=certainty,
                analysis=analysis,
            )
        )


@pytest.fixture
def photos(monkeypatch):
    """The active photos of the test, and the stand-in for the assets service."""
    book = Photos()
    book.install(monkeypatch)
    return book


def grouped(world, trip, photos, *, corpus) -> list[str]:
    """The trip of the corpus, its 200 photos grouped into 20 topics by one
    call of the stand-in: whatever the texts weigh, L2 is given a budget
    that holds them, as the default budget of L2 does for the short texts
    of the lane. The photo references, oldest first."""
    corpus_ = corpus(world, trip, photos, PHOTOS)
    every = corpus_.refs
    fitting = None if corpus is Corpus else {"L2_INPUT_TOKENS": budget_of(trip, parts=1)}
    with override_settings(**(fitting or {})):
        grouped_by(trip, Model(lambda prompt: cover(every, groups_of(every, per=PHOTOS // TOPICS))))
    assert len(grouping.topics_in_force(trip)) == TOPICS
    return every


def measured(world, trip, photos, *, corpus) -> str:
    """The data message of one call of L3 for a trip of 200 photos in 20
    topics, each photo analysed once."""
    every = grouped(world, trip, photos, corpus=corpus)
    context = planning.request_input(trip, grouping.versions_in_force())
    named = {photo["asset_id"] for topic in context["topics"] for photo in topic["photos"]}
    assert named == set(every)
    assert [photo["asset_id"] for photo in context["related_observations"]] == every
    return l3.serialize(context)


def test_the_input_of_one_call_at_200_photos_and_20_topics_is_measured_and_bounded(
    world, trip, photos
):
    """One call carries every photo, each once per overlapping topic, plus
    every observation of every photo. The topics of the grouping here do not
    overlap, so each photo is sent once; the measure is pinned so that
    growth is seen."""
    message = measured(world, trip, photos, corpus=Corpus)
    print(
        f"L3 INPUT AT {PHOTOS} PHOTOS AND {TOPICS} TOPICS (lane corpus): "
        f"{len(message)} characters, {len(message.encode('utf-8'))} bytes"
    )
    assert len(message) <= BOUND_SHORT


def test_the_input_of_one_call_at_200_photos_with_texts_as_long_as_l1_allows(world, trip, photos):
    """The same range with every description, observation and label at its
    contractual maximum: the worst one call of L3 is asked to carry while
    every photo is analysed."""
    message = measured(world, trip, photos, corpus=LongCorpus)
    print(
        f"L3 INPUT AT {PHOTOS} PHOTOS AND {TOPICS} TOPICS (longest texts): "
        f"{len(message)} characters, {len(message.encode('utf-8'))} bytes"
    )
    assert len(message) <= BOUND_LONG


# --- The rungs, and the budget of one call -------------------------------------


def identifiers(node) -> set[str]:
    """Every identifier a context carries, at any depth: what the answer may
    name, and what no rung may ever cut."""
    found: set[str] = set()
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ("id", "asset_id", "local_id") and isinstance(value, str):
                found.add(value)
            found |= identifiers(value)
    elif isinstance(node, list):
        for item in node:
            found |= identifiers(item)
    return found


def test_the_rungs_cut_text_only_and_never_an_identifier():
    """The compaction is deterministic: the first rung reduces, of each photo,
    the observations and the object labels -- the first item of each, cut to
    its beginning; the last rung cuts the description to a beginning, never
    below the floor. What is short stays whole; an identifier, a topic, its
    summary and a description untouched by the rung are what they were."""
    context = {
        "language": "ru",
        "topics": [
            {
                "id": "topic:t1",
                "title": "Тема",
                "summary": "О чём тема",
                "photos": [
                    {
                        "asset_id": "asset:a1",
                        "description": "О" * 500,
                        "objects": [
                            {"id": "object:o1", "label": "л" * 100},
                            {"id": "object:o2", "label": "м" * 100},
                        ],
                    },
                    {"asset_id": "asset:a2", "description": "Коротко", "objects": []},
                ],
            }
        ],
        "related_observations": [
            {"id": "observation:x1", "asset_id": "asset:a1", "text": "н" * 300},
            {"id": "observation:x2", "asset_id": "asset:a1", "text": "п" * 300},
            {"id": "observation:x3", "asset_id": "asset:a2", "text": "р" * 30},
        ],
    }
    first = l3.compact_observations(context)
    [photo, short] = first["topics"][0]["photos"]
    assert photo["description"] == "О" * 500  # the first rung leaves the descriptions
    assert short["description"] == "Коротко"
    assert [found["id"] for found in first["related_observations"]] == [
        "observation:x1",
        "observation:x3",
    ]  # the first item of each photo
    assert first["related_observations"][0]["text"] == "н" * l3.COMPACT_OBSERVATION
    assert first["related_observations"][1]["text"] == "р" * 30  # what is short stays whole
    assert photo["objects"] == [{"id": "object:o1", "label": "л" * l3.COMPACT_LABEL}]
    assert (photo["asset_id"], short["asset_id"], first["topics"][0]["id"]) == (
        "asset:a1",
        "asset:a2",
        "topic:t1",
    )

    second = l3.compact_descriptions(first)
    assert second["topics"][0]["photos"][0]["description"] == "О" * l3.COMPACT_DESCRIPTION
    assert second["topics"][0]["photos"][1]["description"] == "Коротко"
    assert second["related_observations"] == first["related_observations"]
    # The floor: what a rung cut is never below it; what was shorter than it
    # stays whole.
    for topic in second["topics"]:
        for photo in topic["photos"]:
            kept = len(photo["description"])
            original = {
                found["asset_id"]: len(found["description"])
                for found in context["topics"][0]["photos"]
            }[photo["asset_id"]]
            assert kept == original or kept >= l3.PHOTO_TEXT_FLOOR
    # Nothing was invented, and what the rungs leave whole is whole: the
    # identifiers that left are the items the first rung does not keep --
    # the second observation and the second object of the busy photo.
    assert identifiers(context) - identifiers(second) == {"observation:x2", "object:o2"}


def test_the_worst_case_goes_through_every_rung_and_fits_the_budget(world, trip, photos):
    """The corpus with the longest texts does not fit one call as it is; the
    first rung leaves less, the last less again, and what is left is within
    the budget of one call -- every identifier kept, each photo its floor,
    the message measured in bytes as the gateway measures it."""
    grouped(world, trip, photos, corpus=LongCorpus)
    context = planning.request_input(trip, grouping.versions_in_force())
    budget = l3.input_budget()
    assert l3.input_bytes(context) + l3.FRAMING_BYTES > budget

    first = l3.compact_observations(context)
    second = l3.compact_descriptions(first)
    for left in (first, second):
        assert identifiers(left) == identifiers(context)
        assert all(
            len(photo["objects"]) <= l3.COMPACT_ITEMS
            for topic in left["topics"]
            for photo in topic["photos"]
        )
    kept: dict[str, int] = {}
    for found in second["related_observations"]:
        seen = kept.get(found["asset_id"], 0)
        assert seen < l3.COMPACT_ITEMS
        kept[found["asset_id"]] = seen + 1
        assert len(found["text"]) == l3.COMPACT_OBSERVATION

    whole, one, two = (l3.input_bytes(found) for found in (context, first, second))
    print(
        f"L3 INPUT RUNGS AT {PHOTOS} PHOTOS AND {TOPICS} TOPICS: whole {whole} bytes, "
        f"first rung {one} ({one * 100 // whole}%), last rung {two} "
        f"({two * 100 // whole}%), budget {budget}"
    )
    assert one < whole and two < one
    assert two < whole // 2  # the worst case is more than halved by the rungs
    assert two > whole // 20  # and not emptied: the floors of the photos held
    for topic in second["topics"]:
        for photo in topic["photos"]:
            assert len(photo["description"]) >= l3.PHOTO_TEXT_FLOOR
    assert l3.fits(second, budget=budget)


def test_an_input_that_no_rung_brings_within_the_budget_is_refused_before_the_call(
    world, trip, photos
):
    """A budget that even the last rung cannot meet: the job refuses with 422
    ``invalid_input``, naming the size against the budget, asks the model for
    nothing, and keeps why nothing was planned."""
    grouped(world, trip, photos, corpus=LongCorpus)
    context = planning.request_input(trip, grouping.versions_in_force())
    final = l3.compact_descriptions(l3.compact_observations(context))
    size = l3.input_bytes(final) + l3.FRAMING_BYTES
    gateway = Model(about)  # asked once, it fails the test

    with override_settings(L3_INPUT_BYTES=1000), pytest.raises(ApiError) as caught:
        run_l3(trip, gateway)

    assert (caught.value.code, caught.value.status) == ("invalid_input", UNPROCESSABLE)
    assert caught.value.details == {"bytes": size, "budget": 1000}
    assert "L3_INPUT_BYTES" in caught.value.message
    assert gateway.asked == []
    [failure] = Plan.objects.filter(trip=trip, status="failed")
    assert failure.failure["code"] == "invalid_input"
    assert counts(trip)[:2] == (0, 1)


def test_an_input_that_fits_is_sent_whole(world, trip, photos):
    """The ordinary corpus of the lane fits one call: the model is asked with
    the whole data message, byte for byte, and no rung is used."""
    book = Grouped(world, trip, photos)
    gateway = Model(about)

    result = run_l3(trip, gateway)

    assert gateway.calls == 1
    context = book.snapshot().context
    assert gateway.asked[0].user == l3.serialize(context)
    assert "Снимок 0" in gateway.asked[0].user  # a description, whole
    assert l3.fits(context, budget=l3.input_budget())
    assert (result["reused"], counts(trip)[:2]) == (False, (1, 0))
