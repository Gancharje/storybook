"""Template-owned decorations: exact placements, clipping and credential refusal."""

from copy import deepcopy
from dataclasses import replace

import pytest

from travelbook.artwork.graphics import decorations, identity, svg

TEMPLATE = "pr21-decor-proof"


def test_all_decorations_bind_trusted_placement_and_z_order():
    prepared = decorations.prepare_all(TEMPLATE, "base")
    assert {item.placement.kind for item in prepared} == {f"D{i:02}" for i in range(1, 9)}
    assert [item.placement.z for item in prepared] == sorted(item.placement.z for item in prepared)
    for item in prepared:
        assert svg.validate(item.data)
        assert item.verification.manifest["request_binding"]["template_id"] == TEMPLATE
        assert item.verification.manifest["asset_hashes"]
        assert decorations.reconstruct(TEMPLATE, "base", item.placement.placement_id, item) == item
        assert not item.verification.manifest["evidence_hashes"]


def test_decoration_caller_assertions_do_not_authorize_placement():
    item = decorations.prepare(TEMPLATE, "base", "arrow")
    altered = replace(item, placement=replace(item.placement, z=99))
    with pytest.raises(svg.GraphicUnavailable):
        decorations.reconstruct(TEMPLATE, "base", "arrow", altered)
    with pytest.raises(svg.GraphicUnavailable):
        decorations.prepare(TEMPLATE, "base", "caller-invented")
    with pytest.raises(svg.GraphicUnavailable):
        decorations.reconstruct(TEMPLATE, "base", "arrow", replace(item, data=b"forged"))


def test_decoration_clipping_changes_actual_path_geometry():
    item = decorations.prepare(TEMPLATE, "clipped", "arrow")
    full = decorations.prepare(TEMPLATE, "base", "arrow")
    assert item.data != full.data
    _, root = svg.parse(item.data)
    # The placement is 20 x 10 mm, with the right half clipped away.
    # All emitted polygon coordinates are physically inside the clip.
    paths = list(root.iter("path"))
    assert paths
    coords = [
        float(token)
        for path in paths
        for token in path.attrib["d"].split()
        if token not in {"M", "L", "Z"}
    ]
    assert max(coords[::2]) == 10
    assert min(coords[::2]) >= 0
    assert max(coords[1::2]) <= 10
    assert not identity.matches(full.verification.manifest, item.verification.manifest)


def test_decoration_overlap_requires_exact_template_permission():
    layout = deepcopy(decorations._layout(TEMPLATE, "base"))
    layout["placements"][1]["rect_um"] = layout["placements"][0]["rect_um"]
    layout["placements"][1]["clip_um"] = layout["placements"][0]["clip_um"]
    with pytest.raises(svg.GraphicUnavailable, match="overlap"):
        decorations._validate_layout(layout)


@pytest.mark.parametrize(
    "change",
    [
        {"style_key": "official-seal"},
        {"asset": "signature"},
        {"text": "Official credential"},
        {"emblem": "government"},
    ],
)
def test_stamp_refuses_credential_like_composition(change):
    layout = deepcopy(decorations._layout(TEMPLATE, "base"))
    stamp = next(p for p in layout["placements"] if p["kind"] == "D05")
    stamp.update(change)
    with pytest.raises(svg.GraphicUnavailable):
        decorations._validate_layout(layout)


def test_decoration_reuse_requires_exact_template_and_asset_identity():
    original = decorations.prepare(TEMPLATE, "base", "arrow")
    assert identity.matches(
        original.verification.manifest,
        decorations.prepare(TEMPLATE, "base", "arrow").verification.manifest,
    )
    with pytest.raises(svg.GraphicUnavailable):
        decorations.reconstruct(TEMPLATE, "clipped", "arrow", original)
