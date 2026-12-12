"""Canonical unit references belong to one current, accepted plan."""

from django.core.exceptions import ValidationError

from travelbook.core.errors import ApiError
from travelbook.core.refs import Target
from travelbook.editorial import plans
from travelbook.editorial.models import EditorialUnit


def unit(trip_id, ref_id):
    try:
        row = EditorialUnit.objects.select_related("plan__trip").get(
            pk=ref_id, plan__trip_id=trip_id
        )
    except (EditorialUnit.DoesNotExist, ValidationError, ValueError, TypeError):
        return None
    try:
        current = plans.current(row.plan.trip)
    except ApiError:
        current = None
    return Target(row, row.plan.revision, current is not None and current.pk == row.plan_id)
