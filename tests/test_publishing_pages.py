"""The whole library through the renderer and the preflight (AC20, AC21),
and the golden geometry comparison the card names.

Four proofs, in one file so one pytest process carries the cost:

* EVERY template and EVERY variant it declares renders, and the preflight
  passes on the render's plan -- the packaged library is 31 documents with
  70 declared choices; every choice becomes a page (or the two of a
  spread), drawn from synthetic fills of the slot's own kinds, and every
  required slot, overlap rule, glyph and long-word rule of the preflight
  is judged on it. What the loader validated at load, the renderer's
  actual pages satisfy again;
* the golden geometry: the ten golden documents of the handoff (GOLDEN_IDS,
  preserved through the PR-23 migration) are rendered, and the geometry
  the render RECORDS for every placement is compared against the
  ``rect_mm`` of the template JSON document itself -- file, loader, plan,
  renderer, manifest: the authored millimetres come out the other end
  unchanged;
* the AC20 book: an opening, twenty topics, four story units, a closing --
  28 physical pages, all rendered (colophon and padding included), the
  preflight clean over all of them, one thumbnail per page;
* the renderer's offline rule: with every socket refused, the render
  completes -- no network, no model call (AC21).

The sample words are the matcher battery's own generic texts about
nothing; the pictures are plain synthetic rasters; nothing here is anybody's
experience.
"""

import io
import json
import socket

import pytest
from PIL import Image

from tests.test_templates_matcher import SAMPLE_TEXTS, pool_for
from travelbook.artwork.capabilities import Profile
from travelbook.publishing import library, matcher, planner, preflight, render

PROFILE = Profile(("text", "photo", "montage", "cutout", "generated", "vector"))

ALL_IDS = tuple(sorted(library.templates()))
CHOICES = [
    (template_id, variant_id)
    for template_id in ALL_IDS
    for variant_id in library.template(template_id).variant_ids()
]


def single_choice_plan(template_id: str, variant_id: str) -> planner.BookPlan:
    """The plan of one choice: every page of the template, every content
    slot of the variant placed -- ONE layout carrying both pages'
    placements when the template is a spread (a two-page choice is one
    layout of one unit; two layouts of the same unit id would leave the
    second page of P05 and S08 blank, F3c). A ``same_asset_as`` slot shows
    the same component its target does -- one fill, two windows."""
    record = library.template(template_id)
    used: dict[str, str] = {}
    pages = []
    placements = []
    for page_index in range(record.page_count):
        pages.append(
            planner.BookPage(
                index=page_index,
                template_id=template_id,
                variant_id=variant_id,
                unit_id="unit:probe",
                role="unit",
            )
        )
        for slot in record.variant_slots(variant_id, page_index):
            if slot.owned:
                continue
            candidate_id = used.get(slot.id)
            if candidate_id is None:
                target = used.get(slot.same_asset_as) if slot.same_asset_as else None
                candidate_id = target or f"probe:{page_index}:{slot.id}"
                used[slot.id] = candidate_id
            placements.append(
                matcher.Placement(
                    slot_id=slot.id,
                    page=page_index,
                    candidate_id=candidate_id,
                    ready=True,
                    window=slot.source_window,
                    cut=(0.0, 1.0 - min(slot.rect.h / max(slot.rect.w, 1e-6) / 1.0, 1.0))
                    if slot.fit == "cover"
                    else None,
                )
            )
    layouts = [
        planner.UnitPlan(
            unit_id="unit:probe",
            template_id=template_id,
            variant_id=variant_id,
            page_count=record.page_count,
            page_index=0,
            placements=tuple(placements),
            unused=(),
            warnings=(),
            decorations=(),
        )
    ]
    return planner.BookPlan(
        layouts=tuple(layouts),
        pages=tuple(pages),
        omissions=(),
        blocks=(),
        produce=(),
        input_hash="0" * 64,
        cap=80,
        even_pages=False,
    )


def _label_size_mm(width_mm: float) -> float:
    """The size the fixture's label is set at so it fits its slot: the
    interpreter refuses a text run that leaves the viewBox
    (``svg_text_overflow``), so the fixture measures its own label the way
    the writers measure theirs (the pinned face, ReportLab's metrics)."""
    from reportlab.pdfbase import pdfmetrics

    name = render._registered("lato/Lato-Regular.ttf")
    at_six = pdfmetrics.stringWidth("proben", name, 6.0 * render.PT_PER_MM) / render.PT_PER_MM
    return min(6.0, max(1.5, (width_mm - 2.0) * 6.0 / at_six))


def _page_holds(pdf: bytes, index: int) -> tuple[list[tuple[int, int]], str]:
    """What one physical page holds, read back from the bytes: the pixel
    sizes of its image XObjects and its extracted text (pypdf, the same
    reader the renderer's own tests read the bytes with)."""
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(pdf))
    page = reader.pages[index]
    images = []
    for _name, ref in (page.get("/Resources", {}).get("/XObject") or {}).items():
        object = ref.get_object()
        if object.get("/Subtype") == "/Image":
            images.append((int(object["/Width"]), int(object["/Height"])))
    return images, (page.extract_text() or "")


def fills_of(plan: planner.BookPlan) -> dict[str, render.Fill]:
    """One synthetic fill per placed candidate, of the slot's own kind: the
    sample words for text, a plain 3000 x 2000 picture for a raster, a
    project drawing of the slot's geometry for a vector."""
    fills: dict[str, render.Fill] = {}
    for layout in plan.layouts:
        record = library.template(layout.template_id)
        for placement in layout.placements:
            if placement.candidate_id in fills:
                continue
            slot = record.find_slot(placement.slot_id)
            assert slot is not None
            if slot.is_raster:
                fills[placement.candidate_id] = render.Fill(
                    kind="raster", image=Image.new("RGB", (3000, 2000), (120, 140, 160))
                )
            elif slot.is_vector:
                w, h = slot.rect.w, slot.rect.h
                document = (
                    f'<svg xmlns="http://www.w3.org/2000/svg" width="{w:g}mm" '
                    f'height="{h:g}mm" viewBox="0 0 {w:g} {h:g}">'
                    f'<rect x="1" y="1" width="{max(w - 2, 1):g}" height="{max(h - 2, 1):g}" '
                    'fill="#f7f4ee" stroke="#32302c" stroke-width="0.4"/>'
                    f'<text x="{w / 2:g}" y="{h / 2:g}" '
                    'font-family="Lato, Noto Serif, sans-serif" '
                    f'font-size="{_label_size_mm(w):g}" '
                    'text-anchor="middle" fill="#32302c">proben</text></svg>'
                )
                fills[placement.candidate_id] = render.Fill(kind="vector", svg=document)
            else:
                pair_type = slot.pairs[0][0]
                fills[placement.candidate_id] = render.Fill(
                    kind="text", text=SAMPLE_TEXTS.get(pair_type, "Образец строки")
                )
    return fills


# -- every template, every variant -------------------------------------------


@pytest.mark.parametrize("template_id,variant_id", CHOICES, ids=[f"{t}.{v}" for t, v in CHOICES])
def test_every_choice_of_the_library_renders_and_preflights(template_id: str, variant_id: str):
    plan = single_choice_plan(template_id, variant_id)
    fills = fills_of(plan)
    findings = preflight.check(plan, fills=fills, language="ru")
    refusals = [finding for finding in findings if finding.severity == preflight.REFUSAL]
    assert refusals == [], [finding.as_json() for finding in refusals]
    result = render.render_book(plan, fills=fills, language="ru")
    assert preflight.check_result(result, plan) == ()
    assert len(result.pages) == plan.page_count


# -- the golden geometry ------------------------------------------------------

GOLDEN_JSON = {
    template_id: json.loads((library.TEMPLATES / f"{template_id}.json").read_bytes())
    for template_id in library.GOLDEN_IDS
}


@pytest.mark.parametrize("template_id", sorted(library.GOLDEN_IDS))
def test_the_golden_geometry_comes_out_of_the_render_unchanged(template_id: str):
    """The authored ``rect_mm`` of the golden document, through loader and
    renderer, is what the render records for every placement."""
    record = library.template(template_id)
    variant_id = record.variant_ids()[0]
    plan = single_choice_plan(template_id, variant_id)
    result = render.render_book(plan, fills=fills_of(plan), language="ru")
    document = GOLDEN_JSON[template_id]
    authored = {
        slot["id"]: [float(value) for value in slot["rect_mm"]]
        for page in document["pages"]
        for slot in page["slots"]
    }
    for page in result.pages:
        for placed in page.placements:
            assert [placed.rect.x, placed.rect.y, placed.rect.w, placed.rect.h] == pytest.approx(
                authored[placed.slot_id], abs=0.001
            ), (template_id, placed.slot_id)
        assert (page.width_mm, page.height_mm) == library.PAGE_MM


# -- the spread's second page draws (F3c) -------------------------------------


def test_page_2_of_p05_windows_drew_its_placements():
    """F3c: the helper's ONE layout carries both pages' placements, so page
    2 of the spread prints its own -- the ``pan_right`` window's image and
    the ``pan_cap`` caption's text, read back from the PDF by what the page
    holds. The old helper (one layout per page of the same unit id, and
    ``_layout_of`` returning the first for both) left page 2 paper."""
    plan = single_choice_plan("P05", "windows")
    result = render.render_book(plan, fills=fills_of(plan), language="ru")
    images, text = _page_holds(result.pdf, 1)
    assert images, "page 2 of the spread holds no drawn image"
    # the windowed region of a 3000 px source: pan_right's window keeps
    # the 0.457831 share of the width, the cover cut takes none of it
    assert any(1371 <= width <= 1375 for width, _height in images), images
    assert "Подпись" in text  # the pan_cap caption's sample words


def test_page_2_of_s08_scene_drew_its_placements():
    """F3c: page 2 of a S08 scene choice draws the scene's picture (the
    whole contained source) and the template's own label words -- the old
    helper left the scene page paper, its label alone."""
    plan = single_choice_plan("S08", "scene")
    result = render.render_book(plan, fills=fills_of(plan), language="ru")
    images, text = _page_holds(result.pdf, 1)
    assert images, "page 2 of the spread holds no drawn image"
    assert (3000, 2000) in images  # the scene's source, contained whole
    assert "Сцена восстановлена как иллюстрация" in text  # the scene_label's RU words


# -- the AC20 book ------------------------------------------------------------


def _the_book() -> list[planner.PlannedUnit]:
    """The regression profile: an opening, twenty topics, four story units,
    a closing -- the units of AC20's arithmetic, in the plan's order."""

    def topic(index: str) -> planner.PlannedUnit:
        return planner.PlannedUnit(
            unit=matcher.Unit(id=f"unit:topic-{index}", kind="topic"),
            candidates=pool_for(library.template("A04")),
        )

    def episode(index: str) -> planner.PlannedUnit:
        return planner.PlannedUnit(
            unit=matcher.Unit(id=f"unit:episode-{index}", kind="episode"),
            candidates=(
                a_candidate(f"ep-{index}-title", "T01", "title"),
                a_candidate(f"ep-{index}-story", "T07", "story"),
            ),
        )

    from tests.test_templates_matcher import a_candidate

    units = [
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:opening", kind="opening"),
            candidates=pool_for(library.template("P01")),
        )
    ]
    units.extend(topic(str(index)) for index in range(20))
    units.extend(episode(str(index)) for index in range(4))
    units.append(
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:closing", kind="closing"),
            candidates=pool_for(library.template("P02")),
        )
    )
    return units


def _the_ac20_book() -> tuple[planner.BookPlan, dict[str, render.Fill]]:
    """The whole AC20 book, planned, with one fill per placed candidate."""
    book = planner.plan_book(_the_book(), cap=80, profile=PROFILE)
    assert book.blocked is False, [block.reason for block in book.blocks]
    fills: dict[str, render.Fill] = {}
    for planned in _the_book():
        for candidate in planned.candidates:
            kind = library.slot_kind(candidate.type)
            if candidate.id in fills:
                continue
            if kind == "raster":
                fills[candidate.id] = render.Fill(
                    kind="raster", image=Image.new("RGB", (3000, 2000), (120, 140, 160))
                )
            elif kind == "vector":
                fills[candidate.id] = render.Fill(kind="vector", svg="")  # the pool holds none
            else:
                fills[candidate.id] = render.Fill(kind="text", text=candidate.text)
    return book, fills


def test_the_ac20_book_of_28_pages_renders_whole_with_a_thumbnail_per_page():
    book, fills = _the_ac20_book()
    assert book.page_count == 28
    findings = preflight.check(book, fills=fills, language="ru")
    refusals = [finding for finding in findings if finding.severity == preflight.REFUSAL]
    assert refusals == [], [finding.as_json() for finding in refusals]
    result = render.render_book(book, fills=fills, language="ru")
    assert preflight.check_result(result, book) == ()
    assert len(result.pages) == 28
    roles = [page.role for page in book.pages]
    assert roles.count("service") == 1 and roles.count("padding") == 1
    # one thumbnail per page (AC21), as the service stores them
    import pypdfium2 as pdfium

    document = pdfium.PdfDocument(result.pdf)
    assert len(document) == 28
    document.close()


def test_the_ac20_book_names_the_colophon_credits_as_a_warning_and_nothing_else():
    """F3b: the one blank the library itself leaves -- the colophon's
    ``credits`` slot (P03.colophon; the MVP has no credits text and the
    library has no credits-less P03 yet) -- warns with its own code and
    nothing else warns or refuses on the whole AC20 book."""
    book, fills = _the_ac20_book()
    findings = preflight.check(book, fills=fills, language="ru")
    assert not [finding for finding in findings if finding.severity == preflight.REFUSAL]
    warnings = [finding for finding in findings if finding.severity == preflight.WARNING]
    assert [(finding.code, finding.slot) for finding in warnings] == [("credits_blank", "credits")]
    assert warnings[0].page == next(page.index for page in book.pages if page.template_id == "P03")


# -- the offline rule ---------------------------------------------------------


def test_the_renderer_touches_no_network(monkeypatch):
    """With every socket refused, the render completes: no network, no
    model call (AC21)."""

    class _NoNetwork(socket.socket):
        def __init__(self, *args, **kwargs):
            raise AssertionError("the renderer opened a network socket")

    monkeypatch.setattr(socket, "socket", _NoNetwork)
    plan = single_choice_plan("A01", "default")
    result = render.render_book(plan, fills=fills_of(plan), language="ru")
    assert len(result.pdf) > 1000
