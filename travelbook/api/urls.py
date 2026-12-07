"""Versioned JSON API. Every route is under ``/api/v1/`` (spec/02).

A route answers with and without the trailing slash: the specification writes
``/trips/{id}``, and a client that adds one must not get a 404 for a POST.
"""

from django.urls import path

from travelbook.api import assets, corrections, interview, trips

urlpatterns = [
    path("trips/<uuid:trip_id>/corrections", corrections.CorrectionsView.as_view()),
    path("trips/<uuid:trip_id>/corrections/", corrections.CorrectionsView.as_view()),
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
    path("trips", trips.TripsView.as_view()),
    path("trips/", trips.TripsView.as_view()),
    path("trips/<uuid:trip_id>", trips.TripView.as_view()),
    path("trips/<uuid:trip_id>/", trips.TripView.as_view()),
    path("trips/<uuid:trip_id>/analyze", trips.AnalyzeView.as_view()),
    path("trips/<uuid:trip_id>/analyze/", trips.AnalyzeView.as_view()),
    path("trips/<uuid:trip_id>/topics", trips.TopicsView.as_view()),
    path("trips/<uuid:trip_id>/topics/", trips.TopicsView.as_view()),
    path("trips/<uuid:trip_id>/retry", trips.RetryView.as_view()),
    path("trips/<uuid:trip_id>/retry/", trips.RetryView.as_view()),
    path("trips/<uuid:trip_id>/assets", assets.AssetsView.as_view()),
    path("trips/<uuid:trip_id>/assets/", assets.AssetsView.as_view()),
    path("trips/<uuid:trip_id>/assets/<uuid:asset_id>", assets.AssetView.as_view()),
    path("trips/<uuid:trip_id>/assets/<uuid:asset_id>/", assets.AssetView.as_view()),
]
