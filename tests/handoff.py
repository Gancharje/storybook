"""The synthetic example of the handoff: what it supplies for a trip.

The files under ``fixtures/handoff/examples`` are the handoff's own examples,
copied byte for byte in PR-03. They are synthetic: hand-authored for the
handoff, not the output of a live model and not anybody's memories.

``example`` reads one of them. ``Known`` is what a test lets exist for the
kinds whose models come with later pull requests (answers, topics, funnels,
units), a resolver that answers from a table; since PR-04 it also lets a photo
exist by a readable id where the application answers for photos by theirs. The
kinds that have a model answer through their real resolvers, behind the table.

A readable id of the examples -- ``asset:p01``, ``object:cup`` -- stands for
a canonical id (``examples/README.md`` of the handoff). For a photo, an
answer or a topic a test simply lets that id exist. For a record with a model
(an object, a claim, a memory) the test makes the record and maps the readable
id to it: through ``LocalIds`` inside the response that declares it, through
``substitute`` afterwards.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

from travelbook.contracts.checks import members
from travelbook.core import refs
from travelbook.core.refs import KINDS, Target

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).with_name("fixtures") / "handoff"
EXAMPLES = FIXTURES / "examples"
BASELINE = ROOT / "docs" / "handoff-baseline.sha256"

SCHEMAS = ("l1", "l2", "l3", "l4", "l5_plan", "l5_review", "l5_write", "component_payloads")
OUTPUTS = (
    "l1",
    "l1_second",
    "l2",
    "l3",
    "l4",
    "l5_plan",
    "l5_review",
    "l5_write",
    "l5_write_first",
)
EXAMPLE_NAMES = ("context_fixture", "negative_cases", *OUTPUTS)
PROMPT_NAMES = ("common", "l1", "l2", "l3", "l4", "l5_plan", "l5_review", "l5_write")

# Handoff path -> path in the repository, for everything that was copied.
COPIES = {
    **{
        f"contracts/{name}.schema.json": f"travelbook/contracts/schemas/{name}.schema.json"
        for name in SCHEMAS
    },
    "contracts/components.json": "travelbook/catalog/data/components.json",
    **{
        f"examples/{name}.json": f"tests/fixtures/handoff/examples/{name}.json"
        for name in EXAMPLE_NAMES
    },
    **{
        f"prompts/runtime/{name}.md": f"travelbook/contracts/prompts/{name}.md"
        for name in PROMPT_NAMES
    },
    # The dated candidate snapshot of the models and prices the gateway reads
    # (PR-06): data of the handoff, not a measured limit.
    "config/runware_models.json": "config/runware_models.json",
}


def baseline() -> dict[str, str]:
    """``{path in the handoff: SHA-256}`` of the baseline file."""
    lines = BASELINE.read_text(encoding="utf-8").splitlines()
    pairs = (line.split("  ", 1) for line in lines if line and not line.startswith("#"))
    return {path: digest for digest, path in pairs}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def example(name: str) -> dict:
    return json.loads((EXAMPLES / f"{name}.json").read_bytes())


def substitute(node, aliases: dict[str, str]):
    """The example with every reference the aliases name replaced by its
    canonical one. Nothing else changes."""
    if isinstance(node, dict):
        return {key: substitute(value, aliases) for key, value in node.items()}
    if isinstance(node, list):
        return [substitute(item, aliases) for item in node]
    if isinstance(node, str) and node in aliases:
        return aliases[node]
    return node


def request_items(response: dict) -> list[tuple[str, dict]]:
    """``(path, item)`` of every request and request draft of an output."""
    found = []
    for key, value, where, _container, _draft in members(response):
        if key in ("requests", "request_drafts") and isinstance(value, list):
            found.extend((f"{where}[{index}]", item) for index, item in enumerate(value))
    return found


class Known:
    """Records of the kinds a test supplies: ``(kind, trip, id) -> Target``.

    Lane A — PR-04: the photos have a model now, and the application answers
    for ``asset`` at start-up. A test still lets a readable id of a photo
    exist (``asset:p01``), so ``Known`` answers for every kind: first from
    what the test supplied, then — for a reference the test supplied nothing
    for — as the application answers for a kind that has a model.
    """

    def __init__(self):
        self.targets: dict[tuple[str, object, str], Target] = {}
        self.texts: dict[tuple[str, str], str] = {}
        # Who answered for a kind before this table did: its resolver, when
        # the production code owns the kind (``topic`` since PR-09).
        self.owners: dict[str, object] = {}

    def add(self, kind, ident, trip, *, revision=1, active=True, text=None, **facts):
        """Let ``kind:ident`` exist for ``trip``. The text of an answer is on
        its record, where a service reads the original."""
        record = SimpleNamespace(ref=f"{kind}:{ident}", trip=trip, text=text, **facts)
        self.targets[(kind, trip.id, ident)] = Target(record, revision, active)
        if text is not None:
            self.texts[(kind, ident)] = text
        return record

    def install(self) -> None:
        """Answer for every kind: what the table holds first, and otherwise
        what answered for the kind before — the resolver of the production
        code where there is one, nothing where there is none.

        The table stands in front of the owner, not beside it: a test lets a
        readable id such as ``topic:food`` exist although topics have a model,
        and a real record (``topic:<uuid>``) still resolves through its owner.
        The ``registry`` fixture puts every resolver back when the test ends.
        """
        for kind in KINDS:
            self.owners[kind] = refs._resolvers.get(kind)
            refs._resolvers[kind] = lambda trip_id, ref_id, kind=kind: self._answer(
                kind, trip_id, ref_id
            )

    def _answer(self, kind, trip_id, ref_id):
        found = self.targets.get((kind, trip_id, ref_id))
        if found is not None:
            return found
        owner = self.owners.get(kind)
        return owner(trip_id, ref_id) if owner is not None else None

    def original_text(self, ref):
        """The original of an answer the test knows; None for any other."""
        return self.texts.get((ref.kind, ref.id))


def context(known: Known, trip) -> None:
    """Let what ``context_fixture.json`` supplies exist for one trip: its two
    photos, its five original answers and the topic of the example."""
    fixture = example("context_fixture")
    assert fixture["label"] == "SYNTHETIC TEST ONLY"
    for photo in fixture["assets"]:
        known.add("asset", photo["id"].partition(":")[2], trip)
    for answer in fixture["answers"]:
        known.add("answer", answer["id"].partition(":")[2], trip, text=answer.get("text"))
    known.add("topic", "food", trip)


def digest_of_copies() -> dict[str, str]:
    """``{handoff path: SHA-256 of the copy}``."""
    return {path: sha256(ROOT / copy) for path, copy in COPIES.items()}


# A ruled revision of a copied runtime prompt. The baseline's own rule for the
# runtime prompts: never edit the v1.3 baseline in place -- a revision is a new
# version in code with its own hash, and the baseline keeps the v1.3 hashes as
# the immutable A/B baseline. Each entry is ``(what and why, SHA-256 of the
# copy as it runs)``; the tests that pin provenance read it. The revision of
# PR-08 is the second of the file: ruling L2 (the live probe of 2026-12-09)
# stated the form of a new local id, ruling N1 (the live gate of 2026-12-10)
# stated the size the answer is asked for. The version that runs --
# ``common.md`` and the revised ``l1.md`` hashed together, the prompt version
# on every row -- is ``289bdc39…``, pinned by ``tests/test_l1_prompt.py``.
PROMPT_REVISIONS: dict[str, tuple[str, str]] = {
    "prompts/runtime/l1.md": (
        "PR-08, rulings L2 and N1 of the live probe and gate of 2026-12-09/10: "
        "the form of a new local id, stated in one sentence with examples; the "
        "size the answer is asked for, stated as numbers -- at most 8 "
        "observations, at most 8 objects, at most 3 requests",
        "cd4c788a359583816ec0c4530e8e3d76387bbb33103036849f6012e69bf61756",
    )
}


__all__ = [
    "BASELINE",
    "COPIES",
    "EXAMPLES",
    "EXAMPLE_NAMES",
    "OUTPUTS",
    "PROMPT_REVISIONS",
    "ROOT",
    "SCHEMAS",
    "Known",
    "baseline",
    "context",
    "digest_of_copies",
    "example",
    "request_items",
    "sha256",
    "substitute",
]
