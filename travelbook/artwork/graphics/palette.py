"""Bounded deterministic measured color; no semantic palette inference."""

from PIL import Image

from travelbook.artwork import photos, verification
from travelbook.artwork.graphics import svg


def measure(trip, refs, count):
    if (
        not 1 <= len(refs) <= svg.MAX_PALETTE_SOURCES
        or len(set(refs)) != len(refs)
        or type(count) is not int
        or not 3 <= count <= svg.MAX_PALETTE_SWATCHES
    ):
        raise svg.GraphicUnavailable("Palette bounds exceeded.")
    sources = verification._sources(trip, refs)
    if sum(w * h for w, h in (asset.oriented_size for asset in sources)) > svg.MAX_PALETTE_PIXELS:
        raise svg.GraphicUnavailable("Palette pixel bound exceeded.")
    edge = svg.MAX_PALETTE_SAMPLE_EDGE
    byte_count = 0
    source_facts = []
    with Image.new("RGB", (edge, edge * len(sources))) as samples:
        for index, asset in enumerate(sources):
            original, proxy = photos.read_source(asset)
            byte_count += len(original) + len(proxy)
            if byte_count > svg.MAX_PALETTE_BYTES:
                raise svg.GraphicUnavailable("Palette byte bound exceeded.")
            with photos.decoded_source(asset, source_bytes=(original, proxy)) as decoded:
                with decoded.image.resize((edge, edge), Image.Resampling.BOX) as sample:
                    samples.paste(sample, (0, index * edge))
                source_facts.append(
                    {
                        "asset_ref": asset.asset_ref,
                        "original_hash": asset.original_hash,
                        "proxy_hash": asset.proxy_hash,
                        "oriented_size": list(asset.oriented_size),
                        "orientation": decoded.orientation,
                        "color_policy": decoded.color_policy,
                    }
                )
            del original, proxy
        with samples.quantize(
            colors=count, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE
        ) as indexed:
            colors = indexed.getpalette()
            ranked = sorted(
                (
                    (population, tuple(colors[3 * i : 3 * i + 3]))
                    for population, i in indexed.getcolors()
                ),
                key=lambda item: (-item[0], item[1]),
            )
    swatches = [f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}" for _, rgb in ranked]
    if len(swatches) != count or len(set(swatches)) != count:
        raise svg.GraphicUnavailable("Insufficient distinct measured colors.")
    return {
        "sources": source_facts,
        "swatches": swatches,
        "sample_edge": edge,
        "algorithm": "box-rgb-equal-samples-mediancut-no-dither-v1",
        "requested_count": count,
    }
