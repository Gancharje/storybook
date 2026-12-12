"""Offline structural checks, not a judgment of literary quality.

These synthetic fixtures exercise AC13. They are not a substitute for the
owner's separately supplied development/holdout evaluation case definitions.
"""

from copy import deepcopy
from dataclasses import asdict

import pytest

from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.test_editorial_corrections import apply, flag, ref
from tests.test_interview_kit import book as book
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_l5_plan_prompt import frozen
from travelbook.catalog import registry
from travelbook.contracts import loader
from travelbook.editorial import l5_validation, snapshot


def add(kept, section, row):
    ident = row["ref"]
    kept.source_index[ident] = {
        "status": "material",
        "path": [section, len(kept.document[section])],
    }
    kept.document["corpus_content_hashes"][ident] = "e" * 64
    kept.document[section].append({"evidence": [], **row})


def text_spec(local, kind, role, subject, scope, sources, band="short"):
    return {
        "local_id": local,
        "type": kind,
        "role": role,
        "subject_ref": subject,
        "scope_ref": scope,
        "source_refs": sources,
        "word_band": band,
        "purpose": "Develop the supplied material.",
    }


def unit(local, kind, scope, sources, texts, visuals=(), protected=()):
    return {
        "local_id": local,
        "kind": kind,
        "scope_ref": scope,
        "source_refs": sources,
        "visual_request_refs": list(visuals),
        "protected_refs": list(protected),
        "representation_preference": "literary" if not visuals else "documentary",
        "intent": "Use the supplied evidence without inventing events.",
        "texts": texts,
    }


@pytest.fixture
def rich():
    kept = frozen(2)
    doc = kept.document
    doc["component_capabilities"] = {
        name: {**asdict(entry), "slot_roles": list(entry.slot_roles)}
        for name, entry in registry.entries().items()
    }
    for topic in ("topic:street", "topic:food"):
        add(kept, "topics", {"ref": topic})
    add(
        kept,
        "memories",
        {
            "ref": "memory:journey",
            "topic_refs": ["topic:food"],
            "original_answer_refs": ["answer:story"],
            "event_asset_ids": [],
            "context_asset_ids": [],
        },
    )
    add(
        kept,
        "available_component_requests",
        {
            "ref": "request:photo",
            "type": "V01",
            "role": "collection",
            "subject_ref": "asset:p0",
            "scope_ref": "asset:p0",
            "source_refs": ["asset:p0"],
            "dependencies": [],
            "payload": {"asset_id": "asset:p0"},
        },
    )
    doc["protected_refs"].append("memory:journey")
    plan = {
        "title": "A small journey",
        "motif": None,
        "voice": "neutral",
        "concept": "Two pieces of material in an editorial order.",
        "units": [
            unit(
                "z_story",
                "episode",
                "topic:street",
                ["memory:journey", "answer:story"],
                [
                    text_spec(
                        "story",
                        "T07",
                        "story",
                        "memory:journey",
                        "unit:z_story",
                        ["answer:story"],
                    )
                ],
                protected=["memory:journey"],
            ),
            unit(
                "a_photo",
                "topic",
                "topic:food",
                ["asset:p0"],
                [text_spec("caption", "T04", "caption", "asset:p0", "unit:a_photo", ["asset:p0"])],
                visuals=["request:photo"],
                protected=["asset:p0"],
            ),
        ],
        "exclusions": [{"ref": "asset:p1", "reason": "Not needed for this plan."}],
    }
    return kept, plan


def validate(kept, output):
    return l5_validation.problems(kept, output)


def assert_problem(kept, output, code, path):
    found = validate(kept, output)
    assert any(p.code == code and p.path == path for p in found), found


def test_ac13_order_cross_topic_and_photoless_episode(rich):
    kept, plan = rich
    before = deepcopy(plan)
    assert validate(kept, plan) == []
    assert plan == before
    assert [row["local_id"] for row in plan["units"]] == ["z_story", "a_photo"]
    assert plan["units"][0]["visual_request_refs"] == []
    assert plan["units"][0]["source_refs"] == ["memory:journey", "answer:story"]
    assert plan["motif"] is None
    assert "factual" in l5_validation.ACCEPTANCE_LIMIT.lower()


def test_sparse_plan_needs_no_motif_or_visual(rich):
    kept, plan = rich
    kept.document["protected_refs"].remove("asset:p0")
    plan["units"] = plan["units"][:1]
    assert validate(kept, plan) == []


@pytest.mark.parametrize("field", ("title", "motif", "voice", "concept", "units", "exclusions"))
def test_schema_requires_every_top_level_field(rich, field):
    kept, plan = rich
    del plan[field]
    expected = loader.schema_problems("l5_plan", plan)
    assert expected
    assert validate(kept, plan) == expected


@pytest.mark.parametrize("field", ("template_id", "page_count", "coordinates", "geometry", "font"))
@pytest.mark.parametrize("level", ("plan", "unit", "text"))
def test_schema_refuses_layout_and_extra_fields(rich, field, level):
    kept, plan = rich
    node = {"plan": plan, "unit": plan["units"][0], "text": plan["units"][0]["texts"][0]}[level]
    node[field] = "not a literary field"
    expected = loader.schema_problems("l5_plan", plan)
    assert expected and validate(kept, plan) == expected


@pytest.mark.parametrize("member,value", (("type", "T11"), ("word_band", "unlimited")))
def test_schema_refuses_unknown_text_type_or_band(rich, member, value):
    kept, plan = rich
    plan["units"][0]["texts"][0][member] = value
    expected = loader.schema_problems("l5_plan", plan)
    assert expected and validate(kept, plan) == expected


@pytest.mark.parametrize("type_", [f"T{i:02}" for i in range(1, 11)])
def test_every_text_type_obeys_pinned_roles(rich, type_):
    kept, plan = rich
    text = plan["units"][1]["texts"][0]
    text["type"] = type_
    for role in kept.document["component_capabilities"][type_]["slot_roles"]:
        text["role"] = role
        assert validate(kept, plan) == []
    text["role"] = "hero"
    assert_problem(kept, plan, "text_role", "$.units[1].texts[0].role")


@pytest.mark.parametrize(
    "member,value,path,code",
    (
        ("source_refs", ["answer:invented"], "$.units[0].source_refs[0]", "unknown_ref"),
        ("source_refs", ["answer:old"], "$.units[0].source_refs[0]", "nonselectable_ref"),
        ("scope_ref", "unit:missing", "$.units[0].scope_ref", "unknown_ref"),
        ("scope_ref", "funnel:other", "$.units[0].scope_ref", "unknown_ref"),
        (
            "visual_request_refs",
            ["request:story"],
            "$.units[0].visual_request_refs[0]",
            "unknown_ref",
        ),
        ("protected_refs", ["component:invented"], "$.units[0].protected_refs[0]", "unknown_ref"),
    ),
)
def test_unit_references_are_pinned_not_live(rich, member, value, path, code):
    kept, plan = rich
    plan["units"][0][member] = value
    assert_problem(kept, plan, code, path)


@pytest.mark.parametrize(
    "member,value,path",
    (
        ("subject_ref", "unit:missing", "$.units[0].texts[0].subject_ref"),
        ("scope_ref", "unit:missing", "$.units[0].texts[0].scope_ref"),
        ("source_refs", ["answer:invented"], "$.units[0].texts[0].source_refs[0]"),
    ),
)
def test_text_references_are_pinned(rich, member, value, path):
    kept, plan = rich
    plan["units"][0]["texts"][0][member] = value
    assert_problem(kept, plan, "unknown_ref", path)


@pytest.mark.parametrize("which", ("unit", "text", "cross_kind"))
def test_local_ids_are_unique_across_the_plan(rich, which):
    kept, plan = rich
    first, second = plan["units"]
    if which == "unit":
        second["local_id"] = first["local_id"]
        path = "$.units[1].local_id"
    else:
        second["texts"][0]["local_id"] = (
            first["texts"][0]["local_id"] if which == "text" else first["local_id"]
        )
        path = "$.units[1].texts[0].local_id"
    assert_problem(kept, plan, "duplicate_local_id", path)


@pytest.mark.parametrize("damage", ("hero", "story", "metadata_only", "answer_in_unit_only"))
def test_protected_material_needs_substantive_use(rich, damage):
    kept, plan = rich
    story, photo = plan["units"]
    if damage == "hero":
        photo["visual_request_refs"].clear()
    elif damage == "story":
        story["texts"].clear()
    elif damage == "metadata_only":
        story["source_refs"] = ["asset:p0"]
        story["texts"].clear()
    else:
        story["texts"][0]["source_refs"] = ["asset:p0"]
    found = validate(kept, plan)
    missing = "asset:p0" if damage == "hero" else "answer:story"
    assert any(p.code == "missing_protected" and missing in p.message for p in found), found


@pytest.mark.parametrize("ident", ("asset:p0", "memory:journey", "answer:story"))
def test_protected_exclusion_refused(rich, ident):
    kept, plan = rich
    plan["exclusions"].append({"ref": ident, "reason": "Omit."})
    assert_problem(kept, plan, "protected_exclusion", "$.exclusions[1].ref")


def test_selected_and_excluded_conflict_even_without_protection(rich):
    kept, plan = rich
    kept.document["protected_refs"].remove("asset:p0")
    plan["units"][1]["protected_refs"].clear()
    plan["exclusions"].append({"ref": "asset:p0", "reason": "Omit."})
    assert_problem(kept, plan, "selected_excluded", "$.exclusions[1].ref")


@pytest.mark.parametrize("character", ("\x00", "\u202e", "\ud800"))
def test_prohibited_unicode_in_nested_text(rich, character):
    kept, plan = rich
    plan["units"][0]["texts"][0]["purpose"] += character
    assert_problem(kept, plan, "unstorable", "$.units[0].texts[0].purpose")


def test_unknown_exclusion_is_not_a_candidate(rich):
    kept, plan = rich
    plan["exclusions"][0]["ref"] = "request:invented"
    assert_problem(kept, plan, "unknown_ref", "$.exclusions[0].ref")


def test_photo_citation_in_story_is_not_hero_coverage(rich):
    kept, plan = rich
    photo = plan["units"][1]
    photo["visual_request_refs"].clear()
    photo["texts"][0].update(type="T07", role="story")
    assert_problem(kept, plan, "missing_protected", "$.units")


def test_protected_answer_needs_more_than_a_title(rich):
    kept, plan = rich
    plan["units"][0]["texts"][0].update(type="T10", role="title")
    found = validate(kept, plan)
    assert any(p.code == "missing_protected" and "answer:story" in p.message for p in found)


def test_visual_request_dependency_cannot_be_excluded(rich):
    kept, plan = rich
    kept.document["protected_refs"].remove("asset:p0")
    photo = plan["units"][1]
    photo["protected_refs"].clear()
    photo["source_refs"] = ["answer:story"]
    photo["texts"].clear()
    plan["exclusions"].append({"ref": "asset:p0", "reason": "Omit."})
    assert_problem(kept, plan, "selected_excluded", "$.exclusions[1].ref")


def test_nonselectable_request_cannot_be_selected(rich):
    kept, plan = rich
    kept.source_index["request:photo"] = {"status": "diagnostic"}
    assert_problem(kept, plan, "nonselectable_ref", "$.units[1].visual_request_refs[0]")


@pytest.mark.django_db(transaction=True)
@runs_the_handler
def test_ac13_real_snapshot_protected_story_and_photo(book):
    trip = book.trip
    memory = book.remember("A short synthetic story about waiting.")
    memory_ref = ref("memory", memory)
    answer_ref = memory.original_answer_refs[0]
    photo = book.uploads[0]
    apply(trip, flag(trip, answer_ref, "protect", True))
    apply(trip, flag(trip, memory_ref, "protect", True))
    apply(trip, flag(trip, photo, "protect", True))
    kept = snapshot.materialize(trip)
    request = next(
        row["ref"]
        for row in kept.document["available_component_requests"]
        if row["type"] == "V01" and row["subject_ref"] == photo
    )
    plan = {
        "title": "Waiting",
        "motif": None,
        "voice": "neutral",
        "concept": "A story and a photograph, without implying they depict the same event.",
        "units": [
            unit(
                "later_id",
                "episode",
                ref("topic", book.topics[1]),
                [memory_ref, answer_ref],
                [text_spec("story", "T07", "story", memory_ref, "unit:later_id", [answer_ref])],
                protected=[memory_ref],
            ),
            unit(
                "earlier_id",
                "topic",
                ref("topic", book.topics[0]),
                [photo],
                [],
                visuals=[request],
                protected=[photo],
            ),
        ],
        "exclusions": [],
    }
    assert set(kept.document["protected_refs"]) == {memory_ref, answer_ref, photo}
    before = deepcopy(plan)
    assert validate(kept, plan) == []
    assert plan == before
    plan["units"][0]["texts"].clear()
    assert any(p.code == "missing_protected" for p in validate(kept, plan))


@pytest.mark.parametrize("ident", ("observation:o1", "topic:unused", "object:o1"))
def test_r1_optional_protection_survives_omission_but_not_exclusion(rich, ident):
    kept, plan = rich
    add(kept, "topics", {"ref": "topic:unused"})
    kept.document["protected_refs"].append(ident)
    original = deepcopy(kept.document)
    assert validate(kept, plan) == []
    assert kept.document == original
    plan["exclusions"].append({"ref": ident, "reason": "Omit."})
    assert_problem(kept, plan, "protected_exclusion", "$.exclusions[1].ref")


def test_payload_only_dependency_cannot_be_excluded(rich):
    kept, plan = rich
    add(
        kept,
        "available_component_requests",
        {
            "ref": "request:illustration",
            "type": "V04",
            "role": "scene",
            "subject_ref": "memory:journey",
            "scope_ref": "memory:journey",
            "source_refs": ["answer:story"],
            "dependencies": [],
            "payload": {"reference_asset_ids": ["asset:p1"]},
        },
    )
    story = plan["units"][0]
    assert validate(kept, plan) == []
    story["visual_request_refs"].append("request:illustration")
    assert_problem(kept, plan, "selected_excluded", "$.exclusions[0].ref")
    plan["exclusions"].clear()
    assert validate(kept, plan) == []


@pytest.mark.parametrize(
    "status,hero,labels", (("answered", "asset:p0", []), ("declined", None, ["Declined"]))
)
def test_wordless_or_declined_answer_is_not_story_coverage(rich, status, hero, labels):
    kept, plan = rich
    add(
        kept,
        "raw_answers",
        {
            "ref": "answer:choice",
            "selectable": True,
            "status": status,
            "scope_ref": "topic:food",
            "original_text": None,
            "option_labels": labels,
            "hero_ref": hero,
        },
    )
    kept.document["protected_refs"].append("answer:choice")
    story = plan["units"][0]
    story["source_refs"].append("answer:choice")
    story["texts"][0]["source_refs"].append("answer:choice")
    found = validate(kept, plan)
    if hero:
        assert any(p.code == "missing_protected" and "answer:choice" in p.message for p in found)
        # The actual selected photograph, not a story citation, satisfies this answer.
        plan["units"][1]["source_refs"].append("answer:choice")
        assert validate(kept, plan) == []
    else:
        # R1: omission of an unrepresentable answer is legal, but offering
        # a declined answer as protected story coverage is still refused.
        assert any(
            p.code == "ineligible_story_source" and "answer:choice" in p.message for p in found
        )
        story["source_refs"].remove("answer:choice")
        story["texts"][0]["source_refs"].remove("answer:choice")
        assert validate(kept, plan) == []


def test_whitespace_only_omission_reason_is_refused(rich):
    kept, plan = rich
    assert validate(kept, plan) == []
    plan["exclusions"][0]["reason"] = " \t\n "
    assert_problem(kept, plan, "empty_reason", "$.exclusions[0].reason")


def test_text_request_cannot_be_selected_as_visual(rich):
    kept, plan = rich
    add(
        kept,
        "available_component_requests",
        {
            "ref": "request:text",
            "type": "T07",
            "role": "story",
            "subject_ref": "memory:journey",
            "scope_ref": "memory:journey",
            "source_refs": ["answer:story"],
            "dependencies": [],
            "payload": {},
        },
    )
    assert validate(kept, plan) == []
    plan["units"][0]["visual_request_refs"].append("request:text")
    assert_problem(kept, plan, "visual_request", "$.units[0].visual_request_refs[0]")


def test_pinned_capabilities_not_live_registry_decide_text_roles(rich):
    kept, plan = rich
    assert validate(kept, plan) == []
    assert registry.allows("T04", "caption")
    kept.document["component_capabilities"]["T04"]["slot_roles"] = ["detail"]
    assert_problem(kept, plan, "text_role", "$.units[1].texts[0].role")
    plan["units"][1]["texts"][0]["role"] = "detail"
    assert not registry.allows("T04", "detail")
    assert validate(kept, plan) == []


@pytest.mark.parametrize("kind", ("request", "answer"))
def test_r1_unrepresentable_protection_allows_omission_not_exclusion(rich, kind):
    kept, plan = rich
    if kind == "request":
        ident = "request:nonvisual"
        add(
            kept,
            "available_component_requests",
            {
                "ref": ident,
                "type": "T07",
                "role": "story",
                "subject_ref": "memory:journey",
                "scope_ref": "memory:journey",
                "source_refs": ["answer:story"],
                "dependencies": [],
                "payload": {},
            },
        )
    else:
        ident = "answer:context"
        add(
            kept,
            "raw_answers",
            {
                "ref": ident,
                "selectable": True,
                "status": "answered",
                "scope_ref": "topic:food",
                "original_text": None,
                "option_labels": ["Context photograph"],
                "hero_ref": None,
                "context_ref": "asset:p0",
            },
        )
    kept.document["protected_refs"].append(ident)
    original = deepcopy(kept.document)
    assert validate(kept, plan) == []
    assert kept.document == original
    plan["exclusions"].append({"ref": ident, "reason": "Omit."})
    assert_problem(kept, plan, "protected_exclusion", "$.exclusions[1].ref")


@pytest.mark.parametrize("ident", ("asset:p0", "answer:story", "memory:journey", "request:photo"))
def test_r1_representable_protection_still_requires_specific_coverage(rich, ident):
    kept, plan = rich
    if ident == "request:photo":
        kept.document["protected_refs"].append(ident)
    assert validate(kept, plan) == []
    if ident in ("asset:p0", "request:photo"):
        plan["units"][1]["visual_request_refs"].clear()
    else:
        plan["units"][0]["texts"].clear()
    assert any(p.code == "missing_protected" and ident in p.message for p in validate(kept, plan))


@pytest.mark.parametrize("source", ("asset:p0", "observation:o0"))
def test_memory_scope_admits_event_photo_but_not_context_photo(rich, source):
    kept, plan = rich
    memory = kept.document["memories"][0]
    memory["event_asset_ids"] = ["asset:p0"]
    memory["context_asset_ids"] = ["asset:p1"]
    story = plan["units"][0]
    story["source_refs"].append(source)
    story["texts"][0]["scope_ref"] = "memory:journey"
    story["texts"][0]["source_refs"].append(source)
    assert validate(kept, plan) == []
    # The same source stays selectable but becomes context-only evidence.
    memory["event_asset_ids"] = ["asset:p1"]
    memory["context_asset_ids"] = ["asset:p0"]
    assert_problem(kept, plan, "scope_mismatch", "$.units[0].texts[0].scope_ref")


def test_memory_coverage_requires_substantive_original_answer(rich):
    kept, plan = rich
    # Keep the original answer as the only textual source of the memory.
    # Neither the memory ID in unit metadata nor the hero elsewhere suffices.
    kept.document["protected_refs"].remove("answer:story")
    assert validate(kept, plan) == []
    answer = kept.document["raw_answers"][1]
    answer.update(original_text=None, option_labels=["Photo choice"], hero_ref="asset:p0")
    found = validate(kept, plan)
    assert any(p.code == "missing_protected" and "memory:journey" in p.message for p in found)
    answer.update(original_text="I waited by the water.", option_labels=[], hero_ref=None)
    assert validate(kept, plan) == []
