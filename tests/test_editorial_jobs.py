"""The plan job behind the guard: what PR-07's budget and configuration do
to it, as the runner (PR-05) runs it.

The completer is a stand-in that raises what the gateway's guard and
configuration raise; the handler, the job and the runner are the real ones.
The guard's own law is tested in ``tests/test_budget_guard.py`` (PR-07);
what is tested here is what a refusal of the guard and a configuration that
only a call can discover mean for the job of the plan.
"""

import json

import pytest

from tests import handoff
from tests import test_jobs_support as support
from tests.test_editorial_apply import owners  # noqa: F401 -- the autouse stand-in
from travelbook.core.errors import ApiError
from travelbook.editorial import l5_job
from travelbook.editorial.handlers import plan_handler
from travelbook.editorial.l5_job import LazyCompleter
from travelbook.editorial.models import EditorialPlan, NarrativeUnit
from travelbook.gateway import config as gateway_config
from travelbook.gateway import runtime
from travelbook.gateway.models import ModelCall
from travelbook.jobs import registry as jobs_registry
from travelbook.jobs import runner, tasks
from travelbook.jobs.models import Status

# The fixtures of the jobs tests (``tests/test_jobs_support``), found by pytest
# in the namespace of this module.
broker, handlers = support.broker, support.handlers

pytestmark = pytest.mark.django_db

FIXTURES = handoff.FIXTURES / "editorial"


def sparse() -> dict:
    return json.loads((FIXTURES / "sparse_snapshot.json").read_bytes())


def test_a_blank_model_is_refused_at_the_registration(trip, broker, settings, monkeypatch):
    """A blank ``RUNWARE_MODEL_L5`` is refused when the plan job is
    registered -- at the start of the process, where the maker runs, the way
    the makers of the knowledge jobs read their model -- and never as a
    per-job retry of a start-up mistake. Nothing is registered: a start that
    cannot make the handler registers nothing."""
    settings.RUNWARE_MODEL_L5 = "   "
    before = dict(jobs_registry._handlers)
    jobs_registry._handlers.pop(l5_job.OPERATION, None)
    try:
        with pytest.raises(ValueError):
            l5_job.register(lambda *_: sparse())
        assert l5_job.OPERATION not in jobs_registry.registered()
    finally:
        jobs_registry._handlers.clear()
        jobs_registry._handlers.update(before)


@pytest.mark.django_db(transaction=True)
def test_a_budget_refusal_pauses_the_job_and_keeps_no_failure_of_the_plan(trip, broker, handlers):
    """The guard refuses the reserve (PR-07): the runner pauses the job -- no
    attempt of the call was made, so nothing is charged and nothing is a
    failure of the plan -- and keeps the reason for the person. A paused job
    moves again only when a person resumes it."""

    def out_of_budget(prompt, *, trip, job=None, schema=None, validate=None, still_held=None):
        raise ApiError(
            "budget_exhausted",
            "The budget has no room for this model call, so it was not made.",
            429,
            {"pause": True, "cap": "PROJECT_BUDGET_USD", "cause": "no_room"},
            retryable=False,
        )

    operation = handlers(plan_handler(out_of_budget, lambda *_: sparse()))
    job = support.queued(trip, operation)
    assert tasks.run(str(job.pk)) == Status.PAUSED
    row = support.fresh(job)
    assert (row.status, row.retryable) == (Status.PAUSED, False)
    assert (row.error, row.error_code) == ("", "")
    assert "budget" in row.reason
    assert row.finished_at is None
    assert EditorialPlan.objects.count() == 0 and NarrativeUnit.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_a_config_error_first_seen_in_the_job_is_a_failure_that_is_asked_again(
    trip, broker, handlers
):
    """A configuration that only a call can discover surfaces inside the
    job. The runner keeps it as a plain failure and asks again, up to the
    attempts; the refusal came before any row and any reserve, so nothing is
    paid for the asking. (K6, read on PR-07's final wiring: ``gateway.apps``
    verifies the readable configuration at the start, and the maker of the
    plan handler reads the model of the operation -- a blank setting is a
    start-up mistake; the case that remains
    is this one, and it is retried, as PR-07's sync recorded.)"""

    def misconfigured(prompt, *, trip, job=None, schema=None, validate=None, still_held=None):
        raise gateway_config.ConfigError(
            "RUNWARE_MODEL_L5 is not set, so the operation l5_plan has no model"
        )

    operation = handlers(plan_handler(misconfigured, lambda *_: sparse()))
    job = support.queued(trip, operation)
    assert tasks.run(str(job.pk)) == Status.FAILED
    row = support.fresh(job)
    assert (row.status, row.retryable) == (Status.FAILED, True)
    assert (row.error_code, row.error) == ("attempt_failed", runner.FAILED_MESSAGE)
    assert row.retry_after is not None
    assert ModelCall.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_in_live_mode_the_process_starts_and_pays_nothing(
    trip, broker, handlers, settings, monkeypatch
):
    """The registration of a live process resolves nothing and pays nothing:
    the completer is resolved on its first call, inside the job that needs
    it, and what the resolution finds is what the job meets. Here it finds a
    completer that refuses before anything is asked -- the start paid
    nothing, and neither did the job."""
    settings.LLM_MODE = "live"
    # A key that would pass the validation of a live start; never a literal.
    settings.RUNWARE_API_KEY = "stand" + "-in-" + "k" * 24
    resolved = []

    def refusing(prompt, *, trip, job=None, schema=None, validate=None, still_held=None):
        raise ApiError(
            "budget_guard_missing",
            "A paid call has no guard in this process.",
            503,
            retryable=False,
        )

    def sentinel():
        resolved.append(1)
        return refusing

    monkeypatch.setattr(runtime, "default_completer", sentinel)
    before = dict(jobs_registry._handlers)
    jobs_registry._handlers.pop(l5_job.OPERATION, None)
    try:
        l5_job.register(lambda *_: sparse())  # the start: nothing is resolved
        assert resolved == []
        assert l5_job.OPERATION in jobs_registry.registered()
        job = support.queued(trip, l5_job.OPERATION)
        assert tasks.run(str(job.pk)) == Status.FAILED
        assert len(resolved) == 1  # resolved once, inside the job, and kept
        row = support.fresh(job)
        assert row.error_code == "budget_guard_missing"
        assert ModelCall.objects.count() == 0
        # What resolved is kept: the same completer never resolves twice --
        # one transport, one HTTP client, whatever the resolution raised.
        lazy = LazyCompleter()
        with pytest.raises(ApiError):
            lazy(None, trip=trip, schema="l5_plan")
        assert len(resolved) == 2
        with pytest.raises(ApiError):
            lazy(None, trip=trip, schema="l5_plan")
        assert len(resolved) == 2
    finally:
        jobs_registry._handlers.clear()
        jobs_registry._handlers.update(before)
