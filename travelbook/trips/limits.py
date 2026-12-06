"""The resource limits a revision was created under, kept with the revision.

A revision stores the limits that applied when it was made (spec/02: versions
and configuration are stored with the revision). Work on that revision is
later checked against the snapshot, not against whatever the settings say by
then, so that a change of the configuration does not move the rules under a
trip that already exists.

The snapshot is written by the host from validated settings and read back with
``load``, which refuses anything that is not a complete snapshot of the known
schema.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

LIMITS_SCHEMA = 1


@dataclass(frozen=True)
class Limits:
    """One immutable snapshot. Every value is a positive integer."""

    schema: int
    max_photos: int
    max_image_bytes: int
    max_image_pixels: int
    max_story_chars: int
    max_story_submissions: int
    max_system_steps: int
    max_initial_funnels: int
    max_extra_branches: int
    max_branch_depth: int
    max_extra_steps: int
    max_clarifications: int
    max_book_pages: int


# The setting each value comes from, in the order of the snapshot.
SETTINGS_NAMES = tuple(field.name.upper() for field in fields(Limits) if field.name != "schema")


def _positive_int(name: str, value) -> int:
    # ``bool`` is an ``int`` in Python; a limit is never a flag.
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def current() -> Limits:
    """A snapshot of the limits now in force."""
    values = {}
    for name in SETTINGS_NAMES:
        try:
            values[name.lower()] = _positive_int(name, getattr(settings, name))
        except ValueError as error:
            raise ImproperlyConfigured(str(error)) from None
    return Limits(schema=LIMITS_SCHEMA, **values)


def load(data) -> Limits:
    """The snapshot stored in a record; anything else is refused."""
    if not isinstance(data, dict) or set(data) != {"schema", *(n.lower() for n in SETTINGS_NAMES)}:
        raise ValueError("not a limits snapshot")
    if data["schema"] != LIMITS_SCHEMA:
        raise ValueError(f"unsupported limits schema {data['schema']!r}")
    values = {name.lower(): _positive_int(name, data[name.lower()]) for name in SETTINGS_NAMES}
    return Limits(schema=LIMITS_SCHEMA, **values)


def as_json(limits: Limits) -> dict:
    """The snapshot as it is stored."""
    return asdict(limits)
