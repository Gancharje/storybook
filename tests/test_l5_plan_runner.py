"""Batch D: the registered runner over scripted responses, never a live call."""

import json
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from threading import Event

import pytest
from django.core.management import call_command
from django.db import connection, transaction

from tests.l1 import move_on
from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.test_gateway_completer import SNAPSHOT, Scripted
from tests.test_gateway_transport import answer
from tests.test_interview_kit import PHOTOS
from tests.test_interview_kit import book as book
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_jobs_support import in_background
from tests.test_l5_plan_persistence import prepared as prepared
from travelbook.core.errors import ApiError
from travelbook.editorial import l5_job, plans
from travelbook.editorial.models import EditorialPlan, EditorialUnit
from travelbook.gateway import budget, limiter, runtime
from travelbook.gateway.budget import BudgetGuard, Caps
from travelbook.gateway.completer import make_completer
from travelbook.gateway.interface import response_format
from travelbook.gateway.models import BudgetLedger, ModelCall
from travelbook.gateway.transport import Request, Usage, messages
from travelbook.jobs import clock, reconcile, registry, runner, tasks
from travelbook.jobs import services as jobs
from travelbook.jobs.models import Job
from travelbook.trips import corpus as trip_corpus

pytestmark = [pytest.mark.django_db(transaction=True), runs_the_handler]


@pytest.fixture(autouse=True)
def no_broker(monkeypatch, settings):
    settings.LLM_MODE = "offline"
    settings.MAX_LLM_ATTEMPTS = 2
    settings.JOBS_MAX_ATTEMPTS = 3
    monkeypatch.setattr(tasks, "deliver", lambda _id: None)


def reply(output):
    return answer(json.dumps(output), usage=Usage(1000, 200))


def scripted_handler(monkeypatch, transport, *, cap=Decimal("1.00"), gate=None):
    # A finite synthetic project cap is required even with scripted transport.
    # No settings or live credentials authorize these test-only reservations.
    guard = BudgetGuard(
        caps=Caps(
            project_usd=cap,
            development_usd=None,
            max_calls=None,
            max_tokens=None,
            stage_usd=None,
        )
    )
    complete = make_completer(transport=transport, guard=guard, limiter=gate)
    monkeypatch.setattr(runtime, "default_completer", lambda: complete)
    return complete


def queued(prepared):
    trip, kept, _ = prepared
    job, made = plans.enqueue(trip, expected_revision=kept.revision.number)
    assert made
    assert job.payload == plans.identity_of(kept)
    return job


def calls(job):
    return ModelCall.objects.filter(job=job).order_by("created_at", "attempt")


def no_publication():
    assert not EditorialPlan.objects.exists()
    assert not EditorialUnit.objects.exists()


def test_registered_runner_uses_complete_identity_and_reuses_duplicate(prepared, monkeypatch):
    trip, kept, output = prepared
    assert registry.handler_for("l5_plan") is l5_job.handler
    job = queued(prepared)
    same, made = plans.enqueue(trip, expected_revision=job.revision)
    assert not made and same.pk == job.pk
    script = Scripted(reply(output))
    scripted_handler(monkeypatch, script)
    assert runner.execute(job.pk) == "succeeded"
    plan = plans.current(trip)
    assert plan.snapshot_id == kept.pk and plan.identity == job.payload
    assert plan.document == output
    job.refresh_from_db()
    assert job.result["plan_id"] == str(plan.pk)
    assert runner.execute(job.pk) is None
    assert len(script.requests) == calls(job).count() == 1
    assert BudgetLedger.objects.get().paid_attempts == 1


def test_competing_deliveries_only_one_worker_buys_the_plan(prepared, monkeypatch):
    _, _, output = prepared
    job = queued(prepared)
    entered, release = Event(), Event()

    class HeldTransport(Scripted):
        def complete(self, request):
            assert not connection.in_atomic_block
            entered.set()
            assert release.wait(10)
            return super().complete(request)

    script = HeldTransport(reply(output))
    scripted_handler(monkeypatch, script)
    winner = in_background(lambda: runner.execute(job.pk, token="winner"))
    try:
        assert entered.wait(10)
        loser = in_background(lambda: runner.execute(job.pk, token="loser"))
        loser.join(10)
        assert not loser.is_alive() and loser.outcome is None
    finally:
        release.set()
        winner.join(10)
    assert not winner.is_alive() and winner.outcome == "succeeded"
    assert len(script.requests) == calls(job).count() == 1
    assert BudgetLedger.objects.get().paid_attempts == 1
    assert EditorialPlan.objects.count() == 1


class WorkerDied(BaseException):
    """Simulate a process exit, not a handled application failure."""


def reclaim(job, monkeypatch):
    job.refresh_from_db()
    assert job.status == "running"
    expired = job.lease_expires_at + timedelta(seconds=1)
    monkeypatch.setattr(clock, "now", lambda: expired)
    assert reconcile.reconcile(now=expired)["requeued"] >= 1
    job.refresh_from_db()
    assert job.status == "queued"


@pytest.mark.parametrize("after", ("checkpoint", "publication"))
def test_reclaim_reuses_committed_checkpoint_or_plan(prepared, monkeypatch, after):
    _, _, output = prepared
    job = queued(prepared)
    script = Scripted(reply(output))
    scripted_handler(monkeypatch, script)
    apply = plans.apply_checkpoint

    def die(acquisition, identity):
        assert not connection.in_atomic_block
        assert Job.objects.get(pk=job.pk).result[plans.CHECKPOINT]["output"] == output
        if after == "publication":
            apply(acquisition, identity)
        raise WorkerDied

    with monkeypatch.context() as crashing:
        crashing.setattr(plans, "apply_checkpoint", die)
        with pytest.raises(WorkerDied):
            runner.execute(job.pk, token="crashed")
    assert EditorialPlan.objects.count() == (after == "publication")
    reclaim(job, monkeypatch)
    assert runner.execute(job.pk, token="reclaimer") == "succeeded"
    assert len(script.requests) == calls(job).count() == 1
    assert BudgetLedger.objects.get().paid_attempts == 1
    assert EditorialPlan.objects.get().document == output


def test_uncheckpointed_accepted_call_pauses_until_explicit_paid_retry(prepared, monkeypatch):
    trip, _, output = prepared
    job = queued(prepared)
    script = Scripted(reply(output), reply(output))
    scripted_handler(monkeypatch, script)

    def die(*_args):
        raise WorkerDied

    with monkeypatch.context() as crashing:
        crashing.setattr(plans, "checkpoint", die)
        with pytest.raises(WorkerDied):
            runner.execute(job.pk, token="crashed")
    job.refresh_from_db()
    assert not job.result
    no_publication()
    accepted = calls(job).get(status="succeeded")
    assert accepted.response_digest == runtime.response_digest(output)
    reclaim(job, monkeypatch)
    assert runner.execute(job.pk, token="reclaimer") == "paused"
    job.refresh_from_db()
    assert "budget_accept" in job.reason
    assert len(script.requests) == calls(job).count() == 1
    assert BudgetLedger.objects.get().paid_attempts == 1
    call_command("budget_accept", str(accepted.pk), reason="Synthetic lost response")
    jobs.resume(trip, job.pk)
    assert runner.execute(job.pk, token="authorized-retry") == "succeeded"
    assert len(script.requests) == calls(job).count() == 2
    assert BudgetLedger.objects.get().paid_attempts == 2
    assert EditorialPlan.objects.get().model_call_ids == [str(calls(job).last().pk)]


@pytest.mark.parametrize("damage", ("lease", "corpus", "revision", "road"))
@pytest.mark.parametrize("invalid", (False, True), ids=("accepted", "repair"))
def test_mid_call_change_blocks_publication_and_any_repair(prepared, monkeypatch, damage, invalid):
    trip, _, output = prepared
    job = queued(prepared)

    class ChangingTransport(Scripted):
        def complete(self, request):
            assert not connection.in_atomic_block
            if damage == "lease":
                acquired = Job.objects.get(pk=job.pk)
                expired = acquired.lease_expires_at + timedelta(seconds=1)
                monkeypatch.setattr(clock, "now", lambda: expired)
            elif damage == "corpus":
                with transaction.atomic():
                    type(trip).objects.select_for_update().get(pk=trip.pk)
                    trip_corpus.changed(trip)
            elif damage == "revision":
                move_on(trip)
            else:
                monkeypatch.setattr(runtime, "mode", lambda: "live")
            return super().complete(request)

    first = answer("not JSON", usage=Usage(1000, 200)) if invalid else reply(output)
    script = ChangingTransport(first, reply(output))
    scripted_handler(monkeypatch, script)
    assert runner.execute(job.pk) == ("fenced" if damage == "lease" else "stale")
    assert len(script.requests) == calls(job).count() == 1
    assert BudgetLedger.objects.get().paid_attempts == 1
    no_publication()
    job.refresh_from_db()
    assert plans.CHECKPOINT not in job.result


def test_stale_after_checkpoint_rolls_back_publication(prepared, monkeypatch):
    trip, _, output = prepared
    job = queued(prepared)
    script = Scripted(reply(output))
    scripted_handler(monkeypatch, script)
    apply = plans.apply_checkpoint

    def changed(acquisition, identity):
        assert Job.objects.get(pk=job.pk).result[plans.CHECKPOINT]["output"] == output
        with transaction.atomic():
            type(trip).objects.select_for_update().get(pk=trip.pk)
            trip_corpus.changed(trip)
        return apply(acquisition, identity)

    monkeypatch.setattr(plans, "apply_checkpoint", changed)
    assert runner.execute(job.pk) == "stale"
    no_publication()
    assert len(script.requests) == calls(job).count() == 1


def test_oversize_input_never_reaches_gateway(prepared, monkeypatch):
    trip, kept, _ = prepared
    job = queued(prepared)
    script = Scripted()
    scripted_handler(monkeypatch, script)
    original = runtime.text_budget
    monkeypatch.setattr(
        runtime, "text_budget", lambda operation: replace(original(operation), context_tokens=1)
    )
    assert runner.execute(job.pk) == "failed"
    job.refresh_from_db()
    assert job.error_code == "no_fit"
    assert not script.requests and not calls(job).exists()
    assert not BudgetLedger.objects.exists()
    no_publication()
    with pytest.raises(ApiError) as caught:
        plans.enqueue(trip, expected_revision=kept.revision.number)
    assert caught.value.code == "no_fit"


@pytest.mark.parametrize(
    "cap,reason",
    (
        (None, "no project budget is configured"),
        (Decimal(0), "The budget has no room"),
    ),
    ids=("unset", "exhausted"),
)
def test_budget_refusal_pauses_without_transport(prepared, monkeypatch, cap, reason):
    job = queued(prepared)
    script = Scripted()
    scripted_handler(monkeypatch, script, cap=cap)
    assert runner.execute(job.pk) == "paused"
    job.refresh_from_db()
    assert reason in job.reason
    assert not script.requests
    call = calls(job).get()
    assert call.error_category == "budget" and call.reserved_at is None
    assert not BudgetLedger.objects.filter(paid_attempts__gt=0).exists()
    no_publication()


def test_fixed_response_format_across_enqueue_worker_and_consumer(prepared, monkeypatch):
    trip, kept, output = prepared
    with response_format({"type": "other"}):
        job = queued(prepared)
        prompt = plans.build_request(kept)
    assert job.payload["response_format"] == {"type": "json_object"}
    limits = prompt.text_budget
    expected = Request(
        model=limits.model,
        messages=tuple(messages(prompt.system, prompt.user)),
        max_output_tokens=limits.output_tokens,
        response_format=job.payload["response_format"],
    ).body()
    script = Scripted(reply(output))
    scripted_handler(monkeypatch, script)
    with response_format(None):
        assert runner.execute(job.pk) == "succeeded"
    assert json.dumps(script.requests[0].body()) == json.dumps(expected)
    with response_format({"type": "different"}):
        assert plans.identity_of(kept) == job.payload
        assert plans.current(trip).document == output
        with plans.consumption_guard(trip, EditorialPlan.objects.get().pk) as plan:
            assert plan.identity == job.payload


def test_blocked_snapshot_cannot_enqueue(book, settings, monkeypatch):
    settings.MODEL_CONFIG_PATH = SNAPSHOT
    settings.RUNWARE_MODEL_L5 = "deepseek:v4@flash"
    book.add_photos(PHOTOS[2])
    script = Scripted()
    scripted_handler(monkeypatch, script)
    with pytest.raises(ApiError) as caught:
        plans.enqueue(book.trip, expected_revision=book.trip.current_revision)
    assert caught.value.status == 409
    assert not Job.objects.filter(operation="l5_plan").exists()
    assert not ModelCall.objects.filter(operation="l5_plan").exists()
    assert not script.requests
    no_publication()


def test_runner_repairs_under_unchanged_fences_then_checkpoints_success(prepared, monkeypatch):
    _, _, output = prepared
    job = queued(prepared)
    script = Scripted(answer("not JSON", usage=Usage(1000, 200)), reply(output))
    scripted_handler(monkeypatch, script)
    assert runner.execute(job.pk) == "succeeded"
    failed, successful = list(calls(job))
    assert failed.status == "failed" and failed.response_digest == ""
    assert successful.status == "succeeded"
    assert successful.response_digest == runtime.response_digest(output)
    assert failed.request_fingerprint == successful.request_fingerprint
    assert EditorialPlan.objects.get().model_call_ids == [str(successful.pk)]
    assert all(call.reserved_at and call.settled_at for call in (failed, successful))
    ledger = BudgetLedger.objects.get()
    assert ledger.paid_attempts == 2
    assert ledger.spent_usd > 0 and ledger.reserved_usd == 0


def test_concurrent_enqueue_serializes_the_same_logical_job(prepared):
    trip, kept, _ = prepared

    def enqueue():
        fresh = type(trip).objects.get(pk=trip.pk)
        job, made = plans.enqueue(fresh, expected_revision=kept.revision.number)
        return job.pk, made

    first = in_background(enqueue)
    second = in_background(enqueue)
    first.join(10)
    second.join(10)
    assert not first.is_alive() and not second.is_alive()
    assert isinstance(first.outcome, tuple) and isinstance(second.outcome, tuple)
    assert first.outcome[0] == second.outcome[0]
    assert {first.outcome[1], second.outcome[1]} == {True, False}
    assert Job.objects.filter(operation="l5_plan").count() == 1
    assert not ModelCall.objects.filter(operation="l5_plan").exists()


@pytest.mark.parametrize("damage", ("lease", "corpus"))
def test_change_while_taking_limiter_place_prevents_reservation(prepared, monkeypatch, damage):
    trip, _, output = prepared
    job = queued(prepared)
    gate = limiter.Limiter(vision=1, text=2, art=1)
    script = Scripted(reply(output))
    scripted_handler(monkeypatch, script, gate=gate)
    take = limiter._take
    observed = []

    def delayed_take(*args):
        # The former fence callback ran before this database operation.
        # Complete the take, then change the input before admission resumes.
        expiry = take(*args)
        acquired = Job.objects.get(pk=job.pk)
        assert acquired.status == "running"
        assert not connection.in_atomic_block
        if damage == "lease":
            expired = acquired.lease_expires_at + timedelta(seconds=1)
            monkeypatch.setattr(clock, "now", lambda: expired)
        else:
            with transaction.atomic():
                type(trip).objects.select_for_update().get(pk=trip.pk)
                trip_corpus.changed(trip)
        observed.append(damage)
        return expiry

    monkeypatch.setattr(limiter, "_take", delayed_take)
    assert runner.execute(job.pk) == ("fenced" if damage == "lease" else "stale")
    assert observed == [damage]
    assert not calls(job).exists() and not script.requests
    assert not BudgetLedger.objects.filter(paid_attempts__gt=0).exists()
    assert gate.in_flight("text") == 0
    no_publication()


def test_expiry_during_reservation_rolls_back_before_transport(prepared, monkeypatch):
    _, _, output = prepared
    job = queued(prepared)
    script = Scripted(reply(output))
    scripted_handler(monkeypatch, script)
    reserve = BudgetGuard.reserve

    def expire(guard, call):
        reserve(guard, call)
        assert call.reserved_at is not None
        acquired = Job.objects.get(pk=job.pk)
        expired = acquired.lease_expires_at + timedelta(seconds=1)
        monkeypatch.setattr(clock, "now", lambda: expired)

    monkeypatch.setattr(BudgetGuard, "reserve", expire)
    assert runner.execute(job.pk) == "fenced"
    assert not calls(job).exists() and not script.requests
    assert not BudgetLedger.objects.filter(paid_attempts__gt=0).exists()
    no_publication()


def test_settlement_between_accepted_and_count_refuses_second_payment(prepared, monkeypatch):
    trip, kept, output = prepared
    job = queued(prepared)
    old = runner.claim(job.pk, "predecessor")
    assert old is not None
    entered, release = Event(), Event()

    class HeldTransport(Scripted):
        def complete(self, request):
            assert not connection.in_atomic_block
            entered.set()
            assert release.wait(10)
            return super().complete(request)

    first = HeldTransport(reply(output))
    predecessor = scripted_handler(monkeypatch, first)

    def pay():
        with plans.request_frame():
            return predecessor(
                plans.build_request(kept),
                trip=trip,
                job=old,
                schema="l5_plan",
                still_held=lambda acquisition: plans.before_attempt(acquisition, job.payload),
            )

    worker = in_background(pay)
    try:
        assert entered.wait(10)
        assert calls(job).get().status == "prepared"
        reclaim(job, monkeypatch)
        successor = Scripted(reply(output))
        scripted_handler(monkeypatch, successor)
        accepted = budget.accepted
        interleaved = []

        def settle_between_reads(*args, **kwargs):
            found = accepted(*args, **kwargs)
            if not interleaved:
                assert found is None
                release.set()
                worker.join(10)
                assert not worker.is_alive() and worker.outcome.data == output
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
        assert BudgetLedger.objects.get().paid_attempts == 1
        no_publication()
    finally:
        release.set()
        worker.join(10)


def test_distinct_snapshot_jobs_wait_for_older_in_flight_job(prepared, monkeypatch):
    trip, _, output = prepared
    older = queued(prepared)
    entered, release = Event(), Event()

    class HeldTransport(Scripted):
        def complete(self, request):
            assert not connection.in_atomic_block
            if not entered.is_set():
                entered.set()
                assert release.wait(10)
            return super().complete(request)

    script = HeldTransport(reply(output), reply(output))
    scripted_handler(monkeypatch, script)
    worker = in_background(lambda: runner.execute(older.pk, token="older"))
    try:
        assert entered.wait(10)
        with transaction.atomic():
            type(trip).objects.select_for_update().get(pk=trip.pk)
            trip_corpus.changed(trip)
        newer, made = plans.enqueue(trip, expected_revision=older.revision)
        assert made and newer.pk != older.pk
        assert newer.payload["snapshot_id"] != older.payload["snapshot_id"]
        assert newer.input_hash != older.input_hash
        assert runner.execute(newer.pk, token="newer") == "failed"
        newer.refresh_from_db()
        assert newer.error_code == "busy" and newer.retryable and newer.waits == 1
        assert not calls(newer).exists()
        assert BudgetLedger.objects.get().paid_attempts == 1
        no_publication()
    finally:
        release.set()
        worker.join(10)
    assert not worker.is_alive() and worker.outcome == "stale"
    due = newer.retry_after + timedelta(seconds=1)
    monkeypatch.setattr(clock, "now", lambda: due)
    assert reconcile.reconcile(now=due)["resumed"] >= 1
    assert runner.execute(newer.pk, token="newer-retry") == "succeeded"
    assert len(script.requests) == 2 and calls(newer).count() == 1
    assert BudgetLedger.objects.get().paid_attempts == 2
    assert EditorialPlan.objects.get().snapshot_id == plans.current(trip).snapshot_id
