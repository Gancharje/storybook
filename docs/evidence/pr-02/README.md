# PR-02 evidence

Commands run on the development machine (Windows x64) on 2026-12-06 against
the private PostgreSQL cluster, unless marked "CI". Paths are abbreviated.
Nothing here contains secrets, server addresses, invitation codes or personal
paths.

The numbers below are of the final state of this pull request: the first
commit, then the fixes of the independent review (section 8) and the tests
that the report of coverage asked for (section 9).

## 1. Environment

No dependency changed in this pull request.

```
$ uv sync --locked                    → exit 0 (the lock of PR-01: 91 packages, 54 runtime, 37 dev)
$ python tools/check_licenses.py      → 91 packages, 54 runtime, 37 dev, all licences
                                      allowed (exit 0)
$ python tools/check_pins.py          → pins: OK (4 images, 4 actions) (exit 0)
$ uv export --frozen … | python -m pip_audit --disable-pip --requirement …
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

The migrations and the command were not changed by the review; the commands
above were run on the first commit and not repeated.

**A real server with the production settings**, run again on the final code:
`manage.py runserver 127.0.0.1:8765 --noreload` after `collectstatic
--noinput --clear`, with `DJANGO_SETTINGS_MODULE=travelbook.settings.production`,
a signing key made for the run, `ALLOWED_HOSTS=127.0.0.1,localhost` and
`SECURE_SSL_REDIRECT=false` (debug off; the Compose stack of CI keeps the
redirect and shows the probes only).

```
/                          → 302 text/html → /trips/
/accounts/login/           → 200 text/html; <title>Sign in · TravelBook</title>; a CSRF token in the form;
                             Cache-Control: max-age=0, no-cache, no-store, must-revalidate, private;
                             X-Frame-Options: DENY; X-Content-Type-Options: nosniff;
                             the CSRF cookie: Secure; SameSite=Lax
/accounts/signup/          → 200 text/html; the same Cache-Control
/trips/                    → 302 → /accounts/login/?next=/trips/      (a visitor without a session)
/static/web/screen.css     → 200 text/css; X-Content-Type-Options: nosniff; Cache-Control: max-age=60, public
/nowhere                   → 404 text/html
/api/v1/trips              → 401 application/json
/trips/<uuid>/files/<uuid>/pdf/<uuid>.pdf
                           → 404 text/html, by GET and by HEAD alike (no redirect: a link to a private
                             file tells nothing)
POST, PUT, PATCH, DELETE on that path, with a valid CSRF token
                           → 405; Allow: GET, HEAD
POST /api/v1/trips, JSON, without the CSRF token
                           → 403 application/json (csrf_failed)
POST /accounts/signup/ without the CSRF token           → 403
Host: elsewhere.example    → 400 application/json under /api/, 400 text/html elsewhere;
                             the page does not repeat the host
POST /accounts/login/ with a token cookie and a body of 3 MB
                           → 400 text/html: "The request could not be read"
```

Without a CSRF cookie a state change is refused as 403 before its body is
read, a body over the limit included; that is the order of Django's
middleware and is not changed here. With no session, `/api/v1/trips` answers
401 before it reads a body.

**The log of that run.** The development server prints a request line of its
own for every answer; the log configuration of the application wrote the
lines below and no others — one line each, without a traceback. A 302, a 200,
a 404, a 401 and a 405 wrote nothing.

```
WARNING django.security.csrf: Forbidden (CSRF cookie not set.): /accounts/signup/
ERROR django.security.DisallowedHost: Invalid HTTP_HOST header: 'elsewhere.example'. You may need to add 'elsewhere.example' to ALLOWED_HOSTS.
ERROR django.security.RequestDataTooBig: Request body exceeded settings.DATA_UPLOAD_MAX_MEMORY_SIZE.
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
  → 618 passed, 9 skipped in 468.34 s (exit 0), no warning; coverage of
    travelbook/ 96 % (1145 statements, 41 not executed). The nine skips are
    the five of PR-01 (named in its evidence) and four storage tests that
    need POSIX file modes or a symbolic link, which this Windows machine does
    not give; CI runs on Linux.
    Collected, by module: accounts 3; accounts and the invitation gate 38;
    the API 39; architecture 48; Celery 7; the shared core (the error shape,
    the clock) 16; the probes 19; migrations 3; the settings 123; storage 43;
    the route table 2; trips and their services 49; the pages 34; the tools
    203. PR-01 had 386 passed and 5 skipped.
$ python -m ruff check .            → All checks passed (exit 0)
$ python -m ruff format --check .   → 122 files already formatted (exit 0)
$ python -m bandit --quiet --severity-level medium --recursive travelbook tools
  --config pyproject.toml            → no finding (exit 0)
$ python -I tools/test_check_engineering_kit.py   → 35 tests OK (exit 0)
$ python -I tools/check_engineering_kit.py .      → PASS (132 files hygiene-scanned, exit 0)
$ gitleaks protect --staged --redact              → see the pull-request description (run before the
                                                    commit; a commit cannot hold its own result)
```

The suite was run in full three times for this pull request, each time with
nothing else running:

| State of the code | Result |
|---|---|
| the first commit `7e423e9` | 559 passed, 9 skipped in 456.36 s; coverage 94 % (1104 statements, 63 not executed) |
| after the fixes of the review | 589 passed, 9 skipped in 454.02 s; coverage 94 % (1137 statements, 63 not executed) |
| final (after section 9) | 618 passed, 9 skipped in 468.34 s; coverage 96 % |

Earlier in the day three runs were made while other commands ran at the same
time; each had one failure that the load explains and that the last change
removes (section 6, point 4): the connection of the readiness probe to the
database did not succeed in 5 seconds (once), and at the end of each of the
three the test database was left behind because the administrative connection
did not succeed in time. None of the runs above had either.

**Not executed under coverage (41 lines), and why.**

* The local profile (`settings/local.py`), the lines of `settings/base.py`
  that read the `.env` file of that profile and that refuse a malformed
  number or amount, and the line `apps.py` raises on an invalid
  configuration. They are exercised by tests that start a real process
  (`tests/test_settings.py`: a malformed number, a budget that is not a
  finite plain decimal, an `.env` file); coverage does not follow a
  subprocess.
* `core/storage.py:173` and `trips/services.py:165`: a link inside the tree
  that leads out of it. The tests need a symbolic link and are skipped here;
  CI runs them.
* `__str__` of `Trip` and of `Revision`, `__repr__` of `LocalStorage`:
  representations, no decision in them.

### What the tests show, by acceptance criterion

| Criterion of the card | Where |
|---|---|
| Two users cannot reach the trip or the file of the other | `test_trips_services.py` (a foreign, deleted or unknown trip is one answer; the list holds the caller's trips alone, newest first and by primary key when two were changed at the same instant — asserted on the result and on the query; one query for the list and one for the detail), `test_api_trips.py` (identical 404 bodies for a foreign, a missing and a malformed id), `test_web_pages.py` (a 404 page that shows nothing of the trip; the file answered with 404 to another account, to a visitor without a session and for an absent file, with the owner's answer asserted separately) |
| CSRF check | pages posted with a client that enforces the check: sign-up and trip creation without a token are refused and leave nothing (403); the API answers 403 `csrf_failed` in the error shape; the token is read from the form or the cookie as a browser sends it; a page refused with 403 is not the page of a failed CSRF check |
| An account is made without default credentials | the service creates an account only with a passphrase of the person's choice that passes the four validators — run with the name and the address of the account, so that a passphrase similar to either is refused and one that merely contains a short name is accepted; a weak one, a taken name and a malformed address are refused by field; spaces belong to the passphrase as typed, at sign-up and at sign-in; signing in and signing up rotate the session key; the sign-up page is not kept by a cache and shows no passphrase back; a source test states that `accounts/services.py` is the only code of the application that asks the user model for an account |
| Private paths are not public (AC02) | no route serves the storage: four prefixes answer 404; the file route checks the owner and the namespace of the trip; a key of another trip, a traversal and seven other malformed keys are 404; the file route answers GET and HEAD only — four other methods, with a valid token, are 405 with `Allow: GET, HEAD`; a test walks every route of the root configuration with seven methods as a visitor without a session and gets a successful answer from the account pages and the probes alone; a second test names every route, so that one is added on purpose |
| Invitation gate for the public deployment | `SIGNUP_MODE` is validated at start-up (the production profile refuses any other mode than `invite`, whatever the environment says; `INVITE_VALID_DAYS` stays a variable); the code is stored as a hash, works once, expires, and is redeemed under a row lock: one forced-order test watches the second session wait on a lock of the database (`pg_stat_activity`) and find the invitation spent; two threads with one code make one account; a sign-up refused after the invitation was taken does not spend it; a code that cannot be encoded as UTF-8 is refused like any unknown code; the command prints the code once and refuses a number of days that is not positive |
| One error shape, nothing internal in an answer | 401 for a request without a session, 400 for anything that is not a JSON object or is nested too deeply, 404 and 405 with `Allow`, the CSRF failure, 413 for a body over the limit of the server whether the view or the CSRF middleware reads it, 400 for a request Django would not read (a host that is not allowed) in the shape under `/api/` and as a page elsewhere, 201 with `Location`; what an endpoint lets escape of `Http404` and `PermissionDenied` is the shape wherever the endpoint is mounted; a security event raised inside an endpoint is 400 and one line in the log; a mistake of the server is 500 with its traceback; an unexpected failure is 500 through the real handler with a message that names nothing while the log receives the traceback; every factory of `core.errors` makes its status with its code (twelve cases, and `job_id` only when there is one); the same handlers answer HTML outside `/api/` |
| The deployment settings | three rules refuse a production profile without `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE` and `SESSION_COOKIE_HTTPONLY`; a real process with that profile starts with a complete configuration and keeps `invite` |

### Tests that were checked for teeth

Each check weakened the code in one place, ran the test that should notice,
and restored the file. The first four were made by hand while the pull
request was built. The others were made on the final code by a script
outside the repository that restores each file byte for byte and compares
its hash: ten mutations, none survived.

**By hand**

* **Invitation lock.** With `select_for_update()` removed from the service,
  the forced-order test fails: an account made with a spent invitation. The
  test with two threads passed against the same weakened service on this
  machine, where a new connection takes seconds and the two threads
  therefore ran seconds apart (section 7): the forced-order test is the one
  that holds.
* **Error page without the database.** With the session block restored in
  `500.html`, the test in which no session can be read fails: the page of the
  error itself raised.
* **A body over the limit.** With the endpoint no longer answering 413
  itself, the test of the JSON body over the limit fails.
* **The methods of the file route.** With the restriction to GET and HEAD
  removed from the route, its test fails.

**By script, ten mutations**

* **The log.** With the filter of the console handler removed, the test of
  the log fails: the security lines come out with tracebacks.
* **The order of the list.** With the primary key left out of the ordering,
  the test that reads the `ORDER BY` of the query fails (the test of the
  result alone passed against this mutation on this database: the query is
  what is asserted).
* **The key grammar.** With the key looked for inside the text instead of
  being the whole of it, six tests of the storage fail.
* **The base class of the endpoints.** With the branch for `Http404`
  removed, and separately for `PermissionDenied`, the test that calls the
  endpoint outside the prefix of the API fails.
* **A refusal that names no field.** With the line that shows it above the
  form removed, the test of the form fails. This is not only a check: the
  test found the form as it was after the review dropping such a refusal
  (section 9).
* **A file that cannot be sent.** With the closing of the file removed, the
  test fails.
* **The command.** With the conversion of the error removed, the test of the
  command fails.
* **The handler of a 403.** With the branch for the API removed, the test of
  the handler fails.
* **What the endpoint catches.** With the endpoint made to catch what Django
  reports as a security event and a body read after its stream, both tests
  fail: the 400 and the 500 come out alike, and the log says nothing.

## 4. Reproduction

```
uv sync --locked
python tools/pg_cluster.py init      # or: DATABASE_URL pointing at any PostgreSQL
python manage.py migrate
python -m pytest                     # full suite, about 7.8 minutes on this machine
python -m ruff check . && python -m ruff format --check .
python tools/check_licenses.py && python tools/check_pins.py
python manage.py makemigrations --check --dry-run
```

Run nothing else against the database while the suite runs: a thread, the
readiness probe and the removal of the test database each open a connection
of their own, and on this machine that takes seconds.

## 5. CI

A commit cannot contain the result of its own CI run. The first run of this
pull request — [47618413252](https://github.com/Gancharje/storybook/actions/runs/47618413252),
on `7e423e9` — passed all six jobs: 565 passed, 3 skipped in 32.88 s on
Linux, coverage 94 %; in the image the web and the worker services were
healthy, the templates, the stylesheet and the migration were present, and
the step "The stack makes accounts by invitation only" printed "no account
without an invitation; one with it". The run of the final commit is linked
in the pull-request description; its result and the squash commit are
recorded in `PROGRESS.md` with the next pull request.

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
   stream in every profile (ADR-0030). What the log writes was checked
   against its real output (section 2), not read off the configuration: the
   first description of this pull request said that no 4xx answer is
   written, which was wrong for a body over the limit of the server.
2. **A refused host wrote twenty lines.** Django reports what it refuses in
   one of its own middlewares — a host that is not allowed, a body over the
   limit — with the whole stack of that middleware. On a public server every
   request that comes by IP address is such a request. One filter of the
   handler leaves that traceback out for those loggers, and for nothing
   else: a 500 keeps its traceback, and so does a security event raised in
   the code of the application.
3. **The readiness probe was logged as an error.** Django writes every
   answer of 500 and above as an error; the probe answers 503 for as long as
   a dependency is down and writes its reason itself. One filter keeps that
   line out (`core.log`), and nothing else.
4. **A test of PR-01 no longer described the project**: "no product route
   exists yet" (the root answered 404). It is replaced by two tests: one
   walks the whole route table with seven methods, as a visitor without a
   session; the other names every route, so that one is added on purpose.
5. **A connection on this machine takes seconds.** Measured: the TCP
   handshake with the private cluster takes 16 ms and the first answer of
   the server comes after 1.5 to 2.7 s, later than 5 s right after the tests
   of the cluster tool; the cause was not found (starting a process takes
   0.1 s here, a connection refused on an IPv6 loopback port takes 2 s). The
   test profile now gives a connection at least 30 seconds (ADR-0031). With
   the server's 5 seconds, three things failed from time to time: the
   connection of a thread, the connection of the readiness probe in a test
   that needs the real database, and the removal of the test database at the
   end of a run.
6. **The error pages read the session.** They share the layout of the other
   pages, whose header asks who is signed in. With the database down, that
   question fails and takes the page of the 500 with it. The error pages now
   leave that block out: they read nothing from the database (asserted with
   zero queries) and are the same for everybody.
7. **Mistakes of the forced-order test itself**, none of the service: the
   settings of the closed gate were restored while the second sign-up was
   still connecting (it then ran with the gate open); the lock was looked up
   from inside the open transaction, where `pg_stat_activity` lists no
   session that started later; and the context manager of a psycopg
   connection closes nothing.
8. **`response.close()` in a test** sends `request_finished` and closes the
   connection of the test. Django's own test client disconnects the receiver
   of that signal before it closes a response. No test calls it.
9. **The pin checker** reads a line that starts with `from` in a workflow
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
* The reverse proxy in front of the application: its access log, which keeps
  the 4xx answers the application does not write, comes with the deployment
  (PR-35).

## 8. Independent review

**Who and how.** After the first commit, a separate read-only agent
(`code-reviewer`: it can read and search the repository and change nothing)
reviewed the diff of this pull request against the architecture, the
handoff's rules of correctness and security, and the tests. It could run
nothing: every reproduction below is the author's, made after the review.

**Verdict.** Ready to merge after fixes. Eleven findings; none is left open.

**The list below is the author's record** of each finding, how it was
reproduced and what changed; the reviewer's own words and severity labels
are not reproduced here.

*Accounts*

1. **The rule against a passphrase similar to the account compared against
   nothing.** The similarity validator was called without the name and the
   address of the account, and returns at once when it has neither; the
   other three validators do not look at the name. The validators now run
   with the account that is being made (`validate_password(password, user=…)`);
   a passphrase that repeats the name or the address is refused, and one that
   merely contains a short name is accepted (`test_accounts_gate.py`).
2. **A code with a lone surrogate character was a 500.** It passes JSON
   decoding and cannot be hashed as UTF-8. It is now refused like any
   unknown code.
3. **"Every way of making an account goes through `sign_up`" was not true as
   written.** Django's `createsuperuser` and `changepassword` remain in every
   project; they are the operator's and reachable by no request. The
   docstring and ADR-0027 say which entry points are meant, and a test
   states that the sign-up service is the only code of the application that
   asks the user model for an account.
4. **Spaces were stripped from the passphrase** — the default of a Django
   form field — at sign-up and at sign-in, so a passphrase with spaces
   around it was changed without a word. Both fields keep them now; a test
   signs up and in with such a passphrase.
5. **The sign-up page** did not mark the passphrase field as sensitive (an
   error report would have carried it), and nothing kept a cache from
   storing the page. The view is `sensitive_post_parameters` and
   `never_cache`; a test asserts the header of the page and that no
   passphrase comes back in it.
6. **An invitation spent by a sign-up that fails afterwards?** Verified by a
   test: the invitation is taken inside the transaction of the sign-up, and
   a refusal after that leaves it unused.

*Trips*

7. **A name that cannot be stored.** Characters of the categories
   "control" and "surrogate not allowed in identifiers" (`Cc`, `Cs`) passed
   the rule and could not be written as UTF-8. The service refuses them
   with 400 `invalid` now, at the service and through the API.
8. **The list had no total order.** Ordered by the time of the last change
   alone, two trips changed in the same instant came back in whatever order
   the database chose. The list is ordered by that time and by primary key;
   the test rebuilds two such trips with explicit timestamps, asserts the
   result and the `ORDER BY` of the query.
9. **"Immutable" said more than the database did.** Nothing stopped an
   update of a written `Revision`, and the limits that are not part of a
   revision were not named. `Revision.save` refuses to change a written
   revision now; the docstrings say what is true (nothing in the database
   ties `current_revision` to the last revision either); a test names the
   limits that live outside the revision.

*Storage*

10. **The key grammar ended in `$`**, which also matches in front of a final
    newline: a key with a trailing newline was accepted. The pattern has no
    anchors and the key is taken by `fullmatch`; tests cover a trailing
    newline, a trailing CR LF, a leading newline and a leading space. The
    test of a link at the root asserted less than it said; it asserts now
    that the real file is reached through the link.

*API, pages, settings*

11. **What the server itself refuses, and the rest of the surface.**
    * A body over the limit that the CSRF middleware read, and a request
      Django would not read, were answered by a page of Django's own, not by
      the error shape, and the root configuration had no handler for a 400.
      There is one (`web.errors.bad_request`): the shape from `/api` on — 413
      for a body over the limit — and a page elsewhere, on a page that does
      not repeat the host.
    * The 201 of a created trip had no `Location`.
    * A JSON body nested deeper than the decoder goes was a 500; it is 400
      `invalid`.
    * The file route answered every method as a GET: a POST returned the
      file. It answers GET and HEAD; the others are 405 with `Allow`.
    * The production profile did not require the secure cookie flags. Three
      rules refuse a profile without `SESSION_COOKIE_SECURE`,
      `CSRF_COOKIE_SECURE` and `SESSION_COOKIE_HTTPONLY`.
    * The readiness probe left its database connection open when the probe
      raised; it is closed on every way out.
    * `django.security` was not named in the log configuration, so its level
      was whatever Django's default says. It is named, at `WARNING`.
    * The walk of the route table did not pin the table: a route could be
      added without it noticing. A second test names every route.
    * Two tests of the settings said more than is true: `INVITE_VALID_DAYS`
      is a variable in production as well; only `SIGNUP_MODE` is fixed. They
      assert exactly that now.

**What the reviewer could not see.** Anything that needs to run: the
tests, the behaviour of the database under two connections, the image and
CI. Those are covered by sections 2, 3, 5 and 7.

**Second pass.** The fixes above were committed and reviewed by a separate
read-only agent a second time; the result is in the description of the pull
request and in `PROGRESS.md` with PR-03, because a commit cannot hold the
result of a review of itself.

## 9. What the report of coverage showed after the review

The run after the review (589 passed) listed the lines no test executed.
Each was read against what the pull request promises; the ones below were
promises without a test, and each has one now.

* **The base class of the endpoints** (`api/http.py`): no test let an
  endpoint raise `Http404` or `PermissionDenied`. The test calls the real
  endpoint outside the prefix of the API, where no handler would turn the
  answer into the shape: the base class does it.
* **Catching too much.** The same three lines showed that the endpoint
  caught `SuspiciousOperation` and `RawPostDataException` and answered 400.
  No test covered either, and both were wrong to catch: a body read after
  its stream is a mistake of the server, and hiding it behind a 400 would
  keep the operator from seeing it; a security event is Django's to report,
  with the place in the code where it happened. The endpoint catches neither
  now: the first is a 500 with its traceback, the second 400 and one line
  in the log (`core.log` keeps the traceback for it, because it points at
  the code of the application).
* **The handler of a 403** had no test for either of its answers. A page
  refused with 403 comes through the real route; the shape under `/api/` is
  asserted on the handler itself, because no route raises it today.
* **A form that dropped a refusal.** No test covered what the form of a new
  trip does when the service refuses. The test written for it failed: a
  refusal that named no field was dropped, and the page came back saying
  nothing (`web.forms`). It is shown above the form now.
* **The command** `createinvite` had no test of its refusal of a number of
  days that is not positive.
* **The factories of `core.errors`** for 409, 422 and 429, the `job_id` of
  the shape, and `core.clock` had no test. `tests/test_core.py` covers each
  factory's status, code and `retryable`, the shape with and without a job,
  and the clock in UTC.
* **A cap that is not an integer** had no case among the rules of the
  configuration.
* **A file that cannot be sent**: the closing of the file had no test.
* **The log**: the test looked at two fragments of the security lines and
  at the absence of a line that this version of Django never writes. It
  asserts the lines of one run exactly now. (The tracebacks of section 6,
  point 2, were found by a probe of the real log, not by the test.)

In all, 29 tests were added after the fixes of the review; the ten
mutations of section 3 were made for them and for those fixes.
