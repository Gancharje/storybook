"""Pinned typefaces and a local proof of the actual SVG conversion."""

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from math import ceil, floor, isfinite

import pypdfium2
from fontTools.ttLib import TTFont as FontFile
from PIL import Image, ImageChops
from reportlab.graphics import renderPDF
from reportlab.graphics.shapes import Drawing, Group, String
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from svglib.svglib import svg2rlg

from travelbook.artwork.graphics import svg
from travelbook.core import fonts
from travelbook.core.text import unstorable

FAMILIES = {"Lato": "lato/Lato-Regular.ttf", "Noto Serif": "noto/NotoSerif-Regular.ttf"}
PT_PER_MM = 72 / 25.4


@dataclass(frozen=True)
class Face:
    family: str
    digest: str
    glyphs: frozenset[int]
    registered: str


def face(family):
    if family not in FAMILIES:
        raise svg.GraphicUnavailable("Unapproved font.")
    data = fonts.pinned_bytes(FAMILIES[family])
    if data is None:
        raise svg.GraphicUnavailable("Pinned font unavailable.")
    digest = sha256(data).hexdigest()
    name = "TravelBook-" + digest
    with FontFile(BytesIO(data)) as parsed:
        glyphs = frozenset(k for k, v in parsed.getBestCmap().items() if v != ".notdef")
    if name not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(name, BytesIO(data)))
    return Face(family, digest, glyphs, name)


def measure(font, text, size, width):
    if (
        not isinstance(text, str)
        or not text.strip()
        or len(text) > svg.MAX_TEXT
        or unstorable(text)
        or any(ord(c) not in font.glyphs for c in text)
        or any(c in text for c in "\r\n\t")
        or not 0 < size <= 20
        or width <= 0
    ):
        raise svg.GraphicUnavailable("Text or glyph unavailable.")
    measured = pdfmetrics.stringWidth(text, font.registered, size)
    if measured > width:
        raise svg.GraphicUnavailable("Text does not fit.")
    return measured


def line(root, font, text, x, y, size, width):
    measure(font, text, size, width)
    w, h = (float(root.attrib[k][:-2]) for k in ("width", "height"))
    ascent, descent = pdfmetrics.getAscentDescent(font.registered, size)
    if x < 0 or x + width > w or y - ascent < 0 or y - descent > h:
        raise svg.GraphicUnavailable("Text outside slot.")
    element = svg.child(
        root,
        "text",
        x=svg.number(x),
        y=svg.number(y),
        **{"font-family": font.family, "font-size": svg.number(size), "fill": "#243238"},
    )
    element.text = text


def _strings(node):
    if isinstance(node, String):
        yield node
    if isinstance(node, Group):
        for item in node.contents:
            yield from _strings(item)


def _compose(left, right):
    a, b, c, d, e, f = left
    g, h, i, j, k, m = right
    return (
        a * g + c * h,
        b * g + d * h,
        a * i + c * j,
        b * i + d * j,
        a * k + c * m + e,
        b * k + d * m + f,
    )


def _positioned_strings(node, transform=(1, 0, 0, 1, 0, 0)):
    if isinstance(node, String):
        yield node, transform
    elif isinstance(node, Group):
        matrix = _compose(transform, node.transform)
        for item in node.contents:
            yield from _positioned_strings(item, matrix)


def _point(matrix, x, y):
    a, b, c, d, e, f = matrix
    return (a * x + c * y + e, b * x + d * y + f)


def _check_geometry(run, matrix, x, y, height, size, measured, ascent, descent):
    # The converter's nested transforms must preserve the baseline, horizontal
    # advance and vertical font scale in physical PDF points, not just the
    # original SVG coordinates. No rotation, reflection or displacement.
    a, b, c, d, _, _ = matrix
    expected = (PT_PER_MM, 0, 0, PT_PER_MM, x * PT_PER_MM, (height - y) * PT_PER_MM)
    actual = (a, b, c, d, *_point(matrix, run.x, run.y))
    if any(not isfinite(v) or abs(v - w) > 0.02 for v, w in zip(actual, expected, strict=True)):
        raise svg.GraphicUnavailable("Converted text geometry differs.")
    left, bottom = _point(matrix, run.x, run.y + descent)
    right, top = _point(matrix, run.x + measured, run.y + ascent)
    return (left, bottom, right, top)


def _check_glyphs(textpage, expected):
    # PDFium reports glyph boxes in PDF page coordinates. Check the actual
    # non-space glyph sequence and that each glyph belongs to its intended
    # physical run. Spaces and generated line breaks do not carry ink.
    actual = []
    for index in range(textpage.count_chars()):
        char = textpage.get_text_range(index, 1)
        if char and not char.isspace():
            actual.append((char, textpage.get_charbox(index)))
    wanted = [(char, bounds) for text, bounds in expected for char in text if not char.isspace()]
    if len(actual) != len(wanted):
        raise svg.GraphicUnavailable("Proof lost glyphs.")
    for (char, box), (target, bounds) in zip(actual, wanted, strict=True):
        if char != target:
            raise svg.GraphicUnavailable("Proof lost glyphs.")
        left, bottom, right, top = box
        x0, y0, x1, y1 = bounds
        if (
            not all(isfinite(v) for v in box)
            or right < left
            or top < bottom
            or left < x0 - 1.5
            or right > x1 + 1.5
            or bottom < y0 - 1.5
            or top > y1 + 1.5
        ):
            raise svg.GraphicUnavailable("Rendered glyph geometry differs.")


def _text_reference(drawing, runs):
    """Render only the verified text runs, without any covering graphics.

    Use the same physical page, font bytes, transformed baselines and PDFium
    raster scale. The reference has no clipping paths or later paint layers.
    This is an in-process comparison, not a platform-dependent golden image.
    """
    reference = Drawing(drawing.width, drawing.height)
    for run, matrix in runs:
        group = Group()
        group.transform = matrix
        group.add(run)
        reference.add(group)
    doc = pypdfium2.PdfDocument(renderPDF.drawToString(reference))
    try:
        page = doc[0]
        try:
            bitmap = page.render(scale=1)
            try:
                return bitmap.to_pil().convert("RGB")
            finally:
                bitmap.close()
        finally:
            page.close()
    finally:
        doc.close()


def _check_visibility(image, reference, positioned, height):
    """Check actual ink and inter-glyph whitespace in each expected run.

    Local graphics use clear white text zones. Refuse rather than certify
    an unapproved background, clipping, or occlusion inside the ink extent.
    A small channel tolerance permits raster rounding, not missing strokes.
    """
    if image.size != reference.size:
        raise svg.GraphicUnavailable("Text visibility proof dimensions differ.")
    for _, (left, bottom, right, top) in positioned:
        box = (
            max(0, floor(left) - 2),
            max(0, floor(height * PT_PER_MM - top) - 2),
            min(image.width, ceil(right) + 2),
            min(image.height, ceil(height * PT_PER_MM - bottom) + 2),
        )
        with reference.crop(box) as expected, image.crop(box) as actual:
            with Image.new("RGB", expected.size, "white") as white:
                ink = ImageChops.difference(expected, white).getbbox()
            if ink is None:
                raise svg.GraphicUnavailable("Blank rendered text region.")
            # Compare inside the isolated glyph extent, including counters
            # and spaces. A dark covering bar can fill those white pixels;
            # a white covering bar removes ink. Both must fail.
            with (
                expected.crop(ink) as wanted,
                actual.crop(ink) as visible,
                ImageChops.difference(wanted, visible) as delta,
            ):
                if any(high > 16 for _, high in delta.getextrema()):
                    raise svg.GraphicUnavailable("Rendered text is occluded or differs.")


def proof(data, manifest):
    """Convert the validated SVG, bind actual text runs to exact font bytes,
    then render PDF pixels. No system font is accepted as the proof face.
    """
    (width, height), root = svg.parse(data)
    expected = []
    for element in root.iter("text"):
        font = face(element.attrib["font-family"])
        if manifest["font_hashes"].get(font.family) != font.digest:
            raise svg.GraphicUnavailable("Font identity changed.")
        expected.append((element, font))
    try:
        drawing = svg2rlg(BytesIO(data))
        if drawing is None:
            raise svg.GraphicUnavailable("SVG conversion failed.")
        runs = list(_positioned_strings(drawing))
        positioned = []
        if len(runs) != len(expected):
            raise svg.GraphicUnavailable("SVG text conversion differs.")
        for (run, matrix), (element, font) in zip(runs, expected, strict=True):
            text = element.text
            if run.text != text:
                raise svg.GraphicUnavailable("SVG text conversion differs.")
            # The SVG conversion supplies geometry; explicitly bind the PDF
            # text run to the authenticated face, never a converter fallback.
            run.fontName = font.registered
            size = float(element.attrib["font-size"])
            if abs(run.fontSize - size) > 0.0001:
                raise svg.GraphicUnavailable("SVG font size differs.")
            x = float(element.attrib["x"])
            y = float(element.attrib["y"])
            measured = measure(font, text, size, width - x)
            ascent, descent = pdfmetrics.getAscentDescent(font.registered, size)
            if x < 0 or x + measured > width or y - ascent < 0 or y - descent > height:
                raise svg.GraphicUnavailable("Converted text overflows.")
            bounds = _check_geometry(run, matrix, x, y, height, size, measured, ascent, descent)
            positioned.append((text, bounds))
        pdf = renderPDF.drawToString(drawing)
        doc = pypdfium2.PdfDocument(pdf)
        try:
            page = doc[0]
            try:
                if any(
                    abs(a - b) > 0.1
                    for a, b in zip(
                        page.get_size(), (width * PT_PER_MM, height * PT_PER_MM), strict=True
                    )
                ):
                    raise svg.GraphicUnavailable("Proof dimensions differ.")
                textpage = page.get_textpage()
                try:
                    _check_glyphs(textpage, positioned)
                finally:
                    textpage.close()
                bitmap = page.render(scale=1)
                try:
                    if positioned:
                        with (
                            bitmap.to_pil().convert("RGB") as image,
                            _text_reference(drawing, runs) as reference,
                        ):
                            _check_visibility(image, reference, positioned, height)
                finally:
                    bitmap.close()
            finally:
                page.close()
        finally:
            doc.close()
    except svg.GraphicUnavailable:
        raise
    except Exception as error:
        raise svg.GraphicUnavailable("Local proof unavailable.") from error
    return True
