"""Operational endpoints: liveness and readiness (see ``travelbook.core.health``)."""

from django.http import JsonResponse

from travelbook.core.health import readiness

_NO_STORE = {"Cache-Control": "no-store"}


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
