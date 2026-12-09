"""Pages and operational endpoints.

Account pages, trip pages and the two probes. Every page that is about a
person's own data asks for a session (``login_required``) and gets what it
shows from a service that checks the owner.
"""

from django.urls import path

from . import accounts, manuscript, trips, views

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
    path("trips/<uuid:trip_id>/files/<path:key>", trips.trip_file, name="trip_file"),
    # Lane C — PR-17: the manuscript of a trip, in the order of its units.
    path("trips/<uuid:trip_id>/manuscript/", manuscript.manuscript_page, name="manuscript"),
]

# Lane A — PR-04
# The photos of a trip are added from the trip page itself (``POST`` to it);
# each one is removed by its own form.
urlpatterns += [
    path(
        "trips/<uuid:trip_id>/assets/<uuid:asset_id>/remove/",
        trips.remove_photo,
        name="trip_asset_remove",
    ),
]
