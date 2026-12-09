"""``/api/v1/trips/{id}/manuscript`` — read.

The view answers. Ownership is the trip service's (``travelbook.trips.services``)
and what the manuscript of a trip is, is the editorial service's: nothing
here looks at a model. The manuscript is the text in force, in the order of
the units of the plan in force, with what stands around it since PR-18: the
last review and its issues, the rounds used, where the flow of jobs stands,
whether the text is ready, and the approval of the owner when they gave it.
A trip without a plan has no manuscript, and that is an answer too (200),
not an error.
"""

from django.http import JsonResponse

from travelbook.api.http import ApiView
from travelbook.editorial import services
from travelbook.trips import services as trips


class ManuscriptView(ApiView):
    """``GET``: the manuscript in force of one trip of the caller, with its state."""

    def get(self, request, trip_id, *args, **kwargs):
        trip = trips.get_trip(request.user, trip_id)
        return JsonResponse(services.manuscript_state(trip))
