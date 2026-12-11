"""The interview pages: one question per screen; skip, stop and resume; the story.

The pages ask the session for everything (``travelbook.interview.services``):
which question is current, what it offers, what is left of the plan, whether
the interview is stopped. Nothing of that is decided here — not even the start
of the interview: the first GET of a trip's interview creates the session of
the trip and shows its first prompt (``services.interaction``). The options
and the photos of a question are rendered as the plan holds them — the page
adds,
reorders and rewrites none — and the photo chosen is sent by the reference the
plan gave it. What the session adds to its answers stays with the session: a
page is given the contract's members alone (``travelbook.interview.shape``).
A trip that is not the caller's is a 404 page, as on every other page of a
trip.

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
it elsewhere. Every other refusal, and every success, is a redirect. A
refusal that names a field is said on that field, and the length limits of a
story are on the page: those of the revision the trip is in, the same
snapshot the session checks. Invisible formatting characters — a soft hyphen,
a zero-width space — a person can neither see nor remove: they go before
anything is sent, and the screen says so once.

When the session has no question to show and says why — the barriers of the
plan (analysis, grouping, planning not ready or gone stale), or any other
4xx that is not the caller's fault — the waiting screen is the answer: its
own truthful sentence per code, in both languages, a link to the trip and a
plain check again, and no form of the interview. It is answered 409, once,
with no line in the log: the session's answer is the truth, and a 4xx is not
a server fault (ADR-0041). A 401, 403 or 404 is the 404 page, and the
server's own failure (5xx) is left to the 500.

A duplicate click: the hidden ``nonce`` of a form is the idempotency key of
its command, so a second identical POST is answered by the session as a replay
or a 409, and the screen shows what is current either way. ``stop`` and
``resume`` take no key in the contract: one that comes again finds the
interview stopped, or running, and changes nothing.
"""

from __future__ import annotations

import secrets
import unicodedata

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import redirect, render, reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from travelbook.core.errors import UNPROCESSABLE, ApiError
from travelbook.interview import rules, services, shape
from travelbook.trips import services as trips

TEMPLATE = "web/interview/page.html"

# The five ways to leave a question unanswered (spec/01), and the status each
# is stored as (spec/02): the session's own rules, read and drawn, never a
# second copy. A screen offers one only when the session names one.
SKIPS = rules.SKIPS

# The notices a redirect may bring back, and what the screen says of a
# refusal of the session, by its code. Each barrier code has its own truthful
# sentence — what happened, and what the person can do (the analysis and the
# grouping take time and run on their own; the plan is being made, or made
# anew after the photos changed); "busy" is the session's own 429. The words
# are in the template, in both languages.
BUSY = "busy"
NOTICES = {
    "stale_interaction": "stale",
    "stopped": "stopped",
    "conflict": "conflict",
    "invalid_input": "invalid",
    # An option that cannot be stored as the plan wrote it: of the message one
    # refusal says, the page says the sentence of the other — nothing was
    # stored, and the choice is to be made again, among what is offered.
    "invalid_contract": "invalid",
    "analysis_incomplete": "not_analysed",
    "not_grouped": "not_grouped",
    "grouping_stale": "regrouping",
    "not_planned": "not_planned",
    "plan_stale": "replanning",
    "throttled": BUSY,
}
REFUSED = "refused"
NOT_STOPPED = "not_stopped"
NOT_RESUMED = "not_resumed"
# Said of a resume the session itself refused for now (409 ``conflict``,
# ``not_allowed_now``: no plan in force, or nothing left to show) — the
# session's own word, not the trip-changed sentence and not "did not resume".
CANNOT_NOW = "cannot_now"
# Said when a refused resume comes back to a screen that is running: the
# truth there is that there was nothing to resume.
RUNNING = "running"
SAVED = "saved"
EMPTY_STORY = "empty_story"
# Only ever answered directly, with the text still in its form — never brought back by a redirect.
STORY_NOT_SAVED = "story_not_saved"
# Said inside the story form, which stands open to say it.
STORY_NOTICES = frozenset({SAVED, EMPTY_STORY})
# Said of text the page cleaned before it was sent: the note in the query
# string, and nothing else is read from one.
STRIPPED = "stripped"
# The notices a redirect may bring back. Anything else in the query string is ignored.
AFTER = frozenset(
    {*NOTICES.values(), REFUSED, NOT_STOPPED, NOT_RESUMED, CANNOT_NOW, *STORY_NOTICES}
)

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


def _visible(text: str) -> str:
    """The text without the characters a person can neither see nor remove:
    the format characters (Unicode category ``Cf`` — a soft hyphen, a
    zero-width space) and the control characters (``Cc``) except the line
    breaks a text may hold. The session's text rules refuse a text that
    holds any of them; the page removes what a form can carry before
    anything is sent, and says so once."""
    return "".join(
        char for char in text if char in "\n\t\r" or unicodedata.category(char) not in ("Cf", "Cc")
    )


def _words_for_sending(text: str) -> tuple[str, bool]:
    """The words as they are sent: line breaks as LF — a line break the
    browser types as CRLF is two characters of what was typed, one of what is
    kept — and nothing a person can neither see nor remove. The second value
    says whether anything was taken out (the invisible characters, never the
    LF of a CRLF). The limit of the revision is the limit of this text: the
    length is checked on what is sent, so a text that is at the limit once
    the line breaks and the invisible characters are put right is never
    refused for characters that were not kept."""
    text = text.replace("\r\n", "\n")
    visible = _visible(text)
    return visible, visible != text


def _story_limit(trip) -> int:
    """The limit of one text, as the revision the trip is in was made under:
    the page shows it and enforces it, and the session checks against the
    same snapshot — never against whatever the settings say by then."""
    return trips.limits_of(trip).max_story_chars


class AnswerForm(forms.Form):
    """What one answer sends. The form checks the shape of what the browser
    sent — no more words than the revision keeps; whether the interaction is
    current, and what it offers, is the session's decision (409, 422): an
    answer of two kinds, or one with nothing in it, is refused and said
    there, in the page's words."""

    interaction_id = forms.CharField(max_length=64, widget=forms.HiddenInput)
    question_version = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    revision = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    # The idempotency key of the form: stable for an invitation, fresh for
    # an ordinary prompt. Its shape is the session's (1 to 128 visible ASCII);
    # a key that does not hold to it is refused there.
    nonce = forms.CharField(widget=forms.HiddenInput)
    option_ids = IdsField(required=False)
    # The reference of the photo chosen, exactly as the plan wrote it.
    asset = forms.CharField(
        required=False, strip=False, max_length=ID_MAX_LENGTH, widget=forms.HiddenInput
    )
    status = forms.ChoiceField(
        required=False, choices=[(kind, kind) for kind in SKIPS], widget=forms.HiddenInput
    )
    # Whether the words the browser sent held invisible formatting characters.
    removed = False

    def __init__(self, *args, limit, **kwargs):
        super().__init__(*args, auto_id="iv-answer-%s", **kwargs)
        self.limit = limit
        # The text: not stripped — spaces and line breaks belong to the words
        # as typed — and no longer than the revision the trip is in: the
        # browser says the limit (maxlength), and the length is checked on
        # what is sent — line breaks as LF and no invisible characters —
        # before the session is asked.
        self.fields["text"] = forms.CharField(
            required=False,
            strip=False,
            widget=forms.Textarea(
                attrs={
                    "rows": 5,
                    "class": "iv-area",
                    "aria-describedby": "iv-answer-hint",
                    "maxlength": limit,
                }
            ),
        )

    def clean_text(self):
        visible, removed = _words_for_sending(self.cleaned_data["text"])
        self.removed = removed
        if len(visible) > self.limit:
            # Longer than the session keeps, said by the page's own words:
            # the text stays in its field, and the limit is on it.
            raise ValidationError("No more than the revision keeps.", code="max_length")
        return visible

    def notice(self) -> str:
        """What the screen says of what the form itself refused: the shape of
        the request — a status it does not know, a field that does not
        parse. One kind per answer, and enough in it to store, is the
        session's own refusal, said in the page's words."""
        return REFUSED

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
    empty story is simply no story, and the screen says so. It is no longer
    than the revision keeps, and the browser may not type past that."""

    revision = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    # The idempotency key, as on the answer form: its rule of shape is the
    # session's (1 to 128 visible ASCII), refused and said there.
    nonce = forms.CharField(widget=forms.HiddenInput)
    # Whether the words the browser sent held invisible formatting characters.
    removed = False

    def __init__(self, *args, limit, **kwargs):
        super().__init__(*args, auto_id="iv-story-%s", **kwargs)
        self.limit = limit
        # The text: not stripped, and no longer than the revision the trip is
        # in: the browser says the limit (maxlength), and the length is
        # checked on what is sent — line breaks as LF and no invisible
        # characters — before the session is asked.
        self.fields["text"] = forms.CharField(
            required=False,
            strip=False,
            widget=forms.Textarea(
                attrs={
                    "rows": 7,
                    "class": "iv-area",
                    "aria-describedby": "iv-story-hint",
                    "maxlength": limit,
                }
            ),
        )

    def clean_text(self):
        visible, removed = _words_for_sending(self.cleaned_data["text"])
        self.removed = removed
        if not visible.strip():
            # Characters nobody can see are no story either.
            raise ValidationError("The story is empty.", code="empty")
        if len(visible) > self.limit:
            # Longer than the session keeps, said on the field with the limit.
            raise ValidationError("No more than the revision keeps.", code="max_length")
        return visible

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


def _answer_nonce(shown: dict) -> str:
    """One command key per invitation identity and version, across reloads."""
    if shown.get("kind") in ("invite", "clarify"):
        # Both values come from the immutable, owner-scoped invitation.
        # The prefix separates these keys from the random hex form keys.
        return f"invitation:{shown['interaction_id']}:{shown['question_version']}"
    return _nonce()


def _limit(trip, lang: str) -> str:
    """The story limit as the page says it, grouped in the language of the
    trip: the limit of the revision the trip is in."""
    number = f"{_story_limit(trip):,}"
    return number.replace(",", " ") if lang == "ru" else number


def _photos(shown: dict | None) -> list[dict]:
    """The photos in the order of the plan, each with whether its thumbnail is
    shown. A photo without a reference cannot be answered and is not drawn at
    all; an alt that is not a string is said as nothing — never as "None"."""
    photos = []
    for photo in (shown or {}).get("photos") or []:
        ref = photo.get("ref")
        if not (isinstance(ref, str) and ref):
            continue
        alt = photo.get("alt")
        photos.append(
            dict(
                photo,
                shown=shape.site_path(photo.get("thumb_url")),
                alt=alt if isinstance(alt, str) else "",
            )
        )
    return photos


def _context(trip, *, shown, state, notice, story_notice, draft, sent, field) -> dict:
    """What the one template of the interview shows, from what is known.

    ``shown`` is the interaction (``None`` when nothing is asked now, as on
    the waiting screen of a barrier); ``state`` only when nothing is shown, or
    when what is shown says itself that the interview is stopped. What the
    interaction may leave out — photos, the flags — is read as absent, never
    as an error. A refusal is said above the screen (``notice``) or, for the
    story, inside its form (``story_notice``); a refusal that named a field is
    said on that field (``field``). ``draft`` is text a refused POST carried,
    with the form it belongs to; ``sent`` is the interaction it was sent for —
    text for a question that is gone is shown once, to be copied.
    """
    lang = "ru" if trip.language == "ru" else "en"
    revision = (
        shown["revision"] if shown else (state["revision"] if state else trip.current_revision)
    )
    draft_form, text = draft if draft else ("", "")
    same = (
        shown is not None
        and sent is not None
        and tuple(str(part) for part in sent)
        == (str(shown["interaction_id"]), str(shown["question_version"]))
    )
    # The words go back into their field only where the question asks for
    # one; anywhere else they are shown once, to be copied.
    placed = draft_form == "answer" and same and bool(shown.get("free_text"))
    answer_text = text if placed else ""
    story_text = text if draft_form == "story" else ""
    unsent = text if draft_form == "answer" and not placed else ""
    # The story opens for its own draft, for the state that has no question,
    # for what the plan says, and for what the story form has to say — never
    # for the draft of an answer.
    story_open = (
        (draft_form == "story" and bool(text))
        or shown is None
        or bool(story_notice)
        or bool(shown.get("story_open"))
    )

    # The limit of one text on the forms of this screen: the revision's.
    limit = _story_limit(trip)
    answer = (
        AnswerForm(
            limit=limit,
            initial={
                "interaction_id": shown["interaction_id"],
                "question_version": shown["question_version"],
                "revision": revision,
                "nonce": _answer_nonce(shown),
                "text": answer_text,
            },
        )
        if shown
        else None
    )
    story = StoryForm(
        limit=limit, initial={"text": story_text, "revision": revision, "nonce": _nonce()}
    )

    return {
        "trip": trip,
        "lang": lang,
        # The story limit, as the hints and the field notices say it.
        "limit": _limit(trip, lang),
        # The skip statuses the page draws a button for; any other value of
        # the plan is left alone (it is not the page's word to send).
        "skips": SKIPS,
        "interaction": shown,
        "photos": _photos(shown),
        "state": state,
        "notice": notice,
        "story_notice": story_notice,
        "field": field,
        "unsent": unsent,
        "story_open": story_open,
        "answer": answer,
        "invitation": bool(shown and shown.get("kind") in ("invite", "clarify")),
        "story": story,
        "stop": CommandForm(initial={"revision": revision}) if shown else None,
        "resume": CommandForm(initial={"revision": revision})
        if state is not None and state["stopped"] and state["resume_allowed"]
        else None,
    }


def _screen(
    trip, *, notice=None, story_notice=None, draft=None, sent=None, field=None, status=200
) -> tuple[dict, int]:
    """The screen, read from the session, and the status it is answered with.

    A read that is not for the caller is the 404 page; the server's own
    failure is raised, for the 500 and its log line. Any other 4xx is a
    barrier: the session has no question and has said why — the waiting
    screen, with the notice the code is given, answered 409 (ADR-0041). What
    a refused POST carried is not lost to a barrier: words for a story are
    still in their form, words for an answer are shown once, to be copied.
    """
    try:
        current = services.interaction(trip)
        state = None if current is not None and not current.get("stopped") else services.state(trip)
    except ApiError as error:
        said = _notice(error, REFUSED)
        return (
            _context(
                trip,
                shown=None,
                state=None,
                notice=said,
                story_notice=story_notice,
                draft=draft,
                sent=sent,
                field=field,
            ),
            409,
        )
    # The contract's members alone, on the page as on the API.
    shown = shape.only(current, shape.INTERACTION) if current is not None else None
    state = shape.only(state, shape.STATE) if state is not None else None
    return (
        _context(
            trip,
            shown=shown,
            state=state,
            notice=notice,
            story_notice=story_notice,
            draft=draft,
            sent=sent,
            field=field,
        ),
        status,
    )


def _back(trip_id, notice: str | None = None, note: str | None = None):
    """Back to the screen, with what the query string says of the last
    command: the notice to show, and the note of what the page did to the
    words (``note`` is ``stripped``, or absent)."""
    query = [f"after={notice}" if notice else "", f"note={note}" if note else ""]
    suffix = "?" + "&".join(part for part in query if part) if any(query) else ""
    return redirect(f"{reverse('interview', args=[trip_id])}{suffix}")


@login_required
@require_http_methods(["GET", "HEAD"])
@never_cache
def page(request, trip_id):
    """The screen: the current question, or the state that says why there is none."""
    trip = _owned(request, trip_id)
    after = request.GET.get("after")
    if after in STORY_NOTICES:
        context, status = _screen(trip, story_notice=after)
    else:
        context, status = _screen(trip, notice=after if after in AFTER else None)
    if context["notice"] == NOT_RESUMED and (
        context["interaction"] is not None and not context["interaction"].get("stopped")
    ):
        # A resume that changed nothing, come back to a screen that runs: the
        # truth there is that the interview was already running.
        context["notice"] = RUNNING
    if request.GET.get("note") == STRIPPED:
        # What the page did to the words before it sent them — said above the
        # screen, or inside the story when the story is what was sent.
        if after in STORY_NOTICES:
            context["story_stripped"] = True
        else:
            context["stripped"] = True
    return render(request, TEMPLATE, context, status=status)


def _answer_refused(request, trip, form):
    """What the screen says when the form itself refused an answer. Words are
    not thrown away: one longer than the session keeps comes back once —
    directly, with the words in their field and a notice on it. Everything
    else is a redirect: nothing was typed to keep, and the choice itself is
    the session's word."""
    refused_text = form.errors.get("text")
    field_codes = _codes(refused_text) if refused_text else []
    typed = form.data.get("text") or ""
    if typed and "max_length" in field_codes:
        context, status = _screen(
            trip,
            draft=("answer", typed),
            field="answer_too_long",
            sent=(form.data.get("interaction_id"), form.data.get("question_version")),
            status=UNPROCESSABLE,
        )
        return render(request, TEMPLATE, context, status=status)
    return _back(trip.id, form.notice())


@login_required
@require_http_methods(["POST"])
@never_cache
def answer(request, trip_id):
    """Store one answer and come back to the screen, which shows what is current."""
    trip = _owned(request, trip_id)
    form = AnswerForm(request.POST, limit=_story_limit(trip))
    if not form.is_valid():
        return _answer_refused(request, trip, form)
    try:
        services.answer(trip, **form.command())
    except ApiError as error:
        notice = _notice(error, REFUSED)
        text = form.cleaned_data["text"] or ""
        if not text:
            return _back(trip.id, notice)
        context, status = _screen(
            trip,
            notice=notice,
            draft=("answer", text),
            sent=(form.cleaned_data["interaction_id"], form.cleaned_data["question_version"]),
            field="answer_refused" if "text" in (error.details or {}) else None,
            status=error.status,
        )
        if form.removed:
            # The words that came back had the invisible characters taken out
            # of them: the screen says so with the refusal, as it does when
            # the answer was stored.
            context["stripped"] = True
        return render(request, TEMPLATE, context, status=status)
    if form.removed:
        return _back(trip.id, note=STRIPPED)
    return redirect("interview", trip_id=trip.id)


@login_required
@require_http_methods(["POST"])
@never_cache
def story(request, trip_id):
    """Keep a voluntary story and come back to the screen, which says it is saved."""
    trip = _owned(request, trip_id)
    form = StoryForm(request.POST, limit=_story_limit(trip))
    if not form.is_valid():
        refused_text = form.errors.get("text")
        if "max_length" in (_codes(refused_text) if refused_text else []) and form.data.get("text"):
            # Longer than the session keeps: said on the field, with the words
            # kept for a shorter telling (ADR-0030: never dropped).
            context, status = _screen(
                trip,
                draft=("story", form.data["text"]),
                field="story_too_long",
                status=UNPROCESSABLE,
            )
            return render(request, TEMPLATE, context, status=status)
        return _back(trip.id, form.notice())
    try:
        services.story(trip, **form.command())
    except ApiError as error:
        _notice(error, REFUSED)
        named = "text" in (error.details or {})
        context, status = _screen(
            trip,
            story_notice=STORY_NOT_SAVED,
            draft=("story", form.cleaned_data["text"]),
            # A story refused as too long is said on the field with the limit,
            # as the page's own refusal says it — never as "check it and try
            # again". The text is the person's as the browser sent it: the
            # sentence of the limit is about what was typed.
            field=(
                "story_too_long"
                if named and len(form.data.get("text") or "") > _story_limit(trip)
                else ("story_refused" if named else None)
            ),
            status=error.status,
        )
        return render(request, TEMPLATE, context, status=status)
    return _back(trip.id, SAVED, note=STRIPPED if form.removed else None)


def _command(request, trip, command, notice: str):
    """``stop`` or ``resume``: done, and back to the screen; or refused, and back
    to the screen all the same — it shows where the interview is now, and
    says the refusal by its own truthful sentence. The session refuses the
    two commands with 409 ``conflict`` and tells a screen the trip has left
    behind (the details name the revisions) from a resume that may not
    happen now (``not_allowed_now``); "did not stop" is said of neither."""
    try:
        form = CommandForm(request.POST)
        if form.is_valid():
            command(trip, **form.command())
            return redirect("interview", trip_id=trip.id)
    except ApiError as error:
        _notice(error, notice)
        details = error.details or {}
        if "expected_revision" in details:
            return _back(trip.id, NOTICES["conflict"])
        if details.get("reason") == "not_allowed_now":
            return _back(trip.id, CANNOT_NOW)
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
