"""``/api/v1/trips`` — list and create; ``/api/v1/trips/{id}`` — read.

The views parse and answer. Ownership, validation and the transaction are the
service's (``travelbook.trips.services``): nothing here looks at a model.
"""

from django.http import JsonResponse

from travelbook.api.http import ApiView, json_object
from travelbook.core.errors import invalid
from travelbook.jobs import services as jobs
from travelbook.knowledge import grouping, thematic, visual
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
        analysis = visual.status(trip)
        return JsonResponse(
            {
                **services.trip_payload(trip),
                "progress": jobs.progress(trip),
                "analysis": analysis,
                "grouping": grouping.status(trip),
                "allowed_actions": {
                    "analyze": analysis["total"] > 0 and trip.phase in {"draft", "ingesting"},
                    "retry": bool(jobs.progress(trip)["retryable_jobs"]),
                },
            }
        )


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


class AnalyzeView(ApiView):
    """Seal the active snapshot; all operations are queued after commit."""

    def post(self, request, trip_id, *args, **kwargs):
        data = json_object(request)
        if set(data) != {"expected_revision"}:
            raise invalid("Provide only expected_revision.")
        return JsonResponse(
            visual.start(
                request.user,
                trip_id,
                revision=data["expected_revision"],
                key=request.headers.get("Idempotency-Key"),
            ),
            status=202,
        )


class TopicsView(ApiView):
    def get(self, request, trip_id, *args, **kwargs):
        trip = services.get_trip(request.user, trip_id)
        return JsonResponse(thematic.public_topics(trip))
