"""The five local raster preparations, without lifecycle or storage writes.

The caller supplies server-owned source selections and constraints. The
knowledge owner alone supplies documentary permission. A fallback is explicit
metadata, not a claim that the requested detail was successfully materialized.
"""

from dataclasses import replace

from PIL import Image

from travelbook.artwork import interface, photos


def _cell_size(rect):
    return rect[2] - rect[0], rect[3] - rect[1]


def montage_cells(target, count):
    """Fixed layouts in source order: single, columns, lead+stack, 2x2.

    All gaps are exactly the versioned gutter; any odd remainder belongs to
    the right/bottom cell. No image content influences the cell positions.
    """
    w, h = interface.validate_target(target)
    interface.validate_source_count(count)
    gap = interface.MONTAGE_GUTTER
    if count == 1:
        return ((0, 0, w, h),)
    if type(gap) is not int or gap < 1 or w < gap + 2 or (count > 2 and h < gap + 2):
        raise interface.refused("target_limit", "The montage cannot fit its fixed cells.")
    left = (w - gap) // 2
    right = left + gap
    if count == 2:
        return ((0, 0, left, h), (right, 0, w, h))
    top = (h - gap) // 2
    bottom = top + gap
    if count == 3:
        return ((0, 0, left, h), (right, 0, w, top), (right, bottom, w, h))
    return (
        (0, 0, left, top),
        (right, 0, w, top),
        (0, bottom, left, h),
        (right, bottom, w, h),
    )


def validate_montage(assets, target):
    cells = montage_cells(target, len(assets))
    # One full RGB canvas remains live while each original is decoded,
    # color-managed and resampled. Charge its backing allocation in addition
    # to the single-photo allowance. Do not retain decoded cells or a list of
    # encoded originals; the peak is the maximum of these sequential phases.
    resident = 4 * target[0] * target[1]
    for asset, rect in zip(assets, cells, strict=True):
        photos.validate_source_size(asset.oriented_size)
        interface.validate_target(_cell_size(rect))
        interface.validate_working_size(asset.oriented_size, target, resident_bytes=resident)
    return cells


def _placement(asset, decoded, rect, geometry):
    return interface.SourcePlacement(
        source_ref=asset.asset_ref,
        original_hash=asset.original_hash,
        proxy_hash=asset.proxy_hash,
        source_dimensions=decoded.image.size,
        orientation=decoded.orientation,
        color_policy=decoded.color_policy,
        cell_rectangle=rect,
        geometry=geometry,
    )


def _montage(assets, target, constraints):
    rectangles = validate_montage(assets, target)
    placements = []
    with Image.new("RGB", target, interface.PADDING) as canvas:
        for asset, rect, protection in zip(assets, rectangles, constraints, strict=True):
            # Each independent crop uses only this source's oriented geometry
            # and protections. The previous decoded source is already closed.
            with photos.decoded_source(asset, target_pixels=target) as decoded:
                geometry = photos.plan_geometry(decoded.image.size, _cell_size(rect), protection)
                photos.paste_cell(canvas, decoded.image, geometry, rect)
                placements.append(_placement(asset, decoded, rect, geometry))
            del decoded
        data = photos.encode_canvas(canvas)
    return data, tuple(placements), "montage", None


def _document_geometry(size, target, constraints, permissions):
    # The existing host legibility observation is for the full document.
    # No crop, perspective invention, synthesized lettering or enhancement
    # may claim that observation for different content.
    if permissions is None:
        raise interface.refused("component_unavailable", "The artifact lacks verified rights.")
    geometry = photos.plan_geometry(size, target, replace(constraints, fit="contain"))
    x0, y0, x1, y1 = geometry.destination_rectangle
    min_w, min_h = permissions["minimum_content_pixels"]
    if x1 - x0 < min_w or y1 - y0 < min_h:
        raise interface.refused("component_unavailable", "The artifact would not remain legible.")
    return geometry


def prepare(request, assets, target, constraints, permissions):
    if request.component_type == "V06":
        return _montage(assets, target, constraints)

    asset, protection = assets[0], constraints[0]
    anchor = None
    with photos.decoded_source(asset, target_pixels=target) as decoded:
        size = decoded.image.size
        if request.component_type == "V10":
            geometry = photos.detail_geometry(
                size, target, protection, anchor_ref=request.anchor_ref
            )
            if geometry.fit_mode == "cover" and geometry.fallback_reason is None:
                representation, anchor = "detail", request.anchor_ref
            else:
                representation = "original_fallback"
        elif request.component_type == "V12":
            geometry = _document_geometry(size, target, protection, permissions)
            representation = "artifact"
        else:
            # V01 and V07 both use the same exact, single admitted source.
            geometry = photos.plan_geometry(size, target, protection)
            representation = "photo"
        data = photos.render(decoded.image, geometry)
        cells = (_placement(asset, decoded, (0, 0, *target), geometry),)
    return data, cells, representation, anchor
