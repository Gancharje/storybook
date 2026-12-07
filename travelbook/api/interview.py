"""Authenticated, CSRF protected interview endpoints; domain owns mutations."""

from django.http import JsonResponse

from travelbook.api.http import ApiView, json_object
from travelbook.core.errors import invalid
from travelbook.interview import presentation, session


def _data(request, required, optional=()):
    data = json_object(request)
    if not set(required) <= set(data) or not set(data) <= set(required) | set(optional):
        raise invalid("Unexpected or missing interview fields.")
    return data


class InterviewView(ApiView):
    # HEAD must not mark an unseen question displayed.
    http_method_names = ("get", "options")

    def get(self, request, trip_id):
        return JsonResponse(presentation.current(request.user, trip_id))


class AnswerView(ApiView):
    def post(self, request, trip_id):
        data = _data(
            request,
            ("expected_revision", "interaction_id", "question_version"),
            ("status", "option_ids", "asset_id", "text"),
        )
        return JsonResponse(
            session.answer(
                request.user,
                trip_id,
                revision=data.pop("expected_revision"),
                key=request.headers.get("Idempotency-Key"),
                **data,
            )
        )


class StoryView(ApiView):
    def post(self, request, trip_id):
        data = _data(request, ("expected_revision", "text"), ("scope_ref", "corrects_claim_ref"))
        return JsonResponse(
            session.story(
                request.user,
                trip_id,
                revision=data.pop("expected_revision"),
                key=request.headers.get("Idempotency-Key"),
                **data,
            ),
            status=201,
        )


class StopView(ApiView):
    def post(self, request, trip_id):
        data = _data(request, ("expected_revision",))
        return JsonResponse(
            session.stop(
                request.user,
                trip_id,
                revision=data["expected_revision"],
                key=request.headers.get("Idempotency-Key"),
            )
        )


class ResumeView(ApiView):
    def post(self, request, trip_id):
        data = _data(request, ("expected_revision",))
        return JsonResponse(
            session.resume(
                request.user,
                trip_id,
                revision=data["expected_revision"],
                key=request.headers.get("Idempotency-Key"),
            )
        )
