"""Synthetic photographs for the tests of artwork, made with Pillow as a test
runs.

SYNTHETIC TEST ONLY. Nothing here is anybody's photograph: every picture is
drawn from a seed, and says so in the metadata a real file would carry, so
that a test can see that metadata stripped. No fixture file is committed; a
picture is small and made in memory.

``photo`` draws a picture with a texture and with blocks of a known color at
known places (``marks``), so that a test can say where a subject is and look
for its color in a file. ``stand_in`` is a stand-in for a segmentation model
and ``fill_cache`` puts it in a model cache the way a deployment would: both
are test code, and nothing in ``travelbook`` knows them.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import random
import struct
from pathlib import Path

from PIL import ExifTags, Image, ImageDraw, PngImagePlugin

from travelbook.artwork import images

LABEL = "SYNTHETIC TEST ONLY"

# Three blocks of a plain color, by their boxes relative to the picture.
RED, GREEN, BLUE = (214, 48, 49), (22, 132, 66), (38, 82, 172)
MARKS = (
    ((0.05, 0.10, 0.22, 0.40), RED),
    ((0.40, 0.30, 0.62, 0.72), GREEN),
    ((0.74, 0.55, 0.95, 0.90), BLUE),
)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def picture(size=(640, 427), *, seed=0, marks=MARKS, background=(46, 96, 132)) -> Image.Image:
    """A picture with a texture and with blocks of a known color. The seed
    changes the texture; the size may be anything."""
    width, height = size
    rng = random.Random(seed)
    image = Image.new("RGB", (width, height), background)
    draw = ImageDraw.Draw(image)
    for band in range(12):
        top = band * height // 12
        shade = tuple(min(255, channel + band * 7) for channel in background)
        draw.rectangle((0, top, width, top + max(1, height // 24)), fill=shade)
    # The texture: many small boxes of a color the seed decides. It gives a
    # file encoder something to do, so that two pictures differ as bytes.
    for _ in range(width * height // 300):
        x, y = rng.randrange(width), rng.randrange(height)
        w, h = rng.randrange(2, 12), rng.randrange(2, 12)
        color = tuple(rng.randrange(256) for _ in range(3))
        draw.rectangle((x, y, min(width, x + w), min(height, y + h)), fill=color)
    for box, color in marks or ():
        draw.rectangle(
            (
                math.floor(box[0] * width),
                math.floor(box[1] * height),
                math.ceil(box[2] * width) - 1,
                math.ceil(box[3] * height) - 1,
            ),
            fill=color,
        )
    return image


def photo(
    size=(640, 427),
    *,
    seed=0,
    marks=MARKS,
    background=(46, 96, 132),
    fmt="JPEG",
    mode="RGB",
    orientation=None,
    icc=None,
    transparent=None,
) -> bytes:
    """A stored photo: a picture of ``picture`` in the format a phone or a
    program would write it, with the metadata such a file carries (an EXIF
    block that says what it is, a resolution, a color profile when ``icc`` is
    given, and an orientation when ``orientation`` is). ``transparent`` is the
    box (in pixels) of the opaque part of a picture with transparency."""
    image = picture(size, seed=seed, marks=marks, background=background)
    if transparent is not None:
        alpha = Image.new("L", size, 0)
        ImageDraw.Draw(alpha).rectangle(transparent, fill=255)
        image = image.convert("RGBA")
        image.putalpha(alpha)
    elif mode == "L":
        image = image.convert("L")

    exif = Image.Exif()
    exif[ExifTags.Base.ImageDescription] = LABEL
    exif[ExifTags.Base.Make] = "Synthetic"
    exif[ExifTags.Base.Software] = "tests/tools/photos.py"
    if orientation is not None:
        exif[ExifTags.Base.Orientation] = orientation
    options = {"exif": exif.tobytes(), "dpi": (72, 72)}
    if icc is not None:
        options["icc_profile"] = icc
    if fmt == "JPEG":
        options.update(quality=93, subsampling=0)
    if fmt == "PNG":
        info = PngImagePlugin.PngInfo()
        info.add_text("Comment", LABEL)
        options["pnginfo"] = info
    buffer = io.BytesIO()
    image.save(buffer, fmt, **options)
    return buffer.getvalue()


def opened(data: bytes) -> Image.Image:
    """A stored file, decoded."""
    with Image.open(io.BytesIO(data)) as read:
        read.load()
        return read


def mean(data: bytes | Image.Image, box=None) -> tuple[int, int, int]:
    """The mean color of a file (or of a part of it, ``box`` in pixels)."""
    image = data if isinstance(data, Image.Image) else opened(data)
    part = image.crop(box) if box is not None else image
    return part.convert("RGB").resize((1, 1), Image.Resampling.BOX).getpixel((0, 0))[:3]


def close(first: tuple[int, ...], second: tuple[int, ...], tolerance: int = 12) -> bool:
    """Whether two colors are the same color to the eye, as a JPEG keeps it."""
    return all(abs(a - b) <= tolerance for a, b in zip(first, second, strict=True))


def alike(first, second, tolerance: int = 14, size=(16, 8)) -> bool:
    """Whether two pictures show the same thing, as a JPEG keeps it: both
    brought to one small size and every pixel of those compared. Either may be
    a file, a picture, or ``(picture, box)`` -- a part of one."""

    def small(given):
        image, box = given if isinstance(given, tuple) else (given, None)
        if not isinstance(image, Image.Image):
            image = opened(image)
        part = image.crop(box) if box is not None else image
        return part.convert("RGB").resize(size, Image.Resampling.BOX)

    one, two = small(first), small(second)
    return all(
        abs(a - b) <= tolerance
        for here, there in zip(one.get_flattened_data(), two.get_flattened_data(), strict=True)
        for a, b in zip(here, there, strict=True)
    )


def linear_profile() -> bytes:
    """An ICC profile of a display with the primaries of sRGB and a straight
    (gamma 1.0) tone curve, written here for the tests: a picture tagged with
    it is not meant to be shown as stored, so a color-managed decode changes
    its pixels. SYNTHETIC TEST ONLY: written from the ICC specification."""

    def fixed(value: float) -> bytes:
        return struct.pack(">i", round(value * 65536))

    def xyz(x: float, y: float, z: float) -> bytes:
        return b"XYZ " + b"\0" * 4 + fixed(x) + fixed(y) + fixed(z)

    def curve() -> bytes:
        return b"curv" + b"\0" * 4 + struct.pack(">I", 1) + struct.pack(">H", 256)

    def text(value: str) -> bytes:
        body = value.encode("ascii") + b"\0"
        return b"text" + b"\0" * 4 + body + b"\0" * (-len(body) % 4)

    # The primaries of sRGB adapted to D50, and D50 itself.
    tags = [
        (b"cprt", text(LABEL)),
        (b"wtpt", xyz(0.9642, 1.0, 0.8249)),
        (b"rXYZ", xyz(0.43607, 0.22249, 0.01392)),
        (b"gXYZ", xyz(0.38515, 0.71687, 0.09708)),
        (b"bXYZ", xyz(0.14307, 0.06061, 0.71410)),
        (b"rTRC", curve()),
        (b"gTRC", curve()),
        (b"bTRC", curve()),
    ]
    table, body = b"", b""
    offset = 128 + 4 + 12 * len(tags)
    for signature, data in tags:
        table += signature + struct.pack(">II", offset + len(body), len(data))
        body += data + b"\0" * (-len(data) % 4)
    size = offset + len(body)
    header = (
        struct.pack(">I", size)
        + b"lcms"
        + struct.pack(">I", 0x02100000)
        + b"mntr"
        + b"RGB "
        + b"XYZ "
        + struct.pack(">6H", 2026, 1, 1, 0, 0, 0)
        + b"acsp"
        + b"\0" * 28
        + fixed(0.9642)
        + fixed(1.0)
        + fixed(0.8249)
        + b"\0" * 48
    )
    assert len(header) == 128
    return header + struct.pack(">I", len(tags)) + table + body


# --- A stand-in for a segmentation model ------------------------------------------

APACHE = (
    "Apache License\n"
    "Version 2.0, January 2004\n"
    "http://www.apache.org/licenses/\n"
    f"\n{LABEL}: an excerpt that names the license, not the license."
)
MIT = (
    "MIT License\n"
    "\n"
    "Permission is hereby granted, free of charge, to any person obtaining a copy "
    'of this software and associated documentation files (the "Software"), '
    "to deal in the Software without restriction.\n"
    f"\n{LABEL}: an excerpt that names the license, not the license."
)
BSD_3 = (
    "Redistribution and use in source and binary forms, with or without "
    "modification, are permitted provided that the following conditions are met:\n"
    "1. Redistributions of source code must retain the above copyright notice, "
    "this list of conditions and the following disclaimer.\n"
    "2. Redistributions in binary form must reproduce the above copyright notice, "
    "this list of conditions and the following disclaimer in the documentation "
    "and/or other materials provided with the distribution.\n"
    "3. Neither the name of the copyright holder nor the names of its contributors "
    "may be used to endorse or promote products derived from this software "
    "without specific prior written permission.\n"
    'THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" '
    "AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE "
    "IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE "
    "ARE DISCLAIMED.\n"
    f"\n{LABEL}: an excerpt that names the license, not the license."
)
BSD_4 = (
    "Redistribution and use in source and binary forms, with or without "
    "modification, are permitted provided that the following conditions are met:\n"
    "1. Redistributions of source code must retain the above copyright notice, "
    "this list of conditions and the following disclaimer.\n"
    "2. Redistributions in binary form must reproduce the above copyright notice, "
    "this list of conditions and the following disclaimer in the documentation "
    "and/or other materials provided with the distribution.\n"
    "3. All advertising materials mentioning features or use of this software "
    "must display the following acknowledgement: this product includes software "
    "developed by the organization.\n"
    "4. Neither the name of the copyright holder nor the names of its contributors "
    "may be used to endorse or promote products derived from this software "
    "without specific prior written permission.\n"
    'THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" '
    "AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE "
    "IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE "
    "ARE DISCLAIMED.\n"
    f"\n{LABEL}: an excerpt that names the license, not the license."
)
BSD_2 = (
    "Redistribution and use in source and binary forms, with or without "
    "modification, are permitted provided that the two conditions are met.\n"
    f"\n{LABEL}: an excerpt that names the license, not the license."
)
SPDX = f"SPDX-License-Identifier: MIT\n\n{LABEL}"
RESEARCH_ONLY = f"{LABEL}: for research only; not licensed for any other use."
WEIGHTS = (LABEL.encode("ascii") + b" ") * 64


def pixels(seed: images.Region, size) -> tuple[int, int, int, int]:
    """The box of a region in pixels of a picture, as the tests draw it."""
    return images.pixels(seed, images.Size(*size))


class StandIn:
    """A stand-in for a segmentation model: it marks the inside of the box of
    the object -- an ellipse -- as the object, and everything else as
    background. It draws nothing that a real model would; it is only what a
    test needs to see a mask go through every check. SYNTHETIC TEST ONLY."""

    model = "stand-in"
    version = "1"
    license = "Apache-2.0"

    def __init__(self, model=None, *, shape="ellipse"):
        if model is not None:
            self.model, self.version, self.license = model.model_id, model.version, model.license
        self.shape = shape
        self.asked = 0

    def mask(self, image: Image.Image, seed: images.Region):
        self.asked += 1
        mask = Image.new("L", image.size, 0)
        box = pixels(seed, image.size)
        draw = ImageDraw.Draw(mask)
        if self.shape == "ellipse":
            draw.ellipse(box, fill=255)
        elif self.shape == "rectangle":
            draw.rectangle(box, fill=255)
        elif self.shape == "shifted":
            # The object drawn where it is not: one box further down.
            moved = (box[0], box[3], box[2], min(image.height, 2 * box[3] - box[1]))
            draw.rectangle(moved, fill=255)
        elif self.shape == "small":
            draw.ellipse((box[0], box[1], box[0] + 2, box[1] + 2), fill=255)
        elif self.shape == "nothing":
            pass
        return mask


def fill_cache(
    root,
    *,
    model_id="stand-in",
    kind="stand-in",
    license="Apache-2.0",
    license_text=APACHE,
    license_file="LICENSE",
    weights=WEIGHTS,
    sha256_of=None,
    manifest=True,
) -> Path:
    """Put a model in a cache directory the way a deployment does, with
    anything a test wants to be wrong with it. The directory of the model is
    returned."""
    directory = Path(root) / model_id
    directory.mkdir(parents=True)
    (directory / "weights.bin").write_bytes(weights)
    if manifest:
        said = {
            "model_id": model_id,
            "kind": kind,
            "version": "1",
            "license": license,
            "file": "weights.bin",
            "sha256": sha256_of or sha256(weights),
            "label": LABEL,
        }
        # ``manifest`` may be a function that changes the manifest: to be wrong on purpose.
        said = manifest(said) if callable(manifest) else said
        (directory / "model.json").write_text(json.dumps(said), encoding="utf-8")
    if license_text is not None:
        (directory / license_file).write_text(license_text, encoding="utf-8")
    return directory


__all__ = [
    "APACHE",
    "BLUE",
    "BSD_2",
    "BSD_3",
    "BSD_4",
    "GREEN",
    "LABEL",
    "MARKS",
    "MIT",
    "RED",
    "RESEARCH_ONLY",
    "SPDX",
    "WEIGHTS",
    "StandIn",
    "close",
    "fill_cache",
    "linear_profile",
    "mean",
    "opened",
    "photo",
    "picture",
    "pixels",
    "sha256",
]
