#!/usr/bin/env bash
# Health of the production stack, for a timer that runs it every minute.
# Restarts what is hung and reports what needs a person. Exit status 0 when
# all is well, 1 when something was wrong: the systemd unit turns red, cron
# sends mail. Nothing here changes data.
#
#   web       not running, or hung (unhealthy and its liveness probe does not
#             answer): started again
#   worker    not running, or unhealthy: restarted
#   postgres, redis, caddy   not running, unhealthy or still starting after
#             that: reported. A database or a broker is not restarted by a
#             script, and the watchdog starts none of the three.
#   disk of the Docker directory and of the backup directory below 10 % free
#             or below 5 GB: reported
#   newest backup older than 26 hours, no backup at all, or a backup set left
#   in plaintext: reported
#
# Readiness that fails (database or private storage) is not cured by a
# restart: web is then reported as not ready and left alone.
#
# While a run of deploy.sh, rollback.sh, backup.sh or restore.sh holds the
# lock, the application is the way that run left it, stopped on purpose or
# half-way through a change: the watchdog says so and watches nothing.
#
# Docker itself restarts a container that exits (restart policy of the
# Compose file). It does not restart a container whose health check fails:
# this script does, which is why it must run from a timer.

source "$(dirname "$0")/common.sh"

problems=0
report() {
    say "PROBLEM: $*"
    problems=1
}

check_prerequisites
require_programs timeout

current_image="$(state_read current IMAGE)"
if [ -z "$current_image" ]; then
    say "no release is recorded on this host: nothing to watch"
    exit 0
fi
if ! try_lock; then
    say "a run of deploy.sh, rollback.sh, backup.sh or restore.sh holds the lock: nothing is watched this minute"
    exit 0
fi

# running | starting | unhealthy | exited | absent
state_of() { # $1 = service
    local container all
    container="$(service_container "$1")"
    if [ -n "$container" ]; then
        local status
        status="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$container")"
        case "$status" in
            healthy | none) printf 'running\n' ;;
            *) printf '%s\n' "$status" ;;
        esac
        return 0
    fi
    all="$(compose ps --all --quiet "$1" 2>/dev/null || true)"
    if [ -n "$all" ]; then printf 'exited\n'; else printf 'absent\n'; fi
}

LIVENESS="import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=10)"

# Starts one application service again, without its dependencies. Only web or
# worker is ever started here: postgres, redis and caddy are started by the
# stack, and a person decides about them.
start_service() { # $1 = web|worker
    TRAVELBOOK_IMAGE="$current_image" compose up --detach --no-deps --wait --wait-timeout 300 "$1" 1>&2
}

# Asks the liveness probe of web. The full ``docker compose`` command line
# stands under ``timeout`` on purpose: ``timeout`` executes a program and
# cannot run the shell function ``compose`` -- it exited 127, the probe looked
# dead, and the watchdog then restarted a living web whenever readiness failed.
liveness() {
    timeout 40 docker compose --file "$COMPOSE_FILE" --env-file "$TRAVELBOOK_ENV_FILE" \
        --project-name "$PROJECT" --project-directory "$REPO_ROOT" \
        exec -T web python -c "$LIVENESS" >/dev/null 2>&1
}

postgres_state="$(state_of postgres)"
redis_state="$(state_of redis)"
caddy_state="$(state_of caddy)"
web_state="$(state_of web)"
worker_state="$(state_of worker)"

for service in web worker; do
    if [ "$service" = web ]; then state="$web_state"; else state="$worker_state"; fi
    case "$state" in
        running | starting) ;;
        exited | absent)
            report "$service is $state: starting it again on the current release"
            start_service "$service" || report "$service did not come up"
            ;;
        unhealthy)
            if [ "$service" = web ]; then
                if liveness; then
                    report "web is not ready (its log says why). Not restarted: it is alive."
                else
                    report "web is hung (unhealthy, no answer to liveness): restarting it"
                    compose restart web >/dev/null 2>&1 || report "web could not be restarted"
                fi
            elif [ "$redis_state" != running ]; then
                report "worker is unhealthy because the broker is $redis_state. Not restarted."
            else
                report "worker is unhealthy: restarting it"
                compose restart worker >/dev/null 2>&1 || report "worker could not be restarted"
            fi
            ;;
        *)
            report "$service is in an unknown state: $state"
            ;;
    esac
done

# A database, a broker or a proxy is never restarted by a script: a person
# decides. ``starting`` is the health check of a container in its start
# period, not an outage; it is reported only when it ends in something else.
for pair in "postgres $postgres_state" "redis $redis_state" "caddy $caddy_state"; do
    set -- $pair
    case "$2" in
        running | starting) ;;
        *) report "$1 is $2" ;;
    esac
done

# ---- disk ---------------------------------------------------------------------
# Nothing measured is nothing reported: a host that cannot be asked is not
# a reason to fail here. The backup directory can be another mount than the
# Docker directory, so both are watched.
watch_disk() { # $1 = directory, $2 = what it is called in the report
    local available size
    available="$(df -P "$1" 2>/dev/null | awk 'NR == 2 { print $4 }' || true)"
    size="$(df -P "$1" 2>/dev/null | awk 'NR == 2 { print $2 }' || true)"
    [ -n "$available" ] && [ -n "$size" ] && [ "$size" -gt 0 ] || return 0
    if [ "$available" -lt 5242880 ] || [ $((available * 10)) -lt "$size" ]; then
        report "little space left on $2 ($1): $((available / 1024)) MB free of $((size / 1024)) MB"
    fi
}
docker_root="$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || printf '/var/lib/docker')"
watch_disk "$docker_root" "the Docker directory"
watch_disk "$TRAVELBOOK_BACKUP_DIR" "the backup directory"

# ---- backups ------------------------------------------------------------------
if [ -z "$TRAVELBOOK_BACKUP_TARGET" ]; then
    # A backup without a target fails on purpose (found by the review): the
    # nightly timer turns red, and the reason belongs here as well, so the
    # operator sees it without reading the timer.
    report "TRAVELBOOK_BACKUP_TARGET is not set: no backup leaves this host ($TRAVELBOOK_OPERATOR_FILE, docs/runbook.md, step 8)"
fi
if [ ! -d "$TRAVELBOOK_BACKUP_DIR" ]; then
    report "no backup directory ($TRAVELBOOK_BACKUP_DIR): no backup was ever taken"
    exit "$problems"
fi
newest="$(find "$TRAVELBOOK_BACKUP_DIR" -maxdepth 1 -type f -name 'travelbook-*.tar.enc' |
    sort | tail -n 1)"
if [ -z "$newest" ]; then
    report "no backup in $TRAVELBOOK_BACKUP_DIR"
elif [ ! -f "$newest.sha256" ]; then
    report "the newest backup has no sum next to it: $newest"
elif [ "$(stat -c %s "$newest" 2>/dev/null || printf 0)" -le $((ARCHIVE_HEADER_BYTES + ARCHIVE_MAC_BYTES)) ]; then
    # A name alone says nothing: an archive cut short by a full disk must not
    # pass as the newest backup (found by the review).
    report "the newest backup is empty or truncated: $newest"
elif [ -n "$(find "$newest" -mmin +1560)" ]; then
    report "the newest backup is older than 26 hours: $newest"
fi
# ``sed`` reads the listing to its end: ``head`` would stop at the first line
# and end ``find`` with SIGPIPE under ``pipefail`` where there are two.
leftover="$(find "$TRAVELBOOK_BACKUP_DIR" -maxdepth 1 -type d -name '.set-*' |
    sort | sed -n 1p)"
if [ -n "$leftover" ]; then
    report "a backup set in plaintext was left behind in $leftover (deploy/backup.sh --finalize, or remove it)"
fi
partial="$(find "$TRAVELBOOK_BACKUP_DIR" -maxdepth 1 \( -name 'travelbook-*.tmp' -o -name '.plain-*' -o -name '.fifo-*' \) |
    sort | sed -n 1p)"
if [ -n "$partial" ]; then
    # The archive, the digest file and the pipe of a run that a kill -9 cut
    # short: removed by the next backup, and named here meanwhile (ruling
    # S11, with the digest and the pipe of the second review).
    report "a piece of an unfinished backup was left behind in $partial (removed by the next backup, or remove it)"
fi

if [ "$problems" -eq 0 ]; then say "watchdog: all is well"; fi
exit "$problems"
