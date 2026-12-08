"""``/api/v1/trips/{id}/generate`` and ``/api/v1/trips/{id}/manuscript/approve``
— the two changes a person makes to the manuscript of a trip.

The views parse and answer. Ownership is the trip service's
(``travelbook.trips.services``); what a generate and an approval do is the
editorial service's: nothing here looks at a model, and nothing here decides
whether a text is ready. The key of a request is the ``Idempotency-Key``
header and the revision the caller saw may come as the ``Expected-Revision``
header, as the photo endpoints read them (PR-04).

``generate`` answers 202 with the job that was started (spec/02). ``approve``
is the human gate: it records the decision of the owner, and no review of the
model is ever read as it.
"""

from django.http import JsonResponse

from travelbook.api.http import ApiView, json_object
from travelbook.editorial import services
from travelbook.trips import services as trips

ACCEPTED = 202


class GenerateView(ApiView):
    """``POST``: start the flow of L5 for the revision in force. The body may
    say ``close_interview`` (true or false)."""

    def post(self, request, trip_id, *args, **kwargs):
        data = json_object(request)
        trip = trips.get_trip(request.user, trip_id)
        answer = services.generate(
            trip,
            close_interview=data.get("close_interview", False),
            idempotency_key=request.headers.get("Idempotency-Key"),
            expected_revision=request.headers.get("Expected-Revision"),
        )
        return JsonResponse(answer, status=ACCEPTED)


class ApproveView(ApiView):
    """``POST``: the caller approves the text that is ready, in the revision in
    force. The body is not read: there is nothing to approve but the text."""

    def post(self, request, trip_id, *args, **kwargs):
        trip = trips.get_trip(request.user, trip_id)
        answer = services.approve(
            trip,
            user=request.user,
            idempotency_key=request.headers.get("Idempotency-Key"),
            expected_revision=request.headers.get("Expected-Revision"),
        )
        return JsonResponse(answer)
