"""PR-12 HTTP and actual template integration, no provider calls."""

import json

import pytest

from tests.test_api_trips import api, token
from tests.test_interview_session import prepared
from travelbook.catalog.models import ComponentRequest
from travelbook.core.refs import Ref, resolve
from travelbook.gateway.models import ModelCall
from travelbook.interview.models import Answer, BudgetLedger, Interaction
from travelbook.knowledge.models import Claim
from travelbook.trips import services

pytestmark = pytest.mark.django_db


def post(client, url, key, **data):
    return client.post(
        url,
        json.dumps(data),
        content_type="application/json",
        HTTP_IDEMPOTENCY_KEY=key,
        HTTP_X_CSRFTOKEN=token(client),
    )


def reply(client, url, state, key, **fields):
    question = state["interaction"]
    return post(
        client,
        url + "/answer",
        key,
        expected_revision=state["revision"],
        interaction_id=question["interaction_id"],
        question_version=question["question_version"],
        **fields,
    )


def test_api_four_questions_real_hero_and_exact_replay(trip, monkeypatch):
    snapshot, corpus = prepared(trip, monkeypatch)
    client = api(trip.owner)
    url = f"/api/v1/trips/{trip.pk}/interview"
    calls = ModelCall.objects.count()
    assert client.head(url).status_code == 405
    assert not Interaction.objects.exists()
    first_response = client.get(url)
    assert first_response.status_code == 200
    assert first_response["Cache-Control"] == "private, no-store"
    first = first_response.json()
    assert client.get(url + "/").json() == first
    assert first["interaction"]["stage"] == 1
    assert first["budget"]["spent_steps"] == 1
    one = reply(client, url, first, "first", option_ids=["mixed"])
    assert one.status_code == 200
    assert reply(client, url, first, "first", option_ids=["mixed"]).json() == one.json()
    assert reply(client, url, first, "different", option_ids=["mixed"]).status_code == 409
    second = client.get(url).json()
    assert second["interaction"]["stage"] == 2
    assert reply(client, url, second, "skip", status="skipped").status_code == 200
    third = client.get(url).json()
    photo = third["interaction"]["photos"][1]
    assert photo["ref"] == corpus.asset_refs[1]
    thumbnail = client.get(photo["thumbnail_url"])
    assert thumbnail.status_code == 200
    assert thumbnail["Content-Type"] == "image/jpeg"
    assert b"".join(thumbnail.streaming_content).startswith(b"\xff\xd8")
    assert reply(client, url, third, "hero", asset_id=photo["ref"]).status_code == 200
    hero = ComponentRequest.objects.get(type="V01", role="hero")
    assert hero.payload["asset_id"] == photo["ref"]
    assert hero.scope_ref == snapshot.local_refs["topic:food"]
    fourth = client.get(url).json()
    assert fourth["interaction"]["kind"] == "cue"
    assert reply(client, url, fourth, "cue", status="skipped").status_code == 200
    final = client.get(url).json()
    assert final["interaction"] is None and final["finished"]
    assert final["budget"]["spent_steps"] == 4
    assert Claim.objects.count() == 1
    assert ModelCall.objects.count() == calls


def test_api_csrf_ownership_and_stale_request(trip, monkeypatch, django_user_model):
    prepared(trip, monkeypatch)
    url = f"/api/v1/trips/{trip.pk}/interview"
    client = api(trip.owner)
    assert client.get(url).status_code == 200
    raw = json.dumps({"expected_revision": 1})
    assert (
        client.post(
            url + "/stop", raw, content_type="application/json", HTTP_IDEMPOTENCY_KEY="no-csrf"
        ).status_code
        == 403
    )
    stranger = api(django_user_model.objects.create_user("other"))
    assert stranger.get(url).status_code == 404
    refused = post(stranger, url + "/story", "foreign", expected_revision=1, text="x")
    assert refused.status_code == 404
    assert post(client, url + "/stop", "stale", expected_revision=2).status_code == 409
    assert (
        post(client, url + "/stop", "unexpected", expected_revision=1, owner="other").status_code
        == 400
    )
    assert Answer.objects.count() == 0


def test_story_after_stop_preserves_original_and_no_auto_resume(trip, monkeypatch):
    snapshot, _ = prepared(trip, monkeypatch)
    client = api(trip.owner)
    url = f"/api/v1/trips/{trip.pk}/interview"
    first = client.get(url).json()
    calls = ModelCall.objects.count()
    stopped = post(client, url + "/stop", "stop", expected_revision=1)
    assert stopped.status_code == 200
    original = "  Вспомнился тихий вечер.\nПотом мы ушли.  "
    scope = snapshot.local_refs["topic:food"]
    fields = {"expected_revision": 1, "text": original, "scope_ref": scope}
    saved = post(client, url + "/story", "story", **fields)
    assert saved.status_code == 201
    assert saved.json()["story_status"] == "pending_interpretation"
    assert post(client, url + "/story", "story", **fields).json() == saved.json()
    assert post(client, url + "/story", "story", **{**fields, "text": "changed"}).status_code == 409
    row = Answer.objects.get()
    assert row.interaction_id is None and row.text == original and row.story_scope_ref == scope
    assert resolve(trip.pk, Ref("answer", str(row.pk)), revision=1).record == row
    state = client.get(url).json()
    assert state["stopped"] and state["interaction"] is None
    assert state["held_steps"] == first["budget"]["reserved_steps"]
    assert state["stories"]["pending"] == 1
    assert state["budget"]["spent_steps"] == first["budget"]["spent_steps"]
    assert ModelCall.objects.count() == calls and not Claim.objects.exists()
    assert post(client, url + "/resume", "resume", expected_revision=1).status_code == 200
    assert client.get(url).json()["interaction"] == first["interaction"]
    assert BudgetLedger.objects.get().spent_steps == 1


def test_story_limits_empty_and_foreign_scope(trip, monkeypatch):
    prepared(trip, monkeypatch)
    client = api(trip.owner)
    url = f"/api/v1/trips/{trip.pk}/interview"
    cap = client.get(url).json()["stories"]
    for index, value in enumerate([" ", "x" * (cap["max_chars"] + 1), "x\x00y"]):
        result = post(client, url + "/story", f"bad-{index}", expected_revision=1, text=value)
        assert result.status_code == 400
    assert (
        post(
            client,
            url + "/story",
            "foreign-scope",
            expected_revision=1,
            text="test",
            scope_ref="topic:missing",
        ).status_code
        == 400
    )
    assert Answer.objects.count() == 0


def web_reply(client, url, state, key, **fields):
    q = state["interaction"]
    return client.post(
        url,
        {
            "action": "answer",
            "key": key,
            "expected_revision": state["revision"],
            "interaction_id": q["interaction_id"],
            "question_version": q["question_version"],
            **fields,
        },
        follow=True,
    )


def test_server_rendered_forms_skip_stop_resume_story(trip, monkeypatch, client):
    _, corpus = prepared(trip, monkeypatch)
    client.force_login(trip.owner)
    url = f"/trips/{trip.pk}/interview/"
    first = client.get(url)
    assert first.status_code == 200
    assert 'lang="ru"' in first.content.decode()
    assert first.content.decode().count('id="question-title"') == 1
    assert b"claim_drafts" not in first.content
    assert b'name="text"' in first.content
    second = web_reply(client, url, first.context["state"], "first-web", option_ids=["mixed"])
    assert second.context["question"]["stage"] == 2
    third = web_reply(
        client, url, second.context["state"], "skip-web", status="skipped", option_ids=["spicy"]
    )
    assert third.context["question"]["stage"] == 3
    assert len(third.context["question"]["photos"]) == 2
    assert all(
        photo["thumbnail_url"].encode() in third.content
        for photo in third.context["question"]["photos"]
    )
    stopped = client.post(
        url, {"action": "stop", "key": "stop-web", "expected_revision": 1}, follow=True
    )
    assert stopped.context["state"]["stopped"]
    story = client.post(
        url,
        {"action": "story", "key": "story-web", "expected_revision": 1, "text": "Мой рассказ"},
        follow=True,
    )
    assert story.context["state"]["stopped"]
    assert story.context["state"]["stories"]["pending"] == 1
    resumed = client.post(
        url, {"action": "resume", "key": "resume-web", "expected_revision": 1}, follow=True
    )
    assert resumed.context["question"] == third.context["question"]
    fourth = web_reply(
        client, url, resumed.context["state"], "hero-web", asset_id=corpus.asset_refs[0]
    )
    assert fourth.context["question"]["stage"] == 4
    final = web_reply(client, url, fourth.context["state"], "cue-web", status="skipped")
    assert final.context["state"]["finished"] and final.context["question"] is None
    assert final.context["state"]["budget"]["spent_steps"] == 4


def test_english_chrome_and_optional_story_scope(trip, monkeypatch, client):
    english = services.create_trip(trip.owner, language="en", consent=True)

    def modify(response):
        funnel = response["funnels"][0]
        funnel["title"] = "Tastes"
        funnel["steps"][0]["variants"][0]["question"] = "How was the local food?"

    prepared(english, monkeypatch, modify)
    client.force_login(trip.owner)
    page = client.get(f"/trips/{english.pk}/interview/")
    assert page.status_code == 200
    assert b'<html lang="en">' in page.content
    assert b"Your memories" in page.content
    assert b"How was the local food?" in page.content
    assert b"Finish for now" in page.content
    assert b"Link this story to the current theme" in page.content
    assert b'name="scope_ref"' in page.content
    assert b'type="checkbox" name="scope_ref"' in page.content
