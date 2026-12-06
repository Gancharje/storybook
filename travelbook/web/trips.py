"""The pages of trips — list, create, detail — and a stored file of a trip.

The pages ask the trip services for everything: what the person may see is
decided there. A trip that is not theirs is a 404 page, and so is a file of
it — for a visitor without a session as well, so that a link to a private
file tells nothing to anybody.
"""

import uuid

from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from travelbook.core.errors import ApiError
from travelbook.jobs import services as jobs
from travelbook.knowledge import grouping, thematic, visual
from travelbook.trips import assets, services
from travelbook.web.forms import TripForm

_FILE_HEADERS = {
    "Cache-Control": "private, no-store",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'",
}


def _missing(error: ApiError) -> Http404:
    """The service's refusals that mean "not for you": one 404 for all of them."""
    return Http404() if error.status in (401, 403, 404) else error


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


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def trip(request, trip_id):
    result = None
    message = None
    try:
        owned = services.get_trip(request.user, trip_id)
        if request.method == "POST":
            try:
                revision = int(request.POST.get("expected_revision", ""))
                key = request.POST.get("batch_key")
                action = request.POST.get("action")
                if action == "upload":
                    result = assets.upload_batch(
                        request.user,
                        trip_id,
                        request.FILES.getlist("files"),
                        key=key,
                        revision=revision,
                    )
                elif action == "remove":
                    assets.remove_asset(
                        request.user,
                        trip_id,
                        request.POST.get("asset_id"),
                        key=key,
                        revision=revision,
                    )
                    return redirect("trip", trip_id=trip_id)
                elif action == "analyze":
                    visual.start(request.user, trip_id, key=key, revision=revision)
                    return redirect("trip", trip_id=trip_id)
                elif action == "retry":
                    jobs.retry_request(
                        owned, request.POST.get("job_id"), key=key, revision=revision
                    )
                    return redirect("trip", trip_id=trip_id)
                else:
                    message = "Unknown action."
            except ValueError:
                message = "Invalid revision."
            except ApiError as error:
                if error.status in (401, 403, 404):
                    raise _missing(error) from None
                message = error.message
        owned = services.get_trip(request.user, trip_id)
        page = assets.list_assets(request.user, trip_id, after=request.GET.get("after"), limit=50)
        analysis = visual.status(owned)
        visual.attach_status(page["assets"], analysis)
    except ApiError as error:
        raise _missing(error) from None
    return render(
        request,
        "web/trip.html",
        {
            "trip": owned,
            "photos": page["assets"],
            "analysis": analysis,
            "topic_preview": thematic.preview(owned),
            "grouping": grouping.status(owned),
            "next": page["next"],
            "batch_key": uuid.uuid4().hex,
            "upload_result": result,
            "upload_error": message,
        },
    )


@require_http_methods(["GET", "HEAD"])
def asset_thumbnail(request, trip_id, asset_id):
    try:
        stored = assets.open_thumbnail(request.user, trip_id, asset_id)
    except ApiError as error:
        raise _missing(error) from None
    try:
        response = FileResponse(stored.handle, content_type="image/jpeg")
    except BaseException:
        stored.handle.close()
        raise
    for name, value in _FILE_HEADERS.items():
        response[name] = value
    return response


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
