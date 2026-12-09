"""Versioned JSON API. Every route is under ``/api/v1/`` (spec/02).

A route answers with and without the trailing slash: the specification writes
``/trips/{id}``, and a client that adds one must not get a 404 for a POST.
"""

from django.urls import path

from travelbook.api import jobs, trips

urlpatterns = [
    path("trips", trips.TripsView.as_view()),
    path("trips/", trips.TripsView.as_view()),
    path("trips/<uuid:trip_id>", trips.TripView.as_view()),
    path("trips/<uuid:trip_id>/", trips.TripView.as_view()),
]

# Lane A — PR-04
# The photos of a trip: listed and added, each one removed. The same two forms
# as above; the names are for the pages, which send to these from a script.
urlpatterns += [
    path("trips/<uuid:trip_id>/assets", trips.AssetsView.as_view(), name="api_assets"),
    path("trips/<uuid:trip_id>/assets/", trips.AssetsView.as_view()),
    path(
        "trips/<uuid:trip_id>/assets/<uuid:asset_id>",
        trips.AssetView.as_view(),
        name="api_asset",
    ),
    path("trips/<uuid:trip_id>/assets/<uuid:asset_id>/", trips.AssetView.as_view()),
]

# Lane A — PR-05
# The jobs of a trip: where they are, one made to run again, one stopped. The
# two changes take the Idempotency-Key header (spec/02).
urlpatterns += [
    path("trips/<uuid:trip_id>/jobs", jobs.JobsView.as_view(), name="api_jobs"),
    path("trips/<uuid:trip_id>/jobs/", jobs.JobsView.as_view()),
    path("trips/<uuid:trip_id>/retry", jobs.RetryView.as_view(), name="api_jobs_retry"),
    path("trips/<uuid:trip_id>/retry/", jobs.RetryView.as_view()),
    path(
        "trips/<uuid:trip_id>/jobs/<uuid:job_id>/cancel",
        jobs.CancelView.as_view(),
        name="api_job_cancel",
    ),
    path("trips/<uuid:trip_id>/jobs/<uuid:job_id>/cancel/", jobs.CancelView.as_view()),
]

# Lane B — PR-08
from travelbook.api import l1  # noqa: E402

urlpatterns += [
    path("trips/<uuid:trip_id>/analysis/l1", l1.L1ProgressView.as_view()),
    path("trips/<uuid:trip_id>/analysis/l1/", l1.L1ProgressView.as_view()),
]

# Lane B — PR-09
from travelbook.api import l2  # noqa: E402

urlpatterns += [
    path("trips/<uuid:trip_id>/topics", l2.TopicsView.as_view()),
    path("trips/<uuid:trip_id>/topics/", l2.TopicsView.as_view()),
]

# Lane B — PR-15
# The commands of the person over a record of the trip: correct, exclude,
# protect, withdraw a protection. The key of the command is the
# Idempotency-Key header (spec/02).
from travelbook.api import corrections  # noqa: E402

urlpatterns += [
    path(
        "trips/<uuid:trip_id>/corrections",
        corrections.CorrectionsView.as_view(),
        name="api_corrections",
    ),
    path("trips/<uuid:trip_id>/corrections/", corrections.CorrectionsView.as_view()),
]
