"""``/api/v1/trips/{id}/manuscript`` — read.

The view answers. Ownership is the trip service's (``travelbook.trips.services``)
and what the manuscript of a trip is, is the editorial service's: nothing
here looks at a model. The manuscript is the text in force, in the order of
the units of the plan in force; a trip without a plan has none, and that is
an answer too (200), not an error.
"""

from django.http import JsonResponse

from travelbook.api.http import ApiView
from travelbook.editorial import manuscript
from travelbook.trips import services


class ManuscriptView(ApiView):
    """``GET``: the manuscript in force of one trip of the caller."""

    def get(self, request, trip_id, *args, **kwargs):
        trip = services.get_trip(request.user, trip_id)
        return JsonResponse(manuscript.manuscript_payload(trip))
