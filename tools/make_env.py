"""Prepare local development: ``.env`` from ``.env.example`` with generated
secrets, and the private storage directory the application needs.

The file is never committed (``.gitignore``). An existing ``.env`` is left
alone; ``--force`` refreshes it from the example and keeps every value that is
not blank, including variables the example does not name. Nothing is printed
except which variables were generated.
"""

import argparse
import contextlib
import os
import secrets
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

# Variables that get a random value, and the generator for each.
GENERATED = {
    "DJANGO_SECRET_KEY": lambda: secrets.token_urlsafe(64),
    "POSTGRES_PASSWORD": lambda: secrets.token_urlsafe(32),
}
# The private storage of the settings when the environment names none (spec/06).
DEFAULT_PRIVATE_MEDIA = "private-media"


def _variable(line: str) -> tuple[str, str]:
    """``(name, value)`` of a line of an environment file; both empty for anything else."""
    name, _, value = line.partition("=")
    name = name.strip()
    if not name or name.startswith("#"):
        return "", ""
    return name, value


def render(example: str, existing: str | None = None) -> tuple[str, list[str]]:
    """Return the new content and the names of the variables that were generated.

    When ``existing`` is given, its non-blank values are kept, and so are its
    variables that the example does not name: they were added on purpose.
    """
    keep = {}
    for line in (existing or "").splitlines():
        name, value = _variable(line)
        if name and value.strip():
            keep[name] = value
    lines = []
    generated = []
    named = set()
    for line in example.splitlines():
        name, _value = _variable(line)
        if not name:
            lines.append(line)
            continue
        named.add(name)
        if name in keep:
            lines.append(f"{name}={keep[name]}")
        elif name in GENERATED:
            lines.append(f"{name}={GENERATED[name]()}")
            generated.append(name)
        else:
            lines.append(line)
    # A blank line kept from the example would separate what belongs together.
    while lines and not lines[-1]:
        lines.pop()
    lines.extend(f"{name}={value}" for name, value in keep.items() if name not in named)
    return "\n".join(lines) + "\n", generated


def write_private(path: Path, content: str) -> None:
    """Write the file in one step, readable by its owner only where the platform has file modes.

    The content is written next to the target and then moved into place: an
    interrupted write never leaves a half-written file behind. The temporary
    name ends in ``.tmp`` behind ``.env.`` and is covered by ``.gitignore``.
    """
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".env.", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


def private_media_directory(content: str, root: Path) -> Path:
    """Where the settings keep private files given this environment.

    A blank value means the default; a relative one is taken from the project
    root, exactly as the settings take it.
    """
    for line in content.splitlines():
        name, value = _variable(line)
        if name == "MEDIA_ROOT_PRIVATE":
            return root / value.strip() if value.strip() else root / DEFAULT_PRIVATE_MEDIA
    return root / DEFAULT_PRIVATE_MEDIA


def ensure_private_media(path: Path, root: Path) -> int:
    """Create the private storage directory when it is missing and lies inside the project.

    The readiness check needs it (``/readyz`` answers 503 without it). A
    directory outside the project is reported, not created. Returns an exit code.
    """
    if path.exists():
        return 0
    if not path.resolve().is_relative_to(root.resolve()):
        print(f"Private storage {path} does not exist, and /readyz needs it: create it yourself.")
        return 1
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        print(f"cannot create the private storage directory {path}: {error}", file=sys.stderr)
        return 1
    print(f"Private storage directory created: {path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--force", action="store_true", help="rewrite .env, keeping every value that is not blank"
    )
    args = parser.parse_args(argv)
    example_path = REPO / ".env.example"
    target = REPO / ".env"
    example = example_path.read_text(encoding="utf-8")
    if target.exists() and not args.force:
        print(".env already exists: left unchanged (use --force to refresh from the example)")
        content = target.read_text(encoding="utf-8")
    else:
        content, generated = render(
            example, target.read_text(encoding="utf-8") if target.exists() else None
        )
        write_private(target, content)
        print(f".env written; generated: {', '.join(generated) or 'nothing'}")
    return ensure_private_media(private_media_directory(content, REPO), REPO)


if __name__ == "__main__":
    sys.exit(main())
