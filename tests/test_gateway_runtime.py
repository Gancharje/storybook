"""The switch (PR-06): offline is offline, and live waits for the guard.

Nothing here reaches a network. Where the live path is exercised, the real
SDK client runs over a mock HTTP transport: that shows the wiring, and it is
not live evidence."""

import functools
import json
import socket
from decimal import Decimal
from pathlib import Path

import httpx2
import openai
import pytest

from tests.test_gateway_completer import GOOD, SNAPSHOT, Guard, review, rows
from tests.test_gateway_transport import Provider, Scripted, answer, completion
from travelbook.core.errors import ApiError
from travelbook.gateway import budget, config, limiter, runtime, transport
from travelbook.gateway.interface import Image
from travelbook.gateway.transport import Fixture, FixtureTransport, TransportError, Usage

# A stand-in for the provider credential in tests: constant, uniform, not a key.
STAND_IN_KEY = "stand-in-" + "x" * 24
ANSWERS = SNAPSHOT.parent / "answers"
PICTURE = Image(data=b"\x89PNG synthetic probe picture", media_type="image/png")
LIVE = {"LLM_MODE": "live", "RUNWARE_API_KEY": STAND_IN_KEY}


def no_network(monkeypatch):
    """Nothing may make an HTTP client or a socket for the rest of the test."""

    def forbidden(*args, **kwargs):
        raise AssertionError("offline: an HTTP client or a socket was made")

    monkeypatch.setattr(transport, "OpenAI", forbidden)
    monkeypatch.setattr(openai, "OpenAI", forbidden)
    monkeypatch.setattr(openai, "DefaultHttpxClient", forbidden)
    monkeypatch.setattr(httpx2, "Client", forbidden)
    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)


def sdk_over(provider):
    """The SDK client as the transport would make it, over the mock provider."""
    http = openai.DefaultHttpxClient(transport=httpx2.MockTransport(provider))
    return functools.partial(openai.OpenAI, http_client=http)


# --- Offline has zero network --------------------------------------------------------------


def test_the_default_mode_is_offline(settings):
    assert settings.LLM_MODE == "offline"
    assert runtime.mode() == "offline"


@pytest.mark.django_db
def test_offline_answers_from_fixtures_and_makes_no_http_client_and_no_socket(
    settings, monkeypatch
):
    no_network(monkeypatch)
    settings.MODEL_CONFIG_PATH = SNAPSHOT

    done = runtime.default_completer(fixtures=[Fixture("l5_review", GOOD, usage=Usage(100, 20))])
    result = done(review(), trip=None, schema="l5_review")

    assert result.data == json.loads(GOOD)
    assert isinstance(done.transport, FixtureTransport)
    assert not isinstance(done.transport, transport.RunwareTransport)
    (row,) = rows()
    assert (row.status, row.input_tokens, row.provider_request_id) == (
        "succeeded",
        100,
        "fixture:" + row.request_fingerprint[:12],
    )


@pytest.mark.django_db
def test_offline_reads_a_directory_of_fixtures_and_refuses_rather_than_invent(
    settings, monkeypatch
):
    no_network(monkeypatch)
    settings.MODEL_CONFIG_PATH = SNAPSHOT

    done = runtime.default_completer(fixtures=ANSWERS)
    assert done(review(selector="review"), trip=None, schema="l5_review").data["issues"] == []

    with pytest.raises(ApiError) as caught:
        runtime.default_completer()(review(), trip=None, schema="l5_review")
    assert (caught.value.code, caught.value.status, caught.value.retryable) == (
        "no_fixture",
        503,
        False,
    )


# --- Live needs the key and the guard ------------------------------------------------------


def test_a_mode_outside_offline_and_live_has_no_fallback(settings):
    settings.LLM_MODE = "cheap"
    with pytest.raises(config.ConfigError, match="LLM_MODE"):
        runtime.mode()
    with pytest.raises(config.ConfigError, match="LLM_MODE"):
        runtime.default_completer(guard=Guard())


def test_live_without_a_key_is_refused_and_no_transport_is_made(settings, monkeypatch):
    no_network(monkeypatch)
    settings.MODEL_CONFIG_PATH = SNAPSHOT
    settings.LLM_MODE = "live"
    settings.RUNWARE_API_KEY = ""
    with pytest.raises(config.ConfigError, match="RUNWARE_API_KEY"):
        runtime.default_completer(guard=Guard())


@pytest.mark.django_db
def test_live_takes_the_budget_guard_of_the_settings_and_an_unset_budget_asks_nothing(
    settings, monkeypatch
):
    """PR-07: the live completer is never unguarded. Without a guard given it
    takes the budget guard of the settings -- which refuses, and the provider
    is asked nothing, while no project budget is configured."""
    settings.MODEL_CONFIG_PATH = SNAPSHOT
    settings.LLM_MODE = "live"
    settings.RUNWARE_API_KEY = STAND_IN_KEY
    settings.PROJECT_BUDGET_USD = None
    settings.DEV_TOTAL_BUDGET_USD = None
    settings.DEV_STAGE_BUDGETS_PATH = None
    provider = Provider(httpx2.Response(200, json=completion(GOOD)))
    monkeypatch.setattr(transport, "OpenAI", sdk_over(provider))

    done = runtime.default_completer()

    assert isinstance(done.guard, budget.BudgetGuard)
    assert isinstance(done.limiter, limiter.Limiter)
    with pytest.raises(ApiError) as caught:
        done(review(), trip=None, schema="l5_review")
    error = caught.value
    assert (error.code, error.status, error.retryable) == ("budget_exhausted", 429, False)
    assert error.details["cause"] == "unset" and error.details["pause"] is True
    assert provider.asked == []
    (row,) = rows()
    assert (row.status, row.error_category, row.reserved_at) == ("failed", "budget", None)


def test_live_stops_before_any_transport_exists_when_the_caps_cannot_be_read(settings, monkeypatch):
    no_network(monkeypatch)  # a transport made here fails the test
    settings.MODEL_CONFIG_PATH = SNAPSHOT
    settings.LLM_MODE = "live"
    settings.RUNWARE_API_KEY = STAND_IN_KEY
    settings.PROJECT_BUDGET_USD = Decimal("1.00")
    settings.DEV_STAGE_BUDGETS_PATH = "nowhere/budget-ledger.json"

    with pytest.raises(config.ConfigError, match="DEV_STAGE_BUDGETS_PATH"):
        runtime.default_completer()


@pytest.mark.django_db
def test_live_with_a_key_and_a_guard_is_the_live_transport_and_asks_the_provider_once(
    settings, monkeypatch
):
    settings.MODEL_CONFIG_PATH = SNAPSHOT
    settings.LLM_MODE = "live"
    settings.RUNWARE_API_KEY = STAND_IN_KEY
    provider = Provider(httpx2.Response(200, json=completion(GOOD)))
    made = {}

    class Client(openai.OpenAI):
        def __init__(self, **kwargs):
            made.update(kwargs)
            super().__init__(**kwargs)

    monkeypatch.setattr(
        transport,
        "OpenAI",
        functools.partial(
            Client, http_client=openai.DefaultHttpxClient(transport=httpx2.MockTransport(provider))
        ),
    )
    guard = Guard()

    done = runtime.default_completer(guard=guard)
    assert isinstance(done.transport, transport.RunwareTransport)

    result = done(review(), trip=None, schema="l5_review")

    assert made["max_retries"] == 0 and made["api_key"] == STAND_IN_KEY
    assert made["base_url"] == settings.RUNWARE_BASE_URL
    assert made["timeout"] == transport.VISION_TIMEOUT_SECONDS
    assert len(provider.asked) == 1
    assert json.loads(provider.asked[0].content)["model"] == "deepseek:v4@flash"
    assert result.data == json.loads(GOOD)
    (row,) = rows()
    assert (row.status, row.input_tokens) == ("succeeded", None)  # the provider reported no usage
    assert [event.split()[-1] for event in guard.events] == ["prepared", "succeeded"]


@pytest.mark.django_db
def test_live_with_a_guard_that_refuses_asks_nothing(settings, monkeypatch):
    settings.MODEL_CONFIG_PATH = SNAPSHOT
    settings.LLM_MODE = "live"
    settings.RUNWARE_API_KEY = STAND_IN_KEY
    provider = Provider(httpx2.Response(200, json=completion(GOOD)))
    monkeypatch.setattr(transport, "OpenAI", sdk_over(provider))

    with pytest.raises(ApiError) as caught:
        runtime.default_completer(guard=Guard(refuse={1}))(review(), trip=None, schema="l5_review")

    assert caught.value.code == "budget_exhausted"
    assert provider.asked == []
    (row,) = rows()
    assert (row.status, row.error_category, row.actual_cost_usd) == ("failed", "budget", 0)


# --- The probe of PR-07 --------------------------------------------------------------------


@pytest.mark.django_db
def test_the_probe_makes_three_calls_and_reports_facts_only(settings):
    settings.MODEL_CONFIG_PATH = SNAPSHOT
    script = Scripted(
        answer('{"ok": true}', usage=Usage(30, 5), provider_request_id="req_text", duration_ms=310),
        answer('{"seen": true}', usage=Usage(2400, 6), provider_request_id="req_vision"),
        answer('{"ok": true}', usage=Usage(31, 5), provider_request_id="req_json"),
    )

    report = runtime.probe(script, PICTURE)

    text, vision, json_mode = script.requests
    assert text.model == "deepseek:v4@flash" and not text.has_images
    assert vision.model == "google:gemma@4-31b" and vision.has_images
    (picture,) = [part for part in vision.messages[1]["content"] if part["type"] == "image_url"]
    assert picture["image_url"]["url"].startswith("data:image/png;base64,")
    assert json_mode.response_format == {"type": "json_object"}  # the documented name
    assert text.response_format is None and text.max_output_tokens == 64
    assert [request.body()["stream"] for request in script.requests] == [False, False, False]

    assert report == {
        "snapshot_version": "synthetic-test-snapshot-1",
        "models": {"text": "deepseek:v4@flash", "vision": "google:gemma@4-31b"},
        "parameters": {
            "output_bound": "max_completion_tokens",
            "response_format": "response_format.type=json_object",
            "stream": False,
        },
        "text": {
            "accepted": True,
            "category": None,
            "usage": {"input_tokens": 30, "output_tokens": 5, "reasoning_tokens": None},
            "cost_usd": None,
            "provider_request_id": "req_text",
            "duration_ms": 310,
            "finish_reason": "stop",
        },
        "vision": {
            "accepted": True,
            "category": None,
            "usage": {"input_tokens": 2400, "output_tokens": 6, "reasoning_tokens": None},
            "cost_usd": None,
            "provider_request_id": "req_vision",
            "duration_ms": 0,
            "finish_reason": "stop",
        },
        "json_mode": {
            "accepted": True,
            "category": None,
            "usage": {"input_tokens": 31, "output_tokens": 5, "reasoning_tokens": None},
            "cost_usd": None,
            "provider_request_id": "req_json",
            "duration_ms": 0,
            "finish_reason": "stop",
        },
    }
    # It writes no record: the caller (PR-07's smoke) reserves and keeps.
    assert rows() == []


@pytest.mark.django_db
def test_the_probe_reports_what_the_provider_did_not_accept(settings):
    settings.MODEL_CONFIG_PATH = SNAPSHOT
    script = Scripted(
        answer('{"ok": true}'),
        TransportError("refused", provider_request_id="req_1"),
        TransportError("bad_request"),
    )
    report = runtime.probe(script, PICTURE)
    assert report["text"]["accepted"] is True
    assert report["vision"] == {
        "accepted": False,
        "category": "refused",
        "usage": None,
        "cost_usd": None,
        "provider_request_id": "req_1",
        "duration_ms": None,
        "finish_reason": None,
    }
    # The JSON mode the provider refuses is reported as refused, never assumed.
    assert report["json_mode"]["accepted"] is False
    assert report["json_mode"]["category"] == "bad_request"


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("reply", "category"),
    [
        (answer('{"ok": true}', finish_reason="length"), "truncated"),
        (answer("not json"), "not_json"),
        (answer('{"ok": false}'), "other_object"),
        (answer('{"ok": true}', tool_calls=True), "tool_call"),
    ],
)
def test_the_probe_names_why_an_answer_was_not_accepted(settings, reply, category):
    settings.MODEL_CONFIG_PATH = SNAPSHOT
    report = runtime.probe(Scripted(reply, answer("{}"), answer("{}")), PICTURE)
    assert report["text"]["accepted"] is False and report["text"]["category"] == category


@pytest.mark.django_db
def test_the_probe_reports_no_answer_text(settings):
    settings.MODEL_CONFIG_PATH = SNAPSHOT
    marker = "PROBE-ANSWER-MARKER"
    script = Scripted(answer(f'{{"ok": true, "note": "{marker}"}}'), answer("{}"), answer("{}"))
    report = runtime.probe(script, PICTURE)
    assert report["text"]["category"] == "other_object"
    assert marker not in json.dumps(report)


def test_the_probe_is_called_by_nothing_automatically():
    gateway = Path(runtime.__file__).resolve().parent
    callers = [
        path.name
        for path in gateway.glob("*.py")
        if path.name != "runtime.py" and "probe(" in path.read_text(encoding="utf-8")
    ]
    assert callers == []
