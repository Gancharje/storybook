"""What the contract of the plan cannot say: checked here, against the
snapshot the model was given.

The contract of L5 says the shape. Whether a reference exists, whether a
protected story is carried, whether the plan decides the layout: that is the
work of this module. Nothing here reads the database and nothing here decides
what a text means: every rule is a fact of references.

* No new fact, no new request. A reference is read only when the snapshot
  supplied it (and the user did not exclude it) or the plan itself declared
  it: a unit, for the scope of another unit or of a text spec. Everything
  else is new and refused; the registry of the records is never asked.
* Protected coverage. Every reference the user protected is carried by a
  unit: a chosen hero is shown by an available visual request whose subject
  it is, a protected story is scoped to a unit or cited by one of its text
  specs, and the unit has a text. The kinds a unit can mark as must-use must
  be marked, and a unit that marks one carries it. A plan that leaves one
  out is refused (N07): the host blocks rather than letting protected
  material vanish.
* Nothing the user excluded is used.
* No layout. The contract refuses every unknown field; the fields of the
  layout are named here again, so that the repair knows why. A position or a
  size written inside a text is refused too.
* One opening, which is the first unit; one closing, which is the last.
* Every text spec names a type and a role that go together (the registry) and
  a capacity band the snapshot offers for it.

What is not checked, because only a reader can: whether a title implies an
emotion, whether the order tells a story, whether a concept invents a
chronology. That is the review of L5 (PR-18) and the human gate.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from travelbook.catalog import registry
from travelbook.contracts.checks import (
    EVIDENCE_KINDS,
    envelope_problems,
    members,
    named,
    unstorable,
)
from travelbook.contracts.problems import Problem, Problems
from travelbook.contracts.reading import Reader
from travelbook.core.refs import KINDS, RESERVED, LocalIds, Ref
from travelbook.editorial.models import PROTECTED_KINDS, TEXT_SCOPE_KINDS, UNIT_SCOPE_KINDS
from travelbook.editorial.snapshot import BANDS, Snapshot, thaw

SCHEMA = "l5_plan"
MESSAGE = "The plan does not satisfy the contract."

# The kinds whose protection is checked, because a unit can carry each.
CARRIED_KINDS = (
    "asset",
    "object",
    "observation",
    "answer",
    "claim",
    "memory",
    "topic",
    "funnel",
    "request",
    "component",
)
# What would carry a protected reference of each kind.
_HOW = {
    "asset": "an available visual request of the unit has to show it",
    "object": "an available visual request of the unit has to show it",
    "memory": "the unit has to be scoped to it, or one of its texts has to cite it or be "
    "about it, and the unit has to have a text",
    "claim": "a unit or one of its texts has to cite it, and the unit has to have a text",
    "observation": "a unit or one of its texts has to cite it, and the unit has to have a text",
    "answer": "a unit or one of its texts has to cite it, and the unit has to have a text",
    "request": "the unit has to list it among its visual requests",
    "component": "the unit has to list it among its visual requests",
    "topic": "a unit has to be scoped to it",
    "funnel": "a unit has to be scoped to it",
}
# The fields of the layout. The contract refuses each as an unknown field;
# they are named here so that the repair is told why.
LAYOUT_FIELDS = frozenset(
    {
        "template_id",
        "template",
        "page",
        "page_number",
        "page_count",
        "pages",
        "font",
        "font_size",
        "size",
        "coordinates",
        "coordinate",
        "coords",
        "bbox",
        "bbox_xyxy",
        "rect",
        "rect_mm",
        "geometry",
        "layout",
        "width",
        "height",
        "x",
        "y",
        "columns",
        "mm",
        "px",
        "margin",
        "position",
        "grid",
        "slot",
        "slots",
    }
)
_PROSE = frozenset({"title", "motif", "concept", "intent", "purpose", "reason"})
# A position or a size written in words: an axis with a number, two to four
# numbers in brackets, the names of a box.
_COORDINATES = re.compile(
    r"\b[xy]\s*[=:]\s*-?\d"
    r"|\[\s*-?\d+(?:\.\d+)?\s*,\s*-?\d+(?:\.\d+)?\s*(?:,\s*-?\d+(?:\.\d+)?\s*){0,2}\]"
    r"|\bbbox\b|\brect_mm\b|\b[xy]_mm\b"
)


class Supplied(LocalIds):
    """The local IDs of one plan's response and, behind them, what the
    snapshot supplies: what one ``Reader`` reads."""

    def __init__(self, supplied: frozenset[Ref]):
        super().__init__()
        self._supplied = supplied

    def canonical(self, ref: Ref) -> Ref | None:
        return super().canonical(ref) or (ref if ref in self._supplied else None)


@dataclass(frozen=True, slots=True)
class TextSpec:
    """One text spec as it was read: its references are canonical."""

    local_id: str
    type: str
    role: str
    subject: Ref
    scope: Ref
    sources: tuple[Ref, ...]
    word_band: str
    purpose: str


@dataclass(frozen=True, slots=True)
class Unit:
    """One unit as it was read, in the order of the plan."""

    local_id: str
    ref: Ref
    kind: str
    scope: Ref | None
    sources: tuple[Ref, ...]
    visuals: tuple[Ref, ...]
    must: tuple[Ref, ...]
    representation: str
    intent: str
    texts: tuple[TextSpec, ...]


@dataclass(frozen=True, slots=True)
class Exclusion:
    ref: Ref
    reason: str


@dataclass(frozen=True, slots=True)
class ReadPlan:
    """The plan as it was read. Complete only when no problem was found."""

    title: str
    motif: str | None
    voice: str
    concept: str
    units: tuple[Unit, ...]
    exclusions: tuple[Exclusion, ...]


@dataclass(frozen=True, slots=True)
class _Use:
    """What one unit carries."""

    scope: Ref | None
    cited: frozenset[Ref]
    # What only the text specs of the unit cite: a story is carried by a
    # text that is about it, not by a name in the unit's own sources.
    text_cited: frozenset[Ref]
    # What the text specs of the unit are about: a story is carried by a
    # text whose subject or scope it is, as well.
    about: frozenset[Ref]
    shows: frozenset[Ref]
    visuals: tuple[Ref, ...]
    has_text: bool


def _carries(ref: Ref, use: _Use) -> bool:
    """Whether a unit carries a protected reference. A hero is carried by an
    available request whose subject it is; a story by a unit scoped to it,
    or by a text spec that cites it or is about it."""
    kind = ref.kind
    if kind in ("asset", "object"):
        return ref in use.shows
    if kind == "memory":
        return (use.scope == ref or ref in use.text_cited or ref in use.about) and use.has_text
    if kind in ("topic", "funnel"):
        return use.scope == ref
    if kind in ("answer", "observation", "claim"):
        return ref in use.cited and use.has_text
    return ref in use.visuals


def _layout_fields(plain: dict) -> list[Problem]:
    """The fields of the layout, wherever they are written. The contract
    refuses each one as an unknown field; they are named here so that the
    repair is told why."""
    return [
        Problem(
            where,
            "layout",
            f"{key}: the plan does not decide the layout; no template, page, font, "
            "size or coordinate is written here",
        )
        for key, _value, where, _container, _draft in members(plain)
        if key in LAYOUT_FIELDS
    ]


def _layout_in_text(plain: dict) -> list[Problem]:
    """A position or a size written inside a text."""
    return [
        Problem(where, "layout", "the text states a position or a size; the plan names none")
        for key, value, where, _container, _draft in members(plain)
        if key in _PROSE and isinstance(value, str) and _COORDINATES.search(value)
    ]


def _control_in_prose(plain: dict) -> list[Problem]:
    """A character the records cannot keep as it was typed: refused here,
    with its path, because the database would refuse the insert after the
    call was paid. The shared rule of the contracts decides what cannot be
    kept: a line break a record keeps is prose, and so is the zero-width
    joiner of a family emoji; a lone surrogate and a bidirectional control
    are not."""
    found = []
    for key, value, where, _container, _draft in members(plain):
        if key not in _PROSE or not isinstance(value, str):
            continue
        if (character := unstorable(value)) is not None:
            found.append(
                Problem(
                    where,
                    "text",
                    f"the text holds {named(character)}, which the records cannot keep "
                    "as it was typed; a plan is written in plain prose",
                )
            )
    return found


def _text_spec(text: Mapping, view: Snapshot, at: str, problems: Problems) -> None:
    """A text spec names a type and a role that go together, and a capacity
    band the snapshot offers for that text."""
    component_type, role, band = text["type"], text["role"], text["word_band"]
    entry = registry.get(component_type)
    if entry is None:
        # A type the registry does not know has no roles to name; it is
        # refused with its path, not with an error of the host.
        problems.add(f"{at}.type", "type", f"{component_type!r} is not a text type of the contract")
    elif not registry.allows(component_type, role):
        problems.add(
            f"{at}.role",
            "role",
            f"{role!r} is not a role of {component_type}; it is one of: "
            + ", ".join(entry.slot_roles),
        )
    offered = view.bands_for(component_type, role)
    if band not in offered:
        named = ", ".join(name for name in BANDS if name in offered)
        problems.add(
            f"{at}.word_band",
            "word_band",
            f"{band!r} is not a capacity band offered here for a {component_type} {role} text; "
            + (f"offered: {named}" if named else "no band is offered for it"),
        )


# What comes back when the contract itself was not satisfied.
_EMPTY = ReadPlan("", None, "", "", (), ())


def _local_ref(local_id: str) -> Ref:
    """``unit:<local id>`` with the id normalised as ``Ref.parse`` does: an
    id spelled as a UUID in another spelling is read as the canonical one, so
    that the plan's references to its own units resolve."""
    try:
        return Ref.parse(f"unit:{local_id}")
    except ValueError:  # the contract refuses it first; kept for a direct call
        return Ref("unit", local_id)


def read_plan(
    response: Mapping,
    snapshot: Snapshot | Mapping,
    *,
    canonical: Mapping[str, Ref] | None = None,
) -> tuple[list[Problem], ReadPlan]:
    """The problems of a plan against the snapshot, and the plan as it was
    read: complete only when there are none.

    ``canonical`` maps the local ID of a unit to the reference the unit
    received when it was made. Without it a unit keeps its local ID, which is
    all a check needs.
    """
    view = snapshot if isinstance(snapshot, Snapshot) else Snapshot(snapshot)
    plain = thaw(response)
    problems = Problems()
    layout = _layout_fields(plain)
    if layout:
        # A field of the layout is reported for what it is, not once more as
        # a field the contract does not know.
        named = {problem.path for problem in layout}
        problems.extend(layout)
        problems.extend(
            problem
            for problem in envelope_problems(SCHEMA, plain)
            if not (problem.code == "unknown_field" and problem.path in named)
        )
        return problems.items, _EMPTY  # the shape first
    problems.extend(envelope_problems(SCHEMA, plain))
    if problems:
        return problems.items, _EMPTY  # the shape first
    problems.extend(_layout_in_text(plain))
    problems.extend(_control_in_prose(plain))

    local = Supplied(view.usable)
    reader = Reader(None, 0, local, False, problems)

    def reference(
        value: object, kinds: tuple[str, ...], at: str, *, left_out: bool = False
    ) -> Ref | None:
        """A reference the input supplied or the plan declared, read by the
        ``Reader``. Anything else is new and refused here: the plan may name
        only what it was given. A reference the user excluded is refused
        wherever the plan uses it; where the plan only says it left the
        candidate out (``left_out``), it is given back as it is. A record
        whose owner refused it is named in the manifest the model was given
        (``omitted``), and so may be named where the plan says it left the
        candidate out -- and nowhere else."""
        try:
            ref = Ref.parse(value)
        except ValueError:
            ref = None
        if ref is not None and ref not in RESERVED and local.canonical(ref) is None:
            if ref in view.excluded:
                if left_out:
                    return ref
                problems.add(at, "excluded", f"{ref} was excluded by the user and is not used")
            elif left_out and ref in view.omitted:
                return ref
            else:
                problems.add(
                    at,
                    "new_ref",
                    f"{ref} is neither supplied by the input nor declared by the plan",
                )
            return None
        return reader.ref(value, kinds, at)

    def listed(values: Iterable, kinds: tuple[str, ...], at: str) -> tuple[Ref, ...]:
        found = []
        for index, value in enumerate(values):
            ref = reference(value, kinds, f"{at}[{index}]")
            if ref is not None:
                found.append(ref)
        return tuple(found)

    # Every unit is declared before anything is read, so that a unit scoped
    # to a later one is told apart from one that does not exist.
    declared: dict[Ref, int] = {}
    # The local ids the plan has declared, in their canonical spelling: two
    # spellings of one id are one declaration twice.
    seen_ids: dict[Ref, int] = {}
    refs: list[Ref] = []
    for index, unit in enumerate(plain["units"]):
        own = _local_ref(unit["local_id"])
        if own in view.usable:
            problems.add(
                f"$.units[{index}].local_id",
                "local_id",
                f"local ID {unit['local_id']!r} is the ID of a record the input supplies",
            )
        refs.append((canonical or {}).get(unit["local_id"], own))
        if own in seen_ids:
            # One id in two spellings is one unit declared twice: a problem
            # at the second declaration, refused with the plan -- never an
            # error of the host after the call was paid.
            problems.add(
                f"$.units[{index}].local_id",
                "duplicate_local_id",
                f"local ID {unit['local_id']!r} is declared twice: unit "
                f"{seen_ids[own]} declares it as well",
            )
            continue
        seen_ids[own] = index
        local.declare("unit", own.id, refs[-1])
        declared[refs[-1]] = index

    def of_the_plan(ref: Ref | None, index: int, at: str, *, own: bool) -> Ref | None:
        """A unit of the plan: one declared before this one, or this one."""
        if ref is None or ref.kind != "unit":
            return ref
        where = declared.get(ref)
        if where is None or where > index or (where == index and not own):
            problems.add(at, "ref", f"{ref} is not a unit declared before this one")
            return None
        return ref

    units: list[Unit] = []
    uses: list[_Use] = []
    marks: list[dict[Ref, int]] = []
    for index, unit in enumerate(plain["units"]):
        at = f"$.units[{index}]"
        scope = of_the_plan(
            reference(unit["scope_ref"], UNIT_SCOPE_KINDS, f"{at}.scope_ref"),
            index,
            f"{at}.scope_ref",
            own=False,
        )
        sources = listed(unit["source_refs"], EVIDENCE_KINDS, f"{at}.source_refs")
        visuals = []
        for position, value in enumerate(unit["visual_request_refs"]):
            place = f"{at}.visual_request_refs[{position}]"
            ref = reference(value, ("request",), place)
            if ref is None:
                continue
            if ref not in view.requests:
                problems.add(place, "request", f"{ref} is not an available component request")
            visuals.append(ref)
        must: dict[Ref, int] = {}
        for position, value in enumerate(unit["protected_refs"]):
            place = f"{at}.protected_refs[{position}]"
            ref = reference(value, PROTECTED_KINDS, place)
            if ref is None:
                continue
            if ref not in view.protected:
                problems.add(
                    place,
                    "protected",
                    f"{ref} is not protected by the user; must-use names the chosen "
                    "heroes and the protected stories",
                )
            must.setdefault(ref, position)
        texts = []
        cited = set(sources)
        text_cited: set[Ref] = set()
        about: set[Ref] = set()
        for position, text in enumerate(unit["texts"]):
            place = f"{at}.texts[{position}]"
            subject = of_the_plan(
                reference(text["subject_ref"], KINDS, f"{place}.subject_ref"),
                index,
                f"{place}.subject_ref",
                own=True,
            )
            text_scope = of_the_plan(
                reference(text["scope_ref"], TEXT_SCOPE_KINDS, f"{place}.scope_ref"),
                index,
                f"{place}.scope_ref",
                own=True,
            )
            text_sources = listed(text["source_refs"], EVIDENCE_KINDS, f"{place}.source_refs")
            cited.update(text_sources)
            text_cited.update(text_sources)
            _text_spec(text, view, place, problems)
            if subject is not None and text_scope is not None:
                texts.append(
                    TextSpec(
                        local_id=text["local_id"],
                        type=text["type"],
                        role=text["role"],
                        subject=subject,
                        scope=text_scope,
                        sources=text_sources,
                        word_band=text["word_band"],
                        purpose=text["purpose"],
                    )
                )
                about.update((subject, text_scope))
        units.append(
            Unit(
                local_id=unit["local_id"],
                ref=refs[index],
                kind=unit["kind"],
                scope=scope,
                sources=sources,
                visuals=tuple(visuals),
                must=tuple(must),
                representation=unit["representation_preference"],
                intent=unit["intent"],
                texts=tuple(texts),
            )
        )
        marks.append(must)
        uses.append(
            _Use(
                scope=scope,
                cited=frozenset(cited),
                text_cited=frozenset(text_cited),
                about=frozenset(about),
                shows=frozenset().union(*(view.shows[ref] for ref in visuals if ref in view.shows)),
                visuals=tuple(visuals),
                has_text=bool(texts),
            )
        )

    # Every protected reference is carried: N07.
    for ref in view.protected:
        if ref.kind not in CARRIED_KINDS:
            continue
        marking = [index for index, must in enumerate(marks) if ref in must]
        for index in marking:
            if not _carries(ref, uses[index]):
                problems.add(
                    f"$.units[{index}].protected_refs[{marks[index][ref]}]",
                    "protected",
                    f"{ref} is marked must-use here, but this unit does not carry it: "
                    f"{_HOW[ref.kind]}",
                )
        if not marking:
            if ref.kind in PROTECTED_KINDS:
                problems.add(
                    "$.units",
                    "missing_protected",
                    f"{ref} is protected by the user and no unit carries it: no unit names "
                    "it as must-use. A plan does not drop a chosen hero or a protected story",
                )
            elif not any(_carries(ref, use) for use in uses):
                problems.add(
                    "$.units",
                    "missing_protected",
                    f"{ref} is protected by the user and no unit carries it: {_HOW[ref.kind]}",
                )

    # One opening, the first unit; one closing, the last.
    for index, unit in enumerate(plain["units"]):
        at = f"$.units[{index}].kind"
        if unit["kind"] == "opening" and index != 0:
            problems.add(
                at, "opening", "an opening is the first unit, and the plan has one at most"
            )
        if unit["kind"] == "closing" and index != len(units) - 1:
            problems.add(at, "closing", "a closing is the last unit, and the plan has one at most")

    exclusions = []
    seen: set[Ref] = set()
    for index, exclusion in enumerate(plain["exclusions"]):
        at = f"$.exclusions[{index}].ref"
        ref = reference(exclusion["ref"], KINDS, at, left_out=True)
        if ref is None:
            continue
        if ref in declared:
            problems.add(at, "ref", f"{ref} is a unit of the plan, not a candidate of the input")
        elif ref in view.protected:
            problems.add(
                at,
                "protected",
                f"{ref} is protected by the user: a unit carries it, and the plan "
                "excludes it never",
            )
        elif ref in seen:
            problems.add(at, "duplicate", f"{ref} is excluded more than once")
        seen.add(ref)
        exclusions.append(Exclusion(ref, exclusion["reason"]))

    plan = ReadPlan(
        title=plain["title"],
        motif=plain["motif"],
        voice=plain["voice"],
        concept=plain["concept"],
        units=tuple(units),
        exclusions=tuple(exclusions),
    )
    return problems.items, plan


def plan_problems(response: Mapping, snapshot: Snapshot | Mapping) -> list[Problem]:
    """What is wrong with a plan for this snapshot, in the order of the plan."""
    return read_plan(response, snapshot)[0]


def plan_validator(snapshot: Snapshot | Mapping):
    """The same, as the ``validate`` the gateway calls (``Validator``)."""
    view = snapshot if isinstance(snapshot, Snapshot) else Snapshot(snapshot)
    return lambda response: plan_problems(response, view)


__all__ = [
    "CARRIED_KINDS",
    "LAYOUT_FIELDS",
    "MESSAGE",
    "SCHEMA",
    "Exclusion",
    "ReadPlan",
    "Supplied",
    "TextSpec",
    "Unit",
    "plan_problems",
    "plan_validator",
    "read_plan",
]
