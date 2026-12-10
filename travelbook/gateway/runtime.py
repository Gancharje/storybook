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

from collections.abc import Iterable, Mapping
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any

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

    if mode() == "offline":
        return fixture_completer(fixtures)

    if not getattr(settings, "RUNWARE_API_KEY", ""):
        raise config.ConfigError("RUNWARE_API_KEY is not set: LLM_MODE is live")
    if guard is None:
        # (PR-07) Before a transport exists: a cap that cannot be read stops
        # the completer here, with nothing made that could ask the provider.
        guard = budget.BudgetGuard()

    from travelbook.gateway.transport import RunwareTransport

    return make_completer(transport=RunwareTransport(), guard=guard, limiter=limiter.default())


def fixture_completer(
    fixtures: Iterable[Fixture] | Path | str | None = None,
) -> Completer:
    """The completer over the fixtures, whatever the mode: the one a
    rehearsal runs on. A gate that says ``--offline`` must never reach the
    live road -- in a live-mode process ``default_completer`` would build the
    paid transport and ignore the fixtures -- so a gate asks for the fixture
    completer here, by name. PR-07's gate builds the same completer for its
    rehearsal, itself (``gateway_probe``)."""
    from travelbook.gateway.completer import make_completer
    from travelbook.gateway.transport import FixtureTransport

    if isinstance(fixtures, Path | str):
        transport = FixtureTransport.from_directory(fixtures)
    else:
        transport = FixtureTransport(fixtures or ())
    return make_completer(transport=transport)


def call_rows_of(job_id: Any) -> dict[str, Any]:
    """The record of the paid attempts of one job, as a document prints it:
    every row with its attempt, its status, the category of an error, its
    estimated and actual cost -- and ``cost_usd``, their sum, where a cost of
    unknown fate counts at the reservation the budget keeps for it and a row
    that never ran counts at nothing. Nothing of what was sent or answered.

    Read here, on the gateway's public face: a gate of another module prints
    what its calls cost without reaching past this door."""
    from travelbook.gateway.models import ModelCall

    rows: list[dict[str, Any]] = []
    total = Decimal(0)
    for row in ModelCall.objects.filter(job_id=job_id).order_by("created_at", "attempt"):
        held = row.actual_cost_usd
        if held is None and row.reserved_at is not None and row.estimated_cost_usd is not None:
            held = budget.reserved_amount(row.estimated_cost_usd)
        total += held or Decimal(0)
        rows.append(
            {
                "attempt": row.attempt,
                "status": row.status,
                "error_category": row.error_category or None,
                "estimated_cost_usd": budget.text(row.estimated_cost_usd),
                "actual_cost_usd": budget.text(row.actual_cost_usd),
            }
        )
    return {"calls": rows, "cost_usd": budget.text(total)}


def call_ids_of(job_id: Any) -> list[str]:
    """The database ids of the call rows of one job, as the grouping that
    took them names them (``model_call_ids`` of ``knowledge``). Read on the
    gateway's public face, beside ``call_rows_of``."""
    from travelbook.gateway.models import ModelCall

    return [
        str(row[0])
        for row in ModelCall.objects.filter(job_id=job_id)
        .order_by("created_at", "attempt")
        .values_list("id")
    ]


def stage(label: str) -> Any:
    """The development stage the calls of the block are made under (the
    budget's own frame): the stage cap of the guard, and the label on the
    rows. A development run -- a gate, a probe -- names its stage here."""
    return budget.stage(label)


def documented_context(operation: str) -> int | None:
    """The context the dated snapshot documents for the model configured for
    ``operation`` (``context_tokens_candidate``), or None: when no snapshot is
    readable, or the operation has no model, or the snapshot documents none.
    Candidate data of the snapshot -- what the model really takes is measured
    by the live gate (PR-32). Read-only: a caller that plans a budget takes
    None as 'not documented here'."""
    try:
        return config.capability(config.model_for(operation)).context_tokens_candidate
    except config.ConfigError:
        return None


def stage_caps() -> Mapping[str, Decimal] | None:
    """The stage caps the process carries, as the budget reads them: ``None``
    when the process carries none. A gate checks the label the operator gave
    against these before anything runs and refuses an unknown one with the
    known ones named -- a typo must not pause a job mid-run as
    ``stage_unknown``. A caps file that cannot be read is said as a
    ``ValueError``: a gate that cannot start says why and stops."""
    try:
        return budget.read_caps().stage_usd
    except config.ConfigError as error:
        raise ValueError(str(error)) from None


__all__ = [
    "MODES",
    "call_ids_of",
    "call_rows_of",
    "default_completer",
    "documented_context",
    "fixture_completer",
    "mode",
    "stage",
    "stage_caps",
]
