"""``/api/v1/trips`` — list and create; ``/api/v1/trips/{id}`` — read;
``/api/v1/trips/{id}/assets`` — list and add photos;
``/api/v1/trips/{id}/assets/{asset_id}`` — remove one.

The views parse and answer. Ownership, validation and the transaction are the
service's (``travelbook.trips.services``): nothing here looks at a model.
"""

from django.http import JsonResponse

from travelbook.api.http import ApiView, json_object
from travelbook.core.errors import invalid
from travelbook.trips import services

NOT_MULTIPART_MESSAGE = "Send the photos as multipart/form-data."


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
    """``GET``: one trip of the caller. ``DELETE``: delete it — tombstone,
    cancel of its jobs, cleanup of its files (PR-30, spec/02). The key of the
    request is the ``Idempotency-Key`` header, as for every change of a trip."""

    def get(self, request, trip_id, *args, **kwargs):
        return JsonResponse(services.trip_detail(services.get_trip(request.user, trip_id)))

    def delete(self, request, trip_id, *args, **kwargs):
        answer = services.delete_trip(
            request.user,
            trip_id,
            idempotency_key=request.headers.get("Idempotency-Key"),
        )
        return answered(answer)


# --- Photos (PR-04) ---


def uploads_of(request) -> list:
    """Every file of a multipart body, whatever its field was named — nothing
    the client sent is left out on a technicality. The files of one field keep
    their order."""
    return [uploaded for field in request.FILES for uploaded in request.FILES.getlist(field)]


def is_multipart(request) -> bool:
    return request.content_type.partition(";")[0].strip().lower() == "multipart/form-data"


def answered(answer: services.Answer) -> JsonResponse:
    """The answer of a request that changed a trip — kept by the service for
    the day it is sent again, and then marked as that."""
    headers = {}
    if answer.replayed:
        headers["Idempotency-Key-Replayed"] = "true"
    return JsonResponse(answer.body, status=answer.status, headers=headers)


class AssetsView(ApiView):
    """``GET``: a page of the photos of the caller's trip, oldest first, as
    metadata and thumbnails (never the original: spec/02). ``POST``: add
    photos — a multipart body, its files in the field ``files``, up to ten;
    each file is answered on its own.

    The key of the request is the ``Idempotency-Key`` header and is required;
    the revision the caller saw may be sent as the field ``expected_revision``
    of the body and is then compared under the lock (409, nothing written).
    """

    def get(self, request, trip_id, *args, **kwargs):
        return JsonResponse(
            services.assets_page(
                request.user,
                trip_id,
                limit=request.GET.get("limit"),
                cursor=request.GET.get("cursor"),
            )
        )

    def post(self, request, trip_id, *args, **kwargs):
        if not is_multipart(request):
            raise invalid(NOT_MULTIPART_MESSAGE)
        answer = services.add_assets(
            request.user,
            trip_id,
            uploads_of(request),
            idempotency_key=request.headers.get("Idempotency-Key"),
            expected_revision=request.POST.get("expected_revision"),
        )
        return answered(answer)


class AssetView(ApiView):
    """``DELETE``: remove one photo of the caller's trip. The key of the
    request is the ``Idempotency-Key`` header; the revision the caller saw may
    be sent as the ``Expected-Revision`` header."""

    def delete(self, request, trip_id, asset_id, *args, **kwargs):
        answer = services.remove_asset(
            request.user,
            trip_id,
            asset_id,
            idempotency_key=request.headers.get("Idempotency-Key"),
            expected_revision=request.headers.get("Expected-Revision"),
        )
        return answered(answer)
