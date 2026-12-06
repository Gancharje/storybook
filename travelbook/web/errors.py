"""Error pages: HTML for a page, the API's one error shape under ``/api/``.

Nothing here names the cause of a 500: the log has it. The error pages say
the same to everyone, so that a page about somebody else's trip cannot be
told from one about a trip that does not exist; and they read neither the
session nor the database (they leave out the session block of the layout), so
that the page of a 500 still renders when the database is the failure.
"""

from django.http import JsonResponse
from django.http.request import RequestDataTooBig
from django.template.response import TemplateResponse
from django.views.decorators.csrf import requires_csrf_token

from travelbook.api.http import error_response, unexpected_response
from travelbook.core import errors

NO_STORE = {"Cache-Control": "no-store"}


def _api(request) -> bool:
    """Under the prefix of the API, versioned or not: no HTML from there.

    ``path_info`` is what the router matches: it leaves a script name prefix
    out, which ``path`` would include.
    """
    return request.path_info == "/api" or request.path_info.startswith("/api/")


def not_found(request, exception=None) -> JsonResponse | TemplateResponse:
    if _api(request):
        return error_response(errors.not_found())
    return TemplateResponse(request, "404.html", status=404, headers=NO_STORE)


def permission_denied(request, exception=None) -> JsonResponse | TemplateResponse:
    if _api(request):
        return error_response(errors.forbidden())
    return TemplateResponse(request, "403.html", status=403, headers=NO_STORE)


def bad_request(request, exception=None) -> JsonResponse | TemplateResponse:
    """What the server itself refused, before or inside a view: a body over
    its limit, a host that is not allowed, a request it could not parse.
    Django reports each as a security event: one line in the log."""
    if _api(request):
        if isinstance(exception, RequestDataTooBig):
            return error_response(errors.too_large())
        return error_response(errors.unreadable())
    return TemplateResponse(request, "400.html", status=400, headers=NO_STORE)


def server_error(request) -> JsonResponse | TemplateResponse:
    if _api(request):
        return unexpected_response()
    return TemplateResponse(request, "500.html", status=500, headers=NO_STORE)


@requires_csrf_token
def csrf_failure(request, reason="") -> JsonResponse | TemplateResponse:
    """What the CSRF middleware calls when a state change has no valid token."""
    if _api(request):
        return error_response(errors.csrf_failed())
    return TemplateResponse(
        request, "403.html", {"csrf_failure": True}, status=403, headers=NO_STORE
    )
