"""Test run: offline, in-process tasks, fast password hashing.

The database is the one named by ``DATABASE_URL`` (a service container in CI,
the private cluster locally); pytest-django creates ``test_<name>``.
"""

import secrets

from .base import *  # noqa: F403

SETTINGS_PROFILE = "test"

DEBUG = False
# Ephemeral signing key for one test run: random, never stored, never reused.
SECRET_KEY = secrets.token_urlsafe(64)
ALLOWED_HOSTS = ["testserver", "localhost", "127.0.0.1"]
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
STORAGES = {
    **STORAGES,  # noqa: F405
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
MEDIA_ROOT_PRIVATE = BASE_DIR / "var" / "test-private-media"  # noqa: F405
CELERY_BROKER_URL = "memory://"
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True
# No broker in a test run, and no attempt to reach one: the readiness probe
# reports the broker as unavailable without opening a connection.
REDIS_URL = "memory://"
