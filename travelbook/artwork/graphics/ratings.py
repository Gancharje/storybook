"""I01–I03 primitives; evidence authentication belongs to knowledge."""

import math
from dataclasses import dataclass
from hashlib import sha256

from travelbook.artwork.graphics import identity, svg, typography

VERSION = "local-pr21-svg-v1"
ICONS = {
    "spicy": "M 3 12 C 4 5 10 5 13 3 C 12 10 8 15 3 12 Z",
    "favorite": "M 8 2 L 10 6 L 15 7 L 11 10 L 12 15 L 8 12 L 4 15 L 5 10 L 1 7 L 6 6 Z",
}
STYLE = {"ink": "#243238", "accent": "#9b4935", "family": "Lato", "size": 4}


@dataclass(frozen=True)
class Graphic:
    data: bytes | None
    manifest: dict
    fallback: str | None = None


def _fallback(kind):
    return Graphic(None, {}, {"I01": "T05", "I02": "text", "I03": "omit"}[kind])


def _finite(value):
    return type(value) in (float, int) and abs(value) <= 10**12 and math.isfinite(value)


def render(
    kind,
    payload,
    *,
    predicate,
    value,
    confirmed,
    width=100,
    height=40,
    evidence_hashes=None,
    request_binding=None,
):
    """Pure renderer of already authenticated claims, not an admission API.

    Knowledge must authenticate exact scale, label and claim proof before
    calling this function in durable production. No caller assertion alone
    grants access to publication.
    """
    if kind not in {"I01", "I02", "I03"}:
        raise svg.GraphicUnavailable("Unsupported rating graphic.")
    if confirmed is not True:
        return _fallback(kind)
    label = payload["label"]
    text = label
    icon = None
    if kind == "I01":
        numeric = payload["numeric_value"]
        low, high, unit = (payload[k] for k in ("scale_min", "scale_max", "unit"))
        if predicate != "rating":
            return _fallback(kind)
        if numeric is None:
            if value != label or any(v is not None for v in (low, high, unit)):
                return _fallback(kind)
        else:
            if (
                not all(_finite(v) for v in (value, numeric, low, high))
                or numeric != value
                or not low < high
                or not low <= value <= high
                or not isinstance(unit, str)
                or not unit.strip()
            ):
                return _fallback(kind)
            text = f"{label}: {numeric} ({low}–{high} {unit})"
    elif kind == "I02":
        if (predicate, value, payload["icon_key"]) != ("sensory", "some_dishes_too_spicy", "spicy"):
            return _fallback(kind)
        icon = "spicy"
    else:
        if predicate not in ("favorite", "favorite_dish") or not (value is True or value == "yes"):
            return _fallback(kind)
        icon = "favorite"
    geometry = identity.geometry(width, height)
    width, height = geometry["width_um"] / 1000, geometry["height_um"] / 1000
    root = svg.canvas(width, height)
    font = typography.face(STYLE["family"])
    if icon:
        if width < 24 or height < 16:
            raise svg.GraphicUnavailable("Icon does not fit.")
        svg.child(root, "path", d=ICONS[icon], fill=STYLE["accent"])
    x = 20 if icon else 5
    typography.line(root, font, text, x, 12, STYLE["size"], width - x - 5)
    data = svg.encode(root)
    manifest = {
        "type": kind,
        "version": VERSION,
        "geometry": geometry,
        "font_hashes": {font.family: font.digest},
        "style": dict(STYLE),
        "asset_hashes": {icon: sha256(ICONS[icon].encode()).hexdigest()} if icon else {},
        "payload_digest": identity.digest(payload),
        "evidence_hashes": dict(evidence_hashes or {}),
        "request_binding": dict(request_binding or {}),
        "library_versions": identity.library_versions(),
        "renderer_options": {
            "serialization": "closed-xml-v1",
            "proof_scale": 1,
            "claim_predicate": predicate,
            "claim_value": value,
        },
        "output_hash": sha256(data).hexdigest(),
    }
    manifest["configuration_hash"] = identity.configuration_hash(manifest)
    typography.proof(data, manifest)
    return Graphic(data, manifest)
