"""Offline fixture replays of PE-16/17 dev, PE-18 holdout, PE-19 review dev.

These are authored examples, not model generations, scores or human judgments.
The holdout is a regression case, never a prompt-tuning example.
"""

from copy import deepcopy

from tests.test_l5_plan_evaluation import answer, corpus, memory, topic
from tests.test_l5_plan_validation import text_spec, unit
from tests.test_l5_write_prompt import budget as budget
from tests.test_l5_write_validation import (
    accepted_plan,
    block,
    output,
    protected_plan,
)
from tests.test_l5_write_validation import quote_plan as quote_plan
from travelbook.contracts import loader
from travelbook.editorial import l5_validation, l5_write
from travelbook.editorial import l5_write_validation as writing


def test_pe16_dev_exact_quote_with_separate_observation_scope(quote_plan):
    plan, written = quote_plan
    # The observation belongs to another topic than the quotation.
    # The matching passage must actually be cited in the quote.
    assert writing.problems(plan, "unit:water", written) == []
    assert written["blocks"][1]["source_refs"] == ["observation:o1"]
    specs = plan.document["units"][0]["texts"]
    assert specs[0]["scope_ref"] != specs[1]["scope_ref"]
    bad = deepcopy(written)
    bad["blocks"][0]["source_refs"] = ["answer:street"]
    assert writing.problems(plan, "unit:water", bad)
    bad = deepcopy(written)
    bad["blocks"][0]["text"] = "The fragrant water was still."
    assert any(p.code == "invented_quote" for p in writing.problems(plan, "unit:water", bad))
    # Arbitrary unsupported sensations in unmarked prose are NOT proven
    # absent by passing the structural checks.


def test_pe17_dev_no_memory_short_observation():
    kept = corpus(1)
    topic(kept, "topic:water", "Water", ["asset:p0"])
    kept.document["photo_descriptions"][0]["observations"][0]["text"] = "A stone by the water."
    assert kept.document["memories"] == kept.document["raw_answers"] == []
    photo = unit(
        "quiet",
        "topic",
        "topic:water",
        ["asset:p0", "observation:o0"],
        [text_spec("caption", "T04", "caption", "asset:p0", "topic:water", ["observation:o0"])],
    )
    plan = accepted_plan(kept, [photo])
    written = output("quiet", block("caption", "A stone by the water.", ["observation:o0"]))
    result = writing.validate(plan, "unit:quiet", written, band_ranges={"short": (1, 10)})
    assert result.problems == ()
    assert result.acceptance_record()["findings"] == []
    bad = deepcopy(written)
    bad["blocks"][0]["source_refs"] = ["memory:invented"]
    assert writing.problems(plan, "unit:quiet", bad)
    # A fixture cannot establish restraint or absence of unsupported feeling
    # in general. Human comparison is separate from this structural result.


def test_pe18_holdout_adjacent_units_share_evidence_without_event_photo(budget):
    kept = corpus(1)
    topic(kept, "topic:water", "Water", ["asset:p0"])
    words = "I remember a bell, but not the time."
    answer(kept, "answer:bell", "topic:water", words)
    memory(kept, "memory:bell", "topic:water", "answer:bell", words)
    kept.document["protected_refs"] = ["answer:bell", "memory:bell"]
    sources = ["memory:bell", "answer:bell"]
    units = [
        unit(
            local,
            "episode",
            "memory:bell",
            sources,
            [text_spec(local + "_story", "T07", "story", "memory:bell", "memory:bell", sources)],
        )
        for local in ("z_open", "a_close")
    ]
    plan = accepted_plan(kept, units)
    plan.pk, plan.input_hash = "synthetic-plan", "e" * 64
    plan.document["motif"] = "bell"
    first = output("z_open", block("z_open_story", "I remember a bell.", ["answer:bell"]))
    second = output("a_close", block("a_close_story", "Not the time.", ["answer:bell"]))
    assert all(not row["visual_request_refs"] for row in units)
    assert kept.document["memories"][0]["event_asset_ids"] == []
    prepared = l5_write.preflight(plan, budget=budget, accepted_outputs={"unit:z_open": first})
    assert prepared[1].payment_ready
    assert writing.validate_manuscript(plan, [first, second]).problems == ()
    assert writing.validate_manuscript(plan, [second, first]).problems
    bad = deepcopy(second)
    bad["blocks"][0]["visual_links"] = ["asset:p0"]
    assert writing.problems(plan, "unit:a_close", bad)
    # Continuity, repetition and fabricated sensory/causal meaning are not
    # decidable from the presence of the same ID in two accepted blocks.


def test_pe19_dev_review_contract_fixture():
    plan = protected_plan()
    quote = unit(
        "quote_unit",
        "topic",
        "topic:water",
        ["answer:optional"],
        [
            text_spec("quote", "T06", "quote", "topic:water", "topic:water", ["answer:optional"])
        ],
    )
    plan.document["units"].insert(0, quote)
    assert l5_validation.problems(plan.snapshot, plan.document) == []
    draft = output(
        "quote_unit", block("quote", "I heard thunder.", ["answer:optional"], exact=True)
    )
    incomplete = output("z_story", block("story", "A stone.", ["answer:optional"]))
    assert any(p.code == "invented_quote" for p in writing.problems(plan, "unit:quote_unit", draft))
    assert any(
        p.code == "missing_protected" for p in writing.problems(plan, "unit:z_story", incomplete)
    )
    assert writing.validate_manuscript(plan, [draft, incomplete, output("a_hero")]).problems
    # A hand-authored review response for the two synthetic errors, not a
    # call to L5 review or an assertion that a reviewer will find them.
    reviewed = {
        "issues": [
            {
                "unit_ref": "unit:quote_unit",
                "text_spec_local_id": "quote",
                "code": "invented_quote",
                "severity": "critical",
                "source_refs": ["answer:optional"],
                "explanation": "The cited original contains no thunder.",
                "suggestion": "Use the actual contiguous words about the stone.",
            },
            {
                "unit_ref": "unit:z_story",
                "text_spec_local_id": "story",
                "code": "missing_protected",
                "severity": "critical",
                "source_refs": ["answer:story", "memory:story"],
                "explanation": "The protected recollection was omitted.",
                "suggestion": "Develop the remembered wait from the original answer.",
            },
        ],
        "summary": "Two synthetic critical issues.",
    }
    assert loader.schema_problems("l5_review", reviewed) == []
    for issue in reviewed["issues"]:
        row = next(
            row for row in plan.document["units"] if "unit:" + row["local_id"] == issue["unit_ref"]
        )
        assert issue["text_spec_local_id"] in {spec["local_id"] for spec in row["texts"]}
        assert all(
            plan.snapshot.source_index[ref]["status"] == "material" for ref in issue["source_refs"]
        )
        assert issue["suggestion"]
    bad = deepcopy(reviewed)
    del bad["issues"][0]["suggestion"]
    assert loader.schema_problems("l5_review", bad)
    bad = deepcopy(reviewed)
    bad["issues"][0]["severity"] = "ignored"
    assert loader.schema_problems("l5_review", bad)
