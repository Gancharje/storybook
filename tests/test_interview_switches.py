"""The newest deferred switch actually selects its backlog target (PR-14)."""

import pytest

from tests import l4 as mine
from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.test_interview_actions import dispatch_under_lock, propose
from tests.test_interview_actions import planned as planned
from tests.test_interview_kit import current, first_option, session_of, walk
from tests.test_interview_kit import models_in_settings as models_in_settings
from travelbook.interview import planning
from travelbook.interview.models import Dispatch, Interaction

pytestmark = [pytest.mark.django_db, runs_the_handler]


def test_newer_deferred_switch_executes_backlog_before_natural_next(planned):
    first = current(planned.trip)
    plan = planning.in_force(planned.trip)
    kitchen = plan.funnels.get(local_id="kitchen")
    street = plan.funnels.get(local_id="street")
    homeward = plan.funnels.get(local_id="homeward")
    assert plan.active_order == ["kitchen", "street"]
    assert plan.backlog_order == ["homeward"]

    old = propose(planned, mine.action("switch_funnel", target_ref="funnel:street"))
    dispatch_under_lock(planned, old)
    new = propose(
        planned,
        mine.action("switch_funnel", target_ref="funnel:homeward"),
        text="A different story.",
    )
    dispatch_under_lock(planned, new)
    older = Dispatch.objects.get(extraction=old)
    newer = Dispatch.objects.get(extraction=new)
    assert older.funnel_id == street.pk
    assert older.invalidated
    assert older.refusals == [
        {"index": 0, "type": "switch_funnel", "code": "superseded"},
    ]
    assert (newer.funnel_id, newer.position, newer.invalidated) == (homeward.pk, 0, False)
    assert not street.interactions.exists()
    assert not homeward.interactions.exists()
    assert current(planned.trip)["interaction_id"] == first["interaction_id"]

    seen = walk(planned, first_option)
    order = [
        Interaction.objects.get(pk=shown["interaction_id"]).funnel_id for shown in seen
    ]
    # The newer switch must take the backlog before the natural next root.
    # Silently discarding it would instead walk kitchen then street alone.
    assert order == [kitchen.pk] * 3 + [homeward.pk] + [street.pk] * 3
    older.refresh_from_db()
    newer.refresh_from_db()
    assert older.invalidated
    assert older.refusals == [
        {"index": 0, "type": "switch_funnel", "code": "superseded"},
    ]
    assert (newer.state, newer.position, newer.invalidated) == ("done", 0, False)
    assert newer.refusals == []
    session = session_of(planned)
    assert session.status == "finished"
    assert (session.funnels_started, session.steps_displayed) == (3, 7)
