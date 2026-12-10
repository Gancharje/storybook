"""Tests of ``tools/ci_test_shards.py``: what pytest collects is in one shard
alone, the shards are balanced by the tests pytest collects, and ``--all``
counts what it printed."""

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
ONE = "def test_one():\n    pass\n"
TWO = "import pytest\n\n\n@pytest.mark.parametrize('n', [1, 2])\ndef test_one(n):\n    pass\n"
# Files that are no test module whatever they hold: fixtures, helpers, and a
# test of the tools outside ``tests``.
NOT_COLLECTED = (
    "tests/conftest.py",
    "tests/l1.py",
    "tests/tools/make_photos.py",
    "tools/test_a.py",
)


def repository(root: Path, tests: dict[str, str], patterns: str = '"test_*.py"') -> None:
    """A repository whose test files hold the given source."""
    (root / "pyproject.toml").write_text(CONFIGURATION.format(patterns=patterns), encoding="utf-8")
    for name, source in {**dict.fromkeys(NOT_COLLECTED, ONE), **tests}.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(source.encode("utf-8"))


class TheFiles(unittest.TestCase):
    def test_every_file_of_the_configuration_is_in_one_shard_alone(self):
        files = tool.test_files(REPO_ROOT)
        batches = tool.shards(REPO_ROOT)
        split = sorted((path for batch in batches for path in batch), key=str)
        self.assertEqual(split, files)
        self.assertEqual(len(files), len(set(files)))
        self.assertEqual(len(batches), tool.SHARDS)
        # The same tree gives the same shards.
        self.assertEqual(tool.shards(REPO_ROOT), batches)

    def test_the_files_are_the_ones_the_configuration_names(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository(
                root, {"tests/test_a.py": ONE, "tests/tools/check_b.py": ONE}, '"check_*.py"'
            )
            self.assertEqual(
                [path.as_posix() for path in tool.test_files(root)], ["tests/tools/check_b.py"]
            )

    def test_a_file_pytest_collects_and_the_configuration_does_not_name_is_in_a_shard(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository(root, {"tests/test_a.py": ONE})
            split = [
                path.as_posix()
                for batch in tool.shards(root, 2, {"tests/odd.py": 3})
                for path in batch
            ]
            self.assertEqual(sorted(split), ["tests/odd.py", "tests/test_a.py"])


class TheCollection(unittest.TestCase):
    def test_pytest_is_asked_what_it_collects_and_each_test_is_counted(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository(root, {"tests/test_a.py": TWO, "tests/test_b.py": ONE})
            self.assertEqual(tool.collected(root), {"tests/test_a.py": 2, "tests/test_b.py": 1})

    def test_a_suite_pytest_does_not_collect_stops_before_the_shards_start(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository(root, {"tests/test_a.py": ONE})
            (root / "tests" / "test_b.py").write_bytes(b"import no_such_module\n")
            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as stopped,
            ):
                tool.collected(root)
            self.assertEqual(stopped.exception.code, 2)


class TheShards(unittest.TestCase):
    def test_the_heaviest_file_goes_to_the_lightest_shard_in_turn(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            names = [
                "tests/test_a.py",
                "tests/test_b.py",
                "tests/tools/test_c.py",
                "tests/test_d.py",
                "tests/test_e.py",
            ]
            repository(root, dict.fromkeys(names, ONE))
            weights = {
                "tests/test_a.py": 5,
                "tests/test_b.py": 4,
                "tests/tools/test_c.py": 3,
                "tests/test_d.py": 2,
                "tests/test_e.py": 1,
            }
            self.assertEqual(
                [[path.as_posix() for path in batch] for batch in tool.shards(root, 3, weights)],
                [
                    ["tests/test_a.py"],
                    ["tests/test_b.py", "tests/test_e.py"],
                    ["tests/test_d.py", "tests/tools/test_c.py"],
                ],
            )

    def test_the_tests_pytest_collects_are_the_weight(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository(
                root,
                {
                    "tests/test_a.py": TWO,
                    "tests/test_b.py": ONE,
                    "tests/test_c.py": ONE,
                    "tests/test_d.py": ONE,
                    "tests/test_e.py": ONE,
                },
            )
            self.assertEqual(
                [
                    [path.as_posix() for path in batch]
                    for batch in tool.shards(root, 3, tool.collected(root))
                ],
                [
                    ["tests/test_a.py"],
                    ["tests/test_b.py", "tests/test_d.py"],
                    ["tests/test_c.py", "tests/test_e.py"],
                ],
            )

    def test_no_shard_outweighs_another_by_more_than_the_heaviest_file(self):
        weights = tool.collected()
        batches = tool.shards(REPO_ROOT, tool.SHARDS, weights)
        tests = [[weights.get(path.as_posix(), 0) for path in batch] for batch in batches]
        totals = [sum(tests_of_shard) for tests_of_shard in tests]
        self.assertLessEqual(
            max(totals) - min(totals), max(max(tests_of_shard) for tests_of_shard in tests)
        )
        # And every file pytest collects is in a shard.
        split = {path.as_posix() for batch in batches for path in batch}
        self.assertTrue(set(weights) <= split, sorted(set(weights) - split))


class TheCommandLine(unittest.TestCase):
    def test_all_prints_each_file_with_its_shard_and_the_count(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository(
                root, {"tests/test_a.py": TWO, "tests/test_b.py": ONE, "tests/test_c.py": ONE}
            )
            printed = io.StringIO()
            with contextlib.redirect_stdout(printed):
                code = tool.main(["--all", "--root", str(root)])
            self.assertEqual(code, 0)
            self.assertEqual(
                printed.getvalue().splitlines(),
                ["1\ttests/test_a.py", "2\ttests/test_b.py", "3\ttests/test_c.py", "files\t3"],
            )

    def test_it_prints_the_files_of_the_shard_one_per_line(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository(
                root, {"tests/test_a.py": TWO, "tests/test_b.py": ONE, "tests/test_c.py": ONE}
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
            repository(root, {"tests/test_a.py": ONE})
            printed, errors = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(errors):
                code = tool.main(["2", "--count", "2", "--root", str(root)])
                whole = tool.main(["--all", "--count", "2", "--root", str(root)])
            self.assertEqual((code, whole), (2, 2))
            self.assertEqual(printed.getvalue(), "")

    def test_no_shard_at_all_is_refused(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stopped:
            tool.main(["1", "--count", "0", "--root", str(REPO_ROOT)])
        self.assertEqual(stopped.exception.code, 2)

    def test_a_shard_and_all_together_are_refused_and_so_is_neither(self):
        for arguments in (["--all", "1"], []):
            with (
                self.subTest(arguments=arguments),
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as stopped,
            ):
                tool.main([*arguments, "--root", str(REPO_ROOT)])
            self.assertEqual(stopped.exception.code, 2)

    def test_the_command_of_ci_names_files_that_exist_and_counts_them(self):
        result = subprocess.run(
            [sys.executable, str(REPO_ROOT / "tools" / "ci_test_shards.py"), "--all"],
            cwd=REPO_ROOT,
            capture_output=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        *lines, counted = result.stdout.splitlines()
        self.assertEqual(counted, f"files\t{len(lines)}")
        self.assertEqual(len({line.split("\t", 1)[0] for line in lines}), tool.SHARDS)
        for line in lines:
            self.assertTrue((REPO_ROOT / line.split("\t", 1)[1]).is_file(), line)
