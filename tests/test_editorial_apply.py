"""The plan of a trip as it is stored, superseded and refused.

The plans and the snapshots are the synthetic ones of ``test_editorial_plan.py``:
nobody's memories, and not the output of a live model. ``apply_plan`` is
called here with the input of a snapshot; the handler runs as the runner
(PR-05) runs it -- a real job, claimed, with its lease -- and the gateway
(PR-06) is a stand-in completer, as the interface of the gateway says a
layer's tests take one. The snapshot of a revision (PR-15) does not exist
yet: the builder is a stand-in of the test.

The snapshots a job is given are stamped with their trip and revision, and
the owners are asked about the records they answer for. The synthetic
snapshots name records no database row of this branch stands for, so an
``owners`` stand-in answers for those kinds here: every record a fixture
names exists for the trip of the test and is in force. A test that needs an
owner to refuse registers its own answer over it.
"""

import copy
import json
import logging
import threading
import uuid
from types import SimpleNamespace

import pytest
from django.contrib.auth import get_user_model
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from tests import handoff
from tests import test_jobs_support as support
from travelbook.contracts.problems import refusal
from travelbook.core import refs
from travelbook.core.errors import ApiError
from travelbook.core.refs import Ref, Target, Verdict
from travelbook.editorial import refs as editorial_refs
from travelbook.editorial import services
from travelbook.editorial import snapshot
from travelbook.editorial.assembly import build_input, prompt_version
from travelbook.editorial.handlers import plan_handler
from travelbook.editorial.models import EditorialPlan, NarrativeText, NarrativeUnit
from travelbook.editorial.snapshot import Snapshot
from travelbook.gateway.interface import Answer
from travelbook.jobs import runner, tasks
from travelbook.jobs import services as jobs_services
from travelbook.jobs.models import Job, Status
from travelbook.trips import services as trips_services
from travelbook.trips.models import Revision, Trip

pytestmark = pytest.mark.django_db

# The fixtures of the jobs tests (``tests/test_jobs_support``), found by pytest
# in the namespace of this module: a run of the real runner needs the broker
# of the test and the registry of the test.
broker, handlers = support.broker, support.handlers

FIXTURES = handoff.FIXTURES / "editorial"
CALL = uuid.UUID("79f1e8d2-6f6a-4d0b-9d3e-0f4c1f2a5b01")
PHRASE = "a passphrase chosen for a test account"
SPARSE_PLAN = "Вкусы и маленькие встречи"
# The kinds that have an owner on this head: the records of knowledge and
# the catalog (PR-02, PR-03), the photos of trips (PR-04), and -- the
# integration of the snapshot lane brought them -- the answers (PR-11) and
# the topics (PR-09), whose owners answer at start-up on the base. The
# records of a funnel are answered by no one: a funnel is named inside its
# plan, and the trip context is the reserved scope, asked of no resolver.
OWNED_KINDS = (
    "asset",
    "observation",
    "object",
    "topic",
    "answer",
    "claim",
    "memory",
    "request",
    "component",
)


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_bytes())


def sparse() -> dict:
    return fixture("sparse_snapshot")


def rich() -> dict:
    return fixture("rich_snapshot")


def rich_plan() -> dict:
    return fixture("rich_plan")


def without_protected_hero() -> dict:
    """The plan of the handoff with its protected hero removed from all units."""
    plan = copy.deepcopy(handoff.example("l5_plan"))

    def drop(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if isinstance(value, list):
                    node[key] = [item for item in value if item != "asset:p01"]
                drop(node[key])
        elif isinstance(node, list):
            for item in node:
                drop(item)

    drop(plan["units"])
    return plan


def a_large_snapshot() -> dict:
    """The rich snapshot with forty long answers: too large for half its size."""
    snapshot = rich()
    snapshot["raw_answers"] += [
        {"answer_ref": f"answer:b{number}", "status": "answered", "text": "Длинный ответ. " * 60}
        for number in range(40)
    ]
    return snapshot


def half_of(snapshot: dict) -> int:
    """A bound of half the size of a snapshot: it cannot go complete."""
    return len(json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"))) // 2


def refused(function, *args, **kwargs) -> list[dict]:
    """The problems of the 422 the function raises."""
    with pytest.raises(ApiError) as caught:
        function(*args, **kwargs)
    error = caught.value
    assert (error.code, error.status) == ("invalid_contract", 422), error.payload()
    return error.details["problems"]


def codes(problems) -> list[tuple[str, str]]:
    return [(problem["path"], problem["code"]) for problem in problems]


def apply(trip, plan, snapshot=None, *, call=CALL, expected_revision=None, budget=None):
    """Store a plan made for a snapshot, as the handler of the job would. The
    snapshot is stamped with what it was built for; the revision is required,
    and without one, the revision in force now."""
    if expected_revision is None:
        expected_revision = trips_services.revision_in_force(trip).number
    options = {} if budget is None else {"budget": budget}
    data = snapshot if snapshot is not None else sparse()
    view = (
        data
        if isinstance(data, Snapshot)
        else Snapshot(data, trip_id=trip.pk, revision=expected_revision)
    )
    source = build_input(view, **options)
    return services.apply_plan(
        trip,
        plan,
        source=source,
        model_call_id=call,
        expected_revision=expected_revision,
    )


def next_revision(trip) -> int:
    """Move a trip to its next revision, as the services of PR-05 will."""
    with transaction.atomic():
        number = trip.current_revision + 1
        Revision.objects.create(trip=trip, number=number, reason=Revision.Reason.CREATED, limits={})
        Trip.objects.filter(pk=trip.pk).update(current_revision=number)
    return trips_services.revision_in_force(trip).number


def another_trip():
    return trips_services.create_trip(
        get_user_model().objects.create_user("someone", password=PHRASE),
        language="ru",
        consent=True,
    )


def queued(trip, *, payload=None) -> Job:
    """A job of the plan, queued for the revision in force. The message it
    hands the broker is not run: under ``JOBS_EAGER`` a test hands a job to
    the worker itself (``tasks.run``), as the runner receives it."""
    job, made = jobs_services.enqueue(trip, operation="l5_plan", payload=payload)
    assert made
    return job


def claimed(trip, *, payload=None) -> Job:
    """The job as its handler sees it: claimed by the runner, its lease this
    worker's, its result empty. What ``runner.execute`` passes to the
    handler it registered."""
    return runner.claim(queued(trip, payload=payload).pk)


@pytest.fixture(autouse=True)
def owners(trip, registry):
    """Stand-in owners for the kinds that have a real one: every record a
    synthetic snapshot names exists for the trip of the test and is in
    force. A test registers its own answer over one of these kinds to see
    what an owner that refuses changes."""

    def in_force(trip_id, ref_id):
        return Target(SimpleNamespace(ref=ref_id), 1, True) if trip_id == trip.pk else None

    for kind in OWNED_KINDS:
        registry._resolvers.pop(kind, None)
        refs.register(kind, in_force)
    return registry


class Completer:
    """A stand-in for the gateway's ``complete``: it records what it was asked
    and answers with a plan, after running the validator the layer gave it,
    as the gateway does before it accepts an answer. ``still_held`` is run
    first, as the gateway runs it before every attempt."""

    def __init__(self, plan, call=None):
        self.plan = copy.deepcopy(plan)
        self.call = call or uuid.uuid4()
        self.asked = []
        self.held = []

    def __call__(self, prompt, *, trip, job=None, schema=None, validate=None, still_held=None):
        if still_held is not None and job is not None:
            still_held(job)
            self.held.append(job)
        self.asked.append((prompt, trip, job, schema, validate))
        problems = list(validate(self.plan)) if validate is not None else []
        if problems:
            raise refusal(problems)
        return Answer(data=self.plan, model_call_id=self.call, usage={}, cost_usd=None)


class EveryCallNew(Completer):
    """A gateway that never replays: every call is a new call with a fresh
    call id and an answer of its own, as a real provider answers. Whatever
    this stand-in is asked twice, a correct host asks it once."""

    def __init__(self, plan):
        super().__init__(plan)
        self.made = 0

    def __call__(self, prompt, *, trip, job=None, schema=None, validate=None, still_held=None):
        if still_held is not None and job is not None:
            still_held(job)
            self.held.append(job)
        self.asked.append((prompt, trip, job, schema, validate))
        self.made += 1
        plan = copy.deepcopy(self.plan)
        plan["title"] = f"{plan['title']} (ответ №{self.made})"
        problems = list(validate(plan)) if validate is not None else []
        if problems:
            raise refusal(problems)
        return Answer(data=plan, model_call_id=uuid.uuid4(), usage={}, cost_usd=None)


# --- Stored ------------------------------------------------------------------------


def test_a_plan_is_stored_as_the_model_made_it(trip):
    source = build_input(Snapshot(sparse(), trip_id=trip.pk, revision=1))
    plan = services.apply_plan(
        trip, handoff.example("l5_plan"), source=source, model_call_id=CALL, expected_revision=1
    )
    assert (plan.number, plan.title, plan.motif, plan.voice) == (
        1,
        SPARSE_PLAN,
        "",
        "first_person",
    )
    assert plan.concept == "Тематическая миниатюра без вымышленного сквозного сюжета."
    assert plan.exclusions == []
    assert plan.trip == trip and plan.revision.number == 1
    assert plan.supersedes is None
    assert plan.model_call_id == CALL
    assert (
        plan.input_hash,
        plan.prompt_version,
        plan.schema_digest,
        plan.input_mode,
        plan.compaction,
    ) == (source.input_hash, prompt_version(), source.schema_digest, "complete", None)
    # The prompt version recorded is the hash of the two copied prompt files.
    recorded = handoff.baseline()
    assert plan.prompt_version == "+".join(
        recorded[f"prompts/runtime/{name}.md"] for name in ("common", "l5_plan")
    )

    first, second = services.ordered_units(plan)
    assert [
        (
            unit.order,
            unit.kind,
            unit.scope_ref,
            unit.source_refs,
            unit.visual_request_refs,
            unit.protected_refs,
            unit.representation_preference,
        )
        for unit in (first, second)
    ] == [
        (
            0,
            "topic",
            "topic:food",
            ["asset:p01", "asset:p02", "answer:a01", "answer:a02"],
            ["request:hero", "request:header"],
            ["asset:p01"],
            "documentary",
        ),
        (1, "episode", "memory:m01", ["answer:a05"], ["request:scene"], ["memory:m01"], "auto"),
    ]
    assert first.intent == "Сопоставить разные впечатления без преувеличения"
    assert [
        (
            spec.order,
            spec.local_id,
            spec.type,
            spec.role,
            spec.subject_ref,
            spec.scope_ref,
            spec.source_refs,
            spec.word_band,
        )
        for spec in first.texts.all()
    ] == [
        (
            0,
            "title",
            "T01",
            "title",
            "topic:food",
            "topic:food",
            ["asset:p01", "asset:p02"],
            "micro",
        ),
        (
            1,
            "note",
            "T05",
            "impression",
            "topic:food",
            "topic:food",
            ["answer:a01", "answer:a02"],
            "short",
        ),
    ]
    assert first.texts.all()[1].purpose == "Личная оценка"
    # Every unit has a reference of its own, of the kind this module answers for.
    assert {editorial_refs.unit_ref(unit) for unit in (first, second)} == {
        Ref("unit", str(first.id)),
        Ref("unit", str(second.id)),
    }
    assert services.current_plan(trip) == plan
    assert list(trip.editorial_plans.all()) == [plan]


def test_the_units_keep_the_order_the_model_fixed(trip):
    """The order is the one the model gave: a story may be first, before its
    topic, and nothing sorts the units after that (AC13)."""
    plan_made = copy.deepcopy(handoff.example("l5_plan"))
    plan_made["units"].reverse()
    plan = apply(trip, plan_made)
    units = services.ordered_units(plan)
    assert [unit.kind for unit in units] == ["episode", "topic"]
    assert [unit.scope_ref for unit in units] == ["memory:m01", "topic:food"]
    assert [unit.order for unit in units] == [0, 1]
    assert services.plan_result(plan) == {
        "plan_id": str(plan.id),
        "revision": 1,
        "number": 1,
        "units": [
            {
                "unit_ref": str(editorial_refs.unit_ref(units[0])),
                "kind": "episode",
                "scope_ref": "memory:m01",
                "text_specs": ["title2", "story"],
            },
            {
                "unit_ref": str(editorial_refs.unit_ref(units[1])),
                "kind": "topic",
                "scope_ref": "topic:food",
                "text_specs": ["title", "note"],
            },
        ],
        "input_hash": plan.input_hash,
        "prompt_version": prompt_version(),
    }


def test_a_text_scoped_to_its_unit_names_the_unit_it_became(trip):
    """A reference to a unit of the plan itself is stored as the reference the
    unit received, never as the temporary ID of the response."""
    plan = apply(trip, rich_plan(), rich())
    food = NarrativeUnit.objects.get(plan=plan, order=1)
    assert food.scope_ref == "topic:food"
    spec = NarrativeText.objects.get(unit=food, local_id="food_intro")
    assert spec.scope_ref == str(editorial_refs.unit_ref(food))
    assert not NarrativeUnit.objects.filter(scope_ref="unit:food").exists()
    assert not NarrativeText.objects.filter(scope_ref__startswith="unit:u").exists()


def test_the_exclusions_are_stored_with_their_reasons(trip):
    plan = apply(trip, rich_plan(), rich())
    assert plan.exclusions == [
        {
            "ref": "request:detail_cup",
            "reason": "Деталь чашки не добавляет ничего к теме и дублирует фото целиком.",
        },
        {
            "ref": "asset:p02",
            "reason": (
                "Продавец показан в теме еды через историю m01, отдельного блока фото не получает."
            ),
        },
    ]
    assert plan.motif == "дорога, которая идёт не по плану"


def test_what_the_compact_input_cut_is_kept_with_the_plan(trip):
    snapshot = a_large_snapshot()
    plan = apply(trip, rich_plan(), snapshot, budget=half_of(snapshot))
    kept = build_input(snapshot, budget=half_of(snapshot)).compaction
    assert plan.input_mode == "manifest"
    assert plan.compaction == kept
    assert kept["texts_cut"] > 0


# --- Superseded --------------------------------------------------------------------


def rows_of(plan) -> tuple:
    """Everything stored of a plan, as it is now."""
    units = NarrativeUnit.objects.filter(plan=plan).values_list(
        "id", "order", "kind", "scope_ref", "source_refs", "visual_request_refs", "intent"
    )
    texts = NarrativeText.objects.filter(unit__plan=plan).values_list(
        "id", "order", "local_id", "type", "role", "scope_ref", "purpose"
    )
    stored = EditorialPlan.objects.filter(pk=plan.pk).values_list(
        "title", "motif", "voice", "concept", "exclusions", "supersedes_id"
    )
    return list(units), sorted(texts), list(stored)


def test_a_later_plan_supersedes_the_earlier_one_and_changes_nothing(trip):
    first = apply(trip, handoff.example("l5_plan"))
    before = rows_of(first)
    replan = copy.deepcopy(handoff.example("l5_plan"))
    replan["title"] = "Другое название"
    second = apply(trip, replan, call=uuid.uuid4())

    assert (second.number, second.supersedes) == (2, first)
    assert second.title == "Другое название"
    assert services.current_plan(trip) == second
    assert list(trip.editorial_plans.order_by("number")) == [first, second]
    # The earlier plan is as it was, down to its units and their text specs.
    assert rows_of(first) == before
    assert first.title == SPARSE_PLAN
    assert first.superseded_by.get() == second
    assert NarrativeUnit.objects.filter(plan=first).count() == 2
    # The replan has units of its own.
    assert {unit.id for unit in services.ordered_units(second)}.isdisjoint(
        {unit.id for unit in services.ordered_units(first)}
    )
    assert NarrativeUnit.objects.count() == 4 and NarrativeText.objects.count() == 8


def test_plans_of_another_revision_are_not_superseded(trip):
    first = apply(trip, handoff.example("l5_plan"))
    second_number = next_revision(trip)
    second = apply(
        trip, handoff.example("l5_plan"), call=uuid.uuid4(), expected_revision=second_number
    )
    assert (second.number, second.supersedes) == (1, None)
    assert second.revision.number == 2
    assert services.current_plan(trip) == second
    assert services.current_plan(trip, revision=1) == first
    assert first.superseded_by.count() == 0


def test_the_current_plan_is_read_without_a_lock(trip):
    """A read takes nothing: one query per read, no ``FOR UPDATE`` -- the row
    of the trip is never held for asking which plan is current."""
    only = apply(trip, handoff.example("l5_plan"))
    with CaptureQueriesContext(connection) as captured:
        assert services.current_plan(trip) == only
        assert services.current_plan(trip, revision=only.revision.number) == only
    assert len(captured) == 2, [query["sql"][:90] for query in captured.captured_queries]
    assert all("for update" not in query["sql"].lower() for query in captured.captured_queries)


def test_the_current_plan_of_an_inactive_trip_is_none(trip):
    """The plans of a deleted trip are history: a read of what is gone
    answers None -- 404 by the rule of inaccessible objects, never 409 -- and
    the instance the caller holds cannot make a stale plan current."""
    apply(trip, handoff.example("l5_plan"))
    next_revision(trip)
    stale = EditorialPlan.objects.order_by("number").first()
    Trip.objects.filter(pk=trip.pk).update(active=False, deleted_at=timezone.now())
    trip.current_revision = 1  # what a caller may believe, from memory
    assert services.current_plan(trip) is None
    assert services.current_plan(trip, revision=1) is None
    assert stale.title == SPARSE_PLAN  # the row is there; nothing hands it back as current


# --- Refused -----------------------------------------------------------------------


def test_a_plan_made_for_an_earlier_revision_is_refused(trip):
    source = build_input(Snapshot(sparse(), trip_id=trip.pk, revision=1))
    assert next_revision(trip) == 2
    with pytest.raises(ApiError) as caught:
        services.apply_plan(
            trip,
            handoff.example("l5_plan"),
            source=source,
            model_call_id=CALL,
            expected_revision=1,
        )
    error = caught.value
    assert (error.code, error.status) == ("conflict", 409)
    assert error.details == {"revision": 2, "expected_revision": 1}
    assert EditorialPlan.objects.count() == 0
    assert NarrativeUnit.objects.count() == NarrativeText.objects.count() == 0

    # Made for the revision in force, it is stored in that one.
    plan = apply(trip, handoff.example("l5_plan"))
    assert plan.revision.number == 2


def test_a_plan_for_a_deleted_trip_is_refused(trip):
    """The service refuses on its own, whatever the handler checked: the
    runner may reach it directly. Nothing is stored."""
    source = build_input(Snapshot(sparse(), trip_id=trip.pk, revision=1))
    Trip.objects.filter(pk=trip.pk).update(active=False, deleted_at=timezone.now())
    with pytest.raises(ApiError) as caught:
        services.apply_plan(
            trip,
            handoff.example("l5_plan"),
            source=source,
            model_call_id=CALL,
            expected_revision=1,
        )
    assert (caught.value.code, caught.value.status) == ("conflict", 409)
    assert EditorialPlan.objects.count() == 0


def test_a_plan_the_validators_refuse_stores_nothing(trip):
    """The service is the gate: it checks the plan again, whatever the
    gateway is said to have accepted."""
    problems = refused(
        services.apply_plan,
        trip,
        without_protected_hero(),
        source=build_input(Snapshot(sparse(), trip_id=trip.pk, revision=1)),
        model_call_id=CALL,
        expected_revision=1,
    )
    assert codes(problems) == [("$.units", "missing_protected")]
    assert EditorialPlan.objects.count() == 0
    assert NarrativeUnit.objects.count() == NarrativeText.objects.count() == 0


def test_a_plan_with_a_template_id_stores_nothing(trip):
    plan_made = handoff.example("l5_plan") | {"template_id": "A01"}
    problems = refused(
        services.apply_plan,
        trip,
        plan_made,
        source=build_input(Snapshot(sparse(), trip_id=trip.pk, revision=1)),
        model_call_id=CALL,
        expected_revision=1,
    )
    assert codes(problems) == [("$.template_id", "layout")]
    assert EditorialPlan.objects.count() == 0


# --- One call, one plan --------------------------------------------------------------


def test_a_snapshot_made_for_another_trip_or_revision_stores_nothing(trip):
    """The snapshot names what it was built for. One made for another trip
    is refused when it is read: its records are not of this trip. One made
    for another revision, or that names nothing at all, is refused by the
    service before anything is read. Nothing is stored in either case."""
    other = another_trip()
    with pytest.raises(ApiError) as caught:
        Snapshot(sparse(), trip_id=other.pk, revision=1)
    assert (caught.value.code, caught.value.status) == ("invalid_input", 422)
    assert caught.value.details["problems"][0]["code"] == "ref"

    for view in (
        Snapshot(sparse(), trip_id=trip.pk, revision=2),
        Snapshot(sparse()),
    ):
        source = build_input(view)
        with pytest.raises(ApiError) as refusal_caught:
            services.apply_plan(
                trip,
                handoff.example("l5_plan"),
                source=source,
                model_call_id=CALL,
                expected_revision=1,
            )
        error = refusal_caught.value
        assert (error.code, error.status) == ("invalid_input", 422), error.payload()
        # The error says which revision the snapshot named; it names no trip
        # id -- the caller knows the trip it asked for.
        assert "trip" not in json.dumps(error.details)
        assert error.details["expected_revision"] == 1
        assert EditorialPlan.objects.count() == 0
        assert NarrativeUnit.objects.count() == NarrativeText.objects.count() == 0


def test_make_plan_refuses_an_unstamped_snapshot_before_the_model_is_asked(trip):
    """The stamp is checked before the call as well: an input whose snapshot
    names nothing is refused without asking the model."""
    completer = Completer(handoff.example("l5_plan"), CALL)
    source = build_input(Snapshot(sparse()))
    with pytest.raises(ApiError) as caught:
        services.make_plan(trip, source, completer, expected_revision=1)
    assert (caught.value.code, caught.value.status) == ("invalid_input", 422)
    assert caught.value.details["revision"] is None
    assert completer.asked == []
    assert EditorialPlan.objects.count() == 0


def test_the_stamp_error_of_a_revision_only_mismatch_says_what_it_was(trip):
    """A snapshot stamped for another revision, of the right trip: the
    message says it was not built for the trip and revision of this plan,
    and the two revisions are named."""
    source = build_input(Snapshot(sparse(), trip_id=trip.pk, revision=2))
    with pytest.raises(ApiError) as caught:
        services.apply_plan(
            trip,
            handoff.example("l5_plan"),
            source=source,
            model_call_id=CALL,
            expected_revision=1,
        )
    assert caught.value.message == (
        "The snapshot was not built for the trip and revision of this plan."
    )
    assert caught.value.details == {"revision": 2, "expected_revision": 1}


def test_a_local_id_in_two_spellings_is_refused_by_the_service(trip):
    """The service refuses on its own road what the validators refuse: one
    local id declared twice, in two spellings, is a problem at the second
    declaration, and nothing is stored."""
    hex_id = "5301E5C3ABCD4E2F8901A2B3C4D5E6F7"
    plan = rich_plan()
    plan["units"][1]["local_id"] = str(uuid.UUID(hex_id))
    plan["units"][1]["texts"][1]["scope_ref"] = f"unit:{uuid.UUID(hex_id)}"
    plan["units"][4]["local_id"] = hex_id

    problems = refused(
        services.apply_plan,
        trip,
        plan,
        source=build_input(Snapshot(rich(), trip_id=trip.pk, revision=1)),
        model_call_id=CALL,
        expected_revision=1,
    )
    assert codes(problems) == [("$.units[4].local_id", "duplicate_local_id")]
    assert EditorialPlan.objects.count() == 0
    assert NarrativeUnit.objects.count() == 0


def test_an_omitted_record_may_be_named_in_the_exclusions_of_a_manifest(trip, registry):
    """What the manifest shows may be named: the references the owners
    refused are named in it, and the plan may say it left them out. In the
    text of a unit the same reference is refused as before."""

    def gone(trip_id, ref_id):
        return Target(SimpleNamespace(ref=ref_id), 1, ref_id != "m02")

    registry._resolvers.pop("memory", None)
    registry.register("memory", gone)
    unprotected = a_large_snapshot() | {"protected_refs": ["asset:p03"]}
    view = Snapshot(unprotected, trip_id=trip.pk, revision=1)
    assert view.omitted == {Ref("memory", "m02")}
    source = build_input(view, budget=half_of(unprotected))
    assert source.input_mode == "manifest"

    plan = rich_plan()
    # The story is named in the plan of the fixture wherever it stands: the
    # unit is scoped to it and its text is about it. What the owners refused
    # may be named only where the plan says it left the candidate out, so
    # the unit reads elsewhere first.
    turn = plan["units"][2]
    turn["scope_ref"] = "topic:food"
    turn["texts"][0]["subject_ref"] = "topic:food"
    turn["texts"][0]["scope_ref"] = "topic:food"
    turn["protected_refs"] = []
    plan["exclusions"].append({"ref": "memory:m02", "reason": "История вне книги."})
    assert source.problems(plan) == []
    stored = services.apply_plan(trip, plan, source=source, model_call_id=CALL, expected_revision=1)
    assert {"ref": "memory:m02", "reason": "История вне книги."} in stored.exclusions

    cited_plan = copy.deepcopy(plan)
    cited_plan["units"][1]["source_refs"].append("memory:m02")
    assert [problem.code for problem in source.problems(cited_plan)] == ["new_ref"]

    scoped_plan = copy.deepcopy(plan)
    scoped_plan["units"][2]["scope_ref"] = "memory:m02"
    assert [problem.code for problem in source.problems(scoped_plan)] == ["new_ref"]


def test_a_redelivery_with_another_input_answers_the_plan_of_the_job(trip):
    """The job is the identity of the plan: a redelivery whose input hashes
    differently is answered with the plan the job made, and nothing new is
    stored or paid."""
    job = claimed(trip)
    first = services.apply_plan(
        trip,
        handoff.example("l5_plan"),
        source=build_input(Snapshot(sparse(), trip_id=trip.pk, revision=1)),
        model_call_id=CALL,
        expected_revision=1,
        job_id=job.id,
    )
    other = build_input(
        Snapshot(sparse() | {"editorial_preferences": ["Тон суше"]}, trip_id=trip.pk, revision=1)
    )
    assert (
        other.input_hash != build_input(Snapshot(sparse(), trip_id=trip.pk, revision=1)).input_hash
    )
    second = services.apply_plan(
        trip,
        handoff.example("l5_plan"),
        source=other,
        model_call_id=uuid.uuid4(),
        expected_revision=1,
        job_id=job.id,
    )
    assert second == first
    assert EditorialPlan.objects.count() == 1
    assert NarrativeUnit.objects.count() == 2


def test_one_model_call_makes_one_plan(trip, owners):
    first = apply(trip, handoff.example("l5_plan"))
    assert apply(trip, handoff.example("l5_plan")) == first
    assert EditorialPlan.objects.count() == 1
    assert NarrativeUnit.objects.count() == 2

    # The owners answer for the other trip as well, so that its snapshot can
    # be read and the guard of the call itself is what refuses.
    def in_force_anywhere(trip_id, ref_id):
        return Target(SimpleNamespace(ref=ref_id), 1, True)

    for kind in OWNED_KINDS:
        owners._resolvers.pop(kind, None)
        refs.register(kind, in_force_anywhere)
    # A call belongs to one trip and one input; the refusal names the path.
    strangers = [(another_trip(), handoff.example("l5_plan"), None), (trip, rich_plan(), rich())]
    for stranger_trip, plan, snapshot in strangers:
        with pytest.raises(ApiError) as caught:
            apply(stranger_trip, plan, snapshot)
        error = caught.value
        assert (error.code, error.status) == ("invalid_contract", 422)
        assert error.details["problems"][0]["path"] == "$.model_call_id"


@pytest.mark.django_db(transaction=True)
def test_two_deliveries_of_one_job_at_the_same_moment_make_one_plan(trip, broker):
    """Redelivery under a race: two workers hold the same job and the gateway
    answers each of their calls with a call id of its own. The job is the
    identity of the plan: one plan is stored, and the delivery that lost the
    race gets that plan back."""
    job = claimed(trip)
    source = build_input(Snapshot(sparse(), trip_id=trip.pk, revision=job.revision))
    both_here = threading.Barrier(2)
    outcome = {}

    def deliver(name):
        try:
            both_here.wait(timeout=30)
            outcome[name] = services.apply_plan(
                trip,
                handoff.example("l5_plan"),
                source=source,
                model_call_id=uuid.uuid4(),  # a fresh call, as a real gateway
                expected_revision=job.revision,
                job_id=job.id,
            )
        except Exception as error:  # reported by the assertions below
            outcome[name] = repr(error)
        finally:
            # Each thread has its own connection; the teardown needs them closed.
            connection.close()

    first = threading.Thread(target=deliver, args=("first",))
    second = threading.Thread(target=deliver, args=("second",))
    first.start()
    second.start()
    first.join(60)
    second.join(60)
    assert not first.is_alive() and not second.is_alive()

    assert EditorialPlan.objects.count() == 1, outcome
    plans = [value for value in outcome.values() if isinstance(value, EditorialPlan)]
    assert len(plans) == 2 and plans[0].pk == plans[1].pk, outcome
    assert plans[0].job_id == job.id
    assert NarrativeUnit.objects.count() == 2 and NarrativeText.objects.count() == 4


@pytest.mark.django_db(transaction=True)
def test_during_the_call_no_transaction_is_open_and_the_trip_row_is_free(trip, broker, handlers):
    """The paid call runs outside every transaction, as the runner runs the
    handler: a second connection takes the row of the trip with FOR UPDATE
    NOWAIT while the model answers. Nothing of the database waits for the
    model, and the model waits for nothing."""
    seen = {}

    def take():
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT id FROM trips_trip WHERE id = %s FOR UPDATE NOWAIT", [trip.pk]
                )
            seen["free"] = True
        except DatabaseError:
            seen["free"] = False
        finally:
            # The thread has its own connection; the teardown needs it closed.
            connection.close()

    def complete_with_probe(prompt, *, trip, job=None, schema=None, validate=None, still_held=None):
        seen["atomic"] = connection.in_atomic_block
        watcher = threading.Thread(target=take)
        watcher.start()
        watcher.join(60)
        return Answer(
            data=handoff.example("l5_plan"), model_call_id=uuid.uuid4(), usage={}, cost_usd=None
        )

    operation = handlers(plan_handler(complete_with_probe, lambda *_: sparse()))
    job = support.queued(trip, operation)
    assert tasks.run(str(job.pk)) == Status.SUCCEEDED
    assert seen["atomic"] is False
    assert seen["free"] is True
    row = support.fresh(job)
    assert row.result["plan_id"] == str(EditorialPlan.objects.get().id)


# --- Written once ---------------------------------------------------------------------


def test_a_plan_is_written_once(trip):
    plan = apply(trip, handoff.example("l5_plan"))
    spec = services.ordered_units(plan)[0].texts.all()[0]
    unit = spec.unit
    for row in (plan, unit, spec):
        with pytest.raises(RuntimeError, match="written once"):
            row.save()
        with pytest.raises(RuntimeError, match="not removed on its own"):
            row.delete()
    for model in (EditorialPlan, NarrativeUnit, NarrativeText):
        with pytest.raises(RuntimeError, match="written once"):
            model.objects.update(intent="changed")
        with pytest.raises(RuntimeError, match="not removed on its own"):
            model.objects.all().delete()
    assert NarrativeText.objects.filter(unit=unit).count() == 2


def test_the_rows_of_a_plan_leave_with_a_deleted_trip(trip):
    apply(trip, handoff.example("l5_plan"))
    Trip.objects.filter(pk=trip.pk).update(active=False, deleted_at=timezone.now())
    Trip.objects.filter(pk=trip.pk).delete()
    assert EditorialPlan.objects.count() == 0
    assert NarrativeUnit.objects.count() == NarrativeText.objects.count() == 0


def test_the_rows_of_a_replaced_plan_leave_with_a_deleted_trip_too(trip):
    """Found while the next module was written: the replaced plan was protected
    from deletion, and that refused to delete its trip."""
    apply(trip, handoff.example("l5_plan"))
    replan = copy.deepcopy(handoff.example("l5_plan"))
    replan["title"] = "Другое название"
    second = apply(trip, replan, call=uuid.uuid4())
    assert second.supersedes_id is not None
    Trip.objects.filter(pk=trip.pk).update(active=False, deleted_at=timezone.now())
    Trip.objects.filter(pk=trip.pk).delete()
    assert EditorialPlan.objects.count() == 0
    assert NarrativeUnit.objects.count() == NarrativeText.objects.count() == 0


def test_the_database_refuses_to_change_or_remove_a_plan(trip):
    """The trigger of the three tables repeats what the model refuses: a raw
    ``UPDATE``, an insert that turns into an update, and a lone ``DELETE``
    are refused; the writes of the service and the deletion of the trip are
    not (ADR-0032, item 6)."""
    plan = apply(trip, handoff.example("l5_plan"))

    with (
        pytest.raises(DatabaseError, match="editorial"),
        transaction.atomic(),
        connection.cursor() as cursor,
    ):
        cursor.execute(
            "UPDATE editorial_editorialplan SET title = %s WHERE id = %s",
            ["Другое название", plan.pk],
        )
    assert EditorialPlan.objects.get(pk=plan.pk).title == SPARSE_PLAN

    # An insert that turns into an update changes a row all the same.
    with (
        pytest.raises(DatabaseError, match="editorial is written once"),
        transaction.atomic(),
        connection.cursor() as cursor,
    ):
        cursor.execute(
            "INSERT INTO editorial_editorialplan (id, trip_id, revision_id, number, job_id, "
            "model_call_id, title, motif, voice, concept, exclusions, input_mode, compaction, "
            "input_hash, prompt_version, schema_digest, supersedes_id, created_at) "
            "SELECT id, trip_id, revision_id, number, job_id, model_call_id, title, motif, "
            "voice, concept, exclusions, input_mode, compaction, input_hash, prompt_version, "
            "schema_digest, supersedes_id, created_at "
            "FROM editorial_editorialplan WHERE id = %s "
            "ON CONFLICT (id) DO UPDATE SET title = EXCLUDED.title",
            [plan.pk],
        )
    assert EditorialPlan.objects.get(pk=plan.pk).title == SPARSE_PLAN

    # A lone DELETE is refused for the plan, and for a unit and a text spec
    # of it, whose trigger reaches the trip through the plan.
    unit_row = services.ordered_units(plan)[0]
    for statement, arguments in (
        ("DELETE FROM editorial_editorialplan WHERE id = %s", [plan.pk]),
        ("DELETE FROM editorial_narrativeunit WHERE id = %s", [unit_row.pk]),
        ("DELETE FROM editorial_narrativetext WHERE unit_id = %s", [unit_row.pk]),
    ):
        with (
            pytest.raises(DatabaseError, match="editorial"),
            transaction.atomic(),
            connection.cursor() as cursor,
        ):
            cursor.execute(statement, arguments)
    assert NarrativeText.objects.filter(unit=unit_row).count() == 2
    assert NarrativeUnit.objects.filter(plan=plan).count() == 2

    # The writes of the service stay legal: the next plan of the line.
    replan = copy.deepcopy(handoff.example("l5_plan"))
    replan["title"] = "Другое название"
    assert apply(trip, replan, call=uuid.uuid4()).number == 2

    # And the rows leave with the trip, whose deletion is not a lone one.
    Trip.objects.filter(pk=trip.pk).update(active=False, deleted_at=timezone.now())
    Trip.objects.filter(pk=trip.pk).delete()
    assert EditorialPlan.objects.count() == 0
    assert NarrativeUnit.objects.count() == NarrativeText.objects.count() == 0


# --- The resolver ---------------------------------------------------------------------


def test_the_unit_resolver_answers_for_the_units_of_the_current_plan(registry, trip):
    editorial_refs.register_resolvers()
    first = apply(trip, handoff.example("l5_plan"))
    unit = services.ordered_units(first)[0]
    asked = refs.resolve(trip.id, editorial_refs.unit_ref(unit), revision=1)
    assert asked.verdict is Verdict.RESOLVED and asked.record == unit
    # Not a unit of this trip: another trip's, a local ID, or no record at all.
    other = another_trip()
    assert refs.resolve(other.id, editorial_refs.unit_ref(unit), revision=1).verdict is (
        Verdict.DANGLING
    )
    for stranger in (Ref("unit", str(uuid.uuid4())), Ref("unit", "u01")):
        assert refs.resolve(trip.id, stranger, revision=1).verdict is Verdict.DANGLING


def test_the_units_of_a_superseded_plan_are_out_of_force(registry, trip):
    editorial_refs.register_resolvers()
    first = apply(trip, handoff.example("l5_plan"))
    second = apply(trip, handoff.example("l5_plan"), call=uuid.uuid4())
    old = editorial_refs.unit_ref(services.ordered_units(first)[0])
    new = editorial_refs.unit_ref(services.ordered_units(second)[0])
    assert refs.resolve(trip.id, old, revision=1).verdict is Verdict.INACTIVE
    kept = refs.resolve(trip.id, new, revision=1)
    assert kept.verdict is Verdict.RESOLVED and kept.record == services.ordered_units(second)[0]


def test_the_units_of_an_earlier_revision_are_out_of_force(registry, trip):
    editorial_refs.register_resolvers()
    first = apply(trip, handoff.example("l5_plan"))
    old = editorial_refs.unit_ref(services.ordered_units(first)[0])
    second_number = next_revision(trip)
    second = apply(
        trip, handoff.example("l5_plan"), call=uuid.uuid4(), expected_revision=second_number
    )
    new = editorial_refs.unit_ref(services.ordered_units(second)[0])
    assert refs.resolve(trip.id, old, revision=second_number).verdict is Verdict.INACTIVE
    # Asked for the earlier revision, a unit of the later one was not made yet.
    assert refs.resolve(trip.id, new, revision=1).verdict is Verdict.STALE
    assert refs.resolve(trip.id, new, revision=second_number).verdict is Verdict.RESOLVED


# --- The database repeats what it can ---------------------------------------------------


def fields_of(plan) -> dict:
    """What a second plan of the same trip needs to be stored, legally."""
    return {
        "trip": plan.trip,
        "revision": plan.revision,
        "number": plan.number + 5,
        "model_call_id": uuid.uuid4(),
        "title": "Название",
        "motif": "",
        "voice": "neutral",
        "concept": "Замысел",
        "exclusions": [],
        "input_mode": "complete",
        "input_hash": "0" * 64,
        "prompt_version": f"{'0' * 64}+{'1' * 64}",
        "schema_digest": "2" * 64,
    }


@pytest.mark.parametrize(
    "changes",
    [
        {"voice": "shouty"},
        {"input_mode": "partial"},
        {"input_hash": "not-a-hash"},
        {"prompt_version": "v1"},
        {"schema_digest": "x"},
        {"number": 0},
        {"exclusions": {"ref": "asset:p01"}},
        {"compaction": []},
    ],
)
def test_the_database_refuses_a_plan_that_breaks_its_rules(trip, changes):
    plan = apply(trip, handoff.example("l5_plan"))
    with pytest.raises(IntegrityError), transaction.atomic():
        EditorialPlan.objects.create(**fields_of(plan) | changes)


def test_the_database_refuses_two_plans_of_one_number_one_call_or_one_predecessor(trip):
    first = apply(trip, handoff.example("l5_plan"))
    second = apply(trip, handoff.example("l5_plan"), call=uuid.uuid4())
    same_number = fields_of(first) | {"number": 1}
    same_call = fields_of(first) | {"model_call_id": CALL}
    fork = fields_of(first) | {"supersedes": first}
    for row in (same_number, same_call, fork):
        with pytest.raises(IntegrityError), transaction.atomic():
            EditorialPlan.objects.create(**row)
    assert EditorialPlan.objects.count() == 2 and second.supersedes == first


A_UNIT = {
    "order": 5,
    "kind": "topic",
    "scope_ref": "topic:food",
    "source_refs": ["asset:p01"],
    "visual_request_refs": [],
    "protected_refs": [],
    "representation_preference": "auto",
    "intent": "Замысел",
}
A_TEXT = {
    "order": 5,
    "local_id": "another",
    "type": "T01",
    "role": "title",
    "subject_ref": "topic:food",
    "scope_ref": "topic:food",
    "source_refs": ["asset:p01"],
    "word_band": "micro",
    "purpose": "Цель",
}


@pytest.mark.parametrize(
    ("unit_changes", "text_changes"),
    [
        ({"kind": "prologue"}, {}),
        ({"scope_ref": "asset:p01"}, {}),
        ({"source_refs": []}, {}),
        ({"visual_request_refs": "request:hero"}, {}),
        ({"protected_refs": {}}, {}),
        ({"representation_preference": "photo"}, {}),
        ({"intent": ""}, {}),
        ({"order": 1}, {}),
        ({}, {"type": "V01"}),
        ({}, {"subject_ref": "photo:p01"}),
        ({}, {"scope_ref": "object:cup"}),
        ({}, {"source_refs": []}),
        ({}, {"word_band": "huge"}),
        ({}, {"purpose": ""}),
    ],
)
def test_the_database_refuses_a_unit_or_a_text_that_breaks_its_rules(
    trip, unit_changes, text_changes
):
    plan = apply(trip, handoff.example("l5_plan"))
    with pytest.raises(IntegrityError), transaction.atomic():
        row = NarrativeUnit.objects.create(plan=plan, **A_UNIT | unit_changes)
        NarrativeText.objects.create(unit=row, **A_TEXT | text_changes)
    assert NarrativeUnit.objects.filter(plan=plan).count() == 2
    assert NarrativeText.objects.count() == 4


# --- The handler -------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_the_handler_asks_the_model_with_the_input_of_the_snapshot_and_stores_the_plan(trip, broker):
    completer = Completer(handoff.example("l5_plan"), CALL)
    asked_for = []

    def build(trip_asked, revision):
        asked_for.append((trip_asked, revision))
        return sparse()

    job = claimed(trip)
    result = plan_handler(completer, build)(job)

    assert asked_for == [(trip, 1)]
    ((prompt, asked_trip, asked_job, schema, validate),) = completer.asked
    assert prompt == build_input(sparse()).prompt()
    assert (asked_trip, asked_job, schema) == (trip, job, "l5_plan")
    # The validator the gateway was given is the one of the plan.
    assert validate(handoff.example("l5_plan")) == []
    assert [problem.code for problem in validate(without_protected_hero())] == ["missing_protected"]
    (plan,) = trip.editorial_plans.all()
    assert result == services.plan_result(plan)
    assert [unit["kind"] for unit in result["units"]] == ["topic", "episode"]


@pytest.mark.django_db(transaction=True)
def test_the_handler_refuses_a_plan_the_validators_refuse_and_stores_nothing(trip, broker):
    handle = plan_handler(Completer(without_protected_hero(), CALL), lambda *_: sparse())
    with pytest.raises(ApiError) as caught:
        handle(claimed(trip))
    assert (caught.value.code, caught.value.status) == ("invalid_contract", 422)
    assert EditorialPlan.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_the_handler_refuses_a_snapshot_before_the_model_is_asked(trip, broker):
    completer = Completer(handoff.example("l5_plan"), CALL)
    handle = plan_handler(completer, lambda *_: {"language": "ru"})
    with pytest.raises(ApiError) as caught:
        handle(claimed(trip))
    assert (caught.value.code, caught.value.status) == ("invalid_input", 422)
    assert completer.asked == []
    assert EditorialPlan.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_the_handler_refuses_a_snapshot_no_plan_can_satisfy_before_the_model_is_asked(trip, broker):
    """A hero the snapshot supplies but that no available request carries:
    every plan of it would fail, so nothing is asked of the model (M2)."""
    completer = Completer(handoff.example("l5_plan"), CALL)
    handle = plan_handler(completer, lambda *_: sparse() | {"protected_refs": ["asset:p02"]})
    with pytest.raises(ApiError) as caught:
        handle(claimed(trip))
    assert (caught.value.code, caught.value.status) == ("invalid_input", 422)
    assert completer.asked == []
    assert EditorialPlan.objects.count() == 0


def test_a_record_its_owner_reports_inactive_is_left_out_and_recorded(trip, registry, caplog):
    """The two verdicts of an owner are told apart. A record that is no
    longer in force is left out of what is sent, and the omission is
    recorded: the count per kind and the references in the compaction of the
    input, and one warning line in the log that names kinds and counts and
    never a text. A kind without an owner is left as it is. The story is
    left unprotected here: a protected record the owner refuses is the
    refusal of the next test."""
    unprotected = rich() | {"protected_refs": ["asset:p03"]}

    def gone(trip_id, ref_id):
        return Target(SimpleNamespace(ref=ref_id), 1, ref_id != "m02")  # m02 inactive

    registry._resolvers.pop("memory", None)
    registry.register("memory", gone)
    view = Snapshot(unprotected, trip_id=trip.pk, revision=1)
    assert view.omitted == {Ref("memory", "m02")}
    assert Ref("memory", "m01") in view.usable
    assert Ref("memory", "m02") not in view.usable
    assert [item["memory_ref"] for item in view.data["memories"]] == ["memory:m01"]
    # A kind without an owner is left as it is: the answers have theirs from
    # the snapshot pull request (PR-15).
    assert Ref("answer", "a01") in view.usable
    assert "answer:a01" in json.dumps(view.data)

    source = build_input(view)
    assert source.compaction["omitted"] == {"memory": 1}
    assert source.compaction["omitted_refs"] == ["memory:m02"]
    before = len(caplog.records)
    with caplog.at_level(logging.WARNING, logger="travelbook.editorial.snapshot"):
        build_input(Snapshot(unprotected, trip_id=trip.pk, revision=1))
    warnings = caplog.records[before:]
    assert len(warnings) == 1
    assert warnings[0].levelno == logging.WARNING
    assert "memory 1" in warnings[0].getMessage()
    assert "m02" not in warnings[0].getMessage() and "memory:m" not in warnings[0].getMessage()


def test_a_record_of_another_trip_refuses_the_job(trip, registry):
    """A record that belongs to another trip, or none at all: the snapshot is
    not of this trip, and the job is refused with the reference named --
    before anything is built or asked."""

    def stranger(trip_id, ref_id):
        return None if ref_id == "m02" else Target(SimpleNamespace(ref=ref_id), 1, True)

    registry._resolvers.pop("memory", None)
    registry.register("memory", stranger)
    with pytest.raises(ApiError) as caught:
        Snapshot(rich() | {"protected_refs": ["asset:p03"]}, trip_id=trip.pk, revision=1)
    assert (caught.value.code, caught.value.status) == ("invalid_input", 422)
    problems = caught.value.details["problems"]
    assert [(problem["path"], problem["code"]) for problem in problems] == [("$", "ref")]
    assert "memory:m02 is not a record of this trip" in problems[0]["message"]


def test_the_message_of_a_protected_record_the_owner_refuses_says_so(trip, registry):
    """A protected record that is no longer in force is not "missing": the
    message says its owner refuses it."""

    def gone(trip_id, ref_id):
        return Target(SimpleNamespace(ref=ref_id), 1, ref_id != "m02")

    registry._resolvers.pop("memory", None)
    registry.register("memory", gone)
    with pytest.raises(ApiError) as caught:
        Snapshot(rich(), trip_id=trip.pk, revision=1)
    assert (caught.value.code, caught.value.status) == ("invalid_input", 422)
    problems = caught.value.details["problems"]
    assert [(problem["path"], problem["code"]) for problem in problems] == [
        ("$.protected_refs", "ref")
    ]
    assert problems[0]["message"].startswith(
        "memory:m02 is protected by the user and its owner refuses it"
    )


@pytest.mark.django_db(transaction=True)
def test_an_excluded_request_shows_nothing(trip, registry, broker):
    """The request the user excluded is not available: it shows nothing --
    and a hero whose only request is excluded is left without a request that
    carries him, so the snapshot is refused before the model is asked."""
    without_header = rich() | {"excluded_refs": ["request:header_streets"]}
    view = Snapshot(without_header)
    assert Ref("request", "header_streets") not in view.shows
    assert Ref("request", "hero_streets") in view.shows

    excluded = sparse() | {"excluded_refs": ["request:hero"]}
    completer = Completer(handoff.example("l5_plan"), CALL)
    with pytest.raises(ApiError) as caught:
        plan_handler(completer, lambda *_: excluded)(claimed(trip))
    assert (caught.value.code, caught.value.status) == ("invalid_input", 422)
    assert completer.asked == []


@pytest.mark.django_db(transaction=True)
def test_a_refused_answer_of_the_trip_context_sends_no_text(trip, registry, broker):
    """The records of the trip context are answers, and the owners are asked
    about them as well: one that is no longer in force is left out of what
    is sent, frame and all. The fixture plan names the refused answer, so
    the job ends refused after the call -- what the test reads is what was
    sent."""

    def gone(trip_id, ref_id):
        return Target(SimpleNamespace(ref=ref_id), 1, ref_id != "t01")

    registry._resolvers.pop("answer", None)
    registry.register("answer", gone)
    asked = []

    def recorder(prompt, *_args, **_kwargs):
        asked.append(prompt)
        return Answer(data=rich_plan(), model_call_id=uuid.uuid4(), usage={}, cost_usd=None)

    with pytest.raises(ApiError):
        plan_handler(recorder, lambda *_: rich())(claimed(trip))
    (prompt,) = asked
    sent = json.loads(prompt.user)
    assert sent["trip_context"] == []
    assert "answer:t01" not in prompt.user and "Ехали на четыре дня" not in prompt.user


@pytest.mark.django_db(transaction=True)
def test_a_dict_shaped_trip_context_with_a_refused_answer_sends_no_text(trip, registry, broker):
    """The trip context is a list of answer rows; a shape the omission
    cannot read leaves the refused record standing in it, and the snapshot
    is refused rather than sent."""

    def gone(trip_id, ref_id):
        return Target(SimpleNamespace(ref=ref_id), 1, ref_id != "t01")

    registry._resolvers.pop("answer", None)
    registry.register("answer", gone)
    shaped = rich() | {"trip_context": {"answer_ref": "answer:t01", "text": "Ехали на четыре дня."}}
    completer = Completer(rich_plan(), CALL)
    with pytest.raises(ApiError) as caught:
        plan_handler(completer, lambda *_: shaped)(claimed(trip))
    assert (caught.value.code, caught.value.status) == ("invalid_input", 422)
    assert caught.value.details["problems"][0]["path"] == "$.trip_context"
    assert completer.asked == []
    assert EditorialPlan.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_the_real_snapshot_of_a_trip_is_read_as_the_input_of_the_plan(trip, broker):
    """PR-15's builder produces the input the handler reads: the document of
    a real trip -- its trip_context a list of answer rows -- is accepted to
    the point of the call, and what is sent carries the real corpus. The
    plan of the example names records of the synthetic fixtures; the real
    trip supplies none of them, and the answer is refused after the call --
    what the test reads is what was sent."""
    completer = Completer(handoff.example("l5_plan"), CALL)

    def build(trip_asked, revision):
        return snapshot.build(trip_asked, revision=revision).document

    with pytest.raises(ApiError):
        plan_handler(completer, build)(claimed(trip))
    (prompt, _asked_trip, _job, _schema, _validate) = completer.asked[0]
    sent = json.loads(prompt.user)
    assert sent["trip_context"] == []
    assert sent["raw_answers"] == []
    assert "photo_descriptions" in prompt.user


@pytest.mark.django_db(transaction=True)
def test_a_list_of_key_shaped_strings_in_the_real_snapshot_is_refused_at_the_item(trip, broker):
    """The list rule (U1) on the shape PR-15 really builds: the direct items
    of a list are checked where they stand, under whatever key of the real
    document, each with its index in its path, before anything is asked of
    the model."""
    shaped = f"{uuid.uuid4()}/photos/{uuid.uuid4()}.jpg"
    built = snapshot.build(trip).document
    built["photo_descriptions"].append({"asset_ref": "asset:alien", "thumbnails": [shaped]})
    completer = Completer(rich_plan(), CALL)
    with pytest.raises(ApiError) as caught:
        plan_handler(completer, lambda *_: built)(claimed(trip))
    assert (caught.value.code, caught.value.status) == ("invalid_input", 422)
    assert caught.value.details["problems"][0]["path"] == (
        "$.photo_descriptions[0].thumbnails[0]"
    )
    assert "shaped like a key of the private storage" in (
        caught.value.details["problems"][0]["message"]
    )
    assert completer.asked == []
    assert EditorialPlan.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_a_trip_context_that_is_no_list_is_refused(trip, broker):
    """The trip context is a list of answer rows: any other shape cannot be
    read around, and is refused before the call, with nothing asked and
    nothing stored."""
    shaped = rich() | {"trip_context": {"answer_ref": "answer:t01", "text": "Ехали на четыре дня."}}
    completer = Completer(rich_plan(), CALL)
    with pytest.raises(ApiError) as caught:
        plan_handler(completer, lambda *_: shaped)(claimed(trip))
    assert (caught.value.code, caught.value.status) == ("invalid_input", 422)
    assert caught.value.details["problems"][0]["path"] == "$.trip_context"
    assert completer.asked == []
    assert EditorialPlan.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_a_trip_context_row_without_its_identity_is_refused(trip, broker):
    """A row of the trip context is known by the typed reference of its own
    kind: one that carries no reference of an answer is refused, whatever
    its other fields, before anything is asked."""
    anonymous = rich() | {
        "trip_context": [{"text": "Ехали на четыре дня.", "status": "answered"}]
    }
    completer = Completer(rich_plan(), CALL)
    with pytest.raises(ApiError) as caught:
        plan_handler(completer, lambda *_: anonymous)(claimed(trip))
    assert (caught.value.code, caught.value.status) == ("invalid_input", 422)
    assert caught.value.details["problems"][0]["path"] == "$.trip_context[0]"
    assert completer.asked == []
    assert EditorialPlan.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_the_handler_refuses_a_trip_whose_protected_story_is_gone(trip, registry, broker):
    """The owner of the protected story reports it as not of this trip: the
    snapshot cannot supply it, and no plan can be made from that."""
    registry._resolvers.pop("memory", None)
    registry.register("memory", lambda trip_id, ref_id: None)
    completer = Completer(rich_plan(), CALL)
    with pytest.raises(ApiError) as caught:
        plan_handler(completer, lambda *_: rich())(claimed(trip))
    assert (caught.value.code, caught.value.status) == ("invalid_input", 422)
    assert completer.asked == []
    assert EditorialPlan.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_the_handler_sends_no_record_its_owner_reports_inactive(trip, registry, broker):
    """What an owner refuses is not sent: the observation is taken out of the
    photo it belonged to, and the photo stays."""

    def gone(trip_id, ref_id):
        return Target(SimpleNamespace(ref=ref_id), 1, False)  # every observation

    registry._resolvers.pop("observation", None)
    registry.register("observation", gone)
    completer = Completer(rich_plan(), CALL)
    plan_handler(completer, lambda *_: rich())(claimed(trip))
    ((prompt, _asked_trip, _job, _schema, _validate),) = completer.asked
    assert "observation:ob1" not in prompt.user
    assert "observation_ref" not in prompt.user
    # The records the owner did not refuse are still sent.
    assert "asset:p01" in prompt.user
    sent = json.loads(prompt.user)
    assert sent["photo_descriptions"][0]["observations"] == []


@pytest.mark.django_db(transaction=True)
def test_the_handler_refuses_a_moved_trip_before_the_model_is_asked(trip, broker):
    completer = Completer(handoff.example("l5_plan"), CALL)
    job = claimed(trip)
    assert next_revision(trip) == 2  # the trip moved on after the job was made
    with pytest.raises(ApiError) as caught:
        plan_handler(completer, lambda *_: sparse())(job)
    assert (caught.value.code, caught.value.status) == ("conflict", 409)
    assert caught.value.details == {"revision": 2, "expected_revision": 1}
    assert completer.asked == []  # nothing was built, nothing was paid
    assert EditorialPlan.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_the_handler_refuses_a_deleted_trip_before_the_model_is_asked(trip, broker):
    """A trip removed after the job was made: deletion is the trip going
    inactive, and it blocks new work at once (spec/01). The job was claimed
    while the trip stood; the handler runs, and ITS check refuses -- 409
    before the model is asked, nothing stored."""
    completer = Completer(handoff.example("l5_plan"), CALL)
    job = claimed(trip)
    Trip.objects.filter(pk=trip.pk).update(active=False, deleted_at=timezone.now())
    with pytest.raises(ApiError) as caught:
        plan_handler(completer, lambda *_: sparse())(job)
    assert (caught.value.code, caught.value.status) == ("conflict", 409)
    assert completer.asked == []
    assert EditorialPlan.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_a_job_delivered_twice_makes_one_plan_and_one_call(trip, broker):
    """Redelivery: the runner may hand the same job over twice (a worker died
    after the plan was stored, or two workers held one job). A real gateway
    answers every call with a fresh call id and an answer of its own, so the
    second delivery must be answered from the database: the job made its plan,
    the model is not asked again, and the result is the one plan."""
    completer = EveryCallNew(handoff.example("l5_plan"))
    handle = plan_handler(completer, lambda *_: sparse())
    job = claimed(trip)
    first = handle(job)
    second = handle(job)
    assert len(completer.asked) == 1
    assert second == first
    (plan,) = trip.editorial_plans.all()
    assert plan.job_id == job.id
    assert first["plan_id"] == second["plan_id"] == str(plan.id)
    # The plan that is stored is the one of the first call; the second answer
    # of the stand-in never reached the database.
    assert plan.title.endswith("(ответ №1)") and not plan.title.endswith("(ответ №2)")


@pytest.mark.django_db(transaction=True)
def test_the_handler_sends_a_snapshot_within_the_bound_it_is_given(trip, broker):
    snapshot = a_large_snapshot()
    handle = plan_handler(
        Completer(rich_plan(), CALL), lambda *_: snapshot, input_budget=half_of(snapshot)
    )
    handle(claimed(trip))
    (plan,) = trip.editorial_plans.all()
    assert plan.input_mode == "manifest"
    assert plan.compaction["input_bound_chars"] == half_of(snapshot)


def test_reading_a_plan_asks_the_database_a_bounded_number_of_times(trip):
    plan = apply(trip, rich_plan(), rich())
    with CaptureQueriesContext(connection) as captured:
        result = services.plan_result(plan)
    assert len(result["units"]) == 6
    assert len(captured) <= 3, [query["sql"][:80] for query in captured.captured_queries]


# --- The runner ------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_an_answer_the_contract_refuses_ends_the_job_once(trip, broker, handlers):
    """A 422 is a failure that is never asked again: one attempt, no
    retry_after, and nothing stored."""
    operation = handlers(
        plan_handler(Completer(without_protected_hero(), CALL), lambda *_: sparse())
    )
    job = support.queued(trip, operation)
    assert tasks.run(str(job.pk)) == Status.FAILED
    row = support.fresh(job)
    assert (row.status, row.retryable, row.retry_after) == (Status.FAILED, False, None)
    assert row.error_code == "invalid_contract"
    assert EditorialPlan.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_a_409_in_the_handler_ends_the_job_stale_once(trip, broker, handlers):
    """A 409 -- a stale write, a lost lease, a trip that moved on -- ends the
    job stale, once, with no result and no retry: nothing is stored, nothing
    is asked again."""

    def lost(prompt, *, trip, job=None, schema=None, validate=None, still_held=None):
        raise ApiError("conflict", "The trip changed since this result was made.", 409)

    operation = handlers(plan_handler(lost, lambda *_: sparse()))
    job = support.queued(trip, operation)
    assert tasks.run(str(job.pk)) == Status.STALE
    row = support.fresh(job)
    assert (row.status, row.result) == (Status.STALE, {})
    assert EditorialPlan.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_a_paid_call_that_was_kept_is_applied_without_a_second_call(
    trip, broker, handlers, monkeypatch
):
    """A worker that died between the call and the write paid once and kept
    what the call gave (the checkpoint of the plan). The next attempt of the
    job reads the checkpoint and stores it: the model is asked once, whatever
    a real gateway would answer a redelivery with."""
    from travelbook.editorial import handlers as editorial_handlers

    completer = EveryCallNew(handoff.example("l5_plan"))
    operation = handlers(plan_handler(completer, lambda *_: sparse()))
    job = support.queued(trip, operation)

    def die_before_the_write(*args, **kwargs):
        raise RuntimeError("the worker died here")

    monkeypatch.setattr(editorial_handlers, "apply_plan", die_before_the_write)
    assert tasks.run(str(job.pk)) == Status.FAILED
    row = support.fresh(job)
    assert row.retryable is True
    kept = row.result["plan_answer"]
    assert kept["input_hash"] == build_input(sparse()).input_hash
    assert completer.made == 1

    monkeypatch.setattr(editorial_handlers, "apply_plan", services.apply_plan)
    jobs_services.retry(trip, job.pk)
    assert tasks.run(str(job.pk)) == Status.SUCCEEDED
    assert completer.made == 1  # the checkpoint was applied, not asked again
    (plan,) = EditorialPlan.objects.all()
    assert plan.job_id == job.pk
    assert plan.title.endswith("(ответ №1)")
    row = support.fresh(job)
    assert row.result["plan_id"] == str(plan.id)


@pytest.mark.django_db(transaction=True)
def test_a_kept_answer_under_another_prompt_version_is_asked_again(
    trip, broker, handlers, monkeypatch
):
    """The version of the prompt rides in the system message, not in the hash
    of the input: a checkpoint an earlier attempt kept under one version of
    the prompt is not applied under another (F4). The model is asked again,
    from the input it has now, and what it answers is stored under the
    version it answered under -- the old answer labelled with the new
    version is exactly what must not be stored."""
    from travelbook.editorial import assembly as editorial_assembly
    from travelbook.editorial import handlers as editorial_handlers

    completer = EveryCallNew(handoff.example("l5_plan"))
    operation = handlers(plan_handler(completer, lambda *_: sparse()))
    job = support.queued(trip, operation)
    version_a = editorial_assembly.prompt_version()

    def die_before_the_write(*args, **kwargs):
        raise RuntimeError("the worker died here")

    monkeypatch.setattr(editorial_handlers, "apply_plan", die_before_the_write)
    assert tasks.run(str(job.pk)) == Status.FAILED
    kept = support.fresh(job).result["plan_answer"]
    assert kept["prompt_version"] == version_a
    assert kept["input_hash"] == build_input(sparse()).input_hash

    # Another version of the prompt, in the shape the plan's row keeps.
    version_b = "b" * 64 + "+" + "b" * 64
    monkeypatch.setattr(editorial_assembly, "prompt_version", lambda: version_b)
    monkeypatch.setattr(editorial_handlers, "apply_plan", services.apply_plan)
    jobs_services.retry(trip, job.pk)
    assert tasks.run(str(job.pk)) == Status.SUCCEEDED
    assert completer.made == 2  # asked again, under the version the job runs under now
    (plan,) = EditorialPlan.objects.all()
    assert plan.prompt_version == version_b
    assert plan.input_hash == build_input(sparse()).input_hash


@pytest.mark.django_db(transaction=True)
def test_the_fence_before_the_call_holds_the_revision_too(trip, broker, handlers):
    """The fence the gateway runs before every attempt of the call, the
    repair included, holds only when the lease is ours AND the trip stands in
    the revision the job was made for (F6) -- not the lease alone. A revision
    that moved between the claim and the call is not paid: the fence refuses,
    and nothing is asked of the model."""
    asked = []

    def mover(prompt, *, trip, job=None, schema=None, validate=None, still_held=None):
        # A command of the person lands while the model is being asked.
        with transaction.atomic():
            number = trip.current_revision + 1
            Revision.objects.create(
                trip=trip, number=number, reason=Revision.Reason.CREATED, limits={}
            )
            Trip.objects.filter(pk=trip.pk).update(current_revision=number)
        if still_held is not None and job is not None:
            still_held(job)  # the fence: raises when the job can no longer pay
        asked.append(prompt)
        return Answer(
            data=handoff.example("l5_plan"), model_call_id=uuid.uuid4(), usage={}, cost_usd=None
        )

    operation = handlers(plan_handler(mover, lambda *_: sparse()))
    job = support.queued(trip, operation)
    tasks.run(str(job.pk))
    assert asked == []  # the call was not paid: the fence refused it
    assert EditorialPlan.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_a_kept_answer_of_another_input_is_asked_again(trip, broker, handlers, monkeypatch):
    """A kept answer whose input has moved is not kept (F5): the model is
    asked again from the input the job has now. A 422 for the moved checkpoint
    would repeat on every retry and dead-end the job, so nothing is refused
    for what an earlier attempt merely kept."""
    from travelbook.editorial import handlers as editorial_handlers

    completer = EveryCallNew(handoff.example("l5_plan"))
    current = {"snapshot": sparse()}
    operation = handlers(plan_handler(completer, lambda *_: current["snapshot"]))
    job = support.queued(trip, operation)

    def die_before_the_write(*args, **kwargs):
        raise RuntimeError("the worker died here")

    monkeypatch.setattr(editorial_handlers, "apply_plan", die_before_the_write)
    assert tasks.run(str(job.pk)) == Status.FAILED
    assert completer.made == 1

    # The input has moved: another answer stands in the corpus of the trip.
    moved = sparse()
    moved["raw_answers"].append(
        {"answer_ref": "answer:zz9", "status": "answered", "text": "Ещё один ответ."}
    )
    assert build_input(Snapshot(moved)).input_hash != build_input(Snapshot(sparse())).input_hash
    current["snapshot"] = moved

    monkeypatch.setattr(editorial_handlers, "apply_plan", services.apply_plan)
    jobs_services.retry(trip, job.pk)
    assert tasks.run(str(job.pk)) == Status.SUCCEEDED
    assert completer.made == 2  # asked again, from the input it has now
    (plan,) = EditorialPlan.objects.all()
    assert plan.input_hash == build_input(Snapshot(moved)).input_hash


def test_the_handler_refuses_to_run_inside_a_transaction(trip):
    """The runner holds no transaction around a handler: a paid call inside
    one would hold the row of the trip across the call, and a failure would
    roll back what was paid for (F1). The handler of the plan refuses --
    RuntimeError before the first paid call, and nothing is asked of the
    model."""
    completer = Completer(handoff.example("l5_plan"), CALL)
    handle = plan_handler(completer, lambda *_: sparse())
    with pytest.raises(RuntimeError):
        handle(claimed(trip))
    assert completer.asked == []
    assert EditorialPlan.objects.count() == 0
