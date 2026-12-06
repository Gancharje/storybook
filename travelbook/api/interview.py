"""``/api/v1/trips/{id}/interview`` — what is shown now; and its four commands.

The views parse and answer. The session decides (``travelbook.interview.services``):
which question is current, what it offers, what is stale, what is stopped. The
trip is the caller's own or the answer is 404 (``trips.services.get_trip``),
and nothing here looks at a model.

The body of a command holds the members of the service's signature, under
their own names; the ``Idempotency-Key`` header of a mutation is the service's
``idempotency_key``. The answer is the service's dict as it is. An answer and
a story are kept under the ID they are answered with, so they are 201; a stop
and a resume change a state and are 200. ``stop`` and ``resume`` take no
idempotency key in the contract: one that comes again finds the interview
stopped, or running, and changes nothing.
"""

from django.http import JsonResponse

from travelbook.api.http import ApiView, json_object
from travelbook.core.errors import invalid
from travelbook.interview import services
from travelbook.trips import services as trips

KEY_HEADER = "Idempotency-Key"
# A key is an opaque name of a command: printable, no spaces, and short enough to index.
KEY_MAX_LENGTH = 200
KEY_MESSAGE = "Send one Idempotency-Key header: 1 to 200 characters, no spaces."


def idempotency_key(request) -> str:
    """The key of a mutation, read from its header; 400 when it cannot be one."""
    key = request.headers.get(KEY_HEADER, "")
    if not 1 <= len(key) <= KEY_MAX_LENGTH or not all(33 <= ord(char) < 127 for char in key):
        raise invalid(KEY_MESSAGE, {KEY_HEADER: [KEY_MESSAGE]})
    return key


class InterviewView(ApiView):
    """``GET``: the interaction shown now — or ``null``, with the state that says
    why none is. A retrieval is idempotent: nothing is answered twice."""

    def get(self, request, trip_id, *args, **kwargs):
        trip = trips.get_trip(request.user, trip_id)
        current = services.interaction(trip)
        return JsonResponse({"interaction": current, "state": services.state(trip)})


class AnswerView(ApiView):
    """``POST``: one answer — options chosen, a photo chosen, a free text or a
    skip status — for exactly the interaction and version it was shown as."""

    def post(self, request, trip_id, *args, **kwargs):
        trip = trips.get_trip(request.user, trip_id)
        data = json_object(request)
        # Created: kept, and known by its ID from now on.
        return JsonResponse(
            services.answer(
                trip,
                interaction_id=data.get("interaction_id"),
                question_version=data.get("question_version"),
                option_ids=data.get("option_ids", ()),
                asset_id=data.get("asset_id"),
                text=data.get("text"),
                status=data.get("status"),
                idempotency_key=idempotency_key(request),
                expected_revision=data.get("expected_revision"),
            ),
            status=201,
        )


class StoryView(ApiView):
    """``POST``: a voluntary story, kept as written before anything else."""

    def post(self, request, trip_id, *args, **kwargs):
        trip = trips.get_trip(request.user, trip_id)
        data = json_object(request)
        return JsonResponse(
            services.story(
                trip,
                text=data.get("text"),
                topic_ref=data.get("topic_ref"),
                memory_ref=data.get("memory_ref"),
                idempotency_key=idempotency_key(request),
                expected_revision=data.get("expected_revision"),
            ),
            status=201,
        )


class StopView(ApiView):
    """``POST``: stop the interview; everything accepted so far is kept."""

    def post(self, request, trip_id, *args, **kwargs):
        trip = trips.get_trip(request.user, trip_id)
        data = json_object(request)
        return JsonResponse(services.stop(trip, expected_revision=data.get("expected_revision")))


class ResumeView(ApiView):
    """``POST``: resume an interview that was stopped, explicitly."""

    def post(self, request, trip_id, *args, **kwargs):
        trip = trips.get_trip(request.user, trip_id)
        data = json_object(request)
        return JsonResponse(services.resume(trip, expected_revision=data.get("expected_revision")))
