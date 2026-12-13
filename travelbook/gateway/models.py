"""The model call: the record of one attempt to the provider (spec/02).

One row is one attempt of one logical call -- the first, or the single repair.
It says what was asked of which model, under which versions, what that was
estimated to cost before the provider was asked, what the provider reported
in tokens, what that cost, how long it took and, when no answer was accepted,
a category that is safe to show.

The row holds no key, no prompt text, no answer and no image: the request
stands behind its fingerprint (``gateway.completer``), and ``error_category``
is one of a fixed list -- never the provider's message.

A row is written once as ``prepared`` and is settled once, field by field
(``ModelCall.objects.filter(...).update(...)``), so that a reader of the
ledger never sees a half-settled row. A row leaves only with its job, and a
job leaves with its trip. A row without a job is kept.

``actual_cost_usd`` is null while the cost is not known: the provider
reported no usage, or the fate of the call is unknown (a timeout, a lost
connection, a 5xx other than a 503: it may have been billed). Such a row
keeps its estimate as what the budget counts (PR-07). A 503 is different:
the provider refused before the request ran, so the attempt ends ``failed``
owing nothing, and it may be asked again within the attempts of the call.

The budget of PR-07 keeps its totals on ONE row, ``BudgetLedger``: the money
spent, held and of unknown fate, and the counts. The totals are written there
as they happen and are never recomputed from ``ModelCall`` rows -- a deleted
trip takes its calls with it, and that frees nothing. ``BudgetDecision`` is
what a person wrote when reconciling: a command, a moment, a figure, a reason.

This module imports nothing of ``jobs`` or ``trips``: the job is reached
through ``ModelCall.job``, by a relation string.
"""

from __future__ import annotations

import uuid

from django.db import models
from django.db.models import BooleanField, F, Func

from travelbook.core import db


class Status(models.TextChoices):
    """Where an attempt is. ``prepared``: written before the provider was
    asked. ``succeeded``: its answer was accepted. ``failed``: it ended
    without one, and is known not to have run to an unknown end (the request
    was refused, the output was invalid, no fixture answered). ``unknown``:
    the fate of the call is unknown -- it may have been billed."""

    PREPARED = "prepared", "Prepared"
    SUCCEEDED = "succeeded", "Succeeded"
    FAILED = "failed", "Failed"
    UNKNOWN = "unknown", "Unknown"


class ErrorCategory(models.TextChoices):
    """Why an attempt gave no accepted answer. One fixed, safe category: the
    text of the provider, its headers and its body never reach a row.

    ``rate_limited`` 429; ``overloaded`` 503, the provider's explicit refusal
    before the request ran -- nothing was billed and the call may be asked
    again within its attempts; ``server_error`` every other 5xx; ``timeout``
    and ``connection``: no answer came back; ``refused`` 401 and 403 (the key
    or the permission); ``bad_request`` 400 (the provider refused the request
    itself); ``protocol``: an answer that is not what the API documents;
    ``no_fixture``: the offline adapter had no recorded answer;
    ``invalid_output``: not one JSON object, not the schema, not what the
    layer's validator accepts, a cut-off output or a tool call; ``budget``:
    the guard refused to reserve; ``internal``: a fault of the gateway."""

    RATE_LIMITED = "rate_limited", "Rate limited"
    OVERLOADED = "overloaded", "Overloaded"
    SERVER_ERROR = "server_error", "Server error"
    TIMEOUT = "timeout", "Timeout"
    CONNECTION = "connection", "Connection"
    REFUSED = "refused", "Refused"
    BAD_REQUEST = "bad_request", "Bad request"
    PROTOCOL = "protocol", "Protocol"
    NO_FIXTURE = "no_fixture", "No fixture"
    INVALID_OUTPUT = "invalid_output", "Invalid output"
    BUDGET = "budget", "Budget"
    INTERNAL = "internal", "Internal"


# The categories after which the fate of the call is unknown: the request may
# have reached the provider and may have been billed. Nothing is retried on
# its own after one of these -- the job fails once and a person decides.
UNKNOWN_FATE = frozenset(
    {
        ErrorCategory.TIMEOUT,
        ErrorCategory.CONNECTION,
        ErrorCategory.SERVER_ERROR,
        ErrorCategory.PROTOCOL,
    }
)

# The same bound as the job's operation name (``jobs.registry``): a call is
# made for an operation.
OPERATION_MAX_LENGTH = 32
VERSION_MAX_LENGTH = 64
# A stage of development is a label: letters, digits and ``_ . -``, at most
# this long. Never a sentence, a name or anything else.
STAGE_MAX_LENGTH = 32
STAGE_PATTERN = r"^[A-Za-z0-9_.-]{1,32}$"


class ModelCall(models.Model):
    """One attempt to the provider, for one operation (the module docstring)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # The job the call was made for: a record leaves only with its job, and so
    # with its trip. Null for a call that belongs to no job; such a row is kept.
    job = models.ForeignKey(
        "jobs.Job", null=True, blank=True, on_delete=models.CASCADE, related_name="model_calls"
    )
    operation = models.CharField(max_length=OPERATION_MAX_LENGTH)
    # 1 for the first attempt of a logical call; the repair is 2.
    attempt = models.PositiveIntegerField()
    # The exact AIR id the call was made to. Never an alias and never "auto".
    model = models.CharField(max_length=128)

    # The SHA-256 of the canonical request without the key: one value for one
    # logical call, the same on the repair. It stands for the request, which
    # is not stored.
    request_fingerprint = models.CharField(max_length=64)
    # L5 plan acceptance binds the canonical validated answer, not its text.
    # Older calls have no digest and cannot supply this provenance.
    response_digest = models.CharField(max_length=64, blank=True, default="")
    # RS2: digest of trip, uploaded photo reference and original SHA-256.
    # Unlike a logical call fingerprint this does not vary with configuration.
    photo_identity = models.CharField(max_length=64, blank=True, default="")
    # The invalid first attempt owns the logical call until its repair is
    # admitted, abandoned or expires. Settlement transfers the slot atomically.
    repair_until = models.DateTimeField(null=True, blank=True)
    # The version of the prompt is the hash of its text; the configuration is
    # versioned by its snapshot.
    prompt_version = models.CharField(max_length=VERSION_MAX_LENGTH)
    config_version = models.CharField(max_length=VERSION_MAX_LENGTH)

    status = models.CharField(max_length=9, choices=Status.choices, default=Status.PREPARED)
    # What the provider reported; null when it reported nothing.
    input_tokens = models.PositiveIntegerField(null=True, blank=True)
    # The completion usage as reported: reasoning tokens are counted in it.
    output_tokens = models.PositiveIntegerField(null=True, blank=True)
    # The reasoning tokens the provider reported inside the completion usage.
    reasoning_tokens = models.PositiveIntegerField(null=True, blank=True)

    # The bound the estimate was made with (ruling G): the input in tokens --
    # one per UTF-8 byte of the text, the framing of every message and the
    # planning value of a picture -- and the output the request asks for.
    # Nothing the provider reported; PR-07's cap on tokens counts it.
    input_bound = models.PositiveIntegerField(null=True, blank=True)
    output_bound = models.PositiveIntegerField(null=True, blank=True)

    # The dated prices the estimate was made with, and their source: the
    # candidate values of the snapshot, never a measured price.
    price_snapshot = models.JSONField(default=dict)
    # The upper bound reserved before the provider was asked. It stays as it
    # was written: the estimate is kept apart from the actual cost.
    estimated_cost_usd = models.DecimalField(max_digits=20, decimal_places=8)
    # From the usage the provider reported and the price snapshot, or the cost
    # the provider returned; 0 when nothing was run (the request was refused
    # before it ran, or no provider was asked); null while it is not known.
    actual_cost_usd = models.DecimalField(max_digits=20, decimal_places=8, null=True, blank=True)
    # What the provider itself said the attempt cost, when it said one. It is
    # kept beside the computed figure, never in its place: the budget settles
    # at the usage at the prices of the snapshot, and the provider's figure is
    # reported beside it.
    provider_cost_usd = models.DecimalField(max_digits=20, decimal_places=8, null=True, blank=True)
    # Where ``actual_cost_usd`` comes from, of a fixed vocabulary: ``usage``
    # (the provider reported the tokens, priced at the snapshot), ``provider``
    # (a cost the provider returned, with no usage to compute from) and
    # ``unknown`` (nothing was reported). Empty while the row is prepared and
    # for the structural zero of an attempt that never ran.
    cost_source = models.CharField(max_length=8, blank=True, default="")

    duration_ms = models.PositiveIntegerField(null=True, blank=True)
    # The id the provider gave the completion; of a fixture, its label.
    provider_request_id = models.CharField(max_length=128, blank=True, default="")
    # Null (empty) for a prepared attempt and for a succeeded one.
    error_category = models.CharField(max_length=32, blank=True, default="")

    # The stage of development the call was made under (PR-07): a label of the
    # owner's ledger, or empty. Written when the budget reserved.
    stage = models.CharField(max_length=STAGE_MAX_LENGTH, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    # When the provider was asked: null when it never was.
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    # When the budget reserved for the attempt and when it settled it (PR-07):
    # an attempt is reserved once and settled once. Null when it never was.
    reserved_at = models.DateTimeField(null=True, blank=True)
    settled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(input_tokens__isnull=True) | models.Q(input_tokens__gte=0),
                name="gateway_call_input_tokens",
            ),
            models.CheckConstraint(
                condition=models.Q(output_tokens__isnull=True) | models.Q(output_tokens__gte=0),
                name="gateway_call_output_tokens",
            ),
            models.CheckConstraint(
                condition=models.Q(reasoning_tokens__isnull=True)
                | models.Q(reasoning_tokens__gte=0),
                name="gateway_call_reasoning_tokens",
            ),
            models.CheckConstraint(
                condition=models.Q(estimated_cost_usd__gte=0)
                & (models.Q(actual_cost_usd__isnull=True) | models.Q(actual_cost_usd__gte=0))
                & (models.Q(provider_cost_usd__isnull=True) | models.Q(provider_cost_usd__gte=0)),
                name="gateway_call_cost",
            ),
            # Where an actual cost comes from, of a fixed vocabulary.
            models.CheckConstraint(
                condition=models.Q(cost_source__in=("", "usage", "provider", "unknown")),
                name="gateway_call_cost_source",
            ),
            # An attempt is counted from one.
            models.CheckConstraint(condition=models.Q(attempt__gte=1), name="gateway_call_attempt"),
            # An ended attempt that gave no accepted answer keeps a category;
            # a prepared attempt and a succeeded one keep none.
            models.CheckConstraint(
                condition=models.Q(
                    status__in=(Status.PREPARED, Status.SUCCEEDED), error_category=""
                )
                | ~models.Q(status__in=(Status.PREPARED, Status.SUCCEEDED))
                & models.Q(error_category__gt=""),
                name="gateway_call_error",
            ),
            # A call of unknown fate has no actual cost: its estimate is what
            # the budget keeps. A prepared one has neither.
            models.CheckConstraint(
                condition=models.Q(actual_cost_usd__isnull=True)
                | ~models.Q(status__in=(Status.PREPARED, Status.UNKNOWN)),
                name="gateway_call_actual_cost",
            ),
            models.CheckConstraint(
                condition=models.Q(request_fingerprint__regex=r"^[0-9a-f]{64}$"),
                name="gateway_call_fingerprint",
            ),
            models.CheckConstraint(
                condition=models.Q(response_digest="")
                | models.Q(status=Status.SUCCEEDED, response_digest__regex=r"^[0-9a-f]{64}$"),
                name="gateway_response_digest",
            ),
            models.CheckConstraint(
                condition=models.Q(photo_identity="")
                | models.Q(
                    operation="l1", job__isnull=False, photo_identity__regex=r"^[0-9a-f]{64}$"
                ),
                name="gateway_photo_identity",
            ),
            models.CheckConstraint(
                condition=models.Q(repair_until__isnull=True)
                | (
                    ~models.Q(photo_identity="")
                    & models.Q(
                        status=Status.FAILED,
                        error_category=ErrorCategory.INVALID_OUTPUT,
                        started_at__isnull=False,
                        finished_at__isnull=False,
                        repair_until__gte=models.F("finished_at"),
                    )
                ),
                name="gateway_photo_repair_shape",
            ),
            models.UniqueConstraint(
                fields=["photo_identity"],
                condition=(models.Q(status=Status.PREPARED) | models.Q(repair_until__isnull=False))
                & ~models.Q(photo_identity=""),
                name="gateway_photo_one_prepared",
            ),
            models.CheckConstraint(
                condition=models.Q(model__gt="") & models.Q(operation__gt=""),
                name="gateway_call_named",
            ),
            models.CheckConstraint(
                condition=db.json_is("price_snapshot", "object"), name="gateway_call_prices"
            ),
            # A stage is a label of the owner's ledger or nothing: never text.
            models.CheckConstraint(
                condition=models.Q(stage="") | models.Q(stage__regex=STAGE_PATTERN),
                name="gateway_call_stage",
            ),
            # One prepared row per logical call of one job (PR-06's own fourth
            # review, its L1, taken in PR-07's migration): a second worker that
            # writes its own while another stands is refused by the database,
            # and the gateway reads that as ``attempt_underway``. The rows of a
            # call that belongs to no job stand outside this index: they are
            # settled before the next is written, and the gate and the probe
            # make one call at a time.
            models.UniqueConstraint(
                fields=["job", "operation", "request_fingerprint"],
                condition=models.Q(status=Status.PREPARED),
                name="gateway_call_one_prepared",
            ),
        ]
        indexes = [
            # What each operation cost, over time.
            models.Index(fields=["operation", "created_at"], name="gateway_call_operation"),
        ]

    def __str__(self) -> str:
        return f"{self.operation} call {self.id} ({self.status})"

    def save(self, *args, **kwargs):
        """A row that exists is changed field by field, never as a whole: the
        settlement must not write a state read a moment ago over a newer one.
        The gateway settles with one statement (``update_fields``)."""
        if not self._state.adding and not kwargs.get("update_fields"):
            raise RuntimeError(
                "A model call that exists is changed field by field (update_fields)."
            )
        super().save(*args, **kwargs)


# --- The budget ledger (PR-07) -------------------------------------------------------------


# Money and counts of a call: the precision of the ledger.
MONEY_DIGITS = 20

# What ``BudgetLedger.stages`` may hold, as a constraint: an object whose
# labels are stage labels, and for each an object whose names are the three
# amounts and whose values are their plain text of eight places. A number, a
# sentence, anything else makes the row impossible to write. A check
# constraint takes no subquery, so this asks the JSON path. ``%s`` takes the
# column.
STAGE_TOTALS_SHAPE = "\n".join(
    (
        r"""jsonb_typeof(%s) IN ('object')""",
        r"""AND NOT jsonb_path_exists(%s, '$.keyvalue() ? (! (@.key """
        r"""like_regex "^[A-Za-z0-9_.-]{1,32}$"))')""",
        r"""AND NOT jsonb_path_exists(%s, '$.* ? (@.type() != "object")')""",
        r"""AND NOT jsonb_path_exists(%s, '$.*.keyvalue() ? (@.key != "spent_usd" """
        r"""&& @.key != "reserved_usd" && @.key != "unknown_usd")')""",
        r"""AND NOT jsonb_path_exists(%s, '$.*.* ? (@.type() != "string" """
        r"""|| ! (@ like_regex "^[0-9]+\\.[0-9]{8}$"))')""",
    )
)


def _stage_totals_are_amounts(field: str) -> Func:
    """The constraint of ``STAGE_TOTALS_SHAPE`` on a JSON column."""
    return Func(
        F(field),
        function="check",
        template=STAGE_TOTALS_SHAPE.replace("%s", "%(expressions)s"),
        output_field=BooleanField(),
    )


def _money() -> models.DecimalField:
    return models.DecimalField(max_digits=MONEY_DIGITS, decimal_places=8, default=0)


class FreezeReason(models.TextChoices):
    """Why spending is frozen. One fixed word: the row names the call."""

    ACTUAL_ABOVE_RESERVATION = "actual_above_reservation", "Actual above reservation"


class BudgetLedger(models.Model):
    """The ledger of every paid call of the deployment: ONE row, never reset.

    The totals are written as they happen, under the lock of the row, and are
    never recomputed from ``ModelCall`` rows: a deleted trip takes its calls
    with it, and that frees nothing. ``spent_usd`` is the actual cost of the
    calls that were settled at a known cost; ``reserved_usd`` what the calls
    in flight hold; ``unknown_usd`` what is held for calls whose fate or cost
    is unknown -- their estimate stays charged until a person ends them.

    Calls and tokens are counted apart: logical calls (a repair is a second
    paid attempt of the same logical call), paid attempts (reservations made)
    and accepted outputs; and the tokens the provider reported. Nothing here
    is estimated.

    ``stages`` holds the same three amounts for each stage of development a
    call was made under (the caps of ``DEV_STAGE_BUDGETS_PATH``): the
    constraint lets it hold nothing else. No code moves money between stages
    or resets one.

    ``frozen``: a call cost more than was reserved for it, so no new paid
    attempt is made until a person has looked (``budget_unfreeze``).

    The row holds numbers, a moment, the id of a call and one fixed word:
    no key, no prompt, no answer, no image, no name of a trip.
    """

    # The one row. Only 1 can be written.
    singleton = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)

    spent_usd = _money()
    reserved_usd = _money()
    unknown_usd = _money()

    logical_calls = models.PositiveBigIntegerField(default=0)
    paid_attempts = models.PositiveBigIntegerField(default=0)
    accepted_outputs = models.PositiveBigIntegerField(default=0)
    input_tokens = models.PositiveBigIntegerField(default=0)
    output_tokens = models.PositiveBigIntegerField(default=0)
    reasoning_tokens = models.PositiveBigIntegerField(default=0)

    stages = models.JSONField(default=dict)

    frozen = models.BooleanField(default=False)
    frozen_reason = models.CharField(
        max_length=32, choices=FreezeReason.choices, blank=True, default=""
    )
    # The call that cost more than reserved: its id, not a relation -- the
    # call's row may be gone with its trip, and the freeze stays.
    frozen_model_call_id = models.UUIDField(null=True, blank=True)
    frozen_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(singleton=1), name="gateway_ledger_one_row"),
            models.CheckConstraint(
                condition=models.Q(spent_usd__gte=0)
                & models.Q(reserved_usd__gte=0)
                & models.Q(unknown_usd__gte=0),
                name="gateway_ledger_money",
            ),
            models.CheckConstraint(
                condition=models.Q(frozen=False, frozen_reason="")
                | models.Q(frozen=True, frozen_reason__gt=""),
                name="gateway_ledger_frozen",
            ),
            models.CheckConstraint(
                condition=_stage_totals_are_amounts("stages"), name="gateway_ledger_stages"
            ),
        ]

    def __str__(self) -> str:
        return f"budget ledger (spent {self.spent_usd}, reserved {self.reserved_usd})"

    def save(self, *args, **kwargs):
        """The row is made once and then changed field by field: the settlement
        never writes a state read a moment ago over a newer one."""
        if not self._state.adding and not kwargs.get("update_fields"):
            raise RuntimeError(
                "The ledger row that exists is changed field by field (update_fields)."
            )
        super().save(*args, **kwargs)


# What a person may write as a reason, at most.
REASON_MAX_LENGTH = 200


class CallPlace(models.Model):
    """One row per kind of paid call (``vision``, ``text``, ``art``): the
    store of the limiter (PR-07, ruling M3), so that the places hold across
    processes. ``taken`` is how many places are held; ``limit`` the bound the
    last taker configured; ``expires_at`` the expiry of the newest hold -- the
    transport timeout counted from its take. When the expiry has passed no
    hold of the row can still be running (every one was taken earlier and is
    past its own timeout), so the row is free again: a worker that died gives
    its place back with time.

    A place is taken by ONE conditional UPDATE and given back in the caller's
    ``finally`` (``gateway.limiter``); nothing here holds money or identity:
    counts, a bound and a moment."""

    KINDS = (("vision", "Vision"), ("text", "Text"), ("art", "Art"))

    kind = models.CharField(max_length=8, primary_key=True, choices=KINDS)
    taken = models.PositiveIntegerField(default=0)
    limit = models.PositiveIntegerField(default=0)
    expires_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(limit__gte=0) & models.Q(taken__gte=0),
                name="gateway_place_counts",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.kind}: {self.taken} of {self.limit} in flight"


class Decision(models.TextChoices):
    """What a person did with the ledger, by a command of PR-07."""

    RESOLVED_AT_FIGURE = "resolved_at_figure", "Resolved at the provider's figure"
    RESOLVED_UNCHARGED = "resolved_uncharged", "Resolved as unchanged"
    UNFROZEN = "unfrozen", "Lifted a freeze"
    # The standing result of a call is accepted: the key is set free, and
    # asking the call again pays for it (ruling c). No money moves.
    ACCEPTED = "accepted", "Accepted the standing result"


class BudgetDecision(models.Model):
    """One act of a person on the ledger: never written by a call.

    ``command`` is what was run, ``model_call_id`` the call it was about,
    ``amount_usd`` the figure given, ``actor`` who ran it (the account of the
    operating system), ``reason`` the words the person wrote. Nothing here is
    silent: the three commands of the reconciliation write a row each, and no
    other code does.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    command = models.CharField(max_length=32, choices=Decision.choices)
    model_call_id = models.UUIDField(null=True, blank=True)
    amount_usd = models.DecimalField(
        max_digits=MONEY_DIGITS, decimal_places=8, null=True, blank=True
    )
    reason = models.CharField(max_length=REASON_MAX_LENGTH, blank=True, default="")
    actor = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount_usd__isnull=True) | models.Q(amount_usd__gte=0),
                name="gateway_decision_amount",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.command} ({self.created_at:%Y-%m-%d %H:%M} UTC)"


__all__ = [
    "MONEY_DIGITS",
    "OPERATION_MAX_LENGTH",
    "REASON_MAX_LENGTH",
    "STAGE_MAX_LENGTH",
    "STAGE_PATTERN",
    "UNKNOWN_FATE",
    "VERSION_MAX_LENGTH",
    "BudgetDecision",
    "BudgetLedger",
    "CallPlace",
    "Decision",
    "ErrorCategory",
    "FreezeReason",
    "ModelCall",
    "Status",
]
