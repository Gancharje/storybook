"""Lift a freeze -- by a person: ``python manage.py budget_unfreeze --reason
"<why>"``.

Spending is frozen when a call cost more than was reserved for it. This is
the only way it is unfrozen: the reason is required, and a decision keeps who
ran the command, when and why. The money does not move.
"""

from django.core.management.base import BaseCommand, CommandError

from travelbook.core.errors import ApiError
from travelbook.gateway import budget


class Command(BaseCommand):
    help = "Lift the freeze of the ledger. Needs --reason; writes who ran it and why."

    def add_arguments(self, parser):
        parser.add_argument("--reason", required=True, help="why, in a few words")

    def handle(self, *args, **options):
        try:
            reason = budget.reason_text(options["reason"], required=True)
        except ApiError as error:
            raise CommandError(error.message) from None
        try:
            decision = budget.unfreeze(reason=reason, actor=budget.who())
        except LookupError as error:
            raise CommandError(str(error)) from None
        ledger = budget.current()
        self.stdout.write(
            f"unfrozen (decision {decision.id} by {decision.actor} at {decision.created_at}): "
            f"spent {budget.text(ledger.spent_usd)}, "
            f"reserved {budget.text(ledger.reserved_usd)}, "
            f"unknown {budget.text(ledger.unknown_usd)}"
        )
