"""Trip-fenced orphan reconciliation of private artwork writes.

The only durable file names are server-generated art keys. A crash may leave
a final file or a .part- file without a committed component; the grace period
and the trip lock prevent the reconciler from racing a publication. Historical
component references count, regardless of status, review or revision.
"""

import os
import stat
from datetime import timedelta
from pathlib import Path
from uuid import UUID

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from travelbook.catalog import lifecycle
from travelbook.core.errors import ApiError
from travelbook.core.storage import InvalidKey, LocalStorage, parse_key
from travelbook.trips import services as trips

GRACE = timedelta(hours=24)
DEFAULT_BATCH = 200


@transaction.atomic
def reconcile_trip(trip, *, now=None, batch=DEFAULT_BATCH):
    """Remove only unreferenced aged art keys and abandoned atomic writes."""
    trips.revision_in_force(trip)
    cutoff = ((timezone.now() if now is None else now) - GRACE).timestamp()
    storage = LocalStorage(settings.MEDIA_ROOT_PRIVATE)
    root = Path(storage.root).resolve()
    directory = root / str(trip.pk) / "art"
    if (
        directory.is_symlink()
        or directory.parent.is_symlink()
        or not directory.resolve().is_relative_to(root)
        or not directory.is_dir()
    ):
        return 0
    removed = 0
    with os.scandir(directory) as entries:
        for entry in entries:
            if removed >= batch:
                break
            try:
                info = entry.stat(follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode) or info.st_mtime > cutoff:
                    continue
                key = f"{trip.pk}/art/{entry.name}"
                partial = entry.name.startswith(".part-")
                if not partial:
                    try:
                        owner, category, _, _ = parse_key(key)
                    except InvalidKey:
                        continue
                    if owner != str(trip.pk) or category != "art":
                        continue
                # Lock held since before inspecting the directory. Re-read
                # all committed references immediately before every removal;
                # a historical file cannot be reclaimed by currentness alone.
                if key in lifecycle.referenced_art_keys(trip):
                    continue
                if partial:
                    Path(entry.path).unlink(missing_ok=True)
                else:
                    storage.delete(key)
                removed += 1
            except (OSError, InvalidKey):
                # A subsequent bounded recovery pass may retry the file.
                continue
    return removed


def reconcile(*, batch=DEFAULT_BATCH):
    """Periodic recovery hook, never requiring a provider or a job acquisition."""
    root = Path(settings.MEDIA_ROOT_PRIVATE)
    if not root.is_dir():
        return
    remaining = batch
    with os.scandir(root) as directories:
        for directory in directories:
            if remaining <= 0:
                break
            if not directory.is_dir(follow_symlinks=False):
                continue
            try:
                ident = UUID(directory.name)
                if str(ident) != directory.name:
                    continue
            except ValueError:
                continue
            trip = trips.recovery_trip(ident)
            if trip is None:
                continue
            try:
                remaining -= reconcile_trip(trip, batch=remaining)
            except ApiError:
                # The trip was removed or changed before we acquired its lock.
                continue
