"""Accept the standing result of a call -- by a person:
``python manage.py budget_accept <model_call_id> --reason "<why>"``.

A logical call whose earlier attempt was accepted already is not paid again:
the gateway refuses the second payment and the job pauses until a person
decides. This command is that decision: the key is set free, so that asking
the call again pays for it. No money moves, and a decision keeps who ran the
command, when and why. Nothing else frees a key.
"""

import uuid

from django.core.management.base import BaseCommand, CommandError

from travelbook.core.errors import ApiError
from travelbook.gateway import budget
from travelbook.gateway.models import BudgetDecision, Decision, ModelCall, Status


class Command(BaseCommand):
    help = (
        "Accept the standing result of a call and free its key: asking the call "
        "again pays for it. Needs --reason; writes who ran it and why."
    )

    def add_arguments(self, parser):
        parser.add_argument("model_call_id", help="the accepted call budget_reconcile names")
        parser.add_argument("--reason", required=True, help="why, in a few words")

    def handle(self, *args, **options):
        try:
            call_id = uuid.UUID(str(options["model_call_id"]))
        except ValueError:
            raise CommandError("model_call_id is not the id of a model call.") from None
        try:
            reason = budget.reason_text(options["reason"], required=True)
        except ApiError as error:
            raise CommandError(error.message) from None
        call = ModelCall.objects.filter(pk=call_id).first()
        if call is None:
            raise CommandError("No model call has this id: its row may be gone with its trip.")
        if call.status != Status.SUCCEEDED:
            # (ruling V3 of the second review) Accepting frees the key of a
            # standing result: only a call that succeeded has one.
            raise CommandError(
                "Only a call that succeeded has a standing result to accept: "
                f"this one is {call.status}."
            )
        decision = BudgetDecision.objects.create(
            command=Decision.ACCEPTED,
            model_call_id=call.id,
            reason=reason,
            actor=budget.who(),
        )
        self.stdout.write(
            f"accepted {call.id}: the key is free and asking the call again pays for it "
            f"(decision {decision.id} by {decision.actor} at {decision.created_at})"
        )
