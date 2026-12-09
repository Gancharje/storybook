"""Jobs and budget under failure (PR-30): the case that runs through every
layer at once — the real runner, a handler that asks the real completer of
the gateway, the transport standing in for the provider, and the real ledger.

A worker restart while a job runs, a message the broker lost, and the same
message delivered twice each already have their own tests
(``tests/test_jobs_worker.py``: the reconciler queues the job of a dead
worker again and the attempts are counted once; a queued job whose message
never came is handed over again; two workers given one job run its handler
once, and the second refuses). What is proved here is the fourth case of the
brief, whole: a paid call whose answer was lost. The provider was asked and
the answer never came: the attempt is settled of unknown fate and its
estimate STAYS charged, the job fails once and is never asked again by
itself — the reconciler does not queue it, and a retry is refused before the
provider is asked a second time. Only a person's verdict on the ledger
releases the hold, and only then does a retry pay the second — the last —
attempt of the logical call, which succeeds and settles at its known cost.
"""

from decimal import Decimal

import pytest

from tests import test_jobs_support as support
from tests.test_budget_guard import configure
from tests.test_gateway_completer import GOOD, SNAPSHOT, review
from tests.test_gateway_transport import Scripted, Usage, answer
from travelbook.gateway import budget
from travelbook.gateway.completer import make_completer
from travelbook.gateway.models import ModelCall
from travelbook.gateway.transport import TransportError
from travelbook.jobs import reconcile, tasks
from travelbook.jobs import services as jobs

# The fixtures of the jobs tests, found in this module's namespace (the same
# three lines as in tests/test_jobs_worker.py).
broker, frozen, handlers = support.broker, support.frozen, support.handlers

pytestmark = pytest.mark.django_db(transaction=True)

# What a reconciler pass answers when it has nothing to change.
NOTHING = {"requeued": 0, "failed": 0, "resumed": 0, "resent": 0, "stale": 0}


@pytest.fixture(autouse=True)
def priced(settings):
    """The synthetic snapshot and a project budget: a paid call that can be
    priced and reserved, as the deployment would have."""
    configure(settings)
    settings.MODEL_CONFIG_PATH = SNAPSHOT
    return settings


def the_handler(completer_):
    """What an L1–L5 handler of the layers is: it asks the completer, with its
    job and its trip, and keeps what the call gave it."""

    def handler(job):
        result = completer_(review(), trip=job.trip, job=job, schema="l5_review")
        return {"review": result.data["summary"], "call": str(result.model_call_id)}

    return handler


def test_a_lost_answer_is_charged_once_and_paid_again_only_after_a_person_decides(
    trip, broker, frozen, handlers
):
    script = Scripted(
        TransportError("timeout"),  # the provider was asked; the answer never came
        answer(GOOD, usage=Usage(1000, 200), provider_request_id="req_second"),
    )
    completer_ = make_completer(transport=script, guard=budget.BudgetGuard())
    operation = handlers(the_handler(completer_))
    job, made = jobs.enqueue(trip, operation=operation)
    assert made and broker == [str(job.pk)]

    # --- The call is made and its answer is lost -----------------------------------
    assert tasks.run(str(job.pk)) == "failed"
    row = jobs.job_payload(job)
    assert (row["status"], row["error_code"], row["retryable"], row["retry_after"]) == (
        "failed",
        "outcome_unknown",
        False,
        None,
    )
    assert len(script.requests) == 1  # the provider was asked exactly once
    (call,) = ModelCall.objects.all()
    assert (call.status, call.error_category, call.attempt) == ("unknown", "timeout", 1)

    # The ledger holds the estimate of the call: reserved, then unknown —
    # never settled to zero while nobody knows what the provider did.
    ledger = budget.current()
    assert ledger.reserved_usd == Decimal("0")
    assert ledger.unknown_usd == budget.reserved_amount(call.estimated_cost_usd)
    assert ledger.spent_usd == Decimal("0")

    # --- Nobody asks the call again by itself ----------------------------------------
    assert reconcile.reconcile(now=frozen.advance(3600)) == NOTHING
    assert jobs.retry(trip, job.pk)  # a person may ask; the job is queued again
    assert tasks.run(str(job.pk)) == "failed"
    assert len(script.requests) == 1  # and the provider is NOT asked again
    refused = jobs.job_payload(job)
    assert (refused["status"], refused["error_code"]) == ("failed", "outcome_unknown")

    # --- The person ends the calls; a retry pays the second, last attempt ------------
    for held in budget.unended():
        budget.resolve(
            held.id,
            actual_usd=None,
            reason="the answer was lost; nothing was billed",
            actor="operator",
        )
    ledger = budget.current()
    assert ledger.unknown_usd == Decimal("0")
    assert ledger.spent_usd == Decimal("0")

    assert jobs.retry(trip, job.pk)
    assert tasks.run(str(job.pk)) == "succeeded"
    assert len(script.requests) == 2  # the second paid call, the last allowed
    finished = ModelCall.objects.filter(status="succeeded").get()
    assert finished.attempt == 2 and finished.provider_request_id == "req_second"
    ledger = budget.current()
    assert ledger.spent_usd == Decimal("0.00080000")  # 1000 x 0.5 + 200 x 1.5, per million
    assert ledger.unknown_usd == Decimal("0")
    assert jobs.job_payload(job)["status"] == "succeeded"
    assert reconcile.reconcile(now=frozen.at) == NOTHING
