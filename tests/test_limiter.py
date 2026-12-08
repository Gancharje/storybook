"""The limiter (PR-07): how many paid calls may be in flight at once in one
process, counted apart for text, vision and art.

The threads of the first test take places of a limiter alone; the others go
through the completer over a scripted transport, with the budget guard of
PR-07 in place. Nothing here reaches a network, and a script here is never
live evidence."""

import json
import math
import threading
from decimal import Decimal

import pytest
from django.core.exceptions import ImproperlyConfigured

from tests.test_gateway_completer import GOOD, L1_TEXT, SNAPSHOT, review, rows, vision
from tests.test_gateway_transport import Scripted, answer
from travelbook.core.errors import ApiError
from travelbook.gateway import budget, completer, limiter
from travelbook.gateway.completer import make_completer
from travelbook.gateway.models import BudgetLedger, ModelCall
from travelbook.gateway.transport import TransportError, Usage
from travelbook.jobs.models import Job

pytestmark = pytest.mark.django_db

# A synthetic picture whose bytes are what their media type claims: the
# gateway reads the first ones before anything travels (PR-06).
PICTURE = b"RIFF\x10\x00\x00\x00WEBPVP8 \x0c\x00\x00\x00synthetic"


@pytest.fixture
def priced(settings):
    settings.MODEL_CONFIG_PATH = SNAPSHOT
    settings.PROJECT_BUDGET_USD = Decimal("1.00")
    settings.DEV_TOTAL_BUDGET_USD = None
    settings.DEV_STAGE_BUDGETS_PATH = None
    settings.MAX_LLM_CALLS = None
    settings.MAX_PROJECT_TOKENS = None
    limiter.reset()
    return settings


def busy(call) -> ApiError:
    """The call is refused ``busy``, in the agreed shape."""
    with pytest.raises(ApiError) as caught:
        call()
    error = caught.value
    assert (error.code, error.status, error.retryable) == ("busy", 429, True)
    assert error.details["retry_after"] >= 1 and error.details["retry_after_seconds"] >= 1
    return error


# --- The places, taken at once or not at all ------------------------------------------------


def test_only_the_configured_number_of_calls_run_and_the_rest_are_refused_at_once():
    gate = limiter.Limiter(vision=2, text=2, art=2)
    start = threading.Barrier(11, timeout=60)
    release = threading.Event()
    reported = threading.Semaphore(0)
    outcomes: list[object] = []
    lock = threading.Lock()

    def attempt():
        try:
            start.wait()
            try:
                with gate.place("vision"):
                    with lock:
                        outcomes.append("running")
                    reported.release()  # said while the place is held
                    release.wait(60)
            except ApiError as error:
                with lock:
                    outcomes.append(error)
                reported.release()
        except BaseException as error:  # a fault of the test is not lost
            with lock:
                outcomes.append(error)
            reported.release()

    threads = [threading.Thread(target=attempt) for _ in range(10)]
    try:
        for thread in threads:
            thread.start()
        start.wait(60)
        for _ in range(10):
            assert reported.acquire(timeout=60)

        # All ten have answered: two hold their place, eight were refused.
        assert gate.in_flight("vision") == 2
        running = [value for value in outcomes if value == "running"]
        refused = [value for value in outcomes if isinstance(value, ApiError)]
        assert len(running) == 2 and len(refused) == 8
        assert all(error.code == "busy" for error in refused)
        (first,) = refused[:1]
        assert first.details == {
            "kind": "vision",
            "limit": 2,
            "in_flight": 2,
            "retry_after": limiter.BUSY_RETRY_AFTER_SECONDS,
            "retry_after_seconds": limiter.BUSY_RETRY_AFTER_SECONDS,
        }
        assert first.job_id is None
        assert first.payload() == {
            "code": "busy",
            "message": first.message,
            "details": first.details,
            "retryable": True,
        }
    finally:
        release.set()
        for thread in threads:
            thread.join(60)
    assert not any(thread.is_alive() for thread in threads)
    assert gate.in_flight("vision") == 0
    with gate.place("vision"):  # free again
        pass


def refused_place(call) -> ApiError:
    with pytest.raises(ApiError) as caught:
        call()
    assert caught.value.code == "busy"
    return caught.value


def test_text_vision_and_art_are_counted_apart():
    gate = limiter.Limiter(vision=1, text=1, art=1)
    with gate.place("vision"):
        refused_place(lambda: gate.place("vision").__enter__())
        with gate.place("text"):  # a vision call in flight leaves the text places alone
            refused_place(lambda: gate.place("text").__enter__())
        with gate.place("art"):
            pass
        assert (gate.in_flight("vision"), gate.in_flight("text"), gate.in_flight("art")) == (
            1,
            0,
            0,
        )
    assert gate.in_flight("vision") == 0
    assert gate.in_flight("art") == 0


def test_a_place_is_released_after_a_failure_too():
    gate = limiter.Limiter(vision=1, text=1, art=1)
    with pytest.raises(RuntimeError), gate.place("text"):
        raise RuntimeError("the transport blew up")
    assert gate.in_flight("text") == 0
    with gate.place("text"):
        pass
    assert gate.in_flight("text") == 0


# --- Through the completer, with the budget guard behind it --------------------------------


def test_a_call_without_a_place_is_refused_before_any_row_or_reservation(priced, trip):
    gate = limiter.Limiter(vision=1, text=1, art=1)
    script = Scripted(answer(L1_TEXT, usage=Usage(2300, 60)))
    done = make_completer(transport=script, guard=budget.BudgetGuard(), limiter=gate)
    job = Job.objects.create(
        trip=trip,
        revision=trip.current_revision,
        operation="l1",
        input_hash="b" * 64,
        max_attempts=3,
    )
    with gate.place("vision"):  # one vision call is in flight, and one is the limit
        error = busy(lambda: done(vision(PICTURE), trip=trip, job=job, schema="l1"))
        assert error.details["kind"] == "vision" and error.details["limit"] == 1
        assert error.details["in_flight"] == 1
        assert error.job_id == str(job.id)
        assert ModelCall.objects.count() == 0  # no row...
        assert not BudgetLedger.objects.exists()  # ...and nothing reserved
        assert len(script.requests) == 0  # and the provider was not asked

    result = done(vision(PICTURE), trip=trip, job=job, schema="l1")

    assert result.data == json.loads(L1_TEXT)
    assert len(script.requests) == 1 and gate.in_flight("vision") == 0
    assert budget.current().paid_attempts == 1


def test_the_place_is_held_around_the_call_and_freed_after_a_timeout(priced):
    gate = limiter.Limiter(vision=1, text=1, art=1)
    seen = []

    class Looking:
        """A transport that notes how many text calls are in flight while it
        is asked."""

        def __init__(self, *script):
            self.script = list(script)

        def complete(self, request):
            seen.append(gate.in_flight("text"))
            step = self.script.pop(0)
            if isinstance(step, BaseException):
                raise step
            return step

    done = make_completer(
        transport=Looking(TransportError("timeout"), answer(GOOD, usage=Usage(100, 20))),
        guard=budget.BudgetGuard(),
        limiter=gate,
    )
    with pytest.raises(ApiError) as caught:
        done(review(), trip=None, schema="l5_review")
    assert caught.value.code == "outcome_unknown"
    assert gate.in_flight("text") == 0  # the failure released the place...
    assert budget.current().unknown_usd > 0  # ...after the attempt was reserved and held

    done(review(user="Another synthetic manuscript."), trip=None, schema="l5_review")

    assert seen == [1, 1]
    assert gate.in_flight("text") == 0
    assert [row.status for row in rows()] == ["unknown", "succeeded"]


def test_a_vision_call_in_flight_leaves_the_text_places_alone(priced):
    gate = limiter.Limiter(vision=1, text=1, art=1)
    script = Scripted(answer(GOOD, usage=Usage(100, 20)))
    done = make_completer(transport=script, guard=budget.BudgetGuard(), limiter=gate)
    with gate.place("vision"):
        done(review(), trip=None, schema="l5_review")
    assert len(script.requests) == 1


def test_the_default_limiter_is_made_from_the_settings_and_made_once(priced):
    priced.MAX_VISION_CONCURRENCY = 3
    priced.MAX_TEXT_CONCURRENCY = 1
    priced.MAX_ART_CONCURRENCY = 2
    try:
        first = limiter.default()
        assert (first.limit("vision"), first.limit("text"), first.limit("art")) == (3, 1, 2)
        priced.MAX_VISION_CONCURRENCY = 5
        assert limiter.default() is first  # a process keeps the limiter it was made with
        limiter.reset()
        assert limiter.default().limit("vision") == 5
    finally:
        limiter.reset()


def test_a_limit_that_is_no_positive_whole_number_is_refused():
    for value in (0, -1, True, "2", 1.5):
        with pytest.raises(ImproperlyConfigured, match="MAX_VISION_CONCURRENCY"):
            limiter.Limiter(vision=value, text=1, art=1)


# --- A 429 of the provider -----------------------------------------------------------------


@pytest.mark.parametrize("retry_after", [0.0, 0.4, 7.5, 60.0])
def test_a_provider_rate_limit_carries_the_wait_with_a_jitter_of_at_most_a_third(
    priced, monkeypatch, retry_after
):
    script = Scripted()
    done = make_completer(transport=script, guard=budget.BudgetGuard())
    third = retry_after / 3

    def refused() -> dict:
        script.script = [TransportError("rate_limited", retry_after=retry_after)]
        with pytest.raises(ApiError) as caught:
            done(review(), trip=None, schema="l5_review")
        error = caught.value
        assert (error.code, error.status, error.retryable) == ("rate_limited", 429, True)
        return error.details

    monkeypatch.setattr(completer.clock, "uniform", lambda low, high: 0.0)
    assert refused()["retry_after_seconds"] == retry_after  # never below Retry-After
    monkeypatch.setattr(completer.clock, "uniform", lambda low, high: third)
    assert refused()["retry_after_seconds"] == pytest.approx(retry_after + third)  # at most
    monkeypatch.undo()
    for _ in range(20):  # and any jitter the gateway draws stays between the two
        details = refused()
        assert retry_after <= details["retry_after_seconds"] <= retry_after + third
        # PR-06: the whole seconds a human reads, never rounded down.
        assert details["retry_after"] == math.ceil(retry_after)

    # Nothing was run: every reservation was released at no cost.
    ledger = budget.current()
    assert (ledger.reserved_usd, ledger.spent_usd, ledger.unknown_usd) == (0, 0, 0)
    assert ledger.paid_attempts == len(rows()) == 22
    assert done.limiter is None  # a completer made without one holds no place


def test_without_a_retry_after_from_the_provider_no_wait_is_invented(priced):
    script = Scripted(TransportError("rate_limited"))
    done = make_completer(transport=script, guard=budget.BudgetGuard())
    with pytest.raises(ApiError) as caught:
        done(review(), trip=None, schema="l5_review")
    assert caught.value.details["retry_after"] is None
    assert "retry_after_seconds" not in caught.value.details
