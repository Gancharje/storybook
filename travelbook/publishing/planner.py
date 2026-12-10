"""The page planner: the whole book, in the order the plan fixed.

The matcher (PR-26) answers for one unit against one template choice; the
planner (PR-27) is the caller that owns the unit order, the page count and
the omissions (spec/01, spec/04 lines 34-39). It is a pure, offline
decision: the units go in the order the plan stored them -- nothing sorts
them again and nothing asks a model which template or rank a unit takes
("no LLM for layout", the card) -- and for every unit, in that order, it
asks the matcher about every template the library offers the unit's kind,
ranks the matched choices by ``matcher.ranked`` and takes the first that
the whole book allows:

* the pages so far plus the choice's own (a spread counts its two) stay
  inside the cap of the book with the service page reserved -- while the
  units are planned the cap is one page smaller, the colophon's, so a book
  whose units fill the cap is never blocked by the page that follows them;
  a choice that would cross it is passed over for a smaller one, and a book
  no choice can hold is blocked, with the numbers, never a page dropped
  ("if cap exceeded, report and request a bounded L5 replan", spec/04 line
  39);
* a choice's pages land on the side its template declares: a spread opens
  the fold between its pages, its first page must be a left-hand one -- an
  odd index -- and when the next index is even a padding page is added
  first, so a spread never starts on a right-hand page;
* a protected source -- the chosen hero, a protected story -- appears in
  the book exactly once: the unit whose plan carries it places it (L5's
  order says which unit that is), and any later choice that would place it
  again is passed over; a choice the book's exactness refuses is recorded
  as an omission of that choice, never as a loss of the content, and so is
  every candidate a later unit's pool loses because its subject was placed
  already;
* a ``search_limit`` -- the matcher's node cap, distinct from ``no_fit`` --
  passes the choice over too: the recovery of a bounded search is this
  planner's, and a unit whose every choice hit the cap is blocked with
  ``search_limit``, named apart from ``no_fit`` (AC18).

After the units: the service pages. P01 and P02 are the pages of the
opening and closing units (they declare those kinds and no other unit may
take them); the colophon (P03) prints once, after the last unit; the
padding page (P04) closes the book to an even number where the print
profile wants one. A plan without exactly one opening and one closing unit
is refused before anything is planned -- the opening and the closing are
physically included exactly once (spec/04 line 39), and "no duplicate
opening" is AC20's word.

What fails: a unit with content that no choice can place blocks the book
-- a candidate no layout takes is a story that must not vanish, and the
plan is blocked, honestly, with the reason ("mandatory failed item
blocks", AC18; "required fail blocks"). An optional unit with NO candidate
content is omitted: the omission is recorded, with the reason, and the
book continues without it ("optional failed scene -> literary", no content
no loss). While the plan is blocked nothing is produced: the caller reads
``blocked`` and schedules nothing (check first, pay second).

What is produced: only what a chosen placement asks for and no component
fills yet -- one order per candidate per layout, with the target pixels
computed from the slot's rect at its ``min_dpi`` and, through a
``source_window``, the whole source the slot's window cuts it from (the
"generate with aspect and resolution" of spec/04 line 37; "jobs only for
the chosen components", the card). A ready placement asks for nothing, and
so does a text or vector one: only a raster is produced.

The omissions say what the layout left out and why: the candidates no
choice took, the optional units no layout fit, the choices the book's
exactness or the cap refused. Nothing is lost silently.

The manifest (``BookPlan.as_manifest``) carries the page indices, the
template and variant of every page, the exact slots with their candidate
ids and fill metrics, the warnings, the omissions and the blocks, and two
hashes: of the inputs and of the manifest itself. The same inputs give the
same manifest and the same hashes in any process -- the plan is
reproducible from its recorded hash (AC18, "same input repeatability").
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field

from travelbook.artwork.capabilities import Profile
from travelbook.publishing import library, matcher

# The ordered alternatives a unit may try before it is called a failure
# (spec/04 line 38: "Try limited ordered alternatives (default 3 per unit)").
# One alternative is one ranked choice of one unit; the cap bounds the
# planner's own retries after a refusal of the book, never the matcher's
# search, which has its own node cap.
ALTERNATIVES_PER_UNIT = 3

# The dpi a raster slot is produced for when its own record names none (the
# loader demands ``min_dpi`` of every raster slot; the default is the print
# target of spec/04 line 42).
DEFAULT_DPI = 300.0

_MM_PER_INCH = 25.4

OPENING = "opening"
CLOSING = "closing"


class PlannerError(ValueError):
    """An input the planner refuses: no unit, a duplicated opening or
    closing, a cap under one page."""


@dataclass(frozen=True, slots=True)
class PlannedUnit:
    """One narrative unit as the planner takes it: the matcher's unit, the
    candidates that may fill its slots, and the exactness keys that must
    appear in the book exactly once. A key is the candidate's subject (the
    hero photo of two requests is one hero) or, when it names none, the
    candidate's id; every protected candidate carries its key."""

    unit: matcher.Unit
    candidates: tuple[matcher.Candidate, ...]
    exact: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        keys = self.exact_keys
        outside = sorted(self.exact - keys)
        if outside:
            raise PlannerError(
                f"the unit {self.unit.id!r} names {outside[0]!r} exact, but carries no "
                "such candidate"
            )

    @property
    def exact_keys(self) -> frozenset[str]:
        """The keys that must appear once: the subjects of the protected
        candidates (a hero is its photo, whatever names it), the ids of the
        protected candidates that name no subject, and what the caller added."""
        keys = {exact_key(candidate) for candidate in self.candidates if candidate.protected}
        return frozenset(keys | set(self.exact))


def exact_key(candidate: matcher.Candidate) -> str:
    """The book-wide identity of a candidate: its subject (two requests of
    one photo are one hero), else its id."""
    return candidate.subject or candidate.id


@dataclass(frozen=True, slots=True)
class UnitPlan:
    """The chosen layout of one unit: the template and its variant, the
    index of the unit's first physical page, the placements the matcher
    made (the slot ids, the candidate ids, the fill metrics), the
    candidates the choice did not take, the matcher's own warnings, and the
    decorations the template owns."""

    unit_id: str
    template_id: str
    variant_id: str
    page_count: int
    page_index: int
    placements: tuple[matcher.Placement, ...]
    unused: tuple[str, ...]
    warnings: tuple[matcher.MatchWarning, ...]
    decorations: tuple[matcher.DecorFill, ...]


@dataclass(frozen=True, slots=True)
class BookPage:
    """One physical page of the book: its index, the template that prints
    it, and what it carries -- a unit's page, the colophon, or the padding
    that closes the book to an even count."""

    index: int
    template_id: str
    variant_id: str
    unit_id: str | None
    role: str  # "unit" | "service" | "padding"


@dataclass(frozen=True, slots=True)
class Omission:
    """One thing the layout left out, with the reason: ``ref`` is the
    candidate id, the unit id, or a template/variant choice."""

    ref: str
    reason: str


@dataclass(frozen=True, slots=True)
class Block:
    """One failure the book cannot build past: a required unit whose every
    choice failed, a cap no choice stays under, a missing opening or
    closing, a production order the door refused. ``reason`` is stable:
    ``no_fit`` (the search found no layout), ``search_limit`` (the node cap
    stopped it, named apart from no fit), ``book_refused`` (layouts existed,
    the book's own rules refused each), ``book_cap``, ``opening_missing``,
    ``closing_missing``, ``protected_missing`` (the layout's caller recorded
    a protected reference no candidate carries), ``produce_refused`` (the
    layout's caller recorded a production the artwork's door would not
    take)."""

    unit_id: str | None
    reason: str
    detail: str


@dataclass(frozen=True, slots=True)
class ProduceOrder:
    """One production the chosen layout asks for: the candidate that fills
    the slot is not ready, and its component must be made -- at the target
    pixels the slot's rect and its ``min_dpi`` give."""

    unit_id: str
    template_id: str
    variant_id: str
    slot_id: str
    page_index: int
    candidate_id: str
    component_type: str
    width_px: int
    height_px: int


@dataclass(frozen=True, slots=True)
class BookPlan:
    """The whole book as it was planned: the unit layouts in the plan's
    order, the physical pages, the omissions, the blocks, the production
    orders, and the counts. ``blocked`` is False only when every required
    unit placed, the cap holds, and the opening and the closing are in."""

    layouts: tuple[UnitPlan, ...]
    pages: tuple[BookPage, ...]
    omissions: tuple[Omission, ...]
    blocks: tuple[Block, ...]
    produce: tuple[ProduceOrder, ...]
    input_hash: str
    cap: int
    even_pages: bool

    @property
    def page_count(self) -> int:
        """The physical pages the plan makes: a spread counts its two."""
        return len(self.pages)

    @property
    def blocked(self) -> bool:
        """Whether the book cannot be built as planned: nothing is produced
        for a blocked plan (check first, pay second)."""
        return bool(self.blocks)

    def as_manifest(self) -> dict:
        """The manifest of the plan: page indices, template, exact slots,
        source ids, warnings, hashes (spec/04 line 39). Deterministic: the
        same plan gives the same mapping and the same hash."""
        manifest = {
            "version": "1",
            "input_hash": self.input_hash,
            "page_count": self.page_count,
            "cap": self.cap,
            "even_pages": self.even_pages,
            "blocked": self.blocked,
            "pages": [
                {
                    "index": page.index,
                    "template": page.template_id,
                    "variant": page.variant_id,
                    "unit": page.unit_id,
                    "role": page.role,
                }
                for page in self.pages
            ],
            "layouts": [
                {
                    "unit": layout.unit_id,
                    "template": layout.template_id,
                    "variant": layout.variant_id,
                    "page_index": layout.page_index,
                    "placements": [
                        {
                            "slot": placement.slot_id,
                            "page": placement.page,
                            "candidate": placement.candidate_id,
                            "ready": placement.ready,
                            "window": list(placement.window) if placement.window else None,
                            "ppi": placement.ppi,
                            "cut": list(placement.cut) if placement.cut else None,
                        }
                        for placement in layout.placements
                    ],
                    "decorations": [
                        {
                            "decoration": decoration.decoration_id,
                            "page": decoration.page,
                            "type": decoration.decor_type,
                            "z": decoration.z,
                            "placed": decoration.placed,
                        }
                        for decoration in layout.decorations
                    ],
                }
                for layout in self.layouts
            ],
            "produce": [
                {
                    "unit": order.unit_id,
                    "template": order.template_id,
                    "variant": order.variant_id,
                    "slot": order.slot_id,
                    "page": order.page_index,
                    "candidate": order.candidate_id,
                    "type": order.component_type,
                    "target_px": [order.width_px, order.height_px],
                }
                for order in self.produce
            ],
            "omissions": [
                {"ref": omission.ref, "reason": omission.reason} for omission in self.omissions
            ],
            "blocks": [
                {"unit": block.unit_id, "reason": block.reason, "detail": block.detail}
                for block in self.blocks
            ],
            "warnings": [
                {
                    "unit": layout.unit_id,
                    "slot": warning.slot_id,
                    "kind": warning.kind,
                    "ppi": warning.ppi,
                }
                for layout in self.layouts
                for warning in layout.warnings
            ],
        }
        manifest["manifest_hash"] = _hash_of(manifest)
        return manifest


def _hash_of(payload) -> str:
    """The SHA-256 of the canonical JSON of a payload: keys sorted, UTF-8,
    no spaces (the logical key's own hash, ``jobs.services.input_hash``)."""
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()


def input_hash(
    units: tuple[PlannedUnit, ...] | list[PlannedUnit],
    *,
    cap: int,
    even_pages: bool,
    profile: Profile,
    service_template: str = "P03",
    padding_template: str = "P04",
    max_match_nodes: int = matcher.MAX_MATCH_NODES,
    library_version: str = library.VERSION,
    styles_version: str = library.STYLES_VERSION,
) -> str:
    """The SHA-256 of what the plan was made from: the units, their
    candidates, the cap, the even-pages switch, the availability profile,
    the matcher's node cap, the service and padding templates and the
    versions of the library and the style table -- every parameter of
    ``plan_book``, so a change of any of them is a different plan. The same
    inputs name the same hash."""
    payload = {
        "library_version": library_version,
        "styles_version": styles_version,
        "cap": cap,
        "even_pages": even_pages,
        "profile": profile.as_json(),
        "service_template": service_template,
        "padding_template": padding_template,
        "max_match_nodes": max_match_nodes,
        "units": [
            {
                "id": planned.unit.id,
                "kind": planned.unit.kind,
                "script": planned.unit.script,
                "must_use": list(planned.unit.must_use),
                "preference": list(planned.unit.preference),
                "exact": sorted(planned.exact),
                "candidates": [_candidate_payload(candidate) for candidate in planned.candidates],
            }
            for planned in units
        ],
    }
    return _hash_of(payload)


def _candidate_payload(candidate: matcher.Candidate) -> dict:
    return {
        "id": candidate.id,
        "type": candidate.type,
        "role": candidate.role,
        "subject": candidate.subject,
        "scope": candidate.scope,
        "story": candidate.story,
        "ready": candidate.ready,
        "priority": candidate.priority,
        "protected": candidate.protected,
        "width_px": candidate.width_px,
        "height_px": candidate.height_px,
        "text": candidate.text,
        "subject_boxes": [list(box) for box in candidate.subject_boxes],
    }


@dataclass(slots=True)
class _Counting:
    """The book's state while the units are planned: the pages made, the
    protected sources already placed, the history of the choices."""

    pages: list[BookPage] = field(default_factory=list)
    used_exact: set[str] = field(default_factory=set)
    history: list[str] = field(default_factory=list)

    @property
    def page_count(self) -> int:
        return len(self.pages)

    def template_of(self, result: matcher.MatchResult) -> library.TemplateRecord | None:
        return library.templates().get(result.template_id)


def plan_book(
    units: tuple[PlannedUnit, ...] | list[PlannedUnit],
    *,
    cap: int,
    profile: Profile,
    even_pages: bool = True,
    service_template: str = "P03",
    padding_template: str = "P04",
    max_match_nodes: int = matcher.MAX_MATCH_NODES,
) -> BookPlan:
    """Plan the whole book: the units in the given order, then the service
    and the padding. See the module docstring for the rules."""
    if cap < 1:
        raise PlannerError("the cap of the book is at least one page")
    if not units:
        raise PlannerError("a book is planned from at least one unit")
    openings = [planned for planned in units if planned.unit.kind == OPENING]
    closings = [planned for planned in units if planned.unit.kind == CLOSING]
    blocks: list[Block] = []
    if len(openings) != 1:
        blocks.append(Block(None, "opening_missing", f"{len(openings)} units of the opening kind"))
    if len(closings) != 1:
        blocks.append(Block(None, "closing_missing", f"{len(closings)} units of the closing kind"))

    digest = input_hash(
        units,
        cap=cap,
        even_pages=even_pages,
        profile=profile,
        service_template=service_template,
        padding_template=padding_template,
        max_match_nodes=max_match_nodes,
    )
    omissions: list[Omission] = []
    layouts: list[UnitPlan] = []
    produce: list[ProduceOrder] = []
    state = _Counting()
    templates = library.templates()

    for planned in units:
        # The heroes the book already placed are out of every later unit's
        # pool: a protected source appears in the book exactly once (spec/04
        # line 36), and the matcher of the later unit chooses among what is
        # still free -- never the taken hero again. Each candidate the pool
        # loses is recorded as an omission, with the key that took it:
        # nothing is lost silently (spec/01). A must-use that is gone is no
        # candidate of this unit any more: the unit is required (its plan
        # carries it) and the book is blocked, with the name.
        for candidate in planned.candidates:
            key = exact_key(candidate)
            if key in state.used_exact:
                omissions.append(Omission(candidate.id, f"exact_used_elsewhere:{key}"))
        available = tuple(
            candidate
            for candidate in planned.candidates
            if exact_key(candidate) not in state.used_exact
        )
        missing = sorted(set(planned.unit.must_use) - {candidate.id for candidate in available})
        if missing:
            blocks.append(
                Block(
                    planned.unit.id,
                    "exact_used_elsewhere",
                    f"must-use {missing[0]} the book already placed in another unit",
                )
            )
            continue
        found = _plan_unit(
            planned,
            candidates=available,
            state=state,
            cap=cap,
            profile=profile,
            templates=templates,
            omissions=omissions,
            max_match_nodes=max_match_nodes,
            padding_template=padding_template,
        )
        if isinstance(found, Block):
            if planned.candidates:
                # A unit with content no choice can place blocks the book:
                # what exists must not vanish, whatever the plan marked
                # required (AC18; "required fail blocks"). The units after
                # it are still planned, so the omissions and the numbers of
                # the replan are complete, but the plan stays blocked.
                blocks.append(found)
                continue
            # An optional unit with no candidate content is omitted -- its
            # omission is recorded, with the reason -- and the book
            # continues without it (AC18; "optional failed scene ->
            # literary", no content no loss).
            omissions.append(Omission(planned.unit.id, f"unit_omitted:{found.reason}"))
            continue
        layout = found
        layouts.append(layout)
        state.history.append(layout.template_id)
        state.pages.extend(_pages_of(layout, planned.unit.id, len(state.pages)))
        ordered: set[str] = set()
        for placement in layout.placements:
            candidate = _candidate_of(planned, placement.candidate_id)
            if candidate is not None and exact_key(candidate) in planned.exact_keys:
                state.used_exact.add(exact_key(candidate))
            if not placement.ready and candidate is not None and candidate.id not in ordered:
                # One component through several windows of one layout is ONE
                # production (P05's panorama is one source the windows cut),
                # and a text or vector placement is never produced at all.
                ordered.add(candidate.id)
                if library.slot_kind(candidate.type) == "raster":
                    produce.append(_order_for(planned, layout, placement, candidate))
        for candidate_id in layout.unused:
            omissions.append(Omission(candidate_id, "unused:no_choice_took_it"))

    if not blocks:
        # The opening and the closing are physically included exactly once
        # (spec/04 line 39): a unit of the kind that placed nothing leaves
        # the book without its page, and that is a block, not a silent gap.
        placed_kinds = {
            templates[layout.template_id].kinds[0] if templates[layout.template_id].kinds else ""
            for layout in layouts
        }
        if openings and OPENING not in placed_kinds:
            blocks.append(Block(openings[0].unit.id, "opening_missing", "no layout placed it"))
        if closings and CLOSING not in placed_kinds:
            blocks.append(Block(closings[0].unit.id, "closing_missing", "no layout placed it"))
    if not blocks:
        _append_service(state, templates, service_template, padding_template, even_pages, cap)
        if state.page_count > cap:
            blocks.append(
                Block(
                    None,
                    "book_cap",
                    f"{state.page_count} pages against the cap of {cap}",
                )
            )

    return BookPlan(
        layouts=tuple(layouts),
        pages=tuple(state.pages),
        omissions=tuple(omissions),
        blocks=tuple(blocks),
        produce=tuple(produce),
        input_hash=digest,
        cap=cap,
        even_pages=even_pages,
    )


def _candidate_of(planned: PlannedUnit, candidate_id: str) -> matcher.Candidate | None:
    for candidate in planned.candidates:
        if candidate.id == candidate_id:
            return candidate
    return None


def _plan_unit(
    planned: PlannedUnit,
    *,
    candidates: tuple[matcher.Candidate, ...],
    state: _Counting,
    cap: int,
    profile: Profile,
    templates: Mapping[str, library.TemplateRecord],
    omissions: list[Omission],
    max_match_nodes: int,
    padding_template: str,
) -> UnitPlan | Block:
    """One unit's layout: every template its kind allows, ranked, and the
    first ranked choice the whole book allows -- the cap with the service
    page reserved (while the units are planned the cap is one page smaller,
    the colophon's; spec/04 line 39: the book's own pages are included
    exactly once), the page side of a choice (a spread opens the fold
    between its pages, its first page a left-hand one -- an odd index -- and
    a padding page is added when the next index is even), and the exact-once
    sources already placed."""
    unit = planned.unit
    allowed = [
        record
        for record in templates.values()
        if unit.kind in record.kinds and record.family not in library.SERVICE_FAMILIES
    ]
    results: list[matcher.MatchResult] = []
    for record in allowed:
        results.extend(
            matcher.match_unit(
                unit,
                record,
                candidates,
                profile=profile,
                max_match_nodes=max_match_nodes,
            )
        )
    ranked = matcher.ranked(
        results,
        history=tuple(state.history),
        preference=unit.preference,
        templates=templates,
    )
    if not ranked:
        reasons = sorted({result.reason or "unknown" for result in results if result.reason})
        limits = any(result.status == matcher.SEARCH_LIMIT for result in results)
        reason = (
            "search_limit" if limits else ("no_fit:" + ",".join(reasons) if reasons else "no_fit")
        )
        return Block(unit.id, reason, f"{len(results)} choices of {len(allowed)} templates")
    cap_refusals = 0
    for result in ranked:
        record = templates[result.template_id]
        pages = record.page_count
        # A spread starts on an odd index -- its first page must be a
        # left-hand one; when the count stands even, the page at it is a
        # right-hand one, and the padding page is put there first so the
        # spread's own first page is odd again.
        pad = 1 if record.page_side == "spread" and state.page_count % 2 == 0 else 0
        if state.page_count + pad + pages > cap - 1:
            cap_refusals += 1
            omissions.append(
                Omission(
                    f"{result.template_id}.{result.variant_id}",
                    f"book_cap:{state.page_count}+{pad + pages}>{cap - 1}",
                )
            )
            continue  # the service page is reserved; a smaller choice may hold
        placed_ids = {
            exact_key(candidate)
            for placement in result.placements
            if (candidate := _candidate_of(planned, placement.candidate_id)) is not None
        }
        reused = sorted(placed_ids & state.used_exact)
        if reused:
            omissions.append(
                Omission(
                    f"{result.template_id}.{result.variant_id}",
                    f"exact_used_elsewhere:{reused[0]}",
                )
            )
            continue  # the hero of another unit is not placed twice
        if pad:
            padding = templates.get(padding_template)
            if padding is not None:
                state.pages.append(
                    BookPage(
                        index=state.page_count,
                        template_id=padding.id,
                        variant_id=padding.variant_ids()[0],
                        unit_id=None,
                        role="padding",
                    )
                )
        return UnitPlan(
            unit_id=unit.id,
            template_id=result.template_id,
            variant_id=result.variant_id,
            page_count=pages,
            page_index=state.page_count,
            placements=result.placements,
            unused=result.unused,
            warnings=result.warnings,
            decorations=result.decorations,
        )
    if cap_refusals == len(ranked):
        # The race is the cap: every ranked choice crossed the one page the
        # service page reserves. The block says so, with the numbers -- a
        # ``book_refused`` would hide which rule refused each.
        return Block(
            unit.id,
            "book_cap",
            f"every ranked choice crossed the units' {cap - 1} pages of the book",
        )
    return Block(
        unit.id,
        "book_refused",
        f"every ranked choice refused by the book ({len(ranked)} walked)",
    )


def _pages_of(layout: UnitPlan, unit_id: str, first_index: int) -> list[BookPage]:
    """The physical pages of one layout, from its first index."""
    record = library.templates()[layout.template_id]
    return [
        BookPage(
            index=first_index + offset,
            template_id=layout.template_id,
            variant_id=layout.variant_id,
            unit_id=unit_id,
            role="unit",
        )
        for offset in range(max(layout.page_count, record.page_count))
    ]


def _append_service(
    state: _Counting,
    templates: Mapping[str, library.TemplateRecord],
    service_template: str,
    padding_template: str,
    even_pages: bool,
    cap: int,
) -> None:
    """The colophon once -- it is included exactly once (spec/04 line 39),
    whether or not the cap has room: a book whose pages leave none for it
    is over the cap and is blocked below -- then the padding that closes
    the book to an even count where the print profile wants one."""
    service = templates.get(service_template)
    if service is not None:
        variant = service.variant_ids()[0]
        state.pages.append(
            BookPage(
                index=state.page_count,
                template_id=service.id,
                variant_id=variant,
                unit_id=None,
                role="service",
            )
        )
    if even_pages and state.page_count % 2 == 1:
        padding = templates.get(padding_template)
        if padding is not None and state.page_count < cap:
            variant = padding.variant_ids()[0]
            state.pages.append(
                BookPage(
                    index=state.page_count,
                    template_id=padding.id,
                    variant_id=variant,
                    unit_id=None,
                    role="padding",
                )
            )


def _order_for(
    planned: PlannedUnit,
    layout: UnitPlan,
    placement: matcher.Placement,
    candidate: matcher.Candidate,
) -> ProduceOrder:
    """The production order of one not-ready raster placement: the slot's
    rect at its ``min_dpi``, in whole pixels. A slot that shows a
    ``source_window`` of the source asks for the WHOLE source: the slot's
    pixels divided by the window's shares (two windows on one panorama are
    cut from one file, never two)."""
    record = library.templates()[layout.template_id]
    slot = record.find_slot(placement.slot_id)
    assert slot is not None  # the matcher only places slots the template has
    dpi = slot.min_dpi if slot.min_dpi is not None else DEFAULT_DPI
    width = int(-(-slot.rect.w * dpi / _MM_PER_INCH // 1))
    height = int(-(-slot.rect.h * dpi / _MM_PER_INCH // 1))
    if slot.source_window is not None:
        _, _, window_w, window_h = slot.source_window
        if window_w and window_w != 1:
            width = int(-(-width / window_w // 1))
        if window_h and window_h != 1:
            height = int(-(-height / window_h // 1))
    return ProduceOrder(
        unit_id=planned.unit.id,
        template_id=layout.template_id,
        variant_id=layout.variant_id,
        slot_id=placement.slot_id,
        page_index=layout.page_index + _page_of_slot(record, placement.slot_id),
        candidate_id=candidate.id,
        component_type=candidate.type,
        width_px=width,
        height_px=height,
    )


def _page_of_slot(record: library.TemplateRecord, slot_id: str) -> int:
    for page in record.pages:
        if record.slot(slot_id, page=page.index) is not None:
            return page.index
    return 0


__all__ = [
    "ALTERNATIVES_PER_UNIT",
    "CLOSING",
    "DEFAULT_DPI",
    "OPENING",
    "Block",
    "BookPage",
    "BookPlan",
    "Omission",
    "PlannedUnit",
    "PlannerError",
    "ProduceOrder",
    "UnitPlan",
    "exact_key",
    "input_hash",
    "plan_book",
]
