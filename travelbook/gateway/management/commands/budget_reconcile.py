"""List what a person may reconcile: ``python manage.py budget_reconcile``.

The frozen state, and the calls whose money the ledger still holds: those of
unknown fate or cost (in ``unknown_usd``) and those reserved and never
settled (in ``reserved_usd``: in flight, or abandoned by a worker). Each line
says how to end it. Nothing is ended here: ``budget_resolve`` and
``budget_unfreeze`` are the commands that write, each with who ran them, when
and why.

Identifiers and numbers only: no prompt, no answer, no image, no key.
"""

from django.core.management.base import BaseCommand

from travelbook.gateway import budget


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
        lines.append(
            f"  {call.id}  {call.operation}  {call.model}  attempt {call.attempt}  "
            f"{call.status}{category}  held {call.estimated_cost_usd:.8f} in {held_in}  "
            f"started {call.started_at or '-'}  stage {call.stage or '-'}"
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
