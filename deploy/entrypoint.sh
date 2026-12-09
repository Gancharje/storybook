#!/bin/sh
# Container entry point: prepare what the process needs, then hand over to it.
set -eu

# The static files are collected at build time and carried by the image
# (ruling Y2). A worker starts only against a migrated database. What the
# web process writes at its start -- gunicorn's heartbeat and the socket of
# its control server -- goes to the tmpfs the compose file mounts at
# /run/gunicorn (ruling N2); this entry point itself writes nothing.
case "${1:-}" in
    celery)
        python manage.py migrate --check
        ;;
esac

exec "$@"
