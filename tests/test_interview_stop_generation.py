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
from tests.test_interview_kit import current, new_key, refused, say, session_of
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_l3_branch import branch_answer
from travelbook.interview import actions, services
from travelbook.interview.models import Answer, Dispatch, Extraction, Interaction, Invite, Session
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

    assert current(planned.trip) == shown
    say(planned, shown, text="Answer to the invitation.")
    assert current(planned.trip) is None
    holder.refresh_from_db()
    assert len(holder.refusals) == 2
    assert Invite.objects.filter(dispatch=holder).count() == 1
    assert session_of(planned).extra_steps_started == 0
    assert not funnel.interactions.exists()


# --- Stop generations ------------------------------------------------------------


def extract_finish(book, payload):
    """Run L4 for precisely the boundary being tested, with a fallback too."""
    response = mine.response(
        act=mine.action("finish_interview"), fallbacks=[mine.action("invite_story")]
    )
    result = mine.run(book.trip, payload, Gateway(response))
    (entry,) = result["extractions"]
    return Extraction.objects.get(pk=entry["extraction_id"])


def story_boundary(book, *receipts):
    refs = {f"answer:{receipt['answer_id']}" for receipt in receipts}
    payload = mine.payload_of(book)
    payload["answers"] = [entry for entry in payload["answers"] if entry["ref"] in refs]
    assert {entry["ref"] for entry in payload["answers"]} == refs
    return payload


@pytest.mark.parametrize("mixed", (False, True), ids=("delayed-during-stop", "mixed"))
def test_previous_generation_extraction_is_refused_whole(planned, mixed):
    old = services.story(planned.trip, text="Before stop.", idempotency_key=new_key())
    payload = story_boundary(planned, old)
    services.stop(planned.trip)
    if mixed:
        services.resume(planned.trip)
        fresh = services.story(planned.trip, text="After resume.", idempotency_key=new_key())
        payload = story_boundary(planned, old, fresh)
    extraction = extract_finish(planned, payload)
    assert extraction.status == "applied"
    assert set(extraction.answer_refs) == {entry["ref"] for entry in payload["answers"]}
    assert not Dispatch.objects.filter(extraction=extraction).exists()
    if not mixed:
        assert session_of(planned).status == "stopped"
        assert current(planned.trip) is None
        services.resume(planned.trip)

    shown = current(planned.trip)
    assert shown is not None
    assert Interaction.objects.get(pk=shown["interaction_id"]).funnel.local_id == "kitchen"
    dispatch = Dispatch.objects.get(extraction=extraction)
    assert dispatch.position is None
    assert dispatch.refusals == [
        {"index": 0, "type": "finish_interview", "code": "after_stop"},
        {"index": 1, "type": "invite_story", "code": "after_stop"},
    ]
    extraction.refresh_from_db()
    assert extraction.status == "applied"
    assert set(extraction.answer_refs) == {entry["ref"] for entry in payload["answers"]}
    assert Answer.objects.filter(pk=old["answer_id"]).exists()
    assert not Invite.objects.filter(trip=planned.trip).exists()

    # A later extraction covering only newly given words remains eligible.
    receipt = services.story(planned.trip, text="A fresh boundary.", idempotency_key=new_key())
    eligible = extract_finish(planned, story_boundary(planned, receipt))
    assert current(planned.trip) is None
    assert Dispatch.objects.get(extraction=eligible).position == 0


def test_fresh_extraction_after_resume_uses_current_generation(planned):
    services.stop(planned.trip)
    services.resume(planned.trip)
    receipt = services.story(planned.trip, text="Fresh words.", idempotency_key=new_key())
    extraction = extract_finish(planned, story_boundary(planned, receipt))
    assert current(planned.trip) is None
    dispatch = Dispatch.objects.get(extraction=extraction)
    assert (dispatch.position, dispatch.refusals) == (0, [])
    answer = Answer.objects.get(pk=receipt["answer_id"])
    assert answer.stop_generation == session_of(planned).stop_generation == 1
    assert not answer.given_while_stopped
    services.stop(planned.trip)
    assert session_of(planned).stop_generation == 1  # finished is not stopped


def test_stop_generation_stamps_every_answer_creation_path(planned):
    old = services.story(planned.trip, text="Before stop.", idempotency_key=new_key())
    shown = current(planned.trip)
    assert session_of(planned).stop_generation == 0
    services.stop(planned.trip)
    services.stop(planned.trip)
    assert session_of(planned).stop_generation == 1
    during = services.story(planned.trip, text="While stopped.", idempotency_key=new_key())
    services.resume(planned.trip)
    assert session_of(planned).stop_generation == 1
    after = services.story(planned.trip, text="After resume.", idempotency_key=new_key())
    receipt = say(planned, shown, option_ids=["k1_taste"])
    for kept, generation, stopped in (
        (old, 0, False),
        (during, 1, True),
        (after, 1, False),
        (receipt, 1, False),
    ):
        answer = Answer.objects.get(pk=kept["answer_id"])
        assert (answer.stop_generation, answer.given_while_stopped) == (generation, stopped)
    services.stop(planned.trip)
    assert session_of(planned).stop_generation == 2
    services.resume(planned.trip)
    assert session_of(planned).stop_generation == 2


def test_first_stop_creates_generation_one(trip):
    assert not Session.objects.filter(trip=trip).exists()
    services.stop(trip)
    services.stop(trip)
    assert Session.objects.get(trip=trip).stop_generation == 1


@pytest.mark.django_db(transaction=True)
def test_deferred_fallback_rechecks_stop_generation(planned, targeted, monkeypatch):
    targeted(Gateway(branch_answer(planned)))
    extraction = propose(
        planned, branch_action(planned), fallbacks=[mine.action("finish_interview")]
    )
    refused(services.interaction, "branch_pending", 409, planned.trip)
    holder = Dispatch.objects.get(extraction=extraction)
    # Force a waiting row to survive the stop so the independent execution
    # fence, rather than normal stop invalidation, must refuse its fallback.
    with monkeypatch.context() as patch:
        patch.setattr(actions, "invalidate_for_stop", lambda session: None)
        services.stop(planned.trip)
    services.resume(planned.trip)
    holder.job.delete()

    shown = current(planned.trip)
    assert shown is not None
    holder.refresh_from_db()
    assert holder.position is None
    assert holder.invalidated
    assert holder.refusals == [
        {"index": 0, "type": "create_funnel", "code": "branch_failed"},
        {"index": 1, "type": "finish_interview", "code": "after_stop"},
    ]
    assert session_of(planned).status == "open"
    assert session_of(planned).extra_steps_started == 0


def test_photo_and_text_answers_keep_their_generation_after_replay(planned):
    services.stop(planned.trip)
    services.resume(planned.trip)
    assert session_of(planned).stop_generation == 1

    first = current(planned.trip)
    say(planned, first, option_ids=["k1_taste"])
    photo = current(planned.trip)
    assert photo["photos"]
    asset = photo["photos"][0]["ref"]
    photo_key = new_key()
    photo_receipt = say(planned, photo, key=photo_key, asset_id=asset)
    photo_answer = Answer.objects.get(pk=photo_receipt["answer_id"])
    assert photo_answer.interaction_id == Interaction.objects.get(pk=photo["interaction_id"]).pk
    assert photo_answer.hero_ref == asset
    assert (photo_answer.stop_generation, photo_answer.given_while_stopped) == (1, False)

    cue = current(planned.trip)
    assert cue["free_text"] and not cue["options"] and not cue["photos"]
    words = "The evening light on the water."
    text_key = new_key()
    text_receipt = say(planned, cue, key=text_key, text=words)
    text_answer = Answer.objects.get(pk=text_receipt["answer_id"])
    assert str(text_answer.interaction_id) == cue["interaction_id"]
    assert text_answer.text == words
    assert (text_answer.stop_generation, text_answer.given_while_stopped) == (1, False)

    services.stop(planned.trip)
    services.resume(planned.trip)
    assert session_of(planned).stop_generation == 2
    count = Answer.objects.filter(trip=planned.trip).count()
    for shown, key, choice, original in (
        (photo, photo_key, {"asset_id": asset}, photo_answer),
        (cue, text_key, {"text": words}, text_answer),
    ):
        replay = say(planned, shown, key=key, **choice)
        assert replay["replayed"] is True
        assert replay["answer_id"] == str(original.pk)
        original.refresh_from_db()
        assert (original.stop_generation, original.given_while_stopped) == (1, False)
    assert Answer.objects.filter(trip=planned.trip).count() == count


@pytest.mark.parametrize("kind", ("invite_story", "clarify_memory"))
def test_invitation_story_keeps_its_generation_after_replay(planned, kind):
    services.stop(planned.trip)
    services.resume(planned.trip)
    assert session_of(planned).stop_generation == 1
    # Extract only the fresh boundary, not the memory fixture's older words.
    source = services.story(planned.trip, text="A fresh story.", idempotency_key=new_key())
    response = mine.response(
        act=mine.action(kind, target_ref=memory_ref(planned), question="Who was there?")
    )
    result = mine.run(planned.trip, story_boundary(planned, source), Gateway(response))
    (entry,) = result["extractions"]

    shown = current(planned.trip)
    assert shown["kind"] == ("clarify" if kind == "clarify_memory" else "invite")
    invite = Invite.objects.get(pk=shown["interaction_id"])
    assert str(invite.dispatch.extraction_id) == entry["extraction_id"]
    assert invite.answer_id is None
    words = "We were there together."
    key = new_key()
    receipt = say(planned, shown, text=words, key=key)
    answer = Answer.objects.get(pk=receipt["answer_id"])
    invite.refresh_from_db()
    assert invite.answer_id == answer.pk
    assert answer.kind == Answer.Kind.STORY
    assert answer.interaction_id is None
    assert answer.text == words
    assert (answer.stop_generation, answer.given_while_stopped) == (1, False)

    services.stop(planned.trip)
    services.resume(planned.trip)
    assert session_of(planned).stop_generation == 2
    count = Answer.objects.filter(trip=planned.trip).count()
    replay = say(planned, shown, text=words, key=key)
    assert replay["replayed"] is True
    assert replay["answer_id"] == receipt["answer_id"]
    answer.refresh_from_db()
    invite.refresh_from_db()
    assert (answer.stop_generation, answer.given_while_stopped) == (1, False)
    assert invite.answer_id == answer.pk
    assert Answer.objects.filter(trip=planned.trip).count() == count
