"""Read-only RS3 catalog reachability: capability, evidence and recorded rows.

Supported means an installed capability has evidence for at least one current
request. Conditional means an installed capability lacks such evidence.
Unavailable means no capability route is configured (or it is template-owned).
These are reachability labels, NOT a certification of a component, template,
layout, or actual stored bytes. Evidence is authenticated by its existing
knowledge owner; this report cannot allocate or produce anything.
"""

from collections import Counter, defaultdict

from django.db import transaction
from django.db.models import Exists, OuterRef

from travelbook.catalog import capabilities, registry
from travelbook.catalog.models import Component, ComponentRequest, ProductionRecord, RequestStatus
from travelbook.trips import services as trips

_evidence_reader = None
_photo_reader = None


def register_readers(evidence, photos):
    """Register the read-only knowledge owner without reversing the module map."""
    global _evidence_reader, _photo_reader
    if _evidence_reader is not None and _evidence_reader is not evidence:
        raise RuntimeError("Another catalog evidence reader is registered.")
    if _photo_reader is not None and _photo_reader is not photos:
        raise RuntimeError("Another catalog photo reader is registered.")
    _evidence_reader, _photo_reader = evidence, photos


def _content_census(trip, revision):
    """Count recorded rows only; a historical production record is not a verdict."""
    counts = defaultdict(Counter)
    rows = (
        Component.objects.filter(request__trip=trip, request__revision=revision)
        .exclude(request__status=RequestStatus.EXCLUDED)
        .annotate(has_history=Exists(ProductionRecord.objects.filter(component_id=OuterRef("pk"))))
        .values_list("type", "origin", "has_history")
    )
    for kind, origin, history in rows:
        slot = "with_production_history" if history else "without_production_history"
        counts[(kind, origin)][slot] += 1
    return counts


@transaction.atomic
def report(trip):
    """Return a deterministic census for an owner-scoped trip, without writes.

    A short trip fence makes the current revision and evidence graph coherent.
    Settlement observations are a point-in-time census, never authorization
    to spend; the gateway independently checks its actual admission fence.
    No lifecycle, allocation or gateway execution service is invoked. The
    configured modes are the server's capability metadata, not client input.
    """
    revision = trips.revision_in_force(trip)
    rows = list(
        ComponentRequest.objects.filter(trip=trip)
        .exclude(status=RequestStatus.EXCLUDED)
        .select_related("revision")
        .order_by("type", "pk")
    )
    current = defaultdict(list)
    historical = Counter()
    for row in rows:
        if row.revision_id == revision.pk:
            current[row.type].append(row)
        else:
            historical[row.type] += 1
    candidates = [
        row
        for group in current.values()
        for row in group
        if not capabilities.entries()[row.type].template_owned
    ]
    diagnostics = {} if _evidence_reader is None else _evidence_reader(trip, candidates)
    counts = _content_census(trip, revision)
    types = []
    for kind, entry in sorted(registry.entries().items()):
        meta = capabilities.entries()[kind]
        routes = []
        missing = []
        for origin, mode in meta.routes:
            evidence_refs = []
            if meta.template_owned:
                missing.append(
                    {
                        "origin": origin,
                        "request_ref": None,
                        "code": "template_owned",
                        "message": "The local decoration renderer is proof-only; "
                        "no production template is selected.",
                    }
                )
            elif not current[kind]:
                missing.append(
                    {
                        "origin": origin,
                        "request_ref": None,
                        "code": "no_current_request",
                        "message": "No non-excluded request of the current revision "
                        "supplies this evidence.",
                    }
                )
            else:
                for request in current[kind]:
                    ref = f"request:{request.pk}"
                    default = "The evidence reader is unavailable."
                    problem = diagnostics.get((request.pk, origin), default)
                    if problem is None:
                        evidence_refs.append(ref)
                    else:
                        missing.append(
                            {
                                "origin": origin,
                                "request_ref": ref,
                                "code": "evidence_unavailable",
                                "message": problem,
                            }
                        )
            available = capabilities.availability(
                kind, origin, sufficient_evidence=bool(evidence_refs)
            )
            census = counts[(kind, origin)]
            routes.append(
                {
                    "origin": origin,
                    "mode": mode,
                    "configured": available.configured,
                    "evidence_present": available.sufficient_evidence,
                    "evidence_request_refs": evidence_refs,
                    "recorded_content": {
                        "with_production_history": census["with_production_history"],
                        "without_production_history": census["without_production_history"],
                    },
                }
            )
        status = "unavailable"
        if not meta.template_owned:
            if any(route["configured"] and route["evidence_present"] for route in routes):
                status = "supported"
            elif any(route["configured"] for route in routes):
                status = "conditional"
        types.append(
            {
                "type": kind,
                "name": entry.name,
                "status": status,
                "conditions": {
                    "activation": entry.activation,
                    "required_evidence": entry.required_evidence,
                    "required_fields": list(meta.required_fields),
                    "optional_fields": list(meta.optional_fields),
                    "template_owned": meta.template_owned,
                    "proof_only_renderer": kind in capabilities.PROOF_ONLY_TYPES,
                    "slot_roles": list(entry.slot_roles),
                },
                "current_request_count": len(current[kind]),
                "historical_request_count": historical[kind],
                "routes": routes,
                "missing_evidence": missing,
            }
        )
    return {
        "trip_id": str(trip.pk),
        "revision": revision.number,
        "evaluated": False,
        "registry_digest": registry.digest(),
        "capability_version": capabilities.CAPABILITY_VERSION,
        "types": types,
        "photos": [] if _photo_reader is None else _photo_reader(trip),
    }
