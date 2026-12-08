"""``/api/v1/trips/{id}/generate`` and ``/api/v1/trips/{id}/manuscript/approve``
— the two changes a person makes to the manuscript of a trip.

The views parse and answer. Ownership is the trip service's
(``travelbook.trips.services``); what a generate and an approval do is the
editorial service's: nothing here looks at a model, and nothing here decides
whether a text is ready. The key of a request is the ``Idempotency-Key``
header and the revision the caller saw may come as the ``Expected-Revision``
header, as the photo endpoints read them (PR-04).

``generate`` answers 202 with the job that was started (spec/02). ``approve``
is the human gate: it records the decision of the owner, and no review of
the model is ever read as it. A text blocked on critical remarks of the model
alone is approved only when the body names the review in force
(``acknowledge_review``) and exactly its open critical remarks
(``acknowledge_issues``, the list of their ids).
"""

from django.http import JsonResponse

from travelbook.api.http import ApiView, json_object
from travelbook.editorial import services
from travelbook.trips import services as trips

ACCEPTED = 202


def _acknowledgements(request) -> dict:
    """What the body of an approve names, when it names anything. An approve
    may be asked with headers alone, and a body that is not the JSON object
    the API speaks -- an empty form of a browser, for one -- names nothing:
    the service then answers what it answers to a silence."""
    if request.content_type != "application/json":
        return {}
    return json_object(request)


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
    force; a blocked text is approved only with the acknowledgement named."""

    def post(self, request, trip_id, *args, **kwargs):
        data = _acknowledgements(request)
        trip = trips.get_trip(request.user, trip_id)
        answer = services.approve(
            trip,
            user=request.user,
            idempotency_key=request.headers.get("Idempotency-Key"),
            expected_revision=request.headers.get("Expected-Revision"),
            acknowledge_review=data.get("acknowledge_review"),
            acknowledge_issues=data.get("acknowledge_issues"),
        )
        return JsonResponse(answer)
