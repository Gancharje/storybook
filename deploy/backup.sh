#!/usr/bin/env bash
# Backup of the production stack: the database and every private file.
#
#   deploy/backup.sh                             capture, restart, verify, encrypt, copy off the host
#   deploy/backup.sh --no-copy                   the same, kept on this host only
#   deploy/backup.sh --capture-only              stop, capture, stay stopped; prints the directory of the set
#   deploy/backup.sh --finalize DIR [--no-copy]  verify, encrypt and remove a captured set
#
# A backup is consistent: web and worker are stopped while the database and the
# files are read, so nothing is written between the two. They are started again
# right after the reading; sealing, verifying and encrypting run while they
# serve. A backup counts only once it was restored: the dump goes into a
# scratch database and is compared table by table, and the archive of the files
# is read back and compared file by file. The scratch database is dropped again.
#
# Only the encrypted archive is kept (docs/runbook.md: passphrase, target,
# retention). The two last forms are for deploy.sh and restore.sh, which take
# a backup while the application is stopped for them anyway.

source "$(dirname "$0")/common.sh"
umask 077

usage() {
    cat >&2 <<'USAGE'
Usage:
  deploy/backup.sh [--no-copy]                 back up now
  deploy/backup.sh --capture-only              stop, capture, stay stopped; prints the directory
  deploy/backup.sh --finalize DIR [--no-copy]  verify, encrypt and remove a captured set
USAGE
}

mode=backup
copy=yes
captured=""
while [ $# -gt 0 ]; do
    case "$1" in
        --capture-only) mode=capture ;;
        --finalize)
            [ $# -ge 2 ] || { usage; exit 2; }
            mode=finalize
            captured="$2"
            shift
            ;;
        --no-copy) copy=no ;;
        -h | --help)
            usage
            exit 0
            ;;
        *)
            usage
            exit 2
            ;;
    esac
    shift
done

check_prerequisites
require_programs sha256sum
backup_directory
state_init
acquire_lock

on_disk="" # a captured set that is still on disk in plaintext
complete=no # the reading of that set ended without an error
application_stopped=no
image_before="" # what web runs on now: it is started again on it
image="" # what reads the private files

finish() {
    local status=$?
    set +e
    trap - ERR
    if [ "$application_stopped" = yes ]; then
        say "starting web and worker again"
        start_stack "$image_before" || say "ERROR: web and worker did not come back: deploy/deploy.sh <image>"
    fi
    # The archive being written is the only file of a backup outside a set
    # directory: removed when the run did not finish it (the watchdog reports
    # one that a kill -9 left behind).
    if [ -n "${partial_archive:-}" ] && [ -e "$partial_archive" ]; then
        rm -f -- "$partial_archive"
        say "the archive that was not finished was removed"
    fi
    if [ -n "$on_disk" ] && [ -d "$on_disk" ]; then
        if [ "$complete" = no ]; then
            say "an incomplete set was left in $on_disk (plaintext, owner root only): remove the directory when the cause is fixed"
        elif [ "$mode" != capture ]; then
            # A complete set read for deploy.sh or restore.sh is theirs to seal.
            say "the captured set was kept in $on_disk (plaintext, owner root only)."
            say "After the cause is fixed: deploy/backup.sh --finalize $on_disk"
        fi
    fi
    exit "$status"
}
trap finish EXIT
# The signals of a dropped connection are turned into exits, so that the EXIT
# trap still starts web and worker again.
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

image_before="$(running_image_id web)"
image="$image_before"
if [ -z "$image" ]; then image="$(state_read current IMAGE_ID)"; fi
[ -n "$image" ] || die "no release image is known on this host: start the stack with deploy/deploy.sh first"

case "$mode" in
    capture)
        work="$(new_set_directory)"
        on_disk="$work"
        say "stopping web and worker (a running job may finish first)"
        stop_application
        backup_capture "$work" "$image"
        complete=yes
        printf '%s\n' "$work"
        ;;
    backup)
        [ -n "$image_before" ] || die "web is not running: there is nothing here to back up"
        work="$(new_set_directory)"
        # The application counts as stopped from here: the stop of the worker
        # waits for its running job, and an interruption in that wait must
        # still end in the EXIT trap starting it again (found by the review).
        application_stopped=yes
        say "stopping web and worker (a running job may finish first)"
        stop_application
        on_disk="$work"
        backup_capture "$work" "$image"
        complete=yes
        say "starting web and worker again"
        start_stack "$image_before"
        application_stopped=no
        smoke_internal
        backup_finalize "$work" "$copy" "$image"
        on_disk=""
        ;;
    finalize)
        check_set_directory "$captured"
        on_disk="$captured"
        # A set handed to --finalize was captured completely: if the sealing
        # fails, the way back is to run --finalize again, never to remove a
        # complete backup (found by the review).
        complete=yes
        backup_finalize "$captured" "$copy"
        on_disk=""
        ;;
esac
