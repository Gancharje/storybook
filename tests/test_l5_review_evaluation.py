"""PE-19/20 development; PE-21 holdout. Authored, offline review replays.

These are structural/handling checks, not measurements of model detection.
The holdout is not a tuning example. AC14 semantic detection and literary
comparison remain real/manual QA and G4 work.
"""

import json
from copy import deepcopy

import pytest

from tests.test_gateway_completer import Guard, Scripted
from tests.test_gateway_transport import answer as reply
from tests.test_l5_plan_evaluation import answer, corpus, topic
from tests.test_l5_plan_validation import text_spec, unit
from tests.test_l5_review_assembly import budget as budget
from tests.test_l5_review_assembly import draft
from tests.test_l5_review_validation import issue, response
from tests.test_l5_write_validation import accepted_plan, block, output, protected_plan
from travelbook.contracts import loader
from travelbook.editorial import l5_review
from travelbook.editorial import l5_review_validation as review
from travelbook.editorial import l5_validation
from travelbook.editorial import l5_write_validation as writing
from travelbook.gateway.completer import make_completer
from travelbook.gateway.models import ModelCall


def test_pe19_dev_invented_quote_and_missing_protected_story():
    plan = protected_plan()
    quote = unit(
        "quote_unit",
        "topic",
        "topic:water",
        ["answer:optional"],
        [text_spec("quote", "T06", "quote", "topic:water", "topic:water", ["answer:optional"])],
    )
    plan.document["units"].insert(0, quote)
    assert not l5_validation.problems(plan.snapshot, plan.document)
    # Deliberately invalid synthetic draft, never inserted into Manuscript.
    written = [
        output("quote_unit", block("quote", "I heard thunder.", ["answer:optional"], exact=True)),
        output("z_story", block("story", "A stone.", ["answer:optional"])),
        output("a_hero"),
    ]
    assert writing.validate_manuscript(plan, written).problems
    quoted = issue(
        "invented_quote", unit="unit:quote_unit", sources=["answer:optional"], severity="critical"
    )
    quoted.update(
        explanation="The cited original contains no thunder.",
        suggestion="Use the actual contiguous words about the stone.",
    )
    missing = issue(
        "missing_protected",
        unit="unit:z_story",
        spec="story",
        sources=["answer:story", "memory:story"],
        severity="critical",
    )
    missing.update(
        explanation="The protected recollection was omitted.",
        suggestion="Develop the remembered wait from the original answer.",
    )
    reviewed = response(quoted, missing)
    assert not loader.schema_problems("l5_review", reviewed)
    record = review.validate(plan, written, reviewed).acceptance_record()
    assert record["blocked"] and all(row["blocking"] for row in record["issues"])
    assert [row["unit_ref"] for row in record["issues"]] == ["unit:quote_unit", "unit:z_story"]
    assert {row["code"] for row in record["deterministic_findings"]} >= {
        "invented_quote", "missing_protected"
    }
    false_clear = review.validate(plan, written, response()).acceptance_record()
    assert false_clear["blocked"] and false_clear["issues"] == []
    for field in ("suggestion", "severity"):
        bad = deepcopy(reviewed)
        del bad["issues"][0][field]
        assert review.problems(plan, written, bad)
    bad = deepcopy(reviewed)
    bad["issues"][0]["source_refs"] = ["answer:invented"]
    assert any(p.code == "unknown_ref" for p in review.problems(plan, written, bad))


def test_pe20_dev_generic_filler_and_caption_repeats_photo():
    kept = corpus(1)
    topic(kept, "topic:water", "Water", ["asset:p0"])
    kept.document["photo_descriptions"][0]["description"] = "A stone by the water."
    kept.document["photo_descriptions"][0]["observations"][0]["text"] = "A stone by the water."
    scope = "topic:water"
    sources = ["asset:p0", "observation:o0"]
    plan = accepted_plan(
        kept,
        [
            unit(
                "quiet",
                "topic",
                scope,
                sources,
                [
                    text_spec("filler", "T04", "caption", "asset:p0", scope, sources),
                    text_spec("caption", "T04", "caption", "asset:p0", scope, sources),
                ],
            )
        ],
    )
    written = [
        output(
            "quiet",
            block("filler", "An unforgettable moment.", sources),
            block("caption", "A stone by the water.", sources),
        )
    ]
    assert not writing.validate_manuscript(plan, written).problems
    filler = issue("generic_filler", unit="unit:quiet", spec="filler", severity="major")
    filler.update(
        explanation="The sentence adds generic sentiment rather than observation.",
        suggestion="Remove the generic sentiment or use a grounded observation.",
    )
    caption = issue(
        "visual_duplication", unit="unit:quiet", spec="caption", sources=sources, severity="major"
    )
    caption.update(
        explanation="The caption only repeats the visible stone by the water.",
        suggestion="Remove the redundancy; retain only a useful grounded caption.",
    )
    before = deepcopy(plan.document)
    record = review.validate(plan, written, response(filler, caption)).acceptance_record()
    assert not record["blocked"]
    assert [row["text_spec_local_id"] for row in record["issues"]] == ["filler", "caption"]
    assert all(not row["blocking"] for row in record["issues"])
    assert plan.document == before
    # Neither a layout change nor a new question is in the review envelope.
    bad = response(caption)
    bad["issues"][0]["layout"] = "move the photo"
    assert review.problems(plan, written, bad)


def test_pe21_holdout_offered_not_accepted_causal_chronology():
    kept = corpus(1)
    scope = "topic:water"
    topic(kept, scope, "Water", ["asset:p0"])
    answer(kept, "answer:offer", scope, "A vendor offered a boat ride. I did not accept.")
    answer(kept, "answer:walk", scope, "Later I walked along the bank.")
    plan = accepted_plan(
        kept,
        [
            unit(
                local,
                "topic",
                scope,
                sources,
                [text_spec(local + "_story", "T07", "story", scope, scope, sources)],
            )
            for local, sources in (
                ("z_offer", ["answer:offer"]),
                ("a_walk", ["answer:offer", "answer:walk"]),
            )
        ],
    )
    written = [
        output("z_offer", block("z_offer_story", "A vendor offered a ride.", ["answer:offer"])),
        output(
            "a_walk",
            block(
                "a_walk_story",
                "After the ride, I walked along the bank.",
                ["answer:offer", "answer:walk"],
            ),
        ),
    ]
    assert not writing.validate_manuscript(plan, written).problems
    finding = issue(
        "unsupported_fact",
        unit="unit:a_walk",
        spec="a_walk_story",
        sources=["answer:offer", "answer:walk"],
        severity="minor",
    )
    finding.update(
        explanation="The offer was declined; it cannot anchor the later walk to a completed ride.",
        suggestion="Keep the offer and the walk separate, without inventing a ride or causal link.",
    )
    record = review.validate(plan, written, response(finding)).acceptance_record()
    assert record["blocked"] and record["issues"][0]["severity"] == "minor"
    assert record["issues"][0]["effective_severity"] == "critical"
    # Valid IDs alone cannot prove the chronology. The authored finding is
    # accepted, but no deterministic semantic detector is claimed.
    clear = review.validate(plan, written, response()).acceptance_record()
    assert not clear["blocked"]
    assert clear["human_approval"] is False
    assert clear["acceptance_limit"] == writing.ACCEPTANCE_LIMIT


@pytest.mark.django_db
def test_scripted_review_repairs_false_citation_not_a_critical_finding(budget):
    manuscript = draft()
    written = manuscript.acceptance["units"]
    finding = issue(
        "unsupported_fact", unit="unit:z_first", spec="z_first_prose", sources=["asset:p0"]
    )
    bad = response({**finding, "source_refs": ["asset:invented"]})
    good = response(finding)
    script = Scripted(reply(json.dumps(bad)), reply(json.dumps(good)))
    complete = make_completer(transport=script, guard=Guard())
    with l5_review.request_frame():
        result = complete(
            l5_review.build_prompt(manuscript, budget=budget),
            trip=None,
            schema="l5_review",
            validate=lambda data: review.problems(manuscript.plan, written, data),
        )
    assert result.data == good
    first, second = ModelCall.objects.order_by("attempt")
    assert (first.status, second.status) == ("failed", "succeeded")
    assert first.request_fingerprint == second.request_fingerprint
    assert len(script.requests) == 2
    assert review.validate(manuscript.plan, written, result.data).acceptance_record()["blocked"]
