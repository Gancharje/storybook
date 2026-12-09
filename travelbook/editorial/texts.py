"""Text components: what the host makes of an accepted block of the writing.

The writing of L5 is the one prose that is its own (ADR-0015): a block does
not have to quote anybody. The host binds it to what the plan said of it --
the type, the role, the subject and the scope of the text spec it fills, and
the sources it cites -- and asks the catalog for two records: the text
request and, for it, the text component. They are made together, because the
payload of a text request is the text (spec/03).

The visual links of a block are kept with the manuscript (``models``): they
say which visual a text belongs to, which the planner reads; they are not
a dependency of production.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from travelbook.catalog import lifecycle
from travelbook.catalog import services as catalog

if TYPE_CHECKING:
    from travelbook.catalog.models import Component
    from travelbook.editorial.write_validation import Block

# L5 is the one that writes; the catalog checks that no other layer does.
PRODUCER = "L5"
PRIORITY = "normal"


def request_item(
    block: Block,
    spec: Any,
    *,
    path: str = "$",
) -> dict:
    """The request a block is made into, on the wire. ``spec`` is the text
    spec the block fills, as the plan stored it. The sources are those the
    writing cited; the purpose of the spec is all the description a text
    needs, and a text has no visual constraints."""
    sources = [str(ref) for ref in block.sources]
    return {
        # The local ID of a text spec is that of the request the host makes of
        # it (``contracts.checks.LOCAL_KINDS``).
        "local_id": spec.local_id,
        "type": spec.type,
        "role": spec.role,
        "subject_ref": spec.subject_ref,
        "scope_ref": spec.scope_ref,
        "source_refs": sources,
        "description": spec.purpose,
        "visual_constraints": [],
        "priority": PRIORITY,
        "payload": {"text": block.text, "source_refs": sources},
    }


def text_component(
    trip,
    block: Block,
    spec: Any,
    *,
    provenance_value: dict,
    expected_revision: int | None = None,
    path: str = "$",
) -> Component:
    """The text component made for one block, in the revision in force. The
    catalog checks the request against the records of the trip and raises its
    own refusals (422, 409); the writing was checked before."""
    request = catalog.create_request(
        trip,
        request_item(block, spec),
        producer=PRODUCER,
        expected_revision=expected_revision,
        path=path,
    )
    # The request is born a candidate (ADR-0048); the writing takes it into
    # the book itself -- the lifecycle gives L5 the authority over the
    # requests its own plan selected, and the host's explicit Generate is the
    # act this write runs inside. Nothing is produced by an approval; the
    # text is made from the approved request, under the row of the trip.
    approved = lifecycle.approve(trip, request)
    return catalog.add_text(trip, approved, block.text, provenance_value=provenance_value)


__all__ = ["PRIORITY", "PRODUCER", "request_item", "text_component"]
