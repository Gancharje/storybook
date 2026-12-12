"""Offline L5-plan case replay: PE-13/14 dev, PE-15 holdout.

All inputs and candidate outputs here are synthetic, authored fixtures.
These cases exercise schema, source eligibility and structural coverage;
they are not generated answers, measured literary quality or live results.
The holdout case is a regression fixture, not a prompt-tuning example.
"""

from copy import deepcopy
from dataclasses import asdict

import pytest

from tests.test_l5_plan_prompt import frozen
from tests.test_l5_plan_validation import add, assert_problem, text_spec, unit, validate
from travelbook.catalog import registry
from travelbook.editorial.l5_plan import context_of


def corpus(count):
    """Start from the snapshot-v2 shape, without the other tests' answer fixture."""
    kept = frozen(count)
    doc = kept.document
    for row in doc["raw_answers"]:
        del kept.source_index[row["ref"]]
        del doc["corpus_content_hashes"][row["ref"]]
    for key in ("raw_answers", "protected_refs", "excluded_refs"):
        doc[key] = []
    for key in ("evidence_content_hashes", "evidence_targets", "topic_link_hashes"):
        doc[key] = {}
    kept.diagnostics = []
    doc["language"] = "en"
    doc["component_capabilities"] = {
        name: {**asdict(entry), "slot_roles": list(entry.slot_roles)}
        for name, entry in registry.entries().items()
    }
    doc["component_registry_version"] = registry.digest()
    return kept


def topic(kept, ident, title, assets):
    add(
        kept,
        "topics",
        {
            "ref": ident,
            "title": title,
            "asset_refs": assets,
            "object_refs": [],
            "memberships": [{"asset_ref": asset, "object_ref": ""} for asset in assets],
        },
    )


def answer(kept, ident, scope, words, hero=None):
    add(
        kept,
        "raw_answers",
        {
            "ref": ident,
            "selectable": True,
            "status": "answered",
            "scope_ref": scope,
            "topic_ref": scope,
            "memory_ref": None,
            "original_text": words,
            "option_labels": [],
            "hero_ref": hero,
            "context_ref": None,
        },
    )


def memory(kept, ident, scope, original, summary, claims=()):
    add(
        kept,
        "memories",
        {
            "ref": ident,
            "summary": summary,
            "topic_refs": [scope],
            "original_answer_refs": [original],
            "claim_refs": list(claims),
            "event_asset_ids": [],
            "context_asset_ids": [],
            "priority": "normal",
        },
    )


def photo_request(kept, ident, asset):
    add(
        kept,
        "available_component_requests",
        {
            "ref": ident,
            "type": "V01",
            "role": "collection",
            "subject_ref": asset,
            "scope_ref": asset,
            "source_refs": [asset],
            "dependencies": [],
            "payload": {"asset_id": asset},
        },
    )


def candidate(title, concept, units, exclusions=()):
    return {
        "title": title,
        "motif": None,
        "voice": "neutral",
        "concept": concept,
        "units": units,
        "exclusions": list(exclusions),
    }


def accepted(kept, output):
    before = deepcopy(output)
    original = deepcopy(kept.document)
    assert validate(kept, output) == []
    assert output == before
    assert kept.document == original


@pytest.fixture
def pe13_dev():
    kept = corpus(2)
    topic(kept, "topic:water", "Water", ["asset:p0"])
    topic(kept, "topic:street", "Street", ["asset:p1"])
    answer(kept, "answer:hero", "topic:water", None, hero="asset:p0")
    answer(kept, "answer:waiting", "topic:street", "I waited under an awning.")
    memory(kept, "memory:waiting", "topic:street", "answer:waiting", "Waiting under an awning.")
    photo_request(kept, "request:hero", "asset:p0")
    kept.document["protected_refs"] = [
        "asset:p0",
        "answer:hero",
        "answer:waiting",
        "memory:waiting",
    ]
    story = unit(
        "z_waiting",
        "episode",
        "memory:waiting",
        ["memory:waiting", "answer:waiting"],
        [
            text_spec(
                "waiting",
                "T07",
                "story",
                "memory:waiting",
                "unit:z_waiting",
                ["answer:waiting"],
            )
        ],
        protected=["memory:waiting"],
    )
    story["intent"] = "Develop the remembered wait without assigning it to a photograph."
    hero = unit(
        "a_water",
        "topic",
        "topic:water",
        ["asset:p0", "answer:hero"],
        [],
        visuals=["request:hero"],
        protected=["asset:p0"],
    )
    hero["intent"] = "Let the selected photograph stand on its own."
    return kept, candidate(
        "Water and shelter",
        "Two thematic pieces, without asserting a sequence of events.",
        [story, hero],
        [{"ref": "asset:p1", "reason": "The remembered episode needs no illustration."}],
    )


def test_pe13_dev_two_themes_protected_hero_and_photoless_story(pe13_dev):
    kept, output = pe13_dev
    assert len(kept.document["topics"]) == 2
    assert kept.document["memories"][0]["event_asset_ids"] == []
    assert kept.document["memories"][0]["context_asset_ids"] == []
    assert kept.document["raw_answers"][0]["hero_ref"] == "asset:p0"
    assert output["units"][0]["visual_request_refs"] == []
    assert output["units"][1]["visual_request_refs"] == ["request:hero"]
    accepted(kept, output)
    assert [row["local_id"] for row in output["units"]] == ["z_waiting", "a_water"]
    assert output["motif"] is None


@pytest.mark.parametrize(
    "ident,section,field",
    (
        ("asset:p0", 1, "visual_request_refs"),
        ("answer:hero", 1, "hero_answer"),
        ("answer:waiting", 0, "texts"),
        ("memory:waiting", 0, "texts"),
    ),
)
def test_pe13_dev_each_protection_is_enforced(pe13_dev, ident, section, field):
    kept, output = pe13_dev
    accepted(kept, output)
    row = output["units"][section]
    if field == "hero_answer":
        row["source_refs"].remove(ident)
    else:
        row[field].clear()
    problems = validate(kept, output)
    assert any(p.code == "missing_protected" and ident in p.message for p in problems)


def test_pe13_dev_template_id_is_not_part_of_the_plan(pe13_dev):
    kept, output = pe13_dev
    accepted(kept, output)
    output["units"][1]["template_id"] = "invented-template"
    assert_problem(kept, output, "unknown_field", "$.units[1].template_id")


@pytest.fixture
def pe14_dev():
    kept = corpus(1)
    topic(kept, "topic:water", "Water", ["asset:p0"])
    answer(kept, "answer:brief", "topic:water", "I noticed the water.")
    photo_request(kept, "request:photo", "asset:p0")
    omitted = "request:illustration"
    kept.source_index[omitted] = {"status": "diagnostic"}
    kept.document["corpus_content_hashes"][omitted] = "f" * 64
    kept.document["excluded_refs"] = [omitted]
    kept.diagnostics.append({"ref": omitted, "severity": "info", "code": "excluded"})
    quiet = unit(
        "quiet",
        "topic",
        "topic:water",
        ["asset:p0", "observation:o0", "answer:brief"],
        [
            text_spec(
                "caption",
                "T04",
                "caption",
                "asset:p0",
                "unit:quiet",
                ["observation:o0"],
                band="micro",
            ),
            text_spec(
                "intro",
                "T02",
                "intro",
                "topic:water",
                "unit:quiet",
                ["answer:brief"],
                band="short",
            ),
        ],
        visuals=["request:photo"],
    )
    quiet["intent"] = "A restrained observation without an invented episode."
    return kept, candidate(
        "Water",
        "A quiet notebook of what was noticed.",
        [quiet],
        [{"ref": omitted, "reason": "The owner excluded this visual candidate."}],
    )


def test_pe14_dev_sparse_quiet_plan_with_capacity_and_omission(pe14_dev):
    kept, output = pe14_dev
    context = context_of(kept)
    assert len(context["raw_answers"]) == 1
    assert context["memories"] == context["claims"] == []
    assert context["manifest"]["sources"]["request:illustration"] == "diagnostic"
    assert context["excluded_refs"] == ["request:illustration"]
    assert [row["ref"] for row in context["available_component_requests"]] == ["request:photo"]
    assert context["text_capacity_bands"] == ["micro", "short", "medium", "long"]
    assert [row["word_band"] for row in output["units"][0]["texts"]] == ["micro", "short"]
    assert output["exclusions"][0]["reason"]
    accepted(kept, output)


@pytest.mark.parametrize("damage", ("excluded", "fabricated", "reason", "band", "source"))
def test_pe14_dev_refuses_invalid_candidate_or_capacity(pe14_dev, damage):
    kept, output = pe14_dev
    accepted(kept, output)
    row = output["units"][0]
    if damage in ("excluded", "fabricated"):
        ident = "request:illustration" if damage == "excluded" else "request:invented"
        row["visual_request_refs"].append(ident)
        code = "nonselectable_ref" if damage == "excluded" else "unknown_ref"
        path = "$.units[0].visual_request_refs[1]"
    elif damage == "reason":
        del output["exclusions"][0]["reason"]
        code, path = "missing_field", "$.exclusions[0]"
    elif damage == "band":
        row["texts"][0]["word_band"] = "unbounded"
        code, path = "value", "$.units[0].texts[0].word_band"
    else:
        row["texts"][0]["source_refs"] = ["answer:invented"]
        code, path = "unknown_ref", "$.units[0].texts[0].source_refs[0]"
    assert_problem(kept, output, code, path)


def test_pe14_dev_band_must_also_exist_in_pinned_input(pe14_dev):
    kept, output = pe14_dev
    accepted(kept, output)
    # This value is legal in the frozen schema but absent from this input.
    kept.document["text_capacity_bands"].remove("short")
    assert_problem(kept, output, "word_band", "$.units[0].texts[1].word_band")


@pytest.fixture
def pe15_holdout():
    kept = corpus(2)
    topic(kept, "topic:street", "Street", ["asset:p0"])
    topic(kept, "topic:water", "Water", ["asset:p1"])
    words = "I remember a bell, but it might have been morning or evening."
    answer(kept, "answer:bell", "topic:street", words)
    claims = ["claim:morning", "claim:evening"]
    memory(
        kept,
        "memory:bell",
        "topic:street",
        "answer:bell",
        "A bell, with the time uncertain.",
        claims,
    )
    for ident, value in zip(claims, ("morning", "evening"), strict=True):
        add(
            kept,
            "claims",
            {
                "ref": ident,
                "subject_ref": "memory:bell",
                "scope_ref": "topic:street",
                "predicate": "time_of_day",
                "value": value,
                "status": "uncertain",
                "source_refs": ["answer:bell"],
                "excerpt": value,
            },
        )
    episode = unit(
        "bell",
        "episode",
        "topic:water",
        ["memory:bell", "answer:bell", *claims],
        [
            text_spec(
                "uncertain_bell",
                "T07",
                "story",
                "memory:bell",
                "topic:street",
                ["answer:bell", *claims],
            )
        ],
    )
    episode["intent"] = "Recall the bell without deciding which time of day it was."
    return kept, candidate("A bell", "A remembered sound, not a reconstructed event.", [episode])


def test_pe15_holdout_cross_topic_sources_keep_contradiction_and_uncertainty(pe15_holdout):
    kept, output = pe15_holdout
    context = context_of(kept)
    assert context["claims"] == kept.document["claims"]
    assert {row["value"] for row in context["claims"]} == {"morning", "evening"}
    assert {row["status"] for row in context["claims"]} == {"uncertain"}
    assert {row["scope_ref"] for row in context["claims"]} == {"topic:street"}
    assert all(row["source_refs"] == ["answer:bell"] for row in context["claims"])
    assert context["memories"][0]["topic_refs"] == ["topic:street"]
    assert context["memories"][0]["event_asset_ids"] == []
    episode = output["units"][0]
    assert episode["scope_ref"] == "topic:water"
    assert episode["texts"][0]["scope_ref"] == "topic:street"
    assert episode["visual_request_refs"] == []
    accepted(kept, output)


@pytest.mark.parametrize("damage", ("scope", "claim", "answer"))
def test_pe15_holdout_rejects_fabricated_scope_or_source(pe15_holdout, damage):
    kept, output = pe15_holdout
    accepted(kept, output)
    text = output["units"][0]["texts"][0]
    if damage == "scope":
        text["scope_ref"] = "topic:invented"
        path = "$.units[0].texts[0].scope_ref"
    else:
        offset = 1 if damage == "claim" else 0
        text["source_refs"][offset] = f"{damage}:invented"
        path = f"$.units[0].texts[0].source_refs[{offset}]"
    assert_problem(kept, output, "unknown_ref", path)


def test_pe15_holdout_existing_but_unrelated_text_scope_is_refused(pe15_holdout):
    kept, output = pe15_holdout
    accepted(kept, output)
    text = output["units"][0]["texts"][0]
    text["scope_ref"] = "topic:water"
    assert_problem(kept, output, "scope_mismatch", "$.units[0].texts[0].scope_ref")
    # Explicit memory scope is also related to the cited original and claims.
    text["scope_ref"] = "memory:bell"
    accepted(kept, output)


def test_pe15_holdout_local_scope_must_cover_the_text_sources(pe15_holdout):
    kept, output = pe15_holdout
    accepted(kept, output)
    output["units"].append(unit("other", "topic", "topic:water", ["asset:p1"], []))
    text = output["units"][0]["texts"][0]
    text["scope_ref"] = "unit:other"
    assert_problem(kept, output, "scope_mismatch", "$.units[0].texts[0].scope_ref")
    text["scope_ref"] = "unit:bell"
    accepted(kept, output)
