"""The listing of the files inside an archive of private files, by streaming.

Used by deploy/common.sh (``seal_backup`` and ``backup_verify``) in a one-off
container of the application image: the archive arrives on the standard
input, and the listing -- ``<sha256>  <path>`` of every regular file, in the
order of the paths -- leaves on the standard output. The code travels on the
command line (``python3 -c``, like deploy/known_migrations.py), so the image
needs nothing but the application.

The archive is read as a stream, member by member, and nothing is extracted
(ruling Y8): the only scratch of the helper is a tmpfs, and an archive of
private files has no upper bound -- the listing must not depend on the space
or the memory of the machine. One member is hashed at a time, in blocks; the
lines are sorted by path at the end, in the order of bytes, like the listing
of the live files (``find | LC_ALL=C sort``).
"""

import hashlib
import sys
import tarfile

BLOCK = 1 << 20


def _as_bytes(text: str) -> bytes:
    """The path as the archive holds it: exactly what ``find`` printed."""
    return text.encode(sys.getfilesystemencoding(), "surrogateescape")


def listing(stream) -> list[bytes]:
    entries = []
    with tarfile.open(fileobj=stream, mode="r|") as archive:
        for member in archive:
            if not member.isfile():
                continue
            name = member.name if member.name.startswith("./") else f"./{member.name}"
            digest = hashlib.sha256()
            reader = archive.extractfile(member)
            if reader is None:  # a regular member always carries content
                raise SystemExit(f"the content of {name} cannot be read")
            while True:
                block = reader.read(BLOCK)
                if not block:
                    break
                digest.update(block)
            entries.append((_as_bytes(name), _as_bytes(f"{digest.hexdigest()}  {name}\n")))
    return [line for _, line in sorted(entries, key=lambda entry: entry[0])]


def main() -> int:
    out = sys.stdout.buffer
    for line in listing(sys.stdin.buffer):
        out.write(line)
    out.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
