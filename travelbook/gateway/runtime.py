"""The switch: which completer a process hands out (``LLM_MODE``).

Offline (the default) a completer answers from recorded fixtures and nothing
of the live transport is made: no client, no socket, no key. Live, a
completer needs the key and stands behind the budget guard of PR-07
(``gateway.budget.BudgetGuard`` -- the one given, or the guard of the
settings, made here) and the limiter: no paid call is made unguarded, and a
cap that cannot be read stops the completer before a transport exists.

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

from travelbook.gateway import budget, config, limiter
from travelbook.gateway.interface import Completer, Guard

if TYPE_CHECKING:
    from travelbook.gateway.transport import Fixture

MODES = ("offline", "live")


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
    ``no_fixture``. Live: over the live transport, behind ``guard`` -- the
    one given, or the budget guard of PR-07 made from the settings -- and
    with a place of the limiter taken around every attempt."""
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
        # (PR-07) Before a transport exists: a cap that cannot be read stops
        # the completer here, with nothing made that could ask the provider.
        guard = budget.BudgetGuard()

    from travelbook.gateway.transport import RunwareTransport

    return make_completer(transport=RunwareTransport(), guard=guard, limiter=limiter.default())


__all__ = ["MODES", "default_completer", "mode"]
