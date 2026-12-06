"""The bounding box of an object in a photo.

The schema asks for four numbers from 0 to 1 or nothing. That ``xmin`` comes
before ``xmax`` the schema cannot say, and neither can it refuse ``true``,
which Python counts as a number. Both are said here.
"""

from __future__ import annotations

import math

from travelbook.contracts.problems import Problem


def bbox_problems(value: object, path: str) -> list[Problem]:
    """Problems of ``[xmin, ymin, xmax, ymax]``, relative to the oriented photo:
    four finite numbers with ``0 <= xmin < xmax <= 1``, the same for ``y``."""
    if value is None:
        return []
    if not isinstance(value, list) or len(value) != 4:
        return [Problem(path, "bbox", "must be a list of four numbers [xmin, ymin, xmax, ymax]")]
    # An integer is always finite; only a float can be infinite or not a
    # number, and a whole number too long for a float is refused by its type.
    if any(
        isinstance(number, bool)
        or not isinstance(number, int | float)
        or (isinstance(number, float) and not math.isfinite(number))
        for number in value
    ):
        return [Problem(path, "bbox", "must hold four finite numbers")]
    xmin, ymin, xmax, ymax = value
    if not all(0 <= number <= 1 for number in value):
        return [
            Problem(
                path, "bbox", "coordinates are numbers from 0 to 1: they are relative to the photo"
            )
        ]
    if xmin >= xmax:
        return [Problem(path, "bbox", f"xmin must be smaller than xmax (xmin {xmin}, xmax {xmax})")]
    if ymin >= ymax:
        return [Problem(path, "bbox", f"ymin must be smaller than ymax (ymin {ymin}, ymax {ymax})")]
    return []


__all__ = ["bbox_problems"]
