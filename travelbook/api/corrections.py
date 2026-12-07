"""Owner/CSRF-scoped editorial source edits, using the existing API boundary."""

from django.http import JsonResponse

from travelbook.api.http import ApiView, json_object
from travelbook.core.errors import invalid
from travelbook.editorial import corrections


class CorrectionsView(ApiView):
    def post(self, request, trip_id):
        data = json_object(request)
        allowed = {"expected_revision", "exclude", "protect", "preview_hash"}
        if "expected_revision" not in data or not set(data) <= allowed:
            raise invalid("Unexpected or missing correction fields.")
        return JsonResponse(
            corrections.edit(
                request.user,
                trip_id,
                revision=data["expected_revision"],
                exclude=data.get("exclude", []),
                protect=data.get("protect", []),
                preview_hash=data.get("preview_hash"),
                key=request.headers.get("Idempotency-Key"),
            )
        )
