"""Runware chat/vision wire protocol; no retries, logging or implicit spend.

This is the PR-06 transport, not the Completer service. The PR-07 budget
ledger must authorize each dispatch; no live application entry point is
wired until that ledger is implemented. Failed outputs retain usage metadata.
"""

from __future__ import annotations

import base64
import io
import json
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from http.client import HTTPSConnection
from time import monotonic
from typing import Any

from PIL import Image as PILImage
from PIL import UnidentifiedImageError

from travelbook.contracts.loader import schema_problems
from travelbook.contracts.parsing import NotAnObject, parse_output
from travelbook.gateway.interface import Image, Prompt, Validator

BASE_URL = "https://api.runware.ai/v1"
OPERATIONS = frozenset({"l1", "l2", "l3", "l4", "l5_plan", "l5_write", "l5_review"})
MEDIA_FORMATS = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}
MAX_PROXY_BYTES = 8 * 1024 * 1024
MAX_PROXY_PIXELS = 16_000_000


@dataclass(frozen=True, slots=True)
class Route:
    model: str
    operation: str
    output_limit: int
    limit_field: str
    verified: bool = False
    cost_path: tuple[str, ...] = ()  # Only an explicitly verified USD response field.


@dataclass(frozen=True, slots=True)
class Receipt:
    provider_id: str | None
    model: str | None
    finish_reason: str | None
    usage: Mapping[str, int]
    cost_usd: Decimal | None
    text: str | None = field(repr=False)
    tool_call: bool = False


class TransportError(Exception):
    """Safe machine-readable error; never contains payloads or credentials."""

    def __init__(self, code: str, *, uncertain: bool = False, receipt: Receipt | None = None):
        super().__init__(code)
        self.code = code
        self.uncertain = uncertain
        self.receipt = receipt


def _proxy_uri(image: Image) -> str:
    """Decode the private proxy again and serialize only pixels, never EXIF."""
    expected = MEDIA_FORMATS.get(image.media_type)
    if not expected or not image.data or len(image.data) > MAX_PROXY_BYTES:
        raise TransportError("invalid_proxy")
    try:
        with PILImage.open(io.BytesIO(image.data)) as source:
            if (
                source.format != expected
                or source.width * source.height > MAX_PROXY_PIXELS
                or getattr(source, "n_frames", 1) != 1
                or source.getexif().get(274, 1) != 1
            ):
                raise TransportError("invalid_proxy")
            source.load()
            clean = PILImage.new("RGB", source.size)
            clean.paste(source.convert("RGB"))
            output = io.BytesIO()
            clean.save(output, format="JPEG", quality=90)
    except (OSError, ValueError, UnidentifiedImageError, PILImage.DecompressionBombError):
        raise TransportError("invalid_proxy") from None
    if output.tell() > MAX_PROXY_BYTES:
        raise TransportError("invalid_proxy")
    encoded = base64.b64encode(output.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


def payload(prompt: Prompt, route: Route) -> dict[str, Any]:
    """Use only explicitly supported request fields; JSON remains local."""
    if (
        prompt.operation not in OPERATIONS
        or route.operation != prompt.operation
        or not route.model
        or route.limit_field not in {"max_tokens", "max_completion_tokens"}
        or type(route.output_limit) is not int
        or route.output_limit <= 0
    ):
        raise TransportError("invalid_route")
    if len(prompt.images) != (1 if prompt.operation == "l1" else 0):
        raise TransportError("invalid_image_count")
    content: str | list[dict[str, Any]] = prompt.user
    if prompt.images:
        content = [
            {"type": "text", "text": prompt.user},
            {"type": "image_url", "image_url": {"url": _proxy_uri(prompt.images[0])}},
        ]
    return {
        "model": route.model,
        "messages": [
            {"role": "system", "content": prompt.system},
            {"role": "user", "content": content},
        ],
        route.limit_field: route.output_limit,
        "stream": False,
    }


def _object(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _cost(data: Mapping[str, Any], path: tuple[str, ...]) -> Decimal | None:
    if not path:
        return None
    value: Any = data
    for part in path:
        value = _object(value).get(part)
    if isinstance(value, bool) or not isinstance(value, str | int | float | Decimal):
        return None
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return None
    return amount if amount.is_finite() and amount >= 0 else None


def receipt(data: Mapping[str, Any], route: Route) -> Receipt:
    counts = _object(data.get("usage"))
    usage = {
        key: counts[key]
        for key in ("prompt_tokens", "completion_tokens", "total_tokens")
        if type(counts.get(key)) is int and counts[key] >= 0
    }
    details = _object(counts.get("completion_tokens_details"))
    reasoning = details.get("reasoning_tokens")
    if type(reasoning) is int and reasoning >= 0:
        usage["reasoning_tokens"] = reasoning  # Already included in completion tokens.
    choices = data.get("choices")
    choice = _object(choices[0]) if isinstance(choices, list) and len(choices) == 1 else {}
    message = _object(choice.get("message"))
    return Receipt(
        provider_id=_text(data.get("id")),
        model=_text(data.get("model")),
        finish_reason=_text(choice.get("finish_reason")),
        usage=usage,
        cost_usd=_cost(data, route.cost_path),
        text=_text(message.get("content")),
        tool_call=bool(message.get("tool_calls") or message.get("function_call")),
    )


def decode(result: Receipt, schema: str, validate: Validator | None = None) -> dict[str, Any]:
    """Strict schema/semantic validation; repair is the caller's responsibility."""
    if result.finish_reason != "stop" or result.tool_call or not result.text:
        raise TransportError("incomplete_output", receipt=result)
    try:
        data = parse_output(result.text)
    except NotAnObject:
        raise TransportError("invalid_json", receipt=result) from None
    if schema_problems(schema, data):
        raise TransportError("schema_violation", receipt=result)
    if validate is not None and list(validate(data)):
        raise TransportError("semantic_violation", receipt=result)
    return data


# The HTTP sender is injected for tests. The production factory is deliberately not
# imported from application services until PR-07 can reserve a real attempt.
Send = Callable[[dict[str, Any]], Mapping[str, Any]]
Authorize = Callable[[Prompt, Route], None]


def dispatch(prompt: Prompt, route: Route, *, authorize: Authorize, send: Send) -> Receipt:
    if not route.verified:
        raise TransportError("unverified_route")
    request = payload(prompt, route)
    authorize(prompt, route)  # Must atomically reserve or raise; no network before this.
    try:
        data = send(request)
    except Exception as error:
        status = getattr(error, "status_code", None)
        if status == 429:
            code = "rate_limited"
        elif isinstance(status, int) and 400 <= status < 500:
            code = "provider_rejected"
        elif isinstance(status, int) and status >= 500:
            code = "provider_unavailable"
        else:
            code = "unknown_outcome"
        # Even HTTP errors are conservatively held until billing is reconciled.
        raise TransportError(code, uncertain=True) from None
    if not isinstance(data, Mapping):
        raise TransportError("invalid_envelope", uncertain=True)
    return receipt(data, route)


class WireError(Exception):
    def __init__(self, status_code: int | None = None):
        super().__init__("Runware request failed")
        self.status_code = status_code


class HTTPSClient:
    """Fixed-origin TLS client. No redirect, proxy, SDK retry or connection reuse."""

    connect_timeout = 10.0
    read_timeout = 90.0
    response_limit = 32 * 1024 * 1024

    def __init__(self, connection_factory=HTTPSConnection):
        self.connection_factory = connection_factory

    def post(self, request, api_key):
        body = json.dumps(request, ensure_ascii=True, allow_nan=False).encode("utf-8")
        with closing(
            self.connection_factory("api.runware.ai", timeout=self.connect_timeout)
        ) as connection:
            connection.connect()
            connection.sock.settimeout(self.read_timeout)
            deadline = monotonic() + self.read_timeout
            connection.request(
                "POST",
                "/v1/chat/completions",
                body=body,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                },
            )
            with closing(connection.getresponse()) as response:
                if response.status != 200:
                    raise WireError(response.status)
                result = bytearray()
                while True:
                    if monotonic() >= deadline:
                        raise TimeoutError("Response deadline exceeded.")
                    chunk = response.read1(min(65536, self.response_limit + 1 - len(result)))
                    if not chunk:
                        break
                    result.extend(chunk)
                    if len(result) > self.response_limit:
                        raise WireError()
            return parse_output(bytes(result))


def http_sender(client: HTTPSClient, api_key: str) -> Send:
    """The private gateway transport, only wired after budget enforcement."""
    if not api_key:
        raise TransportError("missing_key")

    def send(request: dict[str, Any]) -> Mapping[str, Any]:
        return client.post(request, api_key)

    return send


def make_client() -> HTTPSClient:
    """Construct a client without network access until dispatch."""
    return HTTPSClient()
