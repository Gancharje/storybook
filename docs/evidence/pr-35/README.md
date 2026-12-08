# PR-35 evidence

The fix round on the independent part of PR-35, on the branch
`tb/pr-35-deployment-config`, base `b4a8619` (PR-03), review
`zcode-env/reviews/pr-35-review-v1.md` (BLOCK: 7 high, 12 medium, 5 low) with
the rulings K1–K10. Commands run on the development machine (Windows x64, Git
Bash, no Docker, no Make, no Caddy — ADR-0013) on 2026-12-08 and 2026-12-09,
through the lane wrapper (`lanes/t.sh deploy …`, database `lane_deploy`).
Nothing here contains secrets, server addresses or personal paths.

## 1. What this machine can and cannot prove

Verified here by a test that ran: every shell script of `deploy/` parses
(`bash -n`) and refuses its bad arguments; the archive of a backup is packed,
authenticated (HMAC-SHA256 over header, IV and ciphertext, verified before
any decryption) and refused when a byte was flipped — with the sum next to it,
without it, and with a rewritten sum; a wrong passphrase authenticates
nothing; the plaintext of a set never sits next to the archive; deploy.sh,
backup.sh and restore.sh run through their whole flow against a stand-in for
docker that logs every call, with real openssl, tar and sha256sum: the order
of the K3 comparison (counts before the migrations, `migrate --check`, at
least the rows after), a failed swap that starts nothing and names the
displaced database, a `--verify-only` that touches nothing of the volume, an
interrupted backup or release that restarts the application, the H5 record
exchange (A→B→B keeps A as the way back), the rollback's live-database
migration guard, and the refusal of a backup without an off-host target; the
watchdog holds itself back while a run holds the lock (with the real `flock`
where present, a stated skip where not), starts only one application service
with `--no-deps`, reports a living web as not ready instead of restarting it
(H4), tolerates data services that are still starting, and watches the
backup directory too; the Caddyfile, the compose file and the Dockerfile are
pinned by tests (body caps per route, timeouts, two database roles,
read-only roots, capability sets, gunicorn's command); the pin checker reads
`compose.production.yaml` and refuses a forged caddy digest; the hygiene
scanner reads the template and the Caddyfile.

Verified only by syntax or by reading: none beyond `bash -n` (everything
else above executed).

To be proven by CI (job `production-smoke`, real Docker on an Ubuntu
runner): the stack comes up, migrates and answers; the Caddyfile is accepted
by Caddy 2.11.9 and answers 413 over both caps and admits a multi-file
upload under the cap; the read-only roots, the tmpfs mounts and the
capability sets of postgres, redis and caddy work as written; the role the
application connects as has rolsuper, rolcreatedb, rolcreaterole false,
owns no table and is refused `ALTER TABLE … DISABLE TRIGGER`; the fresh-init
path of `deploy/postgres/init/01-app-role.sh`; the strict
`check --deploy --fail-level WARNING` in the running container (only
security.W021 stays, the owner's preload step, ADR-0054); a release that
fails half-way puts the previous release back; a re-deploy of the current
digest keeps the way back and the rollback reaches it; the watchdog holds
itself back during a real backup; the exclusive lock with the real `flock`
(the test of it skips on this machine: `flock` is not in Git Bash).

## 2. Commands (final state of the branch)

```
bash lanes/t.sh deploy tests/test_deploy_config.py -q -p no:cacheprovider
85 passed, 1 skipped (flock absent locally)           exit 0
bash lanes/t.sh deploy tests/tools/test_check_pins.py -q -p no:cacheprovider
30 passed                                             exit 0
uv lock --offline && uv lock --check --offline        exit 0 (PyYAML 6.0.4
declared for the dev group; the package was already locked for bandit)
python tools/check_licenses.py --update               exit 0 (91 packages,
only the lock hash changed)
python -I tools/test_check_engineering_kit.py         exit 0 (35 tests)
python -I tools/check_engineering_kit.py .            exit 0 (209 files
hygiene-scanned)
bash -n deploy/*.sh deploy/postgres/init/01-app-role.sh   exit 0
```

Full suite: not run locally, for CI (the amended rule of 2026-12-08); the
wrapper refuses it. The Lead runs it on GitHub's runner with the seventh job.

## 3. Findings of the review, and where each is closed

High H1–H4 (watchdog without a lock, restore comparison after migrate,
worker without `-B`, `timeout` on a shell function), H5 (erased `previous`),
H6 (swap under `if !`), H7 (a recovery path that could not work), M1–M4,
M6–M12 and L1–L5: each is closed on its commit below, with the test the
review named; M5 and the integration list stay deferred to the rebase (K9),
as do the smoke delivery of the reconciler and the assertion that a
multi-file upload creates photos. The per-finding list is in the report of
the round; the commits: `987804d` (watchdog and locks), `e2ab470` (restore,
release, backup under failure), `ef30977` (the records of the releases and
the rollback guard), `8fee633` (authenticated backup, off-host target, file
modes), `2853f0b` (the stack: caps, timeouts, roles, pins, hardening),
`d5893ac` (gates and smoke scenarios), and the records commit.
