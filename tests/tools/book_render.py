"""Development-only evidence renders of PR-28: the production renderer's
own PDFs and the contact sheets of them.

This is the proof the reference preview of PR-25 left to this PR: the
actual pages, drawn by ``travelbook.publishing.render`` -- vector text in
the embedded pinned fonts, real crops, the template's own decorations --
then rasterized page by page with pypdfium2 into the contact sheets a
person reviews. What the sheets show is what the PDF holds; the sheets go
where the caller says, and the committed evidence copies are made with

    python -m tests.tools.book_render <out-dir> [script]

(from the root of the working copy; the sheets are drawn at one pixel per
millimetre, which keeps them small). The script is ``cyrillic``,
``latin`` or ``both``.

What is written:

* ``golden-ten-<script>.pdf`` -- the ten golden documents, one page each
  (the spread of P05 apart: its two pages, as a spread counts);
* ``book-28-<script>.pdf`` -- the whole AC20 regression book: an opening,
  twenty topics, four story units, a closing, the colophon, the padding;
* ``sheet-golden-<script>.png`` / ``sheet-book-<script>.png`` -- the
  contact sheets of those PDFs, pages in order, five across.

The sample words are generic texts about nothing; the pictures are plain
synthetic rasters. Nothing here is anybody's experience. The module lives
under ``tests/tools`` on purpose: the build image carries an allowlist
(.dockerignore) that has never included ``tests/``, so nothing ships this
code, and nothing under ``travelbook/`` imports it.
"""

import os
import sys

SAMPLE_TEXTS_BY_TYPE = {
    "T01": "Заголовок",
    "T02": "Вступление о поездке",
    "T03": "Подпись",
    "T04": "Описание кадра",
    "T05": "Впечатление о месте",
    "T06": "Точная цитата из ответа",
    "T07": "История этой дороги",
    "T08": "Реплика в кадре",
    "T09": "51.5311, 46.0319",
    "T10": "Формулировка без цитаты",
}


def _drawing(w: float, h: float) -> str:
    """A project drawing of one slot's own geometry, one labelled card."""
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w:g}mm" '
        f'height="{h:g}mm" viewBox="0 0 {w:g} {h:g}">'
        f'<rect x="1" y="1" width="{max(w - 2, 1):g}" height="{max(h - 2, 1):g}" '
        'fill="#f7f4ee" stroke="#32302c" stroke-width="0.4"/>'
        f'<text x="{w / 2:g}" y="{h / 2:g}" '
        'font-family="Lato, Noto Serif, sans-serif" font-size="6" '
        'text-anchor="middle" fill="#32302c">proben</text></svg>'
    )


def _candidate(library, matcher, component_type: str, role: str):
    """One ready candidate of the type: pixels for a raster production, the
    sample words for a text one, bare for a vector."""
    kind = library.slot_kind(component_type)
    if kind == "text":
        return matcher.Candidate(
            id=f"{component_type}-{role}",
            type=component_type,
            role=role,
            ready=True,
            text=SAMPLE_TEXTS_BY_TYPE.get(component_type, "Образец строки"),
        )
    if kind == "raster":
        return matcher.Candidate(
            id=f"{component_type}-{role}",
            type=component_type,
            role=role,
            ready=True,
            width_px=3000,
            height_px=2000,
        )
    return matcher.Candidate(
        id=f"{component_type}-{role}", type=component_type, role=role, ready=True
    )


def _pool_for(library, matcher, template_id: str) -> tuple:
    """Ready candidates for every (type, role) pair the template's choices
    ask for, three of each -- the battery's own generous pool (a comic
    needs three distinct panels, a two-story page two headlines)."""
    template = library.template(template_id)
    seen: set[tuple[str, str]] = set()
    pool = []
    for variant_id in template.variant_ids():
        for page in range(template.page_count):
            for slot in template.variant_slots(variant_id, page=page):
                if slot.owned:
                    continue
                for pair in slot.pairs:
                    if pair in seen:
                        continue
                    seen.add(pair)
                    for index in range(3):
                        candidate = _candidate(library, matcher, pair[0], pair[1])
                        pool.append(
                            matcher.Candidate(
                                id=f"{candidate.id}-{index}",
                                type=candidate.type,
                                role=candidate.role,
                                ready=True,
                                text=candidate.text,
                                width_px=candidate.width_px,
                                height_px=candidate.height_px,
                            )
                        )
    return tuple(pool)


def _fills_of(render, library, plan) -> dict:
    """One synthetic fill per placed candidate, of the slot's own kind."""
    from PIL import Image

    fills = {}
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
                fills[placement.candidate_id] = render.Fill(
                    kind="vector", svg=_drawing(slot.rect.w, slot.rect.h)
                )
            else:
                fills[placement.candidate_id] = render.Fill(
                    kind="text",
                    text=SAMPLE_TEXTS_BY_TYPE.get(slot.pairs[0][0], "Образец строки"),
                )
    return fills


def _golden_book(planner, matcher, library, profile):
    """The ten golden documents, one unit each, in the golden order --
    wrapped into a whole book, which the planner demands (one opening, one
    closing); the book's own pages ride along."""
    kinds = {
        "A01": "topic",
        "A02": "topic",
        "A03": "topic",
        "V00": "topic",
        "S06": "episode_group",
    }
    units = [
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:golden-opening", kind="opening"),
            candidates=_pool_for(library, matcher, "P01"),
        )
    ]
    units.extend(
        planner.PlannedUnit(
            unit=matcher.Unit(
                id=f"unit:{template_id.lower()}",
                kind=kinds.get(template_id, "episode"),
                preference=(template_id,),
            ),
            candidates=_pool_for(library, matcher, template_id),
        )
        for template_id in library.GOLDEN_IDS
    )
    units.append(
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:golden-closing", kind="closing"),
            candidates=_pool_for(library, matcher, "P02"),
        )
    )
    book = planner.plan_book(units, cap=80, profile=profile, even_pages=False)
    assert book.blocked is False, [block.reason for block in book.blocks]
    return book


def _book_of_28(planner, matcher, library, profile):
    """The AC20 regression profile: opening, twenty topics, four story
    units, closing -- the colophon and the padding after them."""

    def topic(index: str):
        return planner.PlannedUnit(
            unit=matcher.Unit(id=f"unit:topic-{index}", kind="topic"),
            candidates=_pool_for(library, matcher, "A04"),
        )

    def episode(index: str):
        return planner.PlannedUnit(
            unit=matcher.Unit(id=f"unit:episode-{index}", kind="episode"),
            candidates=(
                _candidate(library, matcher, "T01", "title"),
                _candidate(library, matcher, "T07", "story"),
            ),
        )

    units = [
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:opening", kind="opening"),
            candidates=_pool_for(library, matcher, "P01"),
        )
    ]
    units.extend(topic(str(index)) for index in range(20))
    units.extend(episode(str(index)) for index in range(4))
    units.append(
        planner.PlannedUnit(
            unit=matcher.Unit(id="unit:closing", kind="closing"),
            candidates=_pool_for(library, matcher, "P02"),
        )
    )
    book = planner.plan_book(units, cap=80, profile=profile)
    assert book.blocked is False, [block.reason for block in book.blocks]
    assert book.page_count == 28
    return book


def _contact_sheet(pdf: bytes, out, columns: int = 5):
    """One PNG of all the pages, in order, ``columns`` across, at one
    pixel per millimetre."""
    import pypdfium2 as pdfium
    from PIL import Image, ImageDraw

    document = pdfium.PdfDocument(pdf)
    pictures = [page.render(scale=1.0).to_pil() for page in document]
    document.close()
    width, height = pictures[0].size
    rows = (len(pictures) + columns - 1) // columns
    gutter = 8
    sheet = Image.new(
        "RGB",
        (columns * width + (columns + 1) * gutter, rows * height + (rows + 1) * gutter),
        (255, 255, 255),
    )
    draw = ImageDraw.Draw(sheet)
    for index, picture in enumerate(pictures):
        x = gutter + (index % columns) * (width + gutter)
        y = gutter + (index // columns) * (height + gutter)
        sheet.paste(picture, (x, y))
        draw.rectangle([x - 1, y - 1, x + width, y + height], outline=(150, 148, 140))
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out, format="PNG", optimize=True)
    return out


def _run(argv: list[str]) -> int:
    from pathlib import Path

    from travelbook.artwork.capabilities import Profile
    from travelbook.publishing import library, matcher, planner
    from travelbook.publishing import render as render_module

    profile = Profile(("text", "photo", "montage", "cutout", "generated", "vector"))
    out_dir = Path(argv[1]) if len(argv) > 1 else Path("var/pr-28-renders")
    script = argv[2] if len(argv) > 2 else "cyrillic"
    scripts = ("cyrillic", "latin") if script == "both" else (script,)
    made = []
    for one in scripts:
        language = "ru" if one == "cyrillic" else "en"
        golden = _golden_book(planner, matcher, library, profile)
        golden_result = render_module.render_book(
            golden, fills=_fills_of(render_module, library, golden), language=language
        )
        golden_pdf = out_dir / f"golden-ten-{one}.pdf"
        golden_pdf.parent.mkdir(parents=True, exist_ok=True)
        golden_pdf.write_bytes(golden_result.pdf)
        made.append(golden_pdf)
        made.append(_contact_sheet(golden_result.pdf, out_dir / f"sheet-golden-{one}.png"))

        book = _book_of_28(planner, matcher, library, profile)
        book_result = render_module.render_book(
            book, fills=_fills_of(render_module, library, book), language=language
        )
        book_pdf = out_dir / f"book-28-{one}.pdf"
        book_pdf.write_bytes(book_result.pdf)
        made.append(book_pdf)
        made.append(_contact_sheet(book_result.pdf, out_dir / f"sheet-book-{one}.png"))
        print(
            f"{one}: golden-ten {len(golden_result.pages)} pages "
            f"({len(golden_result.pdf)} bytes), book {len(book_result.pages)} pages "
            f"({len(book_result.pdf)} bytes)"
        )
    for path in made:
        print(f"  {path}")
    return 0


def main() -> int:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "travelbook.settings.test")
    import django

    django.setup()
    return _run(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
