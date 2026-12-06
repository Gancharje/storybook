"""The switch: which completer a process hands out (``LLM_MODE``).

Offline (the default) a completer answers from recorded fixtures and nothing
of the live transport is made: no client, no socket, no key. Live, a
completer needs the key and stands behind the budget guard of PR-07
(``gateway.budget.BudgetGuard`` -- the one given, or the guard of the
settings, made here) and the limiter: no paid call is made unguarded, and a
cap that cannot be read stops the completer before a transport exists.

There is no third mode and no way from one to the other at run time: a mode
is a setting, read when a completer is asked for.

``probe`` is the scripted capability check of PR-07: it makes three calls to
a transport it is given and asks no guard. Nothing calls it on its own. The
live gate is the command ``gateway_probe --live --stage <stage>``, which
runs through the guarded completer.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from django.conf import settings

from travelbook.contracts.parsing import NotAnObject, parse_output
from travelbook.gateway import budget, config, limiter
from travelbook.gateway.interface import Completer, Guard, Image
from travelbook.gateway.transport import (
    Fixture,
    Request,
    Transport,
    TransportError,
    fingerprint,
    messages,
)

MODES = ("offline", "live")

# What the probe asks for: synthetic text and one synthetic picture, never
# anything of a person. The names of the parameters are those of the OpenAI
# Chat Completions format; whether the provider honours them is what the
# probe finds out.
PROBE_SYSTEM = "You are a probe. Return exactly one JSON object and nothing else."
PROBE_TEXT = 'Return the JSON object {"ok": true}.'
PROBE_VISION = 'Return the JSON object {"seen": true} if an image arrived.'
JSON_MODE = {"type": "json_object"}
PROBE_OUTPUT_TOKENS = 64


def mode() -> str:
    """``offline`` or ``live``. ``ConfigError`` for anything else: there is
    no mode to fall back to."""
    value = str(getattr(settings, "LLM_MODE", "offline") or "offline").strip().lower()
    if value not in MODES:
        raise config.ConfigError(f"LLM_MODE must be one of {MODES}, got {value!r}")
    return value


def default_completer(
    *,
    guard: Guard | None = None,
    fixtures: Iterable[Fixture] | Path | str | None = None,
) -> Completer:
    """The completer of the mode.

    Offline: over the fixture transport -- ``fixtures`` is an iterable of
    fixtures or a directory of fixture files; without it every call ends
    ``no_fixture``. Live: over the live transport, behind ``guard`` -- the one
    given, or the budget guard of PR-07 made from the settings -- and with a
    place taken from the limiter around every attempt."""
    from travelbook.gateway.completer import make_completer
    from travelbook.gateway.transport import FixtureTransport

    if mode() == "offline":
        if isinstance(fixtures, Path | str):
            transport: Transport = FixtureTransport.from_directory(fixtures)
        else:
            transport = FixtureTransport(fixtures or ())
        return make_completer(transport=transport)

    if not getattr(settings, "RUNWARE_API_KEY", ""):
        raise config.ConfigError("RUNWARE_API_KEY is not set: LLM_MODE is live")
    if guard is None:
        # (PR-07) Before a transport exists: a cap that cannot be read stops
        # the completer here, with nothing made that could ask the provider.
        guard = budget.BudgetGuard()
    from travelbook.gateway.transport import RunwareTransport

    return make_completer(transport=RunwareTransport(), guard=guard, limiter=limiter.default())


# --- The probe (PR-07) ---------------------------------------------------------------------


def _ask(transport: Transport, request: Request, expected: Mapping[str, Any]) -> dict[str, Any]:
    """One probe call and what it showed. The answer's text is not reported:
    only whether it was the object that was asked for, and the counts."""
    report: dict[str, Any] = {
        "accepted": False,
        "category": None,
        "usage": None,
        "cost_usd": None,
        "provider_request_id": None,
        "duration_ms": None,
        "finish_reason": None,
    }
    try:
        response = transport.complete(request)
    except TransportError as error:
        report["category"] = error.category
        report["provider_request_id"] = error.provider_request_id or None
        return report
    report.update(
        usage=response.usage.as_json(),
        cost_usd=None if response.cost_usd is None else format(response.cost_usd, "f"),
        provider_request_id=response.provider_request_id or None,
        duration_ms=response.duration_ms,
        finish_reason=response.finish_reason,
    )
    if response.tool_calls:
        report["category"] = "tool_call"
        return report
    if response.finish_reason != "stop":
        report["category"] = "truncated" if response.finish_reason == "length" else "not_completed"
        return report
    try:
        data = parse_output(response.content or "")
    except NotAnObject:
        report["category"] = "not_json"
        return report
    if data != expected:
        report["category"] = "other_object"
        return report
    report["accepted"] = True
    return report


def probe(transport: Transport, image: Image) -> dict[str, Any]:
    """The scripted capability check of PR-07: three calls to the given
    transport -- text, vision and a JSON mode check -- on synthetic input
    only. It writes no ``ModelCall`` row and asks no guard: it is the offline
    check, over a scripted transport. The live gate, which reserves and
    settles every call, is ``gateway_probe --live``.
    What it reports, per call: whether an answer was accepted, else its
    category; the usage the provider reported (each count possibly None),
    a cost the provider returned, its request id, how long it took. And which
    model and which parameter names were used, so that a finding can be
    written into a later snapshot. It proves nothing until it is run live:
    over a scripted transport it shows only that the probe reads answers.
    """
    text_model = config.model_for("l2")
    vision_model = config.model_for("l1")
    version = config.version()
    text_request = Request(
        model=text_model,
        messages=tuple(messages(PROBE_SYSTEM, PROBE_TEXT)),
        max_output_tokens=PROBE_OUTPUT_TOKENS,
        operation="probe_text",
        fingerprint=fingerprint("probe_text", text_model, PROBE_SYSTEM, PROBE_TEXT),
    )
    vision_request = Request(
        model=vision_model,
        messages=tuple(messages(PROBE_SYSTEM, PROBE_VISION, (image,))),
        max_output_tokens=PROBE_OUTPUT_TOKENS,
        operation="probe_vision",
        fingerprint=fingerprint("probe_vision", vision_model, PROBE_SYSTEM, PROBE_VISION, (image,)),
    )
    json_request = Request(
        model=text_model,
        messages=text_request.messages,
        max_output_tokens=PROBE_OUTPUT_TOKENS,
        response_format=JSON_MODE,
        operation="probe_json_mode",
        fingerprint=fingerprint(
            "probe_json_mode",
            text_model,
            PROBE_SYSTEM,
            PROBE_TEXT,
            extra={"response_format": JSON_MODE},
        ),
    )
    return {
        "snapshot_version": version,
        "models": {"text": text_model, "vision": vision_model},
        "parameters": {
            "output_bound": "max_completion_tokens",
            "response_format": "response_format.type=json_object",
            "stream": False,
        },
        "text": _ask(transport, text_request, {"ok": True}),
        "vision": _ask(transport, vision_request, {"seen": True}),
        "json_mode": _ask(transport, json_request, {"ok": True}),
    }


__all__ = [
    "JSON_MODE",
    "MODES",
    "PROBE_OUTPUT_TOKENS",
    "PROBE_SYSTEM",
    "PROBE_TEXT",
    "PROBE_VISION",
    "default_completer",
    "mode",
    "probe",
]
