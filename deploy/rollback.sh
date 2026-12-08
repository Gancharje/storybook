#!/usr/bin/env bash
# Rollback of the production stack: a release that ran before goes back on the
# server.
#
#   deploy/rollback.sh [IMAGE] [--allow-newer-schema] [--skip-https-check]
#
# Without IMAGE it is the release before the current one, from the record that
# deploy.sh keeps; with IMAGE, that image, by digest or by ID. Only the image
# changes. The database is not touched and no migration is reversed: reversing
# one would erase data.
#
# When the database has migrations that the target image does not know, the
# older image would run against the newer schema. That is safe when they only
# add tables or columns (the usual case), and the operator says so with
# --allow-newer-schema. The other way back is the backup read before that
# release, with deploy/restore.sh: it replaces the data as well.
#
# What the database really records is compared with the image itself (ruling
# H5): the record of a release said so before, and a re-deploy of one digest
# erased it.
#
# --skip-https-check has the meaning it has for deploy.sh.

source "$(dirname "$0")/common.sh"
umask 077

usage() {
    cat >&2 <<'USAGE'
Usage: deploy/rollback.sh [IMAGE] [--allow-newer-schema] [--skip-https-check]
  IMAGE                 optional: repository@sha256:<digest>, or an image ID of this host
  --allow-newer-schema  the database has migrations the image does not know;
                        they only add tables or columns
  --skip-https-check    do not ask the probes through the proxy over TLS
USAGE
}

image=""
newer_schema=no
check_tls=yes
while [ $# -gt 0 ]; do
    case "$1" in
        --allow-newer-schema) newer_schema=yes ;;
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
if [ -n "$image" ]; then check_image_reference "$image"; fi

check_prerequisites
state_init
acquire_lock
if [ "$check_tls" = yes ]; then require_programs curl; fi

current_record="$(cat "$TRAVELBOOK_STATE_DIR/current" 2>/dev/null || true)"
current_image="$(state_read current IMAGE)"
[ -n "$current_image" ] || die "no release is recorded on this host: rollback needs a deploy.sh first"

# The target: the image named on the command line, or the previous release.
if [ -n "$image" ]; then
    id="$(image_id "$image")"
    revision="$(image_revision "$id")"
    target_record="$(state_record "$image" "$id" "${revision:-none}" none none)"
else
    target_record="$(cat "$TRAVELBOOK_STATE_DIR/previous" 2>/dev/null || true)"
    image="$(state_read previous IMAGE)"
    [ -n "$image" ] || die "there is no previous release to return to"
    check_image_reference "$image"
    id="$(image_id "$image")"
fi
[ "$image" != "$current_image" ] || die "$image is the current release already"

# What the database records as applied, compared with the target image in the
# image itself. A database that cannot be asked is a refusal: an empty answer
# would let an older image run against a schema it does not know.
live_migrations="$(mktemp)"
if ! applied_migrations >"$live_migrations"; then
    rm -f "$live_migrations"
    die "the applied migrations cannot be read: is the database up? (docs/runbook.md, Roll back)"
fi
unknown="$(unknown_migrations "$id" "$live_migrations")" || {
    rm -f "$live_migrations"
    die "the migrations of the database could not be compared with the image $image"
}
rm -f "$live_migrations"
if [ -n "$unknown" ]; then
    say "the database has migrations the image $image does not know:"
    say "$unknown"
    if [ "$newer_schema" = no ]; then
        say "The older image would run against the newer schema. That is safe only when they add"
        say "tables or columns and lose nothing. If they do, say so with --allow-newer-schema."
        say "Otherwise go back with the backup read before that release: deploy/restore.sh ARCHIVE --yes"
        die "rollback refused: the target image does not know migrations applied in the database"
    fi
    say "continuing because --allow-newer-schema was given: they must only add tables or columns"
fi

say "rollback: $image replaces $current_image"
if start_stack "$image" && check_internal &&
    { [ "$check_tls" = no ] || check_https; }; then
    state_write previous "$current_record"
    state_write current "$target_record"
    say "rollback done: $image is the current release now"
else
    stack_state
    say "ERROR: the rollback target does not answer. Starting the current release again."
    if start_stack "$current_image" && check_internal; then
        say "the current release answers again; nothing was changed."
    else
        say "ERROR: the current release does not answer either: the application is down (docs/runbook.md, Restore)"
    fi
    exit 1
fi
