"""``/api/v1/trips/{id}/topics`` — the topics of a trip as L2 grouped them.

The view answers. Who may read a trip is decided by the trips services, and
what is in force is read by ``travelbook.knowledge``: nothing here looks at a
model. Read-only: any other method is 405.
"""

from django.http import JsonResponse

from travelbook.api.http import ApiView
from travelbook.knowledge import grouping
from travelbook.trips import services


class TopicsView(ApiView):
    """``GET``: the topics in force with their members, whether they still
    cover the photos the trip has now, the relations between the topics, and
    why the last attempt failed when it did (spec/02)."""

    def get(self, request, trip_id, *args, **kwargs):
        trip = services.get_trip(request.user, trip_id)
        return JsonResponse(grouping.overview(trip, grouping.versions_in_force()))
