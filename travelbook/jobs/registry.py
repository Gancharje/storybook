"""Who runs an operation: one handler for one operation name.

A layer registers its handler when the application starts, from the ``ready``
of its app or at import (``travelbook.knowledge.apps`` does). The registry
knows no Django model and no database, so it can be asked at any moment. The
runner asks it for the handler of a job's operation when the job is claimed.

An operation is named in lower case with underscores. The operations of the
layers are the job types of the specification (spec/01, "Job types"): the
fifteen in ``OPERATIONS``. Two names are not a layer's: ``smoke``, the
operation of the Compose smoke test (``travelbook.jobs.smoke``), and
``probe``, the operation of a record (``travelbook.jobs.services.record``) --
a row a call made in this very process leaves with, never work for a worker
to claim.

Registering the same function again changes nothing (a module imported twice
registers twice). A second, different function for an operation is a mistake
of the start-up and is refused: two layers never share one operation.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from travelbook.jobs.interface import Handler

# The job types of spec/01, as the layers name them.
OPERATIONS = (
    "normalize_asset",
    "l1",
    "l1_barrier",
    "l2",
    "l3",
    "l3_targeted",
    "l4",
    "l5_plan",
    "l5_write",
    "l5_review",
    "prepare_layout",
    "produce_component",
    "finalize_plan",
    "render",
    "cleanup",
)

# Lower case with underscores; short enough for the column of the job.
OPERATION_SYNTAX = re.compile(r"[a-z][a-z0-9_]{0,31}")
OPERATION_MAX_LENGTH = 32

_handlers: dict[str, Handler] = {}
_reconcilers: dict[str, Callable[..., None]] = {}
_admissions: dict[str, Callable] = {}


class NotRegistered(LookupError):
    """Nobody registered a handler for the operation."""


def check_operation(operation: str) -> str:
    """The operation name, once it is known to be written the right way."""
    if not isinstance(operation, str) or OPERATION_SYNTAX.fullmatch(operation) is None:
        raise ValueError(
            "an operation is named in lower case with underscores, "
            f"at most {OPERATION_MAX_LENGTH} characters: {operation!r}"
        )
    return operation


def register(operation: str, handler: Handler) -> None:
    """Make ``handler`` the one that runs ``operation``."""
    check_operation(operation)
    if not callable(handler):
        raise TypeError(f"the handler of {operation} must be callable")
    earlier = _handlers.get(operation)
    if earlier is not None and earlier is not handler:
        raise RuntimeError(f"{operation} is already registered with another handler")
    _handlers[operation] = handler


def register_admission(operation: str, check: Callable) -> None:
    """Register a domain's durable admission check, without importing that domain."""
    check_operation(operation)
    if operation in _admissions and _admissions[operation] is not check:
        raise RuntimeError(f"{operation} already has an admission check")
    _admissions[operation] = check


def admission_scope(job, *, recover=False):
    """Check a locked job's domain admission and return its optional stable scope."""
    check = _admissions.get(job.operation)
    return None if check is None else check(job, recover=recover)


def handler_for(operation: str) -> Handler:
    """The handler of ``operation``; ``LookupError`` when nobody registered one."""
    try:
        return _handlers[operation]
    except KeyError:
        raise NotRegistered(f"no handler is registered for the operation {operation}") from None


@contextmanager
def handed(operation: str, handler: Handler) -> Iterator[None]:
    """The handler ``operation`` is run by, for the block: what the start
    registered is taken out for it and put back after. A one-shot process --
    the gate of a probe -- runs the one job of its process under the handler
    it made (with the completer the gate built, over the answers it was
    given); nothing else runs in that process while it does, and a worker's
    registration is never replaced for keeps."""
    check_operation(operation)
    if not callable(handler):
        # The same refusal ``register`` gives: ``handed`` writes the same
        # registry, and lent work is held to the same rule.
        raise TypeError(f"the handler of {operation} must be callable")
    earlier = _handlers.get(operation)
    _handlers[operation] = handler
    try:
        yield
    finally:
        if earlier is None:
            _handlers.pop(operation, None)
        else:
            _handlers[operation] = earlier


def register_reconciler(name: str, callback: Callable[..., None]) -> None:
    """Register a bounded domain recovery pass, with no dependency on its models."""
    check_operation(name)
    if name in _reconcilers and _reconcilers[name] is not callback:
        raise RuntimeError(f"{name} already has a recovery pass")
    _reconcilers[name] = callback


def reconcile_domains(*, batch: int) -> None:
    for callback in _reconcilers.values():
        callback(batch=batch)


def registered() -> tuple[str, ...]:
    """The operations that have a handler, in alphabetical order."""
    return tuple(sorted(_handlers))


__all__ = [
    "OPERATIONS",
    "OPERATION_MAX_LENGTH",
    "OPERATION_SYNTAX",
    "NotRegistered",
    "check_operation",
    "handed",
    "handler_for",
    "register",
    "registered",
]
