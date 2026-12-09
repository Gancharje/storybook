"""How a decoration is placed for a slot: at its fixed layer, clipped as it says.

``placement`` is the only way a decoration reaches a page: it checks the
z-order against the fixed one of the decoration (a template cannot raise a
frame over a photo by placing it higher), checks the clip rectangle against
the slot, draws, and returns the drawing with its id and layer on it. The
payload contract of D01–D08 carries a style key and the template id; this
build owns exactly one approved style, and anything else is refused rather
than drawn in a hand the templates do not know.
"""

from __future__ import annotations

from travelbook.artwork.decor.library import Decor, decor
from travelbook.artwork.graphics.base import Graphic, Refusal, Slot
from travelbook.artwork.graphics.svg import Document

# The rectangle a drawing may be clipped to: (x, y, width, height), in mm,
# inside the slot.
Clip = tuple[float, float, float, float]

# The one style this build owns. A template asks for it by this key.
STYLE_KEY = "default"

_TOLERANCE = 1e-6


def placement(
    item: Decor | str,
    slot: Slot,
    z: int,
    clip: Clip | None,
    *,
    template: str | None = None,
    inscription: str | None = None,
    id_prefix: str | None = None,
) -> Graphic:
    """Draw ``item`` (a decoration or its id) for ``slot`` at layer ``z``,
    bounded by ``clip`` when the decoration's rule asks for it.

    The layer must be the fixed z-order of the decoration, and the clip, when
    given, must lie inside the slot; anything else is refused, not drawn.
    ``template`` is the ``template_id`` of the payload: the drawing records
    which template placed it. ``inscription`` is the template's word for the
    stamp (D05), which draws nothing without one. ``id_prefix`` names the
    drawing on the page: None keeps the decoration's name, and the page
    passes its own prefix for each placement, so two placements of one
    decoration cannot share an id.
    """
    found = decor(item) if not isinstance(item, Decor) else item
    if z != found.z_order:
        raise Refusal(
            "z_order",
            f"{found.id} is placed at z={z}; its fixed z-order is {found.z_order}",
        )
    rule = found.clip_rule
    if rule == "slot" and clip is None:
        clip = (0.0, 0.0, slot.width_mm, slot.height_mm)
    # The ids of the drawing are named for the decoration unless the page
    # names them: the same placement makes the same bytes, and two placements
    # of one decoration on a page carry the two prefixes the page gives them.
    document = Document(slot.width_mm, slot.height_mm, id_prefix=id_prefix or found.id.lower())
    if clip is not None:
        x, y, width, height = clip
        if not width > 0 or not height > 0:
            raise Refusal(
                "clip",
                f"the clip {clip!r} of {found.id} is empty: "
                "its width and its height are above zero",
            )
        inside = (
            x >= -_TOLERANCE
            and y >= -_TOLERANCE
            and x + width <= slot.width_mm + _TOLERANCE
            and y + height <= slot.height_mm + _TOLERANCE
        )
        if not inside:
            raise Refusal("clip", f"the clip {clip!r} of {found.id} lies outside its slot")
        with document.group() as group:
            group.clip_to(x, y, width, height)
            found.draw(document, slot.width_mm, slot.height_mm, inscription)
    else:
        found.draw(document, slot.width_mm, slot.height_mm, inscription)
    return document.finish(decor=found.id, z=z, template=template)


__all__ = ["STYLE_KEY", "Clip", "placement"]
