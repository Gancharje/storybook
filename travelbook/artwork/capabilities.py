"""Which ways of making a component exist here and now.

The registry says what a type is and how it is made in the baseline
(``catalog.rules``). Whether that way exists in a build and a configuration
is said here, as a profile: the productions that have a producer.

This build writes text -- L5 writes it, ``catalog.services.add_text`` stores
it -- and makes files of photos with Pillow (PR-20): a photo, a panorama, a
detail and an artifact are ``photo``, a header of several photos is
``montage`` (``artwork.photos``). A cutout is made only while a local model
that passes every check is in the cache and an adapter here runs it
(``artwork.segmentation``) -- no cache, no model, no adapter, no cutout, and
what the segmenter gives must pass the alpha checks besides, so a model that
cuts nothing real makes no component. Nothing is generated: the vector
producers come with PR-21 and the Runware adapter with PR-22, and
``current()`` reads no setting to pretend otherwise -- a provider that is
configured but has no adapter makes nothing, and no generated component can
come into being through this build.

A test, or a caller that knows its own producers, gives a profile of its own.
Nothing a client or a model sends ever reaches one.
"""

from __future__ import annotations

from collections.abc import Iterable

from travelbook.artwork import segmentation
from travelbook.catalog import rules

# What this build makes with Pillow and nothing else.
LOCAL = ("text", "photo", "montage")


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
    """The profile of this build: text and files of photos, and a cutout only
    while a licensed local model is in the cache and an adapter here runs it
    (``segmentation.available``)."""
    return Profile((*LOCAL, *(("cutout",) if segmentation.available() else ())))


__all__ = ["LOCAL", "Profile", "current"]
