"""Root URL configuration."""

from django.urls import include, path

urlpatterns = [
    # Operational endpoints (no user data, see travelbook.web).
    path("", include("travelbook.web.urls")),
    # Versioned JSON API; routes arrive with their own PRs.
    path("api/v1/", include("travelbook.api.urls")),
]
