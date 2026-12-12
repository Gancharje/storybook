"""Real offline settlements exercise review lineage without a review worker."""

import json
from copy import deepcopy

import pytest
from django.core.management import call_command
from django.db import DatabaseError, transaction

from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.test_gateway_completer import Guard, Scripted
from tests.test_gateway_transport import answer
from tests.test_interview_kit import book as book
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_l5_manuscript import checkpointed, reviewed, settle_review
from tests.test_l5_manuscript import writing_job as writing_job
from tests.test_l5_plan_persistence import prepared as prepared
from tests.test_l5_review_assembly import draft as synthetic_draft
from tests.test_l5_review_validation import issue, response
from tests.test_l5_write_validation import block, output, protected_plan
from travelbook.core import refs
from travelbook.core.errors import ApiError
from travelbook.editorial import l5_review, l5_write, lineage, manuscripts, reviews
from travelbook.editorial.models import Manuscript, ManuscriptReview, RewriteAllowance
from travelbook.gateway import runtime
from travelbook.gateway.completer import make_completer
from travelbook.jobs import runner, tasks

pytestmark = [pytest.mark.django_db(transaction=True), runs_the_handler]


@pytest.fixture
def draft_manuscript(writing_job, monkeypatch):
    # Explicit delivery of the rewrite lets us install the scripted transport.
    monkeypatch.setattr(tasks, "deliver", lambda job_id: True)
    job, identity, _ = checkpointed(writing_job)
    draft = manuscripts.publish(job, identity)
    assert runner.finish(job, {"manuscript_id": str(draft.pk)}) == "succeeded"
    return draft


def resolve_block(manuscript):
    return refs.resolve(
        manuscript.trip_id,
        refs.Ref("component", str(manuscript.blocks.get().component_id)),
        revision=manuscript.plan.revision,
    )


def critical(manuscript):
    unit = manuscript.acceptance["units"][0]
    return response(
        issue(
            "unsupported_fact",
            unit=unit["unit_ref"],
            spec=unit["blocks"][0]["spec_local_id"],
        )
    )


def test_review_authenticates_exact_version_and_unlocks_only_clear_draft(draft_manuscript):
    draft = draft_manuscript
    assert manuscripts.current(draft.trip).pk == draft.pk
    assert not resolve_block(draft).ok
    job, identity, prompt, result = settle_review(draft, response())
    assert identity["manuscript_input_hash"] == draft.input_hash
    assert identity["request_fingerprint"] == runtime.request_fingerprint(
        prompt, schema="l5_review", response_format=l5_review.REQUEST_FORMAT
    )
    with pytest.raises(ApiError) as caught:
        reviews.publish(
            job, identity, prompt, critical(draft), result.model_call_id
        )
    assert caught.value.code == "invalid_response_digest"
    assert not ManuscriptReview.objects.exists()
    record = reviews.publish(job, identity, prompt, result.data, result.model_call_id)
    assert record.manuscript_id == draft.pk and record.identity == identity
    assert record.acceptance["human_approval"] is False
    assert resolve_block(draft).ok
    assert reviews.publish(job, identity, prompt, result.data, result.model_call_id).pk == record.pk
    with pytest.raises(DatabaseError), transaction.atomic():
        ManuscriptReview.objects.filter(pk=record.pk).update(acceptance={})


def rewrite(draft, record, monkeypatch, *, text):
    job, made = manuscripts.enqueue_rewrite(draft.trip, review_id=record.pk)
    assert made
    allowance = RewriteAllowance.objects.get(review=record)
    assert allowance.generation_id == draft.pk
    assert allowance.writing_identity == job.payload
    again, made = manuscripts.enqueue_rewrite(draft.trip, review_id=record.pk)
    assert not made and again.pk == job.pk
    identity = job.payload
    content = manuscripts.rewrite_context(draft.plan, identity)
    prepared = l5_write.preflight(
        draft.plan, band_pin=manuscripts._pin(identity), rewrite=content
    )[0]
    data = json.loads(prepared.prompt.user)
    assert data["rewrite"]["parent_units"] == l5_review._drafted_units(draft)
    assert data["rewrite"]["review"] == record.acceptance
    assert data["rewrite"]["lineage"] == identity["rewrite"]
    original = l5_write.preflight(draft.plan, band_pin=manuscripts._pin(identity))[0]
    assert manuscripts._fingerprint(original) != manuscripts._fingerprint(prepared)
    raw = deepcopy(draft.checkpoints[0]["output"])
    raw["blocks"][0]["text"] = text
    script = Scripted(answer(json.dumps(raw)))
    complete = make_completer(transport=script, guard=Guard())
    with monkeypatch.context() as scoped:
        scoped.setattr(runtime, "default_completer", lambda: complete)
        assert runner.execute(job.pk) == "succeeded"
    job.refresh_from_db()
    return Manuscript.objects.get(pk=job.result["manuscript_id"])


def test_rewrite_new_immutable_version_re_review_and_exhaustion(draft_manuscript, monkeypatch):
    draft = draft_manuscript
    record = reviewed(draft, critical(draft))
    assert record.acceptance["blocked"] and not resolve_block(draft).ok
    before = Manuscript.objects.values().get(pk=draft.pk)
    replacement = rewrite(draft, record, monkeypatch, text="A remembered wait.")
    assert replacement.version == draft.version + 1
    assert replacement.input_hash != draft.input_hash
    assert Manuscript.objects.values().get(pk=draft.pk) == before
    assert not resolve_block(draft).ok and not resolve_block(replacement).ok
    assert manuscripts.current(draft.trip).pk == replacement.pk
    with pytest.raises(ApiError), manuscripts.consumption_guard(draft.trip, draft.pk):
        pytest.fail("A historical draft must not enter the review boundary.")
    assert reviews.current(replacement) is None
    second = reviewed(replacement, critical(replacement))
    with pytest.raises(ApiError) as caught:
        manuscripts.enqueue_rewrite(draft.trip, review_id=second.pk)
    assert caught.value.code == "rewrite_exhausted"
    assert RewriteAllowance.objects.count() == 1
    assert not resolve_block(replacement).ok


def test_replacement_requires_its_own_clear_review(draft_manuscript, monkeypatch):
    record = reviewed(draft_manuscript, critical(draft_manuscript))
    replacement = rewrite(draft_manuscript, record, monkeypatch, text="A grounded recollection.")
    assert not resolve_block(replacement).ok
    reviewed(replacement)
    assert resolve_block(replacement).ok
    assert not resolve_block(draft_manuscript).ok


def test_unchanged_rewrite_cannot_clear_parent_blockers(draft_manuscript, monkeypatch):
    draft = draft_manuscript
    record = reviewed(draft, critical(draft))
    replacement = rewrite(draft, record, monkeypatch, text=draft.blocks.get().document["text"])
    assert reviews.content_digest(draft) == reviews.content_digest(replacement)
    clear = reviewed(replacement)
    assert clear.acceptance["blocked"]
    assert clear.acceptance["inherited_blockers"] == record.acceptance["issues"]
    assert not resolve_block(replacement).ok


def test_populated_review_migration_round_trip(draft_manuscript, monkeypatch):
    draft = draft_manuscript
    record = reviewed(draft, critical(draft))
    replacement = rewrite(draft, record, monkeypatch, text="A different recollection.")
    reviewed(replacement)
    before = list(Manuscript.objects.values())
    try:
        call_command("migrate", "editorial", "0004_manuscript", verbosity=0)
        assert list(Manuscript.objects.values()) == before
    finally:
        call_command("migrate", "editorial", "0005_review_lineage", verbosity=0)
    assert list(Manuscript.objects.values()) == before
    assert not ManuscriptReview.objects.exists()
    assert not RewriteAllowance.objects.exists()
    assert not resolve_block(draft).ok
    assert not resolve_block(replacement).ok


def test_rewrite_preserves_unaffected_protected_text():
    plan = protected_plan()
    written = output("z_story", block("story", "I waited.", ["answer:story"]))
    context = {
        "parent_units": [written, output("a_hero")],
        "review": {
            "issues": [issue("voice", unit="unit:a_hero", spec=None)],
            "deterministic_findings": [],
        },
    }
    changed = deepcopy(written)
    changed["blocks"][0]["text"] = "A different wait."
    assert lineage.protected_rewrite_problems(plan, context, written) == []
    assert {p.code for p in lineage.protected_rewrite_problems(plan, context, changed)} == {
        "protected_rewrite"
    }
    context["review"]["issues"] = [issue("voice", unit="unit:z_story", spec="story")]
    assert lineage.protected_rewrite_problems(plan, context, changed) == []


def test_prior_blocker_survives_an_unrelated_content_change():
    parent = synthetic_draft()
    replacement = deepcopy(parent)
    replacement.version += 1
    replacement.input_hash = "b" * 64
    finding = issue(
        "unsupported_fact", unit="unit:z_first", spec="z_first_prose", severity="critical"
    )
    finding["blocking"] = True
    previous = {"issues": [finding]}
    assert reviews.content_digest(parent) == reviews.content_digest(replacement)
    replacement.acceptance["units"][-1]["blocks"][0]["text"] += " Changed."
    assert reviews.content_digest(parent) != reviews.content_digest(replacement)
    assert lineage.unchanged_blockers(parent, replacement, previous) == [finding]
    replacement.acceptance["units"][0]["blocks"][0]["text"] += " Corrected."
    assert lineage.unchanged_blockers(parent, replacement, previous) == []
