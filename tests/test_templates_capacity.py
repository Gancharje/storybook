"""Text capacity: measured against the pinned fonts, deterministic, in
millimetres.

``fits`` and ``wrap`` measure every word through Pillow's ``ImageFont``
against the pinned font files of the repository (``tools/fetch_fonts.py``,
ADR-0004); their verdicts move with a changed font, a changed Pillow or a
changed scale, and this suite fails loudly then rather than printing a book
with different line breaks. ``capacity`` is the planning estimate: it
measures the average advance of the script's calibration sentence with the
slot's own face and leaves ``FILL_FACTOR`` of the line for the ragged lines
of a text of paragraphs, so a text of exactly its ``characters`` fits --
with paragraphs -- in every style token, in both scripts. A missing font
file is an error, never a fallback.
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

# The faces of the pinned style table that are set in Noto Serif: one
# exact-wrap tripwire per face (Z6).
NOTO_SERIF_REGULAR = "noto/NotoSerif-Regular.ttf"
NOTO_SERIF_ITALIC = "noto/NotoSerif-Italic.ttf"
WORD_OF_SCRIPT = {"latin": "wort", "cyrillic": "слово"}


def prose_of(script: str, count: int) -> str:
    """A text of paragraphs of exactly ``count`` characters: words of the
    script, a paragraph break every fifteen spaces, never a trailing one."""
    word = WORD_OF_SCRIPT[script]
    words = []
    total = 0
    while total < count + 1:
        words.append(word)
        total += len(word) + 1
    text = " ".join(words)
    if len(text) > count:
        text = text[:count]
        if text.endswith(" "):
            text = text[:-1] + word[0]
    if len(text) < count:
        text = text + word[: count - len(text)]
    broken = []
    spaces = 0
    for character in text:
        if character == " ":
            spaces += 1
            broken.append("\n" if spaces % 15 == 0 else character)
        else:
            broken.append(character)
    built = "".join(broken)
    assert len(built) == count
    return built


def test_a_60x40_slot_at_10pt_lato_holds_a_known_number_of_lines():
    estimate = capacity.capacity(SPEC, script="latin")
    assert estimate.lines == 8
    assert estimate.longest_line_mm == 60.0
    # the characters are the measured bound of this face, at the fill factor
    assert 0 < estimate.characters < 8 * SPEC.width_mm


def test_the_estimate_takes_the_language_into_account():
    """N3: the estimate is per script and per face, measured, times the
    fill factor -- a conservative estimate of the face it measures. The
    Cyrillic advance is wider than the Latin one on the same face."""
    latin = capacity.capacity(SPEC, script="latin")
    cyrillic = capacity.capacity(SPEC, script="cyrillic")
    assert (latin.lines, cyrillic.lines) == (8, 8)
    assert cyrillic.characters < latin.characters
    sentence = capacity.CALIBRATIONS["cyrillic"]
    root = str(capacity.font_root())
    font = capacity._font(SPEC.font_file, round(SPEC.size_pt * capacity.SCALE), root)
    average_mm = font.getlength(sentence) / capacity.SCALE * capacity.MM_PER_PT / len(sentence)
    assert cyrillic.characters <= int(
        8 * SPEC.width_mm / (average_mm * capacity.FILL_FACTOR) + 1e-9
    )


def test_the_fill_factor_and_the_calibrations_are_what_the_record_says():
    assert capacity.FILL_FACTOR == 1.4
    assert sorted(capacity.CALIBRATIONS) == ["cyrillic", "latin"]
    assert sorted(capacity.SCRIPT_OF_LANGUAGE) == ["en", "ru"]


def test_the_languages_of_the_book_map_to_scripts():
    """N3: the product's languages map to scripts in code; another
    language is refused."""
    assert capacity.script_of("ru") == "cyrillic"
    assert capacity.script_of("en") == "latin"
    with pytest.raises(ValueError, match="no language of the book"):
        capacity.script_of("de")


def test_an_unknown_script_is_refused():
    with pytest.raises(ValueError, match="no script"):
        capacity.capacity(SPEC, script="greek")


def largest_fitting(script: str, spec: capacity.TextSpec, estimate: int) -> int:
    """The longest text of the suite's prose family that sits in the slot:
    the family is walked downward from above the band until one fits."""
    ceiling = int(1.9 * estimate) + 24
    length = ceiling
    while length > estimate and capacity.fits(spec, prose_of(script, length)) != (True, None):
        length -= 1
    return length


def test_a_prose_text_planned_by_the_estimate_fits_and_the_band_holds():
    """N3 and Z6: the estimate is a band. For every token of the pinned
    style table (`library.styles()`, each token in its own face), in both
    scripts: the text built to the estimate's length fits this text, and
    the largest text of the family that fits stays inside the band --
    the estimate at the bottom, 1.6 times the estimate at the top."""
    for token, style in library.styles().items():
        for script in ("latin", "cyrillic"):
            spec = capacity.TextSpec(
                width_mm=60.0,
                height_mm=40.0,
                font_file=style.file,
                size_pt=style.pt,
                leading_pt=style.leading,
            )
            estimate = capacity.capacity(spec, script=script).characters
            assert estimate > 0, (token, script)
            assert capacity.fits(spec, prose_of(script, estimate)) == (True, None), (
                token,
                script,
            )
            largest = largest_fitting(script, spec, estimate)
            assert estimate <= largest <= int(1.6 * estimate) + 1, (token, script, largest)


def test_the_wrap_of_the_two_noto_faces_is_pinned():
    """Z6: one exact-wrap tripwire per Noto face -- a changed font, a
    changed Pillow or a changed scale moves these lines and the suite fails
    loudly rather than printing a book with other line breaks."""
    body = capacity.TextSpec(
        width_mm=60.0,
        height_mm=40.0,
        font_file=NOTO_SERIF_REGULAR,
        size_pt=11.0,
        leading_pt=16.0,
    )
    text = (
        "Первый абзац с несколькими словами стоит здесь. "
        "Второй абзац с некоторым числом слов. Третий."
    )
    assert capacity.wrap(body, text) == (
        "Первый абзац с несколькими",
        "словами стоит здесь. Второй",
        "абзац с некоторым числом",
        "слов. Третий.",
    )
    intro = capacity.TextSpec(
        width_mm=60.0,
        height_mm=40.0,
        font_file=NOTO_SERIF_ITALIC,
        size_pt=13.0,
        leading_pt=18.0,
    )
    assert capacity.wrap(intro, text) == (
        "Первый абзац с",
        "несколькими словами",
        "стоит здесь. Второй",
        "абзац с некоторым",
        "числом слов. Третий.",
    )


def test_the_estimate_doubles_when_the_slot_doubles():
    """Z6: two invariants that hold whatever the face: twice the width or
    twice the height, twice the characters (within one)."""
    for face, size, leading in (
        ("lato/Lato-Regular.ttf", 10.0, 14.0),
        (NOTO_SERIF_REGULAR, 11.0, 16.0),
    ):
        spec = dataclasses.replace(SPEC, font_file=face, size_pt=size, leading_pt=leading)
        doubled_width = dataclasses.replace(spec, width_mm=120.0)
        doubled_height = dataclasses.replace(spec, height_mm=80.0)
        for script in ("latin", "cyrillic"):
            base = capacity.capacity(spec, script=script).characters
            assert (
                abs(capacity.capacity(doubled_width, script=script).characters - 2 * base) <= 1
            ), (face, script)
            assert (
                abs(capacity.capacity(doubled_height, script=script).characters - 2 * base) <= 1
            ), (face, script)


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
    # the estimate measures the face too: without the file there is no
    # estimate and no verdict, only the refusal
    with pytest.raises(capacity.FontMissing) as raised:
        capacity.capacity(missing, script="cyrillic")
    assert "Lato-Missing.ttf" in str(raised.value)
    assert "TRAVELBOOK_FONT_ROOT" in str(raised.value)
    with pytest.raises(capacity.FontMissing):
        capacity.fits(missing, "одним словом больше")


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
    # the message names no path of the machine (L-f)
    assert str(tmp_path) not in str(raised.value)


def test_a_crlf_break_costs_the_line_it_costs_in_print():
    assert capacity.wrap(SPEC, "Первый.\r\nВторой.") == ("Первый.", "Второй.")
    assert capacity.fits(SPEC, "Первый.\r\nВторой.") == capacity.fits(SPEC, "Первый.\nВторой.")


def test_a_no_break_space_is_carried_literally_and_is_no_break():
    """spec/04 says the text is preserved literally (L-h of the third
    review): the wrapper neither breaks at a no-break space nor rewrites it
    to a plain space, and CRLF is one break, not two."""
    (line,) = capacity.wrap(SPEC, "слово\u00a0ещё")
    assert line == "слово\u00a0ещё"
    assert capacity.fits(SPEC, "слово\u00a0ещё") == (True, None)
    assert capacity.wrap(SPEC, "Первый.\r\nВторой.") == ("Первый.", "Второй.")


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


def test_an_estimate_of_a_library_slot_uses_its_style_token():
    """N3: the estimate measures the slot's own face -- the `cap` slot of
    V00 is set in Noto Serif, not in the Lato the old single advance came
    from."""
    slot = library.template("V00").slot("cap")
    spec = library.text_spec(slot, "body")
    assert (spec.width_mm, spec.height_mm) == (152.0, 36.0)
    assert spec.font_file == "noto/NotoSerif-Regular.ttf"
    assert (spec.size_pt, spec.leading_pt) == (11.0, 16.0)
    latin = capacity.capacity(spec, script="latin")
    cyrillic = capacity.capacity(spec, script="cyrillic")
    assert latin.lines == cyrillic.lines == 6
    assert 0 < cyrillic.characters < latin.characters


def test_a_caption_slot_is_estimated_in_the_pinned_lato():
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
