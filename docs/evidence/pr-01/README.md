# PR-01 evidence

Commands run on the development machine (Windows x64) on 2026-12-05/06 against
the private PostgreSQL cluster, unless marked "CI". Paths are abbreviated.
Nothing here contains secrets, server addresses or personal paths.

## 1. Environment

```
uv 0.13.8; CPython 3.12.16; PostgreSQL 16.16 (private cluster, ADR-0025)
$ uv lock                           → Resolved 92 packages (exit 0)
$ uv sync --locked                  → exit 0 (91 third-party packages and the project)
$ python tools/check_licenses.py    → 91 packages, 53 runtime, 38 dev, all licences
                                      allowed (exit 0)
$ python tools/check_pins.py        → pins: OK (4 images, 4 actions, all as recorded
                                      in docs/image-pins.json) (exit 0)
```

## 2. Application

```
$ python manage.py check                                   → no issues (exit 0)
$ python manage.py makemigrations --check --dry-run        → No changes detected (exit 0)
$ python manage.py migrate --noinput                       → auth 0001…0012, accounts 0001,
                                                             sessions 0001 applied (exit 0)
$ python manage.py check --deploy   (production profile, ephemeral key for that process,
                                     HTTPS origin, redirect on)
  → 1 warning, expected here: W021 (HSTS preload stays off until the hostname is
    final, PR-35); every other deployment check passes
$ python tools/make_env.py          → ".env written; generated: DJANGO_SECRET_KEY,
                                       POSTGRES_PASSWORD" and "Private storage directory
                                       created" (git-ignored; values not printed)
$ python tools/fetch_fonts.py       → 10 of 10 files fetched, each matching its pinned
                                       SHA-256 (exit 0); --verify-only → 10 OK
$ python tools/pg_cluster.py init / status
  → "status: running … port: 5433 … PostgreSQL version: 16.16" (exit 0)
```

The start-up validation was seen refusing to start during development: the test
profile first used a short signing value and Django stopped with a message
naming `DJANGO_SECRET_KEY` before the test profile was changed to an ephemeral
random key.

## 3. Tests and checks

```
$ python -m coverage run -m pytest && python -m coverage report
  → 386 passed, 5 skipped in 254.74 s (exit 0); coverage of travelbook/ 91 %
    (422 statements, 37 not executed: the local profile, which runs in child
    processes, and the error branches of the value readers). The five skips are
    properties of other systems: POSIX file modes (three tests) and a symbolic
    link, which CI runs on Linux, and a cluster in a directory with non-ASCII
    letters, which the tools refuse on Windows before anything is done.
$ python -m ruff check .            → All checks passed (exit 0)
$ python -m ruff format --check .   → 93 files already formatted (exit 0)
$ python -m bandit --quiet --severity-level medium --recursive travelbook tools
    --config pyproject.toml         → No issues identified (exit 0), no suppressed line;
                                      five low findings kept and not waived (subprocess
                                      with an argument list, no shell)
$ uv export … | python -m pip_audit --disable-pip --requirement …
  → No known vulnerabilities found (91 locked packages, runtime and development)
$ python -I tools/test_check_engineering_kit.py   → 35 tests OK (exit 0)
$ python -I tools/check_engineering_kit.py .      → PASS (103 files hygiene-scanned,
                                                     exit 0)
$ gitleaks dir . --redact           → no finding in any file of the repository; the
                                      only findings are in the untracked .venv
                                      (third-party packages) and in the git-ignored
                                      local .env (its two generated values)
```

The first run of the new tests failed with 21 real findings, fixed before the
push; the notable ones:

* the import-rule checker classified the project's own files (`urls.py`,
  `celery.py`) as domain modules and reported them as violations;
* readiness tests had no database access and reported the database as down;
* the engineering-kit checker rejected a throw-away PostgreSQL password in the
  CI workflow as a "named credential": the service container now uses trust
  authentication on loopback and the workflow has no credential at all;
* the private-cluster tests failed under machine load at a 30 s readiness wait:
  the tests now allow 120 s for a cold start, and the tool's own default is
  unchanged.

## 4. Reproduction

```
uv sync --locked
python tools/pg_cluster.py init      # or: DATABASE_URL pointing at any PostgreSQL
python -m pytest                     # full suite, about 4 minutes on this machine
python -m ruff check . && python -m ruff format --check .
python tools/check_licenses.py && python tools/check_pins.py
```

## 5. CI

A commit cannot contain the result of its own CI run. The run of this pull
request (six jobs: `engineering-kit`, `secret-scan`, `lint`, `security`,
`test`, `docker`) is linked in the pull-request description; its result and the
squash commit are recorded in `PROGRESS.md` with the next pull request. The
`docker` job is the first execution of the image and the Compose stack: Docker
is not installed on the development machine (ADR-0013).

## 6. Independent review

Two read-only passes made by the project's reviewer definition (the
`code-reviewer` subagent: Read, Grep and Glob only), one per half of the change.
Nothing was executed by a reviewer; what could be reproduced on the development
machine was reproduced before it was fixed.

**First pass** (application, infrastructure and the tools that existed at the
time): verdict "ready after fixes". Medium, all fixed: the Compose probes were
answered with an HTTPS redirect; `env_file` overrode the font root of the image
and passed development variables into production containers; stop grace periods
shorter than the graceful timeouts; the import-rule test too weak; non-finite
budgets; `uv sync --frozen` not detecting a stale lock. Low, all addressed:
wildcard and leading-dot hosts, `.env` read by every profile, relative paths
taken from the working directory, service ports published on all interfaces,
probe bodies not asserted, hygiene scan scope, Bandit on tools, `.dockerignore`
as an allowlist, and others.

**Second pass**, after those fixes, on the whole change.

Tools — verdict "ready after fixes":

| Finding | Reproduction | Fix |
|---|---|---|
| H1 `check_pins` accepted a pin that occurred anywhere in a file | scratch copy with the digest dropped from the second `FROM`: caught at `Dockerfile:26` after the fix; an added unpinned image caught at once | every `FROM`, `COPY --from`, `RUN --mount=from=` and `image:` occurrence must carry exactly the recorded pin; images built from a variable refused; every workflow file scanned; 29 tests |
| M1 a stale `postmaster.pid` could make `stop` signal another process | real test with a live foreign process named in the file: file removed, process alive, server starts again | the process is identified by its command line before any signal; a stale file is removed, an unreadable one stops the command |
| M2 redirects off HTTPS were followed | test of a 302 to `http://` | HTTPS-only opener; the Bandit waiver is gone (no suppressed line remains) |
| M3 the pipe property and the environment scrub were untested | — | `start` through pipes; `PG*` variables dropped, client encoding UTF-8 |
| L1 licence free text with gaps | traced | more refused names and phrases, with tests |
| L2–L7 | — | variable name in either case; statement and client settings of psql; `.env` written in one step and keeping added variables, with tests; hygiene rule boundary tests; all workflow files; harness cleanup and time limits |

Application and infrastructure — verdict "ready after fixes":

| Finding | Reproduction | Fix |
|---|---|---|
| F1 `.dockerignore` took every file of `tools/` into the image | traced from Docker's matching rules; asserted in CI from now on | the directory's other content is excluded again; the `docker` job asserts `/app` |
| F2 readiness unbounded for the query, probe client shorter than the checks | measured: a new local connection takes 1.2–2.7 s on this machine; against an address that never answers 2.0 s per timeout | a connection of its own with the application's connect timeout and a 2 s statement timeout; one broker attempt; probe returns within 10 s; Compose waits 15 s; a hermetic test with services that hang |
| F3 import test: module alias re-export, loader imported from its parent, `models` as a package | unit tests on synthetic imports | all closed; the remaining limits are written down (ADR-0024) |
| F4 signing key: the local key passed, a repeated pattern passed | rule tests | refused outside debug; key file written 0600 |
| F5 budget: no development cap outside production, exponent notation, wrong example | rule tests | `DEV_TOTAL_BUDGET_USD` required for a paid mode outside production; plain decimals; example corrected |
| F6 Compose health check with a public host; a host with a port never matches | traced | `127.0.0.1` always allowed; ports and bare IPv6 refused |
| F7 entry points fell back to the debug profile; CI management commands ran under it | subprocess tests | WSGI and Celery default to production; the test job names its profile |
| F8 records stronger than the code | — | re-synced: waiver, package count, model file, reconciler, health checks, stop grace |
| F9 `/readyz` answered 503 out of the box | seen | `make_env.py` creates the private storage directory |
| F10 `PROGRESS.md` described PR-00 | — | rewritten |
| F11 readiness tests reached the network | — | the test profile names no broker |

Found while reproducing L3, and fixed with it: on this Windows machine
(code page 1251) PostgreSQL 16 created a differently spelled directory for a
data directory with a Latin-1 letter, and a server started in a Cyrillic
directory reported `.../-` as its data directory and wrote `postmaster.pid` in
the code page. The tool stopped only its own server and failed; every command
now refuses such a directory before anything is done, and a test on Linux
checks that a cluster in a directory with non-ASCII letters works there.

Not verified on the development machine: the POSIX branch of the process
identity (CI runs it), and the image and the Compose stack (the CI `docker`
job).
