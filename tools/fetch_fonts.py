"""Fetch the fonts TravelBook renders its books with (ADR-0004).

Why a script
------------
The PDF renderer needs two typefaces, Lato and Noto Serif. Their files are not
kept in the repository, and every environment that renders (the developer
machine, CI, the server image) must use byte-identical files, or line breaks
differ between environments. System packages cannot promise that: versions and
hinting differ between distributions, and the Windows development machine has
none. So the developer, CI and the Dockerfile all call this one script. It
downloads eight static TTF files from the official repositories at fixed
commits, checks each one against a pinned SHA-256 and stores it below the font
root. The font root is never committed.

Licence
-------
Both families are licensed under the SIL Open Font License, Version 1.1. It
allows using, bundling and embedding the fonts with software on condition that
each copy carries the copyright notice and the licence; documents created with
the fonts are not covered by these conditions. The fonts are stored unmodified,
and the two licence texts are fetched with them so that an image or a release
can carry the attribution: ``lato/OFL.txt`` (Copyright (c) 2010-2014 by
tyPoland Lukasz Dziedzic, Reserved Font Name "Lato") and ``noto/LICENSE``
(Copyright 2018 The Noto Project Authors).

Layout and usage
----------------
``<font root>/lato/`` holds the four Lato TTF files and ``OFL.txt``;
``<font root>/noto/`` holds the four NotoSerif TTF files and ``LICENSE``.

    python tools/fetch_fonts.py [--target DIR] [--verify-only]

The font root is DIR, else the environment variable ``TRAVELBOOK_FONT_ROOT``,
else ``.fonts`` in the repository. The script prints one line per file, ``OK``
with the hash or ``FAIL`` with the reason, and exits 0 only when every file is
present with its pinned hash. ``--verify-only`` never downloads and never
writes.

Standard library only, so it runs before any dependency is installed.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import os
import sys
import tempfile
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from email.message import Message
from pathlib import Path
from typing import IO

__all__ = [
    "FONTS",
    "FONT_FILES",
    "FontDownloadError",
    "FontFile",
    "download",
    "fetch_fonts",
    "font_root",
    "main",
    "verify_fonts",
]

FONT_ROOT_ENV = "TRAVELBOOK_FONT_ROOT"
RAW_GITHUB_HOST = "raw.githubusercontent.com"
GOOGLE_FONTS = "google/fonts"
GOOGLE_FONTS_COMMIT = "f3b885d5590e307e02542f1a724cec55d567fdaa"
NOTO_FONTS = "notofonts/noto-fonts"
NOTO_FONTS_COMMIT = "88da0baa7d1054eca186edb439c97449bfe7b8dd"
TIMEOUT_SECONDS = 30
MAX_BYTES = 32 * 1024 * 1024
CHUNK_BYTES = 1024 * 1024
DEFAULT_FONT_ROOT = Path(__file__).resolve().parent.parent / ".fonts"

Downloader = Callable[[str], bytes]


class FontDownloadError(Exception):
    """A download was refused or failed; the message says why."""


@dataclass(frozen=True)
class FontFile:
    """One pinned file: its place below the font root and its fixed source."""

    name: str
    subdir: str
    url: str
    sha256: str

    @property
    def relative(self) -> str:
        """Position below the font root with forward slashes, e.g. ``lato/Lato-Bold.ttf``."""
        return f"{self.subdir}/{self.name}"

    @property
    def is_font(self) -> bool:
        return self.name.endswith(".ttf")


def _raw(repo: str, commit: str, path: str) -> str:
    return f"https://{RAW_GITHUB_HOST}/{repo}/{commit}/{path}"


# The SHA-256 values of the fonts are those of ADR-0004 in docs/decisions.md;
# a test compares the two, so changing one without the other fails.
FONTS: tuple[FontFile, ...] = (
    FontFile(
        "Lato-Regular.ttf",
        "lato",
        _raw(GOOGLE_FONTS, GOOGLE_FONTS_COMMIT, "ofl/lato/Lato-Regular.ttf"),
        "d636e4683231f931eda222d588e944d082bfd3bdba02f928bee461c0f185b251",
    ),
    FontFile(
        "Lato-Bold.ttf",
        "lato",
        _raw(GOOGLE_FONTS, GOOGLE_FONTS_COMMIT, "ofl/lato/Lato-Bold.ttf"),
        "8a0aace75d33794eece4b28187bfc1df0bbd2888b5d8a56e01788c8d65d16be1",
    ),
    FontFile(
        "Lato-Italic.ttf",
        "lato",
        _raw(GOOGLE_FONTS, GOOGLE_FONTS_COMMIT, "ofl/lato/Lato-Italic.ttf"),
        "e399c44efe1387100531d26c7e4800c5d12251b890d6654a3098c7c679cb1786",
    ),
    FontFile(
        "Lato-BoldItalic.ttf",
        "lato",
        _raw(GOOGLE_FONTS, GOOGLE_FONTS_COMMIT, "ofl/lato/Lato-BoldItalic.ttf"),
        "62c1b7f0d2e74b45960154c3520efc337b553db0961bfdc950d5618334596cc8",
    ),
    FontFile(
        "OFL.txt",
        "lato",
        _raw(GOOGLE_FONTS, GOOGLE_FONTS_COMMIT, "ofl/lato/OFL.txt"),
        "74ba064d03f1f1c4a952da936c3eb71866c34404916734de3cae73b34357e59e",
    ),
    FontFile(
        "NotoSerif-Regular.ttf",
        "noto",
        _raw(NOTO_FONTS, NOTO_FONTS_COMMIT, "hinted/ttf/NotoSerif/NotoSerif-Regular.ttf"),
        "c8f669ceb2c9c60ccf55198b305e08a997ffca79a38cc7eeb551e643cbe66505",
    ),
    FontFile(
        "NotoSerif-Bold.ttf",
        "noto",
        _raw(NOTO_FONTS, NOTO_FONTS_COMMIT, "hinted/ttf/NotoSerif/NotoSerif-Bold.ttf"),
        "3b2086a869bcded2aeb4416fc281ceec9d6ce3c06756cda19f8f763636204e7d",
    ),
    FontFile(
        "NotoSerif-Italic.ttf",
        "noto",
        _raw(NOTO_FONTS, NOTO_FONTS_COMMIT, "hinted/ttf/NotoSerif/NotoSerif-Italic.ttf"),
        "0ea81d6b54fc8aa5dff0fd6ebe7cfa431e9e6cf747a8d4aa33581fa0aaccffea",
    ),
    FontFile(
        "NotoSerif-BoldItalic.ttf",
        "noto",
        _raw(NOTO_FONTS, NOTO_FONTS_COMMIT, "hinted/ttf/NotoSerif/NotoSerif-BoldItalic.ttf"),
        "4fb8737145b4a503d548af4b517afdfc532e44a96ac15378257e825741334eec",
    ),
    FontFile(
        "LICENSE",
        "noto",
        _raw(NOTO_FONTS, NOTO_FONTS_COMMIT, "LICENSE"),
        "0dab92d0544f7b233403f14b84a663bdbfa746982eda629e7f4f9ffe1b036feb",
    ),
)
FONT_FILES: tuple[str, ...] = tuple(entry.name for entry in FONTS if entry.is_font)


def font_root(
    cli_target: str | os.PathLike[str] | None = None,
    env: Mapping[str, str] | None = None,
) -> Path:
    """Return the font root: the CLI target, else ``TRAVELBOOK_FONT_ROOT``, else ``<repo>/.fonts``.

    The variable is read from ``env`` (default ``os.environ``); a blank value counts as unset.
    A relative value is taken relative to the current directory.
    """
    if cli_target is not None:
        return _absolute(cli_target)
    variables = os.environ if env is None else env
    configured = variables.get(FONT_ROOT_ENV, "").strip()
    if configured:
        return _absolute(configured)
    return DEFAULT_FONT_ROOT


def _absolute(location: str | os.PathLike[str]) -> Path:
    return Path(location).expanduser().resolve()


def verify_fonts(target: str | os.PathLike[str], manifest: Sequence[FontFile] = FONTS) -> list[str]:
    """List the files below ``target`` that are missing or have another hash.

    Empty means all are fine. Nothing is downloaded and nothing is written.
    """
    directory = Path(target)
    return [
        f"{entry.relative}: {reason}"
        for entry in manifest
        if (reason := _check_file(directory, entry))
    ]


def fetch_fonts(
    target: str | os.PathLike[str],
    manifest: Sequence[FontFile] = FONTS,
    downloader: Downloader | None = None,
) -> list[str]:
    """Make every file of ``manifest`` exist below ``target`` with its pinned hash.

    A file that is already right is left alone. A missing or wrong file is
    downloaded, checked and atomically replaced; if that fails, the existing
    file stays as it is. The result names the files that are still not usable,
    one line each; empty means all are fine.
    """
    fetch = download if downloader is None else downloader
    return [
        f"{entry.relative}: {reason}"
        for entry, reason in _sync(Path(target), manifest, fetch)
        if reason is not None
    ]


def main(argv: Sequence[str] | None = None, manifest: Sequence[FontFile] = FONTS) -> int:
    """Run the command line; return 0 when every file is present with its pinned hash, else 1.

    ``manifest`` is a parameter so that tests can use a small one; the command
    line always works on :data:`FONTS`.
    """
    parser = argparse.ArgumentParser(
        prog="fetch_fonts.py",
        description="Fetch the pinned fonts (ADR-0004), or only verify the stored ones.",
    )
    parser.add_argument(
        "--target",
        metavar="DIR",
        help="font root; default: $TRAVELBOOK_FONT_ROOT, else .fonts in the repository",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="only check the files; never download and never write",
    )
    args = parser.parse_args(argv)
    if args.target is not None and not args.target.strip():
        parser.error("--target must not be empty")
    downloader = None if args.verify_only else download
    failed = False
    for entry, reason in _sync(font_root(args.target), manifest, downloader):
        if reason is None:
            print(f"OK {entry.relative} {entry.sha256}")
        else:
            failed = True
            print(f"FAIL {entry.relative} {reason}")
    return 1 if failed else 0


def _sync(
    target: Path, manifest: Sequence[FontFile], downloader: Downloader | None
) -> Iterator[tuple[FontFile, str | None]]:
    """Yield ``(entry, reason)`` for every entry in order.

    ``reason`` is ``None`` when the file is fine. With a downloader the files
    are repaired first; without one nothing is downloaded or written.
    """
    for entry in manifest:
        reason = _check_file(target, entry)
        if reason is not None and downloader is not None:
            reason = _refetch(target, entry, downloader)
        yield entry, reason


def _path(target: Path, entry: FontFile) -> Path:
    return target / entry.subdir / entry.name


def _check_file(target: Path, entry: FontFile) -> str | None:
    """Return ``None`` when the stored file has its pinned hash, else why it is not usable."""
    try:
        with _path(target, entry).open("rb") as handle:
            actual = hashlib.file_digest(handle, "sha256").hexdigest()
    except FileNotFoundError:
        return "missing"
    except OSError as exc:
        return f"cannot read: {exc}"
    if actual != entry.sha256:
        return f"hash mismatch (expected {entry.sha256}, actual {actual})"
    return None


def _refetch(target: Path, entry: FontFile, downloader: Downloader) -> str | None:
    """Download ``entry`` and put it in place; return ``None``, or why it is still not usable."""
    try:
        data = downloader(entry.url)
    except Exception as exc:  # reported for this file; one bad file must not stop the others
        return f"download failed: {exc}"
    actual = hashlib.sha256(data).hexdigest()
    if actual != entry.sha256:
        return f"hash mismatch (expected {entry.sha256}, actual {actual})"
    try:
        _write_atomically(_path(target, entry), data)
    except OSError as exc:
        return f"cannot write: {exc}"
    return None


def _write_atomically(path: Path, data: bytes) -> None:
    """Put ``data`` at ``path`` so that no reader ever sees a partial file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".part"
    )
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
        # mkstemp makes the file readable by its owner only, while the image
        # may run as another user than the one that fetched the fonts.
        os.chmod(temporary, 0o644)
        os.replace(temporary, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


def download(url: str, timeout: float = TIMEOUT_SECONDS) -> bytes:
    """Return the bytes at ``url``, or raise :class:`FontDownloadError`.

    Only HTTPS is accepted, for redirects as well. Each connection and each
    read gets ``timeout`` seconds, and a response above ``MAX_BYTES`` is refused.
    """
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise FontDownloadError(f"refusing a URL that is not HTTPS with a host: {url}")
    request = urllib.request.Request(url)
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            return _read_bounded(response)
    except FontDownloadError:
        raise
    except Exception as exc:
        raise FontDownloadError(str(exc) or type(exc).__name__) from exc


def _read_bounded(response: IO[bytes]) -> bytes:
    chunks: list[bytes] = []
    size = 0
    while chunk := response.read(CHUNK_BYTES):
        size += len(chunk)
        if size > MAX_BYTES:
            raise FontDownloadError(f"refusing a response larger than {MAX_BYTES} bytes")
        chunks.append(chunk)
    return b"".join(chunks)


class _HttpsOnlyRedirect(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only when its target is HTTPS as well; never downgrade."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes] | None,
        code: int,
        msg: str,
        headers: Message,
        newurl: str,
    ) -> urllib.request.Request | None:
        if urllib.parse.urlsplit(newurl).scheme != "https":
            raise FontDownloadError(f"refusing a redirect to a URL that is not HTTPS: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_HttpsOnlyRedirect)


if __name__ == "__main__":
    sys.exit(main())
