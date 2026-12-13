"""Pinned typefaces and a local proof of the actual SVG conversion."""

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO

import pypdfium2
from fontTools.ttLib import TTFont as FontFile
from reportlab.graphics import renderPDF
from reportlab.graphics.shapes import Group, String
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


def proof(data, manifest):
    """Convert the validated SVG, bind actual text runs to exact font bytes,
    then render PDF pixels. No system font is accepted as the proof face.
    """
    width, height = svg.validate(data)
    from xml.etree import ElementTree as ET

    root = ET.fromstring(data)
    expected = []
    for element in root.iter(f"{{{svg.NS}}}text"):
        font = face(element.attrib["font-family"])
        if manifest["font_hashes"].get(font.family) != font.digest:
            raise svg.GraphicUnavailable("Font identity changed.")
        expected.append((element, font))
    try:
        drawing = svg2rlg(BytesIO(data))
        if drawing is None:
            raise svg.GraphicUnavailable("SVG conversion failed.")
        runs = list(_strings(drawing))
        if len(runs) != len(expected):
            raise svg.GraphicUnavailable("SVG text conversion differs.")
        for run, (element, font) in zip(runs, expected, strict=True):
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
                    actual = "".join(textpage.get_text_range().split())
                    if any("".join(e.text.split()) not in actual for e, _ in expected):
                        raise svg.GraphicUnavailable("Proof lost glyphs.")
                finally:
                    textpage.close()
                bitmap = page.render(scale=1)
                try:
                    if (
                        bitmap.to_pil().convert("RGB").getextrema() == ((255, 255),) * 3
                        and expected
                    ):
                        raise svg.GraphicUnavailable("Blank rendered proof.")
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
