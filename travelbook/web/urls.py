"""Operational endpoints. Product pages arrive with their own PRs."""

from django.urls import path

from . import views

urlpatterns = [
    # Both forms, so that probes need no redirect.
    path("healthz", views.health, name="healthz"),
    path("healthz/", views.health),
    path("readyz", views.ready, name="readyz"),
    path("readyz/", views.ready),
]
