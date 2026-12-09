"""List what a person may reconcile: ``python manage.py budget_reconcile``.

The frozen state, and the calls whose money the ledger still holds: those of
unknown fate or cost (in ``unknown_usd``) and those reserved and never
settled (in ``reserved_usd``: in flight, or abandoned by a worker). A
prepared row is classified by the rule of PR-06 (ruling d): younger than the
timeout of the transport it is still with its worker, and nothing ends it
yet; past the timeout one that was never started can be ended as unchanged
(nothing was sent, the known cost of 0), and one that was sent ended unknown,
at the provider's figure or as unchanged. Each line says where it stands and
how to end it. Nothing is ended here: ``budget_resolve`` and
``budget_unfreeze`` are the commands that write, each with who ran them, when
and why.

Identifiers and numbers only: no prompt, no answer, no image, no key.
"""

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from travelbook.gateway import budget
from travelbook.gateway.models import Status


def _classify(call) -> str:
    """Where a held call stands, in the words of PR-06's own rule (ruling d):
    what a person may conclude about it, and what ends it."""
    if call.status == Status.PREPARED:
        moment = call.started_at or call.created_at
        if moment + timedelta(seconds=budget.TRANSPORT_TIMEOUT_SECONDS) > timezone.now():
            return "prepared, still with its worker: nothing ends it before the timeout passes"
        if call.started_at is None:
            return (
                "prepared, never started (past the timeout): nothing was sent -- "
                "resolve it as unchanged"
            )
        return (
            "prepared, sent and never answered (past the timeout): resolve it at the "
            "provider's figure, or as unchanged"
        )
    return "ended unknown: resolve it at the provider's figure, or as unchanged"


def as_text() -> str:
    ledger = budget.current()
    calls = budget.unended()
    lines = [
        f"ledger: spent {budget.text(ledger.spent_usd)}  "
        f"reserved {budget.text(ledger.reserved_usd)}  "
        f"unknown {budget.text(ledger.unknown_usd)}"
    ]
    if ledger.frozen:
        lines.append(
            f"frozen: {ledger.frozen_reason} at {ledger.frozen_at} "
            f"(model call {ledger.frozen_model_call_id}). "
            'Lift it with: python manage.py budget_unfreeze --reason "<why>"'
        )
    else:
        lines.append("frozen: no")
    lines.append(f"calls whose money is held: {len(calls)}")
    for call in calls:
        settled_at_no_cost = call.settled_at is not None and call.actual_cost_usd is None
        held_in = "unknown_usd" if settled_at_no_cost else "reserved_usd"
        category = f" {call.error_category}" if call.error_category else ""
        # (ruling V4 of the second review) The line says what the LEDGER
        # holds for the call: the reservation, the estimate with its margin
        # (ruling M6) -- so the listing adds up to the ledger's own figures.
        lines.append(
            f"  {call.id}  {call.operation}  {call.model}  attempt {call.attempt}  "
            f"{call.status}{category}  "
            f"held {budget.reserved_amount(call.estimated_cost_usd):.8f} in {held_in}  "
            f"started {call.started_at or '-'}  stage {call.stage or '-'}"
        )
        lines.append(f"    {_classify(call)}")
    # (ruling V1 of the second review) What is held for a row its trip took:
    # the difference between the ledger and the lines above.
    reserved, unknown = budget.held_for_no_row()
    if reserved > 0 or unknown > 0:
        lines.append(
            f"held for no row: {budget.text(reserved + unknown)}  "
            f"(reserved {budget.text(reserved)}, unknown {budget.text(unknown)}) "
            "-- the rows their trips took with them"
        )
        lines.append(
            'Release it with: python manage.py budget_resolve --uncharged --reason "<why>"'
        )
    lines.append(
        "End one with: python manage.py budget_resolve <model_call_id> "
        '--actual-usd <amount> | --uncharged --reason "<why>"'
    )
    return "\n".join(lines)


class Command(BaseCommand):
    help = "List the calls of unknown fate or cost and the frozen state; change nothing."

    def handle(self, *args, **options):
        self.stdout.write(as_text())
