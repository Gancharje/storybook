"""Strict JSON: what the host accepts as one model output.

The standard decoder is lenient in ways a contract must not be. It keeps the
last of two equal keys, accepts ``NaN`` and the infinities (which are not
JSON), turns an overflowing exponent into an infinity, and makes strings that
cannot be stored. Everything here refuses those, bounds the size and the
depth, and insists on exactly one JSON object with nothing after it.

The specification asks for one JSON object, extra keys refused, invalid
references refused and a truncated output refused (spec/03). The keys and the
references are the work of the schemas and of the service validators; this
module makes sure there is an object to validate.
"""

from __future__ import annotations

import json
import math

from travelbook.contracts.problems import Problem

# Bytes of one output the host reads at most. The schemas allow more than a
# few hundred kilobytes: an output of L4 at every limit of its schema holds a
# hundred excerpts and hundreds of texts of 12 000 characters, an output of L2
# names up to 200 photos in each of its topics -- together a little over ten
# mebibytes in the widest characters. Thirty-two hold all of it and still put
# a bound on what a provider can send.
DEFAULT_LIMIT = 32 * 1024 * 1024
MAX_DEPTH = 32


class NotAnObject(Exception):
    """The output is not one JSON object the host can read."""

    def __init__(self, problems: list[Problem]):
        super().__init__(problems[0].message if problems else "")
        self.problems = problems


class _Duplicate(Exception):
    pass


class _NotANumber(Exception):
    pass


def _object(pairs: list[tuple[str, object]]) -> dict:
    seen = set()
    for key, _value in pairs:
        if key in seen:
            raise _Duplicate(key)
        seen.add(key)
    return dict(pairs)


def _refuse_constant(name: str) -> object:
    raise _NotANumber(name)


def _refused(code: str, message: str) -> NotAnObject:
    return NotAnObject([Problem("$", code, message)])


def _lone_surrogate(text: str) -> bool:
    """A lone surrogate: it passes the decoder and fails on the way to the
    database (the category ``Cs``). This is the narrower private rule of "is
    this text at all" here -- what a record may keep is
    ``contracts.checks.unstorable``, which refuses more (review v4, Q6)."""
    return not text.isascii() and any("\ud800" <= char <= "\udfff" for char in text)


def _check_value(root: dict) -> None:
    stack = [(root, 1)]
    while stack:
        node, depth = stack.pop()
        if depth > MAX_DEPTH:
            raise _refused("too_deep", f"The output is nested deeper than {MAX_DEPTH} levels.")
        if isinstance(node, dict):
            for key, value in node.items():
                if _lone_surrogate(key):
                    raise _refused(
                        "not_json", "The output holds a character that cannot be stored as text."
                    )
                stack.append((value, depth + 1))
        elif isinstance(node, list):
            stack.extend((value, depth + 1) for value in node)
        elif isinstance(node, str):
            if _lone_surrogate(node):
                raise _refused(
                    "not_json", "The output holds a character that cannot be stored as text."
                )
        elif isinstance(node, float) and not math.isfinite(node):
            raise _refused("not_json", "The output holds a number too large for JSON.")


def _reason(error: ValueError) -> str:
    if isinstance(error, json.JSONDecodeError):
        return f"The output is not JSON ({error.msg} at character {error.pos})."
    # A number the decoder refuses to build: an integer of more digits than
    # Python reads. Its own message would advise changing the interpreter.
    return "The output is not JSON: it holds a number with too many digits."


def parse_output(data: bytes | str, *, limit: int = DEFAULT_LIMIT) -> dict:
    """The one JSON object in ``data``; ``NotAnObject`` with the reasons.

    Nothing of the output is repeated in a reason except the name of a key
    that appears twice.
    """
    if isinstance(data, bytes | bytearray):
        try:
            text = bytes(data).decode("utf-8")
        except UnicodeDecodeError:
            raise _refused("not_json", "The output is not UTF-8 text.") from None
    elif isinstance(data, str):
        text = data
    else:
        raise TypeError("the output is bytes or text")

    try:
        size = len(text.encode("utf-8"))
    except UnicodeEncodeError:
        raise _refused(
            "not_json", "The output holds a character that cannot be stored as text."
        ) from None
    if size > limit:
        raise _refused("too_large", f"The output has {size} bytes; the host reads at most {limit}.")
    if text.startswith("\ufeff"):
        raise _refused("not_json", "The output starts with a byte-order mark.")

    try:
        value = json.loads(text, object_pairs_hook=_object, parse_constant=_refuse_constant)
    except _Duplicate as error:
        raise _refused(
            "duplicate_key", f"The key {error.args[0]!r} appears twice in one object."
        ) from None
    except _NotANumber as error:
        raise _refused("not_json", f"{error.args[0]} is not a number of JSON.") from None
    except RecursionError:
        raise _refused(
            "too_deep", f"The output is nested deeper than {MAX_DEPTH} levels."
        ) from None
    except ValueError as error:
        raise _refused("not_json", _reason(error)) from None

    if not isinstance(value, dict):
        raise _refused("not_json", "The output is not one JSON object.")
    _check_value(value)
    return value


__all__ = ["DEFAULT_LIMIT", "MAX_DEPTH", "NotAnObject", "parse_output"]
