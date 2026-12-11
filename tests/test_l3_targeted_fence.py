"""The targeted worker owns its input and its particular lease (PR-14)."""

from dataclasses import replace
from datetime import timedelta

import pytest
from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from tests.l1 import Gateway
from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.l3 import MODEL, move_on
from tests.test_interview_actions import branch_action, propose
from tests.test_interview_actions import targeted as targeted
from tests.test_interview_kit import Book, refused, session_of
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_jobs_support import at_once
from tests.test_l3_branch import branch_answer, branch_payload, row_of
from tests.test_l3_branch import planned as planned
from travelbook.core.errors import ApiError
from travelbook.core.refs import Ref, Verdict, resolve
from travelbook.interview import l3, l3_targeted, planning, services
from travelbook.interview.models import Dispatch, Plan, Session
from travelbook.jobs import reconcile, runner, tasks
from travelbook.jobs import services as jobs
from travelbook.jobs.models import Job, Status
from travelbook.knowledge import grouping
from travelbook.trips import services as trips

pytestmark = [pytest.mark.django_db(transaction=True), runs_the_handler]


def handler(gateway):
    return l3_targeted.make_targeted_handler(gateway, model_id=MODEL)


def branches(book):
    return Plan.objects.filter(trip=book.trip, kind="branch")


@pytest.mark.parametrize(
    ("origin", "kind"),
    (
        ("foreign", "scope"),
        ("foreign", "hero"),
        ("future_revision", "scope"),
        ("future_revision", "hero"),
        ("future_revision", "parent"),
    ),
)
def test_targeted_references_are_resolved_independently(planned, monkeypatch, kind, origin):
    trip = planned.trip
    revision = trip.current_revision
    payload = branch_payload(planned)
    root = planning.in_force(trip)
    found = planning.snapshot(trip, grouping.versions_in_force())
    if origin == "foreign":
        other = Book(trips.create_trip(trip.owner, language="ru", consent=True)).begin()
        other.remember()
        reference = other.aliases["memory:m01"] if kind == "scope" else other.uploads[0]
        outcome = resolve(other.trip.id, Ref.parse(reference), revision=other.trip.current_revision)
        assert outcome.ok
        verdict = Verdict.DANGLING
    else:
        # Keep a real later-revision record while the expected revision remains
        # the earlier one. This models a corrupt boundary, not a normal upload.
        if kind in ("scope", "parent"):
            move_on(trip)
            planned.remember("Words from a later revision.")
            reference = planned.aliases["memory:m01"]
        else:
            (reference,) = planned.add_photos("blocks.png")
        type(trip).objects.filter(pk=trip.pk).update(current_revision=revision)
        trip.refresh_from_db()
        verdict = Verdict.STALE
    assert resolve(trip.id, Ref.parse(reference), revision=revision).verdict == verdict
    if kind == "scope":
        payload["scope"] = {"kind": "memory", "ref": reference}
    elif kind == "parent":
        payload["parent_memory_ref"] = reference
    else:
        payload["selected_heroes"] = [reference]

    # Deliberately admit the offending reference into the supplied snapshot,
    # including the typed input of the branch. Membership is insufficient.
    scope = l3.Scope.of(payload["scope"]["kind"], payload["scope"]["ref"])
    source = replace(
        found.source,
        scope=scope,
        selected_heroes=tuple(payload["selected_heroes"]),
        budget=replace(
            found.source.budget, spent_steps=payload["spent_steps"], trip_context=False
        ),
    )
    if kind == "hero":
        found = replace(found, source=source, assets=found.assets | {reference})
        assert reference in found.assets and reference in found.shown.heroes
    else:
        found = replace(found, source=source, memories=found.memories | {reference})
        assert reference in found.memories
    assert found.context["scope"] == payload["scope"]
    assert found.context["selected_heroes"] == payload["selected_heroes"]
    monkeypatch.setattr(planning, "snapshot", lambda *args, **kwargs: found)
    monkeypatch.setattr(planning, "in_force", lambda *args, **kwargs: root)
    job = row_of(planned, payload)
    gateway = Gateway(branch_answer(planned, scope="topic:food"))
    with pytest.raises(ApiError) as caught:
        handler(gateway)(job)
    assert (caught.value.code, caught.value.status) == ("branch_input", 422)
    assert gateway.calls == 0
    job.refresh_from_db()
    assert job.result == {}
    assert not branches(planned).filter(status="accepted").exists()


def held_job(book):
    row = row_of(book, branch_payload(book))
    row.started_at = timezone.now()
    row.save(update_fields=["started_at"])
    return row


def reclaim(job, monkeypatch):
    # Expire the original claim; the real reconciler and claim CAS hand it
    # over. Reuse the token deliberately to distinguish claim from worker.
    moment = job.lease_expires_at + timedelta(seconds=1)
    monkeypatch.setattr(tasks, "deliver", lambda *args, **kwargs: None)
    assert reconcile.reconcile(now=moment)["requeued"] == 1
    successor = runner.claim(job.pk, job.lease_owner, now=moment)
    assert successor is not None
    assert successor.started_at != job.started_at
    assert successor.attempts == job.attempts + 1
    return successor


def test_reclaimed_lease_cannot_checkpoint(planned, monkeypatch):
    old = held_job(planned)
    successor = reclaim(old, monkeypatch)
    with pytest.raises(ApiError) as caught:
        jobs.checkpoint(old, {"obsolete": True})
    assert caught.value.status == 409
    successor.refresh_from_db()
    assert successor.result == {}


def test_expired_lease_cannot_checkpoint(planned):
    old = held_job(planned)
    Job.objects.filter(pk=old.pk).update(lease_expires_at=timezone.now() - timedelta(seconds=1))
    with pytest.raises(ApiError) as caught:
        jobs.checkpoint(old, {"obsolete": True})
    assert caught.value.status == 409
    old.refresh_from_db()
    assert old.result == {}


def test_reclaimed_lease_cannot_apply_and_successor_replays(planned, monkeypatch):
    old = held_job(planned)
    gateway = Gateway(branch_answer(planned))
    checkpoint = jobs.checkpoint
    successors = []

    def handover(job, data):
        checkpoint(job, data)
        successors.append(reclaim(job, monkeypatch))

    with monkeypatch.context() as patch:
        patch.setattr(jobs, "checkpoint", handover)
        with pytest.raises(ApiError) as caught:
            handler(gateway)(old)
    assert caught.value.status == 409
    assert gateway.calls == 1
    assert not branches(planned).exists()
    (successor,) = successors
    successor.refresh_from_db()
    assert successor.result["branch"]["answer"] == branch_answer(planned)

    # Even replay of the retained answer is fenced to the new acquisition.
    old.result = dict(successor.result)
    with pytest.raises(ApiError) as caught:
        handler(Gateway())(old)
    assert caught.value.status == 409
    assert not branches(planned).exists()
    again = Gateway()
    result = handler(again)(successor)
    assert again.calls == 0
    assert branches(planned).get().pk == Plan.objects.get(pk=result["plan_id"]).pk


def test_reclaimed_lease_cannot_persist_failure(planned, monkeypatch):
    old = held_job(planned)
    successors = []

    def fail_after_handover(prompt, **kwargs):
        successors.append(reclaim(old, monkeypatch))
        raise ApiError("invalid_contract", "Late refusal.", 422)

    with pytest.raises(ApiError) as caught:
        handler(fail_after_handover)(old)
    assert caught.value.code == "invalid_contract"
    assert not branches(planned).exists()
    (successor,) = successors
    successor.refresh_from_db()
    assert (successor.status, successor.result) == (Status.RUNNING, {})
    assert (successor.error, successor.error_code, successor.reason) == ("", "", "")
    assert (successor.retryable, successor.retry_after, successor.finished_at) == (
        False,
        None,
        None,
    )


def test_stop_after_checkpoint_prevents_apply(planned, targeted, monkeypatch):
    targeted(Gateway(branch_answer(planned)))
    checkpoint = jobs.checkpoint
    recorded = []

    def stop_after_checkpoint(job, data):
        checkpoint(job, data)
        recorded.append(job.pk)
        services.stop(planned.trip)

    monkeypatch.setattr(jobs, "checkpoint", stop_after_checkpoint)
    extraction = propose(planned, branch_action(planned))
    refused(services.interaction, "branch_pending", 409, planned.trip)
    holder = Dispatch.objects.get(extraction=extraction)
    assert recorded == [holder.job_id]
    assert holder.invalidated
    assert holder.job.status == Status.CANCELED
    assert not branches(planned).exists()
    assert session_of(planned).extra_steps_started == 0


def test_payment_unlocked_and_application_holds_trip_then_job(planned, monkeypatch):
    job = held_job(planned)
    original_apply = planning.apply_branch
    seen = []
    order = []

    def lock_rows():
        with transaction.atomic():
            type(planned.trip).objects.select_for_update(nowait=True).get(pk=planned.trip.pk)
            Session.objects.select_for_update(nowait=True).get(trip=planned.trip)
            Job.objects.select_for_update(nowait=True).get(pk=job.pk)
        return "unlocked"

    def record_sql(execute, sql, params, many, context):
        if "FOR UPDATE" in sql.upper():
            order.append(sql)
        return execute(sql, params, many, context)

    def pay(prompt, **kwargs):
        assert not connection.in_atomic_block
        assert at_once(lock_rows) == ["unlocked"]
        return Gateway(branch_answer(planned))(prompt, **kwargs)

    def apply(*args, **kwargs):
        assert connection.in_atomic_block

        def lock_job():
            with transaction.atomic():
                Job.objects.select_for_update(nowait=True).get(pk=job.pk)

        (outcome,) = at_once(lock_job)
        assert isinstance(outcome, DatabaseError)
        seen.append(True)
        return original_apply(*args, **kwargs)

    monkeypatch.setattr(planning, "apply_branch", apply)
    with connection.execute_wrapper(record_sql):
        handler(pay)(job)
    assert seen == [True]
    trip_locks = [i for i, sql in enumerate(order) if '"trips_trip"' in sql]
    job_locks = [
        i
        for i, sql in enumerate(order)
        if '"jobs_job"' in sql and 'FOR UPDATE OF "trips_trip"' not in sql
    ]
    assert trip_locks and job_locks
    assert min(trip_locks) < min(job_locks)
