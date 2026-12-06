"""The root of the site, and the operational endpoints: liveness and readiness.

The probes are in ``travelbook.core.health``; they are exempt from the HTTPS
redirect of the production profile and disclose nothing.
"""

from django.http import JsonResponse
from django.shortcuts import redirect

from travelbook.core.health import readiness

_NO_STORE = {"Cache-Control": "no-store"}


def home(request):
    """The root leads to the trips; who has no session is asked to sign in."""
    return redirect("trips")


def health(request):
    """Liveness: the process answers. It says nothing about its dependencies."""
    return JsonResponse({"status": "ok"}, headers=_NO_STORE)


def ready(request):
    """Readiness: the database answers and private storage is writable."""
    usable, checks = readiness()
    status = "ok" if "error" not in checks.values() else ("degraded" if usable else "unavailable")
    return JsonResponse(
        {"status": status, "checks": checks},
        status=200 if usable else 503,
        headers=_NO_STORE,
    )
