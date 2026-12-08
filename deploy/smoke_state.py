"""Synthetic state of the production stack, for its smoke test in CI.

Never used on a server. The job ``production-smoke`` of
.github/workflows/ci.yml runs this code inside the running web container, on
the command line (``python -c``), with one argument:

    seed     three invited people, each with a trip and a private file
    mutate   one trip removed with its file; one more person with a trip and a file
    state    a digest of what is there, and the counts behind it

The digest is the same for the same state before a backup and after a restore:
it is taken over counts, over what is written here and over the contents of
the files, never over identifiers or times. Everything is made up: no photo,
person or story of anybody.
"""

import hashlib
import sys
from pathlib import Path

PHRASE = "made up for the smoke test of TravelBook"
COUNT = 3


def _content(index: int) -> bytes:
    """Bytes of a "photo": no decoder has to accept them, the storage keeps them.
    They differ from one file to the next; nothing is generated at random."""
    return b"smoke-photo-%d\x00" % index + bytes([index % 251 + 1]) * 4096


def _person(index: int) -> None:
    """An invited person with a trip and one private file."""
    from django.conf import settings

    from travelbook.accounts import services as accounts
    from travelbook.core.storage import LocalStorage
    from travelbook.trips import services as trips

    code = accounts.issue_invite()
    user = accounts.sign_up(username=f"smoke-{index}", password=PHRASE, invite_code=code)
    trip = trips.create_trip(user, language="en", name=f"Smoke {index}", consent=True)
    LocalStorage(settings.MEDIA_ROOT_PRIVATE).save(trip.id, "original", _content(index), "png")


def _files(directory: Path) -> list[tuple[str, str]]:
    """(category, sha256 of the file) of every file below a trip's directory."""
    if not directory.is_dir():
        return []
    entries = []
    for path in directory.rglob("*"):
        if path.is_file():
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            entries.append((path.relative_to(directory).parts[0], digest))
    return sorted(entries)


def seed() -> None:
    for index in range(COUNT):
        _person(index)


def mutate() -> None:
    from django.conf import settings

    from travelbook.core.storage import LocalStorage
    from travelbook.trips.models import Trip

    root = Path(settings.MEDIA_ROOT_PRIVATE)
    storage = LocalStorage(root)
    trip = Trip.objects.select_related("owner").order_by("owner__username").first()
    if trip is None:
        raise SystemExit("nothing to mutate: seed first")
    for path in sorted((root / str(trip.id)).rglob("*")):
        if path.is_file():
            storage.delete(path.relative_to(root).as_posix())
    trip.delete()
    _person(COUNT)


def state() -> None:
    from django.conf import settings
    from django.contrib.auth import get_user_model

    from travelbook.trips.models import Revision, Trip

    root = Path(settings.MEDIA_ROOT_PRIVATE)
    digest = hashlib.sha256()
    counts = {
        "users": get_user_model().objects.count(),
        "trips": Trip.objects.count(),
        "revisions": Revision.objects.count(),
    }
    digest.update(repr(counts).encode())
    files = 0
    for trip in Trip.objects.select_related("owner").order_by("owner__username", "name"):
        digest.update(f"trip={trip.owner.username}|{trip.name}|{trip.language}".encode())
        for category, file_digest in _files(root / str(trip.id)):
            digest.update(f"file={category}|{file_digest}".encode())
            files += 1
    print(
        f"users={counts['users']} trips={counts['trips']} "
        f"revisions={counts['revisions']} files={files}"
    )
    print("STATE " + digest.hexdigest())


def main() -> int:
    commands = {"seed": seed, "mutate": mutate, "state": state}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        print("usage: python -c <this code> seed|mutate|state", file=sys.stderr)
        return 2
    import django

    django.setup()
    commands[sys.argv[1]]()
    return 0


if __name__ == "__main__":
    sys.exit(main())
