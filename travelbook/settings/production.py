"""Production: debug off, secure cookies, TLS through the reverse proxy.

Only the reverse proxy reaches the application port, so its forwarded headers
are trusted. Plain HTTP is redirected to HTTPS, except for the two probes: a
container health check speaks HTTP inside the private network and must not be
answered with a redirect.
"""

from .base import *  # noqa: F403

SETTINGS_PROFILE = "production"

# Debug and the secret key are never negotiable in this profile.
DEBUG = False

# Nor is the adapter that runs a job in the process that queued it (PR-05):
# it is for tests. Here a job reaches a worker through the broker, whatever
# the environment says.
JOBS_EAGER = False

# Hosted processing is for invited testers: an account needs an invitation.
# Not a variable (ADR-0027).
SIGNUP_MODE = "invite"

STORAGES = {
    **STORAGES,  # noqa: F405
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = env.bool("SECURE_SSL_REDIRECT", default=True)  # noqa: F405
# Liveness and readiness disclose nothing and are probed over plain HTTP.
SECURE_REDIRECT_EXEMPT = [r"^healthz/?$", r"^readyz/?$"]
SECURE_HSTS_SECONDS = env.int("SECURE_HSTS_SECONDS", default=31536000)  # noqa: F405
SECURE_HSTS_INCLUDE_SUBDOMAINS = env.bool(  # noqa: F405
    "SECURE_HSTS_INCLUDE_SUBDOMAINS", default=True
)
SECURE_HSTS_PRELOAD = env.bool("SECURE_HSTS_PRELOAD", default=False)  # noqa: F405
