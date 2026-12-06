"""What every endpoint of the versioned API shares.

Authentication is the Django session, and a state change needs the CSRF token
of that session: the middleware refuses the request before this code runs. A
request without a session gets 401 in the error shape of the API, never a
redirect to a page. Every refusal leaves through that one shape
(``travelbook.core.errors``), and no answer is kept by a cache.

The first answer also sets the CSRF cookie, so that a script of the page has
the token it must send with a state change.
"""

from __future__ import annotations

import json

from django.core.exceptions import PermissionDenied
from django.http import Http404, JsonResponse
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import ensure_csrf_cookie

from travelbook.core.errors import (
    ApiError,
    forbidden,
    internal_error,
    invalid,
    method_not_allowed,
    not_found,
    unauthenticated,
)

NO_STORE = "private, no-store"


def error_response(error: ApiError) -> JsonResponse:
    """The error as the API sends it."""
    return JsonResponse(error.payload(), status=error.status, headers={"Cache-Control": NO_STORE})


def unexpected_response() -> JsonResponse:
    """A 500 that says nothing about its cause."""
    return error_response(internal_error())


def json_object(request) -> dict:
    """The body of the request as a JSON object, or 400."""
    if request.content_type != "application/json":
        raise invalid("Send a JSON object with Content-Type: application/json.")
    try:
        data = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise invalid("The request body is not valid JSON.") from None
    if not isinstance(data, dict):
        raise invalid("The JSON body must be an object.")
    return data


@method_decorator(ensure_csrf_cookie, name="dispatch")
class ApiView(View):
    """A JSON endpoint: a session is required, and errors have one shape."""

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return error_response(unauthenticated())
        try:
            response = super().dispatch(request, *args, **kwargs)
        except ApiError as error:
            return error_response(error)
        except Http404:
            return error_response(not_found())
        except PermissionDenied:
            return error_response(forbidden())
        if not getattr(response, "streaming", False):
            response["Cache-Control"] = NO_STORE
        return response

    def http_method_not_allowed(self, request, *args, **kwargs):
        allowed = sorted(self._allowed_methods())
        response = error_response(method_not_allowed(allowed))
        response["Allow"] = ", ".join(allowed)
        return response
