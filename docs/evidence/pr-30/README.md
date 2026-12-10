# PR-30 evidence — part one

PR-30's card depends on PR-29 (book preview, correction, download), which is
not merged: `main` holds PR-00…PR-07 only. This lane built, on
`tb/pr-30-reliability-hardening`, everything in the card that needs nothing
beyond `main`, and recorded the rest as waiting, each item with the pull
request it waits for (section 5). Nothing here is presented as done that is
not. No dependency, no secret, no live provider call, no deploy-lane file was
touched.

## 1. What part one built

**A. Abuse protection.** `accounts.Attempt` (migrations `0003_attempt`,
`0004_attempt_address_hash`) is one row per refused attempt to sign in or
sign up: the attempted name, lower cased, the client address as a salted
hash — the address itself is never stored, as a code is never stored — and
the moment. The limits are constants of `accounts.services`: sign-in — 5
refused attempts of one name from one address in 15 minutes hold the name
for that address, 50 over all addresses hold it for everybody (a successful
sign-in clears the failures at once); sign-up — 10 refusals of one name from
one address per hour, 50 over all addresses, and 200 refusals over all names
per hour, the count that keeps a 256-bit invitation code from being guessed.
The sign-in and sign-up pages answer a held request 429 with `Retry-After`
and a sentence that names the minutes; a form the browser itself got wrong
costs nothing. `manage.py release_signin <name>` releases a name. The quota
of an owner: `TRIPS_PER_OWNER` (10, `trips.rules`) active trips, checked and
inserted as one step under the account's row — two concurrent creates cannot
pass it together; the refusal is 429 `throttled`, and deleting a trip is the
one thing that lifts it.

**B. Adversarial uploads and references.** Tests only — the code of PR-04/06
already held. Proved per case: HTML, SVG, GIF, BMP, TIFF and empty bytes
under a right extension are refused `not_a_photo`, per file, nothing stored;
a JPEG sent as `.png` is accepted and stored under its true form; a script
appended to a PNG stays in the original alone; a decompression bomb is
refused `too_many_pixels` before any pixel is decoded; a truncated file is
`corrupt` and does not touch its batch; a declared content type is never
looked at; names with paths are refused `unsafe_name`, flat dotted names are
kept as display names alone (keys are the server's UUIDs); a filename byte
that is no UTF-8 is dropped by Django's multipart parser with its whole
part — alone in its request the upload is answered 400 as a request that
carried no photos (pinned as the code answers it, second round); in a batch
the other files are stored while the dropped one gets no verdict, which is
the open item of section 6; a reference to another owner's photo is
`DANGLING`, to a removed one `INACTIVE`; a malformed `asset:`-shaped
reference is refused before anything is looked up; the file route answers
404 for a key of another shape, another trip, or a traversal.

**C. Ownership and the redacted log.** Tests only. A second owner's session
against the first's trip, assets, jobs and stored file: every route and
service answers the one 404, the answer for "somebody else's" identical to
"not there", and nothing changes. The log records the code emits carry the
class of a failure and nothing else — no key, no file name, no broker
address, no refusal text; an `ApiError` is logged as a class name without
its traceback. The one sentence written for a person that reaches the log is
a pause's own reason (`jobs/runner.py`, the pause line), which is the
person's words kept with the job's own numbers, and names nothing of the
system. The API payload names the thumbnail alone, under the owner-checked
page route.

**D. Jobs and budget under failure.** Worker restart, lost message and
duplicate delivery each already had their proof (`tests/test_jobs_worker.py`;
the restart test asserts attempts are counted once: 1 after the reconciler
takes the job back, 2 after the second run). The missing case is proved whole
in `tests/test_jobs_budget_under_failure.py`, through the real runner with a
handler on the real completer and the real ledger: a paid call whose answer
was lost is settled unknown and its estimate stays charged; the job fails
once and the reconciler never queues it; a retry before a person's verdict is
refused `outcome_unknown` before the provider is asked a second time; only
`budget_resolve` releases the hold, and only then does the retry pay the
second — the last — attempt, which succeeds and settles at its known cost.
This needed one hardening in `gateway/completer.py` (ADR-0035, amended;
ADR-0037): a sent row that stands of unknown fate now holds the logical call
until the person ends it — before, only a dead worker's prepared row did.
The second round told the hold as it is: the refusal carries the row's own
category, a message that names `budget_resolve` and the retry by hand, and a
call whose attempts are exhausted is stopped by `attempts_exhausted` once
(the unknown hold is read only after it).

**E. The end of a trip.** `DELETE /api/v1/trips/{id}` — the route of the
specification — and `trips.services.delete_trip`, in the order the contract
words it (spec/02: tombstone, cancel, cleanup): the tombstone first
(`active` false, `deleted_at` written, the name blanked), then the jobs that
have not ended are stopped (`jobs.cancel_all`; a running worker is fenced,
keeps nothing, finishes nothing) and every job of the trip is blanked of
what it held — no payload of what was asked, no result an attempt kept, the
checkpoint of a paid call included. The photo rows and the answers of the
trip's requests are taken away with the tombstone (the row collector the
trips application registers at start-up), and after the commit the files go
through the storage: the keys the rows and the collectors listed, then
whatever else lies under the trip's namespace — a file no collector listed
is taken all the same, and one line names how many; what the storage refuses
to remove is counted in one summary line, and a later pass takes it from the
rows' keys. The tombstone keeps its revisions, its blanked jobs and the
records of the model calls, with the money; the story rows of PR-09 to
PR-29 are part two, module by module (section 5). A replay of the deletion,
under the key that made it, reads the answer that was kept; under another
key, the one 404. The ledger's totals stay, never recomputed. The trips of
the same person and of everybody else are untouched; a deleted trip frees
its place at the quota at once; a second owner can delete and stop nothing.
The deletion and a running job race: the worker is fenced, nothing kept, and
a file the handler writes after the collection is removed on its refused
commit (the rule of ADR-0037, item 6); an upload inside its transaction
makes the deletion wait on the lock, and is swept with the rest. The
extension point: `trips.cleanup.register_files_of` for files and
`register_rows_of` for rows — a collector under a name; a collector that
answers badly is named in one ERROR line and stops nothing, for the sweep
takes what it kept; PR-20's art and PR-29's proof PDF register theirs. No
placeholder for them was written.

## 2. Red-first proofs

Every new test was run against the code before the change it asked for. The
exact failing lines of the first red runs:

- **A** (tests written first, run before the service existed):
  `E AttributeError: module 'travelbook.accounts.models' has no attribute 'Attempt'`;
  `E AttributeError: module 'travelbook.accounts.services' has no attribute 'record_sign_in_failure'`;
  `E AttributeError: module 'travelbook.accounts.services' has no attribute 'SIGN_IN_FAILURES_LIMIT'`;
  `E AttributeError: module 'travelbook.accounts.services' has no attribute 'SIGN_UP_GLOBAL_FAILURES_LIMIT'`;
  `E AttributeError: module 'travelbook.trips.rules' has no attribute 'TRIPS_PER_OWNER'`
  — 20 failed. Green after `afaa56f`.
- **B** — the code already held: the test is the deliverable. The first run
  of the new file had 5 failures, every one a defect of the test itself, not
  of the product (a stale trip instance read as `Verdict.STALE` where the
  contract wanted a refresh — `tests/test_adversarial_inputs.py:254`; a name
  assertion that read a test artifact as a product decision; a "non-UTF-8"
  filename that the helper had encoded as valid UTF-8). Fixed in the same
  commit; no product change.
- **C** — the code already held: the test is the deliverable. The first run's
  4 failures and 2 errors were test-side as well (fixtures not imported into
  the module's namespace, `JOBS_EAGER` on without the broker fixture, a file
  route key missing its suffix, an assertion that ignored the service's
  designed order). Fixed in the same commit; no product change.
- **D** — the true red of the round:
  `E AssertionError: assert Status.SUCCEEDED == 'failed'` at
  `tests/test_jobs_budget_under_failure.py:95` — the premature retry paid the
  second call (the script was asked twice) while the unknown hold stood. The
  hardening of `gateway/completer.py` made it green; the gateway's own 190
  tests stayed green.
- **E** — the first red was a collection error, not a failing assertion:
  with the three changed sources checked out at `27fcd0c^` and the new
  module removed, `E ImportError: cannot import name 'cleanup' from
  'travelbook.trips'` — the tests cannot even be collected without the
  product. The assertion-level red of the deletion is the second round's
  `test_the_deletion_blanks_the_jobs_takes_the_answers_and_the_photos_and_the_name`
  below, which fails on the kept payload before the fix exists.

## 2b. Red-first proofs of the second round (review `pr-30-review-v1`)

Every test of the rulings below ran against the code before the change it
asked for, through `lanes/t2.sh H30 <file> -k <test>`:

- **H1 (d)** — `E AssertionError: assert kept.payload == {} and kept.result
  == {}` at `tests/test_delete_trip.py:401` (a deleted trip's job kept its
  payload). Green after `2dda6e2`.
- **H1 (b)**, the named mutation — with the trips application's row-collector
  registration removed:
  `E AssertionError: nobody says what a deletion does with the rows of:
  trips.ApiRequest, trips.Asset` at `tests/test_architecture.py:790`.
  Green again with the registration restored.
- **M1** — `E AssertionError: assert ['9e950fcd-…jpg'] == []` at
  `tests/test_delete_trip.py:489` (a file no collector listed stayed in the
  storage). Green after `71086c9`. The rewritten collector test
  (`test_a_collector_that_answers_badly_is_named_in_the_log_and_stops_nothing`)
  replaces `test_a_collector_that_answers_badly_stops_the_deletion`, which
  enshrined the abort the review found broken.
- **M2** — 7 failed: `E TypeError: record_sign_in_failure() got an unexpected
  keyword argument 'address'` at `tests/test_abuse_limits.py:201`, and the
  header, sentence, release-command and address tests behind it. Green after
  `462e5fa` (26 passed).
- **M3** — no product change was asked for (the rule is the ADR's, and the
  sweep of M1 is its mechanism): the two race tests were written and run
  green (`c72cf27`). One earlier run failed on the test's own missing
  `broker` fixture, not on the product.
- **M5** — `E AssertionError: assert 'timeout' == 'connection'` at
  `tests/test_gateway_completer.py:2072` (the hold read one fixed category
  and the old timeout sentence). Green after `2104551` (3 passed).
- **M6** — the ruling asks to pin, not to fix: the rewritten tests were run
  green (`e72094a`); the old test had accepted 400 or 200/201.
- **L3** — `E assert 404 == 200` at the replay assertion of
  `test_the_deletion_is_answered_once_and_its_replay_reads_the_kept_answer`.
  Green after `3945947` (18 passed in the file).
- **L4** — the purge is already built; the test is the deliverable, green
  (`cacb503`).
- **L6**, the named mutation — with `select_for_update()` removed from
  `trips.services._lock_owner`, the quota race went red in two of four runs
  (the race of two short transactions is probabilistic without the lock):
  the probe run showed both threads counting 9, and the failing line was
  `assert len(made) == 1 and len(refused) == 1`. To make a lost lock unable
  to hide, the test now runs the race five times, an account of its own each
  (`ed61791`); with the lock restored it is green, and deterministically so.

## 3. Commands and exit codes (final head of the round)

Development machine, Windows x64, Python 3.12, the private PostgreSQL
cluster of the lane (`test_lane_h30`), `PYTHONIOENCODING=utf-8`, one pytest
process at a time. `bash lanes/t.sh H30 <files>` is the lane's wrapper for
the venv's pytest and the lane's database.

```
bash lanes/t.sh H30 tests/test_abuse_limits.py tests/test_adversarial_inputs.py \
  tests/test_ownership_and_logs.py tests/test_jobs_budget_under_failure.py \
  tests/test_delete_trip.py tests/test_api_trips.py tests/test_architecture.py \
  tests/test_migrations.py -q -p no:cacheprovider
186 passed in 21.87s                                        exit 0

python -m ruff check .
All checks passed!                                          exit 0

python -m ruff format --check .
229 files already formatted                                 exit 0

python manage.py makemigrations --check --dry-run
No changes detected                                         exit 0
(the warning about "database lane_h30 does not exist" is the lane's own
database, which exists only under test runs; the check itself passed)

python -X utf8 tools/test_check_engineering_kit.py
Ran 35 tests ... OK                                         exit 0

python -X utf8 tools/check_engineering_kit.py .
engineering kit: PASS — 11 skills, 5 agents, 17 kit files ...  exit 0
```

### The second fix round (review `pr-30-review-v1`: H1, M1–M6, L1–L9)

Development machine and wrapper as above; one pytest process at a time; the
full suite is CI's on the pushed head. The final green run of the five test
files the round wrote or changed, on the round's last code commit:

```
bash lanes/t2.sh H30 tests/test_delete_trip.py tests/test_architecture.py \
  tests/test_abuse_limits.py tests/test_gateway_completer.py \
  tests/test_adversarial_inputs.py -q
241 passed in 42.92s                                        exit 0

python -m ruff check .
All checks passed!                                          exit 0

python -m ruff format --check .
232 files already formatted                                 exit 0

python manage.py makemigrations --check --dry-run
No changes detected                                         exit 0

python -I tools/test_check_engineering_kit.py
OK                                                          exit 0

python -I tools/check_engineering_kit.py .
engineering kit: PASS — 11 skills, 5 agents, 17 kit files,
5 documents, budget ledger within 5.00 USD, baseline manifest,
267 files hygiene-scanned                                   exit 0
```

The red-first proofs of the round, with the exact failing lines, are section
2b. One migration was added: `accounts.0004_attempt_address_hash` (the
salted hash of the client address; reversible).

Regression files run during the round (targeted, not the full suite — that is
CI's on the pushed head): gateway and budget (`test_gateway_completer`,
`test_budget_completer`, `test_budget_guard`, `test_gateway_record`,
`test_gateway_runtime`) 190 passed; jobs (`test_jobs_worker`,
`test_jobs_services`, `test_jobs_budget_under_failure`) 141 passed; accounts,
api and web (`test_accounts_gate`, `test_api_trips`, `test_web_pages`) and
assets/upload/storage/surface — all green; `test_jobs_services` showed 80
errors once when eight files ran in one process on this four-core machine
(database connections of the threads), and passed alone — 80 passed — the
same environmental failure `PROGRESS.md` records for the shared cluster.

## 4. Retention and deletion: what the application's own data does

Written for the application only. The deployment's backups are PR-36's
disclosure — this section is to be completed by PR-36.

- What a deletion removes, immediately: every file of the trip in the
  private storage — originals, proxies, thumbnails, whatever a registered
  collector lists, and whatever else lies under the trip's namespace, listed
  or not — and every route to them; the photo rows and the answers of its
  requests; what its jobs held (payload and result, the checkpoint of a paid
  call included); the trip's own name on the tombstone. The trip answers 404
  to everybody, its owner included; its files' keys open nothing.
- What a deletion keeps: the trip's rows as a tombstone — the trip (without
  its name) and its revisions, its jobs blanked of what they held, the
  records of its model calls with the money they settled at. They hold no
  bytes of the story, and answer nobody. They exist so that the ledger's
  totals are never recomputed and "deleted" can be told from "never there".
  What the rows of the modules of PR-09 to PR-29 still hold is removed at
  deletion in part two, module by module (section 5); the architecture test
  of the row registry refuses a merge that forgets one of them.
- What the ledger keeps, whatever is deleted: the money — spent, held
  unknown, reserved — on the one row, plus the decisions of the operator.
  Deleting a trip frees nothing (ADR-0036).
- Logs: the application's log lines carry classes and identifiers only (no
  key, no name, no address); the reverse proxy's access log is PR-35/36's to
  disclose.
- Backups (to be completed by PR-36): a deleted trip's files stay in whatever
  backup of the private storage and the database the deployment keeps, until
  that backup's own retention ends; the provider's retention of what was sent
  for a paid call is the provider's, per model, and no third-party deletion
  is claimed. The exact figures and settings are the deployment's disclosure.

## 5. Waiting for (not done in part one)

| Item | Waits for |
|---|---|
| Prevent stale publish; the preview, correction, approval, download flow and its deletion/cancellation paths | PR-29 (then part two of PR-30) |
| The story rows of PR-09 to PR-29, removed at deletion module by module | Part two of PR-30, module by module; the architecture test of the row registry (`cleanup.register_rows_of` / `cleanup.KEPT`) refuses the merge while one is missing |
| The registration of the file collectors of PR-20, PR-21, PR-22, PR-28 and PR-29 (art, derivative, proof PDF, page thumbnails) — and the owner's part: the names of the modules that keep files of a trip are held by the table the architecture test asserts | PR-20, PR-21, PR-22, PR-28 and PR-29, and the owner (part two) — they register on `trips.cleanup.register_files_of`; until then the namespace sweep takes whatever they keep |
| The sweep of files with NO row at all (a crashed write can leave them): two classes are named in ADR-0037 — files of a tombstone or of a removed photo are found through their rows and taken by any later pass (`purge` is idempotent); files with no row need a grace period | Part two of PR-30, with the durable schedule it needs (ADR-0033's cleanup job) |
| The file rule for handlers (write, commit through `revision_in_force`, remove the file on refusal — ADR-0037, item 6) as code, not handler discipline | Part two of PR-30, with the same durable schedule |
| Deletion confirmation and job cancellation in the browser (UX screen 7) | The interface pull requests (PR-12/29/31) — and it has no owning card yet (section 6) |
| Secure reverse-proxy settings, backup handling, provider retention limits in the deployment — and the client address made true behind the proxy (section 6) | PR-35/PR-36 — the `deploy` lane owns `deploy/`, the compose files, the Dockerfile; none of them was edited here |
| "Documented provider/backups retention limits" — the deployment's part | PR-36 (section 4 above holds the application's part) |
| The registration of layer handlers (L1–L5) that use the gateway's fence in production | PR-08 onward, as ordered by the index |

## 6. Open items for the Lead (this round)

- **The dropped part of a batch gets no verdict** (M6). In the installed
  Django 5.2.20 the multipart parser skips a header line it cannot decode,
  so a file whose name carries a byte that is no UTF-8 is dropped silently:
  in a batch the other files are stored while the dropped one appears in
  neither the accepted nor the rejected — against "accepted/rejected per
  file" (spec/02). Single-file is pinned as the code answers it (400, no
  photos). **Owner: the Lead, who rules it with the upload PR's owner in
  view** — a middleware-level rejection or a parser substitution is the
  upload PR's call.
- **Tombstones accumulate** (L5). The tombstone rows (trip, revisions,
  blanked jobs, call records) are kept for ever; nothing prunes them. The
  number that decides when they are pruned — if ever — **is the owner's**.
- **UX screen 7 has no owning card** (L9). Deletion confirmation and job
  cancellation in the browser wait for the interface pull requests, but no
  card owns the screen. **Owner: the Lead.**
- **The client address behind the proxy** (M2). The hold is keyed by the
  name and the address as Django gives it, `request.META['REMOTE_ADDR']`.
  Django has no setting that reads a forwarded header into `REMOTE_ADDR`
  (there is no `USE_X_FORWARDED_REMOTE_ADDR` in Django 5.2), and no nginx
  configuration exists in the repository yet — the production overlay for
  the server is the deployment PR's. **PR-35/36 must make the address true
  behind the proxy** (a trusted-proxy configuration at the WSGI layer or the
  equivalent), or the hold degrades to per-name behind the proxy. Recorded
  in ADR-0037, item 3.
