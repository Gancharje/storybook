"""The interview pages: one question per screen, the four commands, the story.

The session is the stand-in of ``tests/interview_standin.py``, put in place of
the six functions of the contract. What these tests read is the HTML of each
screen, label by label against the data the stand-in gave: a screen holds the
options and the photos of its question and nothing else. The clients here
enforce the CSRF check; a token is read from the form of the page it belongs
to, as a browser sends it.
"""

import logging
import re
import uuid
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from django.contrib.auth import get_user_model
from django.contrib.staticfiles import finders
from django.test import Client, override_settings

from tests import interview_standin as standin
from travelbook.core.errors import ApiError, unprocessable
from travelbook.interview import rules, services, shape
from travelbook.trips import services as trips
from travelbook.trips.limits import as_json, current
from travelbook.trips.models import Revision, Trip

pytestmark = pytest.mark.django_db

PHRASE = "a passphrase chosen for a test account"
User = get_user_model()

# The labels of the screen in both languages, as the templates write them.
WORDS = {
    "en": {
        "title": "Interview · TravelBook",
        "stop": "Stop the interview",
        "back": "Back to the trip",
        "progress": "Answered 0 · Remaining 4",
        "eyebrow": "Stage 1 · First impression",
        "answers": "Answers",
        "photos": "Photos",
        "selected": "Selected",
        "own_words": "Your answer in your own words (optional)",
        "continue": "Continue",
        "story": "A story in your own words Optional",
        "your_story": "Your story",
        "save_story": "Save story",
        "save_text": "Save text",
        "leave": "Continue without saving",
        "unsaved": "Your text in “{label}” is not saved yet.",
        "stopped": "The interview is stopped",
        "kept": "Everything you answered is kept. You can resume whenever you like.",
        "cannot": "Everything you answered is kept. It cannot be resumed from here now.",
        "resume": "Resume the interview",
        "complete": "The interview is complete",
        "no_more": "There are no more questions. You can still add a story.",
        "waiting": "There is no question to answer right now",
        "not_yet": "The interview has not started yet, or its next step is still being prepared.",
        "again": "Check again",
        "saved": "Your story is saved.",
        "empty_story": "The story is empty, so nothing was saved.",
        "story_not_saved": "The story was not saved. Your text is still in the form: check "
        "it and try again.",
        "stale": "This question was already answered or has changed, so this request added "
        "nothing. Here is where the interview is now.",
        "stopped_notice": "The interview is stopped, so this request added nothing.",
        "conflict": "The trip or the interview changed after this screen was opened, so this "
        "request added nothing. Here is where it is now.",
        "invalid": "That is not one of the answers this question offers. Choose one of the "
        "answers shown.",
        "not_stopped": "This request did not stop the interview. Here is where it is now.",
        "not_resumed": "This request did not resume the interview. Here is where it is now.",
        "cannot_now": "This request did not resume the interview: its questions are not "
        "ready now — check again in a moment. Here is where it is now.",
        "running": "The interview is already running — there was nothing to resume. Here is "
        "where it is now.",
        "not_analysed": "The photos of this trip are still being analysed — it takes time. Open "
        "the interview again in a moment.",
        "not_grouped": "The photos of this trip are analysed, and the grouping is still running "
        "— it takes time. Open the interview again in a moment.",
        "regrouping": "The photos of this trip changed after they were grouped, so the grouping "
        "is being run again — it takes time. Open the interview again in a moment.",
        "not_planned": "The plan of the questions is being made — check again in a moment.",
        "replanning": "The photos changed after the questions were planned, so the interview is "
        "waiting for a new plan — check again in a moment.",
        "busy": "Too many requests in a row — try again in a moment.",
        "mixed": "Choose one thing: the options, one photo, a skip, or your own words — and "
        "send that.",
        "refused": "That could not be saved. Here is the screen as it is now.",
        "stripped": "Invisible characters were removed from your text.",
        "for_context": "The photo chosen here shows the theme in its context — it does not "
        "lead the theme.",
        "hint": "Up to {limit} characters.",
        "too_long": "No more than {limit} characters.",
        "dropped": "The button “{label}” was not sent — press it again.",
        "unsent": "Your text was not saved. You can copy it from here:",
    },
    "ru": {
        "title": "Интервью · TravelBook",
        "stop": "Остановить интервью",
        "back": "Вернуться к путешествию",
        "progress": "Отвечено 0 · Осталось 4",
        "eyebrow": "Этап 1 · Первое впечатление",
        "answers": "Варианты ответа",
        "photos": "Фотографии",
        "selected": "Выбрано",
        "own_words": "Свой ответ своими словами (необязательно)",
        "continue": "Далее",
        "story": "История своими словами Необязательно",
        "your_story": "Ваша история",
        "save_story": "Сохранить историю",
        "save_text": "Сохранить текст",
        "leave": "Продолжить без сохранения",
        "unsaved": "Текст в поле «{label}» ещё не сохранён.",
        "stopped": "Интервью остановлено",
        "kept": "Всё, что вы ответили, сохранено. Можно продолжить в любой момент.",
        "cannot": "Всё, что вы ответили, сохранено. Продолжить отсюда сейчас нельзя.",
        "resume": "Продолжить интервью",
        "complete": "Интервью завершено",
        "no_more": "Вопросов больше нет. Историю всё ещё можно добавить.",
        "waiting": "Сейчас отвечать не на что",
        "not_yet": "Интервью ещё не началось, или его следующий шаг ещё готовится.",
        "again": "Проверить снова",
        "saved": "История сохранена.",
        "empty_story": "История пуста — сохранять нечего.",
        "story_not_saved": "История не сохранилась. Текст остался в поле: проверьте его и "
        "попробуйте ещё раз.",
        "stale": "Этот вопрос уже отвечен или изменился, поэтому этот запрос ничего не "
        "добавил. Вот где интервью сейчас.",
        "stopped_notice": "Интервью остановлено, поэтому этот запрос ничего не добавил.",
        "conflict": "Поездка или интервью изменились после того, как открылся этот экран, "
        "поэтому этот запрос ничего не добавил. Вот всё как есть сейчас.",
        "invalid": "Такого варианта этот вопрос не предлагает. Выберите один из показанных "
        "ответов.",
        "not_stopped": "Этот запрос не остановил интервью. Вот оно как есть сейчас.",
        "not_resumed": "Этот запрос не продолжил интервью. Вот оно как есть сейчас.",
        "cannot_now": "Этот запрос не продолжил интервью: вопросы сейчас не готовы — "
        "проверьте ещё раз чуть позже. Вот оно как есть сейчас.",
        "running": "Интервью уже идёт — продолжать было нечего. Вот оно как есть сейчас.",
        "not_analysed": "Фотографии этой поездки ещё разбираются — это занимает время. Откройте "
        "интервью ещё раз чуть позже.",
        "not_grouped": "Фотографии этой поездки уже разобраны, но ещё группируются — это "
        "занимает время. Откройте интервью ещё раз чуть позже.",
        "regrouping": "Фотографии этой поездки изменились после группировки, поэтому они "
        "группируются заново — это занимает время. Откройте интервью ещё раз чуть позже.",
        "not_planned": "План вопросов составляется — проверьте ещё раз чуть позже.",
        "replanning": "Фотографии изменились после того, как были спланированы вопросы, поэтому "
        "интервью ждёт новый план — проверьте ещё раз чуть позже.",
        "busy": "Слишком много запросов подряд — попробуйте ещё раз чуть позже.",
        "mixed": "Выберите что-то одно: варианты, одну фотографию, статус или свой текст — "
        "и отправьте.",
        "refused": "Не удалось сохранить. Вот экран в его нынешнем виде.",
        "stripped": "Из вашего текста убраны невидимые символы.",
        "for_context": "Выбранное фото покажет тему в её контексте — открывать тему оно не будет.",
        "hint": "До {limit} знаков.",
        "too_long": "Не больше {limit} знаков.",
        "dropped": "Кнопка «{label}» отправлена не была — нажмите её ещё раз.",
        "unsent": "Текст не сохранился. Его можно скопировать отсюда:",
    },
}

# The notice a barrier code is answered with on the waiting screen.
BARRIER_NOTICES = {
    "analysis_incomplete": "not_analysed",
    "not_grouped": "not_grouped",
    "grouping_stale": "regrouping",
    "not_planned": "not_planned",
    "plan_stale": "replanning",
    "throttled": "busy",
    "made_up_by_the_session": "refused",
}


def limit_of(trip, language: str) -> str:
    """The limit of a story, as the revision the trip is in was made under,
    grouped as the page says it in each language."""
    number = f"{trips.limits_of(trip).max_story_chars:,}"
    return number.replace(",", " ") if language == "ru" else number


SKIP_WORDS = {
    "skip": ("Skip this question", "Пропустить вопрос"),
    "unknown": ("I don't know", "Не знаю"),
    "declined": ("I'd rather not say", "Не хочу отвечать"),
    "not_tried": ("I haven't tried it", "Не довелось попробовать"),
    "not_applicable": ("Not applicable", "Неприменимо"),
}

# One question per way of leaving it unanswered.
KINDS = tuple(
    {**standin.PLAN[0], "id": f"00000000-0000-4000-8000-00000000010{number}", "skip": kind}
    for number, kind in enumerate(standin.SKIPS, start=1)
)

PAGE_ROUTES = ("", "answer", "story", "stop", "resume")


class Screen(HTMLParser):
    """What a screen holds, read from its HTML."""

    KEPT = frozenset(
        {
            "a",
            "button",
            "div",
            "h1",
            "label",
            "legend",
            "p",
            "span",
            "summary",
            "textarea",
            "title",
        }
    )

    def __init__(self, html: str):
        super().__init__()
        self.html = html
        # Every start tag, in order: (name, attributes).
        self.tags = []
        # Every form: its attributes and the controls inside it, in order.
        self.forms = []
        # Every kept element when it closes: (name, attributes, text as written).
        self.texts = []
        self.words = []
        self._open = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.tags.append((tag, attrs))
        if tag == "form":
            self.forms.append({"attrs": attrs, "members": []})
        elif self.forms and tag in {"input", "button", "textarea"}:
            self.forms[-1]["members"].append((tag, attrs))
        if tag in self.KEPT:
            self._open.append([tag, attrs, []])

    def handle_startendtag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        if self.forms and tag == "input":
            self.forms[-1]["members"].append((tag, dict(attrs)))

    def handle_endtag(self, tag):
        for index in range(len(self._open) - 1, -1, -1):
            if self._open[index][0] == tag:
                name, attrs, parts = self._open.pop(index)
                self.texts.append((name, attrs, "".join(parts)))
                return

    def handle_data(self, data):
        self.words.append(data)
        # The words of an element are its own and those of everything inside it.
        for frame in self._open:
            frame[2].append(data)

    @property
    def visible(self) -> str:
        """Every word of the screen, as one line."""
        return " ".join("".join(self.words).split())

    def _form(self, command: str) -> dict | None:
        """The form of a command (``answer``, ``story``, ``stop``, ``resume``), or None."""
        return next(
            (
                form
                for form in self.forms
                if form["attrs"].get("action", "").endswith(f"/interview/{command}")
            ),
            None,
        )

    def has(self, command: str) -> bool:
        """Whether the form of a command is on the screen."""
        return self._form(command) is not None

    def asking(self) -> bool:
        """Whether a question is on the screen."""
        return self.has("answer")

    def form(self, command: str) -> dict:
        found = self._form(command)
        assert found is not None, f"the screen has no form for {command}"
        return found

    def fields(self, command: str) -> dict:
        """What the form of a command holds as hidden fields, by name."""
        return {
            attrs["name"]: attrs.get("value", "")
            for tag, attrs in self.form(command)["members"]
            if tag == "input" and attrs.get("type") == "hidden" and "name" in attrs
        }

    def controls(self, command: str, tag: str, name: str) -> list[dict]:
        """The attributes of the controls of one name in the form of a command."""
        return [
            attrs
            for tag_, attrs in self.form(command)["members"]
            if tag_ == tag and attrs.get("name") == name
        ]

    def _kept(self, tag, where):
        """The kept elements of a tag whose attributes match ``where``; a class
        matches when it is one of the classes of the element."""

        def matches(attrs):
            for key, value in where.items():
                if key == "class":
                    if value not in attrs.get("class", "").split():
                        return False
                elif attrs.get(key) != value:
                    return False
            return True

        return [
            (attrs, written)
            for name, attrs, written in self.texts
            if (tag is None or name == tag) and matches(attrs)
        ]

    def said(self, text: str, tag=None, **where) -> bool:
        """Whether ``text`` is written on the screen — altogether, in one element."""
        return any(" ".join(written.split()) == text for _attrs, written in self._kept(tag, where))

    def notices(self) -> list[str]:
        """The words of every notice on the screen, one line each."""
        return [
            " ".join(text.split()) for _attrs, text in self._kept("div", {"class": "iv-notice"})
        ]

    def written(self, tag, **where) -> list[str]:
        """The text of the matching elements, exactly as the HTML holds it."""
        return [text for _attrs, text in self._kept(tag, where)]

    def images(self) -> list[tuple[str, str]]:
        return [(attrs.get("src"), attrs.get("alt")) for tag, attrs in self.tags if tag == "img"]

    def buttons(self, command: str | None = None) -> list[tuple[str | None, str | None, str]]:
        """Every button on the screen, or those of the form of a command:
        (name, value, label)."""
        labels = {
            id(attrs): " ".join(text.split())
            for name, attrs, text in self.texts
            if name == "button"
        }
        members = self.form(command)["members"] if command else self.tags
        return [
            (attrs.get("name"), attrs.get("value"), labels[id(attrs)])
            for tag, attrs in members
            if tag == "button"
        ]

    def story(self) -> str:
        """Whether the story stands open: ``open`` or ``closed``."""
        (details,) = [attrs for tag, attrs in self.tags if tag == "details"]
        return "open" if "open" in details else "closed"


def route_of(trip_id, route="") -> str:
    return f"/trips/{trip_id}/interview/{route}"


def page_url(trip, suffix="") -> str:
    return route_of(trip.id, suffix)


def page_client(user=None) -> Client:
    client = Client(enforce_csrf_checks=True)
    if user is not None:
        client.force_login(user)
    return client


def screen(trip, client, suffix="") -> Screen:
    response = client.get(page_url(trip, suffix))
    assert response.status_code == 200, response.status_code
    return Screen(response.content.decode("utf-8"))


def landed(client, trip, response) -> Screen:
    """The screen a redirect leads back to: the interview page, read with
    whatever its query string says."""
    return follow(client, trip, response, status=200)


def follow(client, trip, response, status=200) -> Screen:
    """The screen a redirect leads back to, answered with ``status`` — the
    409 of a barrier included, which a plain ``landed`` does not take."""
    url = urlsplit(response.url)
    assert url.path == page_url(trip)
    gotten = client.get(page_url(trip, f"?{url.query}" if url.query else ""))
    assert gotten.status_code == status, (gotten.status_code, status)
    return Screen(gotten.content.decode("utf-8"))


def csrf(client) -> str:
    """A valid token of the client's session, as the cookie the API sets."""
    assert client.get("/api/v1/trips").status_code in (200, 401)
    return client.cookies["csrftoken"].value


def send(client, trip, command: str, **extra):
    """Send the form of a command with the hidden fields the screen holds for it."""
    return client.post(page_url(trip, command), {**screen(trip, client).fields(command), **extra})


def first_choice(page: Screen) -> dict:
    """Something the question on the screen offers: its first option, its first
    photo, or — where it asks for words — words."""
    for tag, name, member in (("input", "option_ids", "value"), ("input", "asset", "value")):
        found = page.controls("answer", tag, name)
        if found:
            return {name: found[0][member]}
    return {"text": "A memory in my own words."}


def answer_something(client, trip) -> None:
    assert send(client, trip, "answer", **first_choice(screen(trip, client))).status_code == 302


def installed(monkeypatch, **options) -> standin.Session:
    return standin.install(monkeypatch, standin.Session(**options))


def thumb_of(trip, step, index) -> str:
    asset = step["photos"][index]["asset"]
    return f"/trips/{trip.id}/files/{trip.id}/thumbnail/{asset}.jpg"


def refused(error):
    """A function of the session that raises ``error`` instead of answering."""

    def raise_it(*_args, **_kwargs):
        raise error

    return raise_it


def revise(trip, number: int) -> None:
    """The trip moved to another revision: a row for it, with the limits in
    force, and the trip pointing at it — as a service writes it. A revision
    without its row is a state the services never make."""
    Revision.objects.create(
        trip=trip, number=number, reason=Revision.Reason.ASSETS_ADDED, limits=as_json(current())
    )
    Trip.objects.filter(pk=trip.pk).update(current_revision=number)


def fresh_nonce() -> str:
    return uuid.uuid4().hex


@pytest.fixture
def session(monkeypatch):
    return installed(monkeypatch)


@pytest.fixture
def owner(db):
    return User.objects.create_user("maria", password=PHRASE)


@pytest.fixture
def en_trip(owner):
    return trips.create_trip(owner, language="en", consent=True)


@pytest.fixture
def ru_trip(owner):
    return trips.create_trip(owner, language="ru", consent=True)


# ------------------------------------------------------------------ the screen --


def test_the_screen_asks_the_session_once_and_hands_it_the_callers_trip(session, ru_trip):
    calls = len(session.calls)
    response = page_client(ru_trip.owner).get(page_url(ru_trip))
    assert response.status_code == 200
    assert response["Cache-Control"] == "max-age=0, no-cache, no-store, must-revalidate, private"
    assert [name for name, _given in session.calls[calls:]] == ["interaction"]
    assert session.calls[calls][1]["trip"] == ru_trip.pk


@pytest.mark.parametrize("language", ["en", "ru"])
def test_the_first_screen_is_written_in_the_language_of_the_trip(session, owner, language):
    trip = trips.create_trip(owner, language=language, consent=True)
    response = page_client(owner).get(page_url(trip))
    assert response.status_code == 200
    page = Screen(response.content.decode("utf-8"))
    words = WORDS[language]
    skip = SKIP_WORDS["skip"][language == "ru"]
    step = standin.PLAN[0]

    assert page.said(words["title"], "title")
    assert page.said(step["question"][language], "h1")
    assert page.said(words["eyebrow"], "p", **{"class": "iv-eyebrow"})
    assert page.said(step["progress"][language], "p", **{"class": "iv-strip-stage"})
    # Counts from the plan — and no share of anything.
    assert page.said(words["progress"], "p", **{"class": "iv-progress"})
    assert "progressbar" not in page.html and "<progress" not in page.html
    assert "aria-valuenow" not in page.html

    # Every button of the screen, in the order of the document.
    assert page.buttons() == [
        (None, None, "Sign out"),
        (None, None, words["stop"]),
        (None, None, words["save_text"]),
        (None, None, words["leave"]),
        (None, None, words["continue"]),
        ("status", "skip", skip),
        (None, None, words["save_story"]),
    ]
    assert page.buttons("answer") == [
        (None, None, words["continue"]),
        ("status", "skip", skip),
    ]
    assert page.said(words["back"], "a", href=f"/trips/{trip.id}/")
    assert page.said(words["answers"], "legend")
    assert page.said(words["story"], "summary")
    assert page.said(words["your_story"], "label", **{"for": "iv-story-text"})
    assert page.said(words["save_story"], "button")
    # The screen says it is in the language of the trip, under the header of the site.
    (wrapper,) = [attrs for tag, attrs in page.tags if tag == "div" and "data-iv" in attrs]
    assert wrapper["lang"] == language
    # The question the screen holds: what kept words are placed by.
    assert wrapper.get("data-iv-interaction") == standin.FIRST
    assert f'data-iv-unsaved="{words["unsaved"].format(label="{label}")}"' in page.html
    assert f'data-iv-dropped="{words["dropped"].format(label="{label}")}"' in page.html
    # The guard's text is focused when it appears, not a button of it.
    assert 'id="iv-keep-text" role="status" tabindex="-1"' in page.html


# What a question may do without, and what the page then does without.
LEFT_OUT = ("photos", "story_open", "stopped", "free_text", "skip", "multiple")


class LeavingOut(standin.Session):
    """A session whose interaction holds only what a question cannot do without."""

    def interaction(self, trip):
        shown = super().interaction(trip)
        if shown is None:
            return None
        return {member: value for member, value in shown.items() if member not in LEFT_OUT}


class UnknownSkip(standin.Session):
    """A session whose interaction names a skip the page does not know. The
    real session always shows ``skip`` on every question; an unknown status is
    a defensive state, built here by hand: how the page leaves a status it does
    not know alone, and never sends it, is what this is for."""

    def _shown(self, trip):
        shown = super()._shown(trip)
        shown["skip"] = "finish"
        return shown


def test_what_the_interaction_leaves_out_is_absent_from_the_screen_and_never_an_error(
    owner, en_trip, monkeypatch
):
    session = standin.install(monkeypatch, LeavingOut())
    client = page_client(owner)
    page = screen(en_trip, client)

    assert page.said(standin.PLAN[0]["question"]["en"], "h1")
    assert page.images() == []
    assert not page.said(WORDS["en"]["photos"], "legend")
    assert [button for button in page.buttons() if button[0] == "status"] == []
    assert page.controls("answer", "textarea", "text") == []
    assert page.story() == "closed"
    # One choice is still one choice.
    assert {chip["type"] for chip in page.controls("answer", "input", "option_ids")} == {"radio"}
    # Nothing being shown as stopped, the state is not asked for.
    assert [name for name, _given in session.calls] == ["interaction"]

    chosen = first_choice(page)
    assert send(client, en_trip, "answer", **chosen).status_code == 302
    assert session.stored[-1]["option_ids"] == [chosen["option_ids"]]


@pytest.mark.parametrize("language", ["en", "ru"])
def test_each_screen_holds_the_options_and_the_photos_the_plan_gives_and_nothing_else(
    session, owner, language
):
    """Four screens, one per stage. On each, every option and every photo of
    the whole plan is on the page exactly when it belongs to the current
    question — label by label, in the language of the trip — and no other
    image is on the page at all."""
    trip = trips.create_trip(owner, language=language, consent=True)
    client = page_client(owner)

    for number, step in enumerate(standin.PLAN):
        page = screen(trip, client)
        assert page.said(step["question"][language], "h1")
        # Every option label of the plan is among the words of the page exactly
        # when it is the current question's; every alt text is the alt of an
        # image exactly then.
        alts = {alt for _src, alt in page.images()}
        for other, other_step in enumerate(standin.PLAN):
            here = other == number
            for option in other_step["options"]:
                for tongue, label in option["label"].items():
                    assert (label in page.visible) is (here and tongue == language), label
            for photo in other_step["photos"]:
                for tongue, label in photo["alt"].items():
                    assert (label in alts) is (here and tongue == language), label

        chips = page.controls("answer", "input", "option_ids")
        assert [chip["value"] for chip in chips] == [option["id"] for option in step["options"]]
        assert all(chip["id"] and chip["name"] == "option_ids" for chip in chips)
        if step.get("multiple"):
            assert {chip["type"] for chip in chips} == {"checkbox"}
        else:
            assert {chip["type"] for chip in chips} <= {"radio"}
        for chip, option in zip(chips, step["options"], strict=True):
            assert page.said(option["label"][language], "label", **{"for": chip["id"]})

        photos = page.controls("answer", "input", "asset")
        assert [photo["value"] for photo in photos] == [
            f"asset:{photo['asset']}" for photo in step["photos"]
        ]
        assert {photo["type"] for photo in photos} <= {"radio"}
        assert page.images() == [
            (thumb_of(trip, step, index), photo["alt"][language])
            for index, photo in enumerate(step["photos"])
        ]
        for index, control in enumerate(photos):
            # The label of the choice is the thumbnail itself, with its alt text.
            inner = re.search(rf'<label for="{control["id"]}">(.*?)</label>', page.html, re.S)
            assert inner and inner.group(1).count("<img") == 1
            assert f'src="{thumb_of(trip, step, index)}"' in inner.group(1)
            assert f'alt="{step["photos"][index]["alt"][language]}"' in inner.group(1)
        # A group is named when it is there, and not otherwise.
        assert page.said(WORDS[language]["photos"], "legend") is bool(step["photos"])
        assert page.said(WORDS[language]["answers"], "legend") is bool(step["options"])

        # The secondary choice is the session's one skip — the only status a
        # screen of the real session names — drawn once, on every question.
        assert [button for button in page.buttons() if button[0] == "status"] == [
            ("status", "skip", SKIP_WORDS["skip"][language == "ru"])
        ]
        # A free text is asked for exactly when the plan asks, and never as a duty.
        areas = page.controls("answer", "textarea", "text")
        assert [area["name"] for area in areas] == (["text"] if step.get("free_text") else [])
        assert not [attrs for _tag, attrs in page.tags if "required" in attrs]
        assert page.story() == ("open" if step.get("story_open") else "closed")
        assert (None, None, WORDS[language]["stop"]) in page.buttons("stop")

        chosen = first_choice(page)
        response = send(client, trip, "answer", **chosen)
        assert response.status_code == 302 and response.url == page_url(trip)
        stored = session.stored[-1]
        assert stored["interaction_id"] == step["id"]
        assert stored["question_version"] == step["version"]
        assert stored["expected_revision"] == trip.current_revision

    page = screen(trip, client)
    assert page.said(WORDS[language]["complete"], "h1")
    assert page.said(WORDS[language]["no_more"], "p")
    assert not page.asking() and not page.has("stop")
    assert page.images() == []
    assert page.story() == "open" and page.form("story")


def test_the_hero_chosen_is_the_exact_reference_the_plan_gave(session, en_trip):
    """Stage 3: the photo chosen goes to the session as the reference the plan
    gave it, character for character, and as nothing else."""
    client = page_client(en_trip.owner)
    for _ in range(2):
        answer_something(client, en_trip)
    page = screen(en_trip, client)
    (first, _second, chosen) = page.controls("answer", "input", "asset")
    fields = page.fields("answer")
    response = client.post(page_url(en_trip, "answer"), {**fields, "asset": chosen["value"]})
    assert response.status_code == 302 and response.url == page_url(en_trip)
    stored = session.stored[-1]
    assert stored["function"] == "answer"
    assert stored["asset_id"] == chosen["value"] == standin.asset_ref(standin.PLAN[2], 2)
    assert (stored["option_ids"], stored["text"], stored["status"]) == ([], None, None)
    assert stored["idempotency_key"] == fields["nonce"]
    # The two photos not chosen were not chosen.
    assert [item["asset_id"] for item in session.stored] == [None, None, chosen["value"]]
    assert first["value"] != chosen["value"]


def test_a_free_text_answer_is_sent_exactly_as_it_was_typed(session, ru_trip):
    client = page_client(ru_trip.owner)
    for _ in range(3):
        answer_something(client, ru_trip)
    page = screen(ru_trip, client)
    (area,) = page.controls("answer", "textarea", "text")
    assert area["id"] == "iv-answer-text" and "required" not in area
    typed = "  В комнате было тепло,\nа окно открыто.  "
    response = send(client, ru_trip, "answer", text=typed)
    assert response.status_code == 302
    stored = session.stored[-1]
    assert stored["text"] == typed
    assert (stored["option_ids"], stored["asset_id"], stored["status"]) == ([], None, None)


# ------------------------------------------------------------ leaving a question --


@pytest.mark.parametrize("language", ["en", "ru"])
def test_every_way_to_leave_a_question_is_one_distinct_choice(monkeypatch, owner, language):
    """Skip, unknown, declined, not tried and not applicable are five different
    ways of leaving a question, each stored as its own status — never as an
    answer. However the person leaves it, the screen shows the session's one
    skip — the only status a screen of the real session names — and the press
    is stored as the session stores it: ``skipped`` is the word of a pass."""
    session = installed(monkeypatch, steps=KINDS)
    trip = trips.create_trip(owner, language=language, consent=True)
    client = page_client(owner)
    column = int(language == "ru")
    for kind in standin.SKIPS:
        page = screen(trip, client)
        assert page.buttons("answer") == [
            (None, None, WORDS[language]["continue"]),
            ("status", "skip", SKIP_WORDS["skip"][column]),
        ]
        assert 'name="status"' in page.html
        response = send(client, trip, "answer", status=kind)
        assert response.status_code == 302 and response.url == page_url(trip)
    stored = [item for item in session.stored if item["function"] == "answer"]
    assert [item["status"] for item in stored] == [
        rules.STATUS_OF_SKIP[kind] for kind in standin.SKIPS
    ]
    for item in stored:
        assert (item["option_ids"], item["asset_id"], item["text"]) == ([], None, None)


def test_no_secondary_choice_is_drawn_when_the_plan_offers_none(monkeypatch, en_trip):
    """The real session always shows ``skip`` on every question: it never
    offers a question without a way to leave it. How the page survives an
    interaction without the member at all — a defensive state, built here by
    hand — is that it draws no secondary choice and sends none."""
    standin.install(monkeypatch, LeavingOut())
    page = screen(en_trip, page_client(en_trip.owner))
    assert page.buttons("answer") == [(None, None, WORDS["en"]["continue"])]
    assert 'name="status"' not in page.html
    assert not [button for button in page.buttons() if button[0] == "status"]


def test_an_unknown_skip_status_is_not_drawn_and_not_sent(monkeypatch, session, en_trip):
    """A status the page does not know draws no button and is not the page's
    word to send: the form itself refuses the shape of the request, and the
    session is not asked. The real session always shows ``skip`` on every
    question; an unknown status is a defensive state, built here by hand."""
    standin.install(monkeypatch, UnknownSkip())
    client = page_client(en_trip.owner)
    page = screen(en_trip, client)
    assert page.buttons("answer") == [(None, None, WORDS["en"]["continue"])]
    assert 'name="status"' not in page.html
    fields = page.fields("answer")
    response = client.post(page_url(en_trip, "answer"), {**fields, "status": "finish"})
    assert response.status_code == 302
    assert response.url == page_url(en_trip, "?after=refused")
    assert "answer" not in [name for name, _given in session.calls]


# --------------------------------------------------------------------- the story --


def test_the_story_is_never_required_and_is_reachable_on_every_screen(session, en_trip):
    client = page_client(en_trip.owner)
    page = screen(en_trip, client)
    assert "required" not in page.html
    (area,) = page.controls("story", "textarea", "text")
    assert area["id"] == "iv-story-text"
    assert page.story() == "closed"  # shut while a question is asked, and one step away

    # A question is answered, and the interview stopped, with no story at all.
    assert send(client, en_trip, "answer", option_ids="light").status_code == 302
    assert send(client, en_trip, "stop").status_code == 302
    page = screen(en_trip, client)
    assert page.story() == "open" and page.form("story")
    assert send(client, en_trip, "resume").status_code == 302
    while screen(en_trip, client).asking():
        answer_something(client, en_trip)
    page = screen(en_trip, client)
    assert page.story() == "open" and page.form("story")
    assert not [item for item in session.stored if item["function"] == "story"]


def test_the_story_opens_for_its_own_draft_only(monkeypatch, session, en_trip):
    """A refused answer keeps its words, but the story stays shut — the story
    opens for a story's draft, for the plan, and for what it has to say."""
    client = page_client(en_trip.owner)
    fields = screen(en_trip, client).fields("answer")
    monkeypatch.setattr(services, "answer", refused(unprocessable("invalid_input", "No.", {})))
    response = client.post(page_url(en_trip, "answer"), {**fields, "text": "Words of an answer."})
    assert response.status_code == 422
    page = Screen(response.content.decode("utf-8"))
    assert page.story() == "closed"

    monkeypatch.setattr(services, "story", refused(unprocessable("invalid_input", "No.", {})))
    story_fields = page.fields("story")
    response = client.post(
        page_url(en_trip, "story"), {**story_fields, "text": "Words of a story."}
    )
    assert response.status_code == 422
    page = Screen(response.content.decode("utf-8"))
    assert page.story() == "open"
    assert page.written("textarea", **{"id": "iv-story-text"}) == ["\nWords of a story."]


def test_a_story_is_saved_verbatim_and_the_screen_says_so(session, ru_trip):
    client = page_client(ru_trip.owner)
    story = "  У воды мы сидели до темноты.\n\nВторой абзац — с двумя  пробелами.  "
    response = send(client, ru_trip, "story", text=story)
    assert response.status_code == 302 and response.url == page_url(ru_trip, "?after=saved")
    (kept,) = [item for item in session.stored if item["function"] == "story"]
    assert kept["text"] == story
    assert (kept["topic_ref"], kept["memory_ref"]) == (None, None)
    assert kept["expected_revision"] == ru_trip.current_revision
    page = screen(ru_trip, client, "?after=saved")
    assert page.story() == "open"
    assert page.notices() == [WORDS["ru"]["saved"]]
    # Said once: the next screen does not say it again.
    assert screen(ru_trip, client).notices() == []


def test_an_empty_story_is_no_story_and_is_said_to_be_so(session, en_trip):
    client = page_client(en_trip.owner)
    for nothing in ("", "   \n  "):
        response = send(client, en_trip, "story", text=nothing)
        assert response.status_code == 302
        assert response.url == page_url(en_trip, "?after=empty_story")
        assert screen(en_trip, client, "?after=empty_story").notices() == [
            WORDS["en"]["empty_story"]
        ]
    assert not [item for item in session.stored if item["function"] == "story"]


# ---------------------------------------------------------------- the limits --


@override_settings(MAX_STORY_CHARS=777)
def test_the_length_limits_are_on_the_page(monkeypatch, session, en_trip):
    """Both text fields carry the limit of the revision the trip is in — the
    same snapshot the session checks, not whatever the settings say by then —
    and the hint says it in the language of the trip. The trip is moved to a
    revision made under one limit, and the page says that one: 777."""
    installed(monkeypatch, steps=({**standin.PLAN[0], "free_text": True},))
    client = page_client(en_trip.owner)
    revise(en_trip, 2)
    page = screen(en_trip, client)
    (area,) = page.controls("answer", "textarea", "text")
    assert area.get("maxlength") == "777"
    assert area.get("aria-describedby") == "iv-answer-hint"
    assert page.said(WORDS["en"]["hint"].format(limit="777"), "p", **{"id": "iv-answer-hint"})
    (story_area,) = page.controls("story", "textarea", "text")
    assert story_area.get("maxlength") == "777"
    assert story_area.get("aria-describedby") == "iv-story-hint"
    assert page.said(WORDS["en"]["hint"].format(limit="777"), "p", **{"id": "iv-story-hint"})


@override_settings(MAX_STORY_CHARS=777)
@pytest.mark.parametrize("language", ["en", "ru"])
def test_a_story_one_character_over_the_limit_is_refused_on_the_page(session, owner, language):
    """The form refuses before the session is asked; the words are not
    dropped: they come back once, in their field, with the notice on it. The
    limit is the revision's, made here under 777 — and the notice says 777."""
    trip = trips.create_trip(owner, language=language, consent=True)
    client = page_client(trip.owner)
    revise(trip, 2)
    fields = screen(trip, client).fields("story")
    story = "И" * 778
    response = client.post(page_url(trip, "story"), {**fields, "text": story})
    assert response.status_code == 422
    assert "story" not in [name for name, _given in session.calls]
    page = Screen(response.content.decode("utf-8"))
    assert page.story() == "open"
    assert page.written("textarea", **{"id": "iv-story-text"}) == ["\n" + story]
    assert page.said(
        WORDS[language]["too_long"].format(limit="777"),
        "p",
        **{"class": "iv-field-notice"},
    )
    # There is a fresh key to send it again with.
    assert page.fields("story")["nonce"] != fields["nonce"]


@pytest.mark.parametrize("language", ["en", "ru"])
def test_an_answer_at_the_limit_once_the_invisible_characters_are_out(
    session, owner, language
):
    """Length is the length of what is sent, not of what the browser typed: an
    answer one character over the limit only because of a soft hyphen is at
    the limit once the page takes the invisible characters out — it is
    stored, never refused as too long."""
    trip = trips.create_trip(owner, language=language, consent=True)
    client = page_client(trip.owner)
    for _ in range(3):
        answer_something(client, trip)
    limit = trips.limits_of(trip).max_story_chars
    typed = "С" * limit + "\u00ad"
    response = send(client, trip, "answer", text=typed)
    assert response.status_code == 302 and response.url == page_url(trip, "?note=stripped")
    assert session.stored[-1]["text"] == "С" * limit


def test_a_story_at_the_limit_with_line_breaks_is_saved_with_lf(session, ru_trip):
    """A line break the browser types as CRLF is two characters of what was
    typed, but the text the session keeps has LF alone: a story that is at
    the limit once the line breaks are turned to LF is saved, with the LF —
    never refused as one over the limit."""
    client = page_client(ru_trip.owner)
    fields = screen(ru_trip, client).fields("story")
    limit = trips.limits_of(ru_trip).max_story_chars
    typed = "С" * (limit - 2) + "\r\n" + "С"
    response = client.post(page_url(ru_trip, "story"), {**fields, "text": typed})
    assert response.status_code == 302
    assert response.url == page_url(ru_trip, "?after=saved")
    (told,) = [item for item in session.stored if item["function"] == "story"]
    assert told["text"] == "С" * (limit - 2) + "\n" + "С"


@pytest.mark.parametrize("language", ["en", "ru"])
def test_a_story_the_session_refuses_as_too_long_says_the_limit(
    monkeypatch, session, owner, language
):
    """The session refuses a story as too long — a defensive state, built
    here by hand (the page's own check has let the words through, since what
    is sent is at the limit once the invisible characters are out). It is
    said on the field with the limit, as the page's own refusal says it —
    never as "check it and try again"."""
    trip = trips.create_trip(owner, language=language, consent=True)
    client = page_client(trip.owner)
    limit = trips.limits_of(trip).max_story_chars
    monkeypatch.setattr(
        services,
        "story",
        refused(
            unprocessable(
                "invalid_input", "Too long for a story.", {"text": ["Too long for a story."]}
            )
        ),
    )
    fields = screen(trip, client).fields("story")
    response = client.post(page_url(trip, "story"), {**fields, "text": "С" * limit + "\u00ad"})
    assert response.status_code == 422
    page = Screen(response.content.decode("utf-8"))
    assert page.notices() == [WORDS[language]["story_not_saved"]]
    assert page.said(
        WORDS[language]["too_long"].format(limit=limit_of(trip, language)),
        "p",
        **{"class": "iv-field-notice"},
    )
    assert not [item for item in session.stored if item["function"] == "story"]


# ------------------------------------------------------- what nobody sees --


@pytest.mark.parametrize("language", ["en", "ru"])
def test_invisible_characters_are_removed_and_the_screen_says_so(session, owner, language):
    """A soft hyphen, a zero-width space and a control character a person
    can neither see nor remove: the page takes them out before anything is
    sent — the session's text rules refuse them all — stores the words as
    they look, and says so once."""
    trip = trips.create_trip(owner, language=language, consent=True)
    client = page_client(trip.owner)
    for _ in range(3):
        answer_something(client, trip)
    typed = "Пусть будет" + "\u00ad" + "тепло" + "\u200b" + " и тихо" + "\u0007" + "."
    response = send(client, trip, "answer", text=typed)
    assert response.status_code == 302
    assert response.url == page_url(trip, "?note=stripped")
    assert session.stored[-1]["text"] == "Пусть будеттепло и тихо."
    page = landed(client, trip, response)
    assert page.notices() == [WORDS[language]["stripped"]]

    fields = page.fields("story")
    response = client.post(
        page_url(trip, "story"),
        {**fields, "text": "У воды" + "\u200b" + "мы сидели" + "\u00ad" + " до темноты."},
    )
    assert response.status_code == 302
    assert response.url == page_url(trip, "?after=saved&note=stripped")
    page = landed(client, trip, response)
    # Said inside the story notice, where the saved confirmation is.
    assert page.notices() == [f"{WORDS[language]['saved']} {WORDS[language]['stripped']}"]
    (told,) = [item for item in session.stored if item["function"] == "story"]
    assert told["text"] == "У водымы сидели до темноты."


@pytest.mark.parametrize("language", ["en", "ru"])
def test_a_refused_answer_with_invisible_characters_says_they_were_removed(
    monkeypatch, session, owner, language
):
    """The sentence of the removed characters is said on a refusal too: the
    session refuses an answer whose words held a soft hyphen, and the screen
    that comes back with the words says both — what was refused, and what the
    page did with the text before it sent it."""
    trip = trips.create_trip(owner, language=language, consent=True)
    client = page_client(trip.owner)
    for _ in range(3):
        answer_something(client, trip)
    monkeypatch.setattr(
        services,
        "answer",
        refused(
            unprocessable(
                "invalid_input", standin.NOT_OFFERED, {"option_ids": [standin.NOT_OFFERED]}
            )
        ),
    )
    response = send(client, trip, "answer", text="Уютно" + "\u00ad" + " и тепло.")
    assert response.status_code == 422
    page = Screen(response.content.decode("utf-8"))
    assert page.notices() == [f"{WORDS[language]['invalid']} {WORDS[language]['stripped']}"]
    assert page.written("textarea", **{"id": "iv-answer-text"}) == ["\nУютно и тепло."]


@pytest.mark.parametrize("language", ["en", "ru"])
def test_an_option_that_cannot_be_stored_is_the_sentence_of_invalid(
    monkeypatch, session, owner, language
):
    """The session's ``invalid_contract`` — an option that cannot be stored as
    the plan wrote it — is said by the sentence of ``invalid``, in the
    language of the trip: nothing was stored, and the choice is to be made
    again. Never the generic could-not-be-saved."""
    trip = trips.create_trip(owner, language=language, consent=True)
    client = page_client(trip.owner)
    monkeypatch.setattr(
        services,
        "answer",
        refused(
            ApiError(
                "invalid_contract",
                "This option cannot be stored as the plan wrote it. "
                "Choose another answer, or skip.",
                422,
                {
                    "option_id": "light",
                    "problems": [{"member": "text", "problem": "void"}],
                },
            )
        ),
    )
    response = send(client, trip, "answer", option_ids="light")
    assert response.status_code == 302
    assert landed(client, trip, response).notices() == [WORDS[language]["invalid"]]
    assert not session.stored


def test_a_text_the_eye_can_read_is_sent_as_typed(session, en_trip):
    client = page_client(en_trip.owner)
    for _ in range(3):
        answer_something(client, en_trip)
    typed = "  The room was warm\nand the window open.  "
    response = send(client, en_trip, "answer", text=typed)
    assert response.status_code == 302 and response.url == page_url(en_trip)
    assert session.stored[-1]["text"] == typed


def test_a_text_of_invisible_characters_alone_is_an_empty_answer(session, en_trip):
    """Characters nobody can see are no answer and no story. An answer of
    nothing but them holds nothing after the page takes them out: what is left
    is sent, and the session says it is empty; a story of them alone is
    refused by the form itself, as the empty story it is."""
    client = page_client(en_trip.owner)
    fields = screen(en_trip, client).fields("answer")
    response = client.post(page_url(en_trip, "answer"), {**fields, "text": "\u00ad\u200b\u0007"})
    assert response.status_code == 302
    assert response.url == page_url(en_trip, "?after=invalid")
    assert "answer" in [name for name, _given in session.calls]
    assert not session.stored

    fields = screen(en_trip, client).fields("story")
    response = client.post(page_url(en_trip, "story"), {**fields, "text": "\u00ad\u200b"})
    assert response.status_code == 302
    assert response.url == page_url(en_trip, "?after=empty_story")
    assert not [item for item in session.stored if item["function"] == "story"]


# ------------------------------------------------------ a context-only stage --


@pytest.mark.parametrize("language", ["en", "ru"])
def test_a_context_only_stage_says_so_next_to_its_photos(monkeypatch, owner, language):
    """The plan's flag is on the screen, next to the photos: a photo there
    places the part of the trip in its context, and leads no theme. The hero
    of the stand-in's plan carries no flag, so the test gives the flag a step
    of its own: the flagged stage says the line next to its photos, once; the
    plan's own hero, without the flag, says nothing."""
    trip = trips.create_trip(owner, language=language, consent=True)
    client = page_client(trip.owner)
    installed(monkeypatch, steps=standin.PLAN)
    answer_something(client, trip)
    answer_something(client, trip)
    page = screen(trip, client)
    assert not page.said(WORDS[language]["for_context"], "p", **{"class": "iv-context"})
    installed(monkeypatch, steps=({**standin.PLAN[2], "context_only": True},))
    page = screen(trip, client)
    assert page.said(WORDS[language]["for_context"], "p", **{"class": "iv-context"})
    lines = page.written("p", **{"class": "iv-context"})
    assert [" ".join(line.split()) for line in lines] == [WORDS[language]["for_context"]]


@pytest.mark.parametrize("language", ["en", "ru"])
def test_the_context_words_are_said_once_when_the_stage_label_names_the_flag(
    monkeypatch, owner, language
):
    """The real session names a context-only stage "A photo for context"
    (its ``stage_label``, as the eyebrow says it): the line next to the
    photos says what the flag means, in other words — the words of the
    eyebrow are not said a second time. The hero of the stand-in's plan
    carries no flag, so the test gives the flag to a step of its own."""
    label = {"en": "A photo for context", "ru": "Фото для контекста"}[language]
    step = {
        **standin.PLAN[2],
        "id": "00000000-0000-4000-8000-000000000030",
        "label": {"en": label, "ru": label},
        "context_only": True,
    }
    installed(monkeypatch, steps=[step])
    trip = trips.create_trip(owner, language=language, consent=True)
    client = page_client(trip.owner)
    page = screen(trip, client)
    # The eyebrow says the stage label, once.
    assert page.said(f"{'Этап' if language == 'ru' else 'Stage'} 3 · {label}", "p")
    # The line next to the photos says the meaning — once, and not the label.
    lines = page.written("p", **{"class": "iv-context"})
    assert [" ".join(line.split()) for line in lines] == [WORDS[language]["for_context"]]
    assert WORDS[language]["for_context"] != label


# ------------------------------------------------ the words said in russian --


@override_settings(MAX_STORY_CHARS=777)
def test_the_other_strings_are_asserted_in_russian_too(monkeypatch, session, owner):
    """``not_resumed``, the words to copy, the hint of the limits and the
    lead of the waiting screen — each in the language of the trip. The hint
    is the limit of the revision, made here under 777: it says 777."""
    trip = trips.create_trip(owner, language="ru", consent=True)
    client = page_client(trip.owner)
    words = WORDS["ru"]
    revise(trip, 2)

    # A refused resume on a screen that does not run: the stopped one.
    assert send(client, trip, "stop").status_code == 302
    response = client.get(page_url(trip, "?after=not_resumed"))
    assert response.status_code == 200
    assert Screen(response.content.decode("utf-8")).notices() == [words["not_resumed"]]

    # The words of a refused answer whose question has moved on.
    session.stopped = False
    for _ in range(2):
        answer_something(client, trip)
    old = screen(trip, client).fields("answer")
    answer_something(client, trip)
    typed = "Слова, которые не ушли."
    response = client.post(page_url(trip, "answer"), {**old, "nonce": fresh_nonce(), "text": typed})
    assert response.status_code == 409
    page = Screen(response.content.decode("utf-8"))
    assert page.said(words["unsent"], "p")
    assert page.written("div", **{"class": "iv-unsent"}) == [typed]

    # The hint of the limits — the revision's, said as the number it holds.
    assert page.said(words["hint"].format(limit="777"), "p", **{"id": "iv-story-hint"})

    # The lead of the waiting screen, from a state that says not begun.
    monkeypatch.setattr(services, "interaction", lambda trip: None)
    monkeypatch.setattr(
        services,
        "state",
        lambda trip: {
            "stopped": False,
            "finished": False,
            "resume_allowed": False,
            "progress": {"answered": 0, "remaining": 0, "stage": ""},
            "revision": 1,
        },
    )
    response = client.get(page_url(trip))
    assert response.status_code == 200
    page = Screen(response.content.decode("utf-8"))
    assert page.said(words["waiting"], "h1")
    assert page.said(words["not_yet"], "p")


def test_a_story_after_stop_is_saved_and_does_not_resume_the_interview(session, en_trip):
    client = page_client(en_trip.owner)
    assert send(client, en_trip, "stop").status_code == 302
    response = send(client, en_trip, "story", text="A story told while stopped.")
    assert response.status_code == 302
    assert session.stopped is True
    page = screen(en_trip, client, "?after=saved")
    assert page.said(WORDS["en"]["stopped"], "h1")
    assert page.notices() == [WORDS["en"]["saved"]]
    assert page.buttons("resume") == [(None, None, WORDS["en"]["resume"])]


def test_a_refused_story_comes_back_with_its_text_still_in_the_form(monkeypatch, session, ru_trip):
    real = services.story
    monkeypatch.setattr(
        services, "story", refused(unprocessable("invalid_input", "Too long for a story.", {}))
    )
    client = page_client(ru_trip.owner)
    fields = screen(ru_trip, client).fields("story")
    story = '  Текст, который сервер не принял:\nвторая строка <в угловых скобках> & "кавычки" '
    response = client.post(page_url(ru_trip, "story"), {**fields, "text": story})
    assert response.status_code == 422
    page = Screen(response.content.decode("utf-8"))
    assert page.story() == "open"
    assert page.said(WORDS["ru"]["story_not_saved"], "p")
    assert "Too long" not in page.html  # the message of the service is not the page's
    assert page.written("textarea", **{"id": "iv-story-text"}) == ["\n" + story]
    # The text is there to be sent again, under a new key.
    again = page.fields("story")
    assert again["nonce"] != fields["nonce"] and again["revision"] == fields["revision"]
    assert page.said(WORDS["ru"]["stop"], "button")

    # And once the session takes it, that is the story — as typed.
    monkeypatch.setattr(services, "story", real)
    assert send(client, ru_trip, "story", text=story).status_code == 302
    assert [item["text"] for item in session.stored if item["function"] == "story"] == [story]


# -------------------------------------------------------------- stop and resume --


def test_stop_shows_the_state_and_keeps_every_answer_and_resume_goes_on(session, en_trip):
    client = page_client(en_trip.owner)
    answer_something(client, en_trip)
    answered = [dict(item) for item in session.stored]
    current = screen(en_trip, client).fields("answer")["interaction_id"]

    response = send(client, en_trip, "stop")
    assert response.status_code == 302 and response.url == page_url(en_trip)
    assert session.calls[-1] == ("stop", {"trip": en_trip.pk, "expected_revision": 1})
    page = screen(en_trip, client)
    assert page.said(WORDS["en"]["stopped"], "h1")
    assert page.said(WORDS["en"]["kept"], "p", **{"class": "iv-lead"})
    assert not page.asking() and not page.has("stop")
    assert page.buttons("resume") == [(None, None, WORDS["en"]["resume"])]
    assert page.story() == "open"
    # Nothing lost, nothing added.
    assert [dict(item) for item in session.stored] == answered

    response = send(client, en_trip, "resume")
    assert response.status_code == 302 and response.url == page_url(en_trip)
    assert session.calls[-1] == ("resume", {"trip": en_trip.pk, "expected_revision": 1})
    page = screen(en_trip, client)
    assert page.asking()
    assert page.fields("answer")["interaction_id"] == current
    assert (None, None, WORDS["en"]["stop"]) in page.buttons("stop")


def test_an_interview_that_may_not_be_resumed_says_so_and_offers_no_resume(monkeypatch, ru_trip):
    installed(monkeypatch, resume_allowed=False)
    client = page_client(ru_trip.owner)
    assert send(client, ru_trip, "stop").status_code == 302
    page = screen(ru_trip, client)
    assert page.said(WORDS["ru"]["cannot"], "p", **{"class": "iv-lead"})
    assert not page.has("resume")


def test_a_resume_the_session_refuses_for_now_is_said_by_its_own_sentence(monkeypatch, en_trip):
    """The session refuses to resume what may not be resumed now (409
    ``conflict``, ``not_allowed_now``): the screen says that — the questions
    are not ready — and neither the trip-changed sentence nor "did not
    resume"."""
    installed(monkeypatch, resume_allowed=False)
    client = page_client(en_trip.owner)
    assert send(client, en_trip, "stop").status_code == 302
    token = csrf(client)
    response = client.post(page_url(en_trip, "resume"), {"revision": "1"}, HTTP_X_CSRFTOKEN=token)
    assert response.status_code == 302
    assert response.url == page_url(en_trip, "?after=cannot_now")
    page = landed(client, en_trip, response)
    assert page.notices() == [WORDS["en"]["cannot_now"]]
    assert page.said(WORDS["en"]["stopped"], "h1") and not page.has("resume")


def test_a_refused_stop_or_resume_comes_back_to_the_screen_with_a_notice(session, en_trip):
    client = page_client(en_trip.owner)
    # A stop sent from a screen the trip has left behind: said by the
    # refusal's own sentence — the trip changed, not "did not stop".
    stale = {**screen(en_trip, client).fields("stop"), "revision": "99"}
    response = client.post(page_url(en_trip, "stop"), stale)
    assert response.status_code == 302
    assert response.url == page_url(en_trip, "?after=conflict")
    assert not session.stopped
    page = landed(client, en_trip, response)
    assert page.notices() == [WORDS["en"]["conflict"]]
    assert page.asking() and page.has("stop")

    assert send(client, en_trip, "stop").status_code == 302
    resume = screen(en_trip, client).fields("resume")
    assert client.post(page_url(en_trip, "resume"), resume).status_code == 302
    # The same form sent again: the interview runs, and is not resumed twice.
    # On a screen that runs, the truth is that there was nothing to resume.
    again = client.post(page_url(en_trip, "resume"), resume)
    assert again.status_code == 302
    assert again.url == page_url(en_trip, "?after=not_resumed")
    page = landed(client, en_trip, again)
    assert page.asking()
    assert page.notices() == [WORDS["en"]["running"]]


def test_a_resume_posted_on_a_finished_interview_changes_nothing_and_says_so(session, en_trip):
    """A finished interview has no resume form; posted at its route all the
    same, the resume is refused, and the finished screen says so."""
    client = page_client(en_trip.owner)
    while screen(en_trip, client).asking():
        answer_something(client, en_trip)
    page = screen(en_trip, client)
    assert page.said(WORDS["en"]["complete"], "h1")
    assert not page.has("resume") and not page.has("stop")
    token = csrf(client)
    response = client.post(page_url(en_trip, "resume"), {"revision": "1"}, HTTP_X_CSRFTOKEN=token)
    assert response.status_code == 302
    assert response.url == page_url(en_trip, "?after=not_resumed")
    page = landed(client, en_trip, response)
    assert page.said(WORDS["en"]["complete"], "h1")
    assert page.notices() == [WORDS["en"]["not_resumed"]]
    assert not session.stopped


# ------------------------------------------------------------- the barriers --


@pytest.mark.parametrize("code", sorted(BARRIER_NOTICES))
@pytest.mark.parametrize("source", ["interaction", "state"])
@pytest.mark.parametrize("language", ["en", "ru"])
def test_a_barrier_of_the_session_is_the_waiting_screen_saying_why(
    monkeypatch, owner, language, source, code, caplog
):
    """Any other 4xx of a read is a barrier (ADR-0041): the waiting screen,
    with the notice the code is given, answered 409 — never a 500 page, and
    no line in the log. What is said is the page's own, in the language of
    the trip; the words of the session are not the page's."""
    status = 429 if code == "throttled" else 409
    error = ApiError(code, "The words of the session itself.", status)
    installed(monkeypatch)
    if source == "interaction":
        monkeypatch.setattr(services, "interaction", refused(error))
    else:
        monkeypatch.setattr(services, "interaction", lambda trip: None)
        monkeypatch.setattr(services, "state", refused(error))
    trip = trips.create_trip(owner, language=language, consent=True)
    client = page_client(trip.owner)
    with caplog.at_level(logging.ERROR, logger="django.request"):
        response = client.get(page_url(trip))
    assert response.status_code == 409
    page = Screen(response.content.decode("utf-8"))
    assert page.said(WORDS[language]["waiting"], "h1")
    assert page.notices() == [WORDS[language][BARRIER_NOTICES[code]]]
    assert "The words of the session itself" not in page.html
    assert page.said(WORDS[language]["again"], "a", href=page_url(trip))
    assert page.said(WORDS[language]["back"], "a", href=f"/trips/{trip.id}/")
    assert not page.asking() and not page.has("stop") and not page.has("resume")
    assert page.story() == "open"
    assert not [record for record in caplog.records if record.name == "django.request"]


def test_each_command_lands_on_the_barrier_screen_after_its_redirect(monkeypatch, en_trip):
    """The four commands are POSTs; what they come back to is a GET of the
    same screen, and that GET answers the barrier: the waiting screen, 409.
    The forms are read while the interview still shows a question — behind
    the barrier there are none."""
    client = page_client(en_trip.owner)
    installed(monkeypatch)  # a running interview, to read the forms from
    choice = first_choice(screen(en_trip, client))
    forms = {
        command: screen(en_trip, client).fields(command) for command in ("answer", "story", "stop")
    }
    # The resume form is on the stopped screen alone: stop, read it, go back.
    assert send(client, en_trip, "stop").status_code == 302
    forms["resume"] = screen(en_trip, client).fields("resume")
    assert send(client, en_trip, "resume").status_code == 302
    installed(monkeypatch, barrier="plan_stale")
    for command in PAGE_ROUTES[1:]:
        if command == "answer":
            given = {**forms[command], **choice}
        elif command == "story":
            given = {**forms[command], "text": "A story told against a barrier."}
        else:
            given = forms[command]
        response = client.post(page_url(en_trip, command), given)
        assert response.status_code == 302, command
        page = follow(client, en_trip, response, status=409)
        assert page.said(WORDS["en"]["waiting"], "h1"), command
        assert not page.asking() and not page.has("stop"), command
        if command != "story":
            assert page.notices() == [WORDS["en"]["replanning"]], command


# ------------------------------------------------------------- a second press --


@pytest.mark.parametrize("replay", ["replay", "conflict"])
def test_a_second_press_of_the_same_form_stores_once(monkeypatch, en_trip, replay):
    """The hidden nonce is the idempotency key. The second POST reaches the
    session, which answers it as a replay or as a 409; either way one answer
    is stored and the screen shows where the interview is. The real session
    answers the same key with the same body as a replay — a 409 for it is a
    divergence the contract allows a service, a defensive state a screen of
    the page survives."""
    session = installed(monkeypatch, replay=replay)
    client = page_client(en_trip.owner)
    fields = screen(en_trip, client).fields("answer")
    first = client.post(page_url(en_trip, "answer"), {**fields, "option_ids": "light"})
    again = client.post(page_url(en_trip, "answer"), {**fields, "option_ids": "light"})
    assert first.status_code == 302 and first.url == page_url(en_trip)
    assert again.status_code == 302
    assert again.url == (
        page_url(en_trip) if replay == "replay" else page_url(en_trip, "?after=conflict")
    )
    assert len(session.stored) == 1
    assert [name for name, _given in session.calls].count("answer") == 2
    page = landed(client, en_trip, again)
    assert page.fields("answer")["interaction_id"] == standin.SECOND
    assert page.notices() == ([WORDS["en"]["conflict"]] if replay == "conflict" else [])


def test_a_second_press_of_the_story_form_saves_one_story(session, en_trip):
    client = page_client(en_trip.owner)
    fields = screen(en_trip, client).fields("story")
    for _ in range(2):
        response = client.post(page_url(en_trip, "story"), {**fields, "text": "Told once."})
        assert response.status_code == 302 and response.url == page_url(en_trip, "?after=saved")
    assert [item["text"] for item in session.stored if item["function"] == "story"] == [
        "Told once."
    ]


def test_the_same_key_with_another_body_is_a_conflict_and_stores_nothing(session, en_trip):
    client = page_client(en_trip.owner)
    fields = screen(en_trip, client).fields("answer")
    client.post(page_url(en_trip, "answer"), {**fields, "option_ids": "light"})
    response = client.post(page_url(en_trip, "answer"), {**fields, "option_ids": "walks"})
    assert response.status_code == 302
    assert response.url == page_url(en_trip, "?after=conflict")
    assert [item["option_ids"] for item in session.stored] == [["light"]]


def test_every_form_that_stores_something_has_its_own_nonce_and_every_screen_its_own(
    session, ru_trip
):
    """The nonce of a form is the idempotency key of its command: one per form
    that stores something, new on every screen. ``stop`` takes no key in the
    contract, so its form carries none."""
    client = page_client(ru_trip.owner)
    first = screen(ru_trip, client)
    second = screen(ru_trip, client)
    keys = {first.fields(command)["nonce"] for command in ("answer", "story")}
    assert len(keys) == 2
    assert all(len(key) >= 16 for key in keys)
    assert "nonce" not in first.fields("stop")
    for command in ("answer", "story"):
        assert second.fields(command)["nonce"] not in keys
    # The nonce of a form is the idempotency key of its command.
    fields = second.fields("story")
    client.post(page_url(ru_trip, "story"), {**fields, "text": "Первая история."})
    (kept,) = [item for item in session.stored if item["function"] == "story"]
    assert kept["idempotency_key"] == fields["nonce"]


# ------------------------------------------------------------------ refusals --


@pytest.mark.parametrize("language", ["en", "ru"])
def test_an_unknown_choice_is_refused_and_the_screen_says_so(session, owner, language):
    trip = trips.create_trip(owner, language=language, consent=True)
    client = page_client(owner)
    response = send(client, trip, "answer", option_ids="made-up-by-the-browser")
    assert response.status_code == 302
    assert response.url == page_url(trip, "?after=invalid")
    assert not session.stored
    page = landed(client, trip, response)
    assert page.notices() == [WORDS[language]["invalid"]]
    assert page.fields("answer")["interaction_id"] == standin.FIRST  # the same question


def test_a_screen_with_nothing_chosen_is_refused_by_the_session(session, en_trip):
    """An answer with nothing in it is refused where the contract refuses it —
    in the session, whose word the page says: nothing is asked of a screen it
    cannot answer, nothing is stored, and the calm notice is all that comes
    back."""
    client = page_client(en_trip.owner)
    response = send(client, en_trip, "answer")
    assert response.status_code == 302
    assert response.url == page_url(en_trip, "?after=invalid")
    assert "answer" in [name for name, _given in session.calls]
    assert not session.stored
    assert landed(client, en_trip, response).notices() == [WORDS["en"]["invalid"]]


# ------------------------------------------------------- one kind per answer --


@pytest.mark.parametrize(
    ("walked", "extra", "where"),
    [
        (3, {"status": "declined", "text": "Words sent beside a skip."}, "field"),
        (0, {"option_ids": "light", "status": "skip"}, "redirect"),
        (0, {"option_ids": "light", "text": "Words sent beside a chip."}, "unsent"),
        (
            2,
            {"asset": standin.asset_ref(standin.PLAN[2]), "text": "Words beside a photo."},
            "unsent",
        ),
        (0, {"option_ids": "light", "asset": standin.asset_ref(standin.PLAN[2])}, "redirect"),
        (2, {"status": "not_applicable", "asset": standin.asset_ref(standin.PLAN[2])}, "redirect"),
    ],
    ids=["skip+text", "chip+skip", "chip+text", "photo+text", "chip+photo", "skip+photo"],
)
def test_an_answer_of_two_kinds_is_refused_by_the_session(
    session, en_trip, walked, extra, where
):
    """One kind per answer (spec/01) is the session's own rule, not the
    form's: a second kind sent beside the one that was chosen reaches the
    session, which refuses it, naming what was sent besides — and the page
    says the refusal in its own words. Typed words are not thrown away: they
    come back once — in their field where the question asks for one, said to
    be copied where it does not."""
    client = page_client(en_trip.owner)
    for _ in range(walked):
        answer_something(client, en_trip)
    fields = screen(en_trip, client).fields("answer")
    before = len(session.calls)
    response = client.post(page_url(en_trip, "answer"), {**fields, **extra})
    # The refusal is the session's: it was asked, and stored nothing of it.
    assert "answer" in [name for name, _given in session.calls[before:]]
    assert len(session.stored) == walked
    assert response.status_code == (422 if where != "redirect" else 302)
    if where == "redirect":
        assert response.url == page_url(en_trip, "?after=invalid")
        assert landed(client, en_trip, response).notices() == [WORDS["en"]["invalid"]]
        return
    page = Screen(response.content.decode("utf-8"))
    said = WORDS["en"]["invalid"]
    if where == "unsent":
        said = f"{said} {WORDS['en']['unsent']} {extra['text']}"
    assert page.notices() == [said]
    # The same question, under a fresh key to send it again.
    assert page.fields("answer")["interaction_id"] == fields["interaction_id"]
    assert page.fields("answer")["nonce"] != fields["nonce"]
    if where == "field":
        assert page.written("textarea", **{"id": "iv-answer-text"}) == ["\n" + extra["text"]]
        assert page.written("div", **{"class": "iv-unsent"}) == []
    else:
        assert page.written("textarea", **{"id": "iv-answer-text"}) == []
        assert page.written("div", **{"class": "iv-unsent"}) == [extra["text"]]


def test_a_stale_question_comes_back_as_the_current_one_with_a_calm_notice(session, en_trip):
    client = page_client(en_trip.owner)
    old = screen(en_trip, client).fields("answer")
    assert send(client, en_trip, "answer", option_ids="light").status_code == 302
    # The old screen under a new key — another tab, a reload: it is stale.
    response = client.post(
        page_url(en_trip, "answer"), {**old, "nonce": fresh_nonce(), "option_ids": "walks"}
    )
    assert response.status_code == 302 and response.url == page_url(en_trip, "?after=stale")
    page = landed(client, en_trip, response)
    assert page.notices() == [WORDS["en"]["stale"]]
    assert page.fields("answer")["interaction_id"] == standin.SECOND
    assert [item["option_ids"] for item in session.stored] == [["light"]]


def test_a_stale_version_of_the_question_is_the_same_calm_notice(session, en_trip):
    client = page_client(en_trip.owner)
    old = screen(en_trip, client).fields("answer") | {"question_version": "9"}
    response = client.post(page_url(en_trip, "answer"), {**old, "option_ids": "light"})
    assert response.url == page_url(en_trip, "?after=stale")
    assert not session.stored


def test_an_answer_for_a_stopped_interview_is_the_stopped_screen_with_a_notice(session, en_trip):
    client = page_client(en_trip.owner)
    old = screen(en_trip, client).fields("answer")
    session.stopped = True  # stopped in another tab
    response = client.post(page_url(en_trip, "answer"), {**old, "option_ids": "light"})
    assert response.url == page_url(en_trip, "?after=stopped")
    page = landed(client, en_trip, response)
    assert page.notices() == [WORDS["en"]["stopped_notice"]]
    assert page.said(WORDS["en"]["stopped"], "h1")
    assert not page.asking() and not session.stored


def test_a_trip_that_changed_under_the_screen_is_a_calm_notice(session, en_trip):
    client = page_client(en_trip.owner)
    old = screen(en_trip, client).fields("answer")
    revise(en_trip, 2)
    response = client.post(page_url(en_trip, "answer"), {**old, "option_ids": "light"})
    assert response.url == page_url(en_trip, "?after=conflict")
    page = landed(client, en_trip, response)
    assert page.notices() == [WORDS["en"]["conflict"]]
    assert page.fields("answer")["interaction_id"] == standin.FIRST
    assert page.fields("answer")["revision"] == "2"
    assert not session.stored


def test_the_words_of_a_refused_answer_are_not_lost(monkeypatch, session, en_trip):
    client = page_client(en_trip.owner)
    for _ in range(3):
        answer_something(client, en_trip)
    real = services.answer
    monkeypatch.setattr(services, "answer", refused(unprocessable("invalid_input", "No.", {})))
    typed = "  The room was warm\nand the window open.  "
    response = send(client, en_trip, "answer", text=typed)
    assert response.status_code == 422
    page = Screen(response.content.decode("utf-8"))
    assert page.said(WORDS["en"]["invalid"], "p") and "No." not in page.html
    # The same question, and the words still in its field, as typed.
    assert page.fields("answer")["interaction_id"] == standin.FOURTH
    assert page.written("textarea", **{"id": "iv-answer-text"}) == ["\n" + typed]
    assert len(session.stored) == 3
    held = page.fields("answer")

    # The question answered elsewhere in the meantime: its words are shown unsaved, to copy.
    monkeypatch.setattr(services, "answer", real)
    answer_something(client, en_trip)
    response = client.post(
        page_url(en_trip, "answer"), {**held, "nonce": fresh_nonce(), "text": typed}
    )
    assert response.status_code == 409
    page = Screen(response.content.decode("utf-8"))
    assert page.said(WORDS["en"]["stale"], "p")
    assert page.said(WORDS["en"]["unsent"], "p")
    assert page.written("div", **{"class": "iv-unsent"}) == [typed]
    assert page.written("textarea", **{"id": "iv-answer-text"}) == []


def test_a_429_of_an_answer_is_said_in_the_page_s_own_words(monkeypatch, session, en_trip):
    monkeypatch.setattr(
        services, "answer", refused(ApiError("throttled", "The words of the session itself.", 429))
    )
    client = page_client(en_trip.owner)
    response = send(client, en_trip, "answer", option_ids="light")
    assert response.status_code == 302
    assert response.url == page_url(en_trip, "?after=busy")
    page = landed(client, en_trip, response)
    assert page.notices() == [WORDS["en"]["busy"]]
    assert page.asking() and not session.stored


def test_a_429_of_a_command_still_says_what_the_command_did_not_do(monkeypatch, session, en_trip):
    """A stop refused for another reason than the state of the interview
    still says the one thing that is true of every refusal: it did not stop."""
    monkeypatch.setattr(
        services, "stop", refused(ApiError("throttled", "The words of the session itself.", 429))
    )
    client = page_client(en_trip.owner)
    response = send(client, en_trip, "stop")
    assert response.status_code == 302
    assert response.url == page_url(en_trip, "?after=not_stopped")
    page = landed(client, en_trip, response)
    assert page.notices() == [WORDS["en"]["not_stopped"]]
    assert not session.stopped


def test_a_refused_answer_over_a_barrier_is_the_waiting_screen_with_the_words_to_copy(
    monkeypatch, session, en_trip, caplog
):
    """A refused answer whose screen is itself behind a barrier: the words
    are not lost to the barrier either — they are shown once, to be copied,
    and the GET is answered 409, with no line in the log."""
    client = page_client(en_trip.owner)
    for _ in range(3):
        answer_something(client, en_trip)
    fields = screen(en_trip, client).fields("answer")
    monkeypatch.setattr(
        services, "answer", refused(ApiError("stopped", "The interview is stopped.", 409))
    )
    monkeypatch.setattr(services, "interaction", refused(ApiError("plan_stale", "Not ready.", 409)))
    typed = "Words the barrier must not bury."
    with caplog.at_level(logging.ERROR, logger="django.request"):
        response = client.post(page_url(en_trip, "answer"), {**fields, "text": typed})
    assert response.status_code == 409
    page = Screen(response.content.decode("utf-8"))
    assert page.said(WORDS["en"]["waiting"], "h1")
    assert page.notices() == [
        f"{WORDS['en']['replanning']} {WORDS['en']['unsent']} {typed}",
    ]
    assert page.written("div", **{"class": "iv-unsent"}) == [typed]
    assert not [record for record in caplog.records if record.name == "django.request"]


def test_a_refused_story_over_a_barrier_is_the_waiting_screen_with_its_text(
    monkeypatch, session, en_trip
):
    client = page_client(en_trip.owner)
    fields = screen(en_trip, client).fields("story")
    monkeypatch.setattr(services, "story", refused(unprocessable("invalid_input", "No.", {})))
    monkeypatch.setattr(
        services,
        "interaction",
        refused(ApiError("analysis_incomplete", "Not ready.", 409)),
    )
    typed = "A story the barrier must not bury."
    response = client.post(page_url(en_trip, "story"), {**fields, "text": typed})
    assert response.status_code == 409
    page = Screen(response.content.decode("utf-8"))
    assert page.said(WORDS["en"]["waiting"], "h1")
    # The barrier is said above the screen; the story's refusal is said
    # inside the story, where the text still stands.
    assert page.notices() == [WORDS["en"]["not_analysed"], WORDS["en"]["story_not_saved"]]
    assert page.written("textarea", **{"id": "iv-story-text"}) == ["\n" + typed]


# ----------------------------------------------------------- what is not a photo --


def test_a_thumbnail_that_is_not_a_path_of_this_site_is_not_shown_as_a_photo(monkeypatch, en_trip):
    session = installed(
        monkeypatch,
        thumbs={
            standin.ONE: "https://elsewhere.example/someone.jpg",
            standin.TWO: "//elsewhere.example/someone.jpg",
        },
    )
    client = page_client(en_trip.owner)
    for _ in range(2):
        answer_something(client, en_trip)
    page = screen(en_trip, client)
    step = standin.PLAN[2]
    # Only the photo whose thumbnail is a path of this site is an image.
    assert page.images() == [(thumb_of(en_trip, step, 2), step["photos"][2]["alt"]["en"])]
    assert "elsewhere.example" not in page.html
    # The choices are still exactly the three the plan gives, in its order.
    assert [photo["value"] for photo in page.controls("answer", "input", "asset")] == [
        f"asset:{photo['asset']}" for photo in step["photos"]
    ]
    for index in (0, 1):
        assert page.said(step["photos"][index]["alt"]["en"], "span", **{"class": "iv-photo-absent"})
    assert len(session.steps) == 4


@pytest.mark.parametrize(
    ("url", "shown"),
    [
        ("/trips/1/files/2/thumbnail/3.jpg", True),
        ("https://elsewhere.example/3.jpg", False),
        ("//elsewhere.example/3.jpg", False),
        ("/\\elsewhere.example/3.jpg", False),
        ("/\t/elsewhere.example/3.jpg", False),
        ("/\n/elsewhere.example/3.jpg", False),
        ("/trips/1 files/3.jpg", False),
        ("/заглушка/3.jpg", False),
        ("trips/1/3.jpg", False),
        ("", False),
        (None, False),
    ],
)
def test_the_site_path_of_a_thumbnail(url, shown):
    assert shape.site_path(url) is shown


def test_a_photo_without_a_reference_or_an_alt_shows_no_none(monkeypatch, en_trip):
    """A reference the plan did not give cannot be answered, so the photo is
    not drawn at all; an alt that is not a string is said as nothing — the
    word "None" is never on a tile."""
    photo = standin.PLAN[2]["photos"][1]

    class Without(standin.Session):
        def interaction(self, trip):
            shown = super().interaction(trip)
            if shown is None:
                return None
            photos = list(shown.get("photos") or ())
            if len(photos) >= 2:
                photos[0] = {**photos[0], "ref": None, "alt": None}
                photos[1] = {**photos[1], "alt": None}
            return {**shown, "photos": photos}

    standin.install(monkeypatch, Without())
    client = page_client(en_trip.owner)
    for _ in range(2):
        answer_something(client, en_trip)
    page = screen(en_trip, client)
    assert "None" not in page.html
    # The photo without a reference is not a choice; the others are.
    assert [choice["value"] for choice in page.controls("answer", "input", "asset")] == [
        f"asset:{photo['asset']}",
        standin.asset_ref(standin.PLAN[2], 2),
    ]
    assert page.images() == [
        (thumb_of(en_trip, standin.PLAN[2], 1), ""),
        (thumb_of(en_trip, standin.PLAN[2], 2), standin.PLAN[2]["photos"][2]["alt"]["en"]),
    ]


def test_a_thumbnail_is_loaded_lazily_with_its_size(session, en_trip):
    client = page_client(en_trip.owner)
    for _ in range(2):
        answer_something(client, en_trip)
    page = screen(en_trip, client)
    images = [attrs for tag, attrs in page.tags if tag == "img"]
    assert len(images) == 3
    for img in images:
        assert img.get("loading") == "lazy" and img.get("decoding") == "async"
        assert img.get("width") and img.get("height")


def test_what_the_session_adds_to_its_answers_never_reaches_the_page(
    monkeypatch, session, en_trip
):
    """The page is given the contract's members alone: what the session adds —
    an internal key, a cost — stays with the session. The state is read on
    the waiting screen alone, so the interview is stopped to bring it out, and
    its added member never reaches the page either."""
    client = page_client(en_trip.owner)

    def leaky(trip):
        shown = session.interaction(trip)
        if shown is None:
            return None
        return {**shown, "storage_key": "trips/x/originals/y.jpg", "cost_eur": 1}

    monkeypatch.setattr(services, "interaction", leaky)
    # While a question is asked, the state is not read at all.
    response = client.get(page_url(en_trip))
    assert response.status_code == 200
    html = response.content.decode("utf-8")
    assert "storage_key" not in html and "cost_eur" not in html
    assert [name for name, _given in session.calls] == ["interaction"]
    session.calls.clear()

    # The stopped screen reads the state; what it adds is stripped too.
    assert send(client, en_trip, "stop").status_code == 302
    before = len(session.calls)

    def leaky_state(trip):
        return {**session.state(trip), "queue_name": "interview-analysis"}

    monkeypatch.setattr(services, "state", leaky_state)
    response = client.get(page_url(en_trip))
    assert response.status_code == 200
    for member in ("queue_name", "originals"):
        assert member not in response.content.decode("utf-8")
    assert [name for name, _given in session.calls[before:]] == ["interaction", "state"]


# ----------------------------------------------------------- what is not shown --


@pytest.mark.parametrize("after", ["<script>alert(1)</script>", "story_not_saved", "x=1"])
def test_nothing_of_the_query_string_is_shown_that_the_screen_did_not_write(
    session, en_trip, after
):
    response = page_client(en_trip.owner).get(page_url(en_trip, f"?after={after}"))
    assert response.status_code == 200
    page = Screen(response.content.decode("utf-8"))
    assert page.notices() == []
    assert after not in page.html


# ------------------------------------------------------- the words of the page --


def test_every_notice_is_written_in_the_language_of_the_trip(monkeypatch, session, owner):
    """One walk in Russian over everything the screen can say of a refusal
    and of a success: the notice above the screen, the one inside the story,
    and the words to copy."""
    trip = trips.create_trip(owner, language="ru", consent=True)
    client = page_client(trip.owner)
    words = WORDS["ru"]

    # A choice the question does not offer; and a second kind sent beside a
    # skip — the session's own refusals (422 ``invalid_input``), said in the
    # page's words.
    response = send(client, trip, "answer", option_ids="made-up-by-the-browser")
    assert response.url == page_url(trip, "?after=invalid")
    assert landed(client, trip, response).notices() == [words["invalid"]]
    response = send(client, trip, "answer", option_ids="light", status="skip")
    assert response.url == page_url(trip, "?after=invalid")
    assert landed(client, trip, response).notices() == [words["invalid"]]

    # The words of the session itself are said in the page's own: a code the
    # page does not know, and the session's own 429.
    real = services.answer
    monkeypatch.setattr(
        services, "answer", refused(ApiError("made_up_by_the_session", "Слова сессии.", 409))
    )
    response = send(client, trip, "answer", option_ids="light")
    assert landed(client, trip, response).notices() == [words["refused"]]
    monkeypatch.setattr(services, "answer", refused(ApiError("throttled", "Слова сессии.", 429)))
    response = send(client, trip, "answer", option_ids="light")
    assert landed(client, trip, response).notices() == [words["busy"]]
    monkeypatch.setattr(services, "answer", real)

    # A question that has moved on.
    old = screen(trip, client).fields("answer")
    assert send(client, trip, "answer", option_ids="light").status_code == 302
    response = client.post(
        page_url(trip, "answer"), {**old, "nonce": fresh_nonce(), "option_ids": "light"}
    )
    assert landed(client, trip, response).notices() == [words["stale"]]

    # A trip that changed under the screen.
    old = screen(trip, client).fields("answer")
    revise(trip, 5)
    response = client.post(page_url(trip, "answer"), {**old, "option_ids": "light"})
    assert landed(client, trip, response).notices() == [words["conflict"]]

    # An answer for an interview that was stopped in the meantime: the form
    # was read while it still ran.
    old = screen(trip, client).fields("answer")
    session.stopped = True
    response = client.post(page_url(trip, "answer"), {**old, "option_ids": "light"})
    assert landed(client, trip, response).notices() == [words["stopped_notice"]]
    session.stopped = False

    # A stop sent from a screen the trip has left behind: said by the
    # refusal's own sentence. And a second resume on a screen that runs.
    stale_stop = {**screen(trip, client).fields("stop"), "revision": "99"}
    response = client.post(page_url(trip, "stop"), stale_stop)
    assert landed(client, trip, response).notices() == [words["conflict"]]
    assert send(client, trip, "stop").status_code == 302
    resume = screen(trip, client).fields("resume")
    assert client.post(page_url(trip, "resume"), resume).status_code == 302
    response = client.post(page_url(trip, "resume"), resume)
    assert landed(client, trip, response).notices() == [words["running"]]

    # A barrier of the session.
    real_interaction = services.interaction
    monkeypatch.setattr(
        services, "interaction", refused(ApiError("plan_stale", "Слова сессии.", 409))
    )
    response = client.get(page_url(trip))
    assert response.status_code == 409
    assert Screen(response.content.decode("utf-8")).notices() == [words["replanning"]]
    monkeypatch.setattr(services, "interaction", real_interaction)

    # The story: saved, empty, refused with its text still in the form.
    response = send(client, trip, "story", text="История, рассказанная один раз.")
    assert landed(client, trip, response).notices() == [words["saved"]]
    response = send(client, trip, "story", text="   ")
    assert landed(client, trip, response).notices() == [words["empty_story"]]
    monkeypatch.setattr(services, "story", refused(unprocessable("invalid_input", "Нет.", {})))
    fields = screen(trip, client).fields("story")
    response = client.post(page_url(trip, "story"), {**fields, "text": "Не сохранилось."})
    assert response.status_code == 422
    assert Screen(response.content.decode("utf-8")).notices() == [words["story_not_saved"]]


def test_what_the_session_writes_is_escaped_not_interpreted(monkeypatch, en_trip):
    """The labels, the question, the alt texts and the references are the
    session's words: they are shown as written, never interpreted — a tag in
    any of them stays text, and a reference is sent escaped and arrives whole."""
    hostile = (
        {
            **standin.PLAN[0],
            "question": {
                "en": 'What about a "<script>" in the question?',
                "ru": 'А если в вопросе "<script>"?',
            },
            "options": (
                {
                    "id": 'o"><script>1</script>',
                    "label": {"en": "A <b>bold</b> chip", "ru": "Жирная метка"},
                },
            ),
            "photos": (
                {
                    "asset": 'one"><script>2</script>',
                    "alt": {"en": "An <em>alt</em>", "ru": "Подпись"},
                },
            ),
        },
    )
    standin.install(monkeypatch, standin.Session(steps=hostile))
    client = page_client(en_trip.owner)
    page = screen(en_trip, client)
    assert "<script>" not in page.html
    assert "<b>" not in page.html and "<em>" not in page.html
    assert page.said('What about a "<script>" in the question?', "h1")
    assert page.said("A <b>bold</b> chip", "label")
    # The alt of the thumbnail is the session's word, shown as written.
    ((src, alt),) = page.images()
    assert alt == "An <em>alt</em>"
    assert src == thumb_of(en_trip, hostile[0], 0)
    # A reference is sent escaped and arrives as it was written.
    (chip,) = page.controls("answer", "input", "option_ids")
    assert chip["value"] == 'o"><script>1</script>'
    (photo,) = page.controls("answer", "input", "asset")
    assert photo["value"] == 'asset:one"><script>2</script>'


def test_the_trip_page_links_to_the_interview(session, en_trip):
    client = page_client(en_trip.owner)
    response = client.get(f"/trips/{en_trip.id}/")
    assert response.status_code == 200
    assert f'<a href="{page_url(en_trip)}">' in response.content.decode("utf-8")


@pytest.mark.parametrize("command", PAGE_ROUTES[1:])
def test_a_state_change_without_the_csrf_token_is_refused_on_every_form(session, en_trip, command):
    """All four forms of the interview enforce the CSRF check, as the
    middleware does outside tests; nothing reaches the session."""
    client = page_client(en_trip.owner)
    if command == "resume":
        # The resume form is on the stopped screen alone.
        assert send(client, en_trip, "stop").status_code == 302
    fields = screen(en_trip, client).fields(command)
    fields.pop("csrfmiddlewaretoken")
    if command == "answer":
        fields["option_ids"] = "light"
    if command == "story":
        fields["text"] = "A story that never reaches the session."
    response = client.post(page_url(en_trip, command), fields)
    assert response.status_code == 403
    assert not session.stored
    assert session.stopped is (command == "resume")


def test_a_trip_of_somebody_else_is_one_404_page_on_every_route_and_the_session_is_not_asked(
    session, en_trip
):
    """The page and each of the four commands: for somebody else's trip the
    same 404 page, down to the bytes, as for a trip that does not exist; and
    the session is never asked."""
    stranger = page_client(User.objects.create_user("peter", password=PHRASE))
    token = csrf(stranger)
    absent = uuid.uuid4()
    calls = len(session.calls)

    theirs = stranger.get(page_url(en_trip))
    gone = stranger.get(route_of(absent))
    assert theirs.status_code == gone.status_code == 404
    assert theirs.content == gone.content
    assert b"Synthetic stand-in" not in theirs.content
    assert b"/thumbnail/" not in theirs.content
    assert b"stays with you" not in theirs.content

    for command in PAGE_ROUTES[1:]:
        posted = stranger.post(
            page_url(en_trip, command), {"revision": "1"}, HTTP_X_CSRFTOKEN=token
        )
        erased = stranger.post(route_of(absent, command), {"revision": "1"}, HTTP_X_CSRFTOKEN=token)
        assert posted.status_code == erased.status_code == 404, command
        assert posted.content == erased.content
    assert len(session.calls) == calls


def test_a_visitor_without_a_session_gets_nothing_from_any_route(session, en_trip):
    client = page_client()
    token = csrf(client)
    calls = len(session.calls)
    for route in PAGE_ROUTES:
        response = client.get(page_url(en_trip, route))
        assert response.status_code == 302 and response.url.startswith("/accounts/login/?next=")
        assert b"Synthetic stand-in" not in response.content
        if route:
            posted = client.post(
                page_url(en_trip, route), {"revision": "1"}, HTTP_X_CSRFTOKEN=token
            )
            assert posted.status_code == 302
            assert posted.url.startswith("/accounts/login/?next=")
    assert len(session.calls) == calls


def test_a_page_route_refuses_the_methods_it_does_not_have(session, en_trip):
    client = page_client(en_trip.owner)
    token = csrf(client)
    for route, allowed in (
        ("", "GET, HEAD"),
        ("answer", "POST"),
        ("story", "POST"),
        ("stop", "POST"),
        ("resume", "POST"),
    ):
        response = client.delete(page_url(en_trip, route), HTTP_X_CSRFTOKEN=token)
        assert (response.status_code, response["Allow"]) == (405, allowed), route
    assert not session.stored


def test_a_failure_of_the_server_is_a_500_that_says_nothing(monkeypatch, session, en_trip):
    client = page_client(en_trip.owner)
    client.raise_request_exception = False
    monkeypatch.setattr(services, "interaction", refused(ApiError("x", "a secret cause", 500)))
    response = client.get(page_url(en_trip))
    assert response.status_code == 500
    assert b"secret cause" not in response.content
    assert b"could not complete the request" in response.content


def test_a_mistake_in_the_session_is_a_500_on_a_command_as_well(monkeypatch, session, en_trip):
    client = page_client(en_trip.owner)
    client.raise_request_exception = False
    fields = screen(en_trip, client).fields("answer")
    monkeypatch.setattr(
        services, "answer", refused(RuntimeError("a deliberate failure for the test"))
    )
    response = client.post(page_url(en_trip, "answer"), {**fields, "option_ids": "light"})
    assert response.status_code == 500
    assert b"deliberate" not in response.content


def test_the_stylesheet_and_the_script_are_found_and_the_script_writes_no_html():
    """Static checks of the script — a browser pass is the Lead's, after this
    round. What a test can read: the files are found, and the script writes
    with the DOM's own nodes and text, never with HTML made of strings."""
    assert finders.find("web/interview.css") is not None
    script = finders.find("web/interview.js")
    assert script is not None
    text = Path(script).read_text(encoding="utf-8")
    for way in ("innerHTML", "insertAdjacentHTML", "eval("):
        assert way not in text, way


@pytest.mark.parametrize("language", ["en", "ru"])
def test_the_screen_holds_the_deferred_script(monkeypatch, owner, language):
    """The script is drawn on every screen, in both languages, as one deferred
    tag: the browser loads it without holding the page up. What the script
    itself does is checked statically above; a browser pass is the Lead's,
    after this round."""
    installed(monkeypatch)
    trip = trips.create_trip(owner, language=language, consent=True)
    page = screen(trip, page_client(trip.owner))
    (script,) = [attrs for tag, attrs in page.tags if tag == "script"]
    assert script["src"].endswith("/web/interview.js")
    assert "defer" in script




def test_every_guarded_form_carries_the_input_that_holds_the_pressed_action(
    monkeypatch, session, en_trip
):
    """Static, not a browser test: the form an old browser submits alone
    carries the hidden input the script names after the pressed button, so
    that a Skip is never sent as a Continue. Inert until then: no name, no
    value, so no field of its own is ever sent."""
    client = page_client(en_trip.owner)
    for command in ("answer", "story", "stop"):
        page = screen(en_trip, client)
        (carrier,) = [
            attrs
            for tag, attrs in page.form(command)["members"]
            if tag == "input" and "data-iv-action" in attrs
        ]
        assert "name" not in carrier and "value" not in carrier
    assert send(client, en_trip, "stop").status_code == 302
    page = screen(en_trip, client)
    (carrier,) = [
        attrs
        for tag, attrs in page.form("resume")["members"]
        if tag == "input" and "data-iv-action" in attrs
    ]
    assert "name" not in carrier and "value" not in carrier


def test_a_selected_chip_is_not_told_by_colour_alone():
    """Static, not a browser test: the selected chip — radio or checkbox —
    carries a non-colour cue, as the selected photo tile carries its border,
    its word and its mark: a thicker edge and bold words."""
    stylesheet = Path(finders.find("web/interview.css")).read_text(encoding="utf-8")
    (rule,) = [
        body
        for body in re.findall(
            r"\.iv-chip > \.iv-input:checked \+ label \{(.*?)\}", stylesheet, re.S
        )
        if "font-weight" in body
    ]
    assert re.search(r"border:\s*2px", rule)
