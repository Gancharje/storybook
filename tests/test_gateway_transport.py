"""The gateway's transports (PR-06): the live one over the real SDK with no
network, and the offline adapter.

``RunwareTransport`` is tested against the real ``openai`` client whose HTTP
layer is replaced by a mock transport: the SDK serialises what the transport
hands it, parses the answer and raises its own errors, and nothing opens a
socket. A mock here is never live evidence: it shows what would be sent and
how what comes back is classified.
"""

import base64
import json
import logging
import urllib.request
import uuid
from decimal import Decimal
from email.message import Message
from email.utils import format_datetime
from pathlib import Path
from types import SimpleNamespace

import httpx2
import openai
import pytest
from django.test import override_settings

from travelbook.gateway import transport
from travelbook.gateway.interface import Image
from travelbook.gateway.models import ErrorCategory
from travelbook.gateway.transport import (
    Fixture,
    FixtureTransport,
    ImageRequest,
    Request,
    RunwareTransport,
    TransportError,
    Usage,
    data_uri,
    fingerprint,
    load_fixtures,
    messages,
)

ANSWERS = Path(__file__).resolve().parent / "fixtures" / "gateway" / "answers"

# A stand-in for the provider credential in tests: constant, uniform, not a key.
STAND_IN_KEY = "stand-in-" + "x" * 24
BASE = "https://provider.invalid/v1"
# The address the HTTP step of the image road may post to (F3): the host of
# the snapshot's api_base. The step is exercised directly, with its opener
# replaced, so nothing opens a socket to it.
ROAD_BASE = "https://api.runware.ai/v1"
# What the provider's error body says: it must never reach an error's text.
BODY = "PROVIDER-BODY-SECRET do not show"

JPEG = Image(data=b"\xff\xd8\xff\xe0 synthetic-jpeg-bytes", media_type="image/jpeg")
PNG = Image(data=b"\x89PNG\r\n\x1a\n synthetic-png-bytes", media_type="image/png")
WEBP = Image(data=b"RIFF\x18\x00\x00\x00WEBPsynthetic-webp-bytes", media_type="image/webp")


def past_date() -> str:
    """An HTTP date long past: the wait it names is none."""
    from datetime import UTC, datetime

    return format_datetime(datetime(2020, 1, 1, tzinfo=UTC))


class Scripted:
    """A transport with a script: what to answer or to raise, call by call.
    It records every request it is asked."""

    def __init__(self, *script):
        self.script = list(script)
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        step = self.script.pop(0)
        if isinstance(step, BaseException):
            raise step
        return step

    def infer_image(self, request):
        raise NotImplementedError("written in PR-22")


def answer(content, *, finish_reason="stop", usage=None, **fields):
    """One ``Response`` as a transport returns it."""
    return transport.Response(
        content=content,
        finish_reason=finish_reason,
        usage=usage or Usage(),
        **{"provider_request_id": "chatcmpl-synthetic", **fields},
    )


def completion(content, *, finish_reason="stop", usage=None, extra=None):
    """The JSON body of a chat completion, as the provider sends it."""
    body = {
        "id": "chatcmpl-synthetic",
        "object": "chat.completion",
        "created": 1,
        "model": "deepseek:v4@flash",
        "choices": [
            {
                "index": 0,
                "finish_reason": finish_reason,
                "message": {"role": "assistant", "content": content},
            }
        ],
    }
    if usage is not None:
        body["usage"] = usage
    body.update(extra or {})
    return body


class Provider:
    """The provider's HTTP side, scripted: a list of ``httpx2.Response`` or
    exceptions, answered in order. It counts what it was asked."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.asked = []

    def __call__(self, request):
        self.asked.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return reply


def mock_http(provider):
    """An HTTP client whose transport is the scripted provider: no socket."""
    return openai.DefaultHttpxClient(transport=httpx2.MockTransport(provider))


def sdk_client(provider):
    """The real SDK client over the mock HTTP transport."""
    return openai.OpenAI(
        api_key=STAND_IN_KEY,
        base_url=BASE,
        max_retries=0,
        timeout=5.0,
        http_client=mock_http(provider),
    )


def live(provider):
    return RunwareTransport(client=sdk_client(provider))


def refused(status, *, headers=None):
    """An error answer of the provider, with a body that must not leak."""
    return httpx2.Response(
        status,
        headers=headers or {},
        json={"error": {"message": BODY, "type": "invalid_request_error", "code": "x"}},
        request=httpx2.Request("POST", BASE + "/chat/completions"),
    )


def sent(provider, index=0):
    return json.loads(provider.asked[index].content)


TEXT = Request(
    "deepseek:v4@flash",
    tuple(messages("Return JSON.", "Synthetic: return an object.")),
    max_output_tokens=500,
    operation="l5_review",
)
VISION = Request(
    "google:gemma@4-31b",
    tuple(messages("Return JSON.", "Describe the picture.", (JPEG,))),
    max_output_tokens=500,
    operation="l1",
)

# --- What is sent -------------------------------------------------------------------------


def test_the_client_is_made_from_the_settings_without_the_sdk_retries(monkeypatch):
    seen = {}

    class Client:
        def __init__(self, **kwargs):
            seen.update(kwargs)

    monkeypatch.setattr(transport, "OpenAI", Client)
    with override_settings(RUNWARE_API_KEY=STAND_IN_KEY, RUNWARE_BASE_URL=BASE):
        RunwareTransport()
    assert seen == {
        "api_key": STAND_IN_KEY,
        "base_url": BASE,
        "max_retries": 0,
        "timeout": transport.VISION_TIMEOUT_SECONDS,
        "http_client": seen["http_client"],  # made by the transport, once
    }
    assert seen["http_client"].follow_redirects is False  # a 3xx is an answer, not a request


def test_one_client_is_made_for_a_transport_not_one_a_call(monkeypatch):
    """The HTTP client of the SDK is made once, when the transport is made --
    never once a call. A process keeps one completer; a completer keeps one
    transport; a transport keeps one client."""
    clients = []
    real_http = openai.DefaultHttpxClient
    provider = Provider(
        httpx2.Response(200, json=completion("{}")),
        httpx2.Response(200, json=completion("{}")),
    )

    def a_client(**kwargs):
        made = real_http(transport=httpx2.MockTransport(provider), **kwargs)
        clients.append(made)
        return made

    monkeypatch.setattr(transport, "DefaultHttpxClient", a_client)
    monkeypatch.setattr(transport, "OpenAI", openai.OpenAI)
    with override_settings(RUNWARE_API_KEY=STAND_IN_KEY, RUNWARE_BASE_URL=BASE):
        made = RunwareTransport()
    made.complete(TEXT)
    made.complete(TEXT)
    assert len(provider.asked) == 2  # two calls, both through the one client
    assert len(clients) == 1  # made once, when the transport was made


def test_no_live_transport_is_made_without_a_key(monkeypatch):
    def forbidden(**kwargs):
        raise AssertionError("the SDK was asked for a client")

    monkeypatch.setattr(transport, "OpenAI", forbidden)
    with (
        override_settings(RUNWARE_API_KEY=""),
        pytest.raises(transport.ConfigError, match="RUNWARE_API_KEY"),
    ):
        RunwareTransport()


def test_a_text_call_sends_the_documented_names_and_nothing_else():
    provider = Provider(httpx2.Response(200, json=completion('{"ok": true}')))
    response = live(provider).complete(TEXT)

    assert sent(provider) == {
        "model": "deepseek:v4@flash",
        "messages": [
            {"role": "system", "content": "Return JSON."},
            {"role": "user", "content": "Synthetic: return an object."},
        ],
        "stream": False,
        "max_completion_tokens": 500,
    }
    assert provider.asked[0].url.path == "/v1/chat/completions"
    assert provider.asked[0].method == "POST"
    assert response.content == '{"ok": true}'
    assert response.finish_reason == "stop"
    assert response.provider_request_id == "chatcmpl-synthetic"


def test_no_response_format_is_sent_unless_one_is_given():
    plain = Provider(httpx2.Response(200, json=completion("{}")))
    live(plain).complete(TEXT)
    assert "response_format" not in sent(plain)

    with_format = Request(
        "deepseek:v4@flash",
        TEXT.messages,
        max_output_tokens=16,
        response_format={"type": "json_object"},
    )
    asking = Provider(httpx2.Response(200, json=completion("{}")))
    live(asking).complete(with_format)
    assert sent(asking)["response_format"] == {"type": "json_object"}


def test_a_vision_call_carries_the_picture_as_one_data_uri():
    provider = Provider(httpx2.Response(200, json=completion('{"seen": true}')))
    live(provider).complete(VISION)

    body = sent(provider)
    system, user = body["messages"]
    assert system == {"role": "system", "content": "Return JSON."}
    assert user["role"] == "user"
    text, picture = user["content"]
    assert text == {"type": "text", "text": "Describe the picture."}
    assert picture["type"] == "image_url"
    url = picture["image_url"]["url"]
    # Made of the bytes and the media type the caller gave, and nothing else.
    assert url == data_uri(JPEG)
    assert url.startswith("data:image/jpeg;base64,")
    assert base64.b64decode(url.split(",", 1)[1], validate=True) == JPEG.data
    assert len(user["content"]) == 2
    # No address and no path anywhere in the request.
    serialized = json.dumps(body)
    assert "http://" not in serialized and "https://" not in serialized
    assert "private-media" not in serialized and ".jpg" not in serialized


def test_an_address_or_a_path_is_never_sent_as_a_picture():
    provider = Provider(httpx2.Response(200, json=completion("{}")))
    for url in (
        "https://cdn.example/secret.jpg",
        "file:///private-media/proxy.jpg",
        "/var/proxy.jpg",
    ):
        request = Request(
            "google:gemma@4-31b",
            (
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "x"},
                        {"type": "image_url", "image_url": {"url": url}},
                    ],
                },
            ),
            operation="l1",
        )
        with pytest.raises(ValueError, match="never an address and never a path"):
            live(provider).complete(request)
    assert provider.asked == []  # refused before anything was sent


def test_a_picture_that_is_not_a_jpeg_png_or_webp_makes_no_data_uri():
    for media_type in ("image/svg+xml", "image/gif", "text/html"):
        with pytest.raises(ValueError, match="JPEG, a PNG or a WebP"):
            data_uri(Image(data=b"<svg/>", media_type=media_type))
    with pytest.raises(ValueError, match="holds bytes"):
        data_uri(Image(data=b"", media_type="image/png"))
    assert data_uri(PNG).startswith("data:image/png;base64,")


def test_the_bytes_are_what_the_media_type_claims():
    """The picture is checked before it is forwarded: its first bytes are
    read, and a type claimed over other bytes is refused."""
    for wrong in (
        Image(data=b"\x89PNG\r\n\x1a\n not really", media_type="image/jpeg"),
        Image(data=b"\xff\xd8\xff\xe0 not really", media_type="image/png"),
        Image(data=b"RIFFxxxxJPEI not really", media_type="image/webp"),
        Image(data=b"GIF89a not really", media_type="image/webp"),
    ):
        with pytest.raises(ValueError, match=r"holds (JPEG|PNG|WebP) bytes"):
            data_uri(wrong)
    for right in (JPEG, PNG, WEBP):
        assert data_uri(right).startswith(f"data:{right.media_type};base64,")


def test_a_picture_above_the_byte_cap_is_refused(settings):
    settings.MAX_IMAGE_BYTES = 8
    with pytest.raises(ValueError, match="byte"):
        data_uri(Image(data=b"\x89PNG\r\n\x1a\n way too many bytes", media_type="image/png"))


def test_the_vision_call_has_its_own_timeout():
    seen = {}

    class Completions:
        def create(self, **kwargs):
            seen.update(kwargs)
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(content="{}", tool_calls=None), finish_reason="stop"
                    )
                ],
                usage=None,
                id="chatcmpl-synthetic",
            )

    class Client:
        chat = SimpleNamespace(completions=Completions())

    made = RunwareTransport(client=Client())
    made.complete(TEXT)
    # The bound of the handoff, sent with the call: a text call takes 60
    # seconds (spec/00), not the vision bound.
    assert seen["timeout"] == transport.TEXT_TIMEOUT_SECONDS == 60.0
    made.complete(VISION)
    assert seen["timeout"] == transport.VISION_TIMEOUT_SECONDS == 90.0


def test_a_redirect_is_an_answer_not_a_second_request(monkeypatch):
    """The client follows no redirect: a 3xx is not a second request of the
    provider. The SDK raises its status error for it, and the gateway reads
    it as ``protocol`` -- exactly one request was made, nothing followed."""
    provider = Provider(refused(307))
    monkeypatch.setattr(
        transport,
        "DefaultHttpxClient",
        lambda **kwargs: openai.DefaultHttpxClient(
            transport=httpx2.MockTransport(provider), **kwargs
        ),
    )
    monkeypatch.setattr(transport, "OpenAI", openai.OpenAI)
    with override_settings(RUNWARE_API_KEY=STAND_IN_KEY, RUNWARE_BASE_URL=BASE):
        made = RunwareTransport()  # the client the transport makes itself
    with pytest.raises(TransportError) as caught:
        made.complete(TEXT)
    assert caught.value.category == "protocol"  # an answer the API does not document
    assert len(provider.asked) == 1  # nothing was followed


# --- The HTTP step of the image road: every hop asked the address rule ----------------------


class _RedirectAnswer:
    """The provider's first answer as a 302 to ``location``: the shapes the
    redirect machinery of ``urllib`` reads from a response, nothing more."""

    def __init__(self, url: str, location: str):
        headers = Message()
        headers["Location"] = location
        self.url = url
        self.code = 302
        self.msg = "Found"
        self._headers = headers

    def info(self) -> Message:
        return self._headers

    def read(self, amount: int = -1) -> bytes:
        return b""

    def close(self) -> None:
        pass


class _RoadThatRedirects(urllib.request.BaseHandler):
    """A stand-in for the road itself: it records every request it is asked
    and answers each with the same 302 to ``location``."""

    def __init__(self, location: str):
        self.location = location
        self.asked: list[str] = []

    def default_open(self, req: urllib.request.Request) -> _RedirectAnswer:
        self.asked.append(req.full_url)
        return _RedirectAnswer(req.full_url, self.location)


def _redirect_opener(location: str) -> tuple[urllib.request.OpenerDirector, _RoadThatRedirects]:
    """One opener of the test: the scripted road, the processor that hands a
    non-2xx answer to the error handlers, the transport's redirect handler,
    and the default error handler ``build_opener`` itself adds -- the chain a
    redirect runs through, with no socket in it."""
    road = _RoadThatRedirects(location)
    opener = urllib.request.OpenerDirector()
    opener.add_handler(urllib.request.HTTPErrorProcessor())
    opener.add_handler(road)
    opener.add_handler(transport._CheckedRedirect())
    opener.add_handler(urllib.request.HTTPDefaultErrorHandler())
    return opener, road


def test_a_redirect_is_an_answer_not_a_hop(monkeypatch):
    """F2: no redirect is followed. The handler answers ``None`` for every
    3xx, so the status is read as one answer of the provider -- ``protocol``,
    of unknown fate -- and the road makes one request only: the key never
    travels to whatever host the answer names. This replaces the round's old
    pin, which held that a redirect to a foreign host is followed."""
    opener, road = _redirect_opener("https://mirror.provider.invalid/v1")
    monkeypatch.setattr(transport, "_opener", opener)
    status, body = transport._urllib_post(ROAD_BASE, {}, b"{}", 7.0)
    assert (status, body) == (302, b"")
    assert road.asked == [ROAD_BASE]  # one request only; no hop was built
    with pytest.raises(TransportError) as ended:
        transport._document(status, body)
    assert ended.value.category == "protocol"


def test_the_http_step_opens_with_the_checked_opener_not_the_global_urlopen(monkeypatch):
    """The step that posts opens with the module's own opener -- and the
    pin is on the REAL one: the opener the module built itself carries the
    checked redirect handler, whose every 3xx is an answer and never a hop
    (L4), and no handler of its chain is a redirect handler that follows:
    an ``HTTPRedirectHandler`` of the chain is the checked one alone. The
    step never opens with the global ``urllib.request.urlopen``."""
    # (made exact) The module's own opener, as it stands before any swap.
    handlers = [
        handler
        for handler in transport._opener.handlers
        if isinstance(handler, transport._CheckedRedirect)
    ]
    assert handlers, "the module's own opener must hold the checked redirect handler"
    # L4: every redirect handler the chain holds is the checked one -- a
    # handler that would build a hop would make the key travel to whatever
    # host the answer names. The pin is on the real opener: a handler
    # removed from it fails the assertion above, one that follows fails this.
    assert all(
        isinstance(handler, transport._CheckedRedirect)
        for handler in transport._opener.handlers
        if isinstance(handler, urllib.request.HTTPRedirectHandler)
    ), "no handler of the module's own opener may follow a redirect"

    class Answer:
        status = 200

        def read(self, amount: int) -> bytes:
            return b"{}"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    asked: list[tuple[str, float]] = []

    class Opener:
        def open(self, request, timeout=None):
            asked.append((request.full_url, timeout))
            return Answer()

    def no_global_urlopen(*args, **kwargs):
        raise AssertionError("the transport must open with its own opener, not the global urlopen")

    monkeypatch.setattr(transport, "_opener", Opener())
    monkeypatch.setattr(urllib.request, "urlopen", no_global_urlopen)
    status, body = transport._urllib_post(ROAD_BASE, {}, b"{}", 7.0)
    assert (status, body) == (200, b"{}")
    assert asked == [(ROAD_BASE, 7.0)]  # the opener was the one asked, with the timeout


# --- How what comes back is classified -----------------------------------------------------


@pytest.mark.parametrize(
    ("reply", "category", "retry_after"),
    [
        (refused(429, headers={"retry-after": "7"}), "rate_limited", 7.0),
        (refused(429, headers={"Retry-After": "HTTP/1.1 400 Bad Request"}), "rate_limited", None),
        (refused(429), "rate_limited", None),
        # A wait that is not a finite number names no wait at all.
        (refused(429, headers={"retry-after": "inf"}), "rate_limited", None),
        (refused(429, headers={"retry-after": "1e400"}), "rate_limited", None),
        # A date in the past asks to wait no time; a large wait is kept as
        # it was given (the runner caps what it waits).
        (refused(429, headers={"retry-after": past_date()}), "rate_limited", 0.0),
        (refused(429, headers={"retry-after": "100000"}), "rate_limited", 100000.0),
        (refused(503, headers={"retry-after": "3"}), "overloaded", 3.0),
        (refused(503), "overloaded", None),
        (refused(500), "server_error", None),
        (refused(502), "server_error", None),
        (refused(504), "server_error", None),
        (refused(408), "timeout", None),
        (refused(401, headers={"x-request-id": "req_abc123"}), "refused", None),
        (refused(403), "refused", None),
        (refused(400), "bad_request", None),
        (refused(404), "bad_request", None),
        (refused(422), "bad_request", None),
        (httpx2.Response(200, json={"not": "a completion"}), "protocol", None),
        (httpx2.Response(200, json=completion("x", extra={"choices": []})), "protocol", None),
    ],
)
def test_every_failure_is_one_attempt_with_a_safe_category(reply, category, retry_after):
    provider = Provider(reply, httpx2.Response(200, json=completion("unused")))
    with pytest.raises(TransportError) as caught:
        live(provider).complete(TEXT)

    error = caught.value
    assert error.category == category
    assert error.retry_after == retry_after
    assert error.args == (transport.MESSAGES[category],)
    # One attempt: the second scripted reply was never taken.
    assert len(provider.asked) == 1
    # Nothing of the provider's answer or of the key is in the text.
    assert BODY not in str(error) and STAND_IN_KEY not in str(error)
    # The SDK's exception -- body and headers -- is not shown as the cause.
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None or caught.value.__suppress_context__ is True
    assert category in ErrorCategory.values


def test_the_provider_s_request_id_is_kept_and_a_malformed_one_is_dropped():
    error = TransportError("refused", provider_request_id="req_abc-123")
    assert error.provider_request_id == "req_abc-123"
    assert (
        TransportError("timeout", provider_request_id="a b\nheader: value").provider_request_id
        == ""
    )
    assert TransportError("timeout", provider_request_id="x" * 500).provider_request_id == ""


def test_a_timeout_and_a_lost_connection_are_of_unknown_fate():
    for lost, category in (
        (httpx2.ReadTimeout("read timed out " + BODY), "timeout"),
        (httpx2.ConnectError("refused " + BODY), "connection"),
        (httpx2.RemoteProtocolError("cut " + BODY), "connection"),
    ):
        provider = Provider(lost)
        with pytest.raises(TransportError) as caught:
            live(provider).complete(TEXT)
        assert caught.value.category == category
        assert BODY not in str(caught.value)
        assert len(provider.asked) == 1


def test_the_sdk_s_own_retries_are_off_even_on_a_429(monkeypatch):
    provider = Provider(*(refused(429, headers={"retry-after": "0"}) for _ in range(4)))
    monkeypatch.setattr(
        transport,
        "DefaultHttpxClient",
        lambda **kwargs: openai.DefaultHttpxClient(
            transport=httpx2.MockTransport(provider), **kwargs
        ),
    )
    monkeypatch.setattr(transport, "OpenAI", openai.OpenAI)
    with override_settings(RUNWARE_API_KEY=STAND_IN_KEY, RUNWARE_BASE_URL=BASE):
        made = RunwareTransport()  # the client is made by the transport itself
    with pytest.raises(TransportError):
        made.complete(TEXT)
    assert len(provider.asked) == 1


# --- What the answer holds -----------------------------------------------------------------


def usage(prompt, completion_tokens, reasoning=None):
    body = {
        "prompt_tokens": prompt,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt + completion_tokens,
    }
    if reasoning is not None:
        body["completion_tokens_details"] = {"reasoning_tokens": reasoning}
    return body


def test_the_usage_is_read_as_reported_with_reasoning_apart():
    body = completion("{}", usage=usage(12, 800, 300))
    response = live(Provider(httpx2.Response(200, json=body))).complete(TEXT)
    # Reasoning tokens are counted in the completion usage by the API; the
    # transport reports both and adds nothing.
    assert response.usage == Usage(input_tokens=12, output_tokens=800, reasoning_tokens=300)
    assert response.usage.as_json() == {
        "input_tokens": 12,
        "output_tokens": 800,
        "reasoning_tokens": 300,
    }


def test_usage_that_is_missing_or_partial_is_none_never_zero():
    none_at_all = live(Provider(httpx2.Response(200, json=completion("{}")))).complete(TEXT)
    assert none_at_all.usage == Usage()

    without_reasoning = live(
        Provider(httpx2.Response(200, json=completion("{}", usage=usage(5, 9))))
    ).complete(TEXT)
    assert without_reasoning.usage == Usage(input_tokens=5, output_tokens=9, reasoning_tokens=None)

    null_reasoning = {
        "prompt_tokens": 5,
        "completion_tokens": 9,
        "completion_tokens_details": {"reasoning_tokens": None},
    }
    bare = live(
        Provider(httpx2.Response(200, json=completion("{}", usage=null_reasoning)))
    ).complete(TEXT)
    assert bare.usage == Usage(input_tokens=5, output_tokens=9, reasoning_tokens=None)
    # A count that is not a whole, non-negative number is not a count.
    assert (
        transport._count(-1) is None and transport._count(True) is None and transport._count(0) == 0
    )


def test_a_cost_the_provider_returns_is_kept_and_a_cost_it_does_not_is_none():
    with_cost = live(
        Provider(httpx2.Response(200, json=completion("{}", extra={"cost": 0.00000123})))
    ).complete(TEXT)
    assert with_cost.cost_usd == Decimal("0.00000123")
    without = live(Provider(httpx2.Response(200, json=completion("{}")))).complete(TEXT)
    assert without.cost_usd is None


def test_the_finish_reason_and_a_tool_call_are_reported_not_interpreted():
    cut = live(
        Provider(httpx2.Response(200, json=completion('{"ok":', finish_reason="length")))
    ).complete(TEXT)
    assert cut.finish_reason == "length" and cut.content == '{"ok":' and cut.tool_calls is False

    body = completion(None, finish_reason="tool_calls")
    body["choices"][0]["message"]["tool_calls"] = [
        {"id": "call_1", "type": "function", "function": {"name": "browse", "arguments": "{}"}}
    ]
    calling = live(Provider(httpx2.Response(200, json=body))).complete(TEXT)
    assert calling.tool_calls is True and calling.content is None
    assert calling.finish_reason == "tool_calls"
    assert calling.choices == 1


def test_the_image_call_of_the_live_transport_needs_a_key():
    """Without a key the attempt is refused before any request is built: the
    HTTP step a test hands in would fail the test if it were asked."""
    request = ImageRequest(
        model=transport.FLUX_AIR,
        task_uuid=uuid.uuid4(),
        positive_prompt="x",
        width=128,
        height=128,
    )

    def no_socket(url, headers, body, timeout):
        raise AssertionError("the provider was asked without a key")

    made = RunwareTransport(client=object(), http=no_socket)
    with pytest.raises(TransportError) as refused:
        made.infer_image(request)
    assert refused.value.category == "refused"


def test_the_image_call_of_the_offline_adapter_without_a_fixture():
    request = ImageRequest(
        model=transport.FLUX_AIR,
        task_uuid=uuid.uuid4(),
        positive_prompt="x",
        width=128,
        height=128,
    )
    with pytest.raises(TransportError) as refused:
        FixtureTransport().infer_image(request)
    assert refused.value.category == "no_fixture"


# --- What the SDK and its HTTP library write --------------------------------


def test_the_loggers_of_the_sdk_and_of_its_http_library_are_pinned(settings):
    """Whatever the root logger says, the provider SDK and its HTTP library
    are read at WARNING at most (PR-06 review M8): the request lines they
    write at DEBUG and INFO are not read."""
    pinned = settings.LOGGING["loggers"]
    assert pinned["openai"]["level"] == "WARNING"
    assert pinned["httpx2"]["level"] == "WARNING"


def test_a_call_over_the_real_sdk_leaks_no_prompt_and_no_answer_at_debug(settings, caplog):
    """With the root logger at DEBUG, a call through the real SDK class over
    a mock HTTP transport leaves neither the sentinel in the prompt nor the
    one in the answer in the log: the SDK's loggers are pinned at WARNING,
    so their request lines are not read, and the bodies are never named."""
    prompt_sentinel = "SENTINEL-PROMPT-4b1d"
    answer_sentinel = "SENTINEL-ANSWER-8a4c"
    provider = Provider(httpx2.Response(200, json=completion(f'{{"note": "{answer_sentinel}"}}')))
    caplog.set_level(logging.DEBUG)  # the root logger says DEBUG
    live(provider).complete(
        Request(
            "deepseek:v4@flash",
            tuple(messages("Return JSON.", f"Synthetic {prompt_sentinel}.")),
            max_output_tokens=16,
            operation="l5_review",
        )
    )
    assert prompt_sentinel not in caplog.text
    assert answer_sentinel not in caplog.text
    assert STAND_IN_KEY not in caplog.text
    # The capture itself works: a WARNING of the SDK is read, only the
    # pinned levels below it are not.
    logging.getLogger("openai").warning("SENTINEL-WARNING-1f2e is read")
    assert "SENTINEL-WARNING-1f2e is read" in caplog.text


# --- The offline adapter -------------------------------------------------------------------


def test_a_fixture_answers_by_fingerprint_by_selector_or_in_order():
    digest = fingerprint("l5_review", "m", "s", "u")
    keyed = Fixture("l5_review", '{"by": "fingerprint"}', fingerprint=digest)
    chosen = Fixture("l5_review", '{"by": "selector"}', selector="review")
    first = Fixture("l5_review", '{"order": 1}')
    second = Fixture("l5_review", '{"order": 2}')
    offline = FixtureTransport([first, keyed, chosen, second])

    def ask(fp="", selector=""):
        return offline.complete(
            Request("m", (), operation="l5_review", fingerprint=fp, selector=selector)
        )

    # The exact request always gets its own answer, as often as it is asked.
    assert ask(digest).content == '{"by": "fingerprint"}'
    assert ask(digest).content == '{"by": "fingerprint"}'
    assert ask(digest, "review").content == '{"by": "fingerprint"}'
    # A request that names the selector gets that answer, again and again.
    assert ask("", "review").content == '{"by": "selector"}'
    assert ask("", "review").content == '{"by": "selector"}'
    # Anything else takes the queue in order, each once.
    assert ask().content == '{"order": 1}'
    assert ask().content == '{"order": 2}'
    # Nothing is invented once the queue is empty.
    with pytest.raises(TransportError) as caught:
        ask()
    assert caught.value.category == "no_fixture"


def test_without_a_fixture_the_adapter_refuses_and_opens_nothing(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("an HTTP client was made")

    monkeypatch.setattr(transport, "OpenAI", forbidden)
    monkeypatch.setattr(openai, "DefaultHttpxClient", forbidden)
    with (
        override_settings(RUNWARE_API_KEY=STAND_IN_KEY, LLM_MODE="live"),
        pytest.raises(TransportError) as caught,
    ):
        FixtureTransport().complete(Request("m", (), operation="l1"))
    assert caught.value.category == "no_fixture"
    assert str(caught.value) == transport.MESSAGES["no_fixture"]


def test_fixture_files_are_loaded_in_order_and_must_say_what_they_are(tmp_path):
    fixtures = load_fixtures(ANSWERS)
    assert [fixture.operation for fixture in fixtures] == ["l5_review"] * 4
    assert [fixture.finish_reason for fixture in fixtures] == ["stop"] * 4
    assert fixtures[0].selector == "review" and fixtures[0].usage == Usage(100, 20)
    assert fixtures[1].fingerprint == "" and fixtures[1].selector == ""

    offline = FixtureTransport.from_directory(ANSWERS)
    review = Request("m", (), operation="l5_review", selector="review")
    assert offline.complete(review).content == fixtures[0].content
    assert offline.complete(review).provider_request_id == "fixture-review-by-selector"

    unlabelled = tmp_path / "unlabelled.json"
    unlabelled.write_text(
        json.dumps({"fixtures": [{"operation": "l5_review", "content": "{}"}]}), "utf-8"
    )
    with pytest.raises(ValueError, match="labelled synthetic"):
        load_fixtures(tmp_path)


# --- The fingerprint -----------------------------------------------------------------------


def test_the_fingerprint_is_the_same_for_the_same_request_and_moves_with_the_picture():
    same = fingerprint(
        "l1", "google:gemma@4-31b", "system", "user", (JPEG,), extra={"schema": "l1"}
    )
    again = fingerprint(
        "l1", "google:gemma@4-31b", "system", "user", (JPEG,), extra={"schema": "l1"}
    )
    assert same == again and len(same) == 64

    another_picture = fingerprint(
        "l1", "google:gemma@4-31b", "system", "user", (PNG,), extra={"schema": "l1"}
    )
    another_type = fingerprint(
        "l1",
        "google:gemma@4-31b",
        "system",
        "user",
        (Image(data=JPEG.data, media_type="image/png"),),
    )
    another_model = fingerprint("l1", "deepseek:v4@flash", "system", "user", (JPEG,))
    another_prompt = fingerprint("l1", "google:gemma@4-31b", "system", "user 2", (JPEG,))
    without_picture = fingerprint("l1", "google:gemma@4-31b", "system", "user")
    assert (
        len({same, another_picture, another_type, another_model, another_prompt, without_picture})
        == 6
    )

    # Nothing of the content can be read back from it.
    text = "Синтетический текст пользователя"
    digest = fingerprint("l2", "m", "system", text)
    assert text not in digest and text.encode() not in bytes.fromhex(digest)


def test_the_fingerprint_moves_with_the_bounds_of_the_logical_call():
    """What names the logical call is part of the fingerprint: the schema,
    the output bound, the version of the prompt and the selector. A change
    in any of them is another logical call, with its own attempts."""
    base_extra = {
        "schema": "l1",
        "max_output_tokens": 500,
        "prompt_version": "a" * 64,
        "selector": "",
    }

    def key(**extra):
        return fingerprint("l1", "m", "s", "u", extra={**base_extra, **extra})

    base = key()
    moved = [
        key(schema="l2"),
        key(max_output_tokens=400),
        key(prompt_version="b" * 64),
        key(selector="asset:one"),
    ]
    assert len({base, *moved}) == 5
