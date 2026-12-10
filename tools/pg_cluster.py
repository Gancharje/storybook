"""Manage the private PostgreSQL cluster for local development and tests.

Why a private cluster (ADR-0003 in ``docs/decisions.md``)
---------------------------------------------------------
Transaction and race tests must run against a real PostgreSQL server; SQLite is
not acceptable for them. The development machine has PostgreSQL installed as a
system service with SCRAM authentication and no development role, and there is
no administrator right to change that. Tests therefore run against a private
cluster that this script creates with the shipped ``initdb`` in a local data
directory, on a port separate from the system service, bound to ``127.0.0.1``
only, and starts and stops itself. The system service is never touched.

This is a development and test tool only. The cluster authenticates with
``trust`` (no password), so it must never hold data that matters.

Usage
-----
``python tools/pg_cluster.py COMMAND [--data-dir DIR] [--port N] [--bin-dir DIR]``
with COMMAND one of ``init``, ``start``, ``stop``, ``restart``, ``status`` and
``url``. Defaults: data directory ``<repo>/var/pgdata``, port 5433, role and
database ``travelbook``. ``init``, ``start`` and ``restart`` also accept
``--timeout SECONDS``, the wait until the server accepts connections (30).

``init`` creates the cluster when the data directory holds none, then starts it.
A cluster that exists is left alone with exit code 0, and so are ``start`` on a
cluster that already runs and ``stop`` on one that is already stopped: stopping
is also used for cleanup, which must not fail when there is nothing to stop.

Exit codes
----------
0  success.
1  any other error: the PostgreSQL programs were not found, a program failed or
   timed out, or another server already uses the port.
3  the cluster is not running: ``status`` on a stopped cluster, or ``start``
   when the server did not accept connections in time.
4  the data directory holds no cluster; run ``init`` first.
2  invalid command line (chosen by ``argparse``).

How the server is started
-------------------------
``postgres`` is started directly, without a console window, with
its output in ``<data-dir>/server.log``; ``pg_isready`` then waits for it.
``pg_ctl start`` is deliberately not used: on Windows it hands the server the
standard handles of its caller, so a caller that captures the output through a
pipe never returns, and a Git Bash console is known to hang the same way.
On Windows the server gets a console whose window is never shown rather than
no console at all: a server without one gives every connection it starts a
console window of its own on the desktop, and a test suite opens many.
A port that merely answers is not trusted either: ``psql`` must report the
expected data directory before ``start`` reports success, so a foreign server
on the port is an error.

How the server is stopped
-------------------------
``pg_ctl stop`` signals the process whose number stands in ``postmaster.pid``,
and after a crash or a power loss that number can belong to any other program,
the system PostgreSQL service included. So nothing is signalled on the strength
of a number: the process itself is looked at, and it must be a ``postgres``
started with this data directory. A ``postmaster.pid`` that names another
process is stale; ``start``, ``stop`` and ``restart`` remove it, because no
server of this cluster runs then. When it cannot be told, the command stops
with an error and does nothing.

The data directory on Windows
-----------------------------
It must consist of ASCII characters only there, unless the system code page is
UTF-8. PostgreSQL takes its arguments and writes ``postmaster.pid`` in the
system code page, and a server started in a directory with other characters
reports a different path than the one it was given, so the tool could never
confirm what it started. Every command refuses such a directory before it does
anything.

The PostgreSQL programs are looked up in this order: ``--bin-dir``, the
``PG_BIN`` environment variable, ``initdb`` on ``PATH``, then the common
installation directories (highest version, 16 or newer).
"""

from __future__ import annotations

import argparse
import glob
import io
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import warnings
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_NOT_RUNNING = 3
EXIT_NO_CLUSTER = 4
# What each exit code means; the module docstring carries the same list.
EXIT_CODES = {
    EXIT_OK: "success",
    EXIT_ERROR: "any other error (programs not found, program failed or timed out, port in use)",
    EXIT_NOT_RUNNING: "the cluster is not running",
    EXIT_NO_CLUSTER: "the data directory holds no cluster; run init first",
}

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA_DIR = REPO_ROOT / "var" / "pgdata"
DEFAULT_PORT = 5433  # separate from the 5432 of the system service
HOST = "127.0.0.1"  # loopback only, never a public address
ROLE = "travelbook"  # superuser of the private cluster (trust authentication)
DATABASE = "travelbook"
ENCODING = "UTF8"
PREFERRED_LOCALE = "C.UTF-8"  # valid on Linux and macOS
FALLBACK_LOCALE = "C"  # the only one of the two that Windows has
MINIMUM_MAJOR = 16
DEFAULT_START_TIMEOUT = 30  # seconds until the server must accept connections
READY_PROBE_SECONDS = 10  # longest wait of one pg_isready attempt (bounded by the remaining time)
STOP_TIMEOUT = 45  # seconds pg_ctl waits for the fast shutdown
COMMAND_TIMEOUT = 15  # seconds for pg_ctl and psql
INITDB_TIMEOUT = 180
PROBE_TIMEOUT = 60  # seconds for the locale probe (initdb --no-sync)
PORT_PROBE_TIMEOUT = 1.0
PID_FILE = "postmaster.pid"
LOG_NAME = "server.log"
LOG_TAIL_LINES = 20
# Never prompt for a password and never read a psqlrc; always name host and port.
# ``ON_ERROR_STOP`` makes a failed statement a failed psql, not a partial answer.
PSQL_OPTIONS = ("-X", "-w", "-v", "ON_ERROR_STOP=1", "-h", HOST, "-U", ROLE, "-d", "postgres")
# A statement without any value in it: the database names are compared here,
# so no name is ever put into SQL text.
DATABASES_QUERY = "SELECT datname FROM pg_database"

REQUIRED_PROGRAMS = ("initdb", "pg_ctl", "postgres", "psql", "pg_isready", "createdb")
# Written next to the data directory at ``init``. Only a cluster that carries
# it is operated on: a directory of another server (the system service, for
# one) is never started or stopped by this tool.
MARKER_SUFFIX = ".created-by-travelbook"
# Glob patterns for bin directories below a version directory, best first.
INSTALL_GLOBS = (
    r"{ProgramFiles}\PostgreSQL\*\bin",  # Windows installer
    "/usr/lib/postgresql/*/bin",  # Debian and Ubuntu packages
    "/opt/homebrew/opt/postgresql@*/bin",  # Homebrew on Apple silicon
    "/opt/homebrew/bin",
    "/usr/local/opt/postgresql@*/bin",  # Homebrew on Intel
)


class ClusterError(Exception):
    """A failure that ends the command; ``exit_code`` is one of the documented exit codes."""

    def __init__(self, message: str, exit_code: int = EXIT_ERROR) -> None:
        super().__init__(message)
        self.exit_code = exit_code


def say(message: str, stream: io.TextIOBase | None = None) -> None:
    """Print a message at once. A character the output cannot encode is escaped, not fatal.

    Flushing keeps stdout and stderr in the order in which things happened when the
    output is piped. A data directory can lie outside what a legacy Windows code
    page can print.
    """
    stream = sys.stdout if stream is None else stream
    try:
        print(message, file=stream, flush=True)
    except UnicodeEncodeError:
        escaped = message.encode("ascii", "backslashreplace").decode("ascii")
        print(escaped, file=stream, flush=True)


# --- finding the PostgreSQL programs -----------------------------------------


def executable_name(program: str) -> str:
    return f"{program}.exe" if os.name == "nt" else program


def missing_programs(directory: Path) -> list[str]:
    return [
        program
        for program in REQUIRED_PROGRAMS
        if not (directory / executable_name(program)).is_file()
    ]


def holds_programs(directory: Path) -> bool:
    """True when every PostgreSQL program this tool needs is in the directory."""
    return directory.is_dir() and not missing_programs(directory)


def require_programs(directory: Path, source: str) -> Path:
    """Return ``directory`` when it holds the programs; say what is missing otherwise."""
    if holds_programs(directory):
        return directory
    raise ClusterError(
        f"{source} points to {directory}, which lacks the PostgreSQL programs "
        f"({', '.join(missing_programs(directory))} missing). It must be the bin directory "
        f"of PostgreSQL {MINIMUM_MAJOR} or newer."
    )


def major_version(directory: Path) -> int | None:
    """The version in the parent of an installation directory (``16``, ``postgresql@16``)."""
    match = re.search(r"(\d+)", directory.parent.name)
    return int(match.group(1)) if match else None


def version_first(entry: tuple[int | None, Path]) -> int:
    """Sort key that puts the highest version first (an unversioned directory counts as 0)."""
    return entry[0] or 0


def common_install_dirs(env: Mapping[str, str]) -> list[tuple[int | None, Path]]:
    """Existing common installation directories as ``(major version, bin directory)``.

    The patterns are visited best first; within one, the highest version comes first.
    """
    # os.environ has upper-case keys on Windows; a plain mapping may keep the original case.
    program_files = env.get("PROGRAMFILES") or env.get("ProgramFiles") or "C:\\Program Files"
    found: list[tuple[int | None, Path]] = []
    for pattern in INSTALL_GLOBS:
        matches = glob.glob(pattern.format(ProgramFiles=program_files))
        versioned = ((major_version(Path(entry)), Path(entry)) for entry in matches)
        found.extend(sorted(versioned, key=version_first, reverse=True))
    return found


def find_bin_dir(explicit: Path | None = None, env: Mapping[str, str] | None = None) -> Path:
    """Find the bin directory with the PostgreSQL programs; the order is in the docstring."""
    environment = os.environ if env is None else env
    if explicit is not None:
        return require_programs(explicit, "--bin-dir")
    from_env = environment.get("PG_BIN")
    if from_env:
        return require_programs(Path(from_env), "PG_BIN")

    found = shutil.which(executable_name("initdb"), path=environment.get("PATH", ""))
    for directory in (Path(found).parent, Path(found).resolve().parent) if found else ():
        # A symbolic link (Homebrew) may lead from a shared bin directory to the real one.
        if holds_programs(directory):
            return directory

    common = common_install_dirs(environment)
    for major, directory in common:
        if (major is None or major >= MINIMUM_MAJOR) and holds_programs(directory):
            return directory
    too_old = sorted(
        {
            major
            for major, directory in common
            if major is not None and major < MINIMUM_MAJOR and holds_programs(directory)
        }
    )
    seen = (
        f" Only PostgreSQL {', '.join(map(str, too_old))} was found there,"
        f" and {MINIMUM_MAJOR} or newer is required."
        if too_old
        else ""
    )
    raise ClusterError(
        f"PostgreSQL {MINIMUM_MAJOR} or newer was not found.{seen} Install it, or point to its "
        "bin directory with --bin-dir or the PG_BIN environment variable, for example "
        '"C:\\Program Files\\PostgreSQL\\16\\bin" on Windows, /usr/lib/postgresql/16/bin on '
        "Debian and Ubuntu, /opt/homebrew/opt/postgresql@16/bin on macOS."
    )


# --- running programs --------------------------------------------------------


def run_command(
    argv: Sequence[str], env: Mapping[str, str], *, timeout: float, label: str
) -> subprocess.CompletedProcess[str]:
    """Run a program to the end and return its output; give up after ``timeout`` seconds.

    On a timeout the pipes are closed before the killed program is waited for. A
    program that left a child behind would otherwise keep the pipes open and
    defeat the timeout (``pg_ctl start`` does exactly that on Windows).
    """
    try:
        process = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError as error:
        raise ClusterError(f"cannot run {argv[0]}: {error}") from error
    try:
        out, err = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as error:
        process.kill()
        process.stdout.close()
        process.stderr.close()
        process.wait()
        raise ClusterError(f"{label} did not finish within {timeout:g} s and was killed") from error
    return subprocess.CompletedProcess(argv, process.returncode, out, err)


def describe(result: subprocess.CompletedProcess[str], lines: int = LOG_TAIL_LINES) -> str:
    """The last non-empty output lines of a failed program."""
    output = [line for line in (result.stdout + result.stderr).splitlines() if line.strip()]
    return "\n".join(output[-lines:]) or f"exit code {result.returncode}, no output"


class PgTools:
    """The PostgreSQL programs of one bin directory, run without a shell and with a timeout."""

    def __init__(self, bin_dir: Path) -> None:
        self.bin_dir = bin_dir
        # libpq reads PG* variables such as PGHOST, PGPORT and PGUSER. None of them may
        # redirect or change the connections this tool makes.
        self.env = {
            key: value for key, value in os.environ.items() if not key.upper().startswith("PG")
        }
        # The tool compares a path with what the server reports about itself: both
        # sides read UTF-8, whatever the console code page of the machine is.
        self.env["PGCLIENTENCODING"] = "UTF8"

    def program(self, name: str) -> str:
        return str(self.bin_dir / executable_name(name))

    def run(
        self,
        program: str,
        *arguments: str,
        timeout: float = COMMAND_TIMEOUT,
        env: Mapping[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        return run_command(
            [self.program(program), *arguments],
            self.env if env is None else env,
            timeout=timeout,
            label=program,
        )

    def initdb_env(self, locale: str) -> dict[str, str]:
        """The environment for initdb, with every locale category set to the chosen locale.

        initdb checks the categories it is not told about against the environment, so
        a ``LANG`` that names a locale the machine lacks would otherwise fail it.
        """
        keep = {
            key: value for key, value in self.env.items() if not key.startswith(("LC_", "LANG"))
        }
        return {**keep, "LC_ALL": locale, "LANG": locale}


# --- the data directory ------------------------------------------------------


def has_cluster(data_dir: Path) -> bool:
    return (data_dir / "PG_VERSION").is_file()


def require_cluster(data_dir: Path) -> None:
    if not has_cluster(data_dir):
        raise ClusterError(
            f'No PostgreSQL cluster in {data_dir}. Run "python tools/pg_cluster.py init" first.',
            EXIT_NO_CLUSTER,
        )


def marker_path(data_dir: Path) -> Path:
    return data_dir.parent / (data_dir.name + MARKER_SUFFIX)


def write_marker(data_dir: Path) -> None:
    marker_path(data_dir).write_text(
        "Created by tools/pg_cluster.py: a private cluster for development and tests.\n",
        encoding="utf-8",
    )


def require_own_cluster(data_dir: Path) -> None:
    """Refuse a cluster that this tool did not create: it belongs to someone else."""
    require_cluster(data_dir)
    if not marker_path(data_dir).is_file():
        raise ClusterError(
            f"The cluster in {data_dir} was not created by this tool, so it is left alone. "
            "This tool only starts and stops its own private clusters."
        )


def windows_code_page() -> int:
    """The ANSI code page of Windows; 0 on other systems."""
    if sys.platform != "win32":
        return 0
    import ctypes

    return int(ctypes.windll.kernel32.GetACP())


def unsupported_data_directory(data_dir: Path) -> str:
    """Why this directory cannot hold a private cluster here; empty when it can.

    PostgreSQL on Windows takes its arguments in the ANSI code page and writes
    ``postmaster.pid`` in it. A server started in a directory with characters
    outside ASCII reports a different path than the one it was given (seen with
    PostgreSQL 16 in a Cyrillic directory), so the tool could never confirm what
    it started. With the UTF-8 code page (65001) every path can be written.
    """
    text = str(data_dir)
    if sys.platform != "win32" or text.isascii() or windows_code_page() == 65001:
        return ""
    return (
        f"The data directory {data_dir} has characters outside ASCII, which PostgreSQL on "
        f"Windows does not handle reliably (the system code page here is {windows_code_page()}). "
        "Use a directory with ASCII letters only: move the repository, or pass --data-dir."
    )


def pid_file_exists(data_dir: Path) -> bool:
    return (data_dir / PID_FILE).is_file()


def pid_file_lines(data_dir: Path) -> list[bytes]:
    """The lines of ``postmaster.pid``; empty when there is none.

    Read as bytes: PostgreSQL writes the data directory into this file in the
    system code page on Windows, which need not be UTF-8, and only its first
    and fourth lines (the PID and the port) are used here.
    """
    try:
        return (data_dir / PID_FILE).read_bytes().splitlines()
    except OSError:
        return []


def pid_file_pid(data_dir: Path) -> int | None:
    """The PID in ``postmaster.pid`` (its first line); None when the file has none."""
    try:
        return int(pid_file_lines(data_dir)[0])
    except (IndexError, ValueError):
        return None


def pid_file_port(data_dir: Path) -> int | None:
    """The port in ``postmaster.pid`` (its fourth line); None when there is none."""
    try:
        return int(pid_file_lines(data_dir)[3])
    except (IndexError, ValueError):
        return None


def check_port(data_dir: Path, port: int) -> None:
    """Refuse to use a port other than the one the running cluster listens on."""
    recorded = pid_file_port(data_dir)
    if recorded is not None and recorded != port:
        raise ClusterError(
            f"The cluster in {data_dir} runs on port {recorded}, not on {port}. Pass "
            f"--port {recorded}, or stop it before starting it on another port."
        )


def same_directory(left: Path | str, right: Path | str) -> bool:
    """Compare two spellings of one directory.

    PostgreSQL reports ``C:/x`` for a data directory given as ``C:\\x``. Symbolic links
    and short names are resolved on both sides as a second comparison.
    """
    plain = [os.path.normcase(os.path.normpath(os.fspath(value))) for value in (left, right)]
    resolved = [os.path.normcase(os.path.realpath(value)) for value in (left, right)]
    return plain[0] == plain[1] or resolved[0] == resolved[1]


def log_size(log_path: Path) -> int:
    try:
        return log_path.stat().st_size
    except OSError:
        return 0


def log_tail(log_path: Path, since: int = 0, lines: int = LOG_TAIL_LINES) -> str:
    """The last lines written to the log since byte ``since``, so only what is new."""
    try:
        with open(log_path, "rb") as log:
            log.seek(since)
            text = log.read().decode("utf-8", errors="replace")
    except OSError:
        return "(no log output)"
    tail = text.splitlines()[-lines:]
    return "\n".join(tail) if tail else "(no log output)"


# --- talking to the running cluster ------------------------------------------


def database_url(port: int) -> str:
    """The connection URL of the project database on the loopback port (no password)."""
    return f"postgresql://{ROLE}@{HOST}:{port}/{DATABASE}"


def confirm_cluster(tools: PgTools, data_dir: Path, port: int) -> tuple[str, bool] | None:
    """Ask the server on the port for its version and whether the project database exists.

    The answer counts only after the server has reported the data directory of this
    cluster, so a foreign server on the port is never taken for it. None when nothing
    answers as the cluster role; an error when another cluster answers.
    """
    options = [
        "-Atc",
        "SHOW data_directory",
        "-Atc",
        "SHOW server_version",
        "-Atc",
        DATABASES_QUERY,
    ]
    result = tools.run("psql", *PSQL_OPTIONS, "-p", str(port), *options)
    lines = [line.strip() for line in result.stdout.splitlines()]
    if result.returncode != 0 or len(lines) < 2:
        return None
    reported, version = lines[0], lines[1]
    if not same_directory(reported, data_dir):
        raise ClusterError(
            f"Port {port} on {HOST} is already used by the PostgreSQL server in {reported}. "
            "Choose another port with --port."
        )
    return version, DATABASE in lines[2:]


def database_exists(tools: PgTools, port: int) -> bool | None:
    """True or False when the cluster answers, None when it does not."""
    result = tools.run("psql", *PSQL_OPTIONS, "-p", str(port), "-Atc", DATABASES_QUERY)
    if result.returncode != 0:
        return None
    return DATABASE in {line.strip() for line in result.stdout.splitlines()}


def ensure_database(tools: PgTools, port: int, present: bool) -> None:
    """Create the project database when the cluster reported that it does not exist.

    ``createdb`` builds the statement itself; the name is passed as an argument.
    """
    if present:
        return
    created = tools.run(
        "createdb",
        "-w",
        "-h",
        HOST,
        "-p",
        str(port),
        "-U",
        ROLE,
        DATABASE,
        timeout=2 * COMMAND_TIMEOUT,
    )
    if created.returncode != 0 and not database_exists(tools, port):
        # A second start running at the same time may have created it first.
        raise ClusterError(f'cannot create the database "{DATABASE}":\n{describe(created)}')


# --- is the process in postmaster.pid this cluster's server? --------------------

POSTGRES_PROGRAMS = frozenset({"postgres", "postgres.exe"})
RUNNING, STOPPED, STALE, UNKNOWN = "running", "stopped", "stale", "unknown"


def _windows_process_arguments(pid: int) -> list[str] | None:
    """The command line of a process on Windows, split as the C runtime splits it.

    ``NtQueryInformationProcess`` with ``ProcessCommandLineInformation`` reads it
    for any process this user may open with limited query rights, which is every
    process this tool starts. A process that has ended but is still referenced
    counts as gone: its PID is not reused while a handle is open, and it is not
    a server any more.
    """
    import ctypes
    from ctypes import wintypes

    class UnicodeString(ctypes.Structure):
        _fields_ = [
            ("Length", wintypes.USHORT),
            ("MaximumLength", wintypes.USHORT),
            ("Buffer", wintypes.LPWSTR),
        ]

    process_query_limited_information = 0x1000
    error_invalid_parameter = 87  # OpenProcess reports this for a PID that does not exist
    still_active = 259  # GetExitCodeProcess reports this for a process that has not ended
    process_command_line_information = 60
    status_info_length_mismatch = 0xC0000004

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    ntdll.NtQueryInformationProcess.argtypes = [
        wintypes.HANDLE,
        wintypes.ULONG,
        ctypes.c_void_p,
        wintypes.ULONG,
        ctypes.POINTER(wintypes.ULONG),
    ]
    ntdll.NtQueryInformationProcess.restype = wintypes.ULONG
    shell32.CommandLineToArgvW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    shell32.CommandLineToArgvW.restype = ctypes.POINTER(wintypes.LPWSTR)

    handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
    if not handle:
        return [] if ctypes.get_last_error() == error_invalid_parameter else None
    try:
        exit_code = wintypes.DWORD()
        ended = kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
        if ended and exit_code.value != still_active:
            return []
        size = wintypes.ULONG()
        status = ntdll.NtQueryInformationProcess(
            handle, process_command_line_information, None, 0, ctypes.byref(size)
        )
        if status not in (0, status_info_length_mismatch) or not size.value:
            return None
        buffer = ctypes.create_string_buffer(size.value)
        status = ntdll.NtQueryInformationProcess(
            handle, process_command_line_information, buffer, size.value, ctypes.byref(size)
        )
        if status != 0:
            return None
        text = ctypes.cast(buffer, ctypes.POINTER(UnicodeString)).contents
        command_line = ctypes.wstring_at(text.Buffer, text.Length // 2)
    finally:
        kernel32.CloseHandle(handle)
    count = ctypes.c_int()
    arguments = shell32.CommandLineToArgvW(command_line, ctypes.byref(count))
    if not arguments:
        return None
    try:
        return [arguments[index] for index in range(count.value)]
    finally:
        kernel32.LocalFree(arguments)


def process_arguments(pid: int) -> list[str] | None:
    """The arguments of the process with this PID.

    An empty list when there is no such process; None when they cannot be read.
    """
    if sys.platform == "win32":
        return _windows_process_arguments(pid)
    if Path("/proc/self/cmdline").is_file():
        try:
            # NUL-separated and NUL-terminated; a process that has ended gives nothing.
            return [
                part.decode("utf-8", "surrogateescape")
                for part in Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
                if part
            ]
        except (FileNotFoundError, ProcessLookupError):
            return []
        except OSError:
            return None
    try:
        completed = subprocess.run(
            ["ps", "-o", "args=", "-p", str(pid)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=COMMAND_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0 or not completed.stdout.strip():
        return []
    return shlex.split(completed.stdout)


def process_working_directory(pid: int) -> Path | None:
    """The working directory of a process where the system shows it (Linux); else None."""
    try:
        return Path(os.readlink(f"/proc/{pid}/cwd"))
    except (OSError, ValueError):
        return None


def data_directory_argument(arguments: Sequence[str]) -> str | None:
    """The value of ``-D`` or ``--data-directory`` in a server command line."""
    for index, argument in enumerate(arguments[1:], start=1):
        if argument in ("-D", "--data-directory") and index + 1 < len(arguments):
            return arguments[index + 1]
        if argument.startswith("--data-directory="):
            return argument.partition("=")[2]
    return None


def identify_postmaster(pid: int, data_dir: Path) -> bool | None:
    """True when the process is a PostgreSQL server started with ``data_dir``.

    False when it is another program or there is no such process; None when it
    cannot be told. Only True allows a signal: after a crash the number in
    ``postmaster.pid`` can belong to anything, and ``pg_ctl stop`` signals
    whatever carries it.
    """
    arguments = process_arguments(pid)
    if arguments is None:
        return None
    if not arguments:
        return False
    if os.path.basename(arguments[0].strip('"')).lower() not in POSTGRES_PROGRAMS:
        return False
    directory = data_directory_argument(arguments)
    if directory is None:
        return None  # a server told its data directory some other way: not ours to judge
    if not os.path.isabs(directory):
        # Relative to the working directory of the server; unknown unless the system shows it.
        working = process_working_directory(pid)
        if working is None:
            return None
        directory = os.path.join(working, directory)
    return same_directory(directory, data_dir)


def server_state(data_dir: Path) -> tuple[str, int | None]:
    """Whether this cluster's server runs: ``(state, PID in postmaster.pid)``.

    ``running``  the process named in ``postmaster.pid`` is a PostgreSQL server
                 of this data directory.
    ``stale``    the file names a process that is not that server, as after a
                 crash or a power loss: no server of this cluster runs.
    ``unknown``  it cannot be told; nothing may then be started or signalled.
    ``stopped``  there is no ``postmaster.pid``.
    """
    if not pid_file_exists(data_dir):
        return STOPPED, None
    pid = pid_file_pid(data_dir)
    if pid is None:
        return UNKNOWN, None
    ours = identify_postmaster(pid, data_dir)
    if ours is None:
        return UNKNOWN, pid
    return (RUNNING if ours else STALE), pid


def discard_stale_pid_file(data_dir: Path, pid: int | None) -> None:
    """Remove a ``postmaster.pid`` that names no server of this cluster.

    The server itself removes such a file at its start.
    """
    try:
        (data_dir / PID_FILE).unlink()
    except OSError as error:
        raise ClusterError(f"cannot remove the stale {PID_FILE} in {data_dir}: {error}") from error
    say(
        f"Removed the stale {PID_FILE} in {data_dir}: "
        + (
            f"its PID {pid} belongs to another process, so no server of this cluster runs."
            if pid is not None
            else "it names no process, so no server of this cluster runs."
        )
    )


def cannot_tell(pid: int | None, data_dir: Path) -> ClusterError:
    named = f"process {pid}, named in" if pid is not None else "the process named in"
    return ClusterError(
        f"Cannot tell whether {named} {data_dir / PID_FILE} is this cluster's server, so "
        f"nothing was started or stopped. Make sure no PostgreSQL server uses {data_dir}, "
        "remove that file and run again."
    )


def port_in_use(port: int) -> bool:
    """True when a program already accepts connections on the loopback port.

    A listener on the loopback interface answers at once. Windows needs seconds to
    report a closed port, so a port that has not answered within the probe timeout
    counts as free; a bind conflict is still caught by the readiness check.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(PORT_PROBE_TIMEOUT)
        try:
            return probe.connect_ex((HOST, port)) == 0
        except OSError:
            return False


# --- starting and stopping ---------------------------------------------------


def launch_server(tools: PgTools, data_dir: Path, port: int) -> tuple[subprocess.Popen, int]:
    """Start ``postgres`` without a console window, logging to ``<data-dir>/server.log``.

    Returns the process and the log size before the start, to tell new output from old.
    """
    argv = [
        tools.program("postgres"),
        "-D",
        str(data_dir),
        "-p",
        str(port),
        "-c",
        f"listen_addresses={HOST}",
        "-c",  # no socket in a shared directory: the cluster is reachable through loopback only
        "unix_socket_directories=",
    ]
    log_path = data_dir / LOG_NAME
    since = log_size(log_path)
    options: dict[str, Any] = {}
    if os.name == "nt":
        # No console window, an own process group, and the log file as the only inherited
        # handle: nothing ties the server to a terminal or a pipe. Not DETACHED_PROCESS:
        # a server with no console at all gives every connection it starts a console
        # window of its own on the desktop (six of seven, measured on the development
        # machine); a connection inherits the console that is never shown instead.
        options["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        options["start_new_session"] = True
    try:
        with open(log_path, "ab") as log:
            return (
                subprocess.Popen(
                    argv,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    env=tools.env,
                    close_fds=True,
                    **options,
                ),
                since,
            )
    except OSError as error:
        raise ClusterError(f"cannot start the server from {tools.bin_dir}: {error}") from error


def abandon(process: subprocess.Popen | None) -> None:
    """Kill a server this script launched when it can never become ready."""
    if process is not None and process.poll() is None:
        process.kill()
        process.wait()


def wait_until_ready(
    tools: PgTools,
    process: subprocess.Popen | None,
    data_dir: Path,
    port: int,
    timeout: int,
    since: int,
) -> tuple[str, bool]:
    """Wait until the server accepts connections and is confirmed to be this cluster.

    ``process`` is the server this script launched, or None for one started earlier.
    Returns the server version and whether the project database exists, both from
    the one psql session that confirmed the data directory.
    """
    log_path = data_dir / LOG_NAME
    deadline = time.monotonic() + timeout
    while True:
        if process is not None and process.poll() is not None:
            raise ClusterError(
                f"The server stopped with exit code {process.returncode} before it accepted "
                f"connections. Last lines of {log_path}:\n{log_tail(log_path, since)}",
                EXIT_NOT_RUNNING,
            )
        # A fresh backend needs seconds to answer on a loaded machine, so one attempt
        # waits for most of the remaining time rather than for a fixed short moment.
        window = max(1, min(READY_PROBE_SECONDS, round(deadline - time.monotonic()) + 1))
        ready = tools.run(
            "pg_isready",
            "-h",
            HOST,
            "-p",
            str(port),
            "-U",
            ROLE,
            "-t",
            str(window),
            timeout=window + COMMAND_TIMEOUT,
        )
        if ready.returncode == 0:
            try:
                confirmed = confirm_cluster(tools, data_dir, port)
            except ClusterError:
                abandon(process)  # another cluster owns the port; ours can never get it
                raise
            if confirmed is not None:
                return confirmed
        if time.monotonic() >= deadline:
            raise ClusterError(
                f"The server in {data_dir} did not accept connections on {HOST}:{port} within "
                f'{timeout} s and may still be running; run "stop" before trying again. '
                f"Last lines of {log_path}:\n{log_tail(log_path, since)}",
                EXIT_NOT_RUNNING,
            )
        time.sleep(0.2)


def start_server(tools: PgTools, data_dir: Path, port: int, timeout: int) -> tuple[str, bool]:
    """Start the server in the background and wait until it is ready; returns what was confirmed."""
    process, since = launch_server(tools, data_dir, port)
    try:
        return wait_until_ready(tools, process, data_dir, port, timeout, since)
    finally:
        # The server is meant to outlive this script and is deliberately never waited
        # for; CPython warns about exactly that (ResourceWarning), which is not wanted here.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", ResourceWarning)
            process = None


def start_cluster(tools: PgTools, data_dir: Path, port: int, timeout: int) -> None:
    """Make the cluster ready: running, accepting connections, with its database."""
    state, pid = server_state(data_dir)
    if state == UNKNOWN:
        raise cannot_tell(pid, data_dir)
    if state == STALE:
        # No server of this cluster runs: as far as starting is concerned, it is stopped.
        discard_stale_pid_file(data_dir, pid)
        state = STOPPED
    if state == RUNNING:
        check_port(data_dir, port)
        say(f"The cluster in {data_dir} already runs on port {port}.")
        since = log_size(data_dir / LOG_NAME)
        confirmed = wait_until_ready(tools, None, data_dir, port, timeout, since)
    else:
        if port_in_use(port):
            raise ClusterError(
                f"Port {port} on {HOST} is already used by another program. Stop it, or pass "
                "another port with --port."
            )
        confirmed = start_server(tools, data_dir, port, timeout)
        say(f"Started the server for {data_dir} on {HOST}:{port}; log: {data_dir / LOG_NAME}")
    version, present = confirmed
    ensure_database(tools, port, present)
    say(f'Database "{DATABASE}" is ready: {database_url(port)} (PostgreSQL {version})')


def stop_cluster(tools: PgTools, data_dir: Path) -> bool:
    """Fast shutdown through ``pg_ctl stop``; False when no server was running.

    Only a process that is this cluster's server is signalled (``server_state``).
    """
    state, pid = server_state(data_dir)
    if state == UNKNOWN:
        raise cannot_tell(pid, data_dir)
    if state == STOPPED:
        return False
    if state == STALE:
        discard_stale_pid_file(data_dir, pid)
        return False
    result = tools.run(
        "pg_ctl",
        "-D",
        str(data_dir),
        "stop",
        "-m",
        "fast",
        "-w",
        "-t",
        str(STOP_TIMEOUT),
        timeout=STOP_TIMEOUT + COMMAND_TIMEOUT,
    )
    if result.returncode != 0:
        raise ClusterError(f"pg_ctl could not stop the server in {data_dir}:\n{describe(result)}")
    return True


def initdb_arguments(locale: str) -> list[str]:
    return ["-A", "trust", "-U", ROLE, "-E", ENCODING, f"--locale={locale}"]


def choose_locale(tools: PgTools, data_dir: Path) -> str:
    """Return the locale for ``initdb``: ``C.UTF-8`` when initdb accepts it here, else ``C``.

    initdb itself decides, once, in a throw-away directory next to the data directory
    that is removed again (``--no-sync`` keeps this quick). Windows, for one, has only ``C``.
    """
    probe_dir = Path(tempfile.mkdtemp(prefix=f"{data_dir.name}.locale-probe-", dir=data_dir.parent))
    try:
        probe = tools.run(
            "initdb",
            "-D",
            str(probe_dir),
            "-N",
            *initdb_arguments(PREFERRED_LOCALE),
            env=tools.initdb_env(PREFERRED_LOCALE),
            timeout=PROBE_TIMEOUT,
        )
    finally:
        shutil.rmtree(probe_dir, ignore_errors=True)
    if probe.returncode == 0:
        return PREFERRED_LOCALE
    errors = [line.strip() for line in probe.stderr.splitlines() if "error" in line.lower()]
    reason = errors[0] if errors else f"exit code {probe.returncode}"
    say(f"Locale {PREFERRED_LOCALE} is not available here ({reason}); using {FALLBACK_LOCALE}.")
    return FALLBACK_LOCALE


# --- commands ----------------------------------------------------------------

Handler = Callable[[argparse.Namespace], int]


def report(state: str, data_dir: Path, port: int, version: str, note: str = "") -> None:
    say(f"status: {state}")
    say(f"data directory: {data_dir}")
    say(f"port: {port}")
    say(f"PostgreSQL version: {version}")
    if note:
        say(note)


def command_init(args: argparse.Namespace) -> int:
    data_dir: Path = args.data_dir
    if has_cluster(data_dir):
        require_own_cluster(data_dir)
        say(
            f'A cluster already exists in {data_dir}; nothing to initialise. Use "start" to run it.'
        )
        return EXIT_OK
    tools = PgTools(find_bin_dir(args.bin_dir))
    data_dir.parent.mkdir(parents=True, exist_ok=True)
    locale = choose_locale(tools, data_dir)
    result = tools.run(
        "initdb",
        "-D",
        str(data_dir),
        *initdb_arguments(locale),
        env=tools.initdb_env(locale),
        timeout=INITDB_TIMEOUT,
    )
    if result.returncode != 0 or not has_cluster(data_dir):
        raise ClusterError(
            f"initdb could not create the cluster in {data_dir}:\n{describe(result, 30)}"
        )
    write_marker(data_dir)
    say(
        f"Initialised the cluster in {data_dir}: locale {locale}, encoding UTF8, "
        f"programs in {tools.bin_dir}."
    )
    start_cluster(tools, data_dir, args.port, args.timeout)
    return EXIT_OK


def command_start(args: argparse.Namespace) -> int:
    data_dir: Path = args.data_dir
    require_own_cluster(data_dir)
    start_cluster(PgTools(find_bin_dir(args.bin_dir)), data_dir, args.port, args.timeout)
    return EXIT_OK


def command_stop(args: argparse.Namespace) -> int:
    data_dir: Path = args.data_dir
    require_own_cluster(data_dir)
    if pid_file_exists(data_dir) and stop_cluster(PgTools(find_bin_dir(args.bin_dir)), data_dir):
        say(f"Stopped the server for {data_dir}.")
    else:
        say(f"No server runs for {data_dir}; nothing to stop.")
    return EXIT_OK


def command_restart(args: argparse.Namespace) -> int:
    data_dir: Path = args.data_dir
    require_own_cluster(data_dir)
    tools = PgTools(find_bin_dir(args.bin_dir))
    if stop_cluster(tools, data_dir):
        say(f"Stopped the server for {data_dir}.")
    start_cluster(tools, data_dir, args.port, args.timeout)
    return EXIT_OK


def command_status(args: argparse.Namespace) -> int:
    data_dir: Path = args.data_dir
    require_own_cluster(data_dir)
    major = (data_dir / "PG_VERSION").read_text(encoding="utf-8").strip()
    stopped = f"{major} (major version only; the server is stopped)"
    state, pid = server_state(data_dir)
    if state == UNKNOWN:
        raise cannot_tell(pid, data_dir)
    if state in (STOPPED, STALE):
        note = ""
        if state == STALE:
            note = (
                f"A stale {PID_FILE} names process {pid}, which is not this cluster's "
                'server; "start" or "stop" removes it.'
            )
        report("stopped", data_dir, args.port, stopped, note)
        return EXIT_NOT_RUNNING
    tools = PgTools(find_bin_dir(args.bin_dir))
    check_port(data_dir, args.port)
    confirmed = confirm_cluster(tools, data_dir, args.port)
    if confirmed is None:
        report("not ready", data_dir, args.port, f"{major} (the server runs but does not answer)")
        return EXIT_NOT_RUNNING
    report("running", data_dir, args.port, confirmed[0])
    return EXIT_OK


def command_url(args: argparse.Namespace) -> int:
    require_own_cluster(args.data_dir)
    say(database_url(args.port))
    return EXIT_OK


# --- command line ------------------------------------------------------------


def port_number(value: str) -> int:
    try:
        port = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{value!r} is not a port number") from error
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError(f"{port} is not a TCP port (1 to 65535)")
    return port


def seconds(value: str) -> int:
    try:
        number = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{value!r} is not a number of seconds") from error
    if number < 1:
        raise argparse.ArgumentTypeError("the timeout must be at least 1 second")
    return number


def build_parser() -> argparse.ArgumentParser:
    exit_codes = "\n".join(f"  {code}  {meaning}" for code, meaning in EXIT_CODES.items())
    parser = argparse.ArgumentParser(
        prog="pg_cluster.py",
        description="Manage the private PostgreSQL cluster for development and tests.",
        epilog="Exit codes:\n" + exit_codes + "\n  2  invalid command line",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument(
        "--data-dir",
        type=Path,
        default=DEFAULT_DATA_DIR,
        metavar="DIR",
        help="cluster directory (default: %(default)s)",
    )
    shared.add_argument(
        "--port",
        type=port_number,
        default=DEFAULT_PORT,
        metavar="N",
        help="port on 127.0.0.1 (default: %(default)s)",
    )
    shared.add_argument(
        "--bin-dir",
        type=Path,
        metavar="DIR",
        help="directory with the PostgreSQL programs (default: PG_BIN, then PATH, then the common "
        "installation directories)",
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    for name, handler, text in (
        ("init", command_init, "create the cluster where there is none, then start it"),
        ("start", command_start, "start the server and wait until it accepts connections"),
        ("stop", command_stop, "fast shutdown; nothing to do when the server is stopped"),
        ("restart", command_restart, "stop, then start"),
        ("status", command_status, "print state, data directory, port and PostgreSQL version"),
        ("url", command_url, "print the connection URL of the database"),
    ):
        command = commands.add_parser(name, parents=[shared], help=text, description=text)
        command.set_defaults(handler=handler)
        if name in ("init", "start", "restart"):
            command.add_argument(
                "--timeout",
                type=seconds,
                default=DEFAULT_START_TIMEOUT,
                metavar="SECONDS",
                help="wait for the server to accept connections (default: %(default)s)",
            )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run one command line and return its exit code."""
    arguments = build_parser().parse_args(argv)
    arguments.data_dir = Path(arguments.data_dir).expanduser().resolve()
    handler: Handler = arguments.handler
    try:
        reason = unsupported_data_directory(arguments.data_dir)
        if reason:
            raise ClusterError(reason)
        return handler(arguments)
    except ClusterError as error:
        say(f"pg_cluster: {error}", sys.stderr)
        return error.exit_code
    except OSError as error:
        say(f"pg_cluster: {error}", sys.stderr)
        return EXIT_ERROR
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
