"""The rules of the request log, on top of what Django decides.

Django writes every answer of 500 and above as an error of ``django.request``.
The readiness probe answers 503 for as long as a dependency is down, and has
already written the reason itself (``travelbook.core.health``). Its line
would say nothing, and would stand between the failures of the application's
own code.

Django also writes what it refuses before any view runs as a security event,
with the whole traceback of its own middleware. For those the line says
everything: a host that is not allowed, a body over the limit of the server.
"""

import logging

READINESS_PATHS = frozenset({"/readyz", "/readyz/"})

# The loggers Django reports its own refusals to, refused in a middleware:
# the traceback would be that middleware's, never the application's.
MIDDLEWARE_REFUSALS = frozenset(
    {
        "django.security.DisallowedHost",
        "django.security.RequestDataTooBig",
        "django.security.TooManyFieldsSent",
        "django.security.TooManyFilesSent",
    }
)


class NotTheReadinessProbe(logging.Filter):
    """Keep the request-log line of a failed readiness probe out."""

    def filter(self, record: logging.LogRecord) -> bool:
        request = getattr(record, "request", None)
        path = getattr(request, "path", "")
        # Only that: a 503 from any other route, and anything else from the
        # probe's routes, is still written.
        return not (getattr(record, "status_code", None) == 503 and path in READINESS_PATHS)


class NoTracebackOfAMiddlewareRefusal(logging.Filter):
    """The line of a refusal Django made in a middleware, without its traceback."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.name in MIDDLEWARE_REFUSALS:
            record.exc_info = None
            record.exc_text = None
        return True
