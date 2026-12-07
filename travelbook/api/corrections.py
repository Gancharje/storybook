"""Owner/CSRF-scoped editorial source edits, using the existing API boundary."""

from django.http import JsonResponse

from travelbook.api.http import ApiView, json_object
from travelbook.core.errors import invalid
from travelbook.editorial import corrections, snapshot


class CorrectionsView(ApiView):
    def get(self, request, trip_id):
        return JsonResponse(snapshot.review(request.user, trip_id, ref=request.GET.get("ref")))

    def post(self, request, trip_id):
        data = json_object(request)
        if "text" in data:
            required = {"expected_revision", "text", "corrects_claim_ref"}
            if not required <= set(data) or not set(data) <= required | {"scope_ref"}:
                raise invalid("Unexpected or missing text correction fields.")
            return JsonResponse(
                corrections.submit_text(
                    request.user,
                    trip_id,
                    revision=data["expected_revision"],
                    key=request.headers.get("Idempotency-Key"),
                    text=data["text"],
                    corrects_claim_ref=data["corrects_claim_ref"],
                    scope_ref=data.get("scope_ref", ""),
                ),
                status=202,
            )
        allowed = {
            "expected_revision",
            "exclude",
            "protect",
            "preview_hash",
            "correction_answer_ref",
        }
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
                correction_answer_ref=data.get("correction_answer_ref", ""),
            )
        )
