"""The fixed vocabulary of pictograms the package draws itself.

An icon is a few geometric shapes in a square of ten by ten; nothing is read
from anywhere and nothing is fetched: an icon that is not named here does not
exist, and a request whose ``icon_key`` is not in the vocabulary is refused
(``unknown_icon``). Every shape is drawn with the ink of the style, filled or
outlined, and scales to any slot as vector paths -- no third-party icon set
is imported, and no LLM draws an SVG.

The names are lowercase English words, kept stable: a payload that names an
icon names one of these.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import cos, radians, sin


@dataclass(frozen=True, slots=True)
class Shape:
    """One shape of an icon, in the ten-by-ten box of the icon.

    ``kind`` is ``circle``, ``line``, ``path``, ``rect``, ``polyline`` or
    ``polygon``; ``at`` holds its geometry in the order the element wants it
    (center and radius, two points, path data, rect and so on). ``filled``
    draws the shape filled with ink instead of an outline.
    """

    kind: str
    at: tuple[float, ...]
    filled: bool = False


def _ray(cx: float, cy: float, radius: float, angle: float) -> tuple[float, float]:
    """A point of a circle, ``angle`` in degrees, 0 pointing right."""
    return (cx + radius * cos(radians(angle)), cy + radius * sin(radians(angle)))


def _sun() -> tuple[Shape, ...]:
    parts = [Shape("circle", (5.0, 5.0, 2.2))]
    for angle in range(0, 360, 45):
        x1, y1 = _ray(5, 5, 3.3, angle)
        x2, y2 = _ray(5, 5, 4.4, angle)
        parts.append(Shape("line", (x1, y1, x2, y2)))
    return tuple(parts)


def _star() -> tuple[Shape, ...]:
    points = []
    for step in range(10):
        radius = 4.2 if step % 2 == 0 else 1.8
        angle = -90 + step * 36
        x, y = _ray(5, 5.3, radius, angle)
        points.append(f"{x:.2f},{y:.2f}")
    return (Shape("polygon", (" ".join(points),), filled=True),)


def _waves() -> tuple[Shape, ...]:
    return (
        Shape("path", ("M1 4 Q2.2 2.6 3.4 4 T5.8 4 T8.2 4 T9.4 4",)),
        Shape("path", ("M1 6.4 Q2.2 5 3.4 6.4 T5.8 6.4 T8.2 6.4 T9.4 6.4",)),
    )


_CLOUD = "M2.2 6.9 a2 2 0 0 1 .3 -3.98 a2.7 2.7 0 0 1 5.2 -.5 a1.95 1.95 0 0 1 .5 4.4 Z"

ICONS: dict[str, tuple[Shape, ...]] = {
    "sun": _sun(),
    "star": _star(),
    "cloud": (Shape("path", (_CLOUD,)),),
    "rain": (
        Shape("path", (_CLOUD,)),
        Shape("line", (3.6, 7.9, 3.1, 9.2)),
        Shape("line", (5.4, 7.9, 4.9, 9.2)),
        Shape("line", (7.2, 7.9, 6.7, 9.2)),
    ),
    "snow": (
        Shape("line", (5, 1, 5, 9)),
        Shape("line", (1.5, 3, 8.5, 7)),
        Shape("line", (8.5, 3, 1.5, 7)),
    ),
    "storm": (
        Shape("path", (_CLOUD,)),
        Shape("polyline", ("4.9 6.6, 3.9 8.2, 5.1 8.2, 4.2 9.7",)),
    ),
    "wind": (
        Shape("path", ("M1.4 4.1 H6 a1.35 1.35 0 1 0 -1.35 -2.3",)),
        Shape("path", ("M1.4 6.4 H7.4 a1.45 1.45 0 1 1 -1.45 2.5",)),
    ),
    "heat": (
        Shape("rect", (4.3, 1.4, 1.4, 5.6, 0.7)),
        Shape("circle", (5, 8, 1.35), filled=True),
        Shape("line", (5, 4.4, 5, 7.2)),
    ),
    "cold": (
        Shape("rect", (4.3, 1.4, 1.4, 5.6, 0.7)),
        Shape("circle", (5, 8, 1.35)),
        Shape("line", (5, 4.4, 5, 7.2)),
        Shape("line", (7.6, 2.2, 9.2, 2.2)),
        Shape("line", (8.4, 1.4, 8.4, 3)),
    ),
    "mountain": (
        Shape("polyline", ("1 8.6, 4.2 3.2, 6.1 6.3, 7.5 4.3, 9.3 8.6",)),
        Shape("line", (1, 8.6, 9.3, 8.6)),
    ),
    "sea": _waves(),
    "forest": (
        Shape("polygon", ("3.2 1.8, 5.8 6.2, 0.6 6.2",)),
        Shape("line", (3.2, 6.2, 3.2, 8.2)),
        Shape("polygon", ("7 3.6, 9.2 7.2, 4.8 7.2",)),
        Shape("line", (7, 7.2, 7, 9)),
    ),
    "beach": (
        Shape("path", ("M1.7 5.2 a4.3 4.3 0 0 1 8.6 0 Z",)),
        Shape("line", (6, 5.2, 6, 8.6)),
        Shape("path", ("M4.4 8.9 Q6 7.9 7.6 8.9",)),
    ),
    "swim": (
        Shape("circle", (2.5, 3.3, 0.95)),
        Shape("line", (3.4, 4.3, 6.2, 5.2)),
        Shape("line", (6.2, 5.2, 8.4, 4.2)),
        Shape("path", ("M1 7 Q2.2 5.9 3.4 7 T5.8 7 T8.2 7 T9.4 7",)),
    ),
    "bike": (
        Shape("circle", (2.7, 6.9, 1.7)),
        Shape("circle", (7.3, 6.9, 1.7)),
        Shape("polyline", ("2.7 6.9, 4.7 3.9, 6.5 3.9, 7.3 6.9",)),
        Shape("line", (4.7, 3.9, 5.6, 6.9)),
        Shape("line", (6.5, 3.9, 7.1, 3.1)),
    ),
    "car": (
        Shape("polyline", ("1.3 7 1.3 5.4, 2.6 3.4, 6.6 3.4, 8.5 5.4, 8.7 5.4, 8.7 7",)),
        Shape("circle", (3.2, 7.2, 1)),
        Shape("circle", (6.9, 7.2, 1)),
    ),
    "bus": (
        Shape("rect", (1.7, 2.5, 6.6, 4.5, 0.6)),
        Shape("line", (1.7, 4.5, 8.3, 4.5)),
        Shape("circle", (3.4, 7.5, 0.85)),
        Shape("circle", (6.7, 7.5, 0.85)),
    ),
    "train": (
        Shape("rect", (2.3, 1.6, 5.4, 5.8, 0.9)),
        Shape("line", (2.3, 4.2, 7.7, 4.2)),
        Shape("circle", (3.8, 8, 0.75)),
        Shape("circle", (6.2, 8, 0.75)),
        Shape("line", (1.4, 9.5, 8.6, 9.5)),
    ),
    "plane": (
        Shape("polygon", ("1.4 5, 8.8 2.2, 6.5 8.4, 5 6.1",)),
        Shape("line", (8.8, 2.2, 5, 6.1)),
    ),
    "boat": (
        Shape("polygon", ("1.3 6.7, 8.7 6.7, 7.3 8.9, 2.7 8.9",)),
        Shape("line", (5, 1.9, 5, 6.7)),
        Shape("polygon", ("5 2.4, 7.5 6.2, 5 6.2",)),
    ),
    "walk": (
        Shape("circle", (4.7, 1.8, 0.9)),
        Shape("line", (4.7, 2.9, 4.7, 5.7)),
        Shape("line", (4.7, 5.7, 3.4, 8.7)),
        Shape("line", (4.7, 5.7, 6.1, 8.7)),
        Shape("line", (4.7, 3.5, 6.6, 4.7)),
        Shape("line", (4.7, 3.5, 2.9, 4.3)),
    ),
    "photo": (
        Shape("rect", (1.5, 2.4, 7, 5.3, 0.5)),
        Shape("circle", (3.6, 4.3, 0.8)),
        Shape("polyline", ("2.6 6.9, 4.7 5.1, 6 6.3, 7.1 5.5, 7.8 6.9",)),
    ),
    "music": (
        Shape("circle", (3.7, 7.5, 1), filled=True),
        Shape("line", (4.7, 7.5, 4.7, 2.5)),
        Shape("path", ("M4.7 2.5 a2.5 2.5 0 0 1 2.5 2.3",)),
    ),
    "food": (
        Shape("circle", (5, 5, 3.5)),
        Shape("circle", (5, 5, 2)),
    ),
    "coffee": (
        Shape("path", ("M2.6 4.5 H7.4 V6.9 A2.3 2.3 0 0 1 5.1 9.2 H4.9 A2.3 2.3 0 0 1 2.6 6.9 Z",)),
        Shape("path", ("M7.4 5 A1.7 1.7 0 0 1 7.4 8",)),
        Shape("line", (4.2, 3.2, 4.2, 1.8)),
        Shape("line", (5.8, 3.2, 5.8, 1.8)),
    ),
    "wine": (
        Shape("path", ("M3.3 1.8 H6.7 L6.3 4.7 A1.45 1.45 0 0 1 3.7 4.7 Z",)),
        Shape("line", (5, 6.4, 5, 8.5)),
        Shape("line", (3.7, 8.8, 6.3, 8.8)),
    ),
    "market": (
        Shape("polyline", ("1.4 3.5, 2.6 2.2, 3.8 3.5, 5 2.2, 6.2 3.5, 7.4 2.2, 8.6 3.5",)),
        Shape("polyline", ("2 3.5, 2 8.4, 8 8.4, 8 3.5",)),
        Shape("rect", (3.7, 5.9, 2.6, 2.5)),
    ),
    "museum": (
        Shape("polygon", ("5 1.4, 8.8 3.6, 1.2 3.6",)),
        Shape("line", (2.5, 4.3, 2.5, 7.8)),
        Shape("line", (4.2, 4.3, 4.2, 7.8)),
        Shape("line", (5.8, 4.3, 5.8, 7.8)),
        Shape("line", (7.5, 4.3, 7.5, 7.8)),
        Shape("line", (1.7, 8.6, 8.3, 8.6)),
    ),
    "church": (
        Shape("rect", (3.3, 5, 3.4, 3.7)),
        Shape("polygon", ("3.3 5, 5 3.3, 6.7 5",)),
        Shape("line", (5, 1.4, 5, 2.7)),
        Shape("line", (4.4, 2, 5.6, 2)),
    ),
    "castle": (
        Shape(
            "path",
            ("M2.2 8.8 V4.6 H3.4 V3.4 H4.5 V4.6 H5.5 V3.4 H6.6 V4.6 H7.8 V8.8 Z",),
        ),
    ),
    "people": (
        Shape("circle", (3.3, 3, 1.2)),
        Shape("path", ("M1.5 8.5 A1.8 1.8 0 0 1 5.1 8.5",)),
        Shape("circle", (6.9, 3.5, 1)),
        Shape("path", ("M5.3 8.5 A1.6 1.6 0 0 1 8.5 8.5",)),
    ),
    "child": (
        Shape("circle", (5, 2.1, 1)),
        Shape("line", (5, 3.3, 5, 6)),
        Shape("line", (5, 6, 4, 8.5)),
        Shape("line", (5, 6, 6, 8.5)),
        Shape("line", (5, 4.1, 3.8, 5.1)),
        Shape("line", (5, 4.1, 6.2, 5.1)),
    ),
    "heart": (
        Shape(
            "path",
            (
                "M5 8.7 C2.2 6.5 1.5 4.6 2.6 3.2 A2 2 0 0 1 5 2.9 A2 2 0 0 1 7.4 3.2 "
                "C8.5 4.6 7.8 6.5 5 8.7 Z",
            ),
            filled=True,
        ),
    ),
    "leaf": (
        Shape("path", ("M2.4 8 C2.4 4.4 4.6 2 8.2 1.8 8.4 5.4 6 8.1 2.4 8 Z",)),
        Shape("line", (3, 7.4, 7.8, 2.3)),
    ),
    "tent": (
        Shape("polygon", ("1.6 8.6, 5 2.1, 8.4 8.6",)),
        Shape("polyline", ("5 8.6, 4.1 5.9, 5 4.8, 5.9 5.9, 5 8.6",)),
    ),
    "compass": (
        Shape("circle", (5, 5, 3.6)),
        Shape("polygon", ("5 2.7, 6.1 5, 5 7.3, 3.9 5",)),
        Shape("circle", (5, 5, 0.45), filled=True),
    ),
    "map": (
        Shape("rect", (1.6, 2.2, 6.8, 5.6)),
        Shape("line", (4, 2.2, 4, 7.8)),
        Shape("line", (6.4, 2.2, 6.4, 7.8)),
    ),
    "clock": (
        Shape("circle", (5, 5, 3.6)),
        Shape("line", (5, 5, 5, 2.9)),
        Shape("line", (5, 5, 6.7, 5.7)),
    ),
    "speech": (
        Shape(
            "path",
            (
                "M2.6 2.3 H7.4 A1.3 1.3 0 0 1 8.7 3.6 V6 A1.3 1.3 0 0 1 7.4 7.3 H4.6 "
                "L2.6 9.2 V7.3 A1.3 1.3 0 0 1 1.3 6 V3.6 A1.3 1.3 0 0 1 2.6 2.3 Z",
            ),
        ),
        Shape("circle", (3.5, 4.8, 0.4), filled=True),
        Shape("circle", (5, 4.8, 0.4), filled=True),
        Shape("circle", (6.5, 4.8, 0.4), filled=True),
    ),
    "key": (
        Shape("circle", (3.1, 3.9, 1.7)),
        Shape("line", (4.3, 5.1, 8.5, 9.3)),
        Shape("line", (6.6, 8, 7.5, 7.1)),
        Shape("line", (7.8, 9.2, 8.6, 8.4)),
    ),
}

# A request names an icon by this name; the favorite marker is the star.
FAVORITE_ICON = "star"


def has(name: object) -> bool:
    """Whether ``name`` is a name of the vocabulary."""
    return isinstance(name, str) and name in ICONS


__all__ = ["FAVORITE_ICON", "ICONS", "Shape", "has"]
