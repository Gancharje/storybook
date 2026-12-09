"""Resolvers for the kinds this module owns: ``request`` and ``component``.

A resolver answers for one trip: the record, the revision it was made in and
whether it is still in force. A request is in force unless it was excluded; a
component unless it was switched off, refused by the review, or its request
was excluded -- what the person excluded is not rendered, whatever path
excluded it.
"""

from django.core.exceptions import ValidationError
from django.db.models import F

from travelbook.catalog.models import Component, ComponentRequest, RequestStatus, ReviewStatus
from travelbook.core import refs
from travelbook.core.refs import Ref, Target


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
    return Target(row, row.made_in, row.status != RequestStatus.EXCLUDED)


def component(trip_id, ref_id: str) -> Target | None:
    try:
        row = Component.objects.annotate(
            made_in=F("request__revision__number"), request_status=F("request__status")
        ).get(pk=ref_id, request__trip_id=trip_id)
    except (ValidationError, ValueError, TypeError):
        return None
    except Component.DoesNotExist:
        return None
    in_force = (
        row.active
        and row.review_status != ReviewStatus.REJECTED
        and row.request_status != RequestStatus.EXCLUDED
    )
    return Target(row, row.made_in, in_force)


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
