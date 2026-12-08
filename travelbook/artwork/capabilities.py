"""Which ways of making a component exist here and now.

The registry says what a type is and how it is made in the baseline
(``catalog.rules``). Whether that way exists in a build and a configuration
is said here, as a profile: the productions that have a producer.

This build writes text -- L5 writes it, ``catalog.services.add_text`` stores
it -- and makes no file. The photo, cutout and montage producers come with
PR-20 and the generated ones with PR-22; the vector producers arrive with the
pull request that adds the producer, of which none exists yet.
Until then ``current()`` says so. It reads no setting to pretend otherwise: a
provider that is configured but has no adapter makes nothing, and no
generated component can come into being through this build.

A test, or a caller that knows its own producers, gives a profile of its own.
Nothing a client or a model sends ever reaches one.
"""

from __future__ import annotations

from collections.abc import Iterable

from travelbook.catalog import rules


class Profile:
    """The productions that have a producer in one build and configuration."""

    __slots__ = ("productions",)

    def __init__(self, productions: Iterable[str] = ()) -> None:
        self.productions = frozenset(productions)
        if not self.productions <= set(rules.PRODUCTIONS):
            raise ValueError(
                "no such way of making a component: "
                + ", ".join(sorted(self.productions - set(rules.PRODUCTIONS)))
            )

    def can(self, production: object) -> bool:
        """Whether ``production`` (a ``Rule.production``) has a producer."""
        return production in self.productions

    def as_json(self) -> list[str]:
        return sorted(self.productions)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Profile) and other.productions == self.productions

    def __hash__(self) -> int:
        return hash(self.productions)

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.as_json()!r})"


def current() -> Profile:
    """The profile of this build: text, and no file."""
    return Profile(("text",))


__all__ = ["Profile", "current"]
