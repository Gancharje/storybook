"""One rule of the request log, on top of what Django decides.

Django writes every answer of 500 and above as an error of ``django.request``.
The readiness probe answers 503 for as long as a dependency is down, and has
already written the reason itself (``travelbook.core.health``). Its line
would say nothing, and would stand between the failures of the application's
own code.
"""

import logging

READINESS_PATHS = frozenset({"/readyz", "/readyz/"})


class NotTheReadinessProbe(logging.Filter):
    """Keep the request-log line of a failed readiness probe out."""

    def filter(self, record: logging.LogRecord) -> bool:
        request = getattr(record, "request", None)
        path = getattr(request, "path", "")
        # Only that: a 503 from any other route, and anything else from the
        # probe's routes, is still written.
        return not (getattr(record, "status_code", None) == 503 and path in READINESS_PATHS)
