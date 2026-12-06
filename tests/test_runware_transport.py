"""Transport tests exercise actual HTTP serialization without any network."""

import base64
import io
import json
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock

import pytest
from PIL import Image as PILImage

from travelbook.contracts.problems import Problem
from travelbook.gateway.interface import Image, Prompt
from travelbook.gateway.transport import (
    HTTPSClient,
    Route,
    TransportError,
    decode,
    dispatch,
    http_sender,
    make_client,
    payload,
    receipt,
)


def route(operation="l2", **kwargs):
    model = "google:gemma@4-31b" if operation == "l1" else "deepseek:v4@flash"
    return Route(model, operation, 1000, "max_tokens", **kwargs)


def photo(*, orientation=1):
    image = PILImage.new("RGB", (40, 30), (100, 150, 200))
    exif = image.getexif()
    exif[274] = orientation
    exif[270] = "private image description"
    target = io.BytesIO()
    image.save(target, format="JPEG", exif=exif)
    return Image(target.getvalue(), "image/jpeg")


def request(operation="l2", images=()):
    return Prompt(operation, "version", "Return JSON", "fixture", images)


def answer(text='{"test":true}', finish="stop", **extra):
    return {
        "id": "request-id",
        "model": "deepseek:v4@flash",
        "choices": [{"finish_reason": finish, "message": {"content": text}}],
        "usage": {
            "prompt_tokens": 30,
            "completion_tokens": 10,
            "total_tokens": 40,
            "completion_tokens_details": {"reasoning_tokens": 2},
        },
        **extra,
    }


def test_text_payload():
    body = payload(request(), route())
    assert body["model"] == "deepseek:v4@flash"
    assert body["max_tokens"] == 1000
    assert body["stream"] is False
    assert body["messages"][1] == {"role": "user", "content": "fixture"}
    assert "response_format" not in body


def test_private_proxy_reencoded_without_metadata():
    body = payload(request("l1", (photo(),)), route("l1"))
    uri = body["messages"][1]["content"][1]["image_url"]["url"]
    assert uri.startswith("data:image/jpeg;base64,")
    data = base64.b64decode(uri.split(",", 1)[1])
    with PILImage.open(io.BytesIO(data)) as decoded:
        assert decoded.size == (40, 30)
        assert not decoded.getexif()
    assert b"private image description" not in data


@pytest.mark.parametrize(
    ("operation", "images"), [("l1", ()), ("l2", (photo(),)), ("l1", (photo(), photo()))]
)
def test_exactly_one_photo_for_l1_only(operation, images):
    with pytest.raises(TransportError, match="invalid_image_count"):
        payload(request(operation, images), route(operation))


@pytest.mark.parametrize(
    "image", [Image(b"not a photo", "image/jpeg"), photo(orientation=6)]
)
def test_reject_corrupt_or_unoriented_proxy(image):
    with pytest.raises(TransportError, match="invalid_proxy"):
        payload(request("l1", (image,)), route("l1"))


def test_unverified_route_does_not_authorize_or_send():
    def never(*args):
        pytest.fail("must not be called")

    with pytest.raises(TransportError, match="unverified_route"):
        dispatch(request(), route(), authorize=never, send=never)


def test_rejected_reservation_does_not_send():
    def deny(*args):
        raise PermissionError("budget denied")

    def never(*args):
        pytest.fail("must not dispatch")

    with pytest.raises(PermissionError):
        dispatch(request(), route(verified=True), authorize=deny, send=never)


def mock_client(status=200, *, data=None):
    connection = Mock()
    response = connection.getresponse.return_value
    response.status = status
    response.read1.side_effect = [json.dumps(data or {}).encode(), b""]
    factory = Mock(return_value=connection)
    return HTTPSClient(connection_factory=factory), factory, connection


def test_real_http_serialization_with_mock_transport():
    client, factory, connection = mock_client(data=answer(cost="0.000123"))
    seen = []

    def sent(*args, **kwargs):
        seen.append("sent")
        assert args == ("POST", "/v1/chat/completions")
        assert kwargs["headers"]["Authorization"] == "Bearer synthetic-fixture"
        assert json.loads(kwargs["body"])["model"] == "deepseek:v4@flash"

    connection.request.side_effect = sent
    result = dispatch(
        request(),
        route(verified=True, cost_path=("cost",)),
        authorize=lambda *_: seen.append("reserved"),
        send=http_sender(client, "synthetic-fixture"),
    )
    factory.assert_called_once_with("api.runware.ai", timeout=10.0)
    connection.sock.settimeout.assert_called_once_with(90.0)
    connection.close.assert_called_once()
    assert seen == ["reserved", "sent"]
    assert result.cost_usd == Decimal("0.000123")
    assert result.usage["reasoning_tokens"] == 2
    assert result.usage["completion_tokens"] == 10
    assert result.text not in repr(result)


@pytest.mark.parametrize(
    ("status", "code"),
    [(429, "rate_limited"), (503, "provider_unavailable"), (401, "provider_rejected")],
)
def test_http_failures_do_not_retry(status, code):
    client, factory, connection = mock_client(status, data={"error": "private"})
    with pytest.raises(TransportError, match=code) as error:
        dispatch(
            request(),
            route(verified=True),
            authorize=lambda *_: None,
            send=http_sender(client, "synthetic-fixture"),
        )
    factory.assert_called_once()
    connection.request.assert_called_once()
    connection.close.assert_called_once()
    assert error.value.uncertain
    assert "private" not in str(error.value)


def test_timeout_is_uncertain_and_not_retried():
    client, factory, connection = mock_client()
    connection.getresponse.side_effect = TimeoutError("sensitive message")
    with pytest.raises(TransportError, match="unknown_outcome") as error:
        dispatch(
            request(),
            route(verified=True),
            authorize=lambda *_: None,
            send=http_sender(client, "synthetic-fixture"),
        )
    factory.assert_called_once()
    connection.request.assert_called_once()
    assert error.value.uncertain
    assert "sensitive" not in str(error.value)


def test_no_redirect_followed():
    client, factory, connection = mock_client(302)
    connection.getresponse.return_value.getheader.return_value = "https://example.invalid/"
    with pytest.raises(TransportError, match="unknown_outcome"):
        dispatch(
            request(),
            route(verified=True),
            authorize=lambda *_: None,
            send=http_sender(client, "synthetic-fixture"),
        )
    factory.assert_called_once()
    connection.request.assert_called_once()


def test_bounded_response():
    client, _, connection = mock_client()
    client.response_limit = 10
    connection.getresponse.return_value.read1.side_effect = [b"a" * 11]
    with pytest.raises(TransportError, match="unknown_outcome"):
        dispatch(
            request(),
            route(verified=True),
            authorize=lambda *_: None,
            send=http_sender(client, "synthetic-fixture"),
        )


@pytest.mark.parametrize("value", [None, "NaN", "Infinity", -1, True, {}])
def test_unknown_cost_never_coerced_to_zero(value):
    assert receipt(answer(cost=value), route(cost_path=("cost",))).cost_usd is None


def test_unverified_cost_path_not_inferred():
    assert receipt(answer(cost="0.01"), route()).cost_usd is None
    assert receipt(answer(usage={}), route()).usage == {}


def test_truncated_result_keeps_usage():
    result = receipt(answer(finish="length"), route())
    with pytest.raises(TransportError, match="incomplete_output") as error:
        decode(result, "l2")
    assert error.value.receipt.usage["total_tokens"] == 40


@pytest.mark.parametrize("text", ["not json", '{"a":1,"a":2}', "{} trailing"])
def test_invalid_json_rejected(text):
    with pytest.raises(TransportError, match="invalid_json"):
        decode(receipt(answer(text), route()), "l2")


def test_valid_fixture_passes_and_semantic_failure_rejected():
    source = Path(__file__).parent / "fixtures" / "handoff" / "examples" / "l2.json"
    text = source.read_text(encoding="utf-8")
    result = receipt(answer(text), route())
    assert decode(result, "l2") == json.loads(text)
    with pytest.raises(TransportError, match="semantic_violation"):
        decode(result, "l2", lambda _: [Problem("$", "bad", "fixture")])
    with pytest.raises(TransportError, match="schema_violation"):
        decode(receipt(answer("{}"), route()), "l2")


def test_production_client_has_finite_timeout_and_no_network_at_construction():
    client = make_client()
    assert client.connect_timeout == 10.0
    assert client.read_timeout == 90.0
