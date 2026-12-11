"""The one editorial command endpoint (correct, exclude or protect)."""

from travelbook.api.http import ApiView, json_object
from travelbook.api.trips import answered
from travelbook.editorial import corrections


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
