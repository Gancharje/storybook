"""Run the project's interpreter as a separate process with a clean environment.

Only what an interpreter needs to start is inherited; everything else comes
from the explicit ``env`` of the call, so a test does not depend on the
developer's shell.
"""

import os
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

# Only what an interpreter needs to start; nothing of the developer's shell.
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


def run_process(
    settings_module: str | None,
    env: Mapping[str, str],
    *arguments: str,
    cwd: Path | str = REPO,
):
    """Run ``python <arguments>`` with exactly the given configuration.

    ``settings_module`` None leaves ``DJANGO_SETTINGS_MODULE`` unset: a process
    that was never told which profile to use.
    """
    environment = {name: os.environ[name] for name in _INHERITED if name in os.environ}
    environment.update(env)
    if settings_module is not None:
        environment["DJANGO_SETTINGS_MODULE"] = settings_module
    environment["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, *arguments],
        cwd=cwd,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        env=environment,
        timeout=90,
        check=False,
    )


def last_line(result: subprocess.CompletedProcess) -> str:
    """The last line of a successful process; a failure fails the test."""
    assert result.returncode == 0, result.stderr
    return result.stdout.strip().splitlines()[-1]
