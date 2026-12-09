"""The fixed template library: the measured pages, and what refuses a bad one.

``templates/`` holds the production library: one JSON document per template,
written to the v0.3 geometries of the handoff's ``contracts/templates.json``
and migrated as ``contracts/MIGRATION_NOTES.md`` demands -- explicit
``accepted_pairs`` of (type, role) where a cartesian product of types and
roles would lie, no hardcoded section label (a template carries a ``section``
token the plan fills with words, never the words), decorations owned by the
template (its id and its ``style_version``). The handoff file itself stays a
baseline outside the production code and is not read here.

Since PR-25 a slot may name ``source_window``, the part of the source it
shows as fractions of it, and ``same_asset_as``, the id of the slot whose
component it shows: the facing-page panorama is ONE component seen through
TWO authored windows, and the windows, not the loader, leave out what would
land in the fold. A decoration may name its catalogue type (``decor_type``,
D01..D08); the drawing stays template-owned. A template of the service and
padding families declares no unit kind.

A document is read once through the strict schema beside the files and then
through the rules of this module; a document that breaks one of them is
refused at load, each refusal a ``TemplateProblem`` with a stable code, the
file and the JSON path. The codes, each with its own test:

``unreadable_json``, ``schema_violation``, ``duplicate_template_id``,
``bad_unit_kind``, ``bad_page_side``, ``bad_density``, ``bad_section``,
``bad_margins``, ``page_count_mismatch``, ``duplicate_slot_id``,
``unknown_type``, ``role_not_allowed``, ``decoration_pair_refused``,
``mixed_slot_kinds``, ``bad_rect``,
``slot_outside_page``, ``slot_outside_content_box``, ``decor_outside_page``,
``bad_decor_rect``, ``unpermitted_overlap``, ``z_conflict``, ``text_overlap_refused``,
``text_obscured``, ``decor_over_text``, ``decor_over_subject``,
``permit_target_missing``, ``style_missing``, ``unknown_style_token``,
``fit_missing``, ``bad_fit``, ``dpi_missing``, ``caption_without_subject``,
``bad_binding_role``,
``caption_target_missing``, ``caption_target_not_image``,
``same_subject_target_missing``, ``same_scope_target_missing``,
``same_memory_target_missing``, ``memory_group_conflict``,
``same_subject_cycle``, ``memory_subject_conflict``,
``bad_source_window``, ``same_asset_target_missing``, ``same_asset_needs_window``,
``overlapping_source_windows``, ``source_window_aspect``,
``bad_decor_type``, ``decor_z_authored``, ``decor_z_missing``,
``service_kind_refused``, ``kinds_missing``,
``duplicate_variant_id``, ``reserved_variant_id``, ``unknown_variant_slot``,
``slot_in_no_variant``, ``variant_dangling_target``,
``missing_required_slot``, ``bad_style_table``, ``bad_style_entry``.
An id no variant declares is an ``UnknownVariant`` at run time, not a silent
empty choice. Without declared variants a template offers the one implicit
``default``: every slot of the page. Declared variants replace it entirely:
``default`` is then no choice of the template, the union of the declared
variants is the whole slot list, each declared variant is validated as a
whole layout, and a slot marked ``required`` is in every variant.

Nothing here chooses coordinates: every rectangle a template holds was
authored, and what the planner may do with them is another module's question.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from types import MappingProxyType

from jsonschema import Draft202012Validator

from travelbook.artwork.decor.library import DECORS
from travelbook.catalog import registry
from travelbook.catalog import rules as catalog_rules
from travelbook.publishing import capacity

TEMPLATES = Path(__file__).with_name("templates")
SCHEMA = TEMPLATES / "library.schema.json"
STYLES_SCHEMA = TEMPLATES / "styles.schema.json"
STYLES = TEMPLATES / "styles.json"
DIALECT = "https://json-schema.org/draft/2020-12/schema"
# The root of the repository: what the refusal messages name a file against.
ROOT = Path(__file__).resolve().parents[2]

# The proof page, top-left origin, millimetres; the content box of v0.3.
PAGE_MM = (180.0, 240.0)
CONTENT_BOX_MM = (14.0, 14.0, 166.0, 222.0)
EPS = 1e-6

VERSION = "2"
PAGE_SIDES = ("left", "right", "either", "spread")
DENSITIES = ("low", "medium", "high")
# The narrative unit kinds of the L5 plan contract.
UNIT_KINDS = ("opening", "topic", "episode", "episode_group", "closing")
# What a ``section`` token may name: the scope a plan fills in, never a label
# a template hardcodes.
SECTION_TOKENS = ("topic", "episode")
# The families whose pages are the book's own service, counted separately
# from the narrative units (spec/04 line 39): they declare no unit kind.
SERVICE_FAMILIES = ("service", "padding")
# The catalogue's aspect ranges, parsed from ``format_geometry`` ("2:1-4:1"
# and kin; a type whose geometry names no range -- I05, "the slot's own
# geometry" -- is checked against none). The aspect a window implies for the
# WHOLE source is the slot's aspect divided by the window's: a window that
# shows half the width of a slot 152 by 108 implies a source of 304 by 108.
_WINDOW_RANGE = re.compile(r"(\d+)\s*:\s*(\d+)\s*[–-]\s*(\d+)\s*:\s*(\d+)")
# The decoration types and their fixed layers have ONE home: the catalogue
# of ``artwork.decor`` (the architecture table lets publishing import
# artwork; the import itself stands with the others above). A typed decor
# slot carries the catalogue's z, never an authored one (review v2, J2).
DECOR_TYPES = tuple(sorted(DECORS))
# How a raster slot takes its picture; a vector slot may name one too.
FITS = ("contain", "cover")
DEFAULT_VARIANT = "default"
# The productions of the catalogue that make a raster picture (the pixels a
# min_dpi warns about). The kind of a slot follows the production the
# catalogue declares for its types -- travelbook.catalog.rules -- never a
# prefix of the type id: V11 is a vector map though its id starts with V.
RASTER_PRODUCTIONS = ("photo", "cutout", "montage", "generated")
_TEXT_BOUNDS = (
    ("same_subject_as", "same_subject_target_missing"),
    ("same_scope_as", "same_scope_target_missing"),
    ("same_memory_as", "same_memory_target_missing"),
)


def slot_kind(component_type: object) -> str | None:
    """The kind of slot a component type asks for, by the production the
    catalogue declares: ``text``, ``raster``, ``vector`` or ``template`` --
    None for a type the catalogue does not know."""
    rule = catalog_rules.rule(component_type)
    if rule is None:
        return None
    if rule.production == "text":
        return "text"
    if rule.production in RASTER_PRODUCTIONS:
        return "raster"
    if rule.production == "vector":
        return "vector"
    return "template"


@dataclass(frozen=True, slots=True)
class TemplateProblem:
    """One refusal: a stable code, the file, the JSON path, a sentence."""

    code: str
    file: str
    path: str
    message: str

    def as_json(self) -> dict:
        return {"code": self.code, "file": self.file, "path": self.path, "message": self.message}


class LibraryError(Exception):
    """The library was refused at load; ``problems`` says where and why."""

    def __init__(self, problems):
        self.problems = tuple(problems)
        heads = "; ".join(f"{p.file}: {p.path}: {p.code}" for p in self.problems[:5])
        super().__init__(
            f"the template library was refused ({len(self.problems)} problems): {heads}"
        )


class UnknownVariant(KeyError):
    """A variant id a template does not declare; ``code`` names it."""

    code = "unknown_variant"

    def __init__(self, template_id: str, variant_id: str):
        self.template_id = template_id
        self.variant_id = variant_id
        super().__init__(f"the template {template_id!r} declares no variant {variant_id!r}")


@dataclass(frozen=True, slots=True)
class Rect:
    """A rectangle in millimetres, top-left origin: x, y, width, height."""

    x: float
    y: float
    w: float
    h: float

    @property
    def right(self) -> float:
        return self.x + self.w

    @property
    def bottom(self) -> float:
        return self.y + self.h

    def inside(self, box: tuple[float, float, float, float]) -> bool:
        """Whether the rectangle lies wholly inside the box (borders allowed)."""
        x0, y0, x1, y1 = box
        return (
            self.x >= x0 - EPS
            and self.y >= y0 - EPS
            and self.right <= x1 + EPS
            and self.bottom <= y1 + EPS
        )

    def overlaps(self, other: Rect) -> bool:
        """Whether the two rectangles share area (a shared edge is no overlap)."""
        return (
            min(self.right, other.right) - max(self.x, other.x) > EPS
            and min(self.bottom, other.bottom) - max(self.y, other.y) > EPS
        )


@dataclass(frozen=True, slots=True)
class Slot:
    """One content slot: a fixed rect and the explicit type-role pairs it takes.

    ``required`` reads as "in every variant": a slot the template marks
    required is part of every choice the plan may make (and of the one
    implicit choice when the template declares none). A slot may carry a
    ``label``: words the template itself owns, both languages of it, that
    the renderer draws on the slot's rect -- the label of a generated
    scene, for one. It may also carry a ``source_window`` (the part of the
    source it shows, as fractions of it) and ``same_asset_as`` (the slot
    whose component it shows): two slots of one asset are two authored
    windows on one component, never two components.
    """

    id: str
    rect: Rect
    pairs: tuple[tuple[str, str], ...]
    required: bool
    z_index: int
    fit: str | None = None
    style: str | None = None
    min_dpi: float | None = None
    label: Mapping[str, str] | None = None
    same_subject_as: str | None = None
    same_subject_roles: tuple[str, ...] = ()
    same_scope_as: str | None = None
    same_memory_as: str | None = None
    same_asset_as: str | None = None
    source_window: tuple[float, float, float, float] | None = None
    permits: tuple[str, ...] = ()

    @property
    def is_text(self) -> bool:
        """Whether every pair asks for text, by the production the catalogue
        declares for its types."""
        return all(slot_kind(component_type) == "text" for component_type, _ in self.pairs)

    @property
    def is_raster(self) -> bool:
        """Whether every pair asks for a raster picture -- photo, cutout,
        montage or generated, by the declared production."""
        return bool(self.pairs) and all(
            slot_kind(component_type) == "raster" for component_type, _ in self.pairs
        )

    @property
    def is_vector(self) -> bool:
        """Whether every pair asks for a vector graphic, by the declared
        production."""
        return bool(self.pairs) and all(
            slot_kind(component_type) == "vector" for component_type, _ in self.pairs
        )

    def takes_role(self, role: str) -> bool:
        return any(pair_role == role for _, pair_role in self.pairs)

    def takes_type(self, component_type: str) -> bool:
        return any(pair_type == component_type for pair_type, _ in self.pairs)


@dataclass(frozen=True, slots=True)
class Decoration:
    """A drawing the template owns; ``owner`` names the template and its style.

    ``decor_type`` names the catalogue's decoration type the drawing stands
    for (D01..D08) when the page authors one: the matcher of PR-26 fills it
    deterministically, never from the person's content, and the layer is the
    catalogue's fixed z-order -- an authored z on a typed decor slot is
    refused. A plain rule names no type and keeps its authored z.
    """

    id: str
    kind: str
    rect: Rect
    z_index: int
    owner: str
    decor_type: str | None = None
    z_authored: bool = False
    z_missing: bool = False


@dataclass(frozen=True, slots=True)
class Page:
    """One physical page: its content slots and its template-owned decorations."""

    index: int
    slots: tuple[Slot, ...]
    decorations: tuple[Decoration, ...]


@dataclass(frozen=True, slots=True)
class Variant:
    """A named choice of slots.

    A template without declared variants offers the one implicit all-slots
    choice, ``default``. Declared variants replace it: ``default`` is then
    no choice of the template, the union of the declared variants is the
    whole slot list, and every slot belongs to at least one of them.
    """

    id: str
    slots: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Section:
    """The scope a plan fills this page into: a token, set in a style.

    The style names the typography the filled words are set in; a section
    is metadata and holds no rectangle of its own.
    """

    token: str
    style: str


@dataclass(frozen=True, slots=True)
class TemplateRecord:
    """One template of the library -- the fixed geometry of its pages.

    Not ``Template``: a security scanner read a constructor of that name,
    built from a template document, as a template engine (ADR-0052). Not
    ``PageTemplate`` either: it holds one or two pages, and that name is
    the renderer's own (PR-28).
    """

    version: str
    id: str
    family: str
    description: str
    kinds: tuple[str, ...]
    page_side: str
    page_count: int
    density: str
    style_version: str
    margins: tuple[float, float, float, float]
    pages: tuple[Page, ...]
    variants: tuple[Variant, ...]
    section: Section | None
    path: str

    @property
    def owner(self) -> str:
        """Who owns the decorations of this template: its id and its style."""
        return f"{self.id}@{self.style_version}"

    @property
    def content_box(self) -> tuple[float, float, float, float]:
        return self.margins

    def page(self, index: int = 0) -> Page:
        return self.pages[index]

    def slot(self, slot_id: str, page: int = 0) -> Slot | None:
        for slot in self.page(page).slots:
            if slot.id == slot_id:
                return slot
        return None

    def find_slot(self, slot_id: str) -> Slot | None:
        """The slot of the template with this id, on whichever page."""
        for page in self.pages:
            for slot in page.slots:
                if slot.id == slot_id:
                    return slot
        return None

    def variant_ids(self) -> tuple[str, ...]:
        """The choices the template offers. Without declared variants that is
        the one implicit ``default``; with declared variants it is exactly
        them -- ``default`` is then not a choice of this template."""
        if not self.variants:
            return (DEFAULT_VARIANT,)
        return tuple(variant.id for variant in self.variants)

    def variant_slots(self, variant_id: str = DEFAULT_VARIANT, page: int = 0) -> tuple[Slot, ...]:
        """The slots of one page that the variant chooses, in the page's order.

        ``UnknownVariant`` for an id the template does not declare: a
        template that declares variants declares no ``default``."""
        if variant_id == DEFAULT_VARIANT and not self.variants:
            chosen = {slot.id for slot in self.page(page).slots}
        else:
            declared = next((item for item in self.variants if item.id == variant_id), None)
            if declared is None:
                raise UnknownVariant(self.id, variant_id)
            chosen = set(declared.slots)
        return tuple(slot for slot in self.page(page).slots if slot.id in chosen)


@dataclass(frozen=True, slots=True)
class Style:
    """One typography token of the shared style table."""

    font: str
    file: str
    pt: float
    leading: float
    color: str


@dataclass(frozen=True, slots=True)
class Library:
    """A loaded, validated library: its templates and its style table."""

    templates: MappingProxyType
    styles: MappingProxyType

    def get(self, template_id: str) -> TemplateRecord | None:
        return self.templates.get(template_id)

    def ids(self) -> tuple[str, ...]:
        return tuple(self.templates)

    def __len__(self) -> int:
        return len(self.templates)


def _no_constants(value: str):
    raise ValueError(f"{value} is not a number JSON may hold")


def _no_duplicates(pairs):
    """The ``object_pairs_hook`` of the strict reading: a document that names
    a member twice is refused, never read as its last value (found by the
    second review, L11)."""
    seen = {}
    for name, value in pairs:
        if name in seen:
            raise ValueError(f"the member {name!r} appears twice")
        seen[name] = value
    return seen


def _where(path: Path) -> str:
    """How the messages name a file: from the root of the repository, never
    an absolute one (found by the second review, L10); a file outside the
    root -- a test's temporary file -- by its name alone."""
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return path.name


def _read(path: Path) -> tuple[dict | None, TemplateProblem | None]:
    try:
        document = json.loads(
            path.read_bytes(), parse_constant=_no_constants, object_pairs_hook=_no_duplicates
        )
    except OSError as error:
        return None, TemplateProblem(
            "unreadable_json", _where(path), "$", f"the file cannot be read: {error}"
        )
    except ValueError as error:
        return None, TemplateProblem(
            "unreadable_json", _where(path), "$", f"the file is not JSON: {error}"
        )
    if not isinstance(document, dict):
        return None, TemplateProblem(
            "unreadable_json", _where(path), "$", "the file is not a JSON object"
        )
    return document, None


@cache
def _shape() -> Draft202012Validator:
    document = json.loads(SCHEMA.read_bytes())
    Draft202012Validator.check_schema(document)
    return Draft202012Validator(document)


@cache
def _styles_shape() -> Draft202012Validator:
    document = json.loads(STYLES_SCHEMA.read_bytes())
    Draft202012Validator.check_schema(document)
    return Draft202012Validator(document)


def _schema_problems(path: Path, document: dict) -> list[TemplateProblem]:
    found = []
    for error in sorted(_shape().iter_errors(document), key=lambda item: list(item.absolute_path)):
        where = "$" + "".join(
            f"[{part}]" if isinstance(part, int) else f".{part}" for part in error.absolute_path
        )
        found.append(TemplateProblem("schema_violation", _where(path), where, error.message))
    return found


@cache
def aspect_ranges() -> dict[str, tuple[float, float]]:
    """The catalogue's aspect ranges by type, parsed from ``format_geometry``
    ("2:1–4:1" and kin); a type whose geometry names no range -- I05 names
    "the slot's own geometry" -- is in no range and is checked against none."""
    found: dict[str, tuple[float, float]] = {}
    for component_type, entry in registry.entries().items():
        match = _WINDOW_RANGE.search(entry.format_geometry or "")
        if match:
            first_w, first_h, second_w, second_h = (int(part) for part in match.groups())
            found[component_type] = tuple(sorted((first_w / first_h, second_w / second_h)))
    return found


def _slot(slot: dict) -> Slot:
    rect = Rect(*(float(value) for value in slot["rect_mm"]))
    window = slot.get("source_window")
    return Slot(
        id=slot["id"],
        rect=rect,
        pairs=tuple((pair[0], pair[1]) for pair in slot["accepted_pairs"]),
        required=slot["required"],
        z_index=slot["z_index"],
        fit=slot.get("fit"),
        style=slot.get("style"),
        min_dpi=slot.get("min_dpi"),
        label=MappingProxyType(dict(slot["label"])) if "label" in slot else None,
        same_subject_as=slot.get("same_subject_as"),
        same_subject_roles=tuple(slot.get("same_subject_roles", ())),
        same_scope_as=slot.get("same_scope_as"),
        same_memory_as=slot.get("same_memory_as"),
        same_asset_as=slot.get("same_asset_as"),
        source_window=tuple(float(value) for value in window) if window is not None else None,
        permits=tuple(slot.get("permits_overlap_with", ())),
    )


def _document(document: dict, path: Path) -> TemplateRecord:
    margins = document.get("margins_mm")
    box = tuple(float(value) for value in margins) if margins else CONTENT_BOX_MM
    owner = f"{document['id']}@{document['style_version']}"
    pages = tuple(
        Page(
            index=index,
            slots=tuple(_slot(slot) for slot in page["slots"]),
            decorations=tuple(
                Decoration(
                    id=decor["id"],
                    kind=decor["kind"],
                    # A decoration names its two corners (a rule is a line, one
                    # extent may be zero); the slot rect names x, y, w, h.
                    # A typed decor slot sits on the catalogue's fixed layer;
                    # an untyped rule keeps its authored z.
                    rect=Rect(
                        float(decor["rect_mm"][0]),
                        float(decor["rect_mm"][1]),
                        float(decor["rect_mm"][2]) - float(decor["rect_mm"][0]),
                        float(decor["rect_mm"][3]) - float(decor["rect_mm"][1]),
                    ),
                    z_index=(
                        DECORS[decor["decor_type"]].z_order
                        if decor.get("decor_type") in DECORS
                        else decor.get("z_index", 0)
                    ),
                    owner=owner,
                    decor_type=decor.get("decor_type"),
                    z_authored="z_index" in decor and decor.get("decor_type") is not None,
                    z_missing=decor.get("decor_type") is None and "z_index" not in decor,
                )
                for decor in page.get("decorations", ())
            ),
        )
        for index, page in enumerate(document["pages"])
    )
    variants = tuple(
        Variant(id=variant["id"], slots=tuple(variant["slots"]))
        for variant in document.get("variants", ())
    )
    section = document.get("section")
    return TemplateRecord(
        version=document["version"],
        id=document["id"],
        family=document["family"],
        description=document["description"],
        kinds=tuple(document.get("kinds", ())),
        page_side=document["page_side"],
        page_count=document["page_count"],
        density=document["density"],
        style_version=document["style_version"],
        margins=box,  # type: ignore[arg-type]
        pages=pages,
        variants=variants,
        section=Section(token=section["token"], style=section["style"]) if section else None,
        path=_where(path),
    )


def _crosses(decor: Rect, slot: Rect) -> bool:
    """Whether a decoration reaches into a slot: a box overlaps its area, a
    rule runs strictly inside it (a rule on a border covers nothing)."""
    x = min(decor.right, slot.right) - max(decor.x, slot.x)
    y = min(decor.bottom, slot.bottom) - max(decor.y, slot.y)
    if decor.h <= EPS and decor.w <= EPS:
        return False
    if decor.h <= EPS:  # a horizontal rule crosses when it runs through the box
        return x > EPS and slot.y < decor.y < slot.bottom
    if decor.w <= EPS:  # a vertical rule
        return y > EPS and slot.x < decor.x < slot.right
    return x > EPS and y > EPS


def _layout_problems(slots, decorations, where: str, refuse) -> None:
    """The layout of one choice of slots on one page: what may overlap what,
    and what may be drawn over what. Text is never hidden and never covered
    (spec/04 line 42), a decoration never sits on a slot it intersects, and
    two boxes that share area need a permit and distinct z-orders."""
    for position, first in enumerate(slots):
        for second in slots[position + 1 :]:
            if not first.rect.overlaps(second.rect):
                continue
            if first.is_text and second.is_text:
                refuse(
                    "text_overlap_refused",
                    where,
                    f"the text slots {first.id}/{second.id} overlap; text is never covered by text",
                )
                continue
            text = first if first.is_text else (second if second.is_text else None)
            if text is None:
                if first.id not in second.permits and second.id not in first.permits:
                    refuse(
                        "unpermitted_overlap",
                        where,
                        f"the slots {first.id}/{second.id} overlap and no slot permits it",
                    )
                elif first.z_index == second.z_index:
                    refuse(
                        "z_conflict",
                        where,
                        f"the overlapping slots {first.id}/{second.id} "
                        f"share the z-index {first.z_index}",
                    )
                continue
            image = second if text is first else first
            if text.id not in image.permits and image.id not in text.permits:
                refuse(
                    "unpermitted_overlap",
                    where,
                    f"the slots {first.id}/{second.id} overlap and no slot permits it",
                )
            elif text.z_index < image.z_index:
                refuse(
                    "text_obscured",
                    where,
                    f"{image.id} is set over the text slot {text.id}; the text would be hidden",
                )
            elif text.z_index == image.z_index:
                refuse(
                    "z_conflict",
                    where,
                    f"the overlapping slots {first.id}/{second.id} "
                    f"share the z-index {text.z_index}",
                )
    for decoration in decorations:
        for slot in slots:
            if not _crosses(decoration.rect, slot.rect):
                continue
            if slot.is_text:
                if decoration.z_index >= slot.z_index:
                    refuse(
                        "decor_over_text",
                        where,
                        f"the decoration {decoration.id!r} is not below the text slot {slot.id!r}",
                    )
            elif decoration.z_index >= slot.z_index:
                refuse(
                    "decor_over_subject",
                    where,
                    f"the decoration {decoration.id!r} covers the subject in {slot.id!r}",
                )


def _template_problems(
    found: TemplateRecord, path: Path, style_tokens: set[str]
) -> list[TemplateProblem]:
    found_problems: list[TemplateProblem] = []

    def refuse(code: str, at: str, message: str) -> None:
        found_problems.append(TemplateProblem(code, _where(path), at, message))

    if found.page_side not in PAGE_SIDES:
        refuse("bad_page_side", "$.page_side", f"{found.page_side!r} is no page side")
    if found.density not in DENSITIES:
        refuse("bad_density", "$.density", f"{found.density!r} is no density")
    unknown_kinds = [kind for kind in found.kinds if kind not in UNIT_KINDS]
    if unknown_kinds:
        refuse("bad_unit_kind", "$.kinds", f"no narrative unit has the kind {unknown_kinds[0]!r}")
    if found.family in SERVICE_FAMILIES:
        # the book's own service pages are counted separately from the
        # narrative units (spec/04 line 39): they declare no kind
        if found.kinds:
            refuse(
                "service_kind_refused",
                "$.kinds",
                f"a template of the {found.family!r} family declares no unit kind",
            )
    elif not found.kinds:
        refuse("kinds_missing", "$.kinds", "the template declares no unit kind")
    if found.section is not None and found.section.token not in SECTION_TOKENS:
        refuse("bad_section", "$.section.token", f"{found.section.token!r} is no section token")
    if found.section is not None and found.section.style not in style_tokens:
        refuse(
            "unknown_style_token",
            "$.section.style",
            f"no style {found.section.style!r} in the table",
        )
    x0, y0, x1, y1 = found.margins
    margins_ok = 0 <= x0 < x1 <= PAGE_MM[0] + EPS and 0 <= y0 < y1 <= PAGE_MM[1] + EPS
    if not margins_ok:
        refuse("bad_margins", "$.margins_mm", "the margins do not bound a box on the page")
    # A spread is exactly two physical pages; a single side is exactly one.
    wanted_pages = 2 if found.page_side == "spread" else 1
    if found.page_count != wanted_pages or len(found.pages) != wanted_pages:
        refuse(
            "page_count_mismatch",
            "$.page_count",
            f"a template on the {found.page_side!r} side carries {len(found.pages)} pages "
            f"and says page_count {found.page_count}; it is {wanted_pages}",
        )

    all_names = {slot.id for page in found.pages for slot in page.slots}

    def root_of(parent: dict, name: str) -> str:
        while parent[name] != name:
            parent[name] = parent[parent[name]]
            name = parent[name]
        return name

    # A memory scope is one story: slots bound together by ``same_memory_as``
    # may not carry two stories, or two memories would print as one. The
    # bindings resolve across the whole template, not only one page.
    parent = {slot.id: slot.id for page in found.pages for slot in page.slots}
    for page in found.pages:
        for slot in page.slots:
            if slot.same_memory_as in parent:
                parent[root_of(parent, slot.id)] = root_of(parent, slot.same_memory_as)
    stories_in_group: dict[str, int] = {}
    for page in found.pages:
        for slot in page.slots:
            if slot.takes_role("story") or slot.takes_role("story_2"):
                group = root_of(parent, slot.id)
                stories_in_group[group] = stories_in_group.get(group, 0) + 1
    if any(count > 1 for count in stories_in_group.values()):
        refuse(
            "memory_group_conflict",
            "$",
            "two story slots are bound to one memory scope through same_memory_as",
        )

    # A subject binding may not run in a circle: two slots that bind
    # themselves to each other resolve to nothing.
    edges: dict[str, str] = {}
    for page in found.pages:
        for slot in page.slots:
            target = slot.same_subject_as
            if target is not None and target != slot.id and target in all_names:
                edges[slot.id] = target
    reported: set[frozenset] = set()
    for start in sorted(edges):
        seen = [start]
        current = edges.get(start)
        while current is not None and current not in seen:
            seen.append(current)
            current = edges.get(current)
        if current == start and len(seen) > 1:
            key = frozenset(seen)
            if key not in reported:
                reported.add(key)
                refuse(
                    "same_subject_cycle",
                    "$",
                    f"the subject bindings of {sorted(key)} run in a circle",
                )

    # A slot bound by memory to one story and by subject to another would
    # carry one memory scope into a second story, and two memories would
    # print as one (found by the second review, L12): both bindings must
    # land in the same group.
    for page in found.pages:
        for index, slot in enumerate(page.slots):
            if slot.same_memory_as is None or slot.same_subject_as is None:
                continue
            if slot.same_subject_as not in parent or slot.same_memory_as not in parent:
                continue  # the dangling-target codes name those
            if root_of(parent, slot.id) != root_of(parent, slot.same_subject_as):
                refuse(
                    "memory_subject_conflict",
                    f"$.pages[{page.index}].slots[{index}]",
                    f"the slot {slot.id!r} is bound by memory to {slot.same_memory_as!r} "
                    f"and by subject to {slot.same_subject_as!r}: two scopes",
                )

    # A slot id lives once per template: twice on one page, or on two pages
    # of one template, is the same refusal (found by the second review, L2).
    pages_of_id: dict[str, list[int]] = {}
    for page in found.pages:
        for slot in page.slots:
            pages_of_id.setdefault(slot.id, []).append(page.index)

    # Windows of one asset may not overlap: slots bound by ``same_asset_as``
    # (directly or through a chain) show one component, and two windows that
    # share area would print its middle twice. Windows that only touch at an
    # edge show disjoint halves and are fine.
    asset_parent = {slot.id: slot.id for page in found.pages for slot in page.slots}

    def asset_root(name: str) -> str:
        while asset_parent[name] != name:
            asset_parent[name] = asset_parent[asset_parent[name]]
            name = asset_parent[name]
        return name

    for page in found.pages:
        for slot in page.slots:
            if slot.same_asset_as in asset_parent:
                asset_parent[asset_root(slot.id)] = asset_root(slot.same_asset_as)
    window_groups: dict[str, list] = {}
    for page in found.pages:
        for slot in page.slots:
            if slot.source_window is not None:
                window_groups.setdefault(asset_root(slot.id), []).append(slot)
    for _root, members in window_groups.items():
        for position, first in enumerate(members):
            for second in members[position + 1 :]:
                x_over = min(
                    first.source_window[0] + first.source_window[2],
                    second.source_window[0] + second.source_window[2],
                ) - max(first.source_window[0], second.source_window[0])
                y_over = min(
                    first.source_window[1] + first.source_window[3],
                    second.source_window[1] + second.source_window[3],
                ) - max(first.source_window[1], second.source_window[1])
                if x_over > EPS and y_over > EPS:
                    refuse(
                        "overlapping_source_windows",
                        "$",
                        f"the windows of {first.id!r} and {second.id!r} overlap on one asset",
                    )

    for page in found.pages:
        where = f"$.pages[{page.index}]"
        names = [slot.id for slot in page.slots]
        for index, slot in enumerate(page.slots):
            at = f"{where}.slots[{index}]"
            if names.count(slot.id) > 1:
                refuse("duplicate_slot_id", f"{at}.id", f"the slot {slot.id!r} is declared twice")
            elif len(pages_of_id[slot.id]) > 1:
                refuse(
                    "duplicate_slot_id",
                    f"{at}.id",
                    f"the slot {slot.id!r} is declared on more than one page",
                )
            if not (slot.rect.w > EPS and slot.rect.h > EPS):
                refuse("bad_rect", f"{at}.rect_mm", "the rect has no positive width and height")
                continue
            if not slot.rect.inside((0.0, 0.0, PAGE_MM[0], PAGE_MM[1])):
                refuse("slot_outside_page", at, f"the slot {slot.id!r} lies outside the page")
            elif margins_ok and not slot.rect.inside(found.margins):
                refuse(
                    "slot_outside_content_box",
                    at,
                    f"the slot {slot.id!r} lies outside the content box",
                )

            kinds = {slot_kind(component_type) for component_type, _ in slot.pairs}
            for component_type, role in slot.pairs:
                pair_at = f"{at}.accepted_pairs"
                entry = registry.get(component_type)
                if entry is None:
                    refuse("unknown_type", pair_at, f"{component_type!r} is not a component type")
                    continue
                if slot_kind(component_type) == "template":
                    refuse(
                        "decoration_pair_refused",
                        pair_at,
                        f"{component_type!r} is a decoration: the template owns it, "
                        "no content slot asks for it",
                    )
                    continue
                if role not in entry.slot_roles:
                    refuse(
                        "role_not_allowed",
                        pair_at,
                        f"the catalogue gives {component_type!r} no role {role!r}",
                    )
            content_kinds = kinds - {"template"}
            if None not in kinds and len(content_kinds) > 1:
                refuse(
                    "mixed_slot_kinds",
                    at,
                    f"the slot {slot.id!r} mixes slots of different kinds: {sorted(content_kinds)}",
                )
            if slot.is_text:
                if slot.style is None:
                    refuse("style_missing", at, f"the text slot {slot.id!r} carries no style token")
                elif slot.style not in style_tokens:
                    refuse(
                        "unknown_style_token",
                        f"{at}.style",
                        f"no style {slot.style!r} in the table",
                    )
            elif slot.is_raster:
                if slot.fit is None:
                    refuse("fit_missing", at, f"the raster slot {slot.id!r} carries no fit")
                if slot.min_dpi is None:
                    refuse("dpi_missing", at, f"the raster slot {slot.id!r} carries no min_dpi")
            # a text or a vector slot needs no fit and no dpi; whatever the
            # kind, a fit that is carried must name one of the two (L3: on
            # every slot, a text slot included)
            if slot.fit is not None and slot.fit not in FITS:
                refuse("bad_fit", f"{at}.fit", f"{slot.fit!r} is no fit: one of {FITS}")
            for role in slot.same_subject_roles:
                if not slot.takes_role(role):
                    refuse(
                        "bad_binding_role",
                        f"{at}.same_subject_roles",
                        f"{role!r} is no role the slot {slot.id!r} accepts",
                    )

            for bound, code in _TEXT_BOUNDS:
                if bound == "same_subject_as" and slot.takes_role("caption"):
                    continue  # a caption's dangling subject is the caption check's report
                target = getattr(slot, bound)
                if target is not None and (target == slot.id or target not in all_names):
                    refuse(
                        code,
                        f"{at}.{bound}",
                        f"{bound} names {target!r}, which is no slot of the template",
                    )
            if slot.source_window is not None:
                window_x, window_y, window_w, window_h = slot.source_window
                if (
                    window_x < -EPS
                    or window_y < -EPS
                    or window_w <= EPS
                    or window_h <= EPS
                    or window_x + window_w > 1 + EPS
                    or window_y + window_h > 1 + EPS
                ):
                    refuse(
                        "bad_source_window",
                        f"{at}.source_window",
                        "the window leaves the source: it needs x, y >= 0, w, h > 0 "
                        "and x + w, y + h <= 1",
                    )
                else:
                    # the aspect the WHOLE source must have for this window to
                    # fill the slot: the slot's own aspect divided by the
                    # window's (a window of half the width on a slot 152 by
                    # 108 implies a source of 304 by 108)
                    implied = (slot.rect.w / slot.rect.h) * (window_h / window_w)
                    for pair_type in sorted({kind for kind, _ in slot.pairs}):
                        found_range = aspect_ranges().get(pair_type)
                        if found_range and not (
                            found_range[0] - EPS <= implied <= found_range[1] + EPS
                        ):
                            refuse(
                                "source_window_aspect",
                                pair_at,
                                f"the window implies a whole source of aspect "
                                f"{implied:.3f}, outside the {found_range[0]:g}:1 to "
                                f"{found_range[1]:g}:1 the contract of {pair_type!r} gives",
                            )
            target = slot.same_asset_as
            if target is not None and (target == slot.id or target not in all_names):
                refuse(
                    "same_asset_target_missing",
                    f"{at}.same_asset_as",
                    f"same_asset_as names {target!r}, which is no slot of the template",
                )
            elif target is not None:
                # a binding is two windows on one asset: both slots carry a
                # window (review v2, J8 1)
                if slot.source_window is None:
                    refuse(
                        "same_asset_needs_window",
                        f"{at}.same_asset_as",
                        f"the slot {slot.id!r} is bound to another asset but carries "
                        "no source_window",
                    )
                elif target in all_names:
                    bound = found.find_slot(target)
                    if bound is not None and bound.source_window is None:
                        refuse(
                            "same_asset_needs_window",
                            f"{at}.same_asset_as",
                            f"same_asset_as names {target!r}, which carries no "
                            "source_window",
                        )
            if slot.takes_role("caption"):
                if slot.same_subject_as is None:
                    refuse(
                        "caption_without_subject",
                        at,
                        f"the caption slot {slot.id!r} captions nothing named",
                    )
                elif slot.same_subject_as in all_names:
                    captioned = found.find_slot(slot.same_subject_as)
                    if captioned is not None and captioned.is_text:
                        refuse(
                            "caption_target_not_image",
                            f"{at}.same_subject_as",
                            f"the caption {slot.id!r} captions the text slot "
                            f"{slot.same_subject_as!r}",
                        )
                else:
                    refuse(
                        "caption_target_missing",
                        f"{at}.same_subject_as",
                        f"the caption {slot.id!r} captions {slot.same_subject_as!r}, "
                        "which does not exist",
                    )
            for permitted in slot.permits:
                if permitted not in names:
                    refuse(
                        "permit_target_missing",
                        f"{at}.permits_overlap_with",
                        f"{permitted!r} is no slot of the page",
                    )

        for index, decoration in enumerate(page.decorations):
            at = f"{where}.decorations[{index}]"
            rect = decoration.rect
            # who owns the layer (review v2, J2): the catalogue does. A typed
            # decor slot authors no z of its own, and an untyped rule must
            # author one -- the catalogue owns the layer only where a type
            # names it
            if (
                decoration.decor_type is not None
                and decoration.decor_type in DECOR_TYPES
                and decoration.z_authored
            ):
                refuse(
                    "decor_z_authored",
                    f"{at}.z_index",
                    f"the decor slot {decoration.id!r} carries a z_index; its layer is "
                    f"the catalogue's ({DECORS[decoration.decor_type].z_order})",
                )
            if decoration.z_missing:
                refuse(
                    "decor_z_missing",
                    f"{at}.z_index",
                    f"the rule {decoration.id!r} names no decoration type and authors "
                    "no z_index",
                )
            if decoration.decor_type is not None and decoration.decor_type not in DECOR_TYPES:
                refuse(
                    "bad_decor_type",
                    f"{at}.decor_type",
                    f"{decoration.decor_type!r} is no decoration type of the catalogue",
                )
            if rect.w < -EPS or rect.h < -EPS or (rect.w <= EPS and rect.h <= EPS):
                refuse("bad_decor_rect", f"{at}.rect_mm", "the decoration has no extent")
                continue
            if not rect.inside((0.0, 0.0, PAGE_MM[0], PAGE_MM[1])):
                refuse("decor_outside_page", at, "the decoration lies outside the page")

    # The layout rules hold per variant: two boxes may share a page as long as
    # no chosen variant asks for both. Without declared variants the whole
    # template is the one implicit variant.
    if not found.variants:
        for page in found.pages:
            _layout_problems(page.slots, page.decorations, f"$.pages[{page.index}]", refuse)
    else:
        seen: set[str] = set()
        for position, variant in enumerate(found.variants):
            variant_at = f"$.variants[{position}]"
            if variant.id == DEFAULT_VARIANT:
                refuse(
                    "reserved_variant_id",
                    variant_at,
                    f"{DEFAULT_VARIANT!r} is the implicit all-slots variant and is not declared",
                )
                continue
            if variant.id in seen:
                refuse(
                    "duplicate_variant_id",
                    "$.variants",
                    f"the variant id {variant.id!r} is taken twice",
                )
                continue
            seen.add(variant.id)
            chosen = set(variant.slots)
            unknown = sorted(name for name in chosen if name not in all_names)
            if unknown:
                refuse(
                    "unknown_variant_slot",
                    variant_at,
                    f"the variant {variant.id!r} names {unknown[0]!r}, which is no slot",
                )
                continue
            for page in found.pages:
                for slot in page.slots:
                    if slot.required and slot.id not in chosen:
                        refuse(
                            "missing_required_slot",
                            variant_at,
                            f"the variant {variant.id!r} lacks the required slot {slot.id!r}",
                        )
                    elif slot.id not in chosen:
                        for other in found.variants:
                            if slot.id in set(other.slots):
                                break
                        else:
                            refuse(
                                "slot_in_no_variant",
                                variant_at,
                                f"no variant of {found.id!r} carries the slot {slot.id!r}",
                            )
                selected = [slot for slot in page.slots if slot.id in chosen]
                _layout_problems(selected, page.decorations, variant_at, refuse)
                for slot in selected:
                    for bound in (
                        "same_subject_as",
                        "same_scope_as",
                        "same_memory_as",
                        "same_asset_as",
                    ):
                        target = getattr(slot, bound)
                        if target is not None and target not in chosen:
                            refuse(
                                "variant_dangling_target",
                                variant_at,
                                f"the variant {variant.id!r} carries {slot.id!r} "
                                f"without its {bound} target {target!r}",
                            )
    return found_problems


def _styles_problems(document: object, path: Path) -> list[TemplateProblem]:
    if not isinstance(document, dict) or not isinstance(document.get("styles"), dict):
        return [
            TemplateProblem("bad_style_table", _where(path), "$", "the style table is not a table")
        ]
    problems: list[TemplateProblem] = []
    table = document["styles"]
    # The shape of the table -- which tokens and which members of an entry
    # may exist at all -- is the JSON schema's question; the answer is a
    # ``schema_violation``. What the five members carry is this module's
    # question; the answer is one ``bad_style_entry`` per broken entry, and
    # a broken entry builds no Style.
    for error in sorted(
        _styles_shape().iter_errors(table), key=lambda item: list(item.absolute_path)
    ):
        where = "$" + "".join(
            f"[{part}]" if isinstance(part, int) else f".{part}" for part in error.absolute_path
        )
        problems.append(TemplateProblem("schema_violation", _where(path), where, error.message))
    for token, entry in table.items():
        if not _well_formed(entry):
            problems.append(
                TemplateProblem(
                    "bad_style_entry",
                    _where(path),
                    f"$.styles.{token}",
                    "a style entry needs a font, a pinned file, a size, a leading and a colour",
                )
            )
    return problems


def _well_formed(entry: object) -> bool:
    """Whether an entry of the style table carries a font, a pinned file, a
    positive size and leading, and a colour."""
    return (
        isinstance(entry, dict)
        and all(isinstance(entry.get(name), str) for name in ("font", "file"))
        and isinstance(entry.get("color"), str)
        and entry["color"].startswith("#")
        and all(
            isinstance(entry.get(name), (int, float)) and entry[name] > 0
            for name in ("pt", "leading")
        )
    )


def _styles_table(document: dict) -> dict[str, Style]:
    """The well-formed entries only: a broken entry is reported where it
    stands and never becomes a Style."""
    return {
        token: Style(
            font=entry["font"],
            file=entry["file"],
            pt=float(entry["pt"]),
            leading=float(entry["leading"]),
            color=entry["color"],
        )
        for token, entry in document["styles"].items()
        if _well_formed(entry)
    }


def _template_paths(paths) -> list[Path]:
    if paths is not None:
        return list(paths)
    skip = {STYLES.name, SCHEMA.name, STYLES_SCHEMA.name}
    return sorted(path for path in TEMPLATES.glob("*.json") if path.name not in skip)


def problems(
    paths: list[Path] | tuple[Path, ...] | None = None,
    styles_path: Path | None = None,
) -> tuple[TemplateProblem, ...]:
    """Every refusal of the library the paths hold; the packaged library when
    no path is given. The style table is read with it either way -- the
    packaged one unless ``styles_path`` names another: a token a slot names
    must exist there."""
    source = STYLES if styles_path is None else styles_path
    styles_document, styles_error = _read(source)
    style_problems = [] if styles_error is None else [styles_error]
    table: dict[str, Style] = {}
    if styles_error is None and styles_document is not None:
        style_problems = _styles_problems(styles_document, source)
        if isinstance(styles_document, dict) and isinstance(styles_document.get("styles"), dict):
            table = _styles_table(styles_document)

    collected = list(style_problems)
    seen_ids: dict[str, TemplateRecord] = {}
    for path in _template_paths(paths):
        document, error = _read(path)
        if error is not None:
            collected.append(error)
            continue
        assert document is not None
        schema_problems = _schema_problems(path, document)
        collected.extend(schema_problems)
        if schema_problems:
            continue
        template = _document(document, path)
        if template.id in seen_ids:
            collected.append(
                TemplateProblem(
                    "duplicate_template_id",
                    _where(path),
                    "$.id",
                    f"the id {template.id!r} is already claimed by {seen_ids[template.id].path}",
                )
            )
            continue
        seen_ids[template.id] = template
        collected.extend(_template_problems(template, path, set(table)))
    return tuple(collected)


def _as_library(
    paths: list[Path] | tuple[Path, ...] | None,
    styles_path: Path | None = None,
) -> Library:
    templates = {}
    for path in _template_paths(paths):
        document = json.loads(
            path.read_bytes(), parse_constant=_no_constants, object_pairs_hook=_no_duplicates
        )
        template = _document(document, path)
        templates[template.id] = template
    source = STYLES if styles_path is None else styles_path
    styles_document = json.loads(
        source.read_bytes(), parse_constant=_no_constants, object_pairs_hook=_no_duplicates
    )
    return Library(MappingProxyType(templates), MappingProxyType(_styles_table(styles_document)))


def load(
    paths: list[Path] | tuple[Path, ...] | None = None,
    styles_path: Path | None = None,
) -> Library:
    """The library the paths hold, validated; ``LibraryError`` names every
    refusal. Called when the application starts: a library that does not
    validate does not start."""
    found = problems(paths, styles_path)
    if found:
        raise LibraryError(found)
    return _as_library(paths, styles_path)


@cache
def _packaged() -> Library:
    return load()


def templates() -> MappingProxyType:
    """The packaged library, read-only; by the id of the template."""
    return _packaged().templates


def template(template_id: object) -> TemplateRecord | None:
    """One template of the packaged library, or None when there is none."""
    return _packaged().get(template_id) if isinstance(template_id, str) else None


def styles() -> MappingProxyType:
    """The packaged style table, read-only; by the token."""
    return _packaged().styles


def text_spec(slot: Slot, token: str, *, alignment: str = "left") -> capacity.TextSpec:
    """The measurement request for one text slot: its rect and its style."""
    style = styles()[token]
    return capacity.TextSpec(
        width_mm=slot.rect.w,
        height_mm=slot.rect.h,
        font_file=style.file,
        size_pt=style.pt,
        leading_pt=style.leading,
        alignment=alignment,
    )


__all__ = [
    "CONTENT_BOX_MM",
    "DECOR_TYPES",
    "DEFAULT_VARIANT",
    "DENSITIES",
    "DIALECT",
    "FITS",
    "PAGE_MM",
    "PAGE_SIDES",
    "SCHEMA",
    "SECTION_TOKENS",
    "SERVICE_FAMILIES",
    "STYLES",
    "TEMPLATES",
    "UNIT_KINDS",
    "VERSION",
    "Decoration",
    "Library",
    "LibraryError",
    "Page",
    "Rect",
    "Section",
    "Slot",
    "Style",
    "TemplateProblem",
    "TemplateRecord",
    "UnknownVariant",
    "Variant",
    "aspect_ranges",
    "load",
    "problems",
    "styles",
    "template",
    "templates",
    "text_spec",
]
