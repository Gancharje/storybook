"""Canonical effective graphics identity, shared by local renderer families."""

import json
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from pathlib import Path

import fontTools
import lxml
import PIL
import pypdfium2
import reportlab
import svglib

from travelbook.artwork.graphics import svg

_FIELDS = (
    "type",
    "version",
    "geometry",
    "font_hashes",
    "style",
    "asset_hashes",
    "payload_digest",
    "evidence_hashes",
    "request_binding",
    "library_versions",
    "renderer_options",
)
_LIBRARIES = {
    "fonttools": fontTools,
    "lxml": lxml,
    "pillow": PIL,
    "pypdfium2": pypdfium2,
    "reportlab": reportlab,
    "svglib": svglib,
}


def digest(value):
    return sha256(
        json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    ).hexdigest()


def geometry(width, height):
    dimensions = []
    for value in (width, height):
        try:
            if type(value) not in (int, float):
                raise ValueError
            scaled = Decimal(str(value)) * 1000
            if (
                not scaled.is_finite()
                or scaled != scaled.to_integral_value()
                or not 0 < scaled <= svg.MAX_SLOT_MM * 1000
            ):
                raise ValueError
            dimensions.append(int(scaled))
        except (ValueError, InvalidOperation):
            raise svg.GraphicUnavailable(
                "Physical size must be exact integer micrometres."
            ) from None
    w, h = dimensions
    return {"width_um": w, "height_um": h, "viewbox_um": [0, 0, w, h]}


def library_versions():
    """Read the installed wheel metadata beside the imported packages.

    The deployment installs pinned wheels. Reading their version metadata
    requires neither a dynamic module import nor any network operation.
    Missing/ambiguous metadata is not a usable renderer configuration.
    """
    versions = {}
    for name, module in _LIBRARIES.items():
        try:
            directory = Path(module.__file__).resolve().parent.parent
            candidates = [
                p
                for p in directory.glob("*.dist-info")
                if p.name[:-10].rsplit("-", 1)[0].lower().replace("_", "-") == name
            ]
            if len(candidates) != 1:
                raise ValueError
            with (candidates[0] / "METADATA").open("rb") as handle:
                raw = handle.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise ValueError
            headers = raw.split(b"\n\n", 1)[0].splitlines()
            values = [
                line[9:].decode("ascii").strip()
                for line in headers
                if line.startswith(b"Version: ")
            ]
            if len(values) != 1 or not values[0]:
                raise ValueError
            versions[name] = values[0]
        except (OSError, ValueError, TypeError) as error:
            raise svg.GraphicUnavailable("Renderer library identity unavailable.") from error
    return versions


def configuration_hash(manifest):
    return digest({key: manifest[key] for key in _FIELDS})


def matches(previous, current):
    """Reuse requires both complete effective identities and the output digest."""
    try:
        return (
            previous["configuration_hash"]
            == configuration_hash(previous)
            == current["configuration_hash"]
            == configuration_hash(current)
            and previous["output_hash"] == current["output_hash"]
        )
    except (KeyError, ValueError, TypeError):
        return False
