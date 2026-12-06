"""Celery application. Configuration lives in Django settings (``CELERY_``)."""

import os

from celery import Celery

# A worker that was never told which profile to use does not get the development
# one (see travelbook/wsgi.py). Only the command line (manage.py) defaults to it.
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "travelbook.settings.production")

app = Celery("travelbook")
# A string, so the worker does not have to serialize the settings object.
app.config_from_object("django.conf:settings", namespace="CELERY")
# Tasks are defined only in ``travelbook.jobs``. Only that package is searched
# for a ``tasks`` module: no other app can register a task by accident.
app.autodiscover_tasks(["travelbook.jobs"])
# The only application in the project: ``shared_task`` and the command line
# always resolve to it, whatever the import order.
app.set_default()
