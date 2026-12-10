"""What one call of L3 is given at the top of the range (spec/01): 200
photos in 20 topics, each photo with the description, the observation and
the object its accepted analysis holds, all in one data message -- and the
measure of that message, in bytes, as the gateway measures it: with the
short texts of the lane's corpus, with the texts as long as the contract of
L1 allows, and with a corpus shaped like production, whose four sizes are
pinned.

The photos, their analyses, the grouping and the outputs are synthetic
(``tests.l2``, ``tests.l3``). The gateway of PR-06/07 does not exist on this
lane and ``tests.l2`` stands in for it; the assets service of PR-04 exists,
and ``tests.l1`` stands in for the one function of it a planner reads
(``trips.services.assets_ready``). No model is called.
"""

import uuid
from types import SimpleNamespace

import pytest
from django.test import override_settings

from tests.l1 import Photos, codes
from tests.l2 import Corpus, Model, budget_of, cover, groups_of, runs_the_handler
from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import run as grouped_by
from tests.l3 import PROVENANCE, about, counts
from tests.l3 import models_in_settings as models_in_settings
from tests.l3 import run as run_l3
from travelbook.core.errors import UNPROCESSABLE, ApiError
from travelbook.interview import l3, planning
from travelbook.interview.models import Plan
from travelbook.knowledge import grouping, l1, services
from travelbook.knowledge.models import ObjectCandidate, Observation, PhotoAnalysis
from travelbook.trips import services as trips_services

# The fixtures of these tests pay the stand-in calls of L2 through the real
# job's path, and the handler refuses a paid call inside a transaction: the
# tests run outside one, as the tests of L1 and L2 do.
pytestmark = [pytest.mark.django_db, runs_the_handler]

# The whole range the MVP accepts, in equally large topics.
PHOTOS = 200
TOPICS = 20

# The bounds are headroom over what this lane measures (each test prints its
# number, in bytes, as the gateway measures an input): they exist so that a
# change that grows the message is seen, not so that the size is exactly
# predicted. The decision of the Lead for finding 4 (ADR-0039): one call
# stays, nothing is split; what does not fit is compacted, rung by rung
# (``travelbook.interview.l3``), and refused before the call when even the
# last rung leaves it over.
BOUND_SHORT = 400_000
BOUND_LONG = 1_500_000

# What a trip shaped like production measured when this was written, in
# bytes (printed by the test): the pins are on purpose -- a change of the
# rungs, of the texts or of the shape is a change of these numbers, and of
# ADR-0039 with them.
PINNED_WHOLE = 1_686_274
PINNED_FIRST = 1_322_114
PINNED_SECOND = 314_114
PINNED_LAST = 79_035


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


class ShapedCorpus(LongCorpus):
    """The corpus shaped like production: the id of a photo is the 42
    characters of its reference -- ``asset:`` and the 36 of a UUID --, and
    the texts are the longest the contract of L1 allows."""

    def __init__(self, world, trip, photos, total, *, uncertain=()):
        self.assets = [photos.add(trip, str(uuid.UUID(int=number))) for number in range(total)]
        self.analyses = []
        self.observations = []
        self.objects = []
        revision = trips_services.revision_in_force(trip)
        versions = l1.Versions.current()
        for number, asset in enumerate(self.assets):
            self._one(world, trip, asset, number, revision, versions, number in uncertain)
        self._write()


# What one analysed photo has asked for already (the collection of L1,
# ``knowledge.analysis``).
def collection_item(ref: str) -> dict:
    return {
        "type": "V01",
        "role": "collection",
        "subject_ref": ref,
        "scope_ref": ref,
        "source_refs": [ref],
        "description": f"Коллекция снимков снимка {ref}",
        "visual_constraints": [],
        "priority": "normal",
        "payload": {"asset_id": ref},
    }


# The claims of a replan: what the interview learned before the photos grew.
CLAIMS = 40


@pytest.fixture
def photos(monkeypatch):
    """The active photos of the test, and the stand-in for the assets service."""
    book = Photos()
    book.install(monkeypatch)
    return book


def grouped(world, trip, photos, *, corpus, total=PHOTOS) -> list[str]:
    """The trip of the corpus, its photos grouped by one call of the
    stand-in: whatever the texts weigh, L2 is given a budget that holds
    them, as the default budget of L2 does for the short texts of the lane.
    The photo references, oldest first."""
    corpus_ = corpus(world, trip, photos, total)
    every = corpus_.refs
    fitting = None if corpus is Corpus else {"L2_INPUT_TOKENS": budget_of(trip, parts=1)}
    with override_settings(**(fitting or {})):
        grouped_by(
            trip, Model(lambda prompt: cover(every, groups_of(every, per=max(total // TOPICS, 1))))
        )
    per = max(total // TOPICS, 1)
    assert len(grouping.topics_in_force(trip)) == (total + per - 1) // per
    return every


def shaped(world, trip, photos) -> list[str]:
    """The trip shaped like production: 200 photos with the longest texts and
    the 42-character references, grouped into 20 topics that overlap at
    about 1.4 memberships per photo; every analysed photo has asked for its
    collection already, and forty claims stand from the interview so far."""
    corpus = ShapedCorpus(world, trip, photos, PHOTOS)
    every = corpus.refs
    # The first eight topics hold the next topic's photos as well: 80
    # memberships more than one each, 280 over all.
    groups = []
    for number in range(TOPICS):
        base = every[number * 10 : (number + 1) * 10]
        if number < 8:
            base = base + every[(number + 1) * 10 : (number + 1) * 10 + 10]
        groups.append(base)
    fitting = {"L2_INPUT_TOKENS": budget_of(trip, parts=1)}
    with override_settings(**fitting):
        grouped_by(trip, Model(lambda prompt: cover(every, groups)))
    assert len(grouping.topics_in_force(trip)) == TOPICS
    # One collection asked for per photo, and the claims of the replan.
    for ref in every:
        services.create_request(trip, collection_item(ref), producer="host")
    for number in range(CLAIMS):
        services.record_claim(
            trip,
            subject_ref=every[number],
            scope_ref=every[number],
            predicate="impression",
            value=f"Впечатление {number}",
            certainty="observed",
            source_refs=[every[number]],
            provenance_value=PROVENANCE,
        )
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
    overlap, so each photo is sent once; the measure is bounded so that
    growth is seen."""
    message = measured(world, trip, photos, corpus=Corpus)
    print(
        f"L3 INPUT AT {PHOTOS} PHOTOS AND {TOPICS} TOPICS (lane corpus): "
        f"{len(message.encode('utf-8'))} bytes"
    )
    assert len(message.encode("utf-8")) <= BOUND_SHORT


def test_the_input_of_one_call_at_200_photos_with_texts_as_long_as_l1_allows(world, trip, photos):
    """The same range with every description, observation and label at its
    contractual maximum: the worst one call of L3 is asked to carry while
    every photo is analysed."""
    message = measured(world, trip, photos, corpus=LongCorpus)
    print(
        f"L3 INPUT AT {PHOTOS} PHOTOS AND {TOPICS} TOPICS (longest texts): "
        f"{len(message.encode('utf-8'))} bytes"
    )
    assert len(message.encode("utf-8")) <= BOUND_LONG


# --- The rungs, and the budget of one call -------------------------------------


def identifiers(node) -> set[str]:
    """Every identifier a context carries, at any depth."""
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


def the_example_context() -> dict:
    """A context of two photos -- one busy, one short -- with two
    observations on the busy one, as the rungs are tested on."""
    return {
        "language": "ru",
        "scope": {"kind": "trip", "ref": "funnel:trip_context"},
        "selected_heroes": [],
        "known_claims": [],
        "available_requests": [],
        "allowed_components": [],
        "budget": l3.Budget(40).data(),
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


def test_the_rungs_cut_the_texts_they_cut_and_drop_whole_items():
    """The compaction is deterministic. The first rung reduces, of each
    photo, the observations and the object labels -- the first item of each,
    cut to its beginning. The second cuts each description to a beginning,
    never below the floor. The last rung, before a refusal, leaves the
    topics' titles and summaries and the photo identifiers: no photo texts,
    no observations, no objects. An identifier is never rewritten; the items
    a rung does not keep leave whole -- and what a call was not sent, it may
    not cite (``shown`` is what was sent)."""
    context = the_example_context()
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

    last = l3.compact_topics(second)
    [topic] = last["topics"]
    assert (topic["id"], topic["title"], topic["summary"]) == ("topic:t1", "Тема", "О чём тема")
    assert topic["photos"] == [{"asset_id": "asset:a1"}, {"asset_id": "asset:a2"}]
    assert last["related_observations"] == []
    # Nothing was invented, and what left, left whole: the second observation
    # and the second object of the busy photo (the first rung), and the
    # observations and the object of both photos (the last rung).
    assert identifiers(context) - identifiers(second) == {"observation:x2", "object:o2"}
    assert identifiers(context) - identifiers(last) == {
        "observation:x1",
        "observation:x2",
        "observation:x3",
        "object:o1",
        "object:o2",
    }


def test_a_compacted_call_citing_what_was_dropped_is_refused():
    """What a call was shown is what was sent to it: a rung dropped the
    second observation of the busy photo, and an answer that cites it is
    refused as ungrounded -- the one that was sent is not."""
    first = l3.compact_observations(the_example_context())
    shown = l3.shown_of(first, assets=["asset:a1", "asset:a2"], memories=[])

    def citing(cited_ref: str) -> dict:
        return {
            "funnels": [
                {
                    "local_id": "f01",
                    "scope_kind": "topic",
                    "scope_ref": "topic:t1",
                    "title": "Тема",
                    "information_goal": "Вспомнить",
                    "steps": [
                        {
                            "stage": 1,
                            "variants": [
                                {
                                    "id": "f01_s1",
                                    "guard_option_ids": [],
                                    "kind": "single",
                                    "question": "Что запомнилось?",
                                    "options": [
                                        {
                                            "id": "f01_yes",
                                            "label": "Да",
                                            "status": "answered",
                                            "claim_drafts": [
                                                {
                                                    "subject_ref": cited_ref,
                                                    "scope_ref": "topic:t1",
                                                    "predicate": "impression",
                                                    "value": "yes",
                                                }
                                            ],
                                            "request_drafts": [],
                                        }
                                    ],
                                    "photo_ids": [],
                                    "photo_context_only": False,
                                    "next_stage": None,
                                }
                            ],
                        }
                    ],
                }
            ],
            "active_order": ["funnel:f01"],
            "backlog_order": [],
        }

    where = "$.funnels[0].steps[0].variants[0].options[0].claim_drafts[0].subject_ref"
    dropped = l3.output_problems(citing("observation:x2"), shown=shown)
    assert (where, "ref") in codes(dropped)
    ungrounded = next(problem for problem in dropped if problem.path == where)
    assert "not something this call was shown" in ungrounded.message
    # The one that was sent is grounded: nothing refuses it here.
    kept = l3.output_problems(citing("observation:x1"), shown=shown)
    assert (where, "ref") not in codes(kept)
    # Objects follow the same rule: the second object of the photo was
    # dropped with the first rung.
    dropped_object = l3.output_problems(citing("object:o2"), shown=shown)
    assert (where, "ref") in codes(dropped_object)
    kept_object = l3.output_problems(citing("object:o1"), shown=shown)
    assert (where, "ref") not in codes(kept_object)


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
        f"first rung {one} ({one * 100 // whole}%), second rung {two} "
        f"({two * 100 // whole}%), budget {budget}"
    )
    assert one < whole and two < one
    assert two < whole // 2  # the worst case is more than halved by the rungs
    assert two > whole // 20  # and not emptied: the floors of the photos held
    for topic in second["topics"]:
        for photo in topic["photos"]:
            assert len(photo["description"]) >= l3.PHOTO_TEXT_FLOOR
    assert l3.fits(second, budget=budget)


# --- A trip shaped like production, pinned -------------------------------------


def test_the_input_of_a_trip_shaped_like_production_is_measured_and_pinned(world, trip, photos):
    """The sizes of one call for a trip shaped like production -- the
    42-character references, one collection asked for per photo, the claims
    of a replan, the topics overlapping at about 1.4 memberships per photo,
    and the longest texts -- pinned in bytes: whole, after the first rung,
    after the second, and at the last rung, which fits the budget of one
    call."""
    every = shaped(world, trip, photos)
    context = planning.request_input(trip, grouping.versions_in_force())
    named = {photo["asset_id"] for topic in context["topics"] for photo in topic["photos"]}
    assert named == set(every)
    assert sum(len(topic["photos"]) for topic in context["topics"]) == 280  # 1.4 per photo
    assert len(context["available_requests"]) == PHOTOS
    assert len(context["known_claims"]) == CLAIMS

    first = l3.compact_observations(context)
    second = l3.compact_descriptions(first)
    last = l3.compact_topics(second)
    whole, one, two, three = (l3.input_bytes(found) for found in (context, first, second, last))
    print(
        f"L3 INPUT SHAPED LIKE PRODUCTION: whole {whole} bytes, first rung {one}, "
        f"second rung {two}, last rung {three}, budget {l3.input_budget()}"
    )
    assert whole == PINNED_WHOLE
    assert one == PINNED_FIRST
    assert two == PINNED_SECOND
    assert three == PINNED_LAST
    assert whole > one > two > three
    assert l3.fits(last, budget=l3.input_budget())


@pytest.mark.parametrize(
    ("budget", "rung"),
    [
        (1_500_000, 1),
        (600_000, 2),
        (120_000, 3),
        (300_000, 3),
    ],
    ids=["the first rung", "the second rung", "the last rung", "the default budget"],
)
def test_the_job_sends_the_first_rung_that_fits(world, trip, photos, budget, rung):
    """Nothing runs an over-budget input through to the completer without a
    rung: the job sends the first rung that fits, byte for byte, and keeps
    how far the rungs went and the three sizes with the plan (spec/07).
    Under the default budget the shaped corpus reaches the last rung: the
    second rung, 314,114 bytes, is over the 300,000."""
    shaped(world, trip, photos)
    context = planning.request_input(trip, grouping.versions_in_force())
    sent = context
    cuts = {
        1: (l3.compact_observations,),
        2: (l3.compact_observations, l3.compact_descriptions),
        3: (l3.compact_observations, l3.compact_descriptions, l3.compact_topics),
    }[rung]
    for cut in cuts:
        sent = cut(sent)
    assert not l3.fits(context, budget=budget)
    assert l3.fits(sent, budget=budget)
    gateway = Model(about)

    with override_settings(L3_INPUT_BYTES=budget):
        result = run_l3(trip, gateway)

    assert gateway.calls == 1
    assert gateway.asked[0].user == l3.serialize(sent)
    kept = Plan.objects.get(pk=result["plan_id"])
    assert kept.compaction == {
        "rung": rung,
        "whole_bytes": l3.input_bytes(context),
        "sent_bytes": l3.input_bytes(sent),
        "budget_bytes": budget,
    }
    overview = planning.overview(trip, planning.versions_in_force())
    assert overview["compaction"] == kept.compaction


def test_an_object_the_compaction_dropped_is_refused_through_the_storage(world, trip, photos):
    """The grounding of the storage is the sent context too: under a budget
    whose rungs drop the objects, an answer that cites one is refused --
    ``planning.validate`` with the sent context's ``shown``, which is what
    both the completer's validators and ``apply`` read."""
    shaped(world, trip, photos)
    context = planning.request_input(trip, grouping.versions_in_force())
    dropped = context["topics"][0]["photos"][0]["objects"][0]["id"]

    def citing(prompt):
        response = about(prompt)
        funnel = response["funnels"][1]
        option = funnel["steps"][0]["variants"][0]["options"][0]
        option["claim_drafts"][0]["subject_ref"] = dropped
        return response

    gateway = Model(citing)

    with override_settings(L3_INPUT_BYTES=120_000), pytest.raises(ApiError) as caught:
        run_l3(trip, gateway)

    assert gateway.calls == 1  # the completer's validators refused it
    problems = caught.value.details["problems"]
    assert any(problem["code"] == "ref" and dropped in problem["message"] for problem in problems)
    assert counts(trip)[:2] == (0, 1)


def test_an_object_the_compaction_dropped_is_refused_through_the_storage_of_apply(
    world, trip, photos
):
    """The grounding of the storage is the sent context on the writer's path
    too: ``apply`` reads the rungs and the ``shown`` of its own input again,
    so the same citing answer handed straight to ``planning.apply`` under the
    same budget is refused -- the text bound holds through ``apply`` -- and
    nothing is written."""
    shaped(world, trip, photos)
    context = planning.request_input(trip, grouping.versions_in_force())
    dropped = context["topics"][0]["photos"][0]["objects"][0]["id"]

    with override_settings(L3_INPUT_BYTES=120_000):
        carried = l3.within_budget(context)
        response = about(SimpleNamespace(user=l3.serialize(carried.context)))
        funnel = response["funnels"][1]
        option = funnel["steps"][0]["variants"][0]["options"][0]
        option["claim_drafts"][0]["subject_ref"] = dropped
        versions = planning.versions_in_force()
        with pytest.raises(ApiError) as caught:
            planning.apply(
                trip,
                response,
                model_call_ids=[uuid.uuid4()],
                model_id=versions.model_id,
                prompt_version=versions.prompt_version,
                config_version=versions.config_version,
            )

    problems = caught.value.details["problems"]
    assert any(problem["code"] == "ref" and dropped in problem["message"] for problem in problems)
    assert counts(trip)[:2] == (0, 0)


def test_one_larger_than_the_last_rung_is_refused_before_the_call(world, trip, photos):
    """A budget below the last rung: the job refuses with 422
    ``invalid_input``, naming the size against the budget, asks the model
    for nothing, and keeps why nothing was planned. For the person it means
    the trip holds more than one call of L3 can plan, and the trip waits in
    ``planning_interview`` until the operator raises ``L3_INPUT_BYTES`` or
    lowers what a plan is asked for."""
    shaped(world, trip, photos)
    context = planning.request_input(trip, grouping.versions_in_force())
    last = l3.compact_topics(l3.compact_descriptions(l3.compact_observations(context)))
    budget = l3.input_bytes(last) + l3.FRAMING_BYTES - 1
    gateway = Model(about)  # asked once, it fails the test

    with override_settings(L3_INPUT_BYTES=budget), pytest.raises(ApiError) as caught:
        run_l3(trip, gateway)

    assert (caught.value.code, caught.value.status) == ("invalid_input", UNPROCESSABLE)
    assert caught.value.details == {
        "bytes": l3.input_bytes(last) + l3.FRAMING_BYTES,
        "budget": budget,
    }
    assert "L3_INPUT_BYTES" in caught.value.message
    assert gateway.asked == []
    [failure] = Plan.objects.filter(trip=trip, status="failed")
    assert failure.failure["code"] == "invalid_input"
    assert counts(trip)[:2] == (0, 1)


def test_an_input_that_fits_is_sent_whole(world, trip, photos):
    """A trip whose input fits -- two photos, with the longest texts the
    contract allows, longer than any cut -- is sent whole: byte for byte
    what the input is, no rung used."""
    every = grouped(world, trip, photos, corpus=LongCorpus, total=2)
    context = planning.request_input(trip, grouping.versions_in_force())
    gateway = Model(about)

    result = run_l3(trip, gateway)

    assert gateway.calls == 1
    assert gateway.asked[0].user == l3.serialize(context)
    assert "С" * 2000 in gateway.asked[0].user  # a description, longer than any cut
    assert {photo["asset_id"] for topic in context["topics"] for photo in topic["photos"]} == set(
        every
    )
    assert l3.fits(context, budget=l3.input_budget())
    assert (result["reused"], counts(trip)[:2]) == (False, (1, 0))
    kept = Plan.objects.get(pk=result["plan_id"])
    assert kept.compaction["rung"] == 0
