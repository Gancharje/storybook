"""Time in one form: UTC, ISO 8601 with microseconds and ``Z``."""

from __future__ import annotations

from datetime import UTC, datetime

from django.utils import timezone as django_timezone


def utc_now() -> datetime:
    """The current moment, aware, in UTC."""
    return django_timezone.now()


def iso(moment: datetime) -> str:
    """A moment as the API and the records write it."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
