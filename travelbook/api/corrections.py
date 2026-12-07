"""Owner/CSRF-scoped editorial source edits, using the existing API boundary."""

from django.http import JsonResponse

from travelbook.api.http import ApiView, json_object
from travelbook.core.errors import invalid
from travelbook.editorial import corrections, snapshot, supplement


class CorrectionsView(ApiView):
    def get(self, request, trip_id):
        return JsonResponse(snapshot.review(request.user, trip_id, ref=request.GET.get("ref")))

    def post(self, request, trip_id):
        data = json_object(request)
        if "interpret_answer_ref" in data:
            if set(data) != {"expected_revision", "interpret_answer_ref"}:
                raise invalid("Unexpected or missing interpretation fields.")
            return JsonResponse(
                supplement.enqueue(
                    request.user,
                    trip_id,
                    revision=data["expected_revision"],
                    ref=data["interpret_answer_ref"],
                    key=request.headers.get("Idempotency-Key"),
                ),
                status=202,
            )
        if "text" in data:
            required = {"expected_revision", "text"}
            if not required <= set(data) or not set(data) <= required | {
                "scope_ref",
                "corrects_claim_ref",
            }:
                raise invalid("Unexpected or missing text correction fields.")
            result = corrections.submit_text(
                request.user,
                trip_id,
                revision=data["expected_revision"],
                key=request.headers.get("Idempotency-Key"),
                text=data["text"],
                corrects_claim_ref=data.get("corrects_claim_ref", ""),
                scope_ref=data.get("scope_ref", ""),
            )
            # 202 only for an actually scheduled job. The supplemental
            # original is saved, but its projected L4 path is still pending.
            return JsonResponse(result, status=202 if "job_id" in result else 201)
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
