"""The pages of trips — list, create, detail with its photos — and a stored
file of a trip.

The pages ask the trip services for everything: what the person may see is
decided there. A trip that is not theirs is a 404 page, and so is a file of
it — for a visitor without a session as well, so that a link to a private
file tells nothing to anybody.

The page of a trip adds photos from its form for a browser without a script
and says what became of each file. A browser with the script
(``web/photos.js``) sends each file to the API on its own; both end in the same
service.
"""

import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from travelbook.core.errors import ApiError
from travelbook.trips import services
from travelbook.trips.rules import UPLOAD_BATCH_MAX_FILES
from travelbook.web.forms import TripForm

_FILE_HEADERS = {
    "Cache-Control": "private, no-store",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'",
}

REMOVED_ELSEWHERE = "The trip changed before the photo could be removed. Nothing was removed."
FORM_UNREADABLE = "The form could not be read. Nothing was removed."


def _missing(error: ApiError) -> Http404:
    """The service's refusals that mean "not for you": one 404 for all of them."""
    return Http404() if error.status in (401, 403, 404) else error


def _files_of(request) -> list:
    """Every file of the body of a form, whatever its field was named."""
    return [uploaded for field in request.FILES for uploaded in request.FILES.getlist(field)]


@login_required
def trips(request):
    """The person's trips and the form for a new one."""
    form = TripForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        trip = form.create(request.user)
        if trip is not None:
            return redirect("trip", trip_id=trip.id)
    try:
        own_trips = services.trips_of(request.user)
    except ApiError as error:
        raise _missing(error) from None
    return render(request, "web/trips.html", {"form": form, "trips": own_trips})


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def trip(request, trip_id):
    """The trip's page. ``POST`` adds the photos the form sent: the page that
    answers lists them and says of each file what became of it. The key of the
    form is made when the page is drawn, so that a form sent twice is one
    request.

    The page shows a person's photos and carries the keys of its forms: no
    cache keeps it."""
    try:
        owned = services.get_trip(request.user, trip_id)
    except ApiError as error:
        raise _missing(error) from None
    context = {
        "idempotency_key": str(uuid.uuid4()),
        "outcome": None,
        "notice": None,
        "batch": UPLOAD_BATCH_MAX_FILES,
    }
    if request.method == "POST":
        try:
            answer = services.add_assets(
                request.user,
                trip_id,
                _files_of(request),
                idempotency_key=request.POST.get("idempotency_key"),
                expected_revision=request.POST.get("expected_revision"),
            )
        except ApiError as error:
            if error.status in (401, 403, 404):
                raise _missing(error) from None
            # Not a request the service could take: no photo, no key, another
            # request under the same key, or a revision that is no longer the
            # trip's. The page says it and shows the trip as it is.
            context["notice"] = error.message
        else:
            context["outcome"] = answer.body
            try:
                owned = services.get_trip(request.user, trip_id)
            except ApiError as error:
                raise _missing(error) from None
    try:
        context["photos"] = list(services.assets_ready(owned))
        progress = services.progress_of(owned)
    except ApiError as error:
        raise _missing(error) from None
    context["progress"] = progress
    # The size a photo may have, as the page says it.
    context["megabytes"] = f"{progress['max_image_bytes'] / 1_048_576:g}"
    context["trip"] = owned
    return render(request, "web/trip.html", context)


@login_required
@require_http_methods(["POST"])
def remove_photo(request, trip_id, asset_id):
    """Remove one photo from the form under it, then show the page. What the
    service refuses because the trip changed or the form cannot be read is
    said by the page, which shows the trip as it is; a trip or a photo that is
    not the caller's is a 404 page, as everywhere."""
    try:
        services.remove_asset(
            request.user,
            trip_id,
            asset_id,
            idempotency_key=request.POST.get("idempotency_key"),
            expected_revision=request.POST.get("expected_revision"),
        )
    except ApiError as error:
        if error.status == 409:
            messages.warning(request, REMOVED_ELSEWHERE)
        elif error.status == 400:
            messages.warning(request, FORM_UNREADABLE)
        else:
            raise _missing(error) from None
    return redirect("trip", trip_id=trip_id)


@require_http_methods(["GET", "HEAD"])
def trip_file(request, trip_id, key):
    """A stored file, read as an attachment. The owner gets it; anyone else a 404."""
    try:
        stored = services.open_private_file(request.user, trip_id, key)
    except ApiError as error:
        raise _missing(error) from None
    try:
        response = FileResponse(stored.handle, content_type=stored.content_type)
    except BaseException:
        stored.handle.close()
        raise
    response["Content-Disposition"] = f'attachment; filename="{stored.name}"'
    for name, value in _FILE_HEADERS.items():
        response[name] = value
    return response
