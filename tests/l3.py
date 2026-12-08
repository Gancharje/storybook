"""Helpers of the tests of L3 (PR-10).

The photos, their analyses, the groupings, the memories and the outputs are
synthetic, made here or under ``fixtures/handoff/l3``. The assets service and
the gateway do not exist on this lane: ``tests.l1`` and ``tests.l2`` stand in
for them, and no model is called.

* ``source`` -- the typed input of a call on the trip of the handoff's
  example, without a database: two topics (``topic:food`` with the photos
  ``p01`` and ``p02``, ``topic:street`` with ``p02``);
* ``shown`` -- what such a call was shown, which is what its answer may name;
* ``visual``, ``context_funnel`` and ``answer`` -- outputs of L3 built to the
  state of a test;
* ``Grouped`` -- a trip whose photos are analysed and grouped by the stand-ins
  of L1 and L2, with the readable ids of the examples as aliases for the
  canonical ones;
* ``Job`` -- a job as its handler sees it (``jobs.interface.Job``), and
  ``run`` -- the handler of L3 on it;
* ``Repairing`` -- ``gateway.complete`` as the runtime protocol has it: one
  repair, then a refusal.
"""

from __future__ import annotations

import copy
import json
import uuid
from collections.abc import Sequence
from pathlib import Path

import pytest
from django.db import transaction
from django.test import override_settings

from tests import handoff
from tests.l1 import MODEL as L1_MODEL
from tests.l1 import Gateway, codes
from tests.l2 import MODEL as L2_MODEL
from tests.l2 import Corpus, Job, Model, cover
from tests.l2 import run as grouped_by
from travelbook.contracts.problems import Problem, refusal
from travelbook.gateway.interface import Answer
from travelbook.knowledge import grouping, l3, l3_job, planning, refs, services
from travelbook.knowledge.models import (
    Claim,
    Evidence,
    Funnel,
    Grouping,
    Memory,
    Plan,
    Stage,
    Variant,
)
from travelbook.trips import services as trips_services
from travelbook.trips.limits import as_json, current
from travelbook.trips.models import Revision, Trip

FIXTURES = Path(__file__).with_name("fixtures") / "handoff" / "l3"
# The model the tests say L3 runs under; no model is called.
MODEL = "fixture:l3"
LANGUAGE = "ru"

# The readable ids of the examples, as the fixtures use them.
TOPIC, STREET, MEMORY = "topic:food", "topic:street", "memory:m01"
P01, P02 = "asset:p01", "asset:p02"

PROVENANCE = {
    "producer": "L4",
    "model_call": str(uuid.uuid4()),
    "model_id": "fixture:l4",
    "prompt_version": "a" * 64,
    "input_hash": "b" * 64,
}


@pytest.fixture(autouse=True)
def models_in_settings():
    """The settings name the models the stand-ins run under, as they name real
    ones: what the versions in force say is what the records were made under."""
    with override_settings(
        RUNWARE_MODEL_L1=L1_MODEL, RUNWARE_MODEL_L2=L2_MODEL, RUNWARE_MODEL_L3=MODEL
    ):
        yield


def cases() -> list[dict]:
    """The case specifications as the fixtures carry them."""
    book = json.loads((FIXTURES / "cases.json").read_bytes())
    assert book["label"] == "SYNTHETIC TEST ONLY"
    return book["cases"]


def case(name: str) -> dict:
    """One fixture file of ``fixtures/handoff/l3``."""
    return json.loads((FIXTURES / name).read_bytes())


def mutated(change, base: dict | None = None) -> dict:
    """``base`` (the example of the handoff by default) with ``change`` made to it."""
    response = copy.deepcopy(base if base is not None else handoff.example("l3"))
    change(response)
    return response


# --- Without a database -------------------------------------------------------


def source(
    *,
    budget: l3.Budget | None = None,
    scope: l3.Scope | None = None,
    heroes: Sequence[str] = (),
    claims: Sequence[dict] = (),
    observations: Sequence[dict] = (),
    requests: Sequence[dict] = (),
) -> l3.Input:
    """The input of a call on the trip of the example: two topics and no
    claim, no hero and no request, unless a test gives them."""
    p01 = l3.photo(P01, description="Чашка кофе", objects=[{"id": "object:cup", "label": "чашка"}])
    p02 = l3.photo(
        P02,
        description="Продавец у жаровни",
        objects=[{"id": "object:vendor", "label": "продавец"}],
    )
    return l3.Input(
        LANGUAGE,
        scope or l3.Scope.trip(),
        (
            l3.topic(TOPIC, title="Еда и напитки", summary="Кофе и уличная еда", photos=[p01, p02]),
            l3.topic(STREET, title="Улица", summary="Продавец у жаровни на улице", photos=[p02]),
        ),
        related_observations=tuple(observations),
        known_claims=tuple(claims),
        selected_heroes=tuple(heroes),
        available_requests=tuple(requests),
        budget=budget if budget is not None else l3.Budget(40),
    )


def shown(*, of: l3.Input | None = None, memories: Sequence[str] = (MEMORY,), **given) -> l3.Shown:
    """What a call on the example is shown: the two photos of the trip and the
    memory ``m01``, besides the input ``of`` -- ``source(**given)`` by default."""
    return l3.shown_of(
        (of if of is not None else source(**given)).context(), assets=[P01, P02], memories=memories
    )


def problems_of(response: object, shown: l3.Shown | None = None) -> list[Problem]:
    return l3.output_problems(response, shown=shown if shown is not None else shown_of_example())


def option(
    ident: str,
    label: str,
    status: str = "answered",
    *,
    scope: str = TOPIC,
    predicate: str = "impression",
    value="yes",
) -> dict:
    """An option of an output built here: one that states something about
    ``scope`` -- its subject and its scope --, or one of the statuses that
    state nothing (and then without a draft)."""
    draft = {"subject_ref": scope, "scope_ref": scope, "predicate": predicate, "value": value}
    return {
        "id": ident,
        "label": label,
        "status": status,
        "claim_drafts": [draft] if status == "answered" else [],
        "request_drafts": [],
    }


def visual(local: str, scope: str, photos: Sequence[str], *, kind: str | None = None) -> dict:
    """A visual funnel of four stages about ``scope``, built to be accepted:
    the stages 1, 2 and 4 ask, the stage 3 chooses a hero among ``photos`` --
    or does not apply when there is none (``kind`` forces the kind of stage 3)."""
    ident = f"{local}_"
    return {
        "local_id": local,
        "scope_kind": scope.partition(":")[0],
        "scope_ref": scope,
        "title": f"Тема {local}",
        "information_goal": "Вспомнить личное впечатление",
        "steps": [
            {
                "stage": 1,
                "variants": [
                    {
                        "id": f"{ident}s1",
                        "guard_option_ids": [],
                        "kind": "single",
                        "question": "Что запомнилось?",
                        "options": [
                            option(f"{ident}yes", "Да", scope=scope),
                            option(f"{ident}no", "Не пробовал", "not_tried"),
                        ],
                        "photo_ids": [],
                        "photo_context_only": False,
                        "next_stage": 2,
                    }
                ],
            },
            {
                "stage": 2,
                "variants": [
                    {
                        "id": f"{ident}s2",
                        "guard_option_ids": [],
                        "kind": "single",
                        "question": "Что именно?",
                        "options": [
                            option(
                                f"{ident}detail", "Подробности", scope=scope, predicate="detail"
                            ),
                            option(f"{ident}none", "Ничего", "none"),
                        ],
                        "photo_ids": [],
                        "photo_context_only": False,
                        "next_stage": 3,
                    }
                ],
            },
            {
                "stage": 3,
                "variants": [
                    {
                        "id": f"{ident}s3",
                        "guard_option_ids": [],
                        "kind": kind or ("photo" if photos else "not_applicable"),
                        "question": "Какое фото представляет это?" if photos else None,
                        "options": [],
                        "photo_ids": list(photos),
                        "photo_context_only": False,
                        "next_stage": 4,
                    }
                ],
            },
            {
                "stage": 4,
                "variants": [
                    {
                        "id": f"{ident}s4",
                        "guard_option_ids": [],
                        "kind": "cue",
                        "question": "Что вспоминается?",
                        "options": [],
                        "photo_ids": [],
                        "photo_context_only": False,
                        "next_stage": None,
                    }
                ],
            },
        ],
    }


def context_funnel(local: str = "context") -> dict:
    """The trip context: stored under the reserved scope, in no order."""
    return {
        "local_id": local,
        "scope_kind": "trip",
        "scope_ref": "funnel:trip_context",
        "title": "О поездке",
        "information_goal": "Собрать контекст поездки",
        "steps": [
            {
                "stage": 1,
                "variants": [
                    {
                        "id": f"{local}_c1",
                        "guard_option_ids": [],
                        "kind": "single",
                        "question": "Кто был с тобой?",
                        "options": [
                            {
                                "id": f"{local}_alone",
                                "label": "Один",
                                "status": "answered",
                                "claim_drafts": [
                                    {
                                        "subject_ref": "funnel:trip_context",
                                        "scope_ref": "funnel:trip_context",
                                        "predicate": "company",
                                        "value": "alone",
                                    }
                                ],
                                "request_drafts": [],
                            },
                            option(f"{local}_unknown", "Не хочу говорить", "unknown"),
                        ],
                        "photo_ids": [],
                        "photo_context_only": False,
                        "next_stage": 2,
                    }
                ],
            },
            {"stage": 2, "variants": [cue(f"{local}_c2", "Что было целью поездки?", 3)]},
            {"stage": 3, "variants": [not_applicable(f"{local}_c3")]},
            {"stage": 4, "variants": [cue(f"{local}_c4", "Одной фразой об этой поездке?", None)]},
        ],
    }


def cue(ident: str, question: str, following: int | None) -> dict:
    return {
        "id": ident,
        "guard_option_ids": [],
        "kind": "cue",
        "question": question,
        "options": [],
        "photo_ids": [],
        "photo_context_only": False,
        "next_stage": following,
    }


def not_applicable(ident: str, following: int | None = 4) -> dict:
    return {
        "id": ident,
        "guard_option_ids": [],
        "kind": "not_applicable",
        "question": None,
        "options": [],
        "photo_ids": [],
        "photo_context_only": False,
        "next_stage": following,
    }


def answer(
    funnels: Sequence[dict], active: Sequence[str] | None = None, backlog: Sequence[str] = ()
) -> dict:
    """An output of L3 that orders its funnels: every displayed funnel in
    ``active`` (all of them by default) and the others in ``backlog``; the
    trip context in neither."""
    active = (
        [f["local_id"] for f in funnels if f["scope_kind"] != "trip"]
        if active is None
        else list(active)
    )
    backlog = list(backlog)
    for funnel in funnels:
        if funnel["scope_kind"] == "trip":
            assert funnel["local_id"] not in active + backlog
    return {
        "funnels": list(funnels),
        "active_order": [f"funnel:{local}" for local in active],
        "backlog_order": [f"funnel:{local}" for local in backlog],
    }


# --- With the database --------------------------------------------------------


class Grouped:
    """A trip whose photos are analysed and grouped by the stand-ins of L1 and
    L2, as L3 needs it: its accepted grouping, its topics in force (``food``
    and ``street`` for two photos), and the readable ids of the examples as
    aliases for the canonical ones."""

    def __init__(self, world, trip, photos, *, total: int = 2, groups=None):
        self.world, self.trip, self.photos = world, trip, photos
        self.corpus = Corpus(world, trip, photos, total)
        every = self.corpus.refs
        if groups is None:
            groups = [every, every[1:]] if total == 2 else [every]
        output = cover(every, groups)
        self.grouping = Grouping.objects.get(
            pk=grouped_by(trip, Model(lambda prompt: output))["grouping_id"]
        )
        self.topics = list(self.grouping.topics.order_by("position"))
        self.aliases = {TOPIC: str(refs.topic_ref(self.topics[0])), P01: every[0], P02: every[1]}
        if len(self.topics) > 1:
            self.aliases[STREET] = str(refs.topic_ref(self.topics[1]))

    def fixtured(self, name: str) -> dict:
        """A fixture of ``fixtures/handoff/l3`` with the canonical references."""
        return handoff.substitute(case(name), self.aliases)

    def remember(self, ident: str = "m01") -> Memory:
        """A memory of the trip the fixtures name ``memory:<ident>``."""
        self.world.add("answer", f"a_{ident}", self.trip, text="Долго ждали на вокзале")
        memory = services.record_memory(
            self.trip,
            summary="Дорога домой",
            answer_refs=[f"answer:a_{ident}"],
            claims=[],
            topic_refs=[self.aliases[TOPIC]],
            event_asset_ids=[],
            context_asset_ids=[],
            visual_constraints=[],
            priority="normal",
            provenance_value=PROVENANCE,
        )
        self.aliases[f"memory:{ident}"] = str(refs.memory_ref(memory))
        return memory

    def snapshot(self, **given) -> planning.Snapshot:
        return planning.snapshot(self.trip, grouping.versions_in_force(), **given)

    def versions(self) -> l3.Versions:
        return l3.Versions.current(MODEL)


def move_on(trip) -> int:
    """Move a trip to its next revision, with the limits in force as its
    revision keeps them (``tests.l1.move_on`` predates the limits of PR-04,
    and a plan reads the ``max_system_steps`` of the revision)."""
    with transaction.atomic():
        number = trip.current_revision + 1
        Revision.objects.create(
            trip=trip, number=number, reason=Revision.Reason.CREATED, limits=as_json(current())
        )
        Trip.objects.filter(pk=trip.pk).update(current_revision=number)
    return trips_services.revision_in_force(trip).number


def shown_of_example() -> l3.Shown:
    """The default of ``problems_of``: what a call on the example is shown."""
    return shown()


def about(prompt, *, active: int | None = None) -> dict:
    """What a model that answers about what it was given says for the plan of
    a trip: the trip context and one visual funnel for each topic it was
    shown, with the photos of that topic. The first topic funnel is active and
    the others wait in the backlog -- or the first ``active`` of them are."""
    context = json.loads(prompt.user)
    listed = [
        context_funnel(),
        *(
            visual(f"t{number}", topic["id"], [photo["asset_id"] for photo in topic["photos"]])
            for number, topic in enumerate(context["topics"])
        ),
    ]
    shown = [funnel["local_id"] for funnel in listed[1:]]
    first = shown[:active] if active is not None else shown[:1]
    return answer(listed, active=first, backlog=[local for local in shown if local not in first])


def run(trip, gateway, **job) -> dict:
    return l3_job.make_handler(gateway, model_id=MODEL)(Job(trip, **job))


class Repairing(Gateway):
    """Stands in for ``gateway.complete`` as the runtime protocol has it
    (spec/03): an answer the validators refuse is repaired once -- the model
    is asked again, with what was wrong -- and refused for good when the
    second answer fails too. ``repairs`` keeps the problems each repair was
    given."""

    def __init__(self, *outputs):
        super().__init__(*outputs)
        self.repairs: list[list[dict]] = []

    def __call__(self, prompt, *, trip, job=None, schema=None, validate=None) -> Answer:
        self.schemas.append(schema)
        output = self._ask(prompt)
        found = self.read(output(prompt) if callable(output) else output)
        problems = list(validate(found)) if validate is not None else []
        if problems and self.outputs:
            # The one repair: the same call again, with the problems.
            self.repairs.append([problem.as_json() for problem in problems])
            output = self._ask(prompt)
            found = self.read(output(prompt) if callable(output) else output)
            problems = list(validate(found)) if validate is not None else []
        if problems:
            raise refusal(problems)
        answer = Answer(
            data=found,
            model_call_id=uuid.uuid4(),
            usage={"input_tokens": 1000, "output_tokens": 100},
            cost_usd=None,
        )
        self.answers.append(answer)
        return answer

    def _ask(self, prompt):
        self.asked.append(prompt)
        if not self.outputs:
            raise AssertionError("the model was asked once more than the test answers")
        output = self.outputs.pop(0)
        if isinstance(output, BaseException):
            raise output
        return output


def counts(trip) -> tuple[int, ...]:
    """How many records a trip has: plans accepted, plans failed, funnels,
    stages, variants, claims, memories, evidence rows, component requests."""
    return (
        Plan.objects.filter(trip=trip, status="accepted").count(),
        Plan.objects.filter(trip=trip, status="failed").count(),
        Funnel.objects.filter(trip=trip).count(),
        Stage.objects.filter(trip=trip).count(),
        Variant.objects.filter(trip=trip).count(),
        Claim.objects.filter(trip=trip).count(),
        Memory.objects.filter(trip=trip).count(),
        Evidence.objects.filter(trip=trip).count(),
        trip.component_requests.count(),
    )


def kept_plan(trip) -> Plan:
    """The accepted plan of the trip, when it is the only one."""
    return Plan.objects.get(trip=trip, status="accepted")


__all__ = [
    "FIXTURES",
    "LANGUAGE",
    "MEMORY",
    "MODEL",
    "P01",
    "P02",
    "PROVENANCE",
    "STREET",
    "TOPIC",
    "Grouped",
    "Job",
    "Repairing",
    "about",
    "answer",
    "case",
    "cases",
    "codes",
    "context_funnel",
    "counts",
    "cue",
    "kept_plan",
    "models_in_settings",
    "move_on",
    "mutated",
    "not_applicable",
    "option",
    "problems_of",
    "run",
    "shown",
    "shown_of_example",
    "source",
    "visual",
]
