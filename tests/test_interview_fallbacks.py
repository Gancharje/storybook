"""Ordered deferred fallbacks and reservation conservation (PR-14)."""

import pytest
from django.db import transaction

from tests import l4 as mine
from tests.l1 import Gateway
from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.test_interview_actions import (
    DEAD_CALL,
    branch_action,
    cap_revision,
    dispatch_under_lock,
    memory_ref,
    propose,
    topic_ref,
)
from tests.test_interview_actions import planned as planned
from tests.test_interview_actions import targeted as targeted
from tests.test_interview_kit import current, first_option, refused, say, session_of
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_l3_branch import branch_answer
from travelbook.core.errors import ApiError
from travelbook.interview import actions, services
from travelbook.interview.models import Dispatch, Interaction, Invite
from travelbook.trips import services as trips

pytestmark = [pytest.mark.django_db, runs_the_handler]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", ("invite_story", "clarify_memory", "create_funnel"))
def test_refused_switch_executes_waiting_fallback_in_same_fetch(
    planned, targeted, monkeypatch, kind
):
    first = current(planned.trip)
    question = "Who was with you?"
    if kind == "create_funnel":
        targeted(Gateway(branch_answer(planned)))
        fallback = branch_action(planned)
    else:
        fallback = mine.action(kind, target_ref=memory_ref(planned), question=question)
    extraction = propose(
        planned,
        mine.action("switch_funnel", target_ref="funnel:street"),
        fallbacks=[mine.action("close_topic", target_ref=memory_ref(planned)), fallback],
    )
    holder = dispatch_under_lock(planned, extraction)
    root = holder.funnel
    closure = propose(
        planned,
        mine.action("close_topic", target_ref=topic_ref(planned, "street")),
        text="A different story.",
    )
    dispatch_under_lock(planned, closure)

    say(planned, first, **first_option(first))
    shown = current(planned.trip)
    say(planned, shown, **first_option(shown))
    shown = current(planned.trip)
    # Leave the boundary for interaction, rather than the answer receipt.
    with monkeypatch.context() as patch:
        patch.setattr(services, "_next_prompt", lambda *args, **kwargs: None)
        say(planned, shown, **first_option(shown))
    assert session_of(planned).funnel_id is None
    assert not Interaction.objects.filter(trip=planned.trip, pending=True).exists()
    holder.refresh_from_db()
    assert (holder.position, holder.invalidated) == (0, False)

    oldest = actions._oldest_undispatched
    scans = []

    def scan(session):
        scans.append(session.pk)
        return oldest(session)

    with monkeypatch.context() as patch:
        patch.setattr(actions, "_oldest_undispatched", scan)
        if kind == "create_funnel":
            refused(services.interaction, "branch_pending", 409, planned.trip)
        else:
            shown = current(planned.trip)
            assert shown is not None
            assert shown["kind"] == ("clarify" if kind == "clarify_memory" else "invite")
            assert shown["question"] == question
            assert Invite.objects.get(pk=shown["interaction_id"]).dispatch_id == holder.pk

    assert scans == [session_of(planned).pk]
    holder.refresh_from_db()
    assert (holder.position, holder.kind, holder.invalidated) == (2, kind, False)
    assert holder.refusals == [
        {"index": 0, "type": "switch_funnel", "code": "unknown_target"},
        {"index": 1, "type": "close_topic", "code": "unknown_target"},
    ]
    assert not root.interactions.exists()
    session = session_of(planned)
    if kind == "create_funnel":
        assert (holder.state, holder.job.status) == ("waiting", "succeeded")
        assert (session.branches_started, session.extra_steps_started) == (1, 4)
        assert actions.waiting_branch_steps(session) == 4
        shown = current(planned.trip)
        holder.refresh_from_db()
        assert Interaction.objects.get(pk=shown["interaction_id"]).funnel_id == holder.funnel_id
        assert holder.state == "done"
    else:
        extra = int(kind == "clarify_memory")
        assert holder.state == "done"
        assert (session.steps_displayed, session.steps_reserved) == (4, 0)
        assert (session.clarifications_started, session.extra_steps_started) == (extra, extra)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", ("skip_stage", "continue_funnel"))
def test_terminal_branch_fallback_respects_actual_pending_prompt(planned, targeted, kind):
    targeted(Gateway(DEAD_CALL))
    first = current(planned.trip)
    say(planned, first, option_ids=["k1_taste"])
    photo = current(planned.trip)
    assert photo["photos"]
    extraction = propose(
        planned,
        branch_action(planned),
        fallbacks=[
            mine.action("close_topic", target_ref=memory_ref(planned)),
            mine.action(kind, target_ref="funnel:kitchen"),
        ],
    )
    holder = dispatch_under_lock(planned, extraction)
    holder.refresh_from_db()
    assert holder.job.status == "failed"
    later = propose(planned, mine.action("finish_interview"), text="A later story.")

    shown = current(planned.trip)
    holder.refresh_from_db()
    assert (holder.position, holder.kind, holder.invalidated) == (2, kind, False)
    assert holder.refusals == [
        {"index": 0, "type": "create_funnel", "code": "branch_failed"},
        {"index": 1, "type": "close_topic", "code": "unknown_target"},
    ]
    assert not Dispatch.objects.filter(extraction=later).exists()
    session = session_of(planned)
    assert (session.branches_started, session.extra_steps_started) == (0, 0)
    old = Interaction.objects.get(pk=photo["interaction_id"])
    prompt = Interaction.objects.get(pk=shown["interaction_id"])
    if kind == "skip_stage":
        assert not old.pending
        assert prompt.pk != old.pk
        assert (prompt.funnel.local_id, prompt.stage.stage) == ("kitchen", 4)
        assert (session.steps_displayed, session.steps_reserved) == (3, 0)
    else:
        assert old.pending
        assert prompt.pk == old.pk
        assert (session.steps_displayed, session.steps_reserved) == (2, 1)


@pytest.mark.django_db(transaction=True)
def test_repeated_fallback_release_preserves_other_global_reservation(planned, targeted):
    cap_revision(planned, max_system_steps=10, max_extra_branches=4, max_extra_steps=20)
    pause = ApiError("budget_exhausted", "The budget has no room.", 429)
    targeted(Gateway(DEAD_CALL, pause))
    first = propose(
        planned,
        branch_action(planned, goal="First goal"),
        fallbacks=[mine.action("invite_story")],
    )
    dead = dispatch_under_lock(planned, first)
    second = propose(planned, branch_action(planned, goal="Second goal"), text="Second story.")
    other = dispatch_under_lock(planned, second)
    dead.refresh_from_db()
    other.refresh_from_db()
    assert (dead.job.status, other.job.status) == ("failed", "paused")
    assert actions.waiting_branch_steps(session_of(planned)) == 8

    shown = current(planned.trip)
    assert shown["kind"] == "invite"
    assert Invite.objects.get(pk=shown["interaction_id"]).dispatch_id == dead.pk
    assert current(planned.trip) == shown
    say(planned, shown, text="Answer to the invitation.")
    for _ in range(2):
        refused(services.interaction, "branch_pending", 409, planned.trip)
        # Reprocess a stale instance of the first reservation explicitly.
        with transaction.atomic():
            _, session = services._locked(planned.trip, None)
            assert not actions._release_branch(dead, session, "branch_failed")
        session = session_of(planned)
        assert (session.branches_started, session.extra_steps_started) == (1, 4)
        assert (session.steps_displayed, session.steps_reserved) == (1, 0)
        assert actions.waiting_branch_steps(session) == 4
        limits = trips.limits_of(planned.trip)
        assert services.admits(limits, session, steps=5)
        assert not services.admits(limits, session, steps=6)
        other.refresh_from_db()
        assert (other.state, other.invalidated, other.extra) == ("waiting", False, 4)
        assert other.job.status == "paused"

    dead.refresh_from_db()
    assert (dead.position, dead.kind, dead.state) == (1, "invite_story", "done")
    assert dead.refusals == [{"index": 0, "type": "create_funnel", "code": "branch_failed"}]
    assert Invite.objects.filter(dispatch=dead).count() == 1
