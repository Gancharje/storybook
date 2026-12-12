"""Owner-scoped editorial commands and read-only manuscript status."""

from django.http import JsonResponse

from travelbook.api.http import ApiView, json_object
from travelbook.api.trips import answered
from travelbook.editorial import corrections, generation
from travelbook.trips import services as trips


class CorrectionsView(ApiView):
    def post(self, request, trip_id, *args, **kwargs):
        return answered(
            corrections.apply(
                request.user,
                trip_id,
                json_object(request),
                idempotency_key=request.headers.get("Idempotency-Key"),
            )
        )


class GenerateView(ApiView):
    def post(self, request, trip_id, *args, **kwargs):
        trips.get_trip(request.user, trip_id)
        return answered(
            generation.start(
                request.user,
                trip_id,
                json_object(request),
                idempotency_key=request.headers.get("Idempotency-Key"),
            )
        )


class PublicationView(ApiView):
    def get(self, request, trip_id, *args, **kwargs):
        return JsonResponse(generation.publication(request.user, trip_id))


class AcknowledgementView(ApiView):
    def post(self, request, trip_id, *args, **kwargs):
        trips.get_trip(request.user, trip_id)
        return answered(
            generation.acknowledge(
                request.user,
                trip_id,
                json_object(request),
                idempotency_key=request.headers.get("Idempotency-Key"),
            )
        )
