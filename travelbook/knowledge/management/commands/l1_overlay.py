"""Draw the boxes of the accepted analyses of L1 over their photos.

``manage.py l1_overlay TRIP_ID [--asset REF]... [--model MODEL_ID]``

For every active photo of the trip that has an accepted analysis under the
versions in force -- or only for the photos named -- the overlay is written to
the private storage of the trip as a derivative. Each line of the output names
a photo and the key of its picture, then what the numbers on it stand for.
The picture is reached like any private file of the trip: through its owner,
never by a path; none is printed here.

A photo whose proxy cannot be read is named with the class of what went wrong,
never with the message of the error, and the command ends with an error when
one photo is missing its overlay.
"""

from django.core.management.base import BaseCommand, CommandError

from travelbook.core.errors import ApiError
from travelbook.core.storage import InvalidKey
from travelbook.knowledge import analysis, l1, overlay

INDENT = "    "


class Command(BaseCommand):
    help = (
        "Draw the boxes of the accepted analyses of L1 over their photos (bbox QA overlay), "
        "into the private storage of the trip."
    )

    def add_arguments(self, parser):
        parser.add_argument("trip_id", help="The trip whose analyses are drawn.")
        parser.add_argument(
            "--asset",
            action="append",
            default=[],
            metavar="REF",
            help="Only this photo (asset:<id>, or its id); may be given more than once.",
        )
        parser.add_argument(
            "--model",
            default=None,
            metavar="MODEL_ID",
            help="The model id the analyses were made under (default: RUNWARE_MODEL_L1).",
        )

    def handle(self, *args, **options):
        trip = analysis.trip_of(options["trip_id"])
        if trip is None:
            raise CommandError("No analysis was found for a trip with this id.")
        try:
            versions = l1.Versions.current(options["model"])
            in_force = analysis.accepted_in_force(trip, versions)
        except ValueError as error:
            raise CommandError(str(error)) from None
        wanted = self._wanted(options["asset"], in_force)

        missing = 0
        for asset_ref in wanted:
            kept = in_force[asset_ref]
            try:
                key = overlay.make(trip, kept)
            except (ApiError, InvalidKey, OSError, ValueError) as error:
                missing += 1
                # The class of what went wrong, never its message: that may hold a path.
                self.stderr.write(f"{asset_ref}: no overlay ({type(error).__name__})")
                continue
            self.stdout.write(f"{asset_ref} {key}")
            for line in overlay.legend(overlay.boxes_of(kept)):
                self.stdout.write(INDENT + line)
        if missing:
            raise CommandError(f"{missing} of {len(wanted)} photos have no overlay.")

    @staticmethod
    def _wanted(named: list[str], in_force: dict) -> list[str]:
        """The photos to draw: those named, each with an accepted analysis, in
        the order they were named; every active photo that has one when none is
        named."""
        if not named:
            return list(in_force)
        found = []
        for given in named:
            try:
                asset_ref = analysis.asset_ref_of({"id": given})
            except ValueError:
                raise CommandError(f"{given!r} is not the reference of a photo.") from None
            if asset_ref not in in_force:
                raise CommandError(f"{asset_ref} has no accepted analysis in this trip.")
            if asset_ref not in found:
                found.append(asset_ref)
        return found
