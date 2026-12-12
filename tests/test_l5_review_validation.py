"""Review validation over authored drafts, not persisted invalid manuscripts."""

from copy import deepcopy

import pytest

from tests.test_l5_plan_evaluation import memory
from tests.test_l5_plan_prompt import HIDDEN
from tests.test_l5_plan_validation import add
from tests.test_l5_write_validation import block, output, protected_plan
from tests.test_l5_write_validation import quote_plan as quote_plan
from travelbook.contracts import loader
from travelbook.core.errors import ApiError
from travelbook.editorial import l5_review_validation as review
from travelbook.editorial import l5_validation
from travelbook.editorial import l5_write_validation as writing


def issue(code, *, unit="unit:water", spec="quote", sources=(), severity="minor"):
    return {
        "unit_ref": unit,
        "text_spec_local_id": spec,
        "code": code,
        "severity": severity,
        "source_refs": list(sources),
        "explanation": "The identified passage needs review.",
        "suggestion": "Use only the supported original evidence.",
    }


def response(*issues):
    return {"issues": list(issues), "summary": "Synthetic review findings."}


def test_review_schema_gate_precedes_input_access():
    bad = {"issues": [{"unit_ref": "unit:water"}], "summary": "Bad"}
    result = review.validate(None, None, bad)
    assert list(result.problems) == loader.schema_problems("l5_review", bad)
    with pytest.raises(ApiError) as caught:
        result.acceptance_record()
    assert caught.value.code == "invalid_contract"


@pytest.mark.parametrize(
    ("field", "value", "code"),
    [
        ("unit_ref", "unit:absent", "unknown_unit"),
        ("text_spec_local_id", "absent", "unknown_spec"),
        ("text_spec_local_id", "quote\n", "unknown_spec"),
        ("source_refs", ["answer:invented"], "unknown_ref"),
        ("source_refs", ["answer:water", "answer:water"], "duplicate"),
        ("explanation", "   ", "blank_text"),
        ("suggestion", "   ", "blank_text"),
        ("suggestion", "bad\u0000text", "unstorable"),
    ],
)
def test_review_refuses_malformed_issue_or_false_citation(quote_plan, field, value, code):
    plan, written = quote_plan
    finding = issue("unsupported_fact")
    finding[field] = value
    bad = response(finding)
    result = review.validate(plan, [written], bad)
    assert any(p.code == code for p in result.problems), result.problems
    assert result.record is None


def test_review_rejects_diagnostic_source_and_wrong_unit_spec(quote_plan):
    plan, written = quote_plan
    # The fixture has a diagnostic-only answer in the frozen source manifest.
    kept = plan.snapshot
    add(
        kept,
        "raw_answers",
        {
            "ref": "answer:hidden",
            "status": "answered",
            "selectable": False,
            "original_text": HIDDEN,
        },
    )
    kept.source_index["answer:hidden"] = {"status": "diagnostic"}
    kept.document["excluded_refs"].append("answer:hidden")
    kept.diagnostics.append({"ref": "answer:hidden", "severity": "info", "code": "excluded"})
    bad = response(issue("scope_error", sources=["answer:hidden"]))
    assert any(p.code == "nonselectable_ref" for p in review.problems(plan, [written], bad))

    plan = protected_plan()
    units = [output("z_story", block("story", "I waited.", ["answer:story"])), output("a_hero")]
    bad = response(issue("scope_error", unit="unit:a_hero", spec="story"))
    assert any(p.code == "unknown_spec" for p in review.problems(plan, units, bad))


def test_review_nullable_location_and_missing_evidence_are_valid(quote_plan):
    plan, written = quote_plan
    finding = issue("unsupported_fact", spec=None)
    reviewed = response(finding)
    before = deepcopy(reviewed)
    accepted = review.validate(plan, [written], reviewed).acceptance_record()
    assert accepted["blocked"] is True
    assert accepted["issues"][0] == {
        **finding,
        "effective_severity": "critical",
        "blocking": True,
    }
    assert reviewed == before


@pytest.mark.parametrize(
    "code",
    ["unsupported_fact", "invented_quote", "scope_error", "contradiction", "missing_protected"],
)
@pytest.mark.parametrize("severity", ["minor", "major", "critical"])
def test_factual_codes_block_at_any_reported_severity(code, severity):
    plan = protected_plan()
    written = [output("z_story", block("story", "I waited.", ["answer:story"])), output("a_hero")]
    finding = issue(
        code, unit="unit:z_story", spec=None, sources=["answer:story"], severity=severity
    )
    record = review.validate(plan, written, response(finding)).acceptance_record()
    assert record["blocked"] is True
    assert record["issues"][0]["severity"] == severity
    assert record["issues"][0]["effective_severity"] == "critical"
    assert record["issues"][0]["blocking"] is True


@pytest.mark.parametrize("code", ["voice", "repetition", "generic_filler", "visual_duplication"])
def test_editorial_issues_are_advisory_unless_reported_critical(quote_plan, code):
    plan, written = quote_plan
    for severity in ("minor", "major", "critical"):
        finding = issue(code, spec=None, severity=severity)
        record = review.validate(plan, [written], response(finding)).acceptance_record()
        assert record["issues"][0]["effective_severity"] == severity
        assert record["blocked"] == (severity == "critical")


def test_invented_quote_allegation_refused_only_for_demonstrably_valid_quote(quote_plan):
    plan, written = quote_plan
    finding = issue("invented_quote", sources=["answer:water"])
    bad = review.validate(plan, [written], response(finding))
    assert {p.code for p in bad.problems} == {"verified_quote"}
    # A full-block verbatim check is not a semantic check of embedded quotes.
    unmarked = deepcopy(written)
    unmarked["blocks"][0]["exact_quote"] = False
    assert not review.problems(plan, [unmarked], response(finding))

    # Same words exist in an eligible original in another factual scope.
    # A local editorial unit permits both sources; the subject still matters.
    row = plan.document["units"][0]
    row["source_refs"].append("answer:street")
    spec = row["texts"][0]
    spec["scope_ref"] = "unit:water"
    spec["source_refs"].append("answer:street")
    assert not l5_validation.problems(plan.snapshot, plan.document)
    wrong = deepcopy(written)
    wrong["blocks"][0].update(text="The water was still.", source_refs=["answer:street"])
    assert "scope_mismatch" in {p.code for p in writing.problems(plan, "unit:water", wrong)}
    finding["source_refs"] = ["answer:street"]
    result = review.validate(plan, [wrong], response(finding)).acceptance_record()
    assert result["blocked"]
    assert any(row["code"] == "scope_mismatch" for row in result["deterministic_findings"])


def test_quote_allegation_keeps_option_labels_ineligible(quote_plan):
    plan, written = quote_plan
    original = next(
        row for row in plan.snapshot.document["raw_answers"] if row["ref"] == "answer:water"
    )
    original.update(original_text=None, option_labels=[written["blocks"][0]["text"]])
    finding = issue("invented_quote", sources=["answer:water"])
    result = review.validate(plan, [written], response(finding)).acceptance_record()
    assert result["blocked"]
    assert any(row["code"] == "invented_quote" for row in result["deterministic_findings"])


def test_missing_protection_without_existing_block_is_reportable():
    plan = protected_plan()
    written = [output("z_story"), output("a_hero")]
    missing = issue(
        "missing_protected",
        unit="unit:z_story",
        spec=None,
        sources=["answer:story", "memory:story"],
    )
    record = review.validate(plan, written, response(missing)).acceptance_record()
    assert record["blocked"]
    assert record["issues"][0]["text_spec_local_id"] is None
    assert any(row["code"] == "missing_protected" for row in record["deterministic_findings"])
    missing["text_spec_local_id"] = "not_a_block"
    assert any(p.code == "unknown_spec" for p in review.problems(plan, written, response(missing)))


def test_false_clear_independently_blocks_missing_protection():
    plan = protected_plan()
    written = [output("z_story", block("story", "A stone.", ["answer:optional"])), output("a_hero")]
    record = review.validate(plan, written, response()).acceptance_record()
    assert record["issues"] == []
    missing = [
        row for row in record["deterministic_findings"] if row["code"] == "missing_protected"
    ]
    assert {row["source_refs"][0] for row in missing} == {"answer:story", "memory:story"}
    assert all(row["blocking"] for row in missing)
    assert record["blocked"] is True


def test_exact_repetition_is_detected_without_deciding_the_motif(quote_plan):
    plan, written = quote_plan
    written["blocks"][1]["text"] = written["blocks"][0]["text"]
    plan.document["motif"] = written["blocks"][0]["text"]
    record = review.validate(plan, [written], response()).acceptance_record()
    repeats = [row for row in record["deterministic_findings"] if row["code"] == "exact_repetition"]
    assert len(repeats) == 1
    assert repeats[0]["text_spec_local_id"] == "caption"
    assert repeats[0]["first_spec_local_id"] == "quote"
    assert not repeats[0]["blocking"]
    assert not record["blocked"]


def test_empty_review_is_structural_not_truth_or_human_approval(quote_plan):
    plan, written = quote_plan
    before = deepcopy(written)
    result = review.validate(plan, [written], response())
    assert result.problems == ()
    record = result.acceptance_record()
    assert record["structural_status"] == "accepted"
    assert record["acceptance_limit"] == writing.ACCEPTANCE_LIMIT
    assert record["review_limit"] == review.REVIEW_LIMIT
    assert record["human_approval"] is False
    assert record["issues"] == record["deterministic_findings"] == []
    assert not record["blocked"]
    assert written == before
    record["issues"].append({"changed": True})
    assert result.acceptance_record()["issues"] == []


def test_missing_protection_claim_without_any_protection_is_refused(quote_plan):
    plan, written = quote_plan
    bad = response(issue("missing_protected", spec=None, sources=["answer:water"]))
    assert any(p.code == "no_protection" for p in review.problems(plan, [written], bad))


def test_review_can_cite_counterevidence_outside_the_criticized_block(quote_plan):
    plan, written = quote_plan
    finding = issue("contradiction", sources=["answer:water", "answer:street"])
    record = review.validate(plan, [written], response(finding)).acceptance_record()
    assert record["blocked"]
    assert record["issues"][0]["source_refs"] == finding["source_refs"]


@pytest.mark.parametrize("source", ["answer:story", "memory:story", "claim:waiting"])
def test_missing_protected_target_direct_and_indirect(source):
    plan = protected_plan()
    kept = plan.snapshot
    # The memory and claim are NOT protected. Only their original is.
    kept.document["protected_refs"] = ["answer:story"]
    add(
        kept,
        "claims",
        {
            "ref": "claim:waiting",
            "scope_ref": "topic:water",
            "subject_ref": "topic:water",
            "source_refs": ["answer:story"],
        },
    )
    written = [output("z_story", block("story", "I waited.", ["answer:story"])), output("a_hero")]
    assert not writing.validate_manuscript(plan, written).problems
    assert not review.validate(plan, written, response()).acceptance_record()["blocked"]
    finding = issue("missing_protected", unit="unit:z_story", spec="story", sources=[source])
    assert not review.problems(plan, written, response(finding))
    record = review.validate(plan, written, response(finding)).acceptance_record()
    assert record["blocked"]
    assert record["deterministic_findings"] == []
    assert record["issues"][0]["source_refs"] == [source]


@pytest.mark.parametrize("source", ["answer:optional", "memory:optional", "claim:optional", None])
def test_missing_protected_rejects_unrelated_or_unidentified_target(source):
    plan = protected_plan()
    kept = plan.snapshot
    memory(kept, "memory:optional", "topic:water", "answer:optional", "A stone.")
    add(
        kept,
        "claims",
        {
            "ref": "claim:optional",
            "scope_ref": "topic:water",
            "subject_ref": "topic:water",
            "source_refs": ["memory:optional"],
        },
    )
    written = [output("z_story", block("story", "I waited.", ["answer:story"])), output("a_hero")]
    assert not writing.validate_manuscript(plan, written).problems
    finding = issue(
        "missing_protected",
        unit="unit:z_story",
        spec="story",
        sources=[] if source is None else [source],
    )
    result = review.validate(plan, written, response(finding))
    assert {p.code for p in result.problems} == {"unanchored_protection"}
    assert result.record is None


def test_missing_protected_names_absent_id_without_fabricated_citation():
    plan = protected_plan()
    written = [output("z_story"), output("a_hero")]
    finding = issue("missing_protected", unit="unit:z_story", spec=None)
    finding["explanation"] = "The recollection answer:story is missing from this draft."
    result = review.validate(plan, written, response(finding)).acceptance_record()
    assert result["blocked"]
    assert result["issues"][0]["source_refs"] == []
    assert result["issues"][0]["text_spec_local_id"] is None
    for wrong in ("answer:story_extra", "answer:invented"):
        finding["explanation"] = f"The recollection {wrong} is missing from this draft."
        assert {p.code for p in review.problems(plan, written, response(finding))} == {
            "unanchored_protection"
        }


@pytest.mark.parametrize(
    ("text", "sources"),
    [
        ("the water was still.", ["answer:water"]),
        ("the water  was still. I said", ["answer:water", "answer:other"]),
        ("I heard thunder.", ["answer:water"]),
    ],
)
def test_false_clear_blocks_nonverbatim_quote_with_complete_protection(quote_plan, text, sources):
    plan, written = quote_plan
    # Nonempty protected coverage remains complete through the selected photo;
    # neither the quote nor its citations supply that protection.
    plan.snapshot.document["protected_refs"] = ["asset:p0"]
    assert not l5_validation.problems(plan.snapshot, plan.document)
    assert not writing.validate_manuscript(plan, [written]).problems
    assert not review.validate(plan, [written], response()).acceptance_record()["blocked"]
    written["blocks"][0].update(text=text, source_refs=sources)
    record = review.validate(plan, [written], response()).acceptance_record()
    assert record["blocked"]
    assert record["issues"] == []
    assert {row["code"] for row in record["deterministic_findings"]} == {"invented_quote"}
    assert record["deterministic_findings"][0]["text_spec_local_id"] == "quote"
    finding = issue("invented_quote", sources=sources)
    result = review.validate(plan, [written], response(finding)).acceptance_record()
    assert result["blocked"] and result["issues"][0]["blocking"]
