"""What no schema can say about an output: checked here, for every layer.

``envelope_problems`` is the first check of an output, before anything reaches
the database: the contract of the layer, and then what the contract cannot
say -- that a local ID is used once, that every reference is written
correctly and none is listed twice, that a bounding box has its corners in
order, that ``claim:optionN`` stays inside a request draft, and the few rules
of a layer that need no other data.

Whether a reference exists, is active and belongs to the trip is checked
against the database, by the services that own the records (``catalog``,
``knowledge``). The anchors of a schema pattern accept a final newline; a
reference is read with ``core.refs.Ref.parse`` here, which does not.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from travelbook.contracts.geometry import bbox_problems
from travelbook.contracts.loader import schema_problems
from travelbook.contracts.problems import Problem, Problems
from travelbook.core.refs import TRIP_CONTEXT, Ref, valid_id

# The members of an output that hold a typed reference, or a list of them.
# Names that end in ``_ref`` or ``_refs`` are references everywhere in the
# contracts; the others are named one by one. Not every ``id`` is one: the id
# of an option or of a question variant, the id of a node of a map, a template
# id and a ``local_id`` are not references. A test compares this set with the
# patterns of the contracts.
REF_KEYS = frozenset(
    {
        "action_claim_refs",
        "active_order",
        "asset_id",
        "asset_ids",
        "backlog_order",
        "claim_ref",
        "claim_refs",
        "context_asset_ids",
        "event_asset_ids",
        "existing_ref",
        "left_ref",
        "memory_ref",
        "object_ids",
        "object_ref",
        "original_answer_refs",
        "parent_memory_ref",
        "photo_ids",
        "protected_refs",
        "reference_asset_ids",
        "ref",
        "replace_unstarted_funnel_ref",
        "right_ref",
        "scope_ref",
        "source_refs",
        "subject_ref",
        "target_ref",
        "topic_ref",
        "topic_refs",
        "unit_ref",
        "visual_links",
        "visual_request_refs",
    }
)

# Where an output declares a local ID, and of which kind that item is. The
# text specs of an L5 plan are built into text requests by the host (spec/03),
# so they are requests.
LOCAL_KINDS = {
    "claims": "claim",
    "funnels": "funnel",
    "memories": "memory",
    "objects": "object",
    "observations": "observation",
    "request_drafts": "request",
    "requests": "request",
    "texts": "request",
    "topics": "topic",
    "units": "unit",
}

# The kinds allowed where a reference is cited as evidence, and where it
# names a scope.
EVIDENCE_KINDS = ("asset", "observation", "answer", "claim", "memory")
SCOPE_KINDS = ("topic", "memory", "asset", "funnel")

Expected = Callable[[Ref], str | None]


@dataclass(frozen=True, slots=True)
class LocalId:
    """One local ID of an output: what kind of item declares it, and where."""

    kind: str
    token: str
    path: str


def members(node: object, path: str = "$", container: str = "", draft: bool = False) -> Iterator:
    """Every member of every object, at any depth.

    Yields ``(key, value, where, container, draft)``. ``where`` is the place
    of the member. ``container`` names the list the member's item is part of
    -- the nearest one, so that a request draft is ``request_drafts``, not
    ``options``. ``draft`` tells whether the member is inside a request draft
    of an option.
    """
    if isinstance(node, dict):
        for key, value in node.items():
            yield key, value, f"{path}.{key}", container, draft
            if isinstance(value, list):
                yield from members(value, f"{path}.{key}", key, draft or key == "request_drafts")
            else:
                yield from members(value, f"{path}.{key}", container, draft)
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from members(value, f"{path}[{index}]", container, draft)


def _rows(value: object) -> enumerate:
    return enumerate(value) if isinstance(value, list) else enumerate(())


def _strings(value: object) -> set[str]:
    """The texts of a list. Something else in the place of a text or of the
    list is left to the contract, which reports it."""
    return {item for item in value if isinstance(item, str)} if isinstance(value, list) else set()


def local_ids(response: dict) -> list[LocalId]:
    """Every well-formed local ID of the output, in the order of the output."""
    found = []
    for key, value, where, container, _draft in members(response):
        if key == "local_id" and isinstance(value, str) and valid_id(value):
            kind = LOCAL_KINDS.get(container)
            if kind is not None:
                found.append(LocalId(kind, value, where))
    return found


def local_id_problems(response: dict) -> list[Problem]:
    """A local ID is a token of the id syntax, used once in the output, and
    only where an item is declared."""
    problems = Problems()
    seen: dict[str, str] = {}
    for key, value, where, container, _draft in members(response):
        if key != "local_id" or not isinstance(value, str):
            continue
        if container not in LOCAL_KINDS:
            problems.add(where, "local_id", "a local ID is not allowed here")
        elif not valid_id(value):
            problems.add(where, "local_id", "a local ID is 1 to 100 letters, digits, '_' or '-'")
        elif value in seen:
            problems.add(
                where,
                "duplicate_local_id",
                f"local ID {value!r} is used twice (first at {seen[value]})",
            )
        else:
            seen[value] = where
    return problems.items


def reference_problems(response: dict) -> list[Problem]:
    """Every reference is written correctly, is listed once, and a placeholder
    of L3 is written only inside a request draft."""
    problems = Problems()
    for key, value, where, _container, draft in members(response):
        if key not in REF_KEYS or value is None:
            continue
        listed = value if isinstance(value, list) else [value]
        seen: set[Ref] = set()
        for index, item in enumerate(listed):
            at = f"{where}[{index}]" if isinstance(value, list) else where
            if item is None:
                continue
            try:
                ref = Ref.parse(item)
            except ValueError as error:
                problems.add(at, "ref", str(error))
                continue
            if ref in seen:
                problems.add(at, "duplicate", f"{ref} is listed more than once")
            seen.add(ref)
            if ref.placeholder_index is not None and not draft:
                problems.add(
                    at, "placeholder", f"{ref} is written only in a request draft of an option (L3)"
                )
    return problems.items


_SCOPE_OF_KIND = {"memory": "memory", "topic": "topic", "trip": "funnel"}


def layer_problems(name: str, response: dict) -> list[Problem]:
    """The rules of one layer that need nothing but the output."""
    problems = Problems()
    if name == "l1":
        for index, item in _rows(response.get("objects")):
            if isinstance(item, dict):
                problems.extend(
                    bbox_problems(item.get("bbox_xyxy"), f"$.objects[{index}].bbox_xyxy")
                )
    elif name == "l3":
        for index, funnel in _rows(response.get("funnels")):
            where = f"$.funnels[{index}].scope_ref"
            try:
                ref = Ref.parse(funnel.get("scope_ref"))
            except (AttributeError, ValueError):
                continue  # the contract says it; here it only has to be readable
            # The contract says what kind the scope has; here it only has to
            # be readable, and something that is not text names no kind.
            kind = funnel.get("scope_kind")
            expected = _SCOPE_OF_KIND.get(kind) if isinstance(kind, str) else None
            if (
                expected is None
                or ref.kind != expected
                or (expected == "funnel" and ref != TRIP_CONTEXT)
            ):
                problems.add(
                    where,
                    "scope",
                    f"scope_kind {funnel.get('scope_kind')} needs the scope "
                    + ("funnel:trip_context" if expected == "funnel" else f"of kind {expected}"),
                )
    elif name == "l4":
        for index, claim in _rows(response.get("claims")):
            if not isinstance(claim, dict) or claim.get("certainty") != "stated":
                continue
            sources = claim.get("source_refs")
            if not isinstance(sources, list) or not any(
                isinstance(source, str) and source.startswith("answer:") for source in sources
            ):
                problems.add(
                    f"$.claims[{index}].source_refs",
                    "source",
                    "a claim marked stated must cite the answer it comes from (answer:…)",
                )
        for index, memory in _rows(response.get("memories")):
            if not isinstance(memory, dict):
                continue
            event = _strings(memory.get("event_asset_ids"))
            context = _strings(memory.get("context_asset_ids"))
            if event & context:
                problems.add(
                    f"$.memories[{index}].event_asset_ids",
                    "overlap",
                    "a photo is both an event photo and a context photo: "
                    + ", ".join(sorted(event & context)[:5]),
                )
    return problems.items


def envelope_problems(name: str, response: dict) -> list[Problem]:
    """Everything wrong with one output that its contract and the output alone
    can show, in the order of the output."""
    problems = Problems()
    problems.extend(schema_problems(name, response))
    problems.extend(local_id_problems(response))
    problems.extend(reference_problems(response))
    problems.extend(layer_problems(name, response))
    return problems.items


def cited_texts(source_refs: object, original_text: Expected) -> list[str]:
    """The originals of the answers that ``source_refs`` cites, as far as
    ``original_text`` can read them (None for an answer it does not know)."""
    texts = []
    for source in source_refs if isinstance(source_refs, list) else []:
        try:
            ref = Ref.parse(source)
        except ValueError:
            continue
        if ref.kind == "answer" and original_text is not None:
            text = original_text(ref)
            if isinstance(text, str) and text:
                texts.append(text)
    return texts



# The bidi controls of Cf: the characters that silently reorder what is
# shown. Every other format character of Cf is text like any other.
_BIDI_CONTROLS = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


def unstorable(text: object) -> str | None:
    """The code point of ``text`` that cannot be stored, named as ``U+202E``,
    or None. It is a lone surrogate (the category Cs); a control character
    (Cc) other than tabulator, line break and carriage return; or one of the
    nine bidi controls of Cf. Every other format character of Cf -- the zero
    width joiner and non-joiner, the zero width space, the soft hyphen,
    U+200E and U+200F -- is storable and is kept as typed: a family emoji is
    joined by U+200D. The one rule of the project: the knowledge services
    apply it to what they store, the validators of a layer say it before a
    call is paid for, and the catalog applies it to the text of a component."""
    if not isinstance(text, str):
        return None
    for char in text:
        category = unicodedata.category(char)
        if category == "Cs" or (category == "Cc" and char not in "\n\t\r") or char in _BIDI_CONTROLS:
            return f"U+{ord(char):04X}"
    return None


__all__ = [
    "EVIDENCE_KINDS",
    "LOCAL_KINDS",
    "REF_KEYS",
    "SCOPE_KINDS",
    "Expected",
    "LocalId",
    "cited_texts",
    "envelope_problems",
    "layer_problems",
    "local_id_problems",
    "local_ids",
    "members",
    "reference_problems",
    "unstorable",
]
