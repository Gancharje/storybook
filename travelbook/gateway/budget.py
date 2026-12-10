"""The budget guard (PR-07): the caps, the reserve before a paid call, the
settle after it, and what the ledger reports.

``BudgetGuard`` is the ``Guard`` the gateway calls (``gateway.interface``).
Before the provider is asked, ``reserve`` checks every cap in ONE transaction
that locks the one row of the ledger (``models.BudgetLedger``) and adds the
reservation of the call -- the estimate of the call with its margin (ruling
M6) -- to ``reserved_usd``. After the attempt, ``settle`` moves that
reservation, in one locked transaction: at a known cost it becomes
``spent_usd``; at an unknown one it becomes ``unknown_usd`` and STAYS
CHARGED -- a request that timed out is never settled to zero.

The caps, in the order they are checked. First what lets a call be made at
all: frozen spending (no new paid attempt while frozen); ``PROJECT_BUDGET_USD``
(unset: live calls are blocked); the stage of the call when stage caps are
configured (a call that names no stage, or one the file does not know, is
refused); the price (a call is reserved only at the price of the dated
snapshot its ``ModelCall`` carries: a model or a price the snapshot does not
give, or an estimate that is not a positive bound, blocks). Then the room,
each cap against what counts for it plus the estimate: ``PROJECT_BUDGET_USD``,
the stage's cap, ``DEV_TOTAL_BUDGET_USD``, ``MAX_LLM_CALLS`` and
``MAX_PROJECT_TOKENS``. The last two count what the ledger counted: a call
is one logical call more; against tokens counts what the provider reported,
so a call is refused once the reported tokens have reached the cap.

A refusal is an ``ApiError`` of 429 that is not retryable, of one of two
codes: ``budget_exhausted`` (a cap has no room, or what would let a call be
made is not there) or ``budget_frozen``. ``details`` say which cap
(``cap``), why (``cause``), with its numbers; ``pause`` is true: the job
runner pauses the job on these codes.

When an attempt cost MORE than was reserved for it, the difference is charged
and spending is FROZEN: the row names the call, and no new paid attempt is
made until a person lifts it (``budget_unfreeze``). A call of unknown fate is
ended by a person only (``budget_resolve``), never by code: nothing here
releases, moves between stages or resets anything on its own.

The totals live on the row and are never recomputed from ``ModelCall`` rows:
a deleted trip takes its calls with it, and that frees nothing. Money is
``Decimal`` of eight places everywhere; what the ``stages`` column keeps is
plain text of eight places, which the constraint of the row enforces.

Nothing here logs, returns or keeps a prompt, an answer, an image, a key or
the name of a trip: numbers, moments, the ids of calls and fixed words.
"""

from __future__ import annotations

import getpass
import json
import logging
import re
import statistics
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from uuid import UUID

from django.conf import settings
from django.db import transaction
from django.db.models import BigIntegerField, Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from travelbook.core.config import AUTHORIZED_DEV_TOTAL_USD
from travelbook.core.errors import INVALID, THROTTLED, ApiError
from travelbook.gateway import config
from travelbook.gateway.models import (
    REASON_MAX_LENGTH,
    STAGE_MAX_LENGTH,
    STAGE_PATTERN,
    BudgetDecision,
    BudgetLedger,
    Decision,
    ErrorCategory,
    FreezeReason,
    ModelCall,
    Status,
)

logger = logging.getLogger(__name__)

# --- Money and labels ----------------------------------------------------------------------

CENTS = Decimal("0.00000001")
ZERO = Decimal("0.00000000")


def worker_window() -> float:
    """How long a prepared row may still be with its worker: the longest of
    the timeouts of the deployment (``RUNWARE_TEXT_TIMEOUT_SECONDS`` and
    ``RUNWARE_VISION_TIMEOUT_SECONDS``), plus the margin the window always
    kept over the text timeout -- 30 seconds (ruling L8). A row younger than
    it may still be answered by its worker, so neither a person
    (``budget_resolve``) nor the listing (``budget_reconcile``) treats it as
    abandoned yet."""
    return (
        max(
            settings.RUNWARE_TEXT_TIMEOUT_SECONDS,
            settings.RUNWARE_VISION_TIMEOUT_SECONDS,
        )
        + 30
    )


# The window by its old name, for what reads it as a number (the reconcile
# command, the tests): through the function, never on its own.
TRANSPORT_TIMEOUT_SECONDS = worker_window()

# The estimate of a call is a bound, not the bill (ruling M6): reasoning is
# counted in the output the bound already caps, and the provider's own
# accounting may differ from the snapshot's arithmetic by a little. What is
# RESERVED -- what counts against the caps, what the ledger holds, and what
# the freeze compares against -- is the estimate raised by this margin
# (rounded up to eight places, never down). A small overshoot inside the
# margin is not a defect: the ledger is frozen only when a call costs more
# than was reserved for it, or ends unknown.
ESTIMATE_MARGIN = Decimal("0.25")


def reserved_amount(estimate: Decimal) -> Decimal:
    """The reservation of a call estimated at ``estimate``: the estimate with
    its margin, never rounded down."""
    return (estimate * (Decimal(1) + ESTIMATE_MARGIN)).quantize(CENTS, rounding=ROUND_CEILING)


# The three amounts of the ledger, and of every stage.
AMOUNTS = ("spent_usd", "reserved_usd", "unknown_usd")
TOKEN_COLUMNS = ("input_tokens", "output_tokens", "reasoning_tokens")

PROJECT = "PROJECT_BUDGET_USD"
DEVELOPMENT = "DEV_TOTAL_BUDGET_USD"
STAGES = "DEV_STAGE_BUDGETS_PATH"
CALLS = "MAX_LLM_CALLS"
TOKENS = "MAX_PROJECT_TOKENS"

# A stage of development: a label, never a sentence.
STAGE: ContextVar[str | None] = ContextVar("travelbook_gateway_stage", default=None)
_LABEL = re.compile(STAGE_PATTERN)


def text(value: Decimal | int | None) -> str | None:
    """An amount as plain text of eight places: what a caller and a row
    read. The rounding is stated (ruling L9): quantized to eight places,
    ties to up -- half up -- so that a figure a person reads back is the
    figure that was written, and a sum is never shortened by the read."""
    return (
        None
        if value is None
        else format(Decimal(value).quantize(CENTS, rounding=ROUND_HALF_UP), "f")
    )


@contextmanager
def stage(label: str) -> Iterator[None]:
    """The stage a paid call is made under, for the block: the guard reads it
    when it reserves and writes it on the call. A development run names its
    stage here -- a command, or the handler of one job. Never set the variable
    without this context manager in a worker: what it holds outlives the task
    that set it there."""
    if not isinstance(label, str) or not _LABEL.fullmatch(label):
        raise ValueError(f"a stage is a label of at most {STAGE_MAX_LENGTH} characters")
    token = STAGE.set(label)
    try:
        yield
    finally:
        STAGE.reset(token)


# --- The caps ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Caps:
    """What the configuration allows, read when the guard is made. ``None``
    is a cap that is not configured; ``stage_usd`` is None when no stage caps
    are, else every stage the file gives a cap. ``development_file_usd`` is
    what the ledger file has charged already (the live runs it records, local
    and deployed): the development cap of this database counts it on top of
    what the row holds, for the one authorization of record (ADR-0008)."""

    project_usd: Decimal | None
    development_usd: Decimal | None
    max_calls: int | None
    max_tokens: int | None
    stage_usd: Mapping[str, Decimal] | None
    development_file_usd: Decimal = ZERO


def _money_setting(name: str) -> Decimal | None:
    value = getattr(settings, name, None)
    if value is None:
        return None
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
        raise config.ConfigError(f"{name}: must be a non-negative decimal amount")
    return value


def _count_setting(name: str) -> int | None:
    value = getattr(settings, name, None)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise config.ConfigError(f"{name}: must be a positive integer")
    return value


def _an_amount(value: Any) -> Decimal | None:
    """The decimal an amount of the ledger file must be, or None."""
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return None
    return amount if amount.is_finite() and amount >= 0 else None


def _stage_caps(path: str) -> tuple[dict[str, Decimal], Decimal | None, Decimal]:
    """``(stage -> cap, the total the owner authorized, what the file charged)``
    of the ledger file the setting names, or ``ConfigError``: a cap that cannot
    be read authorizes nothing. Its messages name the setting and a stage,
    never the file's text. What the file charged is the three figures of its
    totals that the row of a ledger holds too -- what was settled, what is
    held unknown, what is still reserved: the spend of every live run it
    records, local or deployed."""
    try:
        document = json.loads(Path(path).read_bytes())
    except OSError:
        raise config.ConfigError(f"{STAGES}: cannot be read, so no stage is authorized") from None
    except ValueError:
        raise config.ConfigError(f"{STAGES}: is not JSON, so no stage is authorized") from None
    caps = document.get("stage_caps_usd") if isinstance(document, dict) else None
    if not isinstance(caps, dict) or not caps:
        raise config.ConfigError(f'{STAGES}: has no "stage_caps_usd" object of a stage and its cap')
    found: dict[str, Decimal] = {}
    for label, cap in caps.items():
        amount = _an_amount(cap)
        if not isinstance(label, str) or not _LABEL.fullmatch(label):
            raise config.ConfigError(f"{STAGES}: a stage is a label of letters, digits and _ . -")
        if amount is None:
            raise config.ConfigError(f"{STAGES}: the cap of the stage {label} is not an amount")
        found[label] = amount
    authorization = document.get("authorization")
    total = authorization.get("authorized_total_usd") if isinstance(authorization, dict) else None
    authorized = None if total is None else _an_amount(total)
    if total is not None and authorized is None:
        raise config.ConfigError(f"{STAGES}: authorized_total_usd is not an amount")
    charged = ZERO
    totals = document.get("totals") if isinstance(document, dict) else None
    if totals is not None:
        for name in ("settled_actual_usd", "unknown_usd", "reserved_usd"):
            value = totals.get(name)
            if value is None:
                continue
            amount = _an_amount(value)
            if amount is None:
                raise config.ConfigError(f"{STAGES}: the {name} of the totals is not an amount")
            charged += amount
    return found, authorized, charged


def read_caps() -> Caps:
    """The caps of the settings, as the guard is made with them. What is set
    wrongly here was refused when the process started; this refuses it again.
    The development cap is never above the total the owner authorized in the
    ledger file, and never above the authorization of record (5 USD, ADR-0008):
    a larger figure was refused at start-up and is refused here too."""
    development = _money_setting(DEVELOPMENT)
    if development is not None and development > AUTHORIZED_DEV_TOTAL_USD:
        raise config.ConfigError(
            f"{DEVELOPMENT}: above the authorization of record, "
            f"{format(AUTHORIZED_DEV_TOTAL_USD, 'f')} USD"
        )
    stage_usd = None
    charged = ZERO
    path = getattr(settings, STAGES, None)
    if path:
        stage_usd, authorized, charged = _stage_caps(str(path))
        if authorized is not None and (development is None or authorized < development):
            development = authorized
    return Caps(
        project_usd=_money_setting(PROJECT),
        development_usd=development,
        max_calls=_count_setting(CALLS),
        max_tokens=_count_setting(TOKENS),
        stage_usd=stage_usd,
        development_file_usd=charged,
    )


# --- The row of the ledger -----------------------------------------------------------------


def _locked() -> BudgetLedger:
    """The one row, locked for the transaction of the caller -- which must be
    short and must end before a provider is asked. Made if nothing wrote it
    yet: two writers that both find none make the same row, once."""
    try:
        return BudgetLedger.objects.select_for_update().get(pk=1)
    except BudgetLedger.DoesNotExist:
        with transaction.atomic():
            BudgetLedger.objects.get_or_create(pk=1)
        return BudgetLedger.objects.select_for_update().get(pk=1)


def current() -> BudgetLedger:
    """The row as it stands, for a reader: an empty one before the first call."""
    row = BudgetLedger.objects.filter(pk=1).first()
    if row is not None:
        return row
    empty = BudgetLedger(singleton=1)
    for name in AMOUNTS:
        setattr(empty, name, ZERO)
    return empty


def held(stages: Mapping[str, Any], label: str) -> dict[str, Decimal]:
    """The three amounts of one stage on the row: zeros where nothing was
    ever held for it."""
    kept = stages.get(label) or {}
    return {name: Decimal(kept.get(name) or "0") for name in AMOUNTS}


def _put(row: BudgetLedger, label: str, **amounts: Decimal) -> None:
    """Write the amounts of a stage on the row. The caller holds the lock."""
    row.stages = {
        **row.stages,
        label: {name: text(value) for name, value in amounts.items()},
    }


def _move(row: BudgetLedger, label: str, name: str, by: Decimal) -> None:
    """Add ``by`` (which may be negative) to one amount of a stage, never
    below zero."""
    amounts = held(row.stages, label)
    amounts[name] = max(ZERO, amounts[name] + by)
    _put(row, label, **amounts)


# --- What a cap says -----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Stand:
    """A cap and where it stands: ``used`` is what counts against it. For the
    development cap, ``file_usd`` is the part of it that the ledger file
    charged -- live runs recorded outside this database."""

    name: str
    limit: Decimal | int | None
    used: Decimal | int
    unit: str  # "usd", "calls" or "tokens"
    file_usd: Decimal = ZERO


def _stands(row: BudgetLedger, caps: Caps) -> list[_Stand]:
    """Every cap, in the order they are checked. Against a cap of money counts
    spent + reserved + unknown -- for the development cap, what the ledger
    file charged on top of that (ruling of the spend cap: the one
    authorization of record is shared by local and deployed tests); against
    the counters the ledger's own count."""
    money = row.spent_usd + row.reserved_usd + row.unknown_usd
    stands = [_Stand(PROJECT, caps.project_usd, money, "usd")]
    for label, cap in (caps.stage_usd or {}).items():
        stands.append(_Stand(f"stage:{label}", cap, sum(held(row.stages, label).values()), "usd"))
    if caps.development_usd is not None:
        stands.append(
            _Stand(
                DEVELOPMENT,
                caps.development_usd,
                money + caps.development_file_usd,
                "usd",
                file_usd=caps.development_file_usd,
            )
        )
    if caps.max_calls is not None:
        stands.append(_Stand(CALLS, caps.max_calls, row.logical_calls, "calls"))
    if caps.max_tokens is not None:
        stands.append(
            _Stand(TOKENS, caps.max_tokens, row.input_tokens + row.output_tokens, "tokens")
        )
    return stands


def _remaining(stand: _Stand) -> Decimal | int | None:
    if stand.limit is None:
        return None
    left = max(Decimal(0), Decimal(stand.limit) - stand.used)
    return left if stand.unit == "usd" else int(left)


def _numbers(stand: _Stand, row: BudgetLedger) -> dict[str, Any]:
    """The numbers of a cap of money: its limit and, of what counts against
    it, the three amounts and what remains."""
    label = stand.name.removeprefix("stage:")
    amounts = (
        held(row.stages, label)
        if stand.name.startswith("stage:")
        else {name: getattr(row, name) for name in AMOUNTS}
    )
    return {
        "limit": text(stand.limit),
        "spent": text(amounts["spent_usd"]),
        "reserved": text(amounts["reserved_usd"]),
        "unknown": text(amounts["unknown_usd"]),
        "remaining": text(_remaining(stand)),
        **({"file_charged_usd": text(stand.file_usd)} if stand.file_usd else {}),
    }


# --- Refusals ------------------------------------------------------------------------------

EXHAUSTED = "budget_exhausted"
FROZEN = "budget_frozen"

EXHAUSTED_MESSAGE = "The budget has no room for this model call, so it was not made."
UNSET_MESSAGE = (
    "Live model calls are blocked: no project budget is configured, so the call was not made."
)
UNPRICED_MESSAGE = "The call cannot be priced from the dated model snapshot, so it was not made."
UNBOUNDED_MESSAGE = "The cost of the call cannot be bounded, so it was not made."
NO_STAGE_MESSAGE = (
    "Live model calls are blocked: the call names no stage of development, so it was not made."
)
UNKNOWN_STAGE_MESSAGE = (
    "Live model calls are blocked: the ledger authorizes no cap for the stage of this call, "
    "so it was not made."
)
FROZEN_MESSAGE = (
    "Spending is frozen until a person has reconciled it, so the model call was not made."
)

# Why a call is not made -> the sentence the caller reads.
CAUSES = {
    "no_room": EXHAUSTED_MESSAGE,
    "unset": UNSET_MESSAGE,
    "model_not_listed": UNPRICED_MESSAGE,
    "price_missing": UNPRICED_MESSAGE,
    "price_changed": UNPRICED_MESSAGE,
    "unbounded": UNBOUNDED_MESSAGE,
    "stage_missing": NO_STAGE_MESSAGE,
    "stage_unknown": UNKNOWN_STAGE_MESSAGE,
    "frozen": FROZEN_MESSAGE,
}


def _refusal(
    row: BudgetLedger,
    caps: Caps,
    *,
    cause: str,
    cap: str,
    stage: str | None,
    estimate: Decimal | None,
    job_id: str | None,
    stand: _Stand | None = None,
    **more: Any,
) -> ApiError:
    """The ``ApiError`` of a call that is not made: 429, not retryable, with
    the numbers a person needs to see which cap is full. Those of the cap
    that refused come first; those of the whole ledger come under
    ``ledger``."""
    details: dict[str, Any] = {
        "cap": cap,
        "cause": cause,
        "pause": True,
        "estimated_cost_usd": text(estimate),
        "stage": stage,
    }
    if stand is not None and stand.unit == "usd":
        details.update(_numbers(stand, row))
    elif stand is not None:
        details["counter"] = {
            "name": stand.name,
            "limit": stand.limit,
            "used": stand.used,
            "remaining": _remaining(stand),
        }
    whole = _stands(row, caps)[0]
    details["ledger"] = _numbers(whole, row)
    details.update(more)
    code = FROZEN if cause == "frozen" else EXHAUSTED
    return ApiError(code, CAUSES[cause], THROTTLED, details, retryable=False, job_id=job_id)


# --- The guard -----------------------------------------------------------------------------


class BudgetGuard:
    """The ``Guard`` of the gateway: ``reserve`` before the provider is
    asked, ``settle`` after. It holds the caps and nothing else: no state
    between calls, no connection of its own."""

    def __init__(self, caps: Caps | None = None):
        self.caps = caps if caps is not None else read_caps()

    def reserve(self, call: ModelCall) -> None:
        """One transaction: the row is locked, every cap is checked against
        what counts for it plus the estimate of the call, and -- only when
        all of them have room -- the reservation (the estimate with its
        margin, ruling M6) is added to ``reserved_usd``. A refusal of the
        caps changes nothing. A row that was reserved already, or that is no
        longer prepared -- a person or another worker has it -- is refused
        with a retryable 429 (ruling b: a code that is neither 409 nor 422
        nor one that pauses a job), naming the wait; the job runner asks
        again and the attempt it made is its own."""
        stage = STAGE.get()
        if not stage and call.job_id is not None:
            # (ruling L11) A call names its stage: the job's operation when
            # the caller set none, so that the stage accounting of the ledger
            # groups what no development stage named.
            stage = call.operation[:STAGE_MAX_LENGTH]
        with transaction.atomic():
            row = _locked()
            kept = ModelCall.objects.select_for_update().filter(pk=call.pk).first()
            if kept is None or kept.reserved_at is not None or kept.status != Status.PREPARED:
                raise ApiError(
                    # The word of the gateway for "another end of this call
                    # stands in its place": the row was settled already, or
                    # is with another worker. Nothing was reserved here.
                    "attempt_underway",
                    "Another end of this model call stands in its place; nothing was "
                    "reserved. The call is asked again after the wait it names.",
                    THROTTLED,
                    {
                        "model_call_id": str(call.pk),
                        "retry_after": 1.0,
                        "retry_after_seconds": 1.0,
                    },
                    retryable=True,
                    job_id=None if call.job_id is None else str(call.job_id),
                )
            # What is held is the reservation (ruling M6): the estimate with
            # its margin, which is also what counted against the caps and
            # what the freeze compares against.
            reservation = reserved_amount(self._admit(call, row, stage))
            now = timezone.now()
            row.reserved_usd += reservation
            row.paid_attempts += 1
            if self._counts_as_logical_call(call):
                # One logical call of one key (the job, the operation and the
                # fingerprint) is counted once, whatever made the rows of it:
                # an attempt refused before it ran is numbered from one again
                # (PR-06), and a repair is another attempt of the same call.
                row.logical_calls += 1
            if stage:
                _move(row, stage, "reserved_usd", reservation)
            row.save(
                update_fields=[
                    "reserved_usd",
                    "paid_attempts",
                    "logical_calls",
                    "stages",
                    "updated_at",
                ]
            )
            kept.stage, kept.reserved_at = stage or "", now
            kept.save(update_fields=["stage", "reserved_at"])
            call.stage, call.reserved_at = stage or "", now

    def _counts_as_logical_call(self, call: ModelCall) -> bool:
        """Whether this attempt is the first ever reserved of its logical call
        (the job, the operation and the fingerprint): only then is the
        counter of logical calls moved. The caller holds the lock of the
        ledger."""
        others = ModelCall.objects.filter(
            operation=call.operation,
            request_fingerprint=call.request_fingerprint,
            reserved_at__isnull=False,
        ).exclude(pk=call.pk)
        if call.job_id is None:
            return not others.filter(job__isnull=True).exists()
        return not others.filter(job_id=call.job_id).exists()

    def settle(self, call: ModelCall, outcome: Mapping[str, Any]) -> None:
        """One transaction: the reservation of the attempt becomes spent, at
        the actual cost when ``cost_known`` is true, or ``unknown_usd`` when
        it is false -- where it stays until a person ends the call. An
        attempt that cost more than was reserved freezes spending. Called
        again for the same attempt, or for one that was never reserved, it
        changes nothing: money moves once per reservation. It never raises on
        what it cannot read (ruling a): an attempt that has not ended, or a
        figure that is not a number, is settled as unknown -- one ERROR line,
        the reservation stays charged until a person ends the call. The
        raises stay for the operator commands (``budget.resolve``)."""
        with transaction.atomic():
            row = _locked()
            reservation = _reservation(call)
            if reservation is None or reservation.settled:
                return
            # (L1) The figures come from the row of the call -- the gateway
            # settles the row before it tells the guard -- never from the
            # caller's mapping. The mapping is the fallback for a row that
            # left with its trip: the instance the guard reserved keeps what
            # it wrote.
            facts = (
                ModelCall.objects.filter(pk=call.pk)
                .values(
                    "status",
                    "actual_cost_usd",
                )
                .first()
            )
            source = facts if facts is not None else outcome
            status = source.get("status")
            raw = source.get("actual_cost_usd")
            unknown, actual = True, None
            if status in (Status.SUCCEEDED, Status.FAILED, Status.UNKNOWN):
                if raw is None:
                    pass  # nothing was reported: the fate of the cost is unknown
                else:
                    # (ruling V6 of the second review) A cost is a finite
                    # non-negative amount: a figure that parses but is not
                    # one is unreadable, and the settlement stays unknown.
                    try:
                        parsed = Decimal(str(raw))
                    except (InvalidOperation, TypeError, ValueError):
                        parsed = None
                    if parsed is not None and parsed.is_finite() and parsed >= 0:
                        actual = parsed.quantize(CENTS)
                        unknown = False
                    else:
                        self._unreadable(call, "the cost it reported is not a figure of money")
            else:
                self._unreadable(call, "the attempt has not ended")
                status = Status.UNKNOWN
            call.settled_at = _settle(
                row,
                reservation,
                actual=actual,
                unknown=unknown,
                status=status,
                tokens=tuple(getattr(call, name, None) for name in TOKEN_COLUMNS),
                call_id=call.pk,
            )

    def _unreadable(self, call: ModelCall, why: str) -> None:
        """One ERROR line for an outcome the guard cannot read. The
        settlement stands as unknown; the fault is never raised here."""
        logger.error(
            "gateway: the outcome of model call %s cannot be read (%s); "
            "its reservation is settled as unknown and stays charged",
            call.pk,
            why,
        )

    def _admit(self, call: ModelCall, row: BudgetLedger, stage: str | None) -> Decimal:
        """The estimate of the call, when every cap has room for it; else the
        refusal, before anything was written."""
        caps = self.caps
        job_id = None if call.job_id is None else str(call.job_id)

        def refuse(cause: str, cap: str | None = None, **more: Any) -> ApiError:
            return _refusal(
                row,
                caps,
                cause=cause,
                cap=cap or cause,
                stage=stage,
                estimate=None,
                job_id=job_id,
                **more,
            )

        money = row.spent_usd + row.reserved_usd + row.unknown_usd
        if row.frozen:
            raise refuse(
                "frozen",
                cap="frozen",
                frozen_reason=row.frozen_reason,
                frozen_model_call_id=(
                    None if row.frozen_model_call_id is None else str(row.frozen_model_call_id)
                ),
                frozen_at=None if row.frozen_at is None else row.frozen_at.isoformat(),
            )
        if caps.project_usd is None:
            raise refuse("unset", PROJECT, stand=_Stand(PROJECT, None, money, "usd"))
        if caps.stage_usd is not None:
            if not stage:
                raise refuse("stage_missing", STAGES)
            if stage not in caps.stage_usd:
                raise refuse("stage_unknown", STAGES)
        estimate = self._priced(call, refuse)
        # What the calls still in flight were reserved for in tokens: their
        # bounds, held against the cap until they settle and what the provider
        # reported takes their place. Read inside the lock, so that two
        # concurrent reserves cannot oversubscribe the token cap.
        held_bounds = 0
        if caps.max_tokens is not None:
            held_bounds = (
                ModelCall.objects.filter(reserved_at__isnull=False, settled_at__isnull=True)
                .exclude(pk=call.pk)
                .aggregate(
                    held=Coalesce(Sum("input_bound"), 0, output_field=BigIntegerField())
                    + Coalesce(Sum("output_bound"), 0, output_field=BigIntegerField())
                )["held"]
            )
        # Every cap but the stages this call is not of.
        wanted = {PROJECT, DEVELOPMENT, CALLS, TOKENS, f"stage:{stage}"}
        for stand in _stands(row, caps):
            if stand.name not in wanted:
                continue
            # What this call adds to a counter: a logical call the ledger
            # never counted is one more (a repair is not, and neither is a
            # re-run of one counted already -- the same predicate the counter
            # itself moves by, ruling V5 of the second review); the call's
            # own estimate in tokens (M2) -- the bounds on its row, never a
            # flat one.
            if stand.unit == "usd":
                share: Decimal | int = reserved_amount(estimate)
            elif stand.unit == "calls":
                share = 1 if self._counts_as_logical_call(call) else 0
            else:
                share = (call.input_bound or 0) + (call.output_bound or 0)
                stand = _Stand(stand.name, stand.limit, stand.used + held_bounds, stand.unit)
            if stand.used + share > stand.limit or (
                # A call whose bounds are missing adds nothing to the count:
                # once the reported tokens have reached the cap, nothing fits.
                stand.unit == "tokens" and stand.used >= stand.limit
            ):
                raise _refusal(
                    row,
                    caps,
                    cause="no_room",
                    cap=stand.name,
                    stand=stand,
                    stage=stage,
                    estimate=estimate,
                    job_id=job_id,
                )
        return estimate

    def _priced(self, call: ModelCall, refuse: Any) -> Decimal:
        """The estimate of the call, when the dated snapshot stands for it.
        The model is listed with a complete price for its kind; the prices the
        row keeps are those of the snapshot now; the estimate is a positive
        bound (for an image, at least the price of one)."""
        try:
            kind = config.models()[call.model].get("kind")
            prices = config.prices(call.model)
        except KeyError:
            raise refuse("model_not_listed") from None
        except config.ConfigError:
            raise refuse("price_missing", "MODEL_CONFIG_PATH") from None
        if kind == "chat":
            complete = (
                prices.input_per_million is not None and prices.output_per_million is not None
            )
        elif kind == "image":
            complete = prices.per_image is not None
        else:
            complete = False
        if not complete:
            raise refuse("price_missing", "MODEL_CONFIG_PATH")

        def plain(value: Decimal | None) -> str | None:
            return None if value is None else format(value, "f")

        kept = call.price_snapshot
        if (
            kept.get("version") != prices.version
            # The configuration a row was estimated under is the digest of the
            # snapshot file (ruling H): a changed file is another
            # configuration, even on the same date. The date itself is what
            # ``price_snapshot`` keeps.
            or call.config_version != config.version()
            or kept.get("model") != call.model
            or kept.get("input_per_million_usd") != plain(prices.input_per_million)
            or kept.get("output_per_million_usd") != plain(prices.output_per_million)
            or kept.get("per_image_usd") != plain(prices.per_image)
        ):
            raise refuse("price_changed", "MODEL_CONFIG_PATH")
        estimate = Decimal(call.estimated_cost_usd)
        if not estimate.is_finite() or estimate <= 0:
            raise refuse("unbounded", "MODEL_CONFIG_PATH")
        if kind == "image" and estimate < prices.per_image:
            raise refuse("unbounded", "MODEL_CONFIG_PATH")
        return estimate


# --- What the ledger holds for one call ----------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Reservation:
    """What the ledger holds for a call: its stage, its estimate, and where
    the estimate is: still reserved (``settled`` false: in flight, or never
    settled) or, after the guard settled it at no known cost, in
    ``unknown_usd``."""

    stage: str
    estimate: Decimal
    settled: bool
    status: str
    actual: Decimal | None


def _reservation(call: ModelCall) -> _Reservation | None:
    """Read from the row of the call; when the row is gone -- with its trip
    -- from the instance the guard reserved, which keeps what it wrote.
    None when nothing was ever reserved for it."""
    row = (
        ModelCall.objects.filter(pk=call.pk)
        .values(
            "reserved_at", "settled_at", "stage", "estimated_cost_usd", "status", "actual_cost_usd"
        )
        .first()
    )
    if row is None:
        if getattr(call, "reserved_at", None) is None:
            return None
        row = {
            "settled_at": getattr(call, "settled_at", None),
            "stage": getattr(call, "stage", "") or "",
            "estimated_cost_usd": call.estimated_cost_usd,
            "status": call.status,
            "actual_cost_usd": call.actual_cost_usd,
        }
    elif row["reserved_at"] is None:
        return None
    return _Reservation(
        stage=row["stage"],
        # What the ledger holds for the call is the reservation (ruling M6):
        # the estimate with its margin, as reserve held it.
        estimate=reserved_amount(Decimal(row["estimated_cost_usd"])),
        settled=row["settled_at"] is not None,
        status=row["status"],
        actual=row["actual_cost_usd"],
    )


def _settle(
    row: BudgetLedger,
    reservation: _Reservation,
    *,
    actual: Decimal | None,
    unknown: bool,
    status: str,
    tokens: tuple[int | None, ...],
    call_id: UUID,
    write: Mapping[str, Any] | None = None,
) -> datetime:
    """The one place money moves after a reserve: the reservation (ruling M6:
    the estimate with its margin) leaves where it was held and -- at a known
    cost -- the actual becomes spent (None, for a call a person ended as
    unchanged, is nothing); while the cost is unknown (``unknown``) the
    reservation becomes ``unknown_usd`` and stays charged. An actual above
    the reservation charges the difference and freezes spending. The caller
    holds the lock of the row. Returns the moment, which is written to the
    call as ``settled_at`` (with ``write``: what a resolution changes)."""
    now = timezone.now()
    estimate = reservation.estimate
    held_in = "unknown_usd" if reservation.settled else "reserved_usd"
    setattr(row, held_in, max(ZERO, getattr(row, held_in) - estimate))
    if reservation.stage:
        _move(row, reservation.stage, held_in, -estimate)
    if unknown:
        row.unknown_usd += estimate
        if reservation.stage:
            _move(row, reservation.stage, "unknown_usd", estimate)
    else:
        charged = ZERO if actual is None else actual
        row.spent_usd += charged
        if reservation.stage:
            _move(row, reservation.stage, "spent_usd", charged)
        if charged > estimate:
            row.frozen = True
            row.frozen_reason = FreezeReason.ACTUAL_ABOVE_RESERVATION
            row.frozen_model_call_id = call_id
            row.frozen_at = now
            logger.error(
                "gateway: spending is frozen: model call %s cost %s where %s was reserved",
                call_id,
                text(charged),
                text(estimate),
            )
    if not reservation.settled:
        # The first settlement of the attempt: what it reported is counted now.
        for name, count in zip(TOKEN_COLUMNS, tokens, strict=True):
            setattr(row, name, getattr(row, name) + (count or 0))
        if status == Status.SUCCEEDED:
            row.accepted_outputs += 1
    row.save(
        update_fields=[
            *AMOUNTS,
            *TOKEN_COLUMNS,
            "accepted_outputs",
            "frozen",
            "frozen_reason",
            "frozen_model_call_id",
            "frozen_at",
            "stages",
            "updated_at",
        ]
    )
    ModelCall.objects.filter(pk=call_id).update(settled_at=now, **dict(write or {}))
    return now


# --- Reconciliation: by a person only ------------------------------------------------------

# A reason is words. A run of characters this long, without a space, reads
# like a credential that was pasted: it is refused, not kept.
_LIKELY_SECRET = re.compile(r"[A-Za-z0-9_\-/=+]{20,}")


def reason_text(words: str, *, required: bool) -> str:
    """The reason a person wrote, as the ledger keeps it: trimmed, short
    enough, made of words. ``ApiError`` when it is missing though required,
    or when it looks like it holds a credential."""
    words = (words or "").strip()
    if not words and required:
        raise ApiError("invalid", "Write why, in a few words: --reason is required here.", INVALID)
    if len(words) > REASON_MAX_LENGTH:
        raise ApiError(
            "invalid", f"The reason is longer than {REASON_MAX_LENGTH} characters.", INVALID
        )
    if _LIKELY_SECRET.search(words):
        raise ApiError(
            "invalid",
            "The reason looks like it holds a credential: write words, never a key.",
            INVALID,
        )
    return words


def money(words: str) -> Decimal:
    """A Decimal of eight places from what a person typed; ``ApiError`` for
    what is not a non-negative amount."""
    try:
        value = Decimal(str(words).strip())
    except InvalidOperation:
        raise ApiError("invalid", "The amount is not a decimal number.", INVALID) from None
    if not value.is_finite() or value < 0 or value.as_tuple().exponent < -8:
        raise ApiError(
            "invalid", "The amount is a non-negative decimal of at most eight places.", INVALID
        )
    return value.quantize(CENTS)


def who() -> str:
    """The account of the operating system a command runs under: what the
    ledger keeps as the one who decided."""
    try:
        return getpass.getuser()[:64] or "unknown"
    except OSError:
        return "unknown"


def unended() -> list[ModelCall]:
    """The calls a person may end (``budget_resolve``): reserved, and either
    never settled (in flight, or abandoned by a worker) or settled at no known
    cost. Their estimate is held, in ``reserved_usd`` or in ``unknown_usd``.
    Newest first."""
    return list(
        ModelCall.objects.filter(reserved_at__isnull=False)
        .filter(Q(settled_at__isnull=True) | Q(actual_cost_usd__isnull=True))
        .order_by("-created_at")
    )


def resolve(
    model_call_id: UUID, *, actual_usd: Decimal | None, reason: str, actor: str
) -> tuple[BudgetDecision, BudgetLedger]:
    """A person ends a call whose fate or cost is unknown, by its id:
    ``actual_usd`` is the figure of the provider, or None for ``--uncharged``
    (the documented decision that nothing was charged). The estimate stops
    being held and the figure becomes spent; an actual above the estimate
    freezes spending, as after any call. The call's row is written with the
    figure, and a decision is written with who ran it, when and why.

    A call is resolved once (ruling M1): a second resolve of the same call
    raises ``LookupError`` and moves nothing. A succeeded call the ledger
    settled at a known cost is refused as well: the money stands as it
    settled, and nothing is written (ruling V2 of the second review). One
    that succeeded without a cost the ledger ever learned is ended at the
    person's figure: the figure is written on the row and the hold becomes
    spent; nothing else of the row changes."""
    with transaction.atomic():
        row = _locked()
        try:
            call = ModelCall.objects.select_for_update().get(pk=model_call_id)
        except ModelCall.DoesNotExist:
            raise LookupError(
                "No model call has this id: its row may be gone with its trip. "
                "What it holds stays charged."
            ) from None
        # (ruling V3 of the second review) Only a resolve was a resolve: a
        # person's accept of the call frees its key and is no resolve, and
        # it does not stand in the way of ending the call.
        if BudgetDecision.objects.filter(
            model_call_id=call.id,
            command__in=(Decision.RESOLVED_AT_FIGURE, Decision.RESOLVED_UNCHARGED),
        ).exists():
            raise LookupError("The call was resolved already: its decision stands, nothing moves.")
        if call.status == Status.PREPARED:
            # (ruling L5) A prepared row younger than the timeout of the
            # transport may still be answered by its worker: it is not ours
            # to end yet.
            moment = call.started_at or call.created_at
            if moment + timedelta(seconds=worker_window()) > timezone.now():
                raise LookupError(
                    "The call is still with its worker: nothing is ended before the "
                    "timeout of the transport has passed."
                )
        reservation = _reservation(call)
        if reservation is None:
            raise LookupError("The call holds nothing to resolve: nothing was reserved for it.")
        actual = None if actual_usd is None else Decimal(actual_usd).quantize(CENTS)
        if call.status == Status.SUCCEEDED and call.actual_cost_usd is not None:
            # (ruling V2 of the second review) Settled at a known cost: the
            # money stands as it settled. A person's figure beside it would
            # say one thing and the ledger another.
            raise LookupError(
                "The call succeeded and its cost is settled: nothing is resolved, the money stands."
            )
        if reservation.settled and call.actual_cost_usd is not None:
            raise LookupError("The call holds nothing to resolve: its cost is settled.")
        decision = BudgetDecision.objects.create(
            command=(
                Decision.RESOLVED_AT_FIGURE if actual is not None else Decision.RESOLVED_UNCHARGED
            ),
            model_call_id=call.id,
            amount_usd=actual,
            reason=reason,
            actor=actor,
        )
        write: dict[str, Any] = {}
        if call.status != Status.SUCCEEDED:
            # Ended by the person: no accepted answer, and a cost that is known.
            write = {
                "status": Status.FAILED,
                "error_category": call.error_category or ErrorCategory.INTERNAL,
                "actual_cost_usd": actual if actual is not None else 0,
                "finished_at": call.finished_at or timezone.now(),
            }
        else:
            # (ruling V2 of the second review) A succeeded call without a
            # cost the ledger ever learned: the person's figure is written
            # on the row, and nothing else of it changes.
            write = {"actual_cost_usd": ZERO if actual is None else actual}
        _settle(
            row,
            reservation,
            actual=actual,
            unknown=False,  # the person said what it cost, or that nothing did
            status=call.status,
            tokens=tuple(getattr(call, name) for name in TOKEN_COLUMNS),
            call_id=call.id,
            write=write,
        )
        return decision, row


def held_for_no_row() -> tuple[Decimal, Decimal]:
    """``(reserved, unknown)``: what the ledger holds that no listed call
    explains -- the holds of rows its trip took with it while the call was in
    flight. The listing (``budget_reconcile``) prints it; a person releases
    it (``release``)."""
    return _held_for_no_row(current())


def _held_for_no_row(row: BudgetLedger) -> tuple[Decimal, Decimal]:
    """The difference between what ``row`` holds and what the listed calls
    (``unended``) hold: each of those holds its reservation (ruling M6), in
    ``reserved_usd`` while it is not settled and in ``unknown_usd`` once it
    settled at no known cost. What is left over is held for a row that is
    gone. The caller holds the lock when it acts on the answer."""
    reserved, unknown = ZERO, ZERO
    for call in unended():
        amount = reserved_amount(Decimal(call.estimated_cost_usd))
        if call.settled_at is not None and call.actual_cost_usd is None:
            unknown += amount
        else:
            reserved += amount
    return (
        max(ZERO, Decimal(row.reserved_usd) - reserved).quantize(CENTS),
        max(ZERO, Decimal(row.unknown_usd) - unknown).quantize(CENTS),
    )


def release(*, reason: str, actor: str) -> tuple[BudgetDecision, Decimal, Decimal]:
    """A person releases what is held for no row (ruling V1 of the second
    review): the ledger holds it, the row of the call is gone -- its trip was
    deleted by hand while the call was in flight -- and no id can end it. The
    documented decision that nothing was charged releases it: the amounts
    leave the ledger, nothing becomes spent, and one decision whose
    ``model_call_id`` is NULL (the row it would name is gone) keeps who ran
    it, when and why. The amounts a stage still keeps are the stage's own:
    the row is gone, and with it the stage the call named. ``LookupError``
    when nothing is held for no row. Nothing else releases such a hold."""
    with transaction.atomic():
        row = _locked()
        reserved, unknown = _held_for_no_row(row)
        if reserved <= 0 and unknown <= 0:
            raise LookupError(
                "Nothing is held for a row that is gone: the ledger and the listed calls add up."
            )
        row.reserved_usd = max(ZERO, row.reserved_usd - reserved)
        row.unknown_usd = max(ZERO, row.unknown_usd - unknown)
        decision = BudgetDecision.objects.create(
            command=Decision.RESOLVED_UNCHARGED,
            model_call_id=None,
            amount_usd=None,
            reason=reason,
            actor=actor,
        )
        row.save(update_fields=["reserved_usd", "unknown_usd", "updated_at"])
        logger.warning(
            "gateway: a person released %s reserved and %s unknown, held for no row "
            "(decision %s by %s)",
            text(reserved),
            text(unknown),
            decision.id,
            actor,
        )
        return decision, reserved, unknown


def unfreeze(*, reason: str, actor: str) -> BudgetDecision:
    """A person lifts the freeze, with a reason: the row forgets it, the
    decision keeps it. ``LookupError`` when spending is not frozen."""
    with transaction.atomic():
        row = _locked()
        if not row.frozen:
            raise LookupError("Spending is not frozen.")
        decision = BudgetDecision.objects.create(
            command=Decision.UNFROZEN,
            model_call_id=row.frozen_model_call_id,
            reason=reason,
            actor=actor,
        )
        row.frozen = False
        row.frozen_reason = ""
        row.frozen_model_call_id = None
        row.frozen_at = None
        row.save(
            update_fields=[
                "frozen",
                "frozen_reason",
                "frozen_model_call_id",
                "frozen_at",
                "updated_at",
            ]
        )
        logger.warning("gateway: spending was unfrozen (decision %s)", decision.id)
        return decision


# --- Telemetry -----------------------------------------------------------------------------


def accepted(operation: str, request_fingerprint: str, *, job_id: Any = None) -> ModelCall | None:
    """The accepted attempt of the logical call, if one was ever made and
    reserved: the gateway's answer to "may this result be reused?". The key
    is the job, the operation and the fingerprint (ruling c): a result of
    another job is not this one's. The layers decide to reuse; the answer's
    text is not kept here. A call the person freed -- the decision of
    ``budget_accept`` names it -- is not the standing result any more:
    asking the call again pays for it."""
    key = ModelCall.objects.filter(
        operation=operation,
        request_fingerprint=request_fingerprint,
        status=Status.SUCCEEDED,
        reserved_at__isnull=False,
    )
    key = key.filter(job_id=job_id) if job_id is not None else key.filter(job__isnull=True)
    freed = BudgetDecision.objects.filter(
        command=Decision.ACCEPTED, model_call_id__isnull=False
    ).values_list("model_call_id", flat=True)
    return key.exclude(id__in=freed).order_by("-created_at").first()


class _Tally:
    """What one operation did with one model, over the rows that were reserved.

    A logical call is counted once per key (the job, the operation and the
    fingerprint): rows of a re-run of one job share the key and are not
    another logical call."""

    def __init__(self) -> None:
        self.keys: set[tuple[str | None, str]] = set()
        self.attempts = 0
        self.accepted = 0
        self.failures: dict[str, int] = {}
        self.unknown = 0
        self.open = 0
        self.latencies: list[int] = []
        self.tokens = [0, 0, 0]
        self.bounds = [0, 0]
        self.unreported = 0
        self.estimated = ZERO
        self.actual = ZERO
        self.provider = ZERO
        self.sources: dict[str, int] = {}
        self.held = ZERO

    def add(self, call: Mapping[str, Any]) -> None:
        self.attempts += 1
        self.keys.add((call["job_id"], call["request_fingerprint"]))
        if call["status"] == Status.SUCCEEDED:
            self.accepted += 1
        elif call["error_category"]:
            category = call["error_category"]
            self.failures[category] = self.failures.get(category, 0) + 1
        if call["status"] == Status.UNKNOWN:
            self.unknown += 1
        if call["settled_at"] is None:
            self.open += 1
        if call["duration_ms"] is not None:
            self.latencies.append(call["duration_ms"])
        if call["input_tokens"] is None:
            self.unreported += 1
        for index, name in enumerate(TOKEN_COLUMNS):
            self.tokens[index] += call[name] or 0
        for index, name in enumerate(("input_bound", "output_bound")):
            self.bounds[index] += call[name] or 0
        self.estimated += call["estimated_cost_usd"]
        source = call["cost_source"] or "unsettled"
        self.sources[source] = self.sources.get(source, 0) + 1
        if call["provider_cost_usd"] is not None:
            self.provider += call["provider_cost_usd"]
        if call["actual_cost_usd"] is None:
            # What the ledger holds for it is the reservation (ruling M6):
            # the estimate with its margin.
            self.held += reserved_amount(call["estimated_cost_usd"])
        else:
            self.actual += call["actual_cost_usd"]

    def as_json(self, operation: str, model: str) -> dict[str, Any]:
        measured = self.latencies
        return {
            "operation": operation,
            "model": model,
            "logical_calls": len(self.keys),
            "paid_attempts": self.attempts,
            "accepted_outputs": self.accepted,
            "failures": dict(sorted(self.failures.items())),
            "unknown_outcomes": self.unknown,
            "in_flight": self.open,
            "latency_ms": {
                "measured": len(measured),
                "median": statistics.median(measured) if measured else None,
                "slowest": max(measured) if measured else None,
            },
            "tokens": {
                "input": self.tokens[0],
                "output": self.tokens[1],
                "reasoning": self.tokens[2],
                "unreported_attempts": self.unreported,
                # The bounds the calls were estimated and reserved with (one
                # token per byte and the framing, the asked output on top):
                # the estimate's own arithmetic, never what the provider
                # counted.
                "input_bound": self.bounds[0],
                "output_bound": self.bounds[1],
            },
            # Two figures of cost, never one (ruling F): the computed one,
            # from the reported usage at the prices of the snapshot, and the
            # cost the provider itself stated. ``sources`` is where each
            # settled actual comes from.
            "cost_usd": {
                "estimated": text(self.estimated),
                "actual": text(self.actual),
                "provider": text(self.provider),
                "sources": dict(sorted(self.sources.items())),
                "held_unknown": text(self.held),
            },
        }


_FIELDS = (
    "operation",
    "model",
    "job_id",
    "request_fingerprint",
    "status",
    "error_category",
    "reserved_at",
    "settled_at",
    "estimated_cost_usd",
    "actual_cost_usd",
    "provider_cost_usd",
    "cost_source",
    "duration_ms",
    "input_bound",
    "output_bound",
    *TOKEN_COLUMNS,
)


def report() -> dict[str, Any]:
    """The telemetry: the ledger's totals (the authority), what each cap still
    allows, and per operation and model what the calls did. Aggregates and
    identifiers only. One definition per figure (ruling L9): a group counts
    the rows that were RESERVED -- a call refused by the budget cost nothing
    and counts nowhere; a logical call is one key (the job, the operation and
    the fingerprint), whatever re-runs made rows of it; the tokens of a group
    are what the provider reported, and its bounds what the calls were
    estimated with. The ledger's totals are the authority; the numbers of a
    group come from ``ModelCall`` rows, so they are lower than the ledger's
    once a deleted trip took its rows: the ledger is what was paid."""
    row = current()
    try:
        caps = read_caps()
    except config.ConfigError:
        caps = None
    groups: dict[tuple[str, str], _Tally] = {}
    for call in ModelCall.objects.order_by("operation", "model").values(*_FIELDS):
        if call["reserved_at"] is None:
            continue  # refused before it ran: it cost nothing and counts nowhere
        groups.setdefault((call["operation"], call["model"]), _Tally()).add(call)
    return {
        "ledger": {
            "spent_usd": text(row.spent_usd),
            "reserved_usd": text(row.reserved_usd),
            "unknown_usd": text(row.unknown_usd),
            "charged_usd": text(row.spent_usd + row.unknown_usd),
            "logical_calls": row.logical_calls,
            "paid_attempts": row.paid_attempts,
            "accepted_outputs": row.accepted_outputs,
            **{name: getattr(row, name) for name in TOKEN_COLUMNS},
            "frozen": row.frozen,
            "frozen_reason": row.frozen_reason or None,
            "frozen_model_call_id": (
                None if row.frozen_model_call_id is None else str(row.frozen_model_call_id)
            ),
            "frozen_at": None if row.frozen_at is None else row.frozen_at.isoformat(),
            "stages": row.stages,
        },
        "caps": None
        if caps is None
        else [
            {
                "name": stand.name,
                "limit": text(stand.limit) if stand.unit == "usd" else stand.limit,
                "used": text(stand.used) if stand.unit == "usd" else stand.used,
                "remaining": text(_remaining(stand)) if stand.unit == "usd" else _remaining(stand),
            }
            for stand in _stands(row, caps)
        ],
        "by_operation_and_model": [
            tally.as_json(operation, model) for (operation, model), tally in sorted(groups.items())
        ],
        # (ruling L7) What a person decided, in the order it happened: the
        # words of the decision are the person's own.
        "decisions": [
            {
                "id": str(decision.id),
                "command": decision.command,
                "model_call_id": (
                    None if decision.model_call_id is None else str(decision.model_call_id)
                ),
                "amount_usd": text(decision.amount_usd),
                "reason": decision.reason,
                "actor": decision.actor,
                "created_at": decision.created_at.isoformat(),
            }
            for decision in BudgetDecision.objects.order_by("created_at")
        ],
    }


__all__ = [
    "AMOUNTS",
    "CALLS",
    "CENTS",
    "DEVELOPMENT",
    "ESTIMATE_MARGIN",
    "EXHAUSTED",
    "FROZEN",
    "PROJECT",
    "STAGE",
    "STAGES",
    "TOKENS",
    "TOKEN_COLUMNS",
    "ZERO",
    "BudgetGuard",
    "Caps",
    "accepted",
    "current",
    "held",
    "held_for_no_row",
    "money",
    "read_caps",
    "reason_text",
    "release",
    "report",
    "reserved_amount",
    "resolve",
    "stage",
    "text",
    "unended",
    "unfreeze",
    "who",
]
