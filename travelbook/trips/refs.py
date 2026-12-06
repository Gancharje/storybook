"""Resolve only the assets of the requested trip, with active/revision status."""

from django.core.exceptions import ValidationError

from travelbook.core import refs
from travelbook.core.refs import Target
from travelbook.trips.models import Asset


def asset(trip_id, ref_id: str) -> Target | None:
    try:
        row = Asset.objects.get(pk=ref_id, trip_id=trip_id, trip__active=True)
    except (Asset.DoesNotExist, ValidationError, ValueError, TypeError):
        return None
    return Target(row, row.revision, row.active)


def register_resolvers() -> None:
    refs.register("asset", asset)
