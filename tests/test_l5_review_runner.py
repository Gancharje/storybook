"""Registered L5 review and bounded revision, using only scripted settlements."""

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from threading import Event

import pytest
from django.core.management import call_command
from django.db import connection

from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.test_editorial_corrections import apply, flag
from tests.test_gateway_completer import Scripted
from tests.test_gateway_transport import answer
from tests.test_interview_kit import book as book
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_jobs_support import in_background
from tests.test_l5_manuscript import reviewed
from tests.test_l5_manuscript import writing_job as writing_job
from tests.test_l5_plan_persistence import prepared as prepared
from tests.test_l5_plan_persistence import ready
from tests.test_l5_plan_runner import WorkerDied, reclaim, reply, scripted_handler
from tests.test_l5_plan_runner import no_broker as no_broker
from tests.test_l5_review_lineage import critical, resolve_block
from tests.test_l5_review_lineage import draft_manuscript as draft_manuscript
from tests.test_l5_review_validation import issue, response
from travelbook.catalog.models import Component
from travelbook.editorial import l5_review, l5_review_job, manuscripts, plans, reviews, snapshot
from travelbook.editorial.models import Manuscript, ManuscriptReview, RewriteAllowance
from travelbook.gateway import budget, runtime
from travelbook.gateway.budget import BudgetGuard
from travelbook.gateway.models import ModelCall
from travelbook.jobs import clock, registry, runner
from travelbook.jobs import services as jobs
from travelbook.jobs.models import Job

pytestmark = [pytest.mark.django_db(transaction=True), runs_the_handler]


def queued(draft):
    job, made = reviews.enqueue(draft.trip, manuscript_id=draft.pk)
    assert made
    return job


def calls(job):
    return ModelCall.objects.filter(job_id=job.pk).order_by("attempt")


def test_review_runner_registered_deduplicates_and_accepts(draft_manuscript, monkeypatch):
    draft = draft_manuscript
    assert registry.handler_for("l5_review") is l5_review_job.handler
    job = queued(draft)
    same, made = reviews.enqueue(draft.trip, manuscript_id=draft.pk)
    assert not made and same.pk == job.pk
    script = Scripted(answer("not JSON"), reply(response()))
    scripted_handler(monkeypatch, script)
    assert runner.execute(job.pk) == "succeeded"
    record = reviews.current(draft)
    assert record is not None
    assert record.identity == job.payload
    assert record.response_digest == calls(job).last().response_digest
    assert record.model_call_id == calls(job).last().pk
    assert len(script.requests) == calls(job).count() == 2
    assert calls(job).first().request_fingerprint == record.identity["request_fingerprint"]
    assert resolve_block(draft).ok
    job.refresh_from_db()
    assert job.result["state"] == "review_clear"
    assert job.result["human_approval"] is False


@pytest.mark.parametrize("after", ["checkpoint", "publication"])
def test_review_reclaim_authenticates_checkpoint_or_publication(
    draft_manuscript, monkeypatch, after
):
    job = queued(draft_manuscript)
    script = Scripted(reply(response()))
    scripted_handler(monkeypatch, script)
    apply = reviews.apply_checkpoint

    def die(acquisition, identity):
        assert not connection.in_atomic_block
        assert Job.objects.get(pk=job.pk).result[reviews.CHECKPOINT]["output"] == response()
        if after == "publication":
            apply(acquisition, identity)
        raise WorkerDied

    with monkeypatch.context() as crashing:
        crashing.setattr(reviews, "apply_checkpoint", die)
        with pytest.raises(WorkerDied):
            runner.execute(job.pk)
    assert ManuscriptReview.objects.count() == (after == "publication")
    reclaim(job, monkeypatch)
    original = runtime.text_budget
    monkeypatch.setattr(
        runtime,
        "text_budget",
        lambda op: replace(original(op), context_tokens=1) if op == "l5_review" else original(op),
    )
    same, made = reviews.enqueue(draft_manuscript.trip, manuscript_id=draft_manuscript.pk)
    assert not made and same.pk == job.pk
    assert runner.execute(job.pk) == "succeeded"
    assert len(script.requests) == calls(job).count() == 1
    assert ManuscriptReview.objects.count() == 1


@pytest.mark.parametrize("damage", ["output", "digest", "call", "pending"])
def test_review_checkpoint_refuses_substitution(draft_manuscript, monkeypatch, damage):
    job = queued(draft_manuscript)
    script = Scripted(reply(response()))
    scripted_handler(monkeypatch, script)

    def die(*args):
        raise WorkerDied

    with monkeypatch.context() as crashing:
        crashing.setattr(reviews, "apply_checkpoint", die)
        with pytest.raises(WorkerDied):
            runner.execute(job.pk)
    stored = Job.objects.get(pk=job.pk).result
    cp = stored[reviews.CHECKPOINT]
    if damage == "output":
        cp["output"]["summary"] = "Different accepted-looking review."
        cp["response_digest"] = runtime.response_digest(cp["output"])
    elif damage == "digest":
        cp["response_digest"] = "a" * 64
    elif damage == "call":
        cp["model_call_ids"] = draft_manuscript.checkpoints[0]["model_call_ids"]
    else:
        stored[reviews.PENDING]["request_fingerprint"] = "b" * 64
    Job.objects.filter(pk=job.pk).update(result=stored)
    reclaim(job, monkeypatch)
    assert runner.execute(job.pk) == "failed"
    job.refresh_from_db()
    assert (
        job.error_code
        == {
            "output": "invalid_response_digest",
            "digest": "invalid_response_digest",
            "call": "invalid_call_provenance",
            "pending": "invalid_review_checkpoint",
        }[damage]
    )
    assert len(script.requests) == calls(job).count() == 1
    assert not ManuscriptReview.objects.exists()


def test_review_settlement_gap_requires_explicit_budget_accept(draft_manuscript, monkeypatch):
    job = queued(draft_manuscript)
    script = Scripted(reply(response()), reply(response()))
    scripted_handler(monkeypatch, script)

    def die(*args):
        raise WorkerDied

    with monkeypatch.context() as crashing:
        crashing.setattr(reviews, "checkpoint", die)
        with pytest.raises(WorkerDied):
            runner.execute(job.pk)
    reclaim(job, monkeypatch)
    assert runner.execute(job.pk) == "paused"
    job.refresh_from_db()
    assert "budget_accept" in job.reason
    assert len(script.requests) == calls(job).count() == 1
    call_command("budget_accept", str(calls(job).get().pk), reason="Synthetic lost review")
    jobs.resume(draft_manuscript.trip, job.pk)
    assert runner.execute(job.pk) == "succeeded"
    assert len(script.requests) == calls(job).count() == 2


def test_review_no_fit_and_competing_unfinished_job_are_unpaid(draft_manuscript, monkeypatch):
    draft = draft_manuscript
    first = queued(draft)
    identity = {**first.payload, "context_tokens": 999999}
    duplicate = Job.objects.create(
        trip=draft.trip,
        revision=first.revision,
        operation=first.operation,
        input_hash=jobs.input_hash(identity),
        prompt_version=first.prompt_version,
        config_version=first.config_version,
        payload=identity,
        max_attempts=3,
    )
    script = Scripted()
    scripted_handler(monkeypatch, script)
    assert runner.execute(duplicate.pk) == "failed"
    duplicate.refresh_from_db()
    assert duplicate.error_code == "busy"
    original = runtime.text_budget
    monkeypatch.setattr(
        runtime,
        "text_budget",
        lambda op: replace(original(op), context_tokens=1) if op == "l5_review" else original(op),
    )
    assert runner.execute(first.pk) == "failed"
    first.refresh_from_db()
    assert first.error_code == "no_fit"
    assert not script.requests and not calls(first).exists() and not calls(duplicate).exists()


def test_review_expiry_after_reservation_rolls_back(draft_manuscript, monkeypatch):
    job = queued(draft_manuscript)
    script = Scripted()
    scripted_handler(monkeypatch, script)
    reserve = BudgetGuard.reserve
    injected = []

    def expire(guard, call):
        reserve(guard, call)
        assert call.reserved_at is not None
        expired = Job.objects.get(pk=job.pk).lease_expires_at + timedelta(seconds=1)
        injected.append(expired)
        monkeypatch.setattr(clock, "now", lambda: expired)

    monkeypatch.setattr(BudgetGuard, "reserve", expire)
    assert runner.execute(job.pk) == "fenced"
    assert injected and not script.requests and not calls(job).exists()
    assert not ManuscriptReview.objects.exists()


def test_review_expiry_during_publication_preserves_checkpoint(draft_manuscript, monkeypatch):
    job = queued(draft_manuscript)
    script = Scripted(reply(response()))
    scripted_handler(monkeypatch, script)
    create = ManuscriptReview.objects.create

    def expire(**fields):
        record = create(**fields)
        expired = Job.objects.get(pk=job.pk).lease_expires_at + timedelta(seconds=1)
        monkeypatch.setattr(clock, "now", lambda: expired)
        return record

    with monkeypatch.context() as scoped:
        scoped.setattr(ManuscriptReview.objects, "create", expire)
        assert runner.execute(job.pk) == "fenced"
    assert not ManuscriptReview.objects.exists()
    assert Job.objects.get(pk=job.pk).result[reviews.CHECKPOINT]["output"] == response()
    reclaim(job, monkeypatch)
    assert runner.execute(job.pk) == "succeeded"
    assert len(script.requests) == calls(job).count() == 1


@pytest.mark.parametrize("unchanged", [False, True])
def test_one_rewrite_then_fresh_review(draft_manuscript, monkeypatch, unchanged):
    draft = draft_manuscript
    job = queued(draft)
    raw = deepcopy(draft.checkpoints[0]["output"])
    if not unchanged:
        raw["blocks"][0]["text"] = "A grounded replacement."
    script = Scripted(reply(critical(draft)), reply(raw), reply(response()))
    scripted_handler(monkeypatch, script)
    assert runner.execute(job.pk) == "succeeded"
    job.refresh_from_db()
    assert job.result["state"] == "rewriting"
    rewrite = Job.objects.get(pk=job.result["rewrite_job_id"])
    allowance = RewriteAllowance.objects.get()
    assert rewrite.payload == allowance.writing_identity
    assert not resolve_block(draft).ok
    assert runner.execute(rewrite.pk) == "succeeded"
    rewrite.refresh_from_db()
    replacement = Manuscript.objects.get(pk=rewrite.result["manuscript_id"])
    assert replacement.version == draft.version + 1
    assert not resolve_block(replacement).ok
    again = Job.objects.get(pk=rewrite.result["review_job_id"])
    assert runner.execute(again.pk) == "succeeded"
    again.refresh_from_db()
    assert again.result["state"] == ("blocked" if unchanged else "review_clear")
    assert resolve_block(replacement).ok is not unchanged
    assert RewriteAllowance.objects.count() == 1
    assert ManuscriptReview.objects.count() == 2
    assert len(script.requests) == 3
    assert Job.objects.filter(operation="l5_write", payload__has_key="rewrite").count() == 1


def test_concurrent_round_allocation_reuses_same_job(draft_manuscript):
    record = reviewed(draft_manuscript, critical(draft_manuscript))
    assert not RewriteAllowance.objects.exists()

    def allocate():
        row, made = manuscripts.enqueue_rewrite(draft_manuscript.trip, review_id=record.pk)
        return row.pk, made

    one, two = in_background(allocate), in_background(allocate)
    for worker in (one, two):
        worker.join(10)
        assert not worker.is_alive()
        assert isinstance(worker.outcome, tuple)
    assert one.outcome[0] == two.outcome[0]
    assert {one.outcome[1], two.outcome[1]} == {True, False}
    assert RewriteAllowance.objects.count() == 1


def test_rewrite_preflights_prospective_review_before_purchase(draft_manuscript, monkeypatch):
    draft = draft_manuscript
    job = queued(draft)
    script = Scripted(reply(critical(draft)))
    scripted_handler(monkeypatch, script)
    original = runtime.text_budget
    # The actual short draft fits, but the schema-bounded future manuscript does not.
    prompt = l5_review.build_prompt(draft)
    size = runtime.check_text_request(prompt, response_format=l5_review.REQUEST_FORMAT)
    monkeypatch.setattr(
        runtime,
        "text_budget",
        lambda op: (
            replace(original(op), context_tokens=size + 1024) if op == "l5_review" else original(op)
        ),
    )
    assert runner.execute(job.pk) == "succeeded"
    job.refresh_from_db()
    assert job.result["state"] == "blocked" and job.result["blocker"] == "no_fit"
    assert ManuscriptReview.objects.get().acceptance["blocked"]
    assert not RewriteAllowance.objects.exists()
    assert len(script.requests) == 1
    assert not resolve_block(draft).ok


def test_review_rechecks_lifecycle_after_transport(draft_manuscript, monkeypatch):
    draft = draft_manuscript
    job = queued(draft)

    class RejectingTransport(Scripted):
        def complete(self, request):
            assert not connection.in_atomic_block
            Component.objects.filter(pk=draft.blocks.get().component_id).update(active=False)
            return super().complete(request)

    script = RejectingTransport(reply(response()))
    scripted_handler(monkeypatch, script)
    assert runner.execute(job.pk) == "stale"
    assert len(script.requests) == calls(job).count() == 1
    assert not ManuscriptReview.objects.exists()
    assert not resolve_block(draft).ok


def test_review_settlement_between_accepted_and_count_refuses_second_payment(
    draft_manuscript, monkeypatch
):
    draft = draft_manuscript
    job = queued(draft)
    old = runner.claim(job.pk, "predecessor")
    assert old is not None
    _, _, prompt = reviews.prepare(old, job.payload)
    entered, release = Event(), Event()

    class HeldTransport(Scripted):
        def complete(self, request):
            assert not connection.in_atomic_block
            entered.set()
            assert release.wait(10)
            return super().complete(request)

    first = HeldTransport(reply(response()))
    predecessor = scripted_handler(monkeypatch, first)

    def pay():
        with l5_review.request_frame():
            return predecessor(
                prompt,
                trip=draft.trip,
                job=old,
                schema="l5_review",
                still_held=lambda acquisition: reviews.before_attempt(
                    acquisition, job.payload, prompt
                ),
            )

    worker = in_background(pay)
    try:
        assert entered.wait(10)
        assert calls(job).get().status == "prepared"
        reclaim(job, monkeypatch)
        successor = Scripted()
        scripted_handler(monkeypatch, successor)
        accepted = budget.accepted
        interleaved = []

        def settle_between_reads(*args, **kwargs):
            found = accepted(*args, **kwargs)
            if not interleaved:
                assert found is None
                release.set()
                worker.join(10)
                assert not worker.is_alive() and worker.outcome.data == response()
                assert calls(job).get().status == "succeeded"
                interleaved.append(True)
            return found

        monkeypatch.setattr(budget, "accepted", settle_between_reads)
        assert runner.execute(job.pk, token="successor") == "paused"
        assert interleaved == [True]
        job.refresh_from_db()
        assert "budget_accept" in job.reason
        assert not successor.requests
        assert calls(job).count() == 1
        assert not ManuscriptReview.objects.exists()
    finally:
        release.set()
        worker.join(10)


def test_review_repeated_critical_finding_ends_loop(draft_manuscript, monkeypatch):
    draft = draft_manuscript
    job = queued(draft)
    raw = deepcopy(draft.checkpoints[0]["output"])
    raw["blocks"][0]["text"] = "Changed but still unsupported."
    script = Scripted(reply(critical(draft)), reply(raw), reply(critical(draft)))
    scripted_handler(monkeypatch, script)
    assert runner.execute(job.pk) == "succeeded"
    job.refresh_from_db()
    writing = Job.objects.get(pk=job.result["rewrite_job_id"])
    assert runner.execute(writing.pk) == "succeeded"
    writing.refresh_from_db()
    re_review = Job.objects.get(pk=writing.result["review_job_id"])
    assert runner.execute(re_review.pk) == "succeeded"
    re_review.refresh_from_db()
    assert re_review.result["state"] == "blocked"
    assert re_review.result["blocker"] == "unresolved_issues"
    assert RewriteAllowance.objects.count() == 1
    assert len(script.requests) == 3
    assert not resolve_block(Manuscript.objects.get(pk=writing.result["manuscript_id"])).ok


def test_rewrite_rechecks_future_review_capacity_after_enqueue(draft_manuscript, monkeypatch):
    draft = draft_manuscript
    job = queued(draft)
    script = Scripted(reply(critical(draft)))
    scripted_handler(monkeypatch, script)
    assert runner.execute(job.pk) == "succeeded"
    job.refresh_from_db()
    rewrite = Job.objects.get(pk=job.result["rewrite_job_id"])
    allowance = RewriteAllowance.objects.get()
    original = runtime.text_budget
    monkeypatch.setattr(
        runtime,
        "text_budget",
        lambda op: replace(original(op), context_tokens=1) if op == "l5_review" else original(op),
    )
    assert runner.execute(rewrite.pk) == "failed"
    rewrite.refresh_from_db()
    assert rewrite.error_code == "no_fit"
    assert not calls(rewrite).exists() and len(script.requests) == 1
    assert RewriteAllowance.objects.get().pk == allowance.pk
    assert Manuscript.objects.count() == 1


def queued_replacement(draft, monkeypatch):
    job = queued(draft)
    raw = deepcopy(draft.checkpoints[0]["output"])
    raw["blocks"][0]["text"] = "A grounded replacement."
    script = Scripted(reply(critical(draft)), reply(raw), reply(response()))
    scripted_handler(monkeypatch, script)
    assert runner.execute(job.pk) == "succeeded"
    job.refresh_from_db()
    return job, Job.objects.get(pk=job.result["rewrite_job_id"]), script


@pytest.mark.parametrize("loss", ["expiry", "cancel", "reuse"])
def test_replacement_successor_requires_live_writing_acquisition(
    draft_manuscript, monkeypatch, loss
):
    draft = draft_manuscript
    _, writing, script = queued_replacement(draft, monkeypatch)
    publish = manuscripts.publish
    prepare = manuscripts.prepare

    def lose(acquisition):
        if loss == "cancel":
            jobs.cancel(draft.trip, acquisition.pk)
        else:
            expires = Job.objects.get(pk=acquisition.pk).lease_expires_at
            monkeypatch.setattr(clock, "now", lambda: expires + timedelta(seconds=1))

    def stop_after_publication(acquisition, identity):
        result = publish(acquisition, identity)
        assert not connection.in_atomic_block
        if loss == "reuse":
            raise WorkerDied
        lose(acquisition)
        return result

    with monkeypatch.context() as scoped:
        scoped.setattr(manuscripts, "publish", stop_after_publication)
        if loss == "reuse":
            with pytest.raises(WorkerDied):
                runner.execute(writing.pk)
        else:
            assert runner.execute(writing.pk) == "fenced"
    if loss == "reuse":
        reclaim(writing, monkeypatch)

        def stop_after_reuse(acquisition, identity):
            result = prepare(acquisition, identity)
            assert result[1] is not None
            lose(acquisition)
            return result

        monkeypatch.setattr(manuscripts, "prepare", stop_after_reuse)
        assert runner.execute(writing.pk) == "fenced"
    assert Manuscript.objects.count() == 2
    assert Job.objects.filter(operation="l5_review").count() == 1
    assert RewriteAllowance.objects.count() == 1
    assert len(script.requests) == 2


def test_recover_parent_transition_after_successor_published(draft_manuscript, monkeypatch):
    draft = draft_manuscript
    job = queued(draft)
    raw = deepcopy(draft.checkpoints[0]["output"])
    raw["blocks"][0]["text"] = "A grounded replacement."
    script = Scripted(reply(critical(draft)), reply(raw), reply(response()))
    scripted_handler(monkeypatch, script)
    advance = reviews.advance

    def die(acquisition, identity, record):
        result = advance(acquisition, identity, record)
        durable = Job.objects.get(pk=job.pk).result["rewrite_job_id"]
        assert durable == result["rewrite_job_id"]
        assert runner.execute(durable) == "succeeded"
        raise WorkerDied

    with monkeypatch.context() as scoped:
        scoped.setattr(reviews, "advance", die)
        with pytest.raises(WorkerDied):
            runner.execute(job.pk)
    job.refresh_from_db()
    successor = job.result["rewrite_job_id"]
    assert manuscripts.current(draft.trip).pk != draft.pk
    reclaim(job, monkeypatch)
    assert runner.execute(job.pk) == "succeeded"
    job.refresh_from_db()
    assert job.result["rewrite_job_id"] == successor
    assert job.result["state"] == "rewriting"
    assert RewriteAllowance.objects.count() == 1
    assert len(script.requests) == 2
    writing = Job.objects.get(pk=successor)
    assert runner.execute(writing.result["review_job_id"]) == "succeeded"
    assert len(script.requests) == 3


@pytest.mark.parametrize("boundary", ["publication", "enqueue", "transition"])
def test_recover_replacement_transition(draft_manuscript, monkeypatch, boundary):
    _, writing, script = queued_replacement(draft_manuscript, monkeypatch)
    publish = manuscripts.publish
    enqueue = reviews.enqueue
    schedule = reviews.schedule_replacement_review

    def die_after_publish(*args, **kwargs):
        publish(*args, **kwargs)
        raise WorkerDied

    def die_after_enqueue(*args, **kwargs):
        enqueue(*args, **kwargs)
        raise WorkerDied

    def die_after_transition(*args, **kwargs):
        result = schedule(*args, **kwargs)
        assert runner.execute(result["review_job_id"]) == "succeeded"
        raise WorkerDied

    with monkeypatch.context() as scoped:
        if boundary == "publication":
            scoped.setattr(manuscripts, "publish", die_after_publish)
        elif boundary == "enqueue":
            scoped.setattr(reviews, "enqueue", die_after_enqueue)
        else:
            scoped.setattr(reviews, "schedule_replacement_review", die_after_transition)
        with pytest.raises(WorkerDied):
            runner.execute(writing.pk)
    assert Manuscript.objects.count() == 2
    expected = 2 if boundary == "transition" else 1
    assert Job.objects.filter(operation="l5_review").count() == expected
    reclaim(writing, monkeypatch)
    assert runner.execute(writing.pk) == "succeeded"
    writing.refresh_from_db()
    assert Job.objects.filter(operation="l5_review").count() == 2
    if boundary != "transition":
        assert runner.execute(writing.result["review_job_id"]) == "succeeded"
    else:
        assert Job.objects.get(pk=writing.result["review_job_id"]).status == "succeeded"
    assert len(script.requests) == 3
    assert RewriteAllowance.objects.count() == 1


def test_competing_review_cannot_take_unfinished_accepted_transition(draft_manuscript, monkeypatch):
    draft = draft_manuscript
    job = queued(draft)
    script = Scripted(reply(critical(draft)))
    scripted_handler(monkeypatch, script)

    def die(*args):
        raise WorkerDied

    with monkeypatch.context() as scoped:
        scoped.setattr(reviews, "advance", die)
        with pytest.raises(WorkerDied):
            runner.execute(job.pk)
    assert ManuscriptReview.objects.filter(job_id=job.pk).exists()
    assert not RewriteAllowance.objects.exists()
    identity = {**job.payload, "context_tokens": 999999}
    rival = Job.objects.create(
        trip=draft.trip,
        revision=job.revision,
        operation=job.operation,
        input_hash=jobs.input_hash(identity),
        prompt_version=job.prompt_version,
        config_version=job.config_version,
        payload=identity,
        max_attempts=3,
    )
    assert runner.execute(rival.pk) == "failed"
    rival.refresh_from_db()
    assert rival.error_code == "busy"
    assert not calls(rival).exists() and not RewriteAllowance.objects.exists()
    reclaim(job, monkeypatch)
    assert runner.execute(job.pk) == "succeeded"
    assert RewriteAllowance.objects.count() == 1
    assert len(script.requests) == 1


def test_multiunit_rewrite_recovers_shared_and_unaffected_protection(prepared, book, monkeypatch):
    trip, _, document = prepared
    document = deepcopy(document)
    first = document["units"][0]
    shared = first["texts"][0]["source_refs"][0]
    optional = book.remember("A stone.").original_answer_refs[0]
    unaffected = book.remember("I recall a bell.").original_answer_refs[0]
    for source in (shared, unaffected):
        apply(trip, flag(trip, source, "protect", True))
    kept = snapshot.materialize(trip)
    first["source_refs"].append(optional)
    first["texts"][0]["source_refs"].append(optional)
    second = deepcopy(first)
    second["local_id"] = "other"
    second["texts"][0].update(local_id="other_story", scope_ref="unit:other")
    third = deepcopy(first)
    third.update(local_id="kept", source_refs=[unaffected])
    third["scope_ref"] = "funnel:trip_context"
    third["texts"][0].update(
        local_id="kept_story",
        subject_ref="funnel:trip_context",
        scope_ref="unit:kept",
        source_refs=[unaffected],
    )
    document["units"][1:1] = [second, third]
    planned, identity, _ = ready((trip, kept, document))
    plan = plans.apply_checkpoint(planned, identity)

    def written(unit, source, text):
        return {
            "unit_ref": f"unit:{unit['local_id']}",
            "blocks": [
                {
                    "spec_local_id": unit["texts"][0]["local_id"],
                    "text": text,
                    "source_refs": [source],
                    "visual_links": [],
                    "exact_quote": False,
                }
            ],
        }

    a = written(first, shared, "I waited.")
    b = written(second, shared, "The wait continued.")
    c = written(third, unaffected, "I recall a bell.")
    initial, made = manuscripts.enqueue(trip, plan_id=plan.pk)
    assert made
    scripted_handler(monkeypatch, Scripted(reply(a), reply(b), reply(c)))
    assert runner.execute(initial.pk) == "succeeded"
    draft = manuscripts.current(trip)
    findings = response(
        *[
            issue("unsupported_fact", unit=row["unit_ref"], spec=row["blocks"][0]["spec_local_id"])
            for row in (a, b)
        ]
    )
    corrected = written(first, optional, "A stone.")
    omitted = written(second, optional, "Another stone.")
    repaired = written(second, shared, "A remembered wait.")
    altered = written(third, unaffected, "A different bell.")
    script = Scripted(
        reply(findings),
        reply(corrected),
        reply(omitted),
        reply(repaired),
        reply(altered),
        reply(c),
        reply(response()),
    )
    scripted_handler(monkeypatch, script)
    review = queued(draft)
    assert runner.execute(review.pk) == "succeeded"
    review.refresh_from_db()
    writing = Job.objects.get(pk=review.result["rewrite_job_id"])
    checkpoint = manuscripts.checkpoint

    def die(*args, **kwargs):
        checkpoint(*args, **kwargs)
        raise WorkerDied

    with monkeypatch.context() as scoped:
        scoped.setattr(manuscripts, "checkpoint", die)
        with pytest.raises(WorkerDied):
            runner.execute(writing.pk)
    assert Job.objects.get(pk=writing.pk).result[manuscripts.CHECKPOINT][0]["output"] == corrected
    reclaim(writing, monkeypatch)
    assert runner.execute(writing.pk) == "succeeded"
    writing.refresh_from_db()
    replacement = Manuscript.objects.get(pk=writing.result["manuscript_id"])
    assert [row["output"] for row in replacement.checkpoints[:3]] == [corrected, repaired, c]
    assert runner.execute(writing.result["review_job_id"]) == "succeeded"
    assert not reviews.current(replacement).acceptance["blocked"]
    assert RewriteAllowance.objects.count() == 1
    assert len(script.requests) == 7
    assert ModelCall.objects.filter(job_id=writing.pk, status="failed").count() == 2
