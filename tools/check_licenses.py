"""Verify the licences of every package locked in ``uv.lock`` against the project policy.

Why this tool exists
--------------------
The specification requires pinned dependencies with verified licences. PyPI's
licence metadata is not machine-clean: recent releases carry a PEP 639
``License-Expression``, many carry only a trove classifier such as ``License ::
OSI Approved :: BSD License``, and older ones only a free-text ``License`` field
whose wording varies ("BSD", "New BSD", "PSFL", a whole licence text, or nothing
at all). A tool that guesses from such values is unreliable, and one that looks
everything up on every CI run would need network access, which CI must not have.

The work is therefore split in two:

* ``--update`` (maintainer, network) reads ``uv.lock``, asks PyPI for the
  metadata of each locked release, derives an SPDX expression and stores the
  verified result in ``docs/dependency-licenses.json`` together with the
  SHA-256 of ``uv.lock``. A value the automatic rules cannot classify with
  confidence is reported as "needs manual confirmation" and the run fails
  without writing anything; the confirmed value is then added to ``MANUAL``
  below, together with the evidence it rests on.
* ``--check`` (default; offline, for CI) recomputes the lock's package set and
  hash and compares them with the stored record, and validates every stored
  licence expression against the allowlist. It fails when the lock changed
  without a new ``--update``, when the package sets differ, or when a licence
  is not allowed.

Known limits: one expression per package describes the licence the project
declares for its release. It does not describe libraries bundled inside a
wheel (for example the libiconv in lxml's wheels or the PDFium build in
pypdfium2), which ship with their own licence files.

Standard library only. Exit status 0 when everything passes, 1 otherwise.

Usage:
    python tools/check_licenses.py --update   # maintainer, needs network
    python tools/check_licenses.py --check    # CI, offline (the default)
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import re
import sys
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple
from urllib.parse import quote

REPO_ROOT = Path(__file__).resolve().parents[1]
LOCK_FILE = "uv.lock"
RECORD_FILE = "docs/dependency-licenses.json"
ROOT_PROJECT = "travelbook"  # the virtual project at the top of uv.lock; it has no PyPI release
SCHEMA = 1
GENERATED_FROM = "uv.lock via tools/check_licenses.py --update"
PYPI_JSON = "https://pypi.org/pypi/{name}/{version}/json"
FETCH_ATTEMPTS = 4
FETCH_TIMEOUT = 20
USER_AGENT = "travelbook-check-licenses/1.0 (public metadata only)"

# Every licence a dependency may carry: permissive licences, weak copyleft used
# for unmodified libraries, and AND/OR combinations of these. Strong copyleft
# (GPL, AGPL), SSPL, BUSL, proprietary and unknown licences fail. Development
# tools follow the same allowlist. Changing it is a decision for the owner.
ALLOW = (
    "MIT",
    "BSD-2-Clause",
    "BSD-3-Clause",
    "Apache-2.0",
    "ISC",
    "MPL-2.0",
    "LGPL-2.1-only",
    "LGPL-2.1-or-later",
    "LGPL-3.0-only",
    "LGPL-3.0-or-later",
    "PSF-2.0",
    "Python-2.0",
    "MIT-CMU",
    "HPND",
    "Zlib",
    "0BSD",
    "CC0-1.0",
)
SOURCES = ("license-expression", "classifier", "license-text", "manual")
FIELDS = ("version", "license", "scope", "source")


class Confirmed(NamedTuple):
    """A licence confirmed by hand for exactly one release of a package."""

    version: str
    license: str
    evidence: str


# Releases whose PyPI metadata does not name the licence conclusively: a bare
# "BSD" classifier, a "Dual License" note, or a list of several licences. Each
# entry was confirmed against the files the release ships in its wheel (read
# with importlib.metadata from .venv). ``version`` pins the evidence: a version
# bump makes ``--update`` ask again instead of carrying an unverified value over.
MANUAL = {
    "amqp": Confirmed(
        "5.4.2",
        "BSD-3-Clause",
        "LICENSE: 'The BSD License (3 Clause, also known as the new BSD license)'",
    ),
    "billiard": Confirmed(
        "4.3.2",
        "BSD-3-Clause",
        "LICENSE.txt: three conditions including the non-endorsement clause",
    ),
    "vine": Confirmed(
        "5.1.0",
        "BSD-3-Clause",
        "LICENSE: 'The BSD License (3 Clause, also known as the new BSD license)'",
    ),
    "colorama": Confirmed(
        "0.4.6",
        "BSD-3-Clause",
        "LICENSE.txt: BSD 3-clause text including 'Neither the name of the copyright holders'",
    ),
    "cssselect2": Confirmed("0.10.1", "BSD-3-Clause", "LICENSE: headed 'BSD 3-Clause License'"),
    "prompt-toolkit": Confirmed(
        "3.0.53", "BSD-3-Clause", "LICENSE: BSD 3-clause text including the non-endorsement clause"
    ),
    "sqlparse": Confirmed(
        "0.6.1",
        "BSD-3-Clause",
        "LICENSE: BSD 3-clause text including 'Neither the name of the authors'",
    ),
    "tinycss2": Confirmed("1.5.1", "BSD-3-Clause", "LICENSE: headed 'BSD 3-Clause License'"),
    "webencodings": Confirmed("0.6.1", "BSD-3-Clause", "LICENSE: headed 'BSD 3-Clause License'"),
    "reportlab": Confirmed(
        "5.1.3",
        "BSD-3-Clause",
        "LICENSE: BSD 3-clause text including 'Neither the name of the company'",
    ),
    "python-dateutil": Confirmed(
        "2.9.0.post0",
        "Apache-2.0 OR BSD-3-Clause",
        "LICENSE: Apache-2.0 terms, then the BSD text that 'applies to all code, "
        "even that also covered by Apache 2.0'",
    ),
    "pypdfium2": Confirmed(
        "5.15.2",
        "Apache-2.0 OR BSD-3-Clause",
        "README and LICENSES/: bindings under Apache-2.0 / BSD-3-Clause; "
        "bundled PDFium libraries listed in BUILD_LICENSES/",
    ),
}


class LockError(Exception):
    """uv.lock is missing, unreadable or not in the expected shape."""


class FetchError(Exception):
    """PyPI could not be asked, or answered with something else."""


class NeedsManual(Exception):
    """The metadata does not name the licence conclusively; the message holds the evidence."""


class ExpressionError(ValueError):
    """A licence expression that does not follow the SPDX AND/OR grammar."""


# --------------------------------------------------------------------------- lock


def normalize_name(name: str) -> str:
    """PEP 503 form: PyPI answers for ``boolean-py`` with the name ``boolean.py``."""
    return re.sub(r"[-_.]+", "-", name).casefold()


class Lock(NamedTuple):
    packages: dict[str, str]  # name -> version, the root project excluded
    graph: dict[str, tuple[str, ...]]  # name -> names it pulls in at run time
    sha256: str


def read_lock(path: Path) -> Lock:
    """Parse ``uv.lock``: every version, the run-time dependency graph and the file hash.

    Environment markers and extras are dropped here on purpose: a dependency is
    an edge whatever platform or extra would activate it.
    """
    try:
        raw = path.read_bytes()
        entries = tomllib.loads(raw.decode("utf-8"))["package"]
        packages: dict[str, str] = {}
        graph: dict[str, tuple[str, ...]] = {}
        for entry in entries:
            name = entry["name"]
            if name in graph:
                raise LockError(
                    f"{path.name}: {name!r} appears twice; one version per name is required"
                )
            edges = [dependency["name"] for dependency in entry.get("dependencies", ())]
            for group in entry.get("optional-dependencies", {}).values():
                edges.extend(dependency["name"] for dependency in group)
            graph[name] = tuple(edges)
            if name != ROOT_PROJECT:
                packages[name] = entry["version"]
    except (KeyError, TypeError, ValueError) as error:
        raise LockError(f"{path.name} is not a readable lock file: {error!r}") from error
    return Lock(packages, graph, hashlib.sha256(raw).hexdigest())


def classify(lock: Lock) -> dict[str, str]:
    """Map every locked package to ``runtime`` or ``dev``.

    A package is ``runtime`` when the root project reaches it through the
    lock's ``dependencies`` and extra groups; everything else is ``dev``.
    Markers are ignored, so platform-only packages count as runtime: the set
    over-approximates what a production install contains, on purpose.
    """
    if ROOT_PROJECT not in lock.graph:
        raise LockError(f"{LOCK_FILE} has no root project {ROOT_PROJECT!r}")
    reachable: set[str] = set()
    pending = [ROOT_PROJECT]
    while pending:
        for name in lock.graph[pending.pop()]:
            if name not in reachable:
                reachable.add(name)
                if name in lock.graph:
                    pending.append(name)
    return {name: "runtime" if name in reachable else "dev" for name in lock.packages}


# ------------------------------------------------------------- expression validator

IDENTIFIER = re.compile(r"[A-Za-z0-9.+-]+")
EXPRESSION_WORD = re.compile(r"[()]|[^\s()]+")


class ExpressionParser:
    """Recursive descent over the SPDX boolean grammar, AND binding tighter than OR::

    expression := term { "OR" term }
    term       := factor { "AND" factor }
    factor     := identifier | "(" expression ")"
    """

    def __init__(self, expression: str) -> None:
        self.words = EXPRESSION_WORD.findall(expression)
        self.position = 0
        self.identifiers: set[str] = set()

    def peek(self) -> str | None:
        return self.words[self.position] if self.position < len(self.words) else None

    def parse(self) -> set[str]:
        self.expression()
        leftover = self.peek()
        if leftover is not None:
            raise ExpressionError(f"unexpected {leftover!r} after the licence expression")
        return self.identifiers

    def expression(self) -> None:
        self.term()
        while self.peek() == "OR":
            self.position += 1
            self.term()

    def term(self) -> None:
        self.factor()
        while self.peek() == "AND":
            self.position += 1
            self.factor()

    def factor(self) -> None:
        word = self.peek()
        if word == "(":
            self.position += 1
            self.expression()
            if self.peek() != ")":
                raise ExpressionError("missing ')' in the licence expression")
            self.position += 1
        elif word is None:
            raise ExpressionError("licence expression ends early")
        elif word in ("AND", "OR", ")"):
            raise ExpressionError(f"unexpected {word!r} in the licence expression")
        elif not IDENTIFIER.fullmatch(word):
            raise ExpressionError(f"malformed licence identifier {word!r}")
        else:
            self.identifiers.add(word)
            self.position += 1


def policy_problem(expression: str) -> str | None:
    """Why ``expression`` fails the licence policy, or ``None`` when it passes."""
    try:
        identifiers = ExpressionParser(expression).parse()
    except ExpressionError as error:
        return str(error)
    refused = sorted(name for name in identifiers if name not in ALLOW)
    return f"not on the allowlist: {', '.join(refused)}" if refused else None


# ------------------------------------------------------------------------ normaliser

# Trove classifiers that name exactly one licence. ``License :: OSI Approved ::
# BSD License`` is deliberately absent: it does not say whether the licence has
# two, three or four clauses, so it never settles the question on its own.
CLASSIFIER_LICENSES = {
    "License :: OSI Approved :: MIT License": "MIT",
    "License :: OSI Approved :: Apache Software License": "Apache-2.0",
    "License :: OSI Approved :: Mozilla Public License 2.0 (MPL 2.0)": "MPL-2.0",
    "License :: OSI Approved :: Python Software Foundation License": "PSF-2.0",
    "License :: OSI Approved :: zlib/libpng License": "Zlib",
    "License :: Public Domain": "CC0-1.0",
    "License :: CC0 1.0 Universal (CC0 1.0) Public Domain Dedication": "CC0-1.0",
}

# Words of a free-text value: letters, digits and the joiners that SPDX
# identifiers are made of. A word shaped like a versioned identifier
# (``GPL-3.0-only``, ``OFL-1.1``) that the tables below do not know is a second
# licence this tool cannot name.
TEXT_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9.+-]*")
SHAPED_LIKE_IDENTIFIER = re.compile(r"[a-z][a-z0-9.+-]*-[0-9][a-z0-9.+-]*")
LICENCE_FILE_STEMS = {"license", "licence"}  # e.g. LICENSE-2.0: a file name, not an identifier
AMBIGUOUS = "a licence named without enough detail"
UNKNOWN = "a licence this tool does not know"
# A copyleft, source-available or proprietary licence named without a version
# does not have the shape of an identifier. It must never hide behind a
# permissive licence that is named in the same text ("MIT AND GPL", "MIT, CDDL").
REFUSAL_PREFIXES = (
    "gpl",
    "agpl",
    "lgpl",
    "affero",
    "sspl",
    "busl",
    "proprietary",
    "commercial",
    "unlicensed",
    "cddl",
    "cecill",
    "eupl",
    "osl",
    "ms-rl",
    "ms-pl",
    "gfdl",
    "lppl",
    "sleepycat",
    "artistic",
    "commons",
    "sharealike",
    "noderivatives",
    "by-nc",
    "by-sa",
    "by-nd",
)
# ...and the same licences under names whose words give no such prefix.
REFUSAL_PHRASES = (
    ("eclipse", "public", "license"),
    ("common", "public", "license"),
    ("european", "union", "public"),
    ("server", "side", "public"),
    ("open", "software", "license"),
    ("business", "source"),
    ("free", "documentation", "license"),
    ("latex", "project", "public"),
    ("microsoft", "reciprocal"),
    ("microsoft", "public"),
)


def _phrase_table() -> dict[tuple[str, ...], str]:
    """Recognised licence names, as sequences of lower-cased words."""
    table: dict[tuple[str, ...], str] = {}
    for identifier in ALLOW:
        lowered = identifier.casefold()
        table[(lowered,)] = identifier
        table[tuple(lowered.split("-"))] = identifier
    table.update(
        {
            ("mit", "license"): "MIT",
            ("apache", "software", "license"): "Apache-2.0",
            ("apache", "license", "2.0"): "Apache-2.0",
            ("apache", "license", "v2.0"): "Apache-2.0",
            ("apache", "license", "version", "2.0"): "Apache-2.0",
            ("mozilla", "public", "license", "2.0"): "MPL-2.0",
            ("psfl",): "PSF-2.0",
            ("python", "software", "foundation", "license"): "PSF-2.0",
            ("isc", "license"): "ISC",
            ("zlib", "license"): "Zlib",
            ("public", "domain"): "CC0-1.0",
            ("cc0",): "CC0-1.0",
            ("new", "bsd"): "BSD-3-Clause",
            ("revised", "bsd"): "BSD-3-Clause",
            ("bsd", "3-clause"): "BSD-3-Clause",
            ("3-clause", "bsd"): "BSD-3-Clause",
            ("simplified", "bsd"): "BSD-2-Clause",
            ("bsd", "2-clause"): "BSD-2-Clause",
            ("2-clause", "bsd"): "BSD-2-Clause",
            ("bsd", "license"): AMBIGUOUS,
            ("bsd",): AMBIGUOUS,
            ("mit", "no", "attribution"): UNKNOWN,  # MIT-0 is a licence of its own
        }
    )
    return table


# Longest phrases first, so that "Apache License Version 2.0" wins over shorter names.
PHRASES = sorted(_phrase_table().items(), key=lambda item: -len(item[0]))


def license_from_classifiers(classifiers: list[str]) -> str | None:
    """Join the licence classifiers with OR, or ``None`` when one of them is not conclusive."""
    licences: list[str] = []
    for classifier in classifiers:
        if not classifier.startswith("License ::"):
            continue
        licence = CLASSIFIER_LICENSES.get(classifier)
        if licence is None:
            return None
        if licence not in licences:
            licences.append(licence)
    return " OR ".join(licences) or None


def license_from_text(text: str) -> str | None:
    """SPDX expression for a free-text ``License`` value, or ``None`` when in doubt.

    The value is accepted when it is a complete expression made of allowlisted
    licences, or when the words of the text name exactly one licence and no
    ambiguous or unknown one: "MIT", "New BSD" and a full Apache 2.0 text pass,
    "BSD", "Dual License" and "MIT OR GPL-3.0-only" do not.
    """
    if not text.strip():
        return None
    try:
        if not [name for name in ExpressionParser(text).parse() if name not in ALLOW]:
            return " ".join(text.split())
    except ExpressionError:
        pass
    words = TEXT_WORD.findall(text.casefold())
    if any(word.startswith(REFUSAL_PREFIXES) for word in words):
        return None
    for position in range(len(words)):
        for phrase in REFUSAL_PHRASES:
            if tuple(words[position : position + len(phrase)]) == phrase:
                return None
    found: list[str] = []
    position = 0
    while position < len(words):
        for phrase, licence in PHRASES:
            if tuple(words[position : position + len(phrase)]) == phrase:
                found.append(licence)
                position += len(phrase)
                break
        else:
            word = words[position]
            is_licence_file = word.split("-")[0] in LICENCE_FILE_STEMS
            if SHAPED_LIKE_IDENTIFIER.fullmatch(word) and not is_licence_file:
                found.append(UNKNOWN)
            position += 1
    if len(set(found)) == 1 and found[0] not in (AMBIGUOUS, UNKNOWN):
        return found[0]
    return None


class Licence(NamedTuple):
    expression: str
    source: str


def license_from_info(info: dict) -> Licence:
    """Derive the licence of one release from PyPI's ``info`` object.

    The sources are tried in order of reliability: PEP 639 expression, licence
    classifiers, free text. An inconclusive source is skipped, and when none is
    conclusive ``NeedsManual`` is raised carrying the values that were found.
    """
    expression = (info.get("license_expression") or "").strip()
    if expression:
        return Licence(expression, "license-expression")
    classifiers = info.get("classifiers") or []
    from_classifiers = license_from_classifiers(classifiers)
    if from_classifiers:
        return Licence(from_classifiers, "classifier")
    text = info.get("license") or ""
    from_text = license_from_text(text)
    if from_text:
        return Licence(from_text, "license-text")
    licence_classifiers = [item for item in classifiers if str(item).startswith("License ::")]
    raise NeedsManual(
        f"license_expression={expression!r}, license classifiers={licence_classifiers}, "
        f"license={text[:120]!r}"
    )


def resolve(name: str, version: str, info: dict) -> Licence:
    """The confirmed value for exactly this release, or what the metadata says."""
    confirmed = MANUAL.get(name)
    if confirmed is not None and confirmed.version == version:
        return Licence(confirmed.license, "manual")
    return license_from_info(info)


# ------------------------------------------------------------------------ PyPI access

MAX_PYPI_BYTES = 32 * 1024 * 1024  # a release description is far smaller


class _HttpsOnlyRedirect(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only to another HTTPS address; never a downgrade."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl).scheme != "https":
            raise FetchError(f"refusing a redirect that is not HTTPS: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_HttpsOnlyRedirect)


def fetch_pypi(name: str, version: str) -> dict:
    """``info`` of one release from PyPI's public JSON API (no authentication)."""
    url = PYPI_JSON.format(name=quote(name, safe=""), version=quote(version, safe=""))
    request = urllib.request.Request(
        url, headers={"Accept": "application/json", "User-Agent": USER_AGENT}
    )
    for attempt in range(1, FETCH_ATTEMPTS + 1):
        try:
            with _OPENER.open(request, timeout=FETCH_TIMEOUT) as response:
                body = response.read(MAX_PYPI_BYTES + 1)
            if len(body) > MAX_PYPI_BYTES:
                raise ValueError(f"a body larger than {MAX_PYPI_BYTES} bytes")
            info = json.loads(body)["info"]
        except urllib.error.HTTPError as error:
            if error.code == 404:
                raise FetchError(f"PyPI has no release {name} {version}") from error
            failure = f"HTTP {error.code}"
        except (
            urllib.error.URLError,
            http.client.HTTPException,
            OSError,
            ValueError,
            KeyError,
            TypeError,
        ) as error:  # resets, timeouts, a body that is not the expected JSON
            failure = str(error) or type(error).__name__
        else:
            break
        if attempt < FETCH_ATTEMPTS:
            time.sleep(attempt)
    else:
        raise FetchError(f"PyPI did not answer for {name} {version} ({failure})")
    if not isinstance(info, dict):
        raise FetchError(f"PyPI sent no release information for {name} {version}")
    answered = (normalize_name(str(info.get("name", ""))), info.get("version"))
    if answered != (normalize_name(name), version):
        release = f"{info.get('name')} {info.get('version')}"
        raise FetchError(f"PyPI answered for {release} instead of {name} {version}")
    return info


# ---------------------------------------------------------------------------- modes


def table_line(name: str, entry: dict[str, str], widths: dict[str, int]) -> str:
    return (
        f"{entry['scope']:<8}{name:<{widths['name']}}  {entry['version']:<{widths['version']}}  "
        f"{entry['license']:<{widths['license']}}  {entry['source']}"
    )


def column_widths(lock: Lock, entries: dict[str, dict[str, str]]) -> dict[str, int]:
    return {
        "name": max((len(name) for name in lock.packages), default=1),
        "version": max((len(version) for version in lock.packages.values()), default=1),
        "license": max([20, *(len(entry["license"]) for entry in entries.values())]),
    }


def update(root: Path, fetch: Callable[[str, str], dict] | None = None) -> int:
    """Maintainer mode: look every locked release up and rewrite the record."""
    fetch = fetch or fetch_pypi
    lock = read_lock(root / LOCK_FILE)
    scopes = classify(lock)
    entries: dict[str, dict[str, str]] = {}
    problems: dict[str, str] = {}
    needs_manual: list[str] = []
    print(f"looking up {len(lock.packages)} releases on PyPI ", end="", flush=True)
    for name in sorted(lock.packages):
        version = lock.packages[name]
        print(".", end="", flush=True)
        try:
            licence = resolve(name, version, fetch(name, version))
        except NeedsManual as inconclusive:
            confirmed = MANUAL.get(name)
            hint = (
                f" (MANUAL confirms {confirmed.version} only; confirm {version} and update it)"
                if confirmed
                else ""
            )
            needs_manual.append(f"{name} {version}: {inconclusive}{hint}")
            continue
        entries[name] = {
            "version": version,
            "license": licence.expression,
            "scope": scopes[name],
            "source": licence.source,
        }
        problem = policy_problem(licence.expression)
        if problem:
            problems[name] = problem
    print()
    widths = column_widths(lock, entries)
    for name in sorted(entries):
        line = table_line(name, entries[name], widths)
        print(line + (f"  NOT ALLOWED: {problems[name]}" if name in problems else ""))
    for name in sorted(set(MANUAL) - set(lock.packages)):
        print(f"note: the MANUAL entry for {name!r} is no longer locked and can be removed")
    if needs_manual:
        for item in needs_manual:
            print(f"NEEDS MANUAL CONFIRMATION: {item}")
        print(
            f"{len(needs_manual)} package(s) need manual confirmation; nothing was written. "
            "Check the licence file of that exact release and add the result to MANUAL in "
            "tools/check_licenses.py."
        )
        return 1
    record = {
        "schema": SCHEMA,
        "lock_sha256": lock.sha256,
        "generated_from": GENERATED_FROM,
        "policy": {"allow": list(ALLOW)},
        "packages": entries,
    }
    record_path = root / RECORD_FILE
    record_path.parent.mkdir(parents=True, exist_ok=True)
    record_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")
    runtime = sum(entry["scope"] == "runtime" for entry in entries.values())
    print(
        f"wrote {RECORD_FILE}: {len(entries)} packages, {runtime} runtime, "
        f"{len(entries) - runtime} dev, "
        + (f"{len(problems)} not allowed by the policy" if problems else "all licences allowed")
    )
    return 1 if problems else 0


def check(root: Path) -> int:
    """Offline mode (CI): compare ``uv.lock`` with the stored record."""
    lock = read_lock(root / LOCK_FILE)
    try:
        record = json.loads((root / RECORD_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(f"FAIL: cannot read {RECORD_FILE} ({error})")
        print('Fix: run "python tools/check_licenses.py --update"')
        return 1
    problems: list[str] = []
    if not isinstance(record, dict):
        print(f"FAIL: {RECORD_FILE} is not a JSON object")
        return 1
    if record.get("schema") != SCHEMA:
        problems.append(f"{RECORD_FILE}: schema is {record.get('schema')!r}, expected {SCHEMA}")
    policy = record.get("policy")
    allow = policy.get("allow") if isinstance(policy, dict) else None
    if allow != list(ALLOW):
        problems.append(
            f"{RECORD_FILE}: policy.allow differs from ALLOW in tools/check_licenses.py"
        )
    if record.get("lock_sha256") != lock.sha256:
        problems.append(
            f"stale record: {RECORD_FILE} was generated for another {LOCK_FILE} "
            f"(recorded {record.get('lock_sha256')}, found {lock.sha256}); "
            'run "python tools/check_licenses.py --update" and commit the result'
        )
    raw_entries = record.get("packages")
    if not isinstance(raw_entries, dict):
        problems.append(f"{RECORD_FILE}: 'packages' must be an object keyed by package name")
        raw_entries = {}
    entries: dict[str, dict[str, str]] = {}
    for name, entry in raw_entries.items():
        if isinstance(entry, dict) and all(isinstance(entry.get(field), str) for field in FIELDS):
            entries[name] = entry
        else:
            problems.append(f"{RECORD_FILE}: malformed entry for {name!r}")
    scopes = classify(lock)
    for name, version in sorted(lock.packages.items()):
        if name not in entries:
            problems.append(f"locked but not recorded: {name} {version}")
        elif entries[name]["version"] != version:
            problems.append(
                f"version differs: {name} is locked at {version}, "
                f"recorded at {entries[name]['version']!r}"
            )
    for name in sorted(entries):
        if name not in lock.packages:
            problems.append(f"recorded but no longer locked: {name}")
    for name, entry in sorted(entries.items()):
        if name not in lock.packages:
            continue
        problem = policy_problem(entry["license"])
        if problem:
            problems.append(
                f"licence not allowed: {name} {entry['version']}: {entry['license']!r} ({problem})"
            )
        elif entry["scope"] != scopes[name]:
            problems.append(
                f"scope differs from the lock: {name} is recorded as {entry['scope']}, "
                f"the lock makes it {scopes[name]}"
            )
        elif entry["source"] not in SOURCES:
            problems.append(f"{RECORD_FILE}: {name} has the unknown source {entry['source']!r}")
    for problem in problems:
        print(f"FAIL: {problem}")
    if problems:
        print(f"licence check: FAIL ({len(problems)} problem(s))")
        return 1
    widths = column_widths(lock, entries)
    for name in sorted(entries):
        print(table_line(name, entries[name], widths))
    runtime = sum(entry["scope"] == "runtime" for entry in entries.values())
    print(
        f"{len(entries)} packages, {runtime} runtime, {len(entries) - runtime} dev, "
        "all licences allowed"
    )
    return 0


def main(argv: list[str] | None = None, root: Path = REPO_ROOT) -> int:
    parser = argparse.ArgumentParser(
        description="Verify the licences of the packages locked in uv.lock (standard library only)."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--update",
        action="store_true",
        help="maintainer mode with network: look every locked release up on PyPI and rewrite "
        f"{RECORD_FILE}",
    )
    mode.add_argument(
        "--check",
        action="store_true",
        help="offline mode (default): compare uv.lock with the stored record and the allowlist",
    )
    arguments = parser.parse_args(argv)
    # PyPI metadata may contain any character; a console that cannot encode one must not
    # abort the run, so such characters are escaped instead.
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(errors="backslashreplace")
    try:
        return update(root) if arguments.update else check(root)
    except (LockError, FetchError, OSError) as error:
        print(f"FAIL: {error}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
