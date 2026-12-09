#!/usr/bin/env bash
# Release command of the production stack: one exact image goes on the server.
#
#   deploy/deploy.sh IMAGE [--skip-https-check]
#
# IMAGE is immutable: a repository with its registry digest, as the release
# workflow prints it, or the ID of an image that is on this host. A tag is
# refused. What happens, in this order:
#   1. the image is pulled when the host does not have it;
#   2. when the database runs, web and worker are stopped and a backup is read
#      (consistent: nothing writes in between) and kept for the end;
#   3. the stack is started on the new image, migrations first;
#   4. the probes are asked inside the network and, unless skipped, through the
#      proxy over TLS;
#   5. the backup is verified, encrypted and pruned; the release is recorded
#      for deploy/rollback.sh.
# When 3 or 4 fails and a previous release exists, the stack is put back on it
# at once. No migration is ever reversed (docs/runbook.md, Rollback).

source "$(dirname "$0")/common.sh"
umask 077

usage() {
    cat >&2 <<'USAGE'
Usage: deploy/deploy.sh IMAGE [--skip-https-check]
  IMAGE  repository@sha256:<digest>, or the ID (sha256:...) of an image on this host
  --skip-https-check  do not ask the probes through the proxy over TLS
                      (the release is then not verified from outside)
USAGE
}

image=""
check_tls=yes
while [ $# -gt 0 ]; do
    case "$1" in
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
            [ -z "$image" ] || { usage; exit 2; }
            image="$1"
            ;;
    esac
    shift
done
[ -n "$image" ] || { usage; exit 2; }
check_image_reference "$image"

check_prerequisites
state_init
acquire_lock
backup_directory
if [ "$check_tls" = yes ]; then require_programs curl; fi

id="$(image_id "$image")"
revision="$(image_revision "$id")"
say "release: $image (commit ${revision:-unknown})"

previous_image="$(state_read current IMAGE)"
previous_record="$(cat "$TRAVELBOOK_STATE_DIR/current" 2>/dev/null || true)"
if [ -n "$previous_image" ]; then
    # On the host before anything changes: the way back must not depend on the
    # registry being reachable in the middle of a failure.
    previous_id="$(image_id "$previous_image")"
fi
image_before="$(running_image_id web)"

set_on_disk="" # the backup read before the release, until it is sealed
stack_down=no # the application was stopped for the reading and not started since

finish() {
    local status=$?
    set +e
    trap - ERR
    if [ "$stack_down" = yes ]; then
        local back="$image"
        if [ -n "$image_before" ]; then back="$image_before"; fi
        say "starting the application again on $back"
        start_stack "$back" || say "ERROR: the application is down: deploy/deploy.sh <image>"
    fi
    if [ -n "$set_on_disk" ] && [ -d "$set_on_disk" ]; then
        say "the backup read before the release was not sealed and is kept in $set_on_disk (plaintext, owner root only)."
        say "After the cause is fixed: deploy/backup.sh --finalize $set_on_disk"
    fi
    exit "$status"
}
trap finish EXIT
# A dropped SSH line ends this script with a signal, and an EXIT trap does not
# run on one: the signals of a lost connection are turned into exits, so that
# the trap still starts the application again.
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

# ---- 1. a backup of what is there, before anything changes --------------------
if [ -n "$image_before" ]; then stack_down=yes; fi
if is_running postgres; then
    # In this process, under the lock it holds: a child that opened the lock
    # file again would wait for ever on it (found by the review). The
    # substitution inherits the lock's descriptor, and a failure of the
    # capture ends the substitution, not the release.
    if ! set_on_disk="$(capture_backup)"; then
        die "the state could not be backed up: the release stops here and nothing was changed"
    fi
fi
# The application stays ``stack_down`` here: the capture-only backup left it
# stopped, and an interruption before the stack starts again must still end in
# the EXIT trap starting it (found by the review: the flag was cleared while
# the site was down, and a dropped SSH line left it that way).

# The migrations this release applies: those the database records afterwards
# that it did not record in the backup before (all of them without a database).
migrations_applied() {
    local before=/dev/null
    if [ -n "$set_on_disk" ]; then before="$set_on_disk/migrations.txt"; fi
    comm -13 <(sort "$before") <(applied_migrations | sort) | tr '\n' ' '
}

# Seals the backup of before the release, when there is one: restored into the
# scratch database, compared, encrypted. Sets ``archive`` to it, or to none.
# Runs in this process under the lock (see the capture above).
seal_previous_backup() {
    archive="none"
    [ -n "$set_on_disk" ] || return 0
    if archive="$(backup_finalize "$set_on_disk" no)"; then
        set_on_disk=""
        return 0
    fi
    archive="none"
    return 1
}

# ---- the way back when the new image does not serve ---------------------------
release_failed() {
    stack_down=no
    stack_state
    # Which service of the new release did not stay up: named in the verdict,
    # its last lines printed under its name (ruling N3 -- the fifth smoke run
    # died with the worker and the verdict let the operator guess). The
    # report runs in a context where a failure of its own must change
    # nothing: every step of services_not_up guards itself.
    local down down_names service
    down="$(services_not_up)" || true
    down_names="$(printf '%s' "$down" | tr '\n' ' ')"
    down_names="${down_names% }"
    for service in $down; do
        say "the $service service did not stay up; its last lines:"
        compose logs --no-color --tail 20 "$service" || true
    done
    if [ -z "$previous_image" ]; then
        if [ -n "$down_names" ]; then
            say "ERROR: the release failed and there is no previous release to return to: $down_names did not stay up. The stack is left as it is, to see why."
        else
            say "ERROR: the release failed and there is no previous release to return to. The stack is left as it is, to see why."
        fi
        exit 1
    fi
    say "putting the stack back on the previous release"
    if start_stack "$previous_image" && check_internal; then
        say "the previous release answers again."
        say "Migrations the failed release applied stay applied: $(migrations_applied)"
        seal_previous_backup || say "ERROR: the backup of before the release could not be sealed"
    else
        say "ERROR: the previous release does not answer either. The application is down."
        # The backup read before the release is still the unsealed set: the
        # archive it becomes does not exist yet, so the next step is the seal,
        # not a restore of a file that is not there (found by the review).
        if [ -n "$set_on_disk" ]; then
            say "The backup read before the release is kept, unsealed, in $set_on_disk."
            say "Seal it: deploy/backup.sh --finalize $set_on_disk --no-copy"
            say "Then restore it: deploy/restore.sh <the archive --finalize prints> --yes (docs/runbook.md, Restore)"
        else
            say "No backup of the running state was read before the release: there is nothing to restore."
        fi
    fi
    exit 1
}

# ---- 2. the stack on the new image -------------------------------------------
say "starting the stack on the new image"
TRAVELBOOK_IMAGE="$image" compose up --detach --wait --wait-timeout 300 || {
    say "the stack did not come up on the new image"
    release_failed
}
stack_down=no

# ---- 3. the checks ------------------------------------------------------------
if ! check_internal; then
    say "the application on the new image does not answer"
    release_failed
fi
if [ "$check_tls" = yes ] && ! check_https; then release_failed; fi

# ---- 4. the backup, the record ------------------------------------------------
applied="$(migrations_applied)"
backup_problem=no
seal_previous_backup || backup_problem=yes

promote_release "$image" "$id" "${revision:-none}" "$archive" "$applied" "$previous_image" "$previous_record"

say "release done: $image"
say "commit ${revision:-unknown}; migrations applied by this release: ${applied:-none}"
say "backup read before the release: $archive"
say "rollback to the previous release, when there is one: deploy/rollback.sh"
if [ "$check_tls" = no ]; then
    say "WARNING: the probes were not asked through the proxy over TLS: nothing here shows that HTTPS works"
fi
if [ "$backup_problem" = yes ]; then
    say "ERROR: the release serves, but the backup read before it could not be sealed (see above)"
    exit 1
fi
