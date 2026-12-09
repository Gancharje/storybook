"""End a call whose fate or cost is unknown -- by a person:
``python manage.py budget_resolve <model_call_id> --actual-usd <amount>`` or
``python manage.py budget_resolve <model_call_id> --uncharged --reason "<why>"``.

``--actual-usd`` is the figure of the provider for that request. ``--uncharged``
is the documented decision that nothing was charged. Either way the reason is
required (ruling L7): what a person did stands with why it was done. The
estimate the ledger held stops being held and the figure becomes spent; an
actual above the reservation freezes spending, as after any call. The call's
row is written with the figure, and a decision keeps who ran the command, when
and why. Nothing is released without this command.
"""

import uuid

from django.core.management.base import BaseCommand, CommandError

from travelbook.core.errors import ApiError
from travelbook.gateway import budget


class Command(BaseCommand):
    help = (
        "End a call of unknown fate or cost at the figure of the provider, "
        "or as unchanged. Writes who ran it and why."
    )

    def add_arguments(self, parser):
        parser.add_argument("model_call_id", help="the id budget_reconcile lists")
        parser.add_argument("--actual-usd", dest="actual_usd", help="the provider's figure")
        parser.add_argument(
            "--uncharged",
            action="store_true",
            help="the decision that nothing was charged",
        )
        parser.add_argument("--reason", required=True, help="why, in a few words")

    def handle(self, *args, **options):
        given = (options["actual_usd"] is not None) + bool(options["uncharged"])
        if given != 1:
            raise CommandError("Give exactly one of --actual-usd <amount> or --uncharged.")
        try:
            call_id = uuid.UUID(str(options["model_call_id"]))
        except ValueError:
            raise CommandError("model_call_id is not the id of a model call.") from None
        try:
            actual = None if options["uncharged"] else budget.money(options["actual_usd"])
            # (ruling L7) The reason is required for every manual move: what
            # a person did stands with why it was done.
            reason = budget.reason_text(options["reason"], required=True)
        except ApiError as error:
            raise CommandError(error.message) from None
        try:
            decision, ledger = budget.resolve(
                call_id, actual_usd=actual, reason=reason, actor=budget.who()
            )
        except LookupError as error:
            raise CommandError(str(error)) from None

        how = "as unchanged" if actual is None else f"at {budget.text(decision.amount_usd)}"
        self.stdout.write(
            f"resolved {call_id} {how}: unknown {budget.text(ledger.unknown_usd)}, "
            f"spent {budget.text(ledger.spent_usd)}, reserved {budget.text(ledger.reserved_usd)}; "
            f"decision {decision.id} by {decision.actor} at {decision.created_at}"
        )
        if ledger.frozen:
            self.stdout.write(
                "spending is frozen: the figure is above what was reserved. Lift it with "
                'python manage.py budget_unfreeze --reason "<why>"'
            )
