"""The input of the plan: the prompt the model is given for a snapshot.

Two messages. The system message is trusted: the common part of the runtime
prompts, the part of the plan, and what the contract asks to supply with
them (spec/03) -- the output schema, the text types with the roles each may
take, and the version of the prompt. The prompt files are read as they were
copied and nothing is added to them. The user message is data only: the
snapshot, serialized as one JSON object. Nothing of the snapshot is ever put
into the system message.

The snapshot goes complete when it fits the input bound. When it does not,
the model gets a compact manifest: every record, with every long text cut to
its beginning and its full length said next to it. The records the user
protected stay whole for as long as that fits. Nothing is dropped, and
nothing is cut silently (spec/01, spec/03). A snapshot that fits not even
compact is refused before anything is paid for.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from typing import Any

from travelbook.catalog import registry
from travelbook.contracts.loader import digest, prompt, schema
from travelbook.contracts.problems import Problem
from travelbook.core.errors import unprocessable
from travelbook.editorial.models import InputMode
from travelbook.editorial.snapshot import COLLECTIONS, KEYS, Snapshot, identity_of, reference_key
from travelbook.editorial.validation import SCHEMA, plan_problems
from travelbook.gateway.interface import Prompt

OPERATION = "l5_plan"
COMMON = "common"
# The one request of the plan is about the whole trip.
SELECTOR = "global"
# Characters of the user message a plan is sent within, at most. The model
# the dated snapshot prices for ``l5_plan`` documents a context this bound
# fits in, with the gateway's estimate (one token per UTF-8 byte, the output
# bound reserved) beside it -- tests/test_editorial_input.py holds the bound
# against the snapshot. It keeps a runaway input from being sent.
INPUT_CHAR_BUDGET = 300_000
# A text this short is never cut: identifiers, statuses and labels stay.
KEEP_CHARS = 48
# What a long text is cut to, tried from the longest: the first that fits
# wins. No rung keeps less than KEEP_CHARS of a beginning, and the last rung
# keeps KEEP_CHARS, not nothing: the model is never asked to plan over a
# text it was not allowed to read.
CUT_LADDER = (240, 120, 60, KEEP_CHARS)
MESSAGE = "The snapshot of the trip is too large to be the input of a plan."


@cache
def prompt_version() -> str:
    """The versions of the two prompt files of the plan, joined: the SHA-256
    of ``common.md`` and that of ``l5_plan.md``."""
    return f"{prompt(COMMON)[1]}+{prompt(OPERATION)[1]}"


@cache
def _supplied() -> str:
    """What the contract asks to supply with the prompt: the output schema,
    the text types with their roles, and the version of the prompt."""
    contract = schema(SCHEMA)
    output = json.dumps(contract, ensure_ascii=False, separators=(",", ":"), default=dict)
    types = contract["properties"]["units"]["items"]["properties"]["texts"]["items"]["properties"]
    roles_of = {
        entry.id: list(entry.slot_roles)
        for entry in registry.entries().values()
        if entry.id in types["type"]["enum"]
    }
    return (
        f"Output schema ({contract['$id']}):\n{output}\n\n"
        "Text types and the roles each may take:\n"
        + json.dumps(roles_of, ensure_ascii=False, separators=(",", ":"))
        + f"\n\nPrompt version: {prompt_version()}"
    )


@cache
def system_text() -> str:
    """The trusted message: the common part, then the plan, then what is
    supplied with them."""
    return "\n\n".join((prompt(COMMON)[0], prompt(OPERATION)[0], _supplied()))


def _dumps(value: Any) -> str:
    """One JSON object, as compact as it goes, with its keys in order: the
    same snapshot is always the same text, and so the same hash."""
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True
    )


def _sent(view: Snapshot) -> dict:
    """The twelve keys of the contract, and nothing else: whatever else the
    builder returned is not sent to the model (spec/03)."""
    return {key: view.data[key] for key in KEYS}


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _cut(value: Any, cut: int, cut_texts: list) -> Any:
    """``value`` with every text longer than ``cut`` replaced by its
    beginning and the length of the whole. Every rung of the ladder is at
    least ``KEEP_CHARS``, so a beginning is never empty. A reference stays
    as it is, under whatever key."""
    if isinstance(value, dict):
        return {
            key: item if reference_key(key) else _cut(item, cut, cut_texts)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_cut(item, cut, cut_texts) for item in value]
    if isinstance(value, str) and len(value) > cut:
        cut_texts.append(value)
        return {"beginning": value[:cut], "total_chars": len(value)}
    return value


def _omission(view: Snapshot) -> dict:
    """What the owners refused and the snapshot left out: the count per kind
    and the references, as the compaction of the plan records it."""
    if not view.omitted:
        return {}
    return {
        "omitted": dict(sorted(Counter(ref.kind for ref in view.omitted).items())),
        "omitted_refs": sorted(str(ref) for ref in view.omitted),
    }


def _compact_input(view: Snapshot, complete: str, budget: int, omitted: dict) -> tuple[str, dict]:
    """The compact manifest of a snapshot that does not fit the bound, and
    what was cut to make it."""
    for whole in (view.protected_records, frozenset()):
        for cut in CUT_LADDER:
            cut_texts: list[str] = []
            body = {}
            for key in KEYS:
                value = view.data[key]
                if key not in COLLECTIONS:
                    body[key] = _cut(value, cut, cut_texts)
                    continue
                body[key] = []
                for item in view.collections[key]:
                    found = identity_of(item, key)
                    body[key].append(
                        item if found is not None and found in whole else _cut(item, cut, cut_texts)
                    )
            facts = {
                "snapshot_chars": len(complete),
                "input_bound_chars": budget,
                "cut_after_chars": cut,
                "shown_in_full": sorted(str(ref) for ref in whole),
                "texts_cut": len(cut_texts),
                "long_text": {
                    "beginning": "the first characters of a long text",
                    "total_chars": "the length of the whole text",
                },
                **omitted,
            }
            user = _dumps({"compact": facts, "snapshot": body})
            if len(user) <= budget:
                return user, facts | {"snapshot_hash": _sha256(complete)}
    raise unprocessable(
        "invalid_input",
        f"{MESSAGE} Even with beginnings of {CUT_LADDER[-1]} characters, the snapshot is "
        f"{len(complete)} characters against a bound of {budget}.",
        {
            "characters": len(complete),
            "bound": budget,
            "cut_after_chars": CUT_LADDER[-1],
        },
    )


@dataclass(frozen=True, slots=True)
class PlanInput:
    """What one call of the plan is given, and what identifies it."""

    system: str
    user: str
    snapshot: Snapshot
    prompt_version: str
    schema_digest: str
    # SHA-256 of the user message: of what was sent as data.
    input_hash: str
    input_mode: str
    # In manifest mode, what the compact input cut; the records the owners
    # refused and the snapshot left out, in either mode; None when the
    # snapshot was sent complete and nothing was omitted.
    compaction: dict | None

    def prompt(self) -> Prompt:
        return Prompt(
            operation=OPERATION,
            prompt_version=self.prompt_version,
            system=self.system,
            user=self.user,
            selector=SELECTOR,
        )

    def problems(self, response: Mapping) -> list[Problem]:
        """The validator the gateway calls: the plan against this snapshot."""
        return plan_problems(response, self.snapshot)


def build_input(snapshot: Mapping | Snapshot, *, budget: int = INPUT_CHAR_BUDGET) -> PlanInput:
    """The input of the plan for a snapshot. The snapshot goes complete when
    its text fits ``budget`` characters; otherwise as a compact manifest that
    does. Raises 422 ``invalid_input`` for a snapshot no plan can be made
    from: before anything is paid for."""
    if not isinstance(budget, int) or budget <= 0:
        raise ValueError("the input bound is a positive number of characters")
    view = snapshot if isinstance(snapshot, Snapshot) else Snapshot(snapshot)
    complete = _dumps(_sent(view))
    omitted = _omission(view)
    if len(complete) <= budget:
        user, mode, compaction = complete, InputMode.COMPLETE, (omitted or None)
    else:
        user, compaction = _compact_input(view, complete, budget, omitted)
        mode = InputMode.MANIFEST
    return PlanInput(
        system=system_text(),
        user=user,
        snapshot=view,
        prompt_version=prompt_version(),
        schema_digest=digest(SCHEMA),
        input_hash=_sha256(user),
        input_mode=mode,
        compaction=compaction,
    )


__all__ = [
    "CUT_LADDER",
    "INPUT_CHAR_BUDGET",
    "KEEP_CHARS",
    "MESSAGE",
    "OPERATION",
    "SELECTOR",
    "PlanInput",
    "build_input",
    "prompt_version",
    "system_text",
]
