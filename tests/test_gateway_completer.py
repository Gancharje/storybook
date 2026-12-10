"""The completer (PR-06): one logical call, from the configuration to the
answer, over a scripted transport that stands in for the provider. A script
here is never live evidence: it shows what the completer does with whatever
comes back."""

import ast
import base64
import json
import logging
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from django.utils import timezone

from tests.test_gateway_transport import Provider, answer, refused, sdk_client
from tests.test_gateway_transport import Scripted as BaseScripted
from travelbook.contracts.loader import schema_problems
from travelbook.contracts.problems import Problem
from travelbook.core.errors import ApiError
from travelbook.gateway import completer, config, transport
from travelbook.gateway import budget
from travelbook.gateway.completer import make_completer
from travelbook.gateway.interface import Image, Prompt
from travelbook.gateway.models import ErrorCategory, ModelCall, Status
from travelbook.gateway.transport import (
    FixtureTransport,
    RunwareTransport,
    TransportError,
    Usage,
)
from travelbook.jobs import runner
from travelbook.jobs.models import Job

HERE = Path(__file__).resolve().parent
SNAPSHOT = HERE / "fixtures" / "gateway" / "models_synthetic.json"
# A synthetic output of the handoff's example, valid for the L1 contract.
L1_TEXT = (HERE / "fixtures" / "handoff" / "examples" / "l1.json").read_text(encoding="utf-8")

FLASH = "deepseek:v4@flash"
GEMMA = "google:gemma@4-31b"
GOOD = '{"issues": [], "summary": "A synthetic review written for a test."}'
NOT_JSON = "This is not JSON, on purpose."
VERSION = "c" * 64
CENTS = Decimal("0.00000001")


@pytest.fixture
def snapshot(settings):
    settings.MODEL_CONFIG_PATH = SNAPSHOT


def review(**changes) -> Prompt:
    fields = {
        "operation": "l5_review",
        "prompt_version": VERSION,
        "system": "Return one JSON object.",
        "user": "Review this synthetic manuscript.",
    }
    fields.update(changes)
    return Prompt(**fields)


def cost_of(prompt, *, repair=""):
    """The estimate as the test computes it on its own: the handoff's reading
    of a price, USD per million tokens, at the synthetic prices of L5."""
    used, bound = completer.estimate(prompt, repair=repair)
    total = used * Decimal("0.5") + bound * Decimal("1.5")
    return (total / Decimal(1_000_000)).quantize(CENTS)


def rows():
    return list(ModelCall.objects.order_by("created_at", "attempt"))


class Guard:
    """Stands where the budget of PR-07 will: it writes down the order of
    what it is asked, and refuses the attempts it was told to."""

    def __init__(self, events=None, refuse=()):
        self.events = events if events is not None else []
        self.refuse = set(refuse)
        self.outcomes = []

    def reserve(self, call):
        self.events.append(f"reserve {call.attempt} {call.status}")
        if call.attempt in self.refuse:
            # The double refuses as the real guard of ADR-0036 does: with a
            # 429 -- the gateway asks again later, over the budget -- and
            # not with a conflict.
            raise ApiError(
                "budget_exhausted",
                "The budget has no room for this call.",
                429,
                {"attempt": call.attempt},
                retryable=False,
            )

    def settle(self, call, outcome):
        self.events.append(f"settle {call.attempt} {call.status}")
        self.outcomes.append(outcome)


class Scripted(BaseScripted):
    """The scripted transport, writing ``ask`` into the events of the test."""

    def __init__(self, *script, events=None):
        super().__init__(*script)
        self.events = [] if events is None else events

    def complete(self, request):
        self.events.append("ask")
        return super().complete(request)


def asking(transport, guard=None):
    return make_completer(transport=transport, guard=guard)


# --- 1. A valid answer ---------------------------------------------------------------------


@pytest.mark.django_db
def test_a_valid_answer_is_one_attempt_prepared_with_the_estimate_and_settled(snapshot):
    events = []
    script = Scripted(
        answer(GOOD, usage=Usage(1000, 200), provider_request_id="chatcmpl_1", duration_ms=42)
    )
    script.events = events
    guard = Guard(events)
    completer_ = asking(script, guard)

    result = completer_(review(), trip=object(), schema="l5_review")

    assert len(script.requests) == 1
    (row,) = rows()
    expected = cost_of(review())
    assert row.status == "succeeded" and row.error_category == ""
    assert row.operation == "l5_review" and row.attempt == 1 and row.model == FLASH
    assert row.estimated_cost_usd == expected  # the upper bound, kept apart
    assert row.input_tokens == 1000 and row.output_tokens == 200 and row.reasoning_tokens is None
    assert row.actual_cost_usd == Decimal("0.00080000")  # 1000 x 0.5 + 200 x 1.5, per million
    assert row.actual_cost_usd < row.estimated_cost_usd
    assert row.prompt_version == VERSION and row.config_version == config.version()
    # The dated price snapshot of the configuration, with its source: the
    # date stays there, the configuration itself is the digest of the file.
    assert row.price_snapshot == config.prices(FLASH).snapshot(FLASH)
    assert row.price_snapshot["version"] == "synthetic-test-snapshot-1"
    assert row.price_snapshot["source"] == "synthetic test source"
    # The bounds the estimate was made with, on the row for PR-07's cap.
    assert row.input_bound == completer.estimate(review())[0]
    assert row.output_bound == config.OUTPUT_TOKENS["l5_review"] == 4000
    assert row.provider_request_id == "chatcmpl_1" and row.duration_ms == 42
    assert row.started_at is not None and row.finished_at is not None
    assert len(row.request_fingerprint) == 64

    assert result.data == json.loads(GOOD)
    assert result.model_call_id == row.id
    assert result.usage == {
        "input_tokens": 1000,
        "output_tokens": 200,
        "reasoning_tokens": None,
        "images": 0,
    }
    assert result.cost_usd == Decimal("0.00080000")

    # Reserved before the provider was asked, settled after it answered.
    assert events == ["reserve 1 prepared", "ask", "settle 1 succeeded"]
    (outcome,) = guard.outcomes
    assert outcome["status"] == "succeeded" and outcome["error_category"] is None
    assert outcome["job_id"] is None and outcome["attempt"] == 1 and outcome["model"] == FLASH
    assert outcome["estimated_cost_usd"] == str(expected)
    assert outcome["actual_cost_usd"] == "0.00080000" and outcome["cost_known"] is True


@pytest.mark.django_db
def test_the_estimate_is_an_upper_bound_of_tokens_at_the_prices_of_the_snapshot(snapshot):
    prompt = review(system="Синтетическая системная инструкция", user="Кириллический текст.")
    used, bound = completer.estimate(prompt)
    # One token per UTF-8 byte (a Cyrillic character is two of them) and the
    # framing of every message: bytes are never fewer than tokens (ruling G).
    assert used == len(prompt.system.encode("utf-8")) + 16 + len(prompt.user.encode("utf-8")) + 16
    # More than one token a character: the byte bound is above the reading
    # the handoff used before it.
    assert used > len(prompt.system) + len(prompt.user) + 32
    assert bound == config.OUTPUT_TOKENS["l5_review"] == 4000
    expected = (used * Decimal("0.5") + 4000 * Decimal("1.5")) / Decimal(1_000_000)
    assert cost_of(prompt) == expected.quantize(CENTS)

    with_picture, _ = completer.estimate(
        review(system=prompt.system, user=prompt.user, images=(Image(b"x", "image/png"),))
    )
    assert with_picture - used == completer.PHOTO_TOKENS == 2270


def test_the_bound_holds_for_text_of_four_byte_characters():
    emoji = "Синтетика 😀"
    bound = completer.text_tokens(emoji)
    # A four-byte character is four tokens at the bound: it covers whatever
    # the provider counts, never fewer.
    assert bound == len(emoji.encode("utf-8")) + completer.MESSAGE_TOKENS == 39
    assert bound >= len(emoji)  # tokens are never more than characters here


# --- 2. An invalid output and the one repair -----------------------------------------------


@pytest.mark.django_db
def test_invalid_json_is_repaired_once_with_the_problems_added_to_the_same_request(snapshot):
    events = []
    script = Scripted(answer(NOT_JSON), answer(GOOD, usage=Usage(1000, 200)))
    script.events = events
    guard = Guard(events)

    result = asking(script, guard)(review(), trip=None, schema="l5_review")

    first, second = rows()
    assert (first.attempt, second.attempt) == (1, 2)
    assert first.request_fingerprint == second.request_fingerprint
    assert (first.status, first.error_category) == ("failed", "invalid_output")
    assert first.actual_cost_usd is None  # the provider reported no usage: nothing is guessed
    assert second.status == "succeeded" and result.model_call_id == second.id
    assert second.actual_cost_usd == Decimal("0.00080000")

    assert len(script.requests) == 2
    original, repair = script.requests
    assert repair.messages[0] == original.messages[0]  # the same system text
    text = repair.messages[1]["content"]
    assert text.startswith(review().user)  # the same user turn...
    note = text[len(review().user) :]
    assert "$: not_json: The output is not JSON" in note  # ...with the problems added
    assert repair.fingerprint == original.fingerprint
    assert repair.max_output_tokens == original.max_output_tokens == 4000
    assert repair.response_format is None
    # The repair reserves more: the note is input too.
    assert second.estimated_cost_usd > first.estimated_cost_usd

    assert events == [
        "reserve 1 prepared",
        "ask",
        "settle 1 failed",
        "reserve 2 prepared",
        "ask",
        "settle 2 succeeded",
    ]


@pytest.mark.django_db
def test_invalid_json_twice_is_the_contract_refused_with_no_third_call(snapshot):
    script = Scripted(answer(NOT_JSON), answer("Still not JSON."), answer(GOOD))
    with pytest.raises(ApiError) as caught:
        asking(script)(review(), trip=None, schema="l5_review")

    error = caught.value
    assert (error.code, error.status, error.retryable) == ("invalid_contract", 422, False)
    assert error.details["problems"][0]["path"] == "$"
    assert error.details["problems"][0]["code"] == "not_json"
    first, second = rows()
    assert error.details["model_call_id"] == str(second.id)
    assert [(row.status, row.error_category) for row in (first, second)] == [
        ("failed", "invalid_output"),
        ("failed", "invalid_output"),
    ]
    assert len(script.requests) == 2 and ModelCall.objects.count() == 2  # no third call


@pytest.mark.django_db
@pytest.mark.parametrize("bound", [1, 2, 5])
def test_no_setting_makes_a_third_call(snapshot, settings, bound):
    settings.MAX_LLM_ATTEMPTS = bound
    script = Scripted(answer(NOT_JSON), answer(NOT_JSON), answer(GOOD))
    with pytest.raises(ApiError) as caught:
        asking(script)(review(), trip=None, schema="l5_review")
    assert caught.value.code == "invalid_contract"
    assert len(script.requests) == min(bound, 2)
    assert ModelCall.objects.count() == min(bound, 2)


@pytest.mark.django_db
def test_an_output_the_contract_refuses_is_repaired_once_with_its_problems(snapshot):
    script = Scripted(answer('{"issues": [], "summary": 5}'), answer(GOOD))
    result = asking(script)(review(), trip=None, schema="l5_review")

    (first,) = [row for row in rows() if row.status == "failed"]
    assert first.error_category == "invalid_output"
    note = script.requests[1].messages[1]["content"][len(review().user) :]
    assert "$.summary: type: must be a string" in note
    assert result.data == json.loads(GOOD)


@pytest.mark.django_db
def test_the_contract_refused_twice_names_where(snapshot):
    script = Scripted(answer('{"issues": []}'), answer('{"issues": [], "summary": null}'))
    with pytest.raises(ApiError) as caught:
        asking(script)(review(), trip=None, schema="l5_review")

    assert caught.value.code == "invalid_contract"
    problems = caught.value.details["problems"]
    assert problems[0]["path"] == "$.summary" and problems[0]["code"] == "type"


def bland(data):
    if "considered" in data["summary"]:
        return []
    return [Problem("$.summary", "bland", "The summary says nothing of the manuscript.")]


@pytest.mark.django_db
def test_what_the_layer_s_validator_refuses_is_repaired_once_and_then_refused(snapshot):
    assert schema_problems("l5_review", json.loads(GOOD)) == []
    script = Scripted(answer(GOOD), answer(GOOD.replace("synthetic", "considered")))
    result = asking(script)(review(), trip=None, schema="l5_review", validate=bland)
    assert "considered" in result.data["summary"] and len(script.requests) == 2

    twice = Scripted(answer(GOOD), answer(GOOD))
    with pytest.raises(ApiError) as caught:
        asking(twice)(review(), trip=None, schema="l5_review", validate=bland)
    (problem,) = caught.value.details["problems"]
    assert (problem["path"], problem["code"]) == ("$.summary", "bland")


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("first_answer", "code", "word"),
    [
        (answer(GOOD[:-1], finish_reason="length"), "truncated", "cut off"),
        (answer(GOOD, finish_reason="content_filter"), "not_completed", "content_filter"),
        (answer(None, finish_reason="tool_calls", tool_calls=True), "tool_call", "no tool"),
    ],
)
def test_a_cut_off_output_or_a_tool_call_is_refused_like_an_invalid_output_and_repaired_once(
    snapshot, first_answer, code, word
):
    script = Scripted(first_answer, answer(GOOD, usage=Usage(1000, 200)))
    result = asking(script)(review(), trip=None, schema="l5_review")

    first, second = rows()
    assert (first.status, first.error_category) == ("failed", "invalid_output")
    assert second.status == "succeeded" and result.model_call_id == second.id
    assert word in script.requests[1].messages[1]["content"]


@pytest.mark.django_db
def test_an_output_cut_off_twice_is_refused_and_never_accepted(snapshot):
    cut = answer(GOOD, finish_reason="length")
    script = Scripted(cut, cut, answer(GOOD))
    with pytest.raises(ApiError) as caught:
        asking(script)(review(), trip=None, schema="l5_review")
    assert caught.value.code == "invalid_contract"
    assert caught.value.details["problems"][0]["code"] == "truncated"
    assert len(script.requests) == 2


# --- 3. What the transport raises ----------------------------------------------------------


@pytest.mark.parametrize(
    ("raised", "code", "status", "retryable", "row_status", "actual", "known"),
    [
        (
            TransportError("rate_limited", retry_after=7.5),
            "rate_limited",
            429,
            True,
            "failed",
            0,
            True,
        ),
        (TransportError("overloaded"), "provider_overloaded", 503, True, "failed", 0, True),
        (
            TransportError("server_error"),
            "provider_unavailable",
            502,
            False,
            "unknown",
            None,
            False,
        ),
        (TransportError("timeout"), "outcome_unknown", 504, False, "unknown", None, False),
        (TransportError("connection"), "outcome_unknown", 504, False, "unknown", None, False),
        (TransportError("refused"), "provider_refused", 502, False, "failed", 0, True),
        (TransportError("bad_request"), "provider_refused", 502, False, "failed", 0, True),
        (TransportError("protocol"), "provider_unavailable", 502, False, "unknown", None, False),
        (TransportError("no_fixture"), "no_fixture", 503, False, "failed", 0, True),
    ],
)
@pytest.mark.django_db
def test_what_the_transport_raises_is_one_attempt_and_a_safe_error(
    snapshot, raised, code, status, retryable, row_status, actual, known
):
    # A valid answer waits behind the failure: it must not be taken.
    script = Scripted(raised, answer(GOOD))
    guard = Guard()
    with pytest.raises(ApiError) as caught:
        asking(script, guard)(review(), trip=None, schema="l5_review")

    error = caught.value
    assert (error.code, error.status, error.retryable) == (code, status, retryable)
    # The fixed sentence of the category for the caller, and nothing else.
    assert error.message == completer.SEEING[raised.category][1]
    assert error.details["category"] == raised.category
    assert caught.value.__cause__ is None and caught.value.__suppress_context__ is True
    assert len(script.requests) == 1  # no repair after any of these

    (row,) = rows()
    assert (row.status, row.error_category) == (row_status, raised.category)
    assert row.actual_cost_usd == (None if actual is None else Decimal(actual))
    # Where the actual figure comes from: the structural zero of an attempt
    # that never ran names no source; an unknown fate has none either.
    assert row.cost_source == ("" if actual is not None else "unknown")
    # An attempt that may have been billed keeps its estimate as its cost.
    assert row.estimated_cost_usd == cost_of(review())
    assert row.input_tokens is None and row.output_tokens is None
    assert error.details["model_call_id"] == str(row.id)

    (outcome,) = guard.outcomes
    assert outcome["cost_known"] is known
    assert outcome["estimated_cost_usd"] == str(row.estimated_cost_usd)
    assert outcome["actual_cost_usd"] == (None if actual is None else "0.00000000")


@pytest.mark.django_db
def test_the_retry_after_of_a_rate_limit_is_kept(snapshot):
    with pytest.raises(ApiError) as caught:
        asking(Scripted(TransportError("rate_limited", retry_after=7.5)))(
            review(), trip=None, schema="l5_review"
        )
    assert caught.value.details["retry_after"] == 8  # whole seconds, never rounded down
    with pytest.raises(ApiError) as caught:
        asking(Scripted(TransportError("rate_limited")))(review(), trip=None, schema="l5_review")
    assert caught.value.details["retry_after"] is None


@pytest.mark.django_db
def test_the_wait_of_a_rate_limit_reaches_the_job_runner(snapshot, trip):
    """The real error of the completer, passed to the runner: the job is asked
    again after the seconds the provider named, never earlier (PR-06 review
    M1: the runner read a name the completer never wrote)."""
    job = Job.objects.create(
        trip=trip,
        revision=trip.current_revision,
        operation="l5_review",
        input_hash="0" * 64,
        max_attempts=3,
    )
    script = Scripted(TransportError("rate_limited", retry_after=7.5), answer(GOOD))
    with pytest.raises(ApiError) as caught:
        asking(script)(review(), trip=trip, schema="l5_review", job=job)
    error = caught.value

    assert error.code == "rate_limited" and error.retryable is True
    assert error.details["retry_after"] == 8  # whole seconds, never rounded down
    seconds = error.details["retry_after_seconds"]
    assert 7.5 <= seconds <= 10.0  # the asked seconds, with the jitter of a third
    wait = runner.asked_wait(error)
    assert wait is not None and wait.total_seconds() >= 7.5

    now = timezone.now()
    verdict = runner._verdict(job, error, now)
    assert (verdict["status"], verdict["retryable"]) == (Status.FAILED, True)
    assert verdict["retry_after"] is not None
    assert (verdict["retry_after"] - now).total_seconds() >= 7.5


@pytest.mark.django_db
def test_a_rate_limit_without_a_wait_takes_the_backoff(snapshot, trip):
    job = Job.objects.create(
        trip=trip,
        revision=trip.current_revision,
        operation="l5_review",
        input_hash="0" * 64,
        max_attempts=3,
    )
    with pytest.raises(ApiError) as caught:
        asking(Scripted(TransportError("rate_limited"), answer(GOOD)))(
            review(), trip=trip, schema="l5_review", job=job
        )
    assert caught.value.details["retry_after"] is None
    assert "retry_after_seconds" not in caught.value.details
    assert runner.asked_wait(caught.value) is None  # the runner falls back to its backoff


@pytest.mark.django_db
def test_the_refusal_of_credentials_says_what_to_check_and_shows_nothing(
    snapshot, caplog, settings
):
    caplog.set_level(logging.DEBUG, logger="travelbook")
    key = "SENTINEL-LIVE-CREDENTIAL-0123456789"
    settings.RUNWARE_API_KEY = key
    script = Scripted(TransportError("refused", provider_request_id="req_1"), answer(GOOD))

    with pytest.raises(ApiError) as caught:
        asking(script)(review(), trip=None, schema="l5_review")

    error = caught.value
    assert (error.code, error.status) == ("provider_refused", 502) and error.retryable is False
    assert "RUNWARE_API_KEY" in error.message  # the name of the setting to check...
    assert key not in error.message  # ...never its value
    assert key not in caplog.text and key not in json.dumps(error.payload())
    assert "provider" in error.message.lower()


@pytest.mark.django_db
def test_an_answer_that_is_not_what_the_api_documents_is_refused_without_a_repair(snapshot):
    script = Scripted(answer(GOOD, choices=0), answer(GOOD))
    guard = Guard()
    with pytest.raises(ApiError) as caught:
        asking(script, guard)(review(), trip=None, schema="l5_review")
    assert (caught.value.code, caught.value.status) == ("provider_unavailable", 502)
    assert len(script.requests) == 1
    (row,) = rows()
    assert (row.status, row.error_category) == ("unknown", "protocol")


# The provider's own answers, through the real SDK over a mock HTTP transport,
# carried into a row and into the runner's verdict: a 503 is the one failure
# that ran nothing and may be asked again; a 502 is of unknown fate and is not.


@pytest.mark.django_db
def test_a_real_503_ends_failed_owing_nothing_and_is_asked_again_after_its_wait(snapshot, trip):
    provider = Provider(refused(503, headers={"retry-after": "5"}))
    job = Job.objects.create(
        trip=trip,
        revision=trip.current_revision,
        operation="l5_review",
        input_hash="0" * 64,
        max_attempts=3,
    )
    with pytest.raises(ApiError) as caught:
        asking(RunwareTransport(client=sdk_client(provider)), Guard())(
            review(), trip=trip, schema="l5_review", job=job
        )
    assert len(provider.asked) == 1  # one request: the SDK's retries are off

    (row,) = rows()
    assert (row.status, row.error_category, row.actual_cost_usd) == ("failed", "overloaded", 0)
    assert row.started_at is not None and row.finished_at is not None

    error = caught.value
    assert (error.code, error.status, error.retryable) == ("provider_overloaded", 503, True)
    assert error.details["category"] == "overloaded"
    assert error.details["retry_after"] == 5
    assert error.details["retry_after_seconds"] >= 5.0
    verdict = runner._verdict(job, error, timezone.now())
    assert (verdict["status"], verdict["retryable"]) == (Status.FAILED, True)
    assert verdict["retry_after"] is not None  # asked again on a later re-run


@pytest.mark.django_db
def test_a_real_502_is_of_unknown_fate_and_is_never_asked_again(snapshot, trip):
    provider = Provider(refused(502))
    job = Job.objects.create(
        trip=trip,
        revision=trip.current_revision,
        operation="l5_review",
        input_hash="0" * 64,
        max_attempts=3,
    )
    with pytest.raises(ApiError) as caught:
        asking(RunwareTransport(client=sdk_client(provider)), Guard())(
            review(), trip=trip, schema="l5_review", job=job
        )
    assert len(provider.asked) == 1

    (row,) = rows()
    assert (row.status, row.error_category) == ("unknown", "server_error")
    assert row.actual_cost_usd is None  # the estimate stays charged

    error = caught.value
    assert (error.code, error.retryable) == ("provider_unavailable", False)
    assert "retry_after_seconds" not in (error.details or {})
    verdict = runner._verdict(job, error, timezone.now())
    assert (verdict["status"], verdict["retryable"]) == (Status.FAILED, False)
    assert verdict["retry_after"] is None  # the job fails once; a person retries it


@pytest.mark.django_db
def test_a_real_429_carries_the_wait_into_the_row_and_the_verdict(snapshot, trip):
    provider = Provider(refused(429, headers={"retry-after": "6"}))
    job = Job.objects.create(
        trip=trip,
        revision=trip.current_revision,
        operation="l5_review",
        input_hash="0" * 64,
        max_attempts=3,
    )
    with pytest.raises(ApiError) as caught:
        asking(RunwareTransport(client=sdk_client(provider)), Guard())(
            review(), trip=trip, schema="l5_review", job=job
        )
    (row,) = rows()
    assert (row.status, row.error_category, row.actual_cost_usd) == ("failed", "rate_limited", 0)
    error = caught.value
    assert error.details["retry_after"] == 6
    assert runner.asked_wait(error).total_seconds() >= 6.0
    verdict = runner._verdict(job, error, timezone.now())
    assert verdict["retry_after"] is not None


# --- 4. Usage and cost as the provider reports them ----------------------------------------


@pytest.mark.django_db
def test_no_usage_reported_leaves_the_actual_unknown_and_the_estimate_held(snapshot):
    guard = Guard()
    result = asking(Scripted(answer(GOOD)), guard)(review(), trip=None, schema="l5_review")

    (row,) = rows()
    assert row.status == "succeeded"  # the answer is valid...
    assert (row.input_tokens, row.output_tokens, row.reasoning_tokens) == (None, None, None)
    assert row.actual_cost_usd is None  # ...and no number is guessed for it
    assert row.cost_source == "unknown" and row.provider_cost_usd is None
    assert row.estimated_cost_usd == cost_of(review())
    assert result.cost_usd is None
    assert result.usage == {
        "input_tokens": None,
        "output_tokens": None,
        "reasoning_tokens": None,
        "images": 0,
    }
    (outcome,) = guard.outcomes
    assert outcome["cost_known"] is False  # the estimate stays what the budget counts
    assert outcome["estimated_cost_usd"] == str(row.estimated_cost_usd)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("usage", "expected", "actual"),
    [
        (Usage(1000, 200), (1000, 200, None), Decimal("0.00080000")),
        # Reasoning is counted in the completion usage by the API: 800 are billed.
        (Usage(1000, 800, 300), (1000, 800, 300), Decimal("0.00170000")),
        (Usage(0, 0), (0, 0, None), Decimal("0.00000000")),
    ],
)
def test_reported_usage_is_kept_as_reported_and_priced_with_the_snapshot(
    snapshot, usage, expected, actual
):
    result = asking(Scripted(answer(GOOD, usage=usage)))(review(), trip=None, schema="l5_review")
    (row,) = rows()
    assert (row.input_tokens, row.output_tokens, row.reasoning_tokens) == expected
    assert row.actual_cost_usd == result.cost_usd == actual


@pytest.mark.django_db
def test_a_cost_the_provider_returns_is_used_only_when_it_reports_no_usage(snapshot):
    reported = asking(Scripted(answer(GOOD, cost_usd=Decimal("0.00012345"))))(
        review(), trip=None, schema="l5_review"
    )
    assert rows()[0].actual_cost_usd == reported.cost_usd == Decimal("0.00012345")
    (row,) = rows()
    assert (row.provider_cost_usd, row.cost_source) == (Decimal("0.00012345"), "provider")

    both = asking(Scripted(answer(GOOD, usage=Usage(1000, 200), cost_usd=Decimal("9"))))(
        review(), trip=None, schema="l5_review"
    )
    # With a usage, the cost comes from it and the price snapshot -- and the
    # provider's own figure is kept beside it (ruling F).
    second = rows()[1]
    assert second.actual_cost_usd == both.cost_usd == Decimal("0.00080000")
    assert (second.provider_cost_usd, second.cost_source) == (Decimal("9"), "usage")


@pytest.mark.django_db
def test_a_zero_without_usage_is_not_a_known_cost_until_the_snapshot_says_live(
    snapshot,
):
    """Ruling F: a provider cost of 0, with no usage to compute from, is the
    provider's word and nothing more; it is not a known cost while the
    snapshot has not seen the model live. The zero is still kept, beside an
    actual that stays unknown."""
    result = asking(Scripted(answer(GOOD, cost_usd=Decimal("0"))))(
        review(), trip=None, schema="l5_review"
    )
    (row,) = rows()
    assert (row.actual_cost_usd, row.provider_cost_usd, row.cost_source) == (
        None,
        Decimal("0.00000000"),
        "unknown",
    )
    assert row.status == "succeeded" and result.cost_usd is None


@pytest.mark.django_db
def test_a_zero_is_the_provider_s_word_when_the_snapshot_says_the_model_was_verified_live(
    snapshot, tmp_path, settings
):
    document = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    document["verified_live"] = True
    path = tmp_path / "models-verified-live.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    settings.MODEL_CONFIG_PATH = path

    result = asking(Scripted(answer(GOOD, cost_usd=Decimal("0"))))(
        review(), trip=None, schema="l5_review"
    )
    (row,) = rows()
    assert (row.actual_cost_usd, row.provider_cost_usd, row.cost_source) == (
        Decimal("0.00000000"),
        Decimal("0.00000000"),
        "provider",
    )
    assert result.cost_usd == Decimal("0.00000000")


@pytest.mark.django_db
def test_an_invalid_answer_that_was_billed_is_settled_for_what_it_cost(snapshot):
    guard = Guard()
    script = Scripted(
        answer(NOT_JSON, usage=Usage(1000, 400)), answer(GOOD, usage=Usage(1200, 200))
    )
    asking(script, guard)(review(), trip=None, schema="l5_review")

    first, second = rows()
    assert first.status == "failed" and first.actual_cost_usd == Decimal("0.00110000")
    assert second.actual_cost_usd == Decimal("0.00090000")
    assert [outcome["cost_known"] for outcome in guard.outcomes] == [True, True]


@pytest.mark.django_db
def test_the_actual_above_the_estimate_is_recorded_as_it_came(snapshot):
    # The estimate is an upper bound of the tokens; what the provider reports is
    # what is kept, even above it.
    result = asking(Scripted(answer(GOOD, usage=Usage(9_000_000, 9_000_000))))(
        review(), trip=None, schema="l5_review"
    )
    (row,) = rows()
    assert row.actual_cost_usd == Decimal("18.00000000") > row.estimated_cost_usd
    assert result.cost_usd == Decimal("18.00000000")


# --- 5. The vision request -----------------------------------------------------------------


def vision(data, media_type="image/webp", selector="asset:one") -> Prompt:
    return review(
        operation="l1",
        system="Describe only what is visible.",
        user="asset:one, 100 x 100.",
        images=(Image(data=data, media_type=media_type),),
        selector=selector,
    )


def test_the_handoff_example_is_a_valid_l1_output():
    assert schema_problems("l1", json.loads(L1_TEXT)) == []


@pytest.mark.django_db
def test_an_envelope_the_schema_cannot_see_is_repaired_once_then_refused(snapshot):
    """Ruling E: the whole contract is checked before an answer is accepted.
    The handoff's L1 example with an inverted box passes the schema and fails
    the envelope: it gets the one repair, and then ``invalid_contract`` names
    the box -- the layer is never handed an output its own rules refuse."""
    inverted = json.loads(L1_TEXT)
    inverted["objects"][0]["bbox_xyxy"] = [0.8, 0.2, 0.1, 0.7]
    text = json.dumps(inverted, ensure_ascii=False)
    script = Scripted(answer(text), answer(text))
    with pytest.raises(ApiError) as caught:
        asking(script)(vision(b"RIFF\x24\x00\x00\x00WEBPsynthetic-proxy"), trip=None, schema="l1")

    assert caught.value.code == "invalid_contract"
    (problem,) = caught.value.details["problems"]
    assert (problem["path"], problem["code"]) == ("$.objects[0].bbox_xyxy", "bbox")
    assert "xmin" in problem["message"]
    assert len(script.requests) == 2  # the one repair, with the problems in it
    note = script.requests[1].messages[1]["content"][-1]["text"]
    assert "bbox_xyxy" in note and "xmin" in note
    assert [(row.status, row.error_category) for row in rows()] == [
        ("failed", "invalid_output"),
        ("failed", "invalid_output"),
    ]


@pytest.mark.django_db
def test_the_vision_call_carries_one_picture_as_a_data_uri_of_the_caller_s_bytes(snapshot):
    import base64

    picture = b"RIFF\x30\x00\x00\x00WEBPsynthetic proxy, oriented and stripped"
    script = Scripted(answer(L1_TEXT, usage=Usage(2270, 500)))
    result = asking(script)(vision(picture), trip=None, schema="l1")

    request = script.requests[0]
    assert request.model == GEMMA and request.operation == "l1" and request.selector == "asset:one"
    system, user = request.messages
    assert system == {"role": "system", "content": "Describe only what is visible."}
    text, image = user["content"]
    assert text == {"type": "text", "text": "asset:one, 100 x 100."}
    assert image["type"] == "image_url"
    url = image["image_url"]["url"]
    assert url.startswith("data:image/webp;base64,")
    assert base64.b64decode(url.split(",", 1)[1]) == picture
    # No address and no path in what is sent.
    serialized = json.dumps(request.body())
    assert "http" not in serialized and "private-media" not in serialized and "\\" not in serialized

    (row,) = rows()
    assert row.status == "succeeded" and row.model == GEMMA
    used, bound = completer.estimate(vision(picture))
    gemma = (used * Decimal("1") + bound * Decimal("2")) / Decimal(1_000_000)  # $1 in, $2 out
    assert row.estimated_cost_usd == gemma.quantize(CENTS)
    assert result.model_call_id == row.id and result.usage["images"] == 1


@pytest.mark.django_db
def test_the_fingerprint_is_one_for_one_request_and_moves_with_the_picture(snapshot):
    webp = b"RIFF\x14\x00\x00\x00WEBP"
    for data in (webp + b"picture A", webp + b"picture A", webp + b"picture B"):
        asking(Scripted(answer(L1_TEXT)))(vision(data), trip=None, schema="l1")

    same, again, other = rows()
    assert same.request_fingerprint == again.request_fingerprint
    assert other.request_fingerprint != same.request_fingerprint
    assert len({same.request_fingerprint, other.request_fingerprint}) == 2


@pytest.mark.django_db
def test_a_picture_for_a_model_that_reads_none_is_refused_before_anything_is_written(
    snapshot, settings
):
    settings.RUNWARE_MODEL_L1 = FLASH  # the snapshot lists it as text only
    script = Scripted(answer(L1_TEXT))
    with pytest.raises(config.ConfigError, match=r"RUNWARE_MODEL_L1.*reads no image"):
        asking(script)(vision(b"bytes"), trip=None, schema="l1")
    assert script.requests == [] and ModelCall.objects.count() == 0


@pytest.mark.django_db
def test_one_l1_call_reads_one_photo_and_no_more(snapshot):
    """Spec/07: one image per L1 call. A prompt that carries two is refused
    before any row is written and before anything is asked."""
    script = Scripted(answer(L1_TEXT))
    two = tuple(
        Image(data=b"\x89PNG\r\n\x1a\n" + tail, media_type="image/png")
        for tail in (b" first picture", b" second picture")
    )
    with pytest.raises(config.ConfigError, match="one photo a call"):
        asking(script)(review(operation="l1", images=two), trip=None, schema="l1")
    assert script.requests == [] and ModelCall.objects.count() == 0


@pytest.mark.django_db
def test_the_repair_of_a_vision_call_keeps_the_picture_and_adds_the_note_last(snapshot):
    import base64

    picture = b"RIFF\x20\x00\x00\x00WEBPrepair-layout-picture"
    script = Scripted(answer(NOT_JSON), answer(L1_TEXT, usage=Usage(2270, 500)))
    result = asking(script)(vision(picture), trip=None, schema="l1")
    assert result.model_call_id == rows()[1].id

    original, repair = script.requests
    assert repair.has_images
    _text, image, note_part = repair.messages[1]["content"]
    assert image["type"] == "image_url"
    assert base64.b64decode(image["image_url"]["url"].split(",", 1)[1], validate=True) == picture
    note = note_part["text"]
    assert note.startswith(completer.REPAIR_HEAD)  # the problems come last, after the picture
    assert original.messages[1]["content"][1] == image  # the same picture travels twice
    assert "$: not_json" in note


def test_the_response_format_names_the_logical_call(snapshot):
    """The format the answer is asked for is part of what the call is: a
    request with a response format is another logical call, so a later
    snapshot that documents one moves the fingerprint."""
    plain = completer.logical_key(
        review(), schema="l5_review", model=FLASH, bound=config.output_bound("l5_review")
    )
    forced = completer.logical_key(
        review(),
        schema="l5_review",
        model=FLASH,
        bound=config.output_bound("l5_review"),
        response_format={"type": "json_object"},
    )
    assert plain != forced and len(plain) == len(forced) == 64


@pytest.mark.django_db
def test_two_calls_that_differ_only_in_the_format_have_two_fingerprints(snapshot):
    """(ruling V14 of the second review; (h)) The format feeds the
    fingerprint where the logical call is made: two complete calls that
    differ in nothing else carry two fingerprints, and the repair of a call
    asked with a format keeps the fingerprint of that call -- neither can be
    answered with the other's stored result."""
    script = Scripted(
        answer(GOOD, usage=Usage(1000, 200), provider_request_id="plain_1"),
        answer(GOOD, usage=Usage(1000, 200), provider_request_id="asked_1"),
        answer(NOT_JSON),
        answer(GOOD, usage=Usage(1000, 200), provider_request_id="repair_1"),
    )
    done = asking(script)
    done(review(), trip=None, schema="l5_review")
    with completer.response_format({"type": "json_object"}):
        done(review(), trip=None, schema="l5_review")
        done(review(user="Repair me."), trip=None, schema="l5_review")

    plain, asked, repair_original, repair = rows()
    assert plain.request_fingerprint != asked.request_fingerprint
    # A repair is another attempt of the same logical call, format included.
    assert repair_original.request_fingerprint == repair.request_fingerprint
    assert repair_original.request_fingerprint != plain.request_fingerprint
    # The same format asked again is the same logical call: one fingerprint.
    assert (
        completer.logical_key(
            review(),
            schema="l5_review",
            model=FLASH,
            bound=config.output_bound("l5_review"),
            response_format={"type": "json_object"},
        )
        == asked.request_fingerprint
    )


@pytest.mark.django_db
def test_a_job_of_another_trip_is_refused_before_any_row(snapshot, trip):
    from django.contrib.auth import get_user_model

    from travelbook.trips import services

    other_owner = get_user_model().objects.create_user(
        "another-owner", password="a passphrase for the test only"
    )
    other_trip = services.create_trip(other_owner, language="ru", consent=True)
    job = a_job(other_trip)
    script = Scripted(answer(GOOD))
    with pytest.raises(ValueError, match="another trip"):
        asking(script)(review(), trip=trip, schema="l5_review", job=job)
    assert script.requests == [] and ModelCall.objects.count() == 0


def test_the_gateway_reads_no_storage_the_picture_comes_from_the_caller():
    gateway = Path(config.__file__).resolve().parent
    for path in gateway.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        typing_only = {
            id(inner)
            for node in ast.walk(tree)
            if isinstance(node, ast.If) and "TYPE_CHECKING" in ast.unparse(node.test)
            for inner in ast.walk(node)
        }
        imported = {
            node.module or ""
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.level == 0 and id(node) not in typing_only
        } | {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.Import) and id(node) not in typing_only
            for alias in node.names
        }
        assert not any(
            name.startswith(("travelbook.core.storage", "django.core.files", "travelbook.trips"))
            for name in imported
        ), path.name
        assert "MEDIA_ROOT_PRIVATE" not in path.read_text(encoding="utf-8")


# --- The attempts of one logical call, counted across the re-runs of a job --


def a_job(trip, operation="l5_review", input_hash="0" * 64):
    return Job.objects.create(
        trip=trip,
        revision=trip.current_revision,
        operation=operation,
        input_hash=input_hash,
        max_attempts=3,
    )


@pytest.mark.django_db
def test_the_attempts_are_counted_across_the_re_runs_and_a_third_is_refused(snapshot, trip):
    """Ruling B: the count of the attempts of one logical call survives the
    re-runs of its job. The first run pays the call and the repair; a second
    run of the same job for the same request is refused before anything is
    written or asked."""
    job = a_job(trip)
    script = Scripted(answer(NOT_JSON), answer(GOOD, usage=Usage(1000, 200)))
    result = asking(script)(review(), trip=trip, schema="l5_review", job=job)
    assert result.model_call_id == rows()[1].id
    first, second = rows()
    assert (first.attempt, second.attempt) == (1, 2)

    again = Scripted(answer(GOOD))
    with pytest.raises(ApiError) as caught:
        asking(again)(review(), trip=trip, schema="l5_review", job=job)
    assert (caught.value.code, caught.value.status, caught.value.retryable) == (
        "attempts_exhausted",
        422,
        False,
    )
    assert caught.value.details["model_call_id"] == str(second.id)
    assert caught.value.job_id == str(job.pk)
    # Refused before anything was written or asked.
    assert again.requests == [] and ModelCall.objects.count() == 2
    # The job the runner sees: failed once, not asked again on its own.
    verdict = runner._verdict(job, caught.value, timezone.now())
    assert (verdict["status"], verdict["retryable"]) == (Status.FAILED, False)


@pytest.mark.django_db
def test_a_503_on_the_repair_is_not_an_attempt_and_the_re_run_makes_one_request(snapshot, trip):
    """Only rows that were sent count as paid attempts. The repair of the
    first attempt was refused with a 503 before it ran: its row is a
    record, not an attempt, and the re-run of the job makes its one
    remaining request -- the repair of its own first attempt."""
    job = a_job(trip)
    script = Scripted(
        answer(NOT_JSON),
        TransportError("overloaded", retry_after=5.0),
        answer(GOOD, usage=Usage(1000, 200)),
    )
    with pytest.raises(ApiError) as caught:
        asking(script)(review(), trip=trip, schema="l5_review", job=job)
    assert caught.value.code == "provider_overloaded"
    first, refused = rows()
    assert (first.attempt, first.error_category) == (1, "invalid_output")
    assert (refused.attempt, refused.error_category) == (2, "overloaded")
    assert refused.started_at is not None  # it was started; the provider never ran it

    result = asking(script)(review(), trip=trip, schema="l5_review", job=job)
    third = rows()[2]
    assert third.attempt == 2  # the sent row counted; the refused one did not
    assert third.request_fingerprint == first.request_fingerprint
    assert result.model_call_id == third.id
    assert len(script.requests) == 3  # one request on the re-run
    # The only attempt of the re-run: the plain request, no repair note --
    # a repair is numbered only within the call that judged an answer.
    assert script.requests[2].messages[1]["content"] == review().user


@pytest.mark.django_db
def test_two_rate_limits_are_not_attempts_and_the_call_still_gets_its_repair(snapshot, trip):
    """Two 429s never ran the request: neither row is an attempt, so the
    re-run asks the call again as attempt one -- and the valid answer still
    gets the one repair the logical call has."""
    job = a_job(trip)
    script = Scripted(
        TransportError("rate_limited", retry_after=3.0),
        TransportError("rate_limited", retry_after=3.0),
        answer(NOT_JSON),
        answer(GOOD, usage=Usage(1000, 200)),
    )
    for _ in range(2):
        with pytest.raises(ApiError) as caught:
            asking(script)(review(), trip=trip, schema="l5_review", job=job)
        assert caught.value.code == "rate_limited"
    assert [(row.attempt, row.error_category) for row in rows()] == [
        (1, "rate_limited"),
        (1, "rate_limited"),
    ]

    result = asking(script)(review(), trip=trip, schema="l5_review", job=job)
    assert [(row.attempt, row.status) for row in rows()] == [
        (1, "failed"),
        (1, "failed"),
        (1, "failed"),
        (2, "succeeded"),
    ]
    assert result.model_call_id == rows()[3].id
    assert len(script.requests) == 4


@pytest.mark.django_db
def test_a_paying_transport_refuses_a_call_without_a_job(snapshot):
    """A transport that can pay is never asked without a job: a paid attempt
    without the record of its logical call could not be counted, settled or
    ended by a person. Nothing is written and nothing is asked."""
    provider = Provider(refused(503))
    script = RunwareTransport(client=sdk_client(provider))
    with pytest.raises(ValueError, match="belongs to a job"):
        asking(script, Guard())(review(), trip=None, schema="l5_review")
    assert provider.asked == [] and ModelCall.objects.count() == 0


@pytest.mark.django_db
def test_the_offline_adapter_makes_a_call_without_a_job(snapshot):
    """A call that belongs to no job is the caller's responsibility: over
    the offline adapter -- which cannot pay -- it is made, and every one of
    its calls starts at attempt one."""
    for _ in range(3):
        script = Scripted(answer(GOOD))
        asking(script)(review(), trip=None, schema="l5_review")
        assert rows()[-1].attempt == 1


@pytest.mark.django_db
def test_the_message_of_exhausted_attempts_reaches_the_caller(snapshot, trip):
    """The words are not documentation: the error the caller gets carries
    them -- a retry does not reset the count, and the way to ask again is a
    new revision of the input."""
    job = a_job(trip)
    script = Scripted(answer(NOT_JSON), answer(GOOD, usage=Usage(1000, 200)))
    result = asking(script)(review(), trip=trip, schema="l5_review", job=job)
    assert result.model_call_id == rows()[1].id  # the call and its repair

    with pytest.raises(ApiError) as caught:
        asking(Scripted(answer(GOOD)))(review(), trip=trip, schema="l5_review", job=job)
    assert caught.value.message == completer.ATTEMPTS_EXHAUSTED_MESSAGE
    assert "a retry does not reset the count" in caught.value.message
    assert "a new revision" in caught.value.message


def test_a_figure_is_bounded_after_it_is_rounded_up():
    """The rounding comes before the width check: twelve integer digits that
    round up to thirteen are a fault, and eleven that round up to the width
    the column keeps are kept."""
    with pytest.raises(completer._AbsurdFigure):
        completer._figure(Decimal("999999999999.999999999"), "cost")
    assert completer._figure(Decimal("99999999999.999999999"), "cost") == Decimal(
        "100000000000.00000000"
    )
    with pytest.raises(completer._AbsurdFigure):
        completer._figure(Decimal("1E+300"), "cost")
    assert completer._figure(Decimal("0.000000005"), "cost") == Decimal("0.00000001")


@pytest.mark.django_db
def test_a_check_the_caller_hands_in_runs_before_the_repair_too(snapshot, trip):
    """Before every paid attempt -- the repair included -- the completer runs
    the ``still_held`` check the caller handed in, with the job as its
    argument. The job was canceled between the answers: the repair writes
    nothing and asks nothing, and the caller's own conflict propagates."""
    job = a_job(trip)
    checks: list[Any] = []

    def still_held(checked):
        checks.append(checked)
        if len(checks) > 1:
            raise ApiError(
                "conflict",
                "The job is no longer held.",
                409,
                {"job_id": str(checked.pk)},
                retryable=False,
                job_id=str(checked.pk),
            )

    script = Scripted(answer(NOT_JSON), answer(GOOD))
    with pytest.raises(ApiError) as caught:
        asking(script)(review(), trip=trip, schema="l5_review", job=job, still_held=still_held)

    assert caught.value.code == "conflict"  # the caller's own fault propagates
    assert len(script.requests) == 1  # the repair was never asked
    (row,) = rows()
    assert (row.status, row.error_category, row.attempt) == ("failed", "invalid_output", 1)
    assert ModelCall.objects.count() == 1  # no row for the repair
    assert [checked.pk for checked in checks] == [job.pk, job.pk]  # run with the job, both times


@pytest.mark.django_db
def test_a_check_the_caller_hands_in_runs_before_the_first_attempt(snapshot, trip):
    """The check runs before the first attempt as well: a job that lost its
    lease before the call pays nothing at all."""
    job = a_job(trip)

    def still_held(checked):
        raise ApiError("conflict", "The revision moved on.", 409, retryable=False)

    script = Scripted(answer(GOOD))
    with pytest.raises(ApiError) as caught:
        asking(script)(review(), trip=trip, schema="l5_review", job=job, still_held=still_held)
    assert caught.value.code == "conflict"
    assert script.requests == [] and ModelCall.objects.count() == 0


@pytest.mark.django_db
def test_a_row_a_dead_worker_left_prepared_is_settled_unknown_and_the_re_run_refused(
    snapshot, trip
):
    """Ruling C: a prepared row of the key, started longer ago than the
    timeout of the transport, was sent and never answered. It is settled
    unknown -- its estimate stays charged, the guard is told -- and the new
    call is refused with nothing asked of the provider."""
    job = a_job(trip)
    model = config.model_for("l5_review")
    dead = ModelCall.objects.create(
        job=job,
        operation="l5_review",
        attempt=1,
        model=model,
        request_fingerprint=completer.logical_key(
            review(), schema="l5_review", model=model, bound=config.output_bound("l5_review")
        ),
        prompt_version=VERSION,
        config_version="synthetic-test-snapshot-1",
        price_snapshot=config.prices(model).snapshot(model),
        estimated_cost_usd=cost_of(review()),
        started_at=timezone.now() - timedelta(seconds=transport.TEXT_TIMEOUT_SECONDS + 30),
    )
    guard = Guard()
    script = Scripted(answer(GOOD))
    with pytest.raises(ApiError) as caught:
        asking(script, guard)(review(), trip=trip, schema="l5_review", job=job)

    error = caught.value
    assert (error.code, error.status, error.retryable) == ("outcome_unknown", 504, False)
    assert error.details["model_call_id"] == str(dead.id)
    assert script.requests == []  # nothing was asked on this re-run
    assert ModelCall.objects.count() == 1  # and nothing was written either
    (row,) = rows()
    assert (row.status, row.error_category) == ("unknown", "timeout")
    assert row.finished_at is not None and row.actual_cost_usd is None
    (outcome,) = guard.outcomes
    assert outcome["status"] == "unknown" and outcome["error_category"] == "timeout"
    assert outcome["cost_known"] is False and outcome["actual_cost_usd"] is None


@pytest.mark.django_db
def test_a_prepared_row_within_its_timeout_blocks_and_names_the_wait(snapshot, trip):
    """A prepared row of the key that has a ``started_at`` always blocks a
    new paid call. Inside the timeout of the transport the row may still be
    answered by its worker: the refusal is retryable and names what is left
    of the timeout, and nothing is written and nothing is asked."""
    job = a_job(trip)
    model = config.model_for("l5_review")
    age = 2
    ModelCall.objects.create(
        job=job,
        operation="l5_review",
        attempt=1,
        model=model,
        request_fingerprint=completer.logical_key(
            review(), schema="l5_review", model=model, bound=config.output_bound("l5_review")
        ),
        prompt_version=VERSION,
        config_version="synthetic-test-snapshot-1",
        price_snapshot=config.prices(model).snapshot(model),
        estimated_cost_usd=cost_of(review()),
        started_at=timezone.now() - timedelta(seconds=age),
    )
    script = Scripted(answer(GOOD))
    with pytest.raises(ApiError) as caught:
        asking(script)(review(), trip=trip, schema="l5_review", job=job)

    error = caught.value
    assert (error.code, error.status, error.retryable) == ("attempt_underway", 429, True)
    left = transport.TEXT_TIMEOUT_SECONDS - age
    assert 0 < error.details["retry_after_seconds"] <= left
    assert error.details["model_call_id"] == str(rows()[0].id)
    assert error.job_id == str(job.pk)
    assert script.requests == []  # nothing was asked while the row stands
    assert ModelCall.objects.count() == 1  # and nothing was written either
    (row,) = rows()
    assert row.status == "prepared"  # untouched: its worker may still answer it
    # The runner waits what was named before the job is asked again.
    wait = runner.asked_wait(error)
    assert wait is not None and wait.total_seconds() <= transport.TEXT_TIMEOUT_SECONDS


@pytest.mark.django_db
def test_the_re_run_after_the_wait_finds_the_row_past_its_timeout(snapshot, trip):
    """The re-run that comes after the named wait finds the prepared row
    past the timeout: it is settled ``unknown`` and the call is refused as
    today -- not retryable, nothing asked."""
    job = a_job(trip)
    model = config.model_for("l5_review")
    fingerprint = completer.logical_key(
        review(), schema="l5_review", model=model, bound=config.output_bound("l5_review")
    )
    row = ModelCall.objects.create(
        job=job,
        operation="l5_review",
        attempt=1,
        model=model,
        request_fingerprint=fingerprint,
        prompt_version=VERSION,
        config_version="synthetic-test-snapshot-1",
        price_snapshot=config.prices(model).snapshot(model),
        estimated_cost_usd=cost_of(review()),
        started_at=timezone.now() - timedelta(seconds=2),
    )
    script = Scripted(answer(GOOD))
    with pytest.raises(ApiError) as caught:
        asking(script)(review(), trip=trip, schema="l5_review", job=job)
    assert caught.value.code == "attempt_underway"  # the wait is named

    # The wait passes (the row's own worker never answered), and the job is
    # asked again.
    ModelCall.objects.filter(pk=row.pk).update(
        started_at=timezone.now() - timedelta(seconds=transport.TEXT_TIMEOUT_SECONDS + 5)
    )
    with pytest.raises(ApiError) as caught:
        asking(script)(review(), trip=trip, schema="l5_review", job=job)

    error = caught.value
    assert (error.code, error.status, error.retryable) == ("outcome_unknown", 504, False)
    assert script.requests == []  # nothing was asked on either re-run
    assert ModelCall.objects.count() == 1
    (row,) = rows()
    assert (row.status, row.error_category) == ("unknown", "timeout")


@pytest.mark.django_db
def test_a_never_started_row_within_its_timeout_blocks_and_names_the_wait(snapshot, trip):
    """A ``prepared`` row without a ``started_at`` blocks exactly like a
    started one: the worker that wrote it may still be about to ask. The
    refusal is retryable, the wait is counted from ``created_at``, and the
    row stands untouched -- nothing settled, nothing asked."""
    job = a_job(trip)
    model = config.model_for("l5_review")
    age = 2
    row = ModelCall.objects.create(
        job=job,
        operation="l5_review",
        attempt=1,
        model=model,
        request_fingerprint=completer.logical_key(
            review(), schema="l5_review", model=model, bound=config.output_bound("l5_review")
        ),
        prompt_version=VERSION,
        config_version="synthetic-test-snapshot-1",
        price_snapshot=config.prices(model).snapshot(model),
        estimated_cost_usd=cost_of(review()),
    )
    # ``created_at`` is ``auto_now_add``: the age of the row is written here.
    ModelCall.objects.filter(pk=row.pk).update(created_at=timezone.now() - timedelta(seconds=age))
    guard = Guard()
    script = Scripted(answer(GOOD))
    with pytest.raises(ApiError) as caught:
        asking(script, guard)(review(), trip=trip, schema="l5_review", job=job)

    error = caught.value
    assert (error.code, error.status, error.retryable) == ("attempt_underway", 429, True)
    left = transport.TEXT_TIMEOUT_SECONDS - age
    assert 0 < error.details["retry_after_seconds"] <= left
    assert error.details["model_call_id"] == str(rows()[0].id)
    assert script.requests == []  # nothing was asked while the row stands
    assert ModelCall.objects.count() == 1
    (row,) = rows()
    assert (row.status, row.started_at) == ("prepared", None)  # untouched, never started
    assert guard.outcomes == []  # and nothing was settled


@pytest.mark.django_db
def test_a_never_started_row_past_its_timeout_is_settled_and_the_call_gets_its_repair(
    snapshot, trip
):
    """Past the timeout a row that was never started is settled ``failed``
    at the known cost of 0 -- nothing was sent -- and the guard is told as
    for any end. It is not an attempt, in this run or a later one: the call
    goes on as attempt one and still gets the one repair."""
    job = a_job(trip)
    model = config.model_for("l5_review")
    row = ModelCall.objects.create(
        job=job,
        operation="l5_review",
        attempt=1,
        model=model,
        request_fingerprint=completer.logical_key(
            review(), schema="l5_review", model=model, bound=config.output_bound("l5_review")
        ),
        prompt_version=VERSION,
        config_version="synthetic-test-snapshot-1",
        price_snapshot=config.prices(model).snapshot(model),
        estimated_cost_usd=cost_of(review()),
    )
    ModelCall.objects.filter(pk=row.pk).update(
        created_at=timezone.now() - timedelta(seconds=transport.TEXT_TIMEOUT_SECONDS + 5)
    )
    guard = Guard()
    script = Scripted(answer(NOT_JSON), answer(GOOD, usage=Usage(1000, 200)))
    result = asking(script, guard)(review(), trip=trip, schema="l5_review", job=job)

    unstated, first, second = rows()
    assert (unstated.status, unstated.error_category) == ("failed", "internal")
    assert unstated.started_at is None  # it never started
    assert unstated.actual_cost_usd == 0  # nothing ran: the known cost of 0
    assert unstated.finished_at is not None
    assert [outcome["status"] for outcome in guard.outcomes] == ["failed", "failed", "succeeded"]
    assert (guard.outcomes[0]["cost_known"], guard.outcomes[0]["actual_cost_usd"]) == (
        True,
        "0.00000000",
    )
    # The settled row was not an attempt: the call is numbered from one and
    # the valid answer still gets the one repair.
    assert (first.attempt, first.error_category) == (1, "invalid_output")
    assert (second.attempt, second.status) == (2, "succeeded")
    assert second.id == result.model_call_id
    note = script.requests[1].messages[1]["content"]
    assert note.startswith(review().user) and "not JSON" in note


@pytest.mark.django_db
def test_a_second_prepared_row_of_one_key_is_refused(snapshot, trip):
    """(PR-06) One prepared row per logical call of one job: the partial
    unique index refuses the write of a second, and what the caller sees is
    the retryable ``attempt_underway`` -- the row that stands is another
    worker's attempt."""
    job = a_job(trip)
    model = config.model_for("l5_review")
    fingerprint = completer.logical_key(
        review(), schema="l5_review", model=model, bound=config.output_bound("l5_review")
    )
    ModelCall.objects.create(
        job=job,
        operation="l5_review",
        attempt=1,
        model=model,
        request_fingerprint=fingerprint,
        prompt_version=VERSION,
        config_version=completer.config.version(),
        price_snapshot=config.prices(model).snapshot(model),
        estimated_cost_usd=cost_of(review()),
    )
    guard = Guard()
    script = Scripted(answer(GOOD))

    with pytest.raises(ApiError) as caught:
        asking(script, guard)(review(), trip=trip, schema="l5_review", job=job)

    error = caught.value
    assert (error.code, error.status, error.retryable) == ("attempt_underway", 429, True)
    assert script.requests == []  # nothing was asked on another worker's attempt
    assert ModelCall.objects.count() == 1  # the standing row, and no second one
    assert guard.outcomes == []


@pytest.mark.django_db
def test_a_row_that_started_between_the_read_and_the_expiry_is_not_settled(
    snapshot, trip, monkeypatch
):
    """(PR-06, ruling L2) The settlement of a never-started row holds to
    ``started_at IS NULL``: a row that started between the read and the
    settlement is not settled failed at 0 -- it was sent, its fate is
    unknown, and the new call is refused ``attempt_underway``. Nothing was
    asked by this run."""
    job = a_job(trip)
    model = config.model_for("l5_review")
    row = ModelCall.objects.create(
        job=job,
        operation="l5_review",
        attempt=1,
        model=model,
        request_fingerprint=completer.logical_key(
            review(), schema="l5_review", model=model, bound=config.output_bound("l5_review")
        ),
        prompt_version=VERSION,
        config_version=completer.config.version(),
        price_snapshot=config.prices(model).snapshot(model),
        estimated_cost_usd=cost_of(review()),
    )
    ModelCall.objects.filter(pk=row.pk).update(
        created_at=timezone.now() - timedelta(seconds=transport.TEXT_TIMEOUT_SECONDS + 5)
    )
    real_now = completer.timezone.now
    started = []

    def now():
        moment = real_now()
        if not started:
            # The start write of the worker that holds the row, between the
            # read of the count and the settlement of the expiry.
            started.append(moment)
            ModelCall.objects.filter(pk=row.pk).update(started_at=moment)
        return moment

    monkeypatch.setattr(completer.timezone, "now", now)
    guard = Guard()
    script = Scripted(answer(GOOD))

    with pytest.raises(ApiError) as caught:
        asking(script, guard)(review(), trip=trip, schema="l5_review", job=job)

    error = caught.value
    assert (error.code, error.status, error.retryable) == ("attempt_underway", 429, True)
    assert error.details["retry_after_seconds"] > 0
    assert script.requests == []
    kept = ModelCall.objects.get(pk=row.pk)
    assert kept.started_at is not None and kept.status == "prepared"  # not ours to settle
    assert guard.outcomes == []


@pytest.mark.django_db
def test_the_unknown_fate_the_caller_reads_is_the_row_that_was_sent(snapshot, trip):
    """(PR-06, ruling L3) The refusal of an expired row names the row that
    was SENT and never answered -- its id is in the details, so a person can
    find what may have been billed; a row that was never started was settled
    failed at 0, and is not the fate the caller asks about."""
    job = a_job(trip)
    model = config.model_for("l5_review")
    sent = ModelCall.objects.create(
        job=job,
        operation="l5_review",
        attempt=1,
        model=model,
        request_fingerprint=completer.logical_key(
            review(), schema="l5_review", model=model, bound=config.output_bound("l5_review")
        ),
        prompt_version=VERSION,
        config_version=completer.config.version(),
        price_snapshot=config.prices(model).snapshot(model),
        estimated_cost_usd=cost_of(review()),
    )
    # Started, and past its timeout: the wait is counted from started_at,
    # so the start itself must be older than the timeout of the transport.
    ModelCall.objects.filter(pk=sent.pk).update(
        created_at=timezone.now() - timedelta(seconds=transport.TEXT_TIMEOUT_SECONDS + 30),
        started_at=timezone.now() - timedelta(seconds=transport.TEXT_TIMEOUT_SECONDS + 5),
    )
    guard = Guard()
    script = Scripted(answer(GOOD))

    with pytest.raises(ApiError) as caught:
        asking(script, guard)(review(), trip=trip, schema="l5_review", job=job)

    error = caught.value
    assert (error.code, error.status, error.retryable) == ("outcome_unknown", 504, False)
    assert error.details["model_call_id"] == str(sent.id)  # the one that was sent
    kept = ModelCall.objects.get(pk=sent.pk)
    assert (kept.status, kept.error_category) == ("unknown", "timeout")
    assert kept.actual_cost_usd is None  # held until a person ends it
    assert [outcome["status"] for outcome in guard.outcomes] == ["unknown"]
    assert script.requests == []


@pytest.mark.django_db
def test_a_row_settled_between_the_reserve_and_the_request_is_not_asked(snapshot, trip):
    """The write that starts the attempt holds to the row it saw: a row that
    was settled meanwhile is no longer ours to ask, and no request is
    sent."""
    job = a_job(trip)

    class Settling(Guard):
        def reserve(self, call):
            # Another settler (a concurrent pass, a person) ends the row
            # while the attempt stands ready.
            ModelCall.objects.filter(pk=call.pk).update(
                status=Status.FAILED,
                error_category=ErrorCategory.BUDGET,
                actual_cost_usd=0,
                cost_source="",
                finished_at=timezone.now(),
            )

    script = Scripted(answer(GOOD))
    guard = Settling()
    with pytest.raises(ApiError) as caught:
        asking(script, guard)(review(), trip=trip, schema="l5_review", job=job)

    error = caught.value
    # The verdict of a row not ours to ask: of unknown fate, 504, and the
    # runner does not ask the job again on its own (PR-06).
    assert (error.code, error.status, error.retryable) == ("outcome_unknown", 504, False)
    assert script.requests == []  # no request was sent on a row not ours
    (row,) = rows()
    assert row.status == "failed"  # it keeps the settlement the other settler wrote
    assert row.started_at is None  # and the start write wrote nothing
    assert guard.outcomes == []  # nothing was settled twice, and the guard told once


@pytest.mark.django_db
def test_a_fault_that_is_not_the_validator_s_is_not_a_validator_fault(snapshot, trip, monkeypatch):
    """(PR-06) The label of the fault names its cause: a fault of the
    attempt that is not the validator's is settled unknown and raised as
    ``outcome_unknown`` -- never ``validator_fault`` -- and the caller's
    error is chained to it: the fault keeps its own cause."""
    job = a_job(trip)
    fault = RuntimeError("the reading of the answer blew up")

    def broken(response, schema):
        raise fault

    monkeypatch.setattr(completer, "judge", broken)
    script = Scripted(answer(GOOD))
    with pytest.raises(ApiError) as caught:
        asking(script, Guard())(review(), trip=trip, schema="l5_review", job=job)

    error = caught.value
    assert (error.code, error.status, error.retryable) == ("outcome_unknown", 504, False)
    assert error.__cause__ is fault  # chained: the fault keeps its own cause
    assert error.details["model_call_id"] == str(rows()[-1].id)
    (row,) = rows()
    assert (row.status, row.error_category) == ("unknown", "internal")
    assert row.actual_cost_usd is None  # the answer cost nothing that is known


# --- The guard of PR-07 --------------------------------------------------------------------


@pytest.mark.django_db
def test_a_call_the_guard_refuses_is_over_before_anything_is_asked_and_its_record_says_so(snapshot):
    events = []
    script = Scripted(answer(GOOD))
    script.events = events
    guard = Guard(events, refuse={1})

    with pytest.raises(ApiError) as caught:
        asking(script, guard)(review(), trip=None, schema="l5_review")

    assert (caught.value.code, caught.value.status) == ("budget_exhausted", 429)
    assert script.requests == []
    (row,) = rows()
    assert (row.status, row.error_category) == ("failed", "budget")
    assert row.actual_cost_usd == 0 and row.started_at is None and row.finished_at is not None
    assert row.estimated_cost_usd == cost_of(review())  # what it would have cost is kept
    assert events == ["reserve 1 prepared"]  # nothing to settle: nothing was reserved


@pytest.mark.django_db
def test_the_guard_stands_in_front_of_the_repair_too(snapshot):
    events = []
    script = Scripted(answer(NOT_JSON), answer(GOOD))
    script.events = events
    guard = Guard(events, refuse={2})

    with pytest.raises(ApiError) as caught:
        asking(script, guard)(review(), trip=None, schema="l5_review")

    assert caught.value.code == "budget_exhausted"
    assert len(script.requests) == 1  # the first call was made and paid for
    first, second = rows()
    assert (first.status, first.error_category) == ("failed", "invalid_output")
    assert (second.status, second.error_category) == ("failed", "budget")
    assert second.actual_cost_usd == 0 and second.started_at is None
    assert [outcome["status"] for outcome in guard.outcomes] == ["failed"]


@pytest.mark.django_db
def test_a_fault_of_the_guard_leaves_no_prepared_row_and_asks_nothing(snapshot):
    class Faulty(Guard):
        def reserve(self, call):
            raise RuntimeError("guard-fault")

    script = Scripted(answer(GOOD))
    with pytest.raises(RuntimeError, match="guard-fault"):
        asking(script, Faulty())(review(), trip=None, schema="l5_review")

    assert script.requests == []
    (row,) = rows()
    assert (row.status, row.error_category, row.actual_cost_usd) == ("failed", "internal", 0)
    assert row.started_at is None and row.finished_at is not None


# --- Faults --------------------------------------------------------------------------------


@pytest.mark.django_db
def test_a_fault_of_the_gateway_is_of_unknown_fate_and_its_text_stays_out_of_the_log(
    snapshot, caplog
):
    caplog.set_level(logging.DEBUG, logger="travelbook")
    private_text = "SENTINEL-RAW-EXCEPTION-MESSAGE with a header and a body"
    with pytest.raises(ApiError) as caught:
        asking(Scripted(RuntimeError(private_text)))(review(), trip=None, schema="l5_review")

    assert (caught.value.code, caught.value.status) == ("outcome_unknown", 504)
    assert caught.value.retryable is False and private_text not in caught.value.message
    (row,) = rows()
    assert (row.status, row.error_category, row.actual_cost_usd) == ("unknown", "internal", None)
    assert row.estimated_cost_usd == cost_of(review())
    # The frames are for the log; the message of the exception is not.
    assert "RuntimeError" in caplog.text and "test_gateway_completer.py" in caplog.text
    assert private_text not in caplog.text


@pytest.mark.django_db
def test_a_fault_of_the_layer_s_validator_ends_the_row_and_is_not_asked_again(snapshot, trip):
    """A validator of the layer that raises instead of returning problems
    ends the row ``failed`` for what the answer cost, and the caller sees a
    non-retryable ``validator_fault`` with the id of the row: the runner
    does not ask the job again, for asking again would raise the same
    fault."""

    def broken(data):
        raise KeyError("validator-fault")

    job = a_job(trip)
    script = Scripted(answer(GOOD, usage=Usage(1000, 200)))
    with pytest.raises(ApiError) as caught:
        asking(script)(review(), trip=trip, schema="l5_review", validate=broken, job=job)

    error = caught.value
    assert (error.code, error.status, error.retryable) == ("validator_fault", 422, False)
    assert error.details["model_call_id"] == str(rows()[0].id)
    (row,) = rows()
    assert (row.status, row.error_category) == ("failed", "internal")
    assert row.actual_cost_usd == Decimal("0.00080000")  # the answer was paid for
    # The runner's verdict: failed once, never queued again.
    verdict = runner._verdict(job, error, timezone.now())
    assert (verdict["status"], verdict["retryable"], verdict["retry_after"]) == (
        Status.FAILED,
        False,
        None,
    )


# --- No settle hangs (ruling I) ------------------------------------------------------------


@pytest.mark.django_db
def test_a_base_exception_from_the_transport_ends_the_row_and_tells_the_guard(snapshot):
    """Ruling I: even a ``BaseException`` -- an interrupt, an exit -- between
    the reservation and the settlement ends the row (unknown: what the
    attempt did is not known), tells the guard once, and is raised again as
    a non-retryable ``outcome_unknown``. Nothing stays ``prepared``."""
    guard = Guard()
    with pytest.raises(ApiError) as caught:
        asking(Scripted(KeyboardInterrupt()), guard)(review(), trip=None, schema="l5_review")
    error = caught.value
    assert (error.code, error.status, error.retryable) == ("outcome_unknown", 504, False)

    (row,) = rows()
    assert (row.status, row.error_category) == ("unknown", "internal")
    assert row.actual_cost_usd is None and row.finished_at is not None
    (outcome,) = guard.outcomes  # told exactly once
    assert outcome["status"] == "unknown" and outcome["cost_known"] is False


@pytest.mark.django_db
def test_a_guard_that_faults_while_settling_leaves_the_answer_and_is_told_once(snapshot, caplog):
    """The settlement stands even when the guard's own bookkeeping raises:
    the row is written once, the answer goes back to the layer, and the
    guard is told exactly once -- the fault is logged, not raised."""
    told = []

    class Faulty(Guard):
        def settle(self, call, outcome):
            told.append(outcome["status"])
            raise RuntimeError("guard-fault")

    caplog.set_level(logging.DEBUG, logger="travelbook")
    result = asking(Scripted(answer(GOOD, usage=Usage(1000, 200))), Faulty())(
        review(), trip=None, schema="l5_review"
    )
    assert result.cost_usd == Decimal("0.00080000")
    (row,) = rows()
    # The row keeps its own settlement: the answer was accepted and priced.
    assert (row.status, row.actual_cost_usd) == ("succeeded", Decimal("0.00080000"))
    assert row.finished_at is not None
    assert told == ["succeeded"]  # told exactly once
    assert "RuntimeError" in caplog.text  # the fault of the guard is logged


@pytest.mark.django_db
def test_two_ends_of_one_row_settle_the_guard_once(snapshot):
    """``_end`` is write-once: the statement holds to the row it saw, so a
    second end of the same row writes nothing and tells the guard nothing."""
    guard = Guard()
    done = make_completer(transport=Scripted(answer(GOOD)), guard=guard)
    model = config.model_for("l5_review")
    call = ModelCall.objects.create(
        operation="l5_review",
        attempt=1,
        model=model,
        request_fingerprint="a" * 64,
        prompt_version=VERSION,
        config_version="synthetic-test-snapshot-1",
        price_snapshot=config.prices(model).snapshot(model),
        input_bound=100,
        output_bound=config.output_bound("l5_review"),
        estimated_cost_usd=cost_of(review()),
    )
    done._end(call, None, Status.SUCCEEDED, "", Usage(), Decimal("0.00080000"), "", source="usage")
    done._end(call, None, Status.FAILED, ErrorCategory.TIMEOUT, Usage(), None, "")

    (row,) = rows()
    assert (row.status, row.error_category) == ("succeeded", "")  # the first end stands
    assert [outcome["status"] for outcome in guard.outcomes] == ["succeeded"]  # told once


@pytest.mark.django_db
@pytest.mark.parametrize(
    "answer_",
    [
        answer(GOOD, cost_usd=Decimal("1E+300")),  # a cost no column keeps
        answer(GOOD, usage=Usage(10**400, 10**400)),  # counts no column keeps
    ],
)
def test_an_absurd_figure_is_a_fault_of_the_gateway_and_not_a_settlement(snapshot, answer_):
    guard = Guard()
    with pytest.raises(ApiError) as caught:
        asking(Scripted(answer_), guard)(review(), trip=None, schema="l5_review")
    error = caught.value
    assert (error.code, error.retryable) == ("outcome_unknown", False)

    (row,) = rows()
    assert (row.status, row.error_category) == ("unknown", "internal")
    assert row.actual_cost_usd is None
    assert row.input_tokens is None and row.output_tokens is None  # nothing absurd is written
    (outcome,) = guard.outcomes  # told exactly once
    assert outcome["cost_known"] is False and outcome["actual_cost_usd"] is None


# --- 7. The configuration, before anything is written --------------------------------------


@pytest.mark.django_db
def test_a_model_missing_from_the_snapshot_makes_no_row_and_no_call(snapshot, settings):
    settings.RUNWARE_MODEL_L5 = "deepseek:v9@not-listed"
    script = Scripted(answer(GOOD))
    guard = Guard()
    with pytest.raises(config.ConfigError, match="RUNWARE_MODEL_L5"):
        asking(script, guard)(review(), trip=None, schema="l5_review")
    assert script.requests == [] and ModelCall.objects.count() == 0 and guard.events == []
    # No other model was taken instead: L5 still names the model that is not listed.
    assert config.MODEL_SETTINGS["l5_review"] == "RUNWARE_MODEL_L5"


@pytest.mark.django_db
def test_a_model_without_prices_makes_no_call(snapshot, settings):
    settings.RUNWARE_MODEL_L5 = "deepseek:v4.1@flash"
    script = Scripted(answer(GOOD))
    with pytest.raises(config.ConfigError, match="no token prices"):
        asking(script)(review(), trip=None, schema="l5_review")
    assert script.requests == [] and ModelCall.objects.count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("prompt", "schema", "reason"),
    [
        (review(prompt_version=""), "l5_review", "prompt_version"),
        (review(prompt_version="1.2.3"), "l5_review", "prompt_version"),
        (review(operation="art_edit"), "l5_review", "makes no text call"),
        (review(operation="render"), "l5_review", "makes no text call"),
        (review(), "no_such_contract", "no such contract"),
    ],
)
def test_what_a_caller_gets_wrong_is_refused_before_anything_is_paid(
    snapshot, prompt, schema, reason
):
    script = Scripted(answer(GOOD))
    with pytest.raises((ValueError, config.ConfigError), match=reason):
        asking(script)(prompt, trip=None, schema=schema)
    assert script.requests == [] and ModelCall.objects.count() == 0


# --- 8. The record and the job -------------------------------------------------------------


@pytest.mark.django_db
def test_no_column_and_no_log_line_holds_the_key_the_prompt_or_the_answer(
    snapshot, caplog, settings, trip
):
    caplog.set_level(logging.DEBUG, logger="travelbook")
    sentinels = {
        "credential": "SENTINEL-CREDENTIAL-VALUE-9f3a1c",
        "system": "SENTINEL-SYSTEM-7b1d",
        "user": "SENTINEL-USER-5e2f",
        "answer": "SENTINEL-ANSWER-8a4c",
        "picture": "SENTINEL-PICTURE-BYTES",
    }
    settings.RUNWARE_API_KEY = sentinels["credential"]
    job = Job.objects.create(
        trip=trip,
        revision=trip.current_revision,
        operation="l1",
        input_hash="0" * 64,
        max_attempts=1,
    )
    refused = f'{{"description": "{sentinels["answer"]}", "asset_id": "asset:one"}}'
    # A text call that is repaired and then refused by the contract; a vision
    # call that succeeds; a call the provider does not answer.
    script = Scripted(answer(NOT_JSON), answer(refused), answer(L1_TEXT), TransportError("timeout"))
    done = asking(script)
    with pytest.raises(ApiError) as caught:
        done(
            review(system=sentinels["system"], user=sentinels["user"]),
            trip=trip,
            schema="l5_review",
            job=job,
        )
    assert caught.value.code == "invalid_contract"
    accepted = done(
        review(
            operation="l1",
            images=(
                Image(
                    data=b"\x89PNG\r\n\x1a\n" + sentinels["picture"].encode(),
                    media_type="image/png",
                ),
            ),
        ),
        trip=trip,
        schema="l1",
        job=job,
    )
    assert accepted.data == json.loads(L1_TEXT)
    with pytest.raises(ApiError) as caught:
        done(review(), trip=trip, schema="l5_review", job=job)
    assert caught.value.code == "outcome_unknown"
    assert caught.value.job_id == str(job.pk)
    assert caught.value.payload()["job_id"] == str(job.pk)

    assert ModelCall.objects.count() == 4  # two attempts, one vision call, one unanswered
    assert {row.job_id for row in rows()} == {job.pk}
    kept = json.dumps(list(ModelCall.objects.values()), default=str)
    for name, sentinel in sentinels.items():
        assert sentinel not in kept, name
        assert sentinel not in caplog.text, name
    assert base64.b64encode(sentinels["picture"].encode()).decode() not in kept + caplog.text


@pytest.mark.django_db
def test_the_default_completer_is_offline_and_refuses_rather_than_invent(snapshot):
    with pytest.raises(ApiError) as caught:
        make_completer()(review(), trip=None, schema="l5_review")
    assert (caught.value.code, caught.value.status) == ("no_fixture", 503)
    assert caught.value.retryable is False
    (row,) = rows()
    assert (row.status, row.error_category, row.actual_cost_usd) == ("failed", "no_fixture", 0)


@pytest.mark.django_db
def test_the_offline_adapter_answers_a_repair_from_its_fixtures(snapshot):
    directory = HERE / "fixtures" / "gateway" / "answers"
    done = make_completer(transport=FixtureTransport.from_directory(directory))

    def call(**changes):
        return done(review(**changes), trip=None, schema="l5_review")

    chosen = call(selector="review")
    assert chosen.data["summary"].startswith("A synthetic review")
    assert call().data["summary"].startswith("The first queued synthetic review")

    # In order: not JSON, then -- the one repair -- the answer behind it.
    repaired = call()
    assert repaired.data["summary"].startswith("The second queued synthetic review")
    accepted = next(row for row in rows() if row.id == repaired.model_call_id)
    same_call = [row for row in rows() if row.request_fingerprint == accepted.request_fingerprint]
    history = same_call[-2:]
    assert [(row.attempt, row.status) for row in history] == [(1, "failed"), (2, "succeeded")]

    # The queue is empty now: nothing is invented.
    with pytest.raises(ApiError) as caught:
        call()
    assert caught.value.code == "no_fixture"
    assert len(rows()) == 5  # chosen, first, refused, repaired, none left


def test_attempts_allowed_is_at_most_two_and_at_least_one(settings):
    for bound, allowed in ((1, 1), (2, 2), (5, 2), ("many", 2), (0, 1)):
        settings.MAX_LLM_ATTEMPTS = bound
        assert completer.attempts_allowed() == allowed


def test_the_repair_note_is_concise():
    problems = [Problem(f"$.issues[{index}]", "type", "must be a string") for index in range(30)]
    note = completer.repair_note(problems)
    lines = note.splitlines()
    assert lines[0] == completer.REPAIR_HEAD
    assert lines[1] == "- $.issues[0]: type: must be a string"
    assert (
        lines[-1] == "- ... and 10 more problems"
        and len(lines) == completer.MAX_REPAIR_PROBLEMS + 2
    )


def test_a_paid_transport_without_a_guard_is_not_wrapped():
    """Ruling D: ``make_completer`` refuses a transport that can pay when no
    guard is given -- nothing is wrapped and nothing is asked. Only the
    fixture transport (and the stand-ins of the tests) goes without one."""
    made = RunwareTransport(client=sdk_client(Provider(refused(503))))
    with pytest.raises(config.ConfigError, match="guard"):
        make_completer(transport=made)
    make_completer()  # the offline adapter may go without a guard


# --- The hold of a lost answer, as the caller reads it (PR-30, second round) ----------------


@pytest.fixture
def priced(settings):
    """A priced, capped run, as the deployment has (the budget's own tests).

    Imported here: ``test_budget_guard`` reads its prompts from this module,
    and an import at the top would close a circle."""
    from tests.test_budget_guard import configure

    configure(settings)
    return settings


def a_sent_row(job, *, category=ErrorCategory.TIMEOUT, status=Status.UNKNOWN):
    """A sent attempt of the job's logical call, settled of unknown fate: the
    provider was asked, the answer never came."""
    model = config.model_for("l5_review")
    return ModelCall.objects.create(
        job=job,
        operation="l5_review",
        attempt=1,
        model=model,
        request_fingerprint=completer.logical_key(
            review(), schema="l5_review", model=model, bound=config.output_bound("l5_review")
        ),
        prompt_version=VERSION,
        config_version=completer.config.version(),
        price_snapshot=config.prices(model).snapshot(model),
        estimated_cost_usd=cost_of(review()),
        status=status,
        error_category=category,
        started_at=timezone.now() - timedelta(seconds=30),
        finished_at=timezone.now() - timedelta(seconds=5),
    )


@pytest.mark.django_db
def test_the_hold_of_a_lost_answer_names_the_row_its_category_and_the_way_out(snapshot, trip):
    """The hold on a sent row of unknown fate is told as it is: the row named
    in the details, the category the row keeps -- not one fixed word -- and
    the one sentence that says a person ends it with ``budget_resolve`` and
    then asks the job again by hand."""
    job = a_job(trip)
    sent = a_sent_row(job, category=ErrorCategory.CONNECTION)
    script = Scripted(answer(GOOD))
    with pytest.raises(ApiError) as caught:
        asking(script, Guard())(review(), trip=trip, schema="l5_review", job=job)

    error = caught.value
    assert (error.code, error.status, error.retryable) == ("outcome_unknown", 504, False)
    assert error.details["model_call_id"] == str(sent.id)
    assert error.details["category"] == "connection"  # the row's category
    assert error.message == completer.OUTCOME_HELD_MESSAGE
    assert "budget_resolve" in error.message
    assert script.requests == []  # nothing asked, nothing written
    assert ModelCall.objects.count() == 1


@pytest.mark.django_db
def test_the_hold_is_one_job_s_call_and_another_job_s_prompt_is_asked(snapshot, trip):
    """The hold names the logical call of one job: the same prompt asked for
    another job of the same trip is another call -- its rows, its budget, its
    own fate -- and it is asked."""
    held = a_job(trip)
    a_sent_row(held)
    other = a_job(trip, input_hash="1" * 64)  # another logical job, the same prompt
    script = Scripted(answer(GOOD, usage=Usage(1000, 200)))
    result = asking(script, Guard())(review(), trip=trip, schema="l5_review", job=other)
    assert len(script.requests) == 1
    assert result.model_call_id == rows()[-1].id
    assert rows()[-1].job_id == other.pk and rows()[-1].attempt == 1


@pytest.mark.django_db
def test_a_person_s_verdict_ends_the_hold_and_the_second_attempt_is_paid(priced, trip):
    """The way out of the hold is the ledger's: ``budget.resolve`` at a figure
    ends the row at a known cost, and the next attempt of the call -- the
    last of its two -- is paid and succeeds."""
    job = a_job(trip)
    script = Scripted(
        TransportError("timeout"),  # the provider was asked; the answer never came
        answer(GOOD, usage=Usage(1000, 200)),
    )
    done = make_completer(transport=script, guard=budget.BudgetGuard())

    with pytest.raises(ApiError) as caught:
        done(review(), trip=trip, schema="l5_review", job=job)
    assert caught.value.code == "outcome_unknown"
    (held,) = budget.unended()
    assert budget.current().unknown_usd == budget.reserved_amount(held.estimated_cost_usd)

    budget.resolve(
        held.id,
        actual_usd=Decimal("0.00012345"),  # under the estimate: no freeze
        reason="the provider said what the lost call cost",
        actor="operator",
    )
    assert budget.current().unknown_usd == Decimal("0")
    assert budget.current().frozen is False

    result = done(review(), trip=trip, schema="l5_review", job=job)
    assert len(script.requests) == 2  # the second paid call, the last allowed
    second = rows()[-1]
    assert second.attempt == 2 and second.status == "succeeded"
    assert result.model_call_id == second.id
    # The resolved figure (what the provider said the lost call cost) and what
    # the second attempt settled at.
    assert budget.current().spent_usd == Decimal("0.00092345")
