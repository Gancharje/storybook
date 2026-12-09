"""The information graphics: what a request of I01–I09 or V11 draws, and the
decorations D01–D08 the templates place.

``render`` is the one entry point. It takes a request -- anything that
carries ``type``, ``payload``, ``producer`` and ``subject_ref``; a stored
request does -- and the slot it is drawn for, and returns a ``Graphic``. A
payload that does not hold the contract is refused; so is a number without
its unit, an unknown icon, a favorite that is nobody's explicit preference,
a callout anchored elsewhere, a process with too many steps, a route that is
not confirmed, and a decoration id, style, layer or clip the library does
not own. The refusals are ``Refusal``: a code that names why.

``sources`` hands in the bytes of named assets, for the one family that
measures pixels (I06); every other family is a pure function of the request
and the slot. ``callout_budget`` is the package's second answer: the text a
callout box holds -- the numbers the renderer lays it out with and that the
page pull requests' matcher decides feasibility with (PR-26).
"""

from __future__ import annotations

from collections.abc import Mapping

from travelbook.artwork.graphics.base import Graphic, Refusal, Slot
from travelbook.artwork.graphics.renderers import (
    PROCESS_MAX_STEPS,
    RENDERERS,
    CalloutBudget,
    callout_budget,
    render_family,
)
from travelbook.contracts.loader import payload_problems

DECOR_TYPES = ("D01", "D02", "D03", "D04", "D05", "D06", "D07", "D08")


def render_decor(request: object, slot: Slot) -> Graphic:
    """A decoration, placed at its fixed layer over the whole slot. The
    payload contract is checked here as for every type: a decoration asks for
    a style key and a template id, and this build owns one approved style."""
    # Imported here: the decor package draws through this package's writer,
    # and a module-level import would close a circle with it.
    from travelbook.artwork.decor.library import decor
    from travelbook.artwork.decor.placement import STYLE_KEY as DECOR_STYLE_KEY
    from travelbook.artwork.decor.placement import placement

    payload = getattr(request, "payload", None)
    kind = getattr(request, "type", None)
    if not isinstance(payload, Mapping) or not isinstance(kind, str):
        raise Refusal("payload", "the payload of a request is an object")
    problems = payload_problems(kind, payload)
    if problems:
        shown = "; ".join(f"{problem.path}: {problem.message}" for problem in problems[:4])
        raise Refusal("payload", f"the payload does not hold the form the contract asks: {shown}")
    style_key = payload.get("style_key")
    if style_key != DECOR_STYLE_KEY:
        raise Refusal("unknown_style", f"this build owns one decoration style, {DECOR_STYLE_KEY!r}")
    item = decor(kind)
    # The stamp's word (D05) is the template's fixed word: the producer that
    # reads the template record hands it to ``placement`` itself -- it is
    # never taken from the payload, which the model writes (ADR-0050).
    return placement(item, slot, item.z_order, None, template=payload.get("template_id"))


def render(request: object, slot: Slot, *, sources: Mapping | None = None) -> Graphic:
    """Draw the request for the slot; ``Graphic`` or ``Refusal``."""
    kind = getattr(request, "type", None)
    if not isinstance(kind, str):
        raise Refusal("unknown_type", "a request carries its type as an id")
    if kind in DECOR_TYPES:
        return render_decor(request, slot)
    return render_family(kind, request, slot, sources)


__all__ = [
    "DECOR_TYPES",
    "PROCESS_MAX_STEPS",
    "RENDERERS",
    "CalloutBudget",
    "Graphic",
    "Refusal",
    "Slot",
    "callout_budget",
    "render",
]
