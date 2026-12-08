"""Resolvers for the kinds this module owns, and the canonical references of
its records.

A resolver answers for one trip: the record, the revision it was made in and
whether it is still in force. A photo (``asset``) is in force while it has not
been removed; a reference to a removed photo is ``inactive``, never ``dangling``
— what cited it can tell the two apart.
"""

from django.core.exceptions import ValidationError
from django.db.models import F

from travelbook.core import refs
from travelbook.core.refs import Ref, Target
from travelbook.trips.models import Asset


def asset(trip_id, ref_id: str) -> Target | None:
    try:
        row = Asset.objects.annotate(made_in=F("revision__number")).get(pk=ref_id, trip_id=trip_id)
    except (ValidationError, ValueError, TypeError):
        # Not the id of a record: a local ID the response did not declare.
        return None
    except Asset.DoesNotExist:
        return None
    return Target(row, row.made_in, row.active)


def asset_ref(photo: Asset) -> Ref:
    """The canonical reference of a photo."""
    return Ref("asset", str(photo.id))


def register_resolvers() -> None:
    """Tell the shared registry who answers for ``asset``. Called once, when the
    application starts."""
    refs.register("asset", asset)
