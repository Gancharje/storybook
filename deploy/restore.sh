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
#      compared; the broker is emptied; the database is renamed away and a
#      new one is restored in its place; the files are swapped;
#   6. migrations run forward; tables and files are compared with the backup
#      again, on the live system; the stack is started and checked;
#   7. only then the displaced database and the displaced files are dropped.
# When 5 fails, the state from before is put back. When 6 fails it is kept and
# named, and the operator decides (docs/runbook.md, Restore).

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
set_on_disk="" # the backup of the state that is replaced, until it is sealed

finish() {
    local status=$?
    set +e
    trap - ERR
    if [ -n "$work" ] && [ -d "$work" ]; then remove_set_directory "$work"; fi
    if [ "$phase" = reading ]; then
        # Nothing was replaced: what was brought in goes, and the application
        # that was stopped for the restore serves again.
        if [ -n "$(docker volume ls --quiet --filter "name=^${PROJECT}_private-media$")" ]; then
            media_container "$id" rw rm -rf -- "/restore/$incoming" ||
                say "WARNING: /restore/$incoming is still in the volume of the private files: remove it (docs/runbook.md, Restore)"
        fi
        if [ "$stopped" = yes ] && [ -n "$image_before" ]; then
            say "starting the application again"
            start_stack "$image_before" || say "ERROR: the application is down: deploy/deploy.sh <image>"
        fi
    elif [ "$status" -ne 0 ]; then
        say "the backup is in place but the restore did not finish (see above)."
        say "The state it replaced is kept: database $displaced_database and, in the volume"
        say "of the private files, the directory $displaced_media. Next steps: docs/runbook.md, Restore."
    fi
    if [ -n "$set_on_disk" ] && [ -d "$set_on_disk" ]; then
        say "the backup of the replaced state was not sealed and is kept in $set_on_disk (plaintext, owner root only)."
        say "After the cause is fixed: deploy/backup.sh --finalize $set_on_disk"
    fi
    exit "$status"
}
trap finish EXIT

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
# name. When that fails, the database from before is back under its name and
# the function returns 1.
swap_database() {
    # The statements report what they did on their output; it is not wanted here.
    sql postgres --command "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '$DATABASE' AND pid <> pg_backend_pid();" >/dev/null
    if ! sql postgres --command "ALTER DATABASE $DATABASE RENAME TO $displaced_database;" >/dev/null; then
        displaced_database=""
        return 1
    fi
    if ! sql postgres --command "CREATE DATABASE $DATABASE OWNER $DATABASE_USER;" >/dev/null; then
        sql postgres --command "ALTER DATABASE $displaced_database RENAME TO $DATABASE;" >/dev/null
        displaced_database=""
        return 1
    fi
    if ! compose exec -T postgres pg_restore --username "$DATABASE_USER" --dbname "$DATABASE" \
        --exit-on-error <"$1"; then
        say "the restore into the new database failed: the database from before goes back"
        sql postgres --command "DROP DATABASE $DATABASE;" >/dev/null
        sql postgres --command "ALTER DATABASE $displaced_database RENAME TO $DATABASE;" >/dev/null
        displaced_database=""
        return 1
    fi
}

# The migrations a backup records that the application of an image does not
# know, one per line. The image must be able to bring the backup forward.
unknown_migrations() { # $1 = image, $2 = the file of the recorded migrations
    local recorded
    recorded="$(cat "$2")"
    TRAVELBOOK_IMAGE="$1" compose run --rm --no-deps -T --env "BACKUP_MIGRATIONS=$recorded" \
        --entrypoint python web -c "$(cat "$REPO_ROOT/deploy/known_migrations.py")"
}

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
    if ! set_on_disk="$(bash "$REPO_ROOT/deploy/backup.sh" --capture-only)"; then
        die "the state that was to be replaced could not be backed up: the restore stops here and nothing was replaced"
    fi
else
    stop_application
fi

# ---- 5. bring the files in, compare, swap -------------------------------------
if ! media_container "$id" rw sh -c "$EXTRACT" sh "$incoming" <"$work/media.tar" >"$work/incoming.sha256" ||
    ! diff "$work/incoming.sha256" "$work/media.sha256" >/dev/null; then
    die "the files of the backup could not be brought in unchanged: nothing was replaced"
fi
# The broker holds job identifiers of the state from before: the reconciler of
# the application rebuilds the queue from the restored database.
compose exec -T redis redis-cli FLUSHALL >/dev/null
if ! swap_database "$work/database.dump"; then
    die "the database could not be restored: the database from before is back in place, nothing was replaced"
fi
if ! media_container "$id" rw sh -c "$SWAP" sh "$incoming" "$displaced_media"; then
    phase=swapped
    die "the private files could not be exchanged: the database holds the backup, the files from before are in /restore/$displaced_media or at the root, the others in /restore/$incoming (docs/runbook.md, Restore)"
fi
phase=swapped

# ---- 6. up to the image, compared on the live system, started -----------------
TRAVELBOOK_IMAGE="$image" compose run --rm --no-deps -T migrate ||
    die "the migrations did not run on the restored database"
# Every table of the backup with its rows; tables of newer migrations may be added.
if [ -n "$(comm -23 <(sort "$work/tables.txt") <(row_counts "$DATABASE" | sort))" ]; then
    die "after the migrations a table of the backup is missing, or has another number of rows: the backup was made by a release with other data migrations"
fi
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
    if safety_archive="$(bash "$REPO_ROOT/deploy/backup.sh" --finalize "$set_on_disk" --no-copy)"; then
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
