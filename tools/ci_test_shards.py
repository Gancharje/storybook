"""The test files of CI in three shards of about the same weight.

CI runs the suite as three processes at once. Each process has a database of
its own (``travelbook_1`` … ``travelbook_3``: pytest-django makes the test
database of each), so no process sees the rows of another, and a file is whole
in one shard: the tests of a file keep their order and their neighbours.

The weight of a file is its size in bytes. That needs no run to collect and
no record to keep in step, and it is close enough: the heaviest file goes to
the lightest shard, in turn, so no shard is heavier than another by more than
the heaviest file. The shards depend on the files alone: the same tree gives
the same shards on every machine.

    python tools/ci_test_shards.py 2      the files of shard 2, one per line
    python tools/ci_test_shards.py --holds FILE ...
                                          exit status 0 when pytest collects
                                          no file outside FILE ...

The files are the ones pytest collects, read from its own configuration in
pyproject.toml (``testpaths`` and ``python_files``). That reading is checked
against pytest itself before the shards start: ``--holds`` asks pytest for
the files it collects, by a collection of the whole suite, and fails when one
of them is in no list — a file the configuration names and the tool does not,
or a list cut on its way to the shell. A shard that would be empty is refused
for the same reason: pytest given no file runs the whole suite.
"""

import argparse
import os
import subprocess
import sys
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SHARDS = 3
# Only what an interpreter needs to start: the collection is asked in the
# configuration of the repository, whatever the shell that asks was told.
_INHERITED = (
    "PATH",
    "SYSTEMROOT",
    "WINDIR",
    "TEMP",
    "TMP",
    "PATHEXT",
    "COMSPEC",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "HOME",
    "LANG",
    "LC_ALL",
    "TZ",
)


def pytest_collection(root: Path) -> tuple[list[str], list[str]]:
    """Where pytest collects and the names of the files it collects there."""
    with (root / "pyproject.toml").open("rb") as stream:
        options = tomllib.load(stream)["tool"]["pytest"]["ini_options"]
    directories = options.get("testpaths") or ["."]
    names = options.get("python_files") or ["test_*.py", "*_test.py"]
    return directories, names


def test_files(root: Path) -> list[Path]:
    """The files pytest collects in this repository, relative to ``root``."""
    directories, patterns = pytest_collection(root)
    files = {
        path.relative_to(root).as_posix()
        for directory in directories
        for pattern in patterns
        for path in (root / directory).rglob(pattern)
    }
    return [Path(name) for name in sorted(files)]


def collected(root: Path = REPO_ROOT) -> set[str]:
    """The files pytest collects in ``root``, asked of pytest itself."""
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q"],
        cwd=root,
        env={name: os.environ[name] for name in _INHERITED if name in os.environ}
        | {"PYTHONIOENCODING": "utf-8"},
        capture_output=True,
        encoding="utf-8",
        check=False,
    )
    if result.returncode != 0:
        sys.stdout.write(result.stdout)
        sys.stderr.write(result.stderr)
        print(
            "pytest does not collect the suite; the shards cannot be proven to hold it",
            file=sys.stderr,
        )
        raise SystemExit(2)
    return {line.split("::", 1)[0] for line in result.stdout.splitlines() if "::" in line}


def shards(root: Path = REPO_ROOT, count: int = SHARDS) -> list[list[Path]]:
    """The test files in ``count`` batches, each in the order pytest collects it.

    The heaviest file goes to the lightest shard, in turn; of two shards of the
    same weight, the one with the lower number.
    """
    batches: list[list[Path]] = [[] for _ in range(count)]
    weights = [0] * count
    weighed = sorted(
        (((root / path).stat().st_size, path) for path in test_files(root)),
        key=lambda item: (-item[0], item[1].as_posix()),
    )
    for weight, path in weighed:
        lightest = min(range(count), key=weights.__getitem__)
        batches[lightest].append(path)
        weights[lightest] += weight
    return [sorted(batch, key=lambda path: path.as_posix()) for batch in batches]


def holds(names: list[str], root: Path = REPO_ROOT) -> int:
    """Exit status of ``--holds``: 0 when pytest collects no file outside ``names``."""
    files = collected(root)
    outside = sorted(files - {Path(name).as_posix() for name in names})
    if outside:
        print("pytest collects files that are in no shard:", *outside, sep="\n", file=sys.stderr)
        return 1
    print(f"pytest collects {len(files)} files; each is in a shard")
    return 0


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if arguments[:1] == ["--holds"]:
        return holds(arguments[1:])
    parser = argparse.ArgumentParser(
        prog="ci_test_shards.py",
        description="The test files of CI in shards of about the same weight.",
    )
    parser.add_argument("shard", type=int, help="the shard to print, from 1 to the count")
    parser.add_argument("--count", type=int, default=SHARDS, help="the shards (default: 3)")
    parser.add_argument(
        "--root", type=Path, default=REPO_ROOT, help="repository root (default: this repository)"
    )
    options = parser.parse_args(arguments)
    if options.count < 1:
        parser.error("the count of shards is at least 1")
    if not 1 <= options.shard <= options.count:
        parser.error(f"the shard is from 1 to {options.count}")
    files = shards(options.root, options.count)[options.shard - 1]
    if not files:
        print(
            f"ci_test_shards.py: shard {options.shard} has no file; "
            "pytest would run the whole suite",
            file=sys.stderr,
        )
        return 2
    print("\n".join(path.as_posix() for path in files))
    return 0


if __name__ == "__main__":
    sys.exit(main())
