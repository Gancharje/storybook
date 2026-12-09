#!/usr/bin/env bash
# Functions shared by the scripts of this directory: deploy.sh, rollback.sh,
# backup.sh, restore.sh, watchdog.sh and manage.sh. Sourced by each of them,
# never run on its own. What the scripts do, and what the host needs for them,
# is in docs/runbook.md.
#
# One rule holds for all of them: nothing reads, prints or logs a secret. The
# environment file goes to Docker Compose, which interpolates it; its values
# never enter this shell, the output or the process list. The only value a
# script takes from it is the public host name.

set -euo pipefail
# Every sort, every message and every time in one alphabet, whatever the host.
export LC_ALL=C

# ---- Saying and failing -------------------------------------------------------
#
# At the top of the file: the reading of the operator's settings below runs
# while this file is still being sourced, and it has to refuse a bad file
# with the same voice as everything else.

say() { printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >&2; }

die() {
    say "ERROR: $*"
    exit 1
}

# ``set -e`` alone is not enough. Bash switches it off inside a command
# substitution, and most functions here hand back their result through one. A
# function that went on after a failed command could remove a backup set whose
# archive was never written and still report success. The ERR trap reaches
# those places. It names the program that failed, never its arguments; in a
# substitution it only ends the substitution, and the caller reports.
failed() {
    local status=$? name where
    name="${BASH_COMMAND%%[ ;|&]*}"
    case "$name" in
        *=\"*) name="${name#*\"}" ;; # the result of a substitution: name="$(program ...
        *=*) name="${name#*=}" ;;
    esac
    where="${FUNCNAME[1]:-}"
    if [ "$BASH_SUBSHELL" -eq 0 ]; then
        # The file and the line of the caller may be missing (a die from an
        # ``||`` group reached through a function): the message names what
        # failed, never its arguments, whatever it can say about the place.
        die "a command did not succeed: $name${where:+, in $where} (${BASH_SOURCE[1]:-?}, line ${BASH_LINENO[0]:-?}, exit status $status)"
    fi
    exit "$status"
}
trap failed ERR
set -E

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="$REPO_ROOT/compose.production.yaml"
PROJECT=travelbook # the ``name`` of compose.production.yaml

# Where the operator keeps things. Each value can be replaced from the
# environment of the script: the systemd units do it, the smoke test as well.
: "${TRAVELBOOK_OPERATOR_FILE:=/etc/travelbook/operator.env}"

# A file that holds a secret of the deployment is for its owner only: a group-
# or world-readable environment or passphrase file is refused, not warned
# about (found by the review). On a host that cannot say the mode (stat
# fails), the check cannot decide and is skipped.
check_private_file() { # $1 = file
    local mode
    mode="$(stat -c %a "$1" 2>/dev/null)" || return 0
    if [ "$((8#$mode & 8#077))" -ne 0 ]; then
        die "$1 is readable by more than its owner: chmod 600 (docs/runbook.md, step 3)"
    fi
}

# The file of the operator's settings holds no secret, but a stranger who can
# rewrite it decides where the backups go: not writable by group or world
# (found by the second review). Defined here, before the operator file is
# read below.
check_private_file_writable() { # $1 = file
    local mode
    mode="$(stat -c %a "$1" 2>/dev/null)" || return 0
    if [ "$((8#$mode & 8#022))" -ne 0 ]; then
        die "$1 is writable by more than its owner: chmod 644 at most (docs/runbook.md, step 7)"
    fi
}

# The settings of the operator (docs/runbook.md, step 7), read by a manual run
# the same way the systemd units read them, before the defaults below fill
# what is still unset. Only names of the shape TRAVELBOOK_[A-Z0-9_]* are
# taken, and only when the caller has them unset: what an operator exports
# for one run wins over the file, and the file wins over the defaults. A
# value is taken as it is written, without the quotes it may wear, and one
# that would be evaluated or split by a shell later is refused. The file
# itself must not be writable by more than its owner.
read_operator_env() {
    [ -f "$TRAVELBOOK_OPERATOR_FILE" ] || return 0
    check_private_file_writable "$TRAVELBOOK_OPERATOR_FILE"
    local line name value
    while IFS= read -r line || [ -n "$line" ]; do
        line="${line%$'\r'}"
        case "$line" in
            '#'*) continue ;;
            TRAVELBOOK_*) ;;
            *) continue ;;
        esac
        name="${line%%=*}"
        # The names of the deployment, and nothing that only looks like one
        # (ruling L2): a setting the file means but writes wrong -- a dash, a
        # lowercase letter -- is refused, not silently ignored as a comment.
        [[ "$name" =~ ^TRAVELBOOK_[A-Z0-9_]+$ ]] ||
            die "$TRAVELBOOK_OPERATOR_FILE: the setting $name is not a name of this deployment (TRAVELBOOK_, then capitals, digits and underscores only)"
        value="${line#*=}"
        case "$value" in
            \"*\") value="${value#\"}"
                value="${value%\"}" ;;
            \'*\') value="${value#\'}"
                value="${value%\'}" ;;
        esac
        case "$value" in
            *[\`\$]*)
                die "$TRAVELBOOK_OPERATOR_FILE: the value of $name holds a backquote or a dollar, which no setting of this deployment may"
                ;;
        esac
        if [ -z "${!name+x}" ]; then
            export "$name=$value"
        fi
    done <"$TRAVELBOOK_OPERATOR_FILE"
}

read_operator_env

: "${TRAVELBOOK_ENV_FILE:=/etc/travelbook/travelbook.env}"
: "${TRAVELBOOK_STATE_DIR:=/var/lib/travelbook}"
: "${TRAVELBOOK_BACKUP_DIR:=/var/backups/travelbook}"
: "${TRAVELBOOK_BACKUP_PASSPHRASE_FILE:=/etc/travelbook/backup-passphrase}"
: "${TRAVELBOOK_BACKUP_KEEP_DAYS:=14}"
: "${TRAVELBOOK_BACKUP_TARGET:=}"
: "${TRAVELBOOK_BACKUP_TARGET_KEEP_DAYS:=30}"
: "${TRAVELBOOK_CURL_CACERT:=}"

# The cap of one upload request body is NOT set here on purpose (ruling Y4):
# an export of the shell would beat the environment file in Compose's
# interpolation, and a cap lowered in that file for one run could never take
# effect. The constant lives in the template and in the default of the
# compose file (one upload takes at most 10 photos of MAX_IMAGE_BYTES,
# 10 x 20 MiB = 200 MiB, and the multipart frame of ten files fits in the
# rest of 256 MiB, ADR-0054); what the caller exports on purpose is kept.

# The database of the application, the role that owns it, and the scratch
# database every verification restores into and drops again. The scratch has
# the time and the process in its name: a leftover from an interrupted run
# must not collide with the next one.
DATABASE=travelbook
DATABASE_USER=travelbook
SCRATCH_DATABASE="${DATABASE}_restore_check_$(date -u +%H%M%S)_$$"

require_programs() {
    local program
    for program in "$@"; do
        command -v "$program" >/dev/null 2>&1 ||
            die "$program is not installed on this host (docs/runbook.md, prerequisites)"
    done
}

# ---- Docker Compose -----------------------------------------------------------

# ``${TRAVELBOOK_IMAGE:?}`` in the Compose file makes sure that ``up`` never
# runs without an image. Commands that start nothing (ps, exec, stop, a one-off
# job) need the file to load all the same: until a script sets the real image,
# they use a reference that names nothing and can never be pulled.
export TRAVELBOOK_IMAGE="${TRAVELBOOK_IMAGE:-travelbook@sha256:$(printf '%064d' 0)}"

compose() {
    # The project by name and by directory: an exported COMPOSE_PROJECT_NAME
    # or COMPOSE_PROJECT_NAME-like default must not send the scripts to
    # another stack, and the Caddyfile mount is read relative to the checkout.
    docker compose --file "$COMPOSE_FILE" --env-file "$TRAVELBOOK_ENV_FILE" \
        --project-name "$PROJECT" --project-directory "$REPO_ROOT" "$@"
}

check_prerequisites() {
    require_programs docker
    [ -f "$COMPOSE_FILE" ] || die "compose.production.yaml was not found: run the scripts from a checkout"
    [ -f "$TRAVELBOOK_ENV_FILE" ] ||
        die "the environment file $TRAVELBOOK_ENV_FILE does not exist (docs/runbook.md, step 3)"
    check_private_file "$TRAVELBOOK_ENV_FILE"
    compose config --quiet || die "compose.production.yaml cannot be read with this environment file"
}

# The image reference of a release: immutable, or refused. Two forms are
# accepted: a repository with its registry digest (what the release workflow
# prints) and the ID of an image that is already on this host. A tag names
# something that can be changed afterwards.
IMAGE_REFERENCE='^([a-z0-9]+([._-][a-z0-9]+)*(/[a-z0-9]+([._-][a-z0-9]+)*)+@sha256:[0-9a-f]{64}|sha256:[0-9a-f]{64})$'

check_image_reference() {
    [[ "$1" =~ $IMAGE_REFERENCE ]] ||
        die "an image is deployed by digest only (repository@sha256:... or sha256:...), never by tag: '$1'"
}

# The ID of an image on this host (the digest of its configuration). A
# reference by digest that is not there yet is pulled; an ID that is not there
# is an error.
image_id() {
    local reference="$1" id
    if ! id="$(docker image inspect --format '{{.Id}}' "$reference" 2>/dev/null)"; then
        case "$reference" in
            sha256:*) die "image $reference is not on this host" ;;
        esac
        say "pulling $reference"
        docker pull "$reference" >/dev/null ||
            die "cannot pull $reference (is the registry reachable, and logged in on this host if the package is private?)"
        id="$(docker image inspect --format '{{.Id}}' "$reference")" ||
            die "$reference cannot be read after the pull"
    fi
    printf '%s\n' "$id"
}

# The commit an image was built from (a label of the release workflow), or
# nothing when the image has none.
image_revision() {
    docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$1" 2>/dev/null ||
        true
}

service_container() { # $1 = service; the running container, or nothing
    compose ps --status running --quiet "$1" 2>/dev/null || true
}

is_running() { [ -n "$(service_container "$1")" ]; }

# The image ID of the running container of a service; nothing when it is not running.
running_image_id() {
    local container
    container="$(service_container "$1")"
    [ -n "$container" ] || return 0
    docker inspect --format '{{.Image}}' "$container"
}

# The image that handles the private files: of the running web container, or
# of the current release.
current_image_id() {
    local image
    image="$(running_image_id web)"
    if [ -z "$image" ]; then image="$(state_read current IMAGE_ID)"; fi
    [ -n "$image" ] || die "no release image is known on this host: start the stack with deploy/deploy.sh"
    printf '%s\n' "$image"
}

# Starts the whole stack on one image and waits until every service is healthy.
# The migrations run first, as a dependency of web and worker. What Compose
# says goes to the error stream: the standard output stays free for a result.
start_stack() { TRAVELBOOK_IMAGE="$1" compose up --detach --wait --wait-timeout 300 1>&2; }

# Nothing writes while web and worker are stopped; the database stays up.
stop_application() { compose stop web worker 1>&2; }

# ---- Checks on a running stack ------------------------------------------------

# Liveness and readiness of the application and an answer of the worker, asked
# inside the network. The worker's answer travels through the broker, so it
# shows that the broker is up as well. Returns 1 when something is wrong.
#
# The answer of the worker is read in full before it is searched. The client
# of ``inspect`` goes on listening until its timeout and prints one more line
# then: a ``grep -q`` in the pipeline would be over at ``pong``, and under
# ``pipefail`` that last line would end ``docker compose`` with SIGPIPE and
# report a worker that answers as missing.
check_internal() {
    compose exec -T web python -c "
import urllib.request
for path in ('/healthz', '/readyz'):
    urllib.request.urlopen('http://127.0.0.1:8000' + path, timeout=15)
" 2>/dev/null || {
        say "the probes of the application do not answer 200 inside the network"
        return 1
    }
    local reply=""
    reply="$(compose exec -T worker celery -A travelbook inspect ping --timeout 10 2>/dev/null)" || true
    if ! grep pong <<<"$reply" >/dev/null; then
        say "the worker does not answer celery inspect ping"
        return 1
    fi
}

smoke_internal() {
    check_internal || die "the application does not pass the checks inside the network"
    say "inside the network: liveness, readiness and the worker answer"
}

# The only value a script takes from the environment file: not a secret. Read
# as Compose reads a line: a comment after a space and quotes around a value
# are not part of it, nor is a carriage return left at the end of the line.
env_value() {
    awk -v name="$1" '
        {
            line = $0
            sub(/\r$/, "", line)
            if (index(line, name "=") != 1) next
            value = substr(line, length(name) + 2)
            quote = substr(value, 1, 1)
            if (quote == "\"" || quote == "\047") {
                end = index(substr(value, 2), quote)
                if (end > 0) value = substr(value, 2, end - 1)
            } else {
                sub(/[ \t]+#.*$/, "", value)
                sub(/[ \t]+$/, "", value)
            }
            print value
            exit
        }' "$TRAVELBOOK_ENV_FILE"
}

# The probes through the proxy and TLS, as a visitor sees them. The name is
# resolved to this host, so the check does not depend on where it runs.
# Returns 1 when something is wrong.
check_https() {
    local domain path body
    require_programs curl
    domain="$(env_value TRAVELBOOK_DOMAIN)"
    [ -n "$domain" ] || { say "TRAVELBOOK_DOMAIN is not set in the environment file"; return 1; }
    local -a options=(--silent --show-error --noproxy '*' --resolve "${domain}:443:127.0.0.1")
    if [ -n "$TRAVELBOOK_CURL_CACERT" ]; then options+=(--cacert "$TRAVELBOOK_CURL_CACERT"); fi
    for path in healthz readyz; do
        if ! body="$(curl "${options[@]}" --fail --max-time 30 "https://${domain}/${path}")"; then
            say "https://${domain}/${path} did not answer over TLS (name, certificate or proxy)"
            return 1
        fi
        # The body is read from the variable: a pipe under ``pipefail`` ends
        # with 141 when ``grep`` stops early, and a page of a few dozen
        # kilobytes is enough for that.
        grep -q '"status": "ok"' <<<"$body" || {
            say "https://${domain}/${path} answered: $body"
            return 1
        }
    done
}

smoke_https() {
    check_https || die "the application does not pass the checks through the proxy over TLS"
    say "through the proxy over TLS: liveness and readiness answer"
}

# What the services said, for a failure report.
stack_state() {
    compose ps --all || true
    compose logs --no-color --tail 80 migrate web worker caddy || true
}

# The services of a release whose container did not stay up, one name per
# line: a long-running one that is not running any more or not healthy yet,
# the one-shot migrate that did not end with 0. The containers are found by
# the labels of Compose, as the smoke job finds them; a service that never
# got a container is not named -- it never ran, and ``stack_state`` above
# shows the empty list. Every fallible step is guarded: this runs in the
# failure report, which must never make things worse (ruling N3).
services_not_up() {
    local service container state code health
    for service in migrate web worker caddy; do
        container="$(docker ps -a --quiet \
            --filter "label=com.docker.compose.project=$PROJECT" \
            --filter "label=com.docker.compose.service=$service" 2>/dev/null | head -n 1)" || true
        [ -n "$container" ] || continue
        state="$(docker inspect --format '{{.State.Status}}' "$container" 2>/dev/null)" || state=unknown
        if [ "$service" = migrate ]; then
            # The one-shot is meant to end: only a code other than 0 is an outage.
            [ "$state" = exited ] || { printf '%s\n' "$service"; continue; }
            code="$(docker inspect --format '{{.State.ExitCode}}' "$container" 2>/dev/null)" || code=1
            [ "$code" = 0 ] || printf '%s\n' "$service"
            continue
        fi
        [ "$state" = running ] || { printf '%s\n' "$service"; continue; }
        health="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' \
            "$container" 2>/dev/null)" || health=unknown
        case "$health" in
            healthy | none) ;;
            *) printf '%s\n' "$service" ;; # the wait ended on one still starting, or sick
        esac
    done
}

# ---- Releases: what runs now and what ran before ------------------------------
#
# Two files in the state directory, ``current`` and ``previous``, with lines
# NAME=value. deploy.sh and rollback.sh exchange them; restore.sh takes the
# image of the current release from ``current``.

state_init() {
    mkdir -p "$TRAVELBOOK_STATE_DIR"
    chmod 700 "$TRAVELBOOK_STATE_DIR"
}

# ---- One run at a time ---------------------------------------------------------
#
# The scripts stop the application and start it again, and two of them at once
# undo each other half-way: the watchdog once restarted web while a backup had
# stopped it on purpose, and a release read into a restore. One lock file in
# the state directory, held on file descriptor 9 for the whole run, keeps them
# in order. It is released when the process exits, after every trap has run.

# Opens the lock file; the state directory is made when it is missing, so the
# first run of a script needs no other preparation. A host without flock is
# refused: a run that cannot be ordered is not started. ``flock`` lives in
# util-linux on the server (docs/runbook.md, prerequisites). Appending, never
# truncating (ruling L1): the holder's pid in the file is what a refused run
# names, and a watchdog that only tries the lock must not erase it.
open_lock() {
    require_programs flock
    state_init
    exec 9>>"$TRAVELBOOK_STATE_DIR/travelbook.lock"
}

# Holds the lock for this process, or refuses at once with the pid of the
# holder (every holder writes its pid into the file). Waiting would make a
# second operator command hang with no word of why; the scripts of deploy/
# are short, and the next timer tick is never far.
acquire_lock() {
    local holder=""
    state_init
    if [ -s "$TRAVELBOOK_STATE_DIR/travelbook.lock" ]; then
        holder="$(tail -n 1 "$TRAVELBOOK_STATE_DIR/travelbook.lock")"
    fi
    open_lock
    if ! flock --nonblock 9; then
        die "another run of deploy/ holds the lock in $TRAVELBOOK_STATE_DIR (its pid is ${holder:-unknown}): nothing was changed; run again when it is done"
    fi
    # The holder is alone now: the file carries its pid alone, and the
    # pids of the runs before it are not kept (ruling L1).
    printf '%s\n' "$$" >"$TRAVELBOOK_STATE_DIR/travelbook.lock"
}

# Only tries: the watchdog stays out of the way of a run and comes back with
# its next timer tick. Returns 1 when a run holds the lock.
try_lock() {
    open_lock
    if flock --nonblock 9; then
        printf '%s\n' "$$" >"$TRAVELBOOK_STATE_DIR/travelbook.lock"
        return 0
    fi
    return 1
}

state_read() { # $1 = current|previous, $2 = name; nothing when there is neither
    local file="$TRAVELBOOK_STATE_DIR/$1"
    [ -f "$file" ] || return 0
    awk -v name="$2" 'index($0, name "=") == 1 { print substr($0, length(name) + 2); exit }' "$file"
}

state_write() { # $1 = current|previous, $2 = the complete text
    local file="$TRAVELBOOK_STATE_DIR/$1"
    printf '%s\n' "$2" >"$file.new"
    mv -f "$file.new" "$file"
}

state_record() { # $1 = image reference, $2 = image ID, $3 = commit, $4 = backup, $5 = migrations
    printf 'IMAGE=%s\nIMAGE_ID=%s\nREVISION=%s\nBACKUP=%s\nMIGRATIONS=%s\n' "$1" "$2" "$3" "$4" "$5"
}

# The exchange of the records after a release: current becomes previous only
# when the image really changed. Deploying the current digest again is how the
# environment file is reloaded (docs/runbook.md, Who may have an account), and
# that must not erase the way back: the second deploy of one digest used to
# write the same release into ``previous``, and the rollback then refused
# (found by the review). $1..$5 = the new record; $6 = the image of the
# release that runs now; $7 = its record.
promote_release() {
    if [ -n "$6" ] && [ "$6" != "$1" ]; then
        state_write previous "$7"
    fi
    state_write current "$(state_record "$1" "$2" "$3" "$4" "$5")"
}

# The migrations a backup records that the application of an image does not
# know, one per line, asked in the image itself. restore.sh asks about the
# migrations of a backup, rollback.sh about the migrations of the database:
# an image that does not know them cannot run the state (ruling K3 for the
# restore, H5 for the rollback, where the record of a release said so before
# and a re-deploy erased it).
unknown_migrations() { # $1 = image, $2 = the file of the recorded migrations
    local recorded
    recorded="$(cat "$2")"
    TRAVELBOOK_IMAGE="$1" compose run --rm --no-deps -T --env "BACKUP_MIGRATIONS=$recorded" \
        --entrypoint python web -c "$(cat "$REPO_ROOT/deploy/known_migrations.py")"
}

# The migrations the database records as applied, one per line. A database
# error is an error: an empty result would silently switch off the migration
# guards of restore.sh and of rollback.sh (found by the review). The one
# special case is a database that has never been migrated: it has no such
# table yet, and that is not a failure. The rows reach the caller on its
# standard output; only what the client reports on its error stream is kept
# back for the message.
applied_migrations() {
    local errors status=0
    exec 3>&1
    errors="$(sql "$DATABASE" --command "SELECT app || '.' || name FROM django_migrations ORDER BY 1" 2>&1 1>&3)" ||
        status=$?
    exec 3>&-
    if [ "$status" -eq 0 ]; then
        return 0
    fi
    case "$errors" in
        *'"django_migrations" does not exist'*) return 0 ;;
    esac
    say "the applied migrations cannot be read from $DATABASE: $errors"
    return 1
}

# Tables the migrations of a release may change on their own: Django's
# bookkeeping grows with every applied migration and with every model, so a
# restore compares them by presence only, and every other table of the backup
# must still be there with at least its rows (ruling K3).
BOOKKEEPING_TABLES=" auth_permission django_content_type django_migrations "

# The lines of the recorded counts whose table is gone, or there with fewer
# rows. $1 = the counts of the backup, $2 = the counts of the database now.
lost_tables() {
    comm -23 <(sort "$1") <(printf '%s\n' "$2" | LC_ALL=C sort) |
        while IFS=" " read -r table rows; do
            case "$BOOKKEEPING_TABLES" in *" $table "*) continue ;; esac
            live_rows="$(awk -v name="$table" '$1 == name { print $2 }' <<<"$2")"
            if [ -z "$live_rows" ]; then
                printf '%s is missing\n' "$table"
            elif [ "$live_rows" -lt "$rows" ]; then
                printf '%s lost rows: %s of %s\n' "$table" "$live_rows" "$rows"
            fi
        done
}

# ---- Database -----------------------------------------------------------------

# psql in the database container, over its local socket. $1 = database.
sql() {
    local database="$1"
    shift
    compose exec -T postgres psql --username "$DATABASE_USER" --dbname "$database" --no-psqlrc \
        --no-align --tuples-only --set ON_ERROR_STOP=1 "$@"
}

# "<table> <rows>" of every table of the public schema, counted exactly: what
# a verification compares.
ROW_COUNTS_QUERY="SELECT table_name || ' ' || (xpath('/row/cnt/text()', query_to_xml(format('SELECT count(*) AS cnt FROM %I.%I', table_schema, table_name), false, true, '')))[1]::text FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE' ORDER BY table_name"

row_counts() { sql "$1" --command "$ROW_COUNTS_QUERY"; }

drop_scratch_database() {
    sql postgres --command "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '$SCRATCH_DATABASE' AND pid <> pg_backend_pid();" >/dev/null || true
    sql postgres --command "DROP DATABASE IF EXISTS $SCRATCH_DATABASE;" >/dev/null
}

# ---- The private files --------------------------------------------------------

# The named volume of the private files, by the name Docker Compose gives it.
private_volume() {
    docker volume inspect --format '{{.Name}}' "${PROJECT}_private-media" >/dev/null 2>&1 ||
        die "the volume of the private files was not found: the stack has never been started here"
    printf '%s\n' "${PROJECT}_private-media"
}

# A throwaway container of the application image with nothing but the volume of
# the private files, mounted at /restore: no network, no environment variable
# of the deployment (so no secret), no capability, an unprivileged user.
#   media_container IMAGE ro PROGRAM [ARGUMENT...]  reads only
#   media_container IMAGE rw PROGRAM [ARGUMENT...]  may write into the volume
# The root of the container is read-only in BOTH modes, and /tmp is the only
# scratch it gets (found by the second review): a program that writes anywhere
# else can only write into the volume, which is gone with the container. In
# ``ro`` the volume itself is read-only too.
media_container() {
    local image="$1" mode="$2"
    shift 2
    local -a options=(
        --rm --interactive --network none --user 10001:10001 --cap-drop ALL
        --security-opt no-new-privileges:true
        --read-only --tmpfs /tmp
        --mount "type=volume,source=$(private_volume),target=/restore"
    )
    if [ "$mode" = ro ]; then
        options[-1]="${options[-1]},readonly"
    fi
    docker run "${options[@]}" --entrypoint "$1" "$image" "${@:2}"
}

# "<sha256>  <path>" of every regular file below a directory, sorted by path.
LIST_FILES='set -eu; cd "$1" && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 -r sha256sum'

# The listing of the files inside an archive read from the standard input:
# the archive is STREAMED member by member and never extracted (ruling Y8 --
# the only scratch of the helper is a tmpfs, and an archive of private files
# has no upper bound), in the order of the paths, like the listing of the
# live files. The code travels on the command line, as
# deploy/known_migrations.py does; the image needs nothing but the application.
list_archive() { # $1 = an application image ID; the archive on standard input
    media_container "$1" rw python3 -c "$(cat "$REPO_ROOT/deploy/media_listing.py")"
}

# The listing of the private files as they are now. The two directories a
# restore works in are left out: they hold a set being brought in or one being
# replaced, not the files of the application.
live_media_listing() { # $1 = an application image ID
    media_container "$1" ro sh -c \
        'set -eu; cd /restore && find . \( -name ".incoming-*" -o -name ".displaced-*" \) -prune -o -type f -print0 | LC_ALL=C sort -z | xargs -0 -r sha256sum' \
        sh
}

# ---- Backups ------------------------------------------------------------------
#
# A backup set is a directory that holds:
#   database.dump    the database, in the custom format of pg_dump
#   media.tar        every private file
#   migrations.txt   the migrations the database records as applied
#   tables.txt       "<table> <rows>" of every table
#   media.sha256     "<sha256>  <path>" of every file, read back from media.tar
#   SHA256SUMS       the sums of the five files above
#   manifest.txt     the time of the backup and the image of the release
# Only the encrypted archive is kept and copied; its format is described where
# it is written, in backup_pack below.

backup_directory() {
    mkdir -p "$TRAVELBOOK_BACKUP_DIR"
    chmod 700 "$TRAVELBOOK_BACKUP_DIR"
}

# A directory for a set being worked on: private, on the file system of the
# backups, named so that only these scripts remove it.
new_set_directory() { mktemp -d "$TRAVELBOOK_BACKUP_DIR/.set-XXXXXXXX"; }

# The archive of a set never takes a name that is on the disk already (ruling
# Y1: two backups in one second made two sets under one name, and the second
# failed at the pack): the first free of the plain name and the numbered
# suffixes. One rule, asked by the capture (so the name is known before the
# application is stopped) and by the pack (so nothing is ever overwritten).
next_free_archive_name() { # $1 = the name the set would take
    local candidate="$1" stem="${1%.tar.enc}" n=2
    while [ -e "$TRAVELBOOK_BACKUP_DIR/$candidate" ]; do
        candidate="$stem-$n.tar.enc"
        n=$((n + 1))
    done
    printf '%s\n' "$candidate"
}

# The guard of a run that would copy: without a target off the host and
# without --no-copy, the backup would stay here and be lost with the host.
# backup_copy refuses as well; this one is asked BEFORE the application is
# stopped, so a run the code can see is impossible stops nothing (ruling Y1).
refuse_without_target() {
    [ -n "$TRAVELBOOK_BACKUP_TARGET" ] ||
        die "TRAVELBOOK_BACKUP_TARGET is not set: this backup is refused because it would stay on this host and be lost with it. Set the target in $TRAVELBOOK_OPERATOR_FILE (docs/runbook.md, step 8), or run deploy/backup.sh --no-copy on purpose"
}

# ---- Backups ------------------------------------------------------------------
#
# A backup set is a directory that holds:
#   database.dump    the database, in the custom format of pg_dump
#   media.tar        every private file
#   migrations.txt   the migrations the database records as applied
#   tables.txt       "<table> <rows>" of every table
#   media.sha256     "<sha256>  <path>" of every file, read back from media.tar
#   SHA256SUMS       the sums of the five files above
#   manifest.txt     the time of the backup and the image of the release
# It is stored as one authenticated encrypted archive,
# travelbook-<time>.tar.enc:
#
#   [ 512-byte header ][ AES-256-CTR of the tar, salted ][ HMAC-SHA256 ]
#
# The header is text, five lines of 80 bytes and newline padding to 512, so
# that the places of the values are fixed:
#   travelbook-backup encrypted v2 / cipher=aes-256-ctr /
#   kdf=pbkdf2-hmac-sha256 iter=600000 / iv=<32 hex> / plain_sha256=<64 hex>
# The tar is encrypted by OpenSSL, which derives its key from the passphrase
# file (PBKDF2-HMAC-SHA256, 600000 iterations, a random salt it writes into
# the stream) and encrypts with a fresh random initialization vector named in
# the header. The HMAC-SHA256 at the end covers header, vector and ciphertext;
# it is keyed by a second derivation of the passphrase, over the vector and
# the label travelbook-mac-v1, computed by deploy/backup_crypto.py (ruling on
# the review: encrypt-then-MAC, verified before anything is decrypted). The
# sum next to the archive covers the whole file.

ARCHIVE_HEADER_BYTES=512
ARCHIVE_MAC_BYTES=32
# The value of ``plain_sha256=`` starts at 4 lines of 80 bytes plus the length
# of the name: the one place that is patched after the plaintext was hashed.
ARCHIVE_PLAIN_DIGEST_OFFSET=333

# Writes the header. The digest of the plaintext arrives after the archive was
# streamed, so the pack writes zeros here and patches the place afterwards.
write_archive_header() { # $1 = file, $2 = iv (hex), $3 = plain digest (hex)
    {
        printf '%-79s\n%-79s\n%-79s\n%-79s\n%-79s\n' \
            "travelbook-backup encrypted v2" "cipher=aes-256-ctr" \
            "kdf=pbkdf2-hmac-sha256 iter=600000" "iv=$2" "plain_sha256=$3"
        printf '%112s' " " | tr ' ' '\n'
    } >"$1"
}

# Reads the header: sets archive_iv and archive_plain_digest, or refuses.
read_archive_header() { # $1 = archive
    local header line
    header="$(head -c "$ARCHIVE_HEADER_BYTES" "$1")"
    # The lines are padded to 80 bytes: read trims the padding of the first.
    read -r line <<<"$header" || true
    [ "$line" = "travelbook-backup encrypted v2" ] ||
        die "$(basename "$1") is not an archive of this application"
    archive_iv="$(sed -n 's/^iv=\([0-9a-f]\{32\}\) */\1/p' <<<"$header")"
    archive_plain_digest="$(sed -n 's/^plain_sha256=\([0-9a-f]\{64\}\) */\1/p' <<<"$header")"
    [ -n "$archive_iv" ] && [ -n "$archive_plain_digest" ] ||
        die "$(basename "$1") has an incomplete header"
}

# The helper that authenticates an archive: the one place where the MAC key
# exists, in the memory of that process alone.
backup_crypto() {
    python3 "$REPO_ROOT/deploy/backup_crypto.py" "$@"
}

# Checks the passphrase file and sets the arguments of openssl for it.
encryption_options() {
    require_programs openssl python3
    [ -s "$TRAVELBOOK_BACKUP_PASSPHRASE_FILE" ] ||
        die "the passphrase file $TRAVELBOOK_BACKUP_PASSPHRASE_FILE is missing or empty (docs/runbook.md, step 5)"
    check_private_file "$TRAVELBOOK_BACKUP_PASSPHRASE_FILE"
    ENCRYPTION=(-aes-256-ctr -pbkdf2 -iter 600000 -md sha256 -pass "file:$TRAVELBOOK_BACKUP_PASSPHRASE_FILE")
}

# Refuses anything but a directory these scripts made under the backup
# directory: the only thing that is ever removed with rm -rf.
check_set_directory() {
    [[ "$1" == "$TRAVELBOOK_BACKUP_DIR"/.set-* && -d "$1" ]] ||
        die "not a backup set of this host (a directory named .set-* under $TRAVELBOOK_BACKUP_DIR): $1"
}

remove_set_directory() {
    check_set_directory "$1"
    rm -rf -- "$1"
}

# Reads the database and the private files into $1, an empty directory, with
# the image $2 for the files. Web and worker must be stopped: nothing is
# written between the two reads. The set is complete when ``seal_backup`` has
# written its sums. Everything the code can know before the stop is known
# before it (ruling Y1): the stamp, the free name of the archive, and the
# directory of the set -- the caller asked the target off the host already.
backup_capture() {
    local work="$1" image="$2" stamp archive_name
    stamp="$(date -u +%Y%m%dT%H%M%SZ)"
    archive_name="$(next_free_archive_name "travelbook-$stamp.tar.enc")"
    say "reading the database"
    compose exec -T postgres pg_dump --username "$DATABASE_USER" --dbname "$DATABASE" --format=custom \
        >"$work/database.dump" || die "the database could not be read: is the stack running?"
    say "reading the private files"
    media_container "$image" ro tar -C /restore --exclude='./.incoming-*' --exclude='./.displaced-*' \
        -cf - . >"$work/media.tar" || die "the private files could not be read"
    applied_migrations >"$work/migrations.txt" || die "the applied migrations could not be read"
    row_counts "$DATABASE" >"$work/tables.txt" || die "the row counts could not be read"
    printf 'created=%s\nimage=%s\narchive=%s\n' "$stamp" "$(state_read current IMAGE)" \
        "$archive_name" >"$work/manifest.txt"
    say "captured at $stamp (web and worker were stopped for the reading)"
}

# Reads the archive of a set back and writes its listing and its sums. The
# set is complete afterwards. $1 = the directory, $2 = an application image ID.
seal_backup() {
    local work="$1"
    check_set_records "$work"
    list_archive "$2" <"$work/media.tar" >"$work/media.sha256" ||
        die "media.tar cannot be read back"
    (cd "$work" && sha256sum database.dump media.tar migrations.txt tables.txt media.sha256 >SHA256SUMS)
}

# A set without the migrations or the row counts of its moment cannot be
# checked by a restore or a rollback: the guards would be silently off. An
# empty file is refused, never sealed into an archive (found by the review: a
# database error once emptied migrations.txt).
check_set_records() { # $1 = the directory
    [ -s "$1/migrations.txt" ] ||
        die "the set $1 records no applied migration: the database could not be asked"
    [ -s "$1/tables.txt" ] ||
        die "the set $1 records no table: the database could not be asked"
}

# Verifies a set by restoring it: the dump into the scratch database, the files
# by reading the archive back, both compared with what the set recorded. The
# running system is not touched. $1 = the directory, $2 = an application image ID.
backup_verify() {
    local work="$1"
    (cd "$work" && sha256sum --check --quiet SHA256SUMS) ||
        die "a file of the set does not match its sum"
    check_set_records "$work"
    # Every client runs as the role of the application: the default user of
    # the container (root) is no role of this database.
    compose exec -T postgres pg_restore --username "$DATABASE_USER" --list <"$work/database.dump" >/dev/null ||
        die "the database dump cannot be read"
    drop_scratch_database
    sql postgres --command "CREATE DATABASE $SCRATCH_DATABASE OWNER $DATABASE_USER;" ||
        die "the scratch database $SCRATCH_DATABASE cannot be created"
    if ! compose exec -T postgres pg_restore --username "$DATABASE_USER" \
        --dbname "$SCRATCH_DATABASE" --exit-on-error <"$work/database.dump"; then
        drop_scratch_database
        die "the database dump could not be restored into $SCRATCH_DATABASE"
    fi
    if ! diff <(row_counts "$SCRATCH_DATABASE") "$work/tables.txt" >/dev/null; then
        drop_scratch_database
        die "the restored tables differ from the recorded row counts"
    fi
    drop_scratch_database
    list_archive "$2" <"$work/media.tar" >"$work/readback.sha256" ||
        die "media.tar cannot be read back"
    if ! diff "$work/readback.sha256" "$work/media.sha256" >/dev/null; then
        rm -f -- "$work/readback.sha256"
        die "the files read back from media.tar differ from the recorded listing"
    fi
    rm -f -- "$work/readback.sha256"
    say "verified by restoring: the tables have the recorded row counts and every file reads back"
}

# Packs a verified set into an authenticated encrypted archive and removes the
# set. Prints the path of the archive. $1 = the directory.
backup_pack() {
    local work="$1" created archive_name archive iv digest digest_file piece
    check_set_directory "$work"
    # Pieces of an earlier run that a kill -9 cut short are removed here: this
    # run holds the lock, so none of them belongs to a live run, and the
    # message of the watchdog ("removed by the next backup") stays true
    # (ruling L5). The pieces of THIS run are named below and are removed by
    # its own cleanup and its EXIT trap.
    for piece in "$TRAVELBOOK_BACKUP_DIR"/travelbook-*.tmp \
        "$TRAVELBOOK_BACKUP_DIR"/.plain-* "$TRAVELBOOK_BACKUP_DIR"/.fifo-*; do
        [ -e "$piece" ] || continue
        rm -f -- "$piece"
        say "a piece of an unfinished backup was removed: $piece"
    done
    created="$(sed -n 's/^created=//p' "$work/manifest.txt")"
    [[ "$created" =~ ^[0-9]{8}T[0-9]{6}Z$ ]] || die "the set has no time of creation"
    # The name the capture chose (before it stopped the application); a set
    # from before that change carries no name and takes the plain one. The
    # next free name is asked once more: nothing is ever overwritten (Y1).
    archive_name="$(sed -n 's/^archive=//p' "$work/manifest.txt")"
    [ -n "$archive_name" ] || archive_name="travelbook-$created.tar.enc"
    archive_name="$(next_free_archive_name "$archive_name")"
    archive="$TRAVELBOOK_BACKUP_DIR/$archive_name"
    encryption_options
    partial_archive="$archive.tmp"
    # The archive is streamed: tar into the cipher into ``.tmp`` -- the
    # plaintext of the set is never a file on the disk of the backups (found
    # by the review: on a full disk it stayed there). The digest of the
    # plaintext goes into the header afterwards, at its fixed place; the
    # header is written first with that place kept empty. The digest is
    # computed through a named pipe OUTSIDE the set (tar reads the set while
    # it runs, and a file appearing under its feet makes it fail), and the
    # hasher is WAITED FOR: through a process substitution it ran beside the
    # stream, and the digest was read before it was written (found by the
    # second review).
    digest_file="$(mktemp "$TRAVELBOOK_BACKUP_DIR/.plain-XXXXXXXX")"
    iv="$(openssl rand -hex 16)"
    write_archive_header "$partial_archive" "$iv" "$(printf '0%.0s' {1..64})"
    fifo="$(mktemp "$TRAVELBOOK_BACKUP_DIR/.fifo-XXXXXXXX")"
    rm -f -- "$fifo"
    mkfifo -- "$fifo"
    sha256sum <"$fifo" >"$digest_file" &
    hasher=$!
    # The cipher is appended: ``openssl -out`` would cut the header off again.
    if ! tar -C "$work" -cf - . |
        tee -- "$fifo" |
        openssl enc "${ENCRYPTION[@]}" -iv "$iv" >>"$partial_archive"; then
        wait "$hasher" 2>/dev/null || true
        rm -f -- "$fifo" "$digest_file" "$partial_archive"
        die "the set could not be encrypted"
    fi
    wait "$hasher"
    rm -f -- "$fifo"
    digest="$(awk '{ print $1 }' "$digest_file")"
    rm -f -- "$digest_file"
    if ! [[ "$digest" =~ ^[0-9a-f]{64}$ ]]; then
        rm -f -- "$partial_archive"
        die "the digest of the plaintext is not a SHA-256: the archive is not trusted, and the set stays in $work"
    fi
    printf '%s' "$digest" |
        dd of="$partial_archive" bs=1 seek=$ARCHIVE_PLAIN_DIGEST_OFFSET conv=notrunc status=none
    backup_crypto append-mac "$partial_archive" \
        --pass-file "$TRAVELBOOK_BACKUP_PASSPHRASE_FILE" --salt-hex "$iv" 1>&2 ||
        { rm -f -- "$partial_archive"; die "the archive could not be authenticated"; }
    mv -f -- "$partial_archive" "$archive"
    partial_archive=""
    (cd "$TRAVELBOOK_BACKUP_DIR" && sha256sum "$archive_name" >"$archive.sha256")
    remove_set_directory "$work"
    printf '%s\n' "$archive"
}

# Removes the backups older than their retention. Only files named by these
# scripts are ever removed: travelbook-*.tar.enc with its sum.
backup_prune() {
    [[ "$TRAVELBOOK_BACKUP_KEEP_DAYS" =~ ^[1-9][0-9]*$ ]] ||
        die "TRAVELBOOK_BACKUP_KEEP_DAYS must be a number of days"
    find "$TRAVELBOOK_BACKUP_DIR" -maxdepth 1 -type f -name 'travelbook-*.tar.enc*' \
        -mtime "+$TRAVELBOOK_BACKUP_KEEP_DAYS" -delete
}

# The same for a target that is a directory of this host. A target on another
# host keeps its copies until the owner removes them (docs/runbook.md).
backup_prune_target() {
    [[ "$TRAVELBOOK_BACKUP_TARGET_KEEP_DAYS" =~ ^[1-9][0-9]*$ ]] ||
        die "TRAVELBOOK_BACKUP_TARGET_KEEP_DAYS must be a number of days"
    case "$TRAVELBOOK_BACKUP_TARGET" in
        *:*) return 0 ;;
    esac
    find "$TRAVELBOOK_BACKUP_TARGET" -maxdepth 1 -type f -name 'travelbook-*.tar.enc*' \
        -mtime "+$TRAVELBOOK_BACKUP_TARGET_KEEP_DAYS" -delete
}

# Copies an archive and its sum to the target, and reads the copy back.
# $1 = the archive, $2 = yes|no. A run without --no-copy and without a target
# fails: a backup that stays on this host is lost with it, and silence would
# leave the watchdog green (found by the review). A copy over SSH runs without
# a terminal: an unknown host key or an unreachable host must fail the copy
# instead of hanging for the unit's three hours, which BatchMode makes so; the
# host key of the target is pinned by the operator (docs/runbook.md, step 8).
backup_copy() {
    local archive="$1" target
    if [ "$2" != yes ]; then
        say "not copied off the host on this run"
        return 0
    fi
    refuse_without_target
    require_programs rsync
    target="${TRAVELBOOK_BACKUP_TARGET%/}/"
    local -a rsync_options=(--archive --checksum)
    case "$target" in
        *:*) rsync_options+=(--rsh="ssh -o BatchMode=yes -o ConnectTimeout=30 -o StrictHostKeyChecking=yes") ;;
        *) [ -d "$target" ] || die "TRAVELBOOK_BACKUP_TARGET is not a directory: $target" ;;
    esac
    rsync "${rsync_options[@]}" -- "$archive" "$archive.sha256" "$target" ||
        die "the backup could not be copied to $TRAVELBOOK_BACKUP_TARGET"
    # A second pass with checksums finds nothing left to transfer, or the copy differs.
    if [ -n "$(rsync "${rsync_options[@]}" --dry-run --itemize-changes -- "$archive" "$archive.sha256" "$target")" ]; then
        die "the copy of the backup differs from the backup"
    fi
    say "copied off the host and read back"
    backup_prune_target
}

# The capture-only run of backup.sh, in the process of the caller: deploy.sh
# and restore.sh hold the lock themselves, and a child that opened the lock
# file again would wait for ever on it (found by the review: the parent
# waited for the child, the child for the parent's lock). Runs in its own
# subshell -- the lock travels in the inherited descriptor -- and removes the
# set it began when the capture fails. Prints the directory of the set.
# Standalone backup.sh runs this through its own acquire_lock.
capture_backup() (
    local work image
    image="$(running_image_id web)"
    if [ -z "$image" ]; then image="$(state_read current IMAGE_ID)"; fi
    [ -n "$image" ] ||
        die "no release image is known on this host: start the stack with deploy/deploy.sh first"
    # deploy.sh and restore.sh call this under ``if !``, where ``set -e`` and
    # the ERR trap are off: a step that failed asked nobody and the run went
    # on. Every step that can fail is asked here (ruling Y5).
    work="$(new_set_directory)" ||
        die "the directory of the set could not be made in $TRAVELBOOK_BACKUP_DIR"
    [ -n "$work" ] || die "the directory of the set could not be made"
    remove_incomplete() {
        check_set_directory "$work" && rm -rf -- "$work"
    }
    trap remove_incomplete EXIT
    say "stopping web and worker (a running job may finish first)"
    stop_application || die "web and worker could not be stopped: nothing was read"
    backup_capture "$work" "$image" ||
        die "the state could not be read: the half-read set is removed"
    trap - EXIT
    printf '%s\n' "$work"
)

# Seals, verifies, packs and removes a captured set. $1 = the directory,
# $2 = yes|no, $3 = an application image ID (default: of the current release).
# Prints the archive and nothing else: callers keep this output as a value.
backup_finalize() {
    local work="$1" archive image="${3:-}"
    check_set_directory "$work"
    [ -f "$work/media.tar" ] || die "$work is not a captured backup set"
    [ -n "$image" ] || image="$(current_image_id)"
    encryption_options
    # What a step prints goes to the error stream. A client of the database
    # reports what it did ("CREATE DATABASE"), and the archive must be the
    # only line a caller reads (found by the smoke job).
    if [ ! -f "$work/SHA256SUMS" ]; then seal_backup "$work" "$image" 1>&2; fi
    say "verifying the set by restoring it"
    backup_verify "$work" "$image" 1>&2
    say "encrypting"
    # Every caller holds this function in an ``if``: ``set -e`` and the ERR
    # trap are switched off in everything it calls. A step that failed would
    # go on and hand back an empty archive -- a restore that sealed nothing
    # and still said it was done (the test of the first review's H7 caught
    # it). Each step that can fail is asked here.
    if ! archive="$(backup_pack "$work")"; then
        die "the set could not be sealed: it stays in $work"
    fi
    if ! backup_copy "$archive" "$2" 1>&2; then
        die "the archive could not be copied to its target"
    fi
    backup_prune
    say "backup: $archive"
    printf '%s\n' "$archive"
}

# Opens an authenticated encrypted archive into $2, an empty directory, and
# checks every protection before anything is used: the sum next to the
# archive, the HMAC at its end, and the digest of the decrypted tar -- only
# then tar runs. $1 = the archive.
backup_unpack() {
    local archive="$1" work="$2" name digest
    name="$(basename "$archive")"
    [ -f "$archive.sha256" ] ||
        die "$name has no sum next to it: refused (docs/runbook.md, Back up)"
    (cd "$(dirname "$archive")" && sha256sum --check --quiet "$name.sha256") ||
        die "$name does not match the sum next to it"
    encryption_options
    read_archive_header "$archive"
    backup_crypto verify "$archive" --pass-file "$TRAVELBOOK_BACKUP_PASSPHRASE_FILE" \
        --salt-hex "$archive_iv" ||
        die "$name does not match its authentication code: changed, or a wrong passphrase"
    local cipher_bytes=$(( $(stat -c %s "$archive") - ARCHIVE_HEADER_BYTES - ARCHIVE_MAC_BYTES ))
    [ "$cipher_bytes" -gt 0 ] || die "$name holds no encrypted archive"
    # The slice of the archive is one dd of the file itself: a pipeline
    # (tail into head into openssl) broke with SIGPIPE under pipefail once
    # the archive grew past the pipe buffer (found by the second review).
    # fullblock makes the read byte-exact; the large block keeps the copy
    # from going byte by byte through the buffer (ruling L7).
    dd if="$archive" iflag=skip_bytes,count_bytes,fullblock bs=4M status=none \
        skip=$ARCHIVE_HEADER_BYTES count="$cipher_bytes" |
        openssl enc -d "${ENCRYPTION[@]}" -iv "$archive_iv" -out "$work/set.tar" ||
        die "$name cannot be decrypted with the passphrase of this host"
    digest="$(sha256sum "$work/set.tar")"
    digest="${digest%% *}"
    [ "$digest" = "$archive_plain_digest" ] ||
        die "$name does not hold what its header promises: the decrypted archive is refused"
    # Only the members a set is made of are taken out: nothing else, whatever
    # the archive holds.
    tar -C "$work" -xf "$work/set.tar" ./database.dump ./media.tar ./migrations.txt ./tables.txt \
        ./media.sha256 ./SHA256SUMS ./manifest.txt ||
        die "$name is not a backup of this application"
    rm -f -- "$work/set.tar"
    (cd "$work" && sha256sum --check --quiet SHA256SUMS) ||
        die "the files of $name do not match their sums: changed, or a wrong passphrase"
}
