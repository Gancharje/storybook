"""A small SVG writer: the one way this package draws.

The document accepts only the elements of a fixed whitelist and only the
attributes of a fixed list; every text is escaped on the way in, every id is
handed out by a counter under the id prefix the caller gave the document, so
the same drawing makes the same bytes wherever it is made and the page that
inlines several graphics names each one its own prefix, and an image
is embedded only as a ``data:image/png;base64,`` URI of a PNG the package
itself made. Nothing
a request carries can therefore reach the document as markup: a label that
holds ``<script>`` is drawn as text that reads ``<script>``, and there is no
attribute, element or reference the writer could be talked into. A text that
carries a character no XML node may hold is refused, not written.

Coordinates are written with two decimals of a millimetre; the numbers of the
request are written by the renderers with the exact formatter of
``quantity``, never through this module's coordinate rounding.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from xml.sax.saxutils import escape

from travelbook.artwork.graphics import measure
from travelbook.artwork.graphics.base import FONT, INK, Graphic, Refusal, Text

_ELEMENTS = frozenset(
    {
        "svg",
        "g",
        "defs",
        "clipPath",
        "rect",
        "circle",
        "ellipse",
        "line",
        "polyline",
        "polygon",
        "path",
        "text",
        "tspan",
        "image",
    }
)
_ATTRIBUTES = frozenset(
    {
        "clip-path",
        "cx",
        "cy",
        "d",
        "fill",
        "fill-opacity",
        "font-family",
        "font-size",
        "font-style",
        "font-weight",
        "height",
        "id",
        "opacity",
        "points",
        "preserveAspectRatio",
        "r",
        "rx",
        "ry",
        "stroke",
        "stroke-dasharray",
        "stroke-linecap",
        "stroke-linejoin",
        "stroke-width",
        "text-anchor",
        "transform",
        "viewBox",
        "width",
        "x",
        "x1",
        "x2",
        "xmlns",
        "xmlns:xlink",
        "y",
        "y1",
        "y2",
    }
)
# The one external reference the document may hold: a PNG of this package,
# embedded, never fetched. ``image/svg+xml`` and every other kind are not
# accepted: markup arrives as markup, never as an image the writer would
# trust.
_DATA_IMAGE = "data:image/png;base64,"

# The characters no XML 1.0 text node may carry: the C0 controls except tab,
# newline and carriage return, the lone surrogates, and the two non-characters
# at the end of the basic multilingual plane. A request that carries one is
# refused, not cleaned into a document that does not parse.
_FORBIDDEN = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _clean(text: str) -> str:
    if _FORBIDDEN.search(text):
        raise Refusal(
            "payload",
            "a text of the request holds a character no XML text node may carry",
        )
    return escape(text, {'"': "&quot;", "'": "&#39;"})


def coord(value: float) -> str:
    """A coordinate in millimetres, two decimals, no trailing zeros."""
    text = f"{float(value):.2f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


# A text that leaves the slot by more than this, in millimetres, is an
# overflow; less is the rounding of the estimate.
_AT_EDGE = 0.2


@dataclass(slots=True)
class _Node:
    tag: str
    attrs: list[tuple[str, str]] = field(default_factory=list)
    children: list = field(default_factory=list)  # of _Node or str (text)
    text: str | None = None


class Document:
    """One SVG document, built element by element.

    ``group`` opens a ``<g>`` for the calls that follow and closes it again;
    ``clip`` wraps every following call of the group in a clip path. ``texts``
    collects every text node with its box, in draw order.
    """

    def __init__(self, width_mm: float, height_mm: float, id_prefix: str = "g") -> None:
        self.width_mm = float(width_mm)
        self.height_mm = float(height_mm)
        if not self.width_mm > 0 or not self.height_mm > 0:
            raise ValueError("a slot is wider and higher than zero")
        if not isinstance(id_prefix, str) or not re.fullmatch(
            r"[A-Za-z_][A-Za-z0-9_.-]*", id_prefix
        ):
            raise ValueError(
                f"{id_prefix!r} is no id prefix: letters, digits, a dot and a dash, "
                "beginning with a letter or an underscore"
            )
        self._id_prefix = id_prefix
        self._counter = 0
        self.texts: list[Text] = []
        self._root = _Node(
            "svg",
            [
                ("xmlns", "http://www.w3.org/2000/svg"),
                ("xmlns:xlink", "http://www.w3.org/1999/xlink"),
                ("width", f"{coord(self.width_mm)}mm"),
                ("height", f"{coord(self.height_mm)}mm"),
                ("viewBox", f"0 0 {coord(self.width_mm)} {coord(self.height_mm)}"),
            ],
        )
        self._stack: list[_Node] = [self._root]

    # -- structure ---------------------------------------------------------

    def uid(self, prefix: str) -> str:
        """An id unique inside this document, under the id prefix the caller
        gave it: the same document makes the same ids, and the page that
        inlines several graphics hands each one its own prefix."""
        self._counter += 1
        return f"{self._id_prefix}-{prefix}-{self._counter}"

    def _parent(self) -> _Node:
        return self._stack[-1]

    def group(self, **attrs: str) -> Document._Group:
        return Document._Group(self, attrs)

    class _Group:
        """An open ``<g>``: everything added until the block ends goes inside."""

        def __init__(self, document: Document, attrs: dict[str, str]) -> None:
            self._document = document
            self._node = document._open("g", **attrs)

        def __enter__(self) -> Document._Group:
            return self

        def __exit__(self, *_exc: object) -> None:
            self._document._stack.pop()

        def clip_to(self, x: float, y: float, width: float, height: float) -> str:
            """Clip the group to a rectangle of the slot; returns the clip id."""
            return self._document._clip_group(self._node, x, y, width, height)

    def _open(self, tag: str, **attrs: str) -> _Node:
        clean = []
        for key, value in attrs.items():
            written = key.replace("_", "-")
            if written not in _ATTRIBUTES:
                raise ValueError(f"no such attribute of a drawing: {key}")
            clean.append((written, _clean(str(value))))
        node = _Node(tag, clean)
        self._parent().children.append(node)
        self._stack.append(node)
        return node

    def _clip_group(self, node: _Node, x: float, y: float, width: float, height: float) -> str:
        clip_id = self.uid("clip")
        clip = _Node("clipPath", [("id", clip_id)])
        clip.children.append(
            _Node(
                "rect",
                [
                    ("x", coord(x)),
                    ("y", coord(y)),
                    ("width", coord(width)),
                    ("height", coord(height)),
                ],
            )
        )
        self._find_defs().children.append(clip)
        node.attrs.append(("clip-path", f"url(#{clip_id})"))
        return clip_id

    def _find_defs(self) -> _Node:
        for child in self._root.children:
            if child.tag == "defs":
                return child
        defs = _Node("defs")
        self._root.children.insert(0, defs)
        return defs

    # -- elements ----------------------------------------------------------

    def _add(
        self,
        tag: str,
        attrs: list[tuple[str, str]],
        text: str | None = None,
        box: Text | None = None,
    ) -> None:
        if tag not in _ELEMENTS:
            raise ValueError(f"no such element of a drawing: {tag}")
        clean = []
        for key, value in attrs:
            # Callers spell attributes the Python way (``stroke_width``); the
            # document writes them the SVG way (``stroke-width``).
            written = key.replace("_", "-")
            if written != "xlink:href" and written not in _ATTRIBUTES:
                raise ValueError(f"no such attribute of a drawing: {key}")
            if written == "xlink:href" and not str(value).startswith(_DATA_IMAGE):
                raise ValueError("an image is embedded, never referenced")
            clean.append((written, _clean(str(value))))
        node = _Node(tag, clean, text=text)
        self._parent().children.append(node)
        if box is not None:
            self.texts.append(box)

    def rect(self, x: float, y: float, width: float, height: float, **attrs: str) -> None:
        self._add(
            "rect",
            [
                ("x", coord(x)),
                ("y", coord(y)),
                ("width", coord(width)),
                ("height", coord(height)),
                *attrs.items(),
            ],
        )

    def circle(self, cx: float, cy: float, r: float, **attrs: str) -> None:
        self._add("circle", [("cx", coord(cx)), ("cy", coord(cy)), ("r", coord(r)), *attrs.items()])

    def line(self, x1: float, y1: float, x2: float, y2: float, **attrs: str) -> None:
        self._add(
            "line",
            [
                ("x1", coord(x1)),
                ("y1", coord(y1)),
                ("x2", coord(x2)),
                ("y2", coord(y2)),
                *attrs.items(),
            ],
        )

    def path(self, d: str, **attrs: str) -> None:
        self._add("path", [("d", d), *attrs.items()])

    def polyline(self, points: str, **attrs: str) -> None:
        self._add("polyline", [("points", points), *attrs.items()])

    def polygon(self, points: str, **attrs: str) -> None:
        self._add("polygon", [("points", points), *attrs.items()])

    def text(
        self,
        x: float,
        y: float,
        content: str,
        *,
        size: float,
        anchor: str = "start",
        fill: str = INK,
        weight: str = "normal",
    ) -> None:
        if anchor not in ("start", "middle", "end"):
            raise ValueError(f"no such text anchor: {anchor}")
        # The box the page pull requests read: the measured advance of the
        # string in the pinned font (the per-character bound when the fonts
        # are absent), never the ink of a font. ``y`` is the baseline; the
        # box reaches from eight tenths of a size above it to two tenths
        # below, which is where the glyphs of a line live.
        width = measure.text_width(content, size, bold=weight == "bold")
        left = x - {"start": 0.0, "middle": width / 2, "end": width}[anchor]
        self._add(
            "text",
            [
                ("x", coord(x)),
                ("y", coord(y)),
                ("font-family", FONT),
                ("font-size", coord(size)),
                ("text-anchor", anchor),
                ("fill", fill),
                ("font-weight", weight),
            ],
            text=content,
            box=Text(content, left, y - size * 0.8, width, size),
        )

    def image_png(self, x: float, y: float, width: float, height: float, data_uri: str) -> None:
        """A PNG of this package, embedded; the only image a document may hold."""
        self._add(
            "image",
            [
                ("x", coord(x)),
                ("y", coord(y)),
                ("width", coord(width)),
                ("height", coord(height)),
                ("preserveAspectRatio", "none"),
                ("xlink:href", data_uri),
            ],
        )

    # -- result ------------------------------------------------------------

    def serialize(self) -> str:
        parts = ['<?xml version="1.0" encoding="UTF-8"?>']
        parts.extend(_serialize(self._root, 0))
        return "\n".join(parts) + "\n"

    def finish(
        self,
        *,
        sources: tuple[str, ...] = (),
        decor: str | None = None,
        z: int | None = None,
        template: str | None = None,
    ) -> Graphic:
        """The drawing as a ``Graphic``: the SVG as text, its size, the texts
        it holds with their boxes, the smallest type it used, the texts whose
        box leaves the slot, and the references it was drawn from."""
        sizes = [text.height for text in self.texts]
        return Graphic(
            svg=self.serialize(),
            width_mm=self.width_mm,
            height_mm=self.height_mm,
            texts=tuple(self.texts),
            sources=tuple(dict.fromkeys(sources)),
            decor=decor,
            z=z,
            template=template,
            min_font_mm=min(sizes) if sizes else None,
            overflow=tuple(
                text.content
                for text in self.texts
                if text.x < -_AT_EDGE
                or text.y < -_AT_EDGE
                or text.x + text.width > self.width_mm + _AT_EDGE
                or text.y + text.height > self.height_mm + _AT_EDGE
            ),
        )


def _serialize(node: _Node, depth: int) -> list[str]:
    pad = "  " * depth
    attrs = "".join(f' {key}="{value}"' for key, value in node.attrs)
    open_tag = f"{pad}<{node.tag}{attrs}"
    if node.text is None and not node.children:
        return [f"{open_tag}/>"]
    if node.text is not None:
        return [f"{open_tag}>{_clean(node.text)}</{node.tag}>"]
    parts = [f"{open_tag}>"]
    for child in node.children:
        parts.extend(_serialize(child, depth + 1))
    parts.append(f"{pad}</{node.tag}>")
    return parts


__all__ = ["Document", "coord"]
