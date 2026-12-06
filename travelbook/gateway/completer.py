"""The completer: one logical call, from the configuration to the answer.

This is ``gateway.complete`` (``gateway.interface.Completer``). A layer hands
over a prompt, the name of its contract and its own validator, and gets back
an answer that satisfies all three -- or an ``ApiError``. In order:

1. The model is read from the configuration for the operation of the prompt,
   and nothing is written or asked while the call cannot be made: an
   operation that makes no text call, a model the snapshot does not list, one
   with no token prices, one that reads no image where an image is sent.
2. A ``ModelCall`` row is written as ``prepared``: the fingerprint of the
   request, the versions, the model, the price snapshot and a conservative
   estimate of the call (an upper bound of its tokens, at the prices of the
   snapshot).
3. The guard reserves the budget (``guard.reserve``, PR-07): the one place
   that can refuse before anything is asked.
4. One attempt of the transport, with no database lock held. The answer is
   checked: a complete finish, one JSON object, the contract, the layer's
   validator. When it is refused and an attempt is left, ONE repair is made:
   the same request with the problems added. No third call, and no repair
   after a timeout, a lost connection or a 5xx: the fate of that call is
   unknown -- it may have been billed -- and nothing is retried on its own.
5. Every row is settled with what the provider reported; then the guard is
   told (``guard.settle``).
6. The answer of the accepted attempt goes back to the layer.

Before 2, an attempt takes a place among the calls in flight (``limiter``,
PR-07): a call that cannot get one at once is refused ``busy`` and has
written and reserved nothing. The place is held until the attempt is
settled.

An estimate is an upper bound and never an actual. Actual usage is only what
the provider reported; an actual cost comes from that usage and the price
snapshot, or from a cost the provider returned. Where nothing was reported
the actual stays unknown (null) and the estimate is what the budget keeps.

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
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from decimal import ROUND_CEILING, Decimal
from typing import Any

from django.conf import settings
from django.utils import timezone

from travelbook.contracts import loader
from travelbook.contracts.parsing import NotAnObject, parse_output
from travelbook.contracts.problems import Problem, refusal
from travelbook.core.errors import THROTTLED, ApiError
from travelbook.gateway import config
from travelbook.gateway.interface import Answer, Completer, Guard, Prompt, Validator
from travelbook.gateway.models import (
    UNKNOWN_FATE,
    VERSION_MAX_LENGTH,
    ErrorCategory,
    ModelCall,
    Status,
)
from travelbook.gateway.transport import (
    BAD_REQUEST,
    CONNECTION,
    NO_FIXTURE,
    NOT_RUN,
    PROTOCOL,
    RATE_LIMITED,
    REFUSED,
    SERVER_ERROR,
    TIMEOUT,
    FixtureTransport,
    Request,
    Response,
    Transport,
    TransportError,
    Usage,
    fingerprint,
    messages,
)
from travelbook.jobs import clock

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

# The statuses of the errors that speak for the provider (``core.errors``
# names none for these): a gateway of the application.
BAD_GATEWAY = 502
SERVICE_UNAVAILABLE = 503
GATEWAY_TIMEOUT = 504


def text_tokens(text: str) -> int:
    """An upper bound of the tokens of a text: one per character -- a Cyrillic
    character is one token, by the convention of the handoff, and no alphabet
    of the project uses more -- and the framing of the message on top."""
    return len(text) + MESSAGE_TOKENS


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


def repair_note(problems: Sequence[Problem]) -> str:
    """The note of the repair: the problems, concisely, as the validators
    wrote them for the model that has to repair its output."""
    lines = [REPAIR_HEAD]
    lines.extend(f"- {problem.path}: {problem.code}: {problem.message}" for problem in problems)
    if len(problems) > MAX_REPAIR_PROBLEMS:
        lines = lines[: MAX_REPAIR_PROBLEMS + 1]
        lines.append(f"- ... and {len(problems) - MAX_REPAIR_PROBLEMS} more problems")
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

# The response format one logical call is asked with, for the block: the
# probe of PR-07 uses it to find out whether a model honours JSON mode. No
# layer names a format -- the snapshot documents none for a model -- and the
# answer of such a call is judged by the same local validation as any other.
_RESPONSE_FORMAT: ContextVar[Mapping[str, Any] | None] = ContextVar(
    "travelbook_gateway_response_format", default=None
)


@contextmanager
def response_format(value: Mapping[str, Any] | None) -> Iterator[None]:
    """Ask the logical calls of the block with this ``response_format``."""
    token = _RESPONSE_FORMAT.set(value)
    try:
        yield
    finally:
        _RESPONSE_FORMAT.reset(token)


def ended(category: str) -> tuple[str, Decimal | None]:
    """``(status, actual cost)`` of an attempt that gave no answer for
    ``category``. Refused before it ran: ``failed`` and nothing owed. Of
    unknown fate: ``unknown`` and no actual cost -- its estimate is what the
    budget keeps. An answer that is not what the API documents: ``failed``,
    and a cost that is not known."""
    if category in UNKNOWN_FATE:
        return Status.UNKNOWN, None
    return Status.FAILED, Decimal(0) if category in NOT_RUN else None


def actual_cost(response: Response, price: config.Prices) -> Decimal | None:
    """The actual cost of an attempt, from what the provider reported: the
    usage at the prices of the snapshot, or else a cost the provider returned.
    None when neither came back: no number is guessed."""
    usage = response.usage
    if usage.input_tokens is not None and usage.output_tokens is not None:
        return price.cost(input_tokens=usage.input_tokens, output_tokens=usage.output_tokens)
    if response.cost_usd is not None:
        return response.cost_usd.quantize(CENTS, rounding=ROUND_CEILING)
    return None


def _amount(value: Decimal) -> str:
    """A cost as plain text, to eight places: what a ledger reads back."""
    return format(value.quantize(CENTS), "f")


def outcome_of(call: ModelCall) -> dict[str, Any]:
    """What the guard is told about an attempt that has ended.

    ``cost_known`` is the fact the budget needs: true when ``actual_cost_usd``
    is final (the usage was reported, or nothing was run); false when the
    cost may still be charged -- then ``estimated_cost_usd`` is what stays
    held."""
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
        "cost_known": call.actual_cost_usd is not None,
        "duration_ms": call.duration_ms,
        "provider_request_id": call.provider_request_id,
    }


# --- What the caller sees ------------------------------------------------------------------

RATE_LIMITED_MESSAGE = "The model provider is busy; the request did not run. Try again later."
UNAVAILABLE_MESSAGE = (
    "The model provider could not complete the request; whether it was billed is unknown."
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
NOT_UNDERSTOOD_MESSAGE = "The model provider answered in a form the gateway cannot read."
NO_FIXTURE_MESSAGE = "The offline adapter has no recorded answer for this request."

# Category -> (code, message, status, retryable) of what the caller sees. A
# lost connection, a timeout and a fault share one answer: the fate of the
# call is unknown, and asking again is a decision, not a default.
SEEING = {
    RATE_LIMITED: ("rate_limited", RATE_LIMITED_MESSAGE, THROTTLED, True),
    SERVER_ERROR: ("provider_unavailable", UNAVAILABLE_MESSAGE, SERVICE_UNAVAILABLE, True),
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
    if category == RATE_LIMITED:
        # Whole seconds, never rounded down; None when the provider gave none.
        details["retry_after"] = None if retry_after is None else math.ceil(retry_after)
        if retry_after is not None:
            # (PR-07) What the job runner waits: the provider's delay and a
            # jitter of at most a third of it, so that what was refused
            # together does not ask again all at one moment. The draw comes
            # from the jobs clock: the system's source, so that workers that
            # start together do not draw one sequence.
            details["retry_after_seconds"] = retry_after + clock.uniform(0, retry_after / 3)
    return ApiError(code, message, status, details, retryable=retryable, job_id=job_id)


# --- Judging an answer ---------------------------------------------------------------------

TOOL_CALL_MESSAGE = (
    "The answer asked for a tool; no tool exists. Reply with the JSON object as text."
)
TRUNCATED_MESSAGE = (
    "The output was cut off before it ended. Return the complete object, and nothing else."
)
EMPTY_MESSAGE = "The output is empty. Return the JSON object."
_A_WORD = re.compile(r"[a-z_]{1,32}")


def judge(
    response: Response, schema: str, validate: Validator | None
) -> tuple[dict[str, Any] | None, list[Problem]]:
    """``(data, problems)`` of an answer. Accepted only when the finish reason
    says the answer is complete, the content is one JSON object, the contract
    accepts it and so does the layer's validator. The first stage that refuses
    names the problems; the validator of the layer runs only on an output the
    contract accepted (it assumes that shape)."""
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
    found = loader.schema_problems(schema, data)
    if found:
        return None, found
    if validate is not None:
        found = list(validate(data))
        if found:
            return None, found
    return data, []


# --- The completer -------------------------------------------------------------------------


class _Completer:
    """``make_completer`` makes one. It holds the transport, the guard and the
    limiter and nothing else: no state between calls."""

    def __init__(
        self,
        *,
        transport: Transport,
        guard: Guard | None,
        limiter: Any = None,
    ):
        self.transport = transport
        self.guard = guard
        self.limiter = limiter

    def _held(self, prompt: Prompt, job_id: str | None):
        """A place among the calls in flight for this attempt (PR-07): of the
        vision kind when the prompt carries a picture, else of the text kind.
        Without a limiter -- a scripted test, the offline adapter -- nothing
        is held."""
        if self.limiter is None:
            return nullcontext()
        return self.limiter.place("vision" if prompt.images else "text", job_id=job_id)

    def __call__(
        self,
        prompt: Prompt,
        *,
        trip: Any,
        job: Any = None,
        schema: str,
        validate: Validator | None = None,
    ) -> Answer:
        """The module docstring, in order. ``trip`` is the caller's scope: the
        gateway keeps nothing of it. A record leaves with its job, and a job
        with its trip."""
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
        version = prompt.prompt_version
        if not isinstance(version, str) or not 1 <= len(version) <= VERSION_MAX_LENGTH:
            raise ValueError("prompt_version is the version of the prompt text: 1 to 64 characters")
        # The pictures are encoded here, before any row: what cannot travel is
        # refused now, and nothing was reserved or asked.
        built = messages(prompt.system, prompt.user, prompt.images)
        bound = config.output_bound(operation)
        digest = fingerprint(
            operation,
            model,
            prompt.system,
            prompt.user,
            prompt.images,
            extra={
                "schema": schema,
                "max_output_tokens": bound,
                "prompt_version": version,
                "selector": prompt.selector,
            },
        )
        job_pk = None if job is None else job.id
        job_id = None if job_pk is None else str(job_pk)
        snapshots = price.snapshot(model)
        problems: list[Problem] = []
        note = ""
        call: ModelCall | None = None
        for attempt in range(1, attempts_allowed() + 1):
            # A place among the calls in flight, before anything is written or
            # reserved (PR-07): a refusal here leaves no row and holds no money.
            with self._held(prompt, job_id):
                if attempt > 1:
                    # 4. The one repair: the same request with the problems added.
                    note = repair_note(problems)
                    built = messages(prompt.system, prompt.user, prompt.images, repair=note)
                input_tokens, output_tokens = estimate(prompt, repair=note)
                # 2. The row, prepared, with the estimate.
                call = ModelCall.objects.create(
                    job_id=job_pk,
                    operation=operation,
                    attempt=attempt,
                    model=model,
                    request_fingerprint=digest,
                    prompt_version=version,
                    config_version=price.version,
                    price_snapshot=snapshots,
                    estimated_cost_usd=price.cost(
                        input_tokens=input_tokens, output_tokens=output_tokens
                    ),
                )
                # 3. The guard reserves, in its own transaction.
                if self.guard is not None:
                    try:
                        self.guard.reserve(call)
                    except ApiError:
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
                        )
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
                        )
                        self._fault(call, error)
                        raise
                request = Request(
                    model=model,
                    messages=tuple(built),
                    max_output_tokens=bound,
                    # Nothing the snapshot documents for the model; only the
                    # probe of PR-07 names a format, to find out about it.
                    response_format=_RESPONSE_FORMAT.get(),
                    operation=operation,
                    fingerprint=digest,
                    selector=prompt.selector,
                )
                answer, problems = self._attempt(request, call, price, schema, validate, job_id)
                # 6. The answer of the accepted attempt.
                if answer is not None:
                    return answer
        # The output stayed invalid: what the caller sees is the contract.
        assert call is not None  # the loop ran at least once
        error = refusal(problems)
        error.details["model_call_id"] = str(call.id)
        error.job_id = job_id
        raise error

    def _attempt(
        self,
        request: Request,
        call: ModelCall,
        price: config.Prices,
        schema: str,
        validate: Validator | None,
        job_id: str | None,
    ) -> tuple[Answer | None, list[Problem]]:
        """4 and 5: one attempt, judged, settled and told to the guard. Raises
        the ``ApiError`` of a transport that gave no answer."""
        started = timezone.now()
        ModelCall.objects.filter(pk=call.pk).update(started_at=started)
        call.started_at = started
        try:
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
            )
            raise api_error(
                error.category, call, retry_after=error.retry_after, job_id=job_id
            ) from None
        except Exception as error:
            # A fault while asking: whether the request left is not known.
            self._fault(call, error)
            self._end(call, started, Status.UNKNOWN, ErrorCategory.INTERNAL, Usage(), None, "")
            raise api_error(ErrorCategory.INTERNAL, call, job_id=job_id) from None

        usage, actual = response.usage, actual_cost(response, price)
        try:
            if response.choices != 1:
                raise TransportError(PROTOCOL)
            data, problems = judge(response, schema, validate)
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
            )
            raise api_error(error.category, call, job_id=job_id) from None
        except Exception as error:
            # The validator of the layer is its own: its fault is not hidden,
            # and the call it came after is settled for what it cost.
            self._end(
                call,
                started,
                Status.FAILED,
                ErrorCategory.INTERNAL,
                usage,
                actual,
                response.provider_request_id,
                duration=response.duration_ms,
            )
            self._fault(call, error)
            raise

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
    ) -> None:
        """5. The settlement: one statement, then the guard. ``duration`` is
        how long the transport measured the attempt; without one it is what
        the gateway clocked. A succeeded attempt has no category; one that
        gave no answer has its status -- ``unknown`` for a call whose fate is
        unknown, which then has no actual cost and keeps its estimate as what
        the budget counts."""
        finished = timezone.now()
        clocked = (
            None if started is None else max(0, int((finished - started).total_seconds() * 1000))
        )
        fields: dict[str, Any] = {
            "status": status,
            "error_category": category,
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "reasoning_tokens": usage.reasoning_tokens,
            "actual_cost_usd": actual,
            "duration_ms": duration if duration else clocked,
            "provider_request_id": (request_id or "")[:128],
            "finished_at": finished,
        }
        ModelCall.objects.filter(pk=call.pk).update(**fields)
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
            self.guard.settle(call, outcome_of(call))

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
    it."""
    if transport is None:
        transport = FixtureTransport()
    return _Completer(transport=transport, guard=guard, limiter=limiter)


__all__ = [
    "BAD_GATEWAY",
    "BAD_REQUEST_MESSAGE",
    "GATEWAY_TIMEOUT",
    "MAX_REPAIR_PROBLEMS",
    "MESSAGE_TOKENS",
    "NOT_UNDERSTOOD_MESSAGE",
    "NO_FIXTURE_MESSAGE",
    "PHOTO_TOKENS",
    "RATE_LIMITED_MESSAGE",
    "REFUSED_MESSAGE",
    "REPAIR_HEAD",
    "SERVICE_UNAVAILABLE",
    "TRUNCATED_MESSAGE",
    "UNAVAILABLE_MESSAGE",
    "UNKNOWN_MESSAGE",
    "actual_cost",
    "api_error",
    "attempts_allowed",
    "estimate",
    "judge",
    "make_completer",
    "outcome_of",
    "repair_note",
    "response_format",
    "text_tokens",
]
