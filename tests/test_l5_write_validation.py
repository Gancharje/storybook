"""Deterministic writing acceptance over the pinned plan and snapshot."""

import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from tests.test_l5_plan_evaluation import answer, candidate, corpus, memory, photo_request, topic
from tests.test_l5_plan_validation import add, text_spec, unit
from tests.test_l5_write_prompt import budget as budget
from travelbook.contracts import loader
from travelbook.core.errors import ApiError
from travelbook.editorial import l5_validation, l5_write
from travelbook.editorial import l5_write_validation as writing


def accepted_plan(kept, units):
    document = candidate("Water", "A synthetic trip.", units)
    assert l5_validation.problems(kept, document) == []
    return SimpleNamespace(snapshot=kept, document=document, pk="plan-1", input_hash="e" * 64)


def block(spec, text, sources, *, exact=False, visuals=()):
    return {
        "spec_local_id": spec,
        "text": text,
        "source_refs": list(sources),
        "visual_links": list(visuals),
        "exact_quote": exact,
    }


def output(local, *blocks):
    return {"unit_ref": f"unit:{local}", "blocks": list(blocks)}


@pytest.fixture
def quote_plan():
    kept = corpus(2)
    topic(kept, "topic:water", "Water", ["asset:p0"])
    topic(kept, "topic:street", "Street", ["asset:p1"])
    answer(kept, "answer:water", "topic:water", "I said: the water  was still. Then I left.")
    answer(kept, "answer:other", "topic:water", "I said: the bank was empty.")
    answer(kept, "answer:street", "topic:street", "The water was still.")
    answer(kept, "answer:declined", "topic:water", "A declined phrase.")
    kept.document["raw_answers"][-1]["status"] = "skipped"
    photo_request(kept, "request:water", "asset:p0")
    photo_request(kept, "request:street", "asset:p1")
    specs = [
        text_spec(
            "quote",
            "T06",
            "quote",
            "topic:water",
            "topic:water",
            ["answer:water", "answer:other", "answer:declined"],
        ),
        text_spec(
            "caption",
            "T04",
            "caption",
            "asset:p1",
            "topic:street",
            ["observation:o1"],
        ),
    ]
    row = unit(
        "water",
        "topic",
        "topic:water",
        [
            "answer:water",
            "answer:other",
            "answer:declined",
            "asset:p0",
            "observation:o1",
            "asset:p1",
        ],
        specs,
        visuals=["request:water"],
    )
    plan = accepted_plan(kept, [row])
    written = output(
        "water",
        block("quote", "the water  was still.", ["answer:water"], exact=True),
        block("caption", "Water.", ["observation:o1"], visuals=["request:water"]),
    )
    return plan, written


def codes(plan, written):
    return {p.code for p in writing.problems(plan, "unit:water", written)}


def test_schema_gate_precedes_snapshot_or_spec_access():
    invalid = {"blocks": "bad"}
    assert writing.problems(None, "unit:water", invalid) == loader.schema_problems(
        "l5_write", invalid
    )


def test_quote_is_contiguous_and_metadata_comes_from_spec(quote_plan):
    plan, written = quote_plan
    before = deepcopy(written)
    result = writing.validate(plan, "unit:water", written)
    assert result.problems == ()
    assert written == before
    record = result.acceptance_record()
    assert record["structural_status"] == "accepted"
    assert record["acceptance_limit"] == writing.ACCEPTANCE_LIMIT
    assert "literary quality" in record["acceptance_limit"]
    quote = record["blocks"][0]
    assert quote["text"] == "the water  was still."
    assert quote["type"] == "T06"
    assert quote["role"] == "quote"
    assert quote["scope_ref"] == quote["subject_ref"] == "topic:water"
    assert quote["source_refs"] == ["answer:water"]


@pytest.mark.parametrize(
    "text,sources",
    [
        ("the water was still.", ["answer:water"]),
        ("The water  was still.", ["answer:water"]),
        ("the water  was still. I said", ["answer:water", "answer:other"]),
        ("the bank was empty.", ["answer:water"]),
        ("A declined phrase.", ["answer:declined"]),
        ("the water  was still. Then", ["answer:other"]),
    ],
)
def test_verbatim_negative_cases(quote_plan, text, sources):
    plan, written = quote_plan
    written["blocks"][0].update(text=text, source_refs=sources)
    assert "invented_quote" in codes(plan, written)


@pytest.mark.parametrize("kind,role", [("T06", "quote"), ("T08", "speech"), ("T07", "story")])
def test_quote_flag_required_and_all_marked_quotes_checked(quote_plan, kind, role):
    plan, written = quote_plan
    spec = plan.document["units"][0]["texts"][0]
    spec.update(type=kind, role=role)
    assert l5_validation.problems(plan.snapshot, plan.document) == []
    written["blocks"][0]["exact_quote"] = False
    assert ("quote_required" in codes(plan, written)) == (kind != "T07")
    written["blocks"][0].update(exact_quote=True, text="Invented words.")
    assert "invented_quote" in codes(plan, written)


def test_quote_scope_is_not_enlarged_by_editorial_container(quote_plan):
    plan, written = quote_plan
    row = plan.document["units"][0]
    row["source_refs"].append("answer:street")
    spec = row["texts"][0]
    spec["scope_ref"] = "unit:water"
    spec["subject_ref"] = "request:water"
    spec["source_refs"].append("answer:street")
    # The pinned request has an asset scope. Only the water original is anchored there.
    plan.snapshot.document["raw_answers"][0]["scope_ref"] = "asset:p0"
    assert l5_validation.problems(plan.snapshot, plan.document) == []
    assert codes(plan, written) == set()
    written["blocks"][0].update(text="The water was still.", source_refs=["answer:street"])
    assert "scope_mismatch" in codes(plan, written)


@pytest.mark.parametrize(
    "damage,code",
    [
        ("missing", "missing_spec"),
        ("duplicate", "duplicate_spec"),
        ("unknown", "unknown_spec"),
        ("wrong_unit", "unit_ref"),
        ("unknown_source", "unknown_ref"),
        ("unplanned_source", "source_not_allowed"),
        ("wrong_visual", "visual_not_allowed"),
        ("unknown_visual", "unknown_ref"),
        ("blank", "blank_text"),
        ("unicode", "unstorable"),
        ("duplicate_source", "duplicate"),
    ],
)
def test_structural_refusals(quote_plan, damage, code):
    plan, written = quote_plan
    quote = written["blocks"][0]
    if damage == "missing":
        written["blocks"].pop()
    elif damage == "duplicate":
        written["blocks"].append(deepcopy(quote))
    elif damage == "unknown":
        quote["spec_local_id"] = "invented"
    elif damage == "wrong_unit":
        written["unit_ref"] = "unit:another"
    elif damage == "unknown_source":
        quote["source_refs"] = ["answer:missing"]
    elif damage == "unplanned_source":
        quote["source_refs"] = ["answer:street"]
    elif damage == "wrong_visual":
        written["blocks"][1]["visual_links"] = ["request:street"]
    elif damage == "unknown_visual":
        quote["visual_links"] = ["component:invented"]
    elif damage == "blank":
        quote["text"] = " \t\n"
    elif damage == "unicode":
        quote["text"] = "the\u202ewater"
    else:
        quote["source_refs"].append("answer:water")
    assert code in codes(plan, written)


def test_diagnostic_source_is_not_selectable(quote_plan):
    plan, written = quote_plan
    kept = plan.snapshot
    ref = "answer:hidden"
    kept.source_index[ref] = {"status": "diagnostic"}
    kept.document["corpus_content_hashes"][ref] = "f" * 64
    kept.document["excluded_refs"].append(ref)
    kept.diagnostics.append({"ref": ref, "severity": "info", "code": "excluded"})
    written["blocks"][0]["source_refs"] = [ref]
    assert "nonselectable_ref" in codes(plan, written)


def protected_plan():
    kept = corpus(1)
    topic(kept, "topic:water", "Water", ["asset:p0"])
    answer(kept, "answer:hero", "topic:water", None, hero="asset:p0")
    answer(kept, "answer:story", "topic:water", "I waited under an awning.")
    answer(kept, "answer:optional", "topic:water", "I noticed a stone.")
    memory(kept, "memory:story", "topic:water", "answer:story", "Waiting.")
    photo_request(kept, "request:hero", "asset:p0")
    kept.document["protected_refs"] = [
        "asset:p0",
        "answer:hero",
        "answer:story",
        "memory:story",
    ]
    sources = ["memory:story", "answer:story", "answer:optional"]
    story = unit(
        "z_story",
        "episode",
        "memory:story",
        sources,
        [text_spec("story", "T07", "story", "memory:story", "unit:z_story", sources)],
    )
    hero = unit(
        "a_hero",
        "topic",
        "topic:water",
        ["asset:p0", "answer:hero"],
        [],
        visuals=["request:hero"],
    )
    return accepted_plan(kept, [story, hero])


def test_actual_subset_cannot_drop_protected_original():
    plan = protected_plan()
    good = output("z_story", block("story", "I waited.", ["answer:story"]))
    bad = output("z_story", block("story", "A stone.", ["answer:optional"]))
    assert writing.problems(plan, "unit:z_story", good) == []
    missing = writing.problems(plan, "unit:z_story", bad)
    assert {p.code for p in missing} == {"missing_protected"}
    assert any("answer:story" in p.message for p in missing)
    assert any("memory:story" in p.message for p in missing)
    assert l5_validation.problems(plan.snapshot, plan.document) == []


def test_manuscript_keeps_plan_order_and_empty_hero():
    plan = protected_plan()
    story = output("z_story", block("story", "I waited.", ["answer:story"]))
    empty = output("a_hero")
    result = writing.validate_manuscript(plan, [story, empty])
    assert result.problems == ()
    record = result.acceptance_record()
    assert record["acceptance_limit"] == writing.ACCEPTANCE_LIMIT
    assert [row["unit_ref"] for row in record["units"]] == ["unit:z_story", "unit:a_hero"]
    assert record["units"][1]["blocks"] == []
    assert writing.validate_manuscript(plan, [empty, story]).problems
    assert writing.validate_manuscript(plan, [story]).problems


def test_band_findings_are_advisory_and_recorded_without_truncation(quote_plan):
    plan, written = quote_plan
    text = "one two three four five"
    written["blocks"][1]["text"] = text
    bounds = {"short": (1, 4)}
    result = writing.validate(plan, "unit:water", written, band_ranges=bounds)
    assert result.problems == ()
    record = result.acceptance_record()
    assert record["blocks"][1]["text"] == text
    assert record["findings"][0]["code"] == "word_band"
    assert record["findings"][0]["words"] == 5
    assert writing.problems(plan, "unit:water", written, band_ranges=bounds) == []
    unmeasured = writing.validate(plan, "unit:water", written)
    assert unmeasured.problems == ()
    assert unmeasured.acceptance_record()["findings"][0]["code"] == "word_band_unmeasured"


def test_manuscript_rechecks_shared_protected_coverage():
    plan = protected_plan()
    other = deepcopy(plan.document["units"][0])
    other["local_id"] = "other"
    other["texts"][0]["local_id"] = "other_story"
    other["texts"][0]["scope_ref"] = "unit:other"
    plan.document["units"].insert(1, other)
    assert l5_validation.problems(plan.snapshot, plan.document) == []
    a = output("z_story", block("story", "A stone.", ["answer:optional"]))
    b = output("other", block("other_story", "A stone.", ["answer:optional"]))
    assert writing.problems(plan, "unit:z_story", a) == []
    assert writing.problems(plan, "unit:other", b) == []
    result = writing.validate_manuscript(plan, [a, b, output("a_hero")])
    assert {problem.code for problem in result.problems} == {"missing_protected"}
    b["blocks"][0].update(text="I waited.", source_refs=["answer:story"])
    assert writing.validate_manuscript(plan, [a, b, output("a_hero")]).problems == ()


@pytest.mark.parametrize("route", ["memory", "claim"])
def test_authorized_indirect_originals(quote_plan, budget, route):
    plan, written = quote_plan
    kept = plan.snapshot
    ident = f"{route}:water"
    if route == "memory":
        memory(kept, ident, "topic:water", "answer:water", "Still water.")
    else:
        add(
            kept,
            "claims",
            {
                "ref": ident,
                "scope_ref": "topic:water",
                "subject_ref": "topic:water",
                "source_refs": ["answer:water"],
            },
        )
    spec = plan.document["units"][0]["texts"][0]
    spec["source_refs"] = [ident]
    plan.document["units"][0]["source_refs"].append(ident)
    assert l5_validation.problems(kept, plan.document) == []
    written["blocks"][0]["source_refs"] = [ident]
    prepared = l5_write.preflight(plan, budget=budget)
    assert "answer:water" in json.loads(prepared[0].prompt.user)["manifest"]["unit_sources"]
    result = writing.validate(plan, "unit:water", written)
    assert result.problems == ()
    assert result.acceptance_record()["blocks"][0]["source_refs"] == [ident]
    bad = deepcopy(written)
    bad["blocks"][0]["text"] = "the bank was empty."
    assert "invented_quote" in codes(plan, bad)
    bad["blocks"][0].update(text="the water  was still.", source_refs=["answer:water"])
    assert "source_not_allowed" in codes(plan, bad)
    # The chain may reach a different topic; it does not authorize quoting
    # that topic as if its words belonged to water.
    row = kept.document["memories" if route == "memory" else "claims"][-1]
    field = "original_answer_refs" if route == "memory" else "source_refs"
    row[field] = ["answer:street"]
    bad["blocks"][0].update(text="The water was still.", source_refs=[ident])
    assert "scope_mismatch" in codes(plan, bad)
    with pytest.raises(ApiError) as caught:
        l5_write.preflight(plan, budget=budget)
    assert caught.value.code == "quote_unavailable"


@pytest.mark.parametrize("route", ["memory", "claim"])
@pytest.mark.parametrize("original", ["answer:declined", None])
def test_impossible_quote_blocks_whole_preflight(quote_plan, budget, route, original):
    plan, _ = quote_plan
    kept = plan.snapshot
    ident = f"{route}:empty"
    row = {
        "ref": ident,
        "scope_ref": "topic:water",
        "subject_ref": "topic:water",
        "topic_refs": ["topic:water"],
        "original_answer_refs": [original] if original else [],
        "source_refs": [original] if original else [],
    }
    add(kept, "memories" if route == "memory" else "claims", row)
    quote = plan.document["units"][0]
    quote["texts"][0]["source_refs"] = [ident]
    quote["source_refs"].append(ident)
    first = unit(
        "first",
        "topic",
        "topic:street",
        ["observation:o1"],
        [text_spec("first_text", "T04", "caption", "asset:p1", "topic:street", ["observation:o1"])],
    )
    plan.document["units"].insert(0, first)
    assert l5_validation.problems(kept, plan.document) == []
    admitted = []
    with pytest.raises(ApiError) as caught:
        for item in l5_write.preflight(plan, budget=budget):
            if item.payment_ready:
                admitted.append(item.unit_ref)
    assert caught.value.code == "quote_unavailable"
    assert caught.value.details["unit_ref"] == "unit:water"
    assert caught.value.details["spec_local_id"] == "quote"
    assert admitted == []


def test_option_labels_are_not_authored_speech(quote_plan, budget):
    plan, written = quote_plan
    row = plan.snapshot.document["raw_answers"][0]
    row["original_text"] = None
    row["option_labels"] = ["the water  was still."]
    assert "invented_quote" in codes(plan, written)
    spec = plan.document["units"][0]["texts"][0]
    spec["source_refs"] = ["answer:water"]
    with pytest.raises(ApiError) as caught:
        l5_write.preflight(plan, budget=budget)
    assert caught.value.code == "quote_unavailable"
    row["original_text"] = "I said: the water  was still."
    row["option_labels"] = ["A displayed label."]
    assert codes(plan, written) == set()
    written["blocks"][0]["text"] = "A displayed label."
    assert "invented_quote" in codes(plan, written)


def test_quote_never_normalizes_or_uses_corrected_text(quote_plan):
    plan, written = quote_plan
    row = plan.snapshot.document["raw_answers"][0]
    row.update(original_text="Cafe\u0301", corrected_text="Coffee")
    written["blocks"][0]["text"] = "Cafe\u0301"
    assert codes(plan, written) == set()
    for text in ("Caf\u00e9", "Coffee"):
        written["blocks"][0]["text"] = text
        assert "invented_quote" in codes(plan, written)


def test_reversed_blocks_canonical_without_mutation(quote_plan):
    plan, written = quote_plan
    written["blocks"].reverse()
    before = deepcopy(written)
    record = writing.validate(plan, "unit:water", written).acceptance_record()
    assert [row["spec_local_id"] for row in record["blocks"]] == ["quote", "caption"]
    assert written == before


def test_band_pin_in_request_and_reused_for_acceptance(quote_plan, budget):
    plan, written = quote_plan
    ranges = {"short": (1, 4)}
    prepared = l5_write.preflight(plan, budget=budget, band_ranges=ranges)[0]
    pin = json.loads(prepared.prompt.user)["request_identity"]["band_pin"]
    assert pin == prepared.band_pin.as_json()
    assert pin["capacity_version"] == plan.snapshot.document["text_capacity_version"]
    assert pin["ranges"] == {"short": [1, 4]}
    ranges["short"] = (1, 100)
    fresh = l5_write.preflight(plan, budget=budget, band_ranges=ranges)[0]
    assert fresh.prompt != prepared.prompt
    assert fresh.band_pin.version != prepared.band_pin.version
    recovered = writing.BandPin.from_json(pin)
    assert recovered == prepared.band_pin
    written["blocks"][1]["text"] = "one two three four five"
    record = writing.validate(plan, "unit:water", written, band_pin=recovered).acceptance_record()
    assert record["band_pin"] == pin
    assert record["findings"][0]["words"] == 5
    manuscript = writing.validate_manuscript(plan, [written], band_pin=recovered)
    assert manuscript.acceptance_record()["band_pin"] == pin
    assert manuscript.acceptance_record()["units"][0] == record
    tampered = deepcopy(pin)
    tampered["ranges"]["short"][1] = 100
    with pytest.raises(ValueError):
        writing.BandPin.from_json(tampered)
    plan.snapshot.document["text_capacity_version"] = "another"
    with pytest.raises(ApiError):
        l5_write.preflight(plan, budget=budget, band_pin=recovered)


def test_multihop_claim_memory_original(quote_plan, budget):
    plan, written = quote_plan
    kept = plan.snapshot
    memory(kept, "memory:water", "topic:water", "answer:water", "Still water.")
    add(
        kept,
        "claims",
        {
            "ref": "claim:water",
            "scope_ref": "topic:water",
            "subject_ref": "topic:water",
            "source_refs": ["memory:water"],
        },
    )
    row = plan.document["units"][0]
    row["source_refs"].append("claim:water")
    row["texts"][0]["source_refs"] = ["claim:water"]
    written["blocks"][0]["source_refs"] = ["claim:water"]
    assert l5_validation.problems(kept, plan.document) == []
    prepared = l5_write.preflight(plan, budget=budget)
    sources = json.loads(prepared[0].prompt.user)["manifest"]["unit_sources"]
    assert {"claim:water", "memory:water", "answer:water"} <= set(sources)
    assert codes(plan, written) == set()
    written["blocks"][0]["text"] = "the bank was empty."
    assert "invented_quote" in codes(plan, written)
