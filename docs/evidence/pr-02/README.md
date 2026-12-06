# PR-02 evidence

Commands run on the development machine (Windows x64) on 2026-12-06 against
the private PostgreSQL cluster, unless marked "CI". Paths are abbreviated.
Nothing here contains secrets, server addresses, invitation codes or personal
paths.

## 1. Environment

No dependency changed in this pull request.

```
$ uv sync --locked                    → exit 0 (the lock of PR-01: 91 packages, 54 runtime, 37 dev)
$ python tools/check_licenses.py      → 91 packages, 54 runtime, 37 dev, all licences
                                      allowed (exit 0)
$ python tools/check_pins.py          → pins: OK (4 images, 4 actions) (exit 0)
$ uv export … | python -m pip_audit --disable-pip --requirement …
                                      → No known vulnerabilities found (exit 0)
```

## 2. Application

```
$ python manage.py check                                   → no issues (exit 0)
$ python manage.py makemigrations --check --dry-run        → No changes detected (exit 0)
$ python manage.py migrate --noinput                       → on the database left by PR-01:
                                                             accounts.0002_invite OK, trips.0001_initial OK
                                                             (exit 0)
$ python manage.py migrate trips zero --noinput            → Unapplying trips.0001_initial... OK (exit 0)
$ python manage.py migrate accounts 0001 --noinput         → Unapplying accounts.0002_invite... OK (exit 0)
$ python manage.py migrate --noinput                       → both applied again (exit 0): the rollback
                                                             works, and so does the way forward from it
$ python manage.py createinvite --days 0                   → "CommandError: an invitation needs a positive
                                                             number of days" (exit 1)
$ python manage.py createinvite                            → exit 0; one line of 43 url-safe characters on
  (sign-up open, as on a development machine)                standard output — held in a variable, never
                                                             printed — and on standard error: "Note: sign-up
                                                             is open in this profile; the code is not
                                                             needed here."
$ SIGNUP_MODE=invite python manage.py createinvite         → exit 0; nothing on standard error
$ python manage.py shell (the record was read)             → the invitations, stored as SHA-256 digests;
                                                             removed again (0 left)
```

**A real server with the production settings**: `manage.py runserver
127.0.0.1:8765 --noreload` after `collectstatic --noinput --clear`, with
`DJANGO_SETTINGS_MODULE=travelbook.settings.production`, an ephemeral signing
key, `ALLOWED_HOSTS=127.0.0.1,localhost` and `SECURE_SSL_REDIRECT=false`
(debug off; the Compose stack of CI keeps the redirect and shows the probes
only).

```
/                          → 302 text/html → /trips/
/accounts/login/           → 200 text/html; <title>Sign in · TravelBook</title>; a CSRF token in the form
/accounts/signup/          → 200 text/html
/trips/                    → 302 → /accounts/login/?next=/trips/      (a visitor without a session)
/static/web/screen.css     → 200 text/css; X-Content-Type-Options: nosniff; Cache-Control: max-age=60, public
/nowhere                   → 404 text/html
/api/v1/trips              → 401 application/json
/trips/<uuid>/files/<uuid>/pdf/<uuid>.pdf
                           → 404 text/html (no redirect: a link to a private file tells nothing)
POST /accounts/signup/ without the CSRF token → 403
```

**The invitation gate of the stack** is asserted by the `docker` job in CI
(section 5). The program of that step was run on the development machine
first, word for word, through `manage.py shell --command`, with the gate
closed and inside a transaction that was rolled back afterwards: "no account
without an invitation; one with it"; one account and one invitation inside
the transaction, none after the rollback.

## 3. Tests and checks

```
$ python -m coverage run -m pytest && python -m coverage report
  → 559 passed, 9 skipped in 456.36 s (exit 0), no warning; coverage of
    travelbook/ 94 % (1104 statements, 63 not executed). The nine skips are
    the five of PR-01 (named in its evidence) and four storage tests that
    need POSIX file modes or a symbolic link, which this Windows machine does
    not give; CI runs on Linux.
    New in this pull request, by module: accounts and the gate 29, trips and
    their services 45, storage 39, the API 28, the pages 26, the route table
    1; two tests of the settings profile were added and one of PR-01 was
    replaced (section 6).
$ python -m ruff check .            → All checks passed (exit 0)
$ python -m ruff format --check .   → 120 files already formatted (exit 0)
$ python -m bandit --quiet --severity-level medium --recursive travelbook tools
  --config pyproject.toml            → no finding (exit 0)
$ python -I tools/test_check_engineering_kit.py   → 35 tests OK (exit 0)
$ python -I tools/check_engineering_kit.py .      → PASS (130 files hygiene-scanned, exit 0)
$ gitleaks protect --staged --redact              → see the pull-request description (run before the
                                                    commit; a commit cannot hold its own result)
```

Three full runs were made before the last code change while other commands
ran at the same time; each had one failure that the load explains and that
the last change removes (section 6, point 4): the connection of the readiness
probe to the database did not succeed in 5 seconds (once), and at the end of
each of the three the test database was left behind because the
administrative connection did not succeed in time. The run above was made
with nothing else running and is the one recorded.

### What the tests show, by acceptance criterion

| Criterion of the card | Where |
|---|---|
| Two users cannot reach the trip or the file of the other | `test_trips_services.py` (a foreign, deleted or unknown trip is one answer; the list holds the caller's trips alone; one query for the list and one for the detail), `test_api_trips.py` (identical 404 bodies for a foreign, a missing and a malformed id), `test_web_pages.py` (a 404 page that shows nothing of the trip; the file answered with 404 to another account, to a visitor without a session and for an absent file, with the owner's answer asserted separately) |
| CSRF check | pages posted with a client that enforces the check: sign-up and trip creation without a token are refused and leave nothing (403); the API answers 403 `csrf_failed` in the error shape; the token is read from the form or the cookie as a browser sends it |
| An account is made without default credentials | the service creates an account only with a passphrase of the person's choice that passes the four validators; a weak one, a taken name and a malformed address are refused by field; signing in rotates the session key; no fixture and no command makes an account with a known passphrase |
| Private paths are not public (AC02) | no route serves the storage: four prefixes answer 404; the file route checks the owner and the namespace of the trip; a key of another trip, a traversal and seven other malformed keys are 404; a test walks every route of the root configuration with seven methods as a visitor without a session and gets a successful answer from the account pages and the probes alone |
| Invitation gate for the public deployment | `SIGNUP_MODE` is validated at start-up (the production profile refuses any other mode than `invite`); the code is stored as a hash, works once, expires, and is redeemed under a row lock: one forced-order test watches the second session wait on a lock of the database (`pg_stat_activity`) and find the invitation spent; two threads with one code make one account; the command prints the code once |
| One error shape, nothing internal in an answer | 401 for a request without a session, 400 for anything that is not a JSON object, 404 and 405 with `Allow`, the CSRF failure, an unexpected failure as 500 through the real handler with a message that names nothing — while the log receives the traceback; the same handlers answer HTML outside `/api/` |

### Tests that were checked for teeth

* **Invitation lock.** With `select_for_update()` removed from the service,
  the forced-order test fails: `{'user': <User: second>}`, an account made
  with a spent invitation. The test with two threads passed against the same
  weakened service on this machine, where a new connection takes seconds and
  the two threads therefore ran seconds apart (section 7): the forced-order
  test is the one that holds.
* **Error page without the database.** With the session block restored in
  `500.html`, the test in which no session can be read fails: the page of the
  error itself raised.
* **The log.** The configuration of the settings is applied in a test the
  way Django applies it at start-up, with its console handler writing into a
  string: a 404 leaves the string empty, a failed readiness probe writes its
  reason and no error line, a 500 writes its traceback.

## 4. Reproduction

```
uv sync --locked
python tools/pg_cluster.py init      # or: DATABASE_URL pointing at any PostgreSQL
python manage.py migrate
python -m pytest                     # full suite, about 7.5 minutes on this machine
python -m ruff check . && python -m ruff format --check .
python tools/check_licenses.py && python tools/check_pins.py
python manage.py makemigrations --check --dry-run
```

Run nothing else against the database while the suite runs: a thread, the
readiness probe and the removal of the test database each open a connection
of their own, and on this machine that takes seconds.

## 5. CI

A commit cannot contain the result of its own CI run. The run of this pull
request (six jobs) is linked in the pull-request description; its result and
the squash commit are recorded in `PROGRESS.md` with the next pull request.

Two assertions were added to the `docker` job for what this pull request
promises in a deployed configuration (ADR-0023):

* the image holds what a page needs besides Python — a template, the
  stylesheet, a migration — so that a change of the allowlist cannot drop
  them silently;
* in the stack, with the production settings, `sign_up` makes no account
  without an invitation and one with the code of `createinvite`; the code is
  used at once and not printed.

## 6. What was found and changed while making this pull request

1. **A 500 told the operator nothing.** The settings had no log
   configuration. Outside debug mode Django's default writes the exception
   of a request to the administrators by mail, of which there are none. The
   page that says nothing to the person would have said nothing to the
   operator either. `LOGGING` now puts one handler on the standard error
   stream in every profile (ADR-0030).
2. **The readiness probe was logged as an error.** Django writes every
   answer of 500 and above as an error; the probe answers 503 for as long as
   a dependency is down and writes its reason itself. One filter keeps that
   line out (`core.log`), and nothing else.
3. **A test of PR-01 no longer described the project**: "no product route
   exists yet" (the root answered 404). It is replaced by a test that walks
   the whole route table, read from the root configuration, with seven
   methods, as a visitor without a session.
4. **A connection on this machine takes seconds.** Measured: the TCP
   handshake with the private cluster takes 16 ms and the first answer of
   the server comes after 1.5 to 2.7 s, later than 5 s right after the tests
   of the cluster tool; the cause was not found (starting a process takes
   0.1 s here, a connection refused on an IPv6 loopback port takes 2 s). The
   test profile now gives a connection at least 30 seconds (ADR-0031). With
   the server's 5 seconds, three things failed from time to time: the
   connection of a thread, the connection of the readiness probe in a test
   that needs the real database, and the removal of the test database at the
   end of a run.
5. **The error pages read the session.** They share the layout of the other
   pages, whose header asks who is signed in. With the database down, that
   question fails and takes the page of the 500 with it. The error pages now
   leave that block out: they read nothing from the database (asserted with
   zero queries) and are the same for everybody.
6. **Mistakes of the forced-order test itself**, none of the service: the
   settings of the closed gate were restored while the second sign-up was
   still connecting (it then ran with the gate open); the lock was looked up
   from inside the open transaction, where `pg_stat_activity` lists no
   session that started later; and the context manager of a psycopg
   connection closes nothing.
7. **`response.close()` in a test** sends `request_finished` and closes the
   connection of the test. Django's own test client disconnects the receiver
   of that signal before it closes a response. No test calls it.
8. **The pin checker** reads a line that starts with `from` in a workflow
   file as an image reference; the program of the new CI step loads its
   modules by name for that reason.

## 7. Not verified on the development machine

* The image and the Compose stack, including the new step of the `docker`
  job (CI).
* The POSIX file modes and the symbolic link of the storage (skipped here,
  run by CI).
* The test with two threads as a real race: on this machine the two
  connections take seconds, so the threads ran seconds apart. On the CI
  runner they start together.
