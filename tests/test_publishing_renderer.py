"""The renderer of PR-28: the plan becomes the book's PDF, twice the same
bytes, and what the card demands of the bytes holds.

F4, F5 and F7 live here too: a crop geometry outside its unit is
``crop_invalid`` (or a bare PIL ValueError today), the cover crop is drawn
centred and the manifest records it, the ppi of a picture is counted over
what is drawn -- after the crop, in the drawn orientation -- and a refusal
of the render reaches the runner by name (F7): the service turns every
render-time refusal -- the renderer's own, the SVG interpreter's, a stored
file that cannot be decoded -- into an ``ApiError`` that carries its code,
422, not retried, so the job ends failed with the code in its failure.

What is pinned here, one test each:

* the determinism the card asks for (``the same plan renders
  byte-for-byte the same twice``): two renders of one plan and its fills
  are equal, byte for byte -- and a changed text changes the bytes;
* the PDF is a real one: the page count and the page size of the proof
  page (180 x 240 mm) are read back from the bytes with pypdf, the RU text
  and the EN text are extracted from them, and every font the content
  streams set text with is an embedded TrueType subset (``FontFile2``);
* the glyph rule: a character the pinned face carries no glyph for is a
  ``missing_glyph`` refusal, never a blank box;
* the long words: a word wider than its slot is ``word_too_wide``, a text
  needing more lines than the slot holds is ``too_many_lines`` -- refused,
  never shrunk, never clipped;
* the rasters: a ``cover`` crop of the placement's own shares draws the
  cropped region (read back from the PDF's image objects), a ``contain``
  draw keeps the whole source, a ``source_window`` shows the window's
  region;
* the vectors: a project SVG draws (its text is extracted from the page),
  and a document that is not the writer's own subset is refused by name;
* the ACTUAL pages: the colophon and the padding page draw (the stamp's
  word in the book's language among the extracted text), the template's
  label speaks the book's language, and no source id is printed on the
  page.
"""

import dataclasses
import hashlib
import io
import re
from pathlib import Path

import pytest
from PIL import Image
from pypdf import PdfReader

from tests.test_publishing_render_service import finished_world, settings_private
from tests.test_templates_matcher import SAMPLE_TEXTS, a_candidate, pool_for
from travelbook.artwork.capabilities import Profile
from travelbook.core.errors import ApiError
from travelbook.jobs import tasks
from travelbook.jobs.models import Job, Status
from travelbook.publishing import library, matcher, planner, preflight, render, service, svgdraw
from travelbook.publishing.models import BookRender

PROFILE = Profile(("text", "photo", "montage", "cutout", "generated", "vector"))

MM_PT = 72.0 / 25.4
PAGE_W_PT = 180.0 * MM_PT
PAGE_H_PT = 240.0 * MM_PT

SVG_DOC = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="60mm" height="30mm" viewBox="0 0 60 30">'
    '<rect x="1" y="1" width="58" height="28" fill="#f7f4ee" stroke="#32302c" stroke-width="0.4"/>'
    '<path d="M5 15 H20 a3 3 0 1 0 -3 -5" fill="none" stroke="#a4553c" stroke-width="0.6"/>'
    '<text x="30" y="18" font-family="Lato, Noto Serif, sans-serif" font-size="6" '
    'text-anchor="middle" fill="#32302c">proben</text></svg>'
)


def whole_book(*units: planner.PlannedUnit) -> tuple[planner.BookPlan, dict[str, tuple]]:
    """The units asked, wrapped into a whole book -- the plan needs exactly
    one opening and one closing (AC20), and the pages they order are part
    of what any render must draw. Returns the plan and the pools of every
    unit, so fills can read the candidates' texts."""
    pools: dict[str, tuple] = {}
    opening = pool_for(library.template("P01"))
    closing = pool_for(library.template("P02"))
    pools["unit:opening"] = opening
    for unit in units:
        pools[unit.unit.id] = unit.candidates
    pools["unit:closing"] = closing
    book = planner.plan_book(
        [
            planner.PlannedUnit(
                unit=matcher.Unit(id="unit:opening", kind="opening"), candidates=opening
            ),
            *units,
            planner.PlannedUnit(
                unit=matcher.Unit(id="unit:closing", kind="closing"), candidates=closing
            ),
        ],
        cap=80,
        profile=PROFILE,
    )
    assert book.blocked is False, [block.reason for block in book.blocks]
    return book, pools


def svg_of(slot: library.Slot) -> str:
    """A project drawing of the slot's own geometry, one labelled card."""
    w, h = slot.rect.w, slot.rect.h
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w:g}mm" height="{h:g}mm" '
        f'viewBox="0 0 {w:g} {h:g}">'
        '<rect x="1" y="1" width="'
        f"{max(w - 2, 1):g}"
        '" height="'
        f"{max(h - 2, 1):g}"
        '" fill="#f7f4ee" stroke="#32302c" stroke-width="0.4"/>'
        f'<text x="{w / 2:g}" y="{h / 2:g}" font-family="Lato, Noto Serif, sans-serif" '
        'font-size="6" text-anchor="middle" fill="#32302c">proben</text></svg>'
    )


def fills_for(book: planner.BookPlan, pools: dict, *, image_px=(3000, 2000)) -> dict:
    """Every placed candidate's content: the sample text for a text type,
    a plain picture for a raster, a drawing of the slot's own geometry for
    a vector."""
    candidates = {candidate.id: candidate for pool in pools.values() for candidate in pool}
    fills = {}
    for layout in book.layouts:
        template = library.template(layout.template_id)
        for placement in layout.placements:
            if placement.candidate_id in fills:
                continue
            slot = template.find_slot(placement.slot_id)
            assert slot is not None
            if slot.is_raster:
                fills[placement.candidate_id] = render.Fill(
                    kind="raster", image=Image.new("RGB", image_px, (120, 140, 160))
                )
            elif slot.is_vector:
                fills[placement.candidate_id] = render.Fill(kind="vector", svg=svg_of(slot))
            else:
                fills[placement.candidate_id] = render.Fill(
                    kind="text", text=candidates[placement.candidate_id].text
                )
    return fills


def invoked_fonts(pdf: bytes) -> dict:
    """The fonts the content streams SET TEXT with: name -> whether the
    resource is an embedded TrueType subset. ReportLab lists the default
    Helvetica in the page resources and opens each page with its ``Tf``,
    whether it draws with it or not; what counts is a text-showing operator
    under the font."""
    reader = PdfReader(io.BytesIO(pdf))
    found = {}
    for page in reader.pages:
        data = page.get_contents().get_data().decode("latin-1")
        resources = page["/Resources"]["/Font"]
        current = None
        used: set[str] = set()
        pattern = r"/(F\d+(?:\+\d+)?)\s+[\d.]+\s+Tf|(\((?:[^()\\]|\\.)*\)\s*Tj|TJ)"
        for match in re.finditer(pattern, data):
            if match.group(1):
                current = match.group(1)
            elif current:
                used.add(current)
        for name in used:
            font = resources[f"/{name}"].get_object()
            descriptor = font.get("/FontDescriptor")
            found[name] = (
                str(font.get("/Subtype")) == "/TrueType"
                and descriptor is not None
                and "/FontFile2" in descriptor
            )
    return found


def drawn_images(pdf: bytes) -> list[dict]:
    """The image objects of the pages, with their pixel sizes."""
    reader = PdfReader(io.BytesIO(pdf))
    found = []
    for page in reader.pages:
        resources = page.get("/Resources", {})
        for _name, ref in (resources.get("/XObject") or {}).items():
            image = ref.get_object()
            if image.get("/Subtype") == "/Image":
                found.append({key: int(image[key]) for key in ("/Width", "/Height")})
    return found


# -- determinism -------------------------------------------------------------


def test_two_renders_of_one_plan_are_the_same_bytes():
    book, pools = whole_book(
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:story", kind="episode"),
            candidates=pool_for(library.template("S04")),
        )
    )
    fills = fills_for(book, pools)
    first = render.render_book(book, fills=fills, language="ru")
    second = render.render_book(book, fills=fills, language="ru")
    assert first.pdf == second.pdf
    assert len(first.pdf) > 1000


def test_a_changed_text_changes_the_bytes():
    book, pools = whole_book(
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:story", kind="episode"),
            candidates=pool_for(library.template("S04")),
        )
    )
    fills = fills_for(book, pools)
    plain = render.render_book(book, fills=fills, language="ru")
    changed = dict(fills)
    for key, one in fills.items():
        if one.text is not None:
            changed[key] = render.Fill(kind="text", text=f"{one.text} ещё")
            break
    other = render.render_book(book, fills=changed, language="ru")
    assert other.pdf != plain.pdf


# -- the real PDF ------------------------------------------------------------


def test_the_pdf_holds_the_plan_s_pages_at_the_proof_size():
    book, pools = whole_book(
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:story", kind="episode"),
            candidates=pool_for(library.template("S04")),
        )
    )
    result = render.render_book(book, fills=fills_for(book, pools), language="ru")
    reader = PdfReader(io.BytesIO(result.pdf))
    assert len(reader.pages) == book.page_count
    for page in reader.pages:
        assert float(page.mediabox.width) == pytest.approx(PAGE_W_PT, abs=0.01)
        assert float(page.mediabox.height) == pytest.approx(PAGE_H_PT, abs=0.01)


def test_ru_and_en_text_are_extracted_from_the_bytes():
    book, pools = whole_book(
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:story", kind="episode"),
            candidates=pool_for(library.template("S04")),
        )
    )
    fills = fills_for(book, pools)
    russian = render.render_book(book, fills=fills, language="ru")
    reader = PdfReader(io.BytesIO(russian.pdf))
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "Заголовок" in text
    assert "История этой дороги" in text
    english = render.render_book(book, fills=fills, language="en")
    reader = PdfReader(io.BytesIO(english.pdf))
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "Journey" in text  # the stamp's EN word, a decoration of P03


def test_every_font_the_pages_set_text_with_is_an_embedded_subset():
    book, pools = whole_book(
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:story", kind="episode"),
            candidates=pool_for(library.template("S04")),
        )
    )
    result = render.render_book(book, fills=fills_for(book, pools), language="ru")
    fonts = invoked_fonts(result.pdf)
    assert fonts, "the pages set text"
    assert all(fonts.values()), fonts
    pinned = {
        "lato/Lato-Regular.ttf",
        "lato/Lato-Bold.ttf",
        "lato/Lato-Italic.ttf",
        "lato/Lato-BoldItalic.ttf",
        "noto/NotoSerif-Regular.ttf",
        "noto/NotoSerif-Bold.ttf",
        "noto/NotoSerif-Italic.ttf",
        "noto/NotoSerif-BoldItalic.ttf",
    }
    assert set(result.fonts) <= pinned


# -- the glyph rule and the long words ---------------------------------------


def a_story_book(doctor) -> tuple[planner.BookPlan, dict]:
    """The whole book of one story unit pinned to S04, with the story's own
    fill replaced by what ``doctor`` builds from the sample text."""
    unit = planner.PlannedUnit(
        unit=matcher.Unit(id="unit:story", kind="episode", preference=("S04",)),
        candidates=pool_for(library.template("S04")),
    )
    book, pools = whole_book(unit)
    fills = fills_for(book, pools)
    story = next(
        placement.candidate_id
        for layout in book.layouts
        if layout.unit_id == "unit:story"
        for placement in layout.placements
        if library.template(layout.template_id).find_slot(placement.slot_id).id == "story"
    )
    fills[story] = doctor(fills[story].text)
    return book, fills


def test_a_missing_glyph_is_a_refusal_never_a_blank_box():
    book, fills = a_story_book(lambda text: render.Fill(kind="text", text=f"{text} 中"))
    with pytest.raises(render.RenderRefusal) as caught:
        render.render_book(book, fills=fills, language="ru")
    assert caught.value.code == "missing_glyph"


def test_a_word_wider_than_its_box_is_refused_not_shrunk():
    book, fills = a_story_book(lambda _text: render.Fill(kind="text", text="Д" * 90))
    with pytest.raises(render.RenderRefusal) as caught:
        render.render_book(book, fills=fills, language="ru")
    assert caught.value.code == "word_too_wide"


def test_a_text_needing_more_lines_than_the_slot_holds_is_refused():
    book, fills = a_story_book(
        lambda _text: render.Fill(kind="text", text=" ".join(["слово слово слово"] * 120))
    )
    with pytest.raises(render.RenderRefusal) as caught:
        render.render_book(book, fills=fills, language="ru")
    assert caught.value.code == "too_many_lines"


# -- the rasters -------------------------------------------------------------


def a_hero_book() -> tuple[planner.BookPlan, dict[str, tuple]]:
    """A book whose topic unit carries the A-family pool: the hero's cover
    crop is a placement with its own cut."""
    return whole_book(
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:topic", kind="topic"),
            candidates=pool_for(library.template("A01")),
        )
    )


def test_cover_draws_the_placement_s_cut_region():
    book, pools = a_hero_book()
    layout = next(layout for layout in book.layouts if layout.unit_id == "unit:topic")
    hero_placement = next(
        p
        for p in layout.placements
        if library.template(layout.template_id).find_slot(p.slot_id).is_raster
        and p.slot_id == "hero"
    )
    assert hero_placement.cut is not None  # the matcher proved the crop
    fills = fills_for(book, pools)
    fills[hero_placement.candidate_id] = render.Fill(
        kind="raster", image=Image.new("RGB", (3000, 2000))
    )
    result = render.render_book(book, fills=fills, language="ru")
    drawn = drawn_images(result.pdf)
    # ``cut`` is what the crop takes away; the drawn region is the rest.
    expected_w = round(3000 * (1.0 - hero_placement.cut[0]))
    expected_h = round(2000 * (1.0 - hero_placement.cut[1]))
    assert any(
        image["/Width"] == pytest.approx(expected_w, abs=2)
        and image["/Height"] == pytest.approx(expected_h, abs=2)
        for image in drawn
    ), (drawn, hero_placement.cut)


def test_contain_keeps_the_whole_source():
    book, pools = a_hero_book()
    layout = next(layout for layout in book.layouts if layout.unit_id == "unit:topic")
    hero_placement = next(p for p in layout.placements if p.slot_id == "hero")
    fills = fills_for(book, pools)
    fills[hero_placement.candidate_id] = render.Fill(
        kind="raster", image=Image.new("RGB", (1200, 900)), fit="contain"
    )
    result = render.render_book(book, fills=fills, language="ru")
    drawn = drawn_images(result.pdf)
    assert any(image["/Width"] == 1200 and image["/Height"] == 900 for image in drawn)


def test_a_window_shows_the_window_s_region():
    panorama = a_candidate("pan-1", "V07", "scene")
    title = a_candidate("title-1", "T01", "title")
    caption = a_candidate("cap-1", "T03", "caption")
    story = a_candidate("story-1", "T07", "story")
    book, pools = whole_book(
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:spread", kind="episode", preference=("P05",)),
            candidates=(panorama, title, caption, story),
        )
    )
    layout = next(layout for layout in book.layouts if layout.unit_id == "unit:spread")
    windowed = [p for p in layout.placements if p.window is not None]
    assert windowed, "the spread's windows are placements of their own"
    fills = fills_for(book, pools)
    fills[panorama.id] = render.Fill(kind="raster", image=Image.new("RGB", (4000, 2000)))
    result = render.render_book(book, fills=fills, language="ru")
    drawn = drawn_images(result.pdf)
    expected_w = round(4000 * windowed[0].window[2] * (1.0 - windowed[0].cut[0]))
    assert any(image["/Width"] == pytest.approx(expected_w, abs=2) for image in drawn), drawn


# -- the crop's unit and its centre (F4) --------------------------------------


def test_a_cut_outside_the_unit_is_the_named_refusal_and_draws_nothing():
    """F4a: a ``cut`` share outside [0, 1) from the manifest is refused by
    name before anything is drawn -- today the bare PIL ValueError, unnamed.
    A window outside [0, 1] is refused the same way."""
    book, pools = a_hero_book()
    fills = fills_for(book, pools)
    layout = next(layout for layout in book.layouts if layout.unit_id == "unit:topic")
    hero = next(p for p in layout.placements if p.slot_id == "hero")
    assert hero.cut is not None  # the matcher proved the crop
    bad_cut = dataclasses.replace(hero, cut=(hero.cut[0], 1.2))
    false_plan = dataclasses.replace(
        book,
        layouts=tuple(
            dataclasses.replace(
                layout,
                placements=tuple(bad_cut if p is hero else p for p in layout.placements),
            )
            for layout in book.layouts
        ),
    )
    with pytest.raises(render.RenderRefusal) as caught:
        render.render_book(false_plan, fills=fills, language="ru")
    assert caught.value.code == "crop_invalid"
    # a window outside [0, 1] is refused the same way: x - 0.1 leaves the source
    bad_window = dataclasses.replace(hero, window=(-0.1, 0.0, 0.5, 1.0))
    false_plan = dataclasses.replace(
        book,
        layouts=tuple(
            dataclasses.replace(
                layout,
                placements=tuple(bad_window if p is hero else p for p in layout.placements),
            )
            for layout in book.layouts
        ),
    )
    with pytest.raises(render.RenderRefusal) as caught:
        render.render_book(false_plan, fills=fills, language="ru")
    assert caught.value.code == "crop_invalid"


def _square_cover_plan(monkeypatch) -> planner.BookPlan:
    """A plan of ONE square cover slot, built by the test: the packaged
    library holds no square cover slot, and the ruling's test needs one.
    The fake record is a real ``TemplateRecord`` the test makes, read by
    the same door (``library.template``) the renderer reads the library's
    records through."""
    square_slot = library.Slot(
        id="square",
        rect=library.Rect(44.0, 74.0, 92.0, 92.0),
        pairs=(("V01", "hero"),),
        required=True,
        z_index=0,
        fit="cover",
        min_dpi=300.0,
    )
    record = library.TemplateRecord(
        version="2",
        id="SQ",
        family="topic",
        description="the test's square cover slot (F4b)",
        kinds=("topic",),
        page_side="either",
        page_count=1,
        density="low",
        style_version="1",
        margins=library.CONTENT_BOX_MM,
        pages=(library.Page(index=0, slots=(square_slot,), decorations=()),),
        variants=(),
        section=None,
        path="tests:square",
    )
    original = library.template
    monkeypatch.setattr(
        library,
        "template",
        lambda template_id: record if template_id == "SQ" else original(template_id),
    )
    return planner.BookPlan(
        layouts=(
            planner.UnitPlan(
                unit_id="unit:probe",
                template_id="SQ",
                variant_id="default",
                page_count=1,
                page_index=0,
                placements=(
                    matcher.Placement(
                        slot_id="square",
                        page=0,
                        candidate_id="probe:0:square",
                        ready=True,
                        cut=(0.4, 0.0),
                    ),
                ),
                unused=(),
                warnings=(),
                decorations=(),
            ),
        ),
        pages=(
            planner.BookPage(
                index=0, template_id="SQ", variant_id="default", unit_id="unit:probe", role="unit"
            ),
        ),
        omissions=(),
        blocks=(),
        produce=(),
        input_hash="0" * 64,
        cap=80,
        even_pages=False,
    )


def test_a_cover_crop_is_drawn_centred_in_a_square_slot(monkeypatch):
    """F4b: the renderer centres the cover crop between the placement's cut
    shares -- a half-red, half-blue 100 x 100 source in a square cover slot
    with a width cut of 0.4 embeds the MIDDLE 60 columns: read back from
    the PDF, the embedded picture is half red, half blue (a left- or
    right-aligned crop would read 5:1). The manifest records the crop as
    centred."""
    source = Image.new("RGB", (100, 100), (255, 0, 0))
    source.paste(Image.new("RGB", (50, 100), (0, 0, 255)), (50, 0))
    plan = _square_cover_plan(monkeypatch)
    result = render.render_book(
        plan, fills={"probe:0:square": render.Fill(kind="raster", image=source)}, language="ru"
    )
    red = blue = 0
    reader = PdfReader(io.BytesIO(result.pdf))
    page = reader.pages[0]
    for _name, ref in (page.get("/Resources", {}).get("/XObject") or {}).items():
        embedded = ref.get_object()
        if embedded.get("/Subtype") != "/Image":
            continue
        picture = Image.frombytes(
            "RGB",
            (int(embedded["/Width"]), int(embedded["/Height"])),
            embedded.get_data(),
        )
        channels = picture.tobytes()
        for offset in range(0, len(channels), 3):
            r, b = channels[offset], channels[offset + 2]
            if r > b:
                red += 1
            elif b > r:
                blue += 1
    assert red and blue and red / (red + blue) == pytest.approx(0.5, abs=0.03)
    # the manifest records the cover crop as centred
    manifest = result.as_manifest(plan_manifest={})
    placement = manifest["render"]["pages"][0]["placements"][0]
    assert placement["fit"] == "cover"
    assert placement["crop"] == "centred"


# -- the ppi of a picture (F5) ------------------------------------------------


def test_the_ppi_of_a_picture_is_counted_over_what_is_drawn():
    """F5: A01's d1 slot (70 x 26 mm) with a 560 x 420 source under
    ``contain`` draws the source at 410 ppi effective -- 560 px over the
    34.7 mm the contain fit lays it at its aspect (not 203, the old count
    over the full slot width) -- so the figure draws no ``low_ppi`` (the
    slot asks 300), and the manifest carries it."""
    from tests.test_publishing_pages import fills_of, single_choice_plan

    plan = single_choice_plan("A01", "default")
    fills = fills_of(plan)
    d1 = next(
        placement.candidate_id
        for layout in plan.layouts
        for placement in layout.placements
        if placement.slot_id == "d1"
    )
    fills[d1] = render.Fill(kind="raster", image=Image.new("RGB", (560, 420)))
    result = render.render_book(plan, fills=fills, language="ru")
    placed = next(p for page in result.pages for p in page.placements if p.slot_id == "d1")
    assert placed.ppi == pytest.approx(410, abs=3)
    assert not any(
        finding.slot == "d1" and finding.code in ("low_ppi", "ppi_below_min")
        for finding in preflight.check(plan, fills=fills, language="ru")
    )


def test_a_width_cut_counts_the_ppi_after_the_crop_and_warns():
    """F5: S08's context slot (132 x 142 mm) with an 1800 x 1200 source
    under a cover width cut draws 215 ppi effective -- the 1115 px the crop
    keeps over the full slot width (not 346, the old count over the
    uncropped source) -- so the ``low_ppi`` warning fires (the slot asks
    300)."""
    from tests.test_publishing_pages import fills_of, single_choice_plan

    plan = single_choice_plan("S08", "context_photo")
    fills = fills_of(plan)
    layout = next(layout for layout in plan.layouts)
    context = next(p for p in layout.placements if p.slot_id == "context")
    # the width cut the matcher's own metric names for this pair: cover
    # from the 1.5 source into the 0.93 slot takes 0.38 of the width
    cut_w = 1.0 - (132.0 / 142.0) / (1800.0 / 1200.0)
    width_cut = dataclasses.replace(context, cut=(cut_w, 0.0))
    plan = dataclasses.replace(
        plan,
        layouts=tuple(
            dataclasses.replace(
                layout,
                placements=tuple(width_cut if p is context else p for p in layout.placements),
            )
            for layout in plan.layouts
        ),
    )
    fills[context.candidate_id] = render.Fill(
        kind="raster", image=Image.new("RGB", (1800, 1200))
    )
    result = render.render_book(plan, fills=fills, language="ru")
    placed = next(p for page in result.pages for p in page.placements if p.slot_id == "context")
    assert placed.ppi == pytest.approx(215, abs=3)
    assert any(
        finding.slot == "context" and finding.code == "low_ppi"
        for finding in preflight.check(plan, fills=fills, language="ru")
    )


# -- the vectors -------------------------------------------------------------


def a_map_book() -> tuple[planner.BookPlan, dict[str, tuple]]:
    return whole_book(
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:map", kind="topic", preference=("M01",)),
            candidates=pool_for(library.template("M01")),
        )
    )


def test_a_project_svg_draws_and_its_text_is_extracted():
    book, pools = a_map_book()
    fills = fills_for(book, pools)
    result = render.render_book(book, fills=fills, language="ru")
    reader = PdfReader(io.BytesIO(result.pdf))
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "proben" in text


def test_a_vector_of_another_geometry_than_the_slot_is_refused():
    book, pools = a_map_book()
    fills = fills_for(book, pools)
    # the wrong drawing: the fixed 60 x 30 card, the map slot is 120 x 92
    layout = next(layout for layout in book.layouts if layout.unit_id == "unit:map")
    wrong = next(
        placement.candidate_id
        for placement in layout.placements
        if library.template(layout.template_id).find_slot(placement.slot_id).is_vector
    )
    fills[wrong] = render.Fill(kind="vector", svg=SVG_DOC)
    with pytest.raises(svgdraw.SvgRefused) as caught:
        render.render_book(book, fills=fills, language="ru")
    assert caught.value.code == "svg_size"


def _draw_bytes(document: str, box: tuple[float, float] = (60.0, 30.0)) -> bytes:
    from reportlab.pdfgen.canvas import Canvas

    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=(box[0] * MM_PT, box[1] * MM_PT))
    svgdraw.draw(canvas, document, 0.0, 0.0, box[0], box[1], _fonts(), prefix="probe")
    canvas.save()
    return buffer.getvalue()


def _draw(canvas_box=(60.0, 30.0), document: str = SVG_DOC):
    _draw_bytes(document, canvas_box)


_FONTS = None


def _fonts():
    global _FONTS
    if _FONTS is None:
        _FONTS = svgdraw.Fonts(render._resolve_family)
    return _FONTS


@pytest.mark.parametrize(
    ("document", "code"),
    [
        (
            '<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY a "x">]>'
            '<svg xmlns="http://www.w3.org/2000/svg" width="60mm" height="30mm" '
            'viewBox="0 0 60 30"><text x="30" y="15" '
            'font-family="Lato, Noto Serif, sans-serif" font-size="6">&a;</text></svg>',
            "svg_dtd",
        ),
        (
            '<svg xmlns="http://www.w3.org/2000/svg" width="60mm" height="30mm" viewBox="0 0 60 30">'
            '<script/><rect x="1" y="1" width="58" height="28"/></svg>',
            "svg_element",
        ),
        (
            '<svg xmlns="http://www.w3.org/2000/svg" width="60mm" height="30mm" viewBox="0 0 60 30">'
            '<image x="1" y="1" width="10" height="10" xlink:href="https://example.com/x.png" '
            'xmlns:xlink="http://www.w3.org/1999/xlink"/></svg>',
            "svg_image",
        ),
        (
            '<svg xmlns="http://www.w3.org/2000/svg" width="90mm" height="30mm" viewBox="0 0 90 30">'
            '<rect x="1" y="1" width="88" height="28"/></svg>',
            "svg_size",
        ),
    ],
    ids=["doctype_with_entity_used", "script_element", "remote_image", "wrong_size"],
)
def test_a_document_that_is_not_the_writer_s_subset_is_refused_with_its_exact_code(
    document, code
):
    with pytest.raises(svgdraw.SvgRefused) as caught:
        _draw(document=document)
    assert caught.value.code == code


# -- the refusal of every attack the whitelist exists for (F2) ----------------


def test_an_external_entity_is_refused_as_a_document_type_and_draws_nothing():
    document = (
        '<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY a SYSTEM "file:///etc/passwd">]>'
        '<svg xmlns="http://www.w3.org/2000/svg" width="60mm" height="30mm" viewBox="0 0 60 30">'
        '<text x="30" y="15" font-family="Lato, Noto Serif, sans-serif" font-size="6">&a;</text>'
        "</svg>"
    )
    with pytest.raises(svgdraw.SvgRefused) as caught:
        _draw(document=document)
    assert caught.value.code == "svg_dtd"


def test_a_file_href_is_refused_as_an_image_not_of_this_project():
    document = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="60mm" height="30mm" viewBox="0 0 60 30">'
        '<image x="1" y="1" width="10" height="10" xlink:href="file:///etc/passwd" '
        'xmlns:xlink="http://www.w3.org/1999/xlink"/></svg>'
    )
    with pytest.raises(svgdraw.SvgRefused) as caught:
        _draw(document=document)
    assert caught.value.code == "svg_image"


def test_a_dot_dot_href_is_refused_as_an_image_not_of_this_project():
    document = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="60mm" height="30mm" viewBox="0 0 60 30">'
        '<image x="1" y="1" width="10" height="10" xlink:href="../../escape.png" '
        'xmlns:xlink="http://www.w3.org/1999/xlink"/></svg>'
    )
    with pytest.raises(svgdraw.SvgRefused) as caught:
        _draw(document=document)
    assert caught.value.code == "svg_image"


def test_an_on_attribute_is_refused_as_an_attribute_the_writer_never_emits():
    document = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="60mm" height="30mm" viewBox="0 0 60 30">'
        '<rect x="1" y="1" width="58" height="28" fill="#f7f4ee" onload="alert(1)"/></svg>'
    )
    with pytest.raises(svgdraw.SvgRefused) as caught:
        _draw(document=document)
    assert caught.value.code == "svg_attribute"


def test_a_style_attribute_is_refused_as_an_attribute_the_writer_never_emits():
    document = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="60mm" height="30mm" viewBox="0 0 60 30">'
        '<rect x="1" y="1" width="58" height="28" style="fill:#000000"/></svg>'
    )
    with pytest.raises(svgdraw.SvgRefused) as caught:
        _draw(document=document)
    assert caught.value.code == "svg_attribute"


def test_a_family_the_vocabulary_does_not_carry_is_svg_font():
    document = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="60mm" height="30mm" viewBox="0 0 60 30">'
        '<text x="30" y="15" font-family="Comic Sans MS" font-size="6">proben</text></svg>'
    )
    with pytest.raises(render.RenderRefusal) as caught:
        _draw(document=document)
    assert caught.value.code == "svg_font"


def test_path_data_off_the_writer_s_vocabulary_is_svg_path():
    document = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="60mm" height="30mm" viewBox="0 0 60 30">'
        '<path d="X5 5 L8 8" fill="none"/></svg>'
    )
    with pytest.raises(svgdraw.SvgRefused) as caught:
        _draw(document=document)
    assert caught.value.code == "svg_path"


def test_a_clip_to_what_the_document_never_defines_is_svg_reference():
    document = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="60mm" height="30mm" viewBox="0 0 60 30">'
        '<g clip-path="url(#nowhere)"><rect x="1" y="1" width="58" height="28" fill="#f7f4ee"/>'
        "</g></svg>"
    )
    with pytest.raises(svgdraw.SvgRefused) as caught:
        _draw(document=document)
    assert caught.value.code == "svg_reference"


# -- safe SVG delivered (F1) -------------------------------------------------


def _content_stream(pdf: bytes, index: int = 0) -> str:
    reader = PdfReader(io.BytesIO(pdf))
    return reader.pages[index].get_contents().get_data().decode("latin-1")


def _alpha_states(pdf: bytes, key: str) -> set[float]:
    """The alpha values (``/ca`` the fill's, ``/CA`` the stroke's) the pages'
    ExtGState resources carry: what an ``opacity`` became in the print."""
    reader = PdfReader(io.BytesIO(pdf))
    found = set()
    for page in reader.pages:
        for _name, ref in (page["/Resources"].get("/ExtGState") or {}).items():
            value = ref.get_object().get(key)
            if value is not None:
                found.add(float(value))
    return found


def test_the_map_s_label_halo_draws_at_the_opacity_the_writer_means():
    """The map renderer's relation halo is a rect of a fill and no stroke at
    0.92 (``renderers.py``): the interpreter admits the attribute on a rect
    and applies it as the fill's alpha -- the writer's own use (F1a)."""
    halo = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="60mm" height="30mm" viewBox="0 0 60 30">'
        '<rect x="8" y="10" width="44" height="10" fill="#f7f4ee" opacity="0.92"/></svg>'
    )
    pdf = _draw_bytes(halo)
    assert 0.92 in _alpha_states(pdf, "/ca")


def test_a_group_s_opacity_is_the_group_s_alpha_over_everything_it_holds():
    """``opacity`` on a ``g`` is applied as the group's alpha -- ReportLab
    carries it (the page's ExtGState, fill and stroke), so the ruling's
    choice lands on applied, never dropped (F1b; this test decided it)."""
    veiled = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="60mm" height="30mm" viewBox="0 0 60 30">'
        '<g opacity="0.5">'
        '<rect x="2" y="2" width="24" height="12" fill="#a4553c"/>'
        '<line x1="2" y1="24" x2="52" y2="24" stroke="#32302c" stroke-width="0.6"/>'
        "</g></svg>"
    )
    pdf = _draw_bytes(veiled)
    assert 0.5 in _alpha_states(pdf, "/ca")
    assert 0.5 in _alpha_states(pdf, "/CA")


def test_the_icon_group_s_round_ends_and_joins_are_inherited_down_the_tree():
    """The icon vocabulary asks round ends and joins on its group
    (``renderers.py``): the two attributes pass down to the strokes inside,
    and the page draws with them (``1 J``, ``1 j``) instead of dropping
    them (F1b)."""
    rounded = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="60mm" height="30mm" viewBox="0 0 60 30">'
        '<g stroke="#32302c" stroke-width="0.6" stroke-linecap="round" stroke-linejoin="round">'
        '<line x1="2" y1="8" x2="52" y2="8"/><polyline points="2,20 20,12 40,20"/>'
        "</g></svg>"
    )
    data = _content_stream(_draw_bytes(rounded))
    assert re.search(r"(?m)^1 J$", data), data[-500:]
    assert re.search(r"(?m)^1 j$", data), data[-500:]


def _graphic_of(component_type: str):
    """One renderer's own drawing, by the requests PR-21's tests make."""
    from tests.test_graphics import CASES, _png_bytes, req, slot_for
    from travelbook.artwork.graphics import Slot, render

    if component_type == "I06":
        sources = {"asset:a1": _png_bytes()}
        return render(
            req("I06", {"asset_ids": ["asset:a1"], "count": 4}, producer="L1"),
            Slot(60.0, 20.0),
            sources=sources,
        )
    payload, _texts, kwargs = CASES[component_type]
    return render(req(component_type, payload, **kwargs), slot_for(component_type))


@pytest.mark.parametrize(
    "component_type",
    ["I01", "I02", "I03", "I04", "I05", "I06", "I07", "I08", "I09", "V11"],
)
def test_every_vector_renderer_s_drawing_draws_through_the_interpreter(component_type):
    """Every renderer's own ``Graphic.svg`` goes through ``svgdraw.draw`` and
    draws: not refused, the page carries its operators -- and the map's
    relation halo draws at the 0.92 the writer wrote (F1d)."""
    graphic = _graphic_of(component_type)
    pdf = _draw_bytes(graphic.svg, (graphic.width_mm, graphic.height_mm))
    assert _content_stream(pdf).strip(), component_type
    if component_type == "V11":
        assert 0.92 in _alpha_states(pdf, "/ca")


def test_a_text_run_past_the_viewbox_is_refused_not_clipped():
    """A text run whose anchored extent leaves the viewBox is refused by
    name before anything of the document is drawn -- overflow is never
    fixed by clipping, the owner's rule the slots already keep (F9)."""
    overflowing = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="60mm" height="30mm" viewBox="0 0 60 30">'
        '<rect x="1" y="1" width="58" height="28" fill="#f7f4ee"/>'
        '<text x="5" y="20" font-family="Lato, Noto Serif, sans-serif" font-size="6" '
        'text-anchor="start" fill="#32302c">' + "proben" * 30 + "</text></svg>"
    )
    with pytest.raises(svgdraw.SvgRefused) as caught:
        _draw(document=overflowing)
    assert caught.value.code == "svg_text_overflow"


# -- the ACTUAL pages --------------------------------------------------------


def test_the_colophon_and_the_padding_pages_draw_their_own_hand():
    # two middle units make the units' pages even; the colophon makes the
    # count odd, and the padding page closes it (AC20)
    book, pools = whole_book(
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:story", kind="episode"),
            candidates=pool_for(library.template("S04")),
        ),
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:topic", kind="topic"),
            candidates=pool_for(library.template("A01")),
        ),
    )
    result = render.render_book(book, fills=fills_for(book, pools), language="ru")
    by_index = {page.index: page for page in result.pages}
    service_pages = [
        by_index[page.index] for page in book.pages if page.role in ("service", "padding")
    ]
    assert len(service_pages) == 2
    # the stamp's RU word is set on the colophon, in vector text
    assert any("Путешествие" in page.texts for page in service_pages)
    assert [page.template_id for page in service_pages] == ["P03", "P04"]


def test_a_label_speaks_the_book_s_language():
    title = a_candidate("title-1", "T01", "title")
    scene = a_candidate("scene-1", "V08", "scene")
    story = a_candidate("story-1", "T07", "story")
    book, pools = whole_book(
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:scene", kind="episode"),
            candidates=(title, scene, story),
        )
    )
    fills = fills_for(book, pools, image_px=(1200, 900))
    russian = render.render_book(book, fills=fills, language="ru")
    assert any("Сцена восстановлена как иллюстрация" in page.texts for page in russian.pages)
    english = render.render_book(book, fills=fills, language="en")
    assert any("Scene recreated as an illustration" in page.texts for page in english.pages)


def test_no_source_id_is_printed_on_the_page():
    book, pools = whole_book(
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:story", kind="episode"),
            candidates=pool_for(library.template("S04")),
        )
    )
    result = render.render_book(book, fills=fills_for(book, pools), language="ru")
    reader = PdfReader(io.BytesIO(result.pdf))
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    for candidate_id in (
        placement.candidate_id for layout in book.layouts for placement in layout.placements
    ):
        assert candidate_id not in text


# -- F7: a refusal of the render reaches the service and the runner by name --------


def _finalized_world_with_glyph(trip, monkeypatch):
    """The finalized whole book of the render service's scene, whose story
    text holds ``中`` -- the manuscript of the review's F7 case, made before
    the render (a component is written once)."""
    monkeypatch.setitem(SAMPLE_TEXTS, "T07", f"{SAMPLE_TEXTS['T07']} 中")
    trip, _row = finished_world(trip, complete=True)
    service.finalize_plan(trip)
    return trip


@pytest.mark.django_db
def test_a_finalized_plan_whose_text_holds_a_missing_glyph_is_refused_by_name(
    trip, monkeypatch
):
    """The review's case: a finalized plan whose text holds ``中`` answers
    422 with ``missing_glyph``, no ``BookRender`` row, no stored file."""
    trip = _finalized_world_with_glyph(trip, monkeypatch)
    with pytest.raises(ApiError) as caught:
        service.render_trip(trip)
    assert caught.value.status == 422
    assert caught.value.code == "missing_glyph"
    assert caught.value.retryable is False
    assert BookRender.objects.count() == 0
    assert list(Path(settings_private()).rglob("*.pdf")) == []  # nothing stored


@pytest.mark.django_db
def test_through_the_runner_a_render_refusal_carries_its_code_and_is_not_retried(
    trip, monkeypatch
):
    """The review's through-the-runner case: the failure carries the code,
    retryable false, one attempt."""
    trip = _finalized_world_with_glyph(trip, monkeypatch)
    job = Job.objects.create(
        trip=trip,
        revision=trip.current_revision,
        operation=service.RENDER_OPERATION,
        payload={},
        input_hash=hashlib.sha256(b"the refusing book").hexdigest(),
        max_attempts=3,
    )
    assert tasks.run(str(job.pk)) == Status.FAILED
    row = Job.objects.get(pk=job.pk)
    assert (row.status, row.error_code, row.retryable, row.attempts) == (
        Status.FAILED,
        "missing_glyph",
        False,
        1,
    )
    assert BookRender.objects.count() == 0
