"""Versioned JSON API. Every route is under ``/api/v1/`` (spec/02).

A route answers with and without the trailing slash: the specification writes
``/trips/{id}``, and a client that adds one must not get a 404 for a POST.
"""

from django.urls import path

from travelbook.api import catalog, editorial, interview, jobs, l1, trips

urlpatterns = [
    path("trips", trips.TripsView.as_view()),
    path("trips/", trips.TripsView.as_view()),
    path("trips/<uuid:trip_id>", trips.TripView.as_view()),
    path("trips/<uuid:trip_id>/", trips.TripView.as_view()),
    path("trips/<uuid:trip_id>/corrections", editorial.CorrectionsView.as_view()),
    path("trips/<uuid:trip_id>/corrections/", editorial.CorrectionsView.as_view()),
    path("trips/<uuid:trip_id>/generate", editorial.GenerateView.as_view(), name="api_generate"),
    path("trips/<uuid:trip_id>/generate/", editorial.GenerateView.as_view()),
    path(
        "trips/<uuid:trip_id>/publication",
        editorial.PublicationView.as_view(),
        name="api_publication",
    ),
    path("trips/<uuid:trip_id>/publication/", editorial.PublicationView.as_view()),
    path(
        "trips/<uuid:trip_id>/publication/acknowledge",
        editorial.AcknowledgementView.as_view(),
        name="api_acknowledge_manuscript",
    ),
    path(
        "trips/<uuid:trip_id>/publication/acknowledge/",
        editorial.AcknowledgementView.as_view(),
    ),
    # Lane E — PR-12: the interview — what is shown now, and its four commands.
    path("trips/<uuid:trip_id>/interview", interview.InterviewView.as_view()),
    path("trips/<uuid:trip_id>/interview/", interview.InterviewView.as_view()),
    path("trips/<uuid:trip_id>/interview/answer", interview.AnswerView.as_view()),
    path("trips/<uuid:trip_id>/interview/answer/", interview.AnswerView.as_view()),
    path("trips/<uuid:trip_id>/interview/story", interview.StoryView.as_view()),
    path("trips/<uuid:trip_id>/interview/story/", interview.StoryView.as_view()),
    path("trips/<uuid:trip_id>/interview/stop", interview.StopView.as_view()),
    path("trips/<uuid:trip_id>/interview/stop/", interview.StopView.as_view()),
    path("trips/<uuid:trip_id>/interview/resume", interview.ResumeView.as_view()),
    path("trips/<uuid:trip_id>/interview/resume/", interview.ResumeView.as_view()),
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


# PR-19: owner-scoped reachability (no template evaluation).
urlpatterns += [
    path("trips/<uuid:trip_id>/catalog/reachability", catalog.ReachabilityView.as_view()),
    path("trips/<uuid:trip_id>/catalog/reachability/", catalog.ReachabilityView.as_view()),
]
