"""The switch: which completer a process hands out (``LLM_MODE``).

Offline (the default) a completer answers from recorded fixtures and nothing
of the live transport is made: no client, no socket, no key. Live, a
completer needs the key and a budget guard: without a guard there is no live
completer -- asking for one raises an ``ApiError`` that says so, and that
happens before any transport exists, so that no paid call can be made before
the budget stands in front of it (ruling D: every path to a paid transport
passes the guard, structurally).

There is no third mode and no way from one to the other at run time: a mode
is a setting, read when a completer is asked for.

The live gate of PR-07 (the command ``gateway_probe``) has its own guarded
implementation: it makes its calls through a completer with a guard, so that
every paid attempt has its row and its reservation. Nothing here asks the
provider on its own.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING

from django.conf import settings

from travelbook.core.errors import ApiError
from travelbook.gateway import config
from travelbook.gateway.interface import Completer, Guard

if TYPE_CHECKING:
    from travelbook.gateway.transport import Fixture

MODES = ("offline", "live")

# The status of a service that is not there yet (``core.errors`` names no
# constant for it).
SERVICE_UNAVAILABLE = 503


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
    ``no_fixture``. Live: over the live transport, behind ``guard``. Without
    a guard there is no live completer (PR-07), and that is an ``ApiError``
    raised before a transport is made."""
    from travelbook.gateway.completer import make_completer
    from travelbook.gateway.transport import FixtureTransport

    if mode() == "offline":
        if isinstance(fixtures, Path | str):
            transport = FixtureTransport.from_directory(fixtures)
        else:
            transport = FixtureTransport(fixtures or ())
        return make_completer(transport=transport)

    if not getattr(settings, "RUNWARE_API_KEY", ""):
        raise config.ConfigError("RUNWARE_API_KEY is not set: LLM_MODE is live")
    if guard is None:
        # Before any transport exists, so that no client is made and no call
        # can be asked (ruling D).
        raise ApiError(
            "budget_guard_missing",
            "Live model calls wait for the budget guard (PR-07). None was given, "
            "so no call was made.",
            SERVICE_UNAVAILABLE,
            {"mode": "live"},
            retryable=False,
        )
    from travelbook.gateway.transport import RunwareTransport

    return make_completer(transport=RunwareTransport(), guard=guard)


__all__ = ["MODES", "default_completer", "mode"]
