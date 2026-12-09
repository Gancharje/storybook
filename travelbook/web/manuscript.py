"""The page that shows the manuscript of a trip.

The page asks the trip service for the trip: what the person may see is
decided there. A trip that is not theirs is a 404 page. What the manuscript
is, comes from the editorial service: the text in force, in the order of the
units of the plan. The page is plain on purpose; its look is a later pull
request (PR-29). The text is shown as it was written and escaped by the
template: it is the model's output, not a page of this site.
"""

from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_http_methods

from travelbook.core.errors import ApiError
from travelbook.editorial import manuscript
from travelbook.trips import services

NO_STORE = "private, no-store"


def _missing(error: ApiError) -> Exception:
    """The service's refusals that mean "not for you": one 404 for all of them."""
    return Http404() if error.status in (401, 403, 404) else error


@login_required
@require_http_methods(["GET", "HEAD"])
def manuscript_page(request, trip_id) -> HttpResponse:
    try:
        owned = services.get_trip(request.user, trip_id)
        view = manuscript.manuscript_view(owned)
    except ApiError as error:
        raise _missing(error) from None
    response = render(request, "web/manuscript.html", {"trip": owned, "manuscript": view})
    response["Cache-Control"] = NO_STORE
    return response
