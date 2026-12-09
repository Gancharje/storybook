"""What a deletion takes out of the private storage (PR-30), and the one
place a later pull request adds its own files to.

The photos of a trip are the storage's own records: their original, proxy and
thumbnail are listed from the rows — a removed photo's files were taken away
when it was removed, and a delete that finds nothing there is no error. What
another module keeps of a trip — the art of PR-20, the proof PDF and the page
thumbnails of PR-29 — is listed by the module that owns it: it registers a
collector here when the application starts, under a name of its own, and the
purge asks every collector of the trip. One extension point, one rule: a
collector answers with keys of the storage and nothing else, and the storage
refuses a key of another shape — so a collector cannot point outside the
namespace of the trip, or outside the root.

Nothing here is reached by a request: the deletion of the trip
(``trips.services.delete_trip``) collects the keys inside its transaction,
while the row of the trip is locked — so that nothing new can be written
after the collection — and takes the files away once the deletion is
committed, through the backend the storage gives it. The directories of the
trip stay when the files are gone: they hold nothing, and nothing opens them.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Iterable

from travelbook.core.storage import InvalidKey, PrivateStorage, parse_key
from travelbook.trips.models import Asset

logger = logging.getLogger(__name__)

# A collector: the trip's id, and every key the module keeps for it.
Collector = Callable[[uuid.UUID], Iterable[str]]

_collectors: dict[str, Collector] = {}


def register_files_of(name: str, collector: Collector) -> None:
    """Let ``collector`` list the private files of a trip for the purge. A
    second, different collector under a name that has one is refused: one
    name, one owner, as everywhere a module registers itself."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("a collector is registered under a non-empty name")
    if not callable(collector):
        raise TypeError(f"the collector of {name} must be callable")
    earlier = _collectors.get(name)
    if earlier is not None and earlier is not collector:
        raise ValueError(f"{name} is already registered with another collector")
    _collectors[name] = collector


def collectors() -> tuple[str, ...]:
    """The names that have a collector, in alphabetical order."""
    return tuple(sorted(_collectors))


def files_of(trip_id) -> tuple[str, ...]:
    """Every key of the trip's private files: of the photos in its rows, and
    of whatever every registered collector lists. A key a collector names that
    is not of the grammar, or that lies in the namespace of another trip, is
    refused here — the purge takes only what the storage would open for this
    trip, and a collector cannot point anywhere else. The refusal leaves the
    deletion's transaction: a collector that answers wrongly stops the
    deletion loudly, instead of taking away a file nobody listed."""
    trip_id = uuid.UUID(str(trip_id))
    keys: set[str] = set()
    for asset in Asset.objects.filter(trip_id=trip_id):
        keys.update((asset.original_key, asset.proxy_key, asset.thumbnail_key))
    for name in collectors():
        for key in _collectors[name](trip_id):
            if parse_key(key)[0] != str(trip_id):
                raise InvalidKey(f"{name} listed a key of another trip")
            keys.add(key)
    return tuple(sorted(keys))


def purge(storage: PrivateStorage, keys: Iterable[str]) -> tuple[int, int]:
    """Take the files away, through the storage. Answer ``(removed, left)``:
    what could not be taken away is logged by the kind of failure alone, and
    its count is the operator's — a file that stays is one that no route
    opens, for the trip behind it is gone."""
    removed = left = 0
    for key in keys:
        try:
            storage.delete(key)
            removed += 1
        except (OSError, InvalidKey) as error:
            left += 1
            logger.warning("A private file could not be removed (%s).", type(error).__name__)
    return removed, left


__all__ = [
    "collectors",
    "files_of",
    "purge",
    "register_files_of",
]
