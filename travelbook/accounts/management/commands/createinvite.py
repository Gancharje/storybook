"""Issue an invitation and print its code once. The code is never stored."""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from travelbook.accounts import services


class Command(BaseCommand):
    help = "Create an invitation to an account and print its code once."

    def add_arguments(self, parser):
        parser.add_argument(
            "--days",
            type=int,
            default=None,
            help="Days until the invitation expires (default: INVITE_VALID_DAYS).",
        )

    def handle(self, *args, **options):
        try:
            code = services.issue_invite(days=options["days"])
        except ValueError as error:
            raise CommandError(str(error)) from None
        if settings.SIGNUP_MODE != "invite":
            self.stderr.write("Note: sign-up is open in this profile; the code is not needed here.")
        # The only copy of the code: whoever runs this command hands it to one person.
        self.stdout.write(code)
