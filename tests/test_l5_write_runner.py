"""Registered L5 writing runner: durable authenticated prefixes, offline only."""

import json
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from threading import Event

import pytest
from django.db import connection, transaction

from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.test_gateway_completer import Scripted
from tests.test_gateway_transport import answer
from tests.test_interview_kit import book as book
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_jobs_support import in_background
from tests.test_l5_plan_persistence import prepared as prepared
from tests.test_l5_plan_persistence import ready
from tests.test_l5_plan_runner import WorkerDied, reclaim, reply, scripted_handler
from tests.test_l5_plan_runner import no_broker as no_broker
from travelbook.catalog.models import Component, ComponentRequest
from travelbook.editorial import l5_write, l5_write_job, l5_write_validation, manuscripts, plans
from travelbook.editorial.models import Manuscript, ManuscriptBlock
from travelbook.gateway import budget, limiter, runtime
from travelbook.gateway.budget import BudgetGuard
from travelbook.gateway.models import BudgetLedger, ModelCall
from travelbook.gateway.transport import Usage
from travelbook.jobs import clock, reconcile, registry, runner
from travelbook.jobs import services as jobs
from travelbook.jobs.models import Job
from travelbook.trips import corpus as trip_corpus

pytestmark = [pytest.mark.django_db(transaction=True), runs_the_handler]


@pytest.fixture
def writing(prepared):
    trip, kept, output = prepared
    output = deepcopy(output)
    output["motif"] = "waiting"
    last = deepcopy(output["units"][0])
    last["local_id"] = "m_return"
    last["texts"][0].update(local_id="return_story", scope_ref="unit:m_return")
    output["units"].append(last)
    job, identity, _ = ready((trip, kept, output))
    plan = plans.apply_checkpoint(job, identity)
    responses = []
    for unit in plan.document["units"]:
        responses.append(
            {
                "unit_ref": f"unit:{unit['local_id']}",
                "blocks": [
                    {
                        "spec_local_id": spec["local_id"],
                        "text": "Remember waiting." if unit["local_id"] == "z_story" else "Again.",
                        "source_refs": spec["source_refs"],
                        "visual_links": [],
                        "exact_quote": False,
                    }
                    for spec in unit["texts"]
                ],
            }
        )
    return trip, plan, responses


def queued(writing, *, ranges=None):
    trip, plan, _ = writing
    job, made = manuscripts.enqueue(trip, plan_id=plan.pk, band_ranges=ranges)
    assert made
    return job


def calls(job):
    return ModelCall.objects.filter(job=job).order_by("created_at", "attempt")


def no_publication():
    assert not Manuscript.objects.exists()
    assert not ManuscriptBlock.objects.exists()


def paid():
    return sum(BudgetLedger.objects.values_list("paid_attempts", flat=True))


def responses(writing):
    return [reply(row) for row in writing[2] if row["blocks"]]


def test_registered_multiunit_runner_and_empty_checkpoint(writing, monkeypatch):
    trip, plan, outputs = writing
    assert registry.handler_for("l5_write") is l5_write_job.handler
    job = queued(writing)
    script = Scripted(*responses(writing))
    scripted_handler(monkeypatch, script)
    assert runner.execute(job.pk) == "succeeded"
    manuscript = manuscripts.current(trip)
    assert manuscript.plan_id == plan.pk
    assert [row["output"] for row in manuscript.checkpoints] == outputs
    assert [row["position"] for row in manuscript.checkpoints] == [0, 1, 2]
    first, empty, last = manuscript.checkpoints
    assert empty["model_call_ids"] == [] and empty["request_fingerprint"] is None
    assert first["request_fingerprint"] != last["request_fingerprint"]
    for row, call in zip((first, last), calls(job), strict=True):
        assert row["model_call_ids"] == [str(call.pk)]
        assert row["request_fingerprint"] == call.request_fingerprint
        assert row["response_digest"] == call.response_digest
    assert [b.unit.position for b in manuscript.blocks.all()] == [0, 2]
    job.refresh_from_db()
    assert job.result["manuscript_id"] == str(manuscript.pk)
    assert len(script.requests) == paid() == 2


def crash_after_first(job, monkeypatch):
    original = manuscripts.checkpoint

    def die(*args, **kwargs):
        original(*args, **kwargs)
        raise WorkerDied

    with monkeypatch.context() as crashing:
        crashing.setattr(manuscripts, "checkpoint", die)
        with pytest.raises(WorkerDied):
            runner.execute(job.pk, token="crashed")
    job.refresh_from_db()
    assert len(job.result[manuscripts.CHECKPOINT]) == 1
    no_publication()


def test_reclaim_authenticates_prefix_without_repaying(writing, monkeypatch):
    job = queued(writing)
    script = Scripted(*responses(writing))
    scripted_handler(monkeypatch, script)
    crash_after_first(job, monkeypatch)
    first = deepcopy(job.result[manuscripts.CHECKPOINT][0])
    reclaim(job, monkeypatch)
    assert runner.execute(job.pk, token="reclaimer") == "succeeded"
    assert Manuscript.objects.get().checkpoints[0] == first
    assert len(script.requests) == calls(job).count() == paid() == 2
    user = json.loads(script.requests[-1].messages[1]["content"])
    assert user["motif_history"] == [
        {"unit_ref": "unit:z_story", "state": "used"},
        {"unit_ref": "unit:a_photo", "state": "none"},
    ]


@pytest.mark.parametrize("damage", ["output", "fingerprint", "position", "call_id", "order"])
def test_tampered_prefix_refused_before_any_new_payment(writing, monkeypatch, damage):
    job = queued(writing)
    script = Scripted(*responses(writing))
    scripted_handler(monkeypatch, script)
    crash_after_first(job, monkeypatch)
    result = deepcopy(job.result)
    prefix = result[manuscripts.CHECKPOINT]
    row = prefix[0]
    if damage == "output":
        row["output"]["blocks"][0]["text"] = "Substituted."
        row["response_digest"] = runtime.response_digest(row["output"])
    elif damage == "fingerprint":
        row["request_fingerprint"] = "f" * 64
    elif damage == "position":
        row["position"] = 2
    elif damage == "call_id":
        row["model_call_ids"] = [str(ModelCall.objects.exclude(job=job).first().pk)]
    else:
        prefix.insert(0, deepcopy(row))
    Job.objects.filter(pk=job.pk).update(result=result)
    reclaim(job, monkeypatch)
    assert runner.execute(job.pk, token="reclaimer") == "failed"
    job.refresh_from_db()
    assert job.error_code in {
        "invalid_write_checkpoint",
        "invalid_call_provenance",
        "invalid_response_digest",
    }
    assert len(script.requests) == calls(job).count() == paid() == 1
    no_publication()


def test_substituted_complete_checkpoint_refuses_at_publication(writing, monkeypatch):
    job = queued(writing)
    script = Scripted(*responses(writing))
    scripted_handler(monkeypatch, script)
    publish = manuscripts.publish

    def substitute(acquisition, identity):
        result = Job.objects.get(pk=job.pk).result
        row = result[manuscripts.CHECKPOINT][-1]
        row["output"]["blocks"][0]["text"] = "Different accepted-looking prose."
        row["response_digest"] = runtime.response_digest(row["output"])
        Job.objects.filter(pk=job.pk).update(result=result)
        return publish(acquisition, identity)

    monkeypatch.setattr(manuscripts, "publish", substitute)
    assert runner.execute(job.pk) == "failed"
    job.refresh_from_db()
    assert job.error_code == "invalid_response_digest"
    assert paid() == len(script.requests) == 2
    no_publication()


def test_whole_batch_preflight_refuses_later_unit_before_first_payment(writing, monkeypatch):
    job = queued(writing)
    script = Scripted()
    scripted_handler(monkeypatch, script)
    check = runtime.check_text_request

    def no_fit_last(prompt, **kwargs):
        if prompt.operation == "l5_write" and prompt.selector == "unit:m_return":
            prompt = replace(prompt, text_budget=replace(prompt.text_budget, context_tokens=1))
        return check(prompt, **kwargs)

    monkeypatch.setattr(runtime, "check_text_request", no_fit_last)
    assert runner.execute(job.pk) == "failed"
    job.refresh_from_db()
    assert job.error_code == "no_fit"
    assert not calls(job).exists() and not script.requests and paid() == 0
    no_publication()


def test_budget_refusal_before_first_unit(writing, monkeypatch):
    job = queued(writing)
    script = Scripted()
    scripted_handler(monkeypatch, script, cap=Decimal(0))
    assert runner.execute(job.pk) == "paused"
    assert not script.requests and paid() == 0
    assert calls(job).get().reserved_at is None
    no_publication()


@pytest.mark.parametrize("when", ["payment", "limiter", "before_publication"])
def test_same_revision_corpus_mutation_refuses_late_work(writing, monkeypatch, when):
    trip, _, _ = writing
    job = queued(writing)
    gate = limiter.Limiter(vision=1, text=2, art=1)

    def change():
        with transaction.atomic():
            type(trip).objects.select_for_update().get(pk=trip.pk)
            trip_corpus.changed(trip)

    class ChangingTransport(Scripted):
        def complete(self, request):
            if when == "payment":
                change()
            return super().complete(request)

    script = ChangingTransport(*responses(writing))
    scripted_handler(monkeypatch, script, gate=gate)
    if when == "limiter":
        take = limiter._take

        def delayed(*args):
            expiry = take(*args)
            change()
            return expiry

        monkeypatch.setattr(limiter, "_take", delayed)
    if when == "before_publication":
        publish = manuscripts.publish

        def stale(*args):
            change()
            return publish(*args)

        monkeypatch.setattr(manuscripts, "publish", stale)
    assert runner.execute(job.pk) == "stale"
    assert (
        len(script.requests)
        == paid()
        == {"limiter": 0, "payment": 1, "before_publication": 2}[when]
    )
    if when == "limiter":
        assert not calls(job).exists()
    no_publication()


def test_lease_expiry_during_block_creation_preserves_checkpoints(writing, monkeypatch):
    job = queued(writing)
    script = Scripted(*responses(writing))
    scripted_handler(monkeypatch, script)
    counts = (Component.objects.count(), ComponentRequest.objects.count())
    write = manuscripts._write_blocks

    def expire(*args):
        write(*args)
        assert connection.in_atomic_block and ManuscriptBlock.objects.count() == 2
        acquired = Job.objects.get(pk=job.pk)
        monkeypatch.setattr(clock, "now", lambda: acquired.lease_expires_at + timedelta(seconds=1))

    monkeypatch.setattr(manuscripts, "_write_blocks", expire)
    assert runner.execute(job.pk) == "fenced"
    job.refresh_from_db()
    assert len(job.result[manuscripts.CHECKPOINT]) == 3
    assert counts == (Component.objects.count(), ComponentRequest.objects.count())
    assert paid() == 2
    no_publication()


def test_expiry_after_reservation_rolls_back_before_transport(writing, monkeypatch):
    job = queued(writing)
    script = Scripted(*responses(writing))
    scripted_handler(monkeypatch, script)
    reserve = BudgetGuard.reserve

    def expire(guard, call):
        reserve(guard, call)
        acquired = Job.objects.get(pk=job.pk)
        monkeypatch.setattr(clock, "now", lambda: acquired.lease_expires_at + timedelta(seconds=1))

    monkeypatch.setattr(BudgetGuard, "reserve", expire)
    assert runner.execute(job.pk) == "fenced"
    assert not calls(job).exists() and not script.requests and paid() == 0
    no_publication()


def test_competing_jobs_wait_and_duplicate_delivery_reuses(writing, monkeypatch):
    trip, plan, _ = writing
    job = queued(writing)
    # A legacy/full audit payload produces another job for the same accepted input.
    identity = manuscripts.identity_of(plan)
    duplicate = Job.objects.create(
        trip=trip,
        revision=plan.revision,
        operation="l5_write",
        input_hash=jobs.input_hash(identity),
        payload=identity,
        prompt_version=identity["prompt_version"],
        config_version=identity["config_version"],
        max_attempts=3,
    )
    entered, release = Event(), Event()

    class HeldTransport(Scripted):
        def complete(self, request):
            assert not connection.in_atomic_block
            if not entered.is_set():
                entered.set()
                assert release.wait(10)
            return super().complete(request)

    script = HeldTransport(*responses(writing))
    scripted_handler(monkeypatch, script)
    worker = in_background(lambda: runner.execute(job.pk, token="older"))
    try:
        assert entered.wait(10)
        assert runner.execute(duplicate.pk, token="newer") == "failed"
        duplicate.refresh_from_db()
        assert duplicate.error_code == "busy"
        assert not calls(duplicate).exists()
    finally:
        release.set()
        worker.join(10)
    assert not worker.is_alive() and worker.outcome == "succeeded"
    due = duplicate.retry_after + timedelta(seconds=1)
    monkeypatch.setattr(clock, "now", lambda: due)
    assert reconcile.reconcile(now=due)["resumed"] >= 1
    assert runner.execute(duplicate.pk, token="retry") == "succeeded"
    duplicate.refresh_from_db()
    assert duplicate.result["reused"] is True
    assert Manuscript.objects.count() == 1
    assert not calls(duplicate).exists() and len(script.requests) == paid() == 2


def test_admission_ceiling_change_keeps_job_and_retry_fingerprint(writing, monkeypatch):
    trip, plan, _ = writing
    job = queued(writing)
    script = Scripted(answer("not JSON", usage=Usage(1000, 200)), *responses(writing))
    scripted_handler(monkeypatch, script)
    original = runtime.text_budget
    before = l5_write.preflight(plan)[0].prompt

    def smaller(operation):
        value = original(operation)
        return replace(value, context_tokens=value.context_tokens - 1)

    monkeypatch.setattr(runtime, "text_budget", smaller)
    same, made = manuscripts.enqueue(trip, plan_id=plan.pk)
    assert not made and same.pk == job.pk
    assert runner.execute(job.pk) == "succeeded"
    first, repaired, last = list(calls(job))
    assert first.request_fingerprint == repaired.request_fingerprint
    assert first.request_fingerprint == runtime.request_fingerprint(
        before, schema="l5_write", response_format=l5_write.REQUEST_FORMAT
    )
    assert last.request_fingerprint != first.request_fingerprint
    assert paid() == 3


def test_settlement_between_count_reads_cannot_buy_same_unit_again(writing, monkeypatch):
    trip, plan, output = writing
    job = queued(writing)
    old = runner.claim(job.pk, "predecessor")
    entered, release = Event(), Event()

    class HeldTransport(Scripted):
        def complete(self, request):
            entered.set()
            assert release.wait(10)
            return super().complete(request)

    first = HeldTransport(reply(output[0]))
    predecessor = scripted_handler(monkeypatch, first)
    pin = l5_write_validation.BandPin.from_json(job.payload["band_pin"])
    prepared_unit = manuscripts.prepare(old, job.payload)[2]

    def pay():
        with l5_write.request_frame():
            return predecessor(
                prepared_unit.prompt,
                trip=trip,
                job=old,
                schema="l5_write",
                still_held=lambda acquisition: manuscripts.before_attempt(
                    acquisition, job.payload, prepared_unit
                ),
                validate=lambda data: l5_write_validation.problems(
                    plan, prepared_unit.unit_ref, data, band_pin=pin
                ),
            )

    worker = in_background(pay)
    try:
        assert entered.wait(10)
        reclaim(job, monkeypatch)
        successor = Scripted(*responses(writing))
        scripted_handler(monkeypatch, successor)
        accepted = budget.accepted
        interleaved = []

        def between(*args, **kwargs):
            found = accepted(*args, **kwargs)
            if not interleaved:
                assert found is None
                release.set()
                worker.join(10)
                assert not worker.is_alive() and worker.outcome.data == output[0]
                interleaved.append(True)
            return found

        monkeypatch.setattr(budget, "accepted", between)
        assert runner.execute(job.pk, token="successor") == "paused"
        assert interleaved == [True]
        assert not successor.requests and calls(job).count() == paid() == 1
        no_publication()
    finally:
        release.set()
        worker.join(10)
