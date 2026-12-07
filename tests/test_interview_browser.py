"""Real Chromium regression and synthetic screenshots, opt-in in CI.

The browser is test tooling only; no runtime dependency or external service.
The fixture is a real L1–L3 pipeline replay over generated geometric JPEGs.
"""

import base64
import io
import os
import shutil

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image, ImageDraw

from tests import test_grouping_flow
from tests.test_adaptive_actions import action, output
from tests.test_interpretation_flow import run_fixture, submitted
from tests.test_interview_session import prepared
from tests.test_photo_intake import submit
from travelbook.catalog.models import ComponentRequest
from travelbook.gateway.models import ModelCall
from travelbook.interview.models import AdaptivePrompt, Answer, BudgetLedger
from travelbook.jobs.models import State
from travelbook.trips import assets

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(
        os.environ.get("TRAVELBOOK_BROWSER_TEST") != "1",
        reason="Explicit Chromium fixture run (CI browser step)",
    ),
]


def synthetic_photos(trip, count):
    uploads = []
    colors = ["#cdded5", "#e7d6bc", "#d0dce8", "#e0d5e6"]
    for index in range(count):
        img = Image.new("RGB", (480, 360), colors[index % len(colors)])
        draw = ImageDraw.Draw(img)
        draw.rectangle((70, 50, 410, 300), outline="#344e59", width=5)
        draw.ellipse((140, 80, 340, 280), fill="#fcfaf4", outline="#344e59", width=5)
        draw.ellipse((200, 140, 280, 220), fill="#c68554")
        draw.text((85, 315), f"SYNTHETIC TEST {index + 1}", fill="#344e59")
        data = io.BytesIO()
        img.save(data, format="JPEG")
        uploads.append(
            SimpleUploadedFile(
                f"fixture-{index + 1}.jpg", data.getvalue(), content_type="image/jpeg"
            )
        )
    submit(trip, uploads, key="browser-fixture")
    return assets.active_assets_for_revision(trip, revision=1)


def capture(page, name):
    """Emit bounded chunks of an actual synthetic screenshot for evidence recovery."""
    png = page.screenshot(full_page=True, animations="disabled")
    encoded = base64.b64encode(png).decode("ascii")
    for start in range(0, len(encoded), 3000):
        print(f"BROWSER_PNG:{name}:{start // 3000}:{encoded[start : start + 3000]}")


def assert_mobile_fits(page):
    assert page.evaluate(
        "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
    )


def test_real_desktop_and_mobile_interview(trip, monkeypatch, live_server, client, settings):
    from playwright.sync_api import sync_playwright

    monkeypatch.setattr(test_grouping_flow, "setup_photos", synthetic_photos)
    _, corpus = prepared(trip, monkeypatch)
    calls = ModelCall.objects.count()
    client.force_login(trip.owner)
    cookie = {
        "name": settings.SESSION_COOKIE_NAME,
        "value": client.cookies[settings.SESSION_COOKIE_NAME].value,
        "url": live_server.url,
    }
    url = f"{live_server.url}/trips/{trip.pk}/interview/"
    executable = shutil.which("google-chrome") or shutil.which("chromium")
    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=executable)
        desktop = browser.new_context(viewport={"width": 1100, "height": 900})
        desktop.add_cookies([cookie])
        page = desktop.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        assert page.goto(url).status == 200
        assert page.locator("#question-title").count() == 1
        assert page.get_by_role("button", name="Выйти", exact=True).is_visible()
        assert (
            page.locator(".interview-question").evaluate("(e) => getComputedStyle(e).borderRadius")
            == "12px"
        )
        radio = page.locator('input[name="option_ids"][value="mixed"]')
        radio.focus()
        radio.press("Space")
        assert radio.is_checked()
        assert radio.evaluate("(e) => getComputedStyle(e.closest('label')).outlineStyle") == "solid"
        capture(page, "desktop-question")
        page.get_by_role("button", name="Продолжить", exact=True).click()
        page.wait_for_load_state("networkidle")
        assert "Шаг 2" in page.locator(".interview-eyebrow").inner_text()
        desktop.close()

        mobile = browser.new_context(
            viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True
        )
        mobile.add_cookies([cookie])
        page = mobile.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        assert page.goto(url).status == 200
        assert_mobile_fits(page)
        spicy = page.locator('input[name="option_ids"][value="spicy"]')
        none = page.locator('input[name="option_ids"][value="none"]')
        spicy.check()
        none.check()
        assert not spicy.is_checked() and none.is_checked()
        page.get_by_role("button", name="Пропустить вопрос", exact=True).click()
        page.wait_for_load_state("networkidle")
        assert "Шаг 3" in page.locator(".interview-eyebrow").inner_text()
        assert page.locator(".photo-choice img").count() == 2
        for image in page.locator(".photo-choice img").all():
            image.evaluate("(e) => e.decode()")
            assert image.evaluate("(e) => e.naturalWidth > 0")
        assert_mobile_fits(page)
        stop_box = page.get_by_role("button", name="Закончить пока", exact=True).bounding_box()
        assert stop_box["y"] + stop_box["height"] <= 844
        chosen = page.locator('input[name="asset_id"]').nth(1)
        assert chosen.get_attribute("value") == corpus.asset_refs[1]
        chosen.check()
        capture(page, "mobile-photo")
        page.get_by_role("button", name="Закончить пока", exact=True).click()
        page.wait_for_load_state("networkidle")
        assert page.locator("#question-title").count() == 0
        page.locator("#story-text").fill("Синтетическое воспоминание.\nБез фотографии.")
        page.get_by_role("button", name="Сохранить рассказ", exact=True).click()
        page.wait_for_load_state("networkidle")
        assert "Интервью приостановлено" in page.locator(".interview-question").inner_text()
        page.get_by_role("button", name="Возобновить интервью", exact=True).click()
        page.wait_for_load_state("networkidle")
        assert "Шаг 3" in page.locator(".interview-eyebrow").inner_text()
        page.locator('input[name="asset_id"]').nth(1).check()
        page.get_by_role("button", name="Продолжить", exact=True).click()
        page.wait_for_load_state("networkidle")
        assert "Шаг 4" in page.locator(".interview-eyebrow").inner_text()
        page.get_by_role("button", name="Пропустить вопрос", exact=True).click()
        page.wait_for_load_state("networkidle")
        assert page.locator("#question-title").count() == 0
        assert "Текущий план интервью завершён" in page.locator(".interview-question").inner_text()
        assert_mobile_fits(page)
        mobile.close()
        browser.close()
    assert not errors
    assert Answer.objects.filter(interaction__isnull=False).count() == 4
    story = Answer.objects.get(story_session__isnull=False)
    assert story.text.replace("\r\n", "\n") == "Синтетическое воспоминание.\nБез фотографии."
    assert story.story_scope_ref == ""
    hero = ComponentRequest.objects.get(type="V01", role="hero")
    assert hero.payload["asset_id"] == corpus.asset_refs[1]
    assert BudgetLedger.objects.get().spent_steps == 4
    assert ModelCall.objects.count() == calls


def test_real_adaptive_text_prompt_mobile(trip, monkeypatch, live_server, client, settings):
    from playwright.sync_api import sync_playwright

    monkeypatch.setattr(test_grouping_flow, "setup_photos", synthetic_photos)
    snapshot, _ = prepared(trip, monkeypatch)
    _, job = submitted(trip)
    question = "Что ещё ты помнишь об этом случае?"
    topic = snapshot.local_refs["topic:food"]
    run_fixture(trip, job, output(action("invite_story", topic, question=question)), monkeypatch)
    assert job.status == State.SUCCEEDED, job.error_code
    client.force_login(trip.owner)
    cookie = {
        "name": settings.SESSION_COOKIE_NAME,
        "value": client.cookies[settings.SESSION_COOKIE_NAME].value,
        "url": live_server.url,
    }
    url = f"{live_server.url}/trips/{trip.pk}/interview/"
    executable = shutil.which("google-chrome") or shutil.which("chromium")
    original = "Я вспомнил ещё одну деталь.\nФотографии этого момента нет."
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=executable)
        mobile = browser.new_context(
            viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True
        )
        mobile.add_cookies([cookie])
        page = mobile.new_page()
        assert page.goto(url).status == 200
        assert page.locator("#question-title").inner_text() == question
        assert_mobile_fits(page)
        progress = page.locator(".interview-progress").inner_text()
        assert page.reload().status == 200
        assert page.locator("#question-title").inner_text() == question
        assert page.locator(".interview-progress").inner_text() == progress
        capture(page, "mobile-adaptive-prompt")
        page.locator("#adaptive-text").fill(original)
        page.get_by_role("button", name="Продолжить", exact=True).click()
        page.wait_for_load_state("networkidle")
        assert "Шаг 1" in page.locator(".interview-eyebrow").inner_text()
        assert_mobile_fits(page)
        mobile.close()
        browser.close()
    prompt = AdaptivePrompt.objects.get()
    assert prompt.state == "answered"
    assert prompt.answer.text.replace("\r\n", "\n") == original
    assert prompt.answer.story_scope_ref == topic
    assert BudgetLedger.objects.get().spent_extra_steps == 1
