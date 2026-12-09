# PR-30 evidence — part one

PR-30's card depends on PR-29 (book preview, correction, download), which is
not merged: `main` holds PR-00…PR-07 only. This lane built, on
`tb/pr-30-reliability-hardening`, everything in the card that needs nothing
beyond `main`, and recorded the rest as waiting, each item with the pull
request it waits for (section 5). Nothing here is presented as done that is
not. No dependency, no secret, no live provider call, no deploy-lane file was
touched.

## 1. What part one built

**A. Abuse protection.** `accounts.Attempt` (migration `0003_attempt`) is one
row per refused attempt to sign in or sign up: the attempted name, lower
cased, and the moment — never a passphrase, never a code. The limits are
constants of `accounts.services`: sign-in — 5 refused attempts of one name in
15 minutes hold the name (a successful sign-in clears them at once);
sign-up — 10 refusals of one name per hour, and 200 refusals over all names
per hour, the count that keeps a 256-bit invitation code from being guessed.
The sign-in and sign-up pages answer a held request 429 with one sentence; a
form the browser itself got wrong costs nothing. The quota of an owner:
`TRIPS_PER_OWNER` (10, `trips.rules`) active trips, checked and inserted as
one step under the account's row — two concurrent creates cannot pass it
together; the refusal is 429 `throttled`.

**B. Adversarial uploads and references.** Tests only — the code of PR-04/06
already held. Proved per case: HTML, SVG, GIF, BMP, TIFF and empty bytes
under a right extension are refused `not_a_photo`, per file, nothing stored;
a JPEG sent as `.png` is accepted and stored under its true form; a script
appended to a PNG stays in the original alone; a decompression bomb is
refused `too_many_pixels` before any pixel is decoded; a truncated file is
`corrupt` and does not touch its batch; a declared content type is never
looked at; names with paths are refused `unsafe_name`, flat dotted names are
kept as display names alone (keys are the server's UUIDs); a filename byte
that is no UTF-8 is refused whole by the server's parser (400, nothing read);
a reference to another owner's photo is `DANGLING`, to a removed one
`INACTIVE`; a malformed `asset:`-shaped reference is refused before anything
is looked up; the file route answers 404 for a key of another shape, another
trip, or a traversal.

**C. Ownership and the redacted log.** Tests only. A second owner's session
against the first's trip, assets, jobs and stored file: every route and
service answers the one 404, the answer for "somebody else's" identical to
"not there", and nothing changes. The log records the code emits carry the
class of a failure and nothing else — no key, no file name, no broker
address, no sentence written for a person, no refusal text; an `ApiError` is
logged as a class name without its traceback. The API payload names the
thumbnail alone, under the owner-checked page route.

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

**E. The end of a trip.** `DELETE /api/v1/trips/{id}` — the route of the
specification — and `trips.services.delete_trip`: the jobs that have not
ended are stopped first (`jobs.cancel_all`; a running worker is fenced, keeps
nothing, finishes nothing), the keys of the private files are collected under
the trip's lock, then the tombstone (`active` false, `deleted_at` written —
one write, by the check constraint); after the commit the files go through
the storage, the photos' and whatever a registered collector lists. The rows
stay — the trip as a tombstone, its photos beside it (the database refuses an
asset but with its trip), the jobs and their call records; no key they carry
opens anything. The ledger's totals stay, never recomputed. The trips of the
same person and of everybody else are untouched; a deleted trip frees its
place at the quota at once; a second owner can delete and stop nothing. The
deletion and a running job race: the worker is fenced, nothing kept; an
upload after the deletion stores nothing and leaves no file. The one
extension point: `trips.cleanup.register_files_of` — a collector under a
name, listing keys; a key of another shape or trip stops the deletion loudly
(`InvalidKey`, nothing taken). PR-20's art and PR-29's proof PDF register
theirs; no placeholder for them was written.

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
- **E** — reproduced on the parent of `27fcd0c` (the three changed sources
  checked out at `27fcd0c^`, the new module removed):
  `E ImportError: cannot import name 'cleanup' from 'travelbook.trips'`
  — collection interrupted; the tests cannot be collected without the
  product. Green at `27fcd0c` (13 passed).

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
  private storage — originals, proxies, thumbnails, and whatever a
  registered collector lists (art, proof PDF, page thumbnails, from PR-20/29)
  — and every route to them. The trip answers 404 to everybody, its owner
  included; its files' keys open nothing.
- What a deletion keeps: the trip's rows as a tombstone — the trip, its
  photos, its jobs, the records of its model calls, the answers of its
  requests. They hold metadata and keys, never bytes, and answer nobody.
  They exist so that the ledger's totals are never recomputed and "deleted"
  can be told from "never there".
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
| Cleanup of book artifacts and their files (art, proof PDF, page thumbnails) | PR-20 and PR-29 — they register their collectors on `trips.cleanup.register_files_of`, the extension point of this round |
| The sweep of files without rows (a crash between a commit and its file deletion; ADR-0033) | Part two of PR-30, with the durable schedule it needs |
| Deletion confirmation and job cancellation in the browser (UX screen 7) | The interface pull requests (PR-12/29/31) |
| Secure reverse-proxy settings, backup handling, provider retention limits in the deployment | PR-35/PR-36 — the `deploy` lane owns `deploy/`, the compose files, the Dockerfile; none of them was edited here |
| "Documented provider/backups retention limits" — the deployment's part | PR-36 (section 4 above holds the application's part) |
| The registration of layer handlers (L1–L5) that use the gateway's fence in production | PR-08 onward, as ordered by the index |
