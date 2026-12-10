"""``/api/v1/trips/{id}/analysis/l1`` — how far the analysis of L1 is for a trip.

The view answers. Who may read a trip is decided by the trips services, and
what is counted by ``travelbook.knowledge``: nothing here looks at a model.
Read-only: any other method is 405.
"""

from django.http import JsonResponse

from travelbook.api.http import ApiView
from travelbook.knowledge import analysis
from travelbook.trips import services


class L1ProgressView(ApiView):
    """``GET``: of every active photo of the trip, whether its analysis is
    accepted, failed -- with why -- or still pending. The barrier passes when
    every photo is accepted (spec/01)."""

    def get(self, request, trip_id, *args, **kwargs):
        trip = services.get_trip(request.user, trip_id)
        try:
            versions = analysis.versions_in_force()
        except ValueError:
            # No model is configured: a 503 that says so, not a 500 that
            # hides it.
            raise analysis.NotConfigured() from None
        return JsonResponse(
            {
                "trip_id": str(trip.id),
                "revision": trip.current_revision,
                "prompt_version": versions.prompt_version,
                **analysis.progress(trip, versions),
            }
        )
