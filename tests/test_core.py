"""What every part of the application shares: the error shape, the clock,
and the pinned fonts."""

import shutil
import sys
from datetime import UTC, datetime, timedelta
from datetime import timezone as fixed_offset
from pathlib import Path

import pytest
from django.utils import timezone

from travelbook.core import clock, errors, fonts
from travelbook.core import text as text_

THE_SHAPE = {"code", "message", "details", "retryable"}


def test_an_error_is_answered_in_the_shape_and_names_its_job_when_one_is_concerned():
    error = errors.ApiError(
        "failed", "The job failed.", 500, {"cause": "storage"}, True, job_id="job-17"
    )
    assert error.payload() == {
        "code": "failed",
        "message": "The job failed.",
        "details": {"cause": "storage"},
        "retryable": True,
        "job_id": "job-17",
    }
    # No job, no key: the shape of an answer without one is not padded.
    assert set(errors.internal_error().payload()) == THE_SHAPE


@pytest.mark.parametrize(
    ("made", "status", "code", "retryable"),
    [
        (lambda: errors.invalid("Not valid.", {"name": ["No."]}), 400, "invalid", False),
        (lambda: errors.unreadable(), 400, "invalid", False),
        (lambda: errors.unauthenticated(), 401, "unauthenticated", False),
        (lambda: errors.forbidden(), 403, "forbidden", False),
        (lambda: errors.csrf_failed(), 403, "csrf_failed", False),
        (lambda: errors.not_found(), 404, "not_found", False),
        (lambda: errors.method_not_allowed(["POST", "GET"]), 405, "method_not_allowed", False),
        (lambda: errors.conflict("Stale."), 409, "conflict", False),
        (lambda: errors.too_large(), 413, "too_large", False),
        (lambda: errors.unprocessable("no_fit", "No template fits."), 422, "no_fit", False),
        (lambda: errors.throttled("Later."), 429, "throttled", True),
        (lambda: errors.internal_error(), 500, "internal_error", True),
    ],
)
def test_every_factory_makes_its_status_with_its_code(made, status, code, retryable):
    error = made()
    assert (error.status, error.code, error.retryable) == (status, code, retryable)
    body = error.payload()
    assert set(body) == THE_SHAPE
    assert body["code"] == code and body["retryable"] == retryable
    # The message is the exception's own text: a log line says what was refused.
    assert body["message"] == error.message == str(error)
    assert body["message"].endswith(".")


def test_the_methods_a_route_has_are_named_in_the_405():
    error = errors.method_not_allowed(["POST", "GET"])
    assert error.message == "Method not allowed. Allowed: GET, POST."
    assert errors.method_not_allowed(["GET"]).message == "Method not allowed. Allowed: GET."


def test_the_clock_gives_the_moment_aware_in_utc(monkeypatch):
    fixed = datetime(2026, 5, 1, 12, 30, tzinfo=UTC)
    monkeypatch.setattr(timezone, "now", lambda: fixed)
    assert clock.utc_now() == fixed


def test_a_moment_is_written_in_utc_with_microseconds():
    an_hour_ahead = fixed_offset(timedelta(hours=1))
    moment = datetime(2026, 5, 1, 14, 30, 5, 123456, tzinfo=an_hour_ahead)
    assert clock.iso(moment) == "2026-05-01T13:30:05.123456Z"
    assert clock.iso(datetime(2026, 5, 1, tzinfo=UTC)) == "2026-05-01T00:00:00.000000Z"


def test_the_pinned_face_answers_none_under_a_root_without_the_files(tmp_path, monkeypatch):
    """Under a root without the pinned files, the loader answers None and
    never lets Pillow search: `ImageFont.truetype` searches the system's font
    directories by file name, and a system font of the pinned name is not
    the pinned font."""
    monkeypatch.setattr(fonts.settings, "TRAVELBOOK_FONT_ROOT", tmp_path)
    called = []

    def no_truetype(*args, **kwargs):
        called.append(args)
        raise AssertionError("Pillow's loader was called for a missing file")

    monkeypatch.setattr(fonts.ImageFont, "truetype", no_truetype)
    assert fonts.pinned_face("lato/Lato-Regular.ttf", 20) is None
    assert called == []


def test_the_pinned_face_answers_none_for_a_file_of_junk_bytes(tmp_path, monkeypatch):
    """A file of junk bytes named like the pinned font is refused even where
    the loader can answer a system font of the pinned name: the loader checks
    the face against the file it was asked for. The system is staged here --
    a real font of the pinned name in a fake system directory, with the
    variable of Pillow's search pointed at it (`WINDIR` on Windows,
    `XDG_DATA_DIRS` on Linux) -- so the check runs on every host, not only
    where the machine happens to carry a system font of the pinned name."""
    source = fonts.settings.TRAVELBOOK_FONT_ROOT / "lato" / "Lato-Regular.ttf"
    if not source.is_file():
        pytest.skip("the pinned fonts are not fetched here (tools/fetch_fonts.py)")
    if sys.platform == "darwin":
        pytest.skip("Pillow's search reads neither WINDIR nor XDG_DATA_DIRS on darwin")
    junk = tmp_path / "lato" / "Lato-Regular.ttf"
    junk.parent.mkdir(parents=True)
    junk.write_bytes(b"not a font, only a file with the pinned name")
    monkeypatch.setattr(fonts.settings, "TRAVELBOOK_FONT_ROOT", tmp_path)
    system = tmp_path / "system"
    (system / "fonts").mkdir(parents=True)
    shutil.copy(source, system / "fonts" / "Lato-Regular.ttf")
    monkeypatch.setenv("WINDIR" if sys.platform == "win32" else "XDG_DATA_DIRS", str(system))
    assert fonts.pinned_face("lato/Lato-Regular.ttf", 20) is None


def test_the_pinned_face_is_read_from_its_file_under_the_root(tmp_path, monkeypatch):
    source = fonts.settings.TRAVELBOOK_FONT_ROOT / "lato" / "Lato-Regular.ttf"
    if not source.is_file():
        pytest.skip("the pinned fonts are not fetched here (tools/fetch_fonts.py)")
    root = tmp_path / "fonts"
    (root / "lato").mkdir(parents=True)
    shutil.copy(source, root / "lato" / "Lato-Regular.ttf")
    monkeypatch.setattr(fonts.settings, "TRAVELBOOK_FONT_ROOT", root)

    face = fonts.pinned_face("lato/Lato-Regular.ttf", 20)

    assert face is not None and face.size == 20
    assert Path(face.path).resolve().is_relative_to(root.resolve())


@pytest.mark.parametrize(
    ("text", "refused"),
    [
        ("lone surrogate \ud800", "\ud800"),
        ("bidi override \u202e", "\u202e"),
        ("line\nbreak", None),
    ],
    ids=["lone-surrogate", "bidi-control", "newline-kept"],
)
def test_the_rule_of_a_storable_text_lives_in_core(text, refused):
    """The rule is an invariant of every text of the project, so it lives in
    the lowest layer: `core.text.unstorable` is the rule that `contracts`
    hands on and every app imports."""
    assert text_.unstorable(text) == refused
