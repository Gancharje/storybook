"""Owner-only generation commands and manuscript previews."""

from uuid import uuid4

from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from travelbook.core.errors import ApiError, invalid
from travelbook.editorial import generation, manuscripts
from travelbook.trips import services as trips


@login_required
@never_cache
@require_http_methods(["GET", "HEAD"])
def preview(request, trip_id, manuscript_id=None):
    try:
        context = manuscripts.preview(request.user, trip_id, manuscript_id)
    except ApiError as error:
        if error.status in (401, 403, 404):
            raise Http404() from None
        raise
    return render(request, "web/manuscript.html", context)


STATUS = {
    "en": {
        "not_started": "Not started",
        "plan": "Planning the story",
        "writing": "Writing the manuscript",
        "review": "Reviewing the manuscript against its sources",
        "rewrite": "Repairing the manuscript (one round)",
        "re_review": "Reviewing the replacement",
        "ready": "Manuscript ready for your review",
        "blocked": "Generation blocked",
        "boundary_retry": "Allocation paused — retry this boundary only",
        "stale": "The material changed. Generate from the current revision.",
        "paused": "Paused — check the reason before resuming",
        "failed": "This step failed",
        "canceled": "This step was canceled",
    },
    "ru": {
        "not_started": "Создание ещё не начато",
        "plan": "Составляем план рассказа",
        "writing": "Пишем рукопись",
        "review": "Сверяем рукопись с источниками",
        "rewrite": "Исправляем рукопись (один раунд)",
        "re_review": "Проверяем исправленную рукопись",
        "ready": "Рукопись готова к вашей проверке",
        "blocked": "Создание приостановлено из-за ошибок",
        "boundary_retry": "Пауза — повторите только переход между этапами",
        "stale": "Материалы изменились. Начните создание для текущей версии.",
        "paused": "Пауза — проверьте причину перед возобновлением",
        "failed": "На этом этапе возникла ошибка",
        "canceled": "Этап отменён",
    },
}


def _command(request, trip_id):
    form = request.POST
    try:
        revision = int(form.get("expected_revision", ""))
    except ValueError:
        raise invalid("Supply the expected revision.") from None
    data = {"expected_revision": revision}
    action = form.get("action")
    key = form.get("idempotency_key")
    if action == "generate":
        generation.start(
            request.user,
            trip_id,
            {
                **data,
                "generate": True,
                "consent": form.get("consent") == "yes",
                "close_interview": form.get("close_interview") == "yes",
            },
            idempotency_key=key,
        )
    elif action == "acknowledge":
        generation.acknowledge(
            request.user,
            trip_id,
            {
                **data,
                "manuscript_id": form.get("manuscript_id"),
                "review_id": form.get("review_id"),
                "acknowledge": form.get("acknowledge") == "yes",
            },
            idempotency_key=key,
        )
    elif action in ("retry", "resume", "cancel", "retry_boundary"):
        generation.job_command(
            request.user,
            trip_id,
            {**data, "action": action, "job_id": form.get("job_id")},
            idempotency_key=key,
        )
    else:
        raise invalid("Unknown generation command.")


@login_required
@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def generate(request, trip_id):
    error = None
    try:
        trip = trips.get_trip(request.user, trip_id)
        if request.method == "POST":
            _command(request, trip_id)
            return redirect("generate", trip_id=trip_id)
    except ApiError as refused:
        if refused.status in (401, 403, 404):
            raise Http404() from None
        error = refused
    status = generation.publication(request.user, trip_id)
    active = status["stage"] in generation.STAGES
    poll = active and status["state"] not in (
        "canceled",
        "paused",
        "stale",
        "blocked",
        "boundary_retry",
    )
    job = status["job"] or {}
    preview = status["preview"] or {}
    signature = "|".join(
        str(value or "")
        for value in (
            status["state"],
            job.get("status"),
            job.get("id"),
            preview.get("version"),
            preview.get("review_id"),
        )
    )
    return render(
        request,
        "web/generation.html",
        {
            "trip": trip,
            "publication": status,
            "status_label": STATUS[trip.language][status["state"]],
            "poll": poll,
            "signature": signature,
            "key": str(uuid4()),
            "error": error.message if error else "",
        },
        status=error.status if error else 200,
    )
