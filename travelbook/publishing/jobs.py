"""The publishing layer's job: the layout of the plan in force.

The operations of the specification (spec/01, "Job types") that this layer
owns and runs are named in ``travelbook.jobs.registry``; the one this
build runs is ``prepare_layout`` (``travelbook.publishing.service``). The
runner asks the registry for the handler when it claims a job; the
registration is made where the registry exists (the ``ready`` of the app).
``finalize_plan`` and ``render`` are the renderer's (PR-28); nobody
registers them here.
"""

from __future__ import annotations

from travelbook.jobs.interface import Handler
from travelbook.publishing import service

OPERATION = service.OPERATION


def register() -> Handler:
    """Make the service's handler the one that runs ``prepare_layout``;
    return it (a test asserts on it without importing the registry)."""
    from travelbook.jobs import registry

    handler = service.handle
    registry.register(service.OPERATION, handler)
    return handler


__all__ = ["OPERATION", "register"]
