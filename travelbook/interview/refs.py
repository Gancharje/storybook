"""Owner and revision scoped resolver for persisted planned funnels."""

from django.core.exceptions import ValidationError

from travelbook.core import refs
from travelbook.core.refs import Target
from travelbook.interview.models import Funnel


def funnel(trip_id, ref_id):
    try:
        row = Funnel.objects.select_related("plan__revision", "plan__trip").get(
            pk=ref_id, plan__trip_id=trip_id
        )
    except (ValidationError, ValueError, TypeError, Funnel.DoesNotExist):
        return None
    revision = row.plan.revision.number
    active = row.plan.trip.active and row.plan.trip.current_revision == revision
    return Target(row, revision, active)


def register_resolvers():
    refs.register("funnel", funnel)
