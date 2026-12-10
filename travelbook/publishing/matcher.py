"""The deterministic slot matcher: one narrative unit against one template choice.

The matcher is a pure, offline decision (PR-26): given one unit, one template,
one variant of it and the candidates that may fill the unit's slots, it decides
an assignment of every slot of the choice, or says why there is none. It never
makes a paid call, never writes a record and never chooses coordinates: the
rectangles it works with are the template's own, and the plan that orders units
and picks among the results is PR-27's.

The work, from spec/04 lines 34-38 and the rulings the lanes under this one
made (ADR-0048, ADR-0052, ADR-0053, ADR-0056):

* feasibility -- a candidate fills a slot when the slot accepts its exact
  (type, role) pair and the candidate is ``ready`` (a validated component
  exists) or its production has a producer in the availability profile (the
  seam of ADR-0048). The physical metrics hold too: a ready text is measured
  with the pinned fonts -- ReportLab's own ``TTFont`` objects built on the
  pinned files (``stringWidth``), never ``registerFont``/``getFont`` and never
  a substitute face; a missing font is the named ``capacity.FontMissing``,
  never a fallback. A ready raster is checked against its type's aspect range;
  its resolution is computed and warned about against the slot's ``min_dpi``
  (the hard gate is the proof's, PR-28); and a ``cover`` slot crops only where
  the crop keeps every subject box the candidate carries -- a crop that loses
  a subject is no fit, never a smaller image, and a text that does not fit is
  no fit at the slot's one size, never a shrunken one ("overflow no shrink",
the ruling R1 of PR-25). A ready callout (I05) carries its text -- a
    textless one, or one whose text is empty or blank, is refused at the
    candidate gate -- and the text is judged by
  the renderer's own estimate at the slot's size, two lines of 22 characters
  at the authored 100 x 24, and by the renderer's word rule beside it: a
  word longer than a line never fits (the renderer refuses a word it cannot
  lay, ``does_not_fit`` -- it checks its box since PR-25's catch-up,
  superseding the review's K7 6 there);
* links -- slots bound by ``same_subject_as`` carry one subject, one scope and
  one story (the comparison the specification asks of a caption: subject AND
  scope/story), ``same_scope_as`` one scope, ``same_memory_as`` one story, and
  ``same_asset_as`` one component seen through authored windows: the windows
  of one spread are ONE use of the asset, counted once, never two candidates.
  The panorama's covering choice (windows that cover the whole source) is
  admissible only for an asset whose centre is empty -- nothing of value in
  the fold strip, which is the gap between the windows of the disjoint
  sibling choice; the disjoint choice is admissible always and warns when it
  leaves a subject in the strip it does not show. Whether a candidate belongs
  to a unit's scope at all is not decided here: the caller assembles the
  candidates through the one subject rule of the interview app
  (``planning.subject_in_scope``); the matcher only compares the references
  the candidates carry;
* obligations -- every slot of the chosen variant is filled (a variant is a
  whole layout; there is no blank region), a slot that carries the template's
  own words (a ``label``) takes no component, and every ``must_use`` id of the
  unit is placed: a must-use leads the candidates of any slot it may fill,
  and the protected hero is used for its slot and nothing else takes it --
  after the must-uses, a protected candidate is tried first. A template
  that declares unit kinds takes no unit of another kind (P01
  ``opening``, P02 ``closing``, one unit of each, by kind; P03 and P04
  declare none), and on a spread no slot of the choice may reach into the
  14 mm of paper the binding eats on either side of the fold -- the zone is
  the template's own guarantee, the guard makes breaking it an honest
  ``no_fit``;
* the search is finite backtracking over the slots, ordered at every step by
  fewest remaining candidates (spec/04 line 36), bounded by
  ``max_match_nodes`` (default ``MAX_MATCH_NODES``, 50 000 per template
  choice). A search that exhausts without an assignment is ``no_fit``; one
    that hits the cap before it can say is ``search_limit`` -- the two are
    distinct outcomes and are reported apart. A template of the ``service``
    and ``padding`` families declares no unit kind and is skipped by family:
    the book's own pages are not matched to narrative units;
* the template-owned decorations are filled from ``artwork.decor``: every
  decoration that names a catalogue type resolves there, and its authored box
  goes through the package's own ``placement`` at the layer the loader
  already read from the catalogue -- the only z there is; the matcher authors
  no placement, no grouping, no canvas, and never asks content for a
  decoration (ADR-0056, fourth round; sixteen placements across the
  library).

Ranking (``ranked``) orders the matched results of one unit by the
specification's criteria, deterministic and free of subjective scoring: the
caller's ``preference`` keyword first (the plan's L5-authorized template ids
in order; the results carry no unit, so no field of one is read), then no
immediate repeat of the last template of the history, then the recent
occurrences of the template and of its family (the last ``recent`` entries),
then a density other than the last choice's, then the stable id -- and, within
one template, a covering panorama choice before a disjoint one, then the
declared variant order. The same inputs give the same order in any process:
nothing here reads a set or a dict in iteration order.

Nothing in this module decides semantic meaning, scores content or searches
coordinates (out of scope, per the card); the planner that calls it owns the
unit order, the page count and the omissions.
"""

from __future__ import annotations

import itertools
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path

from reportlab.pdfbase.ttfonts import TTFont

from travelbook.artwork.capabilities import Profile
from travelbook.artwork.capabilities import current as current_profile
from travelbook.artwork.decor import library as decor_library
from travelbook.artwork.decor.placement import placement as decor_placement
from travelbook.artwork.graphics import callout_budget
from travelbook.artwork.graphics.base import Refusal
from travelbook.artwork.graphics.base import Slot as ArtSlot
from travelbook.catalog import registry
from travelbook.catalog import rules as catalog_rules
from travelbook.publishing import capacity, library

MATCHED = "matched"
NO_FIT = "no_fit"
SEARCH_LIMIT = "search_limit"
SKIPPED = "skipped"
OUTCOMES = (MATCHED, NO_FIT, SEARCH_LIMIT, SKIPPED)

# The bound of one search (spec/04 line 36: "max_match_nodes, default 50k per
# template"); one node is one attempt to place a candidate into one slot or
# window group of the choice.
MAX_MATCH_NODES = 50_000
# How much of the history the ranking looks at for recent occurrences.
RECENT_WINDOW = 4
# ReportLab measures without kerning (ADR-0050); the matcher keeps the same
# discipline and adds this margin to every measured width, so a text it
# accepts cannot overflow the line the renderer kerns and draws.
MEASURE_SAFETY = 1.02
# How much of a text slot's height the contract of the candidate's type must
# be able to fill: one eighth. The top of the range the catalogue names for a
# bounded type (T01-T04, T06, T08-T10 in ``format_geometry``) times the line
# height of the slot's style, against the slot's height. The library's own
# honest minimum is the map edition's two meta lines at 21.6 % of their band
# (M01.map_only.edition); the defective pair the second review of PR-25
# recorded -- one T09 line in the 150 mm places band of M01.places_only --
# reaches 7.5 %. One eighth sits between them and refuses the defective pair
# with margin on both sides; the unbounded types (T02, T05, T07, whose
# contract names a budget, not a range) are never refused by it.
MIN_CONTRACT_FILL = 0.125

_MM_PER_PT = 25.4 / 72
_MM_PER_INCH = 25.4
_TOL = 1e-9
# The fraction coordinates of a subject box: x0, y0, x1, y1 of the source.
Box = tuple[float, float, float, float]
Window = tuple[float, float, float, float]
# The binding kinds and the fields of a candidate each compares.
_SUBJECT_FIELDS = ("subject", "scope", "story")
_SCOPE_FIELDS = ("scope",)
_MEMORY_FIELDS = ("story",)
_BINDING_KINDS = {
    "same_subject_as": "subject",
    "same_scope_as": "scope",
    "same_memory_as": "memory",
}
# The line range the catalogue's format_geometry names for a bounded text type.
_RANGE = re.compile(r"(\d+)\s*[–-]\s*(\d+)")
# What separates words in the matcher's own wrap: any whitespace but the
# no-break space, which belongs to its word -- the pinned measurer's rule.
_WORD_SEPARATOR = re.compile(r"[^\S\u00a0]+")


class MatcherError(ValueError):
    """An input the matcher refuses: ids twice, an unknown type or role, a
    unit kind or script the plan does not use."""


@dataclass(frozen=True, slots=True)
class Candidate:
    """One candidate of a unit: a request that may fill a slot, or the ready
    component the request already has.

    ``ready`` says a validated component exists; then a text candidate carries
    its ``text`` and a raster one its ``width_px``/``height_px``. A candidate
    that is not ready fills a slot only when its production has a producer in
    the availability profile the caller hands in. ``subject``, ``scope`` and
    ``story`` are the references the bindings compare (never judged for
    membership here). ``protected`` marks the exact hero and the protected
    sources: such a candidate is tried first everywhere it fits. ``subject_boxes``
    are the fractions of the source the analysis found subjects in; a cover
    crop that would lose one is no fit, a fold strip that would cut one
    refuses the covering panorama choice, and one a disjoint choice leaves
    unseen is a warning.
    """

    id: str
    type: str
    role: str
    subject: str | None = None
    scope: str | None = None
    story: str | None = None
    ready: bool = False
    priority: int = 0
    protected: bool = False
    width_px: int | None = None
    height_px: int | None = None
    # The text stays out of the repr: a person's words must not reach a log
    # by accident.
    text: str | None = field(default=None, repr=False)
    subject_boxes: tuple[Box, ...] = ()

    def __post_init__(self) -> None:
        if not self.id:
            raise MatcherError("a candidate carries no id")
        rule = catalog_rules.rule(self.type)
        if rule is None:
            raise MatcherError(f"the candidate {self.id!r} names the unknown type {self.type!r}")
        if not registry.allows(self.type, self.role):
            raise MatcherError(
                f"the candidate {self.id!r} asks the role {self.role!r} "
                f"the catalogue gives no {self.type!r}"
            )
        if self.ready and rule.production == "text" and not (self.text or "").strip():
            raise MatcherError(f"the ready text candidate {self.id!r} carries no text")
        if self.ready and self.type == "I05" and not (self.text or "").strip():
            # The callout is drawn from its note: the renderer lays the text
            # in its box, and the catalogue's contract has no textless callout.
            raise MatcherError(f"the ready callout candidate {self.id!r} carries no text")
        if (
            self.ready
            and rule.production in library.RASTER_PRODUCTIONS
            and (
                not self.width_px or not self.height_px or self.width_px <= 0 or self.height_px <= 0
            )
        ):
            raise MatcherError(f"the ready raster candidate {self.id!r} carries no pixel size")
        for box in self.subject_boxes:
            x0, y0, x1, y1 = box
            if not (0.0 <= x0 < x1 <= 1.0 + _TOL and 0.0 <= y0 < y1 <= 1.0 + _TOL):
                raise MatcherError(
                    f"the candidate {self.id!r} carries a subject box outside the source"
                )

    @property
    def production(self) -> str:
        """The way this type is made (``catalog.rules``); whether a producer
        stands behind it here and now is the profile's word, never the
        registry's."""
        found = catalog_rules.rule(self.type)
        assert found is not None  # checked in __post_init__
        return found.production


@dataclass(frozen=True, slots=True)
class Unit:
    """One narrative unit as the matcher sees it: its kind, the script its
    texts are planned in, and the candidate ids that must appear.

    The kind is one of the plan contract's (``library.UNIT_KINDS``); the
    caller assembles the templates to try (spec/01), and the matcher double
    checks the kind against the template's own declaration -- a template that
    declares kinds and not this one is refused (``unit_kind_refused``). The
    unit carries no template preference: ``ranked`` takes the L5-authorized
    forms as its own keyword, since a ``MatchResult`` carries no unit to
    read a field from.
    """

    id: str
    kind: str
    script: str = "latin"
    must_use: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.id:
            raise MatcherError("a unit carries no id")
        if self.kind not in library.UNIT_KINDS:
            raise MatcherError(f"no narrative unit has the kind {self.kind!r}")
        if self.script not in capacity.CALIBRATIONS:
            raise MatcherError(f"the unit {self.id!r} plans in the unknown script {self.script!r}")
        if len(set(self.must_use)) != len(self.must_use):
            raise MatcherError(f"the unit {self.id!r} names a must-use id twice")


@dataclass(frozen=True, slots=True)
class Placement:
    """One filled slot: the candidate that fills it and what the producer and
    the renderer need to know about the fill.

    ``cut`` is what the ``cover`` crop of this fill cuts from the region the
    slot fills from -- the whole source, or the window's part of it -- as the
    share of its width and of its height (None for ``contain``, which cuts
    nothing). It is the matcher's own crop metric: the producer crops inside
    it, and a subject the cut would lose is refused before it is scheduled."""

    slot_id: str
    page: int
    candidate_id: str
    ready: bool
    window: Window | None = None
    ppi: float | None = None
    cut: tuple[float, float] | None = None


@dataclass(frozen=True, slots=True)
class DecorFill:
    """One template-owned decoration the matcher filled from the decor
    package: the decoration's id on its page, the catalogue type it stands
    for, and the layer -- the catalogue's own fixed z-order of the type, never
    a z the template or the matcher authored (the ruling: the catalogue owns
    the layer; the loader already reads it there). ``placed`` says the
    package's ``placement`` accepted the drawing in the authored box, and
    ``reason`` carries PR-25's refusal code when it did not: the stamp (D05)
    without its word is ``missing_inscription`` -- the word is the template's
    and the producer hands it at the drawing (PR-28), no word is invented
    here -- and an empty box (a record that slipped past the loader's
    ``decor_needs_box``) carries no reason. Such a fill carries the type and
    the layer to the renderer and is drawn by no code of this module."""

    decoration_id: str
    page: int
    decor_type: str
    z: int
    placed: bool
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class MatchWarning:
    """One honest defect of a matched choice that does not refuse it: a
    resolution under the slot's ``min_dpi`` (the proof gate decides), a
    subject a disjoint panorama choice leaves in the strip it does not show,
    or a ``preference`` id the plan asked for that names no template the
    library holds (``unknown_preference`` -- the warning names the id in
    ``template_id``; it is no slot's, so ``slot_id`` stays empty)."""

    kind: str  # "low_dpi" | "strip_cut" | "unknown_preference"
    slot_id: str
    ppi: float | None = None
    template_id: str | None = None


@dataclass(frozen=True, slots=True)
class MatchResult:
    """What one search decided about one (template, variant) choice.

    ``status`` is one of ``OUTCOMES``: ``matched`` (``placements`` fills every
    slot of the choice, ``unused`` names the candidates not used, ``seen`` the
    feasible candidates each slot had after the prepass), ``no_fit`` (with a
    stable ``reason``), ``search_limit`` (the node cap stopped the search
    before it could say), ``skipped`` (the book's own service and padding
    pages take no unit). ``nodes`` is what the search visited; ``warnings``
    the defects that do not refuse the match; ``decorations`` the template's
    own decoration fills, resolved and placed against ``artwork.decor`` at the
    catalogue's layer, in the authored order -- carried on a skipped result
    too, whose unplaced stamp names its ``reason``.
    """

    template_id: str
    variant_id: str
    status: str
    reason: str | None
    nodes: int
    placements: tuple[Placement, ...]
    unused: tuple[str, ...]
    seen: tuple[tuple[str, int], ...]
    warnings: tuple[MatchWarning, ...]
    decorations: tuple[DecorFill, ...]


# ---------------------------------------------------------------------------
# The pinned-font text measurer (ReportLab's own TTFont objects, unregistered)


@lru_cache(maxsize=64)
def _face(font_file: str, root: str) -> TTFont:
    """A ``TTFont`` built on the pinned file; the name registry of ReportLab
    is never touched (``registerFont``/``getFont`` are never called) and a
    missing or unreadable file is the named ``capacity.FontMissing``."""
    path = Path(root) / font_file
    if not path.is_file():
        raise capacity.FontMissing(font_file, Path(root))
    try:
        return TTFont(f"pinned:{font_file}", str(path))
    except Exception as error:  # TTFError, OSError -- no substitute face is read
        raise capacity.FontMissing(font_file, Path(root), "cannot be read") from error


def _width_mm(face: TTFont, text: str, size_pt: float) -> float:
    """The measured width of ``text`` at ``size_pt``, in millimetres, through
    the pinned face, with the no-kerning margin (``MEASURE_SAFETY``) added."""
    return face.stringWidth(text, size_pt) * _MM_PER_PT * MEASURE_SAFETY


def _wrap(spec: capacity.TextSpec, text: str, face: TTFont) -> tuple[str, ...]:
    """The lines a slot holds for ``text``: the measurer's own discipline --
    a newline starts a line, a blank line stays a line, a no-break space
    belongs to its word (as ``capacity`` wraps; the review's ruling L-h),
    other whitespace runs as one space, whole words filled greedily --
    measured through the pinned face of the print engine, so what the matcher
    accepts is what PR-28 draws."""
    lines: list[str] = []
    for paragraph in text.split("\n"):
        if not paragraph.strip():
            lines.append("")
            continue
        current = ""
        for word in _WORD_SEPARATOR.split(paragraph):
            if not word:
                continue
            candidate = word if not current else f"{current} {word}"
            if _width_mm(face, candidate, spec.size_pt) <= spec.width_mm + _TOL:
                current = candidate
                continue
            if current:
                lines.append(current)
            current = word
        if current:
            lines.append(current)
    return tuple(lines)


def text_fits(slot: library.Slot, token: str, text: str) -> tuple[bool, str | None]:
    """Whether a ready text sits in the slot at its style's fixed size:
    ``(True, None)``, or ``(False, reason)`` for ``word_too_wide`` and
    ``too_many_lines``. The size is never reduced: a text that does not fit
    the slot's one size is no fit (overflow no shrink)."""
    spec = library.text_spec(slot, token)
    face = _face(spec.font_file, str(capacity.font_root()))
    if not text.strip():
        return True, None
    lines = _wrap(spec, text, face)
    widest = max(_width_mm(face, line, spec.size_pt) for line in lines)
    if widest > spec.width_mm + _TOL:
        return False, "word_too_wide"
    line_mm = spec.leading_pt * _MM_PER_PT
    if len(lines) > int((spec.height_mm + _TOL) // line_mm):
        return False, "too_many_lines"
    return True, None


# ---------------------------------------------------------------------------
# The callout's text budget

# The callout renderer of PR-21 lays its text in a box on the right of its
# slot; ``artwork.graphics.callout_budget`` is that renderer's own estimate
# of what the box holds, and the matcher takes it whole -- no second copy
# of the renderer's numbers stands here (the ruling of PR-21's review v2,
# item 2). It is consulted before a ready callout is scheduled, with the
# renderer's own word rule beside it: a word longer than a line stands
# alone on its line and is refused there (``does_not_fit`` -- the final
# renderer checks its box; the K7 6 finding is superseded by PR-25's
# catch-up). The matcher counts characters against the renderer's prose
# unit; the renderer measures real widths at the drawing, so the tests
# pin the taken numbers against the drawing itself.


def callout_text_budget(slot: library.Slot) -> tuple[int, int]:
    """The characters per line and the lines the callout holds in ``slot``:
    the renderer's own budget (``artwork.graphics.callout_budget``), so a
    text the matcher accepts is a text the renderer lays inside its box.
    At the authored 100 x 24 size: 22 characters, two lines. A box too small
    for the type holds nothing, and the budget says so."""
    budget = callout_budget(slot.rect.w, slot.rect.h)
    if budget.lines <= 0 or budget.chars <= 0:
        return 0, 0
    return budget.chars // budget.lines, budget.lines


def _callout_lines(text: str, per_line: int) -> int | None:
    """The lines the renderer's wrap makes for ``text``: its own discipline --
    whole words counted in characters, every paragraph at least one line. A
    word longer than a line stands alone on it and cannot be placed there:
    the renderer refuses what it cannot lay (``does_not_fit``), so None --
    never a fit."""
    lines = 0
    for paragraph in text.split("\n"):
        current = ""
        for word in paragraph.split(" "):
            candidate = f"{current} {word}" if current else word
            if len(candidate) <= per_line:
                current = candidate
                continue
            if current:
                lines += 1
            if len(word) > per_line:
                return None
            current = word
        lines += 1
    return lines


def callout_fits(slot: library.Slot, text: str) -> bool:
    """Whether a ready callout's text lays inside the renderer's box: two
    lines of 22 characters at the authored 100 x 24 size -- the bound the
    review recorded for this module -- and no word longer than a line (the
    renderer refuses a word it cannot lay)."""
    per_line, max_lines = callout_text_budget(slot)
    if max_lines <= 0:
        return False
    lines = _callout_lines(text, per_line)
    return lines is not None and lines <= max_lines


# ---------------------------------------------------------------------------
# Physical metrics of a raster fill


def _cover_window(source_aspect: float, box_aspect: float) -> tuple[float, float]:
    """The largest centre crop of the box's aspect inside the source, as
    fractions of it: (width, height)."""
    if source_aspect > box_aspect:
        return box_aspect / source_aspect, 1.0
    return 1.0, source_aspect / box_aspect


def _holds(boxes: tuple[Box, ...], width: float, height: float) -> bool:
    """Whether a window of (width, height) fractions can hold every box: the
    widest span and the tallest span must fit into the window's sides (the
    window may slide; a subject half outside it is lost, which is no fit)."""
    if not boxes:
        return True
    span_x = max(box[2] for box in boxes) - min(box[0] for box in boxes)
    span_y = max(box[3] for box in boxes) - min(box[1] for box in boxes)
    return span_x <= width + _TOL and span_y <= height + _TOL


def _clip_to_window(boxes: tuple[Box, ...], window: Window) -> tuple[Box, ...]:
    """The boxes as fractions of the window region the slot shows: a box the
    window does not show at all is left out (another window of the group may
    show it, or the fold strip cuts it -- that loss is warned, not judged
    here), and one it partly shows is clamped to the shown part."""
    wx, wy, ww, wh = window
    found = []
    for x0, y0, x1, y1 in boxes:
        cx0, cy0 = max(x0, wx), max(y0, wy)
        cx1, cy1 = min(x1, wx + ww), min(y1, wy + wh)
        if cx1 - cx0 <= _TOL or cy1 - cy0 <= _TOL:
            continue
        found.append(((cx0 - wx) / ww, (cy0 - wy) / wh, (cx1 - wx) / ww, (cy1 - wy) / wh))
    return tuple(found)


def raster_metrics(
    slot: library.Slot, candidate: Candidate, *, fit: str
) -> tuple[bool, float | None, tuple[float, float] | None]:
    """Whether the ready raster fits the slot physically, at what effective
    resolution, and what its ``cover`` crop cuts.

    A windowed slot is fed with the part of the source its window shows: the
    pixel size and the aspect are the window's own, and the subject boxes are
    read in the window's coordinates. On ``cover`` the crop must keep every
    subject box shown here, and the cut shares travel out with the resolution;
    on ``contain`` the whole (windowed) source is shown and nothing is cut.
    The resolution is reported, not judged: the slot's ``min_dpi`` is a
    warning here and the proof's hard gate later.
    """
    assert candidate.width_px and candidate.height_px  # checked at construction
    # The type's aspect range is the component's own: a range the contract
    # names judges the whole source, before any window narrows it.
    full_aspect = candidate.width_px / candidate.height_px
    found_range = library.aspect_ranges().get(candidate.type)
    if found_range is not None and not (
        found_range[0] - _TOL <= full_aspect <= found_range[1] + _TOL
    ):
        return False, None, None

    window = slot.source_window
    if window is not None:
        _wx, _wy, ww, wh = window
        width_px = candidate.width_px * ww
        height_px = candidate.height_px * wh
        boxes = _clip_to_window(candidate.subject_boxes, window)
    else:
        width_px = float(candidate.width_px)
        height_px = float(candidate.height_px)
        boxes = candidate.subject_boxes
    aspect = width_px / height_px  # the aspect of the region the slot fills from

    slot_aspect = slot.rect.w / slot.rect.h
    if fit == "cover":
        crop_w, crop_h = _cover_window(aspect, slot_aspect)
        if not _holds(boxes, crop_w, crop_h):
            return False, None, None  # a crop that loses a subject is no fit
        win_w_px = width_px * crop_w
        win_h_px = height_px * crop_h
        cut = (1.0 - crop_w, 1.0 - crop_h)
    else:  # contain: the whole (windowed) source is shown inside the slot
        shown_w_mm = min(slot.rect.w, slot.rect.h * aspect)
        win_w_px = width_px
        win_h_px = height_px
        cut = None
    ppi = min(win_w_px * _MM_PER_INCH / slot.rect.w, win_h_px * _MM_PER_INCH / slot.rect.h)
    if fit != "cover":
        # contain shows the source smaller than the slot in one direction;
        # the effective resolution follows the shown box, not the slot.
        shown_h_mm = shown_w_mm / aspect
        ppi = min(win_w_px * _MM_PER_INCH / shown_w_mm, win_h_px * _MM_PER_INCH / shown_h_mm)
    return True, ppi, cut


# ---------------------------------------------------------------------------
# The fold strip of a panorama choice


def _window_groups(slots: tuple[library.Slot, ...]) -> dict[str, tuple[library.Slot, ...]]:
    """The slots that show one asset, keyed by the root of their
    ``same_asset_as`` chains, in slot order."""
    parent = {slot.id: slot.id for slot in slots}

    def root_of(name: str) -> str:
        while parent[name] != name:
            parent[name] = parent[parent[name]]
            name = parent[name]
        return name

    for slot in slots:
        if slot.same_asset_as in parent:
            parent[root_of(slot.id)] = root_of(slot.same_asset_as)
    groups: dict[str, list[library.Slot]] = {}
    for slot in slots:
        if slot.source_window is not None:
            groups.setdefault(root_of(slot.id), []).append(slot)
    return {key: tuple(members) for key, members in groups.items()}


def covers_whole(group: tuple[library.Slot, ...]) -> bool:
    """Whether the windows of one group cover the whole source: the panorama
    choice that prints everything, the fold strip included."""
    if not group or len(group) < 2:
        return False
    if any(slot.source_window is None for slot in group):
        return False
    ordered_x = sorted(
        (slot.source_window[0], slot.source_window[0] + slot.source_window[2]) for slot in group
    )
    ordered_y = sorted(
        (slot.source_window[1], slot.source_window[1] + slot.source_window[3]) for slot in group
    )
    for pairs, limit in ((ordered_x, 1.0), (ordered_y, 1.0)):
        covered = 0.0
        for low, high in pairs:
            if low > covered + _TOL:
                return False
            covered = max(covered, high)
        if covered < limit - _TOL:
            return False
    return True


def fold_strip(group: tuple[library.Slot, ...]) -> Box | None:
    """The strip a disjoint panorama choice does not show: the gap between two
    neighbouring windows that both span the full height, as a rectangle of the
    source. None when the group does not leave such a gap."""
    if len(group) < 2 or any(slot.source_window is None for slot in group):
        return None
    if any(
        slot.source_window[1] > _TOL or slot.source_window[1] + slot.source_window[3] < 1.0 - _TOL
        for slot in group
    ):
        return None  # the windows do not span the full height: no honest strip
    ordered = sorted(group, key=lambda slot: (slot.source_window[0], slot.id))
    widest: Box | None = None
    for first, second in itertools.pairwise(ordered):
        assert first.source_window is not None and second.source_window is not None
        gap0 = first.source_window[0] + first.source_window[2]
        gap1 = second.source_window[0]
        if gap1 - gap0 > _TOL:
            found: Box = (gap0, 0.0, gap1, 1.0)
            if widest is None or (found[2] - found[0]) > (widest[2] - widest[0]):
                widest = found
    return widest


def boxes_hit(boxes: tuple[Box, ...], strip: Box | None) -> bool:
    """Whether any subject box reaches into the strip."""
    if strip is None:
        return False
    x0, y0, x1, y1 = strip
    return any(
        box[0] < x1 - _TOL and box[2] > x0 + _TOL and box[1] < y1 - _TOL and box[3] > y0 + _TOL
        for box in boxes
    )


def _strips_for(template: library.TemplateRecord, variant_id: str) -> dict[str, Box | None]:
    """The fold strips the choice must respect, by the root key of each window
    group: a covering group is admissible only for a source whose centre is
    empty of subjects, and the strip it must respect is the gap between the
    windows of the first sibling choice that leaves one; a disjoint group
    carries its own gap, for the warning when it leaves a subject unseen."""
    groups_by_variant: dict[str, dict[str, tuple[library.Slot, ...]]] = {}
    for variant in template.variant_ids():
        slots = tuple(slot for _page, slot in _variant_slots(template, variant))
        groups_by_variant[variant] = _window_groups(slots)
    sibling_strip: Box | None = None
    for variant in template.variant_ids():
        for group in groups_by_variant[variant].values():
            if not covers_whole(group):
                found = fold_strip(group)
                if found is not None and sibling_strip is None:
                    sibling_strip = found
    strips: dict[str, Box | None] = {}
    for key, group in groups_by_variant[variant_id].items():
        if covers_whole(group):
            strips[key] = sibling_strip
        else:
            strips[key] = fold_strip(group)
    return strips


def _variant_slots(
    template: library.TemplateRecord, variant_id: str
) -> tuple[tuple[int, library.Slot], ...]:
    """The (page, slot) pairs of one choice, labelled slots left out: the
    renderer of PR-28 draws the template's own words and asks for nothing."""
    found: list[tuple[int, library.Slot]] = []
    for page in template.pages:
        for slot in template.variant_slots(variant_id, page=page.index):
            if slot.label is not None:
                continue
            found.append((page.index, slot))
    return tuple(found)


# The paper the binding eats on both sides of the fold: nothing a spread
# prints sits within this of the shared edge (the review's fact, pinned by
# the library's own fold test).
FOLD_ZONE_MM = 14.0


def _fold_zone_problem(
    template: library.TemplateRecord, pairs: tuple[tuple[int, library.Slot], ...]
) -> str | None:
    """``"fold_zone"`` when a slot of the choice reaches into the paper the
    binding eats, None otherwise. The matcher authors no placement, so the
    zone is the template's own guarantee -- verso stops 14 mm before the
    shared right edge, recto starts 14 mm after the shared left edge -- and
    the guard turns a template that breaks it into an honest ``no_fit``
    instead of a book whose panorama loses its edge into the spine."""
    if template.page_side != "spread" or template.page_count != 2:
        return None
    page_mm_w = library.PAGE_MM[0]
    for page, slot in pairs:
        if page == 0:
            if slot.rect.right > page_mm_w - FOLD_ZONE_MM + _TOL:
                return "fold_zone"
        elif slot.rect.x < FOLD_ZONE_MM - _TOL:
            return "fold_zone"
    return None


# ---------------------------------------------------------------------------
# The search


@dataclass(frozen=True, slots=True)
class _Group:
    """One assignment unit of a choice: a solo slot, or the window slots that
    show one asset and take one candidate together."""

    key: str
    slots: tuple[library.Slot, ...]
    is_group: bool
    strip: Box | None  # set for window groups; admissibility and warnings read it


def _order_key(slot: library.Slot) -> tuple[int, int]:
    return (slot.rect.y, slot.rect.x)


class _Limit(Exception):
    """The node cap stopped the search; nothing of the partial state survives."""


def _assignment_units(
    slots: tuple[library.Slot, ...], strips: Mapping[str, Box | None]
) -> tuple[_Group, ...]:
    """The slots of one choice as assignment units, in slot order: solo slots,
    and the window groups of one asset (the two halves of a panorama are one
    use, counted once)."""
    groups = _window_groups(slots)
    grouped: dict[str, str] = {}
    for root, members in groups.items():
        for slot in members:
            grouped[slot.id] = root
    units: list[_Group] = []
    taken: set[str] = set()
    for slot in sorted(slots, key=_order_key):
        if slot.id in taken:
            continue
        root = grouped.get(slot.id)
        if root is None:
            units.append(_Group(slot.id, (slot,), False, None))
            continue
        members = sorted(groups[root], key=_order_key)
        taken.update(item.id for item in members)
        units.append(_Group(root, tuple(members), True, strips.get(root)))
    return tuple(units)


def _binding_records(slots: tuple[library.Slot, ...]):
    """The bindings of the choice, both directions indexed: by_slot maps a
    slot id to the records it participates in, each (source, target, kind,
    roles); a subject binding compares subject, scope and story (the caption's
    comparison of the specification), a scope binding the scope, a memory
    binding the story. The ``same_subject_roles`` of the source slot govern:
    the binding holds only for a source candidate of those roles."""
    by_slot: dict[str, list[tuple[str, str, str, tuple[str, ...]]]] = {}
    for slot in slots:
        for bound, kind in _BINDING_KINDS.items():
            target = getattr(slot, bound)
            if target is not None and target in {item.id for item in slots}:
                record = (slot.id, target, kind, slot.same_subject_roles)
                by_slot.setdefault(slot.id, []).append(record)
                by_slot.setdefault(target, []).append(record)
    return by_slot


def _same(candidate: Candidate, other: Candidate, kind: str) -> bool:
    """Whether two candidates satisfy one binding of ``kind``."""
    if kind == "subject":
        return all(getattr(candidate, field) == getattr(other, field) for field in _SUBJECT_FIELDS)
    if kind == "scope":
        return all(getattr(candidate, field) == getattr(other, field) for field in _SCOPE_FIELDS)
    return all(getattr(candidate, field) == getattr(other, field) for field in _MEMORY_FIELDS)


def _contract_top(component_type: str) -> int | None:
    """The top of the line range the catalogue names for a text type
    (``format_geometry``, "1–2 строки" and kin), or None when the contract
    names a budget instead of a range (T02, T05, T07) -- such a type fills
    whatever the slot's budget is and is never refused by the fill bound."""
    entry = registry.get(component_type)
    if entry is None:
        return None
    match = _RANGE.search(entry.format_geometry or "")
    return int(match.group(2)) if match else None


def _feasible(
    slot: library.Slot,
    candidate: Candidate,
    *,
    unit: Unit,
    profile: Profile,
) -> bool:
    """Whether ``candidate`` may fill ``slot`` at all.

    The pair must be accepted; a component that does not exist yet is
    producible only when the availability profile says a producer stands
    behind the production here and now (a ready component exists regardless --
    it was validated); a text is measured with the pinned fonts at
    the slot's one size, must have a line to sit in when it is not yet
    written, and -- when its type's contract bounds the line count -- must be
    able to fill at least ``MIN_CONTRACT_FILL`` of the slot's height (the
    bound that refuses the defective places band of M01); a raster is checked
    against its type's aspect range and, on ``cover``, against the subjects a
    crop would keep; a ready vector is judged on its type's aspect range
    through the pixel extents it carries -- the gate is live (I01-I09 name
    ranges; the callout's geometry is its slot's and its bound is the
    budget).
    """
    if (candidate.type, candidate.role) not in slot.pairs:
        return False
    production = candidate.production
    if not candidate.ready and not profile.can(production):
        return False  # whether a producer stands behind it now is the profile's word
    if slot.is_text:
        if production != "text":
            return False
        top = _contract_top(candidate.type)
        if top is not None:
            spec = library.text_spec(slot, slot.style or "body")
            line_mm = spec.leading_pt * _MM_PER_PT
            fill = top * line_mm / slot.rect.h
            if fill < MIN_CONTRACT_FILL - _TOL:
                return False  # the contract cannot keep the slot from staying empty
        if candidate.ready and candidate.text is not None:
            ok, _reason = text_fits(slot, slot.style or "body", candidate.text)
            return ok
        spec = library.text_spec(slot, slot.style or "body")
        return capacity.capacity(spec, script=unit.script).lines >= 1
    if slot.is_raster:
        if production not in library.RASTER_PRODUCTIONS:
            return False
        if not candidate.ready:
            return True  # produced to the slot's aspect and resolution
        ok, _ppi, _cut = raster_metrics(slot, candidate, fit=slot.fit or "contain")
        return ok
    if slot.is_vector:
        if production != "vector":
            return False
        if (
            candidate.type == "I05"
            and candidate.text is not None
            and not callout_fits(slot, candidate.text)
        ):
            return False  # the renderer would lay it outside its box
        if not candidate.ready:
            return True  # drawn to the slot's geometry
        aspect = candidate.width_px / candidate.height_px if candidate.width_px else None
        found_range = library.aspect_ranges().get(candidate.type)
        if aspect is not None and found_range is not None:
            return found_range[0] - _TOL <= aspect <= found_range[1] + _TOL
        return True
    return False


def decor_fills(template: library.TemplateRecord) -> tuple[DecorFill, ...]:
    """The template's own decorations, filled from the decor package in the
    authored order: each decoration that names a catalogue type resolves
    there, and its authored box -- two corners, both extents above zero (the
    loader's ``decor_needs_box``) -- goes to the package's own ``placement``
    at the layer the record already carries, the catalogue's fixed z-order of
    the type; ``clip=None``, so a ``slot``-ruled drawing (the frame, the
    texture) is bounded by its box. The matcher authors no placement, no
    grouping, no canvas, and never asks content for a decoration. A
    decoration that names no type is the page's untyped furniture (a plain
    rule) and is the renderer's, not this pass's. ``MatcherError`` (a
    ``decor_unavailable`` message) when a type does not resolve or a drawing
    is refused -- a template the package cannot draw prints nothing. The one
    expected refusal is the stamp's ``missing_inscription``: the word is the
    template's and the producer hands it at the drawing (PR-28), the
    catalogue's contract skips the type without it, so the fill records the
    box with ``placed`` False and ``reason`` ``missing_inscription`` -- no
    word is invented here; an empty box records no reason (the loader let it
    through)."""
    found: list[DecorFill] = []
    for page in template.pages:
        for decoration in page.decorations:
            if decoration.decor_type is None:
                continue
            reason: str | None = None
            try:
                resolved = decor_library.decor(decoration.decor_type)
                placed = True
                if decoration.rect.w > _TOL and decoration.rect.h > _TOL:
                    try:
                        decor_placement(
                            resolved,
                            ArtSlot(width_mm=decoration.rect.w, height_mm=decoration.rect.h),
                            decoration.z_index,
                            None,
                        )
                    except Refusal as error:
                        if error.code != "missing_inscription":
                            raise
                        # The stamp draws its template's word, which the
                        # producer hands at the drawing (PR-28); the
                        # catalogue's contract skips the type without it,
                        # and no word is invented here.
                        placed = False
                        reason = "missing_inscription"
                else:
                    placed = False
            except (Refusal, ValueError) as error:
                raise MatcherError(f"decor_unavailable: {decoration.id!r}: {error}") from error
            found.append(
                DecorFill(
                    decoration_id=decoration.id,
                    page=page.index,
                    decor_type=resolved.id,
                    z=decoration.z_index,
                    placed=placed,
                    reason=reason,
                )
            )
    return tuple(found)


def _match_variant(
    unit: Unit,
    template: library.TemplateRecord,
    variant_id: str,
    pairs: tuple[tuple[int, library.Slot], ...],
    candidates: tuple[Candidate, ...],
    profile: Profile,
    max_nodes: int,
) -> MatchResult:
    """One bounded search over the slots of one choice."""

    def result(
        status: str,
        reason: str | None,
        nodes: int,
        placements: tuple[Placement, ...],
        unused: tuple[str, ...],
        seen: tuple[tuple[str, int], ...],
        warnings: tuple[MatchWarning, ...],
        decorations: tuple[DecorFill, ...],
    ) -> MatchResult:
        return MatchResult(
            template_id=template.id,
            variant_id=variant_id,
            status=status,
            reason=reason,
            nodes=nodes,
            placements=placements,
            unused=unused,
            seen=seen,
            warnings=warnings,
            decorations=decorations,
        )

    every_id = tuple(sorted(c.id for c in candidates))
    if template.kinds and unit.kind not in template.kinds:
        # The unit kind is the plan's word for what may serve it (P01 opening,
        # P02 closing, one unit of each, by kind): a page that declares kinds
        # and not this one takes no unit of it, before any candidate is asked.
        return result(NO_FIT, "unit_kind_refused", 0, (), every_id, (), (), ())
    fold = _fold_zone_problem(template, pairs)
    if fold is not None:
        return result(NO_FIT, fold, 0, (), every_id, (), (), ())
    try:
        decorations = decor_fills(template)
    except MatcherError:
        return result(NO_FIT, "decor_unavailable", 0, (), every_id, (), (), ())

    slots = tuple(slot for _page, slot in pairs)
    page_of = {slot.id: page for page, slot in pairs}
    by_id = {candidate.id: candidate for candidate in candidates}
    strips = _strips_for(template, variant_id)
    units = _assignment_units(slots, strips)
    groups = _window_groups(slots)
    by_slot = _binding_records(slots)

    def order(candidate: Candidate) -> tuple[int, int, int, str]:
        """The candidates of a slot: the unit's must-use ids first (they are
        obligatory -- trying them first keeps the leaf check from unwinding
        a whole descent), then the protected, then the plan's priority, then
        the stable id."""
        return (
            0 if candidate.id in unit.must_use else 1,
            0 if candidate.protected else 1,
            -candidate.priority,
            candidate.id,
        )

    feasible: dict[str, tuple[Candidate, ...]] = {}
    for group in units:
        found = [
            candidate
            for candidate in sorted(candidates, key=order)
            if all(_feasible(slot, candidate, unit=unit, profile=profile) for slot in group.slots)
            and not (
                group.strip is not None
                and covers_whole(group.slots)
                and boxes_hit(candidate.subject_boxes, group.strip)
            )
        ]
        feasible[group.key] = tuple(found)
    seen = tuple((slot.id, len(feasible[group.key])) for group in units for slot in group.slots)

    for must in unit.must_use:
        if must not in by_id or not any(
            must in {candidate.id for candidate in found} for found in feasible.values()
        ):
            return result(
                NO_FIT,
                "must_use_unplaceable",
                0,
                (),
                tuple(sorted(by_id)),
                seen,
                (),
                decorations,
            )
    if any(not found for found in feasible.values()):
        return result(NO_FIT, "slot_unfillable", 0, (), tuple(sorted(by_id)), seen, (), decorations)

    assigned: dict[str, Candidate] = {}  # slot id -> candidate
    used: set[str] = set()

    def binding_ok(slot_id: str, candidate: Candidate) -> bool:
        for source, target, kind, roles in by_slot.get(slot_id, ()):
            other_id = target if source == slot_id else source
            other = assigned.get(other_id)
            if other is None:
                continue
            if kind == "subject":
                source_candidate = candidate if source == slot_id else other
                if roles and source_candidate.role not in roles:
                    continue  # the binding does not govern the source's role
            if not _same(candidate, other, kind):
                return False
        return True

    def unit_candidates(group: _Group) -> tuple[Candidate, ...]:
        return tuple(
            candidate
            for candidate in feasible[group.key]
            if candidate.id not in used
            and all(binding_ok(slot.id, candidate) for slot in group.slots)
        )

    def place() -> bool:
        nonlocal nodes
        open_units = [
            group for group in units if all(slot.id not in assigned for slot in group.slots)
        ]
        if not open_units:
            return all(must in used for must in unit.must_use)
        # Fewest remaining candidates first, then the slot order (spec/04 line 36).
        open_units.sort(key=lambda group: (len(unit_candidates(group)), _order_key(group.slots[0])))
        group = open_units[0]
        for candidate in unit_candidates(group):
            nodes += 1
            if nodes > max_nodes:
                raise _Limit
            for slot in group.slots:
                assigned[slot.id] = candidate
            used.add(candidate.id)
            if place():
                return True
            for slot in group.slots:
                del assigned[slot.id]
            used.discard(candidate.id)
        return False

    nodes = 0
    try:
        complete = place()
    except _Limit:
        return result(SEARCH_LIMIT, None, nodes, (), tuple(sorted(by_id)), seen, (), decorations)
    if not complete:
        return result(NO_FIT, "exhausted", nodes, (), tuple(sorted(by_id)), seen, (), decorations)

    placements: list[Placement] = []
    warnings: list[MatchWarning] = []
    for slot in sorted(slots, key=_order_key):
        candidate = assigned[slot.id]
        ppi = None
        cut = None
        if slot.is_raster and candidate.ready:
            _ok, ppi, cut = raster_metrics(slot, candidate, fit=slot.fit or "contain")
        if ppi is not None and slot.min_dpi is not None and ppi < slot.min_dpi - _TOL:
            warnings.append(MatchWarning("low_dpi", slot.id, ppi))
        for key, members in groups.items():
            if slot.id not in {member.id for member in members}:
                continue
            if not covers_whole(members):
                strip = strips.get(key)
                if strip is not None and boxes_hit(candidate.subject_boxes, strip):
                    warnings.append(MatchWarning("strip_cut", slot.id))
            break
        placements.append(
            Placement(
                slot_id=slot.id,
                page=page_of[slot.id],
                candidate_id=candidate.id,
                ready=candidate.ready,
                window=slot.source_window,
                ppi=ppi,
                cut=cut,
            )
        )
    return result(
        MATCHED,
        None,
        nodes,
        tuple(placements),
        tuple(sorted(set(by_id) - used)),
        seen,
        tuple(warnings),
        decorations,
    )


# ---------------------------------------------------------------------------
# The public service


def match_unit(
    unit: Unit,
    template: library.TemplateRecord,
    candidates: Iterable[Candidate],
    *,
    variant_id: str | None = None,
    profile: Profile | None = None,
    max_match_nodes: int = MAX_MATCH_NODES,
) -> tuple[MatchResult, ...]:
    """Match one unit against one template: a result per choice of it.

    Without ``variant_id`` every choice the template declares is matched, in
    the declared order (the one implicit ``default`` when none is declared).
    The availability profile defaults to this build's (``artwork.capabilities``).
    A template of the ``service`` and ``padding`` families is skipped: the
    book's own pages are counted and rendered by the plan, never matched to a
    narrative unit -- but a skipped result carries the page's own decor fills
    (the unplaced stamp names its reason), and a service page the package
    cannot draw raises the named ``MatcherError``: no result stands for a
    page that cannot print.
    """
    if profile is None:
        profile = current_profile()
    candidates = tuple(candidates)  # consumed once: the pool may be a generator
    ids = [candidate.id for candidate in candidates]
    if len(ids) != len(set(ids)):
        raise MatcherError("the candidates name an id twice")
    if max_match_nodes < 1:
        raise MatcherError("the node cap is at least one node")
    if template.family in library.SERVICE_FAMILIES:
        variant = variant_id or template.variant_ids()[0]
        return (
            MatchResult(
                template_id=template.id,
                variant_id=variant,
                status=SKIPPED,
                reason="service_family",
                nodes=0,
                placements=(),
                unused=(),
                seen=(),
                warnings=(),
                # The renderer owns these pages, but the page's own decor
                # fills travel on the skipped result: the plan reads the
                # unplaced stamp (its reason) from here.
                decorations=decor_fills(template),
            ),
        )
    variants = (variant_id,) if variant_id else template.variant_ids()
    return tuple(
        _match_variant(
            unit,
            template,
            variant,
            _variant_slots(template, variant),
            candidates,
            profile,
            max_match_nodes,
        )
        for variant in variants
    )


def ranked(
    results: tuple[MatchResult, ...] | list[MatchResult],
    *,
    history: tuple[str, ...] = (),
    preference: tuple[str, ...] = (),
    recent: int = RECENT_WINDOW,
    templates: Mapping[str, library.TemplateRecord] | None = None,
) -> tuple[MatchResult, ...]:
    """The matched results of one unit, in the order the plan may choose them.

    The key, in the specification's order (spec/04 line 38): the forms of the
    ``preference`` keyword first (the plan's L5-authorized template ids -- a
    result carries no unit, so this keyword is the only carrier of the
    preference), then no immediate repeat of the last template, then few
    recent occurrences of the template and of its family, then a density
    other than the last choice's, then the stable id -- and, within one
    template, a panorama choice that covers the whole source before a
    disjoint one, then the declared variant order. Results that did not match
    are not ranked; the same inputs give the same order in any process. A
    ``preference`` id that names no template the table knows is not a refusal
    of the page: it is named in the warnings of every ranked result
    (``unknown_preference``), so the plan's evidence carries the ask. A
    matched result or a history entry naming an id the table does not know
    is the named ``MatcherError``, never a ``KeyError``.
    """
    table = library.templates() if templates is None else templates
    matched = [result for result in results if result.status == MATCHED]
    for result in matched:
        if result.template_id not in table:
            raise MatcherError(f"the result names the unknown template {result.template_id!r}")
    for item in history:
        if item not in table:
            raise MatcherError(f"the history names the unknown template {item!r}")
    unknown_preferences = tuple(id for id in dict.fromkeys(preference) if id not in table)

    def variant_order(result: MatchResult, template: library.TemplateRecord) -> int:
        for position, variant in enumerate(template.variants):
            if variant.id == result.variant_id:
                return position
        return len(template.variants)

    def key(result: MatchResult) -> tuple:
        template = table[result.template_id]
        last = table[history[-1]] if history else None
        recent_ids = history[-recent:] if recent > 0 else ()
        return (
            preference.index(result.template_id)
            if result.template_id in preference
            else len(preference),
            1 if last is not None and last.id == result.template_id else 0,
            sum(1 for item in recent_ids if item == result.template_id),
            sum(1 for item in recent_ids if table[item].family == template.family),
            1 if last is not None and last.density == template.density else 0,
            result.template_id,
            0 if any(covers_whole(group) for group in _window_groups_of(template, result)) else 1,
            variant_order(result, template),
        )

    ordered = tuple(sorted(matched, key=key))
    if not unknown_preferences:
        return ordered
    extra = tuple(
        MatchWarning(kind="unknown_preference", slot_id="", template_id=template_id)
        for template_id in unknown_preferences
    )
    return tuple(replace(result, warnings=result.warnings + extra) for result in ordered)


def _window_groups_of(
    template: library.TemplateRecord, result: MatchResult
) -> tuple[tuple[library.Slot, ...], ...]:
    """The window groups of the choice a result stands for."""
    slots = tuple(slot for _page, slot in _variant_slots(template, result.variant_id))
    return tuple(_window_groups(slots).values())


__all__ = [
    "FOLD_ZONE_MM",
    "MATCHED",
    "MAX_MATCH_NODES",
    "MEASURE_SAFETY",
    "MIN_CONTRACT_FILL",
    "NO_FIT",
    "OUTCOMES",
    "RECENT_WINDOW",
    "SEARCH_LIMIT",
    "SKIPPED",
    "Candidate",
    "DecorFill",
    "MatchResult",
    "MatchWarning",
    "MatcherError",
    "Placement",
    "Unit",
    "boxes_hit",
    "callout_fits",
    "callout_text_budget",
    "covers_whole",
    "decor_fills",
    "fold_strip",
    "match_unit",
    "ranked",
    "raster_metrics",
    "text_fits",
]
