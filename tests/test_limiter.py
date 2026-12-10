"""The limiter (PR-07): how many paid calls may be in flight at once,
counted apart for text, vision and art, held across processes in PostgreSQL
(ruling M3).

The threads of the first tests take places of two limiters over the one
store; the others go through the completer over a scripted transport, with
the budget guard of PR-07 in place. Nothing here reaches a network, and a
script here is never live evidence."""

import json
import math
import threading
import time
from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone

from tests.test_gateway_completer import GOOD, L1_TEXT, SNAPSHOT, review, rows, vision
from tests.test_gateway_transport import Scripted, answer
from travelbook.core.errors import ApiError
from travelbook.gateway import budget, completer, limiter
from travelbook.gateway.completer import make_completer
from travelbook.gateway.models import BudgetLedger, CallPlace, ModelCall
from travelbook.gateway.transport import RATE_LIMITED, TransportError, Usage
from travelbook.jobs import runner
from travelbook.jobs.models import Job

pytestmark = pytest.mark.django_db

# A synthetic picture whose bytes are what their media type claims: the
# gateway reads the first ones before anything travels (PR-06).
PICTURE = b"RIFF\x10\x00\x00\x00WEBPVP8 \x0c\x00\x00\x00synthetic"


def reset_limiter() -> None:
    """Forget the limiter of the process: the next call makes a new one.
    A worker never does this; a test that changes the settings does."""
    limiter._default = None


@pytest.fixture
def priced(settings):
    settings.MODEL_CONFIG_PATH = SNAPSHOT
    settings.PROJECT_BUDGET_USD = Decimal("1.00")
    settings.DEV_TOTAL_BUDGET_USD = None
    settings.DEV_STAGE_BUDGETS_PATH = None
    settings.MAX_LLM_CALLS = None
    settings.MAX_PROJECT_TOKENS = None
    reset_limiter()
    yield settings
    reset_limiter()


def busy(call) -> ApiError:
    """The call is refused ``busy``, in the agreed shape."""
    with pytest.raises(ApiError) as caught:
        call()
    error = caught.value
    assert (error.code, error.status, error.retryable) == ("busy", 429, True)
    assert error.details["retry_after"] >= 1 and error.details["retry_after_seconds"] >= 1
    return error


# --- The places, taken at once or not at all ------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_only_the_configured_number_of_calls_run_and_the_rest_are_refused_at_once():
    # The hold is minutes, not seconds: the takes of ten threads over a busy
    # machine can take longer than a hold of a few seconds, and an expired
    # hold is free again -- that is the design, and it would break the count
    # the test reads while the holders still stand in their block.
    hold = 600
    gate = limiter.Limiter(vision=2, text=2, art=2)
    start = threading.Barrier(11, timeout=120)
    release = threading.Event()
    reported = threading.Semaphore(0)
    outcomes: list[object] = []
    lock = threading.Lock()

    def attempt():
        try:
            start.wait()
            try:
                with gate.place("vision", seconds=hold):
                    with lock:
                        outcomes.append("running")
                    reported.release()  # said while the place is held
                    release.wait(120)
            except ApiError as error:
                with lock:
                    outcomes.append(error)
                reported.release()
        except BaseException as error:  # a fault of the test is not lost
            with lock:
                outcomes.append(error)
            reported.release()
        finally:
            # Each thread has its own connection; the teardown needs them closed.
            release.wait(120)
            from django.db import connection

            connection.close()

    threads = [threading.Thread(target=attempt) for _ in range(10)]
    try:
        for thread in threads:
            thread.start()
        start.wait(120)
        for _ in range(10):
            assert reported.acquire(timeout=120)

        # All ten have answered: two hold their place, eight were refused.
        assert gate.in_flight("vision") == 2
        running = [value for value in outcomes if value == "running"]
        refused = [value for value in outcomes if isinstance(value, ApiError)]
        assert len(running) == 2 and len(refused) == 8
        assert all(error.code == "busy" for error in refused)
        (first,) = refused[:1]
        # The refusal names the bound and what the store held when it was
        # refused -- at least the places the two runners hold; another
        # process may have given one back before the count was read.
        assert first.details["kind"] == "vision" and first.details["limit"] == 2
        assert first.details["in_flight"] >= 2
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
            thread.join(120)
    assert not any(thread.is_alive() for thread in threads)
    assert gate.in_flight("vision") == 0
    with gate.place("vision", seconds=30):  # free again
        pass


def refused_place(call) -> ApiError:
    with pytest.raises(ApiError) as caught:
        call()
    assert caught.value.code == "busy"
    return caught.value


def test_text_vision_and_art_are_counted_apart():
    gate = limiter.Limiter(vision=1, text=1, art=1)
    with gate.place("vision", seconds=30):
        refused_place(lambda: gate.place("vision", seconds=30).__enter__())
        with gate.place("text", seconds=30):  # a vision call in flight leaves the text places alone
            refused_place(lambda: gate.place("text", seconds=30).__enter__())
        with gate.place("art", seconds=30):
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
    with pytest.raises(RuntimeError), gate.place("text", seconds=30):
        raise RuntimeError("the transport blew up")
    assert gate.in_flight("text") == 0
    with gate.place("text", seconds=30):
        pass
    assert gate.in_flight("text") == 0


@pytest.mark.django_db(transaction=True)
def test_two_limiters_over_one_store_never_exceed_the_places():
    """(M3) The places live in PostgreSQL: two limiters -- two processes --
    over the one store never hold more places than the bound names."""
    first, second = (
        limiter.Limiter(vision=2, text=2, art=2),
        limiter.Limiter(vision=2, text=2, art=2),
    )
    hold = 600  # minutes: the takes of ten threads over a busy machine are slow
    start = threading.Barrier(11, timeout=120)
    release = threading.Event()
    reported = threading.Semaphore(0)
    peak, running, lock = 0, 0, threading.Lock()

    def attempt(gate):
        nonlocal peak, running
        try:
            start.wait()
            try:
                with gate.place("text", seconds=hold):
                    with lock:
                        running += 1
                        peak = max(peak, running)
                    reported.release()  # said while the place is held
                    release.wait(120)
                    with lock:
                        running -= 1
            except ApiError:
                reported.release()
        finally:
            release.wait(120)
            from django.db import connection

            connection.close()

    threads = [
        threading.Thread(target=attempt, args=(first if index % 2 else second,))
        for index in range(10)
    ]
    try:
        for thread in threads:
            thread.start()
        start.wait(120)
        for _ in range(10):
            assert reported.acquire(timeout=120)
        assert peak == 2  # the bound of the store, not of one limiter
        assert first.in_flight("text") == second.in_flight("text")
    finally:
        release.set()
        for thread in threads:
            thread.join(120)


def test_a_place_past_its_expiry_is_free_again():
    """(M3) The hold expires at the transport timeout: a worker that died
    gives its place back with time, without a give-back of its own."""
    gate = limiter.Limiter(vision=1, text=1, art=1)
    # A worker that never came back: entered, never left. The hold is kept
    # referenced, so that no interpreter cleanup runs its give-back -- only
    # the expiry gives the place back.
    abandoned = gate.place("text", seconds=0.5)
    abandoned.__enter__()
    held.append(abandoned)
    refused_place(lambda: gate.place("text", seconds=30).__enter__())

    CallPlace.objects.filter(pk="text").update(expires_at=timezone.now() - timedelta(seconds=1))

    with gate.place("text", seconds=30):
        assert gate.in_flight("text") == 1  # the dead worker's place, retaken
    assert gate.in_flight("text") == 0
    # The test is over: leave the abandoned hold cleanly, so that no cleanup
    # of the interpreter runs a query after the session is gone.
    abandoned.__exit__(None, None, None)
    held.clear()


def test_the_row_keeps_the_greater_expiry():
    """(ruling of the second review, V7) A hold's expiry is the transport
    timeout of its own call: the row expires when every hold it carries has,
    so a shorter hold cannot end the row early and free places that are
    still running."""
    gate = limiter.Limiter(vision=1, text=2, art=1)
    with gate.place("text", seconds=600):
        first = CallPlace.objects.get(pk="text").expires_at
        with gate.place("text", seconds=30):
            second = CallPlace.objects.get(pk="text").expires_at
            assert second == first  # the greater expiry is kept
        assert gate.in_flight("text") == 1  # the short hold gave back its own
    assert gate.in_flight("text") == 0


def test_a_give_back_after_a_reclaimed_expiry_takes_no_other_calls_place():
    """(ruling of the second review, V7) A worker that comes back after its
    own hold expired gives nothing back: its place was reclaimed with the
    row's expiry, and the hold that stands now is not its own."""
    gate = limiter.Limiter(vision=1, text=1, art=1)
    abandoned = gate.place("text", seconds=0.05)
    abandoned.__enter__()
    held.append(abandoned)
    time.sleep(0.2)  # the hold's own expiry passes: the row is reclaimable

    with gate.place("text", seconds=30):  # the reclaimed row, taken again
        assert gate.in_flight("text") == 1
        abandoned.__exit__(None, None, None)  # the dead worker's late give-back
        assert gate.in_flight("text") == 1  # the standing hold keeps its place
    assert gate.in_flight("text") == 0
    held.clear()


# The holds a test abandoned on purpose (a worker that never came back).
held: list[object] = []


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
    with gate.place("vision", seconds=30):  # one vision call is in flight, and one is the limit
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
    with gate.place("vision", seconds=30):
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
        reset_limiter()
        assert limiter.default().limit("vision") == 5
    finally:
        reset_limiter()


def test_the_default_limiter_is_made_under_no_lazy_race():
    """(M12) Two threads that ask for the limiter of the process together
    get one limiter, not two."""
    import threading as threading_

    reset_limiter()
    got: list[limiter.Limiter] = []
    start = threading_.Barrier(8, timeout=60)

    def ask():
        start.wait(60)
        got.append(limiter.default())

    threads = [threading_.Thread(target=ask) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert len({id(value) for value in got}) == 1
    reset_limiter()


def test_a_limit_that_is_no_positive_whole_number_is_refused():
    for value in (0, -1, True, "2", 1.5):
        with pytest.raises(ImproperlyConfigured, match="MAX_VISION_CONCURRENCY"):
            limiter.Limiter(vision=value, text=1, art=1)


def test_a_place_is_held_for_a_positive_number_of_seconds():
    gate = limiter.Limiter(vision=1, text=1, art=1)
    for seconds in (0, -1, "5", None, True):
        with pytest.raises(ValueError, match="positive number of seconds"):
            gate.place("text", seconds=seconds).__enter__()
    with pytest.raises(ValueError, match="no such kind"):
        gate.place("sound", seconds=30).__enter__()


# --- A 429 of the provider -----------------------------------------------------------------


def test_the_codes_the_runner_acts_on_are_the_codes_the_gateway_refuses_with():
    """(ruling of the second review, V8) The runner's sets of codes are the
    gateway's own: what pauses a job is exactly what the budget and the
    accepted-result refusal answer with, and what costs the job no attempt
    is exactly what the gateway names a wait with. Each set is defined once,
    in the runner; this test holds it to the codes the gateway writes."""
    assert {budget.EXHAUSTED, budget.FROZEN, completer.RESULT_ACCEPTED} == runner.PAUSE_CODES
    # ``attempt_underway`` is the code of the reserve's own refusal of a row
    # that another end of the call stands in the place of (gateway.budget);
    # ``rate_limited`` is the provider's own 429, a category of the transport
    # (a wait since the live gate of PR-09, 2026-12-10: the call did not run).
    assert {limiter.BUSY, "attempt_underway", RATE_LIMITED} == runner.WAIT_CODES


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
