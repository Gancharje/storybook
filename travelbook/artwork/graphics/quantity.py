"""Exact numbers: what a value of a request may be and how it is written.

A number of a request is a finite ``int`` or ``float`` (a JSON ``true`` is a
boolean, never a number, and an ``Infinity`` or ``NaN`` that slipped through
is refused). It is written exactly: a whole number without a decimal point, a
fraction the short way Python writes it back to the same value. The renderer
rounds nothing, converts nothing and computes nothing beyond the geometry of
the drawing: a number in the SVG is a number of the request, written as it
was given.

Units are compared as they are written: ``km`` and ``mi`` are different
units, and values of different units are refused on one axis
(``incomparable_units``) rather than converted. The code infers no unit and
no number from any text.
"""

from __future__ import annotations

import math
from decimal import Decimal


def is_number(value: object) -> bool:
    """Whether ``value`` is a number a request may carry: finite, not bool."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def text(value: int | float) -> str:
    """The exact written form of a number: ``412``, ``3.5``, ``0.75``.

    A float is written the shortest way Python reads it back to the same
    value; no digit is added, dropped or rounded, and the book never sees an
    exponent: ``0.00001`` and ``10000000000000000``, never ``1e-05`` or
    ``1e+16``.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"not a number of a request: {value!r}")
    if not math.isfinite(value):
        raise ValueError("a number of a request is finite")
    if isinstance(value, int):
        return str(value)
    if value.is_integer():
        return str(int(value))
    return format(Decimal(repr(value)), "f")


def is_unit(value: object) -> bool:
    """Whether ``value`` is a unit as the payload contract asks: a nonempty
    string of at most 100 characters."""
    return isinstance(value, str) and 0 < len(value) <= 100


__all__ = ["is_number", "is_unit", "text"]
