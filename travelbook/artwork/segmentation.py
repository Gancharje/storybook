"""The cutout (V02): a subject taken out of its photo, with real transparency.

A cutout is the one component a rectangle cannot stand in for. Its alpha must
be real: a channel of the right size whose subject is opaque and whose
surroundings are transparent. A mask that is not is refused here, and so is
whatever would pass a crop off as a cutout. Nothing in this build draws a mask
of its own: a cutout is made by a segmenter, or it is not made.

Three things are held apart:

* the interface -- ``Segmenter``: a model takes a picture and the box of an
  object in it, and gives back a mask of the picture, one shade per pixel.
  What runs the model is the adapter of that model and is not this module;
* the validation -- ``mask_problems`` and ``alpha_problems``: the size, the
  range, an opaque subject and a transparent outside, within tolerance;
* the local model cache -- ``ModelCache`` and ``available``: a model is used
  only when it is in the configured cache with a manifest, with exactly the
  weights the manifest names (by hash), and with a license file that names a
  license this build may use. Anything else is not used, and ``status`` says
  why. Nothing is ever fetched.

No adapter exists in this build: no segmentation library is in the lock file.
So ``available()`` is None whatever the cache holds, V02 has no producer
(``artwork.capabilities``), and the fallback the registry names is used in its
place. An adapter for a vetted model is registered here by its own module at
start-up; a test registers a stand-in, which is test code and nothing else.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from django.conf import settings
from PIL import Image

from travelbook.artwork import images, photos
from travelbook.artwork.images import Refused, Region, Size

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

logger = logging.getLogger(__name__)

# The setting that names the cache directory (``settings/base.py``); empty
# when none is configured.
CACHE_SETTING = "ART_MODEL_CACHE"
MANIFEST = "model.json"
LICENSE_FILES = ("LICENSE", "LICENSE.txt", "LICENSE.md")
# The licenses under which a local model may be used here: the permissive ones
# a deployment can honor without further agreement. A model under any other
# license -- unknown, research-only, non-commercial, copyleft -- is not used.
ALLOWED_LICENSES = ("MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause")

# What counts as opaque and as transparent in an alpha channel.
OPAQUE = 250
TRANSPARENT = 5
# The subject must be opaque through the inner this-much of its box (by side).
CORE = 0.5
SUBJECT_OPAQUE = 0.95
# Beyond its box, grown by this fraction of the box's own size, at most this
# fraction of the picture may be in front.
OUTSIDE = 0.10
OUTSIDE_TOLERANCE = 0.02
# How much of the picture is kept around the box of the object.
PADDING = 0.15

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_HASH = re.compile(r"[0-9a-f]{64}")
_CHUNK = 1 << 16


class Segmenter(Protocol):
    """What cuts an object out of a picture.

    ``mask`` takes the oriented picture and the box of the object in it, and
    gives back one shade per pixel of the picture: 255 where the object is, 0
    where it is not. The shade in between is the edge. A mask is an image of
    Pillow in mode ``L``, or the shades themselves as bytes or a sequence of
    whole numbers.
    """

    model: str
    version: str
    license: str

    def mask(self, image: Image.Image, seed: Region) -> object: ...


# --- Validation -------------------------------------------------------------------


def _wrong_size(given: tuple[int, int] | int, size: Size) -> str:
    if isinstance(given, int):
        return f"the mask has {given} values; the picture has {size.width * size.height} pixels"
    return (
        f"the mask is {given[0]} × {given[1]} pixels; the picture is {size.width} × {size.height}"
    )


def mask_problems(mask: object, size: Size) -> list[str]:
    """Why ``mask`` is not a mask of a picture of ``size``: its size must be
    the picture's, and a shade a whole number from 0 to 255."""
    if isinstance(mask, Image.Image):
        if mask.size != (size.width, size.height):
            return [_wrong_size(mask.size, size)]
        if mask.mode not in ("L", "1"):
            return ["a mask is an image of shades from 0 to 255 (mode L)"]
        return []
    if isinstance(mask, bytes | bytearray):
        return [] if len(mask) == size.width * size.height else [_wrong_size(len(mask), size)]
    if isinstance(mask, list | tuple):
        if len(mask) != size.width * size.height:
            return [_wrong_size(len(mask), size)]
        if any(isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 255 for v in mask):
            return ["a mask value is out of range: a shade is a whole number from 0 to 255"]
        return []
    return ["a mask is an image of shades from 0 to 255, or the shades themselves"]


def mask_image(mask: object, size: Size) -> Image.Image:
    """The mask as an image in mode ``L``; ``Refused`` names what is wrong."""
    problems = mask_problems(mask, size)
    if problems:
        raise Refused("; ".join(problems))
    if isinstance(mask, Image.Image):
        return mask if mask.mode == "L" else mask.convert("L")
    if isinstance(mask, bytes | bytearray):
        return Image.frombytes("L", (size.width, size.height), bytes(mask))
    return Image.frombytes("L", (size.width, size.height), bytes(mask))


def _in_front(histogram: Sequence[int]) -> int:
    """The pixels that are not transparent."""
    return sum(histogram[TRANSPARENT + 1 :])


def alpha_problems(alpha: Image.Image, seed: Region) -> list[str]:
    """Why the alpha of a cutout is not that of a cutout of ``seed``.

    ``alpha`` is the whole alpha channel of the picture (mode ``L``) and
    ``seed`` the box of the object, relative to the picture. The subject must
    be opaque through the inner part of its box; the picture beyond the box,
    with a little room for an object that reaches past its box, must be
    transparent; there must be something in front and transparency around it.
    An alpha that is opaque exactly over the whole box is a crop wearing a
    mask: it is refused -- a crop is never called a cutout.
    """
    size = Size(alpha.width, alpha.height)
    box = images.pixels(seed, size)
    box_w, box_h = box[2] - box[0], box[3] - box[1]
    if min(box_w, box_h) < 1:
        return ["the box of the object is smaller than a pixel of the picture"]
    whole = alpha.histogram()
    if not _in_front(whole):
        return ["nothing is in front of the cutout"]
    if not any(whole[: TRANSPARENT + 1]):
        return ["the cutout has no transparency around the subject"]

    if sum(alpha.crop(box).histogram()[OPAQUE:]) == box_w * box_h:
        return ["the whole box is opaque: that is a crop, not a cutout"]

    # A rectangle, however thin its transparent ring, is a crop wearing a
    # mask: a subject that fills the outline of what is in front is not a
    # subject cut out of a picture (an ellipse fills about 79 hundredths of
    # its outline's box).
    outline = alpha.point(lambda value: 255 if value > TRANSPARENT else 0).getbbox()
    if outline is not None:
        area = (outline[2] - outline[0]) * (outline[3] - outline[1])
        filled = _in_front(alpha.crop(outline).histogram())
        if area and filled * 100 >= area * 97:
            return ["the subject is a rectangle: that is a crop, not a cutout"]

    core = (
        box[0] + math.floor(box_w * (1 - CORE) / 2),
        box[1] + math.floor(box_h * (1 - CORE) / 2),
        box[2] - math.floor(box_w * (1 - CORE) / 2),
        box[3] - math.floor(box_h * (1 - CORE) / 2),
    )
    opaque = sum(alpha.crop(core).histogram()[OPAQUE:])
    core_area = (core[2] - core[0]) * (core[3] - core[1])
    if core_area == 0 or opaque < core_area * SUBJECT_OPAQUE:
        return ["the subject is not opaque through its box"]

    grown = (
        max(0, math.floor(box[0] - OUTSIDE * box_w)),
        max(0, math.floor(box[1] - OUTSIDE * box_h)),
        min(size.width, math.ceil(box[2] + OUTSIDE * box_w)),
        min(size.height, math.ceil(box[3] + OUTSIDE * box_h)),
    )
    outside = size.width * size.height - (grown[2] - grown[0]) * (grown[3] - grown[1])
    if outside > 0:
        beyond = _in_front(whole) - _in_front(alpha.crop(grown).histogram())
        if beyond > outside * OUTSIDE_TOLERANCE:
            return ["the cutout is not transparent around the subject"]
    return []


def cutout(
    picture: images.Decoded,
    segmenter: Segmenter,
    seed: Region,
    target: Size | tuple[int, int] | None = None,
) -> photos.Rendered:
    """V02: the object of ``seed`` cut out of the picture by ``segmenter``.

    The mask is taken, checked (``mask_problems``, ``alpha_problems``), and
    composed with the picture into an image with alpha. What is kept is the
    box of the object with a little room around it, cut down to what is in
    front. The file is a PNG, never enlarged beyond the picture.
    """
    _frame, place = photos.place_of("V02", target)
    size = Size(picture.image.width, picture.image.height)
    try:
        mask = segmenter.mask(picture.image, seed)
    except MemoryError:
        # The server ran out of room: not the model's doing. The attempt
        # fails and is asked again; nothing is refused.
        raise
    except Exception as error:
        # The adapter is not this module's; its error is kept as the cause and
        # nothing of it is put in a message.
        raise Refused("the segmenter could not cut the object out") from error
    alpha = mask_image(mask, size)
    problems = alpha_problems(alpha, seed)
    if problems:
        raise Refused("the cutout is not a cutout: " + "; ".join(problems))

    rgba = picture.image.convert("RGBA")
    rgba.putalpha(alpha)
    box = images.pixels(seed, size)
    box_w, box_h = box[2] - box[0], box[3] - box[1]
    kept = (
        max(0, math.floor(box[0] - PADDING * box_w)),
        max(0, math.floor(box[1] - PADDING * box_h)),
        min(size.width, math.ceil(box[2] + PADDING * box_w)),
        min(size.height, math.ceil(box[3] + PADDING * box_h)),
    )
    part = rgba.crop(kept)
    front = part.getchannel("A").point(lambda value: 255 if value > TRANSPARENT else 0).getbbox()
    if front is None:  # told above already; nothing is cut for it here
        raise Refused("the cutout is not a cutout: nothing is in front of the cutout")
    # What is composed is the mask the checks passed: nothing is laid over it
    # or taken from it afterwards -- the alpha of the file is the alpha that
    # was validated.
    part = part.crop(front)
    span_w, span_h = part.width, part.height

    framing = images.whole(Size(span_w, span_h), place.aspect)
    asked = min(place.width / span_w, place.height / span_h)
    placed = images.render(part, framing, place)
    left, top = kept[0] + front[0], kept[1] + front[1]
    geometry = {
        **framing.facts(Size(span_w, span_h)),
        "target": [place.width, place.height],
        "scale": round(placed.scale, 6),
        "below_target": asked > 1,
        "encoder": photos.ENCODER,
        "source": [picture.size.width, picture.size.height],
        "color": picture.color,
        # The box of the object, relative to the file.
        "seed": [
            round((box[0] - left) / span_w, 6),
            round((box[1] - top) / span_h, 6),
            round((box[2] - left) / span_w, 6),
            round((box[3] - top) / span_h, 6),
        ],
        "model": segmenter.model,
        "version": segmenter.version,
        "license": segmenter.license,
    }
    return photos.encoded("V02", placed.image, geometry, None)


# --- The local model cache --------------------------------------------------------


def license_named(text: str) -> str | None:
    """The license a license file names, among those this build may use; None
    when it names none of them. The file is read by what it says, at its head:
    its SPDX identifier, or the license's own opening words, matched exactly
    and as the first line -- never as a substring somewhere in the file. A
    research-only text that quotes a permissive clause names no license this
    build may use."""
    for line in text.splitlines():
        head, _colon, identifier = line.strip().partition(":")
        if head.strip().lower() == "spdx-license-identifier":
            found = identifier.strip()
            return found if found in ALLOWED_LICENSES else None
        if line.strip():
            break  # only the head of the file carries the identifier
    lines = [line.strip().lower() for line in text.splitlines()]
    if not lines or not lines[0]:
        return None
    if lines[0] == "mit license" and any(
        line.startswith("permission is hereby granted, free of charge") for line in lines
    ):
        return "MIT"
    if lines[0] == "apache license" and any(
        line == "version 2.0, january 2004" for line in lines[:3]
    ):
        return "Apache-2.0"
    if lines[0].startswith("redistribution and use in source and binary forms"):
        # The clauses are looked for in the file with its whitespace
        # collapsed: a license is wrapped however the writer wrapped it. What
        # marks the four-clause license is its advertising clause -- "all
        # advertising materials mentioning", a phrase no clause of the
        # three-clause license carries. The neither-the-name clause of the
        # three-clause license ends with "without specific prior written
        # permission" too, so that phrase names nothing. The advertising
        # clause is refused below: it is not one this build may use.
        body = " ".join(" ".join(lines).split())
        if "all advertising materials mentioning" in body:
            return "BSD-4-Clause"
        if "neither the name of" in body:
            return "BSD-3-Clause"
        return "BSD-2-Clause"
    return None


@dataclass(frozen=True, slots=True)
class Model:
    """A model of the cache that may be used: everything about it was checked."""

    model_id: str
    # What runs it: the adapter asked for.
    kind: str
    version: str
    license: str
    # The weights, inside the cache.
    path: Path
    sha256: str

    @property
    def name(self) -> str:
        return f"{self.model_id}@{self.version}"


def _hashed(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


class ModelCache:
    """A directory of local models. A model is a directory named for its id
    that holds three things::

        <model id>/model.json   {"model_id", "kind", "version", "license", "file", "sha256"}
        <model id>/LICENSE      the license, naming one this build may use
        <model id>/<file>       the weights, with the SHA-256 the manifest names

    A model is used only when all three are there and agree. One that is not
    is not an error: it is not used, and ``checked`` says why. The cache is
    filled by hand, at deployment; nothing here writes to it or fetches.
    """

    def __init__(self, root) -> None:
        self.root = Path(root)

    def checked(self) -> dict[str, tuple[Model | None, str | None]]:
        """``{model id: (the model, or None; why it is not used, or None)}``,
        for every directory of the cache."""
        found: dict[str, tuple[Model | None, str | None]] = {}
        try:
            directories = sorted(self.root.iterdir())
        except OSError:
            return found
        for directory in directories:
            if directory.is_symlink() or not directory.is_dir():
                continue
            try:
                found[directory.name] = self._read(directory)
            except OSError:
                found[directory.name] = (None, "the model cannot be read")
        return found

    def models(self) -> tuple[Model, ...]:
        """The models that may be used, by id."""
        return tuple(model for model, _ in self.checked().values() if model is not None)

    def _read(self, directory: Path) -> tuple[Model | None, str | None]:
        try:
            manifest = json.loads((directory / MANIFEST).read_bytes())
        except OSError:
            return None, "no manifest"
        except ValueError:
            return None, "the manifest is not a JSON document"
        if not isinstance(manifest, dict):
            return None, "the manifest is not an object"
        said = {
            name: manifest.get(name)
            for name in ("model_id", "kind", "version", "license", "file", "sha256")
        }
        if any(not isinstance(value, str) or not value for value in said.values()):
            return None, (
                "the manifest does not name the model, its kind, its version, "
                "its license, its file and the hash of that file"
            )
        if directory.name != said["model_id"]:
            return None, "the model is not in the directory of its id"
        if any(not _ID.fullmatch(said[name]) for name in ("model_id", "kind", "version")):
            return None, "a name in the manifest is not a plain name"
        if said["license"] not in ALLOWED_LICENSES:
            return None, (
                f"{said['license'][:40]!r} is not a license this build may use a model under"
            )
        if not _NAME.fullmatch(said["file"]):
            return None, "the file of the weights is not a plain name"
        if not _HASH.fullmatch(said["sha256"]):
            return None, "the hash of the weights is not a SHA-256"

        path = directory / said["file"]
        if path.is_symlink() or not path.is_file():
            return None, "the weights are missing"
        if not self._inside(path):
            return None, "the weights are outside the cache"
        if _hashed(path) != said["sha256"]:
            return None, "the weights are not what the manifest names"

        text = None
        for name in LICENSE_FILES:
            candidate = directory / name
            if candidate.is_symlink() or not candidate.is_file():
                continue
            try:
                text = candidate.read_bytes().decode("utf-8-sig")
            except UnicodeDecodeError:
                return None, "the license file is not a text"
            break
        if text is None:
            return None, "no license file: a model without one is not used"
        named = license_named(text)
        if named is None:
            return None, "the license file does not name a license this build may use"
        if named != said["license"]:
            return None, "the license file names another license than the manifest"
        return (
            Model(
                said["model_id"],
                said["kind"],
                said["version"],
                named,
                path,
                said["sha256"],
            ),
            None,
        )

    def _inside(self, path: Path) -> bool:
        try:
            return path.resolve().is_relative_to(self.root.resolve())
        except OSError:
            return False


# --- What this build has ----------------------------------------------------------

if TYPE_CHECKING:
    # What makes the segmenter for a model of the kind an adapter runs.
    Factory = Callable[[Model], Segmenter]

# The adapters, by the kind of model they run. Empty in this build.
_ADAPTERS: dict[str, Factory] = {}
# What ``available`` found, and what the cache was seen to hold, by cache
# directory: looking is not free -- the weights are hashed -- and the cache
# changes at deployment, not while a process runs. The weights are hashed
# once, at the first look, and what was found is kept. ``refresh`` forgets it.
_found: dict[str, Segmenter | None] = {}
_checked: dict[str, dict[str, tuple[Model | None, str | None]]] = {}


def register(kind: str, factory: Factory) -> None:
    """Let ``factory`` make the segmenter for models of ``kind``. Another
    factory for a kind that has one is refused: one kind, one adapter."""
    known = _ADAPTERS.get(kind)
    if known is not None and known is not factory:
        raise ValueError(f"another adapter already runs models of {kind}")
    _ADAPTERS[kind] = factory


def unregister(kind: str, factory: Factory) -> None:
    """Take back a registration; only the factory that made it can."""
    if _ADAPTERS.get(kind) is factory:
        del _ADAPTERS[kind]


def adapters() -> tuple[str, ...]:
    """The kinds of model this build can run."""
    return tuple(sorted(_ADAPTERS))


def refresh() -> None:
    """Forget what was found in the cache; the next ``available`` looks again."""
    _found.clear()
    _checked.clear()


def cache_root() -> Path | None:
    """The configured directory of the cache, or None when none is."""
    configured = str(getattr(settings, CACHE_SETTING, "") or "").strip()
    return Path(configured) if configured else None


def checked(root: Path) -> dict[str, tuple[Model | None, str | None]]:
    """What the cache at ``root`` holds, as it was when last looked at: for
    every model of it, the model, or why it is not used. The weights of a
    model are hashed once, at the first look; ``status`` and ``available``
    read what was found and hash nothing again."""
    key = str(root)
    if key not in _checked:
        _checked[key] = ModelCache(root).checked()
    return _checked[key]


def available() -> Segmenter | None:
    """The segmenter of this build, or None: there is none when no cache is
    configured, when no model in it passes every check, or when no adapter
    here runs the kind of model that does."""
    root = cache_root()
    if root is None:
        return None
    key = str(root)
    if key not in _found:
        _found[key] = _start(checked(root))
    return _found[key]


def _start(models: dict[str, tuple[Model | None, str | None]]) -> Segmenter | None:
    for model, _reason in models.values():
        if model is None:
            continue
        factory = _ADAPTERS.get(model.kind)
        if factory is None:
            continue
        try:
            return factory(model)
        except Exception as error:
            # The adapter is not this module's. The class name is all that is
            # logged, and the next model is tried.
            logger.warning("A local model could not be started (%s).", type(error).__name__)
    return None


def status() -> dict:
    """What this build can say of the cutout: whether a segmenter is there,
    and for every model of the cache whether it is used and why not. No path
    is in it, and nothing is hashed again to say it."""
    root = cache_root()
    if root is None:
        return {"cache": "not configured", "segmenter": None, "models": {}, "adapters": adapters()}
    segmenter = available()
    return {
        "cache": "configured",
        "segmenter": None if segmenter is None else f"{segmenter.model}@{segmenter.version}",
        "models": {model_id: reason for model_id, (_model, reason) in checked(root).items()},
        "adapters": adapters(),
    }


__all__ = [
    "ALLOWED_LICENSES",
    "CACHE_SETTING",
    "LICENSE_FILES",
    "MANIFEST",
    "OPAQUE",
    "PADDING",
    "TRANSPARENT",
    "Model",
    "ModelCache",
    "Segmenter",
    "adapters",
    "alpha_problems",
    "available",
    "cache_root",
    "cutout",
    "license_named",
    "mask_image",
    "mask_problems",
    "refresh",
    "register",
    "status",
    "unregister",
]
