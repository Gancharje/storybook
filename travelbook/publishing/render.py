"""The print renderer: the plan of PR-27 becomes the book's PDF, twice the
same bytes.

The renderer is a pure, offline function of the plan and the fills (the
components the plan placed, decoded): fixed slot geometry from the template
records the plan names, vector text in the embedded pinned fonts, rasters
cropped exactly as the slot's fit and the placement's own metrics say,
vector graphics drawn from the project's own SVG subset
(``travelbook.publishing.svgdraw``), the template-owned decorations at the
catalogue's layers, and the ACTUAL pages -- the units' content pages, the
opening that is the book's title page, the closing, the colophon (P03) and
the padding (P04) pages the plan orders. No network, no model call, no
clock: ``Canvas(invariant=1)`` fixes what a PDF would otherwise stamp with
the moment of its making (the document id, the information dictionary), so
the same plan and the same fills give byte-for-byte the same file -- that
is the determinism AC18 asks of the plan, and a test of two renders is its
proof.

What is drawn, and what is refused (each refusal a named code with the page
and the slot):

* a text is set at its style's one size, wrapped with the matcher's own
  discipline (whole words, the no-break space belonging to its word), never
  shrunk and never clipped: a word no line of the slot holds is
  ``word_too_wide``, a text needing more lines than the slot holds is
  ``too_many_lines`` -- the same named reasons the matcher refused the
  placement with, re-checked here where the ink is laid;
* every character must exist in its face: a character the pinned font
  carries no glyph for is ``missing_glyph`` -- a refusal, never a blank box
  (spec/04: "Test real glyph metrics incl Cyrillic/Latin");
* a raster is cropped to the region the placement names -- the whole
  source, or the ``source_window`` a spread's window shows -- and fitted
  ``cover`` (the placement's own ``cut`` shares are taken away from the
  region and what stays is CENTRED in it -- where within the region, the
  window's position and the subject boxes are PR-26/27's to prove, and this
  renderer carries none of them; it renders the centred rest) or
  ``contain``; a produced component that recorded
  ``geometry.fit == "contain"`` fits contained over the slot's own fit
  (ADR-0049). A crop geometry outside its unit -- a window outside [0, 1],
  or a ``cut`` outside [0, 1) -- is ``crop_invalid`` before anything is
  drawn. The crop is clipped to the slot's rectangle; the placement's
  effective ppi is recorded for the preflight, and the render manifest
  records that a cover crop is centred;
* a vector component is drawn from its SVG into the slot's rectangle,
  clipped; the document must be the writer's own subset and of the slot's
  geometry, or the interpreter's named refusal stands;
* a slot the template owns words for (a ``label``) takes its words in the
  book's language; a label the template did not author in that language is
  ``label_missing``;
* the template's decorations draw at the catalogue's fixed layers -- a
  typed decoration through ``artwork.decor.placement`` (the same door the
  matcher filled it by), an untyped rule as the v0.3 rule line; the paper
  stays the proof page's white.

What is NOT drawn, on purpose: no running head or folio -- the section
token names a style, but no record of this build carries the words a head
would print, so printing one would print an invention; the zones stay
white until a plan record carries the words. No source ids: the audit
reads them from the manifest, never from the page (spec/04: "Render with
source IDs audit separately; don't show IDs on book").
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from functools import lru_cache

from PIL import Image, ImageOps
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.pdfmetrics import registerFont
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from travelbook.artwork.decor import library as decor_library
from travelbook.artwork.decor.placement import placement as decor_placement
from travelbook.artwork.graphics.base import Slot as ArtSlot
from travelbook.publishing import capacity, library, svgdraw

PT_PER_MM = svgdraw.PT_PER_MM
MM_PER_PT = capacity.MM_PER_PT
PAGE_W_MM, PAGE_H_MM = library.PAGE_MM
PAGE_W_PT = PAGE_W_MM * PT_PER_MM
PAGE_H_PT = PAGE_H_MM * PT_PER_MM

# The v0.3 rule colour of the reference render (tests/tools/reference_render.py):
# the paper's own furniture keeps the hand the pages were reviewed in.
RULE_COLOUR = "#b79e75"
RULE_WIDTH_MM = 0.3

# The margin the matcher already added to every measured width (the
# no-kerning safety, ADR-0050), and the word separator of the pinned
# measurer (any whitespace but the no-break space, which belongs to its
# word): what the matcher accepted is what the renderer draws, on the same
# numbers.
MEASURE_SAFETY = 1.02
_WORD_SEPARATOR = re.compile(r"[^\S\u00a0]+")

# The languages a book is rendered in (the scripts ``capacity`` calibrates
# carry them; the trip's language names one).
LANGUAGES = tuple(sorted(capacity.SCRIPT_OF_LANGUAGE))


class RenderRefusal(Exception):
    """One thing the renderer refuses to draw: a named code, the page and
    the slot it happened at, and the sentence."""

    def __init__(self, code: str, page: int, slot: str | None, message: str):
        self.code = code
        self.page = page
        self.slot = slot
        super().__init__(f"{code} (page {page}, slot {slot or '-'}): {message}")


# -- the inputs --------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Fill:
    """One candidate's content, decoded. ``kind`` follows the slot kind the
    catalogue declares for the candidate's type: ``text`` carries its text,
    ``raster`` its decoded picture, ``vector`` its SVG document. ``fit`` is
    a produced component's own fit (``geometry.fit``), honoured over the
    slot's own (ADR-0049)."""

    kind: str
    text: str | None = None
    image: Image.Image | None = None
    svg: str | None = None
    fit: str | None = None


@dataclass(frozen=True, slots=True)
class Placed:
    """One placement as it was drawn: the slot, its rectangle, the effective
    ppi of a raster fill (None for text and vector), the crop a cover
    raster took (``"centred"`` -- the renderer centres the placement's cut
    shares in the region; the manifest records it), and the fit that was
    applied -- what the preflight judges and the golden geometry compares."""

    slot_id: str
    candidate_id: str
    rect: library.Rect
    kind: str
    ppi: float | None = None
    crop: str | None = None
    fit: str | None = None


@dataclass(frozen=True, slots=True)
class RenderedPage:
    """One physical page as it was drawn: which template and variant, its
    size, the placements it drew and the strings it set."""

    index: int
    template_id: str
    variant_id: str
    width_mm: float
    height_mm: float
    placements: tuple[Placed, ...]
    texts: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RenderResult:
    """The book as it was rendered: the PDF bytes and what they carry -- the
    pages with their geometry, the pinned font files the text was set in
    (all embedded by the renderer), the language, and the input hash of the
    plan it was rendered from."""

    pdf: bytes
    pages: tuple[RenderedPage, ...]
    fonts: tuple[str, ...]
    language: str
    input_hash: str

    def as_manifest(self, *, plan_manifest: dict) -> dict:
        """The render's manifest: the plan manifest it was rendered from --
        extended, never duplicated -- with the pages, their sizes, the
        placements and the fonts. The files and the content hashes are the
        service's to add where the bytes are stored."""
        return {
            "plan": plan_manifest,
            "render": {
                "version": "1",
                "language": self.language,
                "input_hash": self.input_hash,
                "fonts": list(self.fonts),
                "pages": [
                    {
                        "index": page.index,
                        "template": page.template_id,
                        "variant": page.variant_id,
                        "width_mm": round(page.width_mm, 3),
                        "height_mm": round(page.height_mm, 3),
                        "placements": [
                            {
                                "slot": placed.slot_id,
                                "candidate": placed.candidate_id,
                                "rect_mm": [
                                    round(placed.rect.x, 3),
                                    round(placed.rect.y, 3),
                                    round(placed.rect.w, 3),
                                    round(placed.rect.h, 3),
                                ],
                                "kind": placed.kind,
                                "ppi": round(placed.ppi, 1) if placed.ppi else None,
                                "crop": placed.crop,
                                "fit": placed.fit,
                            }
                            for placed in page.placements
                        ],
                        "texts": list(page.texts),
                    }
                    for page in self.pages
                ],
            },
        }


# -- the pinned faces --------------------------------------------------------


def _font_path(font_file: str):
    path = capacity.font_root() / font_file
    if not path.is_file():
        raise capacity.FontMissing(font_file, capacity.font_root())
    return path


@lru_cache(maxsize=32)
def _registered(font_file: str) -> str:
    """The registered name of one pinned face; the name is the file's own,
    prefixed so it can collide with nothing ReportLab knows. Registering is
    global and idempotent: the same file registers once per process."""
    name = f"travelbook-{font_file.replace('/', '-')}"
    if name not in pdfmetrics.getRegisteredFontNames():
        registerFont(TTFont(name, str(_font_path(font_file))))
    return name


@lru_cache(maxsize=64)
def _face(font_file: str) -> TTFont:
    """The ``TTFont`` of one pinned file, for measurement and glyph
    coverage -- the matcher's own object, built on the same path, the
    registry of ReportLab never touched."""
    return TTFont(f"pinned:{font_file}", str(_font_path(font_file)))


# The families the SVG documents name, to the pinned files of each weight
# and style. A family the vocabulary does not know is refused.
_FAMILIES = {
    "Lato": {
        ("normal", "normal"): "lato/Lato-Regular.ttf",
        ("bold", "normal"): "lato/Lato-Bold.ttf",
        ("normal", "italic"): "lato/Lato-Italic.ttf",
        ("bold", "italic"): "lato/Lato-BoldItalic.ttf",
    },
    "Noto Serif": {
        ("normal", "normal"): "noto/NotoSerif-Regular.ttf",
        ("bold", "normal"): "noto/NotoSerif-Bold.ttf",
        ("normal", "italic"): "noto/NotoSerif-Italic.ttf",
        ("bold", "italic"): "noto/NotoSerif-BoldItalic.ttf",
    },
}


def _resolve_family(family: str, weight: str, style: str) -> tuple[str, str]:
    """The registered face an SVG text draws with: the first family of the
    document's list the pinned vocabulary knows, at the weight and style it
    asks -- never a substitute face."""
    for name in (part.strip().strip("'\"") for part in family.split(",")):
        variants = _FAMILIES.get(name)
        if variants is None:
            continue
        key = (
            "bold" if weight == "bold" else "normal",
            "italic" if style == "italic" else "normal",
        )
        font_file = variants.get(key)
        if font_file is None:
            break
        return _registered(font_file), font_file
    raise RenderRefusal(
        "svg_font",
        0,
        None,
        f"the document names the family {family!r}, which the pinned vocabulary does not carry",
    )


_FONTS = svgdraw.Fonts(_resolve_family)


# -- measurement (the matcher's discipline, the renderer's ink) --------------


def _width_mm(face: TTFont, text: str, size_pt: float) -> float:
    return face.stringWidth(text, size_pt) * MM_PER_PT * MEASURE_SAFETY


def _wrap(spec: capacity.TextSpec, text: str, face: TTFont) -> tuple[str, ...]:
    """The lines the slot holds: the measurer's discipline -- a newline
    starts a line, a blank line stays a line, whole words filled greedily.
    What the matcher accepted is what the renderer lays."""
    lines: list[str] = []
    for paragraph in text.split("\n"):
        if not paragraph.strip():
            lines.append("")
            continue
        current = ""
        for word in _WORD_SEPARATOR.split(paragraph):
            if not word:
                continue
            candidate = word if not current else f"{current} {word}"
            if _width_mm(face, candidate, spec.size_pt) <= spec.width_mm + 1e-9:
                current = candidate
                continue
            if current:
                lines.append(current)
            current = word
        if current:
            lines.append(current)
    return tuple(lines)


def _check_glyphs(face: TTFont, text: str, *, page: int, slot: str, font_file: str) -> None:
    """Every character must have a glyph in its face: a missing one is a
    refusal here, before the blank box would print."""
    coverage = face.face.charToGlyph
    for character in text:
        if ord(character) not in coverage:
            raise RenderRefusal(
                "missing_glyph",
                page,
                slot,
                f"the face {font_file!r} carries no glyph for {character!r} "
                f"(U+{ord(character):04X})",
            )


# -- the walk ----------------------------------------------------------------


@dataclass(slots=True)
class _Book:
    """The renderer's walk over one plan: what it has drawn so far."""

    plan: object
    fills: dict
    language: str
    fonts_used: set = field(default_factory=set)
    texts_by_page: dict = field(default_factory=dict)


def _layout_of(plan, page):
    """The unit layout that prints this page (None for the book's own
    service and padding pages)."""
    if page.role != "unit":
        return None
    for layout in plan.layouts:
        if layout.unit_id == page.unit_id:
            return layout
    return None


def render_book(plan, *, fills: dict[str, Fill], language: str) -> RenderResult:
    """Render the plan: the PDF bytes and what they carry. The plan must be
    whole (unblocked); the fills carry every placed candidate's decoded
    content."""
    if language not in LANGUAGES:
        raise RenderRefusal(
            "language",
            0,
            None,
            f"{language!r} is no language of the book: one of {list(LANGUAGES)}",
        )
    if plan.blocked:
        raise RenderRefusal("plan_blocked", 0, None, "a blocked plan renders nothing")
    book = _Book(plan=plan, fills=dict(fills), language=language)
    buffer = io.BytesIO()
    canvas = Canvas(
        buffer,
        pagesize=(PAGE_W_PT, PAGE_H_PT),
        invariant=1,  # the bytes depend on nothing but what was drawn
        pageCompression=1,
    )
    canvas.setTitle("TravelBook")
    canvas.setAuthor("TravelBook")
    drawn: list[dict] = []
    for page in plan.pages:
        drawn.append(_render_page(canvas, book, page))
        canvas.showPage()
    canvas.save()
    return RenderResult(
        pdf=buffer.getvalue(),
        pages=tuple(_page_record(entry) for entry in drawn),
        fonts=tuple(sorted(book.fonts_used)),
        language=language,
        input_hash=plan.input_hash,
    )


def _page_record(entry: dict) -> RenderedPage:
    return RenderedPage(
        index=entry["index"],
        template_id=entry["template"],
        variant_id=entry["variant"],
        width_mm=entry["width_mm"],
        height_mm=entry["height_mm"],
        placements=tuple(entry["placements"]),
        texts=tuple(entry["texts"]),
    )


def _render_page(canvas: Canvas, book: _Book, page) -> dict:
    record = library.template(page.template_id)
    if record is None:  # pragma: no cover - the plan only names library ids
        raise RenderRefusal(
            "template_missing", page.index, None, f"the library holds no {page.template_id!r}"
        )
    layout = _layout_of(book.plan, page)
    offset = page.index - layout.page_index if layout is not None else 0
    placements = {
        placement.slot_id: placement
        for placement in (layout.placements if layout is not None else ())
        if placement.page == offset
    }
    chosen = {slot.id: slot for slot in record.variant_slots(page.variant_id, offset)}

    drawables: list[tuple[int, int, str, object]] = []
    for decoration in record.page(offset).decorations:
        drawables.append((decoration.z_index, 0, decoration.id, decoration))
    for slot_id, slot in chosen.items():
        drawables.append((slot.z_index, 1, slot_id, slot))
    drawables.sort(key=lambda item: (item[0], item[1], item[2]))

    placed: list[Placed] = []
    for _z, layer_rank, _item_id, item in drawables:
        if layer_rank == 0:
            _draw_decoration(canvas, book, page.index, item, record)
            continue
        placement = placements.get(item.id)
        if placement is None:
            if item.owned:
                _draw_label(canvas, book, page.index, item)
            # an unfilled content slot stays paper; the preflight judges every
            # content slot of the choice (slot_missing -- or the colophon
            # credits blank, which warns with its own code)
            continue
        fill = book.fills.get(placement.candidate_id)
        if fill is None:
            raise RenderRefusal(
                "component_missing",
                page.index,
                item.id,
                f"no content was handed in for {placement.candidate_id!r}",
            )
        placed.append(_draw_slot(canvas, book, page.index, item, fill, placement))
    entry = {
        "index": page.index,
        "template": page.template_id,
        "variant": page.variant_id,
        "width_mm": PAGE_W_MM,
        "height_mm": PAGE_H_MM,
        "placements": placed,
        "texts": tuple(book.texts_by_page.get(page.index, ())),
    }
    return entry


# -- text --------------------------------------------------------------------


def _draw_text_slot(
    canvas: Canvas, book: _Book, page_index: int, slot: library.Slot, fill: Fill, placement
) -> Placed:
    if fill.text is None:
        raise RenderRefusal(
            "component_missing",
            page_index,
            slot.id,
            f"the text component {placement.candidate_id!r} carries no text",
        )
    style = library.styles()[slot.style]
    spec = library.text_spec(slot, slot.style)
    face = _face(style.file)
    _check_glyphs(face, fill.text, page=page_index, slot=slot.id, font_file=style.file)
    lines = _wrap(spec, fill.text, face)
    if lines:
        widest = max(_width_mm(face, line, spec.size_pt) for line in lines)
        if widest > spec.width_mm + 1e-9:
            raise RenderRefusal(
                "word_too_wide",
                page_index,
                slot.id,
                f"a word of {placement.candidate_id!r} is wider than "
                f"the slot's {spec.width_mm:g} mm",
            )
    line_mm = spec.leading_pt * MM_PER_PT
    holds = int((slot.rect.h + 1e-9) // line_mm)
    if len(lines) > holds:
        raise RenderRefusal(
            "too_many_lines",
            page_index,
            slot.id,
            f"the text needs {len(lines)} lines, the slot holds {holds}",
        )
    size_pt = style.pt
    baseline_mm = slot.rect.y + face.face.ascent / 1000.0 * size_pt * MM_PER_PT
    x_pt = slot.rect.x * PT_PER_MM
    book.fonts_used.add(style.file)
    book.texts_by_page.setdefault(page_index, []).extend(lines)
    canvas.saveState()
    try:
        canvas.setFont(_registered(style.file), size_pt)
        canvas.setFillColor(style.color)
        for index, line in enumerate(lines):
            canvas.drawString(x_pt, PAGE_H_PT - (baseline_mm + index * line_mm) * PT_PER_MM, line)
    finally:
        canvas.restoreState()
    return Placed(slot_id=slot.id, candidate_id=placement.candidate_id, rect=slot.rect, kind="text")


def _draw_label(canvas: Canvas, book: _Book, page_index: int, slot: library.Slot) -> None:
    """The words a template owns, in the book's language."""
    words = slot.label or {}
    if book.language not in words:
        raise RenderRefusal(
            "label_missing",
            page_index,
            slot.id,
            f"the template authored no {book.language!r} words for {slot.id!r}",
        )
    text = words[book.language]
    style = library.styles()[slot.style]
    face = _face(style.file)
    _check_glyphs(face, text, page=page_index, slot=slot.id, font_file=style.file)
    book.fonts_used.add(style.file)
    book.texts_by_page.setdefault(page_index, []).append(text)
    size_pt = style.pt
    baseline_mm = slot.rect.y + face.face.ascent / 1000.0 * size_pt * MM_PER_PT
    canvas.saveState()
    try:
        canvas.setFont(_registered(style.file), size_pt)
        canvas.setFillColor(style.color)
        canvas.drawString(slot.rect.x * PT_PER_MM, PAGE_H_PT - baseline_mm * PT_PER_MM, text)
    finally:
        canvas.restoreState()


# -- rasters -----------------------------------------------------------------


def _refuse_outside_unit(page_index: int, slot_id: str, window, cut) -> None:
    """A crop geometry outside its unit is refused by name before anything
    is drawn (F4): the window's shares must lie in [0, 1] and the ``cut``'s
    in [0, 1). A window outside the source would crop what is not there and
    a cut at or past unity would leave nothing to draw -- the PIL
    ValueError those gave today was unnamed."""
    if window is not None:
        w_x, w_y, w_w, w_h = window
        if (
            w_x < 0.0
            or w_y < 0.0
            or w_w <= 0.0
            or w_h <= 0.0
            or w_x + w_w > 1.0 + 1e-9
            or w_y + w_h > 1.0 + 1e-9
        ):
            raise RenderRefusal(
                "crop_invalid",
                page_index,
                slot_id,
                f"the window {window!r} leaves the source: its shares must satisfy "
                "x, y >= 0, w, h > 0 and x + w, y + h <= 1",
            )
    if cut is not None:
        cut_w, cut_h = cut
        if cut_w < 0.0 or cut_h < 0.0 or cut_w >= 1.0 or cut_h >= 1.0:
            raise RenderRefusal(
                "crop_invalid",
                page_index,
                slot_id,
                f"the cut {cut!r} is outside [0, 1): what the crop takes away "
                "must leave something to draw",
            )


def _region_px(image: Image.Image, window) -> tuple[int, int, int, int]:
    """The part of the source the placement shows: the whole image, or the
    window's fraction of it, in pixels."""
    width, height = image.size
    if window is None:
        return (0, 0, width, height)
    wx, wy, ww, wh = window
    return (
        round(wx * width),
        round(wy * height),
        round((wx + ww) * width),
        round((wy + wh) * height),
    )


def _centre_crop(source_aspect: float, box_aspect: float) -> tuple[float, float]:
    """The largest centre crop of the box's aspect inside the source, as
    shares of it -- the matcher's own metric for a placement that carries
    none."""
    if source_aspect > box_aspect:
        return (box_aspect / source_aspect, 1.0)
    return (1.0, source_aspect / box_aspect)


def effective_ppi(
    image_size: tuple[int, int],
    *,
    window,
    cut,
    fit: str | None,
    rect: library.Rect,
) -> float:
    """The ppi of a raster as the page draws it: the source pixels the drawn
    region covers, over the drawn millimetres, AFTER the crop, in the
    orientation the picture is drawn in. ``image_size`` is the size of the
    file the renderer draws -- the oriented proxy ``ImageOps.exif_transpose``
    made of it, NOT the original file, when the original carries an EXIF
    orientation (the renderer honours it; the preflight orientates the same
    way). The geometry mirrors ``_draw_raster_slot``: a ``cover`` fit takes
    the placement's ``cut`` shares (or the centred aspect crop, when the
    placement names none) away from the region and draws the rest over the
    whole slot; a ``contain`` fit draws the uncropped region at its aspect
    inside the slot (F5). The preflight judges this figure (``low_ppi``,
    ``ppi_below_min``) and the render manifest carries it."""
    width, height = image_size
    if window is not None:
        _w_x, _w_y, w_w, w_h = window
        width, height = round(width * w_w), round(height * w_h)
    if fit == "cover":
        if cut is not None:
            share_w = 1.0 - cut[0]
        else:
            share_w = _centre_crop(width / height, rect.w / rect.h)[0]
        drawn_px = width * share_w
        drawn_mm = rect.w
    else:
        aspect = width / height
        drawn_mm = rect.w if aspect >= rect.w / rect.h else rect.h * aspect
        drawn_px = width
    return drawn_px / (drawn_mm / 25.4)


def _draw_raster_slot(
    canvas: Canvas, book: _Book, page_index: int, slot: library.Slot, fill: Fill, placement
) -> Placed:
    if fill.image is None:
        raise RenderRefusal(
            "component_missing",
            page_index,
            slot.id,
            f"the raster component {placement.candidate_id!r} carries no picture",
        )
    image = ImageOps.exif_transpose(fill.image)
    window = placement.window or slot.source_window
    _refuse_outside_unit(page_index, slot.id, window, placement.cut)
    left, top, right, bottom = _region_px(image, window)
    region = image.crop((left, top, right, bottom))
    region_width, region_height = region.size
    fit = fill.fit or slot.fit or "contain"
    if fit == "cover":
        cut_w, cut_h = (
            placement.cut
            if placement.cut
            else _centre_crop(region_width / region_height, slot.rect.w / slot.rect.h)
        )
        # ``cut`` is what the crop TAKES AWAY (the matcher's own metric, the
        # share of the region's width and of its height): what stays is the
        # rest, centred.
        share_w, share_h = (1.0 - cut_w, 1.0 - cut_h)
        crop_w, crop_h = region_width * share_w, region_height * share_h
        offset_x = (region_width - crop_w) / 2
        offset_y = (region_height - crop_h) / 2
        drawn = region.crop(
            (
                round(offset_x),
                round(offset_y),
                round(offset_x + crop_w),
                round(offset_y + crop_h),
            )
        )
    else:
        drawn = region
    ppi = effective_ppi(
        image.size,
        window=window,
        cut=placement.cut,
        fit=fit,
        rect=slot.rect,
    )
    x_pt = slot.rect.x * PT_PER_MM
    y_pt = PAGE_H_PT - (slot.rect.y + slot.rect.h) * PT_PER_MM
    w_pt = slot.rect.w * PT_PER_MM
    h_pt = slot.rect.h * PT_PER_MM
    canvas.saveState()
    try:
        path = canvas.beginPath()
        path.rect(x_pt, y_pt, w_pt, h_pt)
        canvas.clipPath(path, stroke=0, fill=0)
        if fit == "contain":
            aspect = region_width / region_height
            box_aspect = slot.rect.w / slot.rect.h
            if aspect >= box_aspect:
                draw_w, draw_h = w_pt, w_pt / aspect
            else:
                draw_h, draw_w = h_pt, h_pt * aspect
            dx = x_pt + (w_pt - draw_w) / 2
            dy = y_pt + (h_pt - draw_h) / 2
        else:
            dx, dy, draw_w, draw_h = x_pt, y_pt, w_pt, h_pt
        canvas.drawImage(ImageReader(drawn), dx, dy, draw_w, draw_h, mask="auto")
    finally:
        canvas.restoreState()
    return Placed(
        slot_id=slot.id,
        candidate_id=placement.candidate_id,
        rect=slot.rect,
        kind="raster",
        ppi=ppi,
        crop="centred" if fit == "cover" else None,
        fit=fit,
    )


# -- vectors -----------------------------------------------------------------


def _draw_vector_slot(
    canvas: Canvas, book: _Book, page_index: int, slot: library.Slot, fill: Fill, placement
) -> Placed:
    if fill.svg is None:
        raise RenderRefusal(
            "component_missing",
            page_index,
            slot.id,
            f"the vector component {placement.candidate_id!r} carries no drawing",
        )
    drawn: list[svgdraw.DrawnText] = []
    x_pt = slot.rect.x * PT_PER_MM
    y_pt = PAGE_H_PT - (slot.rect.y + slot.rect.h) * PT_PER_MM
    w_pt = slot.rect.w * PT_PER_MM
    h_pt = slot.rect.h * PT_PER_MM
    canvas.saveState()
    try:
        path = canvas.beginPath()
        path.rect(x_pt, y_pt, w_pt, h_pt)
        canvas.clipPath(path, stroke=0, fill=0)
        svgdraw.draw(
            canvas,
            fill.svg,
            slot.rect.x,
            slot.rect.y,
            slot.rect.w,
            slot.rect.h,
            _FONTS,
            prefix=f"page {page_index} slot {slot.id}",
            texts=drawn,
        )
    finally:
        canvas.restoreState()
    for text in drawn:
        face = _face(text.font_file)
        _check_glyphs(face, text.content, page=page_index, slot=slot.id, font_file=text.font_file)
        book.fonts_used.add(text.font_file)
        book.texts_by_page.setdefault(page_index, []).append(text.content)
    return Placed(
        slot_id=slot.id, candidate_id=placement.candidate_id, rect=slot.rect, kind="vector"
    )


# -- decorations -------------------------------------------------------------


def _draw_decoration(
    canvas: Canvas, book: _Book, page_index: int, decoration: library.Decoration, record
) -> None:
    """A drawing the template owns: a typed decoration through the decor
    package's own placement (the door the matcher filled it by, ADR-0056),
    an untyped rule as the v0.3 rule line."""
    if decoration.decor_type is None:
        canvas.saveState()
        try:
            canvas.setStrokeColor(RULE_COLOUR)
            canvas.setLineWidth(RULE_WIDTH_MM * PT_PER_MM)
            canvas.line(
                decoration.rect.x * PT_PER_MM,
                PAGE_H_PT - decoration.rect.y * PT_PER_MM,
                decoration.rect.right * PT_PER_MM,
                PAGE_H_PT - decoration.rect.bottom * PT_PER_MM,
            )
        finally:
            canvas.restoreState()
        return
    resolved = decor_library.decor(decoration.decor_type)
    inscription = None
    if decoration.word:
        words = decoration.word
        if book.language not in words:
            raise RenderRefusal(
                "label_missing",
                page_index,
                decoration.id,
                f"the template authored no {book.language!r} word for the stamp {decoration.id!r}",
            )
        inscription = words[book.language]
    prefix = f"{record.id}-p{page_index}-{decoration.id}"
    graphic = decor_placement(
        resolved,
        ArtSlot(width_mm=decoration.rect.w, height_mm=decoration.rect.h),
        decoration.z_index,
        None,
        template=record.id,
        inscription=inscription,
        id_prefix=prefix,
    )
    drawn: list[svgdraw.DrawnText] = []
    x_pt = decoration.rect.x * PT_PER_MM
    y_pt = PAGE_H_PT - (decoration.rect.y + decoration.rect.h) * PT_PER_MM
    w_pt = decoration.rect.w * PT_PER_MM
    h_pt = decoration.rect.h * PT_PER_MM
    canvas.saveState()
    try:
        path = canvas.beginPath()
        path.rect(x_pt, y_pt, w_pt, h_pt)
        canvas.clipPath(path, stroke=0, fill=0)
        svgdraw.draw(
            canvas,
            graphic.svg,
            decoration.rect.x,
            decoration.rect.y,
            decoration.rect.w,
            decoration.rect.h,
            _FONTS,
            prefix=prefix,
            texts=drawn,
        )
    finally:
        canvas.restoreState()
    for text in drawn:
        face = _face(text.font_file)
        _check_glyphs(
            face, text.content, page=page_index, slot=decoration.id, font_file=text.font_file
        )
        book.fonts_used.add(text.font_file)
        book.texts_by_page.setdefault(page_index, []).append(text.content)


# -- one slot ----------------------------------------------------------------


def _draw_slot(
    canvas: Canvas, book: _Book, page_index: int, slot: library.Slot, fill: Fill, placement
) -> Placed:
    """One slot's fill, by the kind the catalogue declares for its types."""
    if slot.is_raster:
        return _draw_raster_slot(canvas, book, page_index, slot, fill, placement)
    if slot.is_vector:
        return _draw_vector_slot(canvas, book, page_index, slot, fill, placement)
    return _draw_text_slot(canvas, book, page_index, slot, fill, placement)


__all__ = [
    "LANGUAGES",
    "PT_PER_MM",
    "Fill",
    "Placed",
    "RenderRefusal",
    "RenderResult",
    "RenderedPage",
    "effective_ppi",
    "render_book",
]
