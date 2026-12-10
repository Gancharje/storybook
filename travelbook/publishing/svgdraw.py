"""The project's own SVG subset, drawn on the print canvas.

Every vector a page carries -- an information graphic of PR-21, a schematic
map, a decoration of the ``artwork.decor`` package -- was written by this
repository's own writer (``artwork.graphics.svg.Document``), against a fixed
whitelist of elements and attributes, with millimetre coordinates and a
top-left origin. The renderer reads exactly that subset and nothing else:
this module parses the document strictly (an expat parser that refuses a
document type declaration before it hands out anything, so no DTD and no
entity ever reaches the tree), checks every element and every attribute
against the whitelist the writer honours, and draws what remains on the
ReportLab canvas of ``travelbook.publishing.render`` as vectors -- shapes as
shapes, text as text in the embedded pinned fonts, and an image only as the
base64 PNG the writer itself embedded, decoded locally. Nothing is fetched,
nothing is rasterized through a foreign engine, and a document that carries
anything outside the whitelist is refused with a named code
(``svg_element``, ``svg_attribute``, ``svg_path``, ``svg_image`` ...), never
skipped. A text run whose anchored extent leaves the viewBox is refused too
(``svg_text_overflow``, before anything of the document is drawn): the
project's own rule that overflow is never fixed by clipping holds for the
vector drawings as it holds for the text slots.

Coordinates: the document speaks millimetres, y growing downwards. The
canvas state the caller gives is a rectangle whose local coordinates grow
upwards in points (ReportLab); the interpreter maps point by point, so a
path's curves are converted in the document's own space and every point --
anchors included -- crosses once, consistently. Text stays text: the
document names a family and a weight, the caller's ``Fonts`` resolves them
to a registered pinned face, and the drawn strings are collected for the
renderer's glyph check.

The path grammar is the writer's whole vocabulary -- M, L, H, V, C, S, Q, T,
A (elliptical arcs, converted to cubic curves), Z, and the relative forms --
because the icon vocabulary draws curves and arcs. An elliptical arc is
converted by the standard endpoint-to-centre parameterization of the SVG
specification, then emitted as cubic curves, so the drawn shape does not
depend on an arc operator the print format lacks.
"""

from __future__ import annotations

import base64
import binascii
import io
import math
import re
import xml.parsers.expat as expat
from dataclasses import dataclass

from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfgen.canvas import Canvas

# Millimetres to points.
PT_PER_MM = 72.0 / 25.4

# The namespace the writer stamps on every document, and the one external
# reference an image may carry: the data URI of a PNG the package itself
# embedded.
NAMESPACE = "http://www.w3.org/2000/svg"
XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
_DATA_IMAGE = "data:image/png;base64,"

# How far the document's own size may drift from the rectangle it is drawn
# into before the draw is refused: the graphic is authored at the slot's
# geometry; a real drift means the wrong component is in the slot.
_SIZE_TOLERANCE = 0.02

# How far a text run may leave the viewBox before the draw is refused
# (``svg_text_overflow``): the writer's own allowance for the rounding of
# its width estimate (the ``_AT_EDGE`` of ``artwork.graphics.svg``), whose
# numbers come from the same pinned faces. Overflow is never fixed by
# clipping (spec/04: "no clipping"), so the interpreter refuses before
# anything of the document is drawn.
_TEXT_EDGE_MM = 0.2


class SvgRefused(ValueError):
    """A document the interpreter refuses: a named code and a sentence."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


# -- the strict read --------------------------------------------------------


def _expanded(name: str, scope: dict[str, str]) -> str:
    """The ``ElementTree`` spelling of one name in one scope. A default
    namespace applies to element names; it never applies to attribute names."""
    if ":" in name:
        prefix, local = name.split(":", 1)
        uri = scope.get(prefix)
        if uri is None:
            raise expat.ExpatError(f"the prefix {prefix!r} of {name!r} is not declared")
        return f"{{{uri}}}{local}"
    uri = scope.get("")
    return f"{{{uri}}}{name}" if uri else name


def parse(text: str | bytes):
    """The root element of a drawing, read strictly: no document type
    declaration and no entity ever reaches the tree."""
    parser = expat.ParserCreate()
    builder = _TreeBuilder()
    scopes: list[dict[str, str]] = [{}]

    def start(raw_name: str, raw_attrs: dict[str, str]) -> None:
        scope = dict(scopes[-1])
        for key, value in raw_attrs.items():
            if key == "xmlns":
                scope[""] = value
            elif key.startswith("xmlns:"):
                scope[key[len("xmlns:") :]] = value
        scopes.append(scope)
        attrs = {}
        for key, value in raw_attrs.items():
            if key == "xmlns" or key.startswith("xmlns:"):
                continue
            if ":" in key:
                attrs[_expanded(key, scope)] = value
            else:
                attrs[key] = value
        builder.start(_expanded(raw_name, scope), attrs)

    def end(raw_name: str) -> None:
        builder.end()

    def characters(data: str) -> None:
        if data:
            builder.data(data)

    def doctype(*_args: object) -> None:
        raise SvgRefused("svg_dtd", "the document declares a document type")

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = characters
    parser.StartDoctypeDeclHandler = doctype
    parser.buffer_text = True
    parser.Parse(text if isinstance(text, bytes) else text.encode("utf-8"), True)
    return builder.close()


@dataclass(slots=True)
class _Element:
    tag: str
    attrs: dict[str, str]
    children: list
    text: str

    def find(self, tag: str):
        for child in self.children:
            if child.tag == tag:
                return child
        return None


class _TreeBuilder:
    """A minimal element tree: tags with their attributes, children and
    text, in document order."""

    def __init__(self) -> None:
        self._stack: list[_Element] = []
        self.root: _Element | None = None

    def start(self, tag: str, attrs: dict[str, str]) -> None:
        element = _Element(tag, attrs, [], "")
        if self._stack:
            self._stack[-1].children.append(element)
        elif self.root is None:
            self.root = element
        else:
            raise SvgRefused("svg_document", "the document has two roots")
        self._stack.append(element)

    def end(self) -> None:
        if not self._stack:
            raise SvgRefused("svg_document", "the document closes an element it never opened")
        self._stack.pop()

    def data(self, text: str) -> None:
        if self._stack:
            self._stack[-1].text += text

    def close(self) -> _Element:
        if self.root is None:
            raise SvgRefused("svg_document", "the document holds no element")
        if self._stack:
            raise SvgRefused("svg_document", "the document holds an unclosed element")
        return self.root


# -- the whitelists ----------------------------------------------------------

# What each element may carry, beyond ``id``, which any element may hold.
# The writer of ``artwork.graphics.svg`` emits no others.
_ELEMENTS: dict[str, frozenset[str]] = {
    "svg": frozenset({"width", "height", "viewBox"}),
    "g": frozenset(
        {
            "clip-path",
            "fill",
            "fill-opacity",
            "opacity",
            "stroke",
            "stroke-width",
            "stroke-dasharray",
            "stroke-linecap",
            "stroke-linejoin",
            "transform",
        }
    ),
    "defs": frozenset(),
    "clipPath": frozenset(),
    "rect": frozenset(
        {
            "x",
            "y",
            "width",
            "height",
            "rx",
            "ry",
            "fill",
            "fill-opacity",
            "opacity",
            "stroke",
            "stroke-width",
        }
    ),
    "circle": frozenset({"cx", "cy", "r", "fill", "fill-opacity", "stroke", "stroke-width"}),
    "ellipse": frozenset(
        {"cx", "cy", "rx", "ry", "fill", "fill-opacity", "stroke", "stroke-width"}
    ),
    "line": frozenset(
        {"x1", "y1", "x2", "y2", "stroke", "stroke-width", "stroke-linecap", "stroke-dasharray"}
    ),
    "polyline": frozenset({"points", "fill", "stroke", "stroke-width", "stroke-linejoin"}),
    "polygon": frozenset({"points", "fill", "stroke", "stroke-width", "stroke-linejoin"}),
    "path": frozenset(
        {
            "d",
            "fill",
            "fill-opacity",
            "stroke",
            "stroke-width",
            "stroke-dasharray",
            "stroke-linecap",
            "stroke-linejoin",
        }
    ),
    "text": frozenset(
        {"x", "y", "font-family", "font-size", "font-weight", "font-style", "text-anchor", "fill"}
    ),
    "image": frozenset({"x", "y", "width", "height", "preserveAspectRatio", XLINK_HREF}),
}
# The forms of ``preserveAspectRatio`` the writer emits.
_PRESERVE = {"none", "xMidYMid meet", "xMidYMid slice"}
# The paint attributes a group passes down to what it holds. The line cap
# and the line join travel with the stroke: the icon vocabulary asks for
# round ends on its group so every stroke inside draws with them (F1b).
_INHERITED = (
    "fill",
    "fill-opacity",
    "stroke",
    "stroke-width",
    "stroke-linecap",
    "stroke-linejoin",
)


# -- numbers and colours -----------------------------------------------------

_NUMBER = re.compile(r"[-+]?(?:[0-9]*\.[0-9]+|[0-9]+\.?)(?:[eE][-+]?[0-9]+)?")
_UNIT = re.compile(r"(-?[0-9.]+(?:[eE][-+]?[0-9]+)?)(mm|px)?")
_SPLIT = re.compile(r"[\s,]+")


def number(value: str, code: str = "svg_number") -> float:
    """One bare number of the document; anything else is refused."""
    if _NUMBER.fullmatch(value.strip()) is None:
        raise SvgRefused(code, f"{value!r} is no number this document may carry")
    return float(value)


def _length(value: str) -> float:
    """A length that may carry the writer's ``mm`` unit; the number is what
    the interpreter draws with."""
    match = _UNIT.fullmatch(value.strip())
    if match is None:
        raise SvgRefused("svg_number", f"{value!r} is no length this document may carry")
    return float(match.group(1))


def _colour(value: str) -> str | None:
    """A colour of the fixed hand: ``none`` or ``#rgb``/``#rrggbb``. No
    named colour, no ``rgb()`` -- the writer emits hex only."""
    if value == "none":
        return None
    if re.fullmatch(r"#[0-9a-fA-F]{3}|#[0-9a-fA-F]{6}", value):
        return value
    raise SvgRefused("svg_colour", f"{value!r} is no colour the fixed hand draws with")


def _floats(value: str, count: int, code: str) -> tuple[float, ...]:
    parts = [part for part in _SPLIT.split(value.strip()) if part]
    if len(parts) != count:
        raise SvgRefused(code, f"{value!r} does not name {count} numbers")
    return tuple(number(part, code) for part in parts)


# -- transforms --------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Matrix:
    """A 2x3 affine matrix of the document's own space (y downwards)."""

    a: float = 1.0
    b: float = 0.0
    c: float = 0.0
    d: float = 1.0
    e: float = 0.0
    f: float = 0.0

    def dot(self, x: float, y: float) -> tuple[float, float]:
        return (self.a * x + self.c * y + self.e, self.b * x + self.d * y + self.f)

    def then(self, earlier: Matrix) -> Matrix:
        """``self`` applied after ``earlier`` (the SVG transform list reads
        left to right: ``translate(...) scale(...)`` moves, then scales)."""
        return Matrix(
            a=self.a * earlier.a + self.c * earlier.b,
            b=self.b * earlier.a + self.d * earlier.b,
            c=self.a * earlier.c + self.c * earlier.d,
            d=self.b * earlier.c + self.d * earlier.d,
            e=self.a * earlier.e + self.c * earlier.f + self.e,
            f=self.b * earlier.e + self.d * earlier.f + self.f,
        )


_IDENTITY = Matrix()


def _transform(value: str) -> Matrix:
    """The writer's transform list: ``translate(x y)`` and ``scale(s)`` /
    ``scale(sx sy)``, in the order written. Anything else is refused."""
    found = Matrix()
    for call in re.finditer(r"(translate|scale)\s*\(([^)]*)\)", value):
        name, rest = call.group(1), call.group(2)
        numbers = [part for part in _SPLIT.split(rest.strip()) if part]
        if name == "translate":
            if len(numbers) == 1:
                found = Matrix(e=number(numbers[0], "svg_transform")).then(found)
            elif len(numbers) == 2:
                found = Matrix(
                    e=number(numbers[0], "svg_transform"),
                    f=number(numbers[1], "svg_transform"),
                ).then(found)
            else:
                raise SvgRefused("svg_transform", "translate names one or two numbers")
        elif len(numbers) == 1:
            uniform = number(numbers[0], "svg_transform")
            found = Matrix(a=uniform, d=uniform).then(found)
        elif len(numbers) == 2:
            found = Matrix(
                a=number(numbers[0], "svg_transform"),
                d=number(numbers[1], "svg_transform"),
            ).then(found)
        else:
            raise SvgRefused("svg_transform", "scale names one or two numbers")
    tail = re.sub(r"(translate|scale)\s*\([^)]*\)", "", value).strip()
    if tail:
        raise SvgRefused("svg_transform", f"{value!r} carries what the writer never emits")
    return found


# -- paths -------------------------------------------------------------------

_TOKEN = re.compile(r"[MLHVCSQTAZmlhvcsqtza]|[-+]?(?:[0-9]*\.[0-9]+|[0-9]+\.?)(?:[eE][-+]?[0-9]+)?")
_COMMANDS = frozenset("MLHVCSQTAZmlhvcsqtza")
_ARGUMENTS = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2, "A": 7, "Z": 0}


def _path_tokens(value: str):
    """The commands and their numbers, in order."""
    tokens = _TOKEN.findall(value)
    if not tokens:
        raise SvgRefused("svg_path", "the path names nothing")
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token not in _COMMANDS:
            raise SvgRefused(
                "svg_path", f"the path data of a drawing starts off a command: {token!r}"
            )
        count = _ARGUMENTS[token.upper()]
        numbers = []
        index += 1
        while index < len(tokens) and tokens[index] not in _COMMANDS:
            numbers.append(number(tokens[index], "svg_path"))
            index += 1
        if count and len(numbers) % count:
            raise SvgRefused("svg_path", f"the command {token!r} takes groups of {count} numbers")
        yield token, numbers


def _arc_to_bezier(x1, y1, rx, ry, phi, large, sweep, x2, y2):
    """The endpoint-to-centre conversion of the SVG specification: the arc
    from (x1, y1) to (x2, y2) on the ellipse of ``rx``/``ry`` rotated ``phi``
    degrees, as cubic curves in document coordinates. A degenerate arc of a
    zero radius is the straight line the specification makes of it."""
    if rx == 0 or ry == 0:
        return [(x1, y1, x2, y2, x2, y2)]
    rx, ry = abs(rx), abs(ry)
    phi_r = math.radians(phi % 360)
    cos_phi, sin_phi = math.cos(phi_r), math.sin(phi_r)
    dx, dy = (x1 - x2) / 2, (y1 - y2) / 2
    x1d = cos_phi * dx + sin_phi * dy
    y1d = -sin_phi * dx + cos_phi * dy
    lam = (x1d / rx) ** 2 + (y1d / ry) ** 2
    if lam > 1:
        root = math.sqrt(lam)
        rx, ry = rx * root, ry * root
    sign = -1 if large != sweep else 1
    numerator = rx * rx * ry * ry - rx * rx * y1d * y1d - ry * ry * x1d * x1d
    denominator = rx * rx * y1d * y1d + ry * ry * x1d * x1d
    if denominator == 0:
        raise SvgRefused("svg_path", "an arc of zero radii")
    factor = sign * math.sqrt(max(numerator / denominator, 0.0))
    cx_d = factor * rx * y1d / ry
    cy_d = -factor * ry * x1d / rx
    cx = cos_phi * cx_d - sin_phi * cy_d + (x1 + x2) / 2
    cy = sin_phi * cx_d + cos_phi * cy_d + (y1 + y2) / 2

    def angle(ux, uy, vx, vy):
        dot = ux * vx + uy * vy
        length = math.hypot(ux, uy) * math.hypot(vx, vy)
        if length == 0:
            return 0.0
        capped = max(-1.0, min(1.0, dot / length))
        result = math.acos(capped)
        if ux * vy - uy * vx < 0:
            result = -result
        return result

    theta1 = angle(1.0, 0.0, (x1d - cx_d) / rx, (y1d - cy_d) / ry)
    delta = angle((x1d - cx_d) / rx, (y1d - cy_d) / ry, (-x1d - cx_d) / rx, (-y1d - cy_d) / ry)
    if not sweep and delta > 0:
        delta -= 2 * math.pi
    elif sweep and delta < 0:
        delta += 2 * math.pi
    segments = max(1, math.ceil(abs(delta) / (math.pi / 2)))
    delta /= segments
    t = 4 / 3 * math.tan(delta / 4)

    def point(theta):
        px, py = rx * math.cos(theta), ry * math.sin(theta)
        return (cos_phi * px - sin_phi * py + cx, sin_phi * px + cos_phi * py + cy)

    def derivative(theta):
        dx_, dy_ = -rx * math.sin(theta), ry * math.cos(theta)
        return (cos_phi * dx_ - sin_phi * dy_, sin_phi * dx_ + cos_phi * dy_)

    curves = []
    theta = theta1
    px, py = x1, y1
    for _ in range(segments):
        nxt = theta + delta
        qx, qy = point(nxt)
        dp = derivative(theta)
        dq = derivative(nxt)
        curves.append((px + t * dp[0], py + t * dp[1], qx - t * dq[0], qy - t * dq[1], qx, qy))
        px, py = qx, qy
        theta = nxt
    return curves


# -- the interpreter ---------------------------------------------------------


class Fonts:
    """The pinned faces the interpreter draws with. ``resolve(family,
    weight, style) -> (font_name, font_file)`` is the renderer's own table:
    the document names a family and a weight, the renderer answers with a
    registered embedded face."""

    def __init__(self, resolve):
        self._resolve = resolve

    def face(self, family: str, weight: str, style: str) -> tuple[str, str]:
        return self._resolve(family, weight, style)


@dataclass(slots=True)
class DrawnText:
    """One text node the interpreter drew, for the renderer's glyph check."""

    content: str
    font_name: str
    font_file: str
    size_pt: float


@dataclass(slots=True)
class _Scope:
    """One open scope of the document: its transform, its inherited paint,
    the clip rectangle (a ``defs`` shape) that governs it, and the alpha the
    groups above it set (a group's ``opacity`` is the group's alpha, F1b)."""

    matrix: Matrix
    paint: dict
    clip: _Element | None
    alpha: float = 1.0

    def child(self, matrix, paint, clip, alpha: float | None = None) -> _Scope:
        return _Scope(matrix, paint, clip, self.alpha if alpha is None else alpha)


def draw(
    canvas: Canvas,
    document: str,
    x: float,
    y: float,
    width: float,
    height: float,
    fonts: Fonts,
    *,
    prefix: str,
    texts: list[DrawnText] | None = None,
) -> None:
    """Draw one document into the rectangle at (x, y) of ``width`` by
    ``height`` millimetres, in the canvas's current coordinate system (the
    rectangle's local space: +x right, +y up, origin at its bottom-left).

    ``texts`` collects the drawn strings; ``prefix`` names the drawing in
    refusal messages. The document's own size must match the rectangle
    within ``_SIZE_TOLERANCE``: a graphic drawn into a box of another
    geometry would lie about the page.
    """
    root = parse(document)
    if root.tag != f"{{{NAMESPACE}}}svg":
        raise SvgRefused(
            "svg_document", f"the root element is {root.tag!r}, not the svg of this project"
        )
    view = root.attrs.get("viewBox")
    if view is None:
        raise SvgRefused("svg_document", "the document names no viewBox")
    vx, vy, vw, vh = _floats(view, 4, "svg_document")
    if (vx, vy) != (0.0, 0.0) or vw <= 0 or vh <= 0:
        raise SvgRefused("svg_document", f"the viewBox {view!r} is not the writer's form")
    for document_size, box_size, side in ((vw, width, "width"), (vh, height, "height")):
        if abs(box_size - document_size) > max(document_size, box_size) * _SIZE_TOLERANCE + 1e-9:
            raise SvgRefused(
                "svg_size",
                f"the document is {document_size:g} mm {side} but the box is {box_size:g} mm "
                f"({prefix})",
            )
    geometry = (vh, width / vw * PT_PER_MM, height / vh * PT_PER_MM)
    clips: dict[str, _Element] = {}
    defs = root.find(f"{{{NAMESPACE}}}defs")
    if defs is not None:
        for clip in defs.children:
            if clip.tag != f"{{{NAMESPACE}}}clipPath":
                raise SvgRefused("svg_element", f"defs holds {clip.tag!r}, not a clip path")
            if len(clip.children) != 1 or clip.children[0].tag != f"{{{NAMESPACE}}}rect":
                raise SvgRefused("svg_element", "a clip path holds one rect")
            clips[clip.attrs.get("id", "")] = clip.children[0]
    _check_text_extents(root, geometry, fonts, width, height, prefix)
    canvas.saveState()
    canvas.translate(x * PT_PER_MM, y * PT_PER_MM)
    collected = texts if texts is not None else []
    try:
        _walk(
            canvas,
            root,
            _Scope(_IDENTITY, {}, None),
            clips,
            fonts,
            collected,
            geometry,
            prefix,
        )
    finally:
        canvas.restoreState()


def _walk(canvas, element, scope, clips, fonts, texts, geometry, prefix) -> None:
    space = f"{{{NAMESPACE}}}"
    if element.tag not in {space + name for name in _ELEMENTS}:
        raise SvgRefused("svg_element", f"{element.tag!r} is no element of this project ({prefix})")
    name = element.tag[len(space) :]
    allowed = _ELEMENTS[name]
    for key in element.attrs:
        if key != "id" and key not in allowed:
            raise SvgRefused(
                "svg_attribute", f"{name} carries {key!r}, which the writer never emits ({prefix})"
            )
    paint = dict(scope.paint)
    for key in _INHERITED:
        if key in element.attrs:
            paint[key] = element.attrs[key]
    matrix = scope.matrix
    if "transform" in element.attrs:
        matrix = matrix.then(_transform(element.attrs["transform"]))
    # The element's own ``opacity`` (a ``rect``'s whole-element alpha, F1a; a
    # group's alpha over everything it holds, F1b). A group hands it to what
    # it holds through the child scope; a shape draws with it at once.
    alpha = scope.alpha
    if "opacity" in element.attrs:
        alpha = max(0.0, min(1.0, number(element.attrs["opacity"], "svg_colour")))

    if name in ("svg", "defs"):
        for child in element.children:
            _walk(
                canvas,
                child,
                scope.child(matrix, paint, scope.clip),
                clips,
                fonts,
                texts,
                geometry,
                prefix,
            )
        return

    canvas.saveState()
    clip = scope.clip
    try:
        reference = element.attrs.get("clip-path")
        if reference is not None:
            match = re.fullmatch(r"url\(#([^)]+)\)", reference)
            if match is None:
                raise SvgRefused(
                    "svg_attribute", f"the clip reference {reference!r} is not the writer's form"
                )
            shape = clips.get(match.group(1))
            if shape is None:
                raise SvgRefused(
                    "svg_reference", f"the document clips to {reference!r}, which it never defines"
                )
            clip = shape
        if clip is not None:
            _clip_rect(canvas, clip, matrix, geometry)
        if name == "g":
            for child in element.children:
                _walk(
                    canvas,
                    child,
                    scope.child(matrix, paint, clip, alpha),
                    clips,
                    fonts,
                    texts,
                    geometry,
                    prefix,
                )
        elif name == "clipPath":
            pass  # the group that references it consumes the shape
        else:
            _draw_element(
                canvas, name, element, matrix, paint, alpha, fonts, texts, geometry, prefix
            )
    finally:
        canvas.restoreState()


def _scales(matrix: Matrix, geometry) -> tuple[float, float]:
    """How one document millimetre maps to local points on each axis."""
    _vh, scale_x, scale_y = geometry
    return (matrix.a * scale_x, matrix.d * scale_y)


def _local(x: float, y: float, matrix: Matrix, geometry) -> tuple[float, float]:
    """A point of the document in the rectangle's local points. The y axis
    crosses once here: the document grows downwards, the canvas upwards."""
    vh, scale_x, scale_y = geometry
    mx, my = matrix.dot(x, y)
    return (mx * scale_x, (vh - my) * scale_y)


def _clip_rect(canvas: Canvas, shape, matrix: Matrix, geometry) -> None:
    x = _length(shape.attrs.get("x", "0"))
    y = _length(shape.attrs.get("y", "0"))
    w = _length(shape.attrs.get("width", "0"))
    h = _length(shape.attrs.get("height", "0"))
    scale_x, scale_y = _scales(matrix, geometry)
    lx, ly = _local(x, y + h, matrix, geometry)
    path = canvas.beginPath()
    path.rect(lx, ly, w * scale_x, h * scale_y)
    canvas.clipPath(path, stroke=0, fill=0)


def _paint(canvas: Canvas, paint: dict, scale: float, alpha: float = 1.0) -> tuple[bool, bool]:
    """Set the canvas's paint from the scope; return whether a fill and a
    stroke are wanted. A shape of fill none and stroke none draws nothing.
    ``alpha`` is the whole-element alpha: the shape's own ``opacity`` (F1a)
    or the alpha the groups above it set (F1b). The writer's own use -- the
    map's label halo, a rect of a fill and no stroke -- means the alpha of
    the FILL; a shape that also strokes draws both inks at that alpha, which
    is the whole-element alpha the attribute names. An explicit
    ``fill-opacity`` keeps the fill's own."""
    fill = _colour(paint.get("fill", "none"))
    stroke = _colour(paint.get("stroke", "none"))
    if fill is not None:
        canvas.setFillColor(fill)
        fill_alpha = paint.get("fill-opacity")
        canvas.setFillAlpha(
            max(0.0, min(1.0, number(fill_alpha, "svg_colour"))) if fill_alpha else alpha
        )
    if stroke is not None:
        canvas.setStrokeColor(stroke)
        canvas.setStrokeAlpha(alpha)
        width = paint.get("stroke-width")
        canvas.setLineWidth(_length(str(width)) * scale if width is not None else 0.0)
        dashes = paint.get("stroke-dasharray")
        if dashes:
            parts = [part for part in _SPLIT.split(dashes) if part]
            canvas.setDash([_length(part) * scale for part in parts])
        else:
            canvas.setDash([])
        caps = {"butt": 0, "round": 1, "square": 2}
        cap = paint.get("stroke-linecap")
        if cap is not None:
            if cap not in caps:
                raise SvgRefused("svg_attribute", f"{cap!r} is no line cap the writer emits")
            canvas.setLineCap(caps[cap])
        joins = {"miter": 0, "round": 1, "bevel": 2}
        join = paint.get("stroke-linejoin")
        if join is not None:
            if join not in joins:
                raise SvgRefused("svg_attribute", f"{join!r} is no line join the writer emits")
            canvas.setLineJoin(joins[join])
    return (fill is not None, stroke is not None)


def _draw_element(
    canvas, name, element, matrix, paint, alpha, fonts, texts, geometry, prefix
) -> None:
    scale_x, scale_y = _scales(matrix, geometry)
    do_fill, do_stroke = _paint(canvas, paint, (scale_x + scale_y) / 2, alpha)
    if name == "rect":
        x = _length(element.attrs.get("x", "0"))
        y = _length(element.attrs.get("y", "0"))
        w = _length(element.attrs.get("width", "0"))
        h = _length(element.attrs.get("height", "0"))
        rx = _length(element.attrs["rx"]) if "rx" in element.attrs else 0.0
        lx, ly = _local(x, y + h, matrix, geometry)
        if rx > 0:
            path = canvas.beginPath()
            path.roundRect(lx, ly, w * scale_x, h * scale_y, min(rx * scale_x, w * scale_x / 2))
            canvas.drawPath(path, stroke=1 if do_stroke else 0, fill=1 if do_fill else 0)
        else:
            canvas.rect(
                lx,
                ly,
                w * scale_x,
                h * scale_y,
                stroke=1 if do_stroke else 0,
                fill=1 if do_fill else 0,
            )
    elif name in ("circle", "ellipse"):
        cx = _length(element.attrs["cx"])
        cy = _length(element.attrs["cy"])
        if name == "circle":
            rx = ry = _length(element.attrs["r"])
        else:
            rx, ry = _length(element.attrs["rx"]), _length(element.attrs["ry"])
        lx, ly = _local(cx, cy, matrix, geometry)
        canvas.ellipse(
            lx - rx * scale_x,
            ly - ry * scale_y,
            lx + rx * scale_x,
            ly + ry * scale_y,
            stroke=1 if do_stroke else 0,
            fill=1 if do_fill else 0,
        )
    elif name == "line":
        x1 = _length(element.attrs["x1"])
        y1 = _length(element.attrs["y1"])
        x2 = _length(element.attrs["x2"])
        y2 = _length(element.attrs["y2"])
        lx1, ly1 = _local(x1, y1, matrix, geometry)
        lx2, ly2 = _local(x2, y2, matrix, geometry)
        canvas.line(lx1, ly1, lx2, ly2)
    elif name in ("polyline", "polygon"):
        path = canvas.beginPath()
        first = True
        for px, py in _points(element.attrs["points"], prefix):
            lx, ly = _local(px, py, matrix, geometry)
            if first:
                path.moveTo(lx, ly)
                first = False
            else:
                path.lineTo(lx, ly)
        if name == "polygon":
            path.close()
        canvas.drawPath(path, stroke=1 if do_stroke else 0, fill=1 if do_fill else 0)
    elif name == "path":
        path = canvas.beginPath()
        _trace(element.attrs["d"], path, matrix, geometry, prefix)
        canvas.drawPath(path, stroke=1 if do_stroke else 0, fill=1 if do_fill else 0)
    elif name == "text":
        _text(canvas, element, matrix, paint, alpha, fonts, texts, geometry)
    elif name == "image":
        _image(canvas, element, matrix, geometry, prefix)
    else:  # pragma: no cover - the whitelist has no other drawable
        raise SvgRefused("svg_element", f"{name!r} draws nothing")


def _points(value: str, prefix: str) -> list[tuple[float, float]]:
    parts = [part for part in _SPLIT.split(value.strip()) if part]
    if not parts or len(parts) % 2:
        raise SvgRefused("svg_path", f"the points of a shape of {prefix!r} come in pairs")
    numbers = [number(part, "svg_path") for part in parts]
    return list(zip(numbers[0::2], numbers[1::2], strict=False))


def _trace(value: str, path, matrix: Matrix, geometry, prefix: str) -> None:
    """Walk the path data onto a ReportLab path object, point by point."""
    current = (0.0, 0.0)
    start = current
    last_control: tuple[float, float] | None = None
    drawn = False
    for command, numbers in _path_tokens(value):
        relative = command.islower()
        upper = command.upper()
        if upper == "Z":
            lx, ly = _local(*start, matrix, geometry)
            path.lineTo(lx, ly)
            current = start
            last_control = None
            drawn = True
            continue
        width = _ARGUMENTS[upper]
        for offset in range(0, len(numbers), width):
            group = tuple(numbers[offset : offset + width])
            if upper == "M":
                x, y = _point(group, current, relative)
                lx, ly = _local(x, y, matrix, geometry)
                path.moveTo(lx, ly)
                start = current = (x, y)
                last_control = None
            elif upper == "L":
                x, y = _point(group, current, relative)
                lx, ly = _local(x, y, matrix, geometry)
                path.lineTo(lx, ly)
                current = (x, y)
                last_control = None
            elif upper == "H":
                x = current[0] + group[0] if relative else group[0]
                lx, ly = _local(x, current[1], matrix, geometry)
                path.lineTo(lx, ly)
                current = (x, current[1])
                last_control = None
            elif upper == "V":
                y = current[1] + group[0] if relative else group[0]
                lx, ly = _local(current[0], y, matrix, geometry)
                path.lineTo(lx, ly)
                current = (current[0], y)
                last_control = None
            elif upper in ("C", "S", "Q", "T"):
                current, last_control = _curve(
                    path, upper, group, current, last_control, relative, matrix, geometry
                )
            else:  # A
                rx, ry, phi, large, sweep, x, y = group
                if relative:
                    x += current[0]
                    y += current[1]
                for cx1, cy1, cx2, cy2, qx, qy in _arc_to_bezier(
                    current[0], current[1], rx, ry, phi, large, sweep, x, y
                ):
                    lx1, ly1 = _local(cx1, cy1, matrix, geometry)
                    lx2, ly2 = _local(cx2, cy2, matrix, geometry)
                    lx, ly = _local(qx, qy, matrix, geometry)
                    path.curveTo(lx1, ly1, lx2, ly2, lx, ly)
                current = (x, y)
                last_control = None
            drawn = True
    if not drawn:
        raise SvgRefused("svg_path", f"the path of {prefix!r} draws nothing")


def _point(group: tuple[float, ...], current: tuple[float, float], relative: bool):
    if relative:
        return (current[0] + group[0], current[1] + group[1])
    return (group[0], group[1])


def _curve(path, upper, group, current, last_control, relative, matrix, geometry):
    """One curve command; returns the new current point and control."""
    if upper == "C":
        c1x, c1y, c2x, c2y, x, y = group
        if relative:
            c1x += current[0]
            c1y += current[1]
            c2x += current[0]
            c2y += current[1]
            x += current[0]
            y += current[1]
        control = (c2x, c2y)
    elif upper == "S":
        c2x, c2y, x, y = group
        if relative:
            c2x += current[0]
            c2y += current[1]
            x += current[0]
            y += current[1]
        if last_control is not None:
            c1x, c1y = 2 * current[0] - last_control[0], 2 * current[1] - last_control[1]
        else:
            c1x, c1y = current
        control = (c2x, c2y)
    elif upper == "Q":
        qx, qy, x, y = group
        if relative:
            qx += current[0]
            qy += current[1]
            x += current[0]
            y += current[1]
        c1x = current[0] + 2 / 3 * (qx - current[0])
        c1y = current[1] + 2 / 3 * (qy - current[1])
        c2x = x + 2 / 3 * (qx - x)
        c2y = y + 2 / 3 * (qy - y)
        control = (qx, qy)
    else:  # T
        x, y = group
        if relative:
            x += current[0]
            y += current[1]
        if last_control is None:
            qx, qy = current
        else:
            qx, qy = 2 * current[0] - last_control[0], 2 * current[1] - last_control[1]
        c1x = current[0] + 2 / 3 * (qx - current[0])
        c1y = current[1] + 2 / 3 * (qy - current[1])
        c2x = x + 2 / 3 * (qx - x)
        c2y = y + 2 / 3 * (qy - y)
        control = (qx, qy)
    lx1, ly1 = _local(c1x, c1y, matrix, geometry)
    lx2, ly2 = _local(c2x, c2y, matrix, geometry)
    lx, ly = _local(x, y, matrix, geometry)
    path.curveTo(lx1, ly1, lx2, ly2, lx, ly)
    return (x, y), control


def _check_text_extents(root, geometry, fonts, width_mm, height_mm, prefix) -> None:
    """Every text run of the document, before anything is drawn: a run whose
    anchored extent leaves the viewBox is refused by name -- overflow is
    never fixed by clipping (F9). The box of a run is the writer's own model
    of where a line of glyphs lives: eight tenths of a size above the
    baseline to two tenths below (``artwork.graphics.svg``), measured in the
    face the run draws in."""
    space = f"{{{NAMESPACE}}}"

    def visit(element, matrix) -> None:
        name = element.tag[len(space) :] if element.tag.startswith(space) else None
        if name == "text":
            _run_extent(element, matrix, geometry, fonts, width_mm, height_mm, prefix)
        inner = matrix
        if "transform" in element.attrs:
            inner = matrix.then(_transform(element.attrs["transform"]))
        for child in element.children:
            visit(child, inner)

    visit(root, _IDENTITY)


def _run_extent(element, matrix, geometry, fonts, width_mm, height_mm, prefix) -> None:
    content = element.text
    if not content:
        return
    size = _length(element.attrs["font-size"])
    family = element.attrs.get("font-family", "")
    weight = element.attrs.get("font-weight", "normal")
    style = element.attrs.get("font-style", "normal")
    anchor = element.attrs.get("text-anchor", "start")
    if anchor not in ("start", "middle", "end"):
        raise SvgRefused("svg_attribute", f"{anchor!r} is no anchor the writer emits")
    font_name, _font_file = fonts.face(family, weight, style)
    size_pt = size * geometry[2]  # the document's millimetres to local points
    width_pt = pdfmetrics.stringWidth(content, font_name, size_pt)
    lx, ly = _local(_length(element.attrs["x"]), _length(element.attrs["y"]), matrix, geometry)
    shift = {"start": 0.0, "middle": -width_pt / 2, "end": -width_pt}[anchor]
    left, right = lx + shift, lx + shift + width_pt
    top, bottom = ly - 0.8 * size_pt, ly + 0.2 * size_pt
    box_w, box_h = width_mm * PT_PER_MM, height_mm * PT_PER_MM
    edge = _TEXT_EDGE_MM * PT_PER_MM
    if left < -edge or top < -edge or right > box_w + edge or bottom > box_h + edge:
        raise SvgRefused(
            "svg_text_overflow",
            f"a text run of {prefix} draws outside its viewBox: "
            f"{content[:40]!r} spans {left:.1f}..{right:.1f} of {box_w:.1f} pt "
            f"and {top:.1f}..{bottom:.1f} of {box_h:.1f} pt",
        )


def _text(canvas, element, matrix, paint, alpha, fonts, texts, geometry) -> None:
    x = _length(element.attrs["x"])
    y = _length(element.attrs["y"])
    size = _length(element.attrs["font-size"])
    family = element.attrs.get("font-family", "")
    weight = element.attrs.get("font-weight", "normal")
    style = element.attrs.get("font-style", "normal")
    anchor = element.attrs.get("text-anchor", "start")
    if anchor not in ("start", "middle", "end"):
        raise SvgRefused("svg_attribute", f"{anchor!r} is no anchor the writer emits")
    content = element.text
    if not content:
        return
    font_name, font_file = fonts.face(family, weight, style)
    size_pt = size * geometry[2]  # the document's millimetres to local points
    width_pt = pdfmetrics.stringWidth(content, font_name, size_pt)
    lx, ly = _local(x, y, matrix, geometry)
    shift = {"start": 0.0, "middle": -width_pt / 2, "end": -width_pt}[anchor]
    canvas.saveState()
    try:
        canvas.setFont(font_name, size_pt)
        canvas.setFillColor(_colour(paint.get("fill", "#32302c")) or "#32302c")
        canvas.setFillAlpha(alpha)
        canvas.drawString(lx + shift, ly, content)
    finally:
        canvas.restoreState()
    texts.append(
        DrawnText(content=content, font_name=font_name, font_file=font_file, size_pt=size_pt)
    )


def _image(canvas, element, matrix, geometry, prefix) -> None:
    preserve = element.attrs.get("preserveAspectRatio", "none")
    if preserve not in _PRESERVE:
        raise SvgRefused(
            "svg_attribute", f"the image asks {preserve!r}, which the writer never emits"
        )
    href = element.attrs.get(XLINK_HREF)
    if href is None:
        raise SvgRefused("svg_image", f"the image of {prefix!r} names no data URI")
    if not href.startswith(_DATA_IMAGE):
        raise SvgRefused(
            "svg_image", "an image is embedded as a PNG of this project, never referenced"
        )
    try:
        payload = base64.b64decode(href[len(_DATA_IMAGE) :], validate=True)
    except (binascii.Error, ValueError) as error:
        raise SvgRefused("svg_image", f"the embedded PNG does not decode: {error}") from error
    try:
        source = Image.open(io.BytesIO(payload))
        source.load()
    except Exception as error:
        raise SvgRefused("svg_image", f"the embedded PNG does not open: {error}") from error
    x = _length(element.attrs["x"])
    y = _length(element.attrs["y"])
    w = _length(element.attrs["width"])
    h = _length(element.attrs["height"])
    lx, ly = _local(x, y + h, matrix, geometry)
    canvas.drawImage(
        ImageReader(source),
        lx,
        ly,
        w * geometry[1],
        h * geometry[2],
        mask="auto",
        preserveAspectRatio=False,
    )


__all__ = ["NAMESPACE", "PT_PER_MM", "DrawnText", "Fonts", "SvgRefused", "draw", "parse"]
