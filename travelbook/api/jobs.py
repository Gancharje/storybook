"""``/api/v1/trips/{id}/jobs`` — the jobs of the revision in force;
``/api/v1/trips/{id}/retry`` — make one failed job run again;
``/api/v1/trips/{id}/jobs/{job_id}/cancel`` — stop one job (PR-05).

The views parse and answer. Ownership, the record of the request, the
transaction and the change are the services': ``travelbook.trips.services``
for the trip and for a request that must not be made twice,
``travelbook.jobs.services`` for the job.

The two changes take the ``Idempotency-Key`` header, as every change of a
trip does (spec/02): sent again with the same key and the same content, the
first answer is returned and nothing is done twice.
"""

from django.http import JsonResponse

from travelbook.api.http import ApiView, json_object
from travelbook.api.trips import answered
from travelbook.core.errors import invalid
from travelbook.jobs import services as jobs
from travelbook.trips import services as trips

JOB_ID_MESSAGE = "Name the job to run again in job_id."


class JobsView(ApiView):
    """``GET``: the jobs of the revision in force of the caller's trip, each
    with its status, and where the trip is (``jobs.services.progress``)."""

    def get(self, request, trip_id, *args, **kwargs):
        trip = trips.get_trip(request.user, trip_id)
        return JsonResponse(
            {
                "trip_id": str(trip.id),
                "revision": trip.current_revision,
                "jobs": jobs.jobs_of(trip),
                "progress": jobs.progress(trip),
            }
        )


def _changed(request, trip_id, name: str, job_id, change) -> JsonResponse:
    """Answer a request that changes one job of the caller's trip: the key of
    the request is the ``Idempotency-Key`` header and is required."""
    key = trips.idempotency_key(request.headers.get("Idempotency-Key"))
    fingerprint = trips.request_fingerprint(name, str(trip_id), str(job_id))

    def once(trip) -> trips.Answer:
        return trips.Answer(202, {"trip_id": str(trip.id), "job": jobs.job_payload(change(trip))})

    return answered(trips.answer_request(request.user, trip_id, key, fingerprint, once))


class RetryView(ApiView):
    """``POST``: make one failed job of the caller's trip run again — the one
    named in ``job_id`` of the JSON body, and no other. 202 with the job."""

    def post(self, request, trip_id, *args, **kwargs):
        data = json_object(request)
        job_id = data.get("job_id")
        if not isinstance(job_id, str) or not job_id.strip():
            raise invalid(JOB_ID_MESSAGE, {"job_id": [JOB_ID_MESSAGE]})
        job_id = job_id.strip()
        return _changed(request, trip_id, "retry", job_id, lambda trip: jobs.retry(trip, job_id))


class CancelView(ApiView):
    """``POST``: stop one job of the caller's trip. 202 with the job."""

    def post(self, request, trip_id, job_id, *args, **kwargs):
        return _changed(request, trip_id, "cancel", job_id, lambda trip: jobs.cancel(trip, job_id))
