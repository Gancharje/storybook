"""The fixed template library: measured pages, each a record that carries its
id, its measured geometry, the accepted (type, role) pairs of its slots, its
variants and its own decorations, and what refuses a bad one.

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
``bad_decor_type``, ``bad_decor_kind``, ``decor_z_authored``, ``decor_z_missing``,
``decor_needs_box``, ``frame_too_tight``,
``service_kind_refused``, ``kinds_missing``,
``label_not_text``, ``label_not_over_generated``, ``label_does_not_fit``,
``empty_variant``, ``wrong_kind_member``, ``missing_template_file``,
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
# The ten golden documents of PR-23.
GOLDEN_IDS = ("A01", "A02", "A03", "S01", "S02", "S03", "S04", "S05", "S06", "V00")
# The ten pages PR-24 adds around them (PR-24.md; spec/04 line 32).
PR24_IDS = ("V01", "V02", "A04", "A05", "A06", "A07", "A08", "C01", "C02", "I01P")
# The must-carry list of ALL TWENTY documents the packaged library holds: a
# file missing from it stops the start (L-k of the third review; D1 of the
# fourth -- the refusal covered the golden ten only, so without A04.json the
# application started and ``template("A04")`` was None).
MUST_CARRY_IDS = GOLDEN_IDS + PR24_IDS
STYLES_VERSION = "1"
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
# The one family an empty variant is a choice of: the padding page of P04
# selects nothing by design, and the same declared-empty variant on any
# content template is refused (the merge ruling MG1; PR-24's
# ``empty_variant`` everywhere else).
PADDING_FAMILY = "padding"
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
# The drawing family a decor slot's kind names, and the catalogue's
# decoration type it stands for: one pairing, owned here (K7 5) so a kind
# that disagrees with its decor_type is refused at load -- it was pinned by
# the tests alone. The golden rules carry no decor_type and are checked
# against none.
KIND_DECOR_TYPES = {
    "rule": "D08",
    "arrow": "D01",
    "dots": "D02",
    "frame": "D03",
    "medallion": "D04",
    "stamp": "D05",
    "ribbon": "D06",
    "texture": "D07",
}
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


def _is_generated(slot: Slot) -> bool:
    """Whether every pair asks for a type the catalogue makes as a generated
    picture -- a scene or a panel, never a photo (N2: a label of a generated
    scene sits over a generated slot)."""
    if not slot.pairs:
        return False
    for component_type, _ in slot.pairs:
        rule = catalog_rules.rule(component_type)
        if rule is None or rule.production != "generated":
            return False
    return True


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
        heads = "; ".join(f"{p.file}: {p.path}: {p.code}: {p.message}" for p in self.problems[:5])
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
    def owned(self) -> bool:
        """Whether the template itself fills this slot. A slot that carries a
        ``label`` is the template's own: it declares no pairs and no binding,
        the renderer draws its words, and no component is asked to fill it
        (N2 of the third review)."""
        return self.label is not None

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
    refused. A plain rule names no type and keeps its authored z. ``word``
    is the stamp's own word (D05), per language, owned by the template: the
    stamp draws it verbatim and draws nothing without one, so the loader
    demands it there and refuses it anywhere else.
    """

    id: str
    kind: str
    rect: Rect
    z_index: int
    owner: str
    decor_type: str | None = None
    z_authored: bool = False
    z_missing: bool = False
    word: Mapping[str, str] | None = None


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


def free_area(
    record: TemplateRecord, slot_id: str, page: int = 0, variant_id: str | None = None
) -> tuple[Rect, ...]:
    """The parts of a slot's rect that no text slot sits over (N5 of the
    third review): a text a raster slot permits reserves its rectangle, the
    renderer of PR-28 fits the picture outside the reserved band, and PR-22
    is asked for the aspect of what is left. The bands are split
    vertically: what remains above and below them, in the page's order.
    With ``variant_id`` the bands are the text slots that the variant
    chooses (``variant_slots``) -- a label that lives in no variant
    reserves nothing there (Z4); without one, every slot of the page."""
    the_slot = record.slot(slot_id, page)
    if the_slot is None:
        return ()
    if variant_id is not None:
        on_the_page = record.variant_slots(variant_id, page)
    else:
        on_the_page = record.page(page).slots
    bands = sorted(
        (
            other
            for other in on_the_page
            if other is not the_slot and other.is_text and other.rect.overlaps(the_slot.rect)
        ),
        key=lambda other: other.rect.y,
    )
    pieces: list[Rect] = []
    cursor = the_slot.rect.y
    for band in bands:
        top = max(the_slot.rect.y, band.rect.y)
        bottom = min(the_slot.rect.bottom, band.rect.bottom)
        if bottom - top <= EPS:
            continue
        if top - cursor > EPS:
            pieces.append(Rect(the_slot.rect.x, cursor, the_slot.rect.w, top - cursor))
        cursor = max(cursor, bottom)
    if the_slot.rect.bottom - cursor > EPS:
        pieces.append(Rect(the_slot.rect.x, cursor, the_slot.rect.w, the_slot.rect.bottom - cursor))
    return tuple(pieces)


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
        # the sentence names no path of the machine (L-f of the third review)
        return None, TemplateProblem(
            "unreadable_json",
            _where(path),
            "$",
            f"the file cannot be read ({error.strerror or type(error).__name__})",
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


def cover_shares(
    window_w: float, window_h: float, slot_w: float, slot_h: float, source_aspect: float
) -> tuple[float, float, float]:
    """What a ``cover`` window keeps of its source when the WHOLE source has
    the given aspect (K3, review v3 M2): the share of the window's width,
    of the window's height, and -- the window being a fraction of the
    source -- the share of the source one page keeps. Computed, never
    typed: the window's region of the source has the aspect
    (window_w/window_h) * source_aspect, and cover fills it into the slot's
    aspect by cropping the shorter relative side. At the window's implied
    aspect there is no crop and the shares answer what the evidence README
    records for the panorama."""
    slot_aspect = slot_w / slot_h
    region_aspect = (window_w / window_h) * source_aspect
    if region_aspect >= slot_aspect:
        width_share, height_share = slot_aspect / region_aspect, 1.0
    else:
        width_share, height_share = 1.0, region_aspect / slot_aspect
    return width_share, height_share, window_w * width_share * window_h * height_share


def _slot(slot: dict) -> Slot:
    rect = Rect(*(float(value) for value in slot["rect_mm"]))
    window = slot.get("source_window")
    return Slot(
        id=slot["id"],
        rect=rect,
        # an owned slot declares no pairs: the schema refuses them beside a label
        pairs=tuple((pair[0], pair[1]) for pair in slot.get("accepted_pairs", ())),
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
                    word=(
                        MappingProxyType(dict(decor["word"])) if "word" in decor else None
                    ),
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


def _inside(rect: Rect, box: Rect) -> bool:
    """Whether the rectangle lies wholly inside the box, its edges allowed
    to touch the box's."""
    return (
        rect.x >= box.x - EPS
        and rect.y >= box.y - EPS
        and rect.right <= box.right + EPS
        and rect.bottom <= box.bottom + EPS
    )


# The clearance a slot wholly inside a frame's box keeps from every edge of
# the box (K1, J3's clearance): the frame is the one decoration drawn AROUND
# content, and its ink leaves 0.45 mm to the inner line by this measure.
FRAME_CLEARANCE_MM = 3.2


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
            # the frame is the one decoration drawn AROUND content (K1): a
            # slot wholly inside its box keeps at least the clearance from
            # every edge -- less is refused; a slot that crosses the box's
            # edge is refused as any decoration is below; a slot wholly
            # outside it is free. No other type gets the exception.
            if decoration.decor_type == "D03" and _inside(slot.rect, decoration.rect):
                box = decoration.rect
                clearance = min(
                    slot.rect.x - box.x,
                    box.right - slot.rect.right,
                    slot.rect.y - box.y,
                    box.bottom - slot.rect.bottom,
                )
                if clearance < FRAME_CLEARANCE_MM - EPS:
                    refuse(
                        "frame_too_tight",
                        where,
                        f"the slot {slot.id!r} keeps {clearance:.1f} mm of the frame "
                        f"{decoration.id!r}, less than {FRAME_CLEARANCE_MM:g}",
                    )
                continue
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
    found: TemplateRecord, path: Path, style_tokens: dict[str, Style]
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

    # Every subject edge that runs from one memory group into another would
    # carry one memory scope into a second story, and two memories would
    # print as one (N4 of the third review: the two bindings may sit on two
    # slots, so the rule tests every edge, not the slots that carry both
    # bindings). A slot outside any memory group is on no edge.
    memory_roots = {
        root_of(parent, slot.id)
        for page in found.pages
        for slot in page.slots
        if slot.same_memory_as is not None
    }

    def group_of(slot_id: str) -> str | None:
        root = root_of(parent, slot_id)
        return root if root in memory_roots else None

    for page in found.pages:
        for index, slot in enumerate(page.slots):
            if slot.same_subject_as is None:
                continue
            if slot.same_subject_as == slot.id or slot.same_subject_as not in parent:
                continue  # the dangling-target codes name those
            mine = group_of(slot.id)
            theirs = group_of(slot.same_subject_as)
            if mine is not None and theirs is not None and mine != theirs:
                refuse(
                    "memory_subject_conflict",
                    f"$.pages[{page.index}].slots[{index}]",
                    f"the subject binding of {slot.id!r} runs from one memory scope "
                    f"into another: two scopes",
                )

    # A slot id lives once per template: twice on one page, or on two pages
    # of one template, is the same refusal (found by the second review, L2).
    pages_of_id: dict[str, list[int]] = {}
    for page in found.pages:
        for slot in page.slots:
            pages_of_id.setdefault(slot.id, []).append(page.index)
    # The generated slots an owned (labelled) slot sits over, by its id: the
    # closure of a variant runs both ways through them (N2, L-j).
    label_hosts: dict[str, tuple[str, ...]] = {}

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

            # A labelled slot is the template's own (N2): it carries no fit
            # and no dpi (those name a raster or a vector slot, and the
            # schema already refuses pairs beside a label), it sits only
            # over a generated slot, and its words must sit in it, both
            # languages of them, measured like any text.
            if slot.owned:
                if slot.fit is not None or slot.min_dpi is not None:
                    refuse(
                        "label_not_text",
                        at,
                        f"the slot {slot.id!r} carries a label and names a fit or a dpi: "
                        "it is a raster or vector slot, no carrier of the template's words",
                    )
                else:
                    overlapping = [
                        other
                        for other in page.slots
                        if other is not slot and other.rect.overlaps(slot.rect)
                    ]
                    hosts = tuple(other.id for other in overlapping if _is_generated(other))
                    strangers = [other.id for other in overlapping if not _is_generated(other)]
                    # the label rule holds per variant (the merge ruling MG2;
                    # ADR-0053): with declared variants the strangers are
                    # judged among the slots of the VARIANTS that carry the
                    # label -- a slot that is only an alternate on the page
                    # (S08's `context` against `scene`) is no stranger. The
                    # page where no variant is declared is the one implicit
                    # variant, so the check stays here for it; a label over
                    # nothing generated at all is refused either way.
                    if not found.variants and (strangers or not hosts):
                        refuse(
                            "label_not_over_generated",
                            at,
                            f"the owned slot {slot.id!r} sits over "
                            + (
                                f"{strangers[0]!r}, which is not generated"
                                if strangers
                                else "nothing generated"
                            ),
                        )
                    elif not hosts:
                        refuse(
                            "label_not_over_generated",
                            at,
                            f"the owned slot {slot.id!r} sits over nothing generated",
                        )
                    label_hosts[slot.id] = hosts
                    if slot.style is not None and slot.style in style_tokens:
                        style = style_tokens[slot.style]
                        spec = capacity.TextSpec(
                            width_mm=slot.rect.w,
                            height_mm=slot.rect.h,
                            font_file=style.file,
                            size_pt=style.pt,
                            leading_pt=style.leading,
                        )
                        for language, words in slot.label.items():
                            sits, reason = capacity.fits(spec, words)
                            if not sits:
                                refuse(
                                    "label_does_not_fit",
                                    f"{at}.label.{language}",
                                    f"the {language} label of {slot.id!r} "
                                    f"does not sit in the slot ({reason})",
                                )
            for role in slot.same_subject_roles:
                if not slot.takes_role(role):
                    refuse(
                        "bad_binding_role",
                        f"{at}.same_subject_roles",
                        f"{role!r} is no role the slot {slot.id!r} accepts",
                    )

            # A member of a slot names its kind: a style belongs to a text
            # slot and a dpi to a raster one, and a member of the wrong kind
            # is a lie the plan would believe (L-k of the third review). A
            # slot whose kind is not one clean kind is already condemned by
            # its own code, and is named no further here.
            if slot.style is not None and not slot.owned and (slot.is_raster or slot.is_vector):
                refuse(
                    "wrong_kind_member",
                    f"{at}.style",
                    f"the slot {slot.id!r} is no text slot and carries a style",
                )
            if (
                slot.min_dpi is not None
                and not slot.owned
                and not slot.is_raster
                and (slot.is_text or slot.is_vector)
            ):
                refuse(
                    "wrong_kind_member",
                    f"{at}.min_dpi",
                    f"the slot {slot.id!r} is no raster slot and carries a min_dpi",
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
                            f"same_asset_as names {target!r}, which carries no source_window",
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
                    f"the rule {decoration.id!r} names no decoration type and authors no z_index",
                )
            if decoration.decor_type is not None and decoration.decor_type not in DECOR_TYPES:
                refuse(
                    "bad_decor_type",
                    f"{at}.decor_type",
                    f"{decoration.decor_type!r} is no decoration type of the catalogue",
                )
            # The stamp's word is the template's own (PR-21's final catalogue):
            # the stamp draws it verbatim, draws nothing without one, and is
            # never dated -- so the loader demands it on a stamp, refuses it on
            # any other decoration, and refuses a dated word before the
            # matcher ever asks the package to draw.
            if decoration.decor_type == "D05":
                if not decoration.word:
                    refuse(
                        "stamp_without_word",
                        at,
                        f"the stamp {decoration.id!r} carries no word: the stamp draws "
                        "its template's word, per language, or nothing at all",
                    )
                elif any(
                    any(character.isdigit() for character in words)
                    for words in decoration.word.values()
                ):
                    refuse(
                        "stamp_dated",
                        at,
                        f"the word of the stamp {decoration.id!r} holds a digit: "
                        "a stamp is never dated",
                    )
            elif decoration.word is not None:
                refuse(
                    "decor_word_refused",
                    at,
                    f"the decoration {decoration.id!r} carries a word, but no stamp "
                    "(D05) draws one",
                )
            # the kind and the type name one drawing together (K7 5): a kind
            # that disagrees with the type is a lie the matcher would draw
            if (
                decoration.decor_type in DECOR_TYPES
                and KIND_DECOR_TYPES.get(decoration.kind) != decoration.decor_type
            ):
                refuse(
                    "bad_decor_kind",
                    f"{at}.kind",
                    f"the decor slot {decoration.id!r} names the kind {decoration.kind!r} "
                    f"beside {decoration.decor_type!r}, which draws as "
                    f"{KIND_DECOR_TYPES.get(decoration.kind, 'no family of the catalogue')!r}",
                )
            if rect.w < -EPS or rect.h < -EPS or (rect.w <= EPS and rect.h <= EPS):
                refuse("bad_decor_rect", f"{at}.rect_mm", "the decoration has no extent")
                continue
            # a decoration is an authored BOX (K1): a typed decor slot needs
            # both extents above zero -- the drawing feeds on the box's size
            # and the placement refuses a zero extent. An UNTYPED rule, the
            # furniture of a page at its authored z, may still be a line.
            if decoration.decor_type is not None and (rect.w <= EPS or rect.h <= EPS):
                refuse(
                    "decor_needs_box",
                    at,
                    f"the decor slot {decoration.id!r} of {decoration.decor_type} is a line: "
                    "a typed decoration is drawn in a box and authors one",
                )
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
            if not variant.slots:
                # found by the third review (L-i), decided by the merge
                # ruling MG1: an empty variant is the padding family's
                # alone -- P04's `padding` choice is a page that selects
                # nothing by design; on any content template it is refused
                if found.family != PADDING_FAMILY:
                    refuse(
                        "empty_variant",
                        variant_at,
                        f"the variant {variant.id!r} carries no slot",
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
                    # An owned slot runs its own closure, both ways (N2, L-j):
                    # wherever the variant carries the generated slot a label
                    # sits over, the label is there, and a label is never
                    # carried without the slot it labels.
                    if slot.owned:
                        continue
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
                for slot in page.slots:
                    if not slot.owned or slot.id not in label_hosts:
                        continue
                    hosts = label_hosts[slot.id]
                    if slot.id in chosen:
                        for host in hosts:
                            if host not in chosen:
                                refuse(
                                    "variant_dangling_target",
                                    variant_at,
                                    f"the variant {variant.id!r} carries the label "
                                    f"{slot.id!r} without the generated slot {host!r} it labels",
                                )
                        # the label rule per variant (the merge ruling MG2):
                        # the strangers are the non-generated slots of THIS
                        # variant, never the page's other alternates
                        strangers = [
                            other.id
                            for other in page.slots
                            if other.id in chosen
                            and other is not slot
                            and other.rect.overlaps(slot.rect)
                            and not _is_generated(other)
                        ]
                        if strangers:
                            refuse(
                                "label_not_over_generated",
                                variant_at,
                                f"the variant {variant.id!r} carries the label "
                                f"{slot.id!r} over {strangers[0]!r}, which is not generated",
                            )
                    elif any(host in chosen for host in hosts):
                        refuse(
                            "missing_required_slot",
                            variant_at,
                            f"the variant {variant.id!r} lacks the required label slot {slot.id!r}",
                        )
                selected = [slot for slot in page.slots if slot.id in chosen]
                _layout_problems(selected, page.decorations, variant_at, refuse)
                for slot in selected:
                    if slot.owned:
                        continue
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
    if document.get("version") != STYLES_VERSION:
        # read by nothing until now (L-k of the third review): the table the
        # documents are set against is of this generation or of none
        problems.append(
            TemplateProblem(
                "bad_style_table",
                _where(path),
                "$.version",
                f"the style table is of version {document.get('version')!r}, "
                f"not {STYLES_VERSION!r}",
            )
        )
    table = document["styles"]
    # The shape of the table -- which tokens and which members of an entry
    # may exist at all -- is the JSON schema's question; the answer is a
    # ``schema_violation``. What the five members carry is this module's
    # question; the answer is one ``bad_style_entry`` per broken entry, and
    # a broken entry builds no Style. The paths are named from the file, so
    # an entry is $.styles.<token> (L-g of the third review).
    for error in sorted(
        _styles_shape().iter_errors(table), key=lambda item: list(item.absolute_path)
    ):
        where = "$.styles" + "".join(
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
    positive size and leading, and a colour. A boolean is no number here
    (L-g of the third review): ``pt: true`` is not a size."""
    return (
        isinstance(entry, dict)
        and all(isinstance(entry.get(name), str) for name in ("font", "file"))
        and isinstance(entry.get("color"), str)
        and entry["color"].startswith("#")
        and all(
            isinstance(entry.get(name), (int, float))
            and not isinstance(entry.get(name), bool)
            and entry[name] > 0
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


def _collect(
    paths: list[Path] | tuple[Path, ...] | None,
    styles_path: Path | None,
) -> tuple[list[TemplateProblem], dict[str, TemplateRecord], dict[str, Style]]:
    """One read of everything on the paths: the refusals, the records built
    on the way, and the style table -- what ``problems`` reports and what
    ``load`` holds, so a file is read once (Z8 of the fourth review)."""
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
    id_of_stem: dict[str, str] = {}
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
        id_of_stem[path.stem] = template.id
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
        collected.extend(_template_problems(template, path, table))
    if paths is None:
        # the packaged library is the whole book's palette: a file that fell
        # away stops the start, not a page that plans without it (L-k) --
        # the must-carry list is all twenty documents, not the golden ten
        # only (D1). A file that is there but was refused is named by its
        # own refusal; a file whose stem names one must-carry id while the
        # document inside carries another is a missing file with a false
        # name on it (Z3).
        seen_files = {path.stem for path in _template_paths(paths)}
        for template_id in MUST_CARRY_IDS:
            if template_id in seen_ids:
                continue
            if template_id not in seen_files:
                sentence = f"the packaged library carries no file for {template_id!r}"
            elif id_of_stem.get(template_id) not in (None, template_id):
                sentence = (
                    f"the file {template_id}.json of the packaged library carries "
                    f"{id_of_stem[template_id]!r}, not {template_id!r}"
                )
            else:
                continue
            collected.append(
                TemplateProblem("missing_template_file", TEMPLATES.name, "$", sentence)
            )
    return collected, seen_ids, table


def problems(
    paths: list[Path] | tuple[Path, ...] | None = None,
    styles_path: Path | None = None,
) -> tuple[TemplateProblem, ...]:
    """Every refusal of the library the paths hold; the packaged library when
    no path is given. The style table is read with it either way -- the
    packaged one unless ``styles_path`` names another: a token a slot names
    must exist there."""
    collected, _records, _table = _collect(paths, styles_path)
    return tuple(collected)


def load(
    paths: list[Path] | tuple[Path, ...] | None = None,
    styles_path: Path | None = None,
) -> Library:
    """The library the paths hold, validated; ``LibraryError`` names every
    refusal. Called when the application starts: a library that does not
    validate does not start. The files are read once: the records
    ``problems`` built are the records the library holds."""
    found, records, table = _collect(paths, styles_path)
    if found:
        raise LibraryError(found)
    return Library(MappingProxyType(records), MappingProxyType(table))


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
    "GOLDEN_IDS",
    "KIND_DECOR_TYPES",
    "MUST_CARRY_IDS",
    "PAGE_MM",
    "PAGE_SIDES",
    "SCHEMA",
    "SECTION_TOKENS",
    "SERVICE_FAMILIES",
    "STYLES",
    "STYLES_SCHEMA",
    "STYLES_VERSION",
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
    "cover_shares",
    "free_area",
    "load",
    "problems",
    "styles",
    "template",
    "templates",
    "text_spec",
]
