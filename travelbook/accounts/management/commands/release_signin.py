"""Release a name the sign-in throttle holds: the operator's way out."""

from django.core.management.base import BaseCommand

from travelbook.accounts import services


class Command(BaseCommand):
    help = (
        "Delete the refused sign-in attempts of one name, so that the name can "
        "sign in again before its window has passed. The name is given as it "
        "was attempted; case and spaces around it do not matter."
    )

    def add_arguments(self, parser):
        parser.add_argument("username", help="The name to release.")

    def handle(self, *args, **options):
        name = options["username"]
        released = services.release_sign_in(name)
        if released:
            self.stdout.write(
                f"{name}: {released} refused attempt(s) deleted; the name can sign in again."
            )
        else:
            self.stdout.write(f"{name}: the name was not held.")
