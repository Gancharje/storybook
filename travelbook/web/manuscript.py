"""The page of the manuscript of a trip: the text, where its flow stands, and
what the person decides.

The page asks the trip service for the trip: what the person may see is
decided there. A trip that is not theirs is a 404 page. What the manuscript
is and where its flow stands comes from the editorial service. The page is
plain on purpose and has no dependency; its look is a later pull request
(PR-29). The text is the output of a model: the template escapes it.

Three forms post to this page, each with the token of the session and each
calling the same service the API calls:

* Generate: explicit, with the choice to close the interview first and with
  a line of consent to the configured AI provider.
* Approve: offered when the text is ready, and -- on one explicit
  confirmation that the remarks were read -- when it stands blocked on the
  critical remarks of the model alone. It is the human gate; a block the
  check proved is not approved here at all.
* Try again: offered when a step failed and trying it again can change
  something. It goes through the retry of the job runner, never a restart.

What a person reads here is put into words first: no reference, no hash and
no status of a job is shown. The words are those of the language of the trip.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from django import forms
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from travelbook.core.errors import ApiError
from travelbook.editorial import services
from travelbook.trips import services as trips

NO_STORE = "private, no-store"
SEE_OTHER = 303

GENERATE = "generate"
APPROVE = "approve"
RETRY = "retry"
RESUME = "resume"
ACTIONS = (GENERATE, APPROVE, RETRY, RESUME)

# The words of the page, in the two languages of a trip.
TEXT: dict[str, dict[str, Any]] = {
    "en": {
        "lang": "en",
        "title": "Manuscript",
        "untitled": "Untitled trip",
        "revision": "revision {number}",
        "whole": "complete",
        "partial": "not complete",
        "motif": "Motif: {motif}",
        "parts_written": "{written} of {total} parts written",
        "text_version": "text version {number}",
        "kinds": {
            "opening": "Opening",
            "topic": "Theme",
            "episode": "Episode",
            "episode_group": "Group of episodes",
            "closing": "Closing",
        },
        "not_written": "Not written yet.",
        "no_plan": "This trip has no literary plan yet, so there is no text to show.",
        "status": {
            "empty": "The text has not been written yet.",
            "running": "The text is being made now.",
            "waiting": "The next step is waiting to run.",
            "paused": "The work stands still: a step is held for you.",
            "stopped": "The work was stopped before the text was finished.",
            "failed": "The work stopped, and the text is not finished.",
            "blocked_proven": (
                "A rule of the book is broken, and the check proved it on your "
                "originals: a quotation that is not your words stands in the text, "
                "or a story you asked to keep is missing. This text cannot be "
                "approved. Make a correction -- it becomes a new revision -- and "
                "write the text again."
            ),
            "blocked_unproven": (
                "The reviewer reports critical remarks that the program did not "
                "check against your originals. The text is blocked: you can "
                "approve it only after you have read the remarks and said so below."
            ),
            "ready": "The text is written. Read it: it is yours to judge.",
            "approved": "You approved this text on {date}.",
            "approved_before": (
                "You approved an earlier text of this revision on {date}. "
                "The text in force now is a later one."
            ),
        },
        "steps": {
            "l5_plan": "making the plan of the book",
            "l5_write": "writing the parts",
            "l5_review": "reading the written text against your answers",
        },
        "now": "Now: {step}.",
        "remains": "{count} steps remain.",
        "failed_step": "The step that failed: {step}.",
        "failed_said": {
            "interview_open": "The interview is not closed.",
        },
        "retry": "Try the failed step again",
        "resume": "Continue the held step",
        "confirm": (
            "I have read the {count} critical remarks of the model and confirm the text is right."
        ),
        "issues_title": "What the review found",
        "issues_intro": (
            "These are remarks for you to judge. The review of a model is "
            "never an approval: only you approve the text."
        ),
        "issue_whole": "the whole text",
        "issue_of": "part {number} ({kind})",
        "codes": {
            "unsupported_fact": "A fact, a feeling or a detail that is not in what you told",
            "invented_quote": "A quotation that is not your words",
            "scope_error": "A part goes beyond what it is about",
            "repetition": "The same thing is said more than once",
            "voice": "The voice of the telling",
            "contradiction": "Two places say different things",
            "visual_duplication": "A text only repeats what the photo shows",
            "generic_filler": "General words instead of your details",
            "missing_protected": "A story or a fact you asked to keep is missing",
        },
        "severities": {"critical": "critical", "major": "serious", "minor": "minor"},
        "proven": "Checked against your original words",
        "unproven": "The reviewer's remark: not checked by the program",
        "by_code": "Found by the check itself",
        "cured": "Carried by the text now: a repair has cured it.",
        "suggestion": "What to do: {suggestion}",
        "missing_hint": (
            "It is in no part of the text. The part that should carry it will "
            "be written again, or the book planned again."
        ),
        "nothing_found": "The review found nothing to change.",
        "generate_title": "Write the text",
        "generate_intro": (
            "The plan, the text and its review are made in the "
            "background. This page shows how far they are."
        ),
        "consent": (
            "I agree that the texts are written by the configured AI "
            "provider from the material of this trip."
        ),
        "close_interview": "Close the interview first, if it is still open",
        "consent_required": "Agree that the AI provider writes the text before you start.",
        "approve_title": "Approve the text",
        "approve_intro": "Only you approve the text. The remarks above are there for you to judge.",
        "approve": "Approve the text",
        "back": "Back to the trip",
        "unknown_action": "This page does not know that action.",
        "changed": (
            "The trip changed since you opened this page. Look at the "
            "text as it is now and decide again."
        ),
        "refused": {
            "interview_open": (
                "The interview is not closed, so the text is not "
                "written. Close the interview and try again."
            ),
            "not_ready": "The text is not ready to be approved yet.",
            "already_approved": "This text is approved already.",
            "nothing_to_retry": (
                "There is no failed step to try again: the work stands as it "
                "is, and this page offers what it offers."
            ),
            "nothing_to_resume": (
                "No step is held for you: the work stands as it is, and this "
                "page offers what it offers."
            ),
            "blocked": (
                "A rule of the book is broken, and the check proved it: this "
                "text cannot be approved. Make a correction (a new revision) "
                "and write the text again."
            ),
            "critical_unacknowledged": (
                "Confirm every critical remark of the reviewer, naming exactly "
                "the ones the page names, before you approve."
            ),
        },
        "said": "What was said: {message}",
    },
    "ru": {
        "lang": "ru",
        "title": "Рукопись",
        "untitled": "Путешествие без названия",
        "revision": "редакция {number}",
        "whole": "полностью",
        "partial": "не полностью",
        "motif": "Сквозной мотив: {motif}",
        "parts_written": "Написано частей: {written} из {total}",
        "text_version": "версия текста {number}",
        "kinds": {
            "opening": "Вступление",
            "topic": "Тема",
            "episode": "Эпизод",
            "episode_group": "Группа эпизодов",
            "closing": "Финал",
        },
        "not_written": "Ещё не написано.",
        "no_plan": "У этого путешествия ещё нет литературного плана, поэтому показывать нечего.",
        "status": {
            "empty": "Текст ещё не создавался.",
            "running": "Текст создаётся.",
            "waiting": "Следующий шаг ждёт своей очереди.",
            "paused": "Работа остановлена: шаг ждёт вашего решения.",
            "stopped": "Работа остановлена, текст не закончен.",
            "failed": "Работа остановилась, текст не закончен.",
            "blocked_proven": (
                "Правило книги нарушено, и проверка доказала это по вашим исходным "
                "словам: в тексте стоит цитата, которой вы не говорили, или пропала "
                "история, которую вы просили сохранить. Этот текст нельзя утвердить. "
                "Внесите исправление — появится новая редакция — и напишите текст заново."
            ),
            "blocked_unproven": (
                "Проверка сообщает о критичных замечаниях, которые программа не "
                "сверяла с вашими исходными словами. Текст заблокирован: утвердить "
                "его можно только после того, как вы прочтёте замечания и "
                "подтвердите это ниже."
            ),
            "ready": "Текст написан. Прочитайте его: судить о нём вам.",
            "approved": "Вы утвердили этот текст: {date}.",
            "approved_before": (
                "Вы утвердили более ранний текст этой редакции: {date}. Теперь в силе другой текст."
            ),
        },
        "steps": {
            "l5_plan": "составляется план книги",
            "l5_write": "пишутся части текста",
            "l5_review": "написанный текст сверяется с вашими ответами",
        },
        "now": "Сейчас: {step}.",
        "remains": "Осталось шагов: {count}.",
        "failed_step": "Шаг, на котором остановилось: {step}.",
        "failed_said": {
            "interview_open": "Интервью не закрыто.",
        },
        "retry": "Повторить неудавшийся шаг",
        "resume": "Продолжить остановленный шаг",
        "confirm": (
            "Я прочитал(а) критичные замечания редактора ({count}) и подтверждаю: текст верен."
        ),
        "issues_title": "Что нашла проверка",
        "issues_intro": (
            "Это замечания для вашей оценки. Проверка модели — никогда не "
            "утверждение: текст утверждаете только вы."
        ),
        "issue_whole": "весь текст",
        "issue_of": "часть {number} ({kind})",
        "codes": {
            "unsupported_fact": "Факт, чувство или подробность, которых нет в вашем рассказе",
            "invented_quote": "Цитата, которой вы не говорили",
            "scope_error": "Часть выходит за рамки своей темы",
            "repetition": "Одно и то же сказано несколько раз",
            "voice": "Голос повествования",
            "contradiction": "Два места говорят разное",
            "visual_duplication": "Текст лишь повторяет то, что видно на снимке",
            "generic_filler": "Общие слова вместо ваших подробностей",
            "missing_protected": "История или факт, которые вы просили сохранить, отсутствуют",
        },
        "severities": {"critical": "критично", "major": "серьёзно", "minor": "замечание"},
        "proven": "Проверено по вашим исходным словам",
        "unproven": "Замечание редактора: программой не проверено",
        "by_code": "Найдено самой проверкой",
        "cured": "Теперь оно в тексте: повторное написание это исправило.",
        "suggestion": "Что сделать: {suggestion}",
        "missing_hint": (
            "Этого нет ни в одной части текста. Часть, которая должна это нести, "
            "будет написана заново или план книги составится заново."
        ),
        "nothing_found": "Проверка не нашла, что менять.",
        "generate_title": "Написать текст",
        "generate_intro": (
            "План, текст и его проверка создаются в фоне. Эта страница показывает, как далеко дело."
        ),
        "consent": (
            "Я согласен(на), что тексты создаёт настроенный "
            "ИИ-провайдер из материалов этого путешествия."
        ),
        "close_interview": "Сначала закрыть интервью, если оно ещё открыто",
        "consent_required": "Без согласия на то, что текст пишет ИИ-провайдер, начать нельзя.",
        "approve_title": "Утвердить текст",
        "approve_intro": "Текст утверждаете только вы. Замечания выше даны для вашей оценки.",
        "approve": "Утвердить текст",
        "back": "Назад к путешествию",
        "unknown_action": "Этой странице неизвестно такое действие.",
        "changed": (
            "Путешествие изменилось с тех пор, как вы открыли эту страницу. "
            "Посмотрите на текст таким, как он теперь, и решите снова."
        ),
        "refused": {
            "interview_open": (
                "Интервью не закрыто, поэтому текст не создаётся. "
                "Закройте интервью и попробуйте снова."
            ),
            "not_ready": "Текст ещё не готов к утверждению.",
            "already_approved": "Этот текст уже утверждён.",
            "nothing_to_retry": (
                "Неудавшегося шага нет: работа такова, какова она, и страница "
                "предлагает то, что предлагает."
            ),
            "nothing_to_resume": (
                "Нет шага, который ждёт вашего решения: работа такова, какова "
                "она, и страница предлагает то, что предлагает."
            ),
            "blocked": (
                "Правило книги нарушено, и проверка это доказала: этот текст "
                "нельзя утвердить. Внесите исправление (появится новая "
                "редакция) и напишите текст заново."
            ),
            "critical_unacknowledged": (
                "Прежде чем утвердить текст, подтвердите каждое критичное "
                "замечание проверки, называя ровно те, что называет страница."
            ),
        },
        "said": "Что было сказано: {message}",
    },
}


class ManuscriptForm(forms.Form):
    """What the three forms of the page send. The service decides; the form
    only reads what the browser sent. The key of the request and the revision
    the person saw are hidden fields, so that a request sent twice is one.
    The acknowledgement of a blocked text comes from its own hidden fields,
    and the checkbox that says the remarks were read is what makes them
    count."""

    action = forms.ChoiceField(choices=tuple((action, action) for action in ACTIONS))
    key = forms.UUIDField()
    revision = forms.IntegerField(min_value=1)
    close_interview = forms.BooleanField(required=False)
    consent = forms.BooleanField(required=False)
    acknowledge_review = forms.UUIDField(required=False)
    acknowledge_issues = forms.CharField(required=False)
    confirm = forms.BooleanField(required=False)

    def __init__(self, *args, text=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.text = text or TEXT["en"]

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("action") == GENERATE and not cleaned.get("consent"):
            self.add_error("consent", self.text["consent_required"])
        # The places of the remarks, as the page itself wrote them: whole
        # numbers, nothing that only looks like one.
        raw = cleaned.get("acknowledge_issues") or ""
        ids = []
        for part in raw.split(","):
            part = part.strip()
            if part and re.fullmatch(r"[0-9]{1,9}", part):
                ids.append(int(part))
        cleaned["issue_ids"] = ids
        return cleaned


def _missing(error: ApiError) -> Exception:
    """The service's refusals that mean "not for you": one 404 for all of them."""
    return Http404() if error.status in (401, 403, 404) else error


def _words(error: ApiError, text: dict) -> str:
    """Why the service refused, in the words of the language of the trip. What
    has no words here is said as the service said it. A conflict carries its
    reason: nothing to retry, and nothing to resume, is not the trip having
    changed."""
    reason = (error.details or {}).get("reason")
    if reason in ("nothing_to_retry", "nothing_to_resume"):
        return text["refused"][reason]
    if error.code in text["refused"]:
        return text["refused"][error.code]
    return text["said"].format(message=error.message)


def _issues(state: dict, text: dict) -> list[dict]:
    """The issues of the last review as a person reads them: which part, what,
    how serious, and whether the program checked it or the reviewer said it."""
    units = {unit["unit_ref"]: unit for unit in state["units"]}
    rows = []
    for issue in (state.get("review") or {}).get("issues") or ():
        unit = units.get(issue.get("unit_ref") or "")
        where = (
            text["issue_whole"]
            if unit is None
            else text["issue_of"].format(
                number=unit["order"] + 1, kind=text["kinds"].get(unit["kind"], unit["kind"])
            )
        )
        by_code = issue.get("origin") == "code"
        rows.append(
            {
                "where": where,
                "what": text["codes"].get(issue["code"], issue["code"]),
                "severity": text["severities"].get(issue["severity"], issue["severity"]),
                # Checked by the program, found by the program, or only said by the reviewer.
                "checked": text["by_code"]
                if by_code
                else (text["proven"] if issue.get("proven") else text["unproven"]),
                "proven": bool(issue.get("proven")),
                "critical": issue.get("severity") == "critical",
                # What the check found, its own words included; the hint of
                # the round is for the missing source alone. What a repair
                # has cured stays on the page, labelled.
                "explanation": issue.get("explanation"),
                "suggestion": text["suggestion"].format(suggestion=issue.get("suggestion", "")),
                "hint": (
                    text["missing_hint"]
                    if by_code and issue["code"] == "missing_protected" and not issue.get("cured")
                    else None
                ),
                "cured": text["cured"] if issue.get("cured") else "",
            }
        )
    return rows


def narrate(state: dict, text: dict) -> dict:
    """The state of the manuscript as a person reads it."""
    status = state["status"]
    flow = state.get("flow") or {}
    step = flow.get("step")
    line = text["status"].get(status, text["status"]["waiting"])
    if status == "running" and step:
        step_words = text["steps"].get(step, step)
        remains = text["remains"].format(count=flow.get("pending", 0))
        line = f"{text['now'].format(step=step_words)} {remains}"
    approval = state.get("approval") or {}
    if status == "approved":
        line = line.format(date=approval.get("approved_at", ""))
    # An approval says nothing of a text that replaced the one it named.
    approved_before = ""
    if approval and not approval.get("current", True):
        approved_before = text["status"]["approved_before"].format(
            date=approval.get("approved_at", "")
        )
    failed = flow.get("failed") or {}
    said = ""
    failed_line = ""
    if failed:
        said = text["failed_said"].get(failed.get("error_code")) or text["said"].format(
            message=failed.get("error", "")
        )
        step_words = text["steps"].get(failed.get("operation"), "")
        failed_line = text["failed_step"].format(step=step_words) if step_words else ""
    # A step the runner holds for the person: the reason it kept is what the
    # page says of it, as the service said it.
    held = flow.get("paused") or {}
    if held and status == "paused":
        said = held.get("reason") or said
    written = sum(1 for unit in state["units"] if unit["written"])
    expected = sum(1 for unit in state["units"] if unit["text_specs"])
    approved = status == "approved"
    plan = state.get("plan") or {}
    # A text blocked on the remarks of the model alone can be approved on one
    # explicit confirmation: the person says they read the remarks the page
    # names, and the approval keeps what they named.
    blocked = state.get("blocked")
    remarks = (state.get("review") or {}).get("remarks") or []
    confirm_required = status == "blocked" and blocked is not None and not blocked["proven"]
    confirm_text = ""
    confirm_ids = ""
    if confirm_required:
        line = text["status"]["blocked_unproven"]
        confirm_text = text["confirm"].format(count=len(remarks))
        confirm_ids = ",".join(str(remark["id"]) for remark in remarks)
    elif status == "blocked" and blocked is not None:
        line = text["status"]["blocked_proven"]
    return {
        "line": line,
        "revision": f"{text['revision'].format(number=state['revision'])} · {
            text['whole'] if state['complete'] else text['partial']
        }",
        "motif": text["motif"].format(motif=plan["motif"]) if plan.get("motif") else "",
        "written": text["parts_written"].format(written=written, total=expected),
        # The parts of the book as a person names them: a number and a word for
        # the kind, and the version of the text in force (PR-17's), shown with
        # the part when the unit was written.
        "parts": [
            {
                "number": unit["order"] + 1,
                "label": text["kinds"].get(unit["kind"], unit["kind"]),
                "version": (
                    text["text_version"].format(number=unit["number"]) if unit["number"] else ""
                ),
                "written": unit["written"],
                "blocks": unit["blocks"],
            }
            for unit in state["units"]
        ],
        "failed": failed_line,
        "said": said,
        "approved_before": approved_before,
        # The one action the page offers for a failed step, and only when
        # trying it again can change something: a refusal that says what the
        # answer was would be refused again. A step the runner holds has its
        # own action: the resume of the runner, and nothing else moves it.
        "retry": bool(failed) and failed.get("retryable", True),
        "resume": status == "paused",
        "issues": _issues(state, text),
        # The one way in is the empty trip: a flow that waits for the runner
        # is not started again, and what was stopped is not started again
        # here either.
        "generate": status == "empty",
        "approve": status == "ready" or confirm_required,
        "confirm_required": confirm_required,
        "confirm_text": confirm_text,
        "confirm_ids": confirm_ids,
        "approved": approved,
    }


def _page(request, owned, text: dict, *, form=None, status=200) -> HttpResponse:
    """The page as it stands now, with the form that was refused, if one was."""
    try:
        state = services.manuscript_state(owned)
    except ApiError as error:
        raise _missing(error) from None
    context = {
        "trip": owned,
        "t": text,
        "key": uuid.uuid4(),
        "manuscript": state,
        "page": narrate(state, text),
        "form": form,
    }
    response = render(request, "web/manuscript.html", context, status=status)
    response["Cache-Control"] = NO_STORE
    return response


@login_required
@require_http_methods(["GET", "HEAD", "POST"])
def manuscript_page(request, trip_id) -> HttpResponse:
    """The page; and the three forms of the page, each answered with a
    redirect back to it."""
    try:
        owned = trips.get_trip(request.user, trip_id)
    except ApiError as error:
        raise _missing(error) from None
    text = TEXT.get(owned.language, TEXT["en"])
    if request.method != "POST":
        return _page(request, owned, text)
    form = ManuscriptForm(request.POST, text=text)
    refused = None
    if form.is_valid():
        cleaned = form.cleaned_data
        try:
            if cleaned["action"] == GENERATE:
                services.generate(
                    owned,
                    close_interview=cleaned["close_interview"],
                    idempotency_key=str(cleaned["key"]),
                    expected_revision=cleaned["revision"],
                )
            elif cleaned["action"] == APPROVE:
                confirmed = cleaned.get("confirm")
                services.approve(
                    owned,
                    user=request.user,
                    idempotency_key=str(cleaned["key"]),
                    expected_revision=cleaned["revision"],
                    acknowledge_review=(
                        str(cleaned.get("acknowledge_review") or "") if confirmed else None
                    ),
                    acknowledge_issues=cleaned.get("issue_ids") if confirmed else None,
                )
            elif cleaned["action"] == RESUME:
                services.resume_paused(owned, expected_revision=cleaned["revision"])
            else:
                services.retry_failed(owned, expected_revision=cleaned["revision"])
        except ApiError as error:
            refused = error
            form.add_error(
                None,
                text["changed"]
                if error.code == "conflict" and not (error.details or {}).get("reason")
                else _words(error, text),
            )
        if refused is None:
            # The answer is the page as it stands now: a reload does not post again.
            response = redirect("manuscript", trip_id=owned.id)
            response.status_code = SEE_OTHER
            return response
    return _page(request, owned, text, form=form, status=refused.status if refused else 400)
