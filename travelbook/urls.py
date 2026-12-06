"""Root URL configuration."""

from django.urls import include, path

urlpatterns = [
    # Pages and operational endpoints (see travelbook.web).
    path("", include("travelbook.web.urls")),
    # Versioned JSON API.
    path("api/v1/", include("travelbook.api.urls")),
]

# Errors: a page in HTML, the API's one error shape under ``/api/``. The 400
# is what the server itself refuses before any view (a body over its limit, a
# host that is not allowed).
handler400 = "travelbook.web.errors.bad_request"
handler403 = "travelbook.web.errors.permission_denied"
handler404 = "travelbook.web.errors.not_found"
handler500 = "travelbook.web.errors.server_error"
