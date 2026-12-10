"""What a deletion takes out of the private storage (PR-30), and the one
place a later pull request adds its own files and rows to.

The photos of a trip are the storage's own records: their original, proxy and
thumbnail are listed from the rows — a removed photo's files were taken away
when it was removed, and a delete that finds nothing there is no error. What
another module keeps of a trip — the art of PR-20, the proof PDF and the page
thumbnails of PR-29 — is listed by the module that owns it: it registers a
collector here when the application starts, under a name of its own, and the
purge asks every collector of the trip. One extension point, one rule: a
collector answers with keys of the storage and nothing else, and the storage
refuses a key of another shape — so a collector cannot point outside the
namespace of the trip, or outside the root. The lists are not trusted alone:
after the listed keys are taken, the sweep (``take_down``) takes whatever
else the namespace of the trip holds, so a file a module forgot is not left
behind for part two to find.

The rows of a trip that carry content are the same promise (PR-30, part one):
the registry of row collectors holds what each application takes away or
blanks of its own tables inside the deletion's transaction, and ``KEPT`` names
every model that keeps its rows on purpose, with the reason written out. An
application registers in its ``AppConfig.ready()``; the architecture test
(``tests/test_architecture.py``) walks every model with a foreign key to the
trip and refuses a merge in which one is neither collected nor kept.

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
from travelbook.trips.models import ApiRequest, Asset

logger = logging.getLogger(__name__)

# A collector: the trip's id, and every key the module keeps for it.
Collector = Callable[[uuid.UUID], Iterable[str]]

# A row collector: the trip's id; it takes away or blanks what its module
# keeps of the trip, inside the deletion's transaction.
RowCollector = Callable[[uuid.UUID], None]

_collectors: dict[str, Collector] = {}

_row_collectors: dict[str, RowCollector] = {}

# The story rows of PR-09…PR-29: a deletion keeps them until part two of
# PR-30 takes them away, module by module (ADR-0037, the waiting row).
_STORY_ROWS = (
    "the story rows of PR-09…PR-29: removed at deletion in part two of "
    "PR-30, module by module (ADR-0037, item 1's waiting row)"
)

# The models with a foreign key to the trip whose rows a deletion keeps, each
# with the reason. A model that is neither collected nor named here stops the
# architecture test — and so the merge — until its module says what a
# deletion does with it.
KEPT: dict[str, str] = {
    "trips.Revision": (
        "the tombstone's own rows: the revisions, with the limits in force at "
        "each one, stay with the trip"
    ),
    "jobs.Job": (
        "the job history of the tombstone: the rows stay, and what a job held "
        "of its request and of an answer is blanked at the deletion "
        "(jobs.services.forget)"
    ),
    "knowledge.Evidence": _STORY_ROWS,
    "knowledge.Observation": _STORY_ROWS,
    "knowledge.ObjectCandidate": _STORY_ROWS,
    "knowledge.Relation": _STORY_ROWS,
    "knowledge.Claim": _STORY_ROWS,
    "knowledge.Memory": _STORY_ROWS,
    "catalog.ComponentRequest": _STORY_ROWS,
}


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


def trips_rows(trip_id) -> None:
    """The rows of the trips application itself: the answers of the trip's
    requests and its photo rows are taken away with the tombstone — the
    deletion's own kept answer is written after them. The row of the trip is
    tombstoned by then, which is what lets a photo row go."""
    trip_id = uuid.UUID(str(trip_id))
    ApiRequest.objects.filter(trip_id=trip_id).delete()
    Asset.objects.filter(trip_id=trip_id).delete()


def register_rows_of(name: str, collector: RowCollector) -> None:
    """Let ``collector`` take away or blank the rows its module keeps of a
    trip, inside the deletion's transaction. One name, one owner, as for the
    file collectors."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("a row collector is registered under a non-empty name")
    if not callable(collector):
        raise TypeError(f"the row collector of {name} must be callable")
    earlier = _row_collectors.get(name)
    if earlier is not None and earlier is not collector:
        raise ValueError(f"{name} is already registered with another row collector")
    _row_collectors[name] = collector


def row_collectors() -> tuple[str, ...]:
    """The names that have a row collector, in alphabetical order."""
    return tuple(sorted(_row_collectors))


def purge_rows_of(trip_id) -> None:
    """Run every registered row collector of the trip. Runs inside the
    deletion's transaction, after the tombstone is written; a collector that
    raises stops the deletion, and nothing is taken away."""
    trip_id = uuid.UUID(str(trip_id))
    for name in row_collectors():
        _row_collectors[name](trip_id)


def files_of(trip_id) -> tuple[str, ...]:
    """Every key of the trip's private files: of the photos in its rows, and
    of whatever every registered collector lists. A key a collector names that
    is not of the grammar, or that lies in the namespace of another trip, is
    not taken: the purge takes only what the storage would open for this trip.
    A collector that raises, or answers badly, no longer stops the deletion —
    that left the person a 500 marked retryable for a mistake of another
    module: one ERROR line names the collector, and whatever it kept under the
    namespace of the trip is taken by the sweep (``take_down``) whether it
    was listed or not."""
    trip_id = uuid.UUID(str(trip_id))
    keys: set[str] = set()
    for asset in Asset.objects.filter(trip_id=trip_id):
        keys.update((asset.original_key, asset.proxy_key, asset.thumbnail_key))
    for name in collectors():
        try:
            listed = tuple(_collectors[name](trip_id))
            mine = []
            for key in listed:
                if parse_key(key)[0] != str(trip_id):
                    raise InvalidKey(f"{name} listed a key of another trip")
                mine.append(key)
        except Exception as error:
            logger.error(
                "The collector %s did not answer (%s); what it keeps under the "
                "namespace of the trip is taken by the sweep.",
                name,
                type(error).__name__,
            )
            continue
        keys.update(mine)
    return tuple(sorted(keys))


def unlisted(storage: PrivateStorage, trip_id, listed: Iterable[str]) -> tuple[str, ...]:
    """The keys under the namespace of the trip that ``listed`` does not name:
    what no row and no collector said it keeps."""
    named = set(listed)
    return tuple(sorted(key for key in storage.keys_of(trip_id) if key not in named))


def take_down(storage: PrivateStorage, trip_id, listed: Iterable[str]) -> None:
    """Take the files of a deleted trip away, once the deletion is committed:
    the keys the rows and the collectors listed first, then whatever else lies
    under the namespace of the trip — a file a module keeps without listing it
    is unreachable from the moment of the tombstone, and is not left on the
    disk to wait for part two. Two lines at most: how many files no collector
    listed, and — when anything could not be removed — the one summary of how
    many are left. What is left is not lost: the keys of a tombstone's files
    are in its rows, and a later pass takes them — ``purge`` is idempotent,
    an absent file is no error."""
    named = tuple(listed)
    _removed, left = purge(storage, named)
    forgotten = unlisted(storage, trip_id, named)
    _extra, forgotten_left = purge(storage, forgotten)
    if forgotten:
        logger.warning(
            "The deletion of trip %s took %d file(s) of its namespace that no collector listed.",
            trip_id,
            len(forgotten),
        )
    remaining = left + forgotten_left
    if remaining:
        logger.warning(
            "The deletion of trip %s left %d file(s) in the storage; the next pass takes them.",
            trip_id,
            remaining,
        )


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
    "KEPT",
    "collectors",
    "files_of",
    "purge",
    "purge_rows_of",
    "register_files_of",
    "register_rows_of",
    "row_collectors",
    "take_down",
    "trips_rows",
    "unlisted",
]
