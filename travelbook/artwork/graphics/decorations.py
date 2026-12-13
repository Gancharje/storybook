"""Trusted template-owned decoration preparation, without semantic requests.

The pinned proof layouts exercise the placement contract before the full
template library is installed. They are not selectable production pages.
Only identifiers cross this boundary; placement content is loaded anew.
"""

import json
from dataclasses import asdict, dataclass
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from travelbook.artwork.graphics import identity, svg, typography

ASSETS = Path(__file__).with_name("assets")
MANIFEST_SHA256 = "332aa903480b8248eb48b071eca7a7540b8a275ed2f22e3a0a490b807ee21145"
VERSION = "local-pr21-svg-decor-v1"
KINDS = frozenset(f"D{i:02}" for i in range(1, 9))
MAX_ASSET_BYTES = 64 * 1024
MAX_PLACEMENTS = 32
_FIELDS = {"placement_id", "kind", "asset", "style_key", "rect_um", "clip_um", "z"}


@dataclass(frozen=True)
class DecorationPlacement:
    template_id: str
    variant: str
    library_version: str
    template_digest: str
    placement_id: str
    kind: str
    asset: str
    style_key: str
    rect_um: tuple
    clip_um: tuple
    z: int


@dataclass(frozen=True)
class DecorationVerification:
    manifest: dict


@dataclass(frozen=True)
class PreparedDecoration:
    placement: DecorationPlacement
    verification: DecorationVerification
    data: bytes


def _refuse(message="Unapproved decoration content."):
    raise svg.GraphicUnavailable(message)


def _read(name, expected):
    try:
        with (ASSETS / name).open("rb") as handle:
            data = handle.read(MAX_ASSET_BYTES + 1)
    except OSError:
        _refuse("Decoration asset unavailable.")
    if len(data) > MAX_ASSET_BYTES or sha256(data).hexdigest() != expected:
        _refuse("Decoration asset checksum differs.")
    return data


def _catalog():
    manifest = json.loads(_read("manifest.json", MANIFEST_SHA256))
    _read("LICENSE.txt", manifest["files"]["LICENSE.txt"])
    return manifest


def _load(name, catalog):
    return json.loads(_read(name, catalog["files"][name]))


def _layout(template_id, variant):
    catalog = _catalog()
    library = _load("placements.json", catalog)
    if template_id != library["template_id"] or variant not in library["variants"]:
        _refuse("Unknown trusted decoration placement.")
    return library["variants"][variant]


def _rect(value):
    if (
        not isinstance(value, (tuple, list))
        or len(value) != 4
        or any(type(n) is not int for n in value)
        or not 0 <= value[0] < value[2] <= 240000
        or not 0 <= value[1] < value[3] <= 240000
    ):
        _refuse("Invalid decoration rectangle.")
    return tuple(value)


def _contains(outer, inner):
    return (
        outer[0] <= inner[0] < inner[2] <= outer[2] and outer[1] <= inner[1] < inner[3] <= outer[3]
    )


def _overlap(a, b):
    return max(a[0], b[0]) < min(a[2], b[2]) and max(a[1], b[1]) < min(a[3], b[3])


def _validate_layout(layout):
    if set(layout) != {"page_um", "protected_rects_um", "allowed_overlaps", "placements"}:
        _refuse()
    page = _rect([0, 0, *layout["page_um"]])
    placements = layout["placements"]
    if not 1 <= len(placements) <= MAX_PLACEMENTS:
        _refuse()
    protected = [_rect(rect) for rect in layout["protected_rects_um"]]
    if any(not _contains(page, rect) for rect in protected):
        _refuse()
    ids, zs = set(), set()
    for item in placements:
        # A closed vocabulary of approved abstract shapes and styles. In
        # particular D05 admits no text, signature, seal, logo or emblem,
        # and cannot select a different asset or credential-like style.
        if (
            set(item) != _FIELDS
            or item["kind"] not in KINDS
            or item["asset"] != item["kind"]
            or item["style_key"] != "paper-v1"
        ):
            _refuse()
        ident = item["placement_id"]
        z = item["z"]
        if (
            not isinstance(ident, str)
            or not ident
            or len(ident) > 64
            or type(z) is not int
            or not -100 <= z <= 100
            or ident in ids
            or z in zs
        ):
            _refuse("Ambiguous decoration stacking.")
        ids.add(ident)
        zs.add(z)
        rect, clip = _rect(item["rect_um"]), _rect(item["clip_um"])
        if not _contains(page, rect) or not _contains(rect, clip):
            _refuse("Invalid explicit decoration clipping.")
        if any(_overlap(clip, region) for region in protected):
            _refuse("Decoration overlap hides protected content.")
    permissions = set()
    for pair in layout["allowed_overlaps"]:
        if len(pair) != 2 or pair[0] == pair[1] or not set(pair) <= ids:
            _refuse("Invalid decoration overlap permission.")
        permissions.add(frozenset(pair))
    for index, first in enumerate(placements):
        for second in placements[index + 1 :]:
            if (
                _overlap(first["clip_um"], second["clip_um"])
                and frozenset((first["placement_id"], second["placement_id"])) not in permissions
            ):
                _refuse("Unapproved decoration overlap.")


def _clip_polygon(points, clip):
    # Clip actual polygons against the explicit rectangular mask, not just
    # their metadata. Fractions preserve intersection coordinates until SVG
    # serialization; no renderer-specific clipPath interpretation is needed.
    for axis, boundary, keep_greater in (
        (0, clip[0], True),
        (0, clip[2], False),
        (1, clip[1], True),
        (1, clip[3], False),
    ):
        if not points:
            break

        def inside(point, _axis=axis, _boundary=boundary, _keep=keep_greater):
            return point[_axis] >= _boundary if _keep else point[_axis] <= _boundary

        output = []
        previous = points[-1]
        for point in points:
            if inside(previous) != inside(point):
                fraction = (boundary - previous[axis]) / (point[axis] - previous[axis])
                output.append(
                    tuple(a + fraction * (b - a) for a, b in zip(previous, point, strict=True))
                )
            if inside(point):
                output.append(point)
            previous = point
        points = output
    return points


def _area(points):
    return sum(
        a[0] * b[1] - a[1] * b[0] for a, b in zip(points, points[1:] + points[:1], strict=True)
    )


def _render(placement, catalog, style):
    filename = placement.asset + ".json"
    asset = _load(filename, catalog)
    if (
        asset["kind"] != placement.kind
        or asset["version"] != "local-shapes-v1"
        or not 1 <= len(asset["polygons"]) <= 64
    ):
        _refuse()
    x0, y0, x1, y1 = placement.rect_um
    width, height = x1 - x0, y1 - y0
    clip = tuple(Fraction(v - (x0, y0)[i % 2]) for i, v in enumerate(placement.clip_um))
    root = svg.canvas(width / 1000, height / 1000)
    for polygon in asset["polygons"]:
        points = polygon["points"]
        if (
            set(polygon) != {"tone", "points"}
            or polygon["tone"] not in style
            or not 3 <= len(points) <= 64
            or any(
                len(p) != 2 or any(type(n) is not int or not 0 <= n <= 1000 for n in p)
                for p in points
            )
        ):
            _refuse()
        local = [(Fraction(x * width, 1000), Fraction(y * height, 1000)) for x, y in points]
        clipped = _clip_polygon(local, clip)
        if len(clipped) < 3 or not _area(clipped):
            continue
        commands = [
            f"{'M' if i == 0 else 'L'} {svg.number(float(x / 1000))} {svg.number(float(y / 1000))}"
            for i, (x, y) in enumerate(clipped)
        ]
        svg.child(root, "path", d=" ".join([*commands, "Z"]), fill=style[polygon["tone"]])
    if not len(root):
        _refuse("Decoration is completely clipped.")
    data = svg.encode(root)
    binding = asdict(placement)
    # Store canonical JSON shapes so manifests round-trip without tuple drift.
    binding["rect_um"] = list(placement.rect_um)
    binding["clip_um"] = list(placement.clip_um)
    manifest = {
        "type": placement.kind,
        "version": VERSION,
        "geometry": identity.geometry(width / 1000, height / 1000),
        "font_hashes": {},
        "style": style,
        "asset_hashes": {
            filename: catalog["files"][filename],
            "manifest.json": MANIFEST_SHA256,
            "LICENSE.txt": catalog["files"]["LICENSE.txt"],
        },
        "payload_digest": identity.digest(binding),
        "evidence_hashes": {},
        "request_binding": binding,
        "library_versions": identity.library_versions(),
        "renderer_options": {
            "serialization": "closed-xml-v1",
            "clip": "polygon-rect-v1",
            "proof_scale": 1,
        },
        "output_hash": sha256(data).hexdigest(),
    }
    manifest["configuration_hash"] = identity.configuration_hash(manifest)
    typography.proof(data, manifest)
    return PreparedDecoration(placement, DecorationVerification(manifest), data)


def prepare_all(template_id, variant):
    """Resolve and validate the whole trusted placement set before rendering."""
    catalog = _catalog()
    layout = _layout(template_id, variant)
    _validate_layout(layout)
    styles = _load("styles.json", catalog)
    template_digest = identity.digest(layout)
    placements = [
        DecorationPlacement(
            template_id,
            variant,
            catalog["version"],
            template_digest,
            item["placement_id"],
            item["kind"],
            item["asset"],
            item["style_key"],
            tuple(item["rect_um"]),
            tuple(item["clip_um"]),
            item["z"],
        )
        for item in layout["placements"]
    ]
    return tuple(
        _render(p, catalog, styles[p.style_key]) for p in sorted(placements, key=lambda p: p.z)
    )


def prepare(template_id, variant, placement_id):
    """Prepare a single trusted placement; no caller geometry or style input."""
    for item in prepare_all(template_id, variant):
        if item.placement.placement_id == placement_id:
            return item
    _refuse("Unknown trusted decoration placement.")


def reconstruct(template_id, variant, placement_id, proposal):
    """Admission and consumption rederive placement, bytes and exact proof."""
    actual = prepare(template_id, variant, placement_id)
    if not isinstance(proposal, PreparedDecoration) or actual != proposal:
        _refuse("Decoration verification differs from the trusted placement.")
    return actual
