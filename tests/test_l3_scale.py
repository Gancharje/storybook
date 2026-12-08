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
from tests.l3 import models_in_settings as models_in_settings
from travelbook.knowledge import grouping, l3, planning
from travelbook.knowledge.models import ObjectCandidate, Observation, PhotoAnalysis

pytestmark = pytest.mark.django_db

# The whole range the MVP accepts, in equally large topics.
PHOTOS = 200
TOPICS = 20

# The bounds are headroom over what this lane measures (each test prints its
# number): they exist so that a change that grows the message is seen, not so
# that the size is exactly predicted. What to do about a message that is
# large even when every text is as long as the contract allows -- the split
# into per-topic generation that spec/03 names -- is a decision for the Lead
# before the 200-photo gate, recorded with the measures in ADR-0039; nothing
# is split here.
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


def measured(world, trip, photos, *, corpus) -> str:
    """The data message of one call of L3 for a trip of 200 photos in 20
    topics, each photo analysed once."""
    corpus_ = corpus(world, trip, photos, PHOTOS)
    every = corpus_.refs
    # The grouping of L2 is this test's stand-in: whatever the texts weigh,
    # the 200 photos are grouped in one call, as the default budget of L2
    # does for the short texts of the lane.
    fitting = None if corpus is Corpus else {"L2_INPUT_TOKENS": budget_of(trip, parts=1)}
    with override_settings(**(fitting or {})):
        grouped_by(trip, Model(lambda prompt: cover(every, groups_of(every, per=PHOTOS // TOPICS))))
    assert len(grouping.topics_in_force(trip)) == TOPICS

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
