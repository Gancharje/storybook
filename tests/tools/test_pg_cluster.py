"""Tests for tools/pg_cluster.py. Standard library only.

Run: ``python -m unittest tests.tools.test_pg_cluster -v`` (pytest collects the
same ``unittest.TestCase`` classes).

Every class that needs a server gets a private cluster in a temporary data
directory on a free port, and stops it when the class is torn down. The
PostgreSQL system service is never touched: no test uses its port or its
directory, and the tests of a stale ``postmaster.pid`` prove that a process
which is not the server is never signalled. Without PostgreSQL 16 or newer on
the machine those classes are skipped with the reason; discovery, argument and
failure tests still run.

The tool is mostly started as a real command with its output written to files
rather than pipes; the cold-start tests also capture it through pipes, which is
the hang the tool must never cause: a server that inherited a pipe would keep a
caller waiting forever.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]  # tests/tools/ is two levels below the repository
TOOL = REPO_ROOT / "tools" / "pg_cluster.py"
SPEC = importlib.util.spec_from_file_location("pg_cluster", TOOL)
pg_cluster = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(pg_cluster)


# Decided once per test run. The skip reason is the discovery message itself, so that a
# misconfigured PG_BIN is not reported as "PostgreSQL is not installed".
try:
    BIN_DIR: Path | None = pg_cluster.find_bin_dir()
    NOT_FOUND = ""
except pg_cluster.ClusterError as error:
    BIN_DIR = None
    NOT_FOUND = str(error)
REQUIRES_POSTGRESQL = unittest.skipUnless(BIN_DIR, NOT_FOUND)
# How long a start may wait for the server in these tests; far above the tool's
# own default so that a loaded machine does not fail them for the wrong reason.
TEST_START_TIMEOUT = 120
# Windows has no SIGKILL; os.kill() terminates the process there for any other signal.
KILL = getattr(signal, "SIGKILL", signal.SIGTERM)


def free_port() -> int:
    """A TCP port that is free on the loopback address right now."""
    with socket.socket() as probe:
        probe.bind((pg_cluster.HOST, 0))
        return probe.getsockname()[1]


def cli_limit(command: str, start_timeout: int) -> float:
    """How long the tool itself may take for one command, in seconds.

    Derived from the constants of the tool, so that a change there is followed
    here: a limit below the tool's own longest wait would turn a slow machine
    into a failure of the harness, and the limit exists to turn a hang into one.
    """
    waits = 2 * start_timeout + pg_cluster.STOP_TIMEOUT + 4 * pg_cluster.COMMAND_TIMEOUT
    if command == "init":
        waits += pg_cluster.INITDB_TIMEOUT + pg_cluster.PROBE_TIMEOUT
    return waits + 30


def run_cli(*arguments: str, timeout: float | None = None) -> tuple[int, str, str]:
    """Run the tool as a command; return its exit code, stdout and stderr."""
    command = arguments[0] if arguments else ""  # no command: argparse exits at once
    limit = cli_limit(command, pg_cluster.DEFAULT_START_TIMEOUT) if timeout is None else timeout
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        completed = subprocess.run(
            [sys.executable, str(TOOL), *arguments],
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=err,
            timeout=limit,
            check=False,
        )
        out.seek(0)
        err.seek(0)
        stdout = out.read().decode("utf-8", "replace")
        stderr = err.read().decode("utf-8", "replace")
    return completed.returncode, stdout.replace("\r\n", "\n"), stderr.replace("\r\n", "\n")


def psql(port: int, statement: str, database: str = "postgres") -> str:
    """Run a statement with the installed psql directly, independently of the tool."""
    assert BIN_DIR is not None, "needs PostgreSQL"
    # The same environment the tool gives psql, so that the shell of the machine
    # changes neither.
    completed = subprocess.run(
        [
            str(BIN_DIR / pg_cluster.executable_name("psql")),
            "-X",
            "-w",
            "-h",
            pg_cluster.HOST,
            "-p",
            str(port),
            "-U",
            pg_cluster.ROLE,
            "-d",
            database,
            "-Atc",
            statement,
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=pg_cluster.PgTools(BIN_DIR).env,
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    return completed.stdout.strip()


class PrivateClusterCase(unittest.TestCase):
    """A temporary data directory and a free port for one class of server tests."""

    data_dir: Path
    port: int
    init_result: tuple[int, str, str]
    DATA_DIR_NAME = "pgdata"

    @classmethod
    def setUpClass(cls) -> None:
        directory = tempfile.TemporaryDirectory(prefix="travelbook-pg-")
        cls.data_dir = Path(directory.name) / cls.DATA_DIR_NAME
        cls.port = free_port()
        cls.addClassCleanup(cls.stop_and_remove, directory)

    @classmethod
    def stop_and_remove(cls, directory: tempfile.TemporaryDirectory) -> None:
        """Never leave a server behind, and remove the directory only once it is gone."""
        try:
            code, _, stderr = run_cli("stop", "--data-dir", str(cls.data_dir))
            if code not in (pg_cluster.EXIT_OK, pg_cluster.EXIT_NO_CLUSTER):
                cls.kill_own_server()
                raise AssertionError(
                    f"the private test server could not be stopped (exit {code}): {stderr}"
                )
        finally:
            # A directory cannot be removed while a server holds it; that is
            # reported above when the server survived.
            with contextlib.suppress(OSError):
                directory.cleanup()

    @classmethod
    def kill_own_server(cls) -> None:
        """Last resort when ``stop`` failed.

        Kills the server the data directory names, and only that one.
        """
        pid = pg_cluster.pid_file_pid(cls.data_dir)
        if pid is None or pg_cluster.identify_postmaster(pid, cls.data_dir) is not True:
            return
        with contextlib.suppress(OSError):
            os.kill(pid, KILL)

    @classmethod
    def cli(cls, command: str, *options: str, timeout: float | None = None) -> tuple[int, str, str]:
        """Run a command on the cluster of this class.

        Starting waits longer than the default: on a loaded machine a cold
        server needs tens of seconds, and a readiness timeout would then fail
        the test for a reason that has nothing to do with the tool.
        """
        arguments = [command, "--data-dir", str(cls.data_dir), "--port", str(cls.port), *options]
        if command in ("init", "start", "restart") and "--timeout" not in options:
            arguments += ["--timeout", str(TEST_START_TIMEOUT)]
        limit = timeout if timeout is not None else cli_limit(command, TEST_START_TIMEOUT)
        return run_cli(*arguments, timeout=limit)

    @classmethod
    def init_cluster(cls) -> None:
        cls.init_result = cls.cli("init")
        code, out, err = cls.init_result
        if code != pg_cluster.EXIT_OK:
            raise AssertionError(f"init failed with exit code {code}:\n{out}\n{err}")

    @classmethod
    def stop_cluster(cls) -> None:
        code, out, err = cls.cli("stop")
        if code != pg_cluster.EXIT_OK:
            raise AssertionError(f"stop failed with exit code {code}:\n{out}\n{err}")

    def server_pid(self) -> int:
        """The postmaster PID recorded in the data directory of this private cluster."""
        return int((self.data_dir / "postmaster.pid").read_text().splitlines()[0])


# --- no PostgreSQL needed -----------------------------------------------------


class CommandLineTests(unittest.TestCase):
    def test_help_lists_the_commands_and_the_exit_codes(self):
        code, out, _ = run_cli("--help")
        self.assertEqual(code, pg_cluster.EXIT_OK)
        for expected in ("init", "start", "stop", "restart", "status", "url", "Exit codes:"):
            self.assertIn(expected, out)
        for code_value in (0, 1, 3, 4):
            self.assertIn(f"  {code_value}  ", out)

    def test_invalid_command_line_exits_with_2(self):
        self.assertEqual(run_cli()[0], 2)
        self.assertEqual(run_cli("nonsense")[0], 2)
        self.assertEqual(run_cli("start", "--port", "70000")[0], 2)
        self.assertEqual(run_cli("start", "--port", "0")[0], 2)
        self.assertEqual(run_cli("start", "--port", "abc")[0], 2)
        self.assertEqual(run_cli("start", "--timeout", "0")[0], 2)


class NoClusterTests(unittest.TestCase):
    """A directory without a cluster needs no PostgreSQL program (a bogus --bin-dir proves it)."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="travelbook-nocluster-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.data_dir = self.root / "pgdata"

    def cli(self, command: str) -> tuple[int, str, str]:
        return run_cli(
            command, "--data-dir", str(self.data_dir), "--bin-dir", str(self.root / "none")
        )

    def test_status_is_exit_4_and_points_to_init(self):
        code, out, err = self.cli("status")
        self.assertEqual(code, pg_cluster.EXIT_NO_CLUSTER, out + err)
        self.assertIn("init", err)

    def test_url_is_exit_4(self):
        code, out, err = self.cli("url")
        self.assertEqual(code, pg_cluster.EXIT_NO_CLUSTER, out + err)

    def test_start_is_exit_4_and_points_to_init(self):
        code, out, err = self.cli("start")
        self.assertEqual(code, pg_cluster.EXIT_NO_CLUSTER, out + err)
        self.assertIn("init", err)

    def test_stop_and_restart_are_exit_4(self):
        for command in ("stop", "restart"):
            with self.subTest(command=command):
                code, out, err = self.cli(command)
                self.assertEqual(code, pg_cluster.EXIT_NO_CLUSTER, out + err)

    def test_nothing_is_created_in_the_data_directory(self):
        self.cli("status")
        self.cli("start")
        self.assertFalse(self.data_dir.exists())

    @unittest.skipIf(
        os.name == "nt" and pg_cluster.windows_code_page() == 65001,
        "every path can be written when the system code page is UTF-8",
    )
    @unittest.skipIf(
        os.name != "nt", "PostgreSQL takes paths in the system code page on Windows only"
    )
    def test_a_data_directory_with_other_than_ascii_letters_is_refused_before_anything_is_done(
        self,
    ):
        # Seen with PostgreSQL 16: the server then reports a different path than
        # the one it was started with, so the tool could never confirm it.
        data_dir = self.root / "\u043f\u0443\u0442\u044c-pgdata"  # Cyrillic letters
        for command in ("init", "start", "stop", "status", "url", "restart"):
            with self.subTest(command=command):
                code, out, err = run_cli(
                    command, "--data-dir", str(data_dir), "--bin-dir", str(self.root / "none")
                )
                self.assertEqual(code, pg_cluster.EXIT_ERROR, out + err)
                self.assertIn("characters outside ASCII", err)
                self.assertEqual(list(self.root.iterdir()), [])

    def test_an_ascii_data_directory_is_accepted_by_every_system(self):
        self.assertEqual(pg_cluster.unsupported_data_directory(Path("/srv/pgdata")), "")
        self.assertEqual(pg_cluster.unsupported_data_directory(Path("C:/srv/pgdata")), "")

    def test_main_returns_the_exit_code_and_reports_on_stderr(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = pg_cluster.main(["status", "--data-dir", str(self.data_dir)])
        self.assertEqual(code, pg_cluster.EXIT_NO_CLUSTER)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("init", err.getvalue())


class ForeignClusterTests(unittest.TestCase):
    """A cluster that this tool did not create (the system service, for one) is left alone."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="travelbook-foreign-")
        self.addCleanup(directory.cleanup)
        self.data_dir = Path(directory.name) / "pgdata"
        self.data_dir.mkdir()
        (self.data_dir / "PG_VERSION").write_text("16\n", encoding="utf-8")

    def cli(self, command: str) -> tuple[int, str, str]:
        # No PostgreSQL program is needed to refuse: a bogus bin directory proves it.
        return run_cli(
            command, "--data-dir", str(self.data_dir), "--bin-dir", str(self.data_dir / "none")
        )

    def test_no_command_touches_the_cluster(self):
        for command in ("start", "stop", "restart", "status", "url", "init"):
            with self.subTest(command=command):
                code, out, err = self.cli(command)
                self.assertEqual(code, pg_cluster.EXIT_ERROR, out + err)
                self.assertIn("was not created by this tool", err)

    def test_nothing_is_written(self):
        self.cli("stop")
        self.cli("start")
        self.assertEqual(sorted(path.name for path in self.data_dir.iterdir()), ["PG_VERSION"])
        self.assertEqual(
            [path.name for path in self.data_dir.parent.iterdir() if path.is_file()], []
        )

    def test_the_marker_makes_it_ours(self):
        pg_cluster.write_marker(self.data_dir)
        code, out, _ = self.cli("url")
        self.assertEqual(code, pg_cluster.EXIT_OK)
        self.assertEqual(out.strip(), pg_cluster.database_url(pg_cluster.DEFAULT_PORT))


class BinaryDiscoveryTests(unittest.TestCase):
    """The search order for the PostgreSQL programs, shown with empty fake program files."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="travelbook-pgbin-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.common_glob = mock.patch.object(
            pg_cluster, "INSTALL_GLOBS", ("{ProgramFiles}/PostgreSQL/*/bin",)
        )

    def programs_in(self, directory: Path) -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        for program in pg_cluster.REQUIRED_PROGRAMS:
            program_path = directory / pg_cluster.executable_name(program)
            program_path.touch()
            os.chmod(program_path, 0o755)  # shutil.which demands the executable bit on POSIX
        return directory

    def fake_bin(self, name: str) -> Path:
        return self.programs_in(self.root / name / "bin")

    def fake_install(self, version: str) -> Path:
        directory = self.root / "PostgreSQL" / version / "bin"
        directory.mkdir(parents=True)
        return self.programs_in(directory)

    def without_common_locations(self, env: dict[str, str]) -> Path:
        no_locations = mock.patch.object(pg_cluster, "common_install_dirs", return_value=[])
        with self.common_glob, no_locations:
            return pg_cluster.find_bin_dir(None, env)

    def test_explicit_directory_wins_over_pg_bin_and_path(self):
        explicit, from_env, on_path = (self.fake_bin(name) for name in ("explicit", "env", "path"))
        env = {"PG_BIN": str(from_env), "PATH": str(on_path)}
        self.assertEqual(pg_cluster.find_bin_dir(explicit, env), explicit)

    def test_pg_bin_wins_over_path(self):
        from_env, on_path = self.fake_bin("env"), self.fake_bin("path")
        env = {"PG_BIN": str(from_env), "PATH": str(on_path)}
        self.assertEqual(pg_cluster.find_bin_dir(None, env), from_env)

    def test_path_is_used(self):
        on_path = self.fake_bin("path")
        self.assertEqual(self.without_common_locations({"PATH": str(on_path)}), on_path)

    def test_empty_pg_bin_means_unset(self):
        on_path = self.fake_bin("path")
        env = {"PG_BIN": "", "PATH": str(on_path)}
        self.assertEqual(self.without_common_locations(env), on_path)

    def test_common_locations_take_the_highest_usable_version(self):
        for version in ("9.6", "16", "17"):
            self.fake_install(version)
        with self.common_glob:
            env = {"ProgramFiles": str(self.root), "PATH": ""}
            found = pg_cluster.find_bin_dir(None, env)
        self.assertEqual(found, self.root / "PostgreSQL" / "17" / "bin")

    def test_only_an_older_version_is_an_error_that_names_it(self):
        self.fake_install("15")
        with self.common_glob, self.assertRaises(pg_cluster.ClusterError) as raised:
            pg_cluster.find_bin_dir(None, {"ProgramFiles": str(self.root), "PATH": ""})
        self.assertEqual(raised.exception.exit_code, pg_cluster.EXIT_ERROR)
        self.assertIn("PostgreSQL 15", str(raised.exception))
        self.assertIn("16 or newer", str(raised.exception))

    def test_common_locations_read_the_windows_variable_in_either_case(self):
        # os.environ has upper-case keys on Windows; a plain mapping keeps its case.
        self.fake_install("16")
        for key in ("PROGRAMFILES", "ProgramFiles"):
            with self.subTest(key=key), self.common_glob:
                found = pg_cluster.find_bin_dir(None, {key: str(self.root), "PATH": ""})
            self.assertEqual(found, self.root / "PostgreSQL" / "16" / "bin")

    def test_nothing_found_is_an_actionable_error(self):
        empty = self.root / "empty"
        empty.mkdir()
        with self.assertRaises(pg_cluster.ClusterError) as raised:
            self.without_common_locations({"PATH": str(empty)})
        message = str(raised.exception)
        self.assertEqual(raised.exception.exit_code, pg_cluster.EXIT_ERROR)
        for expected in ("PostgreSQL 16", "--bin-dir", "PG_BIN"):
            self.assertIn(expected, message)

    def test_wrong_explicit_directory_is_an_error(self):
        with self.assertRaises(pg_cluster.ClusterError) as raised:
            pg_cluster.find_bin_dir(self.root, {})
        message = str(raised.exception)
        self.assertIn("--bin-dir", message)
        for program in pg_cluster.REQUIRED_PROGRAMS:
            self.assertIn(program, message)

    def test_wrong_pg_bin_is_an_error(self):
        with self.assertRaises(pg_cluster.ClusterError) as raised:
            pg_cluster.find_bin_dir(None, {"PG_BIN": str(self.root)})
        self.assertIn("PG_BIN", str(raised.exception))


class HelperTests(unittest.TestCase):
    """Small building blocks of the tool."""

    def test_same_directory_resolves_relative_parts(self):
        self.assertTrue(pg_cluster.same_directory("/srv/./pgdata/", "/srv/pgdata"))
        self.assertFalse(pg_cluster.same_directory("/srv/pgdata", "/srv/other"))

    @unittest.skipUnless(os.name == "nt", "separator and case folding are Windows properties")
    def test_same_directory_ignores_separators_and_case_on_windows(self):
        self.assertTrue(pg_cluster.same_directory("C:/Data/pgdata", "C:\\Data\\pgdata\\"))
        self.assertTrue(pg_cluster.same_directory("C:/Users/A/pgdata", "c:\\users\\a\\pgdata"))

    @unittest.skipIf(os.name == "nt", "creating symbolic links needs extra rights on Windows")
    def test_same_directory_follows_symbolic_links(self):
        directory = tempfile.TemporaryDirectory(prefix="travelbook-symlink-")
        self.addCleanup(directory.cleanup)
        real = Path(directory.name) / "real"
        real.mkdir()
        link = Path(directory.name) / "link"
        link.symlink_to(real, target_is_directory=True)
        self.assertTrue(pg_cluster.same_directory(link, real))

    def test_pid_file_port(self):
        directory = tempfile.TemporaryDirectory(prefix="travelbook-pid-")
        self.addCleanup(directory.cleanup)
        data_dir = Path(directory.name)
        self.assertIsNone(pg_cluster.pid_file_port(data_dir))
        (data_dir / "postmaster.pid").write_text(
            "42\n/srv/pgdata\n1700000000\n5433\n\n127.0.0.1\n\nready\n"
        )
        self.assertEqual(pg_cluster.pid_file_port(data_dir), 5433)
        (data_dir / "postmaster.pid").write_text("garbage\n")
        self.assertIsNone(pg_cluster.pid_file_port(data_dir))

    def test_log_tail_shows_only_what_was_appended(self):
        directory = tempfile.TemporaryDirectory(prefix="travelbook-log-")
        self.addCleanup(directory.cleanup)
        log = Path(directory.name) / "server.log"
        self.assertEqual(pg_cluster.log_tail(log), "(no log output)")
        log.write_text("old line\n")
        since = pg_cluster.log_size(log)
        with open(log, "a", encoding="utf-8") as appended:
            appended.write("new one\nnew two\n")
        self.assertEqual(pg_cluster.log_tail(log, since), "new one\nnew two")

    def test_port_in_use(self):
        with socket.socket() as listener:
            listener.bind((pg_cluster.HOST, 0))
            listener.listen(1)
            port = listener.getsockname()[1]
            self.assertTrue(pg_cluster.port_in_use(port))
            listener.close()
            self.assertFalse(pg_cluster.port_in_use(port))

    @unittest.skipUnless(os.name == "nt", "the creation flags of Windows")
    def test_launch_server_starts_without_a_console_window(self):
        # A server started with DETACHED_PROCESS has no console at all, and every
        # connection it then starts opens a console window of its own on the
        # desktop: a test run with many connections opened many. CREATE_NO_WINDOW
        # gives the server a console whose window is never shown, and a connection
        # inherits that one.
        directory = tempfile.TemporaryDirectory(prefix="travelbook-launch-")
        self.addCleanup(directory.cleanup)
        data_dir = Path(directory.name)
        tools = mock.Mock(spec=pg_cluster.PgTools)
        tools.program.return_value = "postgres.exe"
        tools.env = {}
        process = mock.Mock(spec=subprocess.Popen)
        with mock.patch.object(pg_cluster.subprocess, "Popen", return_value=process) as popen:
            started, _since = pg_cluster.launch_server(tools, data_dir, 5433)
        self.assertIs(started, process)
        options = popen.call_args.kwargs
        self.assertEqual(options["stdin"], subprocess.DEVNULL)
        self.assertEqual(Path(options["stdout"].name), data_dir / pg_cluster.LOG_NAME)
        self.assertEqual(options["stdout"].mode, "ab")  # the log file, and nothing else
        self.assertEqual(options["stderr"], subprocess.STDOUT)
        self.assertTrue(options["close_fds"])
        flags = options["creationflags"]
        self.assertEqual(flags, subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
        self.assertNotIn("start_new_session", options)

    def test_confirm_cluster_reads_version_and_database_names(self):
        # A fresh cluster has no project database yet: the answer is the list of
        # names that exist, and the project database is or is not among them.
        data_dir = Path("/srv") / "pgdata"
        tools = mock.Mock(spec=pg_cluster.PgTools)

        def answering(code: int, output: str) -> None:
            tools.run.return_value = subprocess.CompletedProcess([], code, output, "")

        answering(0, f"{data_dir}\n16.16\npostgres\ntemplate1\ntravelbook\n")
        self.assertEqual(pg_cluster.confirm_cluster(tools, data_dir, 5433), ("16.16", True))
        answering(0, f"{data_dir}\n17.0\npostgres\ntemplate0\ntemplate1\n")
        self.assertEqual(pg_cluster.confirm_cluster(tools, data_dir, 5433), ("17.0", False))
        answering(2, "")
        self.assertIsNone(pg_cluster.confirm_cluster(tools, data_dir, 5433))
        answering(0, "")
        self.assertIsNone(pg_cluster.confirm_cluster(tools, data_dir, 5433))
        answering(0, "/srv/other\n16.16\ntravelbook\n")
        with self.assertRaises(pg_cluster.ClusterError) as raised:
            pg_cluster.confirm_cluster(tools, data_dir, 5433)
        self.assertEqual(raised.exception.exit_code, pg_cluster.EXIT_ERROR)

    def test_database_exists_compares_names(self):
        tools = mock.Mock(spec=pg_cluster.PgTools)
        for code, output, expected in (
            (0, "postgres\ntemplate1\ntravelbook\n", True),
            (0, "postgres\ntravelbook_test\n", False),
            (1, "", None),
        ):
            with self.subTest(code=code, output=output):
                tools.run.return_value = subprocess.CompletedProcess([], code, output, "")
                self.assertIs(pg_cluster.database_exists(tools, 5433), expected)

    def test_ensure_database_uses_createdb_with_the_name_as_an_argument(self):
        tools = mock.Mock(spec=pg_cluster.PgTools)
        pg_cluster.ensure_database(tools, 5433, present=True)
        tools.run.assert_not_called()
        tools.run.return_value = subprocess.CompletedProcess([], 0, "", "")
        pg_cluster.ensure_database(tools, 5433, present=False)
        argv = tools.run.call_args.args
        self.assertEqual(argv[0], "createdb")
        self.assertEqual(argv[-1], pg_cluster.DATABASE)
        self.assertNotIn("-c", argv)  # no statement is built here

    def test_no_statement_of_the_tool_holds_a_value(self):
        for name in ("DATABASES_QUERY",):
            with self.subTest(name=name):
                self.assertNotIn("'", getattr(pg_cluster, name))
                self.assertNotIn('"', getattr(pg_cluster, name))

    def test_run_command_returns_the_output(self):
        program = "import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)"
        argv = [sys.executable, "-c", program]
        result = pg_cluster.run_command(argv, os.environ, timeout=30, label="probe")
        self.assertEqual((result.returncode, result.stdout, result.stderr), (3, "out\n", "err\n"))

    def test_run_command_gives_up_while_a_grandchild_holds_the_pipes(self):
        # The pattern of "pg_ctl start": a program leaves a child behind that inherits the
        # output pipes. Killing the program alone would leave the caller waiting forever.
        program = (
            "import subprocess, sys, time; "
            "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(4)']); "
            "time.sleep(60)"
        )
        started = time.monotonic()
        argv = [sys.executable, "-c", program]
        with self.assertRaises(pg_cluster.ClusterError) as raised:
            pg_cluster.run_command(argv, os.environ, timeout=1, label="probe")
        self.assertLess(time.monotonic() - started, 10)
        self.assertIn("probe did not finish within 1 s", str(raised.exception))

    def test_child_environment_drops_every_pg_variable_and_reads_utf8(self):
        # libpq would otherwise follow the shell of the developer: another host,
        # another port, another role or an SSL mode nobody chose for this tool.
        injected = {
            "PGPORT": "5432",
            "PGHOST": "elsewhere",
            "PGUSER": "someone",
            "PGSSLMODE": "require",
        }
        with mock.patch.dict(os.environ, injected):
            env = pg_cluster.PgTools(Path("/nowhere")).env
        self.assertEqual([key for key in env if key.upper().startswith("PG")], ["PGCLIENTENCODING"])
        self.assertEqual(env["PGCLIENTENCODING"], "UTF8")

    def test_process_arguments_of_a_live_process_and_of_an_ended_one(self):
        arguments = pg_cluster.process_arguments(os.getpid())
        self.assertEqual(
            os.path.basename(arguments[0]).lower(), os.path.basename(sys.executable).lower()
        )
        program = "import time; time.sleep(30)"
        expected = ["-c", program]
        # A process that has just been started is for a moment between its
        # exec and the moment the system shows its arguments (Linux reads
        # nothing there). What is read is checked once it can be. Once in
        # about fifty runs of CI the read stayed empty for the whole wait,
        # and what the system had done was not recorded: a child that has
        # ended reads empty too. So the wait ends only on the expected
        # arguments; a child that ended at once is replaced, twice at most,
        # and named; and the failure says what was read last.
        ended = []
        last = None
        for _ in range(3):
            child = subprocess.Popen([sys.executable, "-c", program])
            self.addCleanup(child.wait)
            self.addCleanup(child.kill)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                last = pg_cluster.process_arguments(child.pid)
                if (last or [])[1:3] == expected or child.poll() is not None:
                    break
                time.sleep(0.01)
            if child.poll() is None:
                break
            ended.append(child.returncode)
        self.assertEqual(
            (last or [])[1:3],
            expected,
            f"read last {last!r}; children that ended at once: {ended or 'none'}",
        )
        child.kill()
        child.wait()
        # The handle of this test is still open, so the number was not reused.
        self.assertEqual(pg_cluster.process_arguments(child.pid), [])

    def test_identify_postmaster_judges_the_process_not_its_number(self):
        data_dir = Path("/srv") / "pgdata"
        cases = [
            (["/usr/lib/postgresql/16/bin/postgres", "-D", "/srv/pgdata"], True),
            (["postgres", "-D", "/srv/./pgdata/", "-p", "5433"], True),
            (["postgres", "--data-directory=/srv/pgdata"], True),
            (["postgres", "-D", "/srv/other"], False),
            (["/usr/bin/python3", "-D", "/srv/pgdata"], False),
            ([], False),
            (["postgres", "-p", "5433"], None),  # its data directory was given another way
            (None, None),  # the arguments cannot be read
        ]
        for arguments, expected in cases:
            with (
                self.subTest(arguments=arguments),
                mock.patch.object(pg_cluster, "process_arguments", return_value=arguments),
            ):
                self.assertIs(pg_cluster.identify_postmaster(4242, data_dir), expected)

    @unittest.skipUnless(os.name == "nt", "backslashes and case folding are Windows properties")
    def test_identify_postmaster_reads_a_windows_command_line(self):
        arguments = [
            "C:\\Program Files\\PostgreSQL\\16\\bin\\postgres.exe",
            "-D",
            "c:\\Users\\d\\dev\\pgdata",
        ]
        with mock.patch.object(pg_cluster, "process_arguments", return_value=arguments):
            self.assertIs(pg_cluster.identify_postmaster(4242, Path("C:/Users/D/dev/pgdata")), True)
            self.assertIs(pg_cluster.identify_postmaster(4242, Path("C:/Users/d/other")), False)

    def test_a_relative_data_directory_is_taken_from_the_server_working_directory(self):
        data_dir = Path("/srv") / "pgdata"
        arguments = ["postgres", "-D", "pgdata"]
        for working, expected in ((None, None), (Path("/srv"), True), (Path("/opt"), False)):
            with (
                self.subTest(working=working),
                mock.patch.object(pg_cluster, "process_arguments", return_value=arguments),
                mock.patch.object(pg_cluster, "process_working_directory", return_value=working),
            ):
                self.assertIs(pg_cluster.identify_postmaster(4242, data_dir), expected)

    def test_server_state_names_what_the_pid_file_points_at(self):
        directory = tempfile.TemporaryDirectory(prefix="travelbook-state-")
        self.addCleanup(directory.cleanup)
        data_dir = Path(directory.name)
        pid_file = data_dir / "postmaster.pid"
        self.assertEqual(pg_cluster.server_state(data_dir), ("stopped", None))
        pid_file.write_text("\n", encoding="utf-8")
        self.assertEqual(pg_cluster.server_state(data_dir), ("unknown", None))
        pid_file.write_text("4242\n/srv/pgdata\n1700000000\n5433\n", encoding="utf-8")
        for identified, expected in ((True, "running"), (False, "stale"), (None, "unknown")):
            with (
                self.subTest(identified=identified),
                mock.patch.object(
                    pg_cluster, "identify_postmaster", return_value=identified
                ) as probe,
            ):
                self.assertEqual(pg_cluster.server_state(data_dir), (expected, 4242))
                probe.assert_called_once_with(4242, data_dir)


class LocaleChoiceTests(unittest.TestCase):
    """The locale probe asks what initdb says, in a directory that is removed again."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory(prefix="travelbook-locale-")
        self.addCleanup(directory.cleanup)
        self.parent = Path(directory.name)
        self.data_dir = self.parent / "pgdata"

    @staticmethod
    def initdb_saying(returncode: int) -> mock.Mock:
        tools = mock.Mock(spec=pg_cluster.PgTools)
        tools.run.return_value = subprocess.CompletedProcess(
            [], returncode, "", 'initdb: error: invalid locale name "C.UTF-8"'
        )
        tools.initdb_env.return_value = {}
        return tools

    def test_preferred_locale_when_initdb_accepts_it(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            locale = pg_cluster.choose_locale(self.initdb_saying(0), self.data_dir)
        self.assertEqual(locale, "C.UTF-8")
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(list(self.parent.iterdir()), [])

    def test_falls_back_to_c_and_names_the_reason_when_initdb_rejects_it(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            locale = pg_cluster.choose_locale(self.initdb_saying(1), self.data_dir)
        self.assertEqual(locale, "C")
        self.assertIn("invalid locale name", out.getvalue())
        self.assertIn("using C", out.getvalue())
        self.assertEqual(list(self.parent.iterdir()), [])

    def test_probe_runs_initdb_once_with_the_preferred_locale_and_without_sync(self):
        tools = self.initdb_saying(1)
        with contextlib.redirect_stdout(io.StringIO()):
            pg_cluster.choose_locale(tools, self.data_dir)
        arguments = tools.run.call_args.args
        self.assertEqual(arguments[0], "initdb")
        for expected in ("-N", "--locale=C.UTF-8", "-A", "trust", "-U", "travelbook"):
            self.assertIn(expected, arguments)
        self.assertEqual(tools.run.call_args.kwargs["timeout"], pg_cluster.PROBE_TIMEOUT)


@REQUIRES_POSTGRESQL
class LocaleProbeTests(unittest.TestCase):
    def test_real_probe_leaves_no_directory_behind(self):
        assert BIN_DIR is not None
        directory = tempfile.TemporaryDirectory(prefix="travelbook-probe-")
        self.addCleanup(directory.cleanup)
        parent = Path(directory.name)
        with contextlib.redirect_stdout(io.StringIO()):
            locale = pg_cluster.choose_locale(pg_cluster.PgTools(BIN_DIR), parent / "pgdata")
        self.assertIn(locale, (pg_cluster.PREFERRED_LOCALE, pg_cluster.FALLBACK_LOCALE))
        self.assertEqual(list(parent.iterdir()), [])


# --- with a private cluster ---------------------------------------------------


@REQUIRES_POSTGRESQL
class RunningClusterTests(PrivateClusterCase):
    """The cluster as ``init`` leaves it: running, with its database."""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.init_cluster()

    def test_init_created_the_cluster_and_started_it(self):
        _, out, _ = self.init_result
        self.assertTrue(pg_cluster.has_cluster(self.data_dir))
        self.assertTrue((self.data_dir / "server.log").is_file())
        self.assertRegex(out, r"locale (C|C\.UTF-8)")
        self.assertIn(f"postgresql://travelbook@127.0.0.1:{self.port}/travelbook", out)
        code, status, err = self.cli("status")
        self.assertEqual(code, pg_cluster.EXIT_OK, status + err)
        self.assertIn("status: running", status)

    def test_second_init_is_a_noop(self):
        config = self.data_dir / "postgresql.conf"
        before = (config.read_bytes(), config.stat().st_mtime_ns)
        code, out, err = self.cli("init")
        self.assertEqual(code, pg_cluster.EXIT_OK, out + err)
        self.assertIn("already exists", out)
        self.assertEqual((config.read_bytes(), config.stat().st_mtime_ns), before)

    def test_status_reports_running_directory_port_and_version(self):
        code, out, err = self.cli("status")
        self.assertEqual(code, pg_cluster.EXIT_OK, out + err)
        self.assertIn("status: running\n", out)
        self.assertIn(f"data directory: {self.data_dir.resolve()}\n", out)
        self.assertIn(f"port: {self.port}\n", out)
        # The server's own text: a distribution build adds its suffix after the
        # number ("18.7 (Ubuntu 18.7-1.pgdg26.04+5)"), the official one does not.
        self.assertRegex(out, r"PostgreSQL version: \d+\.\d+[^\n]*\n")

    def test_url_prints_exactly_the_connection_url(self):
        code, out, _ = self.cli("url")
        self.assertEqual(code, pg_cluster.EXIT_OK)
        self.assertEqual(out, f"postgresql://travelbook@127.0.0.1:{self.port}/travelbook\n")

    def test_start_again_is_idempotent(self):
        before = self.server_pid()
        code, out, err = self.cli("start")
        self.assertEqual(code, pg_cluster.EXIT_OK, out + err)
        self.assertIn("already runs", out)
        self.assertEqual(self.server_pid(), before)

    def test_select_one_through_psql(self):
        self.assertEqual(psql(self.port, "SELECT 1", "travelbook"), "1")

    def test_database_and_role_exist(self):
        self.assertEqual(psql(self.port, "SELECT current_user"), "travelbook")
        present = psql(self.port, "SELECT 1 FROM pg_database WHERE datname = 'travelbook'")
        self.assertEqual(present, "1")

    def test_listens_on_loopback_only_with_trust(self):
        self.assertEqual(psql(self.port, "SHOW listen_addresses"), "127.0.0.1")
        self.assertEqual(psql(self.port, "SHOW port"), str(self.port))
        self.assertEqual(psql(self.port, "SHOW unix_socket_directories"), "")
        rules = [
            line.split()
            for line in (self.data_dir / "pg_hba.conf").read_text().splitlines()
            if line.strip() and not line.startswith("#")
        ]
        self.assertTrue(rules)
        for rule in rules:
            self.assertEqual(rule[-1], "trust")
            if rule[0] == "host":
                self.assertIn(rule[3], ("127.0.0.1/32", "::1/128"))

    def test_restart_stops_and_starts_the_server(self):
        log = self.data_dir / "server.log"
        ready = "database system is ready to accept connections"
        before = log.read_text(errors="replace").count(ready)
        code, out, err = self.cli("restart")
        self.assertEqual(code, pg_cluster.EXIT_OK, out + err)
        self.assertEqual(log.read_text(errors="replace").count(ready), before + 1)
        self.assertEqual(psql(self.port, "SELECT 1"), "1")

    def test_start_on_another_port_is_refused(self):
        other = free_port()
        code, out, err = self.cli("start", "--port", str(other))
        self.assertEqual(code, pg_cluster.EXIT_ERROR, out + err)
        self.assertIn(f"runs on port {self.port}, not on {other}", err)
        self.assertEqual(self.cli("status")[0], pg_cluster.EXIT_OK)

    def test_readiness_check_rejects_another_data_directory(self):
        assert BIN_DIR is not None
        tools = pg_cluster.PgTools(BIN_DIR)
        confirmed = pg_cluster.confirm_cluster(tools, self.data_dir, self.port)
        self.assertRegex(confirmed[0], r"^\d+\.\d+")
        self.assertTrue(confirmed[1], "the project database exists")
        with self.assertRaises(pg_cluster.ClusterError) as raised:
            pg_cluster.confirm_cluster(tools, self.data_dir.parent / "elsewhere", self.port)
        self.assertEqual(raised.exception.exit_code, pg_cluster.EXIT_ERROR)
        self.assertIn(f"Port {self.port} on 127.0.0.1 is already used", str(raised.exception))

    def test_a_crashed_server_is_reported_as_stopped_and_starts_again(self):
        self.assertEqual(self.cli("status")[0], pg_cluster.EXIT_OK)
        pid = self.server_pid()  # this private server, identified through its data directory
        os.kill(pid, KILL)
        assert BIN_DIR is not None
        tools = pg_cluster.PgTools(BIN_DIR)
        deadline = time.monotonic() + 30
        while tools.run("pg_ctl", "-D", str(self.data_dir), "status").returncode != 3:
            if time.monotonic() > deadline:
                self.fail("the killed server is still alive")
            time.sleep(0.2)
        code, out, _ = self.cli("status")
        self.assertEqual(code, pg_cluster.EXIT_NOT_RUNNING, out)
        self.assertIn("status: stopped", out)
        code, out, err = self.cli("start")
        self.assertEqual(code, pg_cluster.EXIT_OK, out + err)
        self.assertEqual(psql(self.port, "SELECT 1"), "1")


@REQUIRES_POSTGRESQL
class StoppedClusterTests(PrivateClusterCase):
    """The same cluster after ``stop``."""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.init_cluster()
        cls.stop_cluster()

    def test_status_reports_stopped_with_exit_3(self):
        code, out, err = self.cli("status")
        self.assertEqual(code, pg_cluster.EXIT_NOT_RUNNING, out + err)
        self.assertIn("status: stopped\n", out)
        self.assertRegex(out, r"PostgreSQL version: \d+ \(major version only")

    def test_stop_again_is_exit_0_and_needs_no_programs(self):
        no_programs = str(self.data_dir.parent / "no-programs")
        code, out, err = run_cli("stop", "--data-dir", str(self.data_dir), "--bin-dir", no_programs)
        self.assertEqual(code, pg_cluster.EXIT_OK, out + err)
        self.assertIn("nothing to stop", out)

    def test_url_is_still_printed_while_stopped(self):
        code, out, _ = self.cli("url")
        self.assertEqual(code, pg_cluster.EXIT_OK)
        self.assertEqual(out, f"postgresql://travelbook@127.0.0.1:{self.port}/travelbook\n")

    def test_port_is_free_after_stop(self):
        self.assertFalse(pg_cluster.port_in_use(self.port))

    def test_start_refuses_a_port_that_another_program_uses(self):
        with socket.socket() as blocker:
            blocker.bind((pg_cluster.HOST, 0))
            blocker.listen(1)
            occupied = blocker.getsockname()[1]
            options = ("start", "--data-dir", str(self.data_dir), "--port", str(occupied))
            code, out, err = run_cli(*options)
        self.assertEqual(code, pg_cluster.EXIT_ERROR, out + err)
        self.assertIn(f"Port {occupied} on 127.0.0.1 is already used", err)
        self.assertEqual(self.cli("status")[0], pg_cluster.EXIT_NOT_RUNNING)


@REQUIRES_POSTGRESQL
class StalePidFileTests(PrivateClusterCase):
    """The state after a crash or a power loss.

    ``postmaster.pid`` then names a number that may belong to any other program
    by now. A disposable Python process stands in for that program and must
    come out of every command alive: only the cluster's own server is signalled.
    """

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.init_cluster()
        cls.stop_cluster()

    def write_pid_file(self) -> subprocess.Popen:
        """Name a live process that is not the server in ``postmaster.pid``."""
        stranger = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(180)"])
        self.addCleanup(stranger.wait)
        self.addCleanup(stranger.kill)
        started = int(time.time())
        (self.data_dir / "postmaster.pid").write_text(
            f"{stranger.pid}\n{self.data_dir}\n{started}\n{self.port}\n", encoding="utf-8"
        )
        return stranger

    def test_status_reports_stopped_and_names_the_stale_file(self):
        stranger = self.write_pid_file()
        code, out, err = self.cli("status")
        self.assertEqual(code, pg_cluster.EXIT_NOT_RUNNING, out + err)
        self.assertIn("status: stopped", out)
        self.assertIn(f"A stale postmaster.pid names process {stranger.pid}", out)
        self.assertTrue((self.data_dir / "postmaster.pid").is_file())  # status changes nothing
        self.assertIsNone(stranger.poll())

    def test_stop_removes_the_file_and_signals_nobody(self):
        stranger = self.write_pid_file()
        code, out, err = self.cli("stop")
        self.assertEqual(code, pg_cluster.EXIT_OK, out + err)
        self.assertIn("Removed the stale postmaster.pid", out)
        self.assertFalse((self.data_dir / "postmaster.pid").exists())
        self.assertIsNone(stranger.poll(), "a process that is not the server was signalled")
        code, out, err = self.cli("start")
        self.assertEqual(code, pg_cluster.EXIT_OK, out + err)
        self.assertEqual(psql(self.port, "SELECT 1"), "1")
        self.assertIsNone(stranger.poll())
        # The server that runs now is identified as this cluster's, from its own arguments.
        self.assertIs(pg_cluster.identify_postmaster(self.server_pid(), self.data_dir), True)
        self.stop_cluster()

    def test_the_server_starts_again_after_a_crash(self):
        # ``start`` alone, without a ``stop`` in between, as after a power loss.
        stranger = self.write_pid_file()
        code, out, err = self.cli("start")
        self.assertEqual(code, pg_cluster.EXIT_OK, out + err)
        self.assertIn("Removed the stale postmaster.pid", out)
        self.assertEqual(psql(self.port, "SELECT 1"), "1")
        self.assertIsNone(stranger.poll())
        self.assertEqual(self.cli("status")[0], pg_cluster.EXIT_OK)

    def test_an_unreadable_process_stops_every_command_with_an_error(self):
        stranger = self.write_pid_file()
        with mock.patch.object(pg_cluster, "identify_postmaster", return_value=None):
            state = pg_cluster.server_state(self.data_dir)
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                stopped = pg_cluster.main(["stop", "--data-dir", str(self.data_dir)])
        self.assertEqual(state, ("unknown", stranger.pid))
        self.assertEqual(stopped, pg_cluster.EXIT_ERROR)
        self.assertIn("nothing was started or stopped", err.getvalue())
        self.assertTrue((self.data_dir / "postmaster.pid").is_file())
        self.assertIsNone(stranger.poll())


@REQUIRES_POSTGRESQL
class ColdStartTests(PrivateClusterCase):
    """A stopped cluster: ``start`` must return promptly, whatever console it is run from."""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.init_cluster()
        cls.stop_cluster()

    def test_start_returns_promptly_and_leaves_a_ready_server(self):
        started = time.monotonic()
        code, out, err = self.cli("start")
        elapsed = time.monotonic() - started
        self.assertEqual(code, pg_cluster.EXIT_OK, out + err)
        # A hang never returns; the process limit of ``cli`` turns that into a failure.
        # A start that succeeds has returned because the server answered, not
        # because the tool gave up: a few seconds on an idle machine, tens of
        # seconds on one saturated by other work.
        self.assertLess(elapsed, TEST_START_TIMEOUT, f"start took {elapsed:.1f} s")
        self.assertEqual(psql(self.port, "SELECT 1"), "1")
        self.assertEqual(self.cli("status")[0], pg_cluster.EXIT_OK)

    def test_start_through_a_pipe_returns_and_does_not_hang(self):
        self.stop_cluster()
        # A caller that captures the output through pipes waits for them to
        # close; a server that had inherited one would keep it waiting forever.
        process = subprocess.Popen(
            [
                sys.executable,
                str(TOOL),
                "start",
                "--data-dir",
                str(self.data_dir),
                "--port",
                str(self.port),
                "--timeout",
                str(TEST_START_TIMEOUT),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            out, err = process.communicate(timeout=cli_limit("start", TEST_START_TIMEOUT))
        except subprocess.TimeoutExpired:
            process.kill()
            self.fail("start through a pipe did not return: the server kept the pipe open")
        out, err = out.decode("utf-8", "replace"), err.decode("utf-8", "replace")
        self.assertEqual(process.returncode, pg_cluster.EXIT_OK, out + err)
        self.assertEqual(psql(self.port, "SELECT 1"), "1")
        self.assertEqual(self.cli("status")[0], pg_cluster.EXIT_OK)


@REQUIRES_POSTGRESQL
@unittest.skipIf(os.name == "nt", "such a directory is refused on Windows before initdb runs")
class NonAsciiDirectoryTests(PrivateClusterCase):
    """A data directory with letters outside ASCII, as a user name may give it on a UTF-8 system."""

    DATA_DIR_NAME = (
        "p\u00e9-\u043a\u043b\u0430\u0441\u0442\u0435\u0440"  # Latin-1 and Cyrillic letters
    )

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.init_cluster()

    def test_the_server_is_confirmed_with_the_directory_it_was_started_in(self):
        self.assertTrue(pg_cluster.has_cluster(self.data_dir))
        self.assertIs(pg_cluster.identify_postmaster(self.server_pid(), self.data_dir), True)
        self.assertEqual(self.cli("status")[0], pg_cluster.EXIT_OK)
        self.assertEqual(psql(self.port, "SELECT 1"), "1")
        code, out, err = self.cli("restart")
        self.assertEqual(code, pg_cluster.EXIT_OK, out + err)
        self.assertEqual(psql(self.port, "SELECT 1"), "1")


if __name__ == "__main__":
    sys.exit(unittest.main(verbosity=2))
