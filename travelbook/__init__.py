"""TravelBook: Django modular monolith orchestrating L1-L5 and publishing."""

from .celery import app as celery_app

__all__ = ("celery_app",)
