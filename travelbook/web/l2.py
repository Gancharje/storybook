"""The topics page: how the photos of a trip are grouped.

The page asks the trips services whose trip it is, and ``travelbook.knowledge``
for the topics in force. It changes nothing: any method but GET and HEAD is
405, and no cache keeps it. A trip that is not theirs is a 404 page, as is
every other page of a trip.
"""

from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from travelbook.core.errors import ApiError
from travelbook.knowledge import grouping
from travelbook.trips import services

# The refusals of a service that mean "not for you": one 404 page for all of them.
NOT_YOURS = (401, 403, 404)


@login_required
@never_cache
@require_http_methods(["GET", "HEAD"])
def topics(request, trip_id):
    try:
        owned = services.get_trip(request.user, trip_id)
    except ApiError as error:
        if error.status in NOT_YOURS:
            raise Http404() from None
        raise
    return render(
        request,
        "web/l2_topics.html",
        {
            "trip": owned,
            "grouping": grouping.overview(owned, grouping.versions_in_force()),
        },
    )
