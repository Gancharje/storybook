"""``/api/v1/trips/{id}/corrections`` — one command of the person over a
record of the trip (spec/02): correct it, take it out of the book, protect it,
or withdraw such a protection.

The view parses and answers. Ownership comes first — the trip of another is
404 before anything of the command is read — and the transaction, the lock of
the trip, the replay of a command sent again and what the command took out of
force are the services' (``travelbook.trips.services``,
``travelbook.knowledge.corrections``). When the command took a pending
extraction stale, the route has the interview ask its boundary again
(``travelbook.interview.services.boundary_again``) — the session is the
interview's, and the extraction is asked inside the command's transaction.
"""

from travelbook.api.http import ApiView, json_object
from travelbook.api.trips import answered
from travelbook.interview import services as interview
from travelbook.knowledge import corrections
from travelbook.trips import services


class CorrectionsView(ApiView):
    """``POST``: one command, as JSON. The ``Idempotency-Key`` header is the
    key of the command and is required; the revision the caller saw may be sent
    as the ``Expected-Revision`` header and is then compared under the lock
    (409, nothing written). A command sent again under its key is answered
    with what it answered first; under the same key for another command, 409.
    The answer names what the command took out of force, and the jobs it took
    stale; with a pending extraction among them, the interview is asked for
    the extraction again (SN3, AC23)."""

    def post(self, request, trip_id, *args, **kwargs):
        data = json_object(request)
        key = services.idempotency_key(request.headers.get("Idempotency-Key"))
        action = data.get("action")
        target_ref = data.get("target_ref")
        text = data.get("text", "")
        expected = services.expected_revision(request.headers.get("Expected-Revision"))
        fingerprint = services.request_fingerprint("corrections", action, target_ref, text)

        def change(trip):
            receipt = corrections.create(
                trip,
                action=action,
                target_ref=target_ref,
                text=text,
                idempotency_key=key,
                request_hash=fingerprint,
                expected_revision=expected,
            )
            return services.Answer(201, interview.boundary_again(trip, receipt))

        return answered(services.answer_request(request.user, trip_id, key, fingerprint, change))
