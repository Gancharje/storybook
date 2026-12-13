"""Small closed SVG vocabulary. No input SVG is executed or fetched."""

import re
from xml.etree import ElementTree as ET
from xml.parsers import expat

from travelbook.core.text import unstorable

NS = "http://www.w3.org/2000/svg"
MAX_SVG_BYTES = 256 * 1024
MAX_ELEMENTS = 1024
MAX_DEPTH = 16
MAX_ATTRIBUTES = 24
MAX_ATTRIBUTE_LENGTH = 8192
MAX_TEXT = 8192
MAX_PATH_COMMANDS = 4096
MAX_SLOT_MM = 240
MAX_RASTER_EDGE = 4096
MAX_RASTER_PIXELS = 16_000_000
MAX_PALETTE_SOURCES = 12
MAX_PALETTE_SAMPLE_EDGE = 256
MAX_PALETTE_PIXELS = 120_000_000
MAX_PALETTE_BYTES = 240 * 1024 * 1024
MAX_PALETTE_SWATCHES = 8

_NUMBER = r"-?(?:0|[1-9][0-9]{0,5})(?:\.[0-9]{1,6})?"
_NUM = re.compile(_NUMBER)
_COLOR = re.compile(r"(?:none|#[0-9a-fA-F]{6})")
_ID = re.compile(r"clip-[0-9]{1,4}")
_PATH_TOKEN = re.compile(rf"[MLCQZ]|{_NUMBER}")
_PATH_ARITY = {"M": 2, "L": 2, "C": 6, "Q": 4, "Z": 0}
_COMMON = {"fill", "stroke", "stroke-width", "clip-path"}
_FIELDS = {
    "svg": {"width", "height", "viewBox"},
    "g": _COMMON,
    "defs": set(),
    "clipPath": {"id"},
    "rect": _COMMON | {"x", "y", "width", "height", "rx"},
    "line": _COMMON | {"x1", "y1", "x2", "y2"},
    "circle": _COMMON | {"cx", "cy", "r"},
    "path": _COMMON | {"d"},
    "text": _COMMON | {"x", "y", "font-family", "font-size"},
}
_REQUIRED = {
    "svg": _FIELDS["svg"],
    "clipPath": {"id"},
    "rect": {"x", "y", "width", "height"},
    "line": {"x1", "y1", "x2", "y2"},
    "circle": {"cx", "cy", "r"},
    "path": {"d"},
    "text": {"x", "y", "font-family", "font-size"},
}
_POSITIVE = {"width", "height", "r", "font-size"}
_NONNEGATIVE = {"rx", "stroke-width"}


class GraphicUnavailable(ValueError):
    """The requested representation cannot be made faithfully."""


def _refuse(*_args):
    raise GraphicUnavailable("Unsafe or unsupported local SVG.")


def number(value):
    """Canonical bounded decimal, never scientific notation."""
    if type(value) not in (int, float):
        _refuse()
    result = f"{value:.6f}".rstrip("0").rstrip(".") if isinstance(value, float) else str(value)
    if result == "-0":
        result = "0"
    if not _NUM.fullmatch(result):
        _refuse()
    return result


def _numeric(value):
    if not _NUM.fullmatch(value):
        _refuse()
    return float(value)


def _path(value):
    tokens = value.split()
    if not tokens or tokens[0] != "M":
        _refuse()
    count = 0
    index = 0
    while index < len(tokens):
        command = tokens[index]
        if command not in _PATH_ARITY:
            _refuse()
        end = index + 1 + _PATH_ARITY[command]
        if end > len(tokens):
            _refuse()
        for token in tokens[index + 1 : end]:
            _numeric(token)
        index = end
        count += 1
        if count > MAX_PATH_COMMANDS:
            _refuse()
    return count


def parse(data):
    """Build a tree only through the bounded, strict streaming validator."""
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_SVG_BYTES:
        _refuse()
    try:
        data.decode("utf-8", errors="strict")
    except UnicodeError:
        _refuse()
    if data.startswith(b"\xef\xbb\xbf") or b"\x00" in data:
        _refuse()
    parser = expat.ParserCreate("UTF-8", namespace_separator=" ")
    stack = []
    builder = ET.TreeBuilder()
    ids = set()
    refs = set()
    elements = text_length = commands = namespaces = 0
    dimensions = None

    def namespace(prefix, uri):
        nonlocal namespaces
        namespaces += 1
        if prefix is not None or uri != NS or namespaces != 1 or stack:
            _refuse()

    def start(name, attrs):
        nonlocal elements, commands, dimensions
        elements += 1
        if elements > MAX_ELEMENTS or len(stack) >= MAX_DEPTH or len(attrs) > MAX_ATTRIBUTES:
            _refuse()
        if not name.startswith(NS + " "):
            _refuse()
        tag = name[len(NS) + 1 :]
        if tag not in _FIELDS or (not stack) != (tag == "svg"):
            _refuse()
        if not set(attrs) <= _FIELDS[tag] or not _REQUIRED.get(tag, set()) <= set(attrs):
            _refuse()
        parent = stack[-1] if stack else None
        if (
            parent == "text"
            or (tag == "defs" and parent != "svg")
            or (tag == "clipPath") != (parent == "defs")
            or (parent == "clipPath" and tag != "rect")
        ):
            _refuse()
        for key, value in attrs.items():
            if len(value) > MAX_ATTRIBUTE_LENGTH or unstorable(value):
                _refuse()
            if key in {"fill", "stroke"}:
                if not _COLOR.fullmatch(value):
                    _refuse()
            elif key == "clip-path":
                if not re.fullmatch(r"url\(#clip-[0-9]{1,4}\)", value) or parent == "clipPath":
                    _refuse()
                refs.add(value[5:-1])
            elif key == "id":
                if not _ID.fullmatch(value) or value in ids:
                    _refuse()
                ids.add(value)
            elif key == "d":
                commands += _path(value)
                if commands > MAX_PATH_COMMANDS:
                    _refuse()
            elif key == "font-family":
                if value not in {"Lato", "Noto Serif"}:
                    _refuse()
            elif key == "viewBox":
                parts = value.split()
                if len(parts) != 4 or [_numeric(p) for p in parts[:2]] != [0, 0]:
                    _refuse()
                for part in parts[2:]:
                    if not 0 < _numeric(part) <= MAX_SLOT_MM:
                        _refuse()
            else:
                if tag == "svg":
                    if not value.endswith("mm"):
                        _refuse()
                    value = value[:-2]
                numeric = _numeric(value)
                if (key in _POSITIVE and numeric <= 0) or (key in _NONNEGATIVE and numeric < 0):
                    _refuse()
        if tag == "svg":
            dimensions = tuple(_numeric(attrs[k][:-2]) for k in ("width", "height"))
            if any(not 0 < n <= MAX_SLOT_MM for n in dimensions):
                _refuse()
            if tuple(map(_numeric, attrs["viewBox"].split()[2:])) != dimensions:
                _refuse()
        stack.append(tag)
        builder.start(tag, attrs)

    def characters(value):
        nonlocal text_length
        if stack and stack[-1] == "text":
            text_length += len(value)
            if text_length > MAX_TEXT or unstorable(value) or any(c in value for c in "\r\n\t"):
                _refuse()
        elif value.strip():
            _refuse()

    def end(_name):
        builder.end(stack.pop())

    def text(value):
        characters(value)
        builder.data(value)

    parser.StartNamespaceDeclHandler = namespace
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = text
    parser.StartDoctypeDeclHandler = _refuse
    parser.EntityDeclHandler = _refuse
    parser.ExternalEntityRefHandler = _refuse
    parser.ProcessingInstructionHandler = _refuse
    parser.XmlDeclHandler = _refuse
    parser.CommentHandler = _refuse
    parser.StartCdataSectionHandler = _refuse
    try:
        parser.Parse(data, True)
    except expat.ExpatError:
        _refuse()
    if not dimensions or not refs <= ids:
        _refuse()
    return dimensions, builder.close()


def validate(data):
    """Stream-validate the entire bounded document before any graphics parser."""
    dimensions, _root = parse(data)
    return dimensions


def canvas(width, height):
    w, h = number(width), number(height)
    return ET.Element(
        "svg", {"xmlns": NS, "width": w + "mm", "height": h + "mm", "viewBox": f"0 0 {w} {h}"}
    )


def child(parent, tag, **attrs):
    return ET.SubElement(parent, tag, dict(sorted(attrs.items())))


def encode(root):
    try:
        data = ET.tostring(root, encoding="utf-8", short_empty_elements=True)
    except (UnicodeError, ValueError):
        _refuse()
    validate(data)
    return data
