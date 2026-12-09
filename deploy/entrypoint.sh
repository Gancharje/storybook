#!/bin/sh
# Container entry point: prepare what the process needs, then hand over to it.
set -eu

# The static files are collected at build time and carried by the image
# (ruling Y2): the web process writes nothing at its start. A worker starts
# only against a migrated database.
case "${1:-}" in
    celery)
        python manage.py migrate --check
        ;;
esac

exec "$@"
