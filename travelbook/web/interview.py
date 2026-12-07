"""One real interview interaction at a time; ordinary HTML forms, no SPA."""

import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from travelbook.core.errors import ApiError, invalid
from travelbook.interview import presentation, session
from travelbook.trips import services

LABELS = {
    "en": {
        "title": "Your memories",
        "back": "Back to trip",
        "signout": "Sign out",
        "topic": "Theme",
        "stage": "Step",
        "of": "of",
        "completed": "Themes completed",
        "remaining": "Planned prompts remaining",
        "continue": "Continue",
        "skip": "Skip this question",
        "stop": "Finish for now",
        "resume": "Resume interview",
        "stopped": "Your interview is paused",
        "finished": "You have reached the end of the current plan",
        "adaptation_pending": "Preparing the next memory questions. Refresh to check progress.",
        "refresh": "Refresh",
        "preserved": "Your answers and selected photos are saved.",
        "story": "Something else you remember?",
        "story_help": "Optional. Tell it in your own words, even without a photograph.",
        "story_label": "Your story",
        "story_link": "Link this story to the current theme",
        "correction": "Correct an earlier fact (optional)",
        "no_correction": "New story, not a correction",
        "story_copy": "Your unsaved text (copy it before leaving)",
        "story_save": "Save story",
        "story_pending": "Stories saved, awaiting interpretation",
        "story_interpreted": "Stories interpreted",
        "memory_review": "Extracted memories (draft)",
        "event_photos": "Event photos",
        "context_photos": "Context photos",
        "story_failed": "Interpretation could not be completed; original saved",
        "story_paused": "Interpretation paused",
        "story_limit": "Story submissions remaining",
        "no_story": "The story submission limit is reached.",
        "context": "These photos are context only, not pictures of the event.",
        "error": "The action could not be completed. Check the current question and try again.",
        "story_saved": "Your original story was saved.",
        "choose": "Choose one photograph.",
        "multi": "Choose all that apply, or skip.",
        "single": "Choose one, or skip.",
    },
    "ru": {
        "title": "Твои воспоминания",
        "back": "К путешествию",
        "signout": "Выйти",
        "topic": "Тема",
        "stage": "Шаг",
        "of": "из",
        "completed": "Тем завершено",
        "remaining": "Осталось запланированных вопросов",
        "continue": "Продолжить",
        "skip": "Пропустить вопрос",
        "stop": "Закончить пока",
        "resume": "Возобновить интервью",
        "stopped": "Интервью приостановлено",
        "finished": "Текущий план интервью завершён",
        "adaptation_pending": "Готовим следующие вопросы о воспоминании. Обнови страницу.",
        "refresh": "Обновить",
        "preserved": "Твои ответы и выбранные фотографии сохранены.",
        "story": "Вспомнилось что-то ещё?",
        "story_help": "Необязательно. Расскажи своими словами, даже если нет фотографии.",
        "story_label": "Твой рассказ",
        "story_link": "Связать рассказ с текущей темой",
        "correction": "Исправить ранее сообщённый факт (необязательно)",
        "no_correction": "Новый рассказ, не исправление",
        "story_copy": "Несохранённый текст (скопируй перед уходом)",
        "story_save": "Сохранить рассказ",
        "story_pending": "Рассказов сохранено, ожидают обработки",
        "story_interpreted": "Рассказов обработано",
        "memory_review": "Извлечённые воспоминания (черновик)",
        "event_photos": "Фото события",
        "context_photos": "Контекстные фото",
        "story_failed": "Не удалось обработать, оригинал сохранён",
        "story_paused": "Обработка приостановлена",
        "story_limit": "Осталось рассказов",
        "no_story": "Достигнут лимит рассказов.",
        "context": "Эти снимки передают контекст, но не изображают само событие.",
        "error": "Не удалось выполнить действие. Проверь текущий вопрос и попробуй снова.",
        "story_saved": "Оригинал рассказа сохранён.",
        "choose": "Выбери одну фотографию.",
        "multi": "Можно выбрать несколько вариантов или пропустить вопрос.",
        "single": "Выбери один вариант или пропусти вопрос.",
    },
}


def _submit(request, trip_id):
    form = request.POST
    try:
        revision = int(form.get("expected_revision", ""))
    except ValueError:
        raise invalid("Provide expected_revision.") from None
    common = {"revision": revision, "key": form.get("key")}
    action = form.get("action")
    if action == "answer":
        status = form.get("status", "answered")
        session.answer(
            request.user,
            trip_id,
            **common,
            interaction_id=form.get("interaction_id"),
            question_version=form.get("question_version"),
            status=status,
            option_ids=form.getlist("option_ids") if status == "answered" else [],
            asset_id=form.get("asset_id", "") if status == "answered" else "",
            text=form.get("text", "") if status == "answered" else "",
        )
    elif action == "story":
        session.story(
            request.user,
            trip_id,
            **common,
            text=form.get("text"),
            scope_ref=form.get("scope_ref", ""),
            corrects_claim_ref=form.get("corrects_claim_ref", ""),
        )
    elif action == "stop":
        session.stop(request.user, trip_id, **common)
    elif action == "resume":
        session.resume(request.user, trip_id, **common)
    else:
        raise invalid("Unknown interview action.")
    return action


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def interview(request, trip_id):
    try:
        trip = services.get_trip(request.user, trip_id)
    except ApiError as error:
        raise Http404() from error
    labels = LABELS.get(trip.language, LABELS["en"])
    error_message = ""
    status = 200
    retained_story = ""
    retained_scope = ""
    retained_adaptive = ""
    retained_adaptive_id = ""
    story_key = uuid.uuid4().hex
    if request.method == "POST":
        try:
            action = _submit(request, trip_id)
        except ApiError as error:
            if error.status in (401, 403, 404):
                raise Http404() from error
            error_message = labels["error"]
            status = error.status
            if request.POST.get("action") == "story":
                retained_story = request.POST.get("text", "")
                retained_scope = request.POST.get("scope_ref", "")
            elif request.POST.get("action") == "answer":
                retained_adaptive = request.POST.get("text", "")
                retained_adaptive_id = request.POST.get("interaction_id", "")
                # A declined write has no committed receipt; let the user edit and retry.
        else:
            if action == "story":
                messages.success(request, labels["story_saved"])
            return redirect("interview", trip_id=trip_id)
    try:
        state = presentation.current(request.user, trip_id)
    except ApiError as error:
        if error.status in (401, 403, 404):
            raise Http404() from error
        return render(
            request,
            "web/interview.html",
            {
                "trip": trip,
                "labels": labels,
                "error_message": labels["error"],
                "story_text": retained_story,
                "adaptive_copy": retained_adaptive,
            },
            status=error.status,
        )
    question = state["interaction"]
    same_adaptive = bool(
        question
        and question["kind"] == "adaptive_text"
        and question["interaction_id"] == retained_adaptive_id
    )
    scope = question["scope_ref"] if question else ""
    if not scope.startswith(("topic:", "memory:")):
        scope = ""
    return render(
        request,
        "web/interview.html",
        {
            "trip": trip,
            "labels": labels,
            "state": state,
            "question": question,
            "error_message": error_message,
            "story_text": retained_story,
            "adaptive_text": retained_adaptive if same_adaptive else "",
            "adaptive_copy": "" if same_adaptive else retained_adaptive,
            "story_scope": scope,
            "story_link_checked": bool(scope and retained_scope == scope),
            "story_key": story_key,
            "action_key": uuid.uuid4().hex,
        },
        status=status,
    )
