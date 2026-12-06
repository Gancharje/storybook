"""WSGI entry point used by Gunicorn."""

import os

from django.core.wsgi import get_wsgi_application

# A server process that was never told which profile to use does not get the
# development one: it gets the production settings, which refuse to run without
# a signing key. Only the command line (manage.py) defaults to local development.
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "travelbook.settings.production")

application = get_wsgi_application()
