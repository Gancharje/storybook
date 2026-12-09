# PR-35 evidence

The two fix rounds on the independent part of PR-35, on the branch
`tb/pr-35-deployment-config`, base `b4a8619` (PR-03), review
`zcode-env/reviews/pr-35-review-v1.md` (BLOCK: 7 high, 12 medium, 5 low) with
the rulings K1–K10, and review `zcode-env/reviews/pr-35-review-v2.md`
(BLOCK: 8 high, 7 medium, 3 low) with the rulings S1–S16. Commands ran on the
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
