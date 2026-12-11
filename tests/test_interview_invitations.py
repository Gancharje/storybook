"""The invitation is a current screen; its answer is a trip-wide command."""

import json
import subprocess
import uuid
from pathlib import Path

import pytest
from django.core.serializers.json import DjangoJSONEncoder

from tests import l4 as mine
from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.l3 import move_on
from tests.test_api_interview_real import ANSWER, STORY, api, post
from tests.test_interview_actions import cap_revision, dispatch_under_lock, memory_ref, propose
from tests.test_interview_actions import planned as planned
from tests.test_interview_kit import current, new_key, refused, say, session_of
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_interview_script import SCRIPT
from tests.test_web_interview import page_client, page_url
from tests.test_web_interview_real import screen_of
from travelbook.interview import l4, services
from travelbook.interview.models import Answer, Dispatch, Interaction, Invite

pytestmark = [pytest.mark.django_db, runs_the_handler]


def invitation(book, kind="invite_story"):
    extraction = propose(
        book, mine.action(kind, target_ref=memory_ref(book), question="Who was there?")
    )
    shown = current(book)
    assert shown["kind"] == ("invite" if kind == "invite_story" else "clarify")
    assert Invite.objects.get(pk=shown["interaction_id"]).dispatch.extraction_id == extraction.pk
    return shown


def command(shown):
    return {
        "interaction_id": shown["interaction_id"],
        "question_version": shown["question_version"],
        "expected_revision": shown["revision"],
        "text": "We were there together.",
    }


def receipt_now(book, first):
    # The receipt is immutable except for the documented live job_state reading.
    state = json.loads(json.dumps(l4.extraction_state(book.trip), cls=DjangoJSONEncoder))
    return {**first.json(), "job_state": state}


def assert_replay(response, expected):
    assert response.status_code == 201, response.content
    assert response["Idempotency-Key-Replayed"] == "true"
    assert response.json() == expected


@pytest.mark.parametrize("kind", ("invite_story", "clarify_memory"))
def test_reload_keeps_pending_invitation_and_ordinary_story_is_unbound(planned, kind):
    shown = invitation(planned, kind)
    before = session_of(planned).steps_displayed
    assert current(planned) == shown
    ordinary = services.story(planned.trip, text="An unrelated story.", idempotency_key=new_key())
    row = Invite.objects.get(pk=shown["interaction_id"])
    assert row.answer_id is None and row.answered_at is None
    assert Answer.objects.filter(pk=ordinary["answer_id"]).exists()
    assert current(planned) == shown
    assert session_of(planned).steps_displayed == before
    assert not Interaction.objects.filter(trip=planned.trip).exists()
    assert Invite.objects.filter(trip=planned.trip).count() == 1


@pytest.mark.parametrize("kind", ("invite_story", "clarify_memory"))
def test_api_invitation_answer_identity_and_trip_wide_replay(planned, kind):
    shown = invitation(planned, kind)
    client = api(planned.trip.owner)
    path = ANSWER.format(trip=planned.trip.pk)
    body = command(shown)
    before = Answer.objects.filter(trip=planned.trip).count()
    for change in (
        {"interaction_id": str(uuid.uuid4())},
        {"question_version": shown["question_version"] + 1},
    ):
        response = post(client, path, {**body, **change}, key=new_key())
        assert (response.status_code, response.json()["code"]) == (409, "stale_interaction")
    response = post(
        client, path, {**body, "expected_revision": shown["revision"] + 1}, key=new_key()
    )
    assert (response.status_code, response.json()["code"]) == (409, "conflict")
    assert Answer.objects.filter(trip=planned.trip).count() == before
    assert Invite.objects.get(pk=shown["interaction_id"]).answer_id is None
    key = new_key()
    first = post(client, path, body, key=key)
    assert first.status_code == 201, first.content
    linked = Invite.objects.get(pk=shown["interaction_id"])
    assert str(linked.answer_id) == first.json()["answer_id"]
    assert linked.answered_at is not None
    assert linked.answer.text == body["text"]
    assert Answer.objects.filter(trip=planned.trip).count() == before + 1
    assert_replay(post(client, path, body, key=key), first.json())
    other = post(client, STORY.format(trip=planned.trip.pk), body, key=key)
    assert (other.status_code, other.json()["code"]) == (409, "conflict")
    late = post(client, path, body, key=new_key())
    assert (late.status_code, late.json()["code"]) == (409, "stale_interaction")
    services.stop(planned.trip)
    move_on(planned.trip)
    expected = receipt_now(planned, first)
    assert_replay(post(client, path, body, key=key), expected)
    for change in ({"text": "Other words."}, {"question_version": body["question_version"] + 1}):
        conflict = post(client, path, {**body, **change}, key=key)
        assert (conflict.status_code, conflict.json()["code"]) == (409, "conflict")
    assert Answer.objects.filter(trip=planned.trip).count() == before + 1
    linked.refresh_from_db()
    assert str(linked.answer_id) == first.json()["answer_id"]


def test_story_endpoint_links_only_the_explicit_current_invitation(planned):
    shown = invitation(planned)
    client = api(planned.trip.owner)
    path = STORY.format(trip=planned.trip.pk)
    body = command(shown)
    before = Answer.objects.filter(trip=planned.trip).count()
    invalid = post(client, path, {**body, "interaction_id": str(uuid.uuid4())}, key=new_key())
    assert (invalid.status_code, invalid.json()["code"]) == (409, "stale_interaction")
    assert Answer.objects.filter(trip=planned.trip).count() == before
    key = new_key()
    first = post(client, path, body, key=key)
    assert first.status_code == 201
    linked = Invite.objects.get(pk=shown["interaction_id"])
    assert str(linked.answer_id) == first.json()["answer_id"]
    assert_replay(post(client, path, body, key=key), first.json())
    other = post(client, ANSWER.format(trip=planned.trip.pk), body, key=key)
    assert (other.status_code, other.json()["code"]) == (409, "conflict")
    services.stop(planned.trip)
    move_on(planned.trip)
    expected = receipt_now(planned, first)
    assert_replay(post(client, path, body, key=key), expected)
    changed = post(
        client, path, {**body, "question_version": body["question_version"] + 1}, key=key
    )
    assert (changed.status_code, changed.json()["code"]) == (409, "conflict")
    assert Answer.objects.filter(trip=planned.trip).count() == before + 1


@pytest.mark.parametrize("end", ("stop", "replan", "finish"))
@pytest.mark.parametrize("kind", ("invite_story", "clarify_memory"))
def test_unanswered_invitation_is_invalidated_by_lifecycle(planned, monkeypatch, end, kind):
    shown = invitation(planned, kind)
    row = Invite.objects.get(pk=shown["interaction_id"])
    if end == "stop":
        services.stop(planned.trip)
        assert current(planned) is None
        services.resume(planned.trip)
    elif end == "replan":
        monkeypatch.setattr("travelbook.knowledge.l2.PROMPT_VERSION", "f" * 64)
        planned.group([planned.uploads])
        funnels = planned.funnels("transitions.json")
        planned.plan(funnels["kitchen"], active=["kitchen"])
    else:
        finish = propose(planned, mine.action("finish_interview"), text="That is all.")
        dispatch_under_lock(planned, finish)
        assert session_of(planned).status == "finished"
    holder = Dispatch.objects.get(pk=row.dispatch_id)
    assert holder.invalidated
    assert holder.state == "done"
    row.refresh_from_db()
    assert row.answer_id is None and row.answered_at is None
    before = Answer.objects.filter(trip=planned.trip).count()
    refused(
        services.story,
        "stale_interaction",
        409,
        planned.trip,
        **command(shown),
        idempotency_key=new_key(),
    )
    assert Answer.objects.filter(trip=planned.trip).count() == before
    after = current(planned)
    assert after is None or after["interaction_id"] != shown["interaction_id"]


@pytest.mark.parametrize("endpoint", (ANSWER, STORY), ids=("answer", "story"))
@pytest.mark.parametrize("kind", ("invite_story", "clarify_memory"))
def test_replay_does_not_answer_the_next_pending_invitation(planned, endpoint, kind):
    client = api(planned.trip.owner)
    path = endpoint.format(trip=planned.trip.pk)
    first_screen = invitation(planned, kind)
    body = command(first_screen)
    key = new_key()
    first = post(client, path, body, key=key)
    assert first.status_code == 201, first.content
    assert_replay(post(client, path, body, key=key), first.json())

    second_screen = invitation(planned, kind)
    assert second_screen["interaction_id"] != first_screen["interaction_id"]
    invites = Invite.objects.filter(trip=planned.trip)
    assert invites.count() == 2
    original = invites.values().get(pk=first_screen["interaction_id"])
    waiting = invites.values().get(pk=second_screen["interaction_id"])
    assert str(original["answer_id"]) == first.json()["answer_id"]
    assert waiting["answer_id"] is None and waiting["answered_at"] is None
    session = session_of(planned)
    session_rows = type(session).objects.filter(pk=session.pk)
    before = session_rows.values().get()
    answers = Answer.objects.filter(trip=planned.trip).count()
    dispatches = Dispatch.objects.filter(trip=planned.trip).count()
    expected = receipt_now(planned, first)

    assert_replay(post(client, path, body, key=key), expected)
    other = STORY if endpoint == ANSWER else ANSWER
    response = post(client, other.format(trip=planned.trip.pk), body, key=key)
    assert (response.status_code, response.json()["code"]) == (409, "conflict")
    assert current(planned) == second_screen
    assert session_rows.values().get() == before
    assert invites.values().get(pk=first_screen["interaction_id"]) == original
    assert invites.values().get(pk=second_screen["interaction_id"]) == waiting
    assert invites.count() == 2
    assert Answer.objects.filter(trip=planned.trip).count() == answers
    assert Dispatch.objects.filter(trip=planned.trip).count() == dispatches


def script_submission(page, words):
    """Run the shipped script against the controls parsed from a real response."""
    harness = Path(__file__).with_name("interview_submit.js")
    result = subprocess.run(
        ["node", str(harness), str(SCRIPT)],
        input=json.dumps({"forms": page.forms, "tags": page.tags, "words": words}),
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    return json.loads(result.stdout)


def test_page_submits_the_invitation_identity_and_replays_its_nonce(planned):
    shown = invitation(planned, "clarify_memory")
    client = page_client(planned.trip.owner)
    page = screen_of(client, planned.trip)
    fields = page.fields("answer")
    assert fields["interaction_id"] == shown["interaction_id"]
    assert int(fields["question_version"]) == shown["question_version"]
    assert int(fields["revision"]) == shown["revision"]
    reloaded = screen_of(client, planned.trip)
    again_fields = reloaded.fields("answer")
    for name in ("interaction_id", "question_version", "revision"):
        assert again_fields[name] == fields[name]
    words = "We were there together."
    submitted = script_submission(page, words)
    submitted_again = script_submission(reloaded, words)
    assert submitted["action"] == submitted_again["action"] == page_url(planned.trip, "answer")
    body = submitted["body"]
    replay_body = submitted_again["body"]
    assert body == {**fields, "text": words}
    assert replay_body == {**again_fields, "text": words}
    assert fields["nonce"] == again_fields["nonce"]
    first = client.post(submitted["action"], body)
    assert first.status_code == 302
    row = Invite.objects.get(pk=shown["interaction_id"])
    assert row.answer_id is not None and row.answer.text == body["text"]
    first_answer_id = row.answer_id

    second_screen = invitation(planned, "clarify_memory")
    assert second_screen["interaction_id"] != shown["interaction_id"]
    second_page = screen_of(client, planned.trip)
    second_fields = second_page.fields("answer")
    assert second_fields["interaction_id"] == second_screen["interaction_id"]
    assert int(second_fields["question_version"]) == second_screen["question_version"]
    assert int(second_fields["revision"]) == second_screen["revision"]
    assert second_fields["nonce"] != fields["nonce"]
    second_words = "We returned the next morning."
    second = script_submission(second_page, second_words)
    assert second["action"] == submitted["action"]
    assert second["body"] == {**second_fields, "text": second_words}
    before_second = Answer.objects.filter(trip=planned.trip).count()
    response = client.post(second["action"], second["body"])
    assert response.status_code == 302
    second_row = Invite.objects.get(pk=second_screen["interaction_id"])
    assert second_row.answer_id is not None
    assert second_row.answer_id != first_answer_id
    assert second_row.answer.text == second_words
    assert second_row.answered_at is not None
    assert Answer.objects.filter(trip=planned.trip).count() == before_second + 1
    row.refresh_from_db()
    assert row.answer_id == first_answer_id and row.answer.text == words
    assert row.answered_at is not None
    assert Invite.objects.filter(trip=planned.trip).count() == 2

    before = Answer.objects.filter(trip=planned.trip).count()
    services.stop(planned.trip)
    again = client.post(submitted_again["action"], replay_body)
    assert again.status_code == 302 and again.url == first.url
    changed = client.post(page_url(planned.trip, "answer"), {**body, "text": "Different."})
    assert changed.status_code == 409
    assert Answer.objects.filter(trip=planned.trip).count() == before
    row.refresh_from_db()
    second_row.refresh_from_db()
    assert row.answer_id == first_answer_id and row.answer.text == words
    assert second_row.answer_id != first_answer_id and second_row.answer.text == second_words
    assert Invite.objects.filter(trip=planned.trip).count() == 2


@pytest.mark.parametrize("stale", (False, True), ids=("current", "stale"))
def test_regular_answer_replay_is_refused_by_stop(planned, stale):
    shown = current(planned)
    key = new_key()
    first = say(planned, shown, key=key, option_ids=["k1_taste"])
    services.stop(planned.trip)
    if stale:
        move_on(planned.trip)
    before = Answer.objects.filter(trip=planned.trip).count()
    for choice in ("k1_taste", "other"):
        error = refused(say, "stopped", 409, planned, shown, key=key, option_ids=[choice])
        assert error.details is None
    assert Answer.objects.filter(trip=planned.trip).count() == before
    assert Answer.objects.filter(pk=first["answer_id"]).exists()
    assert session_of(planned).status == "stopped"


@pytest.mark.parametrize("kind", ("invite_story", "clarify_memory"))
@pytest.mark.parametrize("endpoint", ("answer", "story"))
def test_explicit_invitation_answer_is_outside_voluntary_quota(planned, kind, endpoint):
    shown = invitation(planned, kind)
    stories = Answer.objects.filter(trip=planned.trip, kind=Answer.Kind.STORY)
    count = stories.count()
    cap_revision(planned, max_story_submissions=count + 1)
    services.story(planned.trip, text="An ordinary story.", idempotency_key=new_key())
    refused(
        services.story,
        "invalid_input",
        422,
        planned.trip,
        text="Over quota.",
        idempotency_key=new_key(),
    )
    assert current(planned) == shown
    displayed = session_of(planned).steps_displayed
    submit = services.answer if endpoint == "answer" else services.story
    receipt = submit(planned.trip, **command(shown), idempotency_key=new_key())
    row = Invite.objects.get(pk=shown["interaction_id"])
    assert str(row.answer_id) == receipt["answer_id"]
    assert stories.count() == count + 2
    assert session_of(planned).steps_displayed == displayed
    # The explicit answer does not consume any future voluntary capacity.
    cap_revision(planned, max_story_submissions=count + 2)
    services.story(planned.trip, text="One more ordinary story.", idempotency_key=new_key())
    assert stories.count() == count + 3
    refused(
        services.story,
        "invalid_input",
        422,
        planned.trip,
        text="Over quota again.",
        idempotency_key=new_key(),
    )


@pytest.mark.parametrize(
    "identity",
    (
        {"interaction_id": None},
        {"question_version": None},
        {"interaction_id": None, "question_version": None},
        {"interaction_id": None, "question_version": 1},
        {"interaction_id": "current", "question_version": None},
    ),
)
def test_story_rejects_explicit_null_invitation_identity(planned, identity):
    shown = invitation(planned)
    if identity.get("interaction_id") == "current":
        # A valid identity isolates refusal of the null version.
        identity = {**identity, "interaction_id": shown["interaction_id"]}
    client = api(planned.trip.owner)
    path = STORY.format(trip=planned.trip.pk)
    before = Answer.objects.filter(trip=planned.trip).count()
    response = post(client, path, {"text": "My words.", **identity}, key=new_key())
    assert (response.status_code, response.json()["code"]) == (422, "invalid_input")
    assert Answer.objects.filter(trip=planned.trip).count() == before
    assert Invite.objects.get(pk=shown["interaction_id"]).answer_id is None
    assert current(planned) == shown
