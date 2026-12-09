"""The publishing layer's jobs: the layout of the plan in force, its
finalization, and the book's render.

The operations of the specification (spec/01, "Job types") that this layer
owns and runs are named in ``travelbook.jobs.registry``; the ones this build
runs are ``prepare_layout`` (``travelbook.publishing.service``), and -- since
PR-28 -- ``finalize_plan`` and ``render``, the two entry points PR-27 left
to the renderer. The runner asks the registry for the handler when it
claims a job; the registration is made where the registry exists (the
``ready`` of the app).
"""

from __future__ import annotations

from travelbook.jobs.interface import Handler
from travelbook.publishing import service

OPERATION = service.OPERATION
FINALIZE_OPERATION = service.FINALIZE_OPERATION
RENDER_OPERATION = service.RENDER_OPERATION


def register() -> Handler:
    """Make the service's handlers the ones that run the publishing
    operations; return the layout's (a test asserts on it without importing
    the registry)."""
    from travelbook.jobs import registry

    handler = service.handle
    registry.register(service.OPERATION, handler)
    registry.register(service.FINALIZE_OPERATION, service.finalize_handle)
    registry.register(service.RENDER_OPERATION, service.render_handle)
    return handler


__all__ = ["FINALIZE_OPERATION", "OPERATION", "RENDER_OPERATION", "register"]
