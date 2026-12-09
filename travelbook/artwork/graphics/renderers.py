"""The renderers of the information graphics I01–I09 and the schematic V11.

One renderer per family, each a pure function of its inputs: a request whose
payload passed the payload contract, and the slot it is drawn for. Before
anything is drawn the renderer re-checks, in order: first the invariants the
contract cannot say -- the ones these types live by --, then the payload
contract itself, then the drawing. A failure stops at the first gate:

* every number drawn is a number of the payload, written exactly (the units
  and the period travel with it); a number without its unit, a chart without
  its period, values of different units on one axis are refused;
* nothing is read out of a text: a label is drawn as it stands, and where the
  request carries no value the drawing carries no number;
* the pictograms come from the fixed vocabulary only, the favorite is drawn
  only for an explicit preference of L3, the callout is anchored to the
  subject of its slot, the process takes no more than the fixed maximum of
  steps, and the map draws the confirmed nodes and edges or nothing.

The texts of a ``Graphic`` are the text nodes of its SVG, exactly as they
were drawn: the document collects them. No clock, no network, no storage, no
model: the same request and slot give byte-identical SVG.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from math import ceil, sqrt

from travelbook.artwork.graphics import icons, palette, quantity
from travelbook.artwork.graphics.base import (
    ACCENT,
    HAIRLINE,
    INK,
    INK_SOFT,
    MIN_TYPE_MM,
    PAPER,
    Graphic,
    Refusal,
    Slot,
)
from travelbook.artwork.graphics.measure import text_width
from travelbook.artwork.graphics.svg import Document, coord
from travelbook.contracts.loader import payload_problems

# The fixed maximum of the process: more steps are refused, never cut.
PROCESS_MAX_STEPS = 6


# -- shared guards ---------------------------------------------------------


def _payload(request: object) -> Mapping:
    payload = getattr(request, "payload", None)
    if not isinstance(payload, Mapping):
        raise Refusal("payload", "the payload of a request is an object")
    return payload


def _field(payload: Mapping, key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value:
        raise Refusal("payload", f"{key} is a nonempty string")
    return value


def _measured(payload: Mapping, key: str) -> float:
    value = payload.get(key)
    if value is None:
        raise Refusal("payload", f"{key} is missing")
    if not quantity.is_number(value):
        raise Refusal("value", f"{key} is a finite number")
    return value


def _unit(payload: Mapping, key: str = "unit") -> str:
    value = payload.get(key)
    if not quantity.is_unit(value):
        raise Refusal("missing_unit", f"{key}: a number is drawn with its unit, or not at all")
    return value


def _collected(*groups: Sequence[object]) -> tuple[str, ...]:
    """The references the drawing rests on, in payload order, without doubles."""
    found: list[str] = []
    for group in groups:
        for item in group:
            if isinstance(item, str) and item:
                found.append(item)
    return tuple(dict.fromkeys(found))


def _contract(component_type: str, payload: Mapping) -> None:
    """The payload contract, checked again here: the caller validated the
    request, the renderer does not draw what it was not given."""
    problems = payload_problems(component_type, payload)
    if problems:
        shown = "; ".join(f"{problem.path}: {problem.message}" for problem in problems[:4])
        raise Refusal("payload", f"the payload does not hold the form the contract asks: {shown}")


# -- drawing helpers -------------------------------------------------------


def _finish(doc: Document, **kwargs: object) -> Graphic:
    """The drawing, refused when it does not fit: no renderer returns a
    drawing whose smallest type is below the minimum of spec/04 or whose text
    leaves the slot -- the page pull requests read a ``Graphic`` that fits."""
    made = doc.finish(**kwargs)
    if made.overflow:
        raise Refusal(
            "does_not_fit",
            f"{made.overflow[0]!r} does not fit the slot it is drawn for",
        )
    if made.min_font_mm is not None and made.min_font_mm < MIN_TYPE_MM:
        raise Refusal(
            "does_not_fit",
            f"the smallest type of this drawing is {made.min_font_mm:.2f} mm, "
            f"below the minimum of {MIN_TYPE_MM:.2f} mm",
        )
    return made


def _wrap(content: str, width_mm: float, size_mm: float, *, bold: bool = False) -> list[str]:
    """Break a label over lines of its measured width. The lines together
    carry every character of the label; a word longer than a line stands
    alone on it, and the box check refuses what even that cannot place."""
    lines: list[str] = []
    for paragraph in content.split("\n"):
        current = ""
        for word in paragraph.split(" "):
            candidate = f"{current} {word}" if current else word
            if text_width(candidate, size_mm, bold=bold) <= width_mm:
                current = candidate
                continue
            if current:
                lines.append(current)
            current = word
        lines.append(current)
    return lines


def _fit_lines(
    content: str,
    width: float,
    height: float | None,
    size: float,
    leading: float = 1.25,
    *,
    bold: bool = False,
) -> list[str]:
    """The lines of a label that fit the box it is drawn into: a line wider
    than the box, or a block taller than it, is refused -- the style is
    fixed (spec/04), so there is no smaller size to step down to."""
    lines = _wrap(content, width, size, bold=bold)
    widest = max((text_width(line, size, bold=bold) for line in lines), default=0.0)
    too_tall = height is not None and len(lines) * size * leading > height + 1e-9
    if widest > width + 1e-9 or too_tall:
        raise Refusal("does_not_fit", f"the label {content!r} does not fit its box")
    return lines


def _block(
    doc: Document,
    x: float,
    y: float,
    content: str,
    *,
    size: float,
    width: float,
    height: float | None = None,
    anchor: str = "start",
    fill: str = INK,
    weight: str = "normal",
    leading: float = 1.25,
) -> None:
    """A label wrapped over lines, drawn from the top of the block, inside
    the box ``width`` by ``height`` when a height is given."""
    lines = _fit_lines(content, width, height, size, leading, bold=weight == "bold")
    step = size * leading
    for index, line in enumerate(lines):
        doc.text(
            x,
            y + step * (index + 0.82),
            line,
            size=size,
            anchor=anchor,
            fill=fill,
            weight=weight,
        )


def _card(doc: Document) -> None:
    """The slot as a quiet card: paper under the drawing, a hairline around."""
    doc.rect(0, 0, doc.width_mm, doc.height_mm, fill=PAPER)
    doc.rect(
        0.2,
        0.2,
        doc.width_mm - 0.4,
        doc.height_mm - 0.4,
        fill="none",
        stroke=HAIRLINE,
        stroke_width="0.3",
    )


def _draw_icon(doc: Document, key: str, cx: float, cy: float, size_mm: float) -> None:
    """One icon of the vocabulary, centered at (cx, cy), scaled to ``size_mm``."""
    origin_x, origin_y = cx - size_mm / 2, cy - size_mm / 2
    with doc.group(
        transform=f"translate({coord(origin_x)} {coord(origin_y)}) scale({coord(size_mm / 10)})",
        stroke=INK,
        stroke_width="0.62",
        fill="none",
        stroke_linecap="round",
        stroke_linejoin="round",
    ):
        for shape in icons.ICONS[key]:
            attrs: dict[str, str] = {"fill": INK, "stroke": "none"} if shape.filled else {}
            if shape.kind == "circle":
                doc.circle(shape.at[0], shape.at[1], shape.at[2], **attrs)
            elif shape.kind == "line":
                doc.line(shape.at[0], shape.at[1], shape.at[2], shape.at[3], **attrs)
            elif shape.kind == "rect":
                # The vocabulary spells a rounded corner as a fifth measure;
                # a rect that carries one keeps it.
                corner = {"rx": f"{shape.at[4]:g}"} if len(shape.at) > 4 else {}
                doc.rect(shape.at[0], shape.at[1], shape.at[2], shape.at[3], **{**attrs, **corner})
            elif shape.kind in ("polyline", "polygon"):
                getattr(doc, shape.kind)(str(shape.at[0]), **attrs)
            elif shape.kind == "path":
                doc.path(shape.at[0], **attrs)
            else:
                raise ValueError(f"no such shape of an icon: {shape.kind}")


def _lines_centered(
    doc: Document,
    x: float,
    y_center: float,
    content: str,
    *,
    size: float,
    width: float,
    anchor: str = "start",
    fill: str = INK,
) -> None:
    """A wrapped label, vertically centered on ``y_center``."""
    lines = _wrap(content, width, size)
    step = size * 1.25
    top = y_center - step * len(lines) / 2
    _block(doc, x, top, content, size=size, width=width, anchor=anchor, fill=fill)


# -- families --------------------------------------------------------------


def _rating(request: object, slot: Slot, _sources: Mapping | None) -> Graphic:
    """I01: the category, or the exact scale value the person gave."""
    payload = _payload(request)
    label = _field(payload, "label")
    claim = payload.get("claim_ref")
    if not isinstance(claim, str) or not claim:
        raise Refusal("payload", "claim_ref is a reference")
    value = payload.get("numeric_value")
    doc = Document(slot.width_mm, slot.height_mm)
    _card(doc)
    if value is None:
        # A qualitative category: the label stands alone, no number anywhere.
        size = min(slot.height_mm * 0.34, 7.0)
        width = slot.width_mm * 0.88
        lines = _wrap(label, width, size)
        top = slot.height_mm * 0.14
        _block(
            doc,
            slot.width_mm * 0.5,
            top,
            label,
            size=size,
            width=width,
            anchor="middle",
        )
        # the rule sits under the label, wherever its lines ended
        rule_y = min(top + size * 1.25 * len(lines) + 1.6, slot.height_mm - 3.0)
        doc.rect(slot.width_mm * 0.14, rule_y, slot.width_mm * 0.72, 0.9, fill=ACCENT)
    else:
        number = _measured(payload, "numeric_value")
        unit = _unit(payload)
        low = _measured(payload, "scale_min")
        high = _measured(payload, "scale_max")
        if low >= high:
            raise Refusal("scale", "the scale of a rating rises from its minimum to its maximum")
        if not low <= number <= high:
            raise Refusal("range", f"{quantity.text(number)} lies outside the scale it names")
        size = min(slot.height_mm * 0.2, 4.0)
        _block(
            doc,
            slot.width_mm * 0.06,
            slot.height_mm * 0.08,
            label,
            size=size,
            width=slot.width_mm * 0.88,
        )
        bar_y = slot.height_mm * 0.58
        bar_x, bar_w = slot.width_mm * 0.1, slot.width_mm * 0.8
        doc.rect(bar_x, bar_y, bar_w, 1.4, fill=HAIRLINE)
        marker_x = bar_x + bar_w * (number - low) / (high - low)
        doc.circle(marker_x, bar_y + 0.7, 2.0, fill=ACCENT)
        value_line = f"{quantity.text(number)} {unit}"
        value_size = min(slot.height_mm * 0.24, 4.6)
        # The value sits over its marker; an end-of-scale value would run past
        # the slot, so the label is clamped inside it -- the marker stays
        # where the scale says, the label does not leave the card. A value
        # too wide for the whole slot is refused below (``does_not_fit``).
        half = text_width(value_line, value_size, bold=True) / 2
        label_x = min(max(marker_x, half + 0.4), slot.width_mm - half - 0.4)
        doc.text(
            label_x,
            bar_y - 2.4,
            value_line,
            size=value_size,
            anchor="middle",
            fill=ACCENT,
            weight="bold",
        )
        small = min(slot.height_mm * 0.16, 3.2)
        doc.text(bar_x, bar_y + 4.8, quantity.text(low), size=small, anchor="start", fill=INK_SOFT)
        doc.text(
            bar_x + bar_w, bar_y + 4.8, quantity.text(high), size=small, anchor="end", fill=INK_SOFT
        )
    _contract("I01", payload)
    return _finish(doc, sources=(claim,))


def _pictogram(request: object, slot: Slot, _sources: Mapping | None) -> Graphic:
    """I02: an icon of the fixed vocabulary with its label."""
    payload = _payload(request)
    label = _field(payload, "label")
    key = payload.get("icon_key")
    if not icons.has(key):
        raise Refusal("unknown_icon", f"{key!r} is not a name of the icon vocabulary")
    claim = payload.get("claim_ref")
    if not isinstance(claim, str) or not claim:
        raise Refusal("payload", "claim_ref is a reference")
    _contract("I02", payload)
    doc = Document(slot.width_mm, slot.height_mm)
    _card(doc)
    icon_mm = min(slot.height_mm * 0.62, slot.width_mm * 0.3, 16.0)
    icon_cx = icon_mm * 0.7 + 2.0
    _draw_icon(doc, key, icon_cx, slot.height_mm * 0.5, icon_mm)
    text_x = icon_cx + icon_mm * 0.5 + 3.0
    size = min(slot.height_mm * 0.24, 4.4)
    _lines_centered(
        doc,
        text_x,
        slot.height_mm * 0.5,
        label,
        size=size,
        width=slot.width_mm - text_x - 2.0,
    )
    return _finish(doc, sources=(claim,))


def _favorite(request: object, slot: Slot, _sources: Mapping | None) -> Graphic:
    """I03: the marker of an explicit preference, and nothing else."""
    payload = _payload(request)
    producer = getattr(request, "producer", None)
    if producer != "L3":
        raise Refusal(
            "not_explicit_preference",
            "a favorite is drawn for an explicit preference of L3, never from a photo choice",
        )
    label = _field(payload, "label")
    claim = payload.get("claim_ref")
    if not isinstance(claim, str) or not claim:
        raise Refusal("payload", "claim_ref is a reference")
    _contract("I03", payload)
    doc = Document(slot.width_mm, slot.height_mm)
    _card(doc)
    icon_mm = min(slot.height_mm * 0.6, 10.0)
    icon_cx = icon_mm * 0.8 + 2.0
    _draw_icon(doc, icons.FAVORITE_ICON, icon_cx, slot.height_mm * 0.5, icon_mm)
    text_x = icon_cx + icon_mm * 0.5 + 3.0
    size = min(slot.height_mm * 0.3, 5.0)
    _lines_centered(
        doc,
        text_x,
        slot.height_mm * 0.5,
        label,
        size=size,
        width=slot.width_mm - text_x - 2.0,
        fill=ACCENT,
    )
    return _finish(doc, sources=(claim,))


def _number(request: object, slot: Slot, _sources: Mapping | None) -> Graphic:
    """I04: one confirmed number, its unit and its label, large."""
    payload = _payload(request)
    label = _field(payload, "label")
    unit = _unit(payload)
    value = _measured(payload, "value")
    claim = payload.get("claim_ref")
    if not isinstance(claim, str) or not claim:
        raise Refusal("payload", "claim_ref is a reference")
    _contract("I04", payload)
    doc = Document(slot.width_mm, slot.height_mm)
    _card(doc)
    size = min(slot.height_mm * 0.15, 4.0)
    _block(
        doc,
        slot.width_mm * 0.5,
        slot.height_mm * 0.1,
        label,
        size=size,
        width=slot.width_mm * 0.88,
        anchor="middle",
        fill=INK_SOFT,
    )
    value_line = f"{quantity.text(value)} {unit}"
    # the number is sized to its slot: the measure is of the string, not the
    # value, and carries the safety margin
    fit = slot.width_mm * 0.92 / text_width(value_line, 1.0, bold=True)
    doc.text(
        slot.width_mm * 0.5,
        slot.height_mm * 0.6,
        value_line,
        size=min(slot.height_mm * 0.4, slot.width_mm * 0.3, fit),
        anchor="middle",
        weight="bold",
    )
    return _finish(doc, sources=(claim,))


@dataclass(frozen=True, slots=True)
class CalloutBudget:
    """What a callout box holds, and the layout it is drawn with.

    ``lines`` and ``chars`` are the budget PR-26's matcher decides with: the
    lines the box's height holds at the layout's type, and the characters of
    the style's prose it holds over them. The rest is the drawing the
    renderer makes from the same numbers, so what the budget promises is
    what the drawing does -- the two cannot drift.
    """

    lines: int
    chars: int
    box_x: float
    box_y: float
    box_w: float
    box_h: float
    fit_w: float
    size: float
    leading: float


def callout_budget(width_mm: float, height_mm: float) -> CalloutBudget:
    """The text a callout box of this slot size holds: a pure function of the
    size. ``CalloutBudget.lines`` and ``.chars`` are the numbers the reviews
    recorded (a 100 x 24 slot holds two lines, 44 characters); the renderer
    lays the box out with the very same numbers.

    The characters are counted by one unit: the average advance of a
    character of the style's prose, measured in the pinned Lato regular (the
    weight the callout's text draws in) over the lowercase letters and the
    digits, 0.5173 em, carried with the measure's safety margin of 2 % --
    the margin the drawn width carries too, so a line of the budgeted
    characters measures within the fit width exactly as the renderer
    measures it. Without the font files the renderer's own fallback measures
    every character wider (``LETTER_MAX``); the budget stays the contract of
    record, and the production image carries the fonts (``artwork.E001``).
    """
    # The text box on the card: the left of the slot stays for the anchor's
    # leader, the box takes its share of the width (minus the margin to the
    # card's edge) and of the height, raised from the bottom.
    box_x = width_mm * 0.44
    box_w = width_mm * 0.54 - 2.0
    box_y = height_mm * 0.18
    box_h = height_mm * 0.64
    # The type is a third of the box's height, never above 4.2 mm; the lines
    # stand 1.3 em apart.
    size = min(box_h / 3.5, 4.2)
    leading = 1.3
    # The characters: the text measures against the box minus its inset, and
    # one line holds what the unit measures into that width.
    fit_w = box_w - 3.0
    unit = size * 0.5173 * 1.02
    # Below the smallest type of spec/04 the renderer refuses the drawing:
    # the box holds nothing, and the budget says so.
    if size < MIN_TYPE_MM:
        lines, chars_per_line = 0, 0
    else:
        lines = int((box_h + 1e-9) // (size * leading))
        chars_per_line = int((fit_w + 1e-9) // unit)
    return CalloutBudget(
        lines=lines,
        chars=lines * chars_per_line,
        box_x=box_x,
        box_y=box_y,
        box_w=box_w,
        box_h=box_h,
        fit_w=fit_w,
        size=size,
        leading=leading,
    )


def _callout(request: object, slot: Slot, _sources: Mapping | None) -> Graphic:
    """I05: a callout anchored to the subject of the slot it belongs to."""
    payload = _payload(request)
    subject = payload.get("subject_ref")
    request_subject = getattr(request, "subject_ref", None)
    if not isinstance(subject, str) or request_subject != subject or slot.subject_ref != subject:
        raise Refusal("anchor_subject", "a callout, its request and its slot name the same subject")
    content = _field(payload, "text")
    claim = payload.get("claim_ref")
    if not isinstance(claim, str) or not claim:
        raise Refusal("payload", "claim_ref is a reference")
    _contract("I05", payload)
    doc = Document(slot.width_mm, slot.height_mm)
    _card(doc)
    # The box, its type and its fit are the budget's own numbers: the layout
    # here is what ``callout_budget`` answers, never a second copy of it.
    budget = callout_budget(slot.width_mm, slot.height_mm)
    lines = _fit_lines(content, budget.fit_w, budget.box_h, budget.size, leading=budget.leading)
    step = budget.size * budget.leading
    # The safe leader: inside the slot, from a dot at the left edge to the
    # box, with a horizontal elbow.
    anchor_x, anchor_y = slot.width_mm * 0.06, slot.height_mm * 0.5
    elbow_y = min(max(slot.height_mm * 0.5, budget.box_y), budget.box_y + budget.box_h)
    with doc.group(**{"stroke": ACCENT, "stroke-width": "0.45", "fill": "none"}):
        doc.path(
            f"M {coord(anchor_x)} {coord(anchor_y)} "
            f"L {coord(budget.box_x * 0.55)} {coord(elbow_y)} "
            f"L {coord(budget.box_x)} {coord(elbow_y)}"
        )
    doc.circle(anchor_x, anchor_y, 1.1, fill=ACCENT)
    doc.rect(
        budget.box_x,
        budget.box_y,
        budget.box_w,
        budget.box_h,
        fill=PAPER,
        stroke=INK,
        stroke_width="0.4",
    )
    y0 = budget.box_y + (budget.box_h - step * len(lines)) / 2 + budget.size * 0.85
    for index, line in enumerate(lines):
        doc.text(budget.box_x + 1.6, y0 + step * index, line, size=budget.size, anchor="start")
    return _finish(doc, sources=(claim,))


def _swatches(request: object, slot: Slot, sources: Mapping | None) -> Graphic:
    """I06: the palette as it was measured from the source assets."""
    payload = _payload(request)
    asset_ids = payload.get("asset_ids")
    if (
        not isinstance(asset_ids, list)
        or not asset_ids
        or not all(isinstance(item, str) and item for item in asset_ids)
    ):
        raise Refusal("payload", "asset_ids is a nonempty list of references")
    count = payload.get("count")
    if not isinstance(count, int) or isinstance(count, bool) or not 3 <= count <= 8:
        raise Refusal("payload", "count is a whole number from 3 to 8")
    named: dict[str, bytes] = {}
    missing: list[str] = []
    if isinstance(sources, Mapping):
        for asset_id in asset_ids:
            data = sources.get(asset_id)
            if isinstance(data, bytes) and data:
                named[asset_id] = data
                continue
            missing.append(asset_id)
    else:
        missing = list(asset_ids)
    if missing:
        raise Refusal(
            "missing_sources",
            "the palette is measured from its assets: no bytes were given for "
            + ", ".join(missing),
        )
    try:
        colors = palette.measured(list(named.values()), count)
    except ValueError as error:
        raise Refusal("unreadable_source", str(error)) from error
    _contract("I06", payload)
    doc = Document(slot.width_mm, slot.height_mm)
    _card(doc)
    # The swatches stand inside the card, so its hairline stays visible
    # around them.
    inset = 0.7
    width = (slot.width_mm - inset * 2) / len(colors)
    for index, color in enumerate(colors):
        doc.rect(
            inset + index * width,
            slot.height_mm * 0.25,
            width,
            slot.height_mm * 0.5,
            fill=palette.hex_of(color),
        )
    return _finish(doc, sources=tuple(named))


def _chart(request: object, slot: Slot, _sources: Mapping | None) -> Graphic:
    """I07: bars from the measured values of one period and one unit. The
    values are zero and above: a negative value is refused, not folded to a
    length; a value of zero draws no bar."""
    payload = _payload(request)
    unit = _unit(payload)
    period = payload.get("period")
    if not isinstance(period, str) or not period:
        raise Refusal("missing_period", "period: a chart names the period of its values")
    items = payload.get("items")
    if not isinstance(items, list) or len(items) < 2:
        raise Refusal("payload", "items is a list of at least two values")
    rows: list[tuple[str, float, str]] = []
    for item in items:
        if not isinstance(item, Mapping):
            raise Refusal("payload", "every value is an object")
        if "unit" in item and item["unit"] != unit:
            raise Refusal(
                "incomparable_units",
                "not one axis: the units differ",
            )
        label = item.get("label")
        value = item.get("value")
        claim = item.get("claim_ref")
        if not isinstance(label, str) or not label:
            raise Refusal("payload", "every value carries a label")
        if not quantity.is_number(value):
            raise Refusal("payload", "every value carries a finite number")
        if value < 0:
            raise Refusal(
                "negative_value",
                "a chart draws what was measured: its values are zero and above",
            )
        if not isinstance(claim, str) or not claim:
            raise Refusal("payload", "every value carries its claim")
        rows.append((label, value, claim))
    _contract("I07", payload)
    doc = Document(slot.width_mm, slot.height_mm)
    _card(doc)
    head_size = min(slot.height_mm * 0.1, 3.6)
    doc.text(
        slot.width_mm * 0.04, head_size * 1.7, period, size=head_size, anchor="start", fill=INK_SOFT
    )
    doc.text(
        slot.width_mm * 0.96,
        head_size * 1.7,
        unit,
        size=head_size,
        anchor="end",
        fill=ACCENT,
        weight="bold",
    )
    top = head_size * 2.8
    bottom = slot.height_mm - 3.0
    label_w = min(slot.width_mm * 0.36, 42.0)
    bar_x = label_w + 3.0
    bar_max = max(2.0, slot.width_mm - bar_x - 12.0)
    row_h = (bottom - top) / len(rows)
    bar_h = min(row_h * 0.55, 7.0)
    small = min(head_size, row_h * 0.4)
    largest = max((value for _label, value, _claim in rows), default=0.0) or 1.0
    for index, (label, value, _claim) in enumerate(rows):
        y = top + row_h * index + (row_h - bar_h) / 2
        doc.text(label_w, y + bar_h * 0.78, label, size=small, anchor="end")
        doc.rect(bar_x, y, bar_max, bar_h, fill="none", stroke=HAIRLINE, stroke_width="0.3")
        reach = bar_max * value / largest
        if reach > 0:
            doc.rect(bar_x, y, reach, bar_h, fill=ACCENT)
        doc.text(
            bar_x + reach + 1.6, y + bar_h * 0.78, quantity.text(value), size=small, anchor="start"
        )
    return _finish(doc, sources=_collected(row[2] for row in rows))


def _process(request: object, slot: Slot, _sources: Mapping | None) -> Graphic:
    """I08: the confirmed steps, numbered, no more than the fixed maximum."""
    payload = _payload(request)
    steps = payload.get("steps")
    if not isinstance(steps, list):
        raise Refusal("payload", "steps is a list")
    if len(steps) > PROCESS_MAX_STEPS:
        raise Refusal(
            "too_many_steps", f"a process draws at most {PROCESS_MAX_STEPS} steps, never more"
        )
    if len(steps) < 2:
        raise Refusal("payload", "steps is a list of at least two steps")
    labels: list[str] = []
    claims: list[str] = []
    for step in steps:
        if not isinstance(step, Mapping):
            raise Refusal("payload", "every step is an object")
        label = step.get("label")
        claim = step.get("claim_ref")
        if not isinstance(label, str) or not label:
            raise Refusal("payload", "every step carries a label")
        if not isinstance(claim, str) or not claim:
            raise Refusal("payload", "every step carries its claim")
        labels.append(label)
        claims.append(claim)
    _contract("I08", payload)
    doc = Document(slot.width_mm, slot.height_mm)
    _card(doc)
    if slot.width_mm >= slot.height_mm:
        cell = slot.width_mm / len(labels)
        # The step's number is sized by the step's pitch, never by the
        # circle: a common slot takes the full six steps, at or above the
        # minimum type of spec/04.
        digit = max(MIN_TYPE_MM, min(3.4, cell * 0.18))
        radius = max(digit * 0.62, min(cell * 0.14, slot.height_mm * 0.17, 5.0))
        y = slot.height_mm * 0.3
        size = max(MIN_TYPE_MM, min(slot.height_mm * 0.1, cell * 0.1 + 1.4, 3.4))
        for index, label in enumerate(labels):
            cx = cell * (index + 0.5)
            doc.circle(cx, y, radius, fill="none", stroke=ACCENT, stroke_width="0.5")
            doc.text(
                cx,
                y + radius * 0.42,
                str(index + 1),
                size=digit,
                anchor="middle",
                fill=ACCENT,
                weight="bold",
            )
            if index:
                doc.line(
                    cell * (index - 0.5) + radius + 1.5,
                    y,
                    cx - radius - 1.5,
                    y,
                    stroke=HAIRLINE,
                    stroke_width="0.45",
                )
            _block(
                doc,
                cx,
                y + radius + 1.6,
                label,
                size=size,
                width=cell - 2.4,
                height=slot.height_mm - (y + radius + 1.6),
                anchor="middle",
            )
    else:
        row = slot.height_mm / len(labels)
        digit = max(MIN_TYPE_MM, min(3.4, row * 0.22))
        radius = max(digit * 0.62, min(row * 0.16, slot.width_mm * 0.1, 5.0))
        x = slot.width_mm * 0.1
        size = max(MIN_TYPE_MM, min(row * 0.22, 3.6))
        for index, label in enumerate(labels):
            cy = row * (index + 0.5)
            doc.circle(x, cy, radius, fill="none", stroke=ACCENT, stroke_width="0.5")
            doc.text(
                x,
                cy + radius * 0.42,
                str(index + 1),
                size=digit,
                anchor="middle",
                fill=ACCENT,
                weight="bold",
            )
            if index:
                doc.line(
                    x,
                    row * (index - 0.5) + radius + 1.2,
                    x,
                    cy - radius - 1.2,
                    stroke=HAIRLINE,
                    stroke_width="0.45",
                )
            width = slot.width_mm - x - radius - 4.0
            lines = _fit_lines(label, width, row, size)
            _block(
                doc,
                x + radius + 2.4,
                cy - size * len(lines) * 0.6,
                label,
                size=size,
                width=width,
                height=row,
            )
    return _finish(doc, sources=_collected(claims))


def _rendered(value: object) -> str:
    """A comparison cell, written as it was given. A boolean is refused: the
    contract allows one and no wording of this build draws it, so the drawing
    would have to choose a language the request never named (a contract gap,
    recorded in ``docs/decisions.md``)."""
    if isinstance(value, bool):
        raise Refusal(
            "payload",
            "a comparison cell of true or false has no wording in this build; "
            "the request carries the wording itself",
        )
    if quantity.is_number(value):
        return quantity.text(value)
    if isinstance(value, str):
        return value
    if isinstance(value, list) and all(isinstance(item, str) and item for item in value):
        return ", ".join(value)
    raise Refusal("payload", "a comparison cell is a number, a text, or a list of texts")


def _comparison(request: object, slot: Slot, _sources: Mapping | None) -> Graphic:
    """I09: the subjects on one common axis, as a small table."""
    payload = _payload(request)
    basis = _field(payload, "basis")
    unit = payload.get("unit")
    if unit is not None and not quantity.is_unit(unit):
        raise Refusal("payload", "unit is a unit or nothing")
    items = payload.get("items")
    if not isinstance(items, list) or len(items) < 2:
        raise Refusal("payload", "items is a list of at least two subjects")
    rows: list[tuple[str, str, str]] = []
    numeric = False
    for item in items:
        if not isinstance(item, Mapping):
            raise Refusal("payload", "every subject is an object")
        if "unit" in item and item["unit"] != unit:
            raise Refusal(
                "incomparable_units",
                "not one axis: the units differ",
            )
        label = item.get("label")
        claim = item.get("claim_ref")
        if not isinstance(label, str) or not label:
            raise Refusal("payload", "every subject carries a label")
        if not isinstance(claim, str) or not claim:
            raise Refusal("payload", "every subject carries its claim")
        numeric = numeric or quantity.is_number(item.get("value"))
        rows.append((label, _rendered(item.get("value")), claim))
    if numeric and unit is None:
        raise Refusal("missing_unit", "a comparison of numbers names the unit they share")
    _contract("I09", payload)
    doc = Document(slot.width_mm, slot.height_mm)
    _card(doc)
    head_size = min(slot.height_mm * 0.12, 4.2)
    _block(
        doc,
        slot.width_mm * 0.04,
        slot.height_mm * 0.06,
        basis,
        size=head_size,
        width=slot.width_mm * 0.7,
        weight="bold",
    )
    if unit is not None:
        doc.text(
            slot.width_mm * 0.96,
            slot.height_mm * 0.06 + head_size * 1.3,
            unit,
            size=head_size * 0.85,
            anchor="end",
            fill=ACCENT,
        )
    top = slot.height_mm * 0.22
    row_h = (slot.height_mm - top - 3.0) / len(rows)
    label_w = slot.width_mm * 0.46
    size = min(head_size, row_h * 0.4)
    for index, (label, cell, _claim) in enumerate(rows):
        y = top + row_h * index
        doc.line(
            slot.width_mm * 0.04, y, slot.width_mm * 0.96, y, stroke=HAIRLINE, stroke_width="0.3"
        )
        # The top of a block follows its lines: a cell of two lines is
        # centred on its row, so the next row keeps its clear space.
        label_lines = _fit_lines(label, label_w - 4.0, row_h, size)
        cell_lines = _fit_lines(cell, slot.width_mm - label_w - 4.0, row_h, size)
        _block(
            doc,
            label_w - 2.0,
            y + (row_h - len(label_lines) * size * 1.25) / 2,
            label,
            size=size,
            width=label_w - 4.0,
            height=row_h,
            anchor="end",
        )
        _block(
            doc,
            label_w + 2.0,
            y + (row_h - len(cell_lines) * size * 1.25) / 2,
            cell,
            size=size,
            width=slot.width_mm - label_w - 4.0,
            height=row_h,
        )
    return _finish(doc, sources=_collected(row[2] for row in rows))


# The rectangle a map label may occupy: grown node boxes, placed labels and
# the slot itself must keep this much distance from it, in millimetres.
_EDGE_CLEAR = 0.3
# Where along an edge a label is looked for: the middle first, then outward,
# always the same order -- no clock, no random.
_T_SAMPLES = (0.5, 0.35, 0.65, 0.2, 0.8, 0.05, 0.95)


def _grown(box: tuple[float, float, float, float], margin: float):
    x0, y0, x1, y1 = box
    return (x0 - margin, y0 - margin, x1 + margin, y1 + margin)


def _span_inside(
    x1: float, y1: float, x2: float, y2: float, box: tuple[float, float, float, float]
) -> tuple[float, float] | None:
    """The ``[t0, t1]`` of the segment from (x1, y1) to (x2, y2) inside the
    box, or None when none of it is."""
    t0, t1 = 0.0, 1.0
    for start, delta, low, high in (
        (x1, x2 - x1, box[0], box[2]),
        (y1, y2 - y1, box[1], box[3]),
    ):
        if abs(delta) < 1e-9:
            if start < low or start > high:
                return None
        else:
            first, second = (low - start) / delta, (high - start) / delta
            if first > second:
                first, second = second, first
            t0, t1 = max(t0, first), min(t1, second)
    return (t0, t1) if t0 < t1 else None


def _free_of(
    rect: tuple[float, float, float, float],
    boxes: list[tuple[float, float, float, float]],
    placed: list[tuple[float, float, float, float]],
    slot: Slot,
) -> bool:
    """Whether the rectangle meets no node box, no label placed before it,
    and stays inside the slot."""
    x0, y0, x1, y1 = rect
    if x0 < 0.2 or y0 < 0.2 or x1 > slot.width_mm - 0.2 or y1 > slot.height_mm - 0.2:
        return False
    clear = _EDGE_CLEAR
    for other in (*boxes, *placed):
        ox0, oy0, ox1, oy1 = other
        # The clearance itself is a boundary: an offset the geometry computed
        # lands exactly on it, so the comparison forgives the last bit.
        apart_x = x1 + clear <= ox0 + 1e-9 or ox1 + clear <= x0 + 1e-9
        apart_y = y1 + clear <= oy0 + 1e-9 or oy1 + clear <= y0 + 1e-9
        if not (apart_x or apart_y):
            return False
    return True


def _crosses(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    rect: tuple[float, float, float, float],
    clear: float,
) -> bool:
    """Whether the segment meets the rectangle, which is grown by ``clear``
    first: the slab method, as ``_span_inside`` above."""
    x0, y0, rx1, ry1 = rect
    x0, y0, rx1, ry1 = x0 - clear, y0 - clear, rx1 + clear, ry1 + clear
    dx, dy = x2 - x1, y2 - y1
    t0, t1 = 0.0, 1.0
    for delta, start, low, high in ((dx, x1, x0, rx1), (dy, y1, y0, ry1)):
        if abs(delta) < 1e-9:
            if start < low or start > high:
                return False
        else:
            first, second = (low - start) / delta, (high - start) / delta
            if first > second:
                first, second = second, first
            t0, t1 = max(t0, first), min(t1, second)
            if t0 > t1:
                return False
    return t0 <= t1


def _occupied(
    cx: float,
    cy: float,
    dx: float,
    dy: float,
    boxes: list[tuple[float, float, float, float]],
    half_w: float,
    half_h: float,
    clear: float,
    limit: float,
) -> list[tuple[float, float]]:
    """The merged stretches of the ray from (cx, cy) along (dx, dy) -- within
    ``limit`` -- on which a rectangle of these half sizes, centred there,
    meets a box."""
    intervals: list[list[float]] = []
    for x0, y0, x1, y1 in boxes:
        low_x, high_x = x0 - half_w - clear, x1 + half_w + clear
        low_y, high_y = y0 - half_h - clear, y1 + half_h + clear
        t0, t1 = 0.0, limit
        inside = True
        for delta, start, low, high in ((dx, cx, low_x, high_x), (dy, cy, low_y, high_y)):
            if abs(delta) < 1e-9:
                if start < low or start > high:
                    inside = False
                    break
            else:
                first, second = (low - start) / delta, (high - start) / delta
                if first > second:
                    first, second = second, first
                t0, t1 = max(t0, first), min(t1, second)
        if inside and t1 >= t0 and t1 >= 0:
            intervals.append([max(t0, 0.0), min(t1, limit)])
    intervals.sort()
    merged: list[list[float]] = []
    for start, end in intervals:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]


def _label_anchor(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    from_box: tuple[float, float, float, float],
    to_box: tuple[float, float, float, float],
    boxes: list[tuple[float, float, float, float]],
    lines: list[tuple[float, float, float, float]],
    placed: list[tuple[float, float, float, float]],
    slot: Slot,
    width: float,
    height: float,
    pitch: float,
) -> tuple[float, float, tuple[float, float, float, float]] | None:
    """A free rectangle for one edge label, which belongs to this edge: on
    the free part of the edge first -- the part outside the node boxes grown
    by a margin, where no label was placed before -- then on one side and the
    other of the edge's midpoint, each at the smallest offset that clears the
    boxes. The lines of the other edges are obstacles like the boxes are.
    None when nothing within one pitch of the edge fits."""
    dx, dy = x2 - x1, y2 - y1
    length = sqrt(dx * dx + dy * dy)
    if length < 1e-9:
        return None  # an edge to the node it starts at has no free part
    px, py = -dy / length, dx / length
    half_w, half_h = width / 2, height / 2

    def clear_at(cx: float, cy: float) -> tuple[float, float, float, float] | None:
        rect = (cx - half_w, cy - half_h, cx + half_w, cy + half_h)
        if not _free_of(rect, boxes, placed, slot):
            return None
        for line in lines:
            if _crosses(*line, rect, _EDGE_CLEAR):
                return None
        return rect

    # The free part: out of the box the edge starts at, before the box it
    # ends at, both grown so a label on the edge keeps off the borders.
    margin = half_h + 1.0
    free_start, free_end = 0.0, 1.0
    left = _span_inside(x1, y1, x2, y2, _grown(from_box, margin))
    if left is not None:
        free_start = max(free_start, left[1])
    right = _span_inside(x1, y1, x2, y2, _grown(to_box, margin))
    if right is not None:
        free_end = min(free_end, right[0])
    if free_start < free_end:
        for share in _T_SAMPLES:
            on_edge = free_start + (free_end - free_start) * share
            cx, cy = x1 + on_edge * dx, y1 + on_edge * dy
            rect = clear_at(cx, cy)
            if rect is not None:
                return (cx, cy, rect)
    # Off the edge: both sides of the midpoint, at the smallest offset that
    # clears the boxes. The walk stops where the next occupied band begins
    # along the ray -- a label never skips an occupied band to land in a
    # later one, far from its own edge.
    mid_x, mid_y = x1 + 0.5 * dx, y1 + 0.5 * dy
    step = height + 1.6
    for side in (1, -1):
        occupied = _occupied(
            mid_x, mid_y, px * side, py * side, boxes, half_w, half_h, _EDGE_CLEAR, pitch
        )
        band_start, band_end = 0.0, pitch
        for start, end in occupied:
            if start > band_start:
                band_end = start  # the walk stops where this occupied band begins
                break
            band_start = end
        if band_start >= band_end:
            continue  # occupied all the way to the limit: no free band
        offset = band_start
        while offset < band_end:
            cx, cy = mid_x + px * side * offset, mid_y + py * side * offset
            rect = clear_at(cx, cy)
            if rect is not None:
                return (cx, cy, rect)
            offset += step
    return None


def _map(request: object, slot: Slot, _sources: Mapping | None) -> Graphic:
    """V11: the schematic of the confirmed nodes and edges, no geography."""
    payload = _payload(request)
    if payload.get("schematic") is not True:
        raise Refusal("not_schematic", "this map is a schematic; it claims no geography")
    nodes = payload.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        raise Refusal("payload", "nodes is a nonempty list")
    edges = payload.get("edges")
    if not isinstance(edges, list):
        raise Refusal("payload", "edges is a list")
    labels: dict[str, str] = {}
    node_sources: list[str] = []
    for node in nodes:
        if not isinstance(node, Mapping):
            raise Refusal("payload", "every node is an object")
        node_id = node.get("id")
        if not isinstance(node_id, str) or not node_id:
            raise Refusal("payload", "every node carries an id")
        if node_id in labels:
            raise Refusal("duplicate", f"the node {node_id!r} is named twice")
        label = node.get("label")
        refs = node.get("source_refs")
        if not isinstance(label, str) or not label:
            raise Refusal("payload", "every node carries a label")
        if (
            not isinstance(refs, list)
            or not refs
            or not all(isinstance(item, str) and item for item in refs)
        ):
            raise Refusal("payload", "every node names its sources")
        labels[node_id] = label
        node_sources.extend(refs)
    relations: list[tuple[str, str, str]] = []
    edge_sources: list[str] = []
    for edge in edges:
        if not isinstance(edge, Mapping):
            raise Refusal("payload", "every edge is an object")
        start, end, relation = edge.get("a"), edge.get("b"), edge.get("relation")
        refs = edge.get("source_refs")
        if not isinstance(start, str) or not isinstance(end, str) or not start or not end:
            raise Refusal("payload", "every edge names its ends")
        if start not in labels or end not in labels:
            raise Refusal(
                "no_route",
                f"the edge {start!r} - {end!r} names a node the request does not carry",
            )
        if start == end:
            raise Refusal(
                "self_route",
                f"the edge {start!r} - {end!r} leads from a node to itself",
            )
        if not isinstance(relation, str) or not relation:
            raise Refusal("payload", "every edge names its relation")
        if (
            not isinstance(refs, list)
            or not refs
            or not all(isinstance(item, str) and item for item in refs)
        ):
            raise Refusal("payload", "every edge names its sources")
        relations.append((start, end, relation))
        edge_sources.extend(refs)
    _contract("V11", payload)
    # A schematic layout: the nodes in the order they were confirmed, on a
    # grid. No coordinate of the world is drawn anywhere.
    count = len(labels)
    columns = ceil(sqrt(count))
    rows = ceil(count / columns)
    margin, gap = 5.0, 2.5
    cell_w = (slot.width_mm - margin * 2) / columns
    cell_h = (slot.height_mm - margin * 2 - gap * (rows - 1)) / rows
    doc = Document(slot.width_mm, slot.height_mm)
    _card(doc)
    positions = {
        node_id: (
            margin + cell_w * (index % columns + 0.5),
            margin + (cell_h + gap) * (index // columns) + cell_h * 0.5,
        )
        for index, node_id in enumerate(labels)
    }
    label_size = min(cell_h * 0.3, 3.4)
    box_w = min(cell_w * 0.86, 34.0)
    box_h = min(cell_h * 0.6, 12.0)
    # The relation is never written below the minimum type of spec/04; a
    # grid too dense for it is refused below, not drawn small.
    relation_size = max(MIN_TYPE_MM, min(3.4, cell_h * 0.22))
    boxes = {
        node_id: (cx - box_w / 2, cy - box_h / 2, cx + box_w / 2, cy + box_h / 2)
        for node_id, (cx, cy) in positions.items()
    }
    # First the edges, then each relation on the free part of its edge -- the
    # label belongs to that one edge -- and the boxes last: a label can never
    # erase a border, because the border is drawn after it. Nothing within
    # one pitch of the edge fits, the map is refused.
    segments: dict[tuple[str, str], tuple[float, float, float, float]] = {}
    for start, end, _relation in relations:
        (x1, y1), (x2, y2) = positions[start], positions[end]
        segments[(start, end)] = (x1, y1, x2, y2)
        doc.line(x1, y1, x2, y2, stroke=INK_SOFT, stroke_width="0.4")
    # Every label is placed before anything of it is drawn: a map on which
    # one relation finds no place is refused whole, never half drawn.
    placed: list[tuple[float, float, float, float]] = []
    anchors: list[tuple[float, float, float, float, str]] = []
    for start, end, relation in relations:
        (x1, y1), (x2, y2) = positions[start], positions[end]
        halo_w = max(8.0, text_width(relation, relation_size) + 2.4)
        halo_h = relation_size * 2
        lines = [
            segment
            for (a, b), segment in segments.items()
            if {a, b} != {start, end}  # the label may sit on its own edge
        ]
        found = _label_anchor(
            x1,
            y1,
            x2,
            y2,
            boxes[start],
            boxes[end],
            list(boxes.values()),
            lines,
            placed,
            slot,
            halo_w,
            halo_h,
            max(cell_w, cell_h + gap),
        )
        if found is None:
            raise Refusal(
                "does_not_fit",
                f"the relation {relation!r} of the edge {start!r} - {end!r} "
                "has no free place on this map",
            )
        cx, cy, rect = found
        placed.append(rect)
        anchors.append((cx, cy, halo_w, halo_h, relation))
    for cx, cy, halo_w, halo_h, relation in anchors:
        doc.rect(cx - halo_w / 2, cy - halo_h / 2, halo_w, halo_h, fill=PAPER, opacity="0.92")
        doc.text(
            cx,
            cy + relation_size * 0.36,
            relation,
            size=relation_size,
            anchor="middle",
            fill=INK_SOFT,
        )
    for node_id, (cx, cy) in positions.items():
        doc.rect(
            cx - box_w / 2,
            cy - box_h / 2,
            box_w,
            box_h,
            fill=PAPER,
            stroke=ACCENT,
            stroke_width="0.55",
        )
        _block(
            doc,
            cx,
            cy - box_h / 2 + box_h * 0.14,
            labels[node_id],
            size=label_size,
            width=box_w - 2.0,
            height=box_h * 0.86,
            anchor="middle",
        )
    return _finish(doc, sources=_collected(node_sources, edge_sources))


RENDERERS: dict[str, Callable[[object, Slot, Mapping | None], Graphic]] = {
    "I01": _rating,
    "I02": _pictogram,
    "I03": _favorite,
    "I04": _number,
    "I05": _callout,
    "I06": _swatches,
    "I07": _chart,
    "I08": _process,
    "I09": _comparison,
    "V11": _map,
}


def render_family(
    component_type: str, request: object, slot: Slot, sources: Mapping | None = None
) -> Graphic:
    """Render the family of ``component_type``; refused when no renderer of
    this package draws it."""
    renderer = RENDERERS.get(component_type)
    if renderer is None:
        raise Refusal("unknown_type", f"no renderer of this package draws {component_type!r}")
    return renderer(request, slot, sources)


__all__ = ["PROCESS_MAX_STEPS", "RENDERERS", "CalloutBudget", "callout_budget", "render_family"]
