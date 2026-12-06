#!/bin/sh
# Container entry point: prepare what the process needs, then hand over to it.
set -eu

case "${1:-}" in
    gunicorn)
        # Static files are served by WhiteNoise from a manifest that has to
        # exist before the first request.
        python manage.py collectstatic --noinput --clear >/dev/null
        ;;
    celery)
        # A worker starts only against a migrated database.
        python manage.py migrate --check
        ;;
esac

exec "$@"
