"""Operator-only QA for an oriented proxy and its L1 JSON. No model or network."""

import argparse
import io
import math
from pathlib import Path

from PIL import Image, ImageDraw

from travelbook.contracts.checks import envelope_problems
from travelbook.contracts.parsing import parse_output

MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_IMAGE_PIXELS = 16_000_000
MAX_JSON_BYTES = 1024 * 1024


def _read(path, limit):
    with Path(path).open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("QA input exceeds its byte limit.")
    return raw


def render(proxy, response):
    """Render indexed boxes only; null boxes stay unlocated, not fabricated."""
    if envelope_problems("l1", response):
        raise ValueError("Invalid L1 envelope or bounding box.")
    if len(proxy) > MAX_IMAGE_BYTES:
        raise ValueError("Proxy exceeds byte limit.")
    with Image.open(io.BytesIO(proxy)) as source:
        if (
            source.format not in {"JPEG", "PNG", "WEBP"}
            or source.width * source.height > MAX_IMAGE_PIXELS
            or source.getexif().get(274, 1) != 1
            or getattr(source, "n_frames", 1) != 1
        ):
            raise ValueError("Expected a bounded oriented proxy.")
        output = Image.new("RGB", source.size)
        output.paste(source.convert("RGB"))
    draw = ImageDraw.Draw(output)
    width, height = output.size
    for index, item in enumerate(response["objects"], 1):
        box = item["bbox_xyxy"]
        if box is None:
            continue
        x1 = math.floor(box[0] * width)
        y1 = math.floor(box[1] * height)
        x2 = max(x1, math.ceil(box[2] * width) - 1)
        y2 = max(y1, math.ceil(box[3] * height) - 1)
        color = (220, 40, 40) if item["certainty"] == "visible" else (255, 180, 0)
        draw.rectangle(
            (x1, y1, x2, y2), outline=color, width=max(1, min(width, height) // 200)
        )
        draw.text((x1, max(0, y1 - 12)), str(index), fill=color)
    return output


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--proxy", required=True, type=Path)
    parser.add_argument("--analysis", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.output.suffix.lower() != ".png":
            raise ValueError("Use a new PNG output path.")
        response = parse_output(_read(args.analysis, MAX_JSON_BYTES), limit=MAX_JSON_BYTES)
        output = render(_read(args.proxy, MAX_IMAGE_BYTES), response)
        with io.BytesIO() as data:
            output.save(data, format="PNG")
            with args.output.open("xb") as stream:
                stream.write(data.getvalue())
    except (OSError, ValueError, Image.DecompressionBombError):
        parser.error("QA input or output refused; use an oriented proxy and a new PNG path.")
    located = sum(item["bbox_xyxy"] is not None for item in response["objects"])
    print(f"QA overlay: {located} located, {len(response['objects']) - located} unlocated.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
