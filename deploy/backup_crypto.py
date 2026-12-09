"""The authentication code of a backup archive (deploy/backup.sh).

Encrypt-then-MAC: the archive is encrypted by OpenSSL (AES-256-CTR, its key
derived inside OpenSSL from the passphrase file), and this script computes the
HMAC-SHA256 that seals it. The MAC key is derived from the passphrase with
PBKDF2-HMAC-SHA256, 600000 iterations, over the initialization vector of the
archive and the label ``travelbook-mac-v1``; the encryption key is derived
over the random salt of the archive. Two distinct derivations of one
passphrase: knowing one of the keys says nothing about the other (ADR-0054).

The MAC travels as the last 32 bytes of the archive and is verified before
anything is decrypted. Why this script and not OpenSSL for the HMAC as well:
the command line of OpenSSL takes an HMAC key only as an argument, and no
secret belongs on a command line, where the process list of the host reads it
(docs/runbook.md, step 5). The passphrase is read from its file here, and
never printed; the MAC itself is not a secret, it travels in the archive.

Standard library only. python3 is a prerequisite of the host (docs/runbook.md,
step 2).

Usage:
  python3 deploy/backup_crypto.py mac ARCHIVE --pass-file FILE --salt-hex HEX
      [--skip-last N]   print the MAC of everything but the last N bytes
  python3 deploy/backup_crypto.py append-mac ARCHIVE --pass-file FILE --salt-hex HEX
      append the MAC to the archive
  python3 deploy/backup_crypto.py verify ARCHIVE --pass-file FILE --salt-hex HEX
      compare the MAC with the last 32 bytes; exit 0 only when they match
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import os
import sys
from pathlib import Path

LABEL = b"travelbook-mac-v1"
ITERATIONS = 600000
MAC_BYTES = 32
CHUNK = 1 << 20


def passphrase_of(path: str) -> bytes:
    """The first line of the file, without its line end: what OpenSSL reads
    from ``-pass file:``."""
    data = Path(path).read_bytes()
    first = data.split(b"\n", 1)[0]
    if first.endswith(b"\r"):
        first = first[:-1]
    return first


def mac_key(passphrase: bytes, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", passphrase, salt + LABEL, ITERATIONS)


def mac_of(path: str, key: bytes, skip_last: int) -> bytes:
    """HMAC-SHA256 over the file, streamed, without its last ``skip_last``
    bytes."""
    size = os.path.getsize(path)
    end = size - skip_last
    if end < 0:
        raise SystemExit(f"{path} is smaller than the {skip_last} bytes left out")
    digest = hmac.new(key, digestmod="sha256")
    read = 0
    with open(path, "rb") as handle:
        while read < end:
            chunk = handle.read(min(CHUNK, end - read))
            if not chunk:
                raise SystemExit(f"{path} ended before byte {end}")
            digest.update(chunk)
            read += len(chunk)
    return digest.digest()


def salt_of(text: str) -> bytes:
    try:
        return bytes.fromhex(text)
    except ValueError:
        raise SystemExit(f"the salt {text!r} is not hexadecimal") from None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("mac", "print the MAC of everything but the last bytes"),
        ("append-mac", "append the MAC to the archive"),
        ("verify", "compare the MAC with the last bytes of the archive"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("archive")
        command.add_argument("--pass-file", required=True)
        command.add_argument("--salt-hex", required=True)
        if name == "mac":
            command.add_argument("--skip-last", type=int, default=MAC_BYTES)
    arguments = parser.parse_args()

    key = mac_key(passphrase_of(arguments.pass_file), salt_of(arguments.salt_hex))
    if arguments.command == "mac":
        print(mac_of(arguments.archive, key, arguments.skip_last).hex())
        return 0
    if arguments.command == "append-mac":
        # The MAC does not exist yet: it covers the whole archive.
        with open(arguments.archive, "ab") as handle:
            handle.write(mac_of(arguments.archive, key, 0))
        return 0
    # The stored MAC is the last 32 bytes, read from where they are: an
    # archive is read once for the MAC of its body and once for these bytes,
    # never into memory as a whole. An archive shorter than its MAC never
    # reaches the comparison: refused before the seek, which cannot go that
    # far back.
    if os.path.getsize(arguments.archive) < MAC_BYTES:
        print(
            f"{Path(arguments.archive).name} is smaller than its authentication code"
            f" of {MAC_BYTES} bytes",
            file=sys.stderr,
        )
        return 1
    with open(arguments.archive, "rb") as handle:
        handle.seek(-MAC_BYTES, os.SEEK_END)
        stored = handle.read(MAC_BYTES)
    if not hmac.compare_digest(mac_of(arguments.archive, key, MAC_BYTES), stored):
        print(
            f"{Path(arguments.archive).name} does not match its authentication code",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
