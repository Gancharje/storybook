"""The transport: one attempt to the provider, and never a retry.

A transport sends one request and returns one answer, or raises
``TransportError``. It does not retry -- not the SDK's own retries, not a
second model, not a cheaper route -- and it decides nothing about what an
answer means: whether it is complete, whether it is the JSON the layer asked
for and whether a repair is worth paying for is ``gateway.completer``.

Two transports serve the one protocol:

* ``RunwareTransport`` -- the OpenAI SDK against the provider, with the
  SDK's retries off, an explicit timeout and no streaming. An image travels
  as a content part whose ``url`` is a data URI made of the bytes the caller
  gave: never a public address, never a path, and nothing else is accepted.
* ``FixtureTransport`` -- the offline adapter. It answers from recorded
  fixtures and opens no socket: no HTTP client is made. When nothing fits it
  raises ``no_fixture``. It never invents an answer and never falls back to a
  made-up one (AC22).

What a ``TransportError`` says is a category and a fixed sentence. The key, a
header, the body of the provider and the prompt never reach its text.

The request carries no key: the key lives in the client alone.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import math
import re
import time
from collections import defaultdict, deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

from openai import APIConnectionError as SdkConnectionError
from openai import APIError as SdkError
from openai import APIResponseValidationError as SdkResponseError
from openai import APIStatusError as SdkStatusError
from openai import APITimeoutError as SdkTimeoutError
from openai import DefaultHttpxClient, OpenAI

from travelbook.gateway.config import ConfigError
from travelbook.gateway.interface import Image

logger = logging.getLogger(__name__)

# --- Categories and the error ------------------------------------------------------------

RATE_LIMITED = "rate_limited"
OVERLOADED = "overloaded"
SERVER_ERROR = "server_error"
TIMEOUT = "timeout"
CONNECTION = "connection"
REFUSED = "refused"
BAD_REQUEST = "bad_request"
PROTOCOL = "protocol"
NO_FIXTURE = "no_fixture"

# Every category a transport raises. ``gateway.models.ErrorCategory`` lists
# these and the two the completer adds; a test keeps the two in step.
CATEGORIES = (
    RATE_LIMITED,
    OVERLOADED,
    SERVER_ERROR,
    TIMEOUT,
    CONNECTION,
    REFUSED,
    BAD_REQUEST,
    PROTOCOL,
    NO_FIXTURE,
)

# The fixed sentences. They say what happened and what to check, and nothing
# of the provider's answer.
MESSAGES = {
    RATE_LIMITED: "The model provider rate-limited the request; it did not run.",
    OVERLOADED: "The model provider is overloaded; the request did not run.",
    SERVER_ERROR: (
        "The model provider failed on its side; whether the call was billed is unknown."
    ),
    TIMEOUT: "The model provider did not answer in time; whether the call was billed is unknown.",
    CONNECTION: (
        "The connection to the model provider was lost; whether the call was billed is unknown."
    ),
    REFUSED: (
        "The model provider refused the credentials: check RUNWARE_API_KEY and what the key "
        "permits."
    ),
    BAD_REQUEST: (
        "The model provider refused the request itself: check the model, the output bound "
        "and the size of the request."
    ),
    PROTOCOL: "The model provider answered in a form its API does not document.",
    NO_FIXTURE: "The offline adapter has no recorded answer for this request.",
}

# The categories after which nothing was run: the provider refused the
# request before it ran (a 503 says so explicitly: nothing was billed and the
# call may be asked again), or no provider was asked. Such an attempt cost
# nothing; every other failure may have been billed.
NOT_RUN = frozenset({RATE_LIMITED, OVERLOADED, REFUSED, BAD_REQUEST, NO_FIXTURE})

# The longest id of a provider that is kept.
REQUEST_ID_MAX_LENGTH = 128


class TransportError(Exception):
    """One attempt gave no answer. ``category`` is one of ``CATEGORIES``: a
    fixed, safe word. The text is the sentence of the category and never
    holds the key, a header, the body of the provider or the prompt.

    ``retry_after`` is the seconds the provider asked to wait (429), or None.
    ``provider_request_id`` is the id the provider gave the request, or ""."""

    def __init__(
        self,
        category: str,
        message: str | None = None,
        *,
        retry_after: float | None = None,
        provider_request_id: str = "",
    ):
        if category not in CATEGORIES:
            raise ValueError(f"no such transport category: {category!r}")
        super().__init__(message or MESSAGES[category])
        self.category = category
        self.retry_after = _seconds(retry_after)
        self.provider_request_id = _request_id(provider_request_id)


def _request_id(value: object) -> str:
    """A provider's id as it is kept: only when it is a plain short word."""
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", value):
        return value
    return ""


def _seconds(value: float | None) -> float | None:
    """A wait the provider named, as it is kept: a finite number of seconds,
    or None. An infinite one -- ``Retry-After: inf``, or ``1e400`` -- names
    no wait at all; no caller of the gateway waits for ever."""
    if value is None:
        return None
    try:
        finite = math.isfinite(value)
    except TypeError:
        return None
    return value if finite else None


# --- What is sent --------------------------------------------------------------------------

# What a picture may be when it is sent: re-encoded, without metadata.
IMAGE_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})
_DATA_URI = re.compile(r"data:image/(?:jpeg|png|webp);base64,[A-Za-z0-9+/]+={0,2}")


def _hold_the_bytes_claimed(image: Image) -> None:
    """The bytes are what the media type claims: the provider reads the
    bytes, not the claim, and a mismatch is refused before it travels."""
    data, kind = image.data, image.media_type
    if kind == "image/jpeg" and not data.startswith(b"\xff\xd8\xff"):
        raise ValueError("an image sent to the model holds JPEG bytes")
    if kind == "image/png" and not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("an image sent to the model holds PNG bytes")
    if kind == "image/webp" and (data[:4] != b"RIFF" or data[8:12] != b"WEBP"):
        raise ValueError("an image sent to the model holds WebP bytes")


def data_uri(image: Image) -> str:
    """The picture as a data URI made from the bytes and the media type the
    caller gave. Anything but a JPEG, a PNG or a WebP is refused: no other
    type travels, and no address and no path is ever built here. The bytes
    are what the type claims -- their first ones are read -- and they are
    within the byte cap of the gateway; the picture is checked before it is
    forwarded anywhere."""
    if image.media_type not in IMAGE_TYPES:
        raise ValueError("an image sent to the model is a JPEG, a PNG or a WebP")
    if not isinstance(image.data, bytes) or not image.data:
        raise ValueError("an image sent to the model holds bytes")
    _hold_the_bytes_claimed(image)
    from django.conf import settings

    cap = getattr(settings, "MAX_IMAGE_BYTES", None)
    if cap is not None and len(image.data) > cap:
        raise ValueError(
            f"an image sent to the model is within the {cap} bytes the gateway forwards"
        )
    return f"data:{image.media_type};base64,{base64.b64encode(image.data).decode('ascii')}"


def image_part(image: Image) -> dict[str, Any]:
    """One image as a content part of the OpenAI format."""
    return {"type": "image_url", "image_url": {"url": data_uri(image)}}


def messages(
    system: str, user: str, images: Sequence[Image] = (), *, repair: str = ""
) -> list[dict[str, Any]]:
    """The messages of one call: the trusted system text, and the data as the
    user's turn. A picture is a content part after the text. The note of a
    repair is added to the same user turn, so that the repair is the same
    request with the problems added."""
    if not images:
        content: Any = user if not repair else f"{user}\n\n{repair}"
    else:
        content = [{"type": "text", "text": user}, *(image_part(image) for image in images)]
        if repair:
            content.append({"type": "text", "text": repair})
    return [{"role": "system", "content": system}, {"role": "user", "content": content}]


def _check_images(built: Sequence[Mapping[str, Any]]) -> None:
    """The one place an address could enter a request: a content part of the
    type ``image_url``. Only a data URI of an allowed type is let through."""
    for message in built:
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for part in content:
            if not isinstance(part, Mapping) or part.get("type") != "image_url":
                continue
            holder = part.get("image_url")
            url = holder.get("url") if isinstance(holder, Mapping) else None
            if not isinstance(url, str) or _DATA_URI.fullmatch(url) is None:
                raise ValueError(
                    "an image sent to the model is a data URI of a JPEG, a PNG or a WebP: "
                    "never an address and never a path"
                )


def fingerprint(
    operation: str,
    model: str,
    system: str,
    user: str,
    images: Sequence[Image] = (),
    *,
    extra: Mapping[str, Any] | None = None,
) -> str:
    """The SHA-256 of the canonical request without the key: what the request
    is made of -- and ``extra``, what else names the logical call: its bounds,
    the schema and the version of the prompt -- with every picture as the
    digest of its bytes. One logical call has one value, on the repair too.
    Nothing of the content can be read back from it."""
    canonical = {
        "operation": operation,
        "model": model,
        "system": system,
        "user": user,
        "images": [
            {
                "sha256": hashlib.sha256(image.data).hexdigest(),
                "media_type": image.media_type,
            }
            for image in images
        ],
        "extra": dict(extra or {}),
    }
    text = json.dumps(
        canonical, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- The shapes ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Usage:
    """The usage as the provider reported it: each count None when it did not.
    Nothing here is estimated: an estimate is made by the completer and kept
    apart."""

    input_tokens: int | None = None
    output_tokens: int | None = None
    # Inside the completion usage, as the API documents it.
    reasoning_tokens: int | None = None

    def as_json(self) -> dict[str, int | None]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "reasoning_tokens": self.reasoning_tokens,
        }


@dataclass(frozen=True, slots=True)
class Request:
    """One text or vision call in the OpenAI Chat Completions format: the
    model, the messages (roles and the content array), the output bound and,
    only when the snapshot documents it for the model, the response format.

    ``operation``, ``fingerprint`` and ``selector`` say which logical call it
    is: they are not sent to the provider. The offline adapter reads them to
    choose its fixture."""

    model: str
    messages: tuple[Mapping[str, Any], ...]
    max_output_tokens: int | None = None
    response_format: Mapping[str, Any] | None = None
    operation: str = ""
    fingerprint: str = ""
    selector: str = ""

    @property
    def has_images(self) -> bool:
        return any(
            isinstance(part, Mapping) and part.get("type") == "image_url"
            for message in self.messages
            if isinstance(message.get("content"), list)
            for part in message["content"]
        )

    def body(self) -> dict[str, Any]:
        """Exactly what is sent, without the key. The names are those of the
        OpenAI Chat Completions format; nothing else is sent, and nothing is
        sent that the snapshot does not document for the model."""
        built: dict[str, Any] = {
            "model": self.model,
            "messages": [dict(message) for message in self.messages],
            "stream": False,
        }
        if self.max_output_tokens is not None:
            built["max_completion_tokens"] = self.max_output_tokens
        if self.response_format is not None:
            built["response_format"] = dict(self.response_format)
        return built


@dataclass(frozen=True, slots=True)
class Response:
    """What one attempt returned. ``content`` is the text of the answer (None
    when the provider gave none); ``finish_reason`` says how it ended (``stop``
    is a complete answer; ``length`` a cut-off one); ``usage`` is what the
    provider counted, each count possibly missing; ``cost_usd`` is a cost the
    provider returned, or None."""

    content: str | None
    finish_reason: str | None
    usage: Usage
    provider_request_id: str = ""
    cost_usd: Decimal | None = None
    duration_ms: int = 0
    # How many choices came back: one is expected.
    choices: int = 1
    # The answer asked for a tool instead of replying in text.
    tool_calls: bool = False


@dataclass(frozen=True, slots=True)
class ImageRequest:
    """The image call of PR-22 (spec/07, the graphic transport): one task of
    an exact model, with its UUID made before the first transmission. Written
    in PR-22; it is here so that the budget stands in front of every path."""

    model: str
    task_uuid: UUID
    positive_prompt: str
    width: int
    height: int
    number_results: int = 1
    reference_images: tuple[Image, ...] = ()
    seed: int | None = None
    operation: str = ""
    fingerprint: str = ""


class Transport(Protocol):
    """One attempt. ``complete`` is the text and vision call; ``infer_image``
    the image call of PR-22."""

    def complete(self, request: Request) -> Response: ...

    def infer_image(self, request: ImageRequest) -> Response: ...


# --- The provider --------------------------------------------------------------------------

# Seconds a call may take (spec/00: 60 text, 90 vision).
TEXT_TIMEOUT_SECONDS = 60.0
VISION_TIMEOUT_SECONDS = 90.0


def _retry_after(error: Exception) -> float | None:
    """The seconds of a ``Retry-After`` header: a number of seconds, or an
    HTTP date. None when the provider gave none that can be read -- and a
    value that is not finite names no wait at all: nothing waits for ever."""
    response = getattr(error, "response", None)
    headers = getattr(response, "headers", None)
    value = headers.get("retry-after") if headers is not None else None
    if value is None:
        return None
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        try:
            moment = parsedate_to_datetime(str(value))
        except (TypeError, ValueError):
            return None
        if moment is None:
            return None
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        seconds = (moment - datetime.now(UTC)).total_seconds()
    if not math.isfinite(seconds):  # ``inf`` and ``1e400`` name no wait
        return None
    return max(0.0, seconds)  # a past date asks to wait no time


def _count(value: object) -> int | None:
    """A token count as reported: a whole number that is not negative, else None."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _cost(value: object) -> Decimal | None:
    """A cost the provider returned: a plain non-negative decimal, else None."""
    if isinstance(value, bool) or not isinstance(value, int | float | str | Decimal):
        return None
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return None
    return amount if amount.is_finite() and amount >= 0 else None


def _usage(completion: Any) -> Usage:
    usage = getattr(completion, "usage", None)
    if usage is None:
        return Usage()
    details = getattr(usage, "completion_tokens_details", None)
    reasoning = getattr(details, "reasoning_tokens", None) if details is not None else None
    return Usage(
        input_tokens=_count(getattr(usage, "prompt_tokens", None)),
        output_tokens=_count(getattr(usage, "completion_tokens", None)),
        reasoning_tokens=_count(reasoning),
    )


def _category(status: int) -> str:
    """The category of an HTTP status the provider answered with. A 503 is
    the provider's explicit refusal before the request ran: ``overloaded``,
    which may be asked again. Every other 5xx is of unknown fate."""
    if status == 408:
        return TIMEOUT
    if status == 429:
        return RATE_LIMITED
    if status == 503:
        return OVERLOADED
    if status in (401, 403):
        return REFUSED
    if 500 <= status < 600:
        return SERVER_ERROR
    if 400 <= status < 500:
        return BAD_REQUEST
    return PROTOCOL


class RunwareTransport:
    """The provider through the OpenAI SDK: the client's own retries are off
    (``max_retries=0``), the timeout is explicit, nothing streams, and every
    call is one attempt.

    ``PAID`` is what ``gateway.completer.make_completer`` reads: a transport
    that can pay is never wrapped without a budget guard (ruling D).

    ``client`` is the SDK client. Left out, it is made from the settings --
    the key, the base URL -- and that is the only place the key exists. A
    test passes a client that answers without a network.
    """

    # This transport reaches a provider that bills for what it runs.
    PAID = True

    def __init__(
        self,
        *,
        client: Any = None,
        text_timeout: float | None = None,
        vision_timeout: float | None = None,
    ):
        from django.conf import settings

        # The seconds one call may take: the settings the deployment sets
        # (``RUNWARE_TEXT_TIMEOUT_SECONDS``, ``RUNWARE_VISION_TIMEOUT_SECONDS``,
        # refused at start-up when not a positive number), or the constants of
        # the module -- the measured numbers, PR-32's to calibrate. What a
        # caller passes counts over both.
        self.text_timeout = float(
            text_timeout
            if text_timeout is not None
            else getattr(settings, "RUNWARE_TEXT_TIMEOUT_SECONDS", None) or TEXT_TIMEOUT_SECONDS
        )
        self.vision_timeout = float(
            vision_timeout
            if vision_timeout is not None
            else getattr(settings, "RUNWARE_VISION_TIMEOUT_SECONDS", None) or VISION_TIMEOUT_SECONDS
        )
        if client is None:
            if not getattr(settings, "RUNWARE_API_KEY", ""):
                # Refused before the SDK is asked for a client: a live
                # transport is not made without a key.
                raise ConfigError("RUNWARE_API_KEY is not set: the live transport is not made")
            client = OpenAI(
                api_key=settings.RUNWARE_API_KEY,
                base_url=settings.RUNWARE_BASE_URL,
                max_retries=0,
                timeout=max(self.text_timeout, self.vision_timeout),
                # One client of one HTTP library, made here once for the
                # transport -- never one a call -- and it follows no
                # redirect: a 3xx is one answer to read, not a second
                # request to make of the provider.
                http_client=DefaultHttpxClient(follow_redirects=False),
            )
        self._client = client

    def _timeout(self, request: Request) -> float:
        return self.vision_timeout if request.has_images else self.text_timeout

    def complete(self, request: Request) -> Response:
        """One attempt: ``POST /chat/completions``, non-streaming. Raises
        ``TransportError``; the SDK's exception -- with the provider's body
        and headers -- never leaves this method."""
        _check_images(request.messages)
        body = request.body()
        started = time.monotonic()
        try:
            completion = self._client.chat.completions.create(
                **body, timeout=self._timeout(request)
            )
        except SdkTimeoutError:
            raise TransportError(TIMEOUT) from None
        except SdkConnectionError:
            raise TransportError(CONNECTION) from None
        except SdkStatusError as error:
            status = int(getattr(error, "status_code", 0) or 0)
            # The wait the provider names is read where it may ask again: a
            # 429 and a 503.
            retry_after = _retry_after(error) if status in (429, 503) else None
            raise TransportError(
                _category(status),
                retry_after=retry_after,
                provider_request_id=getattr(error, "request_id", None) or "",
            ) from None
        except (SdkResponseError, SdkError) as error:
            # An answer that is not what the API documents (the SDK could not
            # read it), or a failure with no status at all: the request may
            # have reached the provider, so the fate is not known to be safe.
            category = PROTOCOL if isinstance(error, SdkResponseError) else CONNECTION
            raise TransportError(category) from None
        return _read(completion, int((time.monotonic() - started) * 1000))

    def infer_image(self, request: ImageRequest) -> Response:
        raise NotImplementedError("written in PR-22")


def _read(completion: Any, duration_ms: int) -> Response:
    """The answer as the API documents it. Anything else is ``protocol``:
    no value is guessed from a shape that is not the documented one."""
    choices = getattr(completion, "choices", None)
    if not isinstance(choices, list) or len(choices) != 1:
        raise TransportError(PROTOCOL)
    message = getattr(choices[0], "message", None)
    content = getattr(message, "content", None) if message is not None else None
    if content is not None and not isinstance(content, str):
        raise TransportError(PROTOCOL)
    finish_reason = getattr(choices[0], "finish_reason", None)
    if finish_reason is not None and not isinstance(finish_reason, str):
        raise TransportError(PROTOCOL)
    return Response(
        content=content,
        finish_reason=finish_reason,
        usage=_usage(completion),
        provider_request_id=_request_id(getattr(completion, "id", None)),
        # Runware documents ``cost`` (USD) on its image answers; a chat answer
        # that carries it is taken at its word, and PR-07's probe checks that.
        cost_usd=_cost(getattr(completion, "cost", None)),
        duration_ms=duration_ms,
        choices=len(choices),
        tool_calls=bool(getattr(message, "tool_calls", None)),
    )


# --- The offline adapter -------------------------------------------------------------------

FIXTURE_PREFIX = "fixture:"


@dataclass(frozen=True, slots=True)
class Fixture:
    """A recorded answer of the offline adapter.

    ``fingerprint``: the answer to one logical call, by its request
    fingerprint; it answers that call every time it is asked. ``selector``:
    the answer to any call of the operation that names the selector. Neither:
    the call takes it in order, and it is used once. ``content`` is the text
    as it was recorded -- an invalid output is recorded as it came, so that a
    repair can be replayed."""

    operation: str
    content: str
    finish_reason: str = "stop"
    usage: Usage = field(default_factory=Usage)
    fingerprint: str = ""
    selector: str = ""
    provider_request_id: str = ""
    cost_usd: Decimal | None = None
    tool_calls: bool = False

    def response(self) -> Response:
        return Response(
            content=self.content,
            finish_reason=self.finish_reason,
            usage=self.usage,
            provider_request_id=self.provider_request_id or FIXTURE_PREFIX + self.fingerprint[:12],
            cost_usd=self.cost_usd,
            duration_ms=0,
            tool_calls=self.tool_calls,
        )


def _fixture(document: Mapping[str, Any]) -> Fixture:
    def text(name: str, default: str = "") -> str:
        value = document.get(name, default)
        if not isinstance(value, str):
            raise ValueError(f"a fixture's {name} is text")
        return value

    usage = document.get("usage")
    usage = (
        Usage()
        if not isinstance(usage, Mapping)
        else Usage(
            input_tokens=_count(usage.get("input_tokens")),
            output_tokens=_count(usage.get("output_tokens")),
            reasoning_tokens=_count(usage.get("reasoning_tokens")),
        )
    )
    cost = _cost(document.get("cost_usd")) if document.get("cost_usd") is not None else None
    finish = text("finish_reason", "stop")
    calls = document.get("tool_calls", False)
    if not isinstance(calls, bool):
        raise ValueError("a fixture's tool_calls is true or false")
    return Fixture(
        operation=text("operation"),
        content=text("content"),
        finish_reason=finish if finish else None,
        usage=usage,
        fingerprint=text("fingerprint"),
        selector=text("selector"),
        provider_request_id=text("id"),
        cost_usd=cost,
        tool_calls=calls,
    )


def load_fixtures(source: Path | str) -> list[Fixture]:
    """The fixtures of a directory of ``*.json`` files, in the order of their
    names. Every file says what it is: ``synthetic`` true, or false with the
    date it was ``recorded``. An answer that says neither is refused: nothing
    is passed off as live."""
    fixtures: list[Fixture] = []
    for path in sorted(Path(source).glob("*.json")):
        document = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(document, Mapping) or not isinstance(document.get("fixtures"), list):
            raise ValueError(f"{path.name}: a fixture file holds a list of fixtures")
        synthetic = document.get("synthetic")
        if not isinstance(synthetic, bool) or (not synthetic and not document.get("recorded")):
            raise ValueError(f"{path.name}: a fixture is labelled synthetic, or dated as recorded")
        fixtures.extend(_fixture(item) for item in document["fixtures"])
    return fixtures


class FixtureTransport:
    """The offline adapter. It answers from the fixtures it was given and
    opens no socket: no HTTP client is made, no SDK is asked.

    A fixture is chosen by the operation, and then by the request
    fingerprint, by the selector, or in order. When none fits, ``no_fixture``:
    it never invents an answer and never falls back to a fake one."""

    def __init__(self, fixtures: Iterable[Fixture] = ()):
        self._by_fingerprint: dict[tuple[str, str], Fixture] = {}
        self._by_selector: dict[tuple[str, str], Fixture] = {}
        self._queued: dict[str, deque[Fixture]] = defaultdict(deque)
        for fixture in fixtures:
            if fixture.fingerprint:
                self._by_fingerprint[(fixture.operation, fixture.fingerprint)] = fixture
            elif fixture.selector:
                self._by_selector[(fixture.operation, fixture.selector)] = fixture
            else:
                self._queued[fixture.operation].append(fixture)

    @classmethod
    def from_directory(cls, source: Path | str) -> FixtureTransport:
        return cls(load_fixtures(source))

    def complete(self, request: Request) -> Response:
        operation = request.operation
        found = self._by_fingerprint.get((operation, request.fingerprint))
        if found is None and request.selector:
            found = self._by_selector.get((operation, request.selector))
        if found is None:
            queue = self._queued.get(operation)
            if queue:
                found = queue.popleft()
        if found is None:
            raise TransportError(NO_FIXTURE)
        response = found.response()
        if not found.provider_request_id and not found.fingerprint:
            # A fixture of the queue names no request of its own: it is
            # recorded against the request it answered.
            response = replace(
                response, provider_request_id=FIXTURE_PREFIX + request.fingerprint[:12]
            )
        return response

    def infer_image(self, request: ImageRequest) -> Response:
        raise NotImplementedError("written in PR-22")


__all__ = [
    "CATEGORIES",
    "FIXTURE_PREFIX",
    "IMAGE_TYPES",
    "MESSAGES",
    "NOT_RUN",
    "OVERLOADED",
    "RATE_LIMITED",
    "REQUEST_ID_MAX_LENGTH",
    "TEXT_TIMEOUT_SECONDS",
    "VISION_TIMEOUT_SECONDS",
    "Fixture",
    "FixtureTransport",
    "ImageRequest",
    "Request",
    "Response",
    "RunwareTransport",
    "Transport",
    "TransportError",
    "Usage",
    "data_uri",
    "fingerprint",
    "image_part",
    "load_fixtures",
    "messages",
]
