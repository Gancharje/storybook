"""Resolvers for the kinds this module owns: ``request`` and ``component``.

A resolver answers for one trip: the record, the revision it was made in and
whether it is still in force. A request is in force unless it was excluded; a
component unless it was switched off or refused by the review.
"""

from django.core.exceptions import ValidationError
from django.db.models import F

from travelbook.catalog import verified
from travelbook.catalog.models import Component, ComponentRequest, RequestStatus, ReviewStatus
from travelbook.core import refs
from travelbook.core.refs import Ref, Target

# Catalog owns the reference types; editorial owns current manuscript eligibility.
# Registration avoids a dependency from catalog back into the editorial layer.
_manuscript_eligibility = None


def register_manuscript_eligibility(check):
    global _manuscript_eligibility
    if _manuscript_eligibility is not None and _manuscript_eligibility is not check:
        raise ValueError("Another manuscript eligibility check is registered.")
    _manuscript_eligibility = check


def _current(row):
    if row.producer == "L5" and row.type.startswith("T"):
        return (
            row.status != RequestStatus.EXCLUDED
            and row.activation is None
            and _manuscript_eligibility is not None
            and _manuscript_eligibility(row.trip, request_id=row.pk)
        )
    return True


def request(trip_id, ref_id: str) -> Target | None:
    try:
        row = ComponentRequest.objects.annotate(made_in=F("revision__number")).get(
            pk=ref_id, trip_id=trip_id
        )
    except (ValidationError, ValueError, TypeError):
        # Not the id of a record: a local ID the response did not declare.
        return None
    except ComponentRequest.DoesNotExist:
        return None
    return Target(row, row.made_in, row.status != RequestStatus.EXCLUDED and _current(row))


def component(trip_id, ref_id: str) -> Target | None:
    try:
        row = Component.objects.annotate(made_in=F("request__revision__number")).get(
            pk=ref_id, request__trip_id=trip_id
        )
    except (ValidationError, ValueError, TypeError):
        return None
    except Component.DoesNotExist:
        return None
    latest = row.productions.order_by("-created_at", "-pk").first()
    local = latest is not None and verified.local_version(latest.production_version)
    downstream_eligible = not local or (
        verified.for_key(row.request, latest.cache_key) is not None
        and (row.type != "V02" or row.review_status == ReviewStatus.ACCEPTED)
    )
    return Target(
        row,
        row.made_in,
        downstream_eligible
        and row.active
        and row.review_status != ReviewStatus.REJECTED
        and row.request.status != RequestStatus.EXCLUDED
        and (latest is None or row.request.status == RequestStatus.READY)
        and _current(row.request),
    )


def request_ref(request: ComponentRequest) -> Ref:
    """The canonical reference of a request."""
    return Ref("request", str(request.id))


def component_ref(component: Component) -> Ref:
    """The canonical reference of a component."""
    return Ref("component", str(component.id))


def register_resolvers() -> None:
    """Tell the shared registry who answers for ``request`` and ``component``.
    Called once, when the application starts."""
    refs.register("request", request)
    refs.register("component", component)
