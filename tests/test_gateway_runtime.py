"""The switch (PR-06): offline is offline, and live waits for the guard.

Nothing here reaches a network. Where the live path is exercised, the real
SDK client runs over a mock HTTP transport: that shows the wiring, and it is
not live evidence. The live gate of PR-07 (``gateway_probe``) has its own
guarded implementation; the gateway hands out no completer that asks the
provider on its own."""

import functools
import json
import socket
from decimal import Decimal

import httpx2
import openai
import pytest

from tests.test_gateway_completer import GOOD, SNAPSHOT, Guard, a_job, review, rows
from tests.test_gateway_transport import Provider, completion
from travelbook.core.errors import ApiError
from travelbook.gateway import budget, config, limiter, runtime, transport
from travelbook.gateway.transport import Fixture, FixtureTransport, Usage

# A stand-in for the provider credential in tests: constant, uniform, not a key.
STAND_IN_KEY = "stand-in-" + "x" * 24
ANSWERS = SNAPSHOT.parent / "answers"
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
    settings, monkeypatch, trip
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
        done(review(), trip=trip, schema="l5_review", job=a_job(trip))
    error = caught.value
    assert (error.code, error.status, error.retryable) == ("budget_exhausted", 429, False)
    assert error.details["cause"] == "unset" and error.details["pause"] is True
    assert provider.asked == []
    (row,) = rows()
    assert (row.status, row.error_category, row.reserved_at) == ("failed", "budget", None)


def test_live_stops_before_any_transport_exists_when_the_caps_cannot_be_read(
    settings, monkeypatch
):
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
    settings, monkeypatch, trip
):
    settings.MODEL_CONFIG_PATH = SNAPSHOT
    settings.LLM_MODE = "live"
    settings.RUNWARE_API_KEY = STAND_IN_KEY
    provider = Provider(httpx2.Response(200, json=completion(GOOD)))
    made = {}
    mocked = []

    class Client(openai.OpenAI):
        def __init__(self, **kwargs):
            made.update(kwargs)
            super().__init__(**kwargs)

    def a_mocked_client(**kwargs):
        """The HTTP client the transport makes itself, over the mock provider."""
        http = openai.DefaultHttpxClient(transport=httpx2.MockTransport(provider), **kwargs)
        mocked.append(http)
        return http

    monkeypatch.setattr(transport, "OpenAI", Client)
    monkeypatch.setattr(transport, "DefaultHttpxClient", a_mocked_client)
    guard = Guard()

    done = runtime.default_completer(guard=guard)
    assert isinstance(done.transport, transport.RunwareTransport)

    result = done(review(), trip=trip, schema="l5_review", job=a_job(trip))

    assert made["max_retries"] == 0 and made["api_key"] == STAND_IN_KEY
    assert made["base_url"] == settings.RUNWARE_BASE_URL
    assert made["timeout"] == transport.VISION_TIMEOUT_SECONDS
    assert made["http_client"] is mocked[0] and mocked[0].follow_redirects is False
    assert len(provider.asked) == 1
    assert json.loads(provider.asked[0].content)["model"] == "deepseek:v4@flash"
    assert result.data == json.loads(GOOD)
    (row,) = rows()
    assert (row.status, row.input_tokens) == ("succeeded", None)  # the provider reported no usage
    assert [event.split()[-1] for event in guard.events] == ["prepared", "succeeded"]


@pytest.mark.django_db
def test_live_with_a_guard_that_refuses_asks_nothing(settings, monkeypatch, trip):
    settings.MODEL_CONFIG_PATH = SNAPSHOT
    settings.LLM_MODE = "live"
    settings.RUNWARE_API_KEY = STAND_IN_KEY
    provider = Provider(httpx2.Response(200, json=completion(GOOD)))
    monkeypatch.setattr(transport, "OpenAI", sdk_over(provider))

    with pytest.raises(ApiError) as caught:
        runtime.default_completer(guard=Guard(refuse={1}))(
            review(), trip=trip, schema="l5_review", job=a_job(trip)
        )

    assert caught.value.code == "budget_exhausted"
    assert provider.asked == []
    (row,) = rows()
    assert (row.status, row.error_category, row.actual_cost_usd) == ("failed", "budget", 0)
