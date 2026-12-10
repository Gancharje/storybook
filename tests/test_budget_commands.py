"""The commands of PR-07, against real rows: the report, the reconciliation
by a person, and the gate ``gateway_probe`` -- its refusals, its paid path
over a scripted transport that stands where the provider would, and its
offline rehearsal.

Nothing here reaches a network: where the paid path runs, the class of the
live transport is replaced by a scripted one and no client or socket can be
made. A script here is never live evidence."""

import contextlib
import hashlib
import json
import logging
import re
import uuid
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, IntegrityError
from django.test import override_settings
from django.utils import timezone

from tests import handoff
from tests.l1 import Photos, Upload, add_photos, for_photo, move_on
from tests.test_budget_guard import FLASH, configure, end, row, stage_file
from tests.test_gateway_completer import (
    GOOD,
    L1_TEXT,
    NOT_JSON,
    SNAPSHOT,
    Guard,
    review,
    rows,
    vision,
)
from tests.test_gateway_runtime import no_network
from tests.test_gateway_transport import Scripted, answer
from tests.tools import make_photos
from travelbook.contracts.loader import schema_problems
from travelbook.core.errors import ApiError, conflict, not_found
from travelbook.gateway import budget, runtime, transport
from travelbook.gateway.completer import make_completer
from travelbook.gateway.management.commands import gateway_probe as gate
from travelbook.gateway.models import BudgetDecision, BudgetLedger, Decision, ModelCall
from travelbook.gateway.transport import TransportError, Usage, load_fixtures
from travelbook.jobs import services as jobs_services
from travelbook.jobs.models import Job
from travelbook.knowledge.models import PhotoAnalysis
from travelbook.trips.models import Revision, Trip

pytestmark = pytest.mark.django_db

D = Decimal
GEMMA = "google:gemma@4-31b"
FLASH_ONLY = "deepseek:v4@flash"
UNPRICED = "deepseek:v4.1@flash"
ANSWERS = Path(__file__).resolve().parent / "fixtures" / "gateway" / "probe"
PROBE_ANSWER = {"issues": [], "summary": "probe"}
THE_CALL_KEYS = {
    "call",
    "model",
    "provider_request_id",
    "usage",
    "estimated_cost_usd",
    "actual_cost_usd",
    "observed",
}
# A stand-in for the provider credential: constant, uniform, not a key.
STAND_IN = "stand" + "-in-" + "x" * 24


@pytest.fixture
def caps(settings):
    configure(settings)
    return settings


def run(*args) -> str:
    """A command, with everything it writes collected."""
    out, err = StringIO(), StringIO()
    call_command(*args, stdout=out, stderr=err)
    return out.getvalue() + err.getvalue()


def money_of(ledger) -> tuple:
    return (ledger.spent_usd, ledger.reserved_usd, ledger.unknown_usd)


def scenario(guard=None) -> None:
    """Three logical calls, one repair, one timeout."""
    script = Scripted(
        answer(GOOD, usage=Usage(1000, 200), provider_request_id="req_a", duration_ms=42),
        answer(NOT_JSON, provider_request_id="req_b1", duration_ms=31),
        answer(GOOD, usage=Usage(900, 150), provider_request_id="req_b2", duration_ms=77),
        TransportError("timeout", provider_request_id="req_c1"),
    )
    done = make_completer(transport=script, guard=guard or budget.BudgetGuard())
    done(review(user="Manuscript A."), trip=None, schema="l5_review")
    done(review(user="Manuscript B."), trip=None, schema="l5_review")
    with pytest.raises(ApiError):
        done(review(user="Manuscript C."), trip=None, schema="l5_review")


def live_settings(caps, tmp_path, **changes) -> None:
    """Everything that lets the paid gate run."""
    caps.LLM_MODE = "live"
    caps.RUNWARE_API_KEY = STAND_IN
    caps.PROJECT_BUDGET_USD = D("5.00")
    caps.DEV_STAGE_BUDGETS_PATH = stage_file(tmp_path / "ledger.json", stages={"PR-07": "0.25"})
    for name, value in changes.items():
        setattr(caps, name, value)


def gate_over(monkeypatch, *script, paid: bool = False) -> Scripted:
    """The live transport replaced by a script: no client is ever made. With
    ``paid`` the script is one that can pay -- the gate must give every call
    its job, as the live transport's completer requires."""
    scripted = (PaidScripted if paid else Scripted)(*script)
    monkeypatch.setattr(transport, "RunwareTransport", lambda: scripted)
    return scripted


class PaidScripted(Scripted):
    """A scripted transport that can pay, standing where the live one would."""

    PAID = True


ANSWERED = json.dumps(PROBE_ANSWER)
VISION_ANSWERED = json.dumps(gate.EXPECTED_VISION)


def the_gate_printed(*args) -> tuple[str, int | None]:
    """The gate as it prints, with its exit: a gate that stopped exits with 1
    (ruling of the second review, V10), and the document is read all the
    same -- ``stopped``, never the exit alone."""
    out, err = StringIO(), StringIO()
    code = None
    try:
        call_command("gateway_probe", *args, stdout=out, stderr=err)
    except SystemExit as caught:
        code = caught.code
    return out.getvalue() + err.getvalue(), code


def the_gate(*args) -> dict:
    return json.loads(the_gate_printed(*args)[0])


# --- budget_report -------------------------------------------------------------------------


def test_the_report_command_prints_the_report_as_json_and_as_text(caps):
    scenario()

    report = json.loads(run("budget_report", "--json"))

    assert report == json.loads(json.dumps(budget.report()))
    (group,) = report["by_operation_and_model"]
    assert (group["logical_calls"], group["paid_attempts"], group["accepted_outputs"]) == (3, 4, 2)
    assert group["failures"] == {"invalid_output": 1, "timeout": 1}
    held = ModelCall.objects.filter(actual_cost_usd__isnull=True, reserved_at__isnull=False)
    assert report["ledger"]["unknown_usd"] == budget.text(
        sum(budget.reserved_amount(call.estimated_cost_usd) for call in held)
    )

    text = run("budget_report")

    assert "ledger: spent 0.00147500  reserved 0.00000000" in text
    assert "calls:  logical 3  paid attempts 4  accepted 2" in text
    assert "tokens: input 1900  output 350  reasoning 0" in text
    assert "cap PROJECT_BUDGET_USD: limit 1.00000000" in text
    # (M5) The four figures of cost keep their names apart in the summary:
    # an estimate is never shown as a measured cost.
    for word in ("estimated", "computed", "provider", "held"):
        assert word in text
    (line,) = [line for line in text.splitlines() if line.startswith("l5_review")]
    for word in (FLASH, "0.00147500", "invalid_output 1", "timeout 1"):
        assert word in line


def test_the_report_of_an_untouched_ledger_prints_zeros(caps):
    text = run("budget_report")
    assert "ledger: spent 0.00000000  reserved 0.00000000  unknown 0.00000000" in text
    assert "frozen no" in text
    assert "calls:  logical 0  paid attempts 0  accepted 0" in text


def test_the_report_lists_the_decisions_a_person_made_in_the_order_they_happened(caps):
    """(ruling L7) What a person decided stands in the report: the command,
    the call it named, the figure, who and why -- in the JSON and in the text
    a terminal shows, in the order it happened."""
    scenario()
    timed_out = ModelCall.objects.get(provider_request_id="req_c1")
    refused = ModelCall.objects.get(provider_request_id="req_b1")
    run(
        "budget_resolve",
        str(timed_out.id),
        "--uncharged",
        "--reason",
        "Provider lists no such request",
    )
    run(
        "budget_resolve",
        str(refused.id),
        "--actual-usd",
        "0.50",
        "--reason",
        "The figure of the provider's own account",
    )
    run("budget_unfreeze", "--reason", "Checked against the provider's usage report")

    report = json.loads(run("budget_report", "--json"))

    assert [decision["command"] for decision in report["decisions"]] == [
        "resolved_uncharged",
        "resolved_at_figure",
        "unfrozen",
    ]
    assert [decision["reason"] for decision in report["decisions"]] == [
        "Provider lists no such request",
        "The figure of the provider's own account",
        "Checked against the provider's usage report",
    ]
    assert report["decisions"][0]["model_call_id"] == str(timed_out.id)
    assert report["decisions"][0]["amount_usd"] is None
    assert report["decisions"][1]["amount_usd"] == "0.50000000"
    assert report["decisions"][1]["model_call_id"] == str(refused.id)
    assert report["decisions"][2]["model_call_id"] == str(refused.id)
    assert all(decision["actor"] == budget.who() for decision in report["decisions"])
    assert all(decision["id"] and decision["created_at"] for decision in report["decisions"])

    text = run("budget_report")

    lines = text.splitlines()
    start = lines.index("decisions:")
    decision_lines = lines[start + 1 : start + 4]
    assert "Provider lists no such request" in decision_lines[0]
    assert str(timed_out.id) in decision_lines[0] and budget.who() in decision_lines[0]
    assert "The figure of the provider's own account" in decision_lines[1]
    assert "0.50000000" in decision_lines[1]
    assert "Checked against the provider's usage report" in decision_lines[2]


def the_report(*args) -> tuple[str, int | None]:
    """The report as it prints, with the exit a deployment alerts on: the
    stream is captured even where the command exits (ruling of the second
    review, V10)."""
    out, err = StringIO(), StringIO()
    code = None
    try:
        call_command("budget_report", *args, stdout=out, stderr=err)
    except SystemExit as caught:
        code = caught.code
    return out.getvalue() + err.getvalue(), code


def test_the_report_exits_at_two_when_spending_is_frozen_or_the_ledger_is_at_its_cap(caps):
    """(the spend cap of the spec, 06:22 and 08:17; ruling of the second
    review, V10) Everything prints -- the stream is read even where the
    command exits -- and the exit is what a deployment alerts on: 2 when
    spending is frozen or the ledger stands at its cap, 0 while neither
    holds. Every reason of the exit names itself in what was printed."""
    scenario()
    refused = ModelCall.objects.get(provider_request_id="req_b1")
    run(
        "budget_resolve",
        str(refused.id),
        "--actual-usd",
        "0.50",
        "--reason",
        "The provider's own figure",
    )

    out, code = the_report()

    assert code == 2
    assert "frozen yes" in out and "actual_above_reservation" in out

    # Only a person lifts it, with a reason: then the exit is 0 again.
    run("budget_unfreeze", "--reason", "Checked against the provider's usage report")
    out, code = the_report()
    assert code is None and "frozen no" in out

    # At the cap: what the ledger holds is what the quota allows, no room left.
    ledger = budget.current()
    caps.PROJECT_BUDGET_USD = ledger.spent_usd + ledger.reserved_usd + ledger.unknown_usd
    out, code = the_report()

    assert code == 2
    assert "frozen no" in out  # the reason of this exit is the cap, and it prints
    assert "cap PROJECT_BUDGET_USD: limit" in out and "remaining 0.00000000" in out
    assert budget.report()["ledger"]["frozen"] is False


# --- budget_reconcile ----------------------------------------------------------------------


def test_reconcile_lists_what_is_held_and_changes_nothing(caps):
    guard = budget.BudgetGuard()
    scenario(guard)
    in_flight = row(estimate="0.20000000", request_fingerprint="f" * 64)
    guard.reserve(in_flight)
    before = money_of(budget.current())

    text = run("budget_reconcile")

    unknown = [call for call in budget.unended() if call.settled_at is not None]
    assert len(unknown) == 2  # the invalid attempt that reported no usage, and the timeout
    assert f"calls whose money is held: {len(unknown) + 1}" in text
    for call in unknown:
        (line,) = [line for line in text.splitlines() if str(call.id) in line]
        # (ruling of the second review, V4) The line says what the LEDGER
        # holds: the reservation, the estimate with its margin -- so the
        # listing adds up to the ledger line by line.
        assert f"held {budget.reserved_amount(call.estimated_cost_usd):.8f} in unknown_usd" in line
        assert call.operation in line and call.model in line
    (line,) = [line for line in text.splitlines() if str(in_flight.id) in line]
    assert "held 0.25000000 in reserved_usd" in line and "prepared" in line
    assert "frozen: no" in text
    assert "budget_resolve <model_call_id>" in text and "budget_unfreeze" not in text
    assert money_of(budget.current()) == before
    assert BudgetDecision.objects.count() == 0


def test_reconcile_names_what_is_held_for_no_row_and_the_release_frees_it(caps):
    """(ruling of the second review, V1) A hold whose row is gone -- its trip
    was deleted by hand while the call was in flight -- is listed as held for
    no row: the difference between the ledger and the calls it can list. A
    person releases it as the documented decision that nothing was charged;
    the decision names no call, and a second release finds nothing."""
    guard = budget.BudgetGuard()
    call = row(estimate="0.20000000", request_fingerprint="f" * 64)
    guard.reserve(call)
    ModelCall.objects.filter(pk=call.pk).delete()  # the cascade of a deleted trip

    text = run("budget_reconcile")

    assert "held for no row: 0.25000000  (reserved 0.25000000, unknown 0.00000000)" in text
    assert 'budget_resolve --uncharged --reason "<why>"' in text

    out = run("budget_resolve", "--uncharged", "--reason", "Its trip was deleted by hand")

    assert "released 0.25000000 held for no row" in out
    (decision,) = BudgetDecision.objects.all()
    assert decision.model_call_id is None and decision.command == Decision.RESOLVED_UNCHARGED
    assert decision.amount_usd is None
    assert decision.reason == "Its trip was deleted by hand" and decision.actor == budget.who()
    assert str(decision.id) in out
    assert money_of(budget.current()) == (0, 0, 0)
    with pytest.raises(CommandError, match="add up"):
        run("budget_resolve", "--uncharged", "--reason", "Nothing is held for no row")
    assert BudgetDecision.objects.count() == 1


def test_the_release_takes_uncharged_alone(caps):
    guard = budget.BudgetGuard()
    guard.reserve(row(request_fingerprint="e" * 64))
    with pytest.raises(CommandError, match="--uncharged alone"):
        run("budget_resolve", "--actual-usd", "0.01", "--reason", "No")
    with pytest.raises(CommandError, match="--uncharged alone"):
        run("budget_resolve", "--reason", "No")
    assert budget.current().reserved_usd > 0 and BudgetDecision.objects.count() == 0


# --- budget_resolve ------------------------------------------------------------------------


def test_resolve_ends_an_unknown_call_at_the_figure_and_writes_who_and_why(caps):
    scenario()
    lost = ModelCall.objects.get(provider_request_id="req_c1")
    other = ModelCall.objects.get(provider_request_id="req_b1")

    # (ruling L7) The reason is required for every manual move.
    with pytest.raises(CommandError, match="--reason"):
        run("budget_resolve", str(lost.id), "--actual-usd", "0.002")
    out = run(
        "budget_resolve",
        str(lost.id),
        "--actual-usd",
        "0.002",
        "--reason",
        "Figure of the provider",
    )

    assert f"resolved {lost.id} at 0.00200000" in out
    (decision,) = BudgetDecision.objects.all()
    assert decision.command == Decision.RESOLVED_AT_FIGURE
    assert decision.model_call_id == lost.id and decision.amount_usd == D("0.002")
    assert decision.actor == budget.who() and decision.reason == "Figure of the provider"
    assert str(decision.id) in out and decision.actor in out
    kept = ModelCall.objects.get(pk=lost.pk)
    assert (kept.status, kept.actual_cost_usd) == ("failed", D("0.002"))
    ledger = budget.current()
    # The other call is untouched, its reservation still held (M6).
    assert ledger.unknown_usd == budget.reserved_amount(other.estimated_cost_usd)
    assert ledger.spent_usd == D("0.00147500") + D("0.002")
    assert "frozen" not in out  # the figure is below what was reserved


def test_resolve_as_uncharged_needs_the_reason(caps):
    scenario()
    lost = ModelCall.objects.get(provider_request_id="req_c1")
    other = ModelCall.objects.get(provider_request_id="req_b1")

    with pytest.raises(CommandError, match="--reason"):
        run("budget_resolve", str(lost.id), "--uncharged")
    out = run(
        "budget_resolve", str(lost.id), "--uncharged", "--reason", "Provider lists no such request"
    )

    assert f"resolved {lost.id} as unchanged" in out
    (decision,) = BudgetDecision.objects.all()
    assert decision.command == Decision.RESOLVED_UNCHARGED and decision.amount_usd is None
    assert decision.reason == "Provider lists no such request"
    kept = ModelCall.objects.get(pk=lost.pk)
    assert (kept.status, kept.actual_cost_usd) == ("failed", 0)
    ledger = budget.current()
    assert ledger.unknown_usd == budget.reserved_amount(other.estimated_cost_usd)
    assert ledger.spent_usd == D("0.00147500")  # nothing was charged


def test_resolve_refuses_what_is_not_a_decision_and_changes_nothing(caps):
    scenario()
    lost = ModelCall.objects.get(provider_request_id="req_c1")
    before = money_of(budget.current())
    cases = [
        ([str(lost.id), "--reason", "why"], "exactly one"),
        ([str(lost.id), "--uncharged", "--actual-usd", "0.02", "--reason", "why"], "exactly one"),
        (["not-an-id", "--uncharged", "--reason", "why"], "not the id"),
        ([str(lost.id), "--actual-usd", "much", "--reason", "why"], "decimal number"),
        ([str(lost.id), "--actual-usd", "-1", "--reason", "why"], "non-negative"),
        ([str(lost.id), "--actual-usd", "0.123456789", "--reason", "why"], "eight places"),
        ([str(lost.id), "--uncharged", "--reason", "found: " + "q" * 24], "credential"),
        ([str(lost.id), "--uncharged", "--reason", "x" * 201], "200 characters"),
    ]
    for args, message in cases:
        with pytest.raises(CommandError, match=message):
            run("budget_resolve", *args)
    assert BudgetDecision.objects.count() == 0
    assert money_of(budget.current()) == before
    kept = ModelCall.objects.get(pk=lost.pk)
    assert (kept.status, kept.actual_cost_usd) == ("unknown", None)


def test_resolve_refuses_a_succeeded_call_settled_at_its_cost_and_ends_one_without_it(caps):
    """(ruling of the second review, V2; was M1's own case) A succeeded call
    the ledger settled at a known cost is refused: the money stands as it
    settled, and nothing is written. A succeeded call whose cost stayed
    unknown is ended at the person's figure: the figure is written on the
    row, the hold becomes spent, nothing else of the row changes, and a
    second resolve is refused."""
    scenario()
    succeeded = ModelCall.objects.get(provider_request_id="req_a")
    before = money_of(budget.current())
    with pytest.raises(CommandError, match="succeeded"):
        run(
            "budget_resolve",
            str(succeeded.id),
            "--actual-usd",
            "0.001",
            "--reason",
            "Console figure",
        )
    assert BudgetDecision.objects.count() == 0
    assert money_of(budget.current()) == before
    assert ModelCall.objects.get(pk=succeeded.pk).actual_cost_usd == D("0.0008")

    # A succeeded call whose cost the ledger never learned: settled unknown.
    guard = budget.BudgetGuard()
    held_unknown = budget.current().unknown_usd  # the scenario's own timeout stays held
    call = row(request_fingerprint="3" * 64)
    guard.reserve(call)
    end(guard, call, status="succeeded", actual=None, tokens=(100, 10, None))
    assert budget.current().unknown_usd == held_unknown + budget.reserved_amount(D("0.10000000"))

    out = run("budget_resolve", str(call.id), "--actual-usd", "0.002", "--reason", "Console figure")

    assert f"resolved {call.id} at 0.00200000" in out
    kept = ModelCall.objects.get(pk=call.pk)
    assert (kept.status, kept.error_category, kept.actual_cost_usd) == (
        "succeeded",
        "",
        D("0.002"),
    )
    assert budget.current().unknown_usd == held_unknown  # the scenario's own stays held
    assert budget.current().spent_usd == before[0] + D("0.002")
    with pytest.raises(CommandError, match="already"):
        run("budget_resolve", str(call.id), "--actual-usd", "0.003", "--reason", "again")
    assert BudgetDecision.objects.count() == 1
    assert ModelCall.objects.get(pk=call.pk).actual_cost_usd == D("0.002")


def test_resolve_above_the_estimate_freezes_and_says_so(caps):
    scenario()
    lost = ModelCall.objects.get(provider_request_id="req_c1")

    out = run(
        "budget_resolve",
        str(lost.id),
        "--actual-usd",
        "0.5",
        "--reason",
        "The provider's own figure",
    )
    listed = run("budget_reconcile")

    assert "spending is frozen" in out and "budget_unfreeze" in out
    assert budget.current().frozen is True
    assert "frozen: actual_above_reservation" in listed and str(lost.id) in listed
    assert "budget_unfreeze --reason" in listed


def test_resolve_ends_a_reservation_a_worker_abandoned(caps):
    guard = budget.BudgetGuard()
    call = row()
    guard.reserve(call)
    # Past the timeout of the transport (ruling L5): a young one may still
    # be answered by its worker, and is refused until it has passed.
    ModelCall.objects.filter(pk=call.pk).update(
        created_at=timezone.now() - timedelta(seconds=budget.TRANSPORT_TIMEOUT_SECONDS + 5)
    )

    out = run("budget_resolve", str(call.id), "--actual-usd", "0", "--reason", "Never asked")

    assert f"resolved {call.id} at 0.00000000" in out
    kept = ModelCall.objects.get(pk=call.pk)
    assert (kept.status, kept.error_category, kept.actual_cost_usd) == ("failed", "internal", 0)
    assert money_of(budget.current()) == (0, 0, 0)
    assert budget.unended() == []


def test_reconcile_classifies_a_prepared_row_by_the_rule_of_pr06(caps):
    """(d) A prepared row is classified by PR-06's rule: younger than the
    timeout of the transport it is still with its worker, and nothing ends
    it yet; past the timeout, one that was never started is offered as
    unchanged, and one that was sent, at the figure or as unchanged."""
    guard = budget.BudgetGuard()
    young = row(request_fingerprint="1" * 64)
    guard.reserve(young)
    never_started = row(request_fingerprint="2" * 64)
    guard.reserve(never_started)
    ModelCall.objects.filter(pk=never_started.pk).update(
        created_at=timezone.now() - timedelta(seconds=budget.TRANSPORT_TIMEOUT_SECONDS + 5)
    )
    sent = row(request_fingerprint="3" * 64)
    guard.reserve(sent)
    ModelCall.objects.filter(pk=sent.pk).update(
        created_at=timezone.now() - timedelta(seconds=budget.TRANSPORT_TIMEOUT_SECONDS + 30),
        started_at=timezone.now() - timedelta(seconds=budget.TRANSPORT_TIMEOUT_SECONDS + 5),
    )

    text = run("budget_reconcile")

    assert "still with its worker" in text
    assert "never started" in text and "resolve it as unchanged" in text
    assert "sent and never answered" in text and "--actual-usd" in text
    (young_line,) = [line for line in text.splitlines() if str(young.id) in line]
    assert "prepared" in young_line and "held" in young_line

    # (L5) The young one is refused; the past-timeout ones end by the
    # settlements the listing offered.
    with pytest.raises(CommandError, match="still with its worker"):
        run("budget_resolve", str(young.id), "--actual-usd", "0", "--reason", "Too soon")
    out = run("budget_resolve", str(never_started.id), "--uncharged", "--reason", "Never sent")
    assert f"resolved {never_started.id} as unchanged" in out
    out = run(
        "budget_resolve", str(sent.id), "--actual-usd", "0.01", "--reason", "The provider lists it"
    )
    assert f"resolved {sent.id} at 0.01000000" in out


# --- budget_accept -------------------------------------------------------------------------


def test_the_accept_frees_a_key_and_needs_a_reason(caps):
    """(c) The operator's accept frees the key of an accepted call: the
    standing result is no longer the standing one, no money moves, and the
    decision keeps who ran it and why. Nothing else frees a key."""
    guard = budget.BudgetGuard()
    accepted_call = row(request_fingerprint="d" * 64)
    guard.reserve(accepted_call)
    end(guard, accepted_call, actual="0.01000000")
    before = money_of(budget.current())
    assert budget.accepted("l5_review", "d" * 64) is not None

    with pytest.raises(CommandError, match="--reason"):
        run("budget_accept", str(accepted_call.id))
    with pytest.raises(CommandError, match="not the id"):
        run("budget_accept", "nope", "--reason", "why")

    out = run("budget_accept", str(accepted_call.id), "--reason", "The answer stands")

    assert f"accepted {accepted_call.id}" in out and "key is free" in out
    (decision,) = [d for d in BudgetDecision.objects.all() if d.command == Decision.ACCEPTED]
    assert decision.model_call_id == accepted_call.id
    assert decision.reason == "The answer stands" and decision.actor == budget.who()
    assert budget.accepted("l5_review", "d" * 64) is None  # freed: asking again pays
    assert money_of(budget.current()) == before


def test_an_accepted_call_with_an_unknown_cost_can_be_resolved(caps):
    """(ruling of the second review, V3) A person's accept is its own
    decision: it frees the key, and it is no resolve. It does not stand in
    the way of ending the call either: a succeeded call whose cost stayed
    unknown is resolved at the figure after the accept, as it would have
    been before it."""
    guard = budget.BudgetGuard()
    call = row(request_fingerprint="4" * 64)
    guard.reserve(call)
    end(guard, call, status="succeeded", actual=None, tokens=(100, 10, None))

    out = run("budget_accept", str(call.id), "--reason", "The result stands")
    assert "accepted" in out

    resolved = run(
        "budget_resolve", str(call.id), "--actual-usd", "0.002", "--reason", "Console figure"
    )

    assert f"resolved {call.id} at 0.00200000" in resolved
    assert ModelCall.objects.get(pk=call.pk).actual_cost_usd == D("0.002")
    assert (budget.current().spent_usd, budget.current().unknown_usd) == (D("0.002"), 0)
    assert list(
        BudgetDecision.objects.order_by("created_at").values_list("command", flat=True)
    ) == [Decision.ACCEPTED, Decision.RESOLVED_AT_FIGURE]


def test_the_accept_refuses_a_call_that_is_not_succeeded(caps):
    """(ruling of the second review, V3) Accepting frees the key of a
    standing result: only a call that succeeded has one."""
    guard = budget.BudgetGuard()
    lost = row(request_fingerprint="5" * 64)
    guard.reserve(lost)
    end(guard, lost, status="unknown", actual=None)

    with pytest.raises(CommandError, match="succeeded"):
        run("budget_accept", str(lost.id), "--reason", "No standing result")

    assert BudgetDecision.objects.count() == 0
    assert budget.current().unknown_usd > 0  # nothing was changed


# --- budget_unfreeze -----------------------------------------------------------------------


def test_unfreeze_lifts_a_freeze_with_a_reason_and_moves_no_money(caps):
    guard = budget.BudgetGuard()
    call = row(estimate="0.00040000")
    guard.reserve(call)
    end(guard, call, actual="0.00050001")  # above the reservation of 0.0005
    before = money_of(budget.current())

    with pytest.raises(CommandError):  # --reason is required
        run("budget_unfreeze")
    with pytest.raises(CommandError, match="words"):
        run("budget_unfreeze", "--reason", "   ")
    assert budget.current().frozen is True
    out = run("budget_unfreeze", "--reason", "Provider figure checked")

    assert "unfrozen" in out
    (decision,) = BudgetDecision.objects.all()
    assert (decision.command, decision.reason, decision.actor) == (
        Decision.UNFROZEN,
        "Provider figure checked",
        budget.who(),
    )
    assert decision.model_call_id == call.id
    ledger = budget.current()
    assert ledger.frozen is False and ledger.frozen_reason == ""
    assert money_of(ledger) == before
    # Lifted, the budget admits a call again: the reservation of 0.125 (the
    # estimate of 0.10 with its margin, M6).
    guard.reserve(row(estimate="0.10000000"))
    assert budget.current().reserved_usd == D("0.125")
    with pytest.raises(CommandError, match="not frozen"):
        run("budget_unfreeze", "--reason", "again")


# --- gateway_probe: what it refuses --------------------------------------------------------


def test_the_live_gate_refuses_to_start_without_what_lets_a_call_be_made(
    caps, tmp_path, monkeypatch
):
    no_network(monkeypatch)  # a transport made here fails the test
    ledger = tmp_path / "ledger.json"
    (tmp_path / "other.json").write_text(
        json.dumps({"stage_caps_usd": {"PR-22": "0.50"}}), encoding="utf-8"
    )
    (tmp_path / "broken.json").write_text("not json", encoding="utf-8")
    everything = {
        "LLM_MODE": "live",
        "RUNWARE_API_KEY": STAND_IN,
        "PROJECT_BUDGET_USD": D("1.00"),
        "DEV_STAGE_BUDGETS_PATH": stage_file(ledger, stages={"PR-07": "0.25"}),
    }
    cases = [
        ({"LLM_MODE": "offline"}, ["--live", "--stage", "PR-07"], "LLM_MODE is not live"),
        ({"RUNWARE_API_KEY": ""}, ["--live", "--stage", "PR-07"], "RUNWARE_API_KEY"),
        ({"PROJECT_BUDGET_USD": None}, ["--live", "--stage", "PR-07"], "PROJECT_BUDGET_USD"),
        ({}, ["--live"], "--stage is required"),
        (
            {"DEV_STAGE_BUDGETS_PATH": None},
            ["--live", "--stage", "PR-07"],
            "authorizes no cap",
        ),
        (
            {"DEV_STAGE_BUDGETS_PATH": str(tmp_path / "other.json")},
            ["--live", "--stage", "PR-07"],
            "authorizes no cap for the stage 'PR-07'",
        ),
        (
            {"DEV_STAGE_BUDGETS_PATH": str(tmp_path / "broken.json")},
            ["--live", "--stage", "PR-07"],
            "DEV_STAGE_BUDGETS_PATH",
        ),
        ({}, ["--live", "--stage", "PR-99"], "authorizes no cap for the stage 'PR-99'"),
        ({}, ["--live", "--offline", "--stage", "PR-07"], "not both"),
    ]
    for changes, args, message in cases:
        settings = {**everything, **changes}
        for name, value in settings.items():
            setattr(caps, name, value)
        with pytest.raises(CommandError, match=message):
            run("gateway_probe", *args)
    assert not BudgetLedger.objects.exists()
    assert ModelCall.objects.count() == 0


def test_the_offline_rehearsal_needs_fixture_answers(caps, tmp_path):
    with pytest.raises(CommandError, match="no fixture answers"):
        run("gateway_probe", "--offline", "--fixtures", str(tmp_path / "nowhere"))
    assert ModelCall.objects.count() == 0


# --- gateway_probe: the paid path, over a script -------------------------------------------


def test_the_live_gate_makes_three_reserved_and_settled_calls_per_model(
    caps, tmp_path, monkeypatch, trip
):
    no_network(monkeypatch)
    live_settings(caps, tmp_path)
    script = gate_over(
        monkeypatch,
        answer(ANSWERED, usage=Usage(40, 12), provider_request_id="live_1"),
        answer(
            VISION_ANSWERED, usage=Usage(2380, 70), provider_request_id="live_2", duration_ms=815
        ),
        answer(ANSWERED, usage=Usage(41, 11), provider_request_id="live_3"),
        answer(ANSWERED, usage=Usage(30, 9), provider_request_id="live_4"),
        answer(ANSWERED, usage=Usage(31, 10), provider_request_id="live_5"),
    )

    result = the_gate(
        "--live",
        "--stage",
        "PR-07",
        "--trip",
        str(trip.id),
        "--model",
        GEMMA,
        "--model",
        FLASH_ONLY,
    )

    assert set(result) == {
        "live",
        "run",
        "stage",
        "snapshot_version",
        "models",
        "stopped",
        "ledger",
    }
    assert result["live"] is True and result["stage"] == "PR-07"
    assert uuid.UUID(result["run"])  # one run id per run, a UUID
    assert result["stopped"] is None and result["snapshot_version"] == "synthetic-test-snapshot-1"
    gemma, flash = result["models"]
    assert gemma["model"] == GEMMA and gemma["skipped"] is None
    assert [call["call"] for call in gemma["calls"]] == ["text", "vision", "json_mode"]
    assert [call["observed"] for call in gemma["calls"]] == [
        "accepted",
        "accepted",
        "json_mode_honoured",
    ]
    for call in gemma["calls"]:
        assert set(call) == THE_CALL_KEYS
        assert call["model"] == GEMMA
        assert call["actual_cost_usd"] is not None and call["estimated_cost_usd"] is not None
    assert [call["provider_request_id"] for call in gemma["calls"]] == [
        "live_1",
        "live_2",
        "live_3",
    ]
    assert gemma["calls"][1]["usage"] == {
        "input_tokens": 2380,
        "output_tokens": 70,
        "reasoning_tokens": None,
    }
    assert gemma["calls"][0]["actual_cost_usd"] == "0.00006400"  # 40 x 1 + 12 x 2, per million
    # A model the snapshot lists without image input gets no vision call.
    assert flash["calls"][1] == {
        "call": "vision",
        "model": FLASH_ONLY,
        "provider_request_id": None,
        "usage": None,
        "estimated_cost_usd": None,
        "actual_cost_usd": None,
        "observed": "no image input in the snapshot",
    }
    assert [call["observed"] for call in flash["calls"]] == [
        "accepted",
        "no image input in the snapshot",
        "json_mode_honoured",
    ]
    # The JSON output format goes with the vision call and the JSON-mode
    # call -- the finding PR-07 carried was the fenced answer the provider
    # gives a vision call without it (the live probe of 2026-12-09, L5) --
    # and with no other; one attempt each.
    json_mode = {"type": "json_object"}
    assert [request.response_format for request in script.requests] == [
        None,
        json_mode,
        json_mode,
        None,
        json_mode,
    ]
    # Each was a reserved and settled call of the stage, through the guard.
    ledger = budget.current()
    assert (ledger.logical_calls, ledger.paid_attempts, ledger.accepted_outputs) == (5, 5, 5)
    assert (ledger.reserved_usd, ledger.unknown_usd) == (0, 0)
    assert ledger.spent_usd == sum(call.actual_cost_usd for call in rows())
    assert ledger.stages["PR-07"]["spent_usd"] == budget.text(ledger.spent_usd)
    assert all(
        call.stage == "PR-07" and call.reserved_at and call.settled_at and call.attempt == 1
        for call in rows()
    )
    assert result["ledger"] == {
        "spent_usd": budget.text(ledger.spent_usd),
        "reserved_usd": "0.00000000",
        "unknown_usd": "0.00000000",
        "frozen": False,
    }
    assert STAND_IN not in json.dumps(result)


def test_the_paid_gate_gives_every_call_a_trip_and_a_job(caps, tmp_path, monkeypatch, trip):
    """(e) The gate's paid calls belong to a trip of their own and a job
    each: a transport that can pay is never asked without the record of its
    logical call, and the rows of the run leave with them. The version of a
    prompt is the digest of its text."""
    no_network(monkeypatch)
    live_settings(caps, tmp_path)
    gate_over(
        monkeypatch,
        answer(ANSWERED, provider_request_id="live_1"),
        answer(VISION_ANSWERED, provider_request_id="live_2"),
        answer(ANSWERED, provider_request_id="live_3"),
        paid=True,
    )

    result = the_gate("--live", "--stage", "PR-07", "--trip", str(trip.id), "--model", GEMMA)

    assert result["stopped"] is None
    kept = rows()
    assert len(kept) == 3
    assert all(row.job_id is not None and row.job is not None for row in kept)
    # (ruling of the second review, V11) The calls leave with the anchor
    # trip named by --trip: the command wrote no trip and no user of its own.
    assert {row.job.trip_id for row in kept} == {trip.id}
    assert Trip.objects.count() == 1
    assert not get_user_model().objects.filter(username="gateway-probe").exists()
    assert all(re.fullmatch(r"[0-9a-f]{64}", row.prompt_version) for row in kept)
    jobs = {row.job for row in kept}
    assert len(jobs) == 3  # one job per call
    assert all(job.status == "succeeded" for job in jobs)  # ended here; no worker claims one
    # (ruling of the live run of 2026-12-09) The hash of a call's input names
    # its run -- the model, the selector and the run id: two runs of one
    # anchor make two jobs of two keys.
    assert sorted(job.input_hash for job in jobs) == sorted(
        hashlib.sha256(f"{GEMMA}/{selector}/{result['run']}".encode()).hexdigest()
        for selector in ("probe_text", "probe_vision", "probe_json_mode")
    )


def test_the_gate_runs_twice_against_one_anchor_and_the_run_ids_differ(
    caps, tmp_path, monkeypatch, trip
):
    """(ruling of the live run of 2026-12-09, G1) The anchor is made once by
    the operator and serves every run: each run draws its own id, and its
    calls are their own logical calls -- a re-run pays again and counts again
    under the calls cap. Two runs, two documents, two run ids, six records,
    no key shared."""
    no_network(monkeypatch)
    live_settings(caps, tmp_path)
    gate_over(
        monkeypatch,
        answer(ANSWERED, provider_request_id="run1_1"),
        answer(VISION_ANSWERED, provider_request_id="run1_2"),
        answer(ANSWERED, provider_request_id="run1_3"),
        answer(ANSWERED, provider_request_id="run2_1"),
        answer(VISION_ANSWERED, provider_request_id="run2_2"),
        answer(ANSWERED, provider_request_id="run2_3"),
        paid=True,
    )

    first = the_gate("--live", "--stage", "PR-07", "--trip", str(trip.id), "--model", GEMMA)
    second = the_gate("--live", "--stage", "PR-07", "--trip", str(trip.id), "--model", GEMMA)

    assert first["stopped"] is None and second["stopped"] is None
    assert first["run"] != second["run"]
    records = Job.objects.filter(operation=jobs_services.RECORD_OPERATION).order_by("id")
    assert records.count() == 6  # three calls a run; the second run's are their own
    assert len(set(records.values_list("input_hash", flat=True))) == 6
    assert {record.trip_id for record in records} == {trip.id}
    assert len(rows()) == 6  # six paid attempts, three a run
    # The hash of a call's input names its run: the model, the selector and
    # the run id -- each run's six keys are its own.
    assert sorted(records.values_list("input_hash", flat=True)) == sorted(
        hashlib.sha256(f"{GEMMA}/{selector}/{run}".encode()).hexdigest()
        for run in (first["run"], second["run"])
        for selector in ("probe_text", "probe_vision", "probe_json_mode")
    )


def test_the_gate_stops_when_its_validator_raises(caps, tmp_path, monkeypatch, trip):
    """(i) A validator of the probe that raises ends the gate under its own
    code, with the real guard of the settings in front of every call."""
    no_network(monkeypatch)
    live_settings(caps, tmp_path)
    gate_over(monkeypatch, answer(ANSWERED), paid=True)

    def raising(data):
        raise RuntimeError("the validator of the probe blew up")

    monkeypatch.setattr(gate, "_asking_for", lambda expected: raising)

    result = the_gate("--live", "--stage", "PR-07", "--trip", str(trip.id), "--model", GEMMA)

    assert result["stopped"] == "validator_fault"
    (call,) = result["models"][0]["calls"]
    assert call["observed"] == "validator_fault"


def test_the_gate_exits_at_one_when_it_stopped_and_prints_the_document(
    caps, tmp_path, monkeypatch, trip
):
    """(ruling of the second review, V10, finding 14) A gate that stopped
    says so twice: in the document, and in its exit -- 1, where a script can
    alert on it. The document is printed all the same: read ``stopped``,
    never the exit alone."""
    no_network(monkeypatch)
    live_settings(caps, tmp_path)
    gate_over(monkeypatch, answer(ANSWERED), paid=True)

    def raising(data):
        raise RuntimeError("the validator of the probe blew up")

    monkeypatch.setattr(gate, "_asking_for", lambda expected: raising)

    out, code = the_gate_printed(
        "--live", "--stage", "PR-07", "--trip", str(trip.id), "--model", GEMMA
    )

    assert code == 1
    document = json.loads(out)
    assert document["stopped"] == "validator_fault"
    assert document["models"][0]["calls"][0]["observed"] == "validator_fault"


def test_the_gate_stops_when_the_provider_says_it_is_overloaded(caps, tmp_path, monkeypatch, trip):
    """(L3) The gate stops on a provider that says it is overloaded, and
    says so: the finding of the calls after it would stand on a refusal."""
    no_network(monkeypatch)
    live_settings(caps, tmp_path)
    script = gate_over(monkeypatch, TransportError("overloaded", provider_request_id="live_1"))

    result = the_gate("--live", "--stage", "PR-07", "--trip", str(trip.id), "--model", GEMMA)

    assert result["stopped"] == "provider_overloaded (overloaded)"
    assert len(script.requests) == 1


def test_the_gate_stops_at_the_first_call_the_provider_refuses(caps, tmp_path, monkeypatch, trip):
    no_network(monkeypatch)
    live_settings(caps, tmp_path)
    script = gate_over(monkeypatch, TransportError("refused", provider_request_id="live_1"))

    result = the_gate(
        "--live",
        "--stage",
        "PR-07",
        "--trip",
        str(trip.id),
        "--model",
        GEMMA,
        "--model",
        FLASH_ONLY,
    )

    assert result["stopped"] == "provider_refused (refused)"
    (first,) = result["models"]  # the second candidate was not reached
    assert [call["observed"] for call in first["calls"]] == ["provider_refused (refused)"]
    assert first["calls"][0]["provider_request_id"] == "live_1"
    assert len(script.requests) == 1


def test_the_gate_stops_when_the_budget_refuses(caps, tmp_path, monkeypatch, trip):
    no_network(monkeypatch)
    live_settings(caps, tmp_path, PROJECT_BUDGET_USD=D("0.00000001"))
    script = gate_over(monkeypatch, answer(ANSWERED))

    result = the_gate("--live", "--stage", "PR-07", "--trip", str(trip.id), "--model", GEMMA)

    assert result["stopped"] == "budget_exhausted"
    assert result["models"][0]["calls"][0]["observed"] == "budget_exhausted"
    assert script.requests == []  # the provider was not asked
    assert budget.current().paid_attempts == 0


def test_the_gate_stops_at_an_unknown_fate(caps, tmp_path, monkeypatch, trip):
    no_network(monkeypatch)
    live_settings(caps, tmp_path)
    script = gate_over(monkeypatch, answer(ANSWERED), TransportError("timeout"), answer(ANSWERED))

    result = the_gate("--live", "--stage", "PR-07", "--trip", str(trip.id), "--model", GEMMA)

    assert result["stopped"] == "outcome_unknown (timeout)"
    assert [call["observed"] for call in result["models"][0]["calls"]] == [
        "accepted",
        "outcome_unknown (timeout)",
    ]
    assert len(script.requests) == 2
    assert budget.current().unknown_usd > 0  # held until a person ends it


def test_the_gate_stops_cleanly_when_a_record_is_refused(caps, tmp_path, monkeypatch, trip):
    """(ruling of the live run of 2026-12-09, G2) A record that cannot be
    made is a clean refusal, never a traceback: the document says
    ``record_refused`` and names the reason, the exit is 1, and the transport
    is asked nothing for the rest of the run. The duplicate is forced: a
    record made by hand of the key the run's first call will use (the run id
    is held still, so the key is known)."""
    no_network(monkeypatch)
    live_settings(caps, tmp_path)
    fixed = uuid.UUID(int=0)
    monkeypatch.setattr(gate.uuid_module, "uuid4", lambda: fixed)
    jobs_services.record(
        trip.id,
        input_hash=hashlib.sha256(f"{GEMMA}/probe_text/{fixed}".encode()).hexdigest(),
    )
    script = gate_over(monkeypatch, paid=True)  # nothing scripted: nothing may be asked

    out, code = the_gate_printed(
        "--live", "--stage", "PR-07", "--trip", str(trip.id), "--model", GEMMA
    )

    assert code == 1
    document = json.loads(out)
    assert document["stopped"].startswith("record_refused (")
    assert "already exists" in document["stopped"]
    (entry,) = document["models"]
    assert entry["calls"] == []  # the refusal came before the call: no line of it
    assert script.requests == []  # the transport was asked nothing, all run long
    assert Job.objects.count() == 1  # the record made by hand alone stands


def test_the_gate_stops_cleanly_when_the_database_refuses_a_record_any_other_way(
    caps, tmp_path, monkeypatch, trip
):
    """(fix round) A record the database refuses for a reason that is not
    the taken key stops the gate all the same: a document that says
    ``record_refused_other_integrity`` and names the constraint the driver
    gave -- ``unknown`` when it names none -- the exit 1, and the transport
    is asked nothing. Never a traceback."""
    no_network(monkeypatch)
    live_settings(caps, tmp_path)

    class DriverError(Exception):
        """The shape of an error of the driver: a ``diag`` with the name."""

        diag = SimpleNamespace(constraint_name="jobs_job_input_hash")

    named = IntegrityError("the database refused: not the key of a record")
    named.__cause__ = DriverError()
    nameless = IntegrityError("the database refused, and named no constraint")
    first = {"call": True}

    def refused(trip_id, *, input_hash):
        if first["call"]:
            first["call"] = False  # the first run: the driver names the constraint
            raise named
        raise nameless  # the second: no cause at all -- unknown

    monkeypatch.setattr(jobs_services, "record", refused)
    script = gate_over(monkeypatch, paid=True)  # nothing scripted: nothing may be asked

    out, code = the_gate_printed(
        "--live", "--stage", "PR-07", "--trip", str(trip.id), "--model", GEMMA
    )

    assert code == 1
    document = json.loads(out)
    assert document["stopped"] == "record_refused_other_integrity (jobs_job_input_hash)"
    (entry,) = document["models"]
    assert entry["calls"] == []  # the refusal came before the call: no line of it

    out, code = the_gate_printed(
        "--live", "--stage", "PR-07", "--trip", str(trip.id), "--model", GEMMA
    )

    assert code == 1
    document = json.loads(out)
    assert document["stopped"] == "record_refused_other_integrity (unknown)"
    assert script.requests == []  # neither run asked the transport anything
    assert Job.objects.count() == 0  # no record of either run stands


def test_the_gate_reports_a_refused_json_mode_and_goes_on(caps, tmp_path, monkeypatch, trip):
    """A parameter the provider refuses is a finding, not an end."""
    no_network(monkeypatch)
    live_settings(caps, tmp_path)
    script = gate_over(
        monkeypatch,
        answer(ANSWERED),
        answer(VISION_ANSWERED),
        TransportError("bad_request", provider_request_id="live_3"),
    )

    result = the_gate("--live", "--stage", "PR-07", "--trip", str(trip.id), "--model", GEMMA)

    assert result["stopped"] is None
    calls = result["models"][0]["calls"]
    assert calls[2]["observed"] == "provider_refused (bad_request)"
    assert calls[2]["provider_request_id"] == "live_3"
    assert calls[2]["actual_cost_usd"] == "0.00000000"  # refused before it ran
    assert len(script.requests) == 3  # three calls, and no repair


# --- gateway_probe: the rehearsal ----------------------------------------------------------


def test_the_offline_rehearsal_prints_the_same_shape_and_keeps_nothing(caps, trip):
    caps.PROJECT_BUDGET_USD = None
    caps.LLM_MODE = "offline"
    caps.RUNWARE_API_KEY = ""

    result = the_gate("--offline", "--trip", str(trip.id), "--model", GEMMA)

    assert set(result) == {"live", "run", "stage", "snapshot_version", "models", "stopped"}
    assert result["live"] is False and result["stage"] is None
    assert uuid.UUID(result["run"])  # a rehearsal draws its own run id too
    assert result["stopped"] is None
    (model,) = result["models"]
    assert model["model"] == GEMMA and model["skipped"] is None
    assert [call["call"] for call in model["calls"]] == ["text", "vision", "json_mode"]
    assert [call["observed"] for call in model["calls"]] == [
        "accepted",
        "accepted",
        "json_mode_honoured",
    ]
    assert all(set(call) == THE_CALL_KEYS for call in model["calls"])
    assert model["calls"][0]["provider_request_id"] == "fixture-gate-text"
    assert model["calls"][0]["actual_cost_usd"] == "0.00006200"  # 38 x 1 + 12 x 2, per million
    assert model["calls"][0]["usage"] == {
        "input_tokens": 38,
        "output_tokens": 12,
        "reasoning_tokens": None,
    }
    assert ModelCall.objects.count() == 0  # the rehearsal keeps nothing...
    assert not BudgetLedger.objects.exists()  # ...and the ledger is not touched


def test_the_rehearsal_keeps_nothing_through_a_real_refusal(caps, trip, tmp_path):
    """(fix round) The rehearsal's rollback holds against a refusal that is
    real, not stubbed: with no fixture answer to be had the transport refuses
    the first call -- after the record of that call and the failed attempt's
    own row stand -- and the rehearsal stops with the refusal in its document
    and its exit, while its atomic block wipes what was begun: no row of a
    call, of the ledger, or of a job."""
    caps.PROJECT_BUDGET_USD = None
    caps.LLM_MODE = "offline"
    caps.RUNWARE_API_KEY = ""
    answers = tmp_path / "answers"
    answers.mkdir()  # a directory of no answers: the start check passes

    out, code = the_gate_printed(
        "--offline", "--trip", str(trip.id), "--model", GEMMA, "--fixtures", str(answers)
    )

    document = json.loads(out)
    assert code == 1
    assert document["stopped"] == "no_fixture (no_fixture)"
    (model,) = document["models"]
    (only,) = model["calls"]
    assert only["observed"] == "no_fixture (no_fixture)"
    assert Job.objects.count() == 0  # even the record of the first call is gone
    assert ModelCall.objects.count() == 0  # the failed attempt's row went with it
    assert not BudgetLedger.objects.exists()
    assert not BudgetDecision.objects.exists()


def test_a_candidate_the_snapshot_lists_without_prices_is_named_and_not_called(caps, trip):
    caps.PROJECT_BUDGET_USD = None

    result = the_gate(
        "--offline", "--trip", str(trip.id), "--model", UNPRICED, "--model", "not:listed@1"
    )

    unpriced, unknown = result["models"]
    assert unpriced["calls"] == [] and "token prices" in unpriced["skipped"]
    assert unknown["calls"] == [] and "does not list" in unknown["skipped"]
    assert ModelCall.objects.count() == 0


def test_what_the_gate_asks_for_is_valid_and_the_rehearsal_answers_match():
    assert schema_problems("l5_review", gate.EXPECTED_TEXT) == []
    assert schema_problems("l1", gate.EXPECTED_VISION) == []
    assert gate._png()[:8] == b"\x89PNG\r\n\x1a\n"  # a picture made here, read from no file
    fixtures = {fixture.selector: fixture for fixture in load_fixtures(ANSWERS)}
    assert json.loads(fixtures["probe_text"].content) == gate.EXPECTED_TEXT
    assert json.loads(fixtures["probe_json_mode"].content) == gate.EXPECTED_TEXT
    assert json.loads(fixtures["probe_vision"].content) == gate.EXPECTED_VISION


def test_the_vision_instruction_names_every_field_it_demands():
    """(ruling of the live run of 2026-12-09, G3) The strictness stays -- the
    answer is the exact object that was asked for -- so the instruction must
    name every field of that object, with its value: a model that answers
    exactly what it was asked for is never marked ``invalid_contract``. The
    test holds the two together, so they cannot drift apart again."""
    demanded = re.findall(r'"([a-z_]+)" is ', gate.VISION)
    assert demanded == list(gate.EXPECTED_VISION)


def test_nothing_calls_the_gate_on_its_own():
    gateway = Path(gate.__file__).resolve().parent.parent.parent
    callers = [
        path.name
        for path in gateway.glob("*.py")
        if "call_command" in path.read_text(encoding="utf-8")
    ]
    assert callers == []


# --- 9. No secret and no private content ---------------------------------------------------


def test_no_output_log_row_or_report_holds_a_key_a_prompt_an_answer_an_image_or_a_trip(
    caps, caplog, trip
):
    caplog.set_level(logging.DEBUG, logger="travelbook")
    caps.RUNWARE_API_KEY = STAND_IN
    markers = {
        "credential": STAND_IN,
        "prompt": "PROMPT-MARKER-4c1d",
        "answer": "ANSWER-MARKER-8e2f",
        "picture": "PICTURE-MARKER-6b90",
        "trip": "TRIP-MARKER-Seaside-60a7",
    }
    Trip.objects.filter(pk=trip.pk).update(name=markers["trip"])
    job = Job.objects.create(
        trip=trip,
        revision=trip.current_revision,
        operation="l1",
        input_hash="b" * 64,
        max_attempts=3,
    )
    answered = json.dumps({"issues": [], "summary": markers["answer"]})
    described = json.loads(L1_TEXT)
    described["description"] = markers["answer"]
    script = Scripted(
        answer(json.dumps(described), usage=Usage(2300, 200), provider_request_id="req_1"),
        answer(NOT_JSON),
        answer(answered, usage=Usage(1000, 200), provider_request_id="req_3"),
        TransportError("timeout", provider_request_id="req_4"),
        TransportError("rate_limited", retry_after=3, provider_request_id="req_5"),
        # No usage, and a cost of the provider far above the reservation.
        answer(answered, cost_usd=D("0.50000000"), provider_request_id="req_6"),
    )
    done = make_completer(transport=script, guard=budget.BudgetGuard())
    payloads = []

    def attempt(call):
        try:
            return call()
        except ApiError as error:
            payloads.append(json.dumps(error.payload()))

    with budget.stage("PR-07"):
        # The picture's bytes are what its media type claims: the gateway
        # reads the first ones before anything travels.
        picture = b"RIFF\x10\x00\x00\x00WEBPVP8 \x0c\x00\x00\x00" + markers["picture"].encode()
        attempt(lambda: done(vision(picture), trip=trip, job=job, schema="l1"))
        attempt(
            lambda: done(
                review(system="Read " + markers["prompt"]), trip=trip, job=job, schema="l5_review"
            )
        )
        attempt(
            lambda: done(
                review(user=markers["prompt"] + " manuscript."),
                trip=trip,
                job=job,
                schema="l5_review",
            )
        )
        attempt(lambda: done(review(user="Rate limited."), trip=trip, job=job, schema="l5_review"))
        attempt(lambda: done(review(user="Costly."), trip=trip, job=job, schema="l5_review"))
        attempt(lambda: done(review(user="Frozen."), trip=trip, job=job, schema="l5_review"))
    assert budget.current().frozen is True
    assert len(payloads) == 3  # the timeout, the rate limit, the refusal while frozen

    def printed(*args) -> str:
        """What a command printed, even when it exits 2 -- the spend cap makes
        a frozen or spent-out ledger exit after it has printed everything."""
        out, err = StringIO(), StringIO()
        with contextlib.suppress(SystemExit):
            call_command(*args, stdout=out, stderr=err)
        return out.getvalue() + err.getvalue()

    out = [
        printed("budget_report", "--json"),
        printed("budget_report"),
        run("budget_reconcile"),
        run("gateway_probe", "--offline", "--trip", str(trip.id), "--model", GEMMA),
    ]
    unknown = budget.unended()[0]
    out.append(run("budget_resolve", str(unknown.id), "--uncharged", "--reason", "No such request"))
    out.append(run("budget_unfreeze", "--reason", "Provider figure checked"))
    out.append(run("budget_reconcile"))

    written = list(ModelCall.objects.values()) + list(BudgetLedger.objects.values())
    decisions = list(BudgetDecision.objects.values())
    everything = "".join(out) + caplog.text + "".join(payloads)
    everything += json.dumps(budget.report()) + json.dumps(written, default=str)
    everything += json.dumps(decisions, default=str)
    for what, marker in markers.items():
        assert marker not in everything, what
    assert str(trip.id) not in "".join(out)

    # The capture is not empty, and nothing of what was sent or answered is in it.
    assert "spending is frozen" in caplog.text and "was unfrozen" in caplog.text
    probe = out[3]
    assert "You are a probe" not in probe and "plain square of one colour" not in probe
    assert "image/png" not in probe and "base64" not in probe
    assert json.loads(probe)["live"] is False
    # What a person wrote is kept as written, and nothing else is in a decision.
    assert [decision["reason"] for decision in decisions] == [
        "No such request",
        "Provider figure checked",
    ]
    assert set(decisions[0]) == {
        "id",
        "command",
        "model_call_id",
        "amount_usd",
        "reason",
        "actor",
        "created_at",
    }


# --- l1_probe: the gate of PR-08 ------------------------------------------------------------


def the_probe_printed(*args) -> tuple[str, int | None]:
    """The probe as it prints, with its exit: a probe that did not prove an
    accepted analysis exits at 1, and the document is read all the same."""
    out, err = StringIO(), StringIO()
    code = None
    try:
        call_command("l1_probe", *args, stdout=out, stderr=err)
    except SystemExit as caught:
        code = caught.code
    return out.getvalue() + err.getvalue(), code


def the_probe(*args) -> dict:
    return json.loads(the_probe_printed(*args)[0])


def a_probe_photo(trip, world, private_media, monkeypatch, ident="p01"):
    """The photo the gate analyses, with a stored proxy and the readable id
    the fixtures name (the stand-in of the tests of L1); the handoff context
    lets its references resolve."""
    book = Photos()
    book.add(trip, ident, root=private_media)
    book.install(monkeypatch)
    handoff.context(world, trip)
    return book


@pytest.mark.django_db(transaction=True)
def test_the_l1_probe_offline_accepts_the_handoff_example(trip, world, private_media, monkeypatch):
    """--offline over the recorded synthetic answer: the real handler and the
    real runner analyse the photo for real, the fixture answers, and the
    document says accepted. What the rehearsal wrote stays -- an accepted
    analysis is never unwritten -- so a rehearsal runs against a trip made
    for rehearsals, as this one is."""
    a_probe_photo(trip, world, private_media, monkeypatch)

    with override_settings(MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L1=GEMMA):
        document = the_probe("--offline", "--trip", str(trip.id), "--asset", "asset:p01")

    assert document["live"] is False and document["stage"] is None
    assert (document["trip"], document["asset"]) == (str(trip.id), "asset:p01")
    assert document["job"]["status"] == "succeeded" and document["job"]["code"] == ""
    assert document["analysis"]["status"] == "accepted"
    assert document["analysis"]["failure"] is None and document["analysis"]["id"]
    [call] = document["calls"]
    assert (call["attempt"], call["status"], call["error_category"]) == (1, "succeeded", None)
    assert call["estimated_cost_usd"] is not None and call["actual_cost_usd"] is not None
    assert document["calls_cost_usd"] == call["actual_cost_usd"]
    # The records of the rehearsal: one job, one accepted analysis, one call.
    assert PhotoAnalysis.objects.filter(trip=trip).count() == 1
    assert ModelCall.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_the_offline_gate_never_builds_the_paid_client(
    caps, trip, world, private_media, monkeypatch
):
    """--offline in a process whose LLM_MODE is live still analyses over the
    fixtures: the completer the gate runs is the fixture one, whatever the
    mode, and no RunwareTransport is ever made -- a real paid call under a
    flag the docstring calls "at no cost" would be one. PR-07's gate builds
    its rehearsal completer the same way, itself."""
    no_network(monkeypatch)

    def no_transport(*args, **kwargs):
        raise AssertionError("offline: the live transport was made")

    monkeypatch.setattr(transport, "RunwareTransport", no_transport)
    caps.LLM_MODE = "live"
    caps.RUNWARE_API_KEY = STAND_IN
    a_probe_photo(trip, world, private_media, monkeypatch)

    with override_settings(MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L1=GEMMA):
        document = the_probe("--offline", "--trip", str(trip.id), "--asset", "asset:p01")

    assert document["live"] is False
    assert document["analysis"]["status"] == "accepted"
    [call] = document["calls"]
    assert (call["attempt"], call["status"], call["error_category"]) == (1, "succeeded", None)


@pytest.mark.django_db(transaction=True)
def test_a_second_run_over_a_photo_already_accepted_exits_at_one_and_says_so(
    trip, world, private_media, monkeypatch
):
    """The reuse road: the photo already has an accepted analysis in force,
    so this run's job asks nothing -- the calls are empty -- and no analysis
    was accepted by THIS run's calls. The exit is 1, and the document says
    the photo already had the analysis."""
    a_probe_photo(trip, world, private_media, monkeypatch)
    with override_settings(MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L1=GEMMA):
        first = the_probe("--offline", "--trip", str(trip.id), "--asset", "asset:p01")
        assert first["analysis"]["status"] == "accepted"
        # A new revision: the next run makes a NEW job for the same photo --
        # an ended job is not re-asked through, it is printed as it stands.
        move_on(trip)
        out, code = the_probe_printed("--offline", "--trip", str(trip.id), "--asset", "asset:p01")

    second = json.loads(out)
    assert second["asked_in_this_run"] is True  # this run made the job
    assert second["calls"] == []  # and the job asked nothing
    assert second["analysis"]["status"] == "accepted"
    assert second["analysis"]["reused"] is True  # the photo already had it
    assert code == 1


@pytest.mark.django_db(transaction=True)
def test_the_mid_run_road_ends_in_a_command_error(caps, trip, world, private_media, monkeypatch):
    """The mid-run roads that would end in a traceback -- enqueue's 409, a
    database error on the runner, job_payload's 404 -- end in a CommandError
    that says why."""
    from travelbook.jobs import runner as jobs_runner

    a_probe_photo(trip, world, private_media, monkeypatch)
    args = ("--offline", "--trip", str(trip.id), "--asset", "asset:p01")

    def refused(*args, **kwargs):
        raise conflict("the revision moved on")

    def no_database(*args, **kwargs):
        raise DatabaseError("the database did not answer")

    def absent(*args, **kwargs):
        raise not_found()

    with override_settings(MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L1=GEMMA):
        # One patch per case, undone after it: each case stands alone.
        patching = pytest.MonkeyPatch()
        patching.setattr(jobs_services, "enqueue", refused)
        with pytest.raises(CommandError, match="the revision moved on"):
            the_probe_printed(*args)
        patching.undo()

        patching = pytest.MonkeyPatch()
        patching.setattr(jobs_runner, "execute", no_database)
        with pytest.raises(CommandError, match="database"):
            the_probe_printed(*args)
        patching.undo()

        patching = pytest.MonkeyPatch()
        patching.setattr(jobs_services, "job_payload", absent)
        with pytest.raises(CommandError, match="Not found"):
            the_probe_printed(*args)
        patching.undo()


@pytest.mark.django_db(transaction=True)
def test_the_l1_probe_offline_walks_the_real_road(trip, private_media, tmp_path):
    """A photo that came through the real upload road is named by its own id:
    the fixture for the rehearsal is written for it -- the selector of an L1
    call is the reference of its photo -- and the gate accepts over it."""
    from travelbook.knowledge import l1

    [photo] = add_photos(trip, Upload("landscape.jpg", make_photos.fixture("landscape.jpg")))
    example = for_photo(handoff.example("l1"), photo["ref"])
    (tmp_path / "answer.json").write_text(
        json.dumps(
            {
                "synthetic": True,
                "label": "SYNTHETIC FIXTURE (a test): an answer written for this rehearsal.",
                "fixtures": [
                    {
                        "operation": "l1",
                        "selector": photo["ref"],
                        "content": json.dumps(example, ensure_ascii=False),
                        "usage": {"input_tokens": 2360, "output_tokens": 310},
                        "id": "fixture-probe-real-road",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    assert l1.output_problems(example, asset_ref=photo["ref"]) == []

    with override_settings(MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L1=GEMMA):
        document = the_probe(
            "--offline",
            "--trip",
            str(trip.id),
            "--asset",
            photo["ref"],
            "--fixtures",
            str(tmp_path),
        )

    assert document["analysis"]["status"] == "accepted"
    assert PhotoAnalysis.objects.get(trip=trip).asset_ref == photo["ref"]


@pytest.mark.django_db(transaction=True)
def test_the_l1_probe_prints_what_refused_and_exits_at_one(trip, world, private_media, monkeypatch):
    """The fixture transport has no answer for the second photo: the call ends
    ``no_fixture``, the analysis keeps why, and the gate exits at 1 -- with
    the document printed all the same, and nothing of an answer in it."""
    book = a_probe_photo(trip, world, private_media, monkeypatch)
    book.add(trip, "p02", root=private_media)

    with override_settings(MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L1=GEMMA):
        out, code = the_probe_printed("--offline", "--trip", str(trip.id), "--asset", "asset:p02")

    assert code == 1
    document = json.loads(out)
    assert document["job"]["status"] == "failed" and document["job"]["code"] == "no_fixture"
    assert document["analysis"]["status"] == "failed"
    assert document["analysis"]["failure"]["code"] == "no_fixture"
    [call] = document["calls"]
    assert (call["status"], call["error_category"]) == ("failed", "no_fixture")


def test_the_l1_probe_refuses_to_start_without_what_lets_a_call_be_made(
    caps, tmp_path, monkeypatch, trip
):
    """A gate that cannot start says why and exits without a document: no
    mode, no key, no project budget, stage caps that name none for the stage
    the operator gave, a trip that is not there, an asset that is no
    reference."""
    no_network(monkeypatch)  # a transport made here fails the test
    cases = [
        (["--trip", str(trip.id), "--asset", "asset:p01"], "Give --live or --offline"),
        (
            ["--live", "--offline", "--trip", str(trip.id), "--asset", "asset:p01"],
            "not both",
        ),
        (["--live", "--trip", str(trip.id), "--asset", "asset:p01"], "LLM_MODE is not live"),
        (
            ["--live", "--stage", "PR-08", "--trip", str(trip.id), "--asset", "asset:p01"],
            "LLM_MODE is not live",
        ),
        (["--offline", "--trip", str(trip.id), "--asset", "cup"], "asset:<id>"),
        (["--offline", "--trip", "not-an-id", "--asset", "asset:p01"], "the id of a trip"),
    ]
    for args, message in cases:
        with pytest.raises(CommandError, match=message):
            the_probe_printed(*args)

    # A paid mode that lacks a cap says what is missing, before anything runs.
    caps.LLM_MODE = "live"
    caps.RUNWARE_API_KEY = STAND_IN
    caps.PROJECT_BUDGET_USD = None
    caps.DEV_STAGE_BUDGETS_PATH = None
    with pytest.raises(CommandError, match="PROJECT_BUDGET_USD"):
        the_probe_printed("--live", "--trip", str(trip.id), "--asset", "asset:p01")

    caps.PROJECT_BUDGET_USD = D("1.00")
    caps.DEV_STAGE_BUDGETS_PATH = stage_file(tmp_path / "probe.json", stages={"PR-08": "0.10"})
    with pytest.raises(CommandError, match="--stage"):
        the_probe_printed("--live", "--trip", str(trip.id), "--asset", "asset:p01")
    # A label the caps do not know is refused at the start, with the known
    # ones named: a typo must not pause a job mid-run as stage_unknown.
    with pytest.raises(CommandError, match=r"known stages are.*PR-08"):
        the_probe_printed(
            "--live", "--stage", "PR-8", "--trip", str(trip.id), "--asset", "asset:p01"
        )
    caps.DEV_STAGE_BUDGETS_PATH = None
    assert ModelCall.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_the_paid_l1_probe_runs_one_job_over_a_scripted_transport(
    caps, tmp_path, monkeypatch, trip, world, private_media
):
    """The paid path over a script that stands where the provider would: one
    job through the real runner, the call reserved and settled under the
    stage the operator named, the analysis accepted, the exit at nothing --
    and the request carries the JSON output format the L1 call is asked
    with."""
    no_network(monkeypatch)
    live_settings(
        caps,
        tmp_path,
        DEV_STAGE_BUDGETS_PATH=stage_file(tmp_path / "probe.json", stages={"PR-08": "0.10"}),
    )
    a_probe_photo(trip, world, private_media, monkeypatch)
    script = gate_over(
        monkeypatch, answer(L1_TEXT, usage=Usage(2380, 70), provider_request_id="probe_1")
    )

    out, code = the_probe_printed(
        "--live", "--stage", "PR-08", "--trip", str(trip.id), "--asset", "asset:p01"
    )

    assert code is None
    document = json.loads(out)
    assert document["live"] is True and document["stage"] == "PR-08"
    assert document["job"]["status"] == "succeeded"
    assert document["analysis"]["status"] == "accepted"
    [call] = document["calls"]
    assert (call["status"], call["error_category"]) == ("succeeded", None)
    assert call["actual_cost_usd"] is not None
    assert document["calls_cost_usd"] == call["actual_cost_usd"]
    # The road is the real one: one request, asked in the JSON output format,
    # with the answer the fixtures name -- and the stage on the ledger.
    assert len(script.requests) == 1
    assert script.requests[0].response_format == {"type": "json_object"}
    assert budget.current().stages["PR-08"]["spent_usd"] == document["calls_cost_usd"]
    assert STAND_IN not in out
    [row] = rows()
    assert row.status == "succeeded" and row.stage == "PR-08" and row.job_id is not None


@pytest.mark.django_db(transaction=True)
def test_a_second_run_over_an_ended_job_says_this_run_asked_nothing(
    trip, world, private_media, monkeypatch
):
    """(ruling N3 of the live gate of 2026-12-10, run 2) The gate run again
    for a photo whose job has ended printed the first run's failure as if it
    were this run's, and said nowhere that no call was made. The document
    says whether THIS run asked the work: a job an earlier run made is
    printed with ``asked_in_this_run`` false and its status, the gate runs
    nothing, and the exit stays at 1 -- no analysis was accepted in this
    run, whatever the earlier one stored."""
    a_probe_photo(trip, world, private_media, monkeypatch)
    with override_settings(MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L1=GEMMA):
        first = the_probe("--offline", "--trip", str(trip.id), "--asset", "asset:p01")
        assert first["asked_in_this_run"] is True
        made_calls = ModelCall.objects.count()

        out, code = the_probe_printed("--offline", "--trip", str(trip.id), "--asset", "asset:p01")

    document = json.loads(out)
    assert document["asked_in_this_run"] is False
    # The job and its rows are the first run's, said as such: no call was
    # made, and this run proved no accepted analysis -- the exit is 1.
    assert document["job"]["status"] == "succeeded"
    assert ModelCall.objects.count() == made_calls == 1
    assert code == 1


@pytest.mark.django_db(transaction=True)
def test_a_budget_refusal_over_an_older_accepted_row_exits_at_one(
    caps, trip, world, private_media, monkeypatch
):
    """A call the budget refuses leaves a call row and no analysis row: if
    the photo's latest analysis row is an OLDER accepted one, under other
    versions, it is not this run's proof. The job is PAUSED with its reason
    for the person, ``reused`` is false, and the exit is 1."""
    a_probe_photo(trip, world, private_media, monkeypatch)
    PhotoAnalysis.objects.create(
        trip=trip,
        revision=Revision.objects.get(trip=trip, number=trip.current_revision),
        asset_ref="asset:p01",
        content_hash="0" * 64,
        status=PhotoAnalysis.Status.ACCEPTED,
        description="an older generation, under other versions",
        model_id=GEMMA,
        prompt_version="1" * 64,
        config_version="2" * 64,
        input_hash="3" * 64,
        model_call_id=uuid.uuid4(),
    )
    script = Scripted(answer(L1_TEXT, usage=Usage(100, 20)))
    monkeypatch.setattr(
        runtime,
        "fixture_completer",
        lambda directory: make_completer(transport=script, guard=Guard(refuse={1})),
    )

    with override_settings(MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L1=GEMMA):
        out, code = the_probe_printed("--offline", "--trip", str(trip.id), "--asset", "asset:p01")

    document = json.loads(out)
    assert document["job"]["status"] == "paused"
    assert document["job"]["reason"]  # the gateway's sentence, kept for the person
    assert document["analysis"]["status"] == "accepted"  # the older row, not this run's
    [call] = document["calls"]
    assert (call["status"], call["error_category"]) == ("failed", "budget")
    assert document["analysis"]["reused"] is False
    assert code == 1


# --- The gate of PR-09: ``l2_probe`` --------------------------------------------------------------
# (A block of its own at the end of the file: lane B8 works on this file's
# earlier parts at the same time, and the final rebase must meet only this.)


def the_l2_probe_printed(*args) -> tuple[str, int | None]:
    """The probe as it prints, with its exit: the document is read all the
    same when the gate did not prove a grouping accepted by this run."""
    out, err = StringIO(), StringIO()
    code = None
    try:
        call_command("l2_probe", *args, stdout=out, stderr=err)
    except SystemExit as caught:
        code = caught.code
    return out.getvalue() + err.getvalue(), code


def a_l2_rehearsal_corpus(world, trip, monkeypatch, total: int):
    """The photos of a rehearsal trip (ids ``a000``, ``a001``, ...) with
    their accepted analyses of L1, as ``tests.l2``'s Corpus writes them."""
    from tests.l1 import Photos
    from tests.l2 import Corpus

    book = Photos()
    Corpus(world, trip, book, total)
    book.install(monkeypatch)
    return book


def l2_probe_fixtures(directory: Path, by_selector) -> Path:
    """A directory of synthetic answers for the grouping of the rehearsal
    corpus: one cover per selector the plan asks with."""
    fixtures = [
        {
            "operation": "l2",
            "selector": selector,
            "content": json.dumps(cover, ensure_ascii=False),
            "usage": {"input_tokens": 1000, "output_tokens": 100},
            "id": f"fixture-probe-l2-{selector}",
        }
        for selector, cover in by_selector.items()
    ]
    document = {
        "synthetic": True,
        "label": (
            "SYNTHETIC FIXTURE (PR-09): covers written by hand for the offline "
            "rehearsal of l2_probe. Not model output, not a recording of a live call."
        ),
        "fixtures": fixtures,
    }
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "l2_rehearsal.json").write_text(json.dumps(document), encoding="utf-8")
    return directory


@pytest.mark.django_db(transaction=True)
def test_the_l2_probe_offline_accepts_a_rehearsal_corpus(
    caps, world, trip, private_media, monkeypatch
):
    """--offline over the recorded synthetic answer: the real handler and the
    real runner group the trip's photos for real, the fixture answers, and
    the gate exits at nothing with ids and counts only -- no answer text."""
    a_l2_rehearsal_corpus(world, trip, monkeypatch, 3)

    with override_settings(
        MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L1=GEMMA, RUNWARE_MODEL_L2=GEMMA
    ):
        out, code = the_l2_probe_printed("--offline", "--trip", str(trip.id))

    assert code is None
    document = json.loads(out)
    assert document["live"] is False and document["stage"] is None
    assert document["photos"] == {"in_scope": 3, "accepted_analyses": 3, "outside_themes": []}
    assert document["job"]["status"] == "succeeded"
    assert document["grouping"]["status"] == "accepted"
    assert document["grouping"]["accepted_in_this_run"] is True
    assert document["grouping"]["mode"] == "whole" and document["grouping"]["chunks"] == []
    [theme] = document["grouping"]["themes"]
    assert theme["members"] == 3
    assert document["photos"]["outside_themes"] == []
    assert document["asked_in_this_run"] == 1
    [call] = document["calls"]
    assert call["status"] == "succeeded"
    # Nothing of what the model answered is in the document.
    assert "Тема репетиции" not in out


@pytest.mark.django_db(transaction=True)
def test_the_l2_probe_says_when_the_trip_already_holds_its_grouping(
    caps, world, trip, private_media, monkeypatch
):
    """A second run of the gate on the same trip makes no call: the grouping
    the trip holds answers, the document says so, and the gate exits at 1 --
    it proved no grouping of this run's calls."""
    a_l2_rehearsal_corpus(world, trip, monkeypatch, 3)

    with override_settings(
        MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L1=GEMMA, RUNWARE_MODEL_L2=GEMMA
    ):
        first, code_first = the_l2_probe_printed("--offline", "--trip", str(trip.id))
        second, code_second = the_l2_probe_printed("--offline", "--trip", str(trip.id))

    assert code_first is None and code_second == 1
    document = json.loads(second)
    assert document["job"]["status"] == "succeeded"  # the job of the first run
    assert document["grouping"]["status"] == "accepted"
    assert document["grouping"]["accepted_in_this_run"] is False
    assert document["asked_in_this_run"] == 0
    assert json.loads(first)["asked_in_this_run"] == 1


@pytest.mark.django_db(transaction=True)
def test_an_older_grouping_is_not_this_runs_proof(caps, world, trip, private_media, monkeypatch):
    """(M1 of the gate round) A trip that already holds an accepted grouping
    of an earlier input, whose revision then advances: the new job's only
    call is refused by the budget, no new grouping is written, and the job is
    PAUSED with the reason. The older accepted row is not this run's proof --
    the gate used to print the LATEST row with ``accepted_in_this_run: true``
    and exit 0, because it never read the job's own status; ruled: the job's
    own state and the overlap of the grouping's calls with this run's call
    rows decide, so the gate exits at 1 and the document says an older
    grouping is not this run's."""
    from tests.l2 import cover
    from travelbook.knowledge.models import Grouping

    a_l2_rehearsal_corpus(world, trip, monkeypatch, 3)
    # An accepted grouping of an EARLIER input stands on the trip: another
    # generation, under other versions.
    Grouping.objects.create(
        trip=trip,
        revision=Revision.objects.get(trip=trip, number=trip.current_revision),
        input_hash="3" * 64,
        status=Grouping.Status.ACCEPTED,
        model_call_ids=[str(uuid.uuid4())],
        model_id=GEMMA,
        prompt_version="1" * 64,
        config_version="2" * 64,
        snapshot={"mode": "whole", "chunks": [], "assets": []},
    )
    move_on(trip)  # the revision advances: the new job is of a later revision

    script = Scripted(
        answer(
            json.dumps(cover([f"asset:a{number:03d}" for number in range(3)])),
            usage=Usage(1000, 100),
        )
    )
    monkeypatch.setattr(
        runtime,
        "fixture_completer",
        lambda directory: make_completer(transport=script, guard=Guard(refuse={1})),
    )

    with override_settings(
        MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L1=GEMMA, RUNWARE_MODEL_L2=GEMMA
    ):
        out, code = the_l2_probe_printed("--offline", "--trip", str(trip.id))

    document = json.loads(out)
    assert document["job"]["status"] == "paused"
    assert document["job"]["reason"]  # the budget's sentence, kept for the person
    assert document["grouping"]["status"] is None  # no grouping of this run's calls
    assert document["grouping"]["accepted_in_this_run"] is False
    assert document["grouping"]["older"] is True
    [call] = document["calls"]
    assert (call["status"], call["error_category"]) == ("failed", "budget")
    assert code == 1


@pytest.mark.django_db(transaction=True)
def test_an_older_failed_grouping_is_not_this_runs_proof(
    caps, world, trip, private_media, monkeypatch
):
    """(N1 of the gate round) A trip that already holds an OLDER FAILED
    grouping -- the row a failure leaves, with no calls, whose empty set is
    contained by any set -- and whose revision then advances: the new job's
    only call is refused, no grouping is written, and the older failed row
    must not be printed as this run's. The document's grouping is none, an
    older grouping of the trip stands, and the gate exits at 1."""
    from tests.l2 import cover
    from travelbook.knowledge.models import Grouping

    a_l2_rehearsal_corpus(world, trip, monkeypatch, 3)
    # An older FAILED row of the trip: a failed attempt records no id of its
    # own (the call that failed answered nothing), so its calls are empty --
    # and an empty set is contained by any set.
    Grouping.objects.create(
        trip=trip,
        revision=Revision.objects.get(trip=trip, number=trip.current_revision),
        input_hash="3" * 64,
        status=Grouping.Status.FAILED,
        model_call_ids=[],
        model_id=GEMMA,
        prompt_version="1" * 64,
        config_version="2" * 64,
        failure={"code": "no_fixture", "message": "no fixture answer"},
    )
    move_on(trip)  # the revision advances: the new job is of a later revision

    script = Scripted(
        answer(
            json.dumps(cover([f"asset:a{number:03d}" for number in range(3)])),
            usage=Usage(1000, 100),
        )
    )
    monkeypatch.setattr(
        runtime,
        "fixture_completer",
        lambda directory: make_completer(transport=script, guard=Guard(refuse={1})),
    )

    with override_settings(
        MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L1=GEMMA, RUNWARE_MODEL_L2=GEMMA
    ):
        out, code = the_l2_probe_printed("--offline", "--trip", str(trip.id))

    document = json.loads(out)
    assert document["job"]["status"] == "paused"
    assert document["grouping"]["status"] is None  # no grouping of this run's calls
    assert document["grouping"]["older"] is True
    assert document["grouping"]["accepted_in_this_run"] is False
    assert code == 1


@pytest.mark.django_db(transaction=True)
def test_the_l2_probe_prints_the_reason_of_a_paused_job(
    caps, world, trip, private_media, monkeypatch
):
    """A photo that is not analysed yet blocks the grouping: the job pauses
    with the barrier's sentence, and the document carries the runner's
    reason -- the counts say what waits."""
    from tests.l1 import Photos
    from tests.l2 import Corpus

    book = Photos()
    Corpus(world, trip, book, 2)
    asset = book.add(trip, "x99")
    world.add("asset", asset["id"], trip)
    book.install(monkeypatch)

    with override_settings(
        MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L1=GEMMA, RUNWARE_MODEL_L2=GEMMA
    ):
        out, code = the_l2_probe_printed("--offline", "--trip", str(trip.id))

    assert code == 1
    document = json.loads(out)
    assert document["photos"]["in_scope"] == 3 and document["photos"]["accepted_analyses"] == 2
    assert document["job"]["status"] == "paused"
    assert document["job"]["reason"] == "Not every photo has an accepted analysis yet."
    assert document["grouping"]["status"] is None and document["grouping"]["themes"] == []


@pytest.mark.django_db(transaction=True)
def test_the_l2_probe_exits_at_one_when_no_fixture_answers(
    caps, world, trip, private_media, monkeypatch, tmp_path
):
    """The fixture directory has no answer for the corpus: the call ends
    ``no_fixture``, the grouping keeps why, and the gate exits at 1 with the
    document printed all the same."""
    a_l2_rehearsal_corpus(world, trip, monkeypatch, 3)
    empty = tmp_path / "no-answers"
    empty.mkdir()

    with override_settings(
        MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L1=GEMMA, RUNWARE_MODEL_L2=GEMMA
    ):
        out, code = the_l2_probe_printed(
            "--offline", "--trip", str(trip.id), "--fixtures", str(empty)
        )

    assert code == 1
    document = json.loads(out)
    assert document["job"]["status"] == "failed"
    assert document["grouping"]["status"] == "failed"
    assert document["grouping"]["failure"]["code"] == "no_fixture"
    assert document["asked_in_this_run"] == 1
    [call] = document["calls"]
    assert (call["status"], call["error_category"]) == ("failed", "no_fixture")


def test_the_l2_probe_refuses_a_trip_that_is_not_there(caps):
    """A gate that cannot start says why: a trip that is not there, an id
    that is no id."""
    with pytest.raises(CommandError, match="names no active trip"):
        the_l2_probe_printed("--offline", "--trip", "00000000-0000-0000-0000-000000000000")
    with pytest.raises(CommandError, match="the id of a trip"):
        the_l2_probe_printed("--offline", "--trip", "not-an-id")


def test_the_l2_probe_refuses_a_trip_without_an_analysis_of_l1(trip):
    """(the module map) The probe reaches the trip through its own module
    (``analysis.trip_of``), not the trips models: a trip that is there but
    holds no analysis yet is refused before anything is asked or written,
    with the sentence that says what waits."""
    from travelbook.knowledge.management.commands.l2_probe import _corpus_of

    before = (Job.objects.count(), ModelCall.objects.count())
    with pytest.raises(CommandError, match="give their photos their analyses first"):
        _corpus_of(str(trip.id))
    assert (Job.objects.count(), ModelCall.objects.count()) == before


@pytest.mark.django_db(transaction=True)
def test_the_l2_probe_says_why_a_cap_cannot_be_read(
    caps, tmp_path, world, trip, private_media, monkeypatch
):
    """(LOW 3) A cap that cannot be read is refused at the completer's build
    with the gateway's sentence: the live road never prints just the name of
    the error, and nothing is asked or written."""
    no_network(monkeypatch)  # a transport made here fails the test
    a_l2_rehearsal_corpus(world, trip, monkeypatch, 3)
    caps.LLM_MODE = "live"
    caps.RUNWARE_API_KEY = STAND_IN
    caps.PROJECT_BUDGET_USD = D("5.00")
    # The stage label is known (the gate's own check passes), but its cap is
    # not an amount: only the guard's build of the live completer reads it.
    caps.DEV_STAGE_BUDGETS_PATH = stage_file(
        tmp_path / "caps.json", stages={"PR-08": "not-an-amount"}
    )

    before = (Job.objects.count(), ModelCall.objects.count())
    with pytest.raises(CommandError, match="DEV_STAGE_BUDGETS_PATH"):
        the_l2_probe_printed("--live", "--stage", "PR-08", "--trip", str(trip.id))
    assert (Job.objects.count(), ModelCall.objects.count()) == before


@pytest.mark.django_db(transaction=True)
def test_accepted_analyses_count_photos_not_rows_of_every_generation(
    caps, world, trip, private_media, monkeypatch
):
    """(L7 of the gate round) ``accepted_analyses`` is how many PHOTOS the
    grouping waits on have an accepted analysis under the versions in force
    (``coverage.accepted``) -- not how many accepted rows there are of every
    generation: an older analysis of a photo, superseded under other
    versions, must not count twice for the same photo."""
    from travelbook.knowledge.management.commands.l2_probe import _corpus_of
    from travelbook.knowledge.models import PhotoAnalysis

    a_l2_rehearsal_corpus(world, trip, monkeypatch, 3)
    # An older accepted analysis of one of the photos stands on the trip:
    # another generation, under other versions, superseded by the one in
    # force. Four accepted ROWS, three photos.
    PhotoAnalysis.objects.create(
        trip=trip,
        revision=Revision.objects.get(trip=trip, number=trip.current_revision),
        asset_ref="asset:a000",
        content_hash="9" * 64,
        status=PhotoAnalysis.Status.ACCEPTED,
        description="an older generation, under other versions",
        model_id=GEMMA,
        prompt_version="1" * 64,
        config_version="2" * 64,
        input_hash="3" * 64,
        model_call_id=uuid.uuid4(),
    )
    assert PhotoAnalysis.objects.filter(trip=trip, status="accepted").count() == 4

    with override_settings(
        MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L1=GEMMA, RUNWARE_MODEL_L2=GEMMA
    ):
        assert _corpus_of(str(trip.id))["accepted_analyses"] == 3


@pytest.mark.django_db(transaction=True)
def test_the_l2_probe_prints_the_kind_of_an_unexpected_error_alone(
    caps, world, trip, private_media, monkeypatch
):
    """(L5 of the gate round) The catch-all of the gate prints the kind of
    an unexpected error alone, never its message: a driver's sentence may
    hold an address. The refused run's sentence is read by a person, so it
    must not carry one."""
    a_l2_rehearsal_corpus(world, trip, monkeypatch, 3)

    def blows_up(directory):
        raise RuntimeError("the driver refused the address 10.0.0.5 on the wire")

    monkeypatch.setattr(runtime, "fixture_completer", blows_up)
    with pytest.raises(CommandError) as caught:
        the_l2_probe_printed("--offline", "--trip", str(trip.id))
    assert str(caught.value) == "RuntimeError"
    assert "10.0.0.5" not in str(caught.value)


@pytest.mark.django_db(transaction=True)
def test_the_l2_probe_splits_a_small_budget_into_chunks_and_reconciles(
    caps, world, trip, private_media, monkeypatch, tmp_path
):
    """``--input-tokens`` lowers the budget of one call for this run only: a
    corpus of six is split into chunks, one call reconciles the index, and
    the document prints the chunks with their sizes."""
    from tests.l2 import budget_of, cover, split_of

    a_l2_rehearsal_corpus(world, trip, monkeypatch, 6)
    settings_overrides = {
        "MODEL_CONFIG_PATH": SNAPSHOT,
        "RUNWARE_MODEL_L1": GEMMA,
        "RUNWARE_MODEL_L2": GEMMA,
    }
    with override_settings(L2_INPUT_TOKENS=budget_of(trip, parts=2), **settings_overrides):
        split = split_of(trip)
    assert len(split) > 1
    by_selector = {
        f"chunk:{number}/{len(split)}": cover(chunk) for number, chunk in enumerate(split, 1)
    }
    by_selector["reconciliation"] = cover([f"asset:a{number:03d}" for number in range(6)])
    directory = l2_probe_fixtures(tmp_path / "chunked", by_selector)

    with override_settings(**settings_overrides):
        out, code = the_l2_probe_printed(
            "--offline",
            "--trip",
            str(trip.id),
            "--input-tokens",
            str(budget_of(trip, parts=2)),
            "--fixtures",
            str(directory),
        )

    assert code is None, out
    document = json.loads(out)
    assert document["grouping"]["accepted_in_this_run"] is True
    assert document["grouping"]["mode"] == "chunked"
    assert [chunk["photos"] for chunk in document["grouping"]["chunks"]] == [
        len(chunk) for chunk in split
    ]
    assert document["asked_in_this_run"] == len(split) + 1  # the chunks and the reconciliation


@pytest.mark.django_db(transaction=True)
def test_the_l2_probe_groups_whole_without_input_tokens(
    caps, world, trip, private_media, monkeypatch, tmp_path
):
    """Without ``--input-tokens`` the product's own setting holds: the corpus
    of six fits one call, no reconciliation runs."""
    from tests.l2 import cover

    a_l2_rehearsal_corpus(world, trip, monkeypatch, 6)
    every = [f"asset:a{number:03d}" for number in range(6)]
    directory = l2_probe_fixtures(tmp_path / "whole", {"corpus": cover(every)})

    with override_settings(
        MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L1=GEMMA, RUNWARE_MODEL_L2=GEMMA
    ):
        out, code = the_l2_probe_printed(
            "--offline", "--trip", str(trip.id), "--fixtures", str(directory)
        )

    assert code is None, out
    document = json.loads(out)
    assert document["grouping"]["accepted_in_this_run"] is True
    assert document["grouping"]["mode"] == "whole" and document["grouping"]["chunks"] == []
    assert document["asked_in_this_run"] == 1


@pytest.mark.django_db(transaction=True)
def test_a_job_another_worker_took_is_said_and_exits_at_one(
    caps, world, trip, private_media, monkeypatch, tmp_path
):
    """(L6 of the gate round) ``enqueue`` hands the message to the broker at
    commit, so a worker on the same broker may claim the job before THIS
    process's runner does -- outside the stage, with the rows of its own
    run. The gate records whether THIS process claimed and ran the job
    (``ran_here``), and an accepted grouping is this run's proof only then:
    a job another process took -- the claim refused here, the rows written
    by the stand-in worker all the same -- is said in the document, and the
    gate exits at 1."""
    from tests.l2 import cover
    from travelbook.jobs import runner

    a_l2_rehearsal_corpus(world, trip, monkeypatch, 3)
    every = [f"asset:a{number:03d}" for number in range(3)]
    directory = l2_probe_fixtures(tmp_path / "whole", {"corpus": cover(every)})

    real = runner.execute
    # The claim is refused to this process: the eager task of the broker
    # stands in for the other worker and runs the job (its rows are
    # written), and this process's runner reports the claim was not its own.
    monkeypatch.setattr(runner, "execute", lambda pk: (real(pk) or None, None)[1])

    with override_settings(
        MODEL_CONFIG_PATH=SNAPSHOT,
        RUNWARE_MODEL_L1=GEMMA,
        RUNWARE_MODEL_L2=GEMMA,
        JOBS_EAGER=False,
    ):
        out, code = the_l2_probe_printed(
            "--offline", "--trip", str(trip.id), "--fixtures", str(directory)
        )

    document = json.loads(out)
    assert document["ran_here"] is False
    assert document["asked_in_this_run"] == 0  # the other worker's calls are never this run's
    assert document["job"]["status"] == "succeeded"  # the stand-in worker's run
    assert document["grouping"]["status"] == "accepted"
    assert document["grouping"]["accepted_in_this_run"] is False
    assert code == 1


@pytest.mark.django_db(transaction=True)
def test_a_stale_job_is_said_and_proves_nothing(
    caps, world, trip, private_media, monkeypatch, tmp_path
):
    """(N2 of the gate round) The grouping is applied under this job's calls,
    and the trip moves on before the end of the job is written: the job ends
    STALE, the document says the job's own state, nothing is accepted in this
    run, and the gate exits at 1. The status the job's own row reads is what
    the gate stands on -- the M1 test's planted row passed with that clause
    deleted, so the STALE road pins it."""
    from tests.l2 import cover
    from travelbook.jobs import runner

    a_l2_rehearsal_corpus(world, trip, monkeypatch, 3)
    every = [f"asset:a{number:03d}" for number in range(3)]
    directory = l2_probe_fixtures(tmp_path / "whole", {"corpus": cover(every)})

    real_finish = runner.finish

    def finish_later(record, outcome, *, now=None):
        # The trip moved on after the grouping was applied, before the end
        # of the job was written: the job is a stale writer.
        move_on(record.trip)
        return real_finish(record, outcome, now=now)

    monkeypatch.setattr(runner, "finish", finish_later)

    with override_settings(
        MODEL_CONFIG_PATH=SNAPSHOT,
        RUNWARE_MODEL_L1=GEMMA,
        RUNWARE_MODEL_L2=GEMMA,
    ):
        out, code = the_l2_probe_printed(
            "--offline", "--trip", str(trip.id), "--fixtures", str(directory)
        )

    document = json.loads(out)
    assert document["ran_here"] is True
    assert document["job"]["status"] == "stale"  # the job's own state
    assert document["grouping"]["status"] == "accepted"  # applied under this job's calls
    assert document["grouping"]["accepted_in_this_run"] is False
    assert code == 1


def test_the_l2_probe_says_the_stages_the_process_knows(caps, tmp_path, monkeypatch):
    """(G3) A typo of the stage is refused before anything runs, with the
    labels the process knows -- it used to be refused by the guard only at
    the first call, which paused the job."""
    no_network(monkeypatch)  # a transport made here fails the test
    caps.DEV_STAGE_BUDGETS_PATH = stage_file(
        tmp_path / "l2.json", stages={"PR-08": "0.10", "PR-09": "0.10"}
    )
    caps.LLM_MODE = "offline"
    with pytest.raises(CommandError, match="none of the stages the process knows"):
        the_l2_probe_printed(
            "--offline",
            "--stage",
            "PR-9",
            "--trip",
            "00000000-0000-0000-0000-000000000000",
        )


@pytest.mark.django_db(transaction=True)
def test_the_offline_rehearsal_needs_no_stage_under_stage_caps(
    caps, tmp_path, world, trip, private_media, monkeypatch
):
    """(L4 of the gate round) The stage check is only for a stage the run
    names: ``--offline`` with no ``--stage`` runs all the same when the
    process carries stage caps (``--live`` names the stage; a rehearsal is
    not a paid run and none is named). The gate used to refuse the run for
    the stage it never named -- as if a typo had."""
    no_network(monkeypatch)
    caps.DEV_STAGE_BUDGETS_PATH = stage_file(
        tmp_path / "l2.json", stages={"PR-08": "0.10", "PR-09": "0.10"}
    )
    caps.LLM_MODE = "offline"
    a_l2_rehearsal_corpus(world, trip, monkeypatch, 3)

    with override_settings(
        MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L1=GEMMA, RUNWARE_MODEL_L2=GEMMA
    ):
        out, code = the_l2_probe_printed("--offline", "--trip", str(trip.id))

    assert code is None
    document = json.loads(out)
    assert document["grouping"]["accepted_in_this_run"] is True


@pytest.mark.django_db(transaction=True)
def test_the_offline_rehearsal_of_the_l2_gate_builds_no_paid_client(
    caps, tmp_path, world, trip, private_media, monkeypatch
):
    """(G4) The rehearsal builds no paid client, even in a live-mode process:
    the completer the gate runs is the fixture one, whatever the mode, and no
    RunwareTransport is ever made -- nothing is paid under a flag the
    docstring calls "at no cost"."""
    no_network(monkeypatch)

    def no_transport(*args, **kwargs):
        raise AssertionError("offline: the live transport was made")

    monkeypatch.setattr(transport, "RunwareTransport", no_transport)
    caps.LLM_MODE = "live"
    caps.RUNWARE_API_KEY = STAND_IN
    caps.PROJECT_BUDGET_USD = D("5.00")
    caps.DEV_STAGE_BUDGETS_PATH = None
    a_l2_rehearsal_corpus(world, trip, monkeypatch, 3)

    with override_settings(
        MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L1=GEMMA, RUNWARE_MODEL_L2=GEMMA
    ):
        out, code = the_l2_probe_printed("--offline", "--trip", str(trip.id))

    assert code is None
    document = json.loads(out)
    assert document["live"] is False
    assert document["grouping"]["status"] == "accepted"
    [call] = document["calls"]
    assert (call["attempt"], call["status"], call["error_category"]) == (1, "succeeded", None)
    assert ModelCall.objects.count() == 1
