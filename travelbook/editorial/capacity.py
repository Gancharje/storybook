"""Editorial length guidance from the original v1.4 ten-template catalog.

Derived from contracts/templates.json, not a renderer or a layout decision.
The source catalog is unchanged. For each compatible text type and role,
estimate floor(0.8 * lines * characters_per_line / 7) words, at least one.
Lines = floor(height_mm * 72 / 25.4 / leading_pt); characters_per_line =
floor(width_mm * 72 / 25.4 / (font_pt * 0.6)). Use 7 characters per word
(including spacing) as a provisional RU/EN approximation. Not a fit guarantee.
S06 episode_title is mapped to the contract role title. Only roles allowed by
both the component registry and the original slot contribute.
"""

from travelbook.catalog import registry

TEMPLATE_SOURCE_SHA256 = "e66c706b11d77a34c20a17aabe5dd0d401f2f87a41b0b1fa6033a14ada8486f9"

# Unique estimated capacities for compatible slots in the original catalog.
# No slot geometry or template IDs are exposed to L5.
_CAPACITIES = {
    ("caption", "T03"): (7, 9, 10, 13, 17, 20, 44),
    ("caption", "T04"): (7, 9, 10, 13, 17, 19, 20, 25, 44),
    ("caption", "T05"): (7, 9, 10, 13, 17, 19, 20, 44),
    ("impression", "T05"): (22, 44),
    ("story", "T07"): (44, 50, 76, 81),
    ("story_2", "T07"): (44,),
    ("title", "T01"): (5, 7),
    ("title", "T10"): (3, 5, 7),
}

_BANDS = (("micro", 1, 7), ("short", 8, 20), ("medium", 21, 44), ("long", 45, 81))


def manifest():
    """Fresh, JSON-safe guidance for every registered text role/type pair."""
    result = []
    for component in sorted(registry.entries().values(), key=lambda row: row.id):
        if not component.id.startswith("T"):
            continue
        for role in sorted(component.slot_roles):
            estimates = _CAPACITIES.get((role, component.id), ())
            maximum = max(estimates, default=0)
            result.append(
                {
                    "type": component.id,
                    "role": role,
                    "supported_in_baseline": bool(estimates),
                    "estimated_slot_word_limits": list(estimates),
                    "bands": {
                        name: [low, min(high, maximum)]
                        for name, low, high in _BANDS
                        if low <= maximum
                    },
                }
            )
    return {
        "version": "v1.4-estimate-1",
        "source_sha256": TEMPLATE_SOURCE_SHA256,
        "unit": "words",
        "estimated_only": True,
        "exact_quotes_must_not_be_shortened": True,
        "roles": result,
    }
