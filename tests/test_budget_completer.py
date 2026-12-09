"""The completer (PR-06) behind the budget guard of PR-07, over scripted
transports: two attempts at most, each its own reservation, and a report
that says what the calls did. A script here is never live evidence."""

import statistics
from decimal import Decimal

import pytest

from tests.test_budget_guard import FLASH, configure
from tests.test_gateway_completer import GOOD, L1_TEXT, NOT_JSON, review, rows, vision
from tests.test_gateway_transport import Scripted, answer
from travelbook.core.errors import ApiError
from travelbook.gateway import budget, completer
from travelbook.gateway.completer import make_completer
from travelbook.gateway.models import BudgetDecision, Decision, ModelCall
from travelbook.gateway.transport import TransportError, Usage
from travelbook.jobs.models import Job

pytestmark = pytest.mark.django_db

D = Decimal


@pytest.fixture
def caps(settings):
    """A priced snapshot and a project budget; no development caps, no counters."""
    configure(settings)
    return settings


# --- 3. Two attempts at most ---------------------------------------------------------------


def test_an_accepted_key_is_not_paid_again_until_a_person_frees_it(caps, trip):
    """(c) A key whose earlier call of the same job was accepted already is
    not paid twice: the second payment is refused before anything is
    written -- typed, not retryable, a code the job runner pauses on -- and
    the operator's accept sets the key free, so that asking again pays."""
    job = Job.objects.create(
        trip=trip,
        revision=trip.current_revision,
        operation="l5_review",
        input_hash="b" * 64,
        max_attempts=3,
    )
    script = Scripted(
        answer(GOOD, usage=Usage(1000, 200), provider_request_id="req_first"),
        answer(GOOD, usage=Usage(1000, 200), provider_request_id="req_second"),
    )
    done = make_completer(transport=script, guard=budget.BudgetGuard())

    done(review(), trip=trip, job=job, schema="l5_review")  # paid and accepted

    with pytest.raises(ApiError) as caught:
        done(review(), trip=trip, job=job, schema="l5_review")

    error = caught.value
    assert (error.code, error.status, error.retryable) == (completer.RESULT_ACCEPTED, 429, False)
    assert error.job_id == str(job.id)
    assert len(script.requests) == 1  # the second payment was refused
    assert ModelCall.objects.count() == 1  # and no row was written for it
    assert budget.current().paid_attempts == 1  # and nothing was reserved
    (first,) = rows()
    assert budget.accepted("l5_review", first.request_fingerprint, job_id=job.id) is not None

    BudgetDecision.objects.create(
        command=Decision.ACCEPTED, model_call_id=first.id, reason="The answer stands", actor="t"
    )

    result = done(review(), trip=trip, job=job, schema="l5_review")

    assert result.model_call_id == ModelCall.objects.get(provider_request_id="req_second").id
    assert len(script.requests) == 2
    # The new call is the standing result; the freed one is not.
    freed_second = ModelCall.objects.get(provider_request_id="req_second")
    standing = budget.accepted("l5_review", freed_second.request_fingerprint, job_id=job.id)
    assert standing is not None and standing.id == freed_second.id


# --- The attempts of one logical call ------------------------------------------------------


def test_an_invalid_output_is_repaired_once_and_the_ledger_sees_both_attempts(caps):
    script = Scripted(
        answer(NOT_JSON, provider_request_id="req_1", duration_ms=20),
        answer(GOOD, usage=Usage(1000, 200), provider_request_id="req_2", duration_ms=35),
        answer(GOOD, usage=Usage(1000, 200), provider_request_id="req_3"),  # the next call
    )
    done = make_completer(transport=script, guard=budget.BudgetGuard())

    with budget.stage("PR-07"):
        result = done(review(), trip=None, schema="l5_review")

    first, second = rows()
    assert first.request_fingerprint == second.request_fingerprint  # one logical call
    assert (first.attempt, second.attempt) == (1, 2)
    assert (first.status, first.error_category) == ("failed", "invalid_output")
    assert second.status == "succeeded" and result.model_call_id == second.id
    assert len(script.requests) == 2
    # Two reservations and two settlements, in order: the repair is reserved
    # only after the first attempt is settled.
    assert first.reserved_at is not None and second.reserved_at is not None
    assert first.settled_at is not None and second.settled_at is not None
    assert first.reserved_at <= first.settled_at <= second.reserved_at <= second.settled_at
    assert (first.stage, second.stage) == ("PR-07", "PR-07")

    ledger = budget.current()
    assert (ledger.logical_calls, ledger.paid_attempts, ledger.accepted_outputs) == (1, 2, 1)
    assert ledger.reserved_usd == 0
    assert ledger.spent_usd == D("0.00080000")  # the repair: 1000 x 0.5 + 200 x 1.5, per million
    # The first attempt reported no usage: its cost is unknown, and its
    # reservation -- the estimate with its margin (M6) -- stays charged: a
    # repair is not free.
    assert ledger.unknown_usd == budget.reserved_amount(first.estimated_cost_usd)
    stage = ledger.stages["PR-07"]
    assert stage["unknown_usd"] == budget.text(budget.reserved_amount(first.estimated_cost_usd))
    assert stage["spent_usd"] == "0.00080000" and stage["reserved_usd"] == "0.00000000"

    # The next call of another prompt is a second logical call.
    done(review(user="Another synthetic manuscript."), trip=None, schema="l5_review")
    assert budget.current().logical_calls == 2


def test_the_second_attempt_that_is_refused_by_the_budget_ends_the_call(caps):
    # Room for the first attempt alone: one reservation of 0.007555 (the
    # estimate of 0.006044 with its margin), not two.
    caps.PROJECT_BUDGET_USD = D("0.00760000")
    script = Scripted(answer(NOT_JSON), answer(GOOD, usage=Usage(1000, 200)))
    done = make_completer(transport=script, guard=budget.BudgetGuard())

    with pytest.raises(ApiError) as caught:
        done(review(), trip=None, schema="l5_review")

    error = caught.value
    assert (error.code, error.status, error.retryable) == ("budget_exhausted", 429, False)
    assert error.details["cause"] == "no_room" and error.details["pause"] is True
    assert len(script.requests) == 1  # the repair was not made
    first, second = rows()
    assert (second.attempt, second.status, second.error_category) == (2, "failed", "budget")
    assert second.reserved_at is None and second.settled_at is None
    ledger = budget.current()
    assert (ledger.logical_calls, ledger.paid_attempts) == (1, 1)
    assert ledger.unknown_usd == budget.reserved_amount(first.estimated_cost_usd)
    assert ledger.reserved_usd == 0


def test_a_third_attempt_is_never_made(caps):
    script = Scripted(answer(NOT_JSON), answer(NOT_JSON), answer(GOOD))
    done = make_completer(transport=script, guard=budget.BudgetGuard())

    with pytest.raises(ApiError) as caught:
        done(review(), trip=None, schema="l5_review")

    assert caught.value.code == "invalid_contract"
    assert len(script.requests) == 2
    ledger = budget.current()
    assert (ledger.logical_calls, ledger.paid_attempts, ledger.accepted_outputs) == (1, 2, 0)
    assert ledger.unknown_usd == sum(
        budget.reserved_amount(row.estimated_cost_usd) for row in rows()
    )


# --- 10. The report says what the calls did ------------------------------------------------


def test_the_report_says_what_the_calls_did(caps):
    """Three logical calls, one repair, one timeout."""
    script = Scripted(
        answer(GOOD, usage=Usage(1000, 200), provider_request_id="req_a", duration_ms=42),
        answer(NOT_JSON, provider_request_id="req_b1", duration_ms=31),
        answer(GOOD, usage=Usage(900, 150), provider_request_id="req_b2", duration_ms=77),
        TransportError("timeout", provider_request_id="req_c1"),
    )
    done = make_completer(transport=script, guard=budget.BudgetGuard())
    done(review(user="Manuscript A."), trip=None, schema="l5_review")
    done(review(user="Manuscript B."), trip=None, schema="l5_review")
    with pytest.raises(ApiError) as caught:
        done(review(user="Manuscript C."), trip=None, schema="l5_review")
    assert caught.value.code == "outcome_unknown"

    by_id = {row.provider_request_id: row for row in rows()}
    assert len(by_id) == 4
    accepted = by_id["req_a"].actual_cost_usd + by_id["req_b2"].actual_cost_usd
    assert accepted == D("0.00147500")  # (1000 x 0.5 + 200 x 1.5 + 900 x 0.5 + 150 x 1.5) / 1e6
    unknown = budget.reserved_amount(by_id["req_b1"].estimated_cost_usd) + budget.reserved_amount(
        by_id["req_c1"].estimated_cost_usd
    )

    ledger = budget.current()
    assert (ledger.logical_calls, ledger.paid_attempts, ledger.accepted_outputs) == (3, 4, 2)
    assert (ledger.spent_usd, ledger.reserved_usd, ledger.unknown_usd) == (accepted, 0, unknown)
    assert (ledger.input_tokens, ledger.output_tokens, ledger.reasoning_tokens) == (1900, 350, 0)

    report = budget.report()

    assert report["ledger"]["spent_usd"] == "0.00147500"
    assert report["ledger"]["unknown_usd"] == budget.text(unknown)
    assert report["ledger"]["charged_usd"] == budget.text(accepted + unknown)
    assert (report["ledger"]["logical_calls"], report["ledger"]["paid_attempts"]) == (3, 4)
    assert (report["ledger"]["input_tokens"], report["ledger"]["output_tokens"]) == (1900, 350)
    durations = sorted(row.duration_ms for row in rows())
    assert {31, 42, 77} <= set(durations)  # three were scripted; the timeout was clocked
    (group,) = report["by_operation_and_model"]
    assert group == {
        "operation": "l5_review",
        "model": FLASH,
        "logical_calls": 3,
        "paid_attempts": 4,
        "accepted_outputs": 2,
        "failures": {"invalid_output": 1, "timeout": 1},
        "unknown_outcomes": 1,
        "in_flight": 0,
        "latency_ms": {
            "measured": 4,
            "median": statistics.median(durations),
            "slowest": max(durations),
        },
        # The bounds the calls were estimated with, beside what the provider
        # counted; and both figures of cost, with where each actual came from.
        "tokens": {
            "input": 1900,
            "output": 350,
            "reasoning": 0,
            "unreported_attempts": 2,
            "input_bound": sum(row.input_bound for row in rows()),
            "output_bound": sum(row.output_bound for row in rows()),
        },
        "cost_usd": {
            "estimated": budget.text(sum(row.estimated_cost_usd for row in rows())),
            "actual": "0.00147500",
            "provider": "0.00000000",
            "sources": {"unknown": 2, "usage": 2},
            "held_unknown": budget.text(unknown),
        },
    }
    # What each cap still allows, from the same numbers.
    (project,) = [cap for cap in report["caps"] if cap["name"] == "PROJECT_BUDGET_USD"]
    assert project == {
        "name": "PROJECT_BUDGET_USD",
        "limit": "1.00000000",
        "used": budget.text(accepted + unknown),
        "remaining": budget.text(D("1.00") - accepted - unknown),
    }


def test_the_report_carries_the_provider_s_figure_and_its_source(caps):
    """(M5) The report carries both figures of cost -- the one computed from
    the reported usage at the prices of the snapshot, and the cost the
    provider itself stated, with where each actual came from; the estimate is
    kept apart from both and never shown as measured."""
    script = Scripted(
        answer(GOOD, usage=Usage(1000, 200), cost_usd=D("0.003"), provider_request_id="req_p1"),
        answer(GOOD, cost_usd=D("0.002"), provider_request_id="req_p2"),
    )
    done = make_completer(transport=script, guard=budget.BudgetGuard())
    done(review(), trip=None, schema="l5_review")
    done(review(user="Another synthetic manuscript."), trip=None, schema="l5_review")

    (group,) = budget.report()["by_operation_and_model"]

    assert group["cost_usd"]["estimated"] == budget.text(
        sum(row.estimated_cost_usd for row in rows())
    )
    assert group["cost_usd"]["actual"] == "0.00280000"  # 0.0008 computed, 0.002 provider-sourced
    assert group["cost_usd"]["provider"] == "0.00500000"  # what the provider stated, beside it
    assert group["cost_usd"]["sources"] == {"provider": 1, "usage": 1}
    assert group["cost_usd"]["held_unknown"] == "0.00000000"


def test_the_report_is_empty_before_the_first_call_and_names_an_empty_ledger(caps):
    report = budget.report()
    assert report["ledger"]["spent_usd"] == "0.00000000"
    assert report["ledger"]["frozen"] is False and report["ledger"]["stages"] == {}
    assert report["by_operation_and_model"] == []


def test_the_report_passes_over_a_call_the_budget_refused(caps):
    caps.PROJECT_BUDGET_USD = None
    script = Scripted(answer(GOOD, usage=Usage(1000, 200)))
    done = make_completer(transport=script, guard=budget.BudgetGuard())
    with pytest.raises(ApiError):
        done(review(), trip=None, schema="l5_review")
    report = budget.report()
    assert report["by_operation_and_model"] == []  # it cost nothing and counts nowhere
    assert report["caps"] is not None and report["caps"][0]["limit"] is None


def test_the_accepted_attempt_of_a_logical_call_is_found_after_the_call(caps):
    script = Scripted(answer(GOOD, usage=Usage(1000, 200)))
    done = make_completer(transport=script, guard=budget.BudgetGuard())
    done(review(), trip=None, schema="l5_review")
    (row,) = rows()
    found = budget.accepted("l5_review", row.request_fingerprint)
    assert found is not None and found.id == row.id
    assert budget.accepted("l5_review", "0" * 64) is None


def test_a_vision_call_is_reserved_with_its_picture_and_settled_at_its_usage(caps):
    script = Scripted(answer(L1_TEXT, usage=Usage(2400, 310, 40), duration_ms=900))
    done = make_completer(transport=script, guard=budget.BudgetGuard())

    done(vision(b"RIFF\x10\x00\x00\x00WEBPVP8 \x0c\x00\x00\x00synthetic"), trip=None, schema="l1")

    (row,) = rows()
    assert row.operation == "l1" and row.model == "google:gemma@4-31b"
    # (2400 x 1 + 310 x 2) / 1e6, at the synthetic prices of L1.
    assert row.actual_cost_usd == D("0.00302000")
    ledger = budget.current()
    assert (ledger.spent_usd, ledger.reserved_usd, ledger.unknown_usd) == (D("0.00302"), 0, 0)
    assert (ledger.input_tokens, ledger.output_tokens, ledger.reasoning_tokens) == (2400, 310, 40)
    (group,) = budget.report()["by_operation_and_model"]
    assert (group["operation"], group["model"]) == ("l1", "google:gemma@4-31b")
    assert group["latency_ms"] == {"measured": 1, "median": 900, "slowest": 900}
