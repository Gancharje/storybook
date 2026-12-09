"""Show the ledger and what the calls did: ``python manage.py budget_report
[--json]``.

The totals of the ledger (the authority: never recomputed), what each cap
still allows, and per operation and model the logical calls, the paid
attempts, the accepted outputs, the failures by category, the unknown
outcomes, the latency, the tokens that were reported and the estimated versus
the actual cost. Aggregates and identifiers only: no prompt, no answer, no
image, no key, no name of a trip.

The command still prints everything when spending is frozen or the ledger
stands at its cap -- and then exits with 2, so that a deployment can alert on
the one condition a person must act on (where the alert watches it is PR-36's
to decide).
"""

import json
import sys
from decimal import Decimal
from typing import Any

from django.core.management.base import BaseCommand

from travelbook.gateway import budget


def as_text(report: dict[str, Any]) -> str:
    """The report as lines a person reads in a terminal."""
    ledger = report["ledger"]
    state = "yes" if ledger["frozen"] else "no"
    lines = [
        f"ledger: spent {ledger['spent_usd']}  reserved {ledger['reserved_usd']}  "
        f"unknown {ledger['unknown_usd']}  frozen {state}",
        f"calls:  logical {ledger['logical_calls']}  paid attempts {ledger['paid_attempts']}  "
        f"accepted {ledger['accepted_outputs']}",
        f"tokens: input {ledger['input_tokens']}  output {ledger['output_tokens']}  "
        f"reasoning {ledger['reasoning_tokens']}",
    ]
    if ledger["frozen_reason"]:
        lines.append(
            f"frozen: {ledger['frozen_reason']} at {ledger['frozen_at']} "
            f"(model call {ledger['frozen_model_call_id']})"
        )
    for stage, amounts in sorted(ledger["stages"].items()):
        lines.append(
            f"stage {stage}: spent {amounts['spent_usd']}  "
            f"reserved {amounts['reserved_usd']}  unknown {amounts['unknown_usd']}"
        )
    for cap in report["caps"] or []:
        lines.append(
            f"cap {cap['name']}: limit {cap['limit']}  used {cap['used']}  "
            f"remaining {cap['remaining']}"
        )
    # The four figures of cost keep their names apart (ruling M5):
    # ``estimated`` is the bound the calls were reserved with, ``computed``
    # the cost of what the provider counted at the prices of the snapshot,
    # ``provider`` what the provider itself stated -- kept beside, never in
    # the place of, the computed one -- and ``held`` the estimate of a call
    # whose fate or cost is unknown. An estimate is never shown as measured.
    lines.append(
        f"{'operation':<12} {'model':<24} {'logical':>7} {'paid':>5} {'accepted':>8} "
        f"{'unknown':>7} {'median ms':>9} {'slow':>7} {'in/out/reason':>16} "
        f"{'estimated':>12} {'computed':>12} {'provider':>12} {'held':>12}  failures"
    )
    if report["decisions"]:
        lines.append("decisions:")
        for decision in report["decisions"]:
            amount = "-" if decision["amount_usd"] is None else decision["amount_usd"]
            lines.append(
                f"  {decision['created_at'][:19]}  {decision['command']}  {amount}  "
                f"model call {decision['model_call_id'] or '-'}  by {decision['actor']}: "
                f"{decision['reason']}"
            )
    for group in report["by_operation_and_model"]:
        tokens = group["tokens"]
        counted = f"{tokens['input']}/{tokens['output']}/{tokens['reasoning']}"
        latency = group["latency_ms"]
        cost = group["cost_usd"]
        failures = ", ".join(f"{name} {count}" for name, count in group["failures"].items())
        lines.append(
            f"{group['operation']:<12} {group['model']:<24} {group['logical_calls']:>7} "
            f"{group['paid_attempts']:>5} {group['accepted_outputs']:>8} "
            f"{group['unknown_outcomes']:>7} {latency['median']!s:>9} "
            f"{latency['slowest']!s:>7} {counted:>16} "
            f"{cost['estimated']:>12} {cost['actual']:>12} {cost['provider']:>12} "
            f"{cost['held_unknown']:>12}  "
            f"{failures or '-'}"
        )
    return "\n".join(lines)


class Command(BaseCommand):
    help = "The budget ledger: its totals, what each cap allows, and what the calls did."

    def add_arguments(self, parser):
        parser.add_argument("--json", action="store_true", help="print one JSON document")

    def handle(self, *args, **options):
        report = budget.report()
        if options["json"]:
            self.stdout.write(json.dumps(report, indent=2))
        else:
            self.stdout.write(as_text(report))
        # (the spend cap of the spec, 06:22 and 08:17) Everything was printed;
        # what a deployment alerts on is the exit: spending is frozen, or the
        # ledger has reached its cap -- the quota of the deployment, with no
        # room left in it.
        frozen = report["ledger"]["frozen"]
        at_cap = any(
            cap["name"] == budget.PROJECT
            and cap["limit"] is not None
            and Decimal(cap["remaining"]) == 0
            for cap in report["caps"] or []
        )
        if frozen or at_cap:
            sys.exit(2)
