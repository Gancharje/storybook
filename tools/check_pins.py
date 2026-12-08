"""Record and verify the external pins of the build and of the workflow.

Why a record
------------
Base images, the PostgreSQL and Redis images and the GitHub Actions of this
repository are pinned to a digest or a commit. A pin that is edited by hand, an
image or an action that is added without a pin, would not be noticed by any
other check. ``docs/image-pins.json`` holds the verified value of every pin, and
the offline check compares the files against it.

Usage
-----
``python tools/check_pins.py --update``  (maintainer, network) reads every
digest and commit from the registries, writes the record and then checks it.

``python tools/check_pins.py``          (offline, CI job ``security``) reads
every image reference (``FROM``, ``COPY --from``, ``RUN --mount=from=`` and
``image:``) and every ``uses:`` line in ``Dockerfile``, ``compose.yaml``,
``compose.production.yaml`` and ``.github/workflows/``. It fails when one of
them is not exactly the recorded pin, names an image or an action that is not
in the record, or is built from a variable; when a recorded pin is no longer
used; and when the uv version of the image and of ``pyproject.toml`` disagree.

What it cannot see: a pin changed consistently in the file and in the record.
A change of ``docs/image-pins.json`` is reviewed like code and comes from
``--update``.

Standard library only.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
import urllib.parse
import urllib.request
from collections.abc import Mapping
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
RECORD_PATH = Path("docs") / "image-pins.json"
IMAGE_FILES = ("Dockerfile", "compose.yaml", "compose.production.yaml")
WORKFLOW_DIR = Path(".github/workflows")
TIMEOUT = 30
USER_AGENT = "travelbook-check-pins/1.0 (public registry metadata only)"
MAX_BODY = 4 * 1024 * 1024

# image name -> (registry, repository, tag)
IMAGES = {
    "python": ("dockerhub", "library/python", "3.12-slim-bookworm"),
    "postgres": ("dockerhub", "library/postgres", "17-bookworm"),
    "redis": ("dockerhub", "library/redis", "8-bookworm"),
    "caddy": ("dockerhub", "library/caddy", "2.11.9"),
    "uv": ("ghcr", "astral-sh/uv", "0.13.8"),
}
# repository -> tag
ACTIONS = {
    "actions/checkout": "v7.0.1",
    "actions/setup-python": "v7.1.0",
    "astral-sh/setup-uv": "v10.4.2",
    "gitleaks/gitleaks-action": "v3.0.0",
}
UV_REQUIRED = "0.13.8"  # must equal [tool.uv] required-version in pyproject.toml

# The one image without a digest: the application image, built here from the
# repository. compose.yaml defaults it to its local name (``:-``);
# compose.production.yaml requires it of the operator (``:?``) and carries a
# message instead of a name: only TRAVELBOOK_IMAGE is accepted in that form,
# any other required variable is reported as unchecked.
LOCAL_IMAGE = re.compile(
    r"\$\{(?:[A-Z][A-Z0-9_]*:-travelbook(?::[A-Za-z0-9._-]+)?|TRAVELBOOK_IMAGE:\?[^}]*)\}"
)
_FLAGS = re.IGNORECASE | re.MULTILINE
_FROM = re.compile(r"^\s*FROM\s+(?:--\S+\s+)*(?P<image>\S+)(?:\s+AS\s+(?P<stage>\S+))?", _FLAGS)
_COPY = re.compile(r"^\s*COPY\s+.*?(?P<source>--from=\S+)", _FLAGS)
_MOUNT = re.compile(r"^\s*RUN\s+.*?(?P<mount>--mount=\S+)", _FLAGS)
_IMAGE = re.compile(r'^\s*-?\s*image:\s*(?P<image>"?\$\{[^}]*\}"?|\S+)', _FLAGS)
_USE = re.compile(r"""^\s*-?\s*["']?uses["']?\s*:\s*(?P<action>\S+)""", _FLAGS)
PINNED_ACTION = re.compile(r"^([\w.-]+/[\w.-]+)@([0-9a-f]{40})$")


class PinError(Exception):
    """A pin is missing, wrong or cannot be verified; the message says which."""


def image_reference(name: str) -> str:
    """The reference as it is written in the files, without the digest."""
    registry, repository, tag = IMAGES[name]
    prefix = "" if registry == "dockerhub" else "ghcr.io/"
    return f"{prefix}{repository.removeprefix('library/')}:{tag}"


def collect() -> dict:
    """Read every digest and commit from the registries."""
    record = {"schema": 1, "images": {}, "actions": {}}
    for name, (registry, repository, tag) in IMAGES.items():
        digest = (
            dockerhub_digest(repository, tag)
            if registry == "dockerhub"
            else ghcr_digest(repository, tag)
        )
        record["images"][name] = {
            "repository": repository,
            "tag": tag,
            "digest": digest,
            "reference": f"{image_reference(name)}@{digest}",
        }
        print(f"{name:9} {record['images'][name]['reference']}")
    for repository, tag in ACTIONS.items():
        sha = action_commit(repository, tag)
        record["actions"][repository] = {"tag": tag, "sha": sha}
        print(f"{repository} {tag} {sha}")
    return record


class _HttpsOnlyRedirect(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only to another HTTPS address; never a downgrade."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl).scheme != "https":
            raise PinError(f"refusing a redirect that is not HTTPS: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_HttpsOnlyRedirect)


def _open(url: str, headers: Mapping[str, str] | None = None, method: str = "GET"):
    """``(headers, body)`` of one registry request; the body is bounded."""
    if not url.startswith("https://"):
        raise PinError(f"refusing a registry URL that is not HTTPS: {url}")
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, **(headers or {})}, method=method
    )
    with _OPENER.open(request, timeout=TIMEOUT) as response:
        return response.headers, response.read(MAX_BODY)


def _json(url: str) -> dict:
    return json.loads(_open(url)[1])


def dockerhub_digest(repository: str, tag: str) -> str:
    """The manifest-list digest of a tag on Docker Hub."""
    data = _json(
        f"https://hub.docker.com/v2/repositories/{repository}/tags/{urllib.parse.quote(tag)}"
    )
    digest = data.get("digest")
    if not digest or not digest.startswith("sha256:"):
        raise PinError(f"Docker Hub has no digest for {repository}:{tag}")
    return digest


def ghcr_digest(repository: str, tag: str) -> str:
    """The manifest-list digest of a tag on GitHub Container Registry."""
    token = _json(f"https://ghcr.io/token?scope=repository:{repository}:pull")["token"]
    accept = ", ".join(
        (
            "application/vnd.oci.image.index.v1+json",
            "application/vnd.docker.distribution.manifest.list.v2+json",
            "application/vnd.docker.distribution.manifest.v2+json",
            "application/vnd.oci.image.manifest.v1+json",
        )
    )
    response_headers, _body = _open(
        f"https://ghcr.io/v2/{repository}/manifests/{urllib.parse.quote(tag)}",
        {"Authorization": f"Bearer {token}", "Accept": accept},
        method="HEAD",
    )
    digest = response_headers.get("docker-content-digest")
    if not digest or not digest.startswith("sha256:"):
        raise PinError(f"GitHub Container Registry has no digest for {repository}:{tag}")
    return digest


def action_commit(repository: str, tag: str) -> str:
    """The commit a tag of a GitHub repository points at (annotated tags are peeled)."""
    reference = _json(
        f"https://api.github.com/repos/{repository}/git/ref/tags/{urllib.parse.quote(tag)}"
    )
    target = reference.get("object") or {}
    if target.get("type") == "tag":
        target = _json(target["url"]).get("object") or {}
    sha = target.get("sha", "")
    if target.get("type") != "commit" or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise PinError(f"GitHub has no commit for {repository} {tag}")
    return sha


def uv_version_of_project(root: Path) -> str:
    pyproject = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    return str(pyproject.get("tool", {}).get("uv", {}).get("required-version", ""))


def _unquote(token: str) -> str:
    token = token.rstrip(",;")
    if len(token) >= 2 and token[0] == token[-1] and token[0] in "\"'":
        return token[1:-1]
    return token


def image_problems(name: str, text: str, pinned: dict[str, str], seen: set[str]) -> list[str]:
    """Check every image reference of one file.

    ``pinned`` maps the exact pinned token of each recorded image to its name;
    names found in the file, pinned or not, are added to ``seen``.
    """
    by_reference = {token.partition("@")[0]: token for token in pinned}
    stages = {
        match.group("stage").lower() for match in _FROM.finditer(text) if match.group("stage")
    }
    problems: list[str] = []

    def examine(token: str, position: int) -> None:
        token = _unquote(token)
        if LOCAL_IMAGE.fullmatch(token):
            return
        if token in pinned:
            seen.add(pinned[token])
            return
        line = text.count("\n", 0, position) + 1
        reference = token.partition("@")[0]
        if reference in by_reference:
            image = pinned[by_reference[reference]]
            seen.add(image)
            problems.append(
                f"{name}:{line}: image {image} is not pinned as {by_reference[reference]}"
            )
        elif "$" in token:
            problems.append(
                f"{name}:{line}: an image reference built from a variable is not checked "
                f"({token}); write the reference with its digest"
            )
        else:
            problems.append(f"{name}:{line}: image {token} is not in the record")

    for match in _FROM.finditer(text):
        examine(match.group("image"), match.start("image"))
    for match in _COPY.finditer(text):
        source = match.group("source").removeprefix("--from=")
        if source.lower() not in stages and not source.isdigit():
            examine(source, match.start("source"))
    for match in _MOUNT.finditer(text):
        for part in match.group("mount").removeprefix("--mount=").split(","):
            if not part.startswith("from="):
                continue
            source = part[5:]
            if source.lower() not in stages and not source.isdigit():
                examine(source, match.start("mount"))
    for match in _IMAGE.finditer(text):
        examine(match.group("image"), match.start("image"))
    return problems


def action_problems(name: str, text: str, used: dict[str, set[str]]) -> list[str]:
    """Collect the action pins of one workflow file into ``used``."""
    problems: list[str] = []
    for match in _USE.finditer(text):
        token = _unquote(match.group("action"))
        line = text.count("\n", 0, match.start()) + 1
        pinned = PINNED_ACTION.fullmatch(token)
        if not pinned:
            problems.append(
                f"{name}:{line}: an action must be a repository action pinned to a "
                f"full commit SHA (found {token})"
            )
            continue
        repository, sha = pinned.groups()
        used.setdefault(repository, set()).add(sha)
    return problems


def workflow_files(root: Path) -> dict[str, str]:
    """Text of every workflow file under ``.github/workflows``, by relative path."""
    directory = root / WORKFLOW_DIR
    texts = {}
    for pattern in ("*.yml", "*.yaml"):
        for path in sorted(directory.glob(pattern)):
            texts[path.relative_to(root).as_posix()] = path.read_text(encoding="utf-8")
    return texts


def check(root: Path, record: dict | None = None) -> list[str]:
    """Compare the files under ``root`` with the record; return the problems."""
    if record is None:
        path = root / RECORD_PATH
        if not path.is_file():
            return [f"{RECORD_PATH.as_posix()} is missing; run tools/check_pins.py --update"]
        record = json.loads(path.read_text(encoding="utf-8"))
    problems: list[str] = []
    texts: dict[str, str] = {}
    for name in IMAGE_FILES:
        path = root / name
        if not path.is_file():
            problems.append(f"{name} is missing")
        else:
            texts[name] = path.read_text(encoding="utf-8")
    unreadable = False
    try:
        workflows = workflow_files(root)
    except OSError as error:
        workflows = {}
        unreadable = True
        problems.append(f"{WORKFLOW_DIR.as_posix()} cannot be read ({error.strerror})")
    if not workflows and not unreadable:
        problems.append(f"{WORKFLOW_DIR.as_posix()} has no workflow file")

    recorded_images = record.get("images", {})
    pinned: dict[str, str] = {}  # exact pinned token -> image name
    for name in sorted(IMAGES):
        entry = recorded_images.get(name)
        if not entry:
            problems.append(f"image {name} is not in the record")
            continue
        current = IMAGES[name]
        if (entry.get("repository"), entry.get("tag")) != current[1:]:
            recorded = f"{entry.get('repository')}:{entry.get('tag')}"
            problems.append(
                f"image {name}: the tool names {current[1]} {current[2]}, the record {recorded}"
            )
            continue
        pinned[f"{image_reference(name)}@{entry['digest']}"] = name
    seen: set[str] = set()
    scanned = {**texts, **workflows}
    for name, text in scanned.items():
        problems.extend(image_problems(name, text, pinned, seen))
    for name in sorted(set(pinned.values()) - seen):
        problems.append(
            f"image {name} is not used with its pin in any scanned file, "
            "but the tool and the record name it"
        )

    recorded_actions = record.get("actions", {})
    used: dict[str, set[str]] = {}
    for name, text in workflows.items():
        problems.extend(action_problems(name, text, used))
    for repository, shas in sorted(used.items()):
        entry = recorded_actions.get(repository)
        if entry is None:
            problems.append(f"action {repository} is not in the record")
        elif shas != {entry.get("sha")} or entry.get("tag") != ACTIONS.get(repository):
            problems.append(
                f"action {repository}: the files pin {', '.join(sorted(shas))}, "
                f"the record {entry.get('sha')} for {entry.get('tag')}"
            )
    for repository in sorted(ACTIONS):
        if repository not in used:
            problems.append(
                f"action {repository} is not used in any workflow, "
                "but the tool and the record name it"
            )
    uv_tag = recorded_images.get("uv", {}).get("tag", "")
    project_version = uv_version_of_project(root)
    if not (uv_tag == UV_REQUIRED == project_version):
        problems.append(
            f"uv: the image tag is {uv_tag!r}, pyproject.toml requires "
            f"{project_version!r}, the tool names {UV_REQUIRED!r}"
        )
    return problems


def write_record(root: Path, record: dict) -> None:
    path = root / RECORD_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="check_pins.py", description=__doc__.splitlines()[0])
    parser.add_argument(
        "--update", action="store_true", help="read the registries and rewrite the record"
    )
    parser.add_argument(
        "--root", type=Path, default=REPO_ROOT, help="repository root (default: this repository)"
    )
    arguments = parser.parse_args(argv)
    root = arguments.root.resolve()
    try:
        if arguments.update:
            write_record(root, collect())
        problems = check(root)
    except (PinError, OSError, ValueError, KeyError) as error:
        print(f"check_pins: {error}", file=sys.stderr)
        return 1
    if problems:
        for problem in problems:
            print(f"FAIL: {problem}")
        return 1
    print(
        f"pins: OK ({len(IMAGES)} images, {len(ACTIONS)} actions, "
        f"all as recorded in {RECORD_PATH.as_posix()})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
