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

This module imports nothing of ``jobs`` or ``trips``: the job is reached
through ``ModelCall.job``, by a relation string.
"""

from __future__ import annotations

import uuid

from django.db import models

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

    created_at = models.DateTimeField(auto_now_add=True)
    # When the provider was asked: null when it never was.
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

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
                condition=models.Q(model__gt="") & models.Q(operation__gt=""),
                name="gateway_call_named",
            ),
            models.CheckConstraint(
                condition=db.json_is("price_snapshot", "object"), name="gateway_call_prices"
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


__all__ = [
    "OPERATION_MAX_LENGTH",
    "UNKNOWN_FATE",
    "VERSION_MAX_LENGTH",
    "ErrorCategory",
    "ModelCall",
    "Status",
]
