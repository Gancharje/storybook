"""The budget guard (PR-07), against real PostgreSQL transactions: the caps,
the reserve that cannot overspend, the settle, the freeze, what a person
resolves, and what deleting a trip does not free.

Nothing here reaches a network: the calls are rows built by the test, and the
one transport stands where the provider would and fails the test when asked
for a call that was not reserved. A script here is never live evidence."""

import json
import secrets
import threading
import time
import uuid
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from django.db import IntegrityError, ProgrammingError, connection, transaction
from django.db.models import CharField, JSONField
from django.test import override_settings
from django.utils import timezone

from tests.test_gateway_completer import GOOD
from tests.test_gateway_transport import Scripted, answer
from travelbook.core.errors import ApiError
from travelbook.gateway import budget, config, runtime
from travelbook.gateway.completer import make_completer, outcome_of
from travelbook.gateway.interface import Prompt
from travelbook.gateway.management.commands import budget_reconcile
from travelbook.gateway.models import BudgetDecision, BudgetLedger, Decision, ModelCall
from travelbook.gateway.transport import Usage
from travelbook.jobs.models import Job

SNAPSHOT = Path(__file__).resolve().parent / "fixtures" / "gateway" / "models_synthetic.json"
FLASH = "deepseek:v4@flash"
UNPRICED = "deepseek:v4.1@flash"  # listed by the synthetic snapshot, without prices
D = Decimal
CENTS = D("0.00000001")

# Every test here works on the rows of the ledger, in the test database.
pytestmark = pytest.mark.django_db


def configure(settings, **changes) -> None:
    """The settings of a priced, capped run: the synthetic snapshot, a project
    budget, and no development caps and no counters unless a test sets them."""
    settings.MODEL_CONFIG_PATH = SNAPSHOT
    settings.PROJECT_BUDGET_USD = D("1.00")
    settings.DEV_TOTAL_BUDGET_USD = None
    settings.DEV_STAGE_BUDGETS_PATH = None
    settings.MAX_LLM_CALLS = None
    settings.MAX_PROJECT_TOKENS = None
    for name, value in changes.items():
        setattr(settings, name, value)


@pytest.fixture
def caps(settings):
    """A priced snapshot and a project budget; no development caps, no counters."""
    configure(settings)
    return settings


def row(*, estimate="0.10000000", model=FLASH, priced=True, **fields) -> ModelCall:
    """A prepared call as the completer would write it: priced by the snapshot,
    estimated under the configuration of the file as it stands now -- the
    digest of its bytes (``config_version``), with the dated prices."""
    values = {
        "operation": "l5_review",
        "attempt": 1,
        "model": model,
        "request_fingerprint": secrets.token_hex(32),
        "prompt_version": "c" * 64,
        "config_version": config.version(),
        "price_snapshot": config.prices(model).snapshot(model) if priced else {},
        "estimated_cost_usd": D(estimate),
    }
    values.update(fields)
    return ModelCall.objects.create(**values)


def end(guard, call, *, status="succeeded", actual="0.08000000", tokens=(600, 100, None)):
    """Settle the call as the completer does: the row is written, then the
    guard is told."""
    call.status = status
    call.error_category = "" if status == "succeeded" else "timeout"
    call.input_tokens, call.output_tokens, call.reasoning_tokens = tokens
    call.actual_cost_usd = None if actual is None else D(actual)
    ModelCall.objects.filter(pk=call.pk).update(
        status=call.status,
        error_category=call.error_category,
        input_tokens=call.input_tokens,
        output_tokens=call.output_tokens,
        reasoning_tokens=call.reasoning_tokens,
        actual_cost_usd=call.actual_cost_usd,
        finished_at=call.reserved_at,
    )
    guard.settle(call, outcome_of(call))


def refused(guard, call) -> ApiError:
    """``reserve`` refuses the call in the agreed shape."""
    with pytest.raises(ApiError) as caught:
        guard.reserve(call)
    error = caught.value
    assert error.status == 429 and error.retryable is False
    assert error.code in (budget.EXHAUSTED, budget.FROZEN)
    # The shape of spec/02; ``job_id`` only when the call belongs to a job.
    assert set(error.payload()) <= {"code", "message", "details", "retryable", "job_id"}
    assert {"code", "message", "details", "retryable"} <= set(error.payload())
    assert error.details["pause"] is True
    return error


class Forbidden:
    """A transport that fails the test when asked."""

    def complete(self, request):
        raise AssertionError("the provider was asked for a call that was not reserved")


def ask(transport, guard, call):
    """The order of the gateway: reserve, and only then ask."""
    guard.reserve(call)
    return transport.complete(None)


def review() -> Prompt:
    return Prompt(
        operation="l5_review",
        prompt_version="c" * 64,
        system="Return one JSON object.",
        user="A synthetic manuscript, for a test.",
        text_budget=runtime.text_budget("l5_review"),
    )


def stage_file(path, *, stages, authorized=None, charged=None) -> str:
    """A ledger file of the owner's shape: stage -> cap, what the owner
    authorized, and -- what a ledger that has recorded live runs carries --
    what it charged already."""
    document = {"stage_caps_usd": stages}
    if authorized is not None:
        document["authorization"] = {"authorized_total_usd": authorized}
    if charged is not None:
        document["totals"] = {"settled_actual_usd": charged}
    path.write_text(json.dumps(document), encoding="utf-8")
    return str(path)


def totals(ledger) -> tuple:
    return (
        ledger.spent_usd,
        ledger.reserved_usd,
        ledger.unknown_usd,
        ledger.logical_calls,
        ledger.paid_attempts,
        ledger.accepted_outputs,
        ledger.input_tokens,
        ledger.output_tokens,
        ledger.reasoning_tokens,
        ledger.frozen,
        ledger.stages,
    )


# --- 1. Concurrency cannot overspend -------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_concurrent_reserves_cannot_overspend(caps):
    caps.PROJECT_BUDGET_USD = D("0.375")  # three reservations of 0.125 (0.10 with the margin)
    guard = budget.BudgetGuard()
    calls = [row() for _ in range(10)]
    start = threading.Barrier(11, timeout=120)
    release = threading.Event()
    reported = threading.Semaphore(0)
    outcomes: dict[int, object] = {}

    def attempt(index):
        try:
            start.wait()
            try:
                guard.reserve(calls[index])
                outcomes[index] = "reserved"
            except ApiError as error:
                outcomes[index] = error
        finally:
            # Each thread has its own connection; the teardown needs them closed.
            reported.release()
            release.wait(120)
            connection.close()

    threads = [threading.Thread(target=attempt, args=(index,)) for index in range(10)]
    for thread in threads:
        thread.start()
    start.wait(120)

    # While the ten run: at no point does what counts against the cap pass it.
    limit = D("0.375")
    deadline = time.monotonic() + 120
    done = 0
    while done < 10:
        assert time.monotonic() < deadline, outcomes
        ledger = budget.current()
        assert ledger.spent_usd + ledger.reserved_usd + ledger.unknown_usd <= limit
        if reported.acquire(timeout=0.005):
            done += 1

    # Read once while the three hold their reservations, before anything settles.
    held = budget.current()
    assert (held.spent_usd, held.reserved_usd, held.unknown_usd) == (0, D("0.375"), 0)
    assert (held.logical_calls, held.paid_attempts) == (3, 3)
    release.set()
    for thread in threads:
        thread.join(120)
    assert not any(thread.is_alive() for thread in threads)

    reserved = [index for index, value in outcomes.items() if value == "reserved"]
    failures = [value for value in outcomes.values() if isinstance(value, ApiError)]
    assert len(reserved) == 3 and len(failures) == 7
    assert all(error.code == "budget_exhausted" for error in failures)
    assert all(error.details["cause"] == "no_room" for error in failures)
    assert all(error.details["cap"] == "PROJECT_BUDGET_USD" for error in failures)
    (first,) = failures[:1]
    assert first.details["limit"] == "0.37500000"
    assert first.details["spent"] == "0.00000000"
    assert first.details["reserved"] == "0.37500000" and first.details["remaining"] == "0.00000000"
    assert first.details["ledger"]["reserved"] == "0.37500000"
    assert ModelCall.objects.filter(reserved_at__isnull=False).count() == 3

    # Settled, the money is still inside the cap: no more was ever promised.
    for index in reserved:
        end(guard, calls[index], actual="0.09000000")
    ledger = budget.current()
    assert (ledger.spent_usd, ledger.reserved_usd, ledger.unknown_usd) == (D("0.27"), 0, 0)
    assert ledger.spent_usd + ledger.reserved_usd + ledger.unknown_usd <= limit


# --- 2. What blocks a live call ------------------------------------------------------------


def test_an_unset_project_budget_blocks_live(caps):
    caps.PROJECT_BUDGET_USD = None  # start-up refuses this; the guard refuses too
    guard = budget.BudgetGuard()
    assert guard.caps.project_usd is None

    error = refused(guard, row())

    assert error.code == "budget_exhausted"
    assert error.details["cause"] == "unset" and error.details["cap"] == "PROJECT_BUDGET_USD"
    assert error.details["limit"] is None and error.details["remaining"] is None
    assert not BudgetLedger.objects.exists()  # nothing was written for a refused call


def test_a_model_the_snapshot_does_not_list_blocks(caps):
    call = row(model="not:listed@1", priced=False, price_snapshot={"model": "not:listed@1"})

    with pytest.raises(ApiError) as caught:
        ask(Forbidden(), budget.BudgetGuard(), call)

    assert caught.value.code == "budget_exhausted"
    assert caught.value.details["cause"] == "model_not_listed"
    assert call.reserved_at is None


def test_a_price_the_snapshot_does_not_give_blocks(caps):
    # Listed as a candidate, without token prices: no dollar is guessed for it.
    call = row(model=UNPRICED, priced=False, price_snapshot={"model": UNPRICED})

    with pytest.raises(ApiError) as caught:
        ask(Forbidden(), budget.BudgetGuard(), call)

    assert caught.value.code == "budget_exhausted"
    assert caught.value.details["cause"] == "price_missing"
    assert call.reserved_at is None


def test_prices_that_are_not_those_of_the_dated_snapshot_block(caps):
    guard = budget.BudgetGuard()
    kept = config.prices(FLASH).snapshot(FLASH)
    kept["input_per_million_usd"] = "0.01"  # a price of another day, or a guess
    for call in (row(price_snapshot=kept), row(priced=False), row(config_version="old")):
        with pytest.raises(ApiError) as caught:
            ask(Forbidden(), guard, call)
        assert caught.value.code == "budget_exhausted"
        assert caught.value.details["cause"] == "price_changed"
    assert ModelCall.objects.filter(reserved_at__isnull=False).count() == 0
    assert not BudgetLedger.objects.exists()


def test_an_estimate_that_is_no_bound_blocks(caps):
    guard = budget.BudgetGuard()
    for estimate in ("0", "0.00000000"):
        call = row(estimate=estimate)
        with pytest.raises(ApiError) as caught:
            ask(Forbidden(), guard, call)
        assert caught.value.code == "budget_exhausted"
        assert caught.value.details["cause"] == "unbounded"
    # An image model the snapshot prices by measurement only has no fixed price.
    call = row(model="runware:400@4", priced=False, price_snapshot={})
    with pytest.raises(ApiError) as caught:
        ask(Forbidden(), guard, call)
    assert caught.value.details["cause"] == "price_missing"
    assert not BudgetLedger.objects.exists()


def test_through_the_completer_no_unreserved_call_reaches_the_transport(caps):
    caps.PROJECT_BUDGET_USD = None
    forbidden = Forbidden()

    with pytest.raises(ApiError) as caught:
        make_completer(transport=forbidden, guard=budget.BudgetGuard())(
            review(), trip=None, schema="l5_review"
        )

    assert caught.value.code == "budget_exhausted" and caught.value.details["cause"] == "unset"
    assert caught.value.retryable is False and caught.value.status == 429
    (written,) = ModelCall.objects.all()
    assert (written.status, written.error_category, written.reserved_at) == (
        "failed",
        "budget",
        None,
    )


def test_a_refusal_names_the_job(caps, trip):
    caps.PROJECT_BUDGET_USD = None
    job = Job.objects.create(
        trip=trip,
        revision=trip.current_revision,
        operation="l5_review",
        input_hash="b" * 64,
        max_attempts=3,
    )

    error = refused(budget.BudgetGuard(), row(job=job))

    assert error.job_id == str(job.id)


# --- 4. Usage and cost ---------------------------------------------------------------------


def test_a_reported_usage_settles_the_reservation_at_the_actual_cost(caps):
    guard = budget.BudgetGuard()
    call = row()

    guard.reserve(call)

    ledger = budget.current()
    # The reservation is the estimate with its margin (ruling M6): 0.125.
    assert (ledger.spent_usd, ledger.reserved_usd, ledger.unknown_usd) == (0, D("0.125"), 0)
    assert (ledger.logical_calls, ledger.paid_attempts, ledger.accepted_outputs) == (1, 1, 0)
    kept = ModelCall.objects.get(pk=call.pk)
    assert kept.reserved_at == call.reserved_at and kept.status == "prepared"

    end(guard, call, actual="0.00080000", tokens=(1000, 200, 50))

    ledger = budget.current()
    assert (ledger.spent_usd, ledger.reserved_usd, ledger.unknown_usd) == (D("0.0008"), 0, 0)
    assert (ledger.logical_calls, ledger.paid_attempts, ledger.accepted_outputs) == (1, 1, 1)
    assert (ledger.input_tokens, ledger.output_tokens, ledger.reasoning_tokens) == (1000, 200, 50)
    kept = ModelCall.objects.get(pk=call.pk)
    assert kept.settled_at is not None and kept.estimated_cost_usd == D("0.10")  # kept apart

    # Told again -- a redelivery, a second settlement -- nothing moves twice.
    guard.settle(call, outcome_of(call))
    assert budget.current().spent_usd == D("0.0008")
    assert budget.current().accepted_outputs == 1


def test_a_cost_the_provider_returned_settles_at_that_cost(caps):
    guard = budget.BudgetGuard()
    call = row()
    guard.reserve(call)
    end(guard, call, actual="0.01234567", tokens=(None, None, None))  # no usage, a figure
    ledger = budget.current()
    assert (ledger.spent_usd, ledger.reserved_usd, ledger.unknown_usd) == (D("0.01234567"), 0, 0)
    assert (ledger.input_tokens, ledger.output_tokens) == (0, 0)  # nothing was reported


def test_an_unknown_outcome_stays_charged_and_is_never_settled_to_zero(caps):
    guard = budget.BudgetGuard()
    call = row()
    guard.reserve(call)

    end(guard, call, status="unknown", actual=None)  # a timeout: it may have been billed

    ledger = budget.current()
    assert (ledger.spent_usd, ledger.reserved_usd, ledger.unknown_usd) == (0, 0, D("0.125"))
    assert ledger.accepted_outputs == 0 and ledger.paid_attempts == 1
    assert budget.unended() == [ModelCall.objects.get(pk=call.pk)]
    # Told again -- a redelivery, a second settlement -- the estimate stays where it is.
    guard.settle(call, outcome_of(call))
    assert budget.current().unknown_usd == D("0.125")
    assert budget.current().reserved_usd == 0


def test_a_settle_never_raises_and_leaves_no_hold(caps):
    """(a) ``settle`` returns on what it cannot read: an attempt that has not
    ended, and a figure that is not a number, are settled as unknown -- the
    reservation stops being held and stays charged. The raises stay for the
    operator commands."""
    guard = budget.BudgetGuard()
    unended_call = row()
    guard.reserve(unended_call)

    guard.settle(unended_call, {"status": "prepared", "cost_known": False, "actual_cost_usd": None})

    ledger = budget.current()
    assert (ledger.reserved_usd, ledger.unknown_usd) == (0, D("0.125"))
    assert budget.unended() == [ModelCall.objects.get(pk=unended_call.pk)]

    # A row that left with its trip: the figures come from what the guard
    # kept, and one that cannot be read settles as unknown.
    lost = row()
    guard.reserve(lost)
    ModelCall.objects.filter(pk=lost.pk).delete()

    guard.settle(lost, {"status": "succeeded", "cost_known": True, "actual_cost_usd": "much"})

    ledger = budget.current()
    assert (ledger.reserved_usd, ledger.unknown_usd) == (0, D("0.25"))
    # The call whose row left with its trip cannot be listed or ended by id:
    # what it held stays charged (ADR-0036).
    assert budget.unended() == [ModelCall.objects.get(pk=unended_call.pk)]


def test_a_figure_that_is_not_finite_or_is_negative_is_unreadable(caps):
    """(ruling of the second review, V6) A figure that parses but is not a
    finite non-negative amount is not a cost: the settlement is unknown, the
    reservation stays charged, and nothing is spent, freed or frozen."""
    guard = budget.BudgetGuard()
    for figure in (D("NaN"), D("-0.01"), D("Infinity")):
        call = row()
        guard.reserve(call)
        ModelCall.objects.filter(pk=call.pk).delete()  # the mapping is all the guard reads
        held_before = budget.current().unknown_usd

        guard.settle(call, {"status": "succeeded", "cost_known": True, "actual_cost_usd": figure})

        ledger = budget.current()
        assert (ledger.reserved_usd, ledger.spent_usd) == (0, 0)
        # What it held stays charged, as unknown: one more hold of 0.125.
        assert ledger.unknown_usd == held_before + D("0.125")
        assert ledger.frozen is False


def test_a_mapping_that_differs_from_the_row_moves_nothing_of_its_own(caps):
    """(ruling V14 of the second review; L1) The figures a settlement moves
    come from the row of the call -- the gateway settles the row before it
    tells the guard. A caller's mapping that says something else is the
    fallback for a row that is gone, never an authority."""
    guard = budget.BudgetGuard()
    call = row()
    guard.reserve(call)
    ModelCall.objects.filter(pk=call.pk).update(
        status="succeeded",
        actual_cost_usd=D("0.05000000"),
        finished_at=call.created_at,
    )

    guard.settle(
        call,
        {
            **outcome_of(call),
            "status": "succeeded",
            "cost_known": True,
            "actual_cost_usd": "0.99000000",
        },
    )

    ledger = budget.current()
    assert (ledger.spent_usd, ledger.reserved_usd, ledger.unknown_usd) == (D("0.05"), 0, 0)
    assert ledger.frozen is False


def test_an_attempt_that_cost_more_than_its_reservation_freezes_spending(caps):
    guard = budget.BudgetGuard()
    call = row(estimate="0.00040000")
    guard.reserve(call)

    end(guard, call, actual="0.00050001")  # above the reservation of 0.0005

    ledger = budget.current()
    assert ledger.spent_usd == D("0.00050001") and ledger.reserved_usd == 0
    assert ledger.frozen is True and ledger.frozen_reason == "actual_above_reservation"
    assert ledger.frozen_model_call_id == call.id and ledger.frozen_at is not None

    error = refused(guard, row())

    assert error.code == "budget_frozen" and error.details["cause"] == "frozen"
    assert error.details["frozen_model_call_id"] == str(call.id)
    assert error.details["frozen_reason"] == "actual_above_reservation"
    assert "frozen" in error.message.lower() and error.details["cap"] == "frozen"
    assert BudgetDecision.objects.count() == 0  # the call itself wrote no decision

    # Only a person lifts it, with a reason; then calls are made again.
    decision = budget.unfreeze(
        reason="Provider figure checked against the usage report", actor="tester"
    )
    assert (decision.command, decision.actor, decision.model_call_id) == (
        "unfrozen",
        "tester",
        call.id,
    )
    ledger = budget.current()
    assert ledger.frozen is False and ledger.frozen_reason == "" and ledger.frozen_at is None
    guard.reserve(row())
    assert budget.current().reserved_usd == D("0.125")

    with pytest.raises(LookupError):
        budget.unfreeze(reason="again", actor="tester")
    assert BudgetDecision.objects.count() == 1


def test_an_overshoot_inside_the_margin_does_not_freeze_and_one_past_it_does(caps):
    """(M6) The reservation is the estimate with its margin: a cost above the
    estimate but inside the reservation is not a defect, and one past the
    reservation freezes spending."""
    guard = budget.BudgetGuard()
    inside = row(estimate="0.00040000")
    guard.reserve(inside)

    end(guard, inside, actual="0.00048000")  # a fifth above the estimate: inside the margin

    ledger = budget.current()
    assert ledger.frozen is False
    assert (ledger.spent_usd, ledger.reserved_usd, ledger.unknown_usd) == (D("0.00048"), 0, 0)

    past = row(estimate="0.00040000")
    guard.reserve(past)
    end(guard, past, actual="0.00052000")  # above the reservation of 0.0005

    ledger = budget.current()
    assert ledger.frozen is True and ledger.frozen_model_call_id == past.id
    assert ledger.spent_usd == D("0.001")


def test_a_reservation_is_made_once_and_money_moves_once(caps):
    guard = budget.BudgetGuard()
    call = row()
    guard.reserve(call)
    # (b) The same row again -- another end of it stands in its place: a
    # retryable 429, of a code that is neither 409 nor 422 nor one that
    # pauses a job, and nothing moves.
    with pytest.raises(ApiError) as caught:
        guard.reserve(call)
    error = caught.value
    assert (error.code, error.status, error.retryable) == ("attempt_underway", 429, True)
    assert error.details["retry_after_seconds"] >= 1
    assert budget.current().reserved_usd == D("0.125")
    assert budget.current().paid_attempts == 1

    # A row that was settled by a person while the attempt stood ready: the
    # same refusal -- the row is not ours to reserve.
    settled_other = row()
    guard.reserve(settled_other)
    ModelCall.objects.filter(pk=settled_other.pk).update(
        status="failed", error_category="internal", actual_cost_usd=0, finished_at=call.created_at
    )
    with pytest.raises(ApiError) as caught:
        guard.reserve(settled_other)
    assert caught.value.code == "attempt_underway"
    assert budget.current().paid_attempts == 2  # the refusal reserved nothing

    # A row the guard never reserved has nothing to settle.
    end(guard, row(), actual="0.01")
    assert budget.current().spent_usd == 0
    assert budget.current().accepted_outputs == 0


def test_a_call_whose_row_left_with_its_trip_is_still_settled(caps):
    guard = budget.BudgetGuard()
    call = row()
    guard.reserve(call)
    ModelCall.objects.filter(pk=call.pk).delete()  # the cascade of a deleted trip

    end(guard, call, actual="0.07000000")

    ledger = budget.current()
    assert (ledger.spent_usd, ledger.reserved_usd, ledger.unknown_usd) == (D("0.07"), 0, 0)
    assert ledger.accepted_outputs == 1


def test_a_row_deleted_mid_call_is_settled_at_the_real_outcome_through_the_completer(caps, trip):
    """(ruling of the second review, V1) The trip's row is deleted by hand
    while the attempt runs: the cascade takes the call's row with it, the
    completer's settlement can write nothing -- and still tells the guard,
    which settles the reservation at the real outcome from what it kept. The
    hold is never kept: the money moves, here at what the usage priced
    out."""
    from travelbook.trips.models import Trip

    job = Job.objects.create(
        trip=trip,
        revision=trip.current_revision,
        operation="l5_review",
        input_hash="a" * 64,
        max_attempts=3,
    )

    class LosesItsRow(Scripted):
        """The trip is deleted while the provider runs, as a hand on the
        database would: the cascade takes the job and the call's row."""

        def __init__(self, *script, deleted):
            super().__init__(*script)
            self._deleted = deleted

        def complete(self, request):
            Trip.objects.filter(pk=self._deleted.pk).delete()
            return super().complete(request)

    done = make_completer(
        transport=LosesItsRow(
            answer(GOOD, usage=Usage(1000, 200), provider_request_id="req_x"), deleted=trip
        ),
        guard=budget.BudgetGuard(),
    )

    result = done(review(), trip=trip, job=job, schema="l5_review")

    assert ModelCall.objects.count() == 0 and Job.objects.count() == 0
    ledger = budget.current()
    # The reservation left, and the real outcome took its place.
    assert (ledger.spent_usd, ledger.reserved_usd, ledger.unknown_usd) == (D("0.0008"), 0, 0)
    assert result.cost_usd == D("0.0008")


# --- 5. A deleted trip frees nothing -------------------------------------------------------


def test_deleting_a_trip_leaves_every_total_of_the_ledger_unchanged(caps, trip):
    job = Job.objects.create(
        trip=trip,
        revision=trip.current_revision,
        operation="l5_review",
        input_hash="b" * 64,
        max_attempts=3,
    )
    guard = budget.BudgetGuard()
    with budget.stage("PR-07"):
        settled = row(job=job, request_fingerprint="1" * 64)
        guard.reserve(settled)
        end(guard, settled, actual="0.05000000", tokens=(100, 10, None))
        lost = row(job=job, request_fingerprint="2" * 64)
        guard.reserve(lost)
        end(guard, lost, status="unknown", actual=None)
    before = totals(budget.current())
    assert ModelCall.objects.count() == 2 and Job.objects.count() == 1

    trip.delete()

    assert Job.objects.count() == 0 and ModelCall.objects.count() == 0  # the cascade
    assert totals(budget.current()) == before
    assert budget.report()["ledger"]["unknown_usd"] == "0.12500000"
    assert budget.report()["by_operation_and_model"] == []  # the rows are gone, the money is not


# --- 6. The development caps ---------------------------------------------------------------


def test_a_stage_cap_applies_to_the_calls_of_its_stage_alone(caps, tmp_path):
    caps.DEV_STAGE_BUDGETS_PATH = stage_file(
        tmp_path / "ledger.json", stages={"PR-07": "0.25", "PR-22": "0.50"}
    )
    guard = budget.BudgetGuard()
    with budget.stage("PR-07"):
        for _ in range(2):
            call = row()
            guard.reserve(call)
            end(guard, call, actual="0.10000000")
        error = refused(guard, row())  # 0.20 spent, and 0.10 more is over 0.25
        assert error.details["cap"] == "stage:PR-07" and error.details["cause"] == "no_room"
        assert error.details["limit"] == "0.25000000"
        assert error.details["spent"] == "0.20000000" and error.details["remaining"] == "0.05000000"
    with budget.stage("PR-22"):  # the other stage has its own room
        call = row()
        guard.reserve(call)
        end(guard, call, actual="0.10000000")

    ledger = budget.current()
    assert ledger.spent_usd == D("0.30")
    zero = "0.00000000"
    assert ledger.stages == {
        "PR-07": {"spent_usd": "0.20000000", "reserved_usd": zero, "unknown_usd": zero},
        "PR-22": {"spent_usd": "0.10000000", "reserved_usd": zero, "unknown_usd": zero},
    }
    reserved = ModelCall.objects.filter(reserved_at__isnull=False).order_by("created_at")
    assert [kept.stage for kept in reserved] == [
        "PR-07",
        "PR-07",
        "PR-22",
    ]


def test_without_a_stage_no_live_call_is_made_while_stage_caps_exist(caps, tmp_path):
    caps.DEV_STAGE_BUDGETS_PATH = stage_file(tmp_path / "ledger.json", stages={"PR-07": "0.25"})
    guard = budget.BudgetGuard()

    error = refused(guard, row())

    assert error.code == "budget_exhausted"
    assert error.details["cause"] == "stage_missing" and error.details["stage"] is None
    assert error.details["cap"] == "DEV_STAGE_BUDGETS_PATH" and "stage" in error.message
    with budget.stage("PR-99"):  # a stage the ledger authorizes no cap for
        error = refused(guard, row())
        assert error.details["cause"] == "stage_unknown" and error.details["stage"] == "PR-99"
    assert budget.current().paid_attempts == 0 and ModelCall.objects.filter(stage="").count() == 2


def test_a_ledger_file_that_cannot_be_read_authorizes_no_stage(caps, tmp_path):
    caps.DEV_STAGE_BUDGETS_PATH = str(tmp_path / "missing.json")
    with pytest.raises(config.ConfigError, match="DEV_STAGE_BUDGETS_PATH"):
        budget.BudgetGuard()
    (tmp_path / "ledger.json").write_text('{"stage_caps_usd": {"PR-07": "much"}}', encoding="utf-8")
    caps.DEV_STAGE_BUDGETS_PATH = str(tmp_path / "ledger.json")
    with pytest.raises(config.ConfigError, match="PR-07"):
        budget.BudgetGuard()


def test_a_stage_is_never_reset_and_the_development_cap_is_across_stages(caps, tmp_path):
    caps.DEV_TOTAL_BUDGET_USD = D("0.30")
    caps.DEV_STAGE_BUDGETS_PATH = stage_file(
        tmp_path / "ledger.json", stages={"PR-07": "0.25", "PR-22": "0.50"}
    )
    guard = budget.BudgetGuard()
    with budget.stage("PR-07"):
        call = row()
        guard.reserve(call)
        end(guard, call, actual="0.08000000")
    with budget.stage("PR-22"):
        lost = row()
        guard.reserve(lost)
        end(guard, lost, status="unknown", actual=None)
        # A reservation of 0.075 (an estimate of 0.06 with its margin): the
        # development cap holds 0.08 spent, 0.125 held and 0.075 reserved.
        call = row(estimate="0.06")
        guard.reserve(call)
        end(guard, call, actual="0.07000000")
    # Each stage has room of its own; together they are at the development cap.
    for label in ("PR-07", "PR-22"):
        with budget.stage(label), pytest.raises(ApiError) as caught:
            guard.reserve(row())
        assert caught.value.details["cap"] == "DEV_TOTAL_BUDGET_USD"
        assert caught.value.details["limit"] == "0.30000000"
        assert caught.value.details["cause"] == "no_room"
        assert caught.value.details["unknown"] == "0.12500000"
    assert budget.current().paid_attempts == 3  # the refusals reserved nothing

    # What a person does ends one call of one stage; it resets no stage.
    _, ledger = budget.resolve(
        lost.id, actual_usd=None, reason="Provider lists no such request", actor="tester"
    )
    zero = "0.00000000"
    assert ledger.stages == {
        "PR-07": {"spent_usd": "0.08000000", "reserved_usd": zero, "unknown_usd": zero},
        "PR-22": {"spent_usd": "0.07000000", "reserved_usd": zero, "unknown_usd": zero},
    }
    with budget.stage("PR-22"):
        # Room again, by the person's decision and nothing else: 0.15 spent
        # and a reservation of 0.10 -- an estimate of 0.08 with its margin --
        # fits the cap of 0.30.
        guard.reserve(row(estimate="0.08"))
    assert budget.current().paid_attempts == 4


def test_the_development_cap_is_never_above_what_the_owner_authorized(caps, tmp_path):
    caps.DEV_TOTAL_BUDGET_USD = D("5.00")
    caps.DEV_STAGE_BUDGETS_PATH = stage_file(
        tmp_path / "ledger.json", stages={"PR-07": "1.00"}, authorized="0.15"
    )
    guard = budget.BudgetGuard()
    with budget.stage("PR-07"):
        call = row()
        guard.reserve(call)
        end(guard, call, actual="0.10000000")
        error = refused(guard, row())
    assert error.details["cap"] == "DEV_TOTAL_BUDGET_USD"
    assert error.details["limit"] == "0.15000000"
    assert guard.caps.development_usd == D("0.15")


def test_the_development_cap_counts_what_the_ledger_file_charged(caps, tmp_path):
    """(the spend cap of the spec, 06:22 and 08:17) The 5 USD of development
    is one authorization, shared by the ledger file's live runs -- local and
    deployed -- and by this database's: the cap counts both, and the numbers
    it names say which part came from where."""
    caps.DEV_TOTAL_BUDGET_USD = D("0.30")
    caps.DEV_STAGE_BUDGETS_PATH = stage_file(
        tmp_path / "ledger.json", stages={"PR-07": "0.25"}, charged="0.20"
    )
    guard = budget.BudgetGuard()
    assert guard.caps.development_file_usd == D("0.20")
    with budget.stage("PR-07"):
        call = row(estimate="0.08000000")  # the reservation is 0.10
        guard.reserve(call)
        # 0.20 the file charged and 0.10 held here: the cap of 0.30 stands at.
        error = refused(guard, row(estimate="0.00000001"))
    assert error.details["cap"] == "DEV_TOTAL_BUDGET_USD"
    assert error.details["limit"] == "0.30000000"
    assert error.details["spent"] == "0.00000000"
    assert error.details["reserved"] == "0.10000000"
    assert error.details["file_charged_usd"] == "0.20000000"
    assert error.details["remaining"] == "0.00000000"


def test_a_total_that_is_not_an_amount_authorizes_nothing(caps, tmp_path):
    caps.DEV_STAGE_BUDGETS_PATH = stage_file(
        tmp_path / "ledger.json", stages={"PR-07": "0.25"}, charged="much"
    )
    with pytest.raises(config.ConfigError, match="totals"):
        budget.read_caps()


def test_a_development_cap_above_the_authorization_of_record_is_refused_again(caps):
    """(the spend cap of the spec) A larger figure was refused when the
    process started; the guard refuses it again when the caps are read."""
    caps.DEV_TOTAL_BUDGET_USD = D("5.01")
    with pytest.raises(config.ConfigError, match="authorization of record"):
        budget.read_caps()
    caps.DEV_TOTAL_BUDGET_USD = D("5.00")
    assert budget.read_caps().development_usd == D("5.00")


def test_the_stage_of_a_call_is_kept_even_where_no_stage_cap_is_configured(caps):
    guard = budget.BudgetGuard()
    with budget.stage("documented_fix_reserve"):
        call = row()
        guard.reserve(call)
        end(guard, call, actual="0.01000000")
    assert ModelCall.objects.get(pk=call.pk).stage == "documented_fix_reserve"
    assert budget.current().stages["documented_fix_reserve"]["spent_usd"] == "0.01000000"


def test_a_call_of_a_job_names_the_operation_for_its_stage_when_no_one_set_one(caps, trip):
    """(ruling L11) A call names its stage: the job's operation when the
    caller set none, so that the stage accounting of the ledger groups what
    no development stage named. A call of no job keeps no stage."""
    job = Job.objects.create(
        trip=trip,
        revision=trip.current_revision,
        operation="l5_review",
        input_hash="b" * 64,
        max_attempts=3,
    )
    guard = budget.BudgetGuard()
    call = row(job=job)
    guard.reserve(call)

    kept = ModelCall.objects.get(pk=call.pk)
    assert kept.stage == "l5_review"
    assert budget.current().stages["l5_review"]["reserved_usd"] == budget.text(
        budget.reserved_amount(call.estimated_cost_usd)
    )

    plain = row()
    guard.reserve(plain)
    assert ModelCall.objects.get(pk=plain.pk).stage == ""


def test_a_stage_is_a_label(caps):
    with pytest.raises(ValueError), budget.stage("a trip to the sea"):
        pass
    with pytest.raises(ValueError), budget.stage("x" * 33):
        pass


# --- 7. The counters -----------------------------------------------------------------------


def test_the_call_counter_refuses_at_its_limit_in_the_transaction_of_the_money(caps):
    caps.MAX_LLM_CALLS = 2
    guard = budget.BudgetGuard()
    for _ in range(2):
        call = row()
        guard.reserve(call)
        end(guard, call, actual="0.01000000")
    before = totals(budget.current())

    error = refused(guard, row())

    assert error.code == "budget_exhausted"
    assert error.details["cap"] == "MAX_LLM_CALLS" and error.details["cause"] == "no_room"
    assert error.details["counter"] == {
        "name": "MAX_LLM_CALLS",
        "limit": 2,
        "used": 2,
        "remaining": 0,
    }
    assert totals(budget.current()) == before  # the same transaction: nothing was added
    # The repair of a logical call already counted is not a new logical call.
    first = ModelCall.objects.order_by("created_at").first()
    guard.reserve(row(attempt=2, request_fingerprint=first.request_fingerprint))
    ledger = budget.current()
    assert (ledger.paid_attempts, ledger.logical_calls) == (3, 2)


def test_at_exactly_the_calls_cap_a_rerun_of_a_counted_call_is_admitted(caps):
    """(ruling of the second review, V5) The calls cap admits by the same
    predicate the counter counts with: a re-run of a logical call the ledger
    counted already is no logical call more -- it is admitted where the cap
    stands at its limit, and it counts nothing if it runs."""
    caps.MAX_LLM_CALLS = 1
    guard = budget.BudgetGuard()
    first = row(request_fingerprint="a" * 64)
    guard.reserve(first)
    end(guard, first, actual="0.01000000")
    assert budget.current().logical_calls == 1

    again = row(request_fingerprint="a" * 64)  # the re-run: same key, a new row
    guard.reserve(again)
    end(guard, again, actual="0.01000000")

    ledger = budget.current()
    assert (ledger.logical_calls, ledger.paid_attempts) == (1, 2)


def test_the_token_counter_refuses_once_the_reported_tokens_reached_it(caps):
    caps.MAX_PROJECT_TOKENS = 1000
    guard = budget.BudgetGuard()
    call = row()
    guard.reserve(call)
    end(guard, call, actual="0.01000000", tokens=(600, 400, 100))  # reasoning is inside the output
    before = totals(budget.current())

    error = refused(guard, row())

    assert error.code == "budget_exhausted"
    assert error.details["cap"] == "MAX_PROJECT_TOKENS"
    assert error.details["counter"] == {
        "name": "MAX_PROJECT_TOKENS",
        "limit": 1000,
        "used": 1000,
        "remaining": 0,
    }
    assert totals(budget.current()) == before


def test_the_token_cap_counts_the_bounds_of_the_calls_in_flight(caps):
    """(M2) The share of the token cap is the call's own estimate -- the
    bounds on its row -- never a flat one, and what the calls still in
    flight were reserved for counts too: a call larger than what is left of
    MAX_PROJECT_TOKENS is refused before any request."""
    caps.MAX_PROJECT_TOKENS = 5000
    guard = budget.BudgetGuard()
    in_flight = row(input_bound=2000, output_bound=1000)
    guard.reserve(in_flight)  # 3000 of the cap, nothing reported yet

    error = refused(guard, row(input_bound=1500, output_bound=1000))  # 2500 more: over the cap

    assert error.details["cap"] == "MAX_PROJECT_TOKENS"
    assert error.details["counter"] == {
        "name": "MAX_PROJECT_TOKENS",
        "limit": 5000,
        "used": 3000,
        "remaining": 2000,
    }
    # Settled, what the provider reported takes the place of the bounds.
    end(guard, in_flight, actual="0.01000000", tokens=(600, 300, None))
    guard.reserve(row(input_bound=1500, output_bound=1000))  # 900 reported and 2500: room
    assert budget.current().paid_attempts == 2
    assert budget.current().input_tokens == 600


# --- The rows of the ledger, and what a person writes --------------------------------------


def test_the_ledger_is_one_row_that_holds_numbers_and_labels_only(caps):
    guard = budget.BudgetGuard()
    call = row()
    guard.reserve(call)
    end(guard, call, actual="0.01000000")

    assert BudgetLedger.objects.count() == 1
    with pytest.raises(IntegrityError), transaction.atomic():
        BudgetLedger.objects.create(singleton=2)

    fields = BudgetLedger._meta.get_fields()
    assert {field.name for field in fields} == {
        "singleton",
        "spent_usd",
        "reserved_usd",
        "unknown_usd",
        "logical_calls",
        "paid_attempts",
        "accepted_outputs",
        "input_tokens",
        "output_tokens",
        "reasoning_tokens",
        "stages",
        "frozen",
        "frozen_reason",
        "frozen_model_call_id",
        "frozen_at",
        "created_at",
        "updated_at",
    }
    # The one text column holds one fixed word; the one JSON column holds
    # stage amounts only: the row refuses anything else.
    assert {field.name for field in fields if isinstance(field, CharField)} == {"frozen_reason"}
    assert {field.name for field in fields if isinstance(field, JSONField)} == {"stages"}
    ledger = budget.current()
    for stages in (
        {"PR-07": {"spent_usd": "a prompt written by a person"}},
        {"PR-07": {"spent_usd": 0.1}},
        {"PR-07": {"summary": "0.10000000"}},
        {"PR-07": {"spent_usd": "0.1"}},
        {"a trip to the sea": {}},
        {"PR-07": ["0.10000000"]},
        "text",
    ):
        ledger.stages = stages
        with pytest.raises(IntegrityError), transaction.atomic():
            ledger.save(update_fields=["stages"])
    assert BudgetDecision.objects.count() == 0  # a call writes no decision


def test_a_person_ends_an_unknown_call_at_the_figure_of_the_provider(caps):
    guard = budget.BudgetGuard()
    call = row()
    guard.reserve(call)
    end(guard, call, status="unknown", actual=None)

    decision, ledger = budget.resolve(
        call.id, actual_usd=D("0.02"), reason="Figure of the provider console", actor="tester"
    )

    assert decision.command == Decision.RESOLVED_AT_FIGURE
    assert decision.amount_usd == D("0.02") and decision.model_call_id == call.id
    assert decision.actor == "tester" and decision.reason == "Figure of the provider console"
    assert decision.created_at is not None
    assert (ledger.unknown_usd, ledger.spent_usd, ledger.reserved_usd) == (0, D("0.02"), 0)
    kept = ModelCall.objects.get(pk=call.pk)
    assert (kept.status, kept.actual_cost_usd, kept.error_category) == (
        "failed",
        D("0.02"),
        "timeout",
    )
    assert budget.unended() == []  # nothing is left to end
    # The decision holds what the person did and nothing of a call.
    fields = BudgetDecision._meta.get_fields()
    assert {field.name for field in fields} == {
        "id",
        "command",
        "model_call_id",
        "amount_usd",
        "reason",
        "actor",
        "created_at",
    }
    assert {field.name for field in fields if isinstance(field, CharField)} == {
        "command",
        "reason",
        "actor",
    }


def test_a_call_is_resolved_as_uncharged_by_a_person_only(caps):
    guard = budget.BudgetGuard()
    call = row()
    guard.reserve(call)
    end(guard, call, status="unknown", actual=None)

    decision, ledger = budget.resolve(
        call.id, actual_usd=None, reason="Provider lists no such request", actor="tester"
    )

    assert decision.command == Decision.RESOLVED_UNCHARGED and decision.amount_usd is None
    assert (ledger.unknown_usd, ledger.spent_usd) == (0, 0)
    kept = ModelCall.objects.get(pk=call.pk)
    assert (kept.status, kept.actual_cost_usd) == ("failed", 0)
    # Nothing is left to end for this call, and an unknown id ends nothing.
    with pytest.raises(LookupError):
        budget.resolve(call.id, actual_usd=D("0.02"), reason="again", actor="tester")
    with pytest.raises(LookupError):
        budget.resolve(uuid.uuid4(), actual_usd=None, reason="none", actor="tester")


def test_a_decision_is_append_only_in_the_database(caps):
    """(M7) A decision of a person is never changed or deleted: a trigger of
    the database refuses both, so no code can rewrite or forget what a
    person decided. The refusal is the trigger's own exception."""
    decision = BudgetDecision.objects.create(
        command=Decision.UNFROZEN, reason="The provider's figure was checked", actor="tester"
    )

    with pytest.raises(ProgrammingError), transaction.atomic():
        BudgetDecision.objects.filter(pk=decision.pk).update(reason="a different reason")
    with pytest.raises(ProgrammingError), transaction.atomic():
        BudgetDecision.objects.filter(pk=decision.pk).delete()

    kept = BudgetDecision.objects.get(pk=decision.pk)
    assert (kept.command, kept.reason, kept.actor) == (
        Decision.UNFROZEN,
        "The provider's figure was checked",
        "tester",
    )
    assert BudgetDecision.objects.count() == 1


def test_a_succeeded_call_settled_at_its_cost_is_refused_and_one_without_a_cost_is_ended(caps):
    """(ruling of the second review, V2; was M1's own case) A SUCCEEDED row
    the ledger settled at a known cost is refused: the money stands as it
    settled. One that succeeded without a cost the ledger ever learned is
    ended at the person's figure, once: the figure stands on the row, the
    hold becomes spent, and a second resolve is refused."""
    guard = budget.BudgetGuard()
    call = row()
    guard.reserve(call)
    end(guard, call, actual="0.00080000", tokens=(1000, 200, None))
    before = totals(budget.current())

    with pytest.raises(LookupError, match="succeeded"):
        budget.resolve(
            call.id, actual_usd=D("0.002"), reason="Figure of the provider console", actor="tester"
        )
    assert BudgetDecision.objects.count() == 0
    assert ModelCall.objects.get(pk=call.pk).actual_cost_usd == D("0.0008")
    assert totals(budget.current()) == before  # the money settled already; nothing moves

    # A succeeded call whose cost the ledger never learned: settled unknown.
    other = row(request_fingerprint="9" * 64)
    guard.reserve(other)
    end(guard, other, status="succeeded", actual=None, tokens=(100, 10, None))

    decision, ledger = budget.resolve(
        other.id, actual_usd=D("0.002"), reason="Figure of the provider console", actor="tester"
    )

    assert decision.command == Decision.RESOLVED_AT_FIGURE and decision.amount_usd == D("0.002")
    kept = ModelCall.objects.get(pk=other.pk)
    assert (kept.status, kept.error_category, kept.actual_cost_usd) == (
        "succeeded",
        "",
        D("0.002"),
    )
    assert ledger.spent_usd == before[0] + D("0.002")
    assert ledger.unknown_usd == 0

    with pytest.raises(LookupError):
        budget.resolve(other.id, actual_usd=D("0.02"), reason="again", actor="tester")
    assert BudgetDecision.objects.count() == 1
    assert ModelCall.objects.get(pk=other.pk).actual_cost_usd == D("0.002")


def test_an_abandoned_reservation_is_found_and_ended(caps):
    """A worker that died between the reserve and the settlement: the row is
    still prepared, its estimate still reserved, and a person ends it -- once
    the timeout of the transport has passed (ruling L5: a young one may
    still be answered)."""
    guard = budget.BudgetGuard()
    call = row()
    guard.reserve(call)
    assert budget.unended() == [ModelCall.objects.get(pk=call.pk)]
    with pytest.raises(LookupError):
        # Younger than the timeout: the worker may still answer it.
        budget.resolve(
            call.id, actual_usd=D("0.03"), reason="Never left the worker", actor="tester"
        )

    ModelCall.objects.filter(pk=call.pk).update(
        created_at=timezone.now() - timedelta(seconds=budget.TRANSPORT_TIMEOUT_SECONDS + 5)
    )

    decision, ledger = budget.resolve(
        call.id, actual_usd=D("0.03"), reason="Never left the worker", actor="tester"
    )

    assert (ledger.reserved_usd, ledger.spent_usd, ledger.unknown_usd) == (0, D("0.03"), 0)
    kept = ModelCall.objects.get(pk=call.pk)
    assert (kept.status, kept.error_category, kept.actual_cost_usd) == (
        "failed",
        "internal",
        D("0.03"),
    )
    assert decision.command == Decision.RESOLVED_AT_FIGURE


def test_a_prepared_row_within_the_window_is_still_with_its_worker_under_a_raised_timeout(
    caps,
):
    """(L8, LOW 1) The window follows the deployment: with the text timeout
    raised, a row started within the window is still with its worker and a
    resolve does not end it (today the window was the constant
    ``VISION_TIMEOUT``, 90, and the row was already endable). The row is
    130 seconds old: inside the raised window (150) but past the window the
    process imported (120), so a return to that constant would be seen; and
    the reconcile command classifies it the same way under the override."""
    with override_settings(RUNWARE_TEXT_TIMEOUT_SECONDS=120):
        guard = budget.BudgetGuard()
        call = row()
        guard.reserve(call)
        ModelCall.objects.filter(pk=call.pk).update(
            created_at=timezone.now() - timedelta(seconds=130)
        )
        with pytest.raises(LookupError, match="still with its worker"):
            budget.resolve(call.id, actual_usd=D("0.03"), reason="Never left", actor="tester")
        assert budget_reconcile._classify(ModelCall.objects.get(pk=call.pk)) == (
            "prepared, still with its worker: nothing ends it before the timeout passes"
        )


def test_a_resolution_above_the_estimate_freezes_too(caps):
    guard = budget.BudgetGuard()
    call = row()
    guard.reserve(call)
    end(guard, call, status="unknown", actual=None)

    _, ledger = budget.resolve(
        call.id, actual_usd=D("0.15"), reason="Billed more than estimated", actor="tester"
    )

    assert ledger.frozen is True and ledger.frozen_model_call_id == call.id
    assert ledger.spent_usd == D("0.15") and ledger.unknown_usd == 0


def test_a_reason_holds_words_and_never_a_credential():
    assert budget.reason_text("  Checked against the console ", required=False) == (
        "Checked against the console"
    )
    assert budget.reason_text("  ", required=False) == ""
    with pytest.raises(ApiError):
        budget.reason_text("   ", required=True)
    with pytest.raises(ApiError):
        budget.reason_text("x" * 201, required=False)
    pasted = "found it: " + "q" * 24  # a run of characters without a space
    with pytest.raises(ApiError):
        budget.reason_text(pasted, required=False)


def test_the_accepted_result_of_a_logical_call_is_found(caps):
    guard = budget.BudgetGuard()
    call = row(request_fingerprint="d" * 64)
    assert budget.accepted("l5_review", "d" * 64) is None
    guard.reserve(call)
    assert budget.accepted("l5_review", "d" * 64) is None  # reserved is not accepted
    end(guard, call, actual="0.01000000", tokens=(10, 5, None))
    found = budget.accepted("l5_review", "d" * 64)
    assert found is not None and found.id == call.id and found.status == "succeeded"
    assert budget.accepted("l1", "d" * 64) is None


def test_the_accepted_result_is_scoped_by_its_job(caps, trip):
    """(c) The key of an accepted result is the job, the operation and the
    fingerprint: a result of another job, or of no job, is not this one's."""
    job = Job.objects.create(
        trip=trip,
        revision=trip.current_revision,
        operation="l5_review",
        input_hash="b" * 64,
        max_attempts=3,
    )
    guard = budget.BudgetGuard()
    jobbed = row(job=job, request_fingerprint="d" * 64)
    guard.reserve(jobbed)
    end(guard, jobbed, actual="0.01000000")
    assert budget.accepted("l5_review", "d" * 64, job_id=job.id) is not None
    assert budget.accepted("l5_review", "d" * 64, job_id=uuid.uuid4()) is None  # another job
    assert budget.accepted("l5_review", "d" * 64) is None  # the jobless key is a different one

    jobless = row(request_fingerprint="e" * 64)
    guard.reserve(jobless)
    end(guard, jobless, actual="0.01000000")
    assert budget.accepted("l5_review", "e" * 64) is not None
    assert budget.accepted("l5_review", "e" * 64, job_id=job.id) is None


def test_a_provider_cost_settles_at_it_and_the_two_figures_stay_apart(caps):
    script = Scripted(
        answer('{"issues": [], "summary": "A synthetic review."}', cost_usd=D("0.00100000"))
    )
    done = make_completer(transport=script, guard=budget.BudgetGuard())

    done(review(), trip=None, schema="l5_review")

    (call,) = ModelCall.objects.all()
    assert call.price_snapshot["input_per_million_usd"] == "0.5"
    assert call.estimated_cost_usd > call.actual_cost_usd  # the bound...
    assert call.actual_cost_usd == D("0.001")  # ...kept apart from the figure of the provider
    assert budget.current().spent_usd == D("0.001")
    assert budget.current().reserved_usd == 0


def test_the_numbers_a_caller_reads_are_plain_text_of_eight_places(caps):
    """Money is Decimal of eight places everywhere: the row, the stages, the
    details of a refusal."""
    caps.PROJECT_BUDGET_USD = D("0.15")
    guard = budget.BudgetGuard()
    call = row(estimate="0.10000000")
    guard.reserve(call)

    error = refused(guard, row())

    assert error.details["limit"] == "0.15000000"
    assert error.details["spent"] == "0.00000000"
    # What is held is the reservation: 0.10 with its margin, 0.125 (M6).
    assert error.details["reserved"] == "0.12500000"
    assert error.details["unknown"] == "0.00000000"
    assert error.details["remaining"] == "0.02500000"
    assert error.details["estimated_cost_usd"] == "0.10000000"
    json.dumps(error.payload())  # the shape of spec/02, as JSON
    # The caps can be given outright, as a caller of the guard alone would:
    # here nothing more fits, because the 0.125 held is already over it.
    given = budget.BudgetGuard(
        caps=budget.Caps(
            project_usd=D("0.10"),
            development_usd=None,
            max_calls=None,
            max_tokens=None,
            stage_usd=None,
        )
    )
    assert refused(given, row()).details["cap"] == "PROJECT_BUDGET_USD"
    end(guard, call, actual="0.04000000")
    # 0.04 spent and a reservation of 0.06 -- an estimate of 0.048 with its
    # margin -- exactly the cap.
    given.reserve(row(estimate="0.048"))
    assert refused(given, row(estimate="0.00000001")).details["remaining"] == "0.00000000"
