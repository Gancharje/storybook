"""Offline pins for the capability registry, separate from the frozen contract."""

from copy import deepcopy
from dataclasses import replace
from uuid import UUID

import pytest

from travelbook.catalog import capabilities, registry
from travelbook.contracts import loader

TRIP = UUID("10000000-0000-0000-0000-000000000001")
OTHER_TRIP = UUID("10000000-0000-0000-0000-000000000002")
ASSET = "asset:20000000-0000-0000-0000-000000000001"
OBJECT = "object:20000000-0000-0000-0000-000000000002"
CLAIM = "claim:20000000-0000-0000-0000-000000000003"
MEMORY = "memory:20000000-0000-0000-0000-000000000004"
TOPIC = "topic:20000000-0000-0000-0000-000000000005"
ANSWER = "answer:20000000-0000-0000-0000-000000000006"
SCOPE = "funnel:trip_context"

PHOTO = {"asset_id": ASSET}
DETAIL = {"asset_id": ASSET, "object_ref": OBJECT}
ART = {"subject_ref": OBJECT, "reference_asset_ids": [ASSET], "description": "A cup"}
TEXT = {"text": "A cup", "source_refs": [ANSWER]}
DECORATION = {"style_key": "plain", "template_id": "page"}

# Independent examples for every frozen branch, including required nullable fields.
SAMPLES = {
    "V01": PHOTO,
    "V02": DETAIL,
    "V03": ART,
    "V04": ART,
    "V05": {**ART, "identity_known": False},
    "V06": {"topic_ref": TOPIC, "asset_ids": [ASSET], "description": "A cup"},
    "V07": PHOTO,
    "V08": {"memory_ref": MEMORY, "description": "A cup", "constraints": []},
    "V09": {
        "memory_ref": MEMORY,
        "panel": 1,
        "action_claim_refs": [CLAIM],
        "description": "A cup",
    },
    "V10": DETAIL,
    "V11": {
        "nodes": [{"id": "a", "label": "Place", "source_refs": [CLAIM]}],
        "edges": [],
        "schematic": True,
    },
    "V12": {"asset_id": ASSET, "object_ref": None},
    "I01": {
        "claim_ref": CLAIM,
        "label": "Good",
        "numeric_value": None,
        "scale_min": None,
        "scale_max": None,
        "unit": None,
    },
    "I02": {"claim_ref": CLAIM, "icon_key": "cup", "label": "Cup"},
    "I03": {"claim_ref": CLAIM, "label": "Favorite"},
    "I04": {"claim_ref": CLAIM, "value": 2, "unit": "km", "label": "Distance"},
    "I05": {"subject_ref": OBJECT, "claim_ref": CLAIM, "text": "A cup"},
    "I06": {"asset_ids": [ASSET], "count": 3},
    "I07": {
        "unit": "km",
        "period": "Day one",
        "items": [
            {"label": "A", "value": 2, "claim_ref": CLAIM},
            {"label": "B", "value": 3, "claim_ref": CLAIM},
        ],
    },
    "I08": {"steps": [{"label": label, "claim_ref": CLAIM} for label in ("A", "B")]},
    "I09": {
        "basis": "Distance",
        "unit": "km",
        "items": [
            {"label": "A", "value": 2, "claim_ref": CLAIM},
            {"label": "B", "value": 3, "claim_ref": CLAIM},
        ],
    },
    **{f"T{i:02}": TEXT for i in range(1, 11)},
    **{f"D{i:02}": DECORATION for i in range(1, 9)},
}


def test_capability_census_is_exact_and_read_only():
    found = capabilities.entries()
    assert set(found) == set(SAMPLES) == set(registry.entries()) == set(loader.component_types())
    assert len(found) == 39
    with pytest.raises(TypeError):
        found["X99"] = found["V01"]
    assert all(cap.version for cap in found.values())


@pytest.mark.parametrize("kind", SAMPLES)
def test_every_type_validates_and_requires_its_frozen_fields(kind):
    cap = capabilities.entries()[kind]
    sample = SAMPLES[kind]
    assert not loader.payload_problems(kind, sample)
    assert set(cap.required_fields) == set(sample)
    assert not cap.optional_fields
    assert cap.template_owned is kind.startswith("D")
    for field in cap.required_fields:
        invalid = deepcopy(sample)
        del invalid[field]
        assert loader.payload_problems(kind, invalid)
    assert loader.payload_problems(kind, {**sample, "status": "ready"})
    for role in loader.roles():
        assert registry.allows(kind, role) == (role in registry.entries()[kind].slot_roles)


def test_origins_are_typed_and_generated_modes_are_not_enabled_by_default():
    found = capabilities.entries()
    assert found["V01"].origins == ("document", "photo_crop")
    assert found["V02"].origins == ("photo_crop",)
    assert found["V03"].origins == ("generated",)
    assert found["V06"].origins == ("photo_crop", "generated")
    assert found["V11"].origins == ("diagram",)
    assert found["I04"].origins == ("diagram",)
    assert found["T06"].origins == ("text",)
    assert found["D08"].origins == ("decorative",)
    assert not capabilities.allows_origin("V01", "generated")
    assert not capabilities.allows_origin("X99", "text")
    assert not capabilities.allows_origin("T01", "document")
    assert not capabilities.availability("V03", "generated").configured


def test_availability_keeps_configuration_evidence_and_content_separate():
    configured = frozenset({"photo", "segmentation"})
    candidate = capabilities.availability("V02", "photo_crop", configured_modes=configured)
    assert candidate.configured and not candidate.sufficient_evidence and not candidate.ready
    evidence = capabilities.availability(
        "V02", "photo_crop", configured_modes=configured, sufficient_evidence=True
    )
    assert evidence.sufficient_evidence and not evidence.validated_content and not evidence.ready
    actual = capabilities.availability(
        "V02", "photo_crop", sufficient_evidence=True, validated_content=True
    )
    assert not actual.configured and actual.ready
    with pytest.raises(ValueError):
        capabilities.availability("V02", "document", validated_content=True)
    with pytest.raises(ValueError):
        capabilities.availability("V02", "photo_crop", validated_content=True)


def identity(**changes):
    values = {
        "trip_id": TRIP,
        "revision": 1,
        "corpus_generation": 2,
        "component_type": "V10",
        "role": "detail",
        "origin": "photo_crop",
        "subject_ref": OBJECT,
        "scope_ref": SCOPE,
        "payload": DETAIL,
        "description": "Detail of a cup",
        "visual_constraints": ("Keep the cup", "Keep the color"),
        "allowed_representation": "crop",
        "source_refs": (ASSET,),
        "dependencies": (CLAIM,),
        "evidence_hashes": {ASSET: "a" * 64, OBJECT: "b" * 64, CLAIM: "c" * 64},
        "production_version": "crop-v1",
        "configuration_hash": "d" * 64,
    }
    return capabilities.cache_identity(**(values | changes))


def test_cache_identity_is_canonical_and_trip_scoped():
    original = identity()
    assert len(original) == 64
    assert original == identity(
        trip_id=str(TRIP),
        payload={"object_ref": OBJECT, "asset_id": ASSET},
        evidence_hashes={CLAIM: "c" * 64, OBJECT: "b" * 64, ASSET: "a" * 64},
    )
    assert original != identity(trip_id=OTHER_TRIP)


@pytest.mark.parametrize(
    "change",
    [
        {"revision": 2},
        {"corpus_generation": 3},
        {"role": "collection"},
        {"production_version": "crop-v2"},
        {"configuration_hash": "e" * 64},
        {"evidence_hashes": {ASSET: "a" * 64, OBJECT: "b" * 64, CLAIM: "e" * 64}},
        {
            "evidence_hashes": {
                ASSET: "a" * 64,
                OBJECT: "b" * 64,
                CLAIM: "c" * 64,
                ANSWER: "e" * 64,
            }
        },
        {
            "scope_ref": TOPIC,
            "evidence_hashes": {
                ASSET: "a" * 64,
                OBJECT: "b" * 64,
                CLAIM: "c" * 64,
                TOPIC: "e" * 64,
            },
        },
    ],
)
def test_cache_identity_changes_when_a_bound_input_changes(change):
    assert identity() != identity(**change)


def test_cache_identity_binds_origin_and_canonical_payload():
    common = {
        "component_type": "V01",
        "role": "hero",
        "subject_ref": ASSET,
        "payload": PHOTO,
    }
    assert identity(**common, origin="document") != identity(**common, origin="photo_crop")
    assert identity(subject_ref=OBJECT.replace("-", "")) == identity()
    assert identity(payload=DETAIL) != identity(
        payload={**DETAIL, "object_ref": CLAIM.replace("claim:", "object:")},
        evidence_hashes={
            ASSET: "a" * 64,
            OBJECT: "b" * 64,
            CLAIM: "c" * 64,
            CLAIM.replace("claim:", "object:"): "e" * 64,
        },
    )


@pytest.mark.parametrize(
    "change",
    [
        {"origin": "generated"},
        {"role": "hero"},
        {"payload": {"asset_id": ASSET}},
        {"evidence_hashes": {ASSET: "a" * 64, OBJECT: "b" * 64}},
        {"evidence_hashes": {ASSET: "a" * 64, OBJECT: "b" * 64, CLAIM: "bad"}},
        {"dependencies": ("claim:option1",)},
        {"configuration_hash": ""},
        {"production_version": ""},
    ],
)
def test_cache_identity_refuses_invalid_or_incomplete_inputs(change):
    with pytest.raises(ValueError):
        identity(**change)


# Every permitted and forbidden origin, not merely representative types.
EXPECTED_ORIGINS = {
    "V01": ("document", "photo_crop"),
    "V02": ("photo_crop",),
    "V03": ("generated",),
    "V04": ("generated",),
    "V05": ("generated",),
    "V06": ("photo_crop", "generated"),
    "V07": ("document", "photo_crop"),
    "V08": ("generated",),
    "V09": ("generated",),
    "V10": ("photo_crop",),
    "V11": ("diagram",),
    "V12": ("document", "photo_crop"),
    **{f"I{i:02}": ("diagram",) for i in range(1, 10)},
    **{f"T{i:02}": ("text",) for i in range(1, 11)},
    **{f"D{i:02}": ("decorative",) for i in range(1, 9)},
}
ALL_ORIGINS = ("document", "photo_crop", "diagram", "generated", "decorative", "text")
OTHER_OBJECT = "object:20000000-0000-0000-0000-000000000007"
FULL_HASHES = {
    ASSET: "a" * 64,
    OBJECT: "b" * 64,
    CLAIM: "c" * 64,
    ANSWER: "d" * 64,
    TOPIC: "e" * 64,
    OTHER_OBJECT: "f" * 64,
}


@pytest.mark.parametrize("kind", EXPECTED_ORIGINS)
def test_complete_origin_matrix(kind):
    assert capabilities.entries()[kind].origins == EXPECTED_ORIGINS[kind]
    for origin in ALL_ORIGINS:
        assert capabilities.allows_origin(kind, origin) == (origin in EXPECTED_ORIGINS[kind])
    assert not capabilities.allows_origin(kind, "unknown")


def irregular(ref):
    kind, ident = ref.split(":")
    digits = ident.replace("-", "")
    return f"{kind}:{digits[:1]}-{digits[1:]}"


@pytest.mark.parametrize(
    "field",
    ("subject_ref", "scope_ref", "source_refs", "dependencies", "payload", "evidence_hashes"),
)
def test_irregular_uuid_is_canonical_in_every_reference_location(field):
    original = {
        "component_type": "I07",
        "role": "chart",
        "origin": "diagram",
        "subject_ref": OBJECT,
        "scope_ref": TOPIC,
        "source_refs": (ASSET,),
        "dependencies": (ANSWER,),
        "payload": SAMPLES["I07"],
        "evidence_hashes": FULL_HASHES,
    }
    changed = deepcopy(original)
    if field == "payload":
        changed[field]["items"][0]["claim_ref"] = irregular(CLAIM)
    elif field == "evidence_hashes":
        changed[field] = {irregular(ref): digest for ref, digest in FULL_HASHES.items()}
    elif field in ("source_refs", "dependencies"):
        changed[field] = tuple(map(irregular, original[field]))
    else:
        changed[field] = irregular(original[field])
    assert identity(**original) == identity(**changed)


def test_irregular_uuid_alias_cannot_duplicate_evidence():
    with pytest.raises(ValueError, match="duplicate canonical evidence"):
        identity(evidence_hashes={**FULL_HASHES, irregular(CLAIM): "c" * 64})


@pytest.mark.parametrize(
    "change",
    [
        {"component_type": "V02"},
        {"subject_ref": OTHER_OBJECT},
        {"scope_ref": TOPIC},
        {"source_refs": (ANSWER,)},
        {"dependencies": (ANSWER,)},
        {"payload": {**DETAIL, "object_ref": OTHER_OBJECT}},
        {"description": "Different detail"},
        {"visual_constraints": ("Keep the cup", "Use monochrome")},
        {"visual_constraints": ("Keep the color", "Keep the cup")},
        {"allowed_representation": "contain"},
        {"evidence_hashes": {**FULL_HASHES, ANSWER: "0" * 64}},
    ],
)
def test_each_cache_input_changes_identity_independently(change):
    original = {"evidence_hashes": FULL_HASHES}
    assert identity(**original) != identity(**(original | change))


def test_cache_identity_binds_capability_version(monkeypatch):
    original = identity()
    entries = dict(capabilities.entries())
    entries["V10"] = replace(entries["V10"], version="v-next")
    monkeypatch.setattr(capabilities, "entries", lambda: entries)
    assert identity() != original


def test_cache_identity_binds_nested_value_and_order_independently():
    original = {
        "component_type": "I07",
        "role": "chart",
        "origin": "diagram",
        "payload": SAMPLES["I07"],
        "evidence_hashes": FULL_HASHES,
    }
    changed = deepcopy(original["payload"])
    changed["items"][0]["value"] = 4
    reversed_items = {**original["payload"], "items": list(reversed(original["payload"]["items"]))}
    assert identity(**original) != identity(**(original | {"payload": changed}))
    assert identity(**original) != identity(**(original | {"payload": reversed_items}))


@pytest.mark.parametrize(
    "change",
    [
        {"description": "bad\x00text"},
        {"visual_constraints": ("bad\u202etext",)},
        {"allowed_representation": "bad\x00text"},
        {"visual_constraints": "not an array"},
    ],
)
def test_cache_identity_refuses_invalid_production_instructions(change):
    with pytest.raises(ValueError):
        identity(**change)
