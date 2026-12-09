"""The registration of the plan job: one handler for ``l5_plan``, made once
when the application starts, from the ``ready`` of the app (the way the
ruling on the registration of the L1 handler has it).

The completer of the mode:

* OFFLINE -- built here, at the start: a completer over the fixture
  transport, which answers ``no_fixture`` for a call it has no fixture for.
  Nothing of the live transport exists in an offline process.
* LIVE -- a lazy completer: it resolves ``runtime.default_completer()``
  on its FIRST call and keeps what resolved (one transport, one HTTP
  client). Nothing is resolved and nothing is paid while the process
  starts; what the resolution raises, it raises again on the next call --
  a refusal is never kept.

The handler is registered only after its completer was made (offline) or
its lazy completer was built (live): a start that cannot make the
completer registers nothing.

The builder of the snapshot of a revision is PR-15's. Until its
integration binds it, ``register`` takes ``build_snapshot``; without one
the registered handler refuses its job with 422 ``invalid_input`` before
anything is built, resolved or paid -- a job no one queues yet (PR-15
enqueues the plan) ends visibly failed and costs nothing.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import Any

from travelbook.core.errors import unprocessable
from travelbook.editorial.handlers import SnapshotSource, plan_handler
from travelbook.gateway import runtime
from travelbook.jobs import registry as jobs

OPERATION = "l5_plan"


def _unbuilt_snapshot(trip, revision: int) -> Mapping[str, Any]:
    """The stand-in the registered handler carries until PR-15's builder is
    wired: a named refusal, before anything is built or paid. PR-15's
    integration passes its builder to ``register`` and this is gone."""
    raise unprocessable(
        "invalid_input",
        "The snapshot of a revision is built by the snapshot pull request "
        "(PR-15); its builder is not wired yet, so no plan can be made.",
        {"revision": revision},
    )


class LazyCompleter:
    """The completer of a live process: ``runtime.default_completer()``
    resolved on the first call, and kept -- one transport, one HTTP client
    for the life of the process. What the resolution raises is raised, and
    never kept: the next call resolves again.

    ``still_held`` is accepted and not forwarded: the gateway this base
    carries takes no such argument, and the handler checks the lease itself
    before the call and before the write. A gateway that runs the check
    between the attempts gets it from the handler again."""

    def __init__(self) -> None:
        self._resolved: Callable[..., Any] | None = None

    def __call__(
        self,
        prompt,
        *,
        trip,
        job=None,
        schema: str,
        validate: Iterable[Any] | None = None,
        still_held: Callable[[Any], None] | None = None,
    ):
        if self._resolved is None:
            self._resolved = runtime.default_completer()
        return self._resolved(
            prompt,
            trip=trip,
            job=job,
            schema=schema,
            validate=validate,
        )


def register(build_snapshot: SnapshotSource | None = None) -> None:
    """Make the handler of ``l5_plan`` and register it. Called from the
    ``ready`` of the app, in every process."""
    # Offline: the completer of the mode is made here, at the start. Live:
    # the lazy completer, resolved on its first call.
    complete = LazyCompleter() if runtime.mode() == "live" else runtime.default_completer()
    handler = plan_handler(complete, build_snapshot or _unbuilt_snapshot)
    jobs.register(OPERATION, handler)


__all__ = ["OPERATION", "LazyCompleter", "register"]
