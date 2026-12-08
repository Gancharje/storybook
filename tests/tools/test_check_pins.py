"""Tests of ``tools/check_pins.py``: the offline check, on temporary files."""

import io
import json
import subprocess
import sys
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from unittest import mock
from urllib.request import AbstractHTTPHandler

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
from tools import check_pins as tool  # noqa: E402

SHA = {"a": "a" * 40, "b": "b" * 40, "c": "c" * 40, "d": "d" * 40, "e": "e" * 40}
DIGEST = {name: "sha256:" + str(index) * 64 for index, name in enumerate(tool.IMAGES, start=1)}
WORKFLOW = ".github/workflows/ci.yml"
UNPINNED_ACTION = "an action must be a repository action pinned to a full commit SHA"


def reference(name: str) -> str:
    registry, _repository, tag = tool.IMAGES[name]
    prefix = "" if registry == "dockerhub" else "ghcr.io/"
    return f"{prefix}{tool.IMAGES[name][1].removeprefix('library/')}:{tag}"


def pin(name: str) -> str:
    return f"{reference(name)}@{DIGEST[name]}"


def record() -> dict:
    return {
        "schema": 1,
        "images": {
            name: {
                "repository": tool.IMAGES[name][1],
                "tag": tool.IMAGES[name][2],
                "digest": DIGEST[name],
                "reference": pin(name),
            }
            for name in tool.IMAGES
        },
        "actions": {
            repository: {"tag": tag, "sha": SHA["abcde"[index]]}
            for index, (repository, tag) in enumerate(tool.ACTIONS.items())
        },
    }


# The application image, built here; python twice, as in the real Dockerfile.
DOCKERFILE = (
    f"FROM {pin('uv')} AS uv\n"
    f"FROM {pin('python')} AS builder\n"
    "COPY --from=uv /uv /uvx /bin/\n"
    "RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked\n"
    f"FROM {pin('python')} AS runtime\n"
    "COPY --from=builder /app /app\n"
)
COMPOSE = (
    "services:\n"
    "  web:\n"
    f"    image: ${{TRAVELBOOK_IMAGE:-travelbook:local}}\n"
    "  postgres:\n"
    f"    image: {pin('postgres')}\n"
    "  redis:\n"
    f"    image: {pin('redis')}\n"
)
# The stack of the server is scanned as well, and carries the proxy image.
PRODUCTION_COMPOSE = (
    "services:\n"
    "  caddy:\n"
    f"    image: {pin('caddy')}\n"
    "  postgres:\n"
    f"    image: {pin('postgres')}\n"
    "  redis:\n"
    f"    image: {pin('redis')}\n"
)


def workflow() -> str:
    return "jobs:\n  a:\n    steps:\n" + "".join(
        f"      - uses: {repository}@{SHA['abcde'[index]]}  # {tag}\n"
        for index, (repository, tag) in enumerate(tool.ACTIONS.items())
    )


class FakeResponse(io.BytesIO):
    """What http.client returns, reduced to what urllib's handlers touch."""

    def __init__(self, body: bytes = b"", status: int = 200, location: str | None = None):
        super().__init__(body)
        self.status = self.code = status
        self.msg = "OK" if status == 200 else "Found" if location else "Error"
        self.headers = Message()
        if location is not None:
            self.headers["location"] = location

    def info(self) -> Message:
        return self.headers


def canned(*responses: object) -> mock.MagicMock:
    """Replace urllib's lowest seam so that each request gets the next response."""
    return mock.patch.object(AbstractHTTPHandler, "do_open", side_effect=list(responses))


class ToolTestCase(unittest.TestCase):
    """No test may reach a registry."""

    def setUp(self) -> None:
        # Every function that would open a connection refuses; a test that
        # examines the guard itself restores the real one for its duration.
        for name in ("dockerhub_digest", "ghcr_digest", "action_commit", "_json"):
            guard = mock.patch.object(tool, name, side_effect=AssertionError("no network in tests"))
            guard.start()
            self.addCleanup(guard.stop)
        self.real_open = tool._open
        self.addCleanup(setattr, tool, "_open", self.real_open)
        tool._open = mock.Mock(side_effect=AssertionError("no network in tests"))
        self._tmp = tempfile.TemporaryDirectory(prefix="travelbook-pins-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.write(tool.RECORD_PATH, json.dumps(record()))
        self.write("pyproject.toml", f'[tool.uv]\nrequired-version = "{tool.UV_REQUIRED}"\n')
        self.write("Dockerfile", DOCKERFILE)
        self.write("compose.yaml", COMPOSE)
        self.write("compose.production.yaml", PRODUCTION_COMPOSE)
        self.write(WORKFLOW, workflow())

    def write(self, relative: str, text: str) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")

    # ---- images: every occurrence must carry the recorded pin

    def test_everything_recorded_passes(self) -> None:
        self.assertEqual(tool.check(self.root), [])

    def test_a_changed_digest_in_the_record_fails_for_each_occurrence(self) -> None:
        entry = record()
        entry["images"]["python"]["digest"] = "sha256:" + "f" * 64
        self.write(tool.RECORD_PATH, json.dumps(entry))
        problems = tool.check(self.root)
        self.assertEqual(len(problems), 2, problems)
        recorded = f"{reference('python')}@sha256:" + "f" * 64
        self.assertEqual(problems[0], f"Dockerfile:2: image python is not pinned as {recorded}")
        self.assertEqual(problems[1], f"Dockerfile:5: image python is not pinned as {recorded}")

    def test_a_digest_dropped_from_the_second_of_two_occurrences_fails(self) -> None:
        # The first occurrence still carries the pin; that must not be enough.
        self.write(
            "Dockerfile",
            DOCKERFILE.replace(
                f"FROM {pin('python')} AS runtime", "FROM python:3.12-slim-bookworm AS runtime"
            ),
        )
        self.assertEqual(
            tool.check(self.root),
            [f"Dockerfile:5: image python is not pinned as {pin('python')}"],
        )

    def test_an_added_image_that_is_not_in_the_record_fails(self) -> None:
        self.write("Dockerfile", DOCKERFILE + "FROM node:22-bookworm-slim AS node\n")
        self.assertEqual(
            tool.check(self.root),
            ["Dockerfile:7: image node:22-bookworm-slim is not in the record"],
        )

    def test_an_image_used_as_a_copy_or_mount_source_is_checked(self) -> None:
        self.write(
            "Dockerfile",
            DOCKERFILE + "COPY --from=alpine:3.20 /a /b\n"
            "RUN --mount=type=bind,from=debian:12,source=/x /bin/true\n",
        )
        problems = tool.check(self.root)
        self.assertIn("Dockerfile:7: image alpine:3.20 is not in the record", problems)
        self.assertIn("Dockerfile:8: image debian:12 is not in the record", problems)
        self.assertEqual(len(problems), 2, problems)

    def test_a_build_stage_is_a_source_but_not_an_image(self) -> None:
        # ``--from=uv`` and ``--from=builder`` name stages of the Dockerfile.
        pinned = {pin("uv"): "uv", pin("python"): "python"}
        self.assertEqual(tool.image_problems("Dockerfile", DOCKERFILE, pinned, set()), [])

    def test_a_pin_that_only_stands_in_a_comment_does_not_count(self) -> None:
        self.write(
            "compose.yaml",
            COMPOSE.replace(f"image: {pin('redis')}", f"image: redis:8-bookworm  # {pin('redis')}"),
        )
        self.assertEqual(
            tool.check(self.root), [f"compose.yaml:7: image redis is not pinned as {pin('redis')}"]
        )

    def test_an_image_reference_built_from_a_variable_is_refused(self) -> None:
        self.write(
            "compose.yaml",
            COMPOSE.replace(
                "image: ${TRAVELBOOK_IMAGE:-travelbook:local}",
                "image: ${BASE_IMAGE:-python:3.12-slim-bookworm}",
            ),
        )
        problems = tool.check(self.root)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("compose.yaml:3: an image reference built from a variable", problems[0])

    def test_a_recorded_image_that_is_no_longer_used_fails(self) -> None:
        self.write(
            "compose.yaml", COMPOSE.replace("  redis:\n    image: " + pin("redis") + "\n", "")
        )
        self.write(
            "compose.production.yaml",
            PRODUCTION_COMPOSE.replace("  redis:\n    image: " + pin("redis") + "\n", ""),
        )
        self.assertEqual(
            tool.check(self.root),
            [
                "image redis is not used with its pin in any scanned file, "
                "but the tool and the record name it"
            ],
        )

    def test_a_forged_proxy_digest_in_the_production_compose_fails(self) -> None:
        """Found by the review: the file of the server and the image of its
        proxy were read by neither the checker nor the tests, and a forged
        caddy digest passed both (M4)."""
        self.write(
            "compose.production.yaml",
            PRODUCTION_COMPOSE.replace(
                pin("caddy"),
                f"caddy:2.11.9@sha256:{'9' * 64}",
            ),
        )
        self.assertEqual(
            tool.check(self.root),
            [
                f"compose.production.yaml:3: image caddy is not pinned as {pin('caddy')}"
            ],
        )

    def test_a_record_that_names_another_repository_or_tag_fails(self) -> None:
        entry = record()
        entry["images"]["postgres"]["tag"] = "16-bookworm"
        self.write(tool.RECORD_PATH, json.dumps(entry))
        problems = tool.check(self.root)
        self.assertEqual(
            problems[0],
            "image postgres: the tool names library/postgres 17-bookworm, "
            "the record library/postgres:16-bookworm",
        )
        self.assertTrue(any("image postgres:17-bookworm" in problem for problem in problems))

    def test_a_quoted_image_reference_is_checked_like_a_bare_one(self) -> None:
        self.write(
            "compose.yaml", COMPOSE.replace(f"image: {pin('redis')}", f'image: "{pin("redis")}"')
        )
        self.assertEqual(tool.check(self.root), [])

    # ---- actions: every file under .github/workflows, every uses line

    def test_an_unpinned_action_fails_with_its_file_and_line(self) -> None:
        self.write(WORKFLOW, "jobs:\n  a:\n    steps:\n      - uses: actions/checkout@v7\n")
        self.assertEqual(
            tool.check(self.root),
            [f"{WORKFLOW}:4: {UNPINNED_ACTION} (found actions/checkout@v7)"]
            + [
                f"action {name} is not used in any workflow, but the tool and the record name it"
                for name in sorted(tool.ACTIONS)
            ],
        )

    def test_an_action_changed_in_the_file_fails(self) -> None:
        self.write(WORKFLOW, f"      - uses: actions/checkout@{SHA['e']}  # another tag\n")
        problems = tool.check(self.root)
        self.assertIn(
            f"action actions/checkout: the files pin {SHA['e']}, the record {SHA['a']} for v7.0.1",
            problems,
        )

    def test_an_action_unknown_to_the_record_fails(self) -> None:
        self.write(WORKFLOW, f"      - uses: someone/other@{SHA['a']}\n")
        self.assertIn("action someone/other is not in the record", tool.check(self.root))

    def test_a_recorded_action_that_is_no_longer_used_fails(self) -> None:
        self.write(WORKFLOW, workflow().replace("actions/checkout@", "actions/checkout-at@"))
        self.assertTrue(
            any(
                "action actions/checkout is not used in any workflow" in p
                for p in tool.check(self.root)
            ),
            tool.check(self.root),
        )

    def test_the_same_action_pinned_to_two_commits_fails(self) -> None:
        self.write(WORKFLOW, workflow() + f"      - uses: actions/checkout@{SHA['e']}\n")
        self.assertIn(
            f"action actions/checkout: the files pin {SHA['a']}, {SHA['e']}, "
            f"the record {SHA['a']} for v7.0.1",
            tool.check(self.root),
        )

    def test_a_second_workflow_file_is_scanned(self) -> None:
        self.write(
            ".github/workflows/release.yml", "jobs:\n  b:\n    steps:\n      - uses: x/y@v1\n"
        )
        self.assertIn(
            ".github/workflows/release.yml:4: " + UNPINNED_ACTION + " (found x/y@v1)",
            tool.check(self.root),
        )

    def test_uses_written_as_plain_yaml_is_recognised_and_must_be_pinned(self) -> None:
        self.write(WORKFLOW, f'- "uses" : someone/other@{SHA["a"]}\n')
        self.assertIn("action someone/other is not in the record", tool.check(self.root))
        self.write(WORKFLOW, "- 'uses': x/y@main\n")
        self.assertIn(
            f"{WORKFLOW}:1: " + UNPINNED_ACTION + " (found x/y@main)", tool.check(self.root)
        )

    def test_a_missing_workflow_directory_fails(self) -> None:
        (self.root / WORKFLOW).unlink()
        problems = tool.check(self.root)
        self.assertIn(".github/workflows has no workflow file", problems)
        self.assertTrue(any("is not used in any workflow" in problem for problem in problems))

    # ---- files and record

    def test_a_missing_record_says_what_to_do(self) -> None:
        (self.root / tool.RECORD_PATH).unlink()
        self.assertEqual(
            tool.check(self.root),
            ["docs/image-pins.json is missing; run tools/check_pins.py --update"],
        )

    def test_a_missing_file_fails(self) -> None:
        (self.root / "compose.yaml").unlink()
        # The images of that file are still used by the file of the server,
        # so only the missing file itself is named.
        self.assertEqual(tool.check(self.root), ["compose.yaml is missing"])

    def test_a_missing_production_compose_fails(self) -> None:
        (self.root / "compose.production.yaml").unlink()
        problems = tool.check(self.root)
        self.assertIn("compose.production.yaml is missing", problems)
        self.assertIn(
            f"image caddy is not used with its pin in any scanned file, "
            "but the tool and the record name it",
            problems,
        )

    def test_the_uv_version_must_agree_three_ways(self) -> None:
        self.write("pyproject.toml", '[tool.uv]\nrequired-version = "0.0.1"\n')
        problems = tool.check(self.root)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("uv: the image tag is", problems[0])

    def test_the_image_reference_is_written_as_in_the_files(self) -> None:
        self.assertEqual(tool.image_reference("python"), "python:3.12-slim-bookworm")
        self.assertEqual(tool.image_reference("uv"), "ghcr.io/astral-sh/uv:0.13.8")
        self.assertEqual(tool.image_reference("postgres"), "postgres:17-bookworm")

    # ---- the network side

    def test_collect_reads_each_registry_once_per_pin(self) -> None:
        with (
            mock.patch.object(
                tool, "dockerhub_digest", side_effect=lambda r, t: DIGEST[r.split("/")[-1]]
            ) as hub,
            mock.patch.object(tool, "ghcr_digest", return_value=DIGEST["uv"]) as ghcr,
            mock.patch.object(tool, "action_commit", side_effect=lambda r, t: SHA["a"]) as github,
        ):
            collected = tool.collect()
        self.assertEqual(hub.call_count, 4)  # python, postgres, redis, caddy
        self.assertEqual(ghcr.call_count, 1)
        self.assertEqual(github.call_count, len(tool.ACTIONS))
        self.assertEqual(
            collected["images"]["uv"]["reference"], f"ghcr.io/astral-sh/uv:0.13.8@{DIGEST['uv']}"
        )

    def test_a_non_https_registry_url_is_refused_before_any_request(self) -> None:
        opener = tool._OPENER
        tool._OPENER = mock.Mock()
        self.addCleanup(setattr, tool, "_OPENER", opener)
        with self.assertRaises(tool.PinError):
            self.real_open("http://hub.docker.com/v2/")
        tool._OPENER.open.assert_not_called()

    def test_a_redirect_to_plain_http_is_refused_without_a_second_request(self) -> None:
        downgrade = "http://hub.docker.com/v2/moved"
        with (
            canned(
                FakeResponse(status=302, location=downgrade), FakeResponse(b"must not be read")
            ) as opened,
            self.assertRaisesRegex(tool.PinError, "refusing a redirect that is not HTTPS"),
        ):
            self.real_open("https://hub.docker.com/v2/")
        self.assertEqual(opened.call_count, 1)

    def test_a_redirect_that_stays_on_https_is_followed(self) -> None:
        moved = "https://hub.docker.com/v2/moved"
        with canned(
            FakeResponse(status=302, location=moved), FakeResponse(b"moved body")
        ) as opened:
            _headers, body = self.real_open("https://hub.docker.com/v2/")
        self.assertEqual(body, b"moved body")
        self.assertEqual(opened.call_count, 2)

    # ---- the repository

    def test_this_repository_passes(self) -> None:
        self.assertEqual(tool.check(REPO_ROOT), [])

    def test_command_line_check_exits_zero(self) -> None:
        completed = subprocess.run(
            [sys.executable, "-I", str(REPO_ROOT / "tools" / "check_pins.py")],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("pins: OK", completed.stdout)


if __name__ == "__main__":
    unittest.main()
