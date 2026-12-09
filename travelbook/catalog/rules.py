"""The production half of the registry: how each of the 39 types is made.

``registry`` holds what the handoff's ``components.json`` says, byte for
byte. That file is never edited, and its words are shown, never parsed. What
it leaves to code is written out here, one row per type, as a deliberate
transcription of the "Production capabilities by ID" table of spec/04 and of
the catalog's own columns:

* ``production`` -- the baseline way of making the type. Whether a way exists
  here and now is a question for ``artwork.capabilities``, never for the
  registry: the registry says what a type is, not what this build can do;
* ``origins`` -- where a component of the type may come from. A photo is
  never generated and a generated scene is never a photo: the real and the
  generated are kept apart by this column;
* ``formats`` -- the file formats the catalog names for the type;
* ``fallbacks`` -- the types that may take the type's place. The catalog's
  own column (``components.json``, hash-checked) is the authority, with two
  rows where spec/04 is stricter and wins: V02 falls back to V01 or V10 --
  the same subject, or a detail -- and never to the generated V03, for a
  real photo is never replaced by art on its own; V12 has no fallback type
  at all (the artifact is omitted), for a document is never replaced by a
  photo. One source per row; the test names the source of every row.

Nothing here says whether a book may go without the type. "Required" is a
property of the chosen variant's slots (spec/04), not of the type: a type
is asked for when the evidence for it exists, and a slot is required where
the template variant says so. The flags arrive with the template library
(PR-23) and the layout planning (PR-25); a rule that carries a necessity
of its own does not start (ADR-0048).

The ids and the roles are not repeated here: they stay in ``registry``. A
row for a type the registry does not have, or none for one it has, is
refused when the application starts. Nothing here chooses a fallback and
nothing reads a text: which candidate is used is the planner's decision (L5
and the fixed templates), made inside these permissions.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from types import MappingProxyType
from typing import Protocol

from travelbook.catalog import registry
from travelbook.catalog.models import Origin

# The ways of making a component. Each is a capability a build may lack.
PRODUCTIONS = ("photo", "cutout", "montage", "generated", "vector", "template", "text")
# The file formats the catalog names. ``svg`` is not a format of the private
# storage yet (``core.storage``): the producers of vector types settle that.
FORMATS = ("jpg", "jpeg", "png", "svg", "pdf")
# The version of this table: it changes when a row changes what a type is.
VERSION = "1"


class Capabilities(Protocol):
    """What a build can make, as the catalog asks it of a caller: whether a
    way of making a type has a producer there and now. The profile of a
    build is its owner's notion -- nothing of it is imported here; whoever
    registers a file hands the catalog one of these."""

    def can(self, production: str) -> bool:
        """Whether ``production`` (a ``Rule.production``) has a producer."""
        ...


@dataclass(frozen=True, slots=True)
class Rule:
    """One type of the registry, as far as its production is concerned."""

    component_type: str
    production: str
    origins: tuple[str, ...]
    formats: tuple[str, ...]
    fallbacks: tuple[str, ...] = ()

    def allows_origin(self, origin: object) -> bool:
        """Whether a component of this type may come from ``origin``."""
        return origin in self.origins

    def takes(self, suffix: object) -> bool:
        """Whether a file of this suffix is a file of the type."""
        return suffix in self.formats


def _text(component_type: str, *fallbacks: str) -> Rule:
    return Rule(component_type, "text", (Origin.TEXT,), (), fallbacks)


def _decoration(component_type: str, *formats: str) -> Rule:
    formats = formats or ("svg",)
    return Rule(component_type, "template", (Origin.DECORATIVE,), formats, ())


_ROWS = (
    Rule("V01", "photo", (Origin.DOCUMENT, Origin.PHOTO_CROP), ("jpg", "jpeg", "png")),
    Rule("V02", "cutout", (Origin.PHOTO_CROP,), ("png",), ("V01", "V10")),
    Rule("V03", "generated", (Origin.GENERATED,), ("png", "svg"), ("V02", "V01")),
    Rule("V04", "generated", (Origin.GENERATED,), ("png", "svg"), ("V01",)),
    Rule("V05", "generated", (Origin.GENERATED,), ("png",)),
    Rule(
        "V06",
        "montage",
        (Origin.DOCUMENT, Origin.PHOTO_CROP, Origin.GENERATED),
        ("png", "svg"),
    ),
    Rule(
        "V07",
        "photo",
        (Origin.DOCUMENT, Origin.PHOTO_CROP, Origin.GENERATED),
        ("jpg", "jpeg", "png"),
        ("V01",),
    ),
    Rule("V08", "generated", (Origin.GENERATED,), ("png", "svg"), ("V01", "T07")),
    Rule("V09", "generated", (Origin.GENERATED,), ("png", "svg"), ("V08", "T07")),
    Rule("V10", "photo", (Origin.PHOTO_CROP,), ("jpg", "jpeg", "png"), ("V01",)),
    Rule("V11", "vector", (Origin.DIAGRAM,), ("svg", "pdf")),
    Rule(
        "V12",
        "photo",
        (Origin.DOCUMENT, Origin.PHOTO_CROP),
        ("png", "jpg", "jpeg"),
    ),
    Rule("I01", "vector", (Origin.DIAGRAM,), ("svg",), ("T05",)),
    Rule("I02", "vector", (Origin.DIAGRAM,), ("svg",), ("T05",)),
    Rule("I03", "vector", (Origin.DIAGRAM,), ("svg",), ("T05",)),
    Rule("I04", "vector", (Origin.DIAGRAM,), ("svg",), ("T05", "T09")),
    Rule("I05", "vector", (Origin.DIAGRAM,), ("svg",), ("T04",)),
    Rule("I06", "vector", (Origin.DIAGRAM,), ("svg",)),
    Rule("I07", "vector", (Origin.DIAGRAM,), ("svg",), ("T05",)),
    Rule("I08", "vector", (Origin.DIAGRAM,), ("svg",), ("T07",)),
    Rule("I09", "vector", (Origin.DIAGRAM,), ("svg", "pdf"), ("T05",)),
    _text("T01"),
    _text("T02"),
    _text("T03"),
    _text("T04", "T03"),
    _text("T05"),
    _text("T06", "T05"),
    _text("T07"),
    _text("T08", "T07"),
    _text("T09"),
    _text("T10", "T01"),
    _decoration("D01"),
    _decoration("D02"),
    _decoration("D03"),
    _decoration("D04"),
    _decoration("D05"),
    _decoration("D06"),
    _decoration("D07", "svg", "png"),
    _decoration("D08"),
)


@cache
def _load() -> dict[str, Rule]:
    known = registry.entries()
    rows: dict[str, Rule] = {}
    for rule in _ROWS:
        # No type is required or optional of its own: whether a book may go
        # without it is the chosen variant's business (ADR-0048).
        if hasattr(rule, "optional") or hasattr(rule, "necessity"):
            raise ValueError(
                f"{rule.component_type}: no type is required or optional of its own; "
                "the slots of the chosen variant say so (PR-23, PR-25)"
            )
        if rule.component_type in rows:
            raise ValueError(f"the production rules name {rule.component_type} twice")
        rows[rule.component_type] = rule
    if set(rows) != set(known):
        missing = sorted(set(known) - set(rows))
        extra = sorted(set(rows) - set(known))
        raise ValueError(
            "the production rules and the registry do not name the same types: "
            f"missing {missing}, unknown {extra}"
        )
    for component_type, rule in rows.items():
        where = f"production rule {component_type}"
        if rule.production not in PRODUCTIONS:
            raise ValueError(f"{where}: {rule.production!r} is no way of making a component")
        if (
            not rule.origins
            or len(set(rule.origins)) != len(rule.origins)
            or not set(rule.origins) <= set(Origin.values)
        ):
            raise ValueError(f"{where}: the origins are none, twice, or no origin of a component")
        if len(set(rule.formats)) != len(rule.formats) or not set(rule.formats) <= set(FORMATS):
            raise ValueError(f"{where}: a format is twice or is not one the catalog knows")
        text = rule.production == "text"
        if text != (rule.origins == (Origin.TEXT,)) or text != (not rule.formats):
            raise ValueError(f"{where}: text is made as text and takes no file, and only text is")
        if len(set(rule.fallbacks)) != len(rule.fallbacks):
            raise ValueError(f"{where}: a fallback is named twice")
        for other in rule.fallbacks:
            if other not in known:
                raise ValueError(f"{where}: the fallback {other} is not a type of the registry")
            if other == component_type:
                raise ValueError(f"{where}: a type does not take its own place")
            if other.startswith("D"):
                raise ValueError(f"{where}: a decoration takes the place of nothing")
            if text and not other.startswith("T"):
                raise ValueError(f"{where}: a text is replaced by text")
    return rows


def load() -> dict[str, Rule]:
    """The rules, checked; ``ValueError`` names what is wrong. Called when the
    application starts: a release whose rules do not fit the registry does
    not start."""
    return dict(_load())


def rules() -> MappingProxyType:
    """The production rules, read-only; by the id of the type."""
    return MappingProxyType(_load())


def rule(component_type: object) -> Rule | None:
    """The rule of a type, or None when the registry has none."""
    return _load().get(component_type) if isinstance(component_type, str) else None


def allows_origin(component_type: object, origin: object) -> bool:
    """Whether a component of ``component_type`` may come from ``origin``."""
    found = rule(component_type)
    return found is not None and found.allows_origin(origin)


__all__ = [
    "FORMATS",
    "PRODUCTIONS",
    "VERSION",
    "Capabilities",
    "Rule",
    "allows_origin",
    "load",
    "rule",
    "rules",
]
