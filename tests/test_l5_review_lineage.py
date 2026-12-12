"""Real offline settlements exercise review lineage without a review worker."""

import json
from copy import deepcopy
from uuid import uuid4

import pytest
from django.core.management import call_command
from django.db import DatabaseError, IntegrityError, connection, transaction

from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.test_gateway_completer import Guard, Scripted
from tests.test_gateway_transport import answer
from tests.test_interview_kit import book as book
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_jobs_support import in_background
from tests.test_l5_manuscript import (
    assert_database_refusal,
    checkpointed,
    new_manuscript_row,
    reviewed,
    settle_review,
)
from tests.test_l5_manuscript import writing_job as writing_job
from tests.test_l5_plan_persistence import prepared as prepared
from tests.test_l5_plan_runner import no_broker as no_broker
from tests.test_l5_review_assembly import draft as synthetic_draft
from tests.test_l5_review_validation import issue, response
from tests.test_l5_write_runner import queued, responses
from tests.test_l5_write_runner import writing as writing
from tests.test_l5_write_validation import block, output, protected_plan
from travelbook.catalog import lifecycle as catalog_lifecycle
from travelbook.catalog.models import Component, ComponentRequest
from travelbook.core import refs
from travelbook.core.errors import ApiError
from travelbook.editorial import (
    l5_review,
    l5_validation,
    l5_write,
    l5_write_validation,
    lineage,
    manuscripts,
    reviews,
    snapshot,
)
from travelbook.editorial.models import Manuscript, ManuscriptReview, RewriteAllowance
from travelbook.gateway import runtime
from travelbook.gateway.completer import make_completer
from travelbook.gateway.models import ModelCall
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
        reviews.publish(job, identity, prompt, critical(draft), result.model_call_id)
    assert caught.value.code == "invalid_response_digest"
    assert not ManuscriptReview.objects.exists()
    record = reviews.publish(job, identity, prompt, result.data, result.model_call_id)
    assert record.manuscript_id == draft.pk and record.identity == identity
    assert record.acceptance["human_approval"] is False
    assert resolve_block(draft).ok
    assert reviews.publish(job, identity, prompt, result.data, result.model_call_id).pk == record.pk
    with pytest.raises(DatabaseError) as caught, transaction.atomic():
        ManuscriptReview.objects.filter(pk=record.pk).update(acceptance={})
    assert_database_refusal(caught, "23001", "editorial_review_once")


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
    prepared = l5_write.preflight(draft.plan, band_pin=manuscripts._pin(identity), rewrite=content)[
        0
    ]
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
        call_command("migrate", "editorial", "0006_generation", verbosity=0)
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


@pytest.mark.parametrize("location", ["block", "unit", "manuscript"])
def test_metadata_only_replacement_retains_factual_blocker(location):
    parent = synthetic_draft()
    block = parent.acceptance["units"][0]["blocks"][0]
    block["source_refs"] = ["asset:p0", "answer:story"]
    replacement = deepcopy(parent)
    changed = replacement.acceptance["units"][0]["blocks"][0]
    changed["visual_links"] = ["request:different"]
    changed["source_refs"].reverse()
    finding = issue(
        "unsupported_fact", unit="unit:z_first", spec="z_first_prose", sources=["asset:p0"]
    )
    if location != "block":
        finding["text_spec_local_id"] = None
    if location == "manuscript":
        finding["unit_ref"] = None
    finding["blocking"] = True
    previous = {"issues": [finding]}
    assert reviews.content_digest(parent) != reviews.content_digest(replacement)
    assert lineage.unchanged_blockers(parent, replacement, previous) == [finding]
    changed["text"] += " Corrected."
    assert lineage.unchanged_blockers(parent, replacement, previous) == []


def test_protected_memory_anchored_only_by_unit_scope():
    plan = protected_plan()
    plan.snapshot.document["protected_refs"] = ["memory:story"]
    unit = plan.document["units"][0]
    unit["source_refs"].remove("memory:story")
    spec = unit["texts"][0]
    spec.update(subject_ref="unit:z_story", scope_ref="unit:z_story")
    assert unit["scope_ref"] == "memory:story"
    assert not l5_validation.problems(plan.snapshot, plan.document)
    original = output("z_story", block("story", "I waited.", ["answer:story"]))
    units = [original, output("a_hero")]
    assert not l5_write_validation.validate_manuscript(plan, units).problems
    changed = deepcopy(original)
    changed["blocks"][0]["text"] = "A different wait."
    assert not l5_write_validation.validate_manuscript(plan, [changed, units[1]]).problems
    context = {
        "parent_units": units,
        "review": {"issues": [issue("voice", unit="unit:a_hero", spec=None)]},
    }
    assert not lineage.protected_rewrite_problems(plan, context, original)
    assert {p.code for p in lineage.protected_rewrite_problems(plan, context, changed)} == {
        "protected_rewrite"
    }


@pytest.fixture
def two_block_draft(writing, no_broker, monkeypatch):
    job = queued(writing)
    complete = make_completer(transport=Scripted(*responses(writing)), guard=Guard())
    monkeypatch.setattr(runtime, "default_completer", lambda: complete)
    assert runner.execute(job.pk) == "succeeded"
    draft = manuscripts.current(writing[0])
    assert draft.blocks.count() == 2
    return draft


def assert_whole_ineligible(draft):
    for manuscript_block in draft.blocks.select_related("component"):
        for kind, pk in (
            ("component", manuscript_block.component_id),
            ("request", manuscript_block.component.request_id),
        ):
            assert not refs.resolve(
                draft.trip_id, refs.Ref(kind, str(pk)), revision=draft.plan.revision
            ).ok


@pytest.mark.parametrize("lifecycle", ["rejected", "inactive", "excluded"])
def test_lifecycle_rejection_before_review_refuses_unpaid(two_block_draft, lifecycle):
    draft = two_block_draft
    block = draft.blocks.first()
    before = ModelCall.objects.count()
    if lifecycle == "excluded":
        catalog_lifecycle.transition(
            draft.trip,
            block.component.request_id,
            "excluded",
            expected_revision=draft.plan.revision,
        )
    elif lifecycle == "inactive":
        Component.objects.filter(pk=block.component_id).update(active=False)
    else:
        Component.objects.filter(pk=block.component_id).update(review_status="rejected")
    assert snapshot.current(draft.trip).pk == draft.plan.snapshot_id
    with pytest.raises(ApiError, match="lifecycle") as caught:
        settle_review(draft, response())
    assert caught.value.code == "conflict"
    assert ModelCall.objects.count() == before
    assert not ManuscriptReview.objects.exists()
    assert_whole_ineligible(draft)


def test_lifecycle_rejection_during_transport_fences_publication(two_block_draft):
    draft = two_block_draft
    component_id = draft.blocks.first().component_id

    class RejectingTransport(Scripted):
        def complete(self, request):
            assert not connection.in_atomic_block
            Component.objects.filter(pk=component_id).update(review_status="rejected")
            return super().complete(request)

    transport = RejectingTransport(answer(json.dumps(response())))
    job, identity, prompt, result = settle_review(draft, response(), transport=transport)
    assert len(transport.requests) == 1
    assert ModelCall.objects.get(pk=result.model_call_id).status == "succeeded"
    with pytest.raises(ApiError, match="lifecycle") as caught:
        reviews.publish(job, identity, prompt, result.data, result.model_call_id)
    assert caught.value.code == "conflict"
    assert not ManuscriptReview.objects.exists()
    assert_whole_ineligible(draft)


def test_lifecycle_rejection_after_clear_review_invalidates_every_block(two_block_draft):
    draft = two_block_draft
    record = reviewed(draft)
    assert not record.acceptance["blocked"]
    for manuscript_block in draft.blocks.all():
        assert refs.resolve(
            draft.trip_id,
            refs.Ref("component", str(manuscript_block.component_id)),
            revision=draft.plan.revision,
        ).ok
    Component.objects.filter(pk=draft.blocks.first().component_id).update(review_status="rejected")
    assert snapshot.current(draft.trip).pk == draft.plan.snapshot_id
    assert reviews.current(draft) is None
    assert_whole_ineligible(draft)
    assert ManuscriptReview.objects.filter(pk=record.pk).exists()


def test_consumption_fence_serializes_catalog_lifecycle_writes(two_block_draft):
    draft = two_block_draft
    block = draft.blocks.first()

    def attempt(model, pk, **fields):
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SET LOCAL lock_timeout = '250ms'")
            model.objects.filter(pk=pk).update(**fields)

    with manuscripts.consumption_guard(draft.trip, draft.pk):
        for model, pk, fields in (
            (Component, block.component_id, {"review_status": "rejected"}),
            (ComponentRequest, block.component.request_id, {"status": "excluded"}),
        ):
            thread = in_background(lambda m=model, p=pk, f=fields: attempt(m, p, **f))
            thread.join(5)
            assert not thread.is_alive()
            assert isinstance(thread.outcome, DatabaseError)
            assert thread.outcome.__cause__.sqlstate == "55P03"
    Component.objects.filter(pk=block.component_id).update(review_status="rejected")
    with (
        pytest.raises(ApiError, match="lifecycle"),
        manuscripts.consumption_guard(draft.trip, draft.pk),
    ):
        pytest.fail("A rejected component cannot enter review.")


def test_review_input_uniqueness_independently(draft_manuscript):
    record = reviewed(draft_manuscript)
    duplicate = ManuscriptReview.objects.values().get(pk=record.pk)
    duplicate.update(id=uuid4(), job_id=uuid4(), model_call_id=uuid4())
    with pytest.raises(IntegrityError) as caught, transaction.atomic():
        ManuscriptReview.objects.create(**duplicate)
    assert_database_refusal(caught, "23505", "editorial_review_input")
    assert ManuscriptReview.objects.count() == 1


def test_rewrite_round_uniqueness_independently(draft_manuscript):
    draft = draft_manuscript
    record = reviewed(draft, critical(draft))
    manuscripts.enqueue_rewrite(draft.trip, review_id=record.pk)
    allowance = RewriteAllowance.objects.get(review=record)
    # Distinct review, call, job, allowance and review input hash: only the
    # generation/round key collides. Synthetic DB probe, rolled back whole.
    with pytest.raises(IntegrityError) as caught, transaction.atomic():
        other = ManuscriptReview.objects.values().get(pk=record.pk)
        other.update(id=uuid4(), job_id=uuid4(), model_call_id=uuid4(), input_hash="c" * 64)
        ManuscriptReview.objects.create(**other)
        duplicate = RewriteAllowance.objects.values().get(pk=allowance.pk)
        duplicate.update(id=uuid4(), review_id=other["id"])
        duplicate["writing_identity"]["rewrite"].update(
            allowance_id=str(duplicate["id"]), review_id=str(other["id"])
        )
        RewriteAllowance.objects.create(**duplicate)
    assert_database_refusal(caught, "23505", "editorial_rewrite_round")
    assert RewriteAllowance.objects.count() == ManuscriptReview.objects.count() == 1


def test_rewrite_allowance_is_immutable(draft_manuscript):
    record = reviewed(draft_manuscript, critical(draft_manuscript))
    manuscripts.enqueue_rewrite(draft_manuscript.trip, review_id=record.pk)
    allowance = RewriteAllowance.objects.get(review=record)
    with pytest.raises(DatabaseError) as caught, transaction.atomic():
        RewriteAllowance.objects.filter(pk=allowance.pk).update(writing_identity={})
    assert_database_refusal(caught, "23001", "editorial_rewrite_once")
    with pytest.raises(DatabaseError) as caught, transaction.atomic(), connection.cursor() as c:
        c.execute("DELETE FROM editorial_rewriteallowance WHERE id = %s", [allowance.pk])
    assert_database_refusal(caught, "23001", "editorial_rewrite_once")


def test_invalid_replacement_lineage_insert_refused(draft_manuscript):
    draft = draft_manuscript
    record = reviewed(draft, critical(draft))
    manuscripts.enqueue_rewrite(draft.trip, review_id=record.pk)
    allowance = RewriteAllowance.objects.get(review=record)
    row = new_manuscript_row(draft)
    row["identity"]["rewrite"] = deepcopy(allowance.writing_identity["rewrite"])
    row["identity"]["rewrite"]["allowance_id"] = str(uuid4())
    row["input_hash"] = manuscripts.accepted_input_hash(row["identity"])
    with pytest.raises(IntegrityError) as caught, transaction.atomic():
        Manuscript.objects.create(**row)
    assert_database_refusal(caught, "23514", "editorial_manuscript_rewrite_pin")
    assert Manuscript.objects.count() == 1
