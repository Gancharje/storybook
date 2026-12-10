"""The job of L2 as the runner of PR-05 runs it, and what its refusals mean
there (the integration of PR-09 onto PR-05 and PR-07).

The registration at the start (``l2_job.register``): offline the completer of
the mode is built there; live the start asks nothing of the gateway. What a
refusal of the layer means for the job: a blocked barrier (a photo that is
not analysed yet) is PAUSED and not stale -- the trip is where the job left
it, and what the job waits for is another layer's work -- while a real
``conflict`` stays stale. A refusal the gateway pauses on -- the budget has
no room -- is no failure of the grouping. The checkpoints of a paid call:
the answer of a chunk is kept with the job, and an attempt that runs again
answers the chunks it paid for from what is stored, never a second paid
call; a prompt the job paid for whose stored answer cannot be read pauses
the job. The runner enters the handler outside any transaction, where the
handler pays.

The handler itself, against the stand-ins, is tested in
``tests/test_l2_grouping.py``; what is proved here is the seam with the
runner.
"""

from __future__ import annotations

import pytest
from django.db import connection
from django.test import override_settings

from tests import test_jobs_support as support
from tests.l1 import MODEL as L1_MODEL
from tests.l1 import Gateway, Photos, move_on
from tests.l2 import MODEL, answering, budget_of
from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.test_gateway_completer import NOT_JSON, SNAPSHOT
from tests.test_l2_grouping import Corpus as Corpus
from travelbook.core.errors import ApiError
from travelbook.jobs import registry as job_registry
from travelbook.jobs import services, tasks
from travelbook.jobs.models import Job, Status
from travelbook.knowledge import l2_job

pytestmark = support.TRANSACTIONAL

broker, frozen, handlers = support.broker, support.frozen, support.handlers

BLOCKED = "Not every photo has an accepted analysis yet."


@pytest.fixture(autouse=True)
def model_settings():
    """The settings name the models the stand-ins run under, as they name
    real ones."""
    with override_settings(RUNWARE_MODEL_L1=L1_MODEL, RUNWARE_MODEL_L2=MODEL):
        yield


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
    with (
        override_settings(RUNWARE_MODEL_L2=""),
        pytest.raises(ValueError, match="RUNWARE_MODEL_L2"),
    ):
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


@override_settings(LLM_MODE="live")
def test_in_live_mode_one_job_runs_through_register_and_the_runner(
    world, trip, photos, broker, frozen, monkeypatch
):
    """(the L2 twin of PR-08's M1) The paid path of live mode, end to end:
    the start registers the handler with the lazy completer of ``l1_job`` --
    the name the base spells ``_LazyCompleter`` -- the first job resolves
    ``runtime.default_completer()`` (stood in for here), and the grouping is
    written from what it answered. The start itself asked nothing: the
    resolution is the first job's, once."""
    from travelbook.gateway import runtime
    from travelbook.knowledge.models import Grouping

    def refuse(*args, **kwargs):
        raise AssertionError("default_completer was called while registering")

    monkeypatch.setattr(runtime, "default_completer", refuse)
    monkeypatch.setattr(job_registry, "_handlers", {})
    l2_job.register()
    assert sorted(job_registry.registered()) == ["l2"]

    Corpus(world, trip, photos, 2)
    gateway = Gateway(answering())
    resolutions: list[int] = []

    def completer_of_mode():
        resolutions.append(1)
        return gateway

    monkeypatch.setattr(runtime, "default_completer", completer_of_mode)
    job, made = services.enqueue(trip, operation="l2")
    assert made
    assert tasks.run(str(job.pk)) == Status.SUCCEEDED, support.fresh(job).reason
    # The lazy completer resolved here, at the first job -- and once.
    assert resolutions == [1]
    grouping = Grouping.objects.get(trip=trip, status="accepted")
    assert grouping.model_call_ids == [str(gateway.answers[0].model_call_id)]
    assert len(gateway.asked) == 1


# --- What a refusal means for the job ---------------------------------------------


def test_the_blocked_codes_of_the_runner_are_the_codes_the_barriers_raise():
    """(W6 of the integration review) The runner keeps a blocked state apart
    from a stale writer by the codes the layers refuse with: the set is tied
    to the errors the barriers really answer with -- the barrier of L1 and
    the two reasons of the barrier of L2 -- as the gateway's own sets are
    held to its codes (``test_limiter``). A code renamed on one side is a
    failure here, not a job that pauses for ever or goes stale."""
    from travelbook.jobs import runner
    from travelbook.knowledge import analysis, grouping

    raised = {
        analysis.AnalysisBlocked(
            analysis.Coverage((analysis.AssetState("asset:p01", "pending"),))
        ).code,
        grouping.GroupingBlocked("missing", 1).code,
        grouping.GroupingBlocked("stale", 1).code,
    }
    assert raised == runner.BLOCKED_CODES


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


# --- What the gateway's pause means, and what a job pays for twice ----------------


def test_a_refusal_the_gateway_pauses_on_is_no_failure_of_the_grouping(
    world, trip, photos, broker, frozen, handlers
):
    """A budget refusal (``PAUSE_CODES``) ends the attempt paused and buys no
    grouping failure: nothing was paid that the job could use, and the reason
    is the runner's to keep (the integration of PR-09 onto PR-07)."""
    from travelbook.knowledge.models import Grouping

    Corpus(world, trip, photos, 2)
    refusal = ApiError(
        "budget_exhausted",
        "The project budget has no room for this call.",
        429,
        {"pause": True},
        retryable=False,
    )
    # The start registered l2; this test runs its own handler under the name.
    job_registry._handlers.pop("l2", None)
    handlers(l2_job.make_handler(Gateway(refusal), model_id=MODEL), "l2")
    job, made = services.enqueue(trip, operation="l2")
    assert made
    assert tasks.run(str(job.pk)) == Status.PAUSED
    row = Job.objects.get(pk=job.pk)
    assert (row.status, row.reason, row.error_code) == (
        Status.PAUSED,
        "The project budget has no room for this call.",
        "",
    )
    assert Grouping.objects.filter(trip=trip).count() == 0


@override_settings(MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L2="google:gemma@4-31b")
def test_a_wait_of_the_gateway_is_no_failure_of_the_grouping_and_costs_no_attempt(
    world, trip, photos, broker, frozen, handlers
):
    """(W1 of the integration review) The gateway had no place for the call
    (``busy``): nothing was asked, nothing was written. The runner counts a
    wait, not an attempt, and asks the job again at the wait it names -- so
    the grouping keeps no failed row for it, and the page and the API may not
    say the grouping failed."""
    from tests.test_gateway_transport import Scripted
    from travelbook.gateway import limiter
    from travelbook.gateway.completer import make_completer
    from travelbook.knowledge.models import Grouping

    never_asked = Scripted()  # asked, it would fail loudly: no place, no call
    gate = limiter.Limiter(vision=1, text=1, art=1)
    with gate.place("text", seconds=30):  # the one place of the kind is taken
        # The start registered l2; this test runs its own handler under the name.
        job_registry._handlers.pop("l2", None)
        handlers(l2_job.make_handler(make_completer(transport=never_asked, limiter=gate)), "l2")
        Corpus(world, trip, photos, 2)
        job, made = services.enqueue(trip, operation="l2")
        assert made
        assert tasks.run(str(job.pk)) == Status.FAILED

        row = support.fresh(job)
        # The wait costs no attempt: the count stands, and the wait is counted
        # on the job; the job is asked again at the wait it was named.
        assert (row.status, row.attempts, row.waits, row.retryable) == (
            Status.FAILED,
            1,
            1,
            True,
        )
        assert row.error_code == "busy"
        assert row.retry_after is not None
        assert Grouping.objects.filter(trip=trip).count() == 0
        assert never_asked.requests == []


def test_an_answer_kept_under_another_model_is_not_kept(
    world, trip, photos, broker, frozen, handlers
):
    """(W3 of the integration review) The checkpoint of a paid call is bound
    to the model, the prompt version and the configuration, as the base's L1
    binds its own: the model changed between two attempts, so what the first
    attempt paid for under model A is not kept for the second, which asks
    again under model B -- the grouping is never stamped with model B over an
    answer model A gave."""
    from tests.l2 import in_threes
    from travelbook.knowledge.models import Grouping

    Corpus(world, trip, photos, 6)
    boom = RuntimeError("the worker died after the second chunk")
    first = Gateway(in_threes, boom)  # attempt 1: pays chunk 1, dies on chunk 2
    # The start registered l2; this test runs its own handlers under the name.
    job_registry._handlers.pop("l2", None)
    handlers(checkpointed_handler(first, "model-a"), "l2")
    with override_settings(L2_INPUT_TOKENS=budget_of(trip, parts=3)):
        job, made = services.enqueue(trip, operation="l2")
        assert made
        assert tasks.run(str(job.pk)) == Status.FAILED
        row = support.fresh(job)
        kept = row.result.get(l2_job.ANSWERS_KEY) or {}
        assert len(kept) == 1

        # The model changed under the same job: nothing of model A is kept.
        # Each output answers as the call it is given, whatever order the
        # attempts ask the calls in.
        second = Gateway(answering(), answering(), answering())
        job_registry._handlers.pop("l2", None)
        handlers(checkpointed_handler(second, "model-b"), "l2")
        services.retry(trip, job.pk)
        assert tasks.run(str(job.pk)) == Status.SUCCEEDED
        asked_selectors = [prompt.selector for prompt in second.asked]
        assert asked_selectors == ["chunk:1/2", "chunk:2/2", "reconciliation"]
        grouping = Grouping.objects.get(trip=trip, status="accepted")
        assert grouping.model_id == "model-b"
        assert set(grouping.model_call_ids) <= {
            str(answer.model_call_id) for answer in second.answers
        }


def checkpointed_handler(gateway, model_id: str = MODEL):
    """The handler as ``register`` wires it: the runner's own checkpoint and
    pause, under the model named."""
    from travelbook.jobs import services as job_services

    return l2_job.make_handler(
        gateway, model_id=model_id, checkpoint=job_services.checkpoint, pause=job_services.pause
    )


def test_a_chunk_asked_again_is_answered_from_the_checkpoint(
    world, trip, photos, broker, frozen, handlers
):
    """The answer of a paid call is kept with the job (``services.checkpoint``):
    an attempt that runs again answers the chunks this job paid for from what
    is stored -- the completer is asked for the missing calls only, and no
    prompt of one job is paid for twice (PR-07's note (c))."""
    from tests.l2 import in_threes
    from travelbook.knowledge.models import Grouping

    Corpus(world, trip, photos, 6)
    boom = RuntimeError("the worker died after the second chunk")
    # Attempt 1 pays for the first chunk and dies on the second; attempt 2
    # answers the second chunk and the reconciliation.
    gateway = Gateway(in_threes, boom, in_threes, answering())
    # The start registered l2; this test runs its own handler under the name.
    job_registry._handlers.pop("l2", None)
    handlers(checkpointed_handler(gateway), "l2")
    with override_settings(L2_INPUT_TOKENS=budget_of(trip, parts=3)):
        job, made = services.enqueue(trip, operation="l2")
        assert made
        # The first attempt pays for the first chunk and dies on the second.
        assert tasks.run(str(job.pk)) == Status.FAILED
        row = support.fresh(job)
        assert (row.attempts, row.retryable) == (1, True)
        kept = row.result.get(l2_job.ANSWERS_KEY) or {}
        assert len(kept) == 1

        # The second attempt reuses what the first paid for, and completes.
        services.retry(trip, job.pk)
        ended = tasks.run(str(job.pk))
        row_now = support.fresh(job)
        assert ended == Status.SUCCEEDED, (row_now.error, row_now.error_code, row_now.reason)
        asked_selectors = [prompt.selector for prompt in gateway.asked]
        assert asked_selectors == ["chunk:1/2", "chunk:2/2", "chunk:2/2", "reconciliation"]
        row = support.fresh(job)
        grouping = Grouping.objects.get(trip=trip, status="accepted")
        assert len(grouping.model_call_ids) == 3
        # The answer the first attempt paid for is among the calls the
        # grouping names.
        assert {entry["model_call_id"] for entry in kept.values()} <= set(grouping.model_call_ids)


def test_an_unreadable_stored_answer_is_not_kept_and_the_call_is_asked_again(
    world, trip, photos, broker, frozen, handlers
):
    """(W4 of the integration review) An entry of the job's checkpoints that
    cannot be read again is treated as not kept: the call is asked again --
    the damaged entry never blocked the job -- and the answer then written
    takes its place on the checkpoint. What a committed answer that could not
    be written is, that is the gateway's own ``result_accepted`` pause; no
    pause of this layer's own remains for an unreadable entry. (This test
    replaced one that enshrined the old dead-end pause.)"""
    from tests.l2 import in_threes
    from travelbook.knowledge.models import Grouping

    Corpus(world, trip, photos, 6)
    boom = RuntimeError("the worker died after the second chunk")
    # Attempt 1 pays for the first chunk and dies on the second; attempt 2
    # asks again -- the damaged entry is not kept -- and answers every call
    # it is given, whatever the selector.
    gateway = Gateway(in_threes, boom, answering(), answering(), answering())
    # The start registered l2; this test runs its own handler under the name.
    job_registry._handlers.pop("l2", None)
    handlers(checkpointed_handler(gateway), "l2")
    with override_settings(L2_INPUT_TOKENS=budget_of(trip, parts=3)):
        job, made = services.enqueue(trip, operation="l2")
        assert made
        assert tasks.run(str(job.pk)) == Status.FAILED
        row = support.fresh(job)
        kept = row.result.get(l2_job.ANSWERS_KEY) or {}
        [first_key] = kept

        # The stored answer of the first chunk is damaged on the row.
        Job.objects.filter(pk=job.pk).update(
            result={"l2_answers": {first_key: {"data": "not one object", "model_call_id": "x"}}}
        )
        services.retry(trip, job.pk)
        assert tasks.run(str(job.pk)) == Status.SUCCEEDED, support.fresh(job).reason
        # The damaged entry was not kept: the chunk was asked again (once),
        # the second chunk and the reconciliation answered as they are -- and
        # the fresh answer replaced the damaged one on the checkpoint.
        asked_selectors = [prompt.selector for prompt in gateway.asked]
        assert asked_selectors == [
            "chunk:1/2",
            "chunk:2/2",
            "chunk:1/2",
            "chunk:2/2",
            "reconciliation",
        ]
        row = support.fresh(job)
        # The accepted grouping names only the calls of the second attempt:
        # the damaged entry's answer is nowhere in it, the fresh answers are.
        grouping = Grouping.objects.get(trip=trip, status="accepted")
        assert grouping.model_call_ids == [
            str(answer.model_call_id) for answer in gateway.answers[1:]
        ]


def test_a_kept_answer_whose_model_call_id_is_a_list_is_not_kept_and_the_call_is_asked_again(
    world, trip, photos, broker, frozen, handlers
):
    """(The twin of PR-10's L3) An entry of the job's checkpoints whose
    ``model_call_id`` is a list, not a uuid -- the read raised an
    ``AttributeError`` the old guard did not catch -- is treated as not kept:
    the call is asked again and the accepted grouping names the fresh answers
    alone."""
    from tests.l2 import in_threes
    from travelbook.knowledge.models import Grouping

    Corpus(world, trip, photos, 6)
    boom = RuntimeError("the worker died after the second chunk")
    # Attempt 1 pays for the first chunk and dies on the second; attempt 2
    # asks the whole plan again -- the damaged entry is not kept.
    gateway = Gateway(in_threes, boom, answering(), answering(), answering())
    # The start registered l2; this test runs its own handler under the name.
    job_registry._handlers.pop("l2", None)
    handlers(checkpointed_handler(gateway), "l2")
    with override_settings(L2_INPUT_TOKENS=budget_of(trip, parts=3)):
        job, made = services.enqueue(trip, operation="l2")
        assert made
        assert tasks.run(str(job.pk)) == Status.FAILED
        row = support.fresh(job)
        kept = row.result.get(l2_job.ANSWERS_KEY) or {}
        [first_key] = kept

        # The stored answer of the first chunk is damaged on the row: its
        # model call id is a list, no uuid -- the shape the old guard let
        # escape as an AttributeError.
        Job.objects.filter(pk=job.pk).update(
            result={
                l2_job.ANSWERS_KEY: {
                    first_key: {"data": kept[first_key]["data"], "model_call_id": []}
                }
            }
        )
        services.retry(trip, job.pk)
        assert tasks.run(str(job.pk)) == Status.SUCCEEDED, support.fresh(job).reason
        asked_selectors = [prompt.selector for prompt in gateway.asked]
        assert asked_selectors == [
            "chunk:1/2",
            "chunk:2/2",
            "chunk:1/2",
            "chunk:2/2",
            "reconciliation",
        ]
        grouping = Grouping.objects.get(trip=trip, status="accepted")
        assert grouping.model_call_ids == [
            str(answer.model_call_id) for answer in gateway.answers[1:]
        ]


def test_an_answers_container_that_is_a_list_is_treated_as_empty(
    world, trip, photos, broker, frozen, handlers, monkeypatch
):
    """(PR-09 part C) An answers container of the job's checkpoints that is a
    list, not a mapping, is treated as empty: nothing is kept from it, the
    call is asked again -- two asks in all -- and the accepted grouping names
    the fresh answer alone; the read escapes no exception to the runner."""
    from travelbook.knowledge import grouping as grouping_services
    from travelbook.knowledge.models import Grouping

    Corpus(world, trip, photos, 3)
    real_apply = grouping_services.apply
    paid = {"apply": 0}

    def dies_once(trip_, response, **given):
        paid["apply"] += 1
        if paid["apply"] == 1:
            raise RuntimeError("the worker died after the call was paid")
        return real_apply(trip_, response, **given)

    monkeypatch.setattr(grouping_services, "apply", dies_once)
    # Attempt 1 pays for the one call of the corpus and dies on the write;
    # attempt 2 -- the container is empty, nothing kept -- asks it again.
    gateway = Gateway(answering(), answering())
    # The start registered l2; this test runs its own handler under the name.
    job_registry._handlers.pop("l2", None)
    handlers(checkpointed_handler(gateway), "l2")
    job, made = services.enqueue(trip, operation="l2")
    assert made
    assert tasks.run(str(job.pk)) == Status.FAILED
    row = support.fresh(job)
    kept = row.result.get(l2_job.ANSWERS_KEY) or {}
    assert len(kept) == 1

    # The answers container of the job is damaged on the row: a list that is
    # not empty, not the mapping the read of the kept answers expects (an
    # empty list would be absorbed by the read's own `or {}`).
    Job.objects.filter(pk=job.pk).update(result={l2_job.ANSWERS_KEY: ["damaged"]})
    services.retry(trip, job.pk)
    assert tasks.run(str(job.pk)) == Status.SUCCEEDED, support.fresh(job).reason
    # Nothing was kept from the damaged container: the corpus was asked again
    # (the second of the two asks) and its fresh answer alone is in the
    # accepted grouping.
    assert len(gateway.asked) == 2
    grouping = Grouping.objects.get(trip=trip, status="accepted")
    assert grouping.model_call_ids == [str(gateway.answers[1].model_call_id)]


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
        assert config.output_bound("l1") == config.OUTPUT_TOKENS["l1"]


def test_the_bound_of_l2_is_sized_to_the_answer_the_contract_asks():
    """(the live run of 2026-12-10) The planning value of ``l2`` is the
    answer one call of the grouping needs -- the themes of the chunk with
    their member ids, their relations, and the montage and group requests --
    not the contract's caps, at which an answer is unbounded prose. Pinned by
    the constant: the reserve the plan keeps out of the budget and the
    estimate a call holds while it is uncertain derive from it, and the
    setting in force is not above it."""
    import json

    from django.conf import settings

    from travelbook.gateway import config
    from travelbook.knowledge import l2

    # The contract's shape the bound is sized under: an answer may name that
    # many topics (the photos of the call), with that many members each.
    caps = l2.limits()
    assert caps["max_topics"] == 200
    assert config.OUTPUT_TOKENS["l2"] == 6000
    assert config.output_bound("l2") == 6000
    assert settings.L2_OUTPUT_TOKENS == 6_000

    # The answer of one call, in the shape the prompt asks and the live
    # answers used: a chunk of 30 photos under ten themes (a title and a
    # sentence of what unites the members each), three relations and two
    # requests -- estimated with the estimator of the plan, it fits the
    # bound; the same shape at the contract's caps does not.
    def an_answer(title, summary, rel_description, req_description, constraint):
        asset = "asset:550e8400-e29b-41d4-a716-000000000000"
        per = 3
        return {
            "topics": [
                {
                    "local_id": f"t{t}",
                    "title": "Т" * title,
                    "summary": "С" * summary,
                    "asset_ids": [
                        asset.replace("000000000000", f"{i:012d}")
                        for i in range(t * per, (t + 1) * per)
                    ],
                    "object_ids": ["object:o1", "object:o2", "object:o3"],
                }
                for t in range(10)
            ],
            "relations": [
                {
                    "left_ref": "topic:t0",
                    "right_ref": "topic:t1",
                    "kind": "context",
                    "source_refs": [asset],
                    "description": "Р" * rel_description,
                }
            ]
            * 3,
            "requests": [
                {
                    "local_id": f"r{i}",
                    "type": "V06",
                    "role": "header_art",
                    "subject_ref": "topic:t0",
                    "scope_ref": "topic:t0",
                    "source_refs": [asset],
                    "description": "О" * req_description,
                    "visual_constraints": ["К" * constraint] * 2,
                    "priority": "normal",
                    "payload": {"asset_ids": [asset], "legend": "Л" * 60},
                }
                for i in range(2)
            ],
        }

    shape = an_answer(title=25, summary=80, rel_description=100, req_description=120, constraint=60)
    assert caps["max_topics"] > len(shape["topics"])  # far under the caps
    assert l2.estimate_tokens(json.dumps(shape, ensure_ascii=False)) <= config.OUTPUT_TOKENS["l2"]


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
    with override_settings(
        MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L2="deepseek:v4@flash", L2_INPUT_TOKENS=300_000
    ):
        # A documented context bigger than the setting changes nothing.
        assert runtime.documented_context("l2") == 1_000_000
        assert l2.context_budget() == 300_000


def test_the_start_up_check_holds_to_the_budget_in_force():
    """(W6 of the integration review) The check the start makes of the budget
    of L2 reads the budget in force -- ``context_budget()``, the one the plan
    holds to -- not the raw setting: where the dated snapshot documents a
    smaller context than ``L2_INPUT_TOKENS``, the start refuses a reserve the
    documented budget cannot hold, exactly as the plan would at run time. A
    setting the snapshot does not undercut is checked as it always was."""
    from django.core.exceptions import ImproperlyConfigured

    from travelbook.knowledge import l2
    from travelbook.knowledge.apps import KnowledgeConfig

    app = object.__new__(KnowledgeConfig)  # the check reads the settings, not the app
    check = KnowledgeConfig._check_the_budget_of_l2

    with override_settings(
        MODEL_CONFIG_PATH=SNAPSHOT,
        RUNWARE_MODEL_L2="google:gemma@4-31b",
        L2_INPUT_TOKENS=300_000,
        L2_OUTPUT_TOKENS=262_144,
    ):
        # The plan holds to the documented context; the raw setting would
        # leave room enough, and the plan would refuse at the first job.
        assert l2.context_budget() == 262_144
        with pytest.raises(ImproperlyConfigured, match="snapshot"):
            check(app)

    with override_settings(
        MODEL_CONFIG_PATH=SNAPSHOT,
        RUNWARE_MODEL_L2="google:gemma@4-31b",
        L2_INPUT_TOKENS=300_000,
        L2_OUTPUT_TOKENS=50_000,
    ):
        # The documented budget holds the system message, the contract and
        # this reserve: the start says nothing.
        assert l2.context_budget() == 262_144
        check(app)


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


@override_settings(MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L2="google:gemma@4-31b")
def test_the_l2_call_is_asked_in_the_json_output_format_on_every_attempt(
    world, trip, photos, broker, frozen, handlers
):
    """(T2 of the integration review) The provider answers bare JSON only
    when the request carries the JSON output format; without it the answer
    comes back inside a Markdown fence and every paid attempt is spent for
    nothing. The call of L2 is asked inside the gateway's own frame, exactly
    as the base's L1 asks its own -- the first attempt AND the repair carry
    the format."""
    import json

    from tests.l2 import cover
    from tests.test_gateway_transport import Scripted, answer
    from travelbook.gateway.completer import make_completer
    from travelbook.gateway.transport import Usage

    corpus = Corpus(world, trip, photos, 2)
    script = Scripted(
        answer(NOT_JSON),
        answer(
            json.dumps(cover([f"asset:{item['id']}" for item in corpus.assets])),
            usage=Usage(1000, 200),
        ),
    )
    # The start registered l2; this test runs its own handler under the name.
    job_registry._handlers.pop("l2", None)
    handlers(l2_job.make_handler(make_completer(transport=script)), "l2")
    job, made = services.enqueue(trip, operation="l2")
    assert made
    assert tasks.run(str(job.pk)) == Status.SUCCEEDED, support.fresh(job).reason

    assert len(script.requests) == 2  # the call and its one repair
    asked = {"type": "json_object"}
    assert script.requests[0].response_format == asked
    assert script.requests[1].response_format == asked


@override_settings(MODEL_CONFIG_PATH=SNAPSHOT, RUNWARE_MODEL_L2="google:gemma@4-31b")
@pytest.mark.usefixtures("paid_calls_outside_a_transaction")
def test_a_revision_that_moves_between_the_attempts_costs_no_second_attempt(world, trip, photos):
    """(W2 of the integration review, the twin of the base's test of L1) The
    ``still_held`` the handler hands the real completer is the same read of
    the revision in force as the one the call is opened with, run before
    every paid attempt -- the repair included. The first answer is refused
    (it covers one photo of two); while the repair is prepared the revision
    moves on: the repair asks nothing -- one request, one row of the call,
    409, and no grouping kept."""
    import json

    from tests.l2 import cover
    from tests.test_gateway_transport import Scripted, answer
    from travelbook.gateway.completer import make_completer
    from travelbook.gateway.models import ModelCall
    from travelbook.gateway.transport import Usage
    from travelbook.knowledge.models import Grouping

    class MovesRevision(Scripted):
        """A scripted transport that moves the trip on while it serves its
        answer: the revision the job was made for is no longer in force by
        the time the call's repair is prepared."""

        def __init__(self, *script, trip):
            super().__init__(*script)
            self._trip = trip

        def complete(self, request):
            move_on(self._trip)
            return super().complete(request)

    corpus = Corpus(world, trip, photos, 2)
    transport = MovesRevision(
        answer(
            json.dumps(cover([f"asset:{corpus.assets[0]['id']}"])),
            usage=Usage(100, 20),
        ),
        answer(
            json.dumps(cover([f"asset:{item['id']}" for item in corpus.assets])),
            usage=Usage(100, 20),
        ),
        trip=trip,
    )
    handler = l2_job.make_handler(make_completer(transport=transport))
    job = Job.objects.create(
        trip=trip,
        revision=1,
        operation="l2",
        input_hash="0" * 64,
        payload={},
        max_attempts=3,
    )
    with pytest.raises(ApiError) as caught:
        handler(job)
    assert (caught.value.code, caught.value.status) == ("conflict", 409)
    # The repair was never asked: the revision moved on before it was paid.
    assert len(transport.requests) == 1
    assert ModelCall.objects.count() == 1
    assert Grouping.objects.filter(trip=trip).count() == 0
