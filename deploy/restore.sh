#!/usr/bin/env bash
# Restore of a backup: the database and every private file are replaced by
# what the backup holds.
#
#   deploy/restore.sh --verify-only ARCHIVE  restore into a scratch database and compare; nothing changes
#   deploy/restore.sh ARCHIVE --yes [--skip-safety-backup] [--skip-https-check]
#
# ARCHIVE is a travelbook-<time>.tar.enc made by deploy/backup.sh, with its sum
# next to it when it has one. What happens, in this order:
#   1. the archive is decrypted and every sum is checked, outside and inside;
#   2. the image of the current release must know every migration of the
#      backup: the database is brought up to the image, never the reverse;
#   3. the backup is restored into the scratch database and compared table by
#      table; the archive of the files is read back and compared file by file.
#      --verify-only ends here, with nothing changed;
#   4. web and worker are stopped and the state that is about to be replaced
#      is backed up first, unless --skip-safety-backup says not to;
#   5. the files of the backup are brought in next to the old ones and
#      compared; the database is renamed away and a new one is restored in
#      its place; the broker is emptied; the files are swapped;
#   6. migrations run forward; tables and files are compared with the backup
#      again, on the live system; the stack is started and checked;
#   7. only then the displaced database and the displaced files are dropped.
# When 5 fails, nothing runs on and nothing is started: the run names the
# displaced database and where the files of each state are (docs/runbook.md,
# Restore). When 6 fails it is kept and named, and the operator decides.
# When only the seal of the safety backup fails, the restore serves and the
# set stays for a later --finalize.

source "$(dirname "$0")/common.sh"
umask 077

usage() {
    cat >&2 <<'USAGE'
Usage:
  deploy/restore.sh --verify-only ARCHIVE  restore into a scratch database and compare
  deploy/restore.sh ARCHIVE --yes [options]
    --skip-safety-backup  do not back up the state that is replaced
    --skip-https-check    do not ask the probes through the proxy over TLS
USAGE
}

archive=""
verify_only=no
confirmed=no
safety=yes
check_tls=yes
while [ $# -gt 0 ]; do
    case "$1" in
        --verify-only) verify_only=yes ;;
        --yes) confirmed=yes ;;
        --skip-safety-backup) safety=no ;;
        --skip-https-check) check_tls=no ;;
        -h | --help)
            usage
            exit 0
            ;;
        -*)
            usage
            exit 2
            ;;
        *)
            [ -z "$archive" ] || { usage; exit 2; }
            archive="$1"
            ;;
    esac
    shift
done
[ -n "$archive" ] || { usage; exit 2; }
# Asked for first: whoever forgets --yes is told so before anything is looked at.
if [ "$verify_only" = no ] && [ "$confirmed" = no ]; then
    say "a restore replaces the database and every private file: it runs only with --yes, or as --verify-only."
    usage
    exit 2
fi
[ -f "$archive" ] || die "there is no archive at $archive"

check_prerequisites
require_programs tar sha256sum
if [ "$check_tls" = yes ]; then require_programs curl; fi
state_init
acquire_lock
backup_directory
encryption_options

# The image that the restored database is brought up to, and that then runs.
image="$(state_read current IMAGE)"
[ -n "$image" ] ||
    die "no release is recorded on this host: deploy a release first (deploy/deploy.sh), then restore into it"
id="$(image_id "$image")"
image_before="$(running_image_id web)"

# What this restore works with. Both times have a fixed shape and are never
# taken from anywhere else.
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
incoming=".incoming-$stamp" # the files of the backup, brought in first
displaced_media=".displaced-$stamp" # the files from before, until all is verified
displaced_database="${DATABASE}_displaced_$(date -u +%Y%m%d_%H%M%S)"

work="$(new_set_directory)"
phase=reading # reading: nothing replaced | swapped: the backup is in place
stopped=no # web and worker were stopped for the restore and not started since
incoming_created=no # the files of the backup were brought into the volume
media_swapped=no # the files of the backup are live at the root of the volume
displaced_kept=no # a displaced database exists under $displaced_database
set_on_disk="" # the backup of the state that is replaced, until it is sealed

finish() {
    local status=$?
    set +e
    trap - ERR
    if [ -n "$work" ] && [ -d "$work" ]; then remove_set_directory "$work"; fi
    if [ "$phase" = reading ]; then
        # Nothing was replaced: what was brought in goes, and the application
        # that was stopped for the restore serves again. A --verify-only never
        # brought anything in, and nothing of the volume is touched.
        if [ "$incoming_created" = yes ] &&
            [ -n "$(docker volume ls --quiet --filter "name=^${PROJECT}_private-media$")" ]; then
            media_container "$id" rw rm -rf -- "/restore/$incoming" ||
                say "WARNING: /restore/$incoming is still in the volume of the private files: remove it (docs/runbook.md, Restore)"
        fi
        if [ "$stopped" = yes ] && [ -n "$image_before" ]; then
            say "starting the application again"
            start_stack "$image_before" || say "ERROR: the application is down: deploy/deploy.sh <image>"
        fi
    elif [ "$phase" = done ] && [ "$status" -ne 0 ]; then
        # The restore is whole and serves; only the seal of the safety backup
        # failed (ruling S15). Nothing is half-replaced here, and the word
        # "unfinished" would send the operator into a recovery that is not
        # needed.
        say "the restore is in place and the stack serves: what failed is the sealing of the backup of the replaced state (see above)."
    elif [ "$status" -ne 0 ]; then
        say "the restore did not finish (see above). Nothing is started: web and worker stay stopped."
        if [ "$displaced_kept" = yes ]; then
            say "The database holds what the backup restored. The state from before is database"
            say "$displaced_database and, in the volume of the private files,"
            if [ "$media_swapped" = yes ]; then
                say "the directory $displaced_media: it holds the files from before, and the files of"
                say "the backup are live at the root."
            else
                # The exchange of the files did not run: no displaced
                # directory exists, and naming one would send the operator
                # looking for it (ruling L3).
                say "a root left untouched -- the exchange of the files did not run: the files from before"
                say "are live at the root, and the files of the backup are still in /restore/$incoming."
            fi
            say "To go back, or to finish by hand: docs/runbook.md, Restore."
        else
            say "Nothing was replaced. The directory /restore/$incoming of the volume of the private"
            say "files holds what was being brought in. Next steps: docs/runbook.md, Restore."
        fi
    fi
    if [ -n "$set_on_disk" ] && [ -d "$set_on_disk" ]; then
        say "the backup of the replaced state was not sealed and is kept in $set_on_disk (plaintext, owner root only)."
        say "After the cause is fixed: deploy/backup.sh --finalize $set_on_disk"
    fi
    exit "$status"
}
trap finish EXIT
# The signals of a dropped connection are turned into exits, so that the EXIT
# trap still runs: it starts nothing on a half-restored state and names what
# was kept.
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

# Brings the archive of a backup into a directory of the volume, from the
# standard input, and lists what was written.
EXTRACT='set -eu; cd /restore && mkdir "$1" && tar -C "$1" -xf - && cd "$1" && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 -r sha256sum'

# Exchanges the root of the volume with the directory brought in: everything at
# the root moves into the displaced directory, then everything of the incoming
# directory moves to the root. Renames on one file system, in that order.
SWAP='set -eu
cd /restore
incoming="$1"
displaced="$2"
test -d "$incoming"
test ! -e "$displaced"
mkdir "$displaced"
for entry in ./* ./.[!.]* ./..?*; do
    if [ -e "$entry" ] || [ -L "$entry" ]; then
        case "$entry" in
            "./$incoming" | "./$displaced") ;;
            *) mv -- "$entry" "$displaced/" ;;
        esac
    fi
done
cd "$incoming"
for entry in ./* ./.[!.]* ./..?*; do
    if [ -e "$entry" ] || [ -L "$entry" ]; then mv -- "$entry" /restore/; fi
done
cd /restore
rmdir "$incoming"'

# Renames the database away and restores the dump into a new one with its
# name. Returns 1 when the database from before is back under its name and
# nothing was replaced, 2 when the half-restored state is left standing. In
# both cases ``displaced_kept`` says whether a displaced database exists, and
# the caller starts nothing (found by the review: under ``if !`` neither
# ``set -e`` nor the ERR trap fire, a failed DROP hid the displaced database,
# and the failure still ended in starting web and worker on it).

# The grants of the role of the application, handed again in the database the
# dump brought: they ride in the dump only when the backup was made after the
# role existed, and the application must be able to read whatever comes back
# (ruling S14). The role lives in the cluster, not in the database, so the
# guard asks for it there; a cluster from before the role gets no grants and
# no failure.
reapply_app_grants() { # $1 = the database
    sql "$1" >/dev/null <<'SQL'
SELECT 'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO travelbook_app'
    WHERE EXISTS (SELECT FROM pg_roles WHERE rolname = 'travelbook_app') \gexec
SELECT 'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO travelbook_app'
    WHERE EXISTS (SELECT FROM pg_roles WHERE rolname = 'travelbook_app') \gexec
SQL
}

swap_database() { # $1 = the dump
    # The statements report what they did on their output; it is not wanted here.
    sql postgres --command "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '$DATABASE' AND pid <> pg_backend_pid();" >/dev/null
    if ! sql postgres --command "ALTER DATABASE $DATABASE RENAME TO $displaced_database;" >/dev/null; then
        return 1
    fi
    displaced_kept=yes
    if ! sql postgres --command "CREATE DATABASE $DATABASE OWNER $DATABASE_USER;" >/dev/null; then
        sql postgres --command "ALTER DATABASE $displaced_database RENAME TO $DATABASE;" >/dev/null || return 2
        displaced_kept=no
        return 1
    fi
    if ! compose exec -T postgres pg_restore --username "$DATABASE_USER" --dbname "$DATABASE" \
        --exit-on-error <"$1"; then
        say "the restore into the new database failed: the database from before goes back"
        # The clients of the restored database were terminated with the old
        # ones, but a connection that opened in between keeps the drop from
        # working: end it, then drop.
        sql postgres --command "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '$DATABASE' AND pid <> pg_backend_pid();" >/dev/null || true
        if ! sql postgres --command "DROP DATABASE $DATABASE;" >/dev/null; then
            say "the half-restored database stays as $DATABASE: drop it by hand (docs/runbook.md, Restore)"
            return 2
        fi
        if ! sql postgres --command "ALTER DATABASE $displaced_database RENAME TO $DATABASE;" >/dev/null; then
            say "the database from before stays as $displaced_database: rename it by hand (docs/runbook.md, Restore)"
            return 2
        fi
        displaced_kept=no
        return 1
    fi
    if ! reapply_app_grants "$DATABASE"; then
        say "WARNING: the grants of travelbook_app could not be handed again: web cannot read the tables of the restored database (docs/runbook.md, Restore)"
    fi
}

# The migrations a backup records that the application of an image does not
# know are asked in the image itself: unknown_migrations, in common.sh.

# ---- 1. open and check --------------------------------------------------------
say "opening $archive"
backup_unpack "$archive" "$work"

# ---- 2. the image knows every migration of the backup -------------------------
unknown="$(unknown_migrations "$image" "$work/migrations.txt")" ||
    die "the migrations of the backup could not be compared with the image $image"
[ -z "$unknown" ] || die "the backup was made by a newer release. Unknown to $image:
$unknown"

# ---- 3. verify by restoring ---------------------------------------------------
say "verifying the backup by restoring it"
backup_verify "$work" "$id" 1>&2
if [ "$verify_only" = yes ]; then
    phase=done
    say "the backup restores: the tables have the recorded row counts and every file reads back. Nothing was changed."
    exit 0
fi

# Nothing of an interrupted restore may be in the volume: it would be replaced.
leftover="$(media_container "$id" ro sh -c \
    'cd /restore && find . -maxdepth 1 \( -name ".incoming-*" -o -name ".displaced-*" \) -print -quit' sh)"
[ -z "$leftover" ] ||
    die "$leftover is in the volume of the private files: an earlier restore was interrupted (docs/runbook.md, Restore)."

# ---- 4. stop, and keep what is replaced ---------------------------------------
stopped=yes
if [ "$safety" = yes ]; then
    is_running postgres || die "the stack is not running: start it (deploy/deploy.sh) so that the current state can be backed up, or pass --skip-safety-backup"
    say "backing up the state that is about to be replaced"
    # In this process, under the lock it holds (see capture_backup): a child
    # that opened the lock file again would wait for ever on it.
    if ! set_on_disk="$(capture_backup)"; then
        die "the state that was to be replaced could not be backed up: the restore stops here and nothing was replaced"
    fi
else
    stop_application
fi

# ---- 5. bring the files in, compare, swap -------------------------------------
# Marked BEFORE the extract: a run killed in the middle of it leaves the
# directory of the incoming files in the volume, and the trap removes it -- a
# leftover there blocks every further restore (ruling S15).
incoming_created=yes
if ! media_container "$id" rw sh -c "$EXTRACT" sh "$incoming" <"$work/media.tar" >"$work/incoming.sha256" ||
    ! diff "$work/incoming.sha256" "$work/media.sha256" >/dev/null; then
    die "the files of the backup could not be brought in unchanged: nothing was replaced"
fi
if ! swap_database "$work/database.dump"; then
    # The database is the way swap_database left it, and web and worker stay
    # stopped: on a half-restored database the application must not serve
    # (found by the review: the failure still ended in starting them).
    phase=swapped
    die "the database could not be restored (see above)"
fi
# From here the backup is in the database (ruling Y6): the phase ``swapped``
# is set before the broker is emptied, so a failure of the flush takes the
# branch that names the displaced database and starts nothing on the mixed
# state -- the database of the backup under the files of before.
phase=swapped
# The broker holds job identifiers of the state from before: it is emptied
# only now, when the restored database is the one that stays, so that the
# reconciler of the application rebuilds the queue from it. A flush before a
# failed swap would have emptied the broker of a state that kept serving.
if ! compose exec -T redis redis-cli FLUSHALL >/dev/null; then
    die "the broker could not be emptied: the database of the backup is in place and web and worker stay stopped (docs/runbook.md, Restore)"
fi
if ! media_container "$id" rw sh -c "$SWAP" sh "$incoming" "$displaced_media"; then
    die "the private files could not be exchanged: the database holds the backup, the files from before are in /restore/$displaced_media or at the root, the others in /restore/$incoming (docs/runbook.md, Restore)"
fi
media_swapped=yes

# The row counts are checked twice on purpose. Right after the swap the
# restored database is the backup exactly; after the migrations it must still
# hold every domain table of the backup with at least its rows, plus what the
# migrations add (ruling K3: the comparison that counted every table failed
# every restore of an older backup onto a newer release).
if ! diff <(row_counts "$DATABASE" | LC_ALL=C sort) <(LC_ALL=C sort "$work/tables.txt") >/dev/null; then
    die "the restored tables differ from the recorded row counts"
fi

# ---- 6. up to the image, compared on the live system, started -----------------
TRAVELBOOK_IMAGE="$image" compose run --rm --no-deps -T migrate ||
    die "the migrations did not run on the restored database"
TRAVELBOOK_IMAGE="$image" compose run --rm --no-deps -T migrate python manage.py migrate --check ||
    die "the migrations of the image are not all applied: a migration is missing from the image"
lost="$(lost_tables "$work/tables.txt" "$(row_counts "$DATABASE")")"
[ -z "$lost" ] || die "after the migrations, tables of the backup are missing or lost rows:
$lost"
diff <(live_media_listing "$id") "$work/media.sha256" >/dev/null ||
    die "the private files differ from the listing recorded in the backup"
if ! start_stack "$image" || ! check_internal ||
    { [ "$check_tls" = yes ] && ! check_https; }; then
    stack_state
    die "the stack does not answer on the restored state"
fi
stopped=no

# ---- 7. the displaced state goes, the safety backup stays ---------------------
sql postgres --command "DROP DATABASE $displaced_database;" >/dev/null ||
    say "WARNING: $displaced_database could not be dropped: remove it by hand (docs/runbook.md, Restore)"
media_container "$id" rw rm -rf -- "/restore/$displaced_media" ||
    say "WARNING: $displaced_media could not be removed from the volume: remove it by hand (docs/runbook.md, Restore)"
remove_set_directory "$work"

safety_archive="none"
safety_problem=no
if [ -n "$set_on_disk" ]; then
    # In this process, under the lock it holds (see the capture above).
    if safety_archive="$(backup_finalize "$set_on_disk" no)"; then
        set_on_disk=""
    else
        safety_problem=yes
    fi
fi
phase=done
say "restore done: the database and the private files are those of the backup, checked on the live system"
say "the state that was replaced is kept as a backup: $safety_archive"
if [ "$safety_problem" = yes ]; then
    die "the restore is in place, but the backup of the replaced state could not be sealed"
fi
