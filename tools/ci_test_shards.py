"""The test files of CI in three shards of about the same weight.

CI runs the suite as three processes at once. Each process has a database of
its own (``travelbook_1`` … ``travelbook_3``: pytest-django makes the test
database of each), so no process sees the rows of another, and a file is whole
in one shard: the tests of a file keep their order and their neighbours.

The weight of a file is the number of tests pytest collects in it, asked of
pytest itself by one collection of the whole suite: the time of a shard
follows its tests, not the bytes of its files. The heaviest file goes to the
lightest shard, in turn, so no shard outweighs another by more than the
heaviest file.

    python tools/ci_test_shards.py --all    one line per file, ``<shard><TAB><file>``,
                                            then ``files<TAB><the count of files>``

The last line is what the step of CI reads its lists against: a list cut on
its way to the shell would run less than the suite and stay green. The files
are the ones pytest collects and the ones its configuration in pyproject.toml
names (``testpaths``, ``python_files``): a file that holds no test is in a
shard and in no collection.

A shard that would be empty is refused, not printed: pytest given no file
runs the whole suite, in every process.
"""

import argparse
import os
import subprocess
import sys
import tomllib
from collections import Counter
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


def collected(root: Path = REPO_ROOT) -> dict[str, int]:
    """The tests pytest collects in ``root``, counted by file, asked of pytest."""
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
            "pytest does not collect the suite; the shards cannot be split",
            file=sys.stderr,
        )
        raise SystemExit(2)
    counted = Counter(line.split("::", 1)[0] for line in result.stdout.splitlines() if "::" in line)
    return dict(counted)


def shards(
    root: Path = REPO_ROOT, count: int = SHARDS, weights: dict[str, int] | None = None
) -> list[list[Path]]:
    """The test files in ``count`` batches, each in the order pytest collects it.

    A file weighs what ``weights`` says — the tests pytest collects in it —
    or, without a dictionary, its size in bytes. The heaviest file goes to the
    lightest shard, in turn; of two shards of the same weight, the one with the
    lower number.
    """
    names = {path.as_posix() for path in test_files(root)} | set(weights or {})
    if weights is None:
        weighed = [((root / name).stat().st_size, name) for name in names]
    else:
        weighed = [(weights.get(name, 0), name) for name in names]
    batches: list[list[Path]] = [[] for _ in range(count)]
    loads = [0] * count
    for weight, name in sorted(weighed, key=lambda item: (-item[0], item[1])):
        lightest = min(range(count), key=loads.__getitem__)
        batches[lightest].append(Path(name))
        loads[lightest] += weight
    return [sorted(batch, key=lambda path: path.as_posix()) for batch in batches]


def refuse_empty(batches: list[list[Path]]) -> int:
    """Exit status 0 when every shard holds a file; a message and 2 otherwise."""
    for number, batch in enumerate(batches, start=1):
        if not batch:
            print(
                f"ci_test_shards.py: shard {number} has no file; pytest would run the whole suite",
                file=sys.stderr,
            )
            return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ci_test_shards.py",
        description="The test files of CI in shards of about the same weight.",
    )
    parser.add_argument(
        "shard", type=int, nargs="?", help="the shard to print, from 1 to the count"
    )
    parser.add_argument(
        "--all", action="store_true", help="every file with its shard, then the count of files"
    )
    parser.add_argument("--count", type=int, default=SHARDS, help="the shards (default: 3)")
    parser.add_argument(
        "--root", type=Path, default=REPO_ROOT, help="repository root (default: this repository)"
    )
    options = parser.parse_args(argv)
    if options.all == (options.shard is not None):
        parser.error("a shard, or --all")
    if options.count < 1:
        parser.error("the count of shards is at least 1")
    if options.shard is not None and not 1 <= options.shard <= options.count:
        parser.error(f"the shard is from 1 to {options.count}")
    batches = shards(options.root, options.count, collected(options.root))
    if not options.all:
        chosen = [batches[options.shard - 1]]
        if refuse_empty(chosen):
            return 2
        print("\n".join(path.as_posix() for path in chosen[0]))
        return 0
    if refuse_empty(batches):
        return 2
    lines = [
        f"{number}\t{path.as_posix()}"
        for number, batch in enumerate(batches, start=1)
        for path in batch
    ]
    print("\n".join([*lines, f"files\t{len(lines)}"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
