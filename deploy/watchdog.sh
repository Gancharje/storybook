#!/usr/bin/env bash
# Health of the production stack, for a timer that runs it every minute.
# Restarts what is hung and reports what needs a person. Exit status 0 when
# all is well, 1 when something was wrong: the systemd unit turns red, cron
# sends mail. Nothing here changes data.
#
#   web       not running, or hung (unhealthy and its liveness probe does not
#             answer): started again
#   worker    not running, or unhealthy: restarted
#   postgres, redis, caddy   not running or unhealthy: reported. A database or
#             a broker is not restarted by a script.
#   disk of the Docker directory below 10 % free or below 5 GB: reported
#   newest backup older than 26 hours, no backup at all, or a backup set left
#   in plaintext: reported
#
# Readiness that fails (database or private storage) is not cured by a
# restart: web is then reported as not ready and left alone.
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
            report "$service is $state: starting the stack again on the current release"
            start_stack "$current_image" >/dev/null 2>&1 || report "the stack did not come up"
            ;;
        unhealthy)
            if [ "$service" = web ]; then
                if timeout 40 compose exec -T web python -c "$LIVENESS" >/dev/null 2>&1; then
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

# A database, a broker or a proxy is never restarted by a script: a person decides.
if [ "$postgres_state" != running ]; then report "postgres is $postgres_state"; fi
if [ "$redis_state" != running ]; then report "redis is $redis_state"; fi
if [ "$caddy_state" != running ]; then report "caddy is $caddy_state"; fi

# ---- disk ---------------------------------------------------------------------
docker_root="$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || printf '/var/lib/docker')"
# Nothing measured is nothing reported: a host that cannot be asked is not
# a reason to fail here.
available="$(df -P "$docker_root" 2>/dev/null | awk 'NR == 2 { print $4 }' || true)"
size="$(df -P "$docker_root" 2>/dev/null | awk 'NR == 2 { print $2 }' || true)"
if [ -n "$available" ] && [ -n "$size" ] && [ "$size" -gt 0 ]; then
    if [ "$available" -lt 5242880 ] || [ $((available * 10)) -lt "$size" ]; then
        report "little space left on $docker_root: $((available / 1024)) MB free of $((size / 1024)) MB"
    fi
fi

# ---- backups ------------------------------------------------------------------
if [ ! -d "$TRAVELBOOK_BACKUP_DIR" ]; then
    report "no backup directory ($TRAVELBOOK_BACKUP_DIR): no backup was ever taken"
    exit "$problems"
fi
newest="$(find "$TRAVELBOOK_BACKUP_DIR" -maxdepth 1 -type f -name 'travelbook-*.tar.enc' |
    sort | tail -n 1)"
if [ -z "$newest" ]; then
    report "no backup in $TRAVELBOOK_BACKUP_DIR"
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

if [ "$problems" -eq 0 ]; then say "watchdog: all is well"; fi
exit "$problems"
