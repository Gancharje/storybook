"""Private file storage: the interface and the local disk backend.

Originals, proxies, derivatives, generated art and PDFs are private (spec/06).
A key is made here and nowhere else — ``<trip id>/<category>/<uuid>.<suffix>``
— never by a client or a model, and no function of this module returns a URL.
No directory of the storage is served by a web server: a file is reached only
through a service that has checked the owner (``trips.services``).

The interface keeps the backend out of the rules that use a stored file. Which
backend is constructed is decided by the service that opens or writes the
file (``trips.services.open_private_file`` today); a second backend, S3 or
another, is a change there and wherever a later module writes. The local
backend keeps every file below one root, in directories readable by the owner
only, and refuses a path that is a symbolic link or that resolves outside
the root (a link on the way that leads inside the root is followed).

Reading settings is not this module's work: a service constructs the backend
with the configured root.
"""

from __future__ import annotations

import abc
import contextlib
import os
import re
import tempfile
import uuid
from pathlib import Path
from typing import BinaryIO

# What a file is: the second part of every key.
CATEGORIES = frozenset({"original", "proxy", "derivative", "thumbnail", "art", "pdf"})

# The only forms a stored file takes, each with one content type. An upload
# the application does not turn into one of these is never stored.
SUFFIX_TYPES = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "pdf": "application/pdf",
    "svg": "image/svg+xml",
}

_HEX = r"[0-9a-f]"
_UUID = rf"{_HEX}{{8}}-{_HEX}{{4}}-{_HEX}{{4}}-{_HEX}{{4}}-{_HEX}{{12}}"
# Matched over the whole key, and not with ``$``: that accepts a final newline.
_KEY = re.compile(rf"({_UUID})/([a-z]+)/({_UUID})\.([a-z0-9]+)")


def _allowed_suffix(category: str, suffix: str) -> bool:
    return suffix in SUFFIX_TYPES and (suffix != "svg" or category == "art")


class InvalidKey(ValueError):
    """A key that was not made by ``new_key``: refused before anything is opened."""


def new_key(trip_id: uuid.UUID, category: str, suffix: str) -> str:
    """A key for a new file of a trip. The caller does not choose the name."""
    if category not in CATEGORIES:
        raise InvalidKey(f"unknown category: {category!r}")
    if not _allowed_suffix(category, suffix):
        raise InvalidKey(f"unknown suffix: {suffix!r}")
    try:
        owner = str(uuid.UUID(str(trip_id)))
    except ValueError:
        raise InvalidKey("a trip id is a UUID") from None
    return f"{owner}/{category}/{uuid.uuid4()}.{suffix}"


def parse_key(key: str) -> tuple[str, str, str, str]:
    """Split a key into (trip id, category, stem, suffix); refuse anything else.

    The grammar admits no dot, no dot-dot and no second slash, so a traversal
    or a path of another shape is refused by the form alone.
    """
    if not isinstance(key, str):
        raise InvalidKey("a key is a string")
    match = _KEY.fullmatch(key)
    if match is None:
        raise InvalidKey("not a key of the private storage")
    trip_id, category, stem, suffix = match.groups()
    if category not in CATEGORIES or not _allowed_suffix(category, suffix):
        raise InvalidKey("not a key of the private storage")
    return trip_id, category, stem, suffix


def key_belongs_to(key: str, trip_id) -> bool:
    """Whether the key lies in the namespace of the trip."""
    try:
        return parse_key(key)[0] == str(uuid.UUID(str(trip_id)))
    except (InvalidKey, ValueError):
        return False


def derived_key(trip_id, category: str, stem: str | uuid.UUID, suffix: str) -> str:
    """A key whose file name is given, not drawn: the same inputs make the
    same key, so that writing again under it replaces the same file instead of
    leaving another. Made for a derived file that belongs to one record; the
    caller derives the stem from the record (an id of the trip's own). Like
    ``new_key``, this is where keys are made: a caller brings what the key
    stands for, never a name."""
    if category not in CATEGORIES:
        raise InvalidKey(f"unknown category: {category!r}")
    if not _allowed_suffix(category, suffix):
        raise InvalidKey(f"unknown suffix: {suffix!r}")
    try:
        owner = str(uuid.UUID(str(trip_id)))
        name = str(uuid.UUID(str(stem)))
    except (AttributeError, TypeError, ValueError):
        raise InvalidKey("a key is named by a trip id and a file id, both UUIDs") from None
    return f"{owner}/{category}/{name}.{suffix}"


# Lane A — PR-04
# The longest key as text: a trip id, the longest category, a file id, a dot
# and the longest suffix. A column that holds a key is this long.
KEY_MAX_LENGTH = 100


def key_syntax(category: str, *suffixes: str) -> str:
    """The grammar of the keys of one ``category``, as a regular expression
    matched over the whole key but for its anchors — the form a check
    constraint of a database writes (``core.db``). ``suffixes`` names the forms
    the column may hold; without any, every form the storage holds."""
    if category not in CATEGORIES:
        raise InvalidKey(f"unknown category: {category!r}")
    forms = suffixes or tuple(s for s in SUFFIX_TYPES if _allowed_suffix(category, s))
    if not forms or any(not _allowed_suffix(category, suffix) for suffix in forms):
        raise InvalidKey("a suffix is one the storage holds")
    return rf"{_UUID}/{category}/{_UUID}\.({'|'.join(sorted(forms))})"


def content_type(suffix: str) -> str:
    """The content type a stored file is served as; nothing is guessed from bytes."""
    return SUFFIX_TYPES[suffix]


class PrivateStorage(abc.ABC):
    """What a private storage backend does. Keys come from ``new_key``."""

    @abc.abstractmethod
    def save(self, trip_id: uuid.UUID, category: str, data: bytes, suffix: str) -> str:
        """Store the bytes under a new key and return it."""

    @abc.abstractmethod
    def open(self, key: str) -> BinaryIO:
        """Open a stored file for reading. ``FileNotFoundError`` when absent."""

    @abc.abstractmethod
    def delete(self, key: str) -> None:
        """Remove a stored file; an absent one is no error."""

    @abc.abstractmethod
    def exists(self, key: str) -> bool:
        """Whether a stored file is there."""


class LocalStorage(PrivateStorage):
    """Files below one directory of the local disk.

    A file is written whole under a temporary name and moved into place, so a
    reader never sees a half-written file and a failed write leaves nothing
    behind under the final name.
    """

    def __init__(self, root):
        self.root = Path(root)

    def __repr__(self) -> str:
        return f"{type(self).__name__}({str(self.root)!r})"

    def save(self, trip_id: uuid.UUID, category: str, data: bytes, suffix: str) -> str:
        if not isinstance(data, bytes | bytearray | memoryview):
            raise TypeError("data must be bytes")
        key = new_key(trip_id, category, suffix)
        self._write(self._path(key), data)
        return key

    def save_as(self, key: str, data: bytes) -> str:
        """Write the bytes under a key ``derived_key`` made: a file the key
        already holds is replaced in one move, so a derived file is written
        again where it was, never twice."""
        if not isinstance(data, bytes | bytearray | memoryview):
            raise TypeError("data must be bytes")
        parse_key(key)  # the form ``save`` writes and ``open`` reads
        self._write(self._path(key), data)
        return key

    def _write(self, target: Path, data: bytes) -> None:
        """The bytes of a file, written whole: under a temporary name first,
        then moved into place, so a reader never sees a half-written file and
        a failed write leaves nothing behind under the final name."""
        self._private_directory(target.parent)
        descriptor, temporary = tempfile.mkstemp(dir=target.parent, prefix=".part-")
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(bytes(data))
                handle.flush()
                # An original that was accepted must still be there after a crash.
                with contextlib.suppress(OSError):
                    os.fsync(handle.fileno())
            # Readable by the owner only, where the system has file modes.
            with contextlib.suppress(OSError):
                os.chmod(temporary, 0o600)
            os.replace(temporary, target)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(temporary)
            raise

    def open(self, key: str) -> BinaryIO:
        return self._path(key).open("rb")

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def _path(self, key: str) -> Path:
        """Where a key lies, after checking that it stays inside the root."""
        trip_id, category, stem, suffix = parse_key(key)
        root = self.root.resolve()
        candidate = self.root / trip_id / category / f"{stem}.{suffix}"
        # A link inside the tree must not lead out of it: neither one on the
        # way nor the file itself.
        if candidate.is_symlink() or not candidate.resolve().is_relative_to(root):
            raise InvalidKey("outside the private directory")
        return candidate

    def _private_directory(self, path: Path) -> None:
        """Create ``path`` and whatever is missing above it, up to the root.

        Each directory is created with the owner-only mode. ``mkdir`` with
        ``parents`` would give the ones above the default mode instead.
        """
        missing: list[Path] = []
        current = path
        while not current.exists():
            missing.append(current)
            if current == self.root:
                break
            current = current.parent
        for directory in reversed(missing):
            with contextlib.suppress(FileExistsError):
                directory.mkdir(mode=0o700)
