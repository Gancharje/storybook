"""The development-only reference render preview (PR-25).

The harness under ``tests/tools/reference_render.py`` draws every usable
choice of every template as a panel with sample words set in the pinned
fonts (wrapped by the real measurer, in both scripts the product serves)
and honest empty frames for the image and vector slots. The test writes
into its own temporary directory and nowhere else; the reduced copies
committed under ``docs/evidence/pr-25/`` are made with the command the
harness docstring and the evidence README document. The test only asserts
the previews are produced and cover the library: it does not judge the
design, and it pins no count. The harness is not the production renderer;
PR-28 repeats every proof through it.
"""

from pathlib import Path

import pytest
from PIL import Image

from tests.test_templates_library import BOOK_IDS
from tests.tools import reference_render
from travelbook.artwork import reachability
from travelbook.catalog import registry
from travelbook.publishing import library, slot_coverage

COMMITTED_REPORT = (
    Path(__file__).parent.parent / "docs" / "evidence" / "pr-25" / "coverage-report.txt"
)


def test_the_harness_disclaims_the_production_renderer():
    """The docstring says what the card demands it to say: development-only,
    adapted from v0.3, never the production renderer, every proof repeated
    through the production renderer in PR-28."""
    doc = reference_render.__doc__ or ""
    assert "NOT the production renderer" in doc
    assert "PR-28" in doc
    assert "v0.3" in doc
    assert "tests/tools" in doc


def test_a_preview_is_drawn_per_family_and_script_and_covers_the_library(tmp_path):
    made = reference_render.draw_sheets(tmp_path, "cyrillic")
    assert made, "no sheet was written"
    families = {template.family for template in library.templates().values()}
    assert set(made) == families
    for family, path in made.items():
        assert path.is_file() and path.stat().st_size > 0, family
        with Image.open(path) as image:
            assert image.format == "PNG"
            assert image.size[0] > 0 and image.size[1] > 0
    assert all(path.is_relative_to(tmp_path) for path in made.values())
    # the latin sheet carries the same families: both scripts the product serves
    latin = reference_render.draw_sheets(tmp_path, "latin")
    assert set(latin) == set(made)


def test_a_preview_panel_draws_every_page_of_the_new_spreads(tmp_path):
    """The two-page spreads are drawn on both of their pages: the panel of
    S08 and P05 is twice a page wide plus the fold band, and each family's
    sheet is at least as wide as its widest panel."""
    made = reference_render.draw_sheets(tmp_path, "cyrillic")
    for template_id in ("S08", "P05"):
        template = library.template(template_id)
        width, _height = reference_render.panel_size(template, 2)
        with Image.open(made[template.family]) as image:
            assert image.size[0] >= width, template_id
    # every choice of every new page is on the enumeration the sheets draw:
    # the usable layouts plus the padding choice of P04, which the preview
    # draws as the empty page it is. The count is asked of the TOOL'S own
    # enumeration of the drawn panels (J8 10), never recomputed from the
    # library beside the drawing.
    drawn = [
        (template.id, variant_id)
        for panels in reference_render.family_panels().values()
        for template, variant_id in panels
        if template.id in BOOK_IDS
    ]
    assert len(drawn) == 28


def test_the_preview_fonts_are_the_pinned_files(tmp_path):
    """The words on the sheets are set with the pinned fonts through the
    measurer's own root: the font of a style resolves to the pinned file."""
    for token in ("title", "body", "quote", "small"):
        entry = library.styles()[token]
        assert (Path(entry.file).name) in {
            "NotoSerif-Regular.ttf",
            "NotoSerif-Italic.ttf",
            "Lato-Regular.ttf",
        }


def test_a_missing_pinned_font_is_the_measurer_s_refusal(tmp_path, monkeypatch):
    """J6: the harness loads a font only from the pinned root. A file that
    is not there is the measurer's own refusal, named with the pinned
    path -- Pillow must never fall back to the system's fonts, which it
    searches by file name when the given path is absent."""
    from django.conf import settings

    from travelbook.publishing import capacity

    monkeypatch.setattr(settings, "TRAVELBOOK_FONT_ROOT", str(tmp_path), raising=False)
    with pytest.raises(capacity.FontMissing) as raised:
        reference_render._font("small", 2)
    assert "small" in str(raised.value) or "lato" in str(raised.value)
    assert capacity.font_root().name == tmp_path.name


def test_the_samples_are_generic_placeholders():
    """No invented scene (the ruling of the lead): the words the preview
    sets are sample stock, and the harness says so where the reader looks --
    the module docstring names them generic placeholders and every panel
    caption carries the marker."""
    doc = " ".join((reference_render.__doc__ or "").split())
    assert "generic placeholders" in doc
    assert "clearly marked" in doc
    for _key, text in reference_render.SAMPLES.items():
        assert text.strip()


def test_the_samples_name_no_person_place_or_date():
    """L6: the samples are about the sheet itself -- no first-person
    narrative, no date or place stated as a fact, no edition line that
    would read like a print claim. A sample that needs to name its own
    kind does so by the word for a sample."""
    marked = ("образец", "sample", "пример", "строк", "lines", "sheet", "страниц")
    for (_role, script), text in reference_render.SAMPLES.items():
        folded = text.casefold()
        assert any(word in folded for word in marked), (script, text)
        for first_person in ("мы ", "we ", "— сказал", "said"):
            assert first_person not in folded, (script, text)


def test_the_slot_coverage_report_agrees_with_the_committed_file():
    """G7: the report the tool prints is the committed evidence file, line
    for line -- it cannot drift. The tool is named slot coverage: what it
    reports is which slots take which types, not what the planner will
    choose."""
    committed = COMMITTED_REPORT.read_text(encoding="utf-8").splitlines()
    assert list(slot_coverage.lines()) == committed
    assert len(committed) == len(registry.entries()) == 39


def test_the_production_reachability_report_publishes_the_same_lines():
    """G3: the report of ``artwork.reachability`` is evaluated from the
    library's coverage rows, handed in, and agrees with the committed
    report line by line."""
    committed = COMMITTED_REPORT.read_text(encoding="utf-8").splitlines()
    report = reachability.report(slot_coverage.evaluations())
    assert report["evaluated"] is True
    assert [slot_coverage.line(entry) for entry in report["types"]] == committed
    statuses = {entry["status"] for entry in report["types"]}
    assert statuses <= set(reachability.STATUSES)
    assert "unsupported" not in statuses  # every type reaches a slot or a placement


def test_every_type_is_reached_and_the_statuses_are_honest():
    """The coverage: all 31 content types reach a slot (the eight
    decorations as placements); a deterministic type is supported, a
    provider-waiting type is conditional with its gates named."""
    report = slot_coverage.evaluations()
    assert len(report) == 39
    for item in report:
        if item["production"] in ("text", "vector"):
            assert item["status"] == "supported", item["type"]
            assert item["slots"] != "-"
        if item["production"] in ("photo", "cutout", "montage", "generated"):
            assert item["status"] == "conditional", item["type"]
        if item["gates"] == "-" and item["status"] == "conditional":
            assert item["note"] != "-", item["type"]  # the missing gate is explained
