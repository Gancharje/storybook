"""Tests of ``tools/ci_test_shards.py``: what pytest collects is in one shard
alone, the shards are of about the same weight, the same tree always gives
the same shards, and ``--holds`` is proven by pytest itself."""

import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
from tools import ci_test_shards as tool  # noqa: E402

CONFIGURATION = '[tool.pytest.ini_options]\ntestpaths = ["tests"]\npython_files = [{patterns}]\n'
# A test, as a real file holds one; the rest of a file is a comment.
TEST = "def test_one():\n    pass\n"
# Files that are no test module whatever they hold: fixtures, helpers, and a
# test of the tools outside ``tests``.
NOT_COLLECTED = (
    "tests/conftest.py",
    "tests/l1.py",
    "tests/tools/make_photos.py",
    "tools/test_a.py",
)


def repository(root: Path, sizes: dict[str, int], patterns: str = '"test_*.py"') -> None:
    """A repository whose test files have the given sizes in bytes."""
    (root / "pyproject.toml").write_text(CONFIGURATION.format(patterns=patterns), encoding="utf-8")
    for name, size in {**dict.fromkeys(NOT_COLLECTED, 50), **sizes}.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((TEST + "#" * (size - len(TEST))).encode("utf-8"))


class TheFiles(unittest.TestCase):
    def test_every_file_of_the_configuration_is_in_one_shard_alone(self):
        files = tool.test_files(REPO_ROOT)
        batches = tool.shards(REPO_ROOT)
        split = sorted((path for batch in batches for path in batch), key=str)
        self.assertEqual(split, files)
        self.assertEqual(len(files), len(set(files)))
        self.assertEqual(len(batches), tool.SHARDS)
        # An empty shard would run the whole suite in its process.
        self.assertTrue(all(batches), batches)
        # The same tree gives the same shards.
        self.assertEqual(tool.shards(REPO_ROOT), batches)

    def test_the_files_are_the_ones_the_configuration_names(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository(root, {"tests/test_a.py": 90, "tests/tools/check_b.py": 80}, '"check_*.py"')
            self.assertEqual(
                [path.as_posix() for path in tool.test_files(root)], ["tests/tools/check_b.py"]
            )


class TheShards(unittest.TestCase):
    def test_the_heaviest_file_goes_to_the_lightest_shard_in_turn(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository(
                root,
                {
                    "tests/test_a.py": 90,
                    "tests/test_b.py": 80,
                    "tests/tools/test_c.py": 70,
                    "tests/test_d.py": 60,
                    "tests/test_e.py": 50,
                },
            )
            self.assertEqual(
                [[path.as_posix() for path in batch] for batch in tool.shards(root)],
                [
                    ["tests/test_a.py"],
                    ["tests/test_b.py", "tests/test_e.py"],
                    ["tests/test_d.py", "tests/tools/test_c.py"],
                ],
            )

    def test_no_shard_outweighs_another_by_more_than_the_heaviest_file(self):
        batches = tool.shards(REPO_ROOT)
        sizes = [[(REPO_ROOT / path).stat().st_size for path in batch] for batch in batches]
        totals = [sum(sizes_of_shard) for sizes_of_shard in sizes]
        heaviest = max(size for sizes_of_shard in sizes for size in sizes_of_shard)
        self.assertLessEqual(max(totals) - min(totals), heaviest)


class TheProof(unittest.TestCase):
    """``--holds``: pytest itself says what it collects, and every file it
    names is in a list — or the step stops before a shard starts."""

    def test_pytest_collects_no_file_outside_the_shards_of_the_repository(self):
        names = [path.as_posix() for batch in tool.shards(REPO_ROOT) for path in batch]
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            code = tool.main(["--holds", *names])
        self.assertEqual(code, 0)
        # A file that holds no test is in a shard and in no collection: what
        # is proven is the other way round, every collected file in a list.
        self.assertRegex(
            printed.getvalue(), r"^pytest collects [1-9]\d* files; each is in a shard\n$"
        )

    def test_pytest_is_asked_what_it_collects_not_the_configuration_alone(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository(root, {"tests/test_a.py": 90, "tests/test_b.py": 80})
            self.assertEqual(tool.collected(root), {"tests/test_a.py", "tests/test_b.py"})

    def test_a_file_pytest_collects_that_is_in_no_list_fails_the_proof(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository(root, {"tests/test_a.py": 90, "tests/test_b.py": 80})
            printed, errors = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(errors):
                code = tool.holds(["tests/test_a.py", "tests/test_a.py"], root)
            self.assertEqual(code, 1)
            self.assertEqual(printed.getvalue(), "")
            self.assertIn("tests/test_b.py", errors.getvalue())

    def test_the_whole_suite_in_the_lists_passes_the_proof(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository(root, {"tests/test_a.py": 90, "tests/test_b.py": 80})
            printed = io.StringIO()
            with contextlib.redirect_stdout(printed):
                code = tool.holds(["tests/test_b.py", "tests/test_a.py"], root)
            self.assertEqual(code, 0)
            self.assertEqual(printed.getvalue(), "pytest collects 2 files; each is in a shard\n")

    def test_a_file_in_no_list_is_named(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository(root, {"tests/test_a.py": 90, "tests/test_b.py": 80})
            errors = io.StringIO()
            with contextlib.redirect_stderr(errors):
                tool.holds(["tests/test_a.py"], root)
            self.assertEqual(
                errors.getvalue().splitlines(),
                ["pytest collects files that are in no shard:", "tests/test_b.py"],
            )

    def test_a_suite_pytest_does_not_collect_stops_before_the_shards_start(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository(root, {"tests/test_a.py": 90})
            (root / "tests" / "test_b.py").write_bytes(b"import no_such_module\n")
            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as stopped,
            ):
                tool.collected(root)
            self.assertEqual(stopped.exception.code, 2)


class TheCommandLine(unittest.TestCase):
    def test_it_prints_the_files_of_the_shard_one_per_line(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository(
                root, {"tests/test_a.py": 90, "tests/test_b.py": 80, "tests/tools/test_c.py": 70}
            )
            printed = io.StringIO()
            with contextlib.redirect_stdout(printed):
                code = tool.main(["2", "--root", str(root)])
            self.assertEqual(code, 0)
            self.assertEqual(printed.getvalue().splitlines(), ["tests/test_b.py"])

    def test_a_shard_out_of_range_is_refused(self):
        for shard in ("0", "4", "x"):
            printed, errors = io.StringIO(), io.StringIO()
            with (
                self.subTest(shard=shard),
                contextlib.redirect_stdout(printed),
                contextlib.redirect_stderr(errors),
                self.assertRaises(SystemExit) as stopped,
            ):
                tool.main([shard, "--root", str(REPO_ROOT)])
            self.assertEqual(stopped.exception.code, 2)
            self.assertEqual(printed.getvalue(), "")

    def test_a_shard_without_a_file_is_refused_and_prints_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository(root, {"tests/test_a.py": 90})
            printed, errors = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(errors):
                code = tool.main(["2", "--count", "2", "--root", str(root)])
            self.assertEqual(code, 2)
            self.assertEqual(printed.getvalue(), "")

    def test_no_shard_at_all_is_refused(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stopped:
            tool.main(["1", "--count", "0", "--root", str(REPO_ROOT)])
        self.assertEqual(stopped.exception.code, 2)

    def test_the_command_of_ci_names_files_that_exist(self):
        for shard in ("1", "2", "3"):
            result = subprocess.run(
                [sys.executable, str(REPO_ROOT / "tools" / "ci_test_shards.py"), shard],
                cwd=REPO_ROOT,
                capture_output=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(result.stdout.splitlines())
            for name in result.stdout.splitlines():
                self.assertTrue((REPO_ROOT / name).is_file(), name)
