"""``/api/v1/trips/{id}/interview`` — what is shown now; and its four commands.

The views parse and answer. The session decides (``travelbook.interview.services``):
which question is current, what it offers, what is stale, what is stopped. The
trip is the caller's own or the answer is 404 (``trips.services.get_trip``),
and nothing here looks at a model. What the session adds to its answers stays
with the session: an endpoint hands out the contract's members alone
(``travelbook.interview.shape``), and a thumbnail only where it is a path of
this site — the same test the page applies.

The body of a command holds the members of the service's signature, under
their own names; the ``Idempotency-Key`` header of a mutation is the service's
``idempotency_key``, under the project's rule for a key
(``travelbook.trips.rules``). The answer is the service's dict as it is; a
command sent again under its key answers the first result again, marked as a
replay (``Idempotency-Key-Replayed``, as the trips API marks one). An answer
and a story are kept under the ID they are answered with, so they are 201; a
stop and a resume change a state and are 200. ``stop`` and ``resume`` take no
idempotency key in the contract: one that comes again finds the interview
stopped, or running, and changes nothing.
"""

from django.http import JsonResponse

from travelbook.api.http import ApiView, json_object
from travelbook.core.errors import invalid
from travelbook.interview import services, shape
from travelbook.trips import services as trips
from travelbook.trips.rules import IDEMPOTENCY_KEY_MAX_LENGTH

KEY_HEADER = "Idempotency-Key"
REPLAYED_HEADER = "Idempotency-Key-Replayed"
# A key is an opaque name of a command: printable, no spaces, and as short as
# the project's rule for one — the same bound the trips API applies.
KEY_MAX_LENGTH = IDEMPOTENCY_KEY_MAX_LENGTH
KEY_MESSAGE = f"Send one Idempotency-Key header: 1 to {KEY_MAX_LENGTH} characters, no spaces."


def kept(result: dict) -> JsonResponse:
    """201 for what the session kept: the result as it is — the marker of a
    replay comes out of it, into the header that names one."""
    headers = {}
    if result.pop("replayed", None):
        headers[REPLAYED_HEADER] = "true"
    return JsonResponse(result, status=201, headers=headers)


def idempotency_key(request) -> str:
    """The key of a mutation, read from its header; 400 when it cannot be one."""
    key = request.headers.get(KEY_HEADER, "")
    if not 1 <= len(key) <= KEY_MAX_LENGTH or not all(33 <= ord(char) < 127 for char in key):
        raise invalid(KEY_MESSAGE, {KEY_HEADER: [KEY_MESSAGE]})
    return key


def shown(current: dict | None) -> dict | None:
    """The interaction as the contract has it: the contract's members alone,
    and a thumbnail only when it is a path of this site. What fails the test
    is dropped, and the photo keeps its reference and its alt text."""
    if current is None:
        return None
    shown = shape.only(current, shape.INTERACTION)
    photos = []
    for photo in shown.get("photos") or []:
        allowed = {name: value for name, value in photo.items() if name in shape.PHOTO}
        if not shape.site_path(allowed.get("thumb_url")):
            allowed.pop("thumb_url", None)
        photos.append(allowed)
    shown["photos"] = photos
    return shown


class InterviewView(ApiView):
    """``GET``: the interaction shown now — or ``null``, with the state that says
    why none is. A retrieval is idempotent: nothing is answered twice."""

    def get(self, request, trip_id, *args, **kwargs):
        trip = trips.get_trip(request.user, trip_id)
        return JsonResponse(
            {
                "interaction": shown(services.interaction(trip)),
                "state": shape.only(services.state(trip), shape.STATE),
            }
        )


class AnswerView(ApiView):
    """``POST``: one answer — options chosen, a photo chosen, a free text or a
    skip status — for exactly the interaction and version it was shown as."""

    def post(self, request, trip_id, *args, **kwargs):
        trip = trips.get_trip(request.user, trip_id)
        data = json_object(request)
        result = services.answer(
            trip,
            interaction_id=data.get("interaction_id"),
            question_version=data.get("question_version"),
            option_ids=data.get("option_ids", ()),
            asset_id=data.get("asset_id"),
            text=data.get("text"),
            status=data.get("status"),
            idempotency_key=idempotency_key(request),
            expected_revision=data.get("expected_revision"),
        )
        if isinstance(result.get("next"), dict):
            # The screen that follows: the contract's members alone, as the
            # read of this endpoint gives it — a replay's "next" included.
            result["next"] = shown(result["next"])
        # Created: kept, and known by its ID from now on.
        return kept(result)


class StoryView(ApiView):
    """``POST``: a voluntary story, kept as written before anything else."""

    def post(self, request, trip_id, *args, **kwargs):
        trip = trips.get_trip(request.user, trip_id)
        data = json_object(request)
        return kept(
            services.story(
                trip,
                text=data.get("text"),
                topic_ref=data.get("topic_ref"),
                memory_ref=data.get("memory_ref"),
                idempotency_key=idempotency_key(request),
                expected_revision=data.get("expected_revision"),
            )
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
