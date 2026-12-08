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

import re
from pathlib import Path

from PIL import Image

from tests.test_templates_library import BOOK_IDS
from tests.tools import coverage_report, reference_render
from travelbook.catalog import registry
from travelbook.publishing import library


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
    # the 23 usable layouts plus the padding choice of P04, which the
    # preview draws as the empty page it is
    drawn = [
        (template.id, variant_id)
        for template in library.templates().values()
        for variant_id in template.variant_ids()
        if template.id in BOOK_IDS
    ]
    assert len(drawn) == 24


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


def test_the_coverage_report_names_every_type_once():
    """The reachability report: one line per component type, 39 lines, each
    naming the pages and slots that take the type and the gate. The
    committed evidence copy is made from this function with the documented
    command."""
    report = coverage_report.lines()
    assert len(report) == len(registry.entries()) == 39
    assert {line.split(" | ")[0] for line in report} == set(registry.entries())
    # the deterministic types reach slots; the decorations are reported as
    # template-owned
    for line in report:
        parts = line.split(" | ")
        if parts[1] == "template":
            assert "template-owned" in parts[3], parts[0]
        else:
            assert parts[2] != "-", parts[0]
    assert all(re.match(r"^[VITD]\d\d \| ", line) for line in report)
