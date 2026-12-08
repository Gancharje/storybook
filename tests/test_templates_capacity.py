"""Text capacity: measured against the pinned fonts, deterministic, in
millimetres.

The numbers pinned here were measured with the pinned Lato and Noto Serif
files (``tools/fetch_fonts.py``, ADR-0004) at Pillow 13; a changed font, a
changed Pillow or a changed scale moves them and this suite fails loudly
rather than printing a book with different line breaks. A missing font file
is an error, never a fallback.
"""

import dataclasses
from pathlib import Path

import pytest

from travelbook.publishing import capacity, library

# A 60 x 40 mm slot in 10 pt Lato Regular with a 14 pt leading.
SPEC = capacity.TextSpec(
    width_mm=60.0,
    height_mm=40.0,
    font_file="lato/Lato-Regular.ttf",
    size_pt=10.0,
    leading_pt=14.0,
)


def test_a_60x40_slot_at_10pt_lato_holds_a_known_number_of_lines():
    assert capacity.capacity(SPEC, script="latin") == capacity.Capacity(
        lines=8, characters=279, longest_line_mm=60.0
    )


def test_the_estimate_takes_the_language_into_account():
    """Ruling D: the estimate is per language, and a Cyrillic text planned
    against it does not overflow. Both advances come from this suite's own
    boundary: the pinned 279 characters of Latin and the forty words -- 239
    characters -- of the five-letter Cyrillic word that fit, while the
    forty-first does not."""
    latin = capacity.capacity(SPEC, script="latin")
    cyrillic = capacity.capacity(SPEC, script="cyrillic")
    assert (latin.lines, cyrillic.lines) == (8, 8)
    assert (latin.characters, cyrillic.characters) == (279, 239)
    assert cyrillic.characters < latin.characters
    # the boundary text is exactly the estimated length, and it fits
    boundary = " ".join(["слово"] * 40)
    assert len(boundary) == cyrillic.characters
    assert capacity.fits(SPEC, boundary) == (True, None)


def test_the_advance_constants_are_what_the_record_says():
    assert capacity.ADVANCES == {
        "latin": capacity.LATIN_ADVANCE_MM_PER_PT,
        "cyrillic": capacity.CYRILLIC_ADVANCE_MM_PER_PT,
    }
    assert capacity.LATIN_ADVANCE_MM_PER_PT == 480.0 / 279 / 10.0
    assert capacity.CYRILLIC_ADVANCE_MM_PER_PT == 480.0 / 239 / 10.0
    assert capacity.CYRILLIC_ADVANCE_MM_PER_PT > capacity.LATIN_ADVANCE_MM_PER_PT


def test_an_unknown_script_is_refused():
    with pytest.raises(ValueError, match="no script"):
        capacity.capacity(SPEC, script="greek")


def test_forty_words_fit_and_the_forty_first_does_not():
    fits = " ".join(["слово"] * 40)
    does_not = " ".join(["слово"] * 41)
    assert capacity.fits(SPEC, fits) == (True, None)
    assert capacity.fits(SPEC, does_not) == (False, "too_many_lines")


def test_a_text_twice_as_long_does_not_fit():
    text = " ".join(["Слово", "за", "словом,"] * 10)  # fits
    assert capacity.fits(SPEC, text) == (True, None)
    assert capacity.fits(SPEC, f"{text} {text}") == (False, "too_many_lines")


def test_a_word_wider_than_any_line_is_named():
    narrow = capacity.TextSpec(
        width_mm=30.0,
        height_mm=40.0,
        font_file="lato/Lato-Regular.ttf",
        size_pt=10.0,
        leading_pt=14.0,
    )
    assert capacity.fits(narrow, "электроэнцефалография") == (False, "word_too_wide")
    assert capacity.fits(narrow, " ".join(["слово"] * 40)) == (False, "too_many_lines")


def test_two_runs_give_the_same_numbers():
    first = capacity.capacity(SPEC, script="latin")
    second = capacity.capacity(dataclasses.replace(SPEC), script="latin")
    assert first == second
    text = " ".join(["слово"] * 40)
    assert capacity.wrap(SPEC, text) == capacity.wrap(SPEC, text)
    assert capacity.fits(SPEC, text) == capacity.fits(SPEC, text)


def test_the_leading_sets_how_many_lines_a_height_holds():
    doubled_leading = dataclasses.replace(SPEC, leading_pt=28.0)
    assert capacity.capacity(doubled_leading, script="latin").lines == 4
    assert capacity.capacity(SPEC, script="latin").lines == 8


def test_an_empty_text_fits_and_blank_text_fits():
    assert capacity.fits(SPEC, "") == (True, None)
    assert capacity.fits(SPEC, "   ") == (True, None)


def test_a_missing_font_file_is_an_error_never_a_fallback():
    missing = capacity.TextSpec(
        width_mm=60.0,
        height_mm=40.0,
        font_file="lato/Lato-Missing.ttf",
        size_pt=10.0,
        leading_pt=14.0,
    )
    # the estimate needs no font; what fits is measured, and that raises
    assert capacity.capacity(missing, script="cyrillic") == capacity.Capacity(
        lines=8, characters=239, longest_line_mm=60.0
    )
    with pytest.raises(capacity.FontMissing) as raised:
        capacity.fits(missing, "одним словом больше")
    assert "Lato-Missing.ttf" in str(raised.value)
    assert "TRAVELBOOK_FONT_ROOT" in str(raised.value)


def test_the_font_root_is_the_setting_the_environment_reaches():
    from django.conf import settings

    assert capacity.font_root() == Path(settings.TRAVELBOOK_FONT_ROOT)
    assert capacity.font_root().name == ".fonts"


def test_a_present_but_corrupt_font_file_is_an_error(tmp_path, monkeypatch):
    """Found by the second independent review (L7): a file that is there but
    is not a font was an opaque Pillow error. It is the same refusal as a
    missing file."""
    from django.conf import settings

    monkeypatch.setattr(settings, "TRAVELBOOK_FONT_ROOT", str(tmp_path), raising=False)
    broken = tmp_path / "lato" / "Lato-Corrupt.ttf"
    broken.parent.mkdir()
    broken.write_bytes(b"these bytes are not a font")
    corrupt = dataclasses.replace(SPEC, font_file="lato/Lato-Corrupt.ttf")
    with pytest.raises(capacity.FontMissing) as raised:
        capacity.fits(corrupt, "Слово за словом")
    assert "Lato-Corrupt.ttf" in str(raised.value)
    assert "cannot be read" in str(raised.value)


def test_a_crlf_break_costs_the_line_it_costs_in_print():
    assert capacity.wrap(SPEC, "Первый.\r\nВторой.") == ("Первый.", "Второй.")
    assert capacity.fits(SPEC, "Первый.\r\nВторой.") == capacity.fits(SPEC, "Первый.\nВторой.")


def test_a_no_break_space_runs_as_a_space():
    assert capacity.wrap(SPEC, "слово\u00a0ещё") == ("слово ещё",)
    assert capacity.fits(SPEC, "слово\u00a0ещё") == (True, None)


def test_an_alignment_is_carried_and_an_unknown_one_is_refused():
    justified = capacity.TextSpec(
        width_mm=60.0,
        height_mm=40.0,
        font_file="lato/Lato-Regular.ttf",
        size_pt=10.0,
        leading_pt=14.0,
        alignment="justify",
    )
    assert justified.alignment == "justify"
    with pytest.raises(ValueError, match="alignment"):
        capacity.TextSpec(
            width_mm=60.0,
            height_mm=40.0,
            font_file="lato/Lato-Regular.ttf",
            size_pt=10.0,
            leading_pt=14.0,
            alignment="diagonal",
        )


def test_a_nonpositive_rect_or_type_size_is_refused():
    with pytest.raises(ValueError, match="positive"):
        capacity.TextSpec(
            width_mm=0,
            height_mm=40.0,
            font_file="lato/Lato-Regular.ttf",
            size_pt=10.0,
            leading_pt=14.0,
        )
    with pytest.raises(ValueError, match="positive"):
        capacity.TextSpec(
            width_mm=60.0,
            height_mm=40.0,
            font_file="lato/Lato-Regular.ttf",
            size_pt=-10.0,
            leading_pt=14.0,
        )


def test_a_library_slot_is_measured_through_its_style_token():
    slot = library.template("V00").slot("cap")
    spec = library.text_spec(slot, "body")
    assert (spec.width_mm, spec.height_mm) == (152.0, 36.0)
    assert spec.font_file == "noto/NotoSerif-Regular.ttf"
    assert (spec.size_pt, spec.leading_pt) == (11.0, 16.0)
    # the estimate moved with ruling D: six lines of 152 mm at the Latin
    # advance stand for 481 characters, no longer the 447 the old slot-font
    # measurement of the mixed calibration sentence gave; fits() decides
    assert capacity.capacity(spec, script="latin") == capacity.Capacity(
        lines=6, characters=481, longest_line_mm=152.0
    )


def test_a_caption_slot_is_measured_in_the_pinned_lato():
    slot = library.template("S02").slot("context_label")
    spec = library.text_spec(slot, "caption")
    assert spec.font_file == "lato/Lato-Regular.ttf"
    assert spec.size_pt == 9.5
    assert capacity.capacity(spec, script="latin").lines == 3


def test_paragraph_breaks_cost_the_lines_they_will_cost_in_print():
    three = "Первый абзац с несколькими словами стоит здесь.\nВторой.\nТретий."
    assert capacity.wrap(SPEC, three) == (
        "Первый абзац с несколькими",
        "словами стоит здесь.",
        "Второй.",
        "Третий.",
    )
    assert capacity.fits(SPEC, three) == (True, None)
    # the same words without the breaks fill fewer lines
    assert len(capacity.wrap(SPEC, three.replace("\n", " "))) == 3


def test_blank_lines_stay_lines():
    assert capacity.wrap(SPEC, "x\n\ny") == ("x", "", "y")
    assert capacity.wrap(SPEC, "x y") == ("x y",)
    assert capacity.wrap(SPEC, "Второй.\n") == ("Второй.", "")
    text = "\n".join(
        ["Первый абзац с несколькими словами стоит здесь."]
        + ["Ещё один абзац с некоторым числом слов."] * 7
    )
    assert len(capacity.wrap(SPEC, text)) == 16
    assert capacity.fits(SPEC, text) == (False, "too_many_lines")


def test_the_measurer_reports_millimetres_from_points():
    assert round(capacity.MM_PER_PT, 6) == round(25.4 / 72, 6)
    widest = capacity.capacity(SPEC, script="latin").longest_line_mm
    assert widest == SPEC.width_mm
