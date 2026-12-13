"""Owner-only, read-only catalog reachability."""

from django.http import JsonResponse

from travelbook.api.http import ApiView
from travelbook.catalog import reachability
from travelbook.trips import services


class ReachabilityView(ApiView):
    def get(self, request, trip_id, *args, **kwargs):
        trip = services.get_trip(request.user, trip_id)
        return JsonResponse(reachability.report(trip))
