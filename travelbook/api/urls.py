"""Versioned JSON API. Every route is under ``/api/v1/`` (spec/02).

A route answers with and without the trailing slash: the specification writes
``/trips/{id}``, and a client that adds one must not get a 404 for a POST.
"""

from django.urls import path

from travelbook.api import manuscript, trips

urlpatterns = [
    path("trips", trips.TripsView.as_view()),
    path("trips/", trips.TripsView.as_view()),
    path("trips/<uuid:trip_id>", trips.TripView.as_view()),
    path("trips/<uuid:trip_id>/", trips.TripView.as_view()),
    # Lane C — PR-17: the manuscript in force of a trip, in the order of its units.
    path("trips/<uuid:trip_id>/manuscript", manuscript.ManuscriptView.as_view()),
    path("trips/<uuid:trip_id>/manuscript/", manuscript.ManuscriptView.as_view()),
]
