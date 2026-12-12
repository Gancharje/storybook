"""Editorial read of upstream requests, including their typed dependencies."""

from travelbook.catalog.models import ComponentRequest
from travelbook.catalog.services import PAYLOAD_REFS


def payload_refs(value, key=None):
    """The typed references of a component payload, not arbitrary strings."""
    if isinstance(value, dict):
        for name, item in value.items():
            yield from payload_refs(item, name)
    elif isinstance(value, list):
        for item in value:
            yield from payload_refs(item, key)
    elif key in PAYLOAD_REFS and isinstance(value, str):
        yield value


def requests(trip) -> list[dict]:
    """Keep the request's original validated payload and lifecycle state."""
    found = []
    for row in (
        ComponentRequest.objects.filter(trip_id=trip.pk)
        .exclude(producer="L5", type__startswith="T")
        .select_related("revision")
        .order_by("pk")
    ):
        issue = None
        if row.status == "excluded":
            issue = "excluded"
        elif row.activation is not None:
            issue = "inactive"
        elif row.status == "failed":
            issue = "failed_request"
        found.append(
            {
                "ref": f"request:{row.pk}",
                "revision": row.revision.number,
                "producer": row.producer,
                "type": row.type,
                "component_type": row.type,
                "role": row.role,
                "subject_ref": row.subject_ref,
                "scope_ref": row.scope_ref,
                "source_refs": row.source_refs,
                "payload": row.payload,
                "description": row.description,
                "visual_constraints": row.visual_constraints,
                "priority": row.priority,
                "activation": row.activation,
                "dependencies": row.dependencies,
                "allowed_representation": row.allowed_representation,
                "status": row.status,
                "variant": row.variant,
                "spec_version": row.spec_version,
                "provenance": {"producer": row.producer, "spec_version": row.spec_version},
                "_requires": [
                    row.subject_ref,
                    row.scope_ref,
                    *row.source_refs,
                    *row.dependencies,
                    *payload_refs(row.payload),
                ],
                "_issue": issue,
            }
        )
    return found


def expected_refs(trip) -> set[str]:
    """Independently enumerate upstream IDs, including exclusions and drafts."""
    return {
        f"request:{pk}"
        for pk in ComponentRequest.objects.filter(trip_id=trip.pk)
        .exclude(producer="L5", type__startswith="T")
        .values_list("pk", flat=True)
    }
