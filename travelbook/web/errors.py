"""Error pages: HTML for a page, the API's one error shape under ``/api/``.

Nothing here names the cause of a 500: the log has it. The 404 and 403 pages
say the same to everyone, so that a page about somebody else's trip cannot be
told from one about a trip that does not exist.
"""

from django.http import JsonResponse
from django.template.response import TemplateResponse
from django.views.decorators.csrf import requires_csrf_token

from travelbook.api.http import error_response, unexpected_response
from travelbook.core import errors

NO_STORE = {"Cache-Control": "no-store"}


def _api(request) -> bool:
    return request.path.startswith("/api/")


def not_found(request, exception=None) -> JsonResponse | TemplateResponse:
    if _api(request):
        return error_response(errors.not_found())
    return TemplateResponse(request, "404.html", status=404, headers=NO_STORE)


def permission_denied(request, exception=None) -> JsonResponse | TemplateResponse:
    if _api(request):
        return error_response(errors.forbidden())
    return TemplateResponse(request, "403.html", status=403, headers=NO_STORE)


def server_error(request) -> JsonResponse | TemplateResponse:
    if _api(request):
        return unexpected_response()
    return TemplateResponse(request, "500.html", status=500, headers=NO_STORE)


@requires_csrf_token
def csrf_failure(request, reason="") -> JsonResponse | TemplateResponse:
    """What the CSRF middleware calls when a state change has no valid token."""
    if _api(request):
        return error_response(errors.csrf_failed())
    return TemplateResponse(request, "403.html", {"csrf_failure": True}, status=403)
