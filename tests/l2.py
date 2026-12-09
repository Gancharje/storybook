"""Helpers of the tests of L2 (PR-09).

The photos, their analyses and the outputs are synthetic, made here. The
assets service of PR-04 and the gateway of PR-06/07 are stood in for by
``tests.l1`` (``Photos``, ``Gateway``), because a lane writes and tests its
module before they exist:

* ``example_shown`` -- what a call on the two photos of the handoff's example
  is shown, from the analyses of the example (``l1.json``, ``l1_second.json``);
  no database is needed;
* ``Corpus`` -- ``total`` photos of a trip, oldest first, each with one
  accepted analysis of L1 under the versions in force (a description, one
  observation, one object), written in bulk where the pipeline of L1 is not
  what is tested;
* ``cover`` -- an output of L2 that covers photos with topics;
* ``Job`` -- a job as its handler sees it (``jobs.interface.Job``);
* ``Model`` -- a gateway stand-in whose one answer serves every call, and
  ``answering`` -- an answer that follows what each call was given: the photos
  of a chunk in threes, and a reconciliation that keeps the last photo a topic
  of its own.

The outputs under ``fixtures/handoff/l2`` are synthetic too (``cases.json``).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from django.test import override_settings

from tests import handoff
from tests.l1 import MODEL as L1_MODEL
from tests.l1 import Gateway
from travelbook.knowledge import analysis, grouping, l1, l2, l2_job
from travelbook.knowledge.models import (
    Grouping,
    ObjectCandidate,
    Observation,
    PhotoAnalysis,
    TopicMembership,
)
from travelbook.trips import services as trips_services

FIXTURES = Path(__file__).with_name("fixtures") / "handoff" / "l2"
# The model the tests say L2 runs under; no model is called.
MODEL = "fixture:l2"
LANGUAGE = "ru"
# The last photo of the corpus of 200 that PE-06 makes: rare, and easy to
# lose between the chunks.
RARE = "asset:a199"

P01, P02 = "asset:p01", "asset:p02"


@pytest.fixture(autouse=True)
def models_in_settings():
    """The settings name the models the stand-ins run under, as they name real
    ones: what the versions in force say is what the records were made under."""
    with override_settings(RUNWARE_MODEL_L1=L1_MODEL, RUNWARE_MODEL_L2=MODEL):
        yield


@pytest.fixture
def paid_calls_outside_a_transaction(transactional_db):
    """A database the tests of the handler use outside a transaction. The
    handler of L2 refuses to pay for a call inside one (``l2_job._ask``), as
    the gateway requires of a paid call; ``transactional_db`` takes
    precedence over a plain ``django_db`` mark (pytest-django)."""


# What the tests that run a handler (``run``, or a helper that calls it) are
# marked with: they alone need the database outside a transaction, and the
# tests that only read or write records keep the faster rolled-back one.
runs_the_handler = pytest.mark.usefixtures("paid_calls_outside_a_transaction")


def cases() -> list[dict]:
    """The case specifications as the fixtures carry them."""
    book = json.loads((FIXTURES / "cases.json").read_bytes())
    assert book["label"] == "SYNTHETIC TEST ONLY"
    return book["cases"]


def case(name: str) -> dict:
    """One fixture file of ``fixtures/handoff/l2``."""
    return json.loads((FIXTURES / name).read_bytes())


def entry_of(name: str) -> dict:
    """What L2 is shown of one photo, from an output of L1 of the handoff's
    example (``l1``, ``l1_second``): a local ID of the example stands for the
    canonical one with the same token (``object:cup``, ``observation:ob1``)."""
    output = handoff.example(name)
    return l2.photo(
        output["asset_id"],
        description=output["description"],
        observations=[
            {
                "id": f"observation:{item['local_id']}",
                "text": item["text"],
                "certainty": item["certainty"],
            }
            for item in output["observations"]
        ],
        objects=[
            {
                "id": f"object:{item['local_id']}",
                "label": item["label"],
                "attributes": item["attributes"],
                "certainty": item["certainty"],
            }
            for item in output["objects"]
        ],
    )


def example_shown() -> l2.Shown:
    """What a call on the two photos of the handoff's example is shown."""
    return l2.shown_of([entry_of("l1"), entry_of("l1_second")])


def ref_of(number: int) -> str:
    return f"asset:a{number:03d}"


def photos(total: int) -> list[dict]:
    """``total`` synthetic photos as L2 is shown them, without a database:
    ``asset:a000`` onwards, each with a description, an observation and an
    object under references of the same number."""
    return [
        l2.photo(
            ref_of(number),
            description=f"Снимок {number}: чашка кофе и уличная еда",
            observations=[
                {"id": f"observation:o{number}", "text": "Видна чашка", "certainty": "visible"}
            ],
            objects=[
                {
                    "id": f"object:o{number}",
                    "label": "чашка",
                    "attributes": ["чашка"],
                    "certainty": "visible",
                }
            ],
        )
        for number in range(total)
    ]


class Corpus:
    """``total`` photos of a trip with their accepted analyses of L1. The
    analyses of the photos whose number is in ``uncertain`` saw their
    observation and their object uncertainly."""

    def __init__(self, world, trip, photos, total: int, *, uncertain: Sequence[int] = ()):
        self.assets = [photos.add(trip, f"a{number:03d}") for number in range(total)]
        self.analyses: list[PhotoAnalysis] = []
        self.observations: list[Observation] = []
        self.objects: list[ObjectCandidate] = []
        revision = trips_services.revision_in_force(trip)
        versions = l1.Versions.current()
        for number, asset in enumerate(self.assets):
            self._one(world, trip, asset, number, revision, versions, number in uncertain)
        self._write()

    def _one(
        self, world, trip, asset: dict, number: int, revision, versions, uncertain: bool
    ) -> None:
        """The analysis of one photo and what it saw; written by ``_write``."""
        world.add("asset", asset["id"], trip)
        ref = f"asset:{asset['id']}"
        analysis = PhotoAnalysis(
            trip=trip,
            revision=revision,
            asset_ref=ref,
            content_hash=asset["content_hash"],
            status="accepted",
            description=f"Снимок {number}: чашка кофе и уличная еда",
            model_call_id=uuid.uuid4(),
            model_id=versions.model_id,
            prompt_version=versions.prompt_version,
            config_version=versions.config_version,
            input_hash="d" * 64,
        )
        certainty = "uncertain" if uncertain else "visible"
        self.analyses.append(analysis)
        self.observations.append(
            Observation(
                trip=trip,
                revision=revision,
                asset_ref=ref,
                text="Видна чашка",
                certainty=certainty,
                analysis=analysis,
            )
        )
        self.objects.append(
            ObjectCandidate(
                trip=trip,
                revision=revision,
                asset_ref=ref,
                label="чашка",
                attributes=["чашка"],
                certainty=certainty,
                analysis=analysis,
            )
        )

    def _write(self) -> None:
        PhotoAnalysis.objects.bulk_create(self.analyses)
        Observation.objects.bulk_create(self.observations)
        ObjectCandidate.objects.bulk_create(self.objects)
        self.analyses, self.observations, self.objects = [], [], []

    def add(self, world, trip, photos, number: int, *, uncertain: bool = False) -> str:
        """One more photo, ``asset:a<number>``, analysed in the revision in
        force; its reference."""
        asset = photos.add(trip, f"a{number:03d}")
        self.assets.append(asset)
        self._one(
            world,
            trip,
            asset,
            number,
            trips_services.revision_in_force(trip),
            l1.Versions.current(),
            uncertain,
        )
        self._write()
        return f"asset:{asset['id']}"

    @property
    def refs(self) -> list[str]:
        """The photos, oldest first."""
        return [f"asset:{asset['id']}" for asset in self.assets]

    def objects_of(self, trip) -> dict[str, str]:
        """``{photo: the object its analysis located}``."""
        return {
            found.asset_ref: f"object:{found.id}"
            for found in ObjectCandidate.objects.filter(trip=trip, asset_ref__in=self.refs)
        }

    def observations_of(self, trip) -> dict[str, str]:
        """``{photo: the observation its analysis made}``."""
        return {
            seen.asset_ref: f"observation:{seen.id}"
            for seen in Observation.objects.filter(trip=trip, asset_ref__in=self.refs)
        }


def cover(assets: Sequence[str], groups: Sequence[Sequence[str]] | None = None, **changes) -> dict:
    """An output of L2 that covers every photo of ``assets``: one topic for
    each group of ``groups``, or one topic for all when there is none."""
    held = [list(group) for group in groups] if groups else [list(assets)]
    return {
        "topics": [
            {
                "local_id": f"t{number}",
                "title": f"Тема {number}",
                "summary": f"Что объединяет снимки темы {number}",
                "asset_ids": list(group),
                "object_ids": [],
            }
            for number, group in enumerate(held)
        ],
        "relations": [],
        "requests": [],
    } | changes


@dataclass
class Job:
    """A job as its handler sees it (``jobs.interface.Job``): its trip, the
    revision it was made for, the attempt, and the cap of attempts the runner
    enforces. The job of L2 reads no payload."""

    trip: object
    revision: int = 1
    attempts: int = 1
    max_attempts: int = 4
    result: Mapping = field(default_factory=dict)
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    payload: Mapping = field(default_factory=dict)


def run(trip, gateway, **job) -> dict:
    return l2_job.make_handler(gateway, model_id=MODEL)(Job(trip, **job))


def counts(trip) -> tuple[int, ...]:
    """How many records a trip has: topics, memberships, relations, requests
    of L2, groupings accepted, groupings failed."""
    return (
        trip.topic_set.count(),
        trip.topicmembership_set.count(),
        trip.relation_set.count(),
        trip.component_requests.filter(producer="L2").count(),
        Grouping.objects.filter(trip=trip, status="accepted").count(),
        Grouping.objects.filter(trip=trip, status="failed").count(),
    )


# --- A model that answers about what it was given -----------------------------


class Model(Gateway):
    """A gateway stand-in whose one answer serves every call: the chunks of a
    corpus that does not fit one call, and the call that reconciles them.
    ``asked`` keeps the prompt of each call, in order."""

    def __init__(self, answer: Callable):
        super().__init__()
        self.answer = answer

    def __call__(self, prompt, **given) -> dict:
        self.outputs.append(self.answer)
        return super().__call__(prompt, **given)


def held(prompt) -> list[str]:
    """The photos a call about one chunk was given, oldest first."""
    return [photo["asset_id"] for photo in json.loads(prompt.user)["photos"]]


def every_photo(total: int) -> list[str]:
    """The photos of a corpus of ``total``, oldest first."""
    return [ref_of(number) for number in range(total)]


def groups_of(assets: list[str], *, per: int = 3) -> list[list[str]]:
    """``per`` photos together; the last few together too."""
    return [assets[start : start + per] for start in range(0, len(assets), per)]


def in_threes(prompt) -> dict:
    """What the stand-in answers for the photos a call was given: three
    together in a topic, the last few together too."""
    return cover(held(prompt), groups_of(held(prompt)))


def reconciled(index: dict) -> dict:
    """What the call that reconciles answers for an index: the photos in
    threes and the last photo a topic of its own, a relation between the
    topic before it and it, and a header illustration asked for it."""
    every = index["asset_ids"]
    rare = every[-1]
    groups = [*groups_of(every[:-1]), [rare]]
    last, before = f"topic:t{len(groups) - 1}", f"topic:t{len(groups) - 2}"
    return cover(
        every,
        groups,
        relations=[
            {
                "left_ref": before,
                "right_ref": last,
                "kind": "context",
                "source_refs": [rare],
                "description": "Последний снимок снят там же",
            }
        ],
        requests=[
            {
                "local_id": "header",
                "type": "V06",
                "role": "header_art",
                "subject_ref": last,
                "scope_ref": last,
                "source_refs": [rare],
                "description": "Иллюстрация последнего снимка",
                "visual_constraints": [],
                "priority": "normal",
                "payload": {
                    "topic_ref": last,
                    "asset_ids": [rare],
                    "description": "Иллюстрация последнего снимка",
                },
            }
        ],
    )


def one_long_topic_per_photo(assets: list[str]) -> dict:
    """One topic per photo, each as long as the contract allows."""
    answer = cover(assets, [[asset] for asset in assets])
    for topic in answer["topics"]:
        topic["title"] = "Т" * 200
        topic["summary"] = "Д" * 1000
    return answer


def answering(chunk: Callable = in_threes, reconciliation: Callable = reconciled) -> Callable:
    """A model that answers each chunk with what ``chunk`` says for the prompt
    and the reconciliation with ``reconciliation``."""

    def answer(prompt):
        if prompt.selector == l2.RECONCILIATION:
            return reconciliation(json.loads(prompt.user)["reconciliation"])
        return chunk(prompt)

    return answer


# --- What the tests read back -------------------------------------------------


def union(trip) -> set[str]:
    """The photos that are in at least one topic of the trip."""
    return set(
        TopicMembership.objects.filter(trip=trip, object_ref="").values_list("asset_ref", flat=True)
    )


def members_of(grouping) -> list[set[str]]:
    """The photos of each topic of a grouping, in the order of the output."""
    return [
        {member.asset_ref for member in topic.memberships.all()}
        for topic in grouping.topics.order_by("position")
    ]


def the_accepted(trip) -> Grouping:
    """The accepted grouping of the trip, when it is the only one."""
    return Grouping.objects.get(trip=trip, status="accepted")


def failed_of(trip) -> Grouping:
    """The failed attempt of the trip, when it is the only one."""
    [kept] = Grouping.objects.filter(trip=trip, status="failed")
    return kept


def budget_of(trip, *, parts: int) -> int:
    """A budget of one call under which the corpus of the trip -- photos of
    one size -- is split into ``parts`` chunks: the system message, the
    reserve for the answer, the contract, a ``parts`` of the photos, and room
    for one more."""
    found = grouping.snapshot(trip, analysis.versions_in_force())
    sizes = [l2.estimate_tokens(l2.serialize(entry)) + 1 for entry in found.photos]
    empty = l2.estimate_tokens(l2.serialize(l2.build_context(language=LANGUAGE, photos=[])))
    return (
        l2.estimate_tokens(l2.system_prompt())
        + l2.output_reserve()
        + empty
        + sum(sizes) // parts
        + max(sizes)
    )


def split_of(trip) -> list[list[str]]:
    """The chunks the plan makes of the photos of the trip, as the budget says."""
    found = grouping.snapshot(trip, analysis.versions_in_force())
    return [
        [entry["asset_id"] for entry in chunk]
        for chunk in l2.plan(found.photos, language=LANGUAGE).chunks
    ]


__all__ = [
    "FIXTURES",
    "LANGUAGE",
    "MODEL",
    "P01",
    "P02",
    "RARE",
    "Corpus",
    "Job",
    "Model",
    "answering",
    "budget_of",
    "case",
    "cases",
    "counts",
    "cover",
    "entry_of",
    "every_photo",
    "example_shown",
    "failed_of",
    "groups_of",
    "held",
    "in_threes",
    "members_of",
    "models_in_settings",
    "one_long_topic_per_photo",
    "photos",
    "reconciled",
    "ref_of",
    "run",
    "split_of",
    "the_accepted",
    "union",
]
