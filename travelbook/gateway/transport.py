"""The transport: one attempt to the provider, and never a retry.

A transport sends one request and returns one answer, or raises
``TransportError``. It does not retry -- not the SDK's own retries, not a
second model, not a cheaper route -- and it decides nothing about what an
answer means: whether it is complete, whether it is the JSON the layer asked
for and whether a repair is worth paying for is ``gateway.completer``.

Two transports serve the one protocol:

* ``RunwareTransport`` -- the OpenAI SDK against the provider for text and
  vision, with the SDK's retries off, an explicit timeout and no streaming.
  An image travels as a content part whose ``url`` is a data URI made of the
  bytes the caller gave: never a public address, never a path, and nothing
  else is accepted. The image call of PR-22 (``infer_image``) speaks the
  provider's native REST protocol with ``urllib.request`` alone: one
  ``imageInference`` task whose UUID named it from the start, then
  ``getResponse`` polling until the picture is there or the deadline has
  passed. The one HTTP step is a callable the caller may replace, so that a
  test opens no socket.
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
import http.client
import io
import ipaddress
import json
import logging
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict, deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from email.message import Message
from email.utils import parsedate_to_datetime
from fractions import Fraction
from pathlib import Path
from typing import IO, Any, Protocol
from uuid import UUID

from openai import APIConnectionError as SdkConnectionError
from openai import APIError as SdkError
from openai import APIResponseValidationError as SdkResponseError
from openai import APIStatusError as SdkStatusError
from openai import APITimeoutError as SdkTimeoutError
from openai import DefaultHttpxClient, OpenAI
from PIL import Image as PillowImage

from travelbook.gateway import config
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
    # The seed an image answer names as the one it used (PR-22); a text
    # answer names none.
    seed: int | None = None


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


# --- The image task of PR-22 ---------------------------------------------------------------
#
# The graphic transport (spec/07, the graphic transport): one native POST of
# one ``imageInference`` task, then ``getResponse`` polling until the picture
# is there or the deadline has passed. The protocol is the provider's own
# REST one, spoken with ``urllib.request`` alone: no new dependency, and the
# HTTP step is a callable a test replaces.

# The two art profiles this build speaks (spec/07, profiles and mapping).
# No other AIR id is sent, whatever a configuration may name.
FLUX_AIR = "runware:400@4"
QWEN_AIR = "alibaba:qwen-image@2.1-turbo"
IMAGE_AIRS = (FLUX_AIR, QWEN_AIR)

# FLUX.2 Klein 4B: four steps fixed, sides multiples of 16 within 128-2048,
# at most 4 references.
FLUX_STEPS = 4
FLUX_SIDE_MIN = 128
FLUX_SIDE_MAX = 2048
FLUX_SIDE_MULTIPLE = 16
FLUX_MAX_REFERENCES = 4

# Qwen Image 2.1 Turbo: sides within 192-4096, an area of 0.26-4.19
# megapixels, an aspect between 1:8 and 8:1, at most 10 references, and no
# ``steps`` -- the field of another model is never sent here.
QWEN_SIDE_MIN = 192
QWEN_SIDE_MAX = 4096
QWEN_MIN_MEGAPIXELS = Decimal("0.26")
QWEN_MAX_MEGAPIXELS = Decimal("4.19")
QWEN_ASPECT_LIMIT = Fraction(8)
QWEN_MAX_REFERENCES = 10

# The seconds of one HTTP step of the image road, and of the whole polling.
IMAGE_SUBMIT_TIMEOUT_SECONDS = 60.0
IMAGE_POLL_TIMEOUT_SECONDS = 30.0
IMAGE_POLL_DEADLINE_SECONDS = 240.0
IMAGE_POLL_INTERVAL_SECONDS = 2.0
IMAGE_POLL_INTERVAL_MAX_SECONDS = 8.0
# Poll requests that fail as requests (never as answers) before the attempt
# ends: a poll that cannot be sent says nothing about the task.
IMAGE_POLL_MAX_FAILURES = 3
# The most a provider answer may weigh: a PNG of the largest file this build
# keeps, in base64, with the JSON around it.
IMAGE_RESPONSE_MAX_BYTES = 64 * 1024 * 1024

_BAD_IMAGE_REQUEST = (
    "The image request does not satisfy the rules of its model profile, so it was not sent."
)

# The codes of the provider's errors that say the request itself was wrong,
# before any task existed (the documented error catalog). An authentication
# refusal is one too; anything else a 2xx body names is read as a task that
# was accepted and then failed, or as a form this build does not know.
_BAD_REQUEST_CODES = frozenset(
    {
        "missingParameter",
        "unsupportedParameter",
        "invalidType",
        "invalidValue",
        "conflictParameters",
        "unreachableMedia",
        "invalidMedia",
        "rejectedContent",
        "rejectedRequest",
    }
)
_AUTH_CODES = frozenset({"invalidApiKey", "forbidden", "unauthorized"})
_OVERLOAD_CODES = frozenset({"serviceOverloaded"})
# One base64 payload of a picture: the alphabet, the padding, nothing else.
_BASE64_DATA = re.compile(r"(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?")

HttpCall = Callable[[str, Mapping[str, str], bytes, float], tuple[int, bytes]]


# The most text a prompt may carry (PR-22, review M5, ruling 8): a bound on
# the bytes, so that no request grows past what one image call asks for.
IMAGE_PROMPT_MAX_BYTES = 8192
# The seed the provider takes: a whole number of a 32-bit field.
IMAGE_SEED_MAX = 2**32 - 1


def image_request_problems(request: ImageRequest) -> list[str]:
    """What is wrong with an image request against the rules of its model
    profile -- or an empty list when nothing is. Pure words about the
    request; nothing is sent and nothing is read while a problem stands. The
    sides, the seed and the prompt are what they must be before any
    arithmetic is done on them (review M5, ruling 8), and a reference is a
    stripped proxy: a picture with no EXIF and no XMP -- nothing of a
    user's photo travels."""
    problems: list[str] = []
    if request.model not in IMAGE_AIRS:
        problems.append("the model is not one of the two art profiles of this build")
        return problems
    if not isinstance(request.positive_prompt, str) or not request.positive_prompt.strip():
        problems.append("the prompt is empty")
    elif len(request.positive_prompt.encode("utf-8")) > IMAGE_PROMPT_MAX_BYTES:
        problems.append(f"the prompt is within {IMAGE_PROMPT_MAX_BYTES} bytes")
    if request.number_results != 1:
        problems.append("exactly one result is asked for")
    seed = request.seed
    if seed is not None and (
        isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= IMAGE_SEED_MAX
    ):
        problems.append("the seed is a whole number from 0 to 4294967295")
    for image in request.reference_images:
        problem = _reference_problem(image)
        if problem is not None:
            problems.append(problem)
            break
    width, height = request.width, request.height
    sides = (
        not isinstance(width, bool)
        and isinstance(width, int)
        and width > 0
        and not isinstance(height, bool)
        and isinstance(height, int)
        and height > 0
    )
    if not sides:
        problems.append("the sides are whole numbers of pixels within the bounds of the profile")
        return problems
    if request.model == FLUX_AIR:
        if not FLUX_SIDE_MIN <= width <= FLUX_SIDE_MAX or width % FLUX_SIDE_MULTIPLE:
            problems.append("the width is a multiple of 16 within 128-2048")
        if not FLUX_SIDE_MIN <= height <= FLUX_SIDE_MAX or height % FLUX_SIDE_MULTIPLE:
            problems.append("the height is a multiple of 16 within 128-2048")
        if len(request.reference_images) > FLUX_MAX_REFERENCES:
            problems.append("at most 4 references are sent to this model")
    else:
        if not QWEN_SIDE_MIN <= width <= QWEN_SIDE_MAX:
            problems.append("the width is within 192-4096")
        if not QWEN_SIDE_MIN <= height <= QWEN_SIDE_MAX:
            problems.append("the height is within 192-4096")
        area = Decimal(width * height) / Decimal(1_000_000)
        if not QWEN_MIN_MEGAPIXELS <= area <= QWEN_MAX_MEGAPIXELS:
            problems.append("the area is within 0.26-4.19 megapixels")
        aspect = Fraction(width, height)
        if aspect > QWEN_ASPECT_LIMIT or aspect < 1 / QWEN_ASPECT_LIMIT:
            problems.append("the aspect is between 1:8 and 8:1")
        if len(request.reference_images) > QWEN_MAX_REFERENCES:
            problems.append("at most 10 references are sent to this model")
    return problems


def _reference_problem(image: Image) -> str | None:
    """What is wrong with one reference, or None: it is a JPEG, a PNG or a
    WebP of the bytes its type claims, and a stripped proxy -- decoded as a
    picture, with no metadata in it that this check can see (L5, the bound
    of the check, said exactly): the EXIF the decoder reports (``getexif``)
    and, over the bytes the reference is already capped at, the two headers
    an XMP packet is written under. No more is claimed of it: a proxy is
    made by re-encoding, which drops the rest, and this check is what the
    road holds behind that."""
    try:
        data_uri(image)
    except ValueError:
        return "a reference is a JPEG, a PNG or a WebP picture with bytes"
    try:
        with PillowImage.open(io.BytesIO(image.data)) as opened:
            opened.load()
            if opened.getexif():
                return "a reference is a stripped proxy: it carries EXIF"
    except (OSError, ValueError):
        return "a reference is a JPEG, a PNG or a WebP picture with bytes"
    if b"<x:xmpmeta" in image.data or b"http://ns.adobe.com/xap/1.0/" in image.data:
        return "a reference is a stripped proxy: it carries XMP"
    return None


def image_task(request: ImageRequest) -> dict[str, Any]:
    """The task object of one ``imageInference`` call, exactly as it is sent:
    the fields of the graphic transport (spec/07) and nothing else. ``steps``
    goes to the FLUX profile alone; the references are data URIs of the
    stripped proxies the caller holds -- re-encoded pictures without metadata,
    so no EXIF and no original ever travels."""
    task: dict[str, Any] = {
        "taskType": "imageInference",
        "taskUUID": str(request.task_uuid),
        "model": request.model,
        "positivePrompt": request.positive_prompt,
        "width": request.width,
        "height": request.height,
        "numberResults": request.number_results,
        "includeCost": True,
        "deliveryMethod": "async",
        "outputType": "base64Data",
        "outputFormat": "PNG",
    }
    if request.seed is not None:
        task["seed"] = request.seed
    if request.model == FLUX_AIR:
        task["steps"] = FLUX_STEPS
    if request.reference_images:
        task["inputs"] = {
            "referenceImages": [data_uri(image) for image in request.reference_images]
        }
    return task


# The shared address space of the carrier-grade NAT range: no address of it
# is a public one the road may post to, though this interpreter's
# ``is_private`` does not say so of it.
_SHARED_ADDRESSES = ipaddress.ip_network("100.64.0.0/10")


def _endpoint_fault(url: str) -> str | None:
    """Why the image road may not post to ``url``, or None when it may: only
    https, and a host that is no localhost, no loopback and no private or
    reserved address -- validated from the address alone, before any request
    is built (the rule the process holds wherever it requests a URL). A name
    that is no address literal is left to the system's own resolver."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme.lower() != "https":
        return "the image road posts only over https"
    host = (parts.hostname or "").strip().rstrip(".").lower()
    if not host or host == "localhost" or host.endswith(".localhost"):
        return "the image road posts to no local host"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return None
    if (
        address.is_private
        or address.is_loopback
        or address.is_reserved
        or address.is_link_local
        or address.is_multicast
        or address.is_unspecified
        or address in _SHARED_ADDRESSES
    ):
        return "the image road posts to no local, private or reserved address"
    return None


def _base_host_fault(url: str) -> str | None:
    """Why the image road may not post to ``url`` although its own address
    rule passes it: the road posts to the host of the model snapshot's
    ``api_base`` and to no other -- one comparison of hosts, with no
    resolver and no spelling of an address that could pass it (F3). The
    address rule stays behind it as the second fence. When the snapshot
    names no readable ``api_base`` -- the empty answer, or the
    ``ConfigError`` of a snapshot that cannot be read -- the image road is
    refused by name (M1): the host is the snapshot's alone to name, and no
    other fence answers for a snapshot that names none."""
    try:
        base = config.api_base()
    except ConfigError:
        return (
            "the image road posts to the host of the model snapshot's api_base, "
            "and the snapshot names none"
        )
    if not base:
        return (
            "the image road posts to the host of the model snapshot's api_base, "
            "and the snapshot names none"
        )
    host = (urllib.parse.urlsplit(url).hostname or "").strip().rstrip(".").lower()
    named = (urllib.parse.urlsplit(base).hostname or "").strip().rstrip(".").lower()
    if host != named:
        return "the image road posts to the host of the model snapshot's api_base and to no other"
    return None


def check_image_endpoint(url: str) -> str:
    """The address of the image road, when it may be posted to. The
    configuration cannot serve a call to one it may not: ``ConfigError``.
    The host must be the host of the snapshot's ``api_base`` -- the one
    address the snapshot was read for (F3); the address rule stands behind
    that. A snapshot that names no readable ``api_base`` names no address
    the road may post to: the fence answers the fault, before any request
    (M1)."""
    fault = _base_host_fault(url) or _endpoint_fault(url)
    if fault is not None:
        raise ConfigError(f"RUNWARE_BASE_URL: {fault}")
    return url


class _CheckedRedirect(urllib.request.HTTPRedirectHandler):
    """The redirects of the road are not followed. ``urlopen`` follows a 30x
    on its own, with no look at the target it was handed -- so a redirect
    would carry the ``Authorization`` header to whatever host the answer
    names (F2). The handler answers ``None`` for every 3xx instead: no hop
    is built, one request is made, and the status is read as one answer of
    the provider -- ``protocol``, of unknown fate. The SDK road's client
    holds the same rule (``follow_redirects=False``)."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes] | None,
        code: int,
        msg: str,
        headers: Message,
        newurl: str,
    ) -> urllib.request.Request | None:
        return None


# One opener for the road: every hop of it goes through the checked
# redirect handler, not through the global ``urlopen``.
_opener = urllib.request.build_opener(_CheckedRedirect)


def _urllib_post(
    url: str, headers: Mapping[str, str], body: bytes, timeout: float
) -> tuple[int, bytes]:
    """The HTTP step as the process makes it: one ``POST`` of
    ``urllib.request``, the status and the body of the answer. A status the
    provider answered with -- any status -- is returned, not raised. The
    step itself refuses a host the road may not post to -- the host of the
    snapshot's ``api_base``, and behind it only https and no local, private
    or reserved address (F3) -- before any request is built, and it follows
    no redirect: every 3xx is one answer to read, opened through the opener
    that does not build a hop."""
    fault = _base_host_fault(url) or _endpoint_fault(url)
    if fault is not None:
        raise ValueError(fault)
    request = urllib.request.Request(url, data=body, headers=dict(headers), method="POST")
    try:
        with _opener.open(request, timeout=timeout) as response:
            return int(response.status), response.read(IMAGE_RESPONSE_MAX_BYTES + 1)
    except urllib.error.HTTPError as error:
        return int(error.code), error.read(IMAGE_RESPONSE_MAX_BYTES + 1)


def _post(
    call: HttpCall, url: str, headers: Mapping[str, str], body: bytes, timeout: float
) -> tuple[int, bytes]:
    """One HTTP step of the transport: the callable, with the faults of the
    network read as categories. Nothing of what the callable saw -- a header,
    a body, an address -- is kept in what is raised."""
    try:
        return call(url, headers, body, timeout)
    except TransportError:
        raise
    except TimeoutError:
        # ``socket.timeout`` is ``TimeoutError``: one category for both.
        raise TransportError(TIMEOUT) from None
    except urllib.error.URLError as error:
        if isinstance(error.reason, TimeoutError):
            raise TransportError(TIMEOUT) from None
        raise TransportError(CONNECTION) from None
    except (OSError, http.client.HTTPException):
        raise TransportError(CONNECTION) from None
    except Exception:
        # (L1) Any other failure of the step -- for example the ValueError
        # of ``http.client.putheader``, whose text would carry the whole
        # header value -- is the category ``connection``, and no raw error
        # is kept as its cause.
        raise TransportError(CONNECTION) from None


def _document(status: int, payload: bytes) -> dict[str, Any]:
    """The provider's answer as an object, when it is one. Anything else --
    a status that is not 2xx, bytes that are not JSON, a list, a number --
    is a form the API does not document. A status the provider answered with
    keeps the wait its body names (its ``retryAfter``), so that the runner
    may honour it."""
    if not 200 <= status < 300:
        raise TransportError(_category(status), retry_after=_body_retry_after(payload))
    if len(payload) > IMAGE_RESPONSE_MAX_BYTES:
        raise TransportError(PROTOCOL)
    try:
        document = json.loads(payload)
    except ValueError:
        raise TransportError(PROTOCOL) from None
    if not isinstance(document, dict):
        raise TransportError(PROTOCOL)
    return document


def _body_retry_after(payload: bytes) -> float | None:
    """The seconds the body of a status answer names: the ``retryAfter`` of
    the first error of the body, when it is a plain number. A body that is
    not read as the API's names no wait."""
    try:
        document = json.loads(payload)
    except ValueError:
        return None
    errors = document.get("errors") if isinstance(document, dict) else None
    if not isinstance(errors, list):
        return None
    for entry in errors:
        if isinstance(entry, Mapping):
            named = _retry_after_of(entry)
            if named is not None:
                return named
    return None


def _retry_after_of(entry: Mapping[str, Any]) -> float | None:
    """The seconds an error of the body names (its ``retryAfter``), when it
    is a plain number."""
    value = entry.get("retryAfter")
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return max(0.0, float(value))


def _error_of(entry: Mapping[str, Any]) -> tuple[str, float | None]:
    """``(category, retry_after)`` of one error of the body. The documented
    catalog is read: an authentication code refuses the credentials, a
    validation code refuses the request, an overload refuses it for now with
    the seconds it names. A code the catalog does not name is a form this
    build does not know."""
    code = entry.get("code")
    if not isinstance(code, str):
        return PROTOCOL, None
    if code in _AUTH_CODES:
        return REFUSED, None
    if code in _OVERLOAD_CODES:
        return RATE_LIMITED, _retry_after_of(entry)
    if code in _BAD_REQUEST_CODES:
        return BAD_REQUEST, None
    return PROTOCOL, None


# Not a category of ``TransportError``: the instruction to the caller that the
# task exists already, and is answered by polling instead of a new submit.
CONFLICT_ALREADY = "conflict_already"


def _entry_of(document: Mapping[str, Any], task_uuid: str) -> tuple[Mapping[str, Any] | None, str]:
    """``(the answer of this task, what to do)`` of one provider body. The
    ``data`` and the ``errors`` are read independently and matched by UUID:
    an answer about another task is a mismatch and is ignored, an error about
    another task is not this task's. What to do is ``ok`` when this task's
    picture is in the body, ``conflict_already`` when the provider says the
    task exists already (the caller polls the original, never submits it
    again), an empty string when the task is still on its way, or the
    category of a failure. A body with neither a ``data`` nor an ``errors``
    list is not a form the API documents."""
    data = document.get("data")
    errors = document.get("errors")
    if not isinstance(data, list) and not isinstance(errors, list):
        raise TransportError(PROTOCOL)
    if isinstance(errors, list):
        for entry in errors:
            if not isinstance(entry, Mapping):
                raise TransportError(PROTOCOL)
            if entry.get("conflictTaskUUID") == task_uuid or (
                entry.get("code") == "conflictTaskUUID" and entry.get("taskUUID") == task_uuid
            ):
                # The task exists already, named by its field or by the code:
                # poll the original, never submit again.
                return None, CONFLICT_ALREADY
            named = entry.get("taskUUID")
            if named is not None and named != task_uuid:
                continue  # an error about another task is not this task's
            code = entry.get("code")
            if (
                named == task_uuid
                and code not in _AUTH_CODES
                and code not in _OVERLOAD_CODES
                and code not in _BAD_REQUEST_CODES
            ):
                # The task was accepted and then failed on the provider's side:
                # whether that work was billed is not known. A code the catalog
                # names is read as what that code says -- an overload with its
                # wait, a refusal, a refused request (M1) -- not as this.
                raise TransportError(SERVER_ERROR)
            category, retry_after = _error_of(entry)
            raise TransportError(category, retry_after=retry_after)
    if isinstance(data, list):
        for entry in data:
            if not isinstance(entry, Mapping):
                raise TransportError(PROTOCOL)
            if entry.get("taskUUID") != task_uuid:
                continue  # an answer about another task: a mismatch, ignored
            if entry.get("status") == "processing":
                return None, ""  # still working: not a failure, poll again
            if entry.get("status") == "error":
                raise TransportError(SERVER_ERROR)
            payload = entry.get("imageBase64Data")
            if isinstance(payload, str) and payload and _BASE64_DATA.fullmatch(payload):
                return entry, "ok"
            if "imageURL" in entry or "imageDataURI" in entry:
                # An address instead of the bytes that were asked for is never
                # followed: no picture is fetched from another host.
                raise TransportError(PROTOCOL)
            raise TransportError(PROTOCOL)
    return None, ""


def _image_response(entry: Mapping[str, Any], duration_ms: int) -> Response:
    """The answer of the image task as a ``Response``: ``content`` is the
    base64 payload that was asked for (``outputType`` ``base64Data``), the
    provider's id of the picture is kept as the request id, and the cost it
    returned (``includeCost``) as the cost -- or None, never a guess. The
    seed it reports is read under the bound the profile asks of a request
    (L5): a whole number from 0 to ``IMAGE_SEED_MAX``, else no seed. The
    bytes are decoded by the caller, which owns the validation of what was
    made."""
    payload = entry.get("imageBase64Data")
    if not isinstance(payload, str) or not _BASE64_DATA.fullmatch(payload):
        raise TransportError(PROTOCOL)
    seed = entry.get("seed")
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= IMAGE_SEED_MAX:
        seed = None
    return Response(
        content=payload,
        finish_reason="stop",
        usage=Usage(),
        provider_request_id=_request_id(entry.get("imageUUID")),
        cost_usd=_cost(entry.get("cost")),
        duration_ms=duration_ms,
        seed=seed,
    )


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
        http: HttpCall | None = None,
        text_timeout: float = TEXT_TIMEOUT_SECONDS,
        vision_timeout: float = VISION_TIMEOUT_SECONDS,
        submit_timeout: float = IMAGE_SUBMIT_TIMEOUT_SECONDS,
        poll_timeout: float = IMAGE_POLL_TIMEOUT_SECONDS,
        poll_deadline: float = IMAGE_POLL_DEADLINE_SECONDS,
        poll_interval: float = IMAGE_POLL_INTERVAL_SECONDS,
    ):
        from django.conf import settings

        self.text_timeout = text_timeout
        self.vision_timeout = vision_timeout
        # The one HTTP step of the image road (PR-22), injectable: a test
        # passes a callable that answers without a network.
        self._http: HttpCall = http if http is not None else _urllib_post
        self.submit_timeout = submit_timeout
        self.poll_timeout = poll_timeout
        self.poll_deadline = poll_deadline
        self.poll_interval = poll_interval
        if client is None:
            if not getattr(settings, "RUNWARE_API_KEY", ""):
                # Refused before the SDK is asked for a client: a live
                # transport is not made without a key.
                raise ConfigError("RUNWARE_API_KEY is not set: the live transport is not made")
            client = OpenAI(
                api_key=settings.RUNWARE_API_KEY,
                base_url=settings.RUNWARE_BASE_URL,
                max_retries=0,
                timeout=max(text_timeout, vision_timeout),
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

    def _bearer(self) -> tuple[Mapping[str, str], str]:
        """The headers and the address of one image request. The key is read
        from the settings here, at call time, and goes to this header alone;
        it is never logged, never put in an exception and never kept on a
        row. Without a key the attempt is refused before any request is
        built."""
        from django.conf import settings

        held = str(getattr(settings, "RUNWARE_API_KEY", "") or "").strip()
        if not held:
            raise TransportError(REFUSED)
        if any(ord(character) < 32 or ord(character) == 127 for character in held):
            raise ConfigError("RUNWARE_API_KEY may not hold a control character")
        base = str(getattr(settings, "RUNWARE_BASE_URL", "") or "").strip()
        if not base:
            raise ConfigError("RUNWARE_BASE_URL is not set: the image road has no address")
        # The address is what the road posts to: only https, and no host the
        # process may not post to -- read before any request is built.
        return (
            {"Authorization": f"Bearer {held}", "Content-Type": "application/json"},
            check_image_endpoint(base),
        )

    def check(self) -> None:
        """(L3) What the road proves before it writes its row: the key and
        the address this transport will read exist, and the address is one
        the process may post to. ``ConfigError`` -- the named refusal --
        before any row is written and before anything is held, so a road
        that cannot be paid or addressed is never an attempt of unknown
        fate. A blank key is that named refusal (M2): the key is read once,
        in ``_bearer``, and the raw refusal of an attempt never leaves this
        proof."""
        try:
            self._bearer()
        except TransportError as error:
            # (M2) The one refusal ``_bearer`` can raise is a blank key: a
            # paid road without a credential is refused by name here, and
            # inside an attempt the blank key stays what it is.
            if error.category == REFUSED:
                raise ConfigError(
                    "RUNWARE_API_KEY is not set: the image road has no credential"
                ) from None
            raise

    def infer_image(self, request: ImageRequest) -> Response:
        """One image attempt (spec/07, the graphic transport): one validated
        task, one submit, and the polling of its UUID until the picture is
        there or the deadline has passed. A task still processing is not a
        failure. Raises ``TransportError``; nothing of the provider's body,
        headers or address leaves this method."""
        from travelbook.jobs import clock

        problems = image_request_problems(request)
        if problems:
            # Refused before anything is built, let alone sent.
            raise TransportError(BAD_REQUEST, _BAD_IMAGE_REQUEST)
        headers, url = self._bearer()
        started = time.monotonic()
        body = json.dumps([image_task(request)]).encode("utf-8")
        task_uuid = str(request.task_uuid)
        status, payload = _post(self._http, url, headers, body, self.submit_timeout)
        entry, _what = _entry_of(_document(status, payload), task_uuid)
        if entry is None:
            # ``deliveryMethod`` is async: the submit answers no picture. The
            # task is polled under the UUID that named it from the start; a
            # conflict says it exists already and is polled the same way --
            # never submitted a second time. The task was accepted: nothing
            # "not run" escapes the polling now. A poll that cannot finish,
            # whatever it answers with -- a rate limit, a refusal of the
            # credentials, a refusal of the request -- leaves the fate of the
            # task unknown, named by the deadline's category.
            try:
                entry = self._poll(url, headers, task_uuid, clock)
            except TransportError as error:
                if error.category in NOT_RUN:
                    raise TransportError(
                        TIMEOUT, provider_request_id=error.provider_request_id
                    ) from None
                raise
        return _image_response(entry, int((time.monotonic() - started) * 1000))

    def _poll(
        self, url: str, headers: Mapping[str, str], task_uuid: str, clock: Any
    ) -> Mapping[str, Any]:
        """The poll loop: ``getResponse`` under the one UUID, a bounded
        backoff with jitter between polls, a deadline over all of them. A
        poll request that fails as a request is retried a few times before
        the attempt ends; a task that is still processing is not a failure
        and is polled again until the deadline."""
        deadline = time.monotonic() + self.poll_deadline
        delay = self.poll_interval
        failures = 0
        while True:
            # (L1) The one bound: every wait and every request takes at most
            # what is left of the deadline, so the polling never runs past
            # it -- the time the limiter and the recovery count is the time
            # the attempt takes.
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                # The deadline has passed with the task unfinished: the fate
                # of the generation is left unknown, never resubmitted.
                raise TransportError(TIMEOUT) from None
            # The jitter of a wait comes from the runner's source, so that
            # two workers do not poll in one rhythm.
            time.sleep(min(clock.uniform(delay * 2 / 3, delay * 4 / 3), remaining))
            delay = min(delay * 2, IMAGE_POLL_INTERVAL_MAX_SECONDS)
            body = json.dumps([{"taskType": "getResponse", "taskUUID": task_uuid}]).encode("utf-8")
            left = deadline - time.monotonic()
            if left <= 0:
                raise TransportError(TIMEOUT) from None
            try:
                # Only a poll that fails as a request is retried; an answer
                # of the body -- a task that failed, a form not documented --
                # is what the task said, and is never retried.
                status, payload = _post(
                    self._http, url, headers, body, min(self.poll_timeout, left)
                )
                document = _document(status, payload)
            except TransportError:
                failures += 1
                if time.monotonic() >= deadline:
                    # The failures of the polls do not outlive the deadline of
                    # the attempt (L4): past it the task is left unknown.
                    raise TransportError(TIMEOUT) from None
                if failures >= IMAGE_POLL_MAX_FAILURES:
                    raise
                continue  # the poll failed, not the task: ask again
            failures = 0
            entry, _what = _entry_of(document, task_uuid)
            if entry is not None:
                return entry
            # Nothing about this task yet, or the conflict of a submit that
            # was answered: both are answered by the next poll, bounded by
            # what is left of the deadline.

    def poll_image(self, task_uuid: UUID | str) -> Response:
        """The answer of a task that was submitted already, polled under the
        UUID its row keeps (PR-22, the recovery of a delivery whose worker
        died between the start and the settle): ``getResponse`` only, never
        a submit. Raises ``TransportError`` -- of unknown fate -- when the
        poll cannot settle the task within the deadline."""
        from travelbook.jobs import clock

        headers, url = self._bearer()
        started = time.monotonic()
        entry = self._poll(url, headers, str(task_uuid), clock)
        return _image_response(entry, int((time.monotonic() - started) * 1000))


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
        """The image call of PR-22, answered from the fixtures: the same
        selection as ``complete`` -- the request's fingerprint first, then a
        fixture of the operation taken in order (an ``ImageRequest`` names no
        selector). When none fits, ``no_fixture``: it never invents an
        answer, and it opens no socket."""
        found = self._by_fingerprint.get((request.operation, request.fingerprint))
        if found is None:
            queue = self._queued.get(request.operation)
            if queue:
                found = queue.popleft()
        if found is None:
            raise TransportError(NO_FIXTURE)
        response = found.response()
        if not found.provider_request_id and not found.fingerprint:
            response = replace(
                response, provider_request_id=FIXTURE_PREFIX + request.fingerprint[:12]
            )
        return response


__all__ = [
    "CATEGORIES",
    "CONFLICT_ALREADY",
    "FIXTURE_PREFIX",
    "FLUX_AIR",
    "FLUX_MAX_REFERENCES",
    "FLUX_SIDE_MAX",
    "FLUX_SIDE_MIN",
    "FLUX_SIDE_MULTIPLE",
    "FLUX_STEPS",
    "IMAGE_AIRS",
    "IMAGE_RESPONSE_MAX_BYTES",
    "IMAGE_TYPES",
    "MESSAGES",
    "NOT_RUN",
    "OVERLOADED",
    "QWEN_AIR",
    "QWEN_ASPECT_LIMIT",
    "QWEN_MAX_MEGAPIXELS",
    "QWEN_MAX_REFERENCES",
    "QWEN_MIN_MEGAPIXELS",
    "QWEN_SIDE_MAX",
    "QWEN_SIDE_MIN",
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
    "image_request_problems",
    "image_task",
    "load_fixtures",
    "messages",
]
