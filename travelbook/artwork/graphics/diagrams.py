"""Fixed local I04–I09 layouts consuming authenticated typed facts only."""

import re
from decimal import Decimal
from hashlib import sha256

from travelbook.artwork.graphics import callouts, identity, ratings, svg, typography

STYLE = {
    "family": "Lato",
    "size": 4,
    "number_size": 8,
    "ink": "#243238",
    "positive": "#27675e",
    "negative": "#9b4935",
    "rule": "#4b5960",
    "margin": 5,
    "row": 9,
}
FALLBACKS = {
    "I04": "T05",
    "I05": "caption",
    "I06": "omit",
    "I07": "T05",
    "I08": "text",
    "I09": "T05",
}


def _decimal(value):
    if type(value) not in (int, float):
        raise svg.GraphicUnavailable("Expected exact numeric value.")
    number = Decimal(str(value))
    if (
        not number.is_finite()
        or abs(number) > 10**12
        or (number and abs(number) < Decimal("1e-12"))
        or len(number.normalize().as_tuple().digits) > 15
    ):
        raise svg.GraphicUnavailable("Numeric value cannot be plotted faithfully.")
    return number


def _text(root, font, value, x, y, width, size=4):
    typography.line(root, font, value, x, y, size, width - x - 5)


def _rect(root, x, y, w, h, color):
    svg.child(
        root,
        "rect",
        x=svg.number(x),
        y=svg.number(y),
        width=svg.number(w),
        height=svg.number(h),
        fill=color,
    )


def _line(root, x1, y1, x2, y2):
    svg.child(
        root,
        "line",
        x1=svg.number(x1),
        y1=svg.number(y1),
        x2=svg.number(x2),
        y2=svg.number(y2),
        stroke=STYLE["rule"],
        **{"stroke-width": "0.35"},
    )


def _finish(kind, payload, facts, root, font, geometry, evidence_hashes, request_binding):
    data = svg.encode(root)
    manifest = {
        "type": kind,
        "version": ratings.VERSION,
        "geometry": geometry,
        "font_hashes": {font.family: font.digest} if font else {},
        "style": dict(STYLE),
        "asset_hashes": {},
        "payload_digest": identity.digest(payload),
        "evidence_hashes": dict(evidence_hashes or {}),
        "request_binding": dict(request_binding or {}),
        "library_versions": identity.library_versions(),
        "renderer_options": {"serialization": "closed-xml-v1", "proof_scale": 1, "facts": facts},
        "output_hash": sha256(data).hexdigest(),
    }
    manifest["configuration_hash"] = identity.configuration_hash(manifest)
    typography.proof(data, manifest)
    return ratings.Graphic(data, manifest)


def number(measurement, *, width, height, evidence_hashes=None, request_binding=None):
    """Primitive for a complete authenticated measurement contract.

    R21-1: the frozen I04 request cannot express period/basis. The actual
    preparation service does not reach this primitive until such a contract
    is approved. No defaults or inferred periods.
    """
    for key in ("unit", "period", "basis", "label"):
        if not isinstance(measurement.get(key), str) or not measurement[key].strip():
            raise svg.GraphicUnavailable("Complete measurement contract required.")
    value = _decimal(measurement["value"])
    geometry = identity.geometry(width, height)
    root = svg.canvas(width, height)
    font = typography.face(STYLE["family"])
    _text(root, font, measurement["label"], 5, 8, width)
    _text(root, font, f"{value} {measurement['unit']}", 5, 22, width, 8)
    _text(root, font, f"{measurement['period']} / {measurement['basis']}", 5, 33, width)
    return _finish(
        "I04", measurement, measurement, root, font, geometry, evidence_hashes, request_binding
    )


def _chart(root, font, payload, facts, width, height):
    items = payload["items"]
    if (
        not 2 <= len(items) <= 8
        or not facts.get("basis")
        or not facts.get("predicate")
        or not payload["unit"].strip()
        or not payload["period"].strip()
    ):
        raise svg.GraphicUnavailable("Comparable measurements required.")
    values = [_decimal(item["value"]) for item in items]
    low, high = min(Decimal(0), *values), max(Decimal(0), *values)
    _text(root, font, f"{facts['basis']} / {payload['unit']} / {payload['period']}", 5, 8, width)
    if height < 20 + 9 * len(items):
        raise svg.GraphicUnavailable("Chart does not fit.")
    left, right = Decimal(str(width)) * Decimal("0.48"), Decimal(str(width)) - 5
    if right - left < 10:
        raise svg.GraphicUnavailable("Chart does not fit.")
    if low == high:
        _text(root, font, "All values zero", 5, 17, width)
        zero = left
    else:
        zero = left + (right - left) * (-low) / (high - low)
    _line(root, float(zero), 20, float(zero), 20 + 9 * len(items))
    for index, (item, value) in enumerate(zip(items, values, strict=True)):
        y = 26 + 9 * index
        typography.line(root, font, f"{item['label']}: {value}", 5, y, 4, float(left) - 10)
        if not value:
            continue
        length = (right - left) * abs(value) / (high - low)
        if length < Decimal("0.001"):
            raise svg.GraphicUnavailable("Value ratio cannot be drawn faithfully.")
        start = zero - length if value < 0 else zero
        _rect(
            root,
            float(start),
            y - 4,
            float(length),
            4,
            STYLE["negative"] if value < 0 else STYLE["positive"],
        )


def _comparison(root, font, payload, facts, width, height):
    items = payload["items"]
    subjects = facts.get("subjects", [])
    if (
        payload["unit"] is not None
        or not 2 <= len(items) <= 6
        or len(subjects) != len(items)
        or len(set(subjects)) != len(items)
        or any(type(item["value"]) in (int, float) for item in items)
    ):
        raise svg.GraphicUnavailable("Only authenticated qualitative comparisons are supported.")
    _text(root, font, f"Qualitative: {payload['basis']}", 5, 8, width)
    if height < 18 + 9 * len(items):
        raise svg.GraphicUnavailable("Comparison does not fit.")
    for index, item in enumerate(items):
        y = 19 + 9 * index
        value = item["value"]
        if isinstance(value, list):
            value = "; ".join(value)
        elif type(value) is bool:
            value = "true" if value else "false"
        if not isinstance(value, str):
            raise svg.GraphicUnavailable("Invalid qualitative value.")
        typography.line(root, font, item["label"], 5, y, 4, width * 0.4 - 10)
        _text(root, font, value, width * 0.4, y, width)
        _line(root, 5, y + 3, width - 5, y + 3)


def render(kind, payload, *, facts, width, height, evidence_hashes=None, request_binding=None):
    if kind not in ("I05", "I06", "I07", "I08", "I09"):
        raise svg.GraphicUnavailable("No renderer for this contract.")
    geometry = identity.geometry(width, height)
    width, height = geometry["width_um"] / 1000, geometry["height_um"] / 1000
    root = svg.canvas(width, height)
    font = None if kind == "I06" else typography.face(STYLE["family"])
    try:
        if kind == "I05":
            anchor = facts["anchor"]
            if anchor["subject_ref"] != payload["subject_ref"]:
                raise svg.GraphicUnavailable("Anchor subject differs.")
            x, y = callouts.project(anchor, width=width, height=height)
            _line(root, x / 1000, y / 1000, 3, height - 7)
            _text(root, font, payload["text"], 5, height - 6, width)
        elif kind == "I06":
            swatches = facts["swatches"]
            if not 3 <= len(swatches) == payload["count"] <= svg.MAX_PALETTE_SWATCHES or any(
                not re.fullmatch(r"#[0-9a-f]{6}", s) for s in swatches
            ):
                raise svg.GraphicUnavailable("Invalid measured swatches.")
            if width <= 10 or height <= 10:
                raise svg.GraphicUnavailable("Palette does not fit.")
            cell = (width - 10) / len(swatches)
            for index, color in enumerate(swatches):
                _rect(root, 5 + index * cell, 5, cell, height - 10, color)
        elif kind == "I07":
            _chart(root, font, payload, facts, width, height)
        elif kind == "I08":
            steps = payload["steps"]
            if not 2 <= len(steps) <= 6 or height < 10 + 9 * len(steps):
                raise svg.GraphicUnavailable("Process does not fit.")
            for index, item in enumerate(steps):
                _text(root, font, f"{index + 1}. {item['label']}", 5, 8 + 9 * index, width)
        else:
            _comparison(root, font, payload, facts, width, height)
        return _finish(kind, payload, facts, root, font, geometry, evidence_hashes, request_binding)
    except svg.GraphicUnavailable:
        return ratings.Graphic(None, {}, FALLBACKS[kind])
