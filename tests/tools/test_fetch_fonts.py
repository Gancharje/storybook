"""Tests for tools/fetch_fonts.py. Standard library only; no test opens a network connection.

Run from the repository root::

    python -m unittest tests.tools.test_fetch_fonts

``fetch_fonts`` is exercised with an injected fake downloader and a small
synthetic manifest. The real ``download`` function is exercised with urllib's
lowest seam (``AbstractHTTPHandler.do_open``) replaced by canned responses. In
every test class ``socket.create_connection`` raises if anything tries to
connect.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib
import importlib.util
import io
import os
import re
import runpy
import socket
import stat
import sys
import tempfile
import unittest
import urllib.parse
from collections.abc import Sequence
from email.message import Message
from pathlib import Path
from unittest import mock
from urllib.error import URLError
from urllib.request import AbstractHTTPHandler

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOL_PATH = REPO_ROOT / "tools" / "fetch_fonts.py"
_SPEC = importlib.util.spec_from_file_location("fetch_fonts", TOOL_PATH)
fonts = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = fonts  # dataclasses resolve annotations through the module registry
_SPEC.loader.exec_module(fonts)

# What ADR-0004 fixes, in its order. No digest is repeated here: the pins are
# compared with the decision record itself below.
FONT_NAMES = (
    "Lato-Regular.ttf",
    "Lato-Bold.ttf",
    "Lato-Italic.ttf",
    "Lato-BoldItalic.ttf",
    "NotoSerif-Regular.ttf",
    "NotoSerif-Bold.ttf",
    "NotoSerif-Italic.ttf",
    "NotoSerif-BoldItalic.ttf",
)
REPOSITORY_OF = {"lato": "google/fonts", "noto": "notofonts/noto-fonts"}
# Where each file is stored below the font root -> where it lives in its repository.
UPSTREAM_PATHS = {
    "lato/Lato-Regular.ttf": "ofl/lato/Lato-Regular.ttf",
    "lato/Lato-Bold.ttf": "ofl/lato/Lato-Bold.ttf",
    "lato/Lato-Italic.ttf": "ofl/lato/Lato-Italic.ttf",
    "lato/Lato-BoldItalic.ttf": "ofl/lato/Lato-BoldItalic.ttf",
    "lato/OFL.txt": "ofl/lato/OFL.txt",
    "noto/NotoSerif-Regular.ttf": "hinted/ttf/NotoSerif/NotoSerif-Regular.ttf",
    "noto/NotoSerif-Bold.ttf": "hinted/ttf/NotoSerif/NotoSerif-Bold.ttf",
    "noto/NotoSerif-Italic.ttf": "hinted/ttf/NotoSerif/NotoSerif-Italic.ttf",
    "noto/NotoSerif-BoldItalic.ttf": "hinted/ttf/NotoSerif/NotoSerif-BoldItalic.ttf",
    # The Noto licence sits at the root of its repository, not next to the fonts.
    "noto/LICENSE": "LICENSE",
}
ADR_ROW = re.compile(
    r"^\|\s*`(?P<name>[^`]+)`\s*\|\s*(?P<repo>[\w.-]+/[\w.-]+)\s*`(?P<commit>[0-9a-f]{40})`"
    r"[^|]*\|\s*`(?P<sha256>[0-9a-f]{64})`\s*\|$",
    re.MULTILINE,
)

# A small synthetic manifest: two "families", three files, digests of the fake bytes.
FAKE_COMMIT = "b" * 40
CONTENTS = {
    "alpha/Alpha-Regular.ttf": b"not a real font: alpha regular",
    "alpha/OFL.txt": b"not a real licence",
    "beta/Beta-Bold.ttf": b"not a real font: beta bold",
}
MANIFEST = tuple(
    fonts.FontFile(
        Path(relative).name,
        relative.partition("/")[0],
        f"https://raw.githubusercontent.com/example/fonts/{FAKE_COMMIT}/{Path(relative).name}",
        hashlib.sha256(content).hexdigest(),
    )
    for relative, content in CONTENTS.items()
)
URLS = {entry.relative: entry.url for entry in MANIFEST}
ALPHA, BETA = URLS["alpha/Alpha-Regular.ttf"], URLS["beta/Beta-Bold.ttf"]


def adr_0004_pins() -> list[tuple[str, str, str, str]]:
    """The font rows of the table in ADR-0004, as ``(file, repository, commit, SHA-256)``."""
    decisions = (REPO_ROOT / "docs" / "decisions.md").read_text(encoding="utf-8")
    section = decisions.split("## ADR-0004", 1)[1].split("\n## ADR-", 1)[0]
    return ADR_ROW.findall(section)


def _subdirs() -> dict[str, str]:
    """``UPSTREAM_PATHS`` reduced to stored file -> family directory."""
    return {relative: relative.partition("/")[0] for relative in UPSTREAM_PATHS}


def digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def files_below(directory: Path) -> dict[str, bytes]:
    """Every file below ``directory`` with its content, keyed by its relative POSIX path."""
    found = {}
    for path in sorted(directory.rglob("*")):
        if path.is_file():
            found[path.relative_to(directory).as_posix()] = path.read_bytes()
    return found


def canned(*responses: object) -> contextlib.AbstractContextManager[mock.MagicMock]:
    """Replace urllib's lowest seam so that each request gets the next canned response."""
    return mock.patch.object(AbstractHTTPHandler, "do_open", side_effect=list(responses))


class FakeDownloader:
    """Stands in for the real download: canned bytes per URL, one failing URL, a log of calls."""

    def __init__(
        self, contents: dict[str, bytes] | None = None, failing: str | None = None
    ) -> None:
        self.contents = {entry.url: CONTENTS[entry.relative] for entry in MANIFEST}
        self.contents.update(contents or {})
        self.failing = failing
        self.calls: list[str] = []

    def __call__(self, url: str) -> bytes:
        self.calls.append(url)
        if url == self.failing:
            raise OSError("connection reset by peer")
        return self.contents[url]


class FakeResponse(io.BytesIO):
    """What http.client returns, reduced to what urllib's handlers touch."""

    def __init__(
        self,
        body: bytes = b"",
        status: int = 200,
        location: str | None = None,
        chunk_size: int | None = None,
    ) -> None:
        super().__init__(body)
        self.chunk_size = chunk_size
        self.status = self.code = status
        self.msg = "OK" if status == 200 else "Found" if location else "Error"
        self.headers = Message()
        if location is not None:
            self.headers["location"] = location

    def info(self) -> Message:
        return self.headers

    def read(self, size: int = -1) -> bytes:
        if self.chunk_size is not None:
            size = self.chunk_size if size < 0 else min(size, self.chunk_size)
        return super().read(size)


class OfflineTestCase(unittest.TestCase):
    """Base class: an attempt to open a network connection fails the test."""

    def setUp(self) -> None:
        guard = mock.patch.object(
            socket, "create_connection", side_effect=AssertionError("network connection attempted")
        )
        guard.start()
        self.addCleanup(guard.stop)


class SandboxTestCase(OfflineTestCase):
    """A private temporary directory; ``self.target`` is a font root inside it, not created yet."""

    def setUp(self) -> None:
        super().setUp()
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.sandbox = Path(self._temporary.name).resolve()
        self.target = self.sandbox / "fonts"


class TestManifest(OfflineTestCase):
    def test_exactly_eight_fonts_and_both_licences(self):
        licences = {entry.relative for entry in fonts.FONTS if not entry.is_font}
        self.assertEqual(len(fonts.FONTS), 10)
        self.assertEqual(len([entry for entry in fonts.FONTS if entry.is_font]), 8)
        self.assertEqual(licences, {"lato/OFL.txt", "noto/LICENSE"})

    def test_names_are_unique(self):
        relatives = [entry.relative for entry in fonts.FONTS]
        self.assertEqual(len(set(fonts.FONT_FILES)), 8)
        self.assertEqual(len(set(relatives)), len(relatives))

    def test_every_digest_is_a_lowercase_sha256(self):
        for entry in fonts.FONTS:
            with self.subTest(file=entry.relative):
                self.assertRegex(entry.sha256, r"^[0-9a-f]{64}$")

    def test_every_url_is_https_on_raw_githubusercontent_at_a_commit(self):
        for entry in fonts.FONTS:
            with self.subTest(file=entry.relative):
                parts = urllib.parse.urlsplit(entry.url)
                owner, repo, commit, *path = parts.path.strip("/").split("/")
                self.assertEqual(parts.scheme, "https")
                self.assertEqual(parts.netloc, "raw.githubusercontent.com")
                self.assertEqual(f"{owner}/{repo}", REPOSITORY_OF[entry.subdir])
                self.assertRegex(commit, r"^[0-9a-f]{40}$")  # a commit, never a branch name
                self.assertEqual("/".join(path), UPSTREAM_PATHS[entry.relative])
                self.assertEqual((parts.query, parts.fragment), ("", ""))

    def test_layout_and_font_order(self):
        self.assertEqual({entry.relative: entry.subdir for entry in fonts.FONTS}, _subdirs())
        self.assertEqual(set(UPSTREAM_PATHS), {entry.relative for entry in fonts.FONTS})
        self.assertEqual(fonts.FONT_FILES, FONT_NAMES)

    def test_font_pins_equal_adr_0004(self):
        pins = adr_0004_pins()
        self.assertEqual(len(pins), 8, "ADR-0004 must still list the eight fonts in one table")
        by_name = {entry.name: entry for entry in fonts.FONTS}
        for name, repository, commit, sha256 in pins:
            with self.subTest(font=name):
                self.assertEqual(by_name[name].sha256, sha256)
                self.assertIn(f"/{repository}/{commit}/", by_name[name].url)


class TestImport(OfflineTestCase):
    def test_module_is_importable_as_tools_fetch_fonts(self):
        """Importable as ``tools.fetch_fonts``: nothing installed may shadow ``tools``."""
        with mock.patch.object(sys, "path", [str(REPO_ROOT), *sys.path]):
            module = importlib.import_module("tools.fetch_fonts")
        self.assertEqual(Path(module.__file__).resolve(), TOOL_PATH)


class TestFetchFonts(SandboxTestCase):
    def test_fresh_fetch_writes_every_file_and_nothing_else(self):
        downloader = FakeDownloader()
        self.assertEqual(fonts.fetch_fonts(self.target, MANIFEST, downloader), [])
        self.assertEqual(files_below(self.target), CONTENTS)
        self.assertEqual([path.name for path in self.sandbox.iterdir()], ["fonts"])
        self.assertEqual(downloader.calls, [entry.url for entry in MANIFEST])

    def test_second_run_downloads_nothing(self):
        downloader = FakeDownloader()
        fonts.fetch_fonts(self.target, MANIFEST, downloader)
        downloader.calls.clear()
        self.assertEqual(fonts.fetch_fonts(self.target, MANIFEST, downloader), [])
        self.assertEqual(downloader.calls, [])

    def test_corrupted_file_is_downloaded_again_and_replaced(self):
        fonts.fetch_fonts(self.target, MANIFEST, FakeDownloader())
        (self.target / "alpha" / "Alpha-Regular.ttf").write_bytes(b"truncated")
        downloader = FakeDownloader()
        self.assertEqual(fonts.fetch_fonts(self.target, MANIFEST, downloader), [])
        self.assertEqual(downloader.calls, [ALPHA])
        self.assertEqual(files_below(self.target), CONTENTS)

    def test_failing_download_keeps_the_old_file_and_is_reported(self):
        fonts.fetch_fonts(self.target, MANIFEST, FakeDownloader())
        stale = self.target / "beta" / "Beta-Bold.ttf"
        stale.write_bytes(b"outdated but readable")
        problems = fonts.fetch_fonts(self.target, MANIFEST, FakeDownloader(failing=BETA))
        self.assertEqual(
            problems, ["beta/Beta-Bold.ttf: download failed: connection reset by peer"]
        )
        self.assertEqual(stale.read_bytes(), b"outdated but readable")

    def test_failing_download_of_a_missing_file_is_reported_and_the_rest_is_fetched(self):
        problems = fonts.fetch_fonts(self.target, MANIFEST, FakeDownloader(failing=BETA))
        self.assertEqual(
            problems, ["beta/Beta-Bold.ttf: download failed: connection reset by peer"]
        )
        self.assertFalse((self.target / "beta" / "Beta-Bold.ttf").exists())
        self.assertEqual(
            files_below(self.target),
            {
                relative: CONTENTS[relative]
                for relative in CONTENTS
                if relative.startswith("alpha/")
            },
        )

    def test_wrong_bytes_from_the_download_keep_the_old_file_and_leave_no_debris(self):
        fonts.fetch_fonts(self.target, MANIFEST, FakeDownloader())
        stale = self.target / "alpha" / "OFL.txt"
        stale.write_bytes(b"outdated but readable")
        error_page = b"<html>503 Service Unavailable</html>"
        downloader = FakeDownloader(contents={URLS["alpha/OFL.txt"]: error_page})
        problems = fonts.fetch_fonts(self.target, MANIFEST, downloader)
        expected = digest(CONTENTS["alpha/OFL.txt"])
        self.assertEqual(
            problems,
            [f"alpha/OFL.txt: hash mismatch (expected {expected}, actual {digest(error_page)})"],
        )
        self.assertEqual(stale.read_bytes(), b"outdated but readable")
        self.assertEqual(set(files_below(self.target)), set(CONTENTS))

    def test_default_downloader_is_the_real_one_and_refuses_plain_http(self):
        plain_http = ALPHA.replace("https://", "http://")
        entry = fonts.FontFile("Alpha-Regular.ttf", "alpha", plain_http, digest(b"x"))
        problems = fonts.fetch_fonts(self.target, [entry])
        self.assertEqual(len(problems), 1, problems)
        self.assertTrue(
            problems[0].startswith("alpha/Alpha-Regular.ttf: download failed: refusing"), problems
        )
        self.assertFalse(self.target.exists())

    @unittest.skipUnless(os.name == "posix", "file modes are a POSIX property")
    def test_fetched_files_are_readable_by_every_user(self):
        fonts.fetch_fonts(self.target, MANIFEST, FakeDownloader())
        for path in self.target.rglob("*"):
            if path.is_file():
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o644, path)


class TestVerifyFonts(SandboxTestCase):
    def test_reports_every_missing_file_and_creates_nothing(self):
        problems = fonts.verify_fonts(self.target, MANIFEST)
        self.assertEqual(problems, [f"{relative}: missing" for relative in CONTENTS])
        self.assertFalse(self.target.exists())

    def test_reports_mismatched_and_unreadable_files_by_name(self):
        fonts.fetch_fonts(self.target, MANIFEST, FakeDownloader())
        (self.target / "alpha" / "Alpha-Regular.ttf").write_bytes(b"truncated")
        beta = self.target / "beta" / "Beta-Bold.ttf"
        beta.unlink()
        beta.mkdir()
        problems = fonts.verify_fonts(self.target, MANIFEST)
        expected = digest(CONTENTS["alpha/Alpha-Regular.ttf"])
        self.assertEqual(len(problems), 2, problems)
        self.assertEqual(
            problems[0],
            f"alpha/Alpha-Regular.ttf: hash mismatch (expected {expected}, "
            f"actual {digest(b'truncated')})",
        )
        self.assertTrue(problems[1].startswith("beta/Beta-Bold.ttf: cannot read"), problems)

    def test_nothing_when_every_file_is_right(self):
        fonts.fetch_fonts(self.target, MANIFEST, FakeDownloader())
        self.assertEqual(fonts.verify_fonts(self.target, MANIFEST), [])


class TestFontRoot(SandboxTestCase):
    def test_cli_target_wins_over_the_environment(self):
        chosen, other = self.sandbox / "chosen", self.sandbox / "other"
        environment = {fonts.FONT_ROOT_ENV: str(other)}
        self.assertEqual(fonts.font_root(str(chosen), environment), chosen)
        self.assertEqual(fonts.font_root(chosen, environment), chosen)

    def test_environment_wins_over_the_default(self):
        configured = self.sandbox / "configured"
        self.assertEqual(fonts.font_root(None, {fonts.FONT_ROOT_ENV: str(configured)}), configured)
        self.assertEqual(fonts.FONT_ROOT_ENV, "TRAVELBOOK_FONT_ROOT")
        with mock.patch.dict(os.environ, {fonts.FONT_ROOT_ENV: str(configured)}):
            self.assertEqual(fonts.font_root(), configured)

    def test_default_is_fonts_in_the_repository(self):
        self.assertEqual(fonts.font_root(None, {}), REPO_ROOT / ".fonts")
        self.assertEqual(fonts.font_root(None, {fonts.FONT_ROOT_ENV: "  "}), REPO_ROOT / ".fonts")

    def test_relative_values_are_taken_from_the_working_directory(self):
        with contextlib.chdir(self.sandbox):
            self.assertEqual(fonts.font_root("fonts", {}), self.sandbox / "fonts")
            self.assertEqual(
                fonts.font_root(None, {fonts.FONT_ROOT_ENV: "fonts"}), self.sandbox / "fonts"
            )


class TestCommandLine(SandboxTestCase):
    def run_tool(
        self,
        *arguments: str,
        downloader: FakeDownloader | None = None,
        manifest: Sequence = fonts.FONTS,
    ) -> tuple[int, list[str]]:
        """Run ``main`` in-process; a download that the test did not arrange fails the test."""
        guard = mock.Mock(side_effect=AssertionError("unexpected download"))
        output = io.StringIO()
        with (
            mock.patch.object(fonts, "download", downloader or guard),
            contextlib.redirect_stdout(output),
        ):
            status = fonts.main(list(arguments), manifest)
        return status, output.getvalue().splitlines()

    def test_verify_only_reports_missing_files_and_never_downloads(self):
        status, lines = self.run_tool("--verify-only", "--target", str(self.target))
        self.assertEqual(status, 1)
        self.assertEqual(lines, [f"FAIL {entry.relative} missing" for entry in fonts.FONTS])
        self.assertFalse(self.target.exists())

    def test_verify_only_does_not_repair_a_corrupted_file(self):
        corrupted = self.target / "lato" / "Lato-Regular.ttf"
        corrupted.parent.mkdir(parents=True)
        corrupted.write_bytes(b"truncated")
        status, lines = self.run_tool("--verify-only", "--target", str(self.target))
        first = fonts.FONTS[0]
        self.assertEqual(status, 1)
        self.assertEqual(len(lines), len(fonts.FONTS))
        self.assertEqual(
            lines[0],
            f"FAIL {first.relative} hash mismatch (expected {first.sha256}, "
            f"actual {digest(b'truncated')})",
        )
        self.assertEqual(corrupted.read_bytes(), b"truncated")
        self.assertEqual(set(files_below(self.target)), {"lato/Lato-Regular.ttf"})

    def test_fetch_then_verify_only_print_one_ok_line_per_file(self):
        arguments = ("--target", str(self.target))
        ok_lines = [f"OK {entry.relative} {entry.sha256}" for entry in MANIFEST]
        status, lines = self.run_tool(*arguments, downloader=FakeDownloader(), manifest=MANIFEST)
        self.assertEqual((status, lines), (0, ok_lines))
        self.assertEqual(files_below(self.target), CONTENTS)
        status, lines = self.run_tool(*arguments, "--verify-only", manifest=MANIFEST)
        self.assertEqual((status, lines), (0, ok_lines))

    def test_a_failing_download_gives_one_fail_line_and_exit_status_one(self):
        downloader = FakeDownloader(failing=BETA)
        status, lines = self.run_tool(
            "--target", str(self.target), downloader=downloader, manifest=MANIFEST
        )
        self.assertEqual(status, 1)
        self.assertEqual(
            lines,
            [f"OK {entry.relative} {entry.sha256}" for entry in MANIFEST[:2]]
            + ["FAIL beta/Beta-Bold.ttf download failed: connection reset by peer"],
        )

    def test_target_defaults_to_the_environment_variable(self):
        with mock.patch.dict(os.environ, {fonts.FONT_ROOT_ENV: str(self.target)}):
            status, _ = self.run_tool(downloader=FakeDownloader(), manifest=MANIFEST)
        self.assertEqual(status, 0)
        self.assertEqual(files_below(self.target), CONTENTS)

    def test_blank_target_is_a_usage_error(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            fonts.main(["--target", "   "])
        self.assertEqual(raised.exception.code, 2)

    def test_script_as_the_build_runs_it_exits_with_one_when_files_are_missing(self):
        """The script file itself, including its ``sys.exit(main())`` line, executed in-process."""
        output = io.StringIO()
        with (
            mock.patch.object(
                sys, "argv", [str(TOOL_PATH), "--verify-only", "--target", str(self.target)]
            ),
            contextlib.redirect_stdout(output),
            self.assertRaises(SystemExit) as raised,
        ):
            runpy.run_path(str(TOOL_PATH), run_name="__main__")
        self.assertEqual(raised.exception.code, 1)
        self.assertEqual(
            output.getvalue().splitlines(),
            [f"FAIL {entry.relative} missing" for entry in fonts.FONTS],
        )
        self.assertFalse(self.target.exists())


class TestDownload(OfflineTestCase):
    """The real download function, with urllib's ``do_open`` replaced by canned responses."""

    URL = f"https://raw.githubusercontent.com/example/fonts/{FAKE_COMMIT}/Alpha-Regular.ttf"

    def test_non_https_urls_are_refused_before_any_request(self):
        with mock.patch.object(AbstractHTTPHandler, "do_open") as open_mock:
            for url in (
                "http://raw.githubusercontent.com/a/b.ttf",
                "ftp://raw.githubusercontent.com/a/b.ttf",
                "file:///etc/passwd",
                "data:application/x-font-ttf,AAAA",
                "//raw.githubusercontent.com/a/b.ttf",
                "https:/raw.githubusercontent.com/a/b.ttf",
            ):
                with self.subTest(url=url), self.assertRaises(fonts.FontDownloadError):
                    fonts.download(url)
        open_mock.assert_not_called()

    def test_reads_the_response_with_a_thirty_second_timeout(self):
        response = FakeResponse(b"ab" * 10_000, chunk_size=999)
        with canned(response) as open_mock:
            self.assertEqual(fonts.download(self.URL), b"ab" * 10_000)
        request = open_mock.call_args.args[1]
        self.assertEqual(request.get_full_url(), self.URL)
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(request.timeout, 30)
        self.assertEqual(fonts.TIMEOUT_SECONDS, 30)
        self.assertTrue(response.closed)

    def test_response_above_the_limit_is_refused(self):
        self.assertEqual(fonts.MAX_BYTES, 32 * 1024 * 1024)
        response = FakeResponse(b"x" * (fonts.MAX_BYTES + 1))
        with (
            canned(response),
            self.assertRaisesRegex(fonts.FontDownloadError, str(fonts.MAX_BYTES)),
        ):
            fonts.download(self.URL)
        self.assertTrue(response.closed)

    def test_http_error_status_is_reported(self):
        with (
            canned(FakeResponse(b"not here", status=404)),
            self.assertRaisesRegex(fonts.FontDownloadError, "404"),
        ):
            fonts.download(self.URL)

    def test_connection_errors_are_reported_with_their_message(self):
        with (
            canned(URLError(TimeoutError("timed out"))),
            self.assertRaisesRegex(fonts.FontDownloadError, "timed out"),
        ):
            fonts.download(self.URL)

    def test_error_without_text_still_names_its_type(self):
        with canned(OSError()), self.assertRaisesRegex(fonts.FontDownloadError, "^OSError$"):
            fonts.download(self.URL)

    def test_redirect_to_plain_http_is_refused_without_a_second_request(self):
        downgrade = "http://raw.githubusercontent.com/example/fonts/moved.ttf"
        first = FakeResponse(status=302, location=downgrade)
        with (
            canned(first, FakeResponse(b"must not be read")) as open_mock,
            self.assertRaisesRegex(fonts.FontDownloadError, "redirect"),
        ):
            fonts.download(self.URL)
        self.assertEqual(open_mock.call_count, 1)

    def test_redirect_that_stays_on_https_is_followed(self):
        moved = "https://raw.githubusercontent.com/example/fonts/moved.ttf"
        first = FakeResponse(status=302, location=moved)
        with canned(first, FakeResponse(b"moved bytes")) as open_mock:
            self.assertEqual(fonts.download(self.URL), b"moved bytes")
        self.assertEqual(open_mock.call_count, 2)
        request = open_mock.call_args.args[1]
        self.assertEqual(request.get_full_url(), moved)
        self.assertEqual(request.timeout, 30)
