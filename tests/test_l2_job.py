"""The job of L2 as the runner of PR-05 runs it, and what its refusals mean
there (the integration of PR-09 onto PR-05 and PR-07).

The registration at the start (``l2_job.register``): offline the completer of
the mode is built there; live the start asks nothing of the gateway. What a
refusal of the layer means for the job: a blocked barrier (a photo that is
not analysed yet) is PAUSED and not stale -- the trip is where the job left
it, and what the job waits for is another layer's work -- while a real
``conflict`` stays stale. The runner enters the handler outside any
transaction, where the handler pays.

The handler itself, against the stand-ins, is tested in
``tests/test_l2_grouping.py``; what is proved here is the seam with the
runner.
"""

from __future__ import annotations

import pytest
from django.db import connection
from django.test import override_settings

from tests import test_jobs_support as support
from tests.l1 import Photos
from tests.test_l2_grouping import Corpus as Corpus
from travelbook.core.errors import ApiError
from travelbook.jobs import services, tasks
from travelbook.jobs.models import Job, Status
from travelbook.knowledge import l2_job

pytestmark = support.TRANSACTIONAL

broker, frozen, handlers = support.broker, support.frozen, support.handlers

BLOCKED = "Not every photo has an accepted analysis yet."


@pytest.fixture
def photos(monkeypatch):
    """The active photos of the test, and the stand-in for the assets service."""
    book = Photos()
    book.install(monkeypatch)
    return book


def blocked(code: str, message: str):
    """A handler that refuses with a blocked state, as the barriers do."""

    def refuse(job):
        raise ApiError(code, message, 409, {}, retryable=False)

    return refuse


def outside(job):
    """A handler that says whether it was entered inside a transaction."""
    return {"inside": connection.in_atomic_block}


# --- The registration at the start -----------------------------------------------


def test_the_grouping_is_registered_at_the_worker_start(monkeypatch):
    """``register`` makes the handler the one that runs ``l2``, as
    ``l1_job.register`` does for L1: offline the completer exists when the
    start ends, and a blank ``RUNWARE_MODEL_L2`` ends the start with nothing
    registered -- never a per-job retry of a start-up mistake."""
    from travelbook.jobs import registry as job_registry

    # A start of its own, on a cleared registry.
    monkeypatch.setattr(job_registry, "_handlers", {})
    with override_settings(RUNWARE_MODEL_L2="fixture:l2"):
        l2_job.register()
    assert sorted(job_registry.registered()) == ["l2"]
    assert job_registry.handler_for("l2") is not None

    monkeypatch.setattr(job_registry, "_handlers", {})
    with override_settings(RUNWARE_MODEL_L2=""):
        with pytest.raises(ValueError, match="RUNWARE_MODEL_L2"):
            l2_job.register()
    assert job_registry.registered() == ()


def test_in_live_mode_the_start_registers_l2_without_asking_for_the_completer(monkeypatch):
    """Live, the completer of the mode is resolved when the first job asks
    for it: the start itself asks nothing of the gateway, and ``l2`` is
    registered."""
    from travelbook.gateway import runtime
    from travelbook.jobs import registry as job_registry

    def refuse(*args, **kwargs):
        raise AssertionError("default_completer was called while registering")

    with override_settings(LLM_MODE="live"):
        monkeypatch.setattr(runtime, "default_completer", refuse)
        monkeypatch.setattr(job_registry, "_handlers", {})
        l2_job.register()
    assert sorted(job_registry.registered()) == ["l2"]


# --- What a refusal means for the job ---------------------------------------------


@pytest.mark.parametrize(
    ("code", "message", "status"),
    [
        ("analysis_incomplete", BLOCKED, Status.PAUSED),
        ("not_grouped", "The photos of the trip are not grouped yet.", Status.PAUSED),
        ("grouping_stale", "The photos are not grouped as they are now.", Status.PAUSED),
        ("conflict", "The trip changed since this result was made.", Status.STALE),
    ],
    ids=["analysis_incomplete", "not_grouped", "grouping_stale", "conflict-stays-stale"],
)
def test_a_blocked_barrier_is_paused_and_a_conflict_is_stale(
    trip, broker, frozen, handlers, code, message, status
):
    """The blocked states of the layers (ADR-0037, ADR-0038) are not a stale
    writer: the job pauses with the sentence the layer wrote, and nothing is
    retried on its own. A real ``conflict`` stays stale."""
    job = support.queued(trip, handlers(blocked(code, message)))
    assert tasks.run(str(job.pk)) == status
    row = support.fresh(job)
    assert (row.error, row.error_code) == ("", "")
    if status is Status.PAUSED:
        assert (row.reason, row.finished_at, row.retryable) == (message, None, False)
        # Nothing moves it by itself: no redelivery while it is paused.
        assert tasks.run(str(job.pk)) is None
        assert broker.count(str(job.pk)) == 1


def test_a_barrier_that_blocks_the_grouping_is_paused_not_stale(
    world, trip, photos, private_media, broker, frozen
):
    """End to end: the handler of ``l2`` that the start registered, on a trip
    one of whose photos is not analysed yet -- the job pauses with the
    barrier's sentence, and nothing is paid for it."""
    from travelbook.jobs import registry as job_registry

    assert job_registry.handler_for("l2") is not None

    Corpus(world, trip, photos, 3)
    # A fourth photo, active and never analysed: the barrier of L1 blocks.
    world.add("asset", "a003", trip)
    photos.add(trip, "a003", root=private_media)

    job, made = services.enqueue(trip, operation="l2")
    assert made
    assert tasks.run(str(job.pk)) == Status.PAUSED
    row = Job.objects.get(pk=job.pk)
    assert (row.status, row.reason, row.attempts) == (Status.PAUSED, BLOCKED, 1)
    assert (row.error, row.error_code, row.finished_at) == ("", "", None)


def test_a_photo_that_is_not_ready_yet_is_not_the_corpus(
    world, trip, photos, monkeypatch, broker, frozen
):
    """The corpus of L2 is what ``trips.services.assets_ready`` hands over
    (the integration with PR-08): a photo that is active but still being
    normalised is not in it -- the barrier counts it among the waiting and
    refuses, instead of grouping a corpus that quietly misses it."""
    from travelbook.knowledge.models import Grouping
    from travelbook.trips import services as trips_services

    Corpus(world, trip, photos, 3)
    active = photos.ready(trip)
    still_normalising = active[-1]
    monkeypatch.setattr(
        trips_services,
        "assets_ready",
        lambda ready_trip: [asset for asset in active if asset is not still_normalising],
    )

    job, made = services.enqueue(trip, operation="l2")
    assert made
    assert tasks.run(str(job.pk)) == Status.PAUSED
    row = Job.objects.get(pk=job.pk)
    assert (row.status, row.reason) == (Status.PAUSED, BLOCKED)
    assert Grouping.objects.count() == 0


def test_the_runner_enters_the_handler_outside_any_transaction(trip, broker, frozen, handlers):
    """The handler of a job pays, so the runner enters it outside any
    transaction (PR-05): the handler of this test says where it ran."""
    job = support.queued(trip, handlers(outside))
    assert tasks.run(str(job.pk)) == Status.SUCCEEDED
    assert support.fresh(job).result == {"inside": False}


# --- What the gateway binds for L2 -----------------------------------------------


def test_the_output_bound_of_a_call_of_l2_is_the_setting():
    """The gateway's completion bound and reserve for ``l2`` is the setting
    ``L2_OUTPUT_TOKENS`` (the integration of PR-09 onto PR-06/07): the
    planning value of the table stands only where the setting is no whole
    number of at least one."""
    from django.test import override_settings

    from travelbook.gateway import config

    with override_settings(L2_OUTPUT_TOKENS=1234):
        assert config.output_bound("l2") == 1234
    with override_settings(L2_OUTPUT_TOKENS=0):
        assert config.output_bound("l2") == config.OUTPUT_TOKENS["l2"]
    with override_settings(L2_OUTPUT_TOKENS="many"):
        assert config.output_bound("l2") == config.OUTPUT_TOKENS["l2"]
    # The other operations keep their planning values.
    with override_settings(L2_OUTPUT_TOKENS=1234):
        assert config.output_bound("l1") == 500


def test_the_budget_of_a_call_holds_to_what_the_snapshot_documents(trip):
    """``L2_INPUT_TOKENS`` is the operator's estimate; when the dated snapshot
    documents a smaller context for the model configured for L2, the
    documented one holds (the integration of PR-09 onto PR-06/07). Where no
    snapshot is readable, or it documents a bigger context, the setting
    stands."""
    from django.test import override_settings

    from tests.test_gateway_completer import SNAPSHOT
    from travelbook.gateway import runtime
    from travelbook.knowledge import l2

    with override_settings(RUNWARE_MODEL_L2="fixture:l2", L2_INPUT_TOKENS=300_000):
        assert runtime.documented_context("l2") is None
        assert l2.context_budget() == 300_000
    with override_settings(MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L2="google:gemma@4-31b"):
        assert runtime.documented_context("l2") == 262_144
        with override_settings(L2_INPUT_TOKENS=300_000):
            assert l2.context_budget() == 262_144
        # A setting under the documented context is the operator's to lower.
        with override_settings(L2_INPUT_TOKENS=9_000):
            assert l2.context_budget() == 9_000
    with override_settings(MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L2="deepseek:v4@flash"):
        # A documented context bigger than the setting changes nothing.
        with override_settings(L2_INPUT_TOKENS=300_000):
            assert runtime.documented_context("l2") == 1_000_000
            assert l2.context_budget() == 300_000


def test_the_validators_problem_list_is_capped():
    """The validator of the layer hands the gateway at most ``MAX_REPORTED``
    problems -- as many as an error answer carries; the answer is refused all
    the same (the integration of PR-09 onto PR-06/07)."""
    from tests.l2 import cover, example_shown
    from travelbook.contracts.problems import MAX_REPORTED
    from travelbook.knowledge import l2_job

    shown = example_shown()
    photos_of = ["asset:p01", "asset:p02"]
    response = cover(photos_of, [[ref] for ref in photos_of * 30])
    for number, topic in enumerate(response["topics"]):
        topic["date"] = str(number)  # a field the contract of a topic has no room for

    found = l2_job.make_validator(None, 1, shown)(response)
    assert len(found) == MAX_REPORTED
    assert [problem.path for problem in found[:3]] == [
        "$.topics[0].date",
        "$.topics[1].date",
        "$.topics[2].date",
    ]
