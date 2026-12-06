"""Atomic reservation and settlement; no external I/O and no auto-enablement."""

from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal, InvalidOperation
from re import fullmatch

from django.conf import settings
from django.db import transaction
from django.db.models import Sum

from travelbook.gateway.models import BudgetAccount, BudgetAttempt, BudgetProject, BudgetState

STAGES = {
    "PR-07": Decimal("0.25"),
    "PR-22": Decimal("0.50"),
    "PR-32": Decimal("1.50"),
    "PR-33": Decimal("2.00"),
    "documented_fix_reserve": Decimal("0.75"),
}
MONEY_PRECISION = Decimal("0.000000000001")
STAGE_MODALITIES = {"PR-07": {"vision", "text"}, "PR-22": {"art"}}
CONCURRENCY_SETTINGS = {
    "vision": "MAX_VISION_CONCURRENCY",
    "text": "MAX_TEXT_CONCURRENCY",
    "art": "MAX_ART_CONCURRENCY",
}
ZERO = Decimal("0")


class BudgetDenied(Exception):
    """Safe error code, not a provider payload."""


def money(value):
    if isinstance(value, bool) or not isinstance(value, Decimal | str | int):
        raise BudgetDenied("invalid_amount")
    try:
        amount = Decimal(value)
        if not amount.is_finite() or not ZERO <= amount < Decimal("10000000"):
            raise BudgetDenied("invalid_amount")
        return amount.quantize(MONEY_PRECISION, rounding=ROUND_CEILING)
    except InvalidOperation:
        raise BudgetDenied("invalid_amount") from None


def token_count(value):
    if type(value) is not int or not 0 <= value <= 10**12:
        raise BudgetDenied("invalid_token_bound")
    return value


@dataclass(frozen=True, slots=True)
class Quote:
    """A bounded charge from an explicitly verified and versioned price policy."""

    modality: str
    reserved_usd: Decimal
    token_bound: int
    snapshot_hash: str
    model: str
    source: str
    verified: bool


def quote_text(
    *,
    modality,
    max_input,
    max_output,
    input_per_million,
    output_per_million,
    snapshot_hash,
    model,
    source,
    verified,
):
    if modality not in {"vision", "text"}:
        raise BudgetDenied("invalid_modality")
    max_input, max_output = token_count(max_input), token_count(max_output)
    if not max_input or not max_output:
        raise BudgetDenied("invalid_token_bound")
    total = max_input * money(input_per_million) + max_output * money(output_per_million)
    return Quote(
        modality,
        money(total / Decimal("1000000")),
        max_input + max_output,
        snapshot_hash,
        model,
        source,
        verified,
    )


def _account(*, authorize):
    account = BudgetAccount.objects.select_for_update().filter(pk=1).first()
    if account is None:
        raise BudgetDenied("missing_account")
    if authorize and (not account.enabled or not account.reconciled or account.frozen):
        raise BudgetDenied("budget_paused")
    return account


def _external(account):
    if not isinstance(account.external_by_stage, dict) or set(account.external_by_stage) != set(
        STAGES
    ):
        raise BudgetDenied("unreconciled_external_spend")
    return {stage: money(amount) for stage, amount in account.external_by_stage.items()}


def _sums(rows):
    totals = rows.aggregate(usd=Sum("charged_usd"), tokens=Sum("charged_tokens"))
    return totals["usd"] or ZERO, totals["tokens"] or 0


def _quote(quote):
    if (
        not isinstance(quote, Quote)
        or quote.verified is not True
        or quote.modality not in {"vision", "text", "art"}
        or not isinstance(quote.snapshot_hash, str)
        or not fullmatch(r"[a-f0-9]{64}", quote.snapshot_hash)
        or not isinstance(quote.model, str)
        or not fullmatch(r"[A-Za-z0-9:@._-]{1,160}", quote.model)
        or not isinstance(quote.source, str)
        or not quote.source.startswith("https://runware.ai/")
        or len(quote.source) > 250
    ):
        raise BudgetDenied("unverified_price")
    amount = money(quote.reserved_usd)
    tokens = token_count(quote.token_bound)
    if not amount or (quote.modality != "art" and not tokens):
        raise BudgetDenied("unbounded_price")
    return amount, tokens


@transaction.atomic(durable=True)
def reserve(project_id, stage, logical_key, quote):
    """All scopes share one row lock, including graphic and text attempts."""
    if (
        stage not in STAGES
        or not isinstance(logical_key, str)
        or not fullmatch(r"[a-f0-9]{64}", logical_key)
    ):
        raise BudgetDenied("invalid_scope")
    amount, tokens = _quote(quote)
    if stage in STAGE_MODALITIES and quote.modality not in STAGE_MODALITIES[stage]:
        raise BudgetDenied("wrong_stage_modality")
    account = _account(authorize=True)
    external = _external(account)
    project = BudgetProject.objects.filter(pk=project_id).first()
    if project is None:
        raise BudgetDenied("missing_project_cap")
    rows = BudgetAttempt.objects.all()
    prior = rows.filter(project=project, logical_key=logical_key).order_by("-number").first()
    if prior and (
        prior.number >= 2
        or prior.state not in {BudgetState.ACTUAL, BudgetState.RELEASED}
        or (prior.state == BudgetState.ACTUAL and not prior.repair_allowed)
        or prior.stage != stage
        or prior.modality != quote.modality
        or prior.snapshot["hash"] != quote.snapshot_hash
        or prior.snapshot["model"] != quote.model
    ):
        raise BudgetDenied("retry_not_authorized")
    global_usd, _ = _sums(rows)
    stage_usd, _ = _sums(rows.filter(stage=stage))
    project_rows = rows.filter(project=project)
    project_usd, project_tokens = _sums(project_rows)
    if (
        global_usd + sum(external.values(), ZERO) + amount > account.cap_usd
        or stage_usd + external[stage] + amount > STAGES[stage]
        or project_usd + amount > project.cap_usd
        or project_tokens + tokens > project.token_cap
        or project_rows.exclude(state=BudgetState.RELEASED).count() >= project.call_cap
    ):
        raise BudgetDenied("budget_paused")
    return BudgetAttempt.objects.create(
        project=project,
        stage=stage,
        logical_key=logical_key,
        number=1 if prior is None else prior.number + 1,
        modality=quote.modality,
        snapshot={"hash": quote.snapshot_hash, "model": quote.model, "source": quote.source},
        state=BudgetState.RESERVED,
        reserved_usd=amount,
        charged_usd=amount,
        token_bound=tokens,
        charged_tokens=tokens,
    )


def _locked(attempt_id):
    attempt = BudgetAttempt.objects.select_for_update().filter(pk=attempt_id).first()
    if attempt is None:
        raise BudgetDenied("missing_attempt")
    return attempt


@transaction.atomic(durable=True)
def begin_dispatch(attempt_id, *, check=None):
    """A second delivery never grants a second transmission of this attempt."""
    account = _account(authorize=True)
    external = _external(account)
    attempt = _locked(attempt_id)
    if attempt.state != BudgetState.RESERVED:
        raise BudgetDenied("already_dispatched")
    rows = BudgetAttempt.objects.all()
    project_rows = rows.filter(project_id=attempt.project_id)
    global_usd, _ = _sums(rows)
    stage_usd, _ = _sums(rows.filter(stage=attempt.stage))
    project_usd, project_tokens = _sums(project_rows)
    project = attempt.project
    if (
        global_usd + sum(external.values(), ZERO) > account.cap_usd
        or stage_usd + external[attempt.stage] > STAGES[attempt.stage]
        or project_usd > project.cap_usd
        or project_tokens > project.token_cap
        or project_rows.exclude(state=BudgetState.RELEASED).count() > project.call_cap
    ):
        raise BudgetDenied("budget_paused")
    concurrency = getattr(settings, CONCURRENCY_SETTINGS[attempt.modality], 0)
    if type(concurrency) is not int or concurrency < 1:
        raise BudgetDenied("budget_paused")
    if rows.filter(modality=attempt.modality, state=BudgetState.DISPATCHED).count() >= concurrency:
        raise BudgetDenied("concurrency_paused")
    if check is not None:
        check()
    attempt.state = BudgetState.DISPATCHED
    attempt.save(update_fields=["state", "updated_at"])


@transaction.atomic(durable=True)
def release_undispatched(attempt_id):
    _account(authorize=False)
    attempt = _locked(attempt_id)
    if attempt.state == BudgetState.RELEASED:
        return
    if attempt.state != BudgetState.RESERVED:
        raise BudgetDenied("unknown_outcome")
    attempt.state = BudgetState.RELEASED
    attempt.charged_usd = ZERO
    attempt.charged_tokens = 0
    attempt.save(update_fields=["state", "charged_usd", "charged_tokens", "updated_at"])


@transaction.atomic(durable=True)
def mark_unknown(attempt_id):
    _account(authorize=False)
    attempt = _locked(attempt_id)
    if attempt.state == BudgetState.UNKNOWN:
        return
    if attempt.state != BudgetState.DISPATCHED:
        raise BudgetDenied("invalid_transition")
    attempt.state = BudgetState.UNKNOWN
    attempt.save(update_fields=["state", "updated_at"])


@transaction.atomic(durable=True)
def settle_estimate(attempt_id, estimate):
    account = _account(authorize=False)
    attempt = _locked(attempt_id)
    estimate = money(estimate)
    if attempt.state == BudgetState.ESTIMATED and attempt.estimated_usd == estimate:
        return
    if attempt.state not in {BudgetState.DISPATCHED, BudgetState.UNKNOWN}:
        raise BudgetDenied("invalid_transition")
    attempt.estimated_usd = estimate
    attempt.charged_usd = max(estimate, attempt.reserved_usd)
    attempt.state = BudgetState.ESTIMATED
    if estimate > attempt.reserved_usd:
        account.frozen = True
        account.save(update_fields=["frozen"])
    attempt.save()


@transaction.atomic(durable=True)
def settle_actual(attempt_id, *, actual, tokens=None, allow_repair=False):
    account = _account(authorize=False)
    attempt = _locked(attempt_id)
    actual = money(actual)
    tokens = token_count(tokens) if tokens is not None else None
    repair = allow_repair is True and tokens is not None
    if attempt.state == BudgetState.ACTUAL:
        if (
            attempt.actual_usd == actual
            and attempt.actual_tokens == tokens
            and attempt.repair_allowed == repair
        ):
            return
        raise BudgetDenied("settlement_conflict")
    if attempt.state not in {
        BudgetState.DISPATCHED,
        BudgetState.UNKNOWN,
        BudgetState.ESTIMATED,
    }:
        raise BudgetDenied("invalid_transition")
    attempt.state = BudgetState.ACTUAL
    attempt.actual_usd = actual
    attempt.actual_tokens = tokens
    attempt.charged_usd = actual
    attempt.charged_tokens = attempt.token_bound if tokens is None else tokens
    attempt.repair_allowed = repair
    if actual > attempt.reserved_usd or attempt.charged_tokens > attempt.token_bound:
        account.frozen = True
        account.save(update_fields=["frozen"])
    attempt.save()


@transaction.atomic(durable=True)
def freeze():
    account = _account(authorize=False)
    account.frozen = True
    account.save(update_fields=["frozen"])
