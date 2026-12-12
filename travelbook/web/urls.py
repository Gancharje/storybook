"""Pages and operational endpoints.

Account pages, trip pages and the two probes. Every page that is about a
person's own data asks for a session (``login_required``) and gets what it
shows from a service that checks the owner.
"""

from django.urls import path

from . import accounts, editorial, interview, trips, views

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
    path("trips/<uuid:trip_id>/generate/", editorial.generate, name="generate"),
    path("trips/<uuid:trip_id>/manuscript/", editorial.preview, name="manuscript"),
    path(
        "trips/<uuid:trip_id>/manuscript/<uuid:manuscript_id>/",
        editorial.preview,
        name="manuscript_history",
    ),
    # Lane E — PR-12: the interview — one screen, and its four commands.
    path("trips/<uuid:trip_id>/interview/", interview.page, name="interview"),
    path("trips/<uuid:trip_id>/interview/answer", interview.answer, name="interview_answer"),
    path("trips/<uuid:trip_id>/interview/story", interview.story, name="interview_story"),
    path("trips/<uuid:trip_id>/interview/stop", interview.stop, name="interview_stop"),
    path("trips/<uuid:trip_id>/interview/resume", interview.resume, name="interview_resume"),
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

# Lane B — PR-08
from travelbook.web import l1  # noqa: E402

urlpatterns += [
    path("trips/<uuid:trip_id>/analysis/l1/", l1.progress, name="l1_progress"),
]

# Lane B — PR-09
from travelbook.web import l2  # noqa: E402

urlpatterns += [
    path("trips/<uuid:trip_id>/topics/", l2.topics, name="l2_topics"),
]
