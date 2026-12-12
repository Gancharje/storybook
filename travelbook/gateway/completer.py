"""The completer: one logical call, from the configuration to the answer.

This is the completer ``gateway.runtime.default_completer()`` hands out
(``gateway.interface.Completer``). A layer hands over a prompt, the name of
its contract and its own validator, and gets back an answer that satisfies
all three -- or an ``ApiError``. In order:

1. The model is read from the configuration for the operation of the prompt,
   and nothing is written or asked while the call cannot be made: an
   operation that makes no text call, a model the snapshot does not list, one
   with no token prices, one that reads no image where an image is sent.
2. A ``ModelCall`` row is written as ``prepared``: the fingerprint of the
   request, the versions, the model, the price snapshot and a conservative
   estimate of the call (an upper bound of its tokens, at the prices of the
   snapshot). The attempts of one logical call -- named by its job, its
   operation and its fingerprint -- are counted across the re-runs of the
   job, not only inside one call; only rows that were sent count, and a row
   refused before the request ran (a rate limit, a 503, the budget, no
   fixture) is a record, not an attempt. When two sent rows exist the call
   is refused (``attempts_exhausted``) before anything is written or asked:
   asking the job again does not reset the count -- the way to ask again is
   a new revision of the input. A row of the key that still stands
   ``prepared`` always blocks, and nothing is asked while it stands:
   inside the timeout of the transport the refusal is retryable and names
   what is left of it (``attempt_underway``); past it, the row was sent and
   never answered -- it is settled ``unknown`` and the new call is refused
   (``outcome_unknown``), not retryable. A row that was never started is not
   of unknown fate: nothing left, nothing can be billed -- past the timeout
   it is settled ``failed`` at the known cost of 0, the guard told as for any
   end, and the call goes on; the listing (``budget_reconcile``) offers it as
   unchanged.
3. The guard reserves the budget (``guard.reserve``, PR-07): the one place
   that can refuse before anything is asked.
4. One attempt of the transport, with no database lock held, inside a place
   of the limiter (PR-07): how many paid calls of a kind may be in flight at
   once, across processes. A call that cannot get a place at once is refused
   ``busy`` -- a retryable 429 with a wait -- and has written and reserved
   nothing. The place is held until the attempt is settled, and released
   when it ends, a failure included. The answer is
   checked: a complete finish, one JSON object, the contract, the layer's
   validator. When it is refused and an attempt is left, ONE repair is made:
   the same request with the problems added. No third call, and no repair
   after a timeout, a lost connection, a 5xx or an unreadable answer: the
   fate of that call is unknown -- it may have been billed -- and nothing is
   retried on its own. A 503 is different: the provider refused before the
   request ran, so nothing is billed; the call ends with an error that says
   it may be asked again, after the wait the provider named, within the
   attempts of the same logical call.
5. Every row is settled with what the provider reported; then the guard is
   told (``guard.settle``). The settlement is written once: the statement
   holds to the row it saw, so of two ends of one row the first writes and
   only it tells the guard. A settle never hangs: any exception of the
   attempt -- ``BaseException`` included -- ends the row (``unknown`` when
   what the attempt did is not known) and tells the guard before the caller
   sees a non-retryable ``outcome_unknown`` in its place, and a fault of
   the guard's own bookkeeping is logged where the settlement stands. Every
   figure the gateway writes -- an estimate, a usage count, a cost -- is
   bounded: a finite decimal of at most 12 integer digits, and an absurd
   figure is a fault of the gateway, never a settlement. A validator of the
   layer that raises instead of returning problems ends the row ``failed``
   for what the answer cost and is raised as a non-retryable
   ``validator_fault``: asking the job again would raise the same fault.
6. The answer of the accepted attempt goes back to the layer.

An estimate is an upper bound and never an actual (ruling G): one token per
UTF-8 byte of the text, the framing of every message on top, and the
planning value of the handoff for a picture -- 2,270 tokens, kept until the
live gate measures the real one. The bounds are written on the row
(``input_bound``, ``output_bound``), where PR-07's cap on tokens counts
them. Actual usage is only what the provider reported; an actual cost comes
from that usage and the price snapshot, or from a cost the provider
returned. Where nothing was reported the actual stays unknown (null) and
the estimate is what the budget keeps. Two figures of cost are kept, never
one (ruling F): the cost computed from the reported usage at the prices of
the snapshot -- what the budget settles at -- and the cost the provider
itself stated, ``provider_cost_usd`` beside it.

The log gets categories, attempts and -- for a fault of the gateway -- the
frames of the traceback. It never gets a prompt, an answer, an image, a
header, the body of the provider or the key: what the SDK raised is cut off
at the transport and is never chained to an error a caller sees.
"""

from __future__ import annotations

import logging
import math
import re
import traceback
from collections.abc import Callable, Mapping, Sequence
from contextlib import nullcontext
from datetime import timedelta
from decimal import ROUND_CEILING, Decimal, InvalidOperation
from typing import Any

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from travelbook.contracts import loader
from travelbook.contracts.checks import envelope_problems
from travelbook.contracts.parsing import NotAnObject, parse_output
from travelbook.contracts.problems import Problem, refusal
from travelbook.core.errors import THROTTLED, UNPROCESSABLE, ApiError, conflict
from travelbook.core.refs import Ref
from travelbook.gateway import budget, config, runtime
from travelbook.gateway.interface import (
    Answer,
    Completer,
    Guard,
    Prompt,
    Validator,
    asked_response_format,
    response_format,
)
from travelbook.gateway.models import (
    UNKNOWN_FATE,
    ErrorCategory,
    ModelCall,
    Status,
)
from travelbook.gateway.transport import (
    BAD_REQUEST,
    CONNECTION,
    NO_FIXTURE,
    NOT_RUN,
    OVERLOADED,
    PROTOCOL,
    RATE_LIMITED,
    REFUSED,
    SERVER_ERROR,
    TEXT_TIMEOUT_SECONDS,
    TIMEOUT,
    VISION_TIMEOUT_SECONDS,
    FixtureTransport,
    Request,
    Response,
    Transport,
    TransportError,
    Usage,
    fingerprint,
    messages,
)
from travelbook.jobs import clock, registry
from travelbook.jobs import services as jobs

logger = logging.getLogger(__name__)

# --- The estimate --------------------------------------------------------------------------

# What a picture is estimated at: the planning value of the handoff for a
# photo call, 2,270 input tokens *including the prompt* (spec/07), taken here
# for the picture alone. It is not a provider constant and not a measured
# count: PR-07 measures the real one. Until then an estimate that is too low
# shows in the actual, which is recorded as the provider reported it.
PHOTO_TOKENS = 2_270
# What the framing of a message costs at most (the chat template of the
# provider): a constant of the gateway, on top of the text.
MESSAGE_TOKENS = 16

# The repair: one, with the problems written for the model.
MAX_REPAIR_PROBLEMS = 20
REPAIR_HEAD = (
    "Your previous output was refused. Return exactly one JSON object that satisfies the "
    "schema, with the problems below corrected. Do not add explanations."
)

# Eight places: the precision of the cost of a call.
CENTS = Decimal("0.00000001")
# The widest figure the gateway keeps: a finite decimal of at most 12 integer
# digits -- the width of a cost column. Anything wider, or not finite, is a
# fault of the gateway, never a settlement.
FIGURE_DIGITS = 12


class _AbsurdFigure(ValueError):
    """A figure the provider reported that no column of the gateway keeps."""


def _figure(value: Decimal | None, what: str) -> Decimal | None:
    """A figure the gateway may write: a finite decimal, rounded up to
    eight places first -- rounding may be what pushes a figure past the
    width the column keeps -- and then bounded at 12 integer digits. None
    stays None; anything wider, or not finite, is a fault of the gateway,
    never a settlement."""
    if value is None:
        return None
    if not value.is_finite():
        raise _AbsurdFigure(f"the {what} reported is not a figure the gateway keeps")
    try:
        rounded = value.quantize(CENTS, rounding=ROUND_CEILING)
    except InvalidOperation:
        raise _AbsurdFigure(f"the {what} reported is not a figure the gateway keeps") from None
    if rounded.adjusted() + 1 > FIGURE_DIGITS:
        raise _AbsurdFigure(f"the {what} reported is not a figure the gateway keeps")
    return rounded


def _count(value: int | None, what: str) -> int | None:
    """A token count the gateway may write: a whole number that is not
    negative (the transport already reads only those) and not wider than the
    columns. None stays None."""
    if value is None:
        return None
    if value >= 10**FIGURE_DIGITS:
        raise _AbsurdFigure(f"the {what} reported is not a count the gateway keeps")
    return value


def reported(
    response: Response, price: config.Prices
) -> tuple[Usage, Decimal | None, Decimal | None, str]:
    """The figures an answer settles at: the bounded usage, the actual cost
    and where it comes from, and the cost the provider itself returned --
    kept beside the computed one, never in its place (ruling F). The figure
    from the usage at the prices of the snapshot is what the budget settles
    at. A zero the provider returned, with no usage to compute from, is not a
    known cost until the snapshot says the model was verified live; an
    absurd figure raises ``_AbsurdFigure``, and nothing of it is written."""
    usage = Usage(
        input_tokens=_count(response.usage.input_tokens, "input tokens"),
        output_tokens=_count(response.usage.output_tokens, "output tokens"),
        reasoning_tokens=_count(response.usage.reasoning_tokens, "reasoning tokens"),
    )
    stated = _figure(response.cost_usd, "cost the provider returned")
    if usage.input_tokens is not None and usage.output_tokens is not None:
        try:
            computed = price.cost(
                input_tokens=usage.input_tokens, output_tokens=usage.output_tokens
            )
        except InvalidOperation:
            raise _AbsurdFigure(
                "the usage reported prices out beyond what the gateway keeps"
            ) from None
        return usage, _figure(computed, "cost"), stated, "usage"
    if stated is not None and (stated > 0 or price.verified_live):
        return usage, stated, stated, "provider"
    return usage, None, stated, "unknown"


# The statuses of the errors that speak for the provider (``core.errors``
# names none for these): a gateway of the application.
BAD_GATEWAY = 502
SERVICE_UNAVAILABLE = 503
GATEWAY_TIMEOUT = 504

# The most paid attempts one logical call may ever have: the call and the
# one repair. The cap holds across the re-runs of the job, not only inside
# one call.
PAID_ATTEMPTS = 2

# What the caller sees when every attempt of a logical call is used: asking
# again would be a third paid attempt. A person decides, not the worker.
ATTEMPTS_EXHAUSTED = "attempts_exhausted"
ATTEMPTS_EXHAUSTED_MESSAGE = (
    "Every attempt of this call is used (the call and its one repair). Asking the "
    "job again does not give the call a new attempt: a retry does not reset the "
    "count. To ask the call again, make a new revision of the input -- that is "
    "another logical call."
)

# What the caller sees when a validator of the layer raises instead of
# returning problems: the answer is refused, and asking the job again would
# raise the same fault, so the error is not retryable.
VALIDATOR_FAULT = "validator_fault"
VALIDATOR_FAULT_MESSAGE = (
    "The validator of the layer raised instead of returning problems; the answer is refused."
)

# What the caller sees when a row of the key stands prepared with a
# ``started_at`` inside the timeout of the transport: another worker may
# still answer it, so nothing is asked, the refusal names what is left of
# the timeout, and it is retryable -- the re-run that comes after the wait
# finds the row settled, or past the timeout.
ATTEMPT_UNDERWAY = "attempt_underway"
ATTEMPT_UNDERWAY_MESSAGE = (
    "Another attempt of this call is still with its worker. Nothing was asked; "
    "the call is asked again after the wait it names."
)

# What the caller sees when the logical call was made and accepted already
# (ruling c): the standing answer is what the job keeps, and paying again
# would buy it twice. A person decides -- ``budget_accept`` sets the key
# free -- so the refusal is not retryable, and its code is one the job
# runner pauses on.
RESULT_ACCEPTED = "result_accepted"
RESULT_ACCEPTED_MESSAGE = (
    "This call was made and its answer was accepted already: nothing is paid again. "
    "To ask it once more, a person frees the key with budget_accept."
)


def text_tokens(text: str) -> int:
    """An upper bound of the tokens of a text (ruling G): one per UTF-8 byte
    -- a byte is never fewer than a token, whatever the alphabet, so the
    bound holds for Cyrillic, for Greek and for a text with emoji -- and the
    framing of the message on top."""
    return len(text.encode("utf-8")) + MESSAGE_TOKENS


def estimate(prompt: Prompt, *, repair: str = "") -> tuple[int, int]:
    """``(input, output)``: the tokens a call is estimated at, as an upper
    bound. The input is the serialized prompt (system and user, and the note
    of a repair) and every picture; the output is the bound the request asks
    for. The completer gives the output bound."""
    used = text_tokens(prompt.system) + text_tokens(prompt.user)
    if repair:
        used += text_tokens(repair)
    used += PHOTO_TOKENS * len(prompt.images)
    return used, config.output_bound(prompt.operation)


def logical_key(
    prompt: Prompt,
    *,
    schema: str,
    model: str,
    bound: int,
    response_format: Mapping[str, Any] | None = None,
) -> str:
    """The fingerprint that names one logical call: the same value on the row
    of every attempt of it, whatever re-run of the job made the attempt. The
    format the answer is asked for is part of what the call is."""
    extra = {
        "schema": schema,
        "max_output_tokens": bound,
        "prompt_version": prompt.prompt_version,
        "selector": prompt.selector,
        "response_format": response_format,
    }
    if prompt.text_budget is not None:
        # Admission ceilings are not request parameters. A stricter local
        # context or repair allowance cannot buy a new attempt of this call.
        # The effective configuration and schema still identify the input.
        extra["config_version"] = prompt.text_budget.config_version
        extra["schema_digest"] = loader.digest(schema)
    return fingerprint(
        prompt.operation,
        model,
        prompt.system,
        prompt.user,
        prompt.images,
        extra=extra,
    )


def repair_note(problems: Sequence[Problem]) -> str:
    """The note of the repair: the problems, concisely, as the validators
    wrote them for the model that has to repair its output. Each DISTINCT
    problem is written once, in the order the validators found them: the
    same refusal reported once per place it holds -- five identical
    ``missing_field`` lines went to the repair of the live gate of
    2026-12-10 -- reads as five problems, and is one."""
    distinct = list(dict.fromkeys(problems))
    lines = [REPAIR_HEAD]
    lines.extend(f"- {problem.path}: {problem.code}: {problem.message}" for problem in distinct)
    if len(distinct) > MAX_REPAIR_PROBLEMS:
        lines = lines[: MAX_REPAIR_PROBLEMS + 1]
        lines.append(f"- ... and {len(distinct) - MAX_REPAIR_PROBLEMS} more problems")
    return "\n".join(lines)


def attempts_allowed() -> int:
    """How many calls one logical completion may make: at most two, the call
    and one repair, whatever ``MAX_LLM_ATTEMPTS`` says; never fewer than one."""
    try:
        wanted = int(getattr(settings, "MAX_LLM_ATTEMPTS", 2))
    except (TypeError, ValueError):
        wanted = 2
    return max(1, min(2, wanted))


# --- The parameter of the probe (PR-07) ----------------------------------------------------

# The response format one logical call is asked with, for the block, is the
# gateway's own frame (``gateway.interface.response_format`` -- the probe of
# PR-07 uses it to find out whether a model honours JSON mode, and the L1
# handler asks every call of its role inside it, the live probe of 2026-12-09
# having shown the provider answers bare JSON only under it). No layer names
# a format unframed -- the snapshot documents none for a model -- and the
# answer of a framed call is judged by the same local validation as any
# other. The format is part of what the logical call is: it feeds the
# fingerprint. It is read here, once a call.


def ended(category: str) -> tuple[str, Decimal | None]:
    """``(status, actual cost)`` of an attempt that gave no answer for
    ``category``. Refused before it ran (a rate limit, a 503, a refusal of
    the credentials or of the request, no fixture): ``failed`` and nothing
    owed. Of unknown fate (a timeout, a lost connection, a 5xx, an answer
    that is not what the API documents): ``unknown`` and no actual cost --
    its estimate is what the budget keeps."""
    if category in UNKNOWN_FATE:
        return Status.UNKNOWN, None
    return Status.FAILED, Decimal(0) if category in NOT_RUN else None


def actual_cost(response: Response, price: config.Prices) -> Decimal | None:
    """The actual cost of an attempt, from what the provider reported: the
    usage at the prices of the snapshot, or else a cost the provider returned
    that is a known cost (a positive one, or a zero of a live-verified
    snapshot). None when neither came back: no number is guessed. A figure
    the gateway cannot keep raises ``_AbsurdFigure``: a fault, never a
    settlement."""
    _usage, cost, _stated, _source = reported(response, price)
    return cost


def _amount(value: Decimal) -> str:
    """A cost as plain text, to eight places: what a ledger reads back."""
    return format(value.quantize(CENTS), "f")


def outcome_of(call: ModelCall) -> dict[str, Any]:
    """What the guard is told about an attempt that has ended.

    ``attempt`` is the number of the attempt within the run that made it:
    rows of different runs of the job may carry the same number, and the
    identity of a row is its ``id``, not its number. ``cost_known`` is the
    fact the budget needs: true when ``actual_cost_usd`` is final (the
    usage was reported, or nothing was run); false when the cost may still
    be charged -- then ``estimated_cost_usd`` is what stays held."""
    return {
        "status": call.status,
        "error_category": call.error_category or None,
        "attempt": call.attempt,
        "job_id": None if call.job_id is None else str(call.job_id),
        "operation": call.operation,
        "model": call.model,
        "request_fingerprint": call.request_fingerprint,
        "estimated_cost_usd": _amount(call.estimated_cost_usd),
        "actual_cost_usd": None if call.actual_cost_usd is None else _amount(call.actual_cost_usd),
        "provider_cost_usd": (
            None if call.provider_cost_usd is None else _amount(call.provider_cost_usd)
        ),
        "cost_source": call.cost_source or None,
        "cost_known": call.actual_cost_usd is not None,
        "duration_ms": call.duration_ms,
        "provider_request_id": call.provider_request_id,
    }


# --- What the caller sees ------------------------------------------------------------------

RATE_LIMITED_MESSAGE = "The model provider is busy; the request did not run. Try again later."
OVERLOADED_MESSAGE = (
    "The model provider is overloaded; the request did not run and nothing was billed. "
    "It may be asked again after the wait it names."
)
UNAVAILABLE_MESSAGE = (
    "The model provider failed on its side; whether the call was billed is unknown. "
    "Nothing is retried on its own."
)
UNKNOWN_MESSAGE = (
    "The model provider did not answer; whether the call was billed is unknown. "
    "Nothing is retried on its own."
)
REFUSED_MESSAGE = (
    "The model provider refused the credentials. Check the provider key (RUNWARE_API_KEY) "
    "and what it permits."
)
BAD_REQUEST_MESSAGE = (
    "The model provider refused the request. Check the model, the output bound and the size "
    "of the request."
)
NOT_UNDERSTOOD_MESSAGE = (
    "The model provider answered in a form the gateway cannot read; whether the call was "
    "billed is unknown. Nothing is retried on its own."
)
NO_FIXTURE_MESSAGE = "The offline adapter has no recorded answer for this request."

# Category -> (code, message, status, retryable) of what the caller sees. A
# lost connection, a timeout, a 5xx and a fault share one fate: the call may
# have been billed, so asking again is a decision, not a default. A 503 is
# the one provider failure that ran nothing: it may be asked again.
SEEING = {
    RATE_LIMITED: ("rate_limited", RATE_LIMITED_MESSAGE, THROTTLED, True),
    OVERLOADED: ("provider_overloaded", OVERLOADED_MESSAGE, SERVICE_UNAVAILABLE, True),
    SERVER_ERROR: ("provider_unavailable", UNAVAILABLE_MESSAGE, BAD_GATEWAY, False),
    CONNECTION: ("outcome_unknown", UNKNOWN_MESSAGE, GATEWAY_TIMEOUT, False),
    TIMEOUT: ("outcome_unknown", UNKNOWN_MESSAGE, GATEWAY_TIMEOUT, False),
    ErrorCategory.INTERNAL: ("outcome_unknown", UNKNOWN_MESSAGE, GATEWAY_TIMEOUT, False),
    REFUSED: ("provider_refused", REFUSED_MESSAGE, BAD_GATEWAY, False),
    BAD_REQUEST: ("provider_refused", BAD_REQUEST_MESSAGE, BAD_GATEWAY, False),
    PROTOCOL: ("provider_unavailable", NOT_UNDERSTOOD_MESSAGE, BAD_GATEWAY, False),
    NO_FIXTURE: ("no_fixture", NO_FIXTURE_MESSAGE, SERVICE_UNAVAILABLE, False),
}


def api_error(
    category: str, call: ModelCall, *, retry_after: float | None = None, job_id: str | None = None
) -> ApiError:
    """The ``ApiError`` a caller sees for a category of an attempt that gave
    no answer: a stable code, a message that says what to check and shows
    nothing secret, and whether asking again may help. The id of the model
    call is in the details, so that the row can be found; nothing else of it
    is."""
    code, message, status, retryable = SEEING[category]
    details: dict[str, Any] = {
        "category": category,
        "attempt": call.attempt,
        "model_call_id": str(call.id),
    }
    if category in (RATE_LIMITED, OVERLOADED):
        # Whole seconds, never rounded down; None when the provider gave none.
        details["retry_after"] = None if retry_after is None else math.ceil(retry_after)
        if retry_after is not None:
            # What the job runner waits: the provider's delay and a jitter of
            # at most a third of it, so that what was refused together does
            # not ask again all at one moment. The draw comes from the jobs
            # clock: the system's source, so that workers that start together
            # do not draw one sequence.
            details["retry_after_seconds"] = retry_after + clock.uniform(0, retry_after / 3)
    return ApiError(code, message, status, details, retryable=retryable, job_id=job_id)


# --- Judging an answer ---------------------------------------------------------------------

TOOL_CALL_MESSAGE = (
    "The answer asked for a tool; no tool exists. Reply with the JSON object as text."
)
TRUNCATED_MESSAGE = (
    "The output was cut off before it ended. Return the complete object, and make it "
    "shorter -- fewer objects and observations -- if it must be, to fit."
)
EMPTY_MESSAGE = "The output is empty. Return the JSON object."
_A_WORD = re.compile(r"[a-z_]{1,32}")
# The version of a prompt is the digest of its text.
_A_DIGEST = re.compile(r"[0-9a-f]{64}")


def judge(response: Response, schema: str) -> tuple[dict[str, Any] | None, list[Problem]]:
    """``(data, problems)`` of an answer. Accepted only when the finish reason
    says the answer is complete, the content is one JSON object, and the
    whole contract accepts it -- its schema and the envelope rules of
    ``contracts.checks``. The first stage that refuses names the problems.
    The validator of the layer is not run here: the completer runs it apart,
    on an output the contract accepted (it assumes that shape), so that a
    fault of the validator alone is a ``validator_fault``."""
    if response.tool_calls:
        return None, [Problem("$", "tool_call", TOOL_CALL_MESSAGE)]
    if response.finish_reason != "stop":
        reason = response.finish_reason or ""
        if reason == "length":
            problem = Problem("$", "truncated", TRUNCATED_MESSAGE)
        else:
            word = reason if _A_WORD.fullmatch(reason) else "unknown"
            problem = Problem(
                "$",
                "not_completed",
                f"The output was stopped before it ended ({word}). Return the complete object.",
            )
        return None, [problem]
    content = response.content or ""
    if not content.strip():
        return None, [Problem("$", "empty", EMPTY_MESSAGE)]
    try:
        data = parse_output(content)
    except NotAnObject as error:
        return None, list(error.problems)
    # The whole contract, before the answer is accepted (ruling E): the
    # schema, and what the schema cannot say -- a local ID used once, a
    # reference written correctly, the rules of the layer. An output that
    # fails here gets the one repair, instead of being recorded as succeeded
    # and refused by the layer afterwards.
    found = envelope_problems(schema, data)
    if found:
        return None, found
    return data, []


# --- The completer -------------------------------------------------------------------------


class _Completer:
    """``make_completer`` makes one. It holds the transport, the guard and the
    limiter and nothing else: no state between calls."""

    def __init__(self, *, transport: Transport, guard: Guard | None, limiter: Any = None):
        self.transport = transport
        self.guard = guard
        self.limiter = limiter

    def _held(self, prompt: Prompt, job_id: str | None):
        """A place among the calls in flight for this attempt (PR-07): of the
        vision kind when the prompt carries a picture, else of the text kind,
        held until the timeout of the transport -- a worker that died gives
        its place back at it. Without a limiter -- a scripted test, the
        offline adapter -- nothing is held."""
        if self.limiter is None:
            return nullcontext()
        images = bool(prompt.images)
        return self.limiter.place(
            "vision" if images else "text",
            seconds=self._attempt_timeout(images),
            job_id=job_id,
        )

    def __call__(
        self,
        prompt: Prompt,
        *,
        trip: Any,
        job: Any = None,
        schema: str,
        validate: Validator | None = None,
        still_held: Callable[[Any], None] | None = None,
    ) -> Answer:
        """The module docstring, in order. ``trip`` is the caller's scope: the
        gateway keeps nothing of it. A record leaves with its job, and a job
        with its trip. ``still_held``, when the caller hands one in, is run
        before every attempt of the call -- the repair included -- with the
        job as its argument: it raises when the job is no longer held or its
        revision is no longer in force, and the gateway then writes nothing
        and asks nothing (the handlers of PR-08 and PR-09 pass the runner's
        read)."""
        operation = prompt.operation
        # 1. The configuration, before anything is written or asked.
        if operation not in config.TEXT_OPERATIONS:
            raise config.ConfigError(f"the operation {operation!r} makes no text call")
        loader.schema(schema)  # an unknown contract never costs a call
        model, capability, price = config.check_call(operation)
        if prompt.images and not capability.accepts_images:
            raise config.ConfigError(
                f"{config.MODEL_SETTINGS[operation]} names {model!r}, which reads no image; "
                f"the operation {operation} sends one"
            )
        if operation == "l1" and len(prompt.images) > 1:
            # One photo a call (spec/07): the request is the description of
            # one accepted picture.
            raise config.ConfigError(
                f"the operation {operation} reads one photo a call; the prompt carries "
                f"{len(prompt.images)}"
            )
        version = prompt.prompt_version
        if not isinstance(version, str) or _A_DIGEST.fullmatch(version) is None:
            raise ValueError(
                "prompt_version is the version of the prompt text: the 64 hex characters "
                "of its digest"
            )
        # The pictures are encoded here, before any row: what cannot travel is
        # refused now, and nothing was reserved or asked.
        built = messages(prompt.system, prompt.user, prompt.images)
        bound = config.output_bound(operation)
        # The format the calls of this block are asked with, read once: it is
        # part of what the logical call is, so it feeds both the fingerprint
        # and the request (PR-07).
        asked_format = asked_response_format()
        runtime.verify_text_request(prompt, response_format=asked_format)
        digest = logical_key(
            prompt, schema=schema, model=model, bound=bound, response_format=asked_format
        )
        job_pk = None if job is None else job.id
        job_id = None if job_pk is None else str(job_pk)
        if job is not None and trip is not None and job.trip_id != trip.pk:
            # A row leaves with its job, and a job with its trip: a job of
            # another trip is a mistake of the caller, refused before any
            # row is written and before anything is asked.
            raise ValueError(
                "the job belongs to another trip than the one given: nothing is written "
                "and no call is made"
            )
        if job is None and getattr(self.transport, "PAID", False):
            # A transport that can pay is never asked without a job: a paid
            # attempt without the record of its logical call could not be
            # counted, settled, or ended by a person.
            raise ValueError(
                "a call that can pay belongs to a job; none was given: nothing is "
                "written and no call is made"
            )
        snapshots = price.snapshot(model)
        # The configuration a row was estimated under is the digest of the
        # bytes of the snapshot file: a changed file is a different
        # configuration, even on the same date (ruling H). The date itself
        # stays in ``price_snapshot``.
        config_version = config.version()
        problems: list[Problem] = []
        note = ""
        call: ModelCall | None = None
        limit = attempts_allowed()
        repair_owner = None
        try:
            for offset in range(limit):
                # Take the limiter's place first. Its short row lock may wait;
                # only afterwards is the acquisition checked for payment.
                with self._held(prompt, job_id):
                    if offset > 0:
                        # 4. The one repair: the same request with the problems added.
                        note = repair_note(problems)
                        if prompt.text_budget is not None:
                            runtime.verify_text_request(prompt, response_format=asked_format)
                            runtime.check_text_request(
                                prompt, response_format=asked_format, repair=note
                            )
                        built = messages(prompt.system, prompt.user, prompt.images, repair=note)
                    input_tokens, output_tokens = estimate(prompt, repair=note)
                    call, room = self._admit(
                        job=job,
                        job_id=job_id,
                        operation=operation,
                        digest=digest,
                        images=bool(prompt.images),
                        offset=offset,
                        selector=prompt.selector,
                        repair_of=repair_owner if offset else None,
                        still_held=still_held,
                        fields={
                            "job_id": job_pk,
                            "operation": operation,
                            "model": model,
                            "request_fingerprint": digest,
                            "prompt_version": version,
                            "config_version": config_version,
                            "input_bound": input_tokens,
                            "output_bound": output_tokens,
                            "price_snapshot": snapshots,
                            "estimated_cost_usd": _figure(
                                price.cost(input_tokens=input_tokens, output_tokens=output_tokens),
                                "estimated cost",
                            ),
                        },
                    )
                    request = Request(
                        model=model,
                        messages=tuple(built),
                        max_output_tokens=bound,
                        # Nothing the snapshot documents for the model; a caller
                        # names a format to find out about it -- the probe of
                        # PR-07, and L1's logical call since PR-08's live probe.
                        response_format=asked_format,
                        operation=operation,
                        fingerprint=digest,
                        selector=prompt.selector,
                    )
                    repair_allowed = bool(call.photo_identity and room > 1 and offset + 1 < limit)
                    if repair_allowed:
                        repair_owner = call.pk
                    answer, problems = self._attempt(
                        request,
                        call,
                        price,
                        schema,
                        validate,
                        job_id,
                        repair_allowed=repair_allowed,
                    )
                    # 6. The answer of the accepted attempt.
                    if answer is not None:
                        return answer
                    if room == 1:
                        break
            # The output stayed invalid: what the caller sees is the contract.
            assert call is not None  # the loop ran at least once
            error = refusal(problems)
            error.details["model_call_id"] = str(call.id)
            error.job_id = job_id
            raise error
        finally:
            # Ordinary exits relinquish the slot. A dead worker leaves a
            # bounded durable repair lease, never an unbounded process lock.
            if repair_owner is not None:
                try:
                    ModelCall.objects.filter(pk=repair_owner).update(repair_until=None)
                except Exception:
                    logger.warning("gateway: repair slot cleanup failed; expiry still applies")

    def _refuse_accepted(self, operation, digest, job, job_id):
        if job is None:
            return
        accepted_call = budget.accepted(operation, digest, job_id=job_id)
        if accepted_call is not None:
            raise ApiError(
                RESULT_ACCEPTED,
                RESULT_ACCEPTED_MESSAGE,
                THROTTLED,
                {"model_call_id": str(accepted_call.id)},
                retryable=False,
                job_id=job_id,
            )

    def _admit(
        self,
        *,
        job,
        job_id,
        operation,
        digest,
        images,
        offset,
        selector,
        repair_of,
        still_held,
        fields,
    ):
        """One short transaction, after the limiter's place and before transport.

        All admissions of a job serialize on its trip and job rows. A previous
        transport may still settle while we hold these locks: check acceptance
        again after counting, including on a counting refusal. If the count saw
        a prepared row it cannot admit; if it saw a completed row, the second
        accepted read sees its success. An operator's budget_accept decision
        remains the only way to free a successful reserved result.
        """
        failure = None
        photo_scope = None
        with transaction.atomic():
            if job is not None:
                row = jobs.lock_admission(job)
                if operation == "l1" and row.operation == "l1":
                    photo_scope = registry.admission_scope(row)
                    if photo_scope is None and "asset_ref" in row.payload:
                        raise conflict("The photo is no longer ready for analysis.")
                    if photo_scope is not None:
                        if str(Ref.parse(selector)) != photo_scope[0]:
                            raise conflict("The prompt does not name the admitted photo.")
                        fields["photo_identity"] = runtime.photo_identity(row.trip_id, *photo_scope)
            if still_held is not None:
                # The L5 callback takes the snapshot and acquisition fences.
                # Its nested atomic blocks retain those locks until this
                # transaction ends, rather than dropping them before reserve.
                still_held(job)
            try:
                self._refuse_accepted(operation, digest, job, job_id)
                if isinstance(self.guard, budget.BudgetGuard):
                    # Counting can settle an expired prepared row. Take the
                    # ledger before touching such rows, in the same order as
                    # reserve/settle and the operator's budget commands.
                    budget._locked()
                if photo_scope is not None:
                    self._refuse_photo_unknown(job, photo_scope, job_id)
                try:
                    first, room = self._counted(
                        operation, digest, job, job_id, images, photo_scope=photo_scope
                    )
                except ApiError:
                    self._refuse_accepted(operation, digest, job, job_id)
                    if photo_scope is not None:
                        runtime.require_photo_admission(job.trip_id, *photo_scope, job_id=job_id)
                    raise
                self._refuse_accepted(operation, digest, job, job_id)
                if photo_scope is not None:
                    # A different logical attempt can settle without the
                    # trip lock. Re-read its terminal verdict after counting.
                    runtime.require_photo_admission(job.trip_id, *photo_scope, job_id=job_id)
                    self._refuse_photo_unknown(job, photo_scope, job_id)
                    self._transfer_repair_slot(job, photo_scope, repair_of, digest, job_id)
                if job is None:
                    first += offset
                    room -= offset
                call = self._reserve_row(fields, first, job_id, images)
            except Exception as error:
                # Commit the existing audit/expired-attempt settlements on a
                # refusal. No transport is possible on this exit.
                failure = error
            else:
                if photo_scope is not None:
                    # Hold the trip/job locks until the new reservation
                    # commits. Recheck after reserve, rolling it back on
                    # any refusal or identity change, before transport.
                    row = jobs.lock_admission(job)
                    if registry.admission_scope(row) != photo_scope:
                        raise conflict("The original photo changed before admission.")
                    self._refuse_photo_unknown(job, photo_scope, job_id)
                if (
                    photo_scope is not None or operation in ("l5_plan", "l5_write", "l5_review")
                ) and still_held is not None:
                    # Reservation may itself wait for the ledger lock. A
                    # lease can expire even while its row is locked. Abort
                    # outside the refusal handler to roll back the new row
                    # AND the reservation if the final fence no longer holds.
                    still_held(job)
        if failure is not None:
            raise failure
        return call, room

    def _refuse_photo_unknown(self, job, scope, job_id):
        # A paid unknown attempt stays charged until the existing budget
        # resolution explicitly ends it. The operator's resolution changes
        # UNKNOWN to FAILED atomically with the decision and the ledger.
        # An offline, unreserved fixture cannot hold a paid ambiguity.
        unknown = (
            runtime._photo_calls(job.trip_id, *scope)
            .filter(status=Status.UNKNOWN, reserved_at__isnull=False)
            .order_by("created_at", "pk")
            .first()
        )
        if unknown is not None:
            raise ApiError(
                "outcome_unknown",
                UNKNOWN_MESSAGE,
                GATEWAY_TIMEOUT,
                {"model_call_id": str(unknown.pk), "category": unknown.error_category},
                retryable=False,
                job_id=job_id,
            )

    def _transfer_repair_slot(self, job, scope, repair_of, digest, job_id):
        """Under the trip/ledger fence, transfer the durable slot to a repair.

        The first attempt's settlement changes PREPARED to invalid_output
        plus repair_until in one update. The same unique index covers both.
        Only that invocation holds its predecessor ID; a late invocation
        cannot acquire a repair after expiry or another admission.
        """
        rows = runtime._photo_calls(job.trip_id, *scope).filter(repair_until__isnull=False)
        now = timezone.now()
        holder = rows.first()
        if repair_of is not None:
            if (
                holder is None
                or holder.pk != repair_of
                or holder.job_id != job.pk
                or holder.request_fingerprint != digest
                or holder.repair_until <= now
            ):
                raise conflict("The photo repair admission expired or was superseded.")
            rows.filter(pk=repair_of).update(repair_until=None)
        elif holder is not None:
            if holder.repair_until > now:
                raise ApiError(
                    ATTEMPT_UNDERWAY,
                    ATTEMPT_UNDERWAY_MESSAGE,
                    THROTTLED,
                    {
                        "attempt": holder.attempt,
                        "model_call_id": str(holder.pk),
                        "retry_after_seconds": (holder.repair_until - now).total_seconds(),
                    },
                    retryable=True,
                    job_id=job_id,
                )
            rows.filter(pk=holder.pk, repair_until__lte=now).update(repair_until=None)

    def _reserve_row(self, fields, attempt, job_id, images):
        """Create the prepared row and reserve inside the admission transaction."""
        try:
            # Isolate a uniqueness refusal from the admission transaction.
            with transaction.atomic():
                call = ModelCall.objects.create(attempt=attempt, **fields)
        except IntegrityError:
            raise ApiError(
                ATTEMPT_UNDERWAY,
                ATTEMPT_UNDERWAY_MESSAGE,
                THROTTLED,
                {
                    "attempt": attempt,
                    "retry_after_seconds": self._attempt_timeout(images),
                },
                retryable=True,
                job_id=job_id,
            ) from None
        # 3. The guard reserves inside the admission transaction.
        if self.guard is not None:
            try:
                self.guard.reserve(call)
            except ApiError as error:
                if error.code in (budget.EXHAUSTED, budget.FROZEN):
                    # Over before anything was asked: the record says so. The
                    # guard refused it and needs no settlement.
                    self._end(
                        call,
                        None,
                        Status.FAILED,
                        ErrorCategory.BUDGET,
                        Usage(),
                        Decimal(0),
                        "",
                        tell=False,
                        source="",
                    )
                    raise
                # (b) Any other refusal of the guard -- the row was
                # reserved already, or is no longer prepared: a person
                # or another worker has it. The row is not ours to
                # end; the refusal is retryable and the job runner
                # asks again after the wait it names.
                raise
            except Exception as error:
                # A fault of the guard: nothing was asked. The record says
                # so, and the fault is not hidden.
                self._end(
                    call,
                    None,
                    Status.FAILED,
                    ErrorCategory.INTERNAL,
                    Usage(),
                    Decimal(0),
                    "",
                    tell=False,
                    source="",
                )
                self._fault(call, error)
                raise
        return call

    def _attempt_timeout(self, images: bool) -> float:
        """How long the transport may take for one attempt of this call: its
        own timeout when it names one, else the documented bound."""
        if images:
            return float(getattr(self.transport, "vision_timeout", VISION_TIMEOUT_SECONDS))
        return float(getattr(self.transport, "text_timeout", TEXT_TIMEOUT_SECONDS))

    def _counted(
        self,
        operation: str,
        digest: str,
        job: Any,
        job_id: str | None,
        images: bool,
        *,
        photo_scope=None,
    ) -> tuple[int, int]:
        """``(first attempt of this call, how many it may still make)`` for the
        logical call named by the job, the operation and the fingerprint.

        A row is an attempt when it was started -- it has a ``started_at`` --
        and it is not a refusal before the request ran (`failed` of a
        ``NOT_RUN`` category). A row that was never started is never an
        attempt, in this run or in a later one. Two started rows are the
        most one logical call may ever have (the call and the one repair),
        across the re-runs of the job.

        A row of the key that still stands ``prepared`` always blocks the
        new call, and nothing is asked while it stands: the wait is counted
        from ``started_at`` when the row has one, from ``created_at`` when
        it does not. Inside the timeout of the transport the row may still
        be answered by its worker: the refusal is retryable and names what
        is left of the timeout, and the re-run after the wait finds the row
        settled -- or past the timeout. Past the timeout a row that was
        started is settled ``unknown`` (its estimate stays charged, the
        guard is told) and the new call is refused ``outcome_unknown``, not
        retryable; a row that was never started is settled ``failed`` at
        the known cost of 0, the guard told as for any end, and the call
        goes on -- it is not an attempt."""
        if job is None:
            return 1, PAID_ATTEMPTS
        previous = list(
            ModelCall.objects.filter(
                job_id=job.id, operation=operation, request_fingerprint=digest
            ).order_by("created_at", "attempt")
        )
        now = timezone.now()
        timeout = timedelta(seconds=self._attempt_timeout(images))
        blocking = [row for row in previous if row.status == Status.PREPARED]
        if photo_scope is not None:
            # One in-flight reservation per photo, even when jobs have
            # different logical keys, revisions or model configurations.
            # Expiry uses the same started/never-started settlement rules.
            by_id = {row.pk: row for row in blocking}
            for row in runtime._photo_calls(job.trip_id, *photo_scope).filter(
                status=Status.PREPARED
            ):
                by_id[row.pk] = row
            blocking = list(by_id.values())
        if blocking:
            # A prepared row of the key always blocks: the new call writes
            # nothing and asks nothing while it stands. The moment the wait
            # is counted from is the row's own: ``started_at`` when the
            # attempt was started, ``created_at`` when it never was.
            expired = [
                row for row in blocking if (row.started_at or row.created_at) + timeout < now
            ]
            underway: ModelCall | None = None
            for row in expired:
                if row.started_at is None:
                    # Never started: nothing was sent, nothing can come back.
                    # Settled failed at the known cost of 0, the guard told
                    # as for any end -- and not an attempt. The settlement
                    # holds to ``started_at IS NULL`` (PR-06): a row that
                    # started between this read and the statement is not ours
                    # to end -- it was sent, its fate is unknown, and the new
                    # call is refused underway.
                    if not self._end(
                        row,
                        None,
                        Status.FAILED,
                        ErrorCategory.INTERNAL,
                        Usage(),
                        Decimal(0),
                        "",
                        source="",
                        never_started=True,
                    ):
                        underway = row
                else:
                    # Sent and never answered: the fate of the call is not
                    # known. Settled unknown, its estimate stays charged.
                    self._end(
                        row,
                        row.started_at,
                        Status.UNKNOWN,
                        ErrorCategory.TIMEOUT,
                        Usage(),
                        None,
                        "",
                    )
            if underway is not None:
                # The wait is counted from the row's own moment, read fresh:
                # the instance in hand predates the start write that won the
                # race, and that start is what the wait counts from.
                fresh = ModelCall.objects.filter(pk=underway.pk).first()
                moment = (fresh.started_at or fresh.created_at) if fresh else now
                remaining = (moment + timeout - now).total_seconds()
                raise ApiError(
                    ATTEMPT_UNDERWAY,
                    ATTEMPT_UNDERWAY_MESSAGE,
                    THROTTLED,
                    {
                        "attempt": underway.attempt,
                        "model_call_id": str(underway.id),
                        "retry_after_seconds": max(remaining, 0.0),
                    },
                    retryable=True,
                    job_id=job_id,
                )
            started_expired = [row for row in expired if row.started_at is not None]
            if started_expired:
                # The row the caller reads of is the first one that was SENT
                # and never answered (PR-06): a never-started row was settled
                # above and is not the fate the caller asks about.
                raise api_error(TIMEOUT, started_expired[0], job_id=job_id)
            standing = [row for row in blocking if row not in expired]
            if standing:
                # Inside the timeout: the worker may still answer the row.
                latest = max((row.started_at or row.created_at) for row in standing)
                remaining = (latest + timeout - now).total_seconds()
                holder = max(standing, key=lambda row: row.started_at or row.created_at)
                raise ApiError(
                    ATTEMPT_UNDERWAY,
                    ATTEMPT_UNDERWAY_MESSAGE,
                    THROTTLED,
                    {
                        "attempt": holder.attempt,
                        "model_call_id": str(holder.id),
                        "retry_after_seconds": max(remaining, 0.0),
                    },
                    retryable=True,
                    job_id=job_id,
                )
        sent = [
            row
            for row in previous
            if row.started_at is not None
            and not (row.status == Status.FAILED and row.error_category in NOT_RUN)
        ]
        if len(sent) >= PAID_ATTEMPTS:
            # 422: the service refuses the call itself, so the runner ends the
            # job failed once and never asks it again on its own. (Not a 409:
            # the runner reads a conflict as a stale writer, which this is
            # not.) The message says what asking again takes.
            raise ApiError(
                ATTEMPTS_EXHAUSTED,
                ATTEMPTS_EXHAUSTED_MESSAGE,
                UNPROCESSABLE,
                {"attempt": len(sent), "model_call_id": str(sent[-1].id)},
                retryable=False,
                job_id=job_id,
            )
        return len(sent) + 1, PAID_ATTEMPTS - len(sent)

    def _attempt(
        self,
        request: Request,
        call: ModelCall,
        price: config.Prices,
        schema: str,
        validate: Validator | None,
        job_id: str | None,
        *,
        repair_allowed: bool = False,
    ) -> tuple[Answer | None, list[Problem]]:
        """4 and 5: one attempt, judged, settled and told to the guard. Raises
        the ``ApiError`` of a transport that gave no answer, or the
        ``validator_fault`` of a validator of the layer that raised. Any
        other fault -- ``BaseException`` included, and a settlement that
        could not be written or told -- ends the row (``unknown``, nothing
        of it guessed), tells the guard once, and is raised again as a
        non-retryable ``outcome_unknown`` (ruling I): a settle never hangs,
        and nothing is left ``prepared``."""
        try:
            return self._ask(
                request, call, price, schema, validate, job_id, repair_allowed=repair_allowed
            )
        except ApiError:
            raise  # settled where it was raised
        except BaseException as error:
            # A fault between the reservation and the settlement, of any kind
            # -- the write that starts the attempt included. The row is ended
            # where the fault left it prepared -- unknown: what the attempt
            # did is not known -- and the guard is told once. What the caller
            # sees is a non-retryable ``outcome_unknown``, chained to the
            # fault that raised it: the fault keeps its own cause.
            if ModelCall.objects.filter(pk=call.pk, status=Status.PREPARED).exists():
                self._settle_unknown(call)
            self._fault(call, error)
            raise api_error(ErrorCategory.INTERNAL, call, job_id=job_id) from error

    def _ask(
        self,
        request: Request,
        call: ModelCall,
        price: config.Prices,
        schema: str,
        validate: Validator | None,
        job_id: str | None,
        *,
        repair_allowed: bool = False,
    ) -> tuple[Answer | None, list[Problem]]:
        """One attempt, from the transport to the settlement. Every exit
        settles the row here, or leaves it to ``_attempt``'s settlement of
        last resort."""
        try:
            # The write that starts the attempt is inside the guarded block,
            # and holds to the row it saw: a row that was settled meanwhile
            # (a concurrent pass, a person) is no longer ours to ask, and no
            # request is sent.
            started = timezone.now()
            begun = ModelCall.objects.filter(pk=call.pk, status=Status.PREPARED).update(
                started_at=started
            )
            if not begun:
                raise RuntimeError("the model call was settled before the attempt began")
            call.started_at = started
            response = self.transport.complete(request)
        except TransportError as error:
            status, owed = ended(error.category)
            self._end(
                call,
                started,
                status,
                error.category,
                Usage(),
                owed,
                error.provider_request_id,
                # The zero of an attempt that never ran is structural: no
                # reported figure stands behind it.
                source="" if owed is not None else "unknown",
            )
            raise api_error(
                error.category, call, retry_after=error.retry_after, job_id=job_id
            ) from None
        except BaseException as error:
            # A fault while asking, ``BaseException`` included: whether the
            # request left is not known.
            self._fault(call, error)
            self._end(call, started, Status.UNKNOWN, ErrorCategory.INTERNAL, Usage(), None, "")
            raise api_error(ErrorCategory.INTERNAL, call, job_id=job_id) from None

        usage, actual, provider, source = Usage(), None, None, "unknown"
        try:
            # The figures are read inside the guarded block: a fault here is
            # a fault of the attempt, settled like one (ruling I).
            usage, actual, provider, source = reported(response, price)
            if response.choices != 1:
                raise TransportError(PROTOCOL)
            data, problems = judge(response, schema)
        except TransportError as error:
            status, _owed = ended(error.category)
            self._end(
                call,
                started,
                status,
                error.category,
                usage,
                actual,
                response.provider_request_id,
                duration=response.duration_ms,
                provider=provider,
                source=source,
            )
            raise api_error(error.category, call, job_id=job_id) from None
        except _AbsurdFigure as error:
            # An absurd figure is a fault of the gateway, not a settlement:
            # nothing of it is written, the row ends unknown and the guard is
            # told (rulings F and I).
            self._fault(call, error)
            self._end(
                call,
                started,
                Status.UNKNOWN,
                ErrorCategory.INTERNAL,
                Usage(),
                None,
                response.provider_request_id,
                duration=response.duration_ms,
            )
            raise api_error(ErrorCategory.INTERNAL, call, job_id=job_id) from None

        if data is not None and validate is not None:
            # The validator of the layer, apart from the gateway's own
            # checks: a fault of the validator alone is a
            # ``validator_fault`` -- the row is settled for what the answer
            # cost, and the fault is raised chained to the fault that
            # raised it, with the id of the row. The runner does not ask
            # the job again for it: asking again would raise the same
            # fault. Any other fault of this block keeps its own label.
            try:
                found = list(validate(data))
            except Exception as error:
                self._end(
                    call,
                    started,
                    Status.FAILED,
                    ErrorCategory.INTERNAL,
                    usage,
                    actual,
                    response.provider_request_id,
                    duration=response.duration_ms,
                    provider=provider,
                    source=source,
                )
                self._fault(call, error)
                raise ApiError(
                    VALIDATOR_FAULT,
                    VALIDATOR_FAULT_MESSAGE,
                    UNPROCESSABLE,
                    {"model_call_id": str(call.id)},
                    retryable=False,
                    job_id=job_id,
                ) from error
            if found:
                data, problems = None, found

        if data is None:
            self._end(
                call,
                started,
                Status.FAILED,
                ErrorCategory.INVALID_OUTPUT,
                usage,
                actual,
                response.provider_request_id,
                duration=response.duration_ms,
                provider=provider,
                source=source,
                repair_allowed=repair_allowed,
            )
            return None, problems
        self._end(
            call,
            started,
            Status.SUCCEEDED,
            "",
            usage,
            actual,
            response.provider_request_id,
            duration=response.duration_ms,
            provider=provider,
            source=source,
            response_hash=(
                runtime.response_digest(data)
                if call.photo_identity or call.operation in ("l5_plan", "l5_write", "l5_review")
                else ""
            ),
        )
        return (
            Answer(
                data,
                model_call_id=call.id,
                usage={**usage.as_json(), "images": request_images(request)},
                cost_usd=actual,
            ),
            [],
        )

    def _settle_unknown(self, call: ModelCall) -> None:
        """The settlement of last resort (ruling I): the row is still
        ``prepared``, so nothing of the attempt is known for certain. The
        same settlement as any other, through ``_end``: written once, the
        guard told once, a guard that faults logged and left."""
        self._end(call, None, Status.UNKNOWN, ErrorCategory.INTERNAL, Usage(), None, "")

    def _end(
        self,
        call: ModelCall,
        started: Any,
        status: str,
        category: str,
        usage: Usage,
        actual: Decimal | None,
        request_id: str,
        *,
        duration: int | None = None,
        tell: bool = True,
        provider: Decimal | None = None,
        source: str = "unknown",
        never_started: bool = False,
        response_hash: str = "",
        repair_allowed: bool = False,
    ) -> bool:
        """5. The settlement: one statement, then the guard -- written once.
        The statement holds to the row it saw (``status=prepared``, and with
        ``never_started`` also ``started_at IS NULL``), so of two ends of one
        row only the first writes anything and only it tells the guard: money
        moves once per attempt. It answers whether this end was the one that
        wrote. ``duration`` is how long
        the transport measured the attempt; without one it is what the
        gateway clocked. A succeeded attempt has no category; one that gave
        no answer has its status -- ``unknown`` for a call whose fate is
        unknown, which then has no actual cost and keeps its estimate as
        what the budget counts. ``provider`` is the cost the provider itself
        returned, kept beside ``actual``; ``source`` is where ``actual``
        comes from -- empty for the structural zero of an attempt that never
        ran, else one of ``usage``, ``provider``, ``unknown``."""
        finished = timezone.now()
        clocked = (
            None if started is None else max(0, int((finished - started).total_seconds() * 1000))
        )
        fields: dict[str, Any] = {
            "status": status,
            "error_category": category,
            "response_digest": response_hash,
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "reasoning_tokens": usage.reasoning_tokens,
            "actual_cost_usd": actual,
            "provider_cost_usd": provider,
            "cost_source": source,
            "duration_ms": duration if duration else clocked,
            "provider_request_id": (request_id or "")[:128],
            "finished_at": finished,
            "repair_until": (
                finished + timedelta(seconds=self._attempt_timeout(True))
                if repair_allowed
                else None
            ),
        }
        holds = {"status": Status.PREPARED}
        if never_started:
            # (PR-06) A row that was never started is settled only while it
            # never was: the start write of another worker between the read
            # and this statement is not ours to overwrite.
            holds["started_at__isnull"] = True
        settled = ModelCall.objects.filter(pk=call.pk, **holds).update(**fields)
        if not settled and not ModelCall.objects.filter(pk=call.pk).exists():
            if getattr(call, "reserved_at", None) is None:
                # Nothing was ever reserved for it: nothing is held, and no
                # guard is told what it does not hold.
                logger.warning(
                    "gateway: %s attempt %d has no row and held nothing; the second end "
                    "wrote nothing",
                    call.operation,
                    call.attempt,
                )
                return False
            # (ruling of the second review, V1) The row is gone -- its trip
            # was deleted while the attempt ran, and the cascade took it.
            # Nothing can be written; the fields stand on the instance, where
            # the guard reads its fallback (``budget._reservation``, the
            # mapping when the row left), and the guard is told: the
            # reservation is settled at the real outcome, never kept.
            logger.warning(
                "gateway: %s attempt %d has no row any more (its trip was deleted); "
                "the guard settles what it held",
                call.operation,
                call.attempt,
            )
        elif not settled:
            # Settled already, by a race that lost: nothing is written twice
            # and the guard is told nothing the second time.
            logger.warning(
                "gateway: %s attempt %d was settled already; the second end wrote nothing",
                call.operation,
                call.attempt,
            )
            return False
        for name, value in fields.items():
            setattr(call, name, value)
        if status == Status.SUCCEEDED:
            logger.info(
                "gateway: %s attempt %d succeeded (model call %s, %s ms)",
                call.operation,
                call.attempt,
                call.id,
                fields["duration_ms"],
            )
        else:
            logger.warning(
                "gateway: %s attempt %d ended %s: %s (model call %s)",
                call.operation,
                call.attempt,
                status,
                category,
                call.id,
            )
        if tell and self.guard is not None:
            try:
                self.guard.settle(call, outcome_of(call))
            except BaseException as error:
                # The guard is told once; its own bookkeeping is not the
                # attempt's. A guard that faults is logged -- the settlement
                # above stands, and what the caller sees is the settlement's
                # own verdict (the answer, or the refusal), never the fault.
                self._fault(call, error)
        return True

    def _fault(self, call: ModelCall, error: BaseException) -> None:
        """A fault of the gateway, for the log: the type and the frames of the
        traceback. Not the message: it may carry what was sent or received."""
        frames = "".join(traceback.format_tb(error.__traceback__))
        logger.error(
            "gateway: a fault while asking the provider (%s; model call %s):\n%s",
            type(error).__name__,
            call.id,
            frames,
        )


def request_images(request: Request) -> int:
    """How many pictures the request carries."""
    return sum(
        1
        for message in request.messages
        if isinstance(message.get("content"), list)
        for part in message["content"]
        if isinstance(part, Mapping) and part.get("type") == "image_url"
    )


def make_completer(
    *,
    transport: Transport | None = None,
    guard: Guard | None = None,
    limiter: Any = None,
) -> Completer:
    """The completer over ``transport``, with ``guard`` standing in front of
    every paid attempt (PR-07) and ``limiter`` (``gateway.limiter``) holding a
    place around each attempt while it is written, reserved, made and
    settled. Without a transport it is the offline adapter with no fixtures:
    every call ends ``no_fixture``. The live transport is never taken by
    default -- ``gateway.runtime.default_completer`` is where a mode chooses
    it.

    A transport that can pay is never wrapped without a guard (ruling D):
    the guard is the one place that can refuse before anything is asked, so
    the wrapping is refused -- ``ConfigError``, before any call is made. Only
    the fixture transport, and the stand-ins of the tests, may go without
    one."""
    if transport is None:
        transport = FixtureTransport()
    if guard is None and getattr(transport, "PAID", False):
        raise config.ConfigError(
            "a transport that can pay is not wrapped without a budget guard "
            "(gateway.interface.Guard): no call can be made"
        )
    return _Completer(transport=transport, guard=guard, limiter=limiter)


__all__ = [
    "ATTEMPTS_EXHAUSTED",
    "ATTEMPTS_EXHAUSTED_MESSAGE",
    "ATTEMPT_UNDERWAY",
    "ATTEMPT_UNDERWAY_MESSAGE",
    "BAD_GATEWAY",
    "BAD_REQUEST_MESSAGE",
    "GATEWAY_TIMEOUT",
    "MAX_REPAIR_PROBLEMS",
    "MESSAGE_TOKENS",
    "NOT_UNDERSTOOD_MESSAGE",
    "NO_FIXTURE_MESSAGE",
    "OVERLOADED_MESSAGE",
    "PAID_ATTEMPTS",
    "PHOTO_TOKENS",
    "RATE_LIMITED_MESSAGE",
    "REFUSED_MESSAGE",
    "REPAIR_HEAD",
    "RESULT_ACCEPTED",
    "RESULT_ACCEPTED_MESSAGE",
    "SERVICE_UNAVAILABLE",
    "TRUNCATED_MESSAGE",
    "UNAVAILABLE_MESSAGE",
    "UNKNOWN_MESSAGE",
    "VALIDATOR_FAULT",
    "VALIDATOR_FAULT_MESSAGE",
    "actual_cost",
    "api_error",
    "attempts_allowed",
    "estimate",
    "judge",
    "logical_key",
    "make_completer",
    "outcome_of",
    "repair_note",
    "response_format",
    "text_tokens",
]
