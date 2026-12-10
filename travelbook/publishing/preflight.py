"""The preflight: what a book must satisfy before and after it is rendered,
each rule a NAMED finding with the page and the slot.

The rules of the card, in one place:

* the plan is whole (``plan_blocked``) -- a blocked plan renders nothing;
  the revision in force is the service's own check (it has the trip);
* every content slot of the chosen variant is filled, whatever its
  ``required`` flag says (``component_missing``, ``slot_missing``) -- a
  variant is a whole layout, optional content is a separate variant, not a
  blank region; the one blank the library itself leaves (the colophon's
  credits, until a credits-less P03 exists) warns with its own code
  (``credits_blank``) instead of refusing;
* no two slots of the chosen variant overlap unpermitted
  (``slot_overlap``) -- the loader refuses the authored overlaps; here the
  ACTUAL choice of a plan is judged again, pair by pair;
* every glyph is present in its font (``missing_glyph``, and
  ``label_missing`` for the template's own words) -- a character the pinned
  face carries no glyph for refuses the book, never prints a blank box;
* the long words and the overflow (``word_too_wide``, ``too_many_lines``)
  -- measured with the renderer's own wrap and the pinned faces, RU and EN
  alike: a word wider than its box and a text needing more lines than the
  slot holds refuse, never shrink, never clip;
* image resolution against the slot's requirement: below the slot's
  ``min_dpi`` is a ``low_ppi`` warning in the proof profile, and a
  ``ppi_below_min`` refusal where the print profile's hard gate is on
  (``settings.PREFLIGHT_HARD_PPI``, spec/04: "below 300 warning in proof,
  configurable hard gate");
* after the render: the page count and the page size against the plan and
  the proof page (``page_count_mismatch``, ``page_size_mismatch``), and
  every font a pinned file (``unembedded_font``) -- the renderer embeds
  what it sets; a font that is not a pinned file would be a substitute
  face, and a substitute face is refused.

The findings are facts, not a verdict: the caller decides. The service of
``travelbook.publishing.service`` refuses on any refusal-severity finding
before the PDF is stored; the warnings travel in the render's manifest.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations

from django.conf import settings
from PIL import ImageOps

from travelbook.publishing import capacity, library, render

REFUSAL = "refusal"
WARNING = "warning"


@dataclass(frozen=True, slots=True)
class Finding:
    """One named finding: code, the page and the slot it names, the
    sentence, and whether it refuses the book or only warns."""

    code: str
    page: int | None
    slot: str | None
    detail: str
    severity: str

    def as_json(self) -> dict:
        return {
            "code": self.code,
            "page": self.page,
            "slot": self.slot,
            "detail": self.detail,
            "severity": self.severity,
        }


def _refusal(code: str, page: int | None, slot: str | None, detail: str) -> Finding:
    return Finding(code=code, page=page, slot=slot, detail=detail, severity=REFUSAL)


def _warning(code: str, page: int | None, slot: str | None, detail: str) -> Finding:
    return Finding(code=code, page=page, slot=slot, detail=detail, severity=WARNING)


def _layout_of(plan, page):
    if page.role != "unit":
        return None
    for layout in plan.layouts:
        if layout.unit_id == page.unit_id:
            return layout
    return None


# The one blank the library itself leaves, by template id and slot id, with
# its reason (F3b): the colophon's credits slot is unfilled in every book --
# the MVP has no credits text, and the library has no credits-less P03 yet --
# so the blank is the template library's open item (PR-23/24), and it warns
# with its own code instead of refusing the book. No other content slot gets
# this treatment; the open item travels in the evidence README and the ADR.
_BLANK_WARNINGS: dict[tuple[str, str], tuple[str, str]] = {
    ("P03", "credits"): (
        "credits_blank",
        "the colophon's credits slot is unfilled: the library has no "
        "credits-less P03 yet and the MVP has no credits text (the template "
        "library's open item, PR-23/24)",
    ),
}


def check(
    plan,
    *,
    fills: dict[str, render.Fill],
    language: str,
    hard_ppi: bool | None = None,
) -> tuple[Finding, ...]:
    """The pre-render rules: the plan whole, the slots of every chosen
    variant, the glyphs and the overflow of every text, the ppi of every
    raster. The fills carry what the components decoded (a candidate with
    no fill is itself a finding)."""
    findings: list[Finding] = []
    about_the_plan = plan_finding(plan)
    if about_the_plan is not None:
        findings.append(about_the_plan)
    if hard_ppi is None:
        hard_ppi = bool(getattr(settings, "PREFLIGHT_HARD_PPI", False))
    for page in plan.pages:
        layout = _layout_of(plan, page)
        offset = page.index - layout.page_index if layout is not None else 0
        record = library.template(page.template_id)
        if record is None:  # pragma: no cover - the plan only names library ids
            findings.append(
                _refusal(
                    "template_missing",
                    page.index,
                    None,
                    f"the library holds no {page.template_id!r}",
                )
            )
            continue
        chosen = {slot.id: slot for slot in record.variant_slots(page.variant_id, offset)}
        placements = {
            placement.slot_id: placement
            for placement in (layout.placements if layout is not None else ())
            if placement.page == offset
        }
        findings.extend(_slots_of_page(page, chosen, placements, fills))
        findings.extend(_text_of_page(page, chosen, placements, fills))
        findings.extend(_labels_of_page(page, record, offset, chosen, language))
        findings.extend(_ppi_of_page(page, chosen, placements, fills, hard_ppi=hard_ppi))
    return tuple(findings)


def plan_finding(plan) -> Finding | None:
    """The one finding about the plan itself: ``plan_blocked`` when the
    plan in force cannot be built."""
    if plan.blocked:
        return _refusal(
            "plan_blocked", None, None, "the plan in force is blocked; it renders nothing"
        )
    return None


def _slots_of_page(page, chosen, placements, fills) -> list[Finding]:
    """Every content slot of the choice is filled -- whatever its ``required``
    flag says: optional content means a separate variant, not a blank region
    (spec/04) -- and no two slots of the choice overlap unpermitted. A slot
    the template owns words for takes no placement: it is filled by the
    template itself, and is not judged here."""
    findings: list[Finding] = []
    for slot_id, slot in chosen.items():
        if slot.owned:
            continue
        if slot_id not in placements:
            excused = _BLANK_WARNINGS.get((page.template_id, slot_id))
            if excused is not None:
                findings.append(_warning(excused[0], page.index, slot_id, excused[1]))
            else:
                findings.append(
                    _refusal(
                        "slot_missing",
                        page.index,
                        slot_id,
                        "a content slot of the choice carries no placement",
                    )
                )
        else:
            placement = placements[slot_id]
            if placement.candidate_id not in fills:
                findings.append(
                    _refusal(
                        "component_missing",
                        page.index,
                        slot_id,
                        f"no content stands behind {placement.candidate_id!r}",
                    )
                )
    for first, second in combinations(sorted(chosen.values(), key=lambda slot: slot.id), 2):
        if not first.rect.overlaps(second.rect):
            continue
        if first.id in second.permits or second.id in first.permits:
            continue
        findings.append(
            _refusal(
                "slot_overlap",
                page.index,
                first.id,
                f"{first.id!r} overlaps {second.id!r} and no permit says it may",
            )
        )
    return findings


def _text_of_page(page, chosen, placements, fills) -> list[Finding]:
    """The long words and the overflow of every placed text, measured with
    the renderer's own wrap; the glyphs of every text in its face."""
    findings: list[Finding] = []
    for slot_id, slot in chosen.items():
        placement = placements.get(slot_id)
        if placement is None:
            continue
        fill = fills.get(placement.candidate_id)
        if fill is None or fill.text is None:
            continue
        style = library.styles()[slot.style]
        spec = library.text_spec(slot, slot.style)
        face = render._face(style.file)
        findings.extend(_glyphs(face, fill.text, page.index, slot_id, style.file))
        lines = render._wrap(spec, fill.text, face)
        if lines:
            widest = max(render._width_mm(face, line, spec.size_pt) for line in lines)
            if widest > spec.width_mm + 1e-9:
                findings.append(
                    _refusal(
                        "word_too_wide",
                        page.index,
                        slot_id,
                        f"a word of {placement.candidate_id!r} is wider than "
                        f"the slot's {spec.width_mm:g} mm",
                    )
                )
        line_mm = spec.leading_pt * capacity.MM_PER_PT
        holds = int((slot.rect.h + 1e-9) // line_mm)
        if len(lines) > holds:
            findings.append(
                _refusal(
                    "too_many_lines",
                    page.index,
                    slot_id,
                    f"the text needs {len(lines)} lines, the slot holds {holds}",
                )
            )
    return findings


def _labels_of_page(page, record, offset, chosen, language) -> list[Finding]:
    """The words the template owns, in the book's language, with their
    glyphs: a label or a stamp word the template did not author in this
    language refuses, as the renderer refuses it."""
    findings: list[Finding] = []
    for slot_id, slot in chosen.items():
        if not slot.owned:
            continue
        findings.extend(_owned_words(page.index, slot_id, slot.label or {}, language, slot.style))
    for decoration in record.page(offset).decorations:
        if not decoration.word:
            continue
        findings.extend(_owned_words(page.index, decoration.id, decoration.word, language, None))
    return findings


def _owned_words(
    page: int, item_id: str, words: dict, language: str, style_token: str | None
) -> list[Finding]:
    """One owned word set against the book's language and the face it
    would be set in (the labels go in their style's face, the stamp's word
    in the decor package's own Lato)."""
    if language not in words:
        return [
            _refusal(
                "label_missing",
                page,
                item_id,
                f"the template authored no {language!r} words for {item_id!r}",
            )
        ]
    font_file = library.styles()[style_token].file if style_token else "lato/Lato-Regular.ttf"
    face = render._face(font_file)
    return _glyphs(face, words[language], page, item_id, font_file)


def _glyphs(face, text: str, page: int, slot: str, font_file: str) -> list[Finding]:
    coverage = face.face.charToGlyph
    missing = sorted({character for character in text if ord(character) not in coverage})
    return [
        _refusal(
            "missing_glyph",
            page,
            slot,
            f"the face {font_file!r} carries no glyph for {character!r} (U+{ord(character):04X})",
        )
        for character in missing
    ]


def _ppi_of_page(page, chosen, placements, fills, *, hard_ppi: bool) -> list[Finding]:
    """The effective ppi of every placed raster, against its slot's
    ``min_dpi``: a warning in the proof, a refusal where the hard gate is
    on. The figure is the renderer's own ONE function
    (``render.effective_ppi``): the source pixels the drawn region covers,
    over the drawn millimetres, after the crop, in the drawn orientation --
    what the renderer embeds is what the preflight judges (F5)."""
    findings: list[Finding] = []
    for slot_id, slot in chosen.items():
        placement = placements.get(slot_id)
        if placement is None:
            continue
        fill = fills.get(placement.candidate_id)
        if fill is None or fill.image is None:
            continue
        min_dpi = slot.min_dpi if slot.min_dpi is not None else _default_dpi()
        ppi = render.effective_ppi(
            ImageOps.exif_transpose(fill.image).size,
            window=placement.window or slot.source_window,
            cut=placement.cut,
            fit=fill.fit or slot.fit or "contain",
            rect=slot.rect,
        )
        if ppi >= min_dpi:
            continue
        detail = f"the source shows {ppi:.1f} ppi in the slot, its requirement is {min_dpi:g}"
        if hard_ppi:
            findings.append(_refusal("ppi_below_min", page.index, slot_id, detail))
        else:
            findings.append(_warning("low_ppi", page.index, slot_id, detail))
    return findings


def _default_dpi() -> float:
    """The print target a slot without its own ``min_dpi`` is produced for
    (``planner.DEFAULT_DPI``, spec/04: the 300 ppi target)."""
    from travelbook.publishing import planner

    return planner.DEFAULT_DPI


def check_result(result: render.RenderResult, plan) -> tuple[Finding, ...]:
    """The post-render rules: the pages against the plan, the sizes against
    the proof page, the fonts against the pinned files."""
    findings: list[Finding] = []
    if len(result.pages) != plan.page_count:
        findings.append(
            _refusal(
                "page_count_mismatch",
                None,
                None,
                f"{len(result.pages)} pages were drawn, the plan orders {plan.page_count}",
            )
        )
    for page in result.pages:
        if (page.width_mm, page.height_mm) != library.PAGE_MM:
            findings.append(
                _refusal(
                    "page_size_mismatch",
                    page.index,
                    None,
                    f"the page is {page.width_mm:g} x {page.height_mm:g} mm, the proof page is "
                    f"{library.PAGE_MM[0]:g} x {library.PAGE_MM[1]:g} mm",
                )
            )
    root = capacity.font_root().resolve()
    for font_file in result.fonts:
        path = (root / font_file).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            findings.append(
                _refusal(
                    "unembedded_font",
                    None,
                    None,
                    f"{font_file!r} is no file of the pinned fonts under the font root",
                )
            )
    return tuple(findings)


def refuse(findings) -> None:
    """Raise when any finding refuses: the caller stores no PDF past this."""
    blocking = [finding for finding in findings if finding.severity == REFUSAL]
    if not blocking:
        return
    first = blocking[0]
    codes = sorted({finding.code for finding in blocking})
    raise render.RenderRefusal(
        first.code,
        first.page if first.page is not None else 0,
        first.slot,
        f"{len(blocking)} preflight refusal(s): {', '.join(codes)}; {first.detail}",
    )


__all__ = ["REFUSAL", "WARNING", "Finding", "check", "check_result", "plan_finding", "refuse"]
