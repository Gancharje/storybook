"""Run the reconciler once: ``python manage.py reconcile_jobs``.

What it does is ``travelbook.jobs.reconcile`` — the same pass the periodic
task makes every minute. The exit status is 0 when the pass was made, 1 when
the database could not be reached.
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError

from travelbook.jobs import reconcile


class Command(BaseCommand):
    help = "Requeue jobs that lost their worker or their message; end those out of attempts."

    def handle(self, *args, **options):
        try:
            counts = reconcile.reconcile()
        except DatabaseError as error:
            # The kind of failure alone: a message of the driver may hold an address.
            raise CommandError(
                f"The reconciler could not read the jobs ({type(error).__name__})."
            ) from None
        self.stdout.write(
            "reconciled: " + ", ".join(f"{number} {name}" for name, number in counts.items())
        )
