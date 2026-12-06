"""Reading the references of one item for one trip, at one revision.

A reference is read in three steps. It must be written correctly. It must be
of a kind allowed where it stands. Then it must stand for something: a record
declared by the same model response (``LocalIds``), which becomes its
canonical reference; the placeholder of an L3 request draft, when the item is
one; or, through the resolver registry, a record of this trip that is in force
and was made no later than the revision. Anything else is a problem, written
for the caller of the service.
"""

from __future__ import annotations

from travelbook.contracts.problems import Problems
from travelbook.core.refs import LocalIds, Ref, reason, resolve


class Reader:
    """Reads the references of one item and notes what is wrong with them."""

    def __init__(
        self,
        trip_id,
        revision: int,
        local: LocalIds | None,
        draft: bool,
        problems: Problems,
    ):
        self.trip_id = trip_id
        self.revision = revision
        self.local = local
        self.draft = draft
        self.problems = problems

    def ref(self, value: object, kinds: tuple[str, ...], at: str) -> Ref | None:
        """The canonical reference ``value`` stands for, or None after a problem
        was noted. ``value`` is the text of the wire or a ``Ref`` a service
        was given."""
        if isinstance(value, Ref):
            ref = value
        elif isinstance(value, str):
            try:
                ref = Ref.parse(value)
            except ValueError as error:
                self.problems.add(at, "ref", str(error))
                return None
        else:
            self.problems.add(at, "ref", "a reference is written kind:id")
            return None
        if ref.kind not in kinds:
            self.problems.add(
                at, "ref_kind", f"{ref.kind}: not a kind allowed here (one of: {', '.join(kinds)})"
            )
            return None
        if self.local is not None:
            canonical = self.local.canonical(ref)
            if canonical is not None:
                return canonical
        if ref.placeholder_index is not None:
            if self.draft:
                return ref
            self.problems.add(
                at, "placeholder", f"{ref} is written only in a request draft of an option (L3)"
            )
            return None
        outcome = resolve(self.trip_id, ref, revision=self.revision)
        if outcome.ok:
            return ref
        self.problems.add(at, "ref", reason(outcome))
        return None

    def listed(self, value: object, kinds: tuple[str, ...], at: str) -> list[Ref]:
        """The references of a list, each read; empty when there is no list.
        Nothing given is left to the contract of the layer, which says it;
        something else in the place of a list is a problem."""
        if value is None:
            return []
        if not isinstance(value, list | tuple):
            self.problems.add(at, "type", "must be a list of references")
            return []
        found = []
        for index, item in enumerate(value):
            ref = self.ref(item, kinds, f"{at}[{index}]")
            if ref is not None:
                found.append(ref)
        return found

    def any(self, value: object, kinds: tuple[str, ...], at: str) -> list[Ref]:
        """One reference or a list of them: what a member of a payload may
        hold."""
        if isinstance(value, list | tuple):
            return self.listed(value, kinds, at)
        ref = self.ref(value, kinds, at)
        return [ref] if ref is not None else []


__all__ = ["Reader"]
