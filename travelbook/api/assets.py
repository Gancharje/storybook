"""Authenticated multipart intake and cursor-paginated asset metadata."""

from django.http import JsonResponse

from travelbook.api.http import ApiView, json_object
from travelbook.core.errors import invalid
from travelbook.knowledge import visual
from travelbook.trips import assets, services


def integer(value, field):
    if type(value) is int:
        return value
    if isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= 10:
        return int(value)
    raise invalid(f"{field} must be an integer.")


class AssetsView(ApiView):
    def get(self, request, trip_id, *args, **kwargs):
        page = assets.list_assets(
            request.user,
            trip_id,
            after=request.GET.get("after"),
            limit=integer(request.GET.get("limit", "50"), "limit"),
        )
        trip = services.get_trip(request.user, trip_id)
        visual.attach_status(page["assets"], visual.status(trip))
        return JsonResponse(page)

    def post(self, request, trip_id, *args, **kwargs):
        if request.content_type != "multipart/form-data":
            raise invalid("Send multipart/form-data.")
        result = assets.upload_batch(
            request.user,
            trip_id,
            request.FILES.getlist("files"),
            key=request.headers.get("Idempotency-Key"),
            revision=integer(request.POST.get("expected_revision"), "expected_revision"),
        )
        return JsonResponse(result)


class AssetView(ApiView):
    def delete(self, request, trip_id, asset_id, *args, **kwargs):
        data = json_object(request)
        return JsonResponse(
            assets.remove_asset(
                request.user,
                trip_id,
                asset_id,
                revision=integer(data.get("expected_revision"), "expected_revision"),
                key=request.headers.get("Idempotency-Key"),
            )
        )
