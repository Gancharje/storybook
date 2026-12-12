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

import hashlib
import json
from collections.abc import Iterable, Mapping
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID

from django.conf import settings
from django.db.models import Q

from travelbook.core.errors import ApiError, conflict, unprocessable
from travelbook.core.refs import Ref
from travelbook.gateway import budget, config, limiter
from travelbook.gateway.interface import Completer, Guard, Prompt, TextBudget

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


# RS2: the durable refusal is the gateway's settled attempt, not a job
# status or a best-effort PhotoAnalysis failure. No model data is stored.
_PHOTO_REFUSALS = ("refused", "bad_request")
_PHOTO_REFUSAL_MESSAGE = "The model provider refused this photo. It will not be asked again."


def photo_identity(trip_id, asset_ref, content_hash):
    """Stable identity of a particular original upload, independent of versions."""
    ref = Ref.parse(asset_ref)
    if (
        ref.kind != "asset"
        or not isinstance(content_hash, str)
        or len(content_hash) != 64
        or set(content_hash) - set("0123456789abcdef")
    ):
        raise ValueError("A photo identity requires an asset reference and original SHA-256.")
    return response_digest(
        {
            "trip": str(UUID(str(trip_id))),
            "asset": str(ref),
            "original": content_hash,
        }
    )


def _photo_calls(trip_id, asset_ref, content_hash):
    from travelbook.gateway.models import ModelCall

    ref = Ref.parse(asset_ref)
    # Legacy rows have no bound digest. A stored upload's ID is immutable;
    # recognize either UUID spelling that the original job could have used.
    legacy = Q(job__payload__asset_ref=str(ref))
    try:
        ident = UUID(ref.id)
    except ValueError:
        pass
    else:
        legacy |= Q(job__payload__asset_ref__iexact=f"asset:{ident}")
        legacy |= Q(job__payload__asset_ref__iexact=f"asset:{ident.hex}")
    return ModelCall.objects.filter(
        job__trip_id=trip_id, job__operation="l1", operation="l1"
    ).filter(
        Q(photo_identity=photo_identity(trip_id, asset_ref, content_hash))
        | (Q(photo_identity="") & legacy)
    )


# These are the same predicates used by the paid admission boundary.
_REFUSAL_ROWS = Q(
    status="failed",
    error_category__in=_PHOTO_REFUSALS,
    started_at__isnull=False,
    finished_at__isnull=False,
)
_UNRESOLVED_ROWS = Q(status="unknown", reserved_at__isnull=False)


def _photo_observations(trip_id, assets, condition):
    """One statement snapshot of the requested ledger facts, including legacy IDs."""
    from travelbook.gateway.models import ModelCall

    if not assets:
        return
    identities = {
        photo_identity(trip_id, asset_ref, digest): asset_ref
        for asset_ref, digest in assets.items()
    }
    rows = (
        ModelCall.objects.filter(
            job__trip_id=trip_id,
            job__operation="l1",
            operation="l1",
        )
        .filter(Q(photo_identity__in=identities) | Q(photo_identity=""), condition)
        .order_by("finished_at", "pk")
        .values(
            "id",
            "photo_identity",
            "job__payload",
            "status",
            "error_category",
            "started_at",
            "finished_at",
            "reserved_at",
            "repair_until",
        )
    )
    for row in rows:
        ref = identities.get(row["photo_identity"])
        if not row["photo_identity"]:
            try:
                ref = str(Ref.parse(row["job__payload"].get("asset_ref")))
            except (AttributeError, ValueError):
                continue
        if ref in assets:
            yield ref, row


def _refusal_observation(row):
    return {
        "code": "provider_refused",
        "message": _PHOTO_REFUSAL_MESSAGE,
        "problems": [],
        "category": row["error_category"],
        "model_call_id": str(row["id"]),
    }


def photo_refusals(trip_id, assets: Mapping[str, str]) -> dict[str, dict]:
    """Read settled terminal refusals for these active upload identities in one query."""
    found = {}
    for ref, row in _photo_observations(trip_id, assets, _REFUSAL_ROWS):
        found.setdefault(ref, _refusal_observation(row))
    return found


def require_photo_admission(trip_id, asset_ref, content_hash, *, job_id=None):
    """Refuse a new provider attempt while the same photo's refusal stands."""
    error = photo_refusals(trip_id, {asset_ref: content_hash}).get(asset_ref)
    if error is not None:
        raise ApiError(
            error["code"],
            error["message"],
            502,
            {"category": error["category"], "model_call_id": error["model_call_id"]},
            retryable=False,
            job_id=None if job_id is None else str(job_id),
        )


def unresolved_photo_calls(trip_id, asset_ref, content_hash):
    """The paid ambiguity predicate shared by admission and read-only reports."""
    return _photo_calls(trip_id, asset_ref, content_hash).filter(_UNRESOLVED_ROWS)


def photo_settlement_census(
    trip_id, assets: Mapping[str, str]
) -> tuple[dict[str, dict], dict[str, list[str]]]:
    """Observe all admission blockers in one ledger statement snapshot.

    Return the refusal observations as well as the distinct blocker codes:
    photo coverage must use these same observations, not query refusals again.
    The read takes no settlement locks and does not resolve or expire anything.
    """
    from django.utils import timezone

    now = timezone.now()
    contention = Q(status="prepared") | Q(repair_until__gt=now)
    refusals = {}
    ambiguity, underway = set(), set()
    for ref, row in _photo_observations(
        trip_id, assets, _REFUSAL_ROWS | _UNRESOLVED_ROWS | contention
    ):
        if (
            row["status"] == "failed"
            and row["error_category"] in _PHOTO_REFUSALS
            and row["started_at"] is not None
            and row["finished_at"] is not None
        ):
            refusals.setdefault(ref, _refusal_observation(row))
        if row["status"] == "unknown" and row["reserved_at"] is not None:
            ambiguity.add(ref)
        if row["status"] == "prepared" or (
            row["repair_until"] is not None and row["repair_until"] > now
        ):
            underway.add(ref)

    blocks = {}
    for ref in assets:
        codes = []
        if ref in refusals:
            codes.append("provider_refused")
        if ref in ambiguity:
            codes.append("outcome_unknown")
        if ref in underway:
            codes.append("attempt_underway")
        blocks[ref] = codes
    return refusals, blocks


def photo_admission_blocks(trip_id, assets: Mapping[str, str]) -> dict[str, list[str]]:
    """Read the observational blocker codes; never authorize another attempt."""
    return photo_settlement_census(trip_id, assets)[1]


def matches_l1_checkpoint(
    job_id, trip_id, asset_ref, content_hash, prompt, model, schema, format_, call_id, data
) -> bool:
    """Authenticate an unpaid checkpoint against its own successful attempt.

    Legacy successful rows lack a response digest; their server-owned
    checkpoint is still recoverable with the exact request and job binding.
    """
    from travelbook.gateway.completer import logical_key

    fingerprint = logical_key(
        prompt,
        schema=schema,
        model=model,
        bound=config.output_bound("l1"),
        response_format=format_,
    )
    row = (
        _photo_calls(trip_id, asset_ref, content_hash)
        .filter(
            pk=call_id,
            job_id=job_id,
            status="succeeded",
            model=model,
            prompt_version=prompt.prompt_version,
            request_fingerprint=fingerprint,
        )
        .first()
    )
    return row is not None and (
        not row.response_digest or row.response_digest == response_digest(data)
    )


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


def response_digest(output: Mapping[str, Any]) -> str:
    """Canonical JSON digest, without storing response text in the ledger."""
    return hashlib.sha256(
        json.dumps(
            output, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    ).hexdigest()


def request_fingerprint(
    prompt: Prompt, *, schema: str, response_format: Mapping[str, Any] | None
) -> str:
    """The exact gateway logical key, without purchasing or reserving anything."""
    from travelbook.gateway.completer import logical_key

    limits = prompt.text_budget
    if limits is None:
        raise unprocessable("invalid_call_provenance", "The gateway request identity is missing.")
    return logical_key(
        prompt,
        schema=schema,
        model=limits.model,
        bound=limits.output_tokens,
        response_format=response_format,
    )


def require_successful_calls(
    job_id: Any,
    prompt: Prompt,
    *,
    schema: str,
    model_call_ids: list[str],
    response_hash: str,
    historical: bool = False,
) -> None:
    """Check authoritative provenance, using the same key as the completer.

    The caller holds its job and input fences. This is a read of the gateway
    ledger, never a transport or a reservation. Only successful attempts of
    this exact logical request qualify; unsuccessful repair predecessors
    remain in the ledger, not in the accepted result's provenance.
    """
    from travelbook.gateway.interface import asked_response_format
    from travelbook.gateway.models import ModelCall, Status

    limits = prompt.text_budget
    if limits is None:
        raise unprocessable("invalid_call_provenance", "The gateway request identity is missing.")
    if not model_call_ids or len(model_call_ids) != len(set(model_call_ids)):
        raise unprocessable("invalid_call_provenance", "Supply distinct successful call IDs.")
    format_ = asked_response_format()
    verify_text_request(prompt, response_format=format_, historical=historical)
    fingerprint = request_fingerprint(prompt, schema=schema, response_format=format_)
    matching = {
        str(ident): digest
        for ident, digest in ModelCall.objects.filter(
            pk__in=model_call_ids,
            job_id=job_id,
            operation=prompt.operation,
            model=limits.model,
            prompt_version=prompt.prompt_version,
            config_version=limits.config_version,
            request_fingerprint=fingerprint,
            status=Status.SUCCEEDED,
        ).values_list("pk", "response_digest")
    }
    for position, ident in enumerate(model_call_ids):
        if ident not in matching:
            raise unprocessable(
                "invalid_call_provenance",
                "The call is not a successful attempt of this job's pinned gateway request.",
                {"model_call_ids": [position]},
            )
    for position, ident in enumerate(model_call_ids):
        if not matching[ident] or matching[ident] != response_hash:
            raise unprocessable(
                "invalid_response_digest",
                "The checkpoint document is not the gateway's accepted answer.",
                {"model_call_ids": [position]},
            )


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


# A conservative envelope for the two messages and the possible repair
# (the gateway's estimate uses 16 tokens of framing for each message).
TEXT_FRAMING_TOKENS = 48
DEFAULT_REPAIR_BYTES = 8192


def text_budget(operation: str, *, repair_bytes: int = DEFAULT_REPAIR_BYTES) -> TextBudget:
    """Pin the actual configured text model, price/config and output bound."""
    model = config.model_for(operation)
    context = config.capability(model).context_tokens_candidate
    if context is None:
        raise unprocessable("no_fit", "No documented context limit for this model.")
    return TextBudget(
        model=model,
        config_version=config.version(),
        context_tokens=context,
        output_tokens=config.output_bound(operation),
        repair_bytes=repair_bytes,
    )


def check_text_request(
    prompt: Prompt,
    *,
    response_format: Mapping[str, Any] | None = None,
    repair: str | None = None,
) -> int:
    """Refuse before payment unless the complete text request fits.

    Count the ASCII-escaped JSON of the actual request body, plus the
    conservative framing and configured output token bound. ASCII escaping
    bounds the UTF-8 bytes even for Cyrillic, emoji and embedded JSON.
    Before the initial call reserve the repair's escaped bytes and two
    escaped newlines; before a repair also check its actual size. This is
    an upper bound, not a provider tokenizer measurement.
    """
    from travelbook.gateway.transport import Request, messages

    limits = prompt.text_budget
    if limits is None or prompt.images:
        raise ValueError("A bounded text request needs text limits and no images.")
    note = repair or ""
    if repair is not None:
        size = len(json.dumps(note, ensure_ascii=True).encode("ascii")) - 2
        if size > limits.repair_bytes:
            raise unprocessable(
                "no_fit",
                "The repair does not fit its reserved input allowance.",
                {"required": size, "budget": limits.repair_bytes},
            )
    body = Request(
        model=limits.model,
        messages=tuple(messages(prompt.system, prompt.user, repair=note)),
        max_output_tokens=limits.output_tokens,
        response_format=response_format,
    ).body()
    required = (
        len(json.dumps(body, ensure_ascii=True, allow_nan=False).encode("ascii"))
        + TEXT_FRAMING_TOKENS
        + limits.output_tokens
    )
    if repair is None:
        required += limits.repair_bytes + 4
    if required > limits.context_tokens:
        raise unprocessable(
            "no_fit",
            "The complete editorial request does not fit the configured context.",
            {"required": required, "budget": limits.context_tokens},
        )
    return required


def verify_text_request(
    prompt: Prompt, *, response_format: Mapping[str, Any] | None, historical: bool = False
) -> None:
    """Recheck the planned limits against the actual gateway configuration."""
    planned = prompt.text_budget
    if planned is None:
        if prompt.operation in ("l5_plan", "l5_write", "l5_review"):
            raise unprocessable("no_fit", "The literary operation requires a bounded text request.")
        return
    current = text_budget(prompt.operation)
    if (
        planned.model != current.model
        or planned.config_version != current.config_version
        or planned.output_tokens != current.output_tokens
        or (
            not historical
            and (
                planned.context_tokens > current.context_tokens
                or planned.repair_bytes > current.repair_bytes
            )
        )
    ):
        raise conflict("The model configuration changed since the text request was planned.")
    check_text_request(prompt, response_format=response_format)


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
    "check_text_request",
    "default_completer",
    "documented_context",
    "fixture_completer",
    "mode",
    "photo_identity",
    "photo_refusals",
    "request_fingerprint",
    "require_photo_admission",
    "require_successful_calls",
    "response_digest",
    "stage",
    "stage_caps",
    "text_budget",
    "verify_text_request",
]
