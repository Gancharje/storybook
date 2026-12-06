"""The interview pages: one question per screen; skip, stop and resume; the story.

The pages ask the session for everything (``travelbook.interview.services``):
which question is current, what it offers, what is left of the plan, whether
the interview is stopped. Nothing of that is decided here. The options and the
photos of a question are rendered as the plan holds them — the page adds,
reorders and rewrites none — and the photo chosen is sent by the reference the
plan gave it. A trip that is not the caller's is a 404 page, as on every other
page of a trip.

Every state change is a POST with the CSRF token, followed by a redirect back
to the screen (post-redirect-get), so a reload answers nothing twice. What a
form sends is pinned to the screen it was sent from: the interaction and its
version, and the revision of the trip. The session refuses what is stale (409)
and what the question does not offer (422); the screen then comes again with a
notice. The notice is the page's own text in the language of the trip: the
message of the service is written for a caller of the API, not for a person.

Words somebody typed are not thrown away with a refusal. When a refused POST
carried text, the screen is answered directly — once, with the refusal's
status — and the text is still in its form; the user sends it again or copies
it elsewhere. Every other refusal, and every success, is a redirect.

A duplicate click: the hidden ``nonce`` of a form is the idempotency key of
its command, so a second identical POST is answered by the session as a replay
or a 409, and the screen shows what is current either way. ``stop`` and
``resume`` take no key in the contract: one that comes again finds the
interview stopped, or running, and changes nothing.
"""

from __future__ import annotations

import secrets

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import redirect, render, reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from travelbook.core.errors import ApiError
from travelbook.interview import services
from travelbook.trips import services as trips

TEMPLATE = "web/interview/page.html"

# The five ways to leave a question unanswered (spec/01). Each is distinct
# from the others and from an answer; a screen offers one only when the plan does.
SKIPS = ("skip", "unknown", "declined", "not_tried", "not_applicable")

# What the screen says of a refusal, by the code the session refused with. The
# words are in the template, in both languages.
NOTICES = {
    "stale_interaction": "stale",
    "stopped": "stopped",
    "conflict": "conflict",
    "invalid_input": "invalid",
}
REFUSED = "refused"
NOT_STOPPED = "not_stopped"
NOT_RESUMED = "not_resumed"
SAVED = "saved"
EMPTY_STORY = "empty_story"
# Only ever answered directly, with the text still in its form — never brought back by a redirect.
STORY_NOT_SAVED = "story_not_saved"
# Said inside the story form, which stands open to say it.
STORY_NOTICES = frozenset({SAVED, EMPTY_STORY})
# The notices a redirect may bring back. Anything else in the query string is ignored.
AFTER = frozenset({*NOTICES.values(), REFUSED, NOT_STOPPED, NOT_RESUMED, *STORY_NOTICES})

# A bound against abuse, and nothing more: whether an id is offered is the session's word.
ID_MAX_LENGTH = 200
IDS_MAX_COUNT = 50


class IdsField(forms.Field):
    """Zero or more ids, exactly as the browser sent them."""

    widget = forms.MultipleHiddenInput

    def clean(self, value):
        value = self.to_python(value)
        self.validate(value)
        self.run_validators(value)
        if (
            not isinstance(value, list)
            or len(value) > IDS_MAX_COUNT
            or not all(isinstance(item, str) and 0 < len(item) <= ID_MAX_LENGTH for item in value)
        ):
            raise ValidationError("Use a short list of ids.", code="ids")
        return value


def _codes(errors) -> list[str | None]:
    """The codes of what a form refused, on a field or above itself."""
    return [error.code for error in errors.as_data()]


class AnswerForm(forms.Form):
    """What one answer sends. The form checks the shape of what the browser
    sent; whether the interaction is current and the choice is offered is the
    session's decision (409, 422)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, auto_id="iv-answer-%s", **kwargs)

    interaction_id = forms.CharField(max_length=64, widget=forms.HiddenInput)
    question_version = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    revision = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    # The idempotency key of this one rendering of the form.
    nonce = forms.CharField(min_length=16, max_length=64, widget=forms.HiddenInput)
    option_ids = IdsField(required=False)
    # The reference of the photo chosen, exactly as the plan wrote it.
    asset = forms.CharField(
        required=False, strip=False, max_length=ID_MAX_LENGTH, widget=forms.HiddenInput
    )
    # Not stripped: spaces and line breaks belong to the words as typed.
    text = forms.CharField(
        required=False, strip=False, widget=forms.Textarea(attrs={"rows": 5, "class": "iv-area"})
    )
    status = forms.ChoiceField(
        required=False, choices=[(kind, kind) for kind in SKIPS], widget=forms.HiddenInput
    )

    def clean(self):
        cleaned = super().clean()
        chosen = (
            cleaned.get("option_ids")
            or cleaned.get("asset")
            or cleaned.get("text")
            or cleaned.get("status")
        )
        if not chosen:
            raise ValidationError("Choose one of the answers shown.", code="empty")
        return cleaned

    def notice(self) -> str:
        """What the screen says of what the form itself refused."""
        return NOTICES["invalid_input"] if "empty" in _codes(self.non_field_errors()) else REFUSED

    def command(self) -> dict:
        """The command for the session, under the names of its signature."""
        cleaned = self.cleaned_data
        return {
            "interaction_id": cleaned["interaction_id"],
            "question_version": cleaned["question_version"],
            "option_ids": cleaned["option_ids"],
            "asset_id": cleaned["asset"] or None,
            "text": cleaned["text"] or None,
            "status": cleaned["status"] or None,
            "idempotency_key": cleaned["nonce"],
            "expected_revision": cleaned["revision"],
        }


class StoryForm(forms.Form):
    """What the voluntary story sends. Nothing in it is ever required: an
    empty story is simply no story, and the screen says so."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, auto_id="iv-story-%s", **kwargs)

    revision = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    nonce = forms.CharField(min_length=16, max_length=64, widget=forms.HiddenInput)
    text = forms.CharField(
        required=False, strip=False, widget=forms.Textarea(attrs={"rows": 7, "class": "iv-area"})
    )

    def clean_text(self):
        text = self.cleaned_data["text"]
        if not text.strip():
            raise ValidationError("The story is empty.", code="empty")
        return text

    def notice(self) -> str:
        refused = self.errors.get("text")
        return EMPTY_STORY if refused and "empty" in _codes(refused) else REFUSED

    def command(self) -> dict:
        cleaned = self.cleaned_data
        return {
            "text": cleaned["text"],
            "topic_ref": None,
            "memory_ref": None,
            "idempotency_key": cleaned["nonce"],
            "expected_revision": cleaned["revision"],
        }


class CommandForm(forms.Form):
    """What ``stop`` and ``resume`` send: the revision of the screen they were sent from."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, auto_id="iv-command-%s", **kwargs)

    revision = forms.IntegerField(min_value=1, widget=forms.HiddenInput)

    def command(self) -> dict:
        return {"expected_revision": self.cleaned_data["revision"]}


def _missing(error: ApiError) -> Http404:
    """The session's refusals that mean "not for you": one 404 page for all of them."""
    return Http404() if error.status in (401, 403, 404) else error


def _owned(request, trip_id):
    """The caller's trip, or the 404 page — the same for a trip that is not theirs."""
    try:
        return trips.get_trip(request.user, trip_id)
    except ApiError as error:
        raise _missing(error) from None


def _notice(error: ApiError, fallback: str) -> str:
    """What the screen says of a refusal of the session. "Not for you" is the
    404 page; what is not a refusal of the request (a 5xx) is left to the page
    and the log of a 500."""
    if error.status in (401, 403, 404):
        raise Http404() from None
    if not 400 <= error.status < 500:
        raise error
    return NOTICES.get(error.code, fallback)


def _nonce() -> str:
    return secrets.token_hex(16)


def _site_path(url) -> bool:
    """Whether ``url`` is a path of this site, where the owner is known from the
    session cookie: it begins with exactly one slash and holds printable ASCII
    alone. Anything else — another site by name or by ``//``, a scheme, a
    backslash or a whitespace that a browser strips on the way — is not put on
    the page as a photo."""
    return (
        isinstance(url, str)
        and url.startswith("/")
        and not url.startswith("//")
        and all(33 <= ord(char) <= 126 and char != "\\" for char in url)
    )


def _screen(trip, *, notice=None, story_notice=None, draft=None, sent=None) -> dict:
    """What the one template of the interview shows, read from the session.

    ``interaction`` is asked once and answered as it is; ``state`` only when
    nothing is shown (not started, stopped or finished), or when what is shown
    says itself that the interview is stopped. What the interaction may leave
    out — photos, the flags — is read as absent, never as an error. A refusal
    is said above the screen (``notice``) or, for the story, inside its form
    (``story_notice``). ``draft`` is text a refused POST carried, with the form
    it belongs to; ``sent`` is the interaction it was sent for.
    """
    try:
        current = services.interaction(trip)
        state = None if current is not None and not current.get("stopped") else services.state(trip)
    except ApiError as error:
        raise _missing(error) from None
    shown = current if state is None else None
    revision = shown["revision"] if shown else state["revision"]

    draft_form, text = draft if draft else ("", "")
    same = shown is not None and sent == (shown["interaction_id"], shown["question_version"])
    answer_text = text if draft_form == "answer" and same else ""
    story_text = text if draft_form == "story" else ""
    unsent = text if draft_form == "answer" and not same else ""
    story_open = bool(text) or shown is None or bool(shown.get("story_open")) or bool(story_notice)

    return {
        "trip": trip,
        "lang": "ru" if trip.language == "ru" else "en",
        "interaction": shown,
        # The photos in the order of the plan, each with whether its thumbnail is shown.
        "photos": [
            dict(photo, shown=_site_path(photo.get("thumb_url")))
            for photo in shown.get("photos") or []
        ]
        if shown
        else [],
        "state": state,
        "notice": notice,
        "story_notice": story_notice,
        "unsent": unsent,
        "story_open": story_open,
        "answer": AnswerForm(
            initial={
                "interaction_id": shown["interaction_id"],
                "question_version": shown["question_version"],
                "revision": revision,
                "nonce": _nonce(),
                "text": answer_text,
            }
        )
        if shown
        else None,
        "story": StoryForm(initial={"text": story_text, "revision": revision, "nonce": _nonce()}),
        "stop": CommandForm(initial={"revision": revision}) if shown else None,
        "resume": CommandForm(initial={"revision": revision})
        if state is not None and state["stopped"] and state["resume_allowed"]
        else None,
    }


def _back(trip_id, notice: str):
    """Back to the screen, with the notice to show on it."""
    return redirect(f"{reverse('interview', args=[trip_id])}?after={notice}")


@login_required
@require_http_methods(["GET", "HEAD"])
@never_cache
def page(request, trip_id):
    """The screen: the current question, or the state that says why there is none."""
    trip = _owned(request, trip_id)
    after = request.GET.get("after")
    if after in STORY_NOTICES:
        return render(request, TEMPLATE, _screen(trip, story_notice=after))
    return render(request, TEMPLATE, _screen(trip, notice=after if after in AFTER else None))


@login_required
@require_http_methods(["POST"])
@never_cache
def answer(request, trip_id):
    """Store one answer and come back to the screen, which shows what is current."""
    trip = _owned(request, trip_id)
    form = AnswerForm(request.POST)
    if not form.is_valid():
        return _back(trip.id, form.notice())
    try:
        services.answer(trip, **form.command())
    except ApiError as error:
        notice = _notice(error, REFUSED)
        text = form.cleaned_data["text"] or ""
        if not text:
            return _back(trip.id, notice)
        context = _screen(
            trip,
            notice=notice,
            draft=("answer", text),
            sent=(form.cleaned_data["interaction_id"], form.cleaned_data["question_version"]),
        )
        return render(request, TEMPLATE, context, status=error.status)
    return redirect("interview", trip_id=trip.id)


@login_required
@require_http_methods(["POST"])
@never_cache
def story(request, trip_id):
    """Keep a voluntary story and come back to the screen, which says it is saved."""
    trip = _owned(request, trip_id)
    form = StoryForm(request.POST)
    if not form.is_valid():
        return _back(trip.id, form.notice())
    try:
        services.story(trip, **form.command())
    except ApiError as error:
        _notice(error, REFUSED)
        context = _screen(
            trip, story_notice=STORY_NOT_SAVED, draft=("story", form.cleaned_data["text"])
        )
        return render(request, TEMPLATE, context, status=error.status)
    return _back(trip.id, SAVED)


def _command(request, trip, command, notice: str):
    """``stop`` or ``resume``: done, and back to the screen; or refused, and back
    to the screen all the same — it shows where the interview is now."""
    try:
        form = CommandForm(request.POST)
        if form.is_valid():
            command(trip, **form.command())
            return redirect("interview", trip_id=trip.id)
    except ApiError as error:
        _notice(error, notice)
    return _back(trip.id, notice)


@login_required
@require_http_methods(["POST"])
@never_cache
def stop(request, trip_id):
    """Stop the interview. Everything accepted so far is kept (spec/02)."""
    return _command(request, _owned(request, trip_id), services.stop, NOT_STOPPED)


@login_required
@require_http_methods(["POST"])
@never_cache
def resume(request, trip_id):
    """Resume an interview that was stopped — explicitly, never by anything else."""
    return _command(request, _owned(request, trip_id), services.resume, NOT_RESUMED)
