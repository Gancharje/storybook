"""Versioned JSON API. Every route is under ``/api/v1/`` (spec/02).

A route answers with and without the trailing slash: the specification writes
``/trips/{id}``, and a client that adds one must not get a 404 for a POST.
"""

from django.urls import path

from travelbook.api import generation, jobs, manuscript, trips

urlpatterns = [
    path("trips", trips.TripsView.as_view()),
    path("trips/", trips.TripsView.as_view()),
    path("trips/<uuid:trip_id>", trips.TripView.as_view()),
    path("trips/<uuid:trip_id>/", trips.TripView.as_view()),
    # Lane C — PR-17: the manuscript in force of a trip, in the order of its units.
    path("trips/<uuid:trip_id>/manuscript", manuscript.ManuscriptView.as_view()),
    path("trips/<uuid:trip_id>/manuscript/", manuscript.ManuscriptView.as_view()),
    # Lane C — PR-18: the explicit Generate of a trip, and the approval of the text that is ready.
    path("trips/<uuid:trip_id>/generate", generation.GenerateView.as_view()),
    path("trips/<uuid:trip_id>/generate/", generation.GenerateView.as_view()),
    path("trips/<uuid:trip_id>/manuscript/approve", generation.ApproveView.as_view()),
    path("trips/<uuid:trip_id>/manuscript/approve/", generation.ApproveView.as_view()),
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
