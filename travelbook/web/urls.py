"""Pages and operational endpoints.

Account pages, trip pages and the two probes. Every page that is about a
person's own data asks for a session (``login_required``) and gets what it
shows from a service that checks the owner.
"""

from django.urls import path

from . import accounts, interview, trips, views

urlpatterns = [
    path("", views.home, name="home"),
    # Both forms, so that probes need no redirect.
    path("healthz", views.health, name="healthz"),
    path("healthz/", views.health),
    path("readyz", views.ready, name="readyz"),
    path("readyz/", views.ready),
    # Accounts.
    path("accounts/signup/", accounts.signup, name="signup"),
    path("accounts/login/", accounts.SignIn.as_view(), name="login"),
    path("accounts/logout/", accounts.SignOut.as_view(), name="logout"),
    # Trips: the list and the form for a new one; one trip; a stored file.
    path("trips/", trips.trips, name="trips"),
    path("trips/<uuid:trip_id>/", trips.trip, name="trip"),
    path("trips/<uuid:trip_id>/interview/", interview.interview, name="interview"),
    path("trips/<uuid:trip_id>/files/<path:key>", trips.trip_file, name="trip_file"),
    path(
        "trips/<uuid:trip_id>/assets/<uuid:asset_id>/thumbnail/",
        trips.asset_thumbnail,
        name="asset_thumbnail",
    ),
]
