"""The records of the interview and the database behind them: a session is one
for a trip and says where it stands; what was shown does not change; an answer
is written once -- the model refuses, the query set refuses, and the database
refuses again; what the database refuses to hold at all; who answers for a
reference to an answer; and that a trip takes its interview with it.

The rows are made by hand here, to test the records and the database alone: a
story, and one prompt of a funnel of the trip context with the plan rows it
needs. What the services make of them is tested in the files after this one.
"""

import uuid
from datetime import timedelta

import pytest
from django.db import DataError, IntegrityError, connection, transaction
from django.utils import timezone

from tests.l1 import delete_trip
from travelbook.core import refs
from travelbook.core.refs import Ref, Verdict, resolve
from travelbook.interview import l3, rules
from travelbook.interview.models import (
    Answer,
    Funnel,
    Interaction,
    Plan,
    QuestionVariant,
    Session,
    Stage,
)
from travelbook.trips import services as trips

pytestmark = pytest.mark.django_db

HASH = "a" * 64
WORDS = "Сидели у воды, пока не погас свет."


def key() -> str:
    return uuid.uuid4().hex


def refused_by_database(call, *args, **kwargs) -> None:
    """``call(*args, **kwargs)`` is refused by PostgreSQL: each attempt in its
    own savepoint, so that the transaction of the test goes on."""
    with pytest.raises((IntegrityError, DataError)), transaction.atomic():
        call(*args, **kwargs)


def session_of(trip) -> Session:
    return Session.objects.create(trip=trip)


def story(trip, session=None, **changes) -> Answer:
    """A story as the service stores it: words, no question, a key of its own."""
    session = session if session is not None else session_of(trip)
    fields = {
        "trip": trip,
        "revision": trips.revision_in_force(trip),
        "session": session,
        "kind": "story",
        "status": "answered",
        "option_ids": [],
        "text": WORDS,
        "idempotency_key": key(),
        "request_hash": HASH,
    } | changes
    return Answer.objects.create(**fields)


def prompt(session, **changes) -> Interaction:
    """A prompt that waits for its answer, made by hand: one funnel of the
    trip context with one stage, and what it showed."""
    trip, revision = session.trip, trips.revision_in_force(session.trip)
    plan = Plan.objects.create(
        trip=trip,
        revision=revision,
        status="accepted",
        input_hash=uuid.uuid4().hex + HASH[:32],
        model_call_ids=[str(uuid.uuid4())],
        model_id="fixture:l3",
        prompt_version=HASH,
        config_version=HASH,
        active_order=[],
        backlog_order=[],
    )
    funnel = Funnel.objects.create(
        trip=trip,
        revision=revision,
        plan=plan,
        local_id=f"context-{key()[:8]}",
        scope_kind="trip",
        scope_ref="funnel:trip_context",
        title="О поездке",
        information_goal="Контекст поездки",
        position=0,
    )
    stage = Stage.objects.create(trip=trip, revision=revision, funnel=funnel, stage=1, question="q")
    variant = QuestionVariant.objects.create(
        trip=trip,
        revision=revision,
        funnel=funnel,
        stage=stage,
        position=0,
        local_id="c1",
        guard_option_ids=[],
        kind="cue",
        question="Что помнишь о поездке?",
        options=[],
        photo_ids=[],
        photo_context_only=False,
        next_stage=None,
    )
    shown = {
        "interaction_id": str(uuid.uuid4()),
        "question_version": 7,
        "stage": 1,
        "question": "Что помнишь о поездке?",
        "options": [],
        "photos": [],
    }
    fields = {
        "trip": trip,
        "revision": revision,
        "session": session,
        "funnel": funnel,
        "stage": stage,
        "variant": variant,
        "question_version": 7,
        "digest": HASH,
        "shown": shown,
    } | changes
    return Interaction.objects.create(**fields)


def reply(interaction: Interaction, **changes) -> Answer:
    """An answer to a prompt, as the service stores it."""
    fields = {
        "trip": interaction.trip,
        "revision": interaction.revision,
        "session": interaction.session,
        "interaction": interaction,
        "kind": "question",
        "status": "answered",
        "option_ids": [],
        "text": "",
        "idempotency_key": key(),
        "request_hash": HASH,
    } | changes
    return Answer.objects.create(**fields)


# --- Rules ------------------------------------------------------------------


def test_the_stages_are_the_four_of_the_contract_of_l3():
    assert (rules.STAGES, l3.STAGES, l3.STEPS_PER_FUNNEL) == (4, 4, 4)
    assert set(rules.SKIPS) == set(rules.STATUS_OF_SKIP)
    assert set(rules.STATUS_OF_SKIP.values()) == {
        "skipped",
        "unknown",
        "declined",
        "not_tried",
        "not_applicable",
    }


# --- The session ------------------------------------------------------------


def test_a_trip_has_one_session_that_says_where_it_stands(trip):
    assert not Session.objects.filter(trip=trip).exists()
    held = session_of(trip)
    assert (held.status, held.plan_id, held.position) == ("open", None, 0)
    # Every counter of the budget starts at nothing.
    assert [
        held.steps_reserved,
        held.steps_displayed,
        held.funnels_started,
        held.branches_started,
        held.branch_depth,
        held.extra_steps_started,
        held.clarifications_started,
    ] == [0] * 7
    refused_by_database(session_of, trip)
    refused_by_database(lambda: Session.objects.filter(pk=held.pk).update(status="paused"))
    refused_by_database(lambda: Session.objects.filter(pk=held.pk).update(stage=5))


# --- What was shown does not change -----------------------------------------


def test_the_row_of_a_prompt_takes_the_changes_of_waiting_only(trip):
    row = prompt(session_of(trip))
    row.pending = False
    row.save(update_fields=["pending"])
    # A prompt that stopped waiting without an answer was never answered.
    kept = Interaction.objects.get(pk=row.pk)
    assert (kept.pending, kept.answered_at) == (False, None)

    kept.pending = True
    with pytest.raises(RuntimeError, match="does not change"):
        kept.save()
    with pytest.raises(RuntimeError, match="does not change"):
        kept.save(update_fields=["shown"])
    with pytest.raises(RuntimeError, match="does not change"):
        kept.save(update_fields=["answered_at"])
    with pytest.raises(RuntimeError, match="not removed"):
        kept.delete()


def test_a_prompt_is_answered_as_it_stops_waiting_and_once(trip):
    row = prompt(session_of(trip))
    when = timezone.now()
    # Not while it waits, and not without the moment.
    row.answered_at = when
    with pytest.raises(RuntimeError, match="only once"):
        row.save(update_fields=["pending", "answered_at"])
    row.pending = False
    row.answered_at = None
    with pytest.raises(RuntimeError, match="only once"):
        row.save(update_fields=["pending", "answered_at"])

    row.answered_at = when
    row.save(update_fields=["pending", "answered_at"])
    kept = Interaction.objects.get(pk=row.pk)
    assert (kept.pending, kept.answered_at) == (False, when)

    # And once only: the model lets the attempt through, the database does not.
    kept.answered_at = when + timedelta(minutes=1)
    refused_by_database(kept.save, update_fields=["pending", "answered_at"])
    assert Interaction.objects.get(pk=row.pk).answered_at == when


def test_the_database_refuses_a_change_to_what_was_shown(trip):
    row = prompt(session_of(trip))
    with connection.cursor() as cursor:
        refused_by_database(
            lambda: cursor.execute(
                "UPDATE interview_interaction SET shown = '{}'::jsonb WHERE id = %s", [row.id]
            )
        )
        refused_by_database(
            lambda: cursor.execute(
                "UPDATE interview_interaction SET question_version = 8 WHERE id = %s", [row.id]
            )
        )
        refused_by_database(
            lambda: cursor.execute("DELETE FROM interview_interaction WHERE id = %s", [row.id])
        )
        # When it was answered is not written while the prompt waits, ...
        refused_by_database(
            lambda: cursor.execute(
                "UPDATE interview_interaction SET answered_at = now() WHERE id = %s", [row.id]
            )
        )
        # ... only as it stops waiting, which is what may be written, ...
        with transaction.atomic():
            cursor.execute(
                "UPDATE interview_interaction SET pending = false, answered_at = now() "
                "WHERE id = %s",
                [row.id],
            )
        # ... and never a second time.
        refused_by_database(
            lambda: cursor.execute(
                "UPDATE interview_interaction SET answered_at = now() + interval '1 hour' "
                "WHERE id = %s",
                [row.id],
            )
        )
    kept = Interaction.objects.get(pk=row.pk)
    assert (kept.pending, kept.question_version, kept.shown) == (False, 7, row.shown)
    assert kept.answered_at is not None
    # A prompt that waits is not answered, from its first row.
    refused_by_database(prompt, row.session, answered_at=timezone.now())


def test_one_prompt_waits_at_a_time_and_one_answer_leads_to_one_prompt(trip):
    held = session_of(trip)
    first = prompt(held)
    refused_by_database(prompt, held)
    first.pending = False
    first.save(update_fields=["pending"])
    second = prompt(held)
    assert second.pending

    # Each answer displays at most one prompt after it.
    after = reply(second, status="answered", text="Помню.")
    second.pending = False
    second.save(update_fields=["pending"])
    third = prompt(held, after=after)
    assert third.after == after
    third.pending = False
    third.save(update_fields=["pending"])
    refused_by_database(prompt, held, after=after)


def test_a_prompt_holds_a_version_and_the_digest_of_what_was_shown(trip):
    held = session_of(trip)
    for changes in ({"question_version": 0}, {"digest": "not-a-digest"}, {"shown": []}):
        refused_by_database(prompt, held, **changes)


# --- An answer is written once ----------------------------------------------


def test_an_answer_is_written_once_by_the_model(trip):
    kept = story(trip)
    kept.text = "Изменён."
    with pytest.raises(RuntimeError, match="written once"):
        kept.save()
    with pytest.raises(RuntimeError, match="not removed"):
        kept.delete()
    with pytest.raises(RuntimeError, match="written once"):
        Answer.objects.update(text="Изменён.")
    with pytest.raises(RuntimeError, match="written once"):
        Answer.objects.bulk_update([kept], ["text"])


def test_an_answer_is_written_once_by_the_database(trip):
    kept = story(trip)
    with connection.cursor() as cursor:
        refused_by_database(
            lambda: cursor.execute(
                "UPDATE interview_answer SET text = 'x' WHERE id = %s", [kept.id]
            )
        )
        refused_by_database(
            lambda: cursor.execute("DELETE FROM interview_answer WHERE id = %s", [kept.id])
        )
    assert Answer.objects.get(pk=kept.pk).text == WORDS


def test_a_correction_is_a_new_answer_not_a_change(trip):
    first = story(trip)
    second = story(trip, first.session, text="Нет: у моря.")
    assert (first.pk != second.pk, Answer.objects.count()) == (True, 2)


def test_one_prompt_gets_one_answer(trip):
    row = prompt(session_of(trip))
    reply(row, text="Помню.")
    refused_by_database(reply, row, text="И ещё.", idempotency_key=key())


# --- What the database refuses to hold --------------------------------------


def test_a_key_is_one_command_for_one_trip(trip):
    first = story(trip, idempotency_key="one-command")
    refused_by_database(story, trip, first.session, idempotency_key="one-command")
    # ...and not across trips: another trip may use the same key.
    other = trips.create_trip(trip.owner, language="en", consent=True)
    assert story(other, idempotency_key="one-command").idempotency_key == "one-command"


@pytest.mark.parametrize("bad", ["", "a key with spaces", "ключ", "x" * 129, "line\nbreak"])
def test_a_key_that_is_not_a_key_is_refused(trip, bad):
    refused_by_database(story, trip, idempotency_key=bad)


def answered(held: Session) -> Interaction:
    """A prompt that no longer waits for its answer: free to take one."""
    row = prompt(held)
    row.pending = False
    row.save(update_fields=["pending"])
    return row


def test_a_way_of_not_answering_carries_nothing_else(trip):
    held = session_of(trip)
    for status in ("skipped", "unknown", "declined", "not_applicable", "not_tried"):
        assert reply(answered(held), status=status).status == status
        # The option that states nothing keeps its id; no words and no photo
        # come with a status that is not ``answered``.
        assert reply(answered(held), status=status, option_ids=["s1_not_tried"]).option_ids == [
            "s1_not_tried"
        ]
        for given in ({"text": "words"}, {"hero_ref": "asset:p01"}):
            row = answered(held)
            refused_by_database(reply, row, status=status, **given)


def test_an_answer_is_answered_or_says_why_not(trip):
    held = session_of(trip)
    refused_by_database(story, trip, held, status="skipped")
    refused_by_database(story, trip, held, status="fine")
    refused_by_database(story, trip, held, request_hash="not-a-hash")
    # An answer to a question names the prompt it answers.
    refused_by_database(story, trip, held, kind="question")


def test_a_story_is_words_and_names_no_question(trip):
    refused_by_database(story, trip, text="")
    refused_by_database(story, trip, kind="something-else")
    refused_by_database(story, trip, topic_ref="funnel:trip_context")
    refused_by_database(story, trip, memory_ref="topic:food")
    kept = story(trip, topic_ref="topic:food", memory_ref="memory:m01")
    assert (kept.topic_ref, kept.memory_ref) == ("topic:food", "memory:m01")


def test_a_hero_is_kept_as_a_reference_to_a_photo(trip):
    row = prompt(session_of(trip))
    photo = f"asset:{uuid.uuid4()}"
    assert reply(row, hero_ref=photo).hero_ref == photo
    refused_by_database(reply, row, hero_ref=uuid.uuid4().hex)
    refused_by_database(reply, row, hero_ref="topic:food")


def test_one_photo_in_one_answer_and_none_on_a_story_or_a_skip(trip):
    """The hero and the context choice are one at a time, and neither is
    carried by a story or by a way of not answering: the database refuses
    what the services never write. Both photos in one answer are refused by
    the constraint itself, on a row of their own -- the update of an answer
    already stored would be refused by the written-once trigger first."""
    held = session_of(trip)
    row = prompt(held)
    kept = reply(row, hero_ref="asset:p01")
    row.pending = False
    row.save(update_fields=["pending"])
    with connection.cursor() as cursor:
        refused_by_database(
            lambda: cursor.execute(
                "UPDATE interview_answer SET context_ref = 'asset:p02' WHERE id = %s", [kept.id]
            )
        )
    assert Answer.objects.get(pk=kept.pk).context_ref == ""
    # Both photos in one answer: the constraint refuses the row on insertion,
    # by its own name -- no other refusal of the database passes for it.
    with pytest.raises(IntegrityError, match="interview_answer_one_photo"), transaction.atomic():
        reply(answered(held), hero_ref="asset:p01", context_ref="asset:p02")
    # A story is words alone; a way of not answering carries no photo.
    refused_by_database(story, trip, held, context_ref="asset:p01")
    refused_by_database(reply, answered(held), status="skipped", context_ref="asset:p01")


# --- Who answers for an answer ----------------------------------------------


def test_the_application_answers_for_a_reference_to_an_answer(trip):
    assert "answer" in refs.registered()
    kept = story(trip)
    found = resolve(trip.id, Ref("answer", str(kept.id)), revision=1)
    assert (found.verdict, found.record) == (Verdict.RESOLVED, kept)
    # Somebody else's answer is not found at all -- the two are not told apart.
    other = trips.create_trip(trip.owner, language="en", consent=True)
    stranger = story(other)
    assert resolve(trip.id, Ref("answer", str(stranger.id)), revision=1).verdict is Verdict.DANGLING
    assert resolve(trip.id, Ref("answer", "not-an-id"), revision=1).verdict is Verdict.DANGLING
    with pytest.raises(ValueError, match="already answers"):
        refs.register("answer", lambda trip_id, ref_id: None)


def test_what_an_answer_gave_as_its_original(trip):
    kept = story(trip)
    assert kept.original() == WORDS
    # A way of not answering, or a photo chosen on its own, gave no words.
    held = kept.session
    row = prompt(held)
    assert reply(row, status="skipped").original() is None


# --- A trip takes its interview with it -------------------------------------


def test_a_trip_that_is_deleted_takes_its_interview_with_it(trip):
    held = session_of(trip)
    story(trip, held)
    reply(prompt(held), text="Помню.")
    assert (Session.objects.count(), Interaction.objects.count(), Answer.objects.count()) == (
        1,
        1,
        2,
    )
    delete_trip(trip)
    assert (Session.objects.count(), Interaction.objects.count(), Answer.objects.count()) == (
        0,
        0,
        0,
    )


def test_a_trip_that_is_still_active_is_not_removed_past_its_interview(trip):
    """As for a row of evidence: the interview of a trip leaves only with a
    trip that was marked deleted first (``delete_trip`` above)."""
    held = session_of(trip)
    reply(prompt(held), text="Помню.")
    with pytest.raises(IntegrityError), transaction.atomic():
        trip.delete()
    assert Interaction.objects.count() == 1
