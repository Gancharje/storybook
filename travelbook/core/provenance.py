"""What a record says about where it came from: identifiers and hashes.

Provenance is stored with every evidence row and every component. It names
who produced something and under which call, prompt and model. It never holds
what was sent or what came back: no prompt, no output of a provider, no key,
no path.
"""

from __future__ import annotations

import re
import unicodedata

# The parts of a provenance, and what each one is.
KEYS = {
    "producer": "who made it: a role (L1 … L5), the host or the person",
    "model_call": "the id of the model call it came from",
    "input_hash": "SHA-256 of what was sent, in hexadecimal",
    "prompt_version": "the version of the prompt",
    "model_id": "the provider's id of the model",
    "attempt": "the number of the attempt, when there was more than one",
}
VALUE_MAX_LENGTH = 200
_HASH = re.compile(r"[0-9a-f]{64}")


def problems(value: object) -> list[str]:
    """What is wrong with ``value`` as a provenance; nothing when it is one."""
    if not isinstance(value, dict):
        return ["provenance is an object"]
    found = []
    for key, item in value.items():
        if key not in KEYS:
            found.append(f"{key!r} is not part of a provenance")
        elif item is None:
            continue
        elif (
            not isinstance(item, str)
            or not item
            or len(item) > VALUE_MAX_LENGTH
            or any(unicodedata.category(char) == "Cc" for char in item)
        ):
            found.append(f"{key} is a short text on one line")
        elif key == "input_hash" and not _HASH.fullmatch(item):
            found.append("input_hash is a SHA-256 in hexadecimal")
    return found


__all__ = ["KEYS", "VALUE_MAX_LENGTH", "problems"]
