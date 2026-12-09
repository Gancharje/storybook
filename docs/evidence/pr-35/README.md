# PR-35 evidence

The six fix rounds on the independent part of PR-35, on the branch
`tb/pr-35-deployment-config`, base `b4a8619` (PR-03), review
`zcode-env/reviews/pr-35-review-v1.md` (BLOCK: 7 high, 12 medium, 5 low) with
the rulings K1–K10, review `zcode-env/reviews/pr-35-review-v2.md`
(BLOCK: 8 high, 7 medium, 3 low) with the rulings S1–S16, review
`zcode-env/reviews/pr-35-review-v3.md` (FIX FIRST: 2 high, 4 medium, 7 low,
with CI red on the `test` and the `production-smoke` jobs) with the rulings
Y1–Y12, the fifth round on the CI run of the fourth round's head
(`4010eab`, run 48341590253: five jobs green, `production-smoke` red — the
worker dead on the read-only root) with the rulings N1–N4, and the sixth
round on the CI run of the fifth round's head (`b164bad`, run 48395233814:
five jobs green, `docker` and `production-smoke` red) with the rulings
V1–V3. Commands ran on the
development machine (Windows x64, Git Bash, no Docker, no Make, no Caddy —
ADR-0013) on 2026-12-08 and 2026-12-09, through the lane wrapper
(`lanes/t.sh deploy …`, database `lane_deploy`). Nothing here contains
secrets, server addresses or personal paths.

## 0. The lesson of the rounds, kept in one place

The scripts were tried on Windows Git Bash only, with `flock` replaced by a
stub and with tiny archives — and the first run of CI on Linux was red twice
for exactly that: comment lines inside a `sed \` continuation of the smoke
job, and `msys_path` calling `cygpath` unconditionally, which failed 19 tests
on the runner. Linux CI is the authority (ADR-0013): every change of a script
of `deploy/` or of a step of the workflow gets a test that needs no tool
absent on Linux — the step's script is rendered from the workflow and run on
a sample file (`test_the_smoke_environment_step_renders_a_working_environment_file`),
paths go through `msys_path`, which answers `path.as_posix()` where `cygpath`
is absent or the OS is not Windows, and the tests that need the real `flock`
skip here and are proven by the `production-smoke` job.

## 1. What this machine can and cannot prove

Verified here by a test that ran: every shell script of `deploy/` parses
(`bash -n`) and refuses its bad arguments; the archive of a backup is packed,
authenticated (HMAC-SHA256 over header, IV and ciphertext, verified before
any decryption; the stored MAC read by a seek to the last 32 bytes, an
archive shorter than it refused cleanly) and refused when a byte was flipped;
the decrypting slice is one byte-exact `dd` and a set of three mebibytes goes
round under `pipefail`; the plaintext digest is computed through a named pipe
outside the set, waited for, checked against 64 hex characters, and a broken
digest refuses the pack and keeps the set; a failed seal can no longer come
back as an empty archive (`backup_finalize` asks each of its steps, the H7
test); a wrong passphrase authenticates nothing; the plaintext of a set never
sits next to the archive; the role of the application is made from a quoted
heredoc with `\getenv` and a psql variable, guarded to run again, and the
shell never touches the value (a stand-in psql records its standard input);
a restore hands the role its grants again after `pg_restore`; a failed
extract leaves nothing in the volume, a failed exchange and a failure after
it name exactly what stands and what to do, a restore that serves with an
unsealed backup says so and never says "incomplete" or "remove"; deploy.sh,
backup.sh and restore.sh run through their whole flow against a stand-in for
docker that logs every call, with real openssl, tar and sha256sum; the
operator file takes `TRAVELBOOK_*` names alone, refuses a value a shell
would evaluate and a file writable by others; the watchdog reports an unset
backup target, a lost digest file and a pipe; the lock refuses a second run
with the holder's pid (with the real `flock`, skipped where it is absent);
the Caddyfile, the compose file and the Dockerfile are pinned by tests (the
two mutually exclusive body caps, 256 MiB, `--timeout 900` with three sync
workers, `?Referrer-Policy`, the worker beat in memory, two database roles,
read-only roots, the helper container read-only with `/tmp` on a tmpfs in
BOTH modes, capability sets, gunicorn's command); both CI jobs assert the
image carries `entrypoint.sh` alone; the strict `check --deploy` runs at the
default level first and then demands exactly `security.W021` over ALL
namespaces; the smoke job renders its environment file from the template with
a 2 MB upload on both routes and holds the deploy lock itself in the
watchdog step; the Compose file is validated against the example environment
by the same interpolation Compose does (`test_the_rendered_stack_holds_the_site_and_the_secrets_of_the_environment`);
the runbook names `$TRAVELBOOK_IMAGE` in the recovery, root's `known_hosts`,
and both directories an interrupted restore may leave.

Verified only by syntax or by reading: none beyond `bash -n` (everything
else above executed).

To be proven by CI (job `production-smoke`, real Docker on an Ubuntu runner;
the Lead pushes the head and runs it by hand with `workflow_dispatch`): the
stack comes up, migrates and answers; the Caddyfile is accepted by Caddy
2.11.9 (`caddy validate`) and answers 413 over both caps and admits a 2 MB
upload on both upload routes; the read-only roots, the tmpfs mounts and the
capability sets of postgres, redis and caddy work as written; the helper
container of a restore writes into the volume and `/tmp` only; the role the
application connects as has rolsuper, rolcreatedb, rolcreaterole false, owns
no table and is refused `ALTER TABLE … DISABLE TRIGGER`; the fresh-init path
of `deploy/postgres/init/01-app-role.sh` with psql 17 (`\getenv`); the strict
`check --deploy` in the running container (only security.W021 stays, the
owner's preload step, ADR-0054); a release that fails half-way puts the
previous release back; a re-deploy of the current digest keeps the way back
and the rollback reaches it; the watchdog refuses the lock the step holds and
stays out of a real backup; the exclusive lock with the real `flock` (the
tests of it skip on this machine: `flock` is not in Git Bash). A restore
against a real PostgreSQL server runs in the `production-smoke` job (a
release, a backup, a restore and a rollback on the runner); what stays for
PR-36 is the restore on the server, with real data, and its duration.

## 2. Commands (final state of the branch)

```
bash lanes/t.sh deploy tests/test_deploy_config.py -q -p no:cacheprovider
103 passed, 4 skipped (flock absent locally)          exit 0
bash lanes/t.sh deploy tests/tools/test_check_pins.py -q -p no:cacheprovider
31 passed                                             exit 0
python -m ruff check .                                exit 0
python -m ruff format --check .                       exit 0 (168 files)
DATABASE_URL=postgresql://travelbook@127.0.0.1:5433/lane_deploy \
python manage.py makemigrations --check --dry-run
No changes detected                                   exit 0
python -I tools/test_check_engineering_kit.py         exit 0 (OK)
python -I tools/check_engineering_kit.py .            exit 0 (210 files
hygiene-scanned, PASS)
uv lock --check --offline                             exit 0 (92 packages
resolved; nothing added to the dependencies)
bash -n deploy/*.sh deploy/postgres/init/01-app-role.sh   exit 0
```

The counts of the test file were taken on the tree of the code commits; the
records commit after it touches `docs/` and `PROGRESS.md` only. Full suite:
not run locally, for CI (the amended rule of 2026-12-08); the wrapper refuses
it. The Lead runs it on GitHub's runner with the seventh job, and the
`production-smoke` job of the same workflow is the proof of this round on
Linux. The backup-and-restore round trip of this machine runs inside the
test file above (real openssl, tar and sha256sum against a disposable
directory and the lane's stand-in for docker); the one against a disposable
DATABASE is the restore flow of the same tests and, on the real server, PR-36.

## 3. Findings of the reviews, and where each is closed

Round 1 (K1–K10): high H1–H4 (watchdog without a lock, restore comparison
after migrate, worker without `-B`, `timeout` on a shell function), H5
(erased `previous`), H6 (swap under `if !`), H7 (a recovery path that could
not work — its message test is this round's), M1–M4, M6–M12 and L1–L5: each
closed on its commit below; M5 and the integration list stay deferred to the
rebase (K9), as do the smoke delivery of the reconciler and the assertion
that a multi-file upload creates photos. Round 2 (S1–S16) was closed on the
head of its round except what the third review found still open — S4, S7,
S10, S15 and S16 in part — and those parts are closed by the fourth round
(rulings Y1–Y12, recorded in the section below); the wording here no longer
claims "closed in full" for them (ruling Y10):

- S1 (the lock of a child): `0aafc9f` — `capture_backup` and the seal run in
  the caller's process; `acquire_lock` refuses with the holder's pid. Tests:
  `test_a_release_runs_to_the_end_while_it_holds_the_lock`,
  `test_a_restore_with_its_safety_backup_runs_to_the_end_under_the_lock`
  (without `--skip-safety-backup`, timeout 420 s),
  `test_a_second_run_against_a_held_lock_refuses_with_the_holder` (real
  `flock`, skipped here).
- S2 (SIGPIPE in the slice): `8b1d7a9` — one `dd`. Test:
  `test_an_archive_well_above_the_pipe_buffer_round_trips` (3 MiB set).
- S3 (the smoke step's `sed`): `caa0526` — comments above the command. Test:
  `test_the_smoke_environment_step_renders_a_working_environment_file`.
- S4 (the caps): `efbc361` + `1dbb16d` (ADR-0054) + this round's `7ca4e06` —
  mutually exclusive matchers, 256 MiB, `--timeout 900` with three sync
  workers, and the smoke's upload of over 1 MiB on BOTH upload routes. Tests:
  `test_the_proxy_caps_a_body_per_route_and_bounds_the_time`,
  `test_the_upload_cap_is_one_constant_set_by_the_scripts`,
  `test_the_application_command_admits_one_maximum_upload`,
  `test_the_smoke_upload_proves_the_cap_of_both_upload_routes`.
- S5 (`-S celery.beat.Scheduler`): `23810e7`. Test:
  `test_the_worker_is_its_own_beat_without_a_file_scheduler`.
- S6 (`msys_path`): `0aafc9f` — `as_posix()` where `cygpath` is absent or the
  OS is not Windows; the proof is the `test` job of CI on Linux.
- S7 (the verify of the MAC): `300bcec` — seek to the last 32 bytes, short
  archive refused. Test: `test_the_authenticator_seals_an_archive_and_reads_a_passphrase_line`.
- S8 (the digest): `322c5df` — named pipe outside the set, hasher waited
  for, 64 hex characters demanded. Tests:
  `test_a_pack_with_a_broken_digest_refuses_and_keeps_the_set`,
  `test_an_archive_well_above_the_pipe_buffer_round_trips`.
- S9 (`known_migrations` and squashes): `efc5d62` — the values of
  `loader.replacements` and what each `replaces`. Test:
  `test_the_migration_check_accepts_a_migration_that_a_squash_replaced`
  (the fake loader has Django's structure).
- S10 (the operator file): `efc5d62` — name shape, plain values, private
  mode. Test: `test_the_operator_file_takes_only_settings_names_and_plain_values`.
- S11 (the watchdog's reports): `efc5d62`. Test:
  `test_the_watchdog_reports_an_unset_target_and_a_lost_digest`.
- S12 (the entry point alone in the image): `3ca08a5`. Test:
  `test_both_ci_jobs_assert_the_entry_point_is_alone_in_the_image`.
- S13 (the strict checklist): `6a4419e` — default level first, all
  namespaces. Test: `test_the_smoke_job_checks_the_deployment_strictly`.
- S14 (the role's password and grants): `6bee26c` — quoted heredoc,
  `\getenv`, `quote_literal(:'…')`, `\gexec` guard, and the restore hands the
  grants back. Tests: `test_the_role_of_the_application_is_made_with_the_least_privilege`
  (rewritten to the correct behaviour),
  `test_the_role_script_hands_the_password_to_psql_untouched_by_the_shell`,
  `test_a_restore_hands_the_role_of_the_application_its_grants_back`.
- S15 (the restore's states and the runbook): `7b951af` — `incoming_created`
  before the extract, `media_swapped` tracked apart, exact messages for the
  half-restored and the serving states, `backup_finalize` asks its steps,
  the runbook names `TRAVELBOOK_IMAGE`, root's `known_hosts` and both
  leftover directories. Tests:
  `test_a_restore_that_cannot_bring_the_files_in_leaves_nothing_in_the_volume`,
  `test_a_failed_exchange_of_the_files_says_what_is_left_to_do`,
  `test_a_failure_after_the_exchange_says_the_files_of_the_backup_are_live`,
  `test_a_restore_that_serves_with_an_unsealed_backup_says_so` (the missing
  test of H7),
  `test_the_runbooks_recovery_names_the_image_and_roots_known_hosts`.
- S16 (the lows): `e544873` — `?Referrer-Policy` with Django's default, the
  helper container read-only with `/tmp` on a tmpfs in both modes, the
  smoke's watchdog step holds the lock itself, the stat stand-ins exec the
  stat `shutil.which` finds. Tests:
  `test_the_proxy_caps_a_body_per_route_and_bounds_the_time` (the header),
  `test_the_files_are_read_from_a_container_that_writes_nowhere` and
  `test_a_container_that_brings_files_in_may_write_to_the_volume_only`
  (rewritten to the correct behaviour),
  `test_the_smoke_watchdog_step_holds_the_lock_deterministically`,
  `test_the_stat_stand_in_uses_the_stat_of_this_host`.

## 4. The fourth round (review v3, rulings Y1–Y12)

CI on the head the round started from (`d00008c`, run 48300310879) was red
on two jobs: the `test` job lost 2 of its 973 (a backup that ran twice in
one second, and a test that hard-coded the Lead's lane directory), and the
`production-smoke` job lost the web container to a permission denied on its
static root. What each ruling closed, with its commit and its test:

- Y1 (the two-backups-in-one-second collision): `03ef09e` — the archive of a
  set never takes a taken name: the capture computes the stamp and the next
  free name (a numbered suffix) BEFORE the application is stopped, and the
  pack asks for the next free name once more; a backup with no target and no
  `--no-copy` is refused before the stop (`refuse_without_target`). Test:
  `test_a_backup_never_reuses_a_name_and_refuses_before_it_stops` — RED
  first (the run stopped web and worker, failed at the pack, exactly the CI
  shape), then green with a forced collision (a prepared file of the first
  name, the stamp fixed by a stand-in for `date`).
- Y2 (the web container could not write its static root): `1e42a5d` — of the
  two options the ruling named, the preferred one: the static files are
  collected at BUILD time and carried by the image, so the web service
  wrote nothing at its start (from the fifth round on it writes gunicorn's
  heartbeat and control socket, on the `/run/gunicorn` tmpfs of the
  production web service — and, since the sixth round, on the directory the
  image carries for every other runner of the image; see the fifth and the
  sixth rounds below);
  the entry point keeps only the worker's
  `migrate --check`, and the compose file mounts no tmpfs on the static
  root. The signing key the build needs (the start-up validation runs in
  every process) is generated inside that one RUN and carried in no layer.
  Tests: `test_the_static_files_are_carried_by_the_image_and_written_by_nobody`
  (new) and `test_the_application_is_unprivileged_on_one_image_named_by_digest`
  (rewritten) — RED first.
- Y3 (the hard-coded lane directory): `44d6cee` — the test compares the
  project directory with the checkout of the run, both sides through the
  same path conversion. RED = CI run 48300310879; the first form of the fix
  (plain equality) failed locally on the Windows path form and the commit
  carries the corrected comparison.
- Y4 (the scripts' export beat the environment file): `5e70dbf` — the export
  of `TRAVELBOOK_UPLOAD_MAX_BYTES` is gone; the template and the compose
  default carry the constant, the file wins. Test:
  `test_the_upload_cap_is_one_constant_the_environment_file_sets` (rewritten)
  — RED first (the shell still answered 256 MiB).
- Y5 (the capture under `if !` asked none of its steps): `221274a` — every
  step of `capture_backup` is asked, an empty work directory is refused. RED
  first: with `STOP_RC=1` the release ran on (`test_a_release_that_cannot_stop_the_application_changes_nothing`);
  the second ruled test, a failing standalone `--finalize` refused and
  named (`test_a_failing_finalize_of_a_standalone_backup_is_refused_and_named`),
  pins a contract the standalone path already held (green before, as the
  second round ruled; its red lived in that round's review).
- Y6 (a failed broker flush after the swap): `58aea92` — the phase `swapped`
  is set when the database is in, before the flush is asked; a failed flush
  names the displaced database and starts nothing. Test:
  `test_a_failed_broker_flush_starts_nothing_and_names_what_is_kept` — RED
  first (the trap started the application on the mixed state).
- Y7 (two runbook commands could not run): `3b0631b` — the database commands
  exec the database container directly (`docker exec travelbook-postgres-1`),
  `TRAVELBOOK_IMAGE` is defined before its first use in every block that
  uses it, step 3 names the archive the sealing of step 1 printed, and step
  2 carries the `--skip-safety-backup` caveat. Test:
  `test_the_runbooks_commands_define_what_they_use` — RED first, shown
  against the runbook before the change (the broken `docker compose exec`
  line is named).
- Y8 (the read-back ran the whole archive into the helper's tmpfs):
  `9ff0d8e` — the listing is streamed member by member
  (`deploy/media_listing.py`, `python3 -c` in the helper), nothing is
  extracted, one member in memory at a time. Test:
  `test_the_archive_is_listed_by_streaming_and_never_extracted` — RED first
  (`list_archive` did not exist; the streaming pins fail on the old
  `tar -xf` variable). The same commit's round of restore tests exposed a
  platform gap the tests carried since the round began: on the MSYS of this
  machine `sha256sum` marks a binary read with a star, so the harness now
  answers with the format of a Linux host
  (`SHA256SUM_OF_POSIX_HOST`, in `4716d62`).
- Y9, the lows: L1 `d3ba423` — the lock file is opened for appending and the
  holder rewrites it to its pid alone (no test named by the ruling; the
  lock tests pass); L2 `667a136` — the operator file refuses a name that
  only looks like one, with the name in the message, and the test tries
  EVERY name shape (kept, ignored, refused) — RED first, shown against the
  reader before the change; L3 `4716d62` — the restore says an exchange
  that did not run apart from displaced files (no `.displaced-` directory
  named where none exists) and its header carries the real order of the
  steps; the runbook half of L3 is in the Y7 commit; L4 `e4c159b` — six
  required values, three secrets of the smoke job, the CI restore named in
  the evidence, the ADR range in PROGRESS; L5 `b66d93a` — the pack removes
  the pieces a kill -9 left behind, so the watchdog's word is true; L6
  `d70bd10` — the role test pins `--username "$POSTGRES_USER"`, and the
  grants test says what is true about the default privileges (they are not
  fabricated by the re-grant; a dump made after the init script ran carries
  them) — truth pins, green on arrival as the ruling asked; L7 `182e579` —
  `read_body 15m`, one number with gunicorn's 900 s (test RED first), large
  blocks for the decrypting `dd`, and the tools of the stand-ins found on
  the host.
- Y10 (the rows that are partly): `931bf79` — the evidence and the PR row no
  longer claim "closed in full" for what was partly closed; the names-case
  test prints every name (in the L2 commit).
- Y11 (the upload smoke): `b705039` — the smoke pins what the application
  answers: the API 404 and the page form 403 on this base, where the
  endpoints do not exist yet and the CSRF middleware refuses an anonymous
  POST without a token — verified with the test client before the pin; the
  ruling said 302 for the form, and that is not what the application
  answers here (the refusal of the CSRF middleware comes before the view's
  login redirect), so the closest state that keeps the guarantee was taken:
  an exact pin that a 502 or a 413 can never satisfy. The rebase onto main
  re-pins the codes of the real endpoints. Test: RED first, then the step
  in `ci.yml`.
- Y12 (the records): this commit — ADR-0054 carries the mechanics of the
  round, PROGRESS.md the commands and the counts, this file the closure.

## 5. The fifth round (the red `production-smoke` run on the fourth round's head, rulings N1–N4)

CI on `4010eab`, run 48341590253: five jobs green, `production-smoke` red.
The web container came up healthy (Y2 holds), then the release failed: the
worker died opening its persistent state database on the read-only root
(`_gdbm.error: [Errno 30] Read-only file system: 'celery.beat.Scheduler'`),
gunicorn 27 logged `[Errno 30] Read-only file system: '/home/travelbook/.gun…'`
for its control server while serving, and the verdict of the release script
was only "there is no previous release to return to … to see why".

- N1 (HIGH — the worker died on the read-only root): `a62efed` — the cause
  is in Celery's own CLI: in `celery worker` (celery/bin/worker.py of the
  installed Celery 5.7) the `-S` flag is `--statedb`, the path of the
  worker's state database, so the fourth round's `-S celery.beat.Scheduler`
  silently switched the state database ON and the shelve file it opened in
  the read-only working directory is what killed the worker. The flag that
  names the scheduler class of the embedded beat is `--scheduler`; the
  command now reads `celery … worker -B --scheduler celery.beat.Scheduler
  -l INFO` and the state database stays off on purpose (it keeps only
  revoked task ids between restarts, and nothing of this stack revokes
  across one); the in-memory scheduler writes no schedule file, so the
  worker opens nothing on the image root. Tests, RED first against
  `4010eab`:
  `test_the_worker_is_its_own_beat_without_a_file_scheduler` (rewritten to
  the correct behaviour — the fourth round's form enshrined the `-S` flag)
  and `test_every_place_the_worker_could_write_lies_on_a_mount_it_names`
  (new; pins the command whole, for the state database of the fourth round
  was a relative name no path-scan catches).
- N2 (MEDIUM — gunicorn's own files): `82e2993` — the directory gunicorn 27
  reads for its control server is `XDG_RUNTIME_DIR`
  (`_get_default_control_socket` in gunicorn/config.py; the fallback is
  `$HOME/.gunicorn`), and the heartbeat file of its workers is created in
  `worker_tmp_dir` (gunicorn/workers/workertmp.py). The compose file pins
  both on one tmpfs of the web container: `XDG_RUNTIME_DIR=/run/gunicorn`
  in the environment of web, `--worker-tmp-dir /run/gunicorn` on the
  command of the image, and the tmpfs `/run/gunicorn:mode=0700,uid=10001,
  gid=10001` (the uid of the application user). The environment of web and
  worker now differs in one documented value (only web runs gunicorn);
  the test of the three services was rewritten for that. Test, RED first:
  `test_the_files_gunicorn_writes_lie_on_the_tmpfs_the_compose_file_names`.
  Correction of the sixth round: this closure was checked against
  `compose.production.yaml` ONLY. The command it serves lives in the
  Dockerfile, which both stacks run, and the CI stack of the root
  `compose.yaml` was left with a command naming a directory nothing
  provided — the `docker` job of run 48395233814 died on it (section 7,
  V1). The "N2 done" of this section held for the production stack and
  forgot the CI stack.
- N3 (MEDIUM — the verdict named no cause): `dad0682` — before the verdict,
  `release_failed` asks `services_not_up` (containers found by the labels
  of Compose, as the smoke job finds them): a long-running service that is
  not running or not healthy, the one-shot migrate that did not end with 0;
  each named service has its last 20 log lines printed under its name, and
  the verdict names it: "ERROR: the release failed and there is no previous
  release to return to: worker did not stay up." A service that never got a
  container is not named (it never ran; `stack_state` shows the list).
  Test, RED first, on the stand-in harness of Y5/Y6 with a container that
  died while the stack was failing the wait
  (`test_a_failed_release_names_the_service_that_died_and_its_last_lines`):
  it asserts the verdict names the worker and NOT web, and that the
  worker's log lines were asked for.
- N4 (the records): this commit — ADR-0054 item 9 (the writable map of the
  stack) and the trued sentences of items 6 and 8, the runbook's first
  release step, the docstrings the fifth round made untrue, PROGRESS.md and
  this file true for the final head.

## 6. Commands (final state of the fifth round)

```
bash lanes/t.sh deploy tests/test_deploy_config.py -q -p no:cacheprovider
113 passed, 4 skipped (flock absent locally)          exit 0
python -m ruff check .                                exit 0
python -m ruff format --check .                       exit 0 (169 files)
DATABASE_URL=postgresql://travelbook@127.0.0.1:5433/lane_deploy \
python manage.py makemigrations --check --dry-run
No changes detected                                   exit 0
python -I tools/test_check_engineering_kit.py         exit 0 (OK)
python -I tools/check_engineering_kit.py .            exit 0 (211 files
hygiene-scanned, PASS)
bash -n deploy/*.sh deploy/postgres/init/01-app-role.sh   exit 0
```

The full suite is not run locally (the amended rule of 2026-12-08): the Lead
runs it in CI, together with the `production-smoke` job — which on this
branch must get past the health of web (the subject of Y2), the worker's
start on `--scheduler` and its steady state with the state database off (the
subject of N1), the gunicorn files on their tmpfs with no `[Errno 30]` in
the log (N2), the verdict of the rehearsed failed release naming its cause
(N3), the upload step with its pinned codes (Y11), and the release, backup,
restore, second release and rollback of the rehearsal. The build of the
image (Y2's collectstatic at build time) runs in the `docker` job of CI
only; this machine has no Docker (ADR-0013), so neither the build nor the
smoke was run here.

## 7. The sixth round (the red `docker` job and the red `production-smoke` of run 48395233814, rulings V1–V3)

CI on the fifth round's head (`b164bad`, run 48395233814): `security`,
`lint`, `engineering-kit`, `test` and `secret-scan` green; two jobs red.
The `docker` job died in the CI stack of the ROOT `compose.yaml`: `web-1 |
RuntimeError: /run/gunicorn doesn't exist. Can't create workertmp.` — the
fifth round had put `XDG_RUNTIME_DIR: /run/gunicorn` and the tmpfs into
`compose.production.yaml` ONLY, while the Dockerfile's CMD (shared by both
stacks) names `--worker-tmp-dir /run/gunicorn`, the root stack's `web` had
neither the variable nor the mount, and the image had no such directory.
The `production-smoke` job died in the step "The watchdog holds itself back
while a run holds the lock": `error while interpolating x-app.image:
required variable TRAVELBOOK_IMAGE is missing a value` — the step's
`docker compose … ps` ran without the variable in that step's own shell;
an earlier step had exported it, and a step's exports do not reach the
next step.

- V1 (HIGH — the image's command names a directory the image does not
  have): `80a6a32` — the image CARRIES `/run/gunicorn`, made for the
  application user (uid/gid 10001), mode 0700 (`install -d`), so
  gunicorn's command works wherever the image runs; in production the
  tmpfs overlays it. The `web` service of the root `compose.yaml` gets the
  same two declarations as production — `XDG_RUNTIME_DIR: /run/gunicorn`
  (merged over the shared environment anchor) and the tmpfs
  `/run/gunicorn:mode=0700,uid=10001,gid=10001`; nothing else of the root
  stack changed (it is not read-only and keeps its own image default).
  Tests, RED first against `b164bad`:
  `test_the_image_carries_the_directory_the_command_names_for_gunicorn`
  (the RUN line with owner and mode, after the `useradd`, before the CMD)
  and `test_both_stacks_agree_on_where_gunicorn_writes` (reads BOTH files
  and compares web's `XDG_RUNTIME_DIR` and the `/run/gunicorn` tmpfs entry
  — target and options; a later divergence of either file fails it):
  2 failed, then green.
- V2 (HIGH — a CI step that cannot run): `1cfc9a2` — the step reads
  `current` from the state file BEFORE its first compose call and exports
  `TRAVELBOOK_IMAGE="$current"`; the inline `TRAVELBOOK_IMAGE="$current"`
  on the final `up` is gone (one value for the whole step, which the
  capture below already receives). Every other step of the job was checked
  for a compose call without the variable in that step's own shell (the
  list is in the round report): all the others either export the variable
  at the top, prefix it on the call itself, or make no compose call at all
  — the scripts of `deploy/` keep a default of their own
  (`deploy/common.sh`), so the steps that only call the scripts needed
  nothing. Test, RED first against the head of V1
  (`test_every_smoke_step_defines_the_image_before_its_compose_calls`, in
  the style of the runbook's test for a command that cannot run): it
  failed on exactly the line CI died on
  (`the step 'The watchdog holds itself back …' calls compose without
  TRAVELBOOK_IMAGE in its own shell: test -n "$("${compose[@]}" ps …)"`),
  then green.
- V3 (the records): this commit — ADR-0054 item 9 (the writable map)
  names BOTH stacks and the directory the image carries, and names the
  fifth round's one-stack blind spot; the "N2 done" of section 5 above
  carries the correction; PROGRESS.md is true for the final head.

## 8. Commands (final state of the sixth round)

```
bash lanes/t.sh deploy tests/test_deploy_config.py -q -p no:cacheprovider
115 passed, 4 skipped (flock absent locally)          exit 0
python -m ruff check .                                exit 0
python -m ruff format --check .                       exit 0 (169 files)
DATABASE_URL=postgresql://travelbook@127.0.0.1:5433/lane_deploy \
python manage.py makemigrations --check --dry-run
No changes detected                                   exit 0
python -I tools/test_check_engineering_kit.py         exit 0 (OK)
python -I tools/check_engineering_kit.py .            exit 0 (211 files
hygiene-scanned, PASS)
bash -n deploy/*.sh deploy/postgres/init/01-app-role.sh   exit 0
```

The full suite is not run locally (the amended rule of 2026-12-08): the
Lead runs it in CI, together with the `docker` job — the image builds with
the carried `/run/gunicorn`, the CI stack of `compose.yaml` starts, migrates
and answers the probes (V1) — and the `production-smoke` job, which on this
branch must get past the watchdog-held step with its exported image (V2)
and everything section 6 lists. Only CI can prove the build, the CI stack
coming up and the smoke; the merge needs one green run with BOTH `test`
and `production-smoke` (and `docker`).
