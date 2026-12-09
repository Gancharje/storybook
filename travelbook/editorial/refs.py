"""Resolvers for the kinds this module owns: ``unit``.

A resolver answers for one trip: the record, the revision it was made in and
whether it is still in force. A unit is in force while no later plan
supersedes its plan and while the trip is in the revision of that plan: a
correction that moves the trip on invalidates what L5 made (spec/01).
"""

from django.core.exceptions import ValidationError
from django.db.models import Exists, F, OuterRef

from travelbook.core import refs
from travelbook.core.refs import Ref, Target
from travelbook.editorial.models import EditorialPlan, NarrativeUnit

# A plan that supersedes the plan of the unit being read.
_LATER = EditorialPlan.objects.filter(supersedes=OuterRef("plan"))


def unit(trip_id, ref_id: str) -> Target | None:
    try:
        row = NarrativeUnit.objects.annotate(
            made_in=F("plan__revision__number"),
            current=F("plan__trip__current_revision"),
            superseded=Exists(_LATER),
        ).get(pk=ref_id, plan__trip_id=trip_id, plan__trip__active=True)
    except (ValidationError, ValueError, TypeError):
        # Not the id of a record: a local ID the plan declared.
        return None
    except NarrativeUnit.DoesNotExist:
        return None
    return Target(row, row.made_in, not row.superseded and row.made_in == row.current)


def unit_ref(unit: NarrativeUnit) -> Ref:
    """The canonical reference of a unit."""
    return Ref("unit", str(unit.id))


def register_resolvers() -> None:
    """Tell the shared registry who answers for ``unit``. Called once, when
    the application starts."""
    refs.register("unit", unit)
