"""PostgreSQL budget tests. No provider, no real account, no network."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

import pytest
from django.db import connections, transaction

from travelbook.gateway import budget
from travelbook.gateway.models import BudgetAccount, BudgetAttempt, BudgetProject, BudgetState

pytestmark = pytest.mark.django_db


@pytest.fixture
def account():
    return BudgetAccount.objects.create(
        cap_usd=Decimal("5.00"),
        enabled=True,
        reconciled=True,
        external_by_stage=dict.fromkeys(budget.STAGES, "0.00"),
    )


def project(cap="1.00", calls=10, tokens=100000):
    return BudgetProject.objects.create(
        id=uuid4(), cap_usd=Decimal(cap), call_cap=calls, token_cap=tokens
    )


def quote(amount="0.10", modality="text", verified=True, tokens=100):
    return budget.Quote(
        modality,
        Decimal(amount),
        tokens,
        "c" * 64,
        "synthetic-model",
        "https://runware.ai/docs",
        verified,
    )


def reserve(scope, key="a", amount="0.10", stage="PR-07", **kwargs):
    return budget.reserve(scope.pk, stage, key * 64, quote(amount, **kwargs))


def test_missing_or_unreconciled_scope_is_closed(account):
    scope = project()
    account.reconciled = False
    account.save()
    with pytest.raises(budget.BudgetDenied, match="budget_paused"):
        reserve(scope)
    account.reconciled = True
    account.external_by_stage = {}
    account.save()
    with pytest.raises(budget.BudgetDenied, match="unreconciled_external_spend"):
        reserve(scope)
    assert BudgetAttempt.objects.count() == 0


def test_candidate_price_does_not_authorize(account):
    with pytest.raises(budget.BudgetDenied, match="unverified_price"):
        reserve(project(), verified=False)


def test_stage_shared_across_projects_and_modalities(account):
    first, second = project(cap="2.00"), project()
    reserve(first, amount="1.40", stage="PR-32")
    with pytest.raises(budget.BudgetDenied, match="budget_paused"):
        reserve(second, amount="0.11", stage="PR-32", modality="art", tokens=0)
    reserve(second, amount="0.10", stage="PR-32", modality="art", tokens=0)
    assert BudgetAttempt.objects.count() == 2


def test_external_and_global_cap(account):
    account.external_by_stage["PR-22"] = "0.45"
    account.cap_usd = Decimal("0.50")
    account.save()
    with pytest.raises(budget.BudgetDenied, match="budget_paused"):
        reserve(project(), amount="0.06")
    reserve(project(), amount="0.05")


def test_project_token_and_call_caps(account):
    scope = project(tokens=100, calls=1)
    reserve(scope, amount="0.01", tokens=100)
    with pytest.raises(budget.BudgetDenied, match="budget_paused"):
        reserve(scope, key="b", amount="0.01", tokens=1)


def test_unknown_holds_reservation_and_refuses_retry(account):
    scope = project()
    attempt = reserve(scope)
    budget.begin_dispatch(attempt.pk)
    with pytest.raises(budget.BudgetDenied, match="already_dispatched"):
        budget.begin_dispatch(attempt.pk)
    budget.mark_unknown(attempt.pk)
    budget.mark_unknown(attempt.pk)
    attempt.refresh_from_db()
    assert attempt.state == BudgetState.UNKNOWN
    assert attempt.charged_usd == Decimal("0.10")
    with pytest.raises(budget.BudgetDenied, match="unknown_outcome"):
        budget.release_undispatched(attempt.pk)
    with pytest.raises(budget.BudgetDenied, match="retry_not_authorized"):
        reserve(scope)


def test_estimated_is_not_actual_and_cannot_release_reservation(account):
    scope = project()
    attempt = reserve(scope)
    budget.begin_dispatch(attempt.pk)
    budget.settle_estimate(attempt.pk, Decimal("0.02"))
    attempt.refresh_from_db()
    assert attempt.state == BudgetState.ESTIMATED
    assert attempt.estimated_usd == Decimal("0.02")
    assert attempt.actual_usd is None
    assert attempt.charged_usd == Decimal("0.10")
    budget.settle_actual(attempt.pk, actual=Decimal("0.03"), tokens=80)
    attempt.refresh_from_db()
    assert attempt.state == BudgetState.ACTUAL
    assert attempt.actual_usd == Decimal("0.03")
    assert attempt.charged_usd == Decimal("0.03")
    assert attempt.charged_tokens == 80


def test_actual_overrun_freezes_and_replay_does_not_double_count(account):
    attempt = reserve(project())
    budget.begin_dispatch(attempt.pk)
    budget.settle_actual(attempt.pk, actual=Decimal("0.12"), tokens=90)
    budget.settle_actual(attempt.pk, actual=Decimal("0.12"), tokens=90)
    account.refresh_from_db()
    assert account.frozen
    attempt.refresh_from_db()
    assert attempt.charged_usd == Decimal("0.12")
    with pytest.raises(budget.BudgetDenied, match="budget_paused"):
        reserve(project())


def test_one_explicit_repair_only(account):
    scope = project()
    attempt = reserve(scope)
    budget.begin_dispatch(attempt.pk)
    budget.settle_actual(attempt.pk, actual=Decimal("0.01"), tokens=90, allow_repair=True)
    second = reserve(scope)
    assert second.number == 2
    budget.begin_dispatch(second.pk)
    budget.settle_actual(second.pk, actual=Decimal("0.01"), tokens=90, allow_repair=True)
    with pytest.raises(budget.BudgetDenied, match="retry_not_authorized"):
        reserve(scope)


def test_only_undispatched_can_be_released(account):
    scope = project()
    first = reserve(scope)
    budget.release_undispatched(first.pk)
    first.refresh_from_db()
    assert first.state == BudgetState.RELEASED
    assert first.charged_usd == 0
    assert reserve(scope).number == 2


def test_verified_price_quote_uses_decimal():
    result = budget.quote_text(
        modality="vision",
        max_input=2270,
        max_output=500,
        input_per_million=Decimal("0.102"),
        output_per_million=Decimal("0.297"),
        snapshot_hash="c" * 64,
        model="synthetic-model",
        source="https://runware.ai/docs",
        verified=True,
    )
    assert result.reserved_usd == Decimal("0.00038004")
    assert result.token_bound == 2770


@pytest.mark.django_db(transaction=True)
def test_concurrent_reservations_cannot_overspend_stage(account):
    scopes = [project(), project()]
    barrier = Barrier(2)

    def try_reserve(scope):
        try:
            barrier.wait(timeout=10)
            reserve(scope, amount="0.15")
            return True
        except budget.BudgetDenied as error:
            assert str(error) == "budget_paused"
            return False
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(try_reserve, scope) for scope in scopes]
        assert sorted(future.result(timeout=15) for future in futures) == [False, True]
    assert BudgetAttempt.objects.count() == 1


def test_paid_stage_cannot_use_another_modality(account):
    with pytest.raises(budget.BudgetDenied, match="wrong_stage_modality"):
        reserve(project(), modality="art", tokens=0)
    with pytest.raises(budget.BudgetDenied, match="wrong_stage_modality"):
        reserve(project(), stage="PR-22")


def test_reservation_must_commit_before_external_io(account):
    scope = project()
    with transaction.atomic(), pytest.raises(RuntimeError, match="durable"):
        reserve(scope)
    assert BudgetAttempt.objects.count() == 0


def test_new_cap_is_checked_again_at_dispatch(account):
    scope = project()
    attempt = reserve(scope)
    account.cap_usd = Decimal("0.05")
    account.save()
    with pytest.raises(budget.BudgetDenied, match="budget_paused"):
        budget.begin_dispatch(attempt.pk)
    attempt.refresh_from_db()
    assert attempt.state == BudgetState.RESERVED


def test_concurrency_gate_applies_to_dispatched_attempts(account, settings):
    settings.MAX_TEXT_CONCURRENCY = 1
    scope = project()
    first = reserve(scope, key="a", amount="0.01")
    second = reserve(scope, key="b", amount="0.01")
    budget.begin_dispatch(first.pk)
    with pytest.raises(budget.BudgetDenied, match="concurrency_paused"):
        budget.begin_dispatch(second.pk)
    budget.mark_unknown(first.pk)
    budget.begin_dispatch(second.pk)
    first.refresh_from_db()
    assert first.charged_usd == Decimal("0.01")
