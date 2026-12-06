"""Versioned runtime prompt composition; context is data, never instructions."""

import hashlib
import json
from collections.abc import Mapping

from travelbook.contracts.loader import SCHEMA_NAMES, prompt, schema
from travelbook.gateway.interface import Prompt


def _plain(value):
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_plain(item) for item in value]
    return value


def build_prompt(operation, context, *, selector="", images=()):
    if operation not in SCHEMA_NAMES or not isinstance(context, Mapping):
        raise ValueError("Invalid runtime prompt.")
    common, _ = prompt("common")
    role, _ = prompt(operation)
    contract = json.dumps(_plain(schema(operation)), ensure_ascii=False, separators=(",", ":"))
    system = f"{common}\n\n{role}\n\nOutput JSON schema:\n{contract}"
    version = hashlib.sha256(system.encode("utf-8")).hexdigest()
    user = json.dumps(_plain(context), ensure_ascii=False, allow_nan=False, sort_keys=True)
    return Prompt(operation, version, system, user, tuple(images), selector)


def input_digest(request: Prompt) -> str:
    """Hash the exact input without storing prompts, selectors or photo bytes."""
    fields = [
        request.operation,
        request.prompt_version,
        request.system,
        request.user,
        request.selector,
        [[image.media_type, hashlib.sha256(image.data).hexdigest()] for image in request.images],
    ]
    return hashlib.sha256(
        json.dumps(fields, ensure_ascii=True, separators=(",", ":")).encode()
    ).hexdigest()
