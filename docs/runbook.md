# Runbook: the production stack

How the server runs TravelBook and what an operator does with it: deploy,
verify, back up, restore, roll back, release. It is written for one host with
Docker Compose (spec/08) and holds no address, name or value of a secret. The
real deployment is PR-36: until it has run on the server over public HTTPS,
nothing here is a claim that the site is up (G6).

## What is here

| File | What it is for |
|---|---|
| `compose.production.yaml` | The stack: `web`, `worker`, `postgres`, `redis`, `caddy`, and `migrate`, a one-shot that runs before the others |
| `Caddyfile` | The proxy: the only public entrance, TLS by automatic certificate |
| `.env.production.example` | Template of the environment file; copy it to the server, never commit a copy |
| `deploy/deploy.sh` | Puts one image, named by digest, on the server |
| `deploy/rollback.sh` | Puts a previous release back |
| `deploy/backup.sh` | Reads, verifies and encrypts a backup; copies it off the host |
| `deploy/restore.sh` | Verifies a backup by restoring it; replaces database and files with it |
| `deploy/watchdog.sh` | Restarts a hung application, reports everything else; for a timer |
| `deploy/manage.sh` | A management command in the web container (`createinvite`) |
| `deploy/postgres/init/01-app-role.sh` | Makes the role the application connects as, on the first start of an empty database |
| `deploy/common.sh` | The functions the scripts share; not a command |
| `deploy/known_migrations.py` | Reads, in an image, which migrations of a backup it does not know |
| `deploy/backup_crypto.py` | Computes and verifies the authentication of a backup archive; not a command |
| `deploy/smoke_state.py` | Synthetic state for the smoke test in CI; never used on a server |
| `deploy/systemd/` | A timer each for the backup and the watchdog |
| `.github/workflows/release.yml` | Builds and pushes the image of a commit of `main`, by hand |
| `tests/test_deploy_config.py` | Everything above that can be checked without Docker |
| CI job `production-smoke` | The stack with the scripts, in GitHub Actions |

Every script of `deploy/` exits 0 when it succeeded, 1 when something failed
(the message says what, and what was or was not changed), and 2 when the
arguments are wrong or a confirmation is missing. The watchdog reports with 1
and stays quiet with 0; its systemd unit turns red on the 1.

## Prerequisites

### On the owner's side

In this order; each one blocks what comes after it.

1. **The host.** The server that was provided: 4 vCPU, 8 GB of memory, at
   least 80 GB of disk, a current Debian or Ubuntu with systemd, reachable
   over SSH. Its clock must be right (TLS and certificates need it).
2. **On the host:** `git`, `python3` (step 4 below makes the secrets with it),
   Docker Engine with the Compose plugin (`docker compose` version 2 or later),
   `curl`, `openssl`, `awk`, `rsync`, `flock` (in `util-linux`; the scripts
   refuse to run without it), and the standard `tar`, `sha256sum`,
   `find`. `rsync` is needed only when a backup target is configured.
3. **A host name** that resolves to the public address of the server (an A or
   AAAA record), final and correct before the first release: the certificate is
   asked for the name in the environment file.
4. **The network:** inbound TCP 80 and 443 open, at the provider and on the
   host; outbound 443 to GitHub, to `ghcr.io` and to `api.runware.ai`.
5. **Access:** a dedicated deploy key for SSH. The password that was sent
   earlier is rotated first, and password login is disabled only after the key
   is proven to work (ADR-0010). The agent never reads the credentials.
6. **Secrets, made outside the repository:** the signing key and the database
   password of the application (made on the server, step 4 below), and the
   passphrase of the backups (step 5). The passphrase must also be in the
   password manager of the owner: without it the backups open for nobody.
7. **The registry:** the release workflow pushes to `ghcr.io/<owner>/<repository>`.
   Decide whether the package is public or private. The repository is public
   and the image holds only its code and the fonts, so public needs nothing
   more. A private package needs a token with `read:packages` alone, put on
   the server with `docker login` and never into a file of the repository.
8. **A backup target outside the host:** a directory that is mounted on the
   server (network or encrypted storage), or `user@host:/path` reached over
   SSH with a key of its own. The backup fails while no target is set: a
   backup that stays on this host is lost with it. `--no-copy` says on
   purpose that this run stays on the host. For a target over SSH, pin the
   host key first, and check its fingerprint through a channel you trust:
   `sudo sh -c 'ssh-keyscan -t ed25519 <the target host> >> /root/.ssh/known_hosts'`.
   The key belongs in ROOT's `known_hosts`, for the copy runs as root (the
   timer), and the copy refuses a host that is not pinned there
   (`StrictHostKeyChecking=yes`). Nothing is bought for the target by this
   project.
9. **On GitHub:** an environment named `release` with protection rules (at
   least one reviewer who must approve, and `main` as the only deployment
   branch), and the check `production-smoke` added to the required checks of
   the ruleset of `main`.
10. **For paid processing only:** the Runware key, handed over through a
    protected channel; a cap per project in USD; and a written decision which
    budget pays for the live test on the server. The deployment creates no
    budget: the development authorisation of $5 is not extended by it.

### On the server

As the user that runs Docker, from a checkout of the repository at
`/opt/travelbook`, on the commit that is released.

1. **Checkout.** `git clone` the repository to `/opt/travelbook` and check out
   the commit the release workflow names (or the same commit on `main`). The
   checkout holds no `.env` file and never will.
2. **Directories.** Root, readable by root only:
   `sudo mkdir -p -m 700 /etc/travelbook /var/lib/travelbook /var/backups/travelbook`
3. **Environment file.** `sudo cp .env.production.example /etc/travelbook/travelbook.env`
   then `sudo chmod 600 /etc/travelbook/travelbook.env`. Fill in the six
   values marked REQUIRED. Secrets hold letters, digits, `-` and `_` only: one
   of them becomes part of `DATABASE_URL`, and Compose would expand a `$`.
4. **The three secrets of the application**, made on the server and pasted
   into the file:
   `python3 -c 'import secrets; print(secrets.token_urlsafe(48))'` for
   `DJANGO_SECRET_KEY` (at least 50 characters; a pattern or a placeholder is
   refused at start-up), and two database passwords, each
   `python3 -c 'import secrets; print(secrets.token_urlsafe(24))'`:
   `POSTGRES_PASSWORD` for the owner of the database, which migrate and the
   backups connect as, and `POSTGRES_APP_PASSWORD` for the role the
   application itself connects as, which can change rows and nothing else.
   The role is made on the first start of an empty database by
   `deploy/postgres/init/01-app-role.sh` (mounted into the database
   container); on a data directory that already exists from an older
   deployment of this stack, run the script once by hand in the database
   container of the running stack (`travelbook-postgres-1` is the name the
   project gives it):
   `sudo docker exec travelbook-postgres-1 /docker-entrypoint-initdb.d/01-app-role.sh`.
5. **The passphrase of the backups**, a long line of your own in
   `/etc/travelbook/backup-passphrase`, `chmod 600`, and the same line in the
   password manager. It seals every backup (AES-256-CTR, authenticated with
   HMAC-SHA256 before anything is decrypted; `deploy/backup_crypto.py` and
   `docs/decisions.md`, ADR-0054, say how). Without it the backups open for
   nobody; without the authentication a changed archive is refused, and the
   sum next to an archive catches one that was replaced as a whole — keep
   that sum where the archive is not.
6. **The registry**, for a private package only:
   `docker login ghcr.io` with the token that reads packages.
7. **Operator settings**, when they differ from the defaults, in
   `/etc/travelbook/operator.env` (no secret belongs in it). Names and defaults
   are at the end of `.env.production.example`: `TRAVELBOOK_BACKUP_TARGET`,
   `TRAVELBOOK_BACKUP_KEEP_DAYS`, `TRAVELBOOK_BACKUP_TARGET_KEEP_DAYS`, and
   the paths. The scripts read them from their own environment.
8. **Timers.** `sudo cp deploy/systemd/* /etc/systemd/system/` then
   `sudo systemctl daemon-reload && sudo systemctl enable --now travelbook-watchdog.timer travelbook-backup.timer`.
   Without systemd, two lines in cron run `deploy/watchdog.sh` every minute
   and `deploy/backup.sh` at night, under `flock`.

## Deploy

Releases are made by the workflow, not on the server.

1. On GitHub: Actions, **Release**, **Run workflow**, on `main`, with a name
   for the release. The workflow does nothing on any other branch and waits
   for the reviewer of the `release` environment. It builds the image of the
   exact commit, pushes it, and writes into the summary of the run the
   reference to deploy: `ghcr.io/<owner>/<repository>@sha256:<64 hex digits>`,
   with the commit and the platform.
2. On the server, in the checkout of that commit, with the reference from the
   summary:

   ```sh
   sudo -E bash deploy/deploy.sh ghcr.io/<owner>/<repository>@sha256:<64 hex digits>
   ```

   A tag is refused: only a digest, or the ID of an image already on the host,
   is accepted. What happens: the image is pulled; if the database runs, web
   and worker are stopped and a backup is read first (the site pauses for the
   time of the reading); the stack starts on the new image with the migrations;
   the probes are asked inside the network and through the proxy over TLS; the
   backup is verified and encrypted. The release is recorded for the rollback.
3. **The first release** is the same command. There is no data to lose yet, so
   no backup is read, and there is no previous release to return to: if the
   checks fail, the stack is left as it is, the verdict names the service
   that did not stay up and prints its last lines, and the rest of the
   picture is in its logs
   (`docker compose -f compose.production.yaml ps`, `logs`).
4. **When a release fails** on a server that already served: the script puts
   the previous release back at once and says so. Migrations the failed release
   had applied stay applied. The backup read before the release is kept; with
   it, `deploy/restore.sh` goes back to the state of before.

`--skip-https-check` starts the release without the check through the proxy:
use it only before the name resolves to the server, and know that nothing then
shows that HTTPS works.

The certificates of the proxy live in the volume `caddy_data` and survive
restarts of the container.

## Verify

After a release, and whenever something looks wrong:

```sh
curl --fail https://<the host name>/healthz     # {"status": "ok"}
curl --fail https://<the host name>/readyz      # {"status": "ok", "checks": {...}}
sudo systemctl list-timers 'travelbook-*'
sudo journalctl --unit travelbook-watchdog.service --since today
```

What each one shows:

* `/healthz` answers as long as the process answers. `/readyz` answers `ok`
  only when the database answers, the private storage is writable and the
  broker is up; a `503` means one of them does not. The probes disclose
  nothing about users or settings.
* The watchdog runs every minute and turns red (`systemctl status
  travelbook-watchdog`) when something needs a person: a service that is not
  running, little disk, no backup for more than 26 hours, or a backup set left
  in plaintext under `/var/backups/travelbook`.
* That the deployed code is the released one: `sudo cat /var/lib/travelbook/current`
  shows the image, its ID, the commit it was built from and the backup read
  before it.

From outside, before the gate is passed (AC31, AC34): the sign-in page over
HTTPS, a private page that leads to the sign-in, `/api/v1/trips` answering 401
without a session, and a file of a trip answering 404 to everybody but its
owner. The job `production-smoke` asserts all of this in CI, on a name that
resolves to nobody.

## Back up

```sh
sudo bash deploy/backup.sh              # now: read, verify, encrypt, copy off the host
sudo bash deploy/backup.sh --no-copy    # kept on this host only
```

The timer does the same every night at 03:30 UTC. What a run does:

1. Web and worker are stopped: nothing is written between the database and the
   files (a running job may finish first). The database is read with
   `pg_dump`, every private file with `tar`.
2. Web and worker start again. From here the site serves.
3. The set is verified by restoring it: the dump into a scratch database that
   is compared table by table with the recorded row counts, the archive read
   back and compared file by file. A backup that fails here is not a backup.
4. The set is encrypted into `/var/backups/travelbook/travelbook-<time>.tar.enc`
   while it streams (its plaintext is never a file next to the archive),
   authenticated, and the plaintext set is removed. The SHA-256 of the
   archive sits next to it.
5. The archive and its sum are copied to the target and the copy is read
   back. A run without a target fails: set one, or pass `--no-copy` on
   purpose.

* **Retention:** 14 days on the host, 30 days on a target that is a directory
  of this host; a target on another host keeps its copies until they are
  removed there. Only files named by these scripts are ever removed.
* **The broker is not backed up.** It holds job identifiers only; the database
  is authoritative, and the reconciler of the durable jobs rebuilds the queue
  from it (ADR-0034) -- the worker runs that reconciler itself, which is why
  after a restore the queued work is delivered again.
* **Recovery point:** the last backup, so at most a day of work with the timer
  alone, and a release always reads one before it changes anything.
  **Recovery time:** not measured on the server. It is the duration of a
  restore (below); PR-36 records it. One server is no high availability.
* **Deletion:** a backup keeps what was deleted after it was made, until it
  expires. That limit is disclosed with the deletion (AC28).

## Restore

A restore replaces the database and every private file with what a backup
holds. Two commands, in this order:

```sh
sudo bash deploy/restore.sh --verify-only /var/backups/travelbook/travelbook-<time>.tar.enc
sudo bash deploy/restore.sh /var/backups/travelbook/travelbook-<time>.tar.enc --yes
```

`--verify-only` restores the dump into the scratch database and reads the
archive back, compares both with what the backup recorded, and changes
nothing. The second command does the same and then:

1. Web and worker are stopped and the state that is about to be replaced is
   backed up first (the same format; it stays as a backup). `--skip-safety-backup`
   waives this for a state that cannot be read; use it only then.
2. The files of the backup are brought in next to the old ones and compared;
   the database is renamed away and a new one is restored under its name; the
   broker is emptied; the files are swapped. If the database cannot be
   restored, the one from before is put back, the broker keeps its messages
   and nothing is replaced.
3. Migrations run forward, to the image of the current release: a backup made
   by a newer release than the image is refused before anything changes. The
   tables and the files are compared with the backup again, on the live system.
4. The stack starts and the probes are checked, inside and through TLS.
5. Only then the displaced database and the displaced files are dropped.

**When it fails after the swap** (step 2 to 4): the script names what it
kept — the database `travelbook_displaced_<number>` and, in the volume of
the private files, one of two states: when the exchange of the files ran,
the directory `.displaced-<time>` holds the files from before and the files
of the backup are live at the root; when it did not run, the files from
before are untouched at the root and the files of the backup are in
`.incoming-<time>`. The stack is left stopped; nothing is started on a
half-restored state. One sequence brings the state from before back, run
in the checkout:

1. **Keep the safety backup.** It is still a set in plaintext under
   `/var/backups/travelbook/.set-*`; the failed run names the directory.
   `sudo bash deploy/backup.sh --finalize <that directory> --no-copy` verifies
   and encrypts it; if the sealing fails, it is run again, not given up.
2. **Make room for the restore.** When the failed run ran with
   `--skip-safety-backup`, there is no such set: step 1 has nothing to seal,
   and the displaced state below is the only way back. A new restore refuses
   to start while a directory of an interrupted run is in the volume. Drop
   the displaced database (its name is in the output of the failed run) in
   the database container of the project (`travelbook-postgres-1`):

   ```sh
   sudo docker exec travelbook-postgres-1 psql --username travelbook \
     --dbname postgres \
     --command 'DROP DATABASE travelbook_displaced_<number>'
   ```

   and delete the directories in the volume. `TRAVELBOOK_IMAGE` is the
   reference of the image the stack runs; the record of the current release
   names it, and it is defined here before its first use:

   ```sh
   TRAVELBOOK_IMAGE=$(awk -F= '/^IMAGE=/{print $2; exit}' /var/lib/travelbook/current)
   sudo docker run --rm \
     --mount type=volume,source=travelbook_private-media,target=/restore \
     "$TRAVELBOOK_IMAGE" \
     rm -rf -- /restore/.displaced-<time> /restore/.incoming-<time>
   ```

3. **Restore the state from before.** `sudo bash deploy/restore.sh <the
   archive that the `--finalize` of step 1 printed> --yes`

**When the restore is done and only the seal fails** (the script says "the
restore is in place and the stack serves"): nothing is half-replaced, and no
recovery is needed. The safety backup stays as a plaintext set; seal it when
the cause is found: `sudo bash deploy/backup.sh --finalize <the set>
--no-copy`.

Or, without an archive, the state from before goes back by hand: in `psql`,
the command of step 2 above with `ALTER DATABASE travelbook_displaced_<number>
RENAME TO travelbook` after dropping the restored one; and for the files a
container of the image the stack runs, with the volume mounted, moving the
entries of `.displaced-<time>` to the root (`TRAVELBOOK_IMAGE` is defined
before its first use, as in step 2):

```sh
TRAVELBOOK_IMAGE=$(awk -F= '/^IMAGE=/{print $2; exit}' /var/lib/travelbook/current)
sudo docker run --rm \
  --mount type=volume,source=travelbook_private-media,target=/restore \
  "$TRAVELBOOK_IMAGE" \
  sh -c 'cd /restore/.displaced-<time> && mv -- ./* ./.[!.]* ./..?* /restore/'
```

When the exchange of the files had not run, there is no `.displaced-<time>`:
the files from before never left the root, and only what was being brought in
is removed — the container above with `rm -rf -- /restore/.incoming-<time>`.
Going forward again after the cause is fixed is the other way: there is nothing
to undo; remove the kept state when the site answers (below).

Remove what a failed restore kept, once all is well: drop the database with
`psql`, and delete `.displaced-<time>` and `.incoming-<time>` from the volume.
A new restore refuses to start while such a directory is there.

## Roll back

```sh
sudo bash deploy/rollback.sh                                   # the release before the current one
sudo bash deploy/rollback.sh ghcr.io/<owner>/<repository>@sha256:<64 hex digits>
```

Only the image changes. The database is not touched and no migration is
reversed: reversing one would erase data. When the release that is left had
applied migrations, the older image runs against the newer schema from then
on. That is safe when the migrations only add tables or columns. The script
refuses and lists them; `--allow-newer-schema` says that they do. When they
do not, the way back is the backup read before that release:
`deploy/restore.sh <that archive> --yes`, which replaces the data as well.

The migration rule for every release, so that a rollback stays possible: a
migration that removes or rewrites data is a separate release with its own
backup and the explicit approval of the owner (spec/08).

The record of the releases is in `/var/lib/travelbook/current` and
`/var/lib/travelbook/previous`.

## Who may have an account, and what is paid

* **Accounts are made by invitation only.** This is fixed by the production
  profile of the application, not by a variable. One invitation, one person:
  `sudo bash deploy/manage.sh createinvite`. The code is shown once, in that
  terminal only, and expires after `INVITE_VALID_DAYS` days. A person who lost
  a passphrase: `sudo bash deploy/manage.sh changepassword <name>`.
* **Nothing paid runs by default.** `LLM_MODE=offline` and
  `ART_PROVIDER=local` in the environment file: every page and every upload
  works, no provider is called. For paid processing the owner sets the mode,
  the key and `PROJECT_BUDGET_USD`, the most one project may spend, and
  restarts with `deploy/deploy.sh <the current digest>` so that the containers
  read the file again. The application has no cap over all projects of a
  deployment yet: every invited project may spend up to the project cap. Keep
  the invitations few until there is one.
* **Rate limits and the invitation throttle** are the application's (PR-30).
  The proxy caps the size of a request body per route and answers 413 before
  the application sees it: the upload routes of the assets take one batch
  (10 files x MAX_IMAGE_BYTES, plus the multipart frame, up to
  `TRAVELBOOK_UPLOAD_MAX_BYTES`, 256 MiB), every other route 1 MiB. The application
  keeps enforcing the byte cap of a photo and the count of a batch. It also
  bounds the time a request may take, on both sides of it (the Caddyfile and
  `--timeout` of gunicorn; the numbers and their reasons in ADR-0054).

## What is kept, and for how long

* Container logs: Docker keeps 5 files of 10 MB per container. The access log
  of the proxy is among them: addresses of visitors and the paths asked for,
  cookies and authorisation headers left out. The path of a private file is an
  opaque name that opens nothing without the session of its owner.
* Backups: as above, under *Back up*.
* The state replaced by a restore: dropped when the restore is verified.
* The broker: its queue survives a restart of the container (append-only file
  on its volume, `--appendonly yes`); a restore empties it, and the queue is
  rebuilt from the database (ADR-0034).

## What is not verified here

The development machine has no Docker (ADR-0013). Everything that can be read
was read: `tests/test_deploy_config.py` parses the Compose file and the
workflows, renders the stack with the template and runs the deployment
checklist of Django on it, exercises the archive of a backup (encrypted,
authenticated, opened, refused when changed), and refuses the scripts their
bad arguments. **The stack was not run on the development machine, and no
version of Caddy has read the Caddyfile yet.** The first run of the job
`production-smoke` in CI is the first run of the stack, of the proxy, and of
the scripts against Docker; what it shows is recorded with PR-36, and so are
the restore on the server and its duration.
