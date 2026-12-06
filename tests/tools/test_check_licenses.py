"""Tests for tools/check_licenses.py. Standard library only, no network.

Run: ``python -m unittest tests.tools.test_check_licenses -v`` (the same file
also runs as ``python -I tests/tools/test_check_licenses.py``, and pytest
collects the classes).

The tests build a small synthetic ``uv.lock`` and licence records in a temporary
directory and call the tool's functions directly; one test runs the command line
for a smoke check. ``urllib`` is disabled for the duration of every test, so a
test cannot reach PyPI by accident.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]  # tests/tools/ -> repository root
TOOL_PATH = REPO_ROOT / "tools" / "check_licenses.py"
SPEC = importlib.util.spec_from_file_location("check_licenses", TOOL_PATH)
tool = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = tool
SPEC.loader.exec_module(tool)

# A lock shaped like the real one: a runtime dependency behind a marker, one
# behind an extra (itself behind a marker), a shared package, a dev-only tool.
LOCK_TEXT = """version = 1
revision = 5
requires-python = "==3.12.*"

[[package]]
name = "travelbook"
version = "0.1.0"
source = { virtual = "." }
dependencies = [
    { name = "web" },
    { name = "db", extra = ["pool"] },
    { name = "winonly", marker = "sys_platform == 'win32'" },
]
dev-dependencies = { dev = [ { name = "linter" } ] }

[[package]]
name = "db"
version = "2.0"
source = { registry = "https://pypi.org/simple" }

[package.optional-dependencies]
pool = [
    { name = "db-pool", marker = "implementation_name != 'pypy'" },
]

[[package]]
name = "db-pool"
version = "1.5"
source = { registry = "https://pypi.org/simple" }

[[package]]
name = "linter"
version = "9.9"
source = { registry = "https://pypi.org/simple" }
dependencies = [
    { name = "util" },
]

[[package]]
name = "util"
version = "4.2"
source = { registry = "https://pypi.org/simple" }

[[package]]
name = "web"
version = "1.0"
source = { registry = "https://pypi.org/simple" }
dependencies = [
    { name = "util", marker = "python_version >= '3.9'" },
]

[[package]]
name = "winonly"
version = "0.3"
source = { registry = "https://pypi.org/simple" }
"""

# PyPI ``info`` objects: every automatic source once, exactly as they occur in the real lock.
INFO = {
    "web": {"license_expression": "MIT", "classifiers": [], "license": ""},
    "db": {
        "license_expression": None,
        "classifiers": ["License :: OSI Approved :: BSD License"],
        "license": "BSD-3-Clause",
    },
    "db-pool": {
        "license_expression": None,
        "license": "",
        "classifiers": [
            "License :: OSI Approved :: Apache Software License",
            "License :: OSI Approved :: MIT License",
        ],
    },
    "winonly": {"license_expression": "MPL-2.0", "classifiers": [], "license": ""},
    "util": {"license_expression": None, "classifiers": [], "license": "New BSD"},
    "linter": {"license_expression": "MIT", "classifiers": [], "license": ""},
}

SECOND_WEB = '\n[[package]]\nname = "web"\nversion = "1.1"\n'  # appended to make a duplicate

EMPTY_LOCK_TEXT = """version = 1
revision = 5

[[package]]
name = "travelbook"
version = "0.1.0"
source = { virtual = "." }
"""

APACHE_TEXT = (  # the field of pip-api: the licence text with PyPI's indentation
    "Apache License\n                                Version 2.0, January 2004\n"
    "                             https://www.apache.org/licenses/\n        \n"
    "        TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION\n   1. Definitions."
)
PYTEST_DJANGO_TEXT = (
    "pytest-django is released under the BSD (3-clause) license\n"
    "----------------------------------------------------------\n"
    "Copyright (c) 2015-2018, pytest-django authors (see AUTHORS file)\nAll rights reserved.\n"
    "Redistribution and use in source and binary forms, with or without modification, "
    "are permitted provided that the following conditions are met."
)


def run(function, *args, **kwargs) -> tuple[int, str]:
    """Call a mode function and return its exit status together with what it printed."""
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = function(*args, **kwargs)
    return code, output.getvalue()


def entry(license: str, scope: str, source: str, version: str) -> dict[str, str]:
    """One package entry of the record, in the shape the tool writes."""
    return {"version": version, "license": license, "scope": scope, "source": source}


# What ``--update`` must record for the synthetic lock and the INFO table above.
EXPECTED_PACKAGES = {
    "db": entry("BSD-3-Clause", "runtime", "license-text", "2.0"),
    "db-pool": entry("Apache-2.0 OR MIT", "runtime", "classifier", "1.5"),
    "linter": entry("MIT", "dev", "license-expression", "9.9"),
    "util": entry("BSD-3-Clause", "runtime", "license-text", "4.2"),
    "web": entry("MIT", "runtime", "license-expression", "1.0"),
    "winonly": entry("MPL-2.0", "runtime", "license-expression", "0.3"),
}


class _Refuse:
    """Stands in for the opener: any use of the network fails the test."""

    def open(self, *args, **kwargs) -> None:
        raise AssertionError("the tests must not use the network")


class ToolTestCase(unittest.TestCase):
    """Forbids network access while a test runs."""

    def setUp(self) -> None:
        original = urllib.request.urlopen

        def refuse(*args, **kwargs) -> None:
            raise AssertionError("the tests must not use the network")

        urllib.request.urlopen = refuse
        self.addCleanup(setattr, urllib.request, "urlopen", original)
        opener = tool._OPENER
        tool._OPENER = _Refuse()
        self.addCleanup(setattr, tool, "_OPENER", opener)


class NormaliserTests(ToolTestCase):
    def test_classifier_names_one_licence(self) -> None:
        cases = [
            ("License :: OSI Approved :: MIT License", "MIT"),
            ("License :: OSI Approved :: Apache Software License", "Apache-2.0"),
            ("License :: OSI Approved :: Mozilla Public License 2.0 (MPL 2.0)", "MPL-2.0"),
            ("License :: OSI Approved :: Python Software Foundation License", "PSF-2.0"),
            ("License :: OSI Approved :: zlib/libpng License", "Zlib"),
            ("License :: Public Domain", "CC0-1.0"),
            ("License :: CC0 1.0 Universal (CC0 1.0) Public Domain Dedication", "CC0-1.0"),
        ]
        for classifier, expected in cases:
            with self.subTest(classifier=classifier):
                info = {"classifiers": ["Programming Language :: Python :: 3", classifier]}
                self.assertEqual(tool.license_from_info(info), tool.Licence(expected, "classifier"))

    def test_dual_classifiers_join_with_or(self) -> None:
        info = {"classifiers": INFO["db-pool"]["classifiers"]}
        self.assertEqual(
            tool.license_from_info(info), tool.Licence("Apache-2.0 OR MIT", "classifier")
        )

    def test_generic_bsd_classifier_is_not_conclusive(self) -> None:
        # "BSD License" does not say two, three or four clauses: the text decides, or a human.
        bsd = "License :: OSI Approved :: BSD License"
        self.assertIsNone(tool.license_from_classifiers([bsd]))
        mit = "License :: OSI Approved :: MIT License"
        self.assertIsNone(tool.license_from_classifiers([bsd, mit]))
        self.assertEqual(
            tool.license_from_info(INFO["db"]), tool.Licence("BSD-3-Clause", "license-text")
        )

    def test_unknown_classifier_is_not_conclusive(self) -> None:
        self.assertIsNone(
            tool.license_from_classifiers(
                ["License :: Freely Distributable", "License :: OSI Approved :: MIT License"]
            )
        )
        self.assertIsNone(tool.license_from_classifiers(["License :: Other/Proprietary License"]))

    def test_the_most_reliable_source_wins(self) -> None:
        info = {
            "license_expression": "MIT",
            "classifiers": INFO["db-pool"]["classifiers"],
            "license": "Apache-2.0",
        }
        self.assertEqual(tool.license_from_info(info), tool.Licence("MIT", "license-expression"))
        info["license_expression"] = ""
        self.assertEqual(
            tool.license_from_info(info), tool.Licence("Apache-2.0 OR MIT", "classifier")
        )
        info["classifiers"] = []
        self.assertEqual(tool.license_from_info(info), tool.Licence("Apache-2.0", "license-text"))

    def test_free_text_cases(self) -> None:
        cases = [
            ("MIT", "MIT"),
            ("MIT-CMU", "MIT-CMU"),
            ("  BSD-3-Clause\n", "BSD-3-Clause"),
            ("Apache-2.0", "Apache-2.0"),
            ("Apache 2.0", "Apache-2.0"),
            ("Apache Software License", "Apache-2.0"),
            (APACHE_TEXT, "Apache-2.0"),
            ("PSFL", "PSF-2.0"),
            ("Python Software Foundation License", "PSF-2.0"),
            ("New BSD", "BSD-3-Clause"),
            ("3-Clause BSD License", "BSD-3-Clause"),
            ("Simplified BSD", "BSD-2-Clause"),
            ("MIT OR Apache-2.0", "MIT OR Apache-2.0"),
            (PYTEST_DJANGO_TEXT, "BSD-3-Clause"),
        ]
        for text, expected in cases:
            with self.subTest(text=text[:40]):
                self.assertEqual(tool.license_from_text(text), expected)
                self.assertEqual(tool.license_from_info({"license": text}).source, "license-text")

    def test_inconclusive_free_text_needs_a_human(self) -> None:
        cases = [
            "",
            "   ",
            "BSD",
            "BSD license (see license.txt for details), Copyright (c) 2000-2025, ReportLab Inc.",
            "Dual License",
            "BSD-3-Clause, Apache-2.0, dependency licenses",
            "MIT OR GPL-3.0-only",  # the second licence must not be dropped silently
            # ...also when the second licence has no version and no identifier shape
            "MIT AND GPL",
            "MIT/GPL",
            "MIT, GPLv2",
            "MIT and LGPL",
            "LGPL",
            "AGPL-3.0",
            "Proprietary. All rights reserved.",
            "SSPL-1.0",
            "Business Source License",
            "Apache",
            "Apache License Version 1.1",  # only version 2.0 is on the allowlist
            "MIT No Attribution",  # MIT-0 is not on the allowlist
            "GNU General Public License v3",
            "Permission is hereby granted, free of charge, to any person obtaining a copy"
            " ... Unlicense",
            # Copyleft and source-available licences whose names give neither a
            # version nor the shape of an identifier.
            "MIT, CDDL 1.0",
            "MIT or Eclipse Public License 1.0",
            "MIT AND CeCILL-C",
            "Apache-2.0 WITH Commons-Clause",
            "MIT; Common Public License 1.0",
            "MIT, European Union Public License",
            "MIT, Sleepycat License",
            "MIT, Artistic License",
            "MIT, Microsoft Public License",
            "MIT, GNU Free Documentation License",
            "MIT, LaTeX Project Public License",
            "MIT, Affero license",
        ]
        for text in cases:
            with self.subTest(text=text[:40]):
                self.assertIsNone(tool.license_from_text(text))
                with self.assertRaises(tool.NeedsManual):
                    tool.license_from_info({"license": text})

    def test_needs_manual_reports_the_evidence(self) -> None:
        info = {
            "license_expression": None,
            "classifiers": [
                "License :: OSI Approved :: BSD License",
                "Programming Language :: Python",
            ],
            "license": "",
        }
        with self.assertRaises(tool.NeedsManual) as raised:
            tool.license_from_info(info)
        message = str(raised.exception)
        self.assertIn("License :: OSI Approved :: BSD License", message)
        self.assertNotIn("Programming Language", message)
        self.assertIn("license=''", message)


class ExpressionValidatorTests(ToolTestCase):
    def test_every_allowed_licence_passes(self) -> None:
        for licence in tool.ALLOW:
            with self.subTest(licence=licence):
                self.assertIsNone(tool.policy_problem(licence))

    def test_and_or_nesting_passes(self) -> None:
        for expression in [
            "MIT AND BSD-2-Clause",
            "MIT OR Apache-2.0",
            "(MIT OR Apache-2.0) AND BSD-3-Clause",
            "MIT AND (Apache-2.0 OR (BSD-2-Clause AND ISC))",
            "((MIT))",
            "LGPL-3.0-only AND (Apache-2.0 OR BSD-3-Clause) AND (PSF-2.0 OR Python-2.0 OR CC0-1.0)",
        ]:
            with self.subTest(expression=expression):
                self.assertIsNone(tool.policy_problem(expression))

    def test_identifiers_are_collected(self) -> None:
        parser = tool.ExpressionParser("(MIT OR Apache-2.0) AND BSD-3-Clause")
        self.assertEqual(parser.parse(), {"MIT", "Apache-2.0", "BSD-3-Clause"})

    def test_strong_copyleft_and_unknown_licences_fail(self) -> None:
        for expression in [
            "GPL-2.0-only",
            "GPL-3.0-only",
            "GPL-3.0-or-later",
            "AGPL-3.0-only",
            "AGPL-3.0-or-later",
            "MIT OR GPL-3.0-only",  # one bad branch is enough
            "(MIT OR Apache-2.0) AND AGPL-3.0-or-later",
            "SSPL-1.0",
            "BUSL-1.1",
            "SomeUnknown-1.0",
            "LicenseRef-proprietary",
            "Unlicense",
            "LGPL-3.0",  # "only" or "or-later" is required
            "Apache-2.0 WITH LLVM-exception",  # exceptions are not on the allowlist
            "",
        ]:
            with self.subTest(expression=expression):
                self.assertIsNotNone(tool.policy_problem(expression))

    def test_malformed_expressions_fail(self) -> None:
        for expression in [
            "MIT OR",
            "AND MIT",
            "MIT AND",
            "OR",
            "(MIT",
            "MIT)",
            "()",
            "MIT Apache-2.0",
            "MIT OR OR Apache-2.0",
            "MIT AND (OR Apache-2.0)",
            "MIT, Apache-2.0",
            "MIT OR Apache-2.0)",
        ]:
            with self.subTest(expression=expression):
                problem = tool.policy_problem(expression)
                self.assertRegex(problem, r"licence (expression|identifier)")
                with self.assertRaises(tool.ExpressionError):
                    tool.ExpressionParser(expression).parse()

    def test_operators_are_case_sensitive(self) -> None:
        # SPDX operators are upper case; a lower-case word is an (unknown) identifier.
        self.assertIn("or", tool.policy_problem("MIT or Apache-2.0"))


class LockTests(ToolTestCase):
    def setUp(self) -> None:
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        (self.root / "uv.lock").write_text(LOCK_TEXT, encoding="utf-8", newline="\n")
        self.lock = tool.read_lock(self.root / "uv.lock")

    def test_root_project_is_excluded_and_versions_read(self) -> None:
        self.assertEqual(
            self.lock.packages,
            {
                "web": "1.0",
                "db": "2.0",
                "db-pool": "1.5",
                "winonly": "0.3",
                "util": "4.2",
                "linter": "9.9",
            },
        )

    def test_runtime_closure_ignores_markers_and_extras(self) -> None:
        # winonly (marker), db-pool (extra behind a marker) and util (marker) are runtime.
        self.assertEqual(
            tool.classify(self.lock),
            {
                "web": "runtime",
                "db": "runtime",
                "db-pool": "runtime",
                "winonly": "runtime",
                "util": "runtime",
                "linter": "dev",
            },
        )

    def test_dev_group_of_the_root_is_not_runtime(self) -> None:
        # linter is only reachable through the root's dev group, even though it uses util.
        self.assertEqual(tool.classify(self.lock)["linter"], "dev")

    def test_hash_is_of_the_raw_file_bytes(self) -> None:
        raw = (self.root / "uv.lock").read_bytes()
        self.assertEqual(self.lock.sha256, hashlib.sha256(raw).hexdigest())

    def test_duplicate_package_is_rejected(self) -> None:
        path = self.root / "uv.lock"
        path.write_text(LOCK_TEXT + SECOND_WEB, encoding="utf-8")
        with self.assertRaises(tool.LockError):
            tool.read_lock(path)

    def test_unreadable_lock_is_rejected(self) -> None:
        path = self.root / "uv.lock"
        path.write_text("this is not = [valid toml", encoding="utf-8")
        with self.assertRaises(tool.LockError):
            tool.read_lock(path)
        path.write_text("version = 1\n", encoding="utf-8")
        with self.assertRaises(tool.LockError):
            tool.read_lock(path)

    def test_lock_without_the_root_project_is_rejected(self) -> None:
        without_root = tool.Lock(
            self.lock.packages,
            {k: v for k, v in self.lock.graph.items() if k != "travelbook"},
            self.lock.sha256,
        )
        with self.assertRaises(tool.LockError):
            tool.classify(without_root)


class _Response(io.BytesIO):
    """The bits of the response object that ``fetch_pypi`` uses."""

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return None


class _Opener:
    """Stands in for the opener: answers each request with the next outcome.

    An exception is raised, a dict is served as ``info``, bytes are served as the body.
    """

    def __init__(self, *outcomes) -> None:
        self.outcomes = outcomes
        self.calls: list[str] = []

    def open(self, request, timeout):
        self.calls.append(request.full_url)
        outcome = self.outcomes[min(len(self.calls), len(self.outcomes)) - 1]
        if isinstance(outcome, Exception):
            raise outcome
        if isinstance(outcome, bytes):
            return _Response(outcome)
        return _Response(json.dumps({"info": outcome}).encode("utf-8"))


class PyPITests(ToolTestCase):
    """``fetch_pypi`` against a replaced opener: the URL it asks for and how it fails."""

    def answer(self, *outcomes) -> _Opener:
        opener = _Opener(*outcomes)
        tool._OPENER = opener
        return opener

    def test_asks_the_public_json_endpoint_and_checks_the_identity(self) -> None:
        calls = self.answer({"name": "boolean.py", "version": "5.0"}).calls
        sleep = mock.patch.object(tool.time, "sleep")
        with sleep:
            info = tool.fetch_pypi("boolean-py", "5.0")
        self.assertEqual(info["version"], "5.0")
        self.assertEqual(calls, ["https://pypi.org/pypi/boolean-py/5.0/json"])

    def test_answer_for_another_release_is_rejected(self) -> None:
        self.answer({"name": "other", "version": "5.0"})
        with self.assertRaises(tool.FetchError):
            tool.fetch_pypi("boolean-py", "5.0")
        self.answer({"name": "boolean.py", "version": "4.0"})
        with self.assertRaises(tool.FetchError):
            tool.fetch_pypi("boolean-py", "5.0")

    def test_missing_release_is_not_retried(self) -> None:
        calls = self.answer(urllib.error.HTTPError("url", 404, "Not Found", None, None)).calls
        with mock.patch.object(tool.time, "sleep"), self.assertRaises(tool.FetchError):
            tool.fetch_pypi("gone", "1.0")
        self.assertEqual(len(calls), 1)

    def test_transient_failures_are_retried(self) -> None:
        outcomes = (urllib.error.URLError("reset"), TimeoutError(), {"name": "x", "version": "1.0"})
        calls = self.answer(*outcomes).calls
        with mock.patch.object(tool.time, "sleep"):
            self.assertEqual(tool.fetch_pypi("x", "1.0")["name"], "x")
        self.assertEqual(len(calls), 3)

    def test_gives_up_after_the_configured_attempts(self) -> None:
        calls = self.answer(urllib.error.URLError("reset")).calls
        with mock.patch.object(tool.time, "sleep"), self.assertRaises(tool.FetchError) as raised:
            tool.fetch_pypi("x", "1.0")
        self.assertEqual(len(calls), tool.FETCH_ATTEMPTS)
        self.assertIn("reset", str(raised.exception))

    def test_body_without_release_information_is_rejected(self) -> None:
        for body in [b'{"info": null}', b'{"releases": {}}', b"not json", b""]:
            with self.subTest(body=body):
                calls = self.answer(body).calls
                with (
                    mock.patch.object(tool.time, "sleep"),
                    self.assertRaises(tool.FetchError) as raised,
                ):
                    tool.fetch_pypi("x", "1.0")
                self.assertGreaterEqual(len(calls), 1)
                self.assertIn("x 1.0", str(raised.exception))

    def test_an_oversized_body_is_rejected(self) -> None:
        body = b'{"info": {"name": "x", "version": "1.0"}, "padding": "' + b"a" * 64 + b'"}'
        self.answer(body)
        with (
            mock.patch.object(tool, "MAX_PYPI_BYTES", len(body) - 1),
            mock.patch.object(tool.time, "sleep"),
            self.assertRaises(tool.FetchError),
        ):
            tool.fetch_pypi("x", "1.0")

    def test_a_redirect_that_is_not_https_is_refused(self) -> None:
        handler = tool._HttpsOnlyRedirect()
        request = urllib.request.Request("https://pypi.org/pypi/x/1.0/json")
        with self.assertRaises(tool.FetchError):
            handler.redirect_request(request, None, 302, "Found", {}, "http://pypi.org/other")

    def test_an_opener_with_this_handler_has_no_default_redirect(self) -> None:
        # build_opener leaves out a default handler when a subclass is given.
        opener = urllib.request.build_opener(tool._HttpsOnlyRedirect())
        kinds = [type(handler).__name__ for handler in opener.handlers]
        self.assertEqual(kinds.count("_HttpsOnlyRedirect"), 1)
        self.assertNotIn("HTTPRedirectHandler", kinds)


class _FakePyPI:
    """Stands in for ``fetch_pypi``: answers from a table instead of the network."""

    def __init__(self, **overrides: dict) -> None:
        self.answers = {**INFO, **overrides}

    def __call__(self, name: str, version: str) -> dict:
        return self.answers[name]


class UpdateTests(ToolTestCase):
    def setUp(self) -> None:
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        (self.root / "uv.lock").write_text(LOCK_TEXT, encoding="utf-8", newline="\n")
        self.record_path = self.root / tool.RECORD_FILE

    def test_writes_the_record_and_exits_zero(self) -> None:
        code, output = run(tool.update, self.root, fetch=_FakePyPI())
        self.assertEqual(code, 0, output)
        raw = self.record_path.read_bytes()
        self.assertTrue(raw.endswith(b"\n"))
        self.assertNotIn(b"\r", raw)
        record = json.loads(raw)
        self.assertEqual(
            list(record), ["schema", "lock_sha256", "generated_from", "policy", "packages"]
        )
        self.assertEqual(record["schema"], 1)
        self.assertEqual(record["generated_from"], "uv.lock via tools/check_licenses.py --update")
        lock_bytes = (self.root / "uv.lock").read_bytes()
        self.assertEqual(record["lock_sha256"], hashlib.sha256(lock_bytes).hexdigest())
        self.assertEqual(record["policy"], {"allow": list(tool.ALLOW)})
        self.assertEqual(record["packages"], EXPECTED_PACKAGES)
        self.assertEqual(list(record["packages"]), sorted(record["packages"]))
        self.assertIn("6 packages, 5 runtime, 1 dev, all licences allowed", output)
        # One dot per release looked up, then the same aligned table that --check prints.
        self.assertIn("looking up 6 releases on PyPI ......", output)
        table = [line for line in output.splitlines() if line.startswith(("runtime ", "dev "))]
        self.assertEqual(table, run(tool.check, self.root)[1].strip().splitlines()[:-1])

    def test_nothing_is_written_while_a_licence_needs_confirmation(self) -> None:
        pypi = _FakePyPI(util={"license": "Dual License"})
        code, output = run(tool.update, self.root, fetch=pypi)
        self.assertEqual(code, 1)
        self.assertFalse(self.record_path.exists())
        self.assertIn("NEEDS MANUAL CONFIRMATION: util 4.2: ", output)
        self.assertIn("'Dual License'", output)
        self.assertIn("nothing was written", output)

    def test_confirmed_value_is_used_for_its_release_only(self) -> None:
        pypi = _FakePyPI(util={"license": "BSD"})
        confirmed = tool.Confirmed("4.2", "BSD-2-Clause", "LICENSE file: BSD-2-Clause")
        with mock.patch.object(tool, "MANUAL", {"util": confirmed}):
            code, _ = run(tool.update, self.root, fetch=pypi)
        self.assertEqual(code, 0)
        recorded = json.loads(self.record_path.read_text(encoding="utf-8"))["packages"]["util"]
        self.assertEqual(recorded, entry("BSD-2-Clause", "runtime", "manual", "4.2"))

    def test_confirmed_value_for_another_release_asks_again(self) -> None:
        pypi = _FakePyPI(util={"license": "BSD"})
        confirmed = tool.Confirmed("4.1", "BSD-2-Clause", "LICENSE file: BSD-2-Clause")
        with mock.patch.object(tool, "MANUAL", {"util": confirmed}):
            code, output = run(tool.update, self.root, fetch=pypi)
        self.assertEqual(code, 1)
        self.assertFalse(self.record_path.exists())
        self.assertIn("MANUAL confirms 4.1 only; confirm 4.2", output)

    def test_disallowed_licence_is_recorded_and_fails(self) -> None:
        pypi = _FakePyPI(web={"license_expression": "MIT OR GPL-3.0-only"})
        code, output = run(tool.update, self.root, fetch=pypi)
        self.assertEqual(code, 1)
        self.assertIn("NOT ALLOWED: not on the allowlist: GPL-3.0-only", output)
        recorded = json.loads(self.record_path.read_text(encoding="utf-8"))["packages"]["web"]
        self.assertEqual(recorded["license"], "MIT OR GPL-3.0-only")
        self.assertIn("1 not allowed by the policy", output)

    def test_unused_confirmed_entry_is_reported(self) -> None:
        confirmed = tool.Confirmed("1.0", "MIT", "LICENSE file: MIT")
        with mock.patch.object(tool, "MANUAL", {"gone": confirmed}):
            code, output = run(tool.update, self.root, fetch=_FakePyPI())
        self.assertEqual(code, 0)
        self.assertIn("MANUAL entry for 'gone' is no longer locked", output)

    def test_fetch_failure_leaves_no_record(self) -> None:
        # A failed lookup interrupts the run; main() turns the FetchError into exit status 1.
        def failing(name: str, version: str) -> dict:
            raise tool.FetchError(f"PyPI has no release {name} {version}")

        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(tool.FetchError):
            tool.update(self.root, fetch=failing)
        self.assertFalse(self.record_path.exists())

    def test_command_line_update_reports_a_fetch_failure(self) -> None:
        def failing(name: str, version: str) -> dict:
            raise tool.FetchError("PyPI did not answer")

        with mock.patch.object(tool, "fetch_pypi", failing):
            code, output = run(tool.main, ["--update"], root=self.root)
        self.assertEqual(code, 1)
        self.assertIn("FAIL: PyPI did not answer", output)

    def test_default_fetcher_would_use_the_network(self) -> None:
        # Without a fake, update() goes through urllib, which the base class forbids.
        with self.assertRaises(AssertionError):
            tool.update(self.root)

    def test_lock_without_dependencies(self) -> None:
        (self.root / "uv.lock").write_text(EMPTY_LOCK_TEXT, encoding="utf-8", newline="\n")
        code, output = run(tool.update, self.root, fetch=_FakePyPI())
        self.assertEqual(code, 0, output)
        self.assertEqual(json.loads(self.record_path.read_text(encoding="utf-8"))["packages"], {})
        code, output = run(tool.check, self.root)
        self.assertEqual(code, 0, output)
        self.assertEqual(output.strip(), "0 packages, 0 runtime, 0 dev, all licences allowed")

    def test_report_survives_a_console_that_cannot_encode_the_text(self) -> None:
        # Seen on a Windows machine with a cp1251 console: PyPI's free text may hold any character.
        own_licence = {"license": "Eigene Lizenz \u00e4"}
        sink = io.TextIOWrapper(io.BytesIO(), encoding="cp1251")
        with (
            mock.patch.object(tool, "fetch_pypi", _FakePyPI(util=own_licence)),
            contextlib.redirect_stdout(sink),
        ):
            code = tool.main(["--update"], root=self.root)
        sink.flush()
        output = sink.buffer.getvalue().decode("cp1251")
        self.assertEqual(code, 1)
        self.assertIn("NEEDS MANUAL CONFIRMATION: util 4.2", output)
        self.assertIn("\\xe4", output)


class CheckTests(ToolTestCase):
    def setUp(self) -> None:
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        (self.root / "uv.lock").write_text(LOCK_TEXT, encoding="utf-8", newline="\n")
        self.record_path = self.root / tool.RECORD_FILE
        code, output = run(tool.update, self.root, fetch=_FakePyPI())
        assert code == 0, output
        self.valid = self.record()

    def fresh(self) -> dict:
        """An independent copy of the valid record, safe to damage."""
        return copy.deepcopy(self.valid)

    def record(self) -> dict:
        return json.loads(self.record_path.read_text(encoding="utf-8"))

    def store(self, record: dict) -> None:
        self.record_path.write_text(json.dumps(record, indent=2), encoding="utf-8")

    def test_valid_record_passes(self) -> None:
        code, output = run(tool.check, self.root)
        self.assertEqual(code, 0, output)
        lines = output.strip().splitlines()
        self.assertEqual(len(lines), 7, output)  # one compact line per package, then the summary
        self.assertEqual([line.split()[1] for line in lines[:-1]], list(self.valid["packages"]))
        self.assertEqual(lines[-1], "6 packages, 5 runtime, 1 dev, all licences allowed")
        self.assertRegex(lines[2], r"^dev\s+linter\s+9\.9\s+MIT\s+license-expression$")

    def test_stale_lock_hash_fails(self) -> None:
        # A comment changes the lock's bytes but not a single package: the hash alone must catch it.
        relocked = self.root / "uv.lock"
        relocked.write_text(LOCK_TEXT + "# re-locked\n", encoding="utf-8", newline="\n")
        code, output = run(tool.check, self.root)
        self.assertEqual(code, 1)
        self.assertIn("stale record", output)
        self.assertIn("--update", output)

    def test_missing_package_fails(self) -> None:
        record = self.fresh()
        del record["packages"]["util"]
        self.store(record)
        code, output = run(tool.check, self.root)
        self.assertEqual(code, 1)
        self.assertIn("FAIL: locked but not recorded: util 4.2", output)

    def test_changed_version_fails(self) -> None:
        record = self.fresh()
        record["packages"]["web"]["version"] = "1.1"
        self.store(record)
        code, output = run(tool.check, self.root)
        self.assertEqual(code, 1)
        self.assertIn("version differs: web is locked at 1.0, recorded at '1.1'", output)

    def test_extra_package_fails(self) -> None:
        record = self.fresh()
        record["packages"]["ghost"] = entry("MIT", "dev", "license-expression", "0.1")
        self.store(record)
        code, output = run(tool.check, self.root)
        self.assertEqual(code, 1)
        self.assertIn("FAIL: recorded but no longer locked: ghost", output)

    def test_disallowed_licence_fails(self) -> None:
        for expression in [
            "GPL-3.0-only",
            "MIT OR AGPL-3.0-or-later",
            "SSPL-1.0",
            "",
            "MIT OR",
            "MIT OR NobodyKnows-1.0",
        ]:
            with self.subTest(expression=expression):
                record = self.fresh()
                record["packages"]["web"]["license"] = expression
                self.store(record)
                code, output = run(tool.check, self.root)
                self.assertEqual(code, 1)
                self.assertIn(f"FAIL: licence not allowed: web 1.0: {expression!r} (", output)

    def test_record_edited_by_hand_fails(self) -> None:
        record = self.fresh()
        record["packages"]["web"]["license"] = "GPL-3.0-only"
        # Widening the allowlist inside the record must not work either.
        record["policy"]["allow"].append("GPL-3.0-only")
        self.store(record)
        code, output = run(tool.check, self.root)
        self.assertEqual(code, 1)
        self.assertIn("policy.allow differs from ALLOW", output)

    def test_scope_source_and_schema_are_verified(self) -> None:
        for change, message in [
            ({"scope": "runtime"}, "scope differs from the lock: linter is recorded as runtime"),
            ({"source": "guess"}, "unknown source 'guess'"),
        ]:
            with self.subTest(change=change):
                record = self.fresh()
                record["packages"]["linter"].update(change)
                self.store(record)
                code, output = run(tool.check, self.root)
                self.assertEqual(code, 1)
                self.assertIn(message, output)
        record = self.fresh()
        record["schema"] = 2
        self.store(record)
        code, output = run(tool.check, self.root)
        self.assertEqual(code, 1)
        self.assertIn("schema is 2, expected 1", output)

    def test_every_problem_is_reported_at_once(self) -> None:
        record = self.fresh()
        del record["packages"]["util"]
        record["packages"]["web"]["license"] = "GPL-3.0-only"
        record["packages"]["ghost"] = dict(record["packages"]["web"], license="MIT")
        self.store(record)
        code, output = run(tool.check, self.root)
        self.assertEqual(code, 1)
        self.assertEqual(output.count("FAIL: "), 3, output)
        self.assertIn("licence check: FAIL (3 problem(s))", output)

    def test_missing_or_malformed_record_fails(self) -> None:
        self.record_path.unlink()
        code, output = run(tool.check, self.root)
        self.assertEqual(code, 1)
        self.assertIn("cannot read docs/dependency-licenses.json", output)
        self.record_path.write_text("[1, 2]", encoding="utf-8")
        code, _ = run(tool.check, self.root)
        self.assertEqual(code, 1)
        record = self.fresh()
        record["packages"]["web"] = "MIT"
        self.store(record)
        code, output = run(tool.check, self.root)
        self.assertEqual(code, 1)
        self.assertIn("malformed entry for 'web'", output)

    def test_default_mode_is_check(self) -> None:
        self.assertEqual(run(tool.main, [], root=self.root)[0], 0)
        self.assertEqual(run(tool.main, ["--check"], root=self.root)[0], 0)
        self.record_path.unlink()
        self.assertEqual(run(tool.main, [], root=self.root)[0], 1)

    def test_check_never_needs_the_network(self) -> None:
        # The base class already forbids urllib here; the check must still pass.
        self.assertEqual(run(tool.check, self.root)[0], 0)


class CommandLineTests(ToolTestCase):
    def test_help_exits_zero(self) -> None:
        completed = subprocess.run(
            [sys.executable, "-I", str(TOOL_PATH), "--help"],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("--update", completed.stdout)
        self.assertIn("--check", completed.stdout)

    def test_modes_are_mutually_exclusive(self) -> None:
        with (
            tempfile.TemporaryDirectory() as directory,
            contextlib.redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit) as raised,
        ):
            tool.main(["--update", "--check"], root=Path(directory))
        self.assertEqual(raised.exception.code, 2)

    def test_root_defaults_to_the_repository(self) -> None:
        self.assertEqual(tool.REPO_ROOT, REPO_ROOT)


if __name__ == "__main__":
    unittest.main()
