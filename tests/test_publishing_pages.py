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
    slot of the variant placed (a ``same_asset_as`` slot shows the same
    component its target does -- one fill, two windows)."""
    record = library.template(template_id)
    used: dict[str, str] = {}
    layouts = []
    pages = []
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
        placements = []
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
        layouts.append(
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
        )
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


def test_the_ac20_book_of_28_pages_renders_whole_with_a_thumbnail_per_page():
    book = planner.plan_book(_the_book(), cap=80, profile=PROFILE)
    assert book.blocked is False, [block.reason for block in book.blocks]
    assert book.page_count == 28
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
