"""A stand-in for the interview session of PR-11. For tests; no application code imports it.

The application is served by ``travelbook.interview.services`` itself. A test
puts a ``Session`` here in its place (``install``), and the page or the
endpoint under test then talks to something that behaves like the contract:
a scripted plan — a list of steps, each what one screen shows — held in
memory, with no records of L1–L4 and no plan of L3 behind it.

The session answers for any trip it is given. The owner check is the caller's
(``trips.services.get_trip``) and is not repeated here. What it refuses, and
how, is the contract's list:

* 409 with a barrier code — ``analysis_incomplete``, ``not_grouped``,
  ``grouping_stale``, ``not_planned``, ``plan_stale`` — from
  ``interaction`` alone, never from ``state``: of the mode
  (``Session(barrier=...)``), or because the interview never began (an empty
  plan). ``answer`` raises the barrier too, after the stopped one and
  after the stale one, as the real session does;
* 400 ``invalid`` — a member of the wrong type, or no usable idempotency
  key (the member is named; the key names ``Idempotency-Key``);
* 422 ``invalid_input`` — a choice the interaction does not offer, text
  where none was asked for, an answer with nothing in it, an empty story.
  Any of the five skip statuses is a way to leave any question;
* 409 ``stale_interaction`` — ``interaction_id`` or ``question_version`` is
  not the current one;
* 409 ``stopped`` — an answer for an interview that is stopped, one that was
  kept and sent again after the stop included;
* 409 ``conflict`` — a stale ``expected_revision`` (the details are those of
  the trips services), a key sent again with another body, or a resume of an
  interview that is not stopped or may not be resumed. A finished interview
  is not stopped, and a stop of one changes nothing.

The same key with the same body answers the first result again and stores
nothing twice, marked ``replayed`` — the endpoint answers it with
``Idempotency-Key-Replayed``, as the trips API marks one.
``replay="conflict"`` makes that second request a 409 instead, which the
contract allows a service to answer.

A step of the plan may carry ``context_only``: the photo chosen there is a
context choice, not the leading photo of a theme; the interaction carries
``context_only`` and an answer stored there keeps the flag.

Everything in ``PLAN`` is invented for tests and screenshots: no real person,
place or memory.
"""

from __future__ import annotations

import copy
import uuid

from travelbook.core.errors import ApiError, conflict, invalid, unprocessable
from travelbook.interview import rules, services
from travelbook.trips.rules import IDEMPOTENCY_KEY_MAX_LENGTH

SKIPS = ("skip", "unknown", "declined", "not_tried", "not_applicable")
KEY_MAX_LENGTH = IDEMPOTENCY_KEY_MAX_LENGTH

# The codes of a barrier (PR-11): the session has no question and says why.
BARRIERS = ("analysis_incomplete", "not_grouped", "grouping_stale", "not_planned", "plan_stale")

MALFORMED = "The request is malformed."
NOT_A_STRING = "Send a string."
NOT_AN_INTEGER = "Send a whole number of 1 or more."
NOT_A_LIST = "Send a list of ids."
KEY_MESSAGE = f"Send one Idempotency-Key header: 1 to {KEY_MAX_LENGTH} characters, no spaces."
NOT_OFFERED = "That is not one of the answers this question offers."
ONLY_STATUS = "A skip status is the whole answer: send nothing else with it."
ONE_OPTION = "This question takes one option."
NO_TEXT = "This question does not ask for text."
EMPTY_TEXT = "The text is empty."
EMPTY_ANSWER = "The answer holds nothing to store."
EMPTY_STORY = "The story is empty."
STALE = "The question shown is not the current one. Take the current interaction."
STOPPED = "The interview is stopped."
NOT_STOPPED = "The interview is not stopped."
CANNOT_RESUME = "The interview cannot be resumed."
NOT_READY = "The questions are not ready yet."
TRIP_CHANGED = "The trip changed since this result was made."
KEY_REUSE = "This key was already used for another request."


def _string(value, name):
    if value is None:
        return None
    if not isinstance(value, str):
        raise invalid(MALFORMED, {name: [NOT_A_STRING]})
    return value


def _integer(value, name):
    # ``bool`` is an ``int`` in Python; a version is never a flag.
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise invalid(MALFORMED, {name: [NOT_AN_INTEGER]})
    return value


def _revision(value):
    """The revision the caller saw, as a number; None when the caller names
    none -- an empty text names none, as the real session reads it too."""
    if value is None or value == "":
        return None
    return _integer(value, "expected_revision")


def _ids(value, name):
    if value is None:
        return []
    if isinstance(value, str) or not isinstance(value, list | tuple):
        raise invalid(MALFORMED, {name: [NOT_A_LIST]})
    if not all(isinstance(item, str) and item for item in value):
        raise invalid(MALFORMED, {name: [NOT_A_LIST]})
    return list(value)


def _key(value):
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= KEY_MAX_LENGTH
        or not all(33 <= ord(char) < 127 for char in value)
    ):
        raise invalid(KEY_MESSAGE, {"Idempotency-Key": [KEY_MESSAGE]})
    return value


def _refused(code, message, details):
    return ApiError(code, message, 409, details)


def _en_ru(*, en, ru):
    """One text in both languages: the stand-in writes in the language of the trip."""
    return {"en": en, "ru": ru}


FIRST = "00000000-0000-4000-8000-000000000001"
SECOND = "00000000-0000-4000-8000-000000000002"
THIRD = "00000000-0000-4000-8000-000000000003"
FOURTH = "00000000-0000-4000-8000-000000000004"
ONE = "10000000-0000-4000-8000-000000000001"
TWO = "10000000-0000-4000-8000-000000000002"
THREE = "10000000-0000-4000-8000-000000000003"

# Four steps, one per stage of a visual funnel. The universal story form is the
# fifth stage and is never a step: ``story_open`` says when it stands open.
PLAN = (
    {
        "id": FIRST,
        "version": 1,
        "stage": 1,
        "kind": "impression",
        "label": _en_ru(en="First impression", ru="Первое впечатление"),
        "progress": _en_ru(en="Theme 1 of 1 · stage 1 of 4", ru="Тема 1 из 1 · этап 1 из 4"),
        "question": _en_ru(
            en="What stays with you from this part of the trip?",
            ru="Что запомнилось вам из этой части поездки?",
        ),
        "options": (
            {"id": "light", "label": _en_ru(en="The light in the evenings", ru="Вечерний свет")},
            {
                "id": "walks",
                "label": _en_ru(en="Long walks without a plan", ru="Долгие прогулки без плана"),
            },
            {"id": "people", "label": _en_ru(en="Time with people", ru="Время с людьми")},
        ),
        "photos": (),
        "multiple": False,
        "skip": "skip",
        "free_text": False,
        "story_open": False,
    },
    {
        "id": SECOND,
        "version": 3,
        "stage": 2,
        "kind": "attributes",
        "label": _en_ru(en="Details", ru="Детали"),
        "progress": _en_ru(en="Theme 1 of 1 · stage 2 of 4", ru="Тема 1 из 1 · этап 2 из 4"),
        "question": _en_ru(
            en="What do you remember about it? Choose everything that applies.",
            ru="Что вы помните об этом? Отметьте всё подходящее.",
        ),
        "options": (
            {"id": "sounds", "label": _en_ru(en="Sounds", ru="Звуки")},
            {"id": "smells", "label": _en_ru(en="Smells", ru="Запахи")},
            {"id": "colours", "label": _en_ru(en="Colours", ru="Цвета")},
            {"id": "weather", "label": _en_ru(en="The weather", ru="Погода")},
        ),
        "photos": (),
        "multiple": True,
        "skip": "unknown",
        "free_text": False,
        "story_open": False,
    },
    {
        "id": THIRD,
        "version": 1,
        "stage": 3,
        "kind": "hero",
        "label": _en_ru(en="A photo in its context", ru="Фотография в контексте"),
        "progress": _en_ru(en="Theme 1 of 1 · stage 3 of 4", ru="Тема 1 из 1 · этап 3 из 4"),
        "question": _en_ru(
            en="Which photo should lead this theme?",
            ru="Какое фото должно открывать эту тему?",
        ),
        "options": (),
        "photos": (
            {
                "asset": ONE,
                "alt": _en_ru(
                    en="Synthetic stand-in one: colour bands and a sun",
                    ru="Синтетическая заглушка 1: полосы цвета и солнце",
                ),
            },
            {
                "asset": TWO,
                "alt": _en_ru(
                    en="Synthetic stand-in two: three hills under a pale sky",
                    ru="Синтетическая заглушка 2: три холма под бледным небом",
                ),
            },
            {
                "asset": THREE,
                "alt": _en_ru(
                    en="Synthetic stand-in three: a window and a roof line",
                    ru="Синтетическая заглушка 3: окно и линия крыши",
                ),
            },
        ),
        "multiple": False,
        "skip": "not_applicable",
        "free_text": False,
        "story_open": False,
    },
    {
        "id": FOURTH,
        "version": 2,
        "stage": 4,
        "kind": "memory",
        "label": _en_ru(en="A memory", ru="Воспоминание"),
        "progress": _en_ru(en="Theme 1 of 1 · stage 4 of 4", ru="Тема 1 из 1 · этап 4 из 4"),
        "question": _en_ru(
            en="What do you remember about that moment?",
            ru="Что вы помните о том моменте?",
        ),
        "options": (),
        "photos": (),
        "multiple": False,
        "skip": "declined",
        "free_text": True,
        "story_open": True,
    },
)


def asset_ref(step, index=0) -> str:
    """The reference of a photo of a step, as the interaction writes it."""
    return f"asset:{step['photos'][index]['asset']}"


# The names of the contract's surface — the functions the entry points call.
# The session module's ``__all__`` also names ``planning``, the module of the
# plan's records that the session itself reads; it is not a function of the
# contract and is never patched.
CONTRACT = ("answer", "interaction", "resume", "state", "stop", "story")


def install(monkeypatch, session):
    """Put ``session`` in place of the six functions of the contract, for one test."""
    for name in CONTRACT:
        monkeypatch.setattr(services, name, getattr(session, name))
    return session


class Session:
    """The six functions of the contract, over a scripted plan held in memory.

    ``steps`` is the plan (``PLAN`` by default). ``thumbs`` maps the id of a
    photo's asset to the URL of its thumbnail; a photo without an entry gets a
    path under the owner-checked file route of the trip it is shown for.
    """

    def __init__(
        self, steps=PLAN, *, resume_allowed=True, replay="replay", thumbs=None, barrier=None
    ):
        if replay not in ("replay", "conflict"):
            raise ValueError("replay is 'replay' or 'conflict'")
        if barrier is not None and barrier not in BARRIERS:
            raise ValueError(f"barrier is one of {', '.join(BARRIERS)}")
        self.steps = [dict(step) for step in steps]
        self.resume_allowed = resume_allowed
        self.replay = replay
        self.thumbs = dict(thumbs or {})
        self.barrier = barrier
        self.position = 0
        self.stopped = False
        # Every command that stored something, in order.
        self.stored = []
        # Every call that reached the session, in order: the function and what it was given.
        self.calls = []
        self.receipts = {}

    @property
    def finished(self) -> bool:
        return bool(self.steps) and self.position >= len(self.steps)

    # What is shown -----------------------------------------------------------------

    def interaction(self, trip):
        self.calls.append(("interaction", {"trip": trip.pk}))
        if self.barrier:
            raise ApiError(self.barrier, NOT_READY, 409)
        if self.stopped or self.finished:
            return None
        if not self.steps:
            # Never begun: the barrier of an interview whose questions are not
            # there, as the real session answers a trip without a plan.
            raise ApiError("analysis_incomplete", NOT_READY, 409)
        return self._shown(trip)

    def state(self, trip):
        # Reads only, and raises no barrier, as the real session's state does.
        self.calls.append(("state", {"trip": trip.pk}))
        return self._state(trip)

    def _state(self, trip):
        """The state, not written to the log: ``stop`` and ``resume`` answer with it."""
        remaining = len(self.steps) - self.position
        stage = ""
        if self.position < len(self.steps):
            stage = self._text(self.steps[self.position]["progress"], trip)
        return {
            "stopped": self.stopped,
            "finished": self.finished,
            # A stopped interview resumes while a plan is in force.
            "resume_allowed": self.stopped and self.resume_allowed,
            "progress": {
                "answered": self.position,
                "remaining": max(remaining, 0),
                "stage": stage,
            },
            "revision": trip.current_revision,
        }

    # What is stored ----------------------------------------------------------------

    def answer(
        self,
        trip,
        *,
        interaction_id,
        question_version,
        option_ids=(),
        asset_id=None,
        text=None,
        status=None,
        idempotency_key,
        expected_revision=None,
    ):
        command = {
            "interaction_id": _string(interaction_id, "interaction_id"),
            "question_version": _integer(question_version, "question_version"),
            "option_ids": _ids(option_ids, "option_ids"),
            "asset_id": _string(asset_id, "asset_id"),
            "text": _string(text, "text"),
            "status": _string(status, "status"),
            "expected_revision": _revision(expected_revision),
        }
        if command["interaction_id"] is None:
            raise invalid(MALFORMED, {"interaction_id": [NOT_A_STRING]})
        if command["question_version"] is None:
            raise invalid(MALFORMED, {"question_version": [NOT_AN_INTEGER]})
        key = _key(idempotency_key)
        self.calls.append(("answer", {"trip": trip.pk, "idempotency_key": key, **command}))

        # A stop is the session's word first: an answer that was kept and sent
        # again after the stop is refused like any other.
        if self.stopped:
            raise _refused("stopped", STOPPED, None)
        repeated = self._repeated(trip, "answer", command, key)
        if repeated is not None:
            return repeated
        # The stale revision is refused before the barrier of a plan that is
        # not in force, as the real session answers it.
        self._in_revision(trip, command["expected_revision"])
        if self.barrier or not self.steps:
            raise ApiError(self.barrier or "analysis_incomplete", NOT_READY, 409)
        if self.finished:
            # No interaction is current — the interview is finished — so the
            # one sent is not the current one.
            raise _refused("stale_interaction", STALE, None)
        shown = self._shown(trip)
        if (command["interaction_id"], command["question_version"]) != (
            shown["interaction_id"],
            shown["question_version"],
        ):
            raise _refused(
                "stale_interaction",
                STALE,
                {
                    "interaction_id": shown["interaction_id"],
                    "question_version": shown["question_version"],
                },
            )
        self._acceptable(self.steps[self.position], command)

        step = self.steps[self.position]
        result = {"answer_id": str(uuid.uuid4()), "next": None, "job_state": None}
        self.position += 1
        result["next"] = None if self.finished else self._shown(trip)
        result["job_state"] = step.get("job")
        stored = {
            "function": "answer",
            "answer_id": result["answer_id"],
            "idempotency_key": key,
            **command,
            # A photo chosen on a context-only stage is a context choice,
            # and a skip is stored as the session stores it
            # (``interview.rules.STATUS_OF_SKIP``): ``skipped`` is the word
            # of spec/02 for a stage that was passed over.
            "context_only": bool(step.get("context_only")),
            "status": (
                rules.STATUS_OF_SKIP[command["status"]] if command["status"] is not None else None
            ),
        }
        self.stored.append(stored)
        self._keep(trip, "answer", command, key, result)
        return result

    def story(
        self,
        trip,
        *,
        text,
        topic_ref=None,
        memory_ref=None,
        idempotency_key,
        expected_revision=None,
    ):
        command = {
            "text": _string(text, "text"),
            "topic_ref": _string(topic_ref, "topic_ref"),
            "memory_ref": _string(memory_ref, "memory_ref"),
            "expected_revision": _revision(expected_revision),
        }
        if command["text"] is None:
            raise invalid(MALFORMED, {"text": [NOT_A_STRING]})
        key = _key(idempotency_key)
        self.calls.append(("story", {"trip": trip.pk, "idempotency_key": key, **command}))

        repeated = self._repeated(trip, "story", command, key)
        if repeated is not None:
            return repeated
        self._in_revision(trip, command["expected_revision"])
        if not command["text"].strip():
            raise unprocessable("invalid_input", EMPTY_STORY, {"text": [EMPTY_STORY]})

        # Saved verbatim, first — also while the interview is stopped, which this never ends.
        result = {"answer_id": str(uuid.uuid4())}
        stored = {"function": "story", "answer_id": result["answer_id"], "idempotency_key": key}
        self.stored.append({**stored, **command})
        self._keep(trip, "story", command, key, result)
        return result

    def stop(self, trip, *, expected_revision=None):
        """The contract gives ``stop`` no idempotency key: a stop that comes
        again finds the interview stopped and changes nothing, and a finished
        interview is not stopped at all."""
        command = {"expected_revision": _revision(expected_revision)}
        self.calls.append(("stop", {"trip": trip.pk, **command}))

        self._in_revision(trip, command["expected_revision"])
        if not self.finished:
            self.stopped = True
        return {"state": self._state(trip)}

    def resume(self, trip, *, expected_revision=None):
        """No idempotency key here either: a resume that comes again finds the
        interview running and is refused, changing nothing. A finished
        interview is not stopped, so it is refused as not stopped."""
        command = {"expected_revision": _revision(expected_revision)}
        self.calls.append(("resume", {"trip": trip.pk, **command}))

        self._in_revision(trip, command["expected_revision"])
        if not self.stopped:
            raise conflict(NOT_STOPPED)
        if not self.resume_allowed:
            raise conflict(CANNOT_RESUME, {"reason": "not_allowed_now"})
        self.stopped = False
        return {"state": self._state(trip)}

    # How it decides ----------------------------------------------------------------

    def _text(self, value, trip):
        if isinstance(value, dict):
            return value["ru"] if trip.language == "ru" else value["en"]
        return value

    def _shown(self, trip):
        """The current step as ``interaction`` answers it."""
        step = self.steps[self.position]
        under = f"/trips/{trip.id}/files/{trip.id}/thumbnail"
        return {
            "interaction_id": step["id"],
            "question_version": step["version"],
            "stage": step["stage"],
            "stage_label": self._text(step["label"], trip),
            "kind": step["kind"],
            "question": self._text(step["question"], trip),
            "options": [
                {"id": option["id"], "label": self._text(option["label"], trip)}
                for option in step["options"]
            ],
            "photos": [
                {
                    "ref": f"asset:{photo['asset']}",
                    "thumb_url": self.thumbs.get(photo["asset"]) or f"{under}/{photo['asset']}.jpg",
                    "alt": self._text(photo["alt"], trip),
                }
                for photo in step["photos"]
            ],
            "multiple": bool(step.get("multiple")),
            "skip": "skip",
            "free_text": bool(step.get("free_text")),
            "context_only": bool(step.get("context_only")),
            "progress": {
                "answered": self.position,
                "remaining": len(self.steps) - self.position,
                "stage": self._text(step["progress"], trip),
            },
            "stopped": self.stopped,
            "story_open": bool(step.get("story_open")),
            "revision": trip.current_revision,
        }

    def _acceptable(self, step, command) -> None:
        """422 for a choice this step does not offer. Any of the five skip
        statuses is a way to leave any question, as the real session takes
        them; what the screen names is the plan's suggestion alone."""
        offered = [option["id"] for option in step["options"]]
        photos = [f"asset:{photo['asset']}" for photo in step["photos"]]
        if command["status"] is not None:
            if command["status"] not in SKIPS:
                raise unprocessable("invalid_input", NOT_OFFERED, {"status": [NOT_OFFERED]})
            if (
                command["option_ids"]
                or command["asset_id"] is not None
                or (command["text"] is not None)
            ):
                raise unprocessable("invalid_input", ONLY_STATUS, {"status": [ONLY_STATUS]})
            return
        if not command["option_ids"] and command["asset_id"] is None and command["text"] is None:
            raise unprocessable("invalid_input", EMPTY_ANSWER, {"option_ids": [EMPTY_ANSWER]})
        for ident in command["option_ids"]:
            if ident not in offered:
                raise unprocessable("invalid_input", NOT_OFFERED, {"option_ids": [NOT_OFFERED]})
        if len(command["option_ids"]) > 1 and not step.get("multiple"):
            raise unprocessable("invalid_input", ONE_OPTION, {"option_ids": [ONE_OPTION]})
        if command["asset_id"] is not None and command["asset_id"] not in photos:
            raise unprocessable("invalid_input", NOT_OFFERED, {"asset_id": [NOT_OFFERED]})
        if command["text"] is not None and not step.get("free_text"):
            raise unprocessable("invalid_input", NO_TEXT, {"text": [NO_TEXT]})
        if command["text"] is not None and not command["text"].strip():
            raise unprocessable("invalid_input", EMPTY_TEXT, {"text": [EMPTY_TEXT]})

    def _in_revision(self, trip, expected_revision) -> None:
        if expected_revision is not None and expected_revision != trip.current_revision:
            raise conflict(
                TRIP_CHANGED,
                {"revision": trip.current_revision, "expected_revision": expected_revision},
            )

    def _repeated(self, trip, name, command, key):
        """The result of the first command with this key, when the same command
        comes again — marked as the replay it is, so the endpoint answers it
        with ``Idempotency-Key-Replayed``, as the trips API marks one; 409 for
        the key with another body. ``None`` for a new key."""
        body = (
            name,
            tuple(
                (member, tuple(value) if isinstance(value, list) else value)
                for member, value in command.items()
            ),
        )
        first = self.receipts.get((trip.pk, key))
        if first is None:
            return None
        if first[0] == body and self.replay == "replay":
            return {**copy.deepcopy(first[1]), "replayed": True}
        raise conflict(KEY_REUSE)

    def _keep(self, trip, name, command, key, result) -> None:
        body = (
            name,
            tuple(
                (member, tuple(value) if isinstance(value, list) else value)
                for member, value in command.items()
            ),
        )
        self.receipts[(trip.pk, key)] = (body, copy.deepcopy(result))


__all__ = ["BARRIERS", "PLAN", "SKIPS", "Session", "asset_ref", "install"]
