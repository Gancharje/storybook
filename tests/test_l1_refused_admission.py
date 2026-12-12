"""RS2: a settled provider refusal survives the worker and logical job."""

import json
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal
from threading import Event

import pytest

from tests import handoff
from tests.l1 import Upload, add_photos, for_photo, move_on, outside, png
from tests.test_gateway_completer import NOT_JSON, SNAPSHOT, Guard
from tests.test_gateway_transport import Scripted, answer
from tests.test_jobs_support import in_background
from travelbook.core.errors import ApiError
from travelbook.gateway import budget
from travelbook.gateway.completer import make_completer
from travelbook.gateway.models import ModelCall
from travelbook.gateway.transport import TransportError, Usage
from travelbook.jobs import reconcile, registry, runner, tasks
from travelbook.jobs import services as jobs
from travelbook.jobs.models import Job, Status
from travelbook.knowledge import analysis, l1, l1_job
from travelbook.knowledge.models import PhotoAnalysis

pytestmark = outside


@pytest.fixture
def photo(trip, settings, monkeypatch):
    settings.MODEL_CONFIG_PATH = SNAPSHOT
    settings.RUNWARE_MODEL_L1 = "google:gemma@4-31b"
    monkeypatch.setattr(tasks, "deliver", lambda ident: True)
    [added] = add_photos(trip, Upload("synthetic.png", png()))
    trip.refresh_from_db()
    return added["ref"]


def enqueue(trip, photo, version):
    job, made = jobs.enqueue(
        trip,
        operation="l1",
        payload={"asset_ref": photo},
        config_version=version,
    )
    assert made
    return job


def refusal(call):
    with pytest.raises(ApiError) as caught:
        call()
    assert caught.value.code == "provider_refused"
    assert caught.value.retryable is False
    return caught.value


@pytest.mark.parametrize("category", ["refused", "bad_request"])
def test_settlement_survives_worker_death_revision_and_configuration(
    trip, photo, category, monkeypatch, settings, tmp_path
):
    original = enqueue(trip, photo, "original")
    paused = enqueue(trip, photo, "paused")
    jobs.pause(trip, paused.pk, "Synthetic pause")
    transport = Scripted(TransportError(category))
    guard = Guard()
    handler = l1_job.make_handler(make_completer(transport=transport, guard=guard))

    def crash(*args, **kwargs):
        raise KeyboardInterrupt

    keep = l1_job._keep_failure
    monkeypatch.setattr(l1_job, "_keep_failure", crash)
    with registry.handed("l1", handler), pytest.raises(KeyboardInterrupt):
        runner.execute(str(original.pk))
    [call] = ModelCall.objects.filter(job=original)
    assert (call.status, call.error_category) == ("failed", category)
    assert call.finished_at is not None and call.started_at is not None
    assert len(call.photo_identity) == 64
    assert not PhotoAnalysis.objects.filter(trip=trip).exists()
    assert len(transport.requests) == 1

    # Failure recording is not the authority; the ledger already stands.
    found = analysis.coverage(trip, l1.Versions.current())
    assert found.failed[0].error["code"] == "provider_refused"
    assert photo not in found.outstanding
    monkeypatch.setattr(l1_job, "_keep_failure", keep)
    original.refresh_from_db()
    moment = original.lease_expires_at + timedelta(seconds=1)
    with registry.handed("l1", handler):
        reconcile.reconcile(now=moment)
        assert runner.execute(str(original.pk)) == Status.FAILED
    original.refresh_from_db()
    assert original.error_code == "provider_refused" and not original.retryable
    refusal(lambda: jobs.retry(trip, original.pk))
    refusal(lambda: jobs.resume(trip, paused.pk))
    refusal(lambda: enqueue(trip, photo, "new-logical-job"))

    before = l1.Versions.current()
    revised = tmp_path / "synthetic-model-snapshot.json"
    revised.write_bytes(SNAPSHOT.read_bytes() + b"\n")
    settings.MODEL_CONFIG_PATH = revised
    settings.RUNWARE_MODEL_L1 = "deepseek:v4@flash"
    move_on(trip)
    trip.refresh_from_db()
    after = l1.Versions.current()
    assert before.config_version != after.config_version
    refusal(lambda: enqueue(trip, photo, after.config_version))
    found = analysis.coverage(trip, after)
    assert found.failed[0].error["code"] == "provider_refused"
    assert found.outstanding == ()
    assert ModelCall.objects.filter(job__trip=trip).count() == 1
    assert len(transport.requests) == 1 and len(guard.outcomes) == 1


@pytest.mark.parametrize("repair", [False, True])
def test_competing_logical_jobs_serialize_even_during_repair(trip, photo, repair):
    first = enqueue(trip, photo, "first")
    second = enqueue(trip, photo, "second")
    entered, release = Event(), Event()

    class Held(Scripted):
        def complete(self, request):
            if not repair or self.requests:
                entered.set()
                assert release.wait(10)
            return super().complete(request)

    script = Held(*([answer(NOT_JSON)] if repair else []), TransportError("refused"))
    guard = Guard()
    handler = l1_job.make_handler(make_completer(transport=script, guard=guard))
    thread = in_background(lambda: handler(first))
    try:
        assert entered.wait(10)
        before = len(guard.events)
        with pytest.raises(ApiError) as caught:
            handler(second)
        assert caught.value.code == "attempt_underway"
        assert not ModelCall.objects.filter(job=second).exists()
        assert len(guard.events) == before
    finally:
        release.set()
        thread.join(10)
    assert not thread.is_alive()
    assert isinstance(thread.outcome, ApiError) and thread.outcome.code == "provider_refused"
    refusal(lambda: handler(second))
    assert len(script.requests) == (2 if repair else 1)
    assert (
        len(set(ModelCall.objects.filter(job=first).values_list("photo_identity", flat=True))) == 1
    )
    assert not ModelCall.objects.filter(job=second).exists()


def test_refusal_is_rechecked_after_limiter_wait(trip, photo):
    first = enqueue(trip, photo, "first")
    waiting = enqueue(trip, photo, "waiting")
    refusal_handler = l1_job.make_handler(
        make_completer(transport=Scripted(TransportError("bad_request")), guard=Guard())
    )

    class Limiter:
        @contextmanager
        def place(self, *args, **kwargs):
            refusal(lambda: refusal_handler(first))
            yield

    script = Scripted()
    guard = Guard()
    handler = l1_job.make_handler(make_completer(transport=script, guard=guard, limiter=Limiter()))
    refusal(lambda: handler(waiting))
    assert not script.requests and not guard.events
    assert not ModelCall.objects.filter(job=waiting).exists()


def test_reservation_rechecks_revision_before_transport(trip, photo):
    job = enqueue(trip, photo, "first")

    class ChangesRevision(Guard):
        def reserve(self, call):
            super().reserve(call)
            move_on(trip)

    script = Scripted()
    handler = l1_job.make_handler(make_completer(transport=script, guard=ChangesRevision()))
    with pytest.raises(ApiError) as caught:
        handler(job)
    assert caught.value.code == "conflict"
    assert not script.requests
    assert not ModelCall.objects.filter(job=job).exists()
    trip.refresh_from_db()
    assert trip.current_revision == job.revision


@pytest.mark.parametrize(
    ("category", "code"),
    [
        ("overloaded", "provider_overloaded"),
        ("timeout", "outcome_unknown"),
        ("budget", "budget_exhausted"),
    ],
)
def test_nonrefusals_do_not_become_permanent_photo_refusals(trip, photo, category, code):
    job = enqueue(trip, photo, "first")
    script = Scripted(*([] if category == "budget" else [TransportError(category)]))
    guard = Guard(refuse=(1,) if category == "budget" else ())
    handler = l1_job.make_handler(make_completer(transport=script, guard=guard))
    with pytest.raises(ApiError) as caught:
        handler(job)
    assert caught.value.code == code
    found = analysis.coverage(trip, l1.Versions.current())
    assert found.outstanding == (photo,)
    assert not found.failed or found.failed[0].error["code"] != "provider_refused"
    # A decision to allocate again is not a permanent refusal. An ambiguous
    # settlement retains its own gateway status and accounting.
    other = enqueue(trip, photo, "different")
    assert not ModelCall.objects.filter(job=other).exists()


def test_refusal_is_local_to_this_photo_and_legacy_settlement_is_honored(trip, photo):
    first = enqueue(trip, photo, "first")
    handler = l1_job.make_handler(
        make_completer(transport=Scripted(TransportError("refused")), guard=Guard())
    )
    refusal(lambda: handler(first))
    # A settlement predating the new digest column still names its immutable
    # uploaded photo through its original job, with no fabricated hash.
    ModelCall.objects.filter(job=first).update(photo_identity="")
    refusal(lambda: enqueue(trip, photo, "legacy"))
    [added] = add_photos(trip, Upload("other.png", png(color=(10, 20, 30))))
    trip.refresh_from_db()
    other = enqueue(trip, added["ref"], "different-photo")
    output = for_photo(handoff.example("l1"), added["ref"])
    script = Scripted(answer(json.dumps(output)))
    result = l1_job.make_handler(make_completer(transport=script, guard=Guard()))(other)
    assert result["asset_ref"] == added["ref"] and len(script.requests) == 1


@pytest.mark.parametrize("recovery", ["redelivery", "retry", "resume"])
def test_unpaid_checkpoint_recovery_is_not_a_refusal(trip, photo, monkeypatch, recovery):
    job = enqueue(trip, photo, "first")
    competitor = enqueue(trip, photo, "competing")
    output = for_photo(handoff.example("l1"), photo)
    script = Scripted(answer(json.dumps(output), usage=Usage(100, 50)))
    guard = budget.BudgetGuard(
        caps=budget.Caps(
            project_usd=Decimal("1"),
            development_usd=None,
            max_calls=None,
            max_tokens=None,
            stage_usd=None,
        )
    )
    handler = l1_job.make_handler(make_completer(transport=script, guard=guard))
    real_accept = analysis.accept

    def crash(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(analysis, "accept", crash)
    with registry.handed("l1", handler), pytest.raises(KeyboardInterrupt):
        runner.execute(str(job.pk))
    job.refresh_from_db()
    assert l1_job.ANSWER_KEY in job.result
    assert not PhotoAnalysis.objects.filter(trip=trip).exists()
    monkeypatch.setattr(analysis, "accept", real_accept)
    competing_script = Scripted(TransportError("refused"))
    competing_handler = l1_job.make_handler(
        make_completer(transport=competing_script, guard=Guard())
    )
    refusal(lambda: competing_handler(competitor))
    assert len(competing_script.requests) == 1
    assert not PhotoAnalysis.objects.filter(trip=trip, status="accepted").exists()
    with registry.handed("l1", handler):
        if recovery == "redelivery":
            reconcile.reconcile(now=job.lease_expires_at + timedelta(seconds=1))
        elif recovery == "retry":
            jobs.cancel(trip, job.pk)
            # Even a structurally valid but altered answer cannot authorize
            # recovery under this successful call's original response digest.
            checkpoint = job.result[l1_job.ANSWER_KEY]
            changed = dict(checkpoint["answer"], description="A different synthetic description.")
            Job.objects.filter(pk=job.pk).update(
                result={l1_job.ANSWER_KEY: dict(checkpoint, answer=changed)}
            )
            refusal(lambda: jobs.retry(trip, job.pk))
            Job.objects.filter(pk=job.pk).update(result=job.result)
            jobs.retry(trip, job.pk)
        else:
            jobs.pause(trip, job.pk, "Synthetic pause")
            jobs.resume(trip, job.pk)
        assert runner.execute(str(job.pk)) == Status.SUCCEEDED
    assert len(competing_script.requests) == 1
    assert len(script.requests) == 1
    assert ModelCall.objects.filter(job=job, status="succeeded").count() == 1
    assert budget.current().paid_attempts == 1
    assert PhotoAnalysis.objects.filter(trip=trip, status="accepted").count() == 1


def test_refusal_settled_after_revision_advance_does_not_need_failure_record(trip, photo):
    job = enqueue(trip, photo, "first")

    class MovesRevision(Scripted):
        def complete(self, request):
            move_on(trip)
            return super().complete(request)

    script = MovesRevision(TransportError("bad_request"))
    handler = l1_job.make_handler(make_completer(transport=script, guard=Guard()))
    refusal(lambda: handler(job))
    trip.refresh_from_db()
    assert trip.current_revision != job.revision
    assert not PhotoAnalysis.objects.filter(trip=trip).exists()
    assert ModelCall.objects.filter(job=job, status="failed", error_category="bad_request").exists()
    refusal(lambda: enqueue(trip, photo, "new-revision"))
    assert analysis.coverage(trip, l1.Versions.current()).outstanding == ()
    assert len(script.requests) == 1


def test_competitor_cannot_enter_between_settlement_and_repair(trip, photo):
    first = enqueue(trip, photo, "first")
    second = enqueue(trip, photo, "second")
    entered, release = Event(), Event()

    class BetweenAttempts:
        def __init__(self):
            self.entries = 0

        @contextmanager
        def place(self, *args, **kwargs):
            self.entries += 1
            if self.entries == 2:
                entered.set()
                assert release.wait(10)
            yield

    script = Scripted(answer(NOT_JSON), TransportError("refused"))
    handler = l1_job.make_handler(
        make_completer(transport=script, guard=Guard(), limiter=BetweenAttempts())
    )
    other_script = Scripted(answer(json.dumps(for_photo(handoff.example("l1"), photo))))
    other_guard = Guard()
    other = l1_job.make_handler(make_completer(transport=other_script, guard=other_guard))
    thread = in_background(lambda: handler(first))
    try:
        assert entered.wait(10)
        assert ModelCall.objects.get(job=first).error_category == "invalid_output"
        assert not ModelCall.objects.filter(status="prepared", job__trip=trip).exists()
        with pytest.raises(ApiError) as caught:
            other(second)
        assert caught.value.code == "attempt_underway"
        assert not other_script.requests and not other_guard.events
        assert not ModelCall.objects.filter(job=second).exists()
    finally:
        release.set()
        thread.join(10)
    assert not thread.is_alive()
    assert isinstance(thread.outcome, ApiError) and thread.outcome.code == "provider_refused"
    assert len(script.requests) == 2
    refusal(lambda: other(second))


def test_unresolved_ambiguous_photo_requires_budget_resolution(trip, photo):
    first = enqueue(trip, photo, "first")
    second = enqueue(trip, photo, "second")
    caps = budget.Caps(
        project_usd=Decimal("1"),
        development_usd=None,
        max_calls=None,
        max_tokens=None,
        stage_usd=None,
    )
    guard = budget.BudgetGuard(caps=caps)
    script = Scripted(TransportError("timeout"))
    handler = l1_job.make_handler(make_completer(transport=script, guard=guard))
    with pytest.raises(ApiError) as caught:
        handler(first)
    assert caught.value.code == "outcome_unknown"
    unknown = ModelCall.objects.get(job=first)
    assert unknown.status == "unknown" and unknown.reserved_at is not None
    assert budget.current().unknown_usd > 0
    other_script = Scripted(
        answer(json.dumps(for_photo(handoff.example("l1"), photo)), usage=Usage(100, 50))
    )
    other = l1_job.make_handler(make_completer(transport=other_script, guard=guard))
    with pytest.raises(ApiError) as caught:
        other(second)
    assert caught.value.code == "outcome_unknown"
    assert caught.value.details["model_call_id"] == str(unknown.pk)
    assert not caught.value.retryable
    assert not other_script.requests
    assert not ModelCall.objects.filter(job=second).exists()
    assert budget.current().paid_attempts == 1
    budget.resolve(unknown.pk, actual_usd=None, reason="Synthetic uncharged outcome", actor="test")
    assert budget.current().unknown_usd == 0
    assert other(second)["asset_ref"] == photo
    assert len(other_script.requests) == 1
    assert budget.current().paid_attempts == 2
