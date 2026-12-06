"""``/api/v1/trips`` — list and create; ``/api/v1/trips/{id}`` — read.

The views parse and answer. Ownership, validation and the transaction are the
service's (``travelbook.trips.services``): nothing here looks at a model.
"""

from django.http import JsonResponse

from travelbook.api.http import ApiView, json_object
from travelbook.jobs import services as jobs
from travelbook.trips import services


class TripsView(ApiView):
    """``GET``: the caller's trips. ``POST``: create one (spec/02)."""

    def get(self, request, *args, **kwargs):
        trips = [services.trip_payload(trip) for trip in services.trips_of(request.user)]
        return JsonResponse({"trips": trips})

    def post(self, request, *args, **kwargs):
        data = json_object(request)
        trip = services.create_trip(
            request.user,
            language=data.get("language"),
            name=data.get("name", ""),
            consent=data.get("consent"),
        )
        # Created: the answer names where the trip is read from now on.
        return JsonResponse(
            services.trip_payload(trip),
            status=201,
            headers={"Location": f"/api/v1/trips/{trip.id}"},
        )


class TripView(ApiView):
    """``GET``: one trip of the caller."""

    def get(self, request, trip_id, *args, **kwargs):
        trip = services.get_trip(request.user, trip_id)
        return JsonResponse({**services.trip_payload(trip), "progress": jobs.progress(trip)})


class RetryView(ApiView):
    """Queue an eligible failed job; never restart the whole trip."""

    def post(self, request, trip_id, *args, **kwargs):
        trip = services.get_trip(request.user, trip_id)
        data = json_object(request)
        return JsonResponse(
            jobs.retry_request(
                trip,
                data.get("job_id"),
                revision=data.get("expected_revision"),
                key=request.headers.get("Idempotency-Key"),
            ),
            status=202,
        )
