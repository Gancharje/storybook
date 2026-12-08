"""Development-only contact sheets of the fixed template library's geometry.

This is NOT the production renderer and must never be treated as one: it
draws boxes and labels only, never content -- no image is placed, no text is
measured or wrapped, nothing is printed. One panel per usable template
choice (a declared variant, or the single implicit variant where a template
declares none) shows the page at a low fixed scale: every content slot as a
labelled rectangle -- its id, the type-role pairs it accepts, its ``fit``
(or its style, for a text slot), and a marker: ``*`` on a slot that every
declared variant carries, ``(opt)`` on a slot only some variants carry (the
optional content lives in the variants that name it); a template that
declares no variants marks nothing. Every template-owned decoration is drawn
as its line. A person reads the sheets to review each authored page as a
whole before PR-28, which repeats every proof through the production
renderer.

The module lives under ``tests/tools`` on purpose: the build image carries
an allowlist (.dockerignore) that has never included ``tests/``, so nothing
ships this code, and nothing under ``travelbook/`` imports it. The sheets go
where the caller says: the test writes into its own temporary directory, and
the committed evidence copies are made with the documented command

    python -m tests.tools.make_contact_sheets <out-dir> [pixels-per-mm]

(from the root of the working copy; 2 pixels per millimetre for the reduced
evidence copies, 3 for a working look).
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from travelbook.publishing import library

SCALE = 3  # pixels per millimetre: the working preview scale
PAGE_W, PAGE_H = (int(value * SCALE) for value in library.PAGE_MM)
MARGIN = 14
HEADER = 24
COLUMNS = 4

_TEXT_FILL = (252, 248, 227)  # a text slot: pale paper
_RASTER_FILL = (232, 240, 247)  # a raster slot: pale sky
_VECTOR_FILL = (233, 245, 234)  # a vector slot: pale field
_RULE_COLOR = (150, 94, 66)


def _font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # a Pillow without the scalable default
        return ImageFont.load_default()


def choices():
    """Every usable (template, variant) choice: declared variants only where
    a template declares them, else the one implicit variant."""
    for template in library.templates().values():
        if template.variants:
            for variant in template.variants:
                yield template, variant.id
        else:
            yield template, library.DEFAULT_VARIANT


def _by_family() -> dict[str, list]:
    families = defaultdict(list)
    for template, variant_id in choices():
        families[template.family].append((template, variant_id))
    return dict(families)


def _draw_panel(draw, template, variant_id, origin):
    """One page panel at ``origin``; returns nothing, draws boxes."""
    left, top = origin
    draw.text((left + 2, top), f"{template.id} - {variant_id}", fill=(0, 0, 0), font=_font(15))
    page_top = top + HEADER
    draw.rectangle([left, page_top, left + PAGE_W, page_top + PAGE_H], outline=(0, 0, 0), width=2)
    x0, y0, x1, y1 = (value * SCALE for value in template.content_box)
    draw.rectangle(
        [left + x0, page_top + y0, left + x1, page_top + y1],
        outline=(178, 178, 178),
        width=1,
    )
    common = None
    if template.variants:
        common = set.intersection(*(set(variant.slots) for variant in template.variants))
    page = template.page()
    for decoration in page.decorations:
        rect = decoration.rect
        ax, ay = rect.x * SCALE, rect.y * SCALE
        bx, by = rect.right * SCALE, rect.bottom * SCALE
        draw.line([left + ax, page_top + ay, left + bx, page_top + by], fill=_RULE_COLOR, width=2)
    for slot in page.slots:
        if variant_id != library.DEFAULT_VARIANT and slot.id not in _chosen(template, variant_id):
            continue
        if slot.is_text:
            fill = _TEXT_FILL
        elif slot.is_raster:
            fill = _RASTER_FILL
        else:
            fill = _VECTOR_FILL
        x, y = slot.rect.x * SCALE, slot.rect.y * SCALE
        w, h = slot.rect.w * SCALE, slot.rect.h * SCALE
        draw.rectangle([left + x, page_top + y, left + x + w, page_top + y + h], fill=fill)
        draw.rectangle(
            [left + x, page_top + y, left + x + w, page_top + y + h],
            outline=(60, 60, 60),
            width=1,
        )
        marker = "" if common is None else "*" if slot.id in common else " (opt)"
        pairs = " ".join(f"{pair_type}:{pair_role}" for pair_type, pair_role in slot.pairs)
        size = f"style={slot.style}" if slot.style else f"fit={slot.fit}"
        label = f"{slot.id}{marker}\n{pairs}\n{size}"
        draw.text((left + x + 3, page_top + y + 2), label, fill=(20, 20, 20), font=_font(11))


def _chosen(template, variant_id):
    for variant in template.variants:
        if variant.id == variant_id:
            return set(variant.slots)
    raise library.UnknownVariant(template.id, variant_id)


def draw_sheets(out_dir: Path, scale: int = SCALE) -> dict[str, Path]:
    """One low-resolution sheet per family into ``out_dir``; returns
    ``family -> path``."""
    global PAGE_W, PAGE_H, SCALE
    SCALE = scale
    PAGE_W, PAGE_H = (int(value * SCALE) for value in library.PAGE_MM)
    made = {}
    for family, panels in sorted(_by_family().items()):
        rows = (len(panels) + COLUMNS - 1) // COLUMNS
        width = MARGIN + COLUMNS * (PAGE_W + MARGIN)
        height = MARGIN + rows * (PAGE_H + HEADER + MARGIN)
        sheet = Image.new("RGB", (width, height), (255, 255, 255))
        draw = ImageDraw.Draw(sheet)
        draw.text(
            (MARGIN, 2),
            f"family {family}: {len(panels)} page choices",
            fill=(0, 0, 0),
            font=_font(15),
        )
        for index, (template, variant_id) in enumerate(panels):
            column = index % COLUMNS
            row = index // COLUMNS
            origin = (
                MARGIN + column * (PAGE_W + MARGIN),
                MARGIN + row * (PAGE_H + HEADER + MARGIN),
            )
            _draw_panel(draw, template, variant_id, origin)
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"{family}.png"
        sheet.save(path, format="PNG")
        made[family] = path
    return made
