"""Owner-only current or historical manuscript preview."""

from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from travelbook.core.errors import ApiError
from travelbook.editorial import manuscripts


@login_required
@never_cache
@require_http_methods(["GET", "HEAD"])
def preview(request, trip_id, manuscript_id=None):
    try:
        context = manuscripts.preview(request.user, trip_id, manuscript_id)
    except ApiError as error:
        if error.status in (401, 403, 404):
            raise Http404() from None
        raise
    return render(request, "web/manuscript.html", context)
