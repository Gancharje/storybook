"""Deferred branch release and stop-generation regressions (PR-14)."""

import pytest
from django.db import transaction

from tests import l4 as mine
from tests.l1 import Gateway
from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.test_interview_actions import branch_action, memory_ref, propose
from tests.test_interview_actions import planned as planned
from tests.test_interview_actions import targeted as targeted
from tests.test_interview_kit import current, refused, session_of
from tests.test_l3_branch import branch_answer
from travelbook.interview import actions, services
from travelbook.interview.models import Dispatch, Invite
from travelbook.jobs.models import Job

pytestmark = [pytest.mark.django_db, runs_the_handler]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("ended", ("missing", "canceled", "failed"))
def test_terminal_job_releases_even_a_cached_branch_funnel(planned, targeted, ended):
    targeted(Gateway(branch_answer(planned)))
    extraction = propose(
        planned,
        branch_action(planned),
        fallbacks=[
            mine.action("close_topic", target_ref=memory_ref(planned)),
            mine.action("invite_story"),
        ],
    )
    refused(services.interaction, "branch_pending", 409, planned.trip)
    with transaction.atomic():
        services._locked(planned.trip, None)
        holder = Dispatch.objects.get(extraction=extraction)
        assert holder.job.status == "succeeded"
        funnel = actions.branch_funnel(holder, planned.trip)
        assert funnel is not None
        assert holder.state == "waiting"
        assert not funnel.interactions.exists()
        if ended == "missing":
            holder.job.delete()
        else:
            fields = {"status": ended, "retry_after": None, "retryable": False}
            if ended == "failed":
                fields.update(error="Terminal failure.", error_code="invalid_output")
            Job.objects.filter(pk=holder.job_id).update(**fields)

    holder.refresh_from_db()
    assert holder.funnel_id == funnel.pk
    if ended == "missing":
        assert holder.job_id is None
    else:
        assert holder.job.status == ended
        assert holder.job.retry_after is None
    session = session_of(planned)
    assert (session.branches_started, session.extra_steps_started) == (1, 4)
    assert actions.waiting_branch_steps(session) == 4
    later = propose(planned, mine.action("finish_interview"), text="A later story.")

    shown = current(planned.trip)
    assert shown["kind"] == "invite"
    holder.refresh_from_db()
    assert (holder.position, holder.kind, holder.invalidated) == (2, "invite_story", False)
    assert holder.refusals == [
        {"index": 0, "type": "create_funnel", "code": "branch_failed"},
        {"index": 1, "type": "close_topic", "code": "unknown_target"},
    ]
    assert Invite.objects.get(pk=shown["interaction_id"]).dispatch_id == holder.pk
    assert not Dispatch.objects.filter(extraction=later).exists()
    assert not funnel.interactions.exists()
    session = session_of(planned)
    assert (session.branches_started, session.extra_steps_started, session.steps_reserved) == (
        0,
        0,
        0,
    )
    assert actions.waiting_branch_steps(session) == 0

    assert current(planned.trip) is None
    holder.refresh_from_db()
    assert len(holder.refusals) == 2
    assert Invite.objects.filter(dispatch=holder).count() == 1
    assert session_of(planned).extra_steps_started == 0
    assert not funnel.interactions.exists()
