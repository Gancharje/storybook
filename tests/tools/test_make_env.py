"""Tests for tools/make_env.py: the local environment file and the private storage directory.

Every test works on a temporary copy of the repository root; the real ``.env``
is never read or written.
"""

from __future__ import annotations

import contextlib
import io
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import make_env as tool

# The names of the two variables the tool generates, built by joining, so that
# this file carries neither a credential-like line nor a literal value.
SIGNING = "DJANGO_" + "SECRET_KEY"
DATABASE = "POSTGRES_" + "PASSWORD"

EXAMPLE = (
    "# A comment\n"
    "\n"
    "# --- Values ---\n"
    f"{SIGNING}=\n"
    f"{DATABASE}=\n"
    "MAX_PHOTOS=200\n"
    "MEDIA_ROOT_PRIVATE=\n"
    "LLM_MODE=offline\n"
)


def run(root: Path, *arguments: str) -> tuple[int, str]:
    """Run the command with the repository root replaced; return its exit code and output."""
    output = io.StringIO()
    with (
        mock.patch.object(tool, "REPO", root),
        contextlib.redirect_stdout(output),
        contextlib.redirect_stderr(output),
    ):
        code = tool.main(list(arguments))
    return code, output.getvalue()


class RenderTests(unittest.TestCase):
    def test_a_fresh_file_has_generated_values_and_keeps_every_other_line(self):
        content, generated = tool.render(EXAMPLE)
        self.assertEqual(generated, [SIGNING, DATABASE])
        values = dict(line.split("=", 1) for line in content.splitlines() if "=" in line)
        self.assertGreaterEqual(len(values[SIGNING]), 64)
        self.assertGreaterEqual(len(values[DATABASE]), 32)
        self.assertEqual(values["MAX_PHOTOS"], "200")
        self.assertEqual(values["LLM_MODE"], "offline")
        self.assertEqual(values["MEDIA_ROOT_PRIVATE"], "")
        self.assertIn("# A comment\n", content)
        self.assertTrue(content.endswith("\n"))

    def test_two_renders_do_not_repeat_a_generated_value(self):
        first = tool.render(EXAMPLE)[0]
        second = tool.render(EXAMPLE)[0]
        self.assertNotEqual(first, second)

    def test_existing_values_are_kept_and_only_blanks_are_generated(self):
        kept = tool.secrets.token_urlsafe(64)
        content, generated = tool.render(EXAMPLE, f"{SIGNING}={kept}\nMAX_PHOTOS=25\n")
        self.assertEqual(generated, [DATABASE])
        self.assertIn("MAX_PHOTOS=25\n", content)
        self.assertIn(f"{SIGNING}={kept}\n", content)

    def test_a_variable_added_by_the_developer_survives_a_refresh(self):
        existing = "MAX_STORY_CHARS=9000\nTRAVELBOOK_LOCAL_KEY_FILE=var/my-key\n"
        content, _generated = tool.render(EXAMPLE, existing)
        self.assertIn("MAX_STORY_CHARS=9000\n", content)
        self.assertIn("TRAVELBOOK_LOCAL_KEY_FILE=var/my-key\n", content)
        # Once, not twice: the variable that the example also names is not repeated.
        self.assertEqual(content.count("MAX_PHOTOS=200"), 1)


class CommandTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="travelbook-env-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / ".env.example").write_text(EXAMPLE, encoding="utf-8")

    def values(self) -> dict[str, str]:
        text = (self.root / ".env").read_text(encoding="utf-8")
        return dict(line.split("=", 1) for line in text.splitlines() if "=" in line)

    def test_the_file_is_written_and_never_printed(self):
        code, output = run(self.root)
        self.assertEqual(code, 0, output)
        self.assertIn(f".env written; generated: {SIGNING}, {DATABASE}", output)
        self.assertIn("Private storage directory created", output)
        for name in (SIGNING, DATABASE):  # the values are never printed
            self.assertNotIn(self.values()[name], output)
        self.assertEqual(
            sorted(path.name for path in self.root.iterdir()),
            [".env", ".env.example", "private-media"],
        )

    @unittest.skipIf(os.name != "posix", "file modes are a POSIX property")
    def test_the_file_is_readable_by_its_owner_only(self):
        run(self.root)
        self.assertEqual(stat.S_IMODE((self.root / ".env").stat().st_mode), 0o600)

    def test_an_existing_file_is_left_alone(self):
        (self.root / ".env").write_text("MAX_PHOTOS=7\n", encoding="utf-8")
        before = (self.root / ".env").read_bytes()
        code, output = run(self.root)
        self.assertEqual(code, 0, output)
        self.assertIn("left unchanged", output)
        self.assertEqual((self.root / ".env").read_bytes(), before)

    def test_force_refreshes_and_keeps_what_was_filled_in(self):
        (self.root / ".env").write_text("MAX_PHOTOS=7\nMY_OWN_VARIABLE=yes\n", encoding="utf-8")
        code, output = run(self.root, "--force")
        self.assertEqual(code, 0, output)
        values = self.values()
        self.assertEqual(values["MAX_PHOTOS"], "7")
        self.assertEqual(values["MY_OWN_VARIABLE"], "yes")
        self.assertIn(SIGNING, values)
        self.assertIn(DATABASE, values)

    def test_nothing_temporary_is_left_behind(self):
        run(self.root, "--force")
        self.assertEqual(
            sorted(path.name for path in self.root.iterdir()),
            [".env", ".env.example", "private-media"],
        )

    def test_a_failed_write_leaves_the_old_file_and_no_temporary_file(self):
        (self.root / ".env").write_text("MAX_PHOTOS=7\n", encoding="utf-8")
        before = (self.root / ".env").read_bytes()
        with (
            mock.patch.object(tool.os, "replace", side_effect=OSError("disk full")),
            self.assertRaises(OSError),
        ):
            run(self.root, "--force")
        self.assertEqual((self.root / ".env").read_bytes(), before)
        self.assertEqual(
            sorted(path.name for path in self.root.iterdir()), [".env", ".env.example"]
        )

    def test_a_private_storage_directory_outside_the_project_is_reported_not_created(self):
        (self.root / ".env").write_text(
            "MEDIA_ROOT_PRIVATE=/srv/elsewhere/private\n", encoding="utf-8"
        )
        code, output = run(self.root)
        self.assertEqual(code, 1)
        self.assertIn("does not exist, and /readyz needs it: create it yourself", output)
        self.assertFalse((self.root / "private-media").exists())

    def test_a_relative_private_storage_directory_is_taken_from_the_project_root(self):
        (self.root / ".env").write_text("MEDIA_ROOT_PRIVATE=var/mine\n", encoding="utf-8")
        code, output = run(self.root)
        self.assertEqual(code, 0, output)
        self.assertTrue((self.root / "var" / "mine").is_dir())


if __name__ == "__main__":
    unittest.main()
