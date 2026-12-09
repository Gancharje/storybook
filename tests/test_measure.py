"""The measure of the renderers: real advances, the fallback, the refusals.

The width of a label is the measured advance of its string in the pinned
Lato of ADR-0004 (through the measure's own ReportLab ``TTFont`` objects,
the engine the PDF is drawn with), scaled by the size and carried with a
safety margin of 2 %; without the font files the per-character bound
``LETTER_MAX`` of ``base`` is the fallback. The font root is read through
the Django settings (``TRAVELBOOK_FONT_ROOT``).
"""

from pathlib import Path

import pytest
from django.conf import settings
from django.test import override_settings

from travelbook.artwork.graphics import measure
from travelbook.artwork.graphics.base import LETTER_MAX, Refusal

# The font root is the settings' own ``TRAVELBOOK_FONT_ROOT`` (the default
# is the repository's ``.fonts``); the tests never derive it a second time.
ROOT = Path(settings.TRAVELBOOK_FONT_ROOT)
_FONTS_FETCHED = (ROOT / "lato" / "Lato-Regular.ttf").exists() and (
    ROOT / "lato" / "Lato-Bold.ttf"
).exists()


@pytest.fixture(autouse=True)
def clean_cache():
    """Every test starts and ends with an empty cache, so the root a test
    overrides cannot leak into the next one."""
    measure._FONTS.clear()
    yield
    measure._FONTS.clear()


@pytest.mark.skipif(not _FONTS_FETCHED, reason="the pinned fonts are not fetched on this machine")
def test_measured_widths_ignore_the_registry_and_read_the_pinned_file():
    # Whatever took the names "Lato-Regular"/"Lato-Bold" in ReportLab's
    # process-wide registry, the measure holds its own font objects and
    # reads the pinned files of ADR-0004: its width is a fresh TTFont of
    # the pinned file, with the margin -- not the width of the font that
    # stole the name.
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    noto = ROOT / "noto" / "NotoSerif-Regular.ttf"
    # Snapshot ReportLab's own registries and restore them after: a name
    # registered here must not leak into the samples or the PDF drawing.
    # The measure's own cache is cleared by the test as well (below and in
    # the autouse fixture), so the widths are measured anew under the
    # poisoned registry, not read from a face made earlier.
    fonts_before = dict(pdfmetrics._fonts)
    dyn_before = dict(pdfmetrics._dynFaceNames)
    try:
        pdfmetrics.registerFont(TTFont("Lato-Regular", str(noto)))
        pdfmetrics.registerFont(TTFont("Lato-Bold", str(noto)))
        measure._FONTS.clear()

        fresh = TTFont("Lato-Regular-fresh", str(ROOT / "lato" / "Lato-Regular.ttf"))
        made = measure.string_width("Шли лесом", 10.0)
        assert made == pytest.approx(fresh.stringWidth("Шли лесом", 10.0) * 1.02)
        assert made > 0
        # The bold weight against a fresh TTFont of the pinned bold file:
        # the registry here holds Noto Serif under "Lato-Bold", the name
        # that once went wrong -- the measure must answer the pinned bold
        # advance all the same.
        fresh_bold = TTFont("Lato-Bold-fresh", str(ROOT / "lato" / "Lato-Bold.ttf"))
        bold = measure.string_width("Шли лесом", 10.0, bold=True)
        assert bold == pytest.approx(fresh_bold.stringWidth("Шли лесом", 10.0) * 1.02)
        assert bold > made
    finally:
        pdfmetrics._fonts.clear()
        pdfmetrics._fonts.update(fonts_before)
        pdfmetrics._dynFaceNames.clear()
        pdfmetrics._dynFaceNames.update(dyn_before)

    fresh = TTFont("Lato-Regular-fresh", str(ROOT / "lato" / "Lato-Regular.ttf"))
    made = measure.string_width("Шли лесом", 10.0)
    assert made == pytest.approx(fresh.stringWidth("Шли лесом", 10.0) * 1.02)
    assert made > 0


@pytest.mark.skipif(not _FONTS_FETCHED, reason="the pinned fonts are not fetched on this machine")
def test_bold_measures_the_bold_face():
    assert measure.string_width("Ш", 10.0, bold=True) > measure.string_width("Ш", 10.0)


@pytest.mark.skipif(not _FONTS_FETCHED, reason="the pinned fonts are not fetched on this machine")
def test_a_wide_capital_beats_the_class_average():
    # The Cyrillic Щ is wider than the widest average of the letters: the
    # measured width says so, whatever a per-character average would claim.
    assert measure.string_width("ЩЩЩЩ", 10.0) > 4 * 10.0 * LETTER_MAX


def test_without_the_fonts_the_bound_is_the_fallback(tmp_path):
    empty = tmp_path / "fonts"
    empty.mkdir()
    with override_settings(TRAVELBOOK_FONT_ROOT=str(empty)):
        assert measure.string_width("Шли лесом", 10.0) is None
        assert measure._FONTS.get("regular") is None
        assert measure._FONTS.get("bold") is None
        assert measure.text_width("Шли лесом", 10.0) == 9 * LETTER_MAX * 10.0


@pytest.mark.skipif(not _FONTS_FETCHED, reason="the pinned fonts are not fetched on this machine")
def test_the_root_is_read_through_the_settings():
    # The fonts of the default root measure; an empty root named in the
    # settings does not -- the setting is what drives the measure. The
    # faces are cached per process, so a changed root re-reads the files.
    assert measure.string_width("Шли", 10.0) is not None
    empty = ROOT.parent / "nowhere"
    with override_settings(TRAVELBOOK_FONT_ROOT=str(empty)):
        measure._FONTS.clear()
        assert measure.string_width("Шли", 10.0) is None


def test_the_root_is_resolved_absolute():
    # A drive-relative value in the environment (``C:fonts`` on Windows)
    # stays relative in the settings; the measure resolves it, so a face
    # is always built from an absolute path.
    with override_settings(TRAVELBOOK_FONT_ROOT="C:fonts"):
        assert measure._root().is_absolute()


def test_an_uncovered_character_is_refused():
    for label in ("路线", "🚇"):
        with pytest.raises(Refusal) as raised:
            measure.string_width(label, 10.0)
        assert raised.value.code == "payload"
        assert "no glyph" in raised.value.message


def test_a_corrupt_font_file_is_refused(tmp_path):
    broken = tmp_path / "fonts"
    (broken / "lato").mkdir(parents=True)
    (broken / "lato" / "Lato-Regular.ttf").write_bytes(b"not a font")
    with override_settings(TRAVELBOOK_FONT_ROOT=str(broken)):
        with pytest.raises(Refusal) as raised:
            measure.string_width("Шли", 10.0)
        assert raised.value.code == "unreadable_source"


# -- the production system check ----------------------------------------------


def test_the_production_check_requires_both_faces(tmp_path):
    from travelbook.artwork.checks import font_measure

    empty = tmp_path / "fonts"
    empty.mkdir()
    with override_settings(TRAVELBOOK_FONT_ROOT=str(empty), SETTINGS_PROFILE="production"):
        errors = font_measure(None)
        assert [error.id for error in errors] == ["artwork.E001"]


def test_the_check_is_silent_outside_the_production_profile():
    # The test settings carry their own profile: the check gates on it, not
    # on the settings module's name.
    from django.conf import settings

    assert settings.SETTINGS_PROFILE != "production"
    from travelbook.artwork.checks import font_measure

    assert font_measure(None) == []


@pytest.mark.skipif(not _FONTS_FETCHED, reason="the pinned fonts are not fetched on this machine")
def test_the_check_yields_e001_when_only_the_bold_face_is_missing(tmp_path):
    import shutil

    from travelbook.artwork.checks import font_measure

    half = tmp_path / "fonts"
    (half / "lato").mkdir(parents=True)
    shutil.copyfile(ROOT / "lato" / "Lato-Regular.ttf", half / "lato" / "Lato-Regular.ttf")
    with override_settings(TRAVELBOOK_FONT_ROOT=str(half), SETTINGS_PROFILE="production"):
        errors = font_measure(None)
        assert [error.id for error in errors] == ["artwork.E001"]


def test_the_check_registry_runs_the_font_check(tmp_path):
    # Through the checks registry itself, not the function: drop the
    # ``register`` call in ``checks.py`` or the import in ``apps.py`` and
    # no run of the checks yields artwork.E001 under the production
    # profile with an empty root.
    from django.core.checks.registry import registry

    empty = tmp_path / "fonts"
    empty.mkdir()
    with override_settings(TRAVELBOOK_FONT_ROOT=str(empty), SETTINGS_PROFILE="production"):
        errors = registry.run_checks()
    assert "artwork.E001" in [error.id for error in errors]
