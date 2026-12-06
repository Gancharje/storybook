"""Real ledger and queue integration with an injected, non-network HTTP sender."""

import json
from decimal import Decimal

import pytest

from tests.handoff import example
from travelbook.gateway import budget, live
from travelbook.gateway.models import BudgetAccount, BudgetAttempt, BudgetProject, ModelCall
from travelbook.gateway.prompts import build_prompt
from travelbook.gateway.services import complete
from travelbook.jobs import services as jobs
from travelbook.jobs.interface import JobFailure

pytestmark = pytest.mark.django_db


@pytest.fixture
def prepared(trip, settings, tmp_path, monkeypatch):
    settings.LLM_MODE = "live"
    settings.RUNWARE_API_KEY = "synthetic-test-value"
    settings.RUNWARE_BASE_URL = "https://api.runware.ai/v1"
    settings.RUNWARE_MODEL_L2 = "deepseek:v4@flash"
    settings.PROJECT_BUDGET_USD = Decimal("1.00")
    settings.DEV_TOTAL_BUDGET_USD = Decimal("5.00")
    settings.MAX_LLM_CALLS = 20
    settings.MAX_PROJECT_TOKENS = 1000000
    settings.MAX_LLM_ATTEMPTS = 2
    settings.MAX_TEXT_CONCURRENCY = 2
    config = {
        "provider": "runware",
        "api_base": settings.RUNWARE_BASE_URL,
        "verified_live": True,
        "approved_stage": "PR-33",
        "models": {
            settings.RUNWARE_MODEL_L2: {
                "kind": "chat",
                "modalities": ["text"],
                "capability_verified": True,
                "price_verified": True,
                "privacy_verified": True,
                "input_bound_approved": True,
                "verified_at": "2026-01-01",
                "context_tokens_verified": 100000,
                "accepted_response_models": [settings.RUNWARE_MODEL_L2],
                "input_per_million_usd": "0.076",
                "output_per_million_usd": "0.153",
                "source": "https://runware.ai/docs",
                "cost_path": ["cost"],
                "operations": {
                    "l2": {
                        "max_input_tokens": 90000,
                        "max_output_tokens": 10000,
                        "max_wire_bytes": 100000,
                        "limit_field": "max_tokens",
                    }
                },
            }
        },
    }
    settings.MODEL_CONFIG_PATH = tmp_path / "verified-synthetic.json"
    settings.MODEL_CONFIG_PATH.write_text(json.dumps(config), encoding="utf-8")
    account = BudgetAccount.objects.create(
        cap_usd=Decimal("5.00"),
        enabled=True,
        reconciled=True,
        external_by_stage=dict.fromkeys(budget.STAGES, "0.00"),
    )
    BudgetProject.objects.create(
        id=trip.pk, cap_usd=Decimal("1.00"), call_cap=20, token_cap=1000000
    )
    monkeypatch.setattr(jobs, "_dispatch", lambda _id: None)
    request = build_prompt("l2", {"private": "fixture secret text"})
    job = jobs.enqueue(
        trip,
        revision=1,
        operation="l2",
        input_hash="a" * 64,
        prompt_version=request.prompt_version,
        config_version="synthetic",
        payload={},
    )
    job = jobs.claim(job.id)

    def forbidden(*args, **kwargs):
        pytest.fail("A test must inject the HTTP sender before any call.")

    monkeypatch.setattr(live, "make_client", forbidden)
    return request, job, account


def reply(data=None, *, cost="0.000123"):
    return {
        "id": "synthetic-provider-call",
        "model": "deepseek:v4@flash",
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"content": json.dumps(example("l2") if data is None else data)},
            }
        ],
        "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
        "cost": cost,
    }


def install(monkeypatch, replies):
    """The HTTP transport is replaced, not the budget or validators."""
    sent = []
    pending = iter(replies)

    def send(payload):
        attempt = BudgetAttempt.objects.get(state="dispatched")
        row = ModelCall.objects.get(budget_attempt_id=attempt.pk)
        assert row.status == "dispatched"
        assert attempt.charged_usd == attempt.reserved_usd
        sent.append(payload)
        value = next(pending)
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(live, "make_client", lambda: None)
    monkeypatch.setattr(live, "http_sender", lambda *_args: send)
    return sent


def test_actual_cost_settled_before_return_and_no_duplicate(trip, prepared, monkeypatch):
    request, job, _ = prepared
    sent = install(monkeypatch, [reply()])
    answer = complete(request, trip=trip, job=job, schema="l2")
    row = ModelCall.objects.get(pk=answer.model_call_id)
    attempt = BudgetAttempt.objects.get(pk=row.budget_attempt_id)
    assert row.status == "accepted"
    assert row.cost_usd == attempt.charged_usd == Decimal("0.000123")
    assert attempt.state == "actual" and attempt.charged_tokens == 120
    assert json.loads(row.raw_content) == json.dumps(example("l2"))
    assert "fixture secret text" not in str(row.__dict__)
    with pytest.raises(JobFailure, match="budget_paused"):
        complete(request, trip=trip, job=job, schema="l2")
    assert len(sent) == 1


def test_one_schema_repair_has_its_own_reservation(trip, prepared, monkeypatch):
    request, job, _ = prepared
    sent = install(monkeypatch, [reply({}), reply()])
    answer = complete(request, trip=trip, job=job, schema="l2")
    assert answer.data == example("l2")
    assert len(sent) == 2
    first, second = BudgetAttempt.objects.order_by("number")
    assert first.logical_key == second.logical_key and second.number == 2
    assert first.repair_allowed
    assert list(ModelCall.objects.order_by("created_at").values_list("status", flat=True)) == [
        "failed",
        "accepted",
    ]
    assert "previous_output" in sent[1]["messages"][1]["content"]


def test_unknown_outcome_holds_full_reserve(trip, prepared, monkeypatch):
    request, job, _ = prepared
    sent = install(monkeypatch, [TimeoutError("private connection detail")])
    with pytest.raises(JobFailure, match="unknown_outcome"):
        complete(request, trip=trip, job=job, schema="l2")
    attempt = BudgetAttempt.objects.get()
    assert attempt.state == "unknown" and attempt.charged_usd == attempt.reserved_usd
    row = ModelCall.objects.get()
    assert row.error_code == "unknown_outcome" and row.raw_content == ""
    with pytest.raises(JobFailure, match="budget_paused"):
        complete(request, trip=trip, job=job, schema="l2")
    assert len(sent) == 1


def test_missing_cost_is_estimated_but_full_reserve_is_retained(trip, prepared, monkeypatch):
    request, job, _ = prepared
    install(monkeypatch, [reply(cost=None)])
    answer = complete(request, trip=trip, job=job, schema="l2")
    attempt = BudgetAttempt.objects.get()
    assert answer.cost_usd is None
    assert attempt.state == "estimated" and attempt.actual_usd is None
    assert attempt.estimated_usd == Decimal("0.00001066")
    assert attempt.charged_usd == attempt.reserved_usd


def test_unreconciled_account_blocks_before_network(trip, prepared, monkeypatch):
    request, job, account = prepared
    account.reconciled = False
    account.save()
    sent = install(monkeypatch, [])
    with pytest.raises(JobFailure, match="budget_paused") as failure:
        complete(request, trip=trip, job=job, schema="l2")
    assert failure.value.paused
    assert sent == []
    assert not BudgetAttempt.objects.exists()


def test_candidate_config_cannot_authorize(trip, prepared, settings):
    request, job, _ = prepared
    data = json.loads(settings.MODEL_CONFIG_PATH.read_text())
    data["verified_live"] = False
    settings.MODEL_CONFIG_PATH.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(JobFailure, match="budget_paused"):
        complete(request, trip=trip, job=job, schema="l2")
    assert not BudgetAttempt.objects.exists()


def test_cancel_before_send_releases_without_provider_call(trip, prepared, monkeypatch):
    request, job, _ = prepared
    job.cancel_requested = True
    job.save(update_fields=["cancel_requested"])
    sent = install(monkeypatch, [])
    with pytest.raises(JobFailure, match="not_dispatched"):
        complete(request, trip=trip, job=job, schema="l2")
    assert sent == []
    attempt = BudgetAttempt.objects.get()
    assert attempt.state == "released" and attempt.charged_usd == 0
    assert not ModelCall.objects.exists()


def test_unexpected_provider_model_cannot_be_accepted(trip, prepared, monkeypatch):
    request, job, account = prepared
    value = reply()
    value["model"] = "unexpected"
    sent = install(monkeypatch, [value])
    with pytest.raises(JobFailure, match="invalid_contract"):
        complete(request, trip=trip, job=job, schema="l2")
    account.refresh_from_db()
    assert account.frozen and len(sent) == 1
    assert ModelCall.objects.get().error_code == "unexpected_model"
