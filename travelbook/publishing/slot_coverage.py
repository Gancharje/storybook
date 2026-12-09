"""The slot coverage of the fixed template library, per component type.

One row per type of the catalogue: the pages and slots that take it (for
the template-owned decorations, the placements the pages author), the
gates -- the declared variants that omit the type, so the plan may go
without it when its provider cannot make it -- and a note where the truth
needs words. The statuses, under the definitions of
``tests/tools/slot_coverage.py``:

* ``supported`` -- the provider this build has reaches the slot: every
  text the L5 layers store, every vector graphic of PR-21, and the
  template-owned decorations the pages author;
* ``conditional`` -- a slot exists, but filling it waits for a provider:
  the photo, cutout, montage and generated types (PR-20 and PR-22);
* ``unsupported`` -- no slot takes the type and no placement authors it.

The report is derived from the library and the catalogue at run time,
never typed by hand. It plans nothing: the matcher of PR-26 weighs what a
role set cannot. This module is the production half; the tool under
``tests/tools`` prints these lines, and the committed evidence file is
compared with them by test.
"""

from __future__ import annotations

from typing import TypedDict

from travelbook.catalog import registry
from travelbook.catalog import rules as catalog_rules
from travelbook.publishing import library

SUPPORTED = "supported"
CONDITIONAL = "conditional"
UNSUPPORTED = "unsupported"
# The productions the deterministic providers of this build make; the rest
# (photo, cutout, montage, generated) waits for PR-20 and PR-22.
_DETERMINISTIC = ("text", "vector")
_OWNED = "template"
# The art-gated productions: a cell that also takes a photo type is filled
# from the photo when the art provider cannot make the generated type (the
# contract's own fallback).
_ART_GATED = ("cutout", "generated")


class Row(TypedDict):
    """One line of the report, structured."""

    type: str
    production: str
    status: str
    slots: str
    gates: str
    note: str


def _slots_taking(component_type: str) -> list[str]:
    found = []
    for template in library.templates().values():
        for page in template.pages:
            for slot in page.slots:
                if slot.takes_type(component_type):
                    found.append(f"{template.id}.{slot.id}")
    return found


def _decorations_of(component_type: str) -> list[str]:
    found = []
    for template in library.templates().values():
        for page in template.pages:
            for decoration in page.decorations:
                if decoration.decor_type == component_type:
                    found.append(f"{template.id}.{decoration.id}")
    return found


def _gates(component_type: str) -> list[str]:
    """The gates: for each template that ASKS for the type somewhere, the
    declared variants that omit it. A template that never asks for the type
    has no gate to name."""
    gates = []
    for template in library.templates().values():
        if not template.variants:
            continue
        if not any(
            slot.takes_type(component_type) for page in template.pages for slot in page.slots
        ):
            continue
        free = [
            variant.id
            for variant in template.variants
            if not any(
                slot.takes_type(component_type)
                for page in template.pages
                for slot in template.variant_slots(variant.id, page=page.index)
            )
        ]
        if free:
            gates.append(f"{template.id} omits in {','.join(free)}")
    return gates


def _unconditional_holders(component_type: str) -> list[str]:
    """The templates that ask for the type in EVERY choice of theirs: no
    variant gate of theirs omits it (a template without declared variants
    holds every slot of its pages), so the type prints wherever that
    template prints (J8 6)."""
    found = []
    for template in library.templates().values():
        if not any(
            slot.takes_type(component_type) for page in template.pages for slot in page.slots
        ):
            continue
        if not template.variants or all(
            any(
                slot.takes_type(component_type)
                for page in template.pages
                for slot in template.variant_slots(variant.id, page=page.index)
            )
            for variant in template.variants
        ):
            found.append(template.id)
    return found


def _labelled_note(component_type: str, slots: list[str]) -> str:
    """What is true of the slots that carry the template's own words: the
    renderer of PR-28 draws them, and no component is asked."""
    labelled = []
    for name in slots:
        template_id, slot_id = name.split(".", 1)
        slot = library.template(template_id).find_slot(slot_id)
        if slot is not None and slot.label is not None:
            labelled.append(name)
    if not labelled:
        return ""
    return (
        f"{', '.join(labelled)} carry the template's own words; "
        "the renderer draws them and no component is asked"
    )


def _fallback_note(component_type: str, slots: list[str], gates: list[str]) -> str:
    """What is true of a conditional type whose gate does not exist: for the
    art-gated productions, the cells it would fill also take the types the
    contract names as its fallbacks; for the others, every choice that asks
    for the type asks for it in all of its variants. A gate somewhere is
    not the whole truth (J8 6): a template that asks for the type in every
    choice of theirs has no gate, and the type prints wherever that
    template prints -- said here, one shape everywhere."""
    if gates:
        ungated = sorted(_unconditional_holders(component_type))
        if ungated:
            if len(ungated) == 1:
                # the singular form (the fifth round's N10): one template
                # holding the type unconditionally is no "they"
                return f"no gate on {ungated[0]}: it takes the type in every choice"
            return f"no gate on {', '.join(ungated)}: they take the type in every choice"
        return ""
    rule = catalog_rules.rules()[component_type]
    if rule.production not in _ART_GATED:
        return "no variant gate: every choice that asks for the type asks for it"
    mixed = False
    for name in slots:
        template_id, slot_id = name.split(".", 1)
        slot = library.template(template_id).find_slot(slot_id)
        if slot is not None and len(slot.pairs) > 1:
            mixed = True
    if mixed:
        return "no variant gate: the cells also take the types the contract names as fallbacks"
    names = ", ".join(rule.fallbacks) if rule.fallbacks else "none"
    return f"no variant gate: the contract's fallbacks are {names}"


def row(component_type: str) -> Row:
    """The coverage of one type, derived from the library and the
    catalogue."""
    rule = catalog_rules.rules()[component_type]
    slots = _slots_taking(component_type)
    if rule.production == _OWNED:
        placements = _decorations_of(component_type)
        status = SUPPORTED if placements else UNSUPPORTED
        note = "" if placements else "no decoration placement authors this type yet"
        owned_note = "template-owned: the matcher of PR-26 fills it, never the person's content"
        return Row(
            type=component_type,
            production=rule.production,
            status=status,
            slots=" ".join(placements) if placements else "-",
            # a decoration has no variant gate by nature; the column says so
            # instead of the bare "-" a gate-less content type carries
            gates="none by nature" if placements else "-",
            note=note or owned_note,
        )
    gates = _gates(component_type)
    note = ""
    if not slots:
        return Row(
            type=component_type,
            production=rule.production,
            status=UNSUPPORTED,
            slots="-",
            gates="-",
            note="no slot of the library takes the type",
        )
    if rule.production in _DETERMINISTIC:
        status = SUPPORTED
    else:
        status = CONDITIONAL
        note = _fallback_note(component_type, slots, gates)
    if not note:
        note = _labelled_note(component_type, slots)
    return Row(
        type=component_type,
        production=rule.production,
        status=status,
        slots=" ".join(slots),
        gates="; ".join(gates) if gates else "-",
        note=note or "-",
    )


def evaluations() -> tuple[Row, ...]:
    """The coverage of every type of the registry, sorted by type: the rows
    the reachability report of ``artwork`` is handed."""
    return tuple(row(component_type) for component_type in sorted(registry.entries()))


def line(item: Row) -> str:
    """The line one row prints as: the shape of the committed report."""
    return (
        f"{item['type']} | {item['production']} | {item['status']} | "
        f"{item['slots']} | {item['gates']} | {item['note']}"
    )


def lines() -> tuple[str, ...]:
    """The report as the committed evidence file holds it, one line per
    type."""
    return tuple(line(item) for item in evaluations())


__all__ = [
    "CONDITIONAL",
    "SUPPORTED",
    "UNSUPPORTED",
    "Row",
    "evaluations",
    "line",
    "lines",
    "row",
]
