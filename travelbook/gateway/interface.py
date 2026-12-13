"""What a layer asks of the model gateway.

A layer builds a prompt, names the schema its answer must satisfy and reads
the validated answer. Everything that costs or can fail outside the process --
reserving the money, the transport, storing the raw answer, the single repair
-- belongs to the gateway (PR-06, PR-07). A layer never imports an adapter,
never sees a provider address and never holds a key.

A layer takes the completer as an argument: its tests pass a stand-in that
returns a fixture, production passes ``gateway.runtime.default_completer()``.
A layer is written and tested before the gateway exists; it is integrated,
not finished, until the real gateway has run through it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Protocol
from uuid import UUID

from travelbook.contracts.problems import Problem

if TYPE_CHECKING:
    from travelbook.trips.models import Trip


@dataclass(frozen=True, slots=True)
class Image:
    """A picture sent to the model: the re-encoded proxy -- oriented, stripped
    of its metadata -- as bytes. Never an original, never an address."""

    data: bytes
    media_type: str  # "image/jpeg", "image/png" or "image/webp"


@dataclass(frozen=True, slots=True)
class TextBudget:
    """The configured context and completion bounds, with a repair reserve.

    The context size is a documented candidate, not a measured model limit.
    The repair reserve counts escaped JSON bytes, not characters.
    """

    model: str
    config_version: str
    context_tokens: int
    output_tokens: int
    repair_bytes: int

    def __post_init__(self):
        if (
            type(self.context_tokens) is not int
            or self.context_tokens < 1
            or type(self.output_tokens) is not int
            or self.output_tokens < 1
            or type(self.repair_bytes) is not int
            or self.repair_bytes < 0
        ):
            raise ValueError("Text budgets require positive context/output and nonnegative repair.")


@dataclass(frozen=True, slots=True)
class Prompt:
    """One request. ``operation`` names the runtime prompt and its price row;
    ``prompt_version`` is the version of the prompt text; ``selector`` says
    shortly what the request is about (the reference of a photo, of a topic),
    which the offline adapter uses to choose its fixture."""

    operation: str
    prompt_version: str
    system: str
    user: str
    images: tuple[Image, ...] = ()
    selector: str = ""
    text_budget: TextBudget | None = None


@dataclass(frozen=True, slots=True)
class Answer:
    """What came back: the JSON object as the schema and the layer's own
    validator accepted it, and the call that asked for it."""

    data: Mapping[str, Any]
    model_call_id: UUID
    usage: Mapping[str, int]  # the tokens and images as the provider counted them
    cost_usd: Decimal | None  # None when the cost is not known yet; never a guess


# What a layer adds to the schema: its service validators, as problems.
Validator = Callable[[Mapping[str, Any]], Iterable[Problem]]


# --- The output format a logical call is asked in ----------------------------

# What the calls of a block are asked with, read by the completer once a call:
# it travels on the request, and it is part of what the logical call is (it
# feeds the fingerprint). No layer names a format on its own; a layer that
# wants the provider's JSON mode frames its call with ``response_format``.
_ASKED_FORMAT: ContextVar[Mapping[str, Any] | None] = ContextVar(
    "travelbook_gateway_response_format", default=None
)


@contextmanager
def response_format(value: Mapping[str, Any] | None) -> Iterator[None]:
    """Ask the logical calls of the block with this ``response_format``."""
    token = _ASKED_FORMAT.set(value)
    try:
        yield
    finally:
        _ASKED_FORMAT.reset(token)


def asked_response_format() -> Mapping[str, Any] | None:
    """The format the logical calls of this block are asked with: what the
    completer reads once a call, and what feeds the fingerprint."""
    return _ASKED_FORMAT.get()


class Completer(Protocol):
    """The completer ``gateway.runtime.default_completer()`` hands out: it
    returns only an answer that satisfies the schema and ``validate``, after
    at most one repair, and it raises otherwise. What a failure means for a
    job -- paused, failed, terminal -- is decided by the job runner, not by
    the layer. ``still_held``, when given, is run inside the short admission
    transaction after taking the limiter's place, before every attempt
    (repair included). It raises if the acquisition or input is stale.
    Photo-scoped L1 and L5 also recheck before committing the reservation;
    their callbacks must be repeatable and retain nested locks through admission. No lock
    is held in transport."""

    def __call__(
        self,
        prompt: Prompt,
        *,
        trip: Trip,
        job: Any = None,
        schema: str,
        validate: Validator | None = None,
        still_held: Callable[[Any], None] | None = None,
    ) -> Answer: ...


class Guard(Protocol):
    """Where the budget of PR-07 stands in: one reserve before the provider is
    asked (in its own transaction; an ApiError ends the call), one settle after it."""

    def reserve(self, call: Any) -> None: ...

    def settle(self, call: Any, outcome: Mapping[str, Any]) -> None: ...
