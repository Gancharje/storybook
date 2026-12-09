"""What a request asks, read against what the records say: materialization,
availability and the production moves in ``artwork``.

The catalog validates a request against its references and reads no record.
Here the payload is read again as the records give it -- a number shown is the
value of the claim it cites, an object lies in the photo it names, an action
is a claim of the memory it cites -- against the records as they are now, and
the result is hashed into the cache key of the request. Whether a request can
be made here and now is said flag by flag; this build writes text and makes
no file, so nothing generated can come into being through it.

The records are real ones, made from the handoff's synthetic example: its
two photos, its answers, its cup and its vendor, four claims and two
memories. A request that carries what the records do not support is stored
through the catalog alone on purpose -- the knowledge checks are what the
materialization repeats here.
"""

import inspect
import json
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests import handoff
from tests.test_catalog import (
    A05,
    ART,
    GEN,
    HOST,
    L1,
    PHOTOS,
    ROLES,
    another_trip,
    codes,
    conflict,
    item,
    next_revision,
    png,
    refused,
    stored_file,
    text_spec,
)
from travelbook.artwork import capabilities, evidence, reachability
from travelbook.artwork import materialize as reading
from travelbook.artwork import services as artwork
from travelbook.catalog import lifecycle, registry, rules, services
from travelbook.catalog.models import Component, ComponentRequest, Origin
from travelbook.contracts.loader import component_types, payload_problems
from travelbook.core.refs import Ref
from travelbook.core.storage import new_key
from travelbook.knowledge import refs as knowledge_refs
from travelbook.knowledge import services as knowledge
from travelbook.knowledge.models import Claim, Memory, ObjectCandidate
from travelbook.trips.models import Asset

pytestmark = pytest.mark.django_db

L4 = {"producer": "L4"}

# Readable ids for the payload contract, which asks only for the form.
EXAMPLE = {
    "p01": "asset:p01",
    "p02": "asset:p02",
    "food": "topic:food",
    "a04": "answer:a04",
    "a05": "answer:a05",
    "cup": "object:cup",
    "vendor": "object:vendor",
    "m01": "memory:m01",
    "stated": "claim:stated",
    "action": "claim:action",
    "price": "claim:price",
    "note": "claim:note",
    "flag": "claim:flag",
    "score": "claim:score",
}

# The types a number is shown with a unit or a period that no record carries
# yet: the fields are not on the claims and the requests until PR-13 and
# PR-23 give them (ADR-0048), so the type takes its fallback until then.
UNGROUNDED = {
    "I04": [("$.payload.unit", "ungrounded"), ("$.payload", "period")],
    "I07": [("$.payload.unit", "ungrounded"), ("$.payload.period", "ungrounded")],
    "I09": [("$.payload", "period")],
}

# Where a request of each type is about and belongs, as names of the references.
ABOUT = {
    **dict.fromkeys(("V01", "V02", "V03", "V10", "V12"), ("p01", "p01")),
    **dict.fromkeys(("V04", "V05", "V07"), ("p02", "p02")),
    "V06": ("food", "food"),
    "V08": ("m01", "m01"),
    "V09": ("m01", "m01"),
    **dict.fromkeys(
        ("V11", "I01", "I02", "I03", "I04", "I05", "I06", "I07", "I08", "I09"), ("food",) * 2
    ),
    **{f"T{n:02d}": ("food", "food") for n in range(1, 11)},
    **{f"D0{n}": ("food", "food") for n in range(1, 9)},
}

NO_FILES = capabilities.Profile({"text"})


def payloads(r: dict[str, str]) -> dict[str, dict]:
    """A correct payload for each of the 39 types, on the references ``r``."""
    quote = {"source_refs": [r["a05"]], "text": A05}
    prose = {"source_refs": [r["a05"]], "text": "Запомнилось предложение продавца."}
    return {
        "V01": {"asset_id": r["p01"]},
        "V02": {"asset_id": r["p01"], "object_ref": r["cup"]},
        "V03": {"subject_ref": r["cup"], "reference_asset_ids": [r["p01"]], "description": "Чашка"},
        "V04": {
            "subject_ref": r["vendor"],
            "reference_asset_ids": [r["p02"]],
            "description": "Жаровня",
        },
        "V05": {
            "subject_ref": r["vendor"],
            "reference_asset_ids": [r["p02"]],
            "description": "Продавец",
            "identity_known": False,
        },
        "V06": {
            "topic_ref": r["food"],
            "asset_ids": [r["p01"], r["p02"]],
            "description": "Коллаж",
        },
        "V07": {"asset_id": r["p02"]},
        "V08": {"memory_ref": r["m01"], "description": "Предложение", "constraints": []},
        "V09": {
            "memory_ref": r["m01"],
            "panel": 1,
            "action_claim_refs": [r["action"]],
            "description": "Кадр",
        },
        "V10": {"asset_id": r["p01"], "object_ref": r["cup"]},
        "V11": {
            "nodes": [
                {"id": "a", "label": "Кофе", "source_refs": [r["p01"]]},
                {"id": "b", "label": "Жаровня", "source_refs": [r["p02"]]},
            ],
            "edges": [{"a": "a", "b": "b", "relation": "рядом", "source_refs": [r["a04"]]}],
            "schematic": True,
        },
        "V12": {"asset_id": r["p01"], "object_ref": r["cup"]},
        "I01": {
            "claim_ref": r["stated"],
            "label": "Понравилось",
            "numeric_value": None,
            "scale_min": None,
            "scale_max": None,
            "unit": None,
        },
        "I02": {"claim_ref": r["stated"], "icon_key": "like", "label": "Понравилось"},
        "I03": {"claim_ref": r["stated"], "label": "Любимое"},
        "I04": {"claim_ref": r["price"], "value": 4, "unit": "EUR", "label": "Цена"},
        "I05": {"subject_ref": r["food"], "claim_ref": r["stated"], "text": "понравилось"},
        "I06": {"asset_ids": [r["p01"], r["p02"]], "count": 4},
        "I07": {
            "unit": "EUR",
            "period": "весь день",
            "items": [
                {"label": "Кофе", "value": 4, "claim_ref": r["price"]},
                {"label": "Блин", "value": 4.0, "claim_ref": r["score"]},
            ],
        },
        "I08": {
            "steps": [
                {"label": "Предложил", "claim_ref": r["action"]},
                {"label": "Понравилось", "claim_ref": r["stated"]},
            ]
        },
        "I09": {
            "basis": "впечатление",
            "unit": None,
            "items": [
                {"label": "Кофе", "value": "вкусно", "claim_ref": r["note"]},
                {"label": "Открыт", "value": True, "claim_ref": r["flag"]},
            ],
        },
        **{f"T{n:02d}": dict(quote) for n in range(6, 9)},
        **{f"T{n:02d}": dict(prose) for n in (1, 2, 3, 4, 5, 9, 10)},
        **{f"D0{n}": {"style_key": "classic", "template_id": "A01"} for n in range(1, 9)},
    }


def ask(trip, r: dict[str, str], component_type: str, producer: str = "host", **changes):
    """A request of the type with a correct payload, stored through every
    check a request passes when it is made; anything may be changed."""
    subject, scope = (r[name] for name in ABOUT[component_type])
    payload = payloads(r)[component_type]
    sources = [] if component_type.startswith("D") else [r["p01"]]
    return knowledge.create_request(
        trip,
        item(component_type, ROLES[component_type][0], payload, **changes)
        | {"subject_ref": subject, "scope_ref": scope, "source_refs": sources},
        producer=producer,
    )


def wrong(
    trip, r: dict[str, str], component_type: str, payload: dict, producer: str = "host", **changes
):
    """A request stored with what the records do not support: through the
    catalog alone, so that the materialization is what finds it. ``changes``
    replace members of the request."""
    subject, scope = (r[name] for name in ABOUT[component_type])
    spec = {"subject_ref": subject, "scope_ref": scope, "source_refs": [r["p01"]]} | changes
    return services.create_request(
        trip,
        item(component_type, ROLES[component_type][0], payload) | spec,
        producer=producer,
    )


def read_again(
    trip, r: dict[str, str], component_type: str, payload: dict, producer: str = "host", **changes
):
    """``(path, code)`` of where the records differ from the request."""
    return [
        (problem.path, problem.code)
        for problem in artwork.materialize(
            trip, wrong(trip, r, component_type, payload, producer, **changes)
        ).payload
    ]


def flagged(found: artwork.Availability) -> dict[str, bool]:
    return found.as_json()["flags"]


@pytest.fixture
def r(world, trip) -> dict[str, str]:
    """The example as records: readable id -> canonical reference."""
    handoff.context(world, trip)

    def located(asset, label, box):
        found = knowledge.record_object(
            trip,
            asset_ref=asset,
            label=label,
            bbox=box,
            attributes=[label],
            certainty="visible",
            provenance_value=L1,
        )
        return knowledge_refs.object_ref(found)

    cup = located("asset:p01", "чашка кофе", [0.2, 0.25, 0.7, 0.8])
    vendor = located("asset:p02", "продавец", [0.1, 0.12, 0.7, 0.88])

    def memory(summary, *claims):
        made = knowledge.record_memory(
            trip,
            summary=summary,
            answer_refs=["answer:a05"],
            claims=[],
            topic_refs=["topic:food"],
            event_asset_ids=[],
            context_asset_ids=["asset:p02"],
            visual_constraints=[],
            priority="high",
            provenance_value=L4,
            original_text=world.original_text,
        )
        knowledge.add_claims(trip, made, *claims)
        return made

    offer = memory("Продавец предложил приготовить блинчик.")
    doubt = memory("Возможно, путешественник что-то спросил.")

    def claim(predicate, value, status, **changes):
        stated = status == "user_confirmed"
        fields = {
            "subject_ref": "topic:food",
            "scope_ref": "topic:food",
            "predicate": predicate,
            "value": value,
            "certainty": "stated" if stated else status,
            "source_refs": ["answer:a05"] if stated else ["asset:p02"],
            "provenance_value": L4,
            "original_text": world.original_text,
            "excerpt": A05 if stated else None,
        }
        return knowledge.record_claim(trip, **(fields | changes))

    stated = claim("liked", "понравилось", "user_confirmed")
    action = claim(
        "offered_to_cook",
        True,
        "user_confirmed",
        subject_ref=str(vendor),
        scope_ref=str(knowledge_refs.memory_ref(offer)),
    )
    knowledge.add_claims(trip, offer, action)
    guess = claim("asked", True, "uncertain", scope_ref=str(knowledge_refs.memory_ref(doubt)))
    knowledge.add_claims(trip, doubt, guess)
    price = claim("price", 4, "observed", subject_ref="asset:p02")
    note = claim("taste", "вкусно", "observed")
    flag = claim("was_open", True, "observed")
    score = claim("score", 4, "user_confirmed", subject_ref="asset:p02")
    assert (ObjectCandidate.objects.count(), Memory.objects.count(), Claim.objects.count()) == (
        2,
        2,
        7,
    )
    return {
        "p01": "asset:p01",
        "p02": "asset:p02",
        "food": "topic:food",
        "a04": "answer:a04",
        "a05": "answer:a05",
        "cup": str(cup),
        "vendor": str(vendor),
        "m01": str(knowledge_refs.memory_ref(offer)),
        "doubt": str(knowledge_refs.memory_ref(doubt)),
        "stated": str(knowledge_refs.claim_ref(stated)),
        "action": str(knowledge_refs.claim_ref(action)),
        "guess": str(knowledge_refs.claim_ref(guess)),
        "price": str(knowledge_refs.claim_ref(price)),
        "note": str(knowledge_refs.claim_ref(note)),
        "flag": str(knowledge_refs.claim_ref(flag)),
        "score": str(knowledge_refs.claim_ref(score)),
    }


# --- All 39 types ---------------------------------------------------------------


@pytest.mark.parametrize("component_type", component_types())
def test_every_type_validates_with_a_correct_payload(component_type):
    assert payload_problems(component_type, payloads(EXAMPLE)[component_type]) == []
    wrong_payload = payloads(EXAMPLE)[component_type] | {"nonsense": 1}
    assert [problem.code for problem in payload_problems(component_type, wrong_payload)] == [
        "unknown_field"
    ]
    # And a wrong value, not only an extra member: a member of a correct
    # payload given a value of another shape is refused by its name.
    payload = payloads(EXAMPLE)[component_type]
    for name, value in payload.items():
        if name == "type":
            continue
        broken = dict(payload)
        if isinstance(value, str):
            broken[name] = 12345
        elif value is None:
            # A member that may be none says "nothing" with null; the
            # contract takes a string, a number or a boolean beside -- never
            # an object.
            broken[name] = {"not": "there"}
        elif isinstance(value, bool):
            broken[name] = "neither"
        elif isinstance(value, int | float):
            broken[name] = {"not": "a number"}
        elif isinstance(value, list):
            broken[name] = "not a list"
        else:
            broken[name] = "not an object"
        found = payload_problems(component_type, broken)
        assert found, (component_type, name)
        assert found[0].path.startswith(f"$.payload.{name}"), (component_type, name)


def test_all_39_types_are_stored_and_read_against_their_records(world, trip, r):
    made = {}
    for component_type in component_types():
        # A favorite exists for a request of L3 alone: the one producer whose
        # request speaks for an explicit preference (ADR-0050).
        producer = "L3" if component_type == "I03" else "host"
        request = ask(trip, r, component_type, producer=producer)
        assert (request.status, request.cache_key) == ("candidate", "")
        found = artwork.materialize(trip, request)
        made[component_type] = found
        assert found.evidence == () and found.dependencies == () and found.waiting == ()
        assert ComponentRequest.objects.get(pk=request.pk).cache_key == found.cache_key
        assert len(found.cache_key) == 64 and int(found.cache_key, 16) >= 0
    assert len(made) == 39

    for component_type, found in made.items():
        if component_type in UNGROUNDED:
            assert codes(found.payload) == UNGROUNDED[component_type], component_type
            assert found.inputs_ok is False
        else:
            assert found.payload == () and found.inputs_ok is True, component_type


def test_a_wrong_role_a_dangling_reference_and_a_wrong_payload_are_refused(world, trip, r):
    number = payloads(r)["I04"]
    assert codes(
        refused(services.create_request, trip, item("I04", "rating", number), producer="host")
    ) == [("$.role", "role")]
    cup_elsewhere = payloads(r)["V02"] | {"asset_id": "asset:none"}
    problem = refused(
        services.create_request, trip, item("V02", "detail", cup_elsewhere), producer="host"
    )[0]
    assert (problem["path"], problem["code"]) == ("$.payload.asset_id", "ref")
    spelling = number | {"value": "four"}
    assert codes(
        refused(services.create_request, trip, item("I04", "number", spelling), producer="host")
    ) == [("$.payload.value", "type")]
    assert trip.component_requests.count() == 0

    # A payload that passes its contract and not the records is found here.
    request = wrong(trip, r, "I04", number | {"value": 5})
    found = artwork.availability(trip, request)
    assert (found.payload, found.producible) == (False, False)
    assert flagged(found) == {
        "current": True,
        "evidence": True,
        "payload": False,
        "dependencies": True,
        "activated": True,
        "capability": False,
        "component": False,
    }
    assert codes(found.problems) == [
        ("$.payload.unit", "ungrounded"),
        ("$.payload.value", "value"),
        ("$.payload", "period"),
    ]


# --- What the records say -------------------------------------------------------


def test_a_value_shown_is_the_value_of_the_claim_it_cites(world, trip, r):
    number = payloads(r)["I04"]
    found = artwork.materialize(trip, wrong(trip, r, "I04", number | {"value": 5}))
    # The resolved payload is what the record says; the request said 5.
    assert found.resolved["value"] == 4
    assert codes(found.payload) == [
        ("$.payload.unit", "ungrounded"),
        ("$.payload.value", "value"),
        ("$.payload", "period"),
    ]

    chart = payloads(r)["I07"]
    assert read_again(trip, r, "I07", chart) == [
        ("$.payload.unit", "ungrounded"),
        ("$.payload.period", "ungrounded"),
    ]
    changed = json.loads(json.dumps(chart))
    changed["items"][1]["value"] = 5
    assert read_again(trip, r, "I07", changed) == [
        ("$.payload.unit", "ungrounded"),
        ("$.payload.period", "ungrounded"),
        ("$.payload.items[1].value", "value"),
    ]
    found = artwork.materialize(trip, wrong(trip, r, "I07", changed))
    assert [entry["value"] for entry in found.resolved["items"]] == [4, 4]

    table = payloads(r)["I09"]
    assert read_again(trip, r, "I09", table) == [("$.payload", "period")]
    changed = json.loads(json.dumps(table))
    changed["items"][1]["value"] = 1
    assert read_again(trip, r, "I09", changed) == [
        ("$.payload.items[1].value", "value"),
        ("$.payload", "period"),
    ]


def test_an_object_shown_lies_in_the_photo_it_names_and_was_located(world, trip, r):
    portrait = payloads(r)["V02"]
    assert read_again(trip, r, "V02", portrait) == []
    assert read_again(trip, r, "V02", portrait | {"asset_id": r["p02"]}) == [
        ("$.payload.object_ref", "evidence")
    ]
    assert read_again(trip, r, "V10", payloads(r)["V10"] | {"asset_id": r["p02"]}) == [
        ("$.payload.object_ref", "evidence")
    ]
    loose = knowledge.record_object(
        trip,
        asset_ref="asset:p01",
        label="ложка",
        bbox=None,
        attributes=[],
        certainty="uncertain",
        provenance_value=L1,
    )
    spoon = str(knowledge_refs.object_ref(loose))
    assert read_again(trip, r, "V10", {"asset_id": r["p01"], "object_ref": spoon}) == [
        ("$.payload.object_ref", "geometry")
    ]
    # An artifact may name no object at all.
    found = artwork.materialize(
        trip, wrong(trip, r, "V12", {"asset_id": r["p01"], "object_ref": None})
    )
    assert (found.payload, found.resolved["object_ref"]) == ((), None)
    assert read_again(trip, r, "V12", {"asset_id": r["p02"], "object_ref": r["cup"]}) == [
        ("$.payload.object_ref", "evidence")
    ]


def test_a_scene_is_about_its_memory_and_rests_on_a_confirmed_action(world, trip, r):
    scene = payloads(r)["V08"]
    assert read_again(trip, r, "V08", scene) == []
    found = artwork.materialize(trip, wrong(trip, r, "V08", scene, subject_ref="asset:p02"))
    assert codes(found.payload) == [("$.subject_ref", "subject")]
    assert read_again(
        trip,
        r,
        "V08",
        scene | {"memory_ref": r["doubt"]},
        subject_ref=r["doubt"],
        scope_ref=r["doubt"],
    ) == [("$.payload.memory_ref", "evidence")]

    panel = payloads(r)["V09"]
    assert read_again(trip, r, "V09", panel) == []
    assert read_again(trip, r, "V09", panel | {"action_claim_refs": [r["price"]]}) == [
        ("$.payload.action_claim_refs[0]", "evidence")
    ]
    guessed = panel | {"memory_ref": r["doubt"], "action_claim_refs": [r["guess"]]}
    assert read_again(trip, r, "V09", guessed, subject_ref=r["doubt"], scope_ref=r["doubt"]) == [
        ("$.payload.action_claim_refs[0]", "evidence")
    ]
    # An action shown is one the person confirmed, as a story scene's is: a
    # claim of the memory that is only observed does not show.
    observed = knowledge.record_claim(
        trip,
        subject_ref=r["vendor"],
        scope_ref=r["m01"],
        predicate="asked_again",
        value=True,
        certainty="observed",
        source_refs=["asset:p02"],
        provenance_value=L4,
    )
    knowledge.add_claims(trip, Memory.objects.get(pk=Ref.parse(r["m01"]).id), observed)
    suppose = panel | {"action_claim_refs": [r["action"], str(knowledge_refs.claim_ref(observed))]}
    assert read_again(trip, r, "V09", suppose) == [("$.payload.action_claim_refs[1]", "evidence")]


def test_a_map_has_no_edge_to_a_node_that_is_not_on_it(world, trip, r):
    schematic = payloads(r)["V11"]
    assert read_again(trip, r, "V11", schematic) == []
    lost = json.loads(json.dumps(schematic))
    lost["edges"][0]["b"] = "c"
    assert read_again(trip, r, "V11", lost) == [("$.payload.edges[0].b", "map")]
    twice = json.loads(json.dumps(schematic))
    twice["nodes"].append({"id": "a", "label": "Ещё кофе", "source_refs": [r["p01"]]})
    assert read_again(trip, r, "V11", twice) == [("$.payload.nodes", "duplicate")]


@pytest.mark.parametrize(
    ("component_type", "member", "where"),
    [
        ("I02", "claim_ref", "$.payload.claim_ref"),
        ("I05", "claim_ref", "$.payload.claim_ref"),
        ("I08", "steps", "$.payload.steps[0].claim_ref"),
    ],
)
def test_what_is_shown_as_a_fact_does_not_stand_on_an_uncertain_claim(
    world, trip, r, component_type, member, where
):
    payload = payloads(r)[component_type]
    guessed = json.loads(json.dumps(payload))
    if member == "steps":
        guessed["steps"][0]["claim_ref"] = r["guess"]
    else:
        guessed["claim_ref"] = r["guess"]
    assert read_again(trip, r, component_type, guessed) == [(where, "evidence")]


def test_a_favorite_and_a_number_on_a_scale_stand_on_what_the_person_said(world, trip, r):
    marker = payloads(r)["I03"]
    assert read_again(trip, r, "I03", marker, producer="L3") == []
    assert read_again(trip, r, "I03", marker | {"claim_ref": r["price"]}, producer="L3") == [
        ("$.payload.claim_ref", "evidence")
    ]

    rating = payloads(r)["I01"]
    assert read_again(trip, r, "I01", rating) == []  # a category, no number invented
    assert read_again(trip, r, "I01", rating | {"numeric_value": 4}) == [
        ("$.payload.numeric_value", "value")
    ]
    # A bound of a scale is a fact the person's answer supplies: one no cited
    # record carries is invented (ADR-0048: the fields arrive with PR-13 and
    # PR-23), and the type takes its fallback.
    assert read_again(trip, r, "I01", rating | {"scale_min": 1}) == [
        ("$.payload.scale_min", "ungrounded")
    ]
    unsaid = rating | {"claim_ref": r["price"], "numeric_value": None, "scale_min": 1}
    assert read_again(trip, r, "I01", unsaid) == [
        ("$.payload.scale_min", "ungrounded"),
        ("$.payload.numeric_value", "evidence"),
    ]
    scored = rating | {"claim_ref": r["score"], "numeric_value": 4, "scale_min": 1, "scale_max": 5}
    assert read_again(trip, r, "I01", scored) == [
        ("$.payload.scale_min", "ungrounded"),
        ("$.payload.scale_max", "ungrounded"),
    ]
    upside_down = scored | {"scale_min": 5, "scale_max": 1}
    assert read_again(trip, r, "I01", upside_down) == [
        ("$.payload.scale_min", "ungrounded"),
        ("$.payload.scale_max", "ungrounded"),
        ("$.payload.scale_max", "scale"),
        ("$.payload.numeric_value", "scale"),
    ]
    assert read_again(trip, r, "I01", scored | {"scale_max": 3}) == [
        ("$.payload.scale_min", "ungrounded"),
        ("$.payload.scale_max", "ungrounded"),
        ("$.payload.numeric_value", "scale"),
    ]
    assert read_again(trip, r, "I01", scored | {"claim_ref": r["price"]}) == [
        ("$.payload.scale_min", "ungrounded"),
        ("$.payload.scale_max", "ungrounded"),
        ("$.payload.numeric_value", "evidence"),
    ]


def test_a_unit_and_a_period_that_no_record_carries_are_not_available(world, trip, r):
    """The chart's unit and its period are facts the person's answer supplies;
    no cited claim carries one (the fields arrive with PR-13 and PR-23,
    ADR-0048), so the chart is not made and the book falls back to its text --
    as the number and the comparison already do (ADR-0015)."""
    found = artwork.materialize(trip, wrong(trip, r, "I07", payloads(r)["I07"]))
    assert codes(found.payload) == [
        ("$.payload.unit", "ungrounded"),
        ("$.payload.period", "ungrounded"),
    ]
    assert found.inputs_ok is False


def test_a_unit_is_grounded_only_where_the_claim_carries_the_same_one():
    """Grounding compares by value, per cited record: a claim that says EUR
    does not ground a request that says USD, and a claim of an evening does
    not ground one that says the whole day. (The fields arrive with PR-13
    and PR-23; the comparison already holds when they do. ADR-0048.)"""
    assert reading._ungrounded_members({"unit": "USD"}, {"claim:x": {"unit": "EUR"}}) == ["unit"]
    assert reading._ungrounded_members({"unit": "EUR"}, {"claim:x": {"unit": "EUR"}}) == []
    assert reading._ungrounded_members(
        {"period": "весь день"}, {"claim:x": {"period": "вечер"}}
    ) == ["period"]
    assert (
        reading._ungrounded_members(
            {"period": "вечер"}, {"claim:x": {"period": "вечер"}, "claim:y": {"unit": "EUR"}}
        )
        == []
    )
    assert reading._ungrounded_members({"scale_min": 1, "scale_max": 5}, {}) == [
        "scale_min",
        "scale_max",
    ]
    assert reading._ungrounded_members({"scale_min": 1}, {"claim:x": {"scale_min": 1}}) == []
    # Nothing is asked of a member that says "not given".
    assert reading._ungrounded_members({"unit": None, "period": None}, {}) == []


def test_a_scale_bound_that_no_record_carries_is_not_available(world, trip, r):
    found = artwork.materialize(
        trip, wrong(trip, r, "I01", payloads(r)["I01"] | {"scale_min": 1, "scale_max": 5})
    )
    assert codes(found.payload) == [
        ("$.payload.scale_min", "ungrounded"),
        ("$.payload.scale_max", "ungrounded"),
    ]
    assert found.inputs_ok is False


@pytest.mark.parametrize(
    ("component_type", "entry", "expected"),
    [
        (
            "I07",
            "items",
            [
                ("$.payload.unit", "ungrounded"),
                ("$.payload.period", "ungrounded"),
                ("$.payload.items[1].claim_ref", "duplicate"),
            ],
        ),
        ("I08", "steps", [("$.payload.steps[1].claim_ref", "duplicate")]),
        (
            "I09",
            "items",
            [("$.payload.items[1].claim_ref", "duplicate"), ("$.payload", "period")],
        ),
    ],
)
def test_one_claim_cited_twice_is_refused(world, trip, r, component_type, entry, expected):
    """One claim under two labels would show one number as two; the second
    entry is refused, whatever the labels say."""
    payload = json.loads(json.dumps(payloads(r)[component_type]))
    payload[entry][1]["claim_ref"] = payload[entry][0]["claim_ref"]
    found = artwork.materialize(trip, wrong(trip, r, component_type, payload))
    assert codes(found.payload) == expected
    assert found.inputs_ok is False


def test_a_favorite_is_producible_for_a_request_of_l3_alone(world, trip, r):
    # One rule in both places (ADR-0050): the renderer refuses every producer
    # but L3, so the availability says the same here -- before the drawing,
    # so the fallback comes early. A request of L3 exists only after the
    # person chose; a host-made request is derived from a photo choice and is
    # refused whatever the status of its claim says.
    marker = payloads(r)["I03"]
    for producer in ("L4", "host"):
        found = artwork.materialize(trip, wrong(trip, r, "I03", marker, producer=producer))
        assert [(p.path, p.code) for p in found.payload] == [("$.producer", "preference")]
        assert artwork.availability(trip, found.request).producible is False


def test_a_callout_points_at_the_subject_its_claim_is_about(world, trip, r):
    callout = payloads(r)["I05"]
    assert read_again(trip, r, "I05", callout) == []
    assert read_again(trip, r, "I05", callout | {"subject_ref": "asset:p01"}) == [
        ("$.payload.subject_ref", "subject")
    ]


def test_the_face_of_a_real_person_needs_a_consent_on_record(world, trip, r):
    person = payloads(r)["V05"]
    assert read_again(trip, r, "V05", person) == []
    assert read_again(trip, r, "V05", person | {"identity_known": True}) == [
        ("$.payload.identity_known", "consent")
    ]


def test_the_resolved_payload_is_what_the_records_say(world, trip, r):
    found = artwork.materialize(trip, ask(trip, r, "I07"))
    first = found.resolved["items"][0]
    assert first["value"] == 4
    assert first["claim_ref"] == {
        "ref": r["price"],
        "readable": True,
        "subject_ref": "asset:p02",
        "scope_ref": "topic:food",
        "predicate": "price",
        "value": 4,
        "status": "observed",
    }
    assert found.records == {
        r["price"]: {k: v for k, v in first["claim_ref"].items() if k not in ("ref", "readable")},
        r["score"]: {
            "subject_ref": "asset:p02",
            "scope_ref": "topic:food",
            "predicate": "score",
            "value": 4,
            "status": "user_confirmed",
        },
    }
    assert found.sources == ("asset:p01", r["price"], r["score"])


def test_a_reference_in_another_spelling_is_the_same_reference(world, trip, r):
    """The database reads the id of a record in either spelling of a UUID, so
    a member that spells it otherwise names the same claim and is compared as
    it -- not read as a claim nobody can find (ADR-0048)."""
    upper = "claim:" + str(Ref.parse(r["price"]).id).upper()
    assert upper != r["price"]
    found = artwork.materialize(
        trip, wrong(trip, r, "I04", payloads(r)["I04"] | {"claim_ref": upper})
    )
    assert codes(found.payload) == [
        ("$.payload.unit", "ungrounded"),
        ("$.payload", "period"),
    ]
    assert found.resolved["claim_ref"]["ref"] == upper
    assert found.resolved["claim_ref"]["readable"] is True

    # And one claim is one claim, however its id is spelled: the same claim
    # under two labels is still cited twice.
    chart = json.loads(json.dumps(payloads(r)["I07"]))
    chart["items"][1]["claim_ref"] = upper
    found = artwork.materialize(trip, wrong(trip, r, "I07", chart))
    assert ("$.payload.items[1].claim_ref", "duplicate") in codes(found.payload)

    # An answer and a topic have no model in this build: their references are
    # identities, and nothing is invented in their place. A readable id of a
    # photo is an identity here too: the test supplies it, and the record a
    # real photo is is read by its own test.
    scene = artwork.materialize(trip, ask(trip, r, "V08"))
    assert scene.resolved["memory_ref"]["claims"] == [
        {
            "ref": r["action"],
            "subject_ref": r["vendor"],
            "scope_ref": r["m01"],
            "status": "user_confirmed",
        }
    ]
    assert scene.records.keys() == {r["m01"]}
    photo = artwork.materialize(trip, ask(trip, r, "V01"))
    assert photo.resolved["asset_id"] == {"ref": "asset:p01", "readable": False}
    assert photo.records == {} and photo.sources == ("asset:p01",)
    assert evidence.read(trip.id, ["asset:p01", "funnel:trip_context", "claim:option0"], 1) == {}


def test_a_photo_is_read_from_its_asset(world, trip):
    """A photo has a model since PR-04: what a request reads of it is its
    pixels, its size and its format, and nothing is invented beside (ADR-0048;
    the review's asset branch)."""
    handoff.context(world, trip)
    revision = trip.revisions.get(number=trip.current_revision)
    asset = Asset.objects.create(
        trip=trip,
        revision=revision,
        ordinal=1,
        name="p01.jpg",
        original_key=f"{trip.id}/original/{uuid.uuid4()}.jpg",
        proxy_key=f"{trip.id}/proxy/{uuid.uuid4()}.jpg",
        thumbnail_key=f"{trip.id}/thumbnail/{uuid.uuid4()}.jpg",
        width=4000,
        height=3000,
        byte_size=123456,
        content_hash="a" * 64,
        format="jpeg",
    )
    ref = f"asset:{asset.pk}"
    request = services.create_request(
        trip,
        item("V01", "hero", {"asset_id": ref}, subject_ref=ref, scope_ref=ref, source_refs=[ref]),
        producer="host",
    )
    found = artwork.materialize(trip, request)
    said = {"width": 4000, "height": 3000, "byte_size": 123456, "format": "jpeg"}
    assert found.evidence == () and found.records[ref] == said
    assert found.resolved["asset_id"] == {"ref": ref, "readable": True, **said}


# --- The cache key --------------------------------------------------------------


def test_the_cache_key_is_a_hash_of_the_resolved_inputs(world, trip, r):
    chart = payloads(r)["I07"]
    first = wrong(trip, r, "I07", chart)
    second = wrong(trip, r, "I07", chart)
    one = artwork.materialize(trip, first)
    assert artwork.materialize(trip, second).cache_key == one.cache_key
    assert (
        artwork.materialize(trip, first).cache_key
        == ComponentRequest.objects.get(pk=first.pk).cache_key
        == one.cache_key
    )

    # A record that changed gives another key -- and is found where it differs.
    price = Ref.parse(r["price"]).id
    Claim.objects.filter(pk=price).update(value=5)
    changed = artwork.materialize(trip, first)
    assert changed.cache_key != one.cache_key
    assert [problem.code for problem in changed.payload] == [
        "ungrounded",
        "ungrounded",
        "value",
    ]
    Claim.objects.filter(pk=price).update(value=4)
    assert artwork.materialize(trip, first).cache_key == one.cache_key

    # So does another payload, another source, or another way to write a number.
    evening = wrong(trip, r, "I07", chart | {"period": "вечер"})
    wider = wrong(trip, r, "I07", chart, source_refs=["asset:p01", "asset:p02"])
    assert (
        len(
            {
                one.cache_key,
                artwork.materialize(trip, evening).cache_key,
                artwork.materialize(trip, wider).cache_key,
            }
        )
        == 3
    )
    four = artwork.materialize(trip, wrong(trip, r, "I04", payloads(r)["I04"])).cache_key
    four_dot_zero = artwork.materialize(
        trip, wrong(trip, r, "I04", payloads(r)["I04"] | {"value": 4.0})
    ).cache_key
    assert four == four_dot_zero

    # A request of an earlier revision keeps the key it had: one that was
    # never resolved yet keeps "not resolved" too -- an unmade state is left
    # as it is, and nothing is written beside the services' write.
    unresolved = wrong(trip, r, "I07", chart)
    assert ComponentRequest.objects.get(pk=unresolved.pk).cache_key == ""
    next_revision(trip)
    stale = artwork.materialize(trip, unresolved)
    assert stale.stale is True and stale.inputs_ok is False
    assert ComponentRequest.objects.get(pk=unresolved.pk).cache_key == ""


def test_a_dependency_that_is_unmade_or_refused_moves_the_cache_key(world, trip):
    """The key covers what the request depends on, not the reference strings
    alone: the dependency's status and its component's facts are key
    material, so a component that is switched off, or refused by the review,
    gives another key although nothing the request says changed (ADR-0048)."""
    handoff.context(world, trip)
    base = text_spec(world, trip)
    lifecycle.approve(trip, base)
    services.add_text(trip, base, "Текст", provenance_value=HOST)
    dependent = text_spec(world, trip, dependencies=(f"request:{base.pk}",))
    made = artwork.materialize(trip, dependent).cache_key
    assert artwork.materialize(trip, dependent).cache_key == made

    Component.objects.filter(request=base).update(active=False)
    off = artwork.materialize(trip, dependent).cache_key
    assert off != made
    Component.objects.filter(request=base).update(active=True)
    services.review(trip, Component.objects.get(request=base), "rejected")
    review = artwork.materialize(trip, dependent).cache_key
    assert review not in (made, off)
    services.review(trip, Component.objects.get(request=base), "pending")
    assert artwork.materialize(trip, dependent).cache_key == made


def test_the_claims_of_a_memory_enter_the_key_in_one_order():
    """The key keeps no order the database happened to return: the claims of
    a memory are sorted by their reference before they are hashed."""

    def claim(identified) -> SimpleNamespace:
        return SimpleNamespace(
            pk=identified,
            subject_ref="topic:food",
            scope_ref="topic:food",
            status="user_confirmed",
        )

    def view(identified) -> dict:
        return {
            "ref": f"claim:{identified}",
            "subject_ref": "topic:food",
            "scope_ref": "topic:food",
            "status": "user_confirmed",
        }

    first, second = uuid.uuid4(), uuid.uuid4()
    memory = SimpleNamespace(
        event_asset_ids=[],
        context_asset_ids=[],
        visual_constraints=[],
        priority="high",
        claims=SimpleNamespace(all=lambda: [claim(second), claim(first)]),
    )
    found = evidence.facts(Ref("memory", "m"), memory)
    assert found["claims"] == sorted((view(first), view(second)), key=lambda c: c["ref"])


def test_the_key_ignores_the_order_of_keys_and_the_writing_of_numbers():
    def written(payload, **changes):
        fields = {
            "type": "I07",
            "role": "chart",
            "subject_ref": "topic:food",
            "scope_ref": "topic:food",
            "description": "d",
            "visual_constraints": [],
            "payload": payload,
            "source_refs": [],
            "dependencies": [],
        } | changes
        return SimpleNamespace(**fields)

    one = reading.input_key(written({"a": 1.0, "b": [2, {"c": 3.0}]}), {})
    assert one == reading.input_key(written({"b": [2.0, {"c": 3}], "a": 1}), {})
    assert one != reading.input_key(written({"a": 1.0, "b": [2, {"c": 3.0}]}, role="title"), {})
    assert one != reading.input_key(
        written({"a": 1.0, "b": [2, {"c": 3.0}]}), {"claim:x": {"value": 1}}
    )
    assert one != reading.input_key(
        written({"a": 1.0, "b": [2, {"c": 3.0}]}, dependencies=["asset:p01"]), {}
    )


# --- Availability ---------------------------------------------------------------


def test_availability_says_flag_by_flag_whether_a_request_can_be_made(world, trip, r):
    story = ask(trip, r, "T07")
    found = artwork.availability(trip, story)
    assert (found.status, found.fallbacks, found.production) == (
        "candidate",
        (),
        "text",
    )
    assert flagged(found) == {
        "current": True,
        "evidence": True,
        "payload": True,
        "dependencies": True,
        "activated": True,
        "capability": True,
        "component": False,
    }
    assert found.producible is True and found.ready is False and found.problems == ()

    # This build makes the photo types itself (PR-20); a profile without that
    # producer -- a build that has none -- is what has no file to make.
    photo = ask(trip, r, "V01")
    found = artwork.availability(trip, photo)
    assert (found.capability, found.producible, found.evidence) == (True, True, True)
    assert artwork.availability(trip, photo, profile=capabilities.Profile({"photo"})).producible
    assert artwork.availability(trip, photo, profile=NO_FILES).producible is False
    scene = ask(trip, r, "V03")
    local = capabilities.Profile({"photo", "cutout", "montage", "vector", "template"})
    assert artwork.availability(trip, scene, profile=local).producible is False
    assert artwork.availability(trip, scene, profile=capabilities.Profile({"generated"})).producible

    # What may take a place is the rule's, and no necessity is named: whether
    # a book may go without a type is the chosen variant's business.
    for component_type in component_types():
        found = artwork.availability(trip, ask(trip, r, component_type))
        assert found.fallbacks == rules.rule(component_type).fallbacks
        assert found.production == rules.rule(component_type).production
        assert not hasattr(found, "necessity")


def test_a_draft_that_waits_and_a_request_out_of_force_are_not_available(world, trip, r):
    option = handoff.example("l3")["funnels"][0]["steps"][1]["variants"][0]["options"][0]
    waiting = knowledge.create_request(
        trip, option["request_drafts"][0], producer="L3", draft=True, activation={"option": "spicy"}
    )
    found = artwork.availability(trip, waiting)
    assert found.activated is False and found.producible is False
    assert codes(found.problems) == [("$", "waiting"), ("$.payload.claim_ref", "placeholder")]

    number = ask(trip, r, "I04")
    Claim.objects.filter(pk=Ref.parse(r["price"]).id).update(status="retracted")
    found = artwork.availability(trip, number)
    assert found.evidence is False and found.producible is False
    assert ("$.payload.claim_ref", "ref") in codes(found.problems)


def test_a_component_whose_dependency_is_not_made_or_inactive_is_unavailable(world, trip, r):
    first = text_spec(world, trip)
    lifecycle.approve(trip, first)
    caption = text_spec(world, trip, "T04", "caption", "x", dependencies=(f"request:{first.pk}",))
    not_made = [("$.dependencies[0]", "dependency")]

    # What it depends on is not made yet: it is not available, and not scheduled.
    found = artwork.availability(trip, caption)
    assert (found.producible, found.dependencies) == (False, False)
    assert codes(found.problems) == not_made
    error = conflict(artwork._schedule, trip, lifecycle.approve(trip, caption))
    assert (error.details["status"], codes(error.details["problems"])) == ("approved", not_made)

    services.add_text(trip, first, "Текст", provenance_value=HOST)
    assert artwork.availability(trip, caption).producible is True
    services.add_text(trip, caption, "Подпись", provenance_value=HOST)
    found = artwork.availability(trip, caption)
    assert (found.ready, found.dependencies, found.problems) == (True, True, ())

    # What it depends on is excluded: the component is there and may not be used.
    lifecycle.exclude(trip, first)
    found = artwork.availability(trip, caption)
    assert (found.ready, found.dependencies, found.producible) == (False, False, False)
    assert found.status == "ready" and found.component is True
    assert codes(found.problems) == [("$.dependencies[0]", "ref")]

    second = text_spec(world, trip)
    lifecycle.approve(trip, second)
    services.add_text(trip, second, "Текст", provenance_value=HOST)
    another = text_spec(world, trip, "T04", "caption", "x", dependencies=(f"request:{second.pk}",))
    lifecycle.approve(trip, another)
    services.add_text(trip, another, "Ещё подпись", provenance_value=HOST)
    # A caption is written only for what its dependency already is: make time
    # says its dependencies again, so what it waits for exists (ADR-0048).
    waiting = artwork.availability(trip, another)
    assert (waiting.ready, waiting.component, waiting.dependencies) == (True, True, True)

    # Switched off, or refused by the review: what it depends on is not in force.
    Component.objects.filter(request=second).update(active=False)
    assert codes(artwork.availability(trip, another).problems) == [
        ("$.dependencies[0]", "dependency")
    ]
    Component.objects.filter(request=second).update(active=True)
    services.review(trip, Component.objects.get(request=second), "rejected")
    assert artwork.availability(trip, another).ready is False
    # Its own component refused by the review is not ready either.
    services.review(trip, Component.objects.get(request=second), "accepted")
    services.review(trip, Component.objects.get(request=another), "rejected")
    found = artwork.availability(trip, another)
    assert (found.ready, found.component, found.dependencies) == (False, False, True)


def test_a_request_of_an_earlier_revision_is_not_current(world, trip, r):
    earlier = ask(trip, r, "T07")
    next_revision(trip)
    found = artwork.availability(trip, earlier)
    assert (found.current, found.producible, found.ready) == (False, False, False)
    assert another_trip() and ComponentRequest.objects.count() == 1


def test_a_request_of_another_trip_is_a_mistake_of_the_caller(world, trip, r):
    story = ask(trip, r, "T07")
    other = another_trip()
    for function in (
        artwork.materialize,
        artwork.availability,
        artwork._schedule,
        artwork.fail,
        artwork._retry,
    ):
        with pytest.raises(ValueError, match="not a request of this trip"):
            function(other, story)
    # Nothing was read against the other trip, and nothing written from it.
    assert ComponentRequest.objects.get(pk=story.pk).cache_key == ""
    assert artwork.availability(trip, story).producible is True


# --- The production moves -------------------------------------------------------


def test_schedule_fail_and_retry_go_by_what_can_be_made_here(world, trip, r):
    photo = ask(trip, r, "V01")
    conflict(artwork._schedule, trip, photo)  # a candidate is not scheduled
    lifecycle.approve(trip, photo)
    # Where no producer of photos is -- a build that has none -- it is not
    # scheduled; this build has one (PR-20), see the end of this test.
    error = conflict(artwork._schedule, trip, photo, profile=NO_FILES)
    assert error.details == {
        "status": "approved",
        "problems": [
            {
                "path": "$.type",
                "code": "capability",
                "message": "V01 is made by photo, which has no producer here",
            }
        ],
    }
    assert ComponentRequest.objects.get(pk=photo.pk).status == "approved"

    photos = capabilities.Profile({"photo"})
    assert artwork._schedule(trip, photo, profile=photos).status == "queued"
    assert artwork._schedule(trip, photo, profile=photos).status == "queued"  # again: nothing
    assert artwork.availability(trip, photo, profile=photos).producible is False
    assert artwork.fail(trip, photo).status == "failed"
    assert artwork.fail(trip, photo).status == "failed"  # again: nothing
    conflict(artwork._retry, trip, photo, profile=NO_FILES)  # not where none is made
    assert ComponentRequest.objects.get(pk=photo.pk).status == "failed"
    assert artwork._retry(trip, photo, profile=photos).status == "queued"
    with pytest.raises(ValueError, match="not a request of this trip"):
        artwork.fail(another_trip(), photo)
    assert ComponentRequest.objects.count() == 1
    # This build makes photos: with the profile of this build one is scheduled,
    # and failed and retried the same way.
    own = lifecycle.approve(trip, ask(trip, r, "V01", description="One more photo."))
    assert artwork._schedule(trip, own).status == "queued"
    assert artwork.fail(trip, own).status == "failed"
    assert artwork._retry(trip, own).status == "queued"
    assert ComponentRequest.objects.count() == 2


def test_nothing_is_scheduled_for_what_is_out_of_force(world, trip, r):
    base = text_spec(world, trip)
    dependent = text_spec(world, trip, dependencies=(f"request:{base.pk}",))
    lifecycle.approve(trip, dependent)
    lifecycle.approve(trip, base)
    # The dependency is not made yet, then failed: either way not scheduled.
    not_made = [("$.dependencies[0]", "dependency")]
    error = conflict(artwork._schedule, trip, dependent)
    assert (error.details["status"], codes(error.details["problems"])) == ("approved", not_made)
    lifecycle.schedule(trip, base)
    lifecycle.fail(trip, base)
    assert codes(conflict(artwork._schedule, trip, dependent).details["problems"]) == not_made
    assert ComponentRequest.objects.get(pk=dependent.pk).status == "approved"


def test_a_status_is_never_an_argument_of_the_lifecycle_in_artwork():
    for function in (
        artwork.availability,
        artwork.materialize,
        artwork._schedule,
        artwork.fail,
        artwork._retry,
    ):
        assert "status" not in inspect.signature(function).parameters, function.__name__


# --- No generated path ----------------------------------------------------------


def test_no_generated_path_exists_in_this_build(world, trip, r):
    # The ways of this build (PR-20): text and the photo types made on the
    # host. Nothing generated, and no cutout while no segmenter runs here.
    assert capabilities.current() == capabilities.Profile(capabilities.LOCAL)
    assert capabilities.current().can("generated") is False
    assert capabilities.current().can("cutout") is False
    with pytest.raises(ValueError, match="no such way of making"):
        capabilities.Profile({"generated", "magic"})

    scene = ask(trip, r, "V03")
    lifecycle.approve(trip, scene)
    found = artwork.availability(trip, scene)
    assert (found.capability, found.producible, found.ready) == (False, False, False)
    conflict(artwork._schedule, trip, scene)
    key = stored_file(trip, png("RGBA", transparent=(1, 1, 6, 5)), "png")
    conflict(
        lifecycle.register_file,
        trip,
        scene,
        key,
        origin="generated",
        made_by="art@1",
        provenance_value=HOST,
        generator=GEN,
        profile=ART,
    )
    # A file that is not there is the producer's defect: it is refused with
    # its reason, and nothing is made of it.
    photo = lifecycle.approve(trip, ask(trip, r, "V01"))
    assert codes(
        refused(
            lifecycle.register_file,
            trip,
            photo,
            new_key(trip.id, "art", "png"),
            origin="document",
            made_by="photo@1",
            provenance_value=HOST,
            profile=PHOTOS,
        )
    ) == [("$.file", "file")]
    assert Component.objects.count() == 0
    assert lifecycle.component_of(scene) is None and lifecycle.component_of(photo) is None
    assert (scene.status, photo.status) == ("approved", "approved")
    assert artwork.availability(trip, scene).ready is False


def test_nothing_is_stored_ready_where_the_profile_has_no_producer(world, trip, r):
    """Ready follows the capability, not the caller's word: a generated
    component whose profile says it cannot be made is not stored, and its
    request is not ready -- whatever the producer that made the file says
    (ADR-0048)."""
    scene = ask(trip, r, "V03")
    lifecycle.approve(trip, scene)
    key = stored_file(trip, png("RGBA", transparent=(1, 1, 6, 5)), "png")

    error = conflict(
        lifecycle.register_file,
        trip,
        scene,
        key,
        origin="generated",
        made_by="art@1",
        provenance_value=HOST,
        generator=GEN,
        profile=capabilities.current(),
    )
    assert error.details == {"type": "V03", "production": "generated"}
    assert Component.objects.count() == 0
    assert lifecycle.component_of(scene) is None
    assert ComponentRequest.objects.get(pk=scene.pk).status == "approved"
    assert artwork.availability(trip, scene).ready is False


def test_a_profile_that_has_a_generated_producer_lets_a_scheduled_scene_through(world, trip, r):
    """A stand-in, to show the one way in: no such producer exists in this
    build (the test above), and a profile is a thing of code -- nothing a
    client or a model sends reaches one."""
    scene = ask(trip, r, "V03")
    lifecycle.approve(trip, scene)
    stand_in = capabilities.Profile({"generated"})
    assert artwork._schedule(trip, scene, profile=stand_in).status == "queued"
    data = png("RGBA", transparent=(1, 1, 6, 5))
    made = lifecycle.register_file(
        trip,
        scene,
        stored_file(trip, data, "png"),
        origin="generated",
        made_by="art@1",
        provenance_value=HOST,
        generator=GEN,
        profile=stand_in,
    )
    assert made.origin == Origin.GENERATED and made.generator == GEN
    # "Ready" says a producer stands behind the file: under this profile it
    # does, under the build's own it does not.
    assert artwork.availability(trip, scene, profile=stand_in).ready is True
    assert artwork.availability(trip, scene).ready is False
    # Still no producer in this build: nothing else is scheduled.
    conflict(artwork._schedule, trip, lifecycle.approve(trip, ask(trip, r, "V08")))


# --- Reachability ---------------------------------------------------------------


def test_the_reachability_report_evaluates_the_rows_it_is_handed():
    """The stub is gone (PR-25, review G3): the report is evaluated from
    the fixed template library's slot coverage, which publishing derives
    and the caller hands in -- artwork imports no publishing module, so
    the rows travel by value and are published unchanged."""
    from travelbook.publishing import slot_coverage

    rows = slot_coverage.evaluations()
    report = reachability.report(rows)
    assert (report["evaluated"], report["status"]) == (True, "evaluated")
    assert [entry["type"] for entry in report["types"]] == sorted(registry.entries())
    assert len(report["types"]) == 39
    assert {entry["status"] for entry in report["types"]} <= set(reachability.STATUSES)
    assert report["types"] == list(rows)  # published unchanged, nothing decided here
    # the service is the same wrapper
    assert artwork.reachability_report(rows) == report


def test_an_unevaluated_combination_answers_not_evaluated():
    """K7 (4): the flag is derived from the rows -- a report of no rows at
    all, or of a row whose status the coverage definitions do not name, is
    no evaluation and says so, with the rows still published unchanged."""
    empty = reachability.report(())
    assert (empty["evaluated"], empty["status"]) == (False, "not_evaluated")
    assert empty["types"] == []
    bad = [
        {
            "type": "T01",
            "production": "text",
            "status": "maybe",
            "slots": "-",
            "gates": "-",
            "note": "",
        }
    ]
    report = reachability.report(bad)
    assert (report["evaluated"], report["status"]) == (False, "not_evaluated")
    assert report["types"] == bad  # published unchanged even when not evaluated


def test_the_reachability_report_agrees_with_the_committed_coverage_report():
    """Line by line: the report the production code serves and the committed
    evidence file say the same thing, so neither can drift."""
    from travelbook.publishing import slot_coverage

    committed = (
        (Path(__file__).parent.parent / "docs" / "evidence" / "pr-25" / "coverage-report.txt")
        .read_text(encoding="utf-8")
        .splitlines()
    )
    report = artwork.reachability_report(slot_coverage.evaluations())
    assert [slot_coverage.line(entry) for entry in report["types"]] == committed
