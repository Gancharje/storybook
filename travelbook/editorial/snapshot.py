"""The global snapshot of a trip as L5 reads it (spec/03).

The snapshot is built by ``knowledge.snapshots.build`` (PR-15) and is handed
over as it is: a read-only mapping of twelve keys. Nothing here reads the
database. It is read twice: before the call, to refuse a snapshot a plan
cannot be made from (nothing protected is missing, everything protected can
be carried, the bands can be read); and after it, to check the plan against
what the model was given.

Two things are needed for that check, and both come from the snapshot alone:

* what it supplies. Every value written ``kind:id`` under a key that names a
  reference (``asset_ref``, ``source_refs``, ``asset_ids``, ``id``) is a
  record the plan may name. A bare id takes the kind of its key (``asset_id``)
  or of the list it is in. A plan names nothing else: a reference that is
  neither supplied nor declared by the plan is a new fact or a new request.
* what is protected, and what the user excluded. Both lists are read as they
  stand; a protected reference the user also excluded is no longer required.

The item shapes inside the collections are those of PR-15, which does not
exist yet. The reader asks for no field by name: it follows the references
wherever they are, so that a record is known by the typed reference of its
own kind that it carries.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Iterator, Mapping
from typing import Any

from travelbook.contracts.checks import REF_KEYS, members
from travelbook.contracts.loader import component_types, roles
from travelbook.contracts.problems import Problem, Problems
from travelbook.core import refs
from travelbook.core.errors import unprocessable
from travelbook.core.refs import KINDS, Ref, valid_id
from travelbook.core.storage import shaped_like_key

# The collections of the snapshot and the kind each holds.
COLLECTIONS: dict[str, str] = {
    "photo_descriptions": "asset",
    "topics": "topic",
    "raw_answers": "answer",
    "memories": "memory",
    "claims": "claim",
    "available_component_requests": "request",
}
PROTECTED, EXCLUDED = "protected_refs", "excluded_refs"
# The twelve keys of the input of the plan, in the order of spec/03.
KEYS = (
    "language",
    "trip_context",
    *COLLECTIONS,
    PROTECTED,
    EXCLUDED,
    "text_capacity_bands",
    "editorial_preferences",
)
BANDS = ("micro", "short", "medium", "long")
MESSAGE = "The snapshot of the trip cannot be the input of a plan."

# The kind of a record in a list, for a bare ``id``.
_KIND_OF_LIST = {
    **COLLECTIONS,
    "assets": "asset",
    "observations": "observation",
    "objects": "object",
    "funnels": "funnel",
    "requests": "request",
    "components": "component",
    "units": "unit",
    "trip_context": "answer",
}
_SUFFIXES = ("_refs", "_ref", "_ids", "_id")
# The temporary IDs of a response are never a reference.
_NOT_A_REFERENCE = ("local_id", "spec_local_id", "text_spec_local_id")
_TYPES_AND_ROLES = frozenset((*component_types(), *roles()))


def thaw(value: Any) -> Any:
    """A plain copy of a read-only structure: mappings become dictionaries and
    tuples lists. The readers of the contracts know ``dict`` and ``list``."""
    if isinstance(value, Mapping):
        return {key: thaw(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [thaw(item) for item in value]
    return value


def reference_key(key: object) -> bool:
    """Whether ``key`` names a reference, or a list of them: a name the
    contracts read as one, ``id`` or ``ref``, or one that ends in ``_ref``,
    ``_refs``, ``_id`` or ``_ids`` after a kind of the convention
    (``asset_id``, ``memory_refs``)."""
    if not isinstance(key, str) or key in _NOT_A_REFERENCE:
        return False
    if key in REF_KEYS or key in ("id", "ref"):
        return True
    return any(key.endswith(suffix) and key[: -len(suffix)] in KINDS for suffix in _SUFFIXES)


def ref_of(value: object, key: str, list_key: str = "") -> Ref | None:
    """The typed reference ``value`` stands for under ``key``, or None for
    anything else. A value written ``kind:id`` is taken as it is. A bare id
    takes the kind its key names or, for a plain ``id``, the kind of the list
    the record is in."""
    if not isinstance(value, str):
        return None
    try:
        return Ref.parse(value)
    except ValueError:
        pass
    if not valid_id(value):
        return None
    kind = _kind_of_key(key, list_key)
    return Ref(kind, value) if kind is not None else None


def _kind_of_key(key: str, list_key: str) -> str | None:
    for suffix in _SUFFIXES:
        if key.endswith(suffix) and key[: -len(suffix)] in KINDS:
            return key[: -len(suffix)]
    return _KIND_OF_LIST.get(list_key) if key in ("id", "ref") else None


def _reference_values(node: object, skip: tuple[str, ...] = ()) -> Iterator[Ref]:
    """Every typed reference that a value under a key naming one stands for,
    at any depth."""
    for key, value, _where, container, _draft in members(node):
        if key in skip or not reference_key(key):
            continue
        for item in value if isinstance(value, list) else [value]:
            found = ref_of(item, key, container)
            if found is not None:
                yield found


def supplied_in(node: object, skip: tuple[str, ...] = ()) -> frozenset[Ref]:
    """Every reference a structure supplies."""
    return frozenset(_reference_values(node, skip))


def identity_of(item: object, collection: str) -> Ref | None:
    """The reference a record of a collection is known by: the first typed
    reference of the collection's kind that it carries, or None."""
    if not isinstance(item, dict):
        return None
    wanted = COLLECTIONS[collection]
    for key, value in item.items():
        if reference_key(key):
            for member in value if isinstance(value, list) else [value]:
                found = ref_of(member, key, collection)
                if found is not None and found.kind == wanted:
                    return found
    return None


# The fields of a row that say which text the row is about.
_TYPE_AND_ROLE = ("type", "role")


def _selectors(key: str) -> frozenset[str]:
    """The type or role a key names (``T05``, ``impression``); nothing for any
    other key."""
    return frozenset({key}) if key in _TYPES_AND_ROLES else frozenset()


def _range(holder: object) -> tuple[int, int] | None:
    """``(at least, at most)`` words, read where a band states it: a pair of
    its own, or under ``words`` as a pair or as ``min`` and ``max``."""
    words = holder
    if isinstance(holder, Mapping):
        words = holder.get("words")
        if isinstance(words, Mapping):
            words = [words.get("min"), words.get("max")]
    if (
        isinstance(words, list | tuple)
        and len(words) == 2
        and all(isinstance(count, int) and not isinstance(count, bool) for count in words)
        and 1 <= words[0] <= words[1]
    ):
        return (words[0], words[1])
    return None


def _offered(node: object, labels: frozenset[str] = frozenset()) -> Iterator:
    """``(what a band is filed under, the band, where its range is written)``
    for every capacity band named anywhere in ``text_capacity_bands``, whatever
    its shape. This is the one reader of the bands: ``bands_for`` says which
    are offered, and ``band_range`` says what an offered band admits.

    A band is filed under the types and roles on its way: those of the keys it
    is nested in (``{"title": {"micro": …}}``, ``{"T07": {"story": …}}``) and
    those of the ``type`` and ``role`` fields of the row it is written in.
    """
    if isinstance(node, Mapping):
        row = frozenset(
            value
            for key, value in node.items()
            if key in _TYPE_AND_ROLE and isinstance(value, str) and value in _TYPES_AND_ROLES
        )
        for key, value in node.items():
            if key in BANDS:
                yield labels | row, key, value if _range(value) else node
            elif isinstance(value, str) and value in BANDS:
                yield labels | row, value, node
            else:
                yield from _offered(value, labels | row | _selectors(key))
    elif isinstance(node, list | tuple):
        for item in node:
            yield from _offered(item, labels)
    elif isinstance(node, str) and node in BANDS:
        # A band named bare, in a list: no word range is stated where it is.
        yield labels, node, node


def band_range(view: Snapshot, component_type: str, role: str, band: str) -> tuple[int, int] | None:
    """The words a text of this type in this role may have in this band, as
    the one reader of ``text_capacity_bands`` states them: what every place
    that offers the band says, intersected. None when the band is offered
    without a word range, or is not offered at all."""
    wanted = {component_type, role}
    spans = [
        span
        for labels, name, holder in view._bands
        if name == band and labels <= wanted and (span := _range(holder)) is not None
    ]
    if not spans:
        return None
    low, high = max(span[0] for span in spans), min(span[1] for span in spans)
    return (low, high) if low <= high else None


def _listed(data: Mapping, key: str, problems: Problems, name: str) -> list[Ref]:
    """The typed references of a list of the snapshot that holds nothing but
    references. An entry that is not one is a problem."""
    found = []
    for index, value in enumerate(data.get(key) or []):
        try:
            found.append(Ref.parse(value))
        except ValueError:
            problems.add(f"$.{key}[{index}]", "ref", f"a {name} reference is written kind:id")
    return found


def subject_of(record: object) -> Ref | None:
    """The reference a request record is about, as its ``subject_ref`` names
    it; None for a record that offers no subject."""
    if not isinstance(record, dict):
        return None
    value = record.get("subject_ref")
    return ref_of(value, "subject_ref") if isinstance(value, str) else None


def _unsatisfiable(protected, shows) -> list[Problem]:
    """The protected references that no plan can carry: a component is never
    carried (visuals are requests only), a unit is made by the plan itself,
    and a hero is carried only by an available request whose subject it is.
    Refused here, before anything is paid for."""
    found = []
    for ref in protected:
        if ref.kind == "component":
            found.append(
                Problem(
                    f"$.{PROTECTED}",
                    "ref",
                    f"{ref} is protected, but a component is never carried by a plan: "
                    "a plan names visual requests, not components",
                )
            )
        elif ref.kind == "unit":
            found.append(
                Problem(
                    f"$.{PROTECTED}",
                    "ref",
                    f"{ref} is protected, but a unit is made by the plan itself: "
                    "no plan can carry it",
                )
            )
        elif ref.kind in ("asset", "object") and not any(ref in shown for shown in shows.values()):
            found.append(
                Problem(
                    f"$.{PROTECTED}",
                    "ref",
                    f"{ref} is protected, and no available request shows it: a hero is "
                    "carried by a request whose subject it is",
                )
            )
    return found


def _gone_record(item: object, container: str, gone: frozenset[Ref]) -> bool:
    """Whether a record of a list is one of the records that are gone: the
    reference of its own kind that it carries names one of them."""
    if not isinstance(item, dict):
        return False
    wanted = COLLECTIONS.get(container) or _KIND_OF_LIST.get(container)
    if wanted is None:
        return False
    for key, value in item.items():
        if not reference_key(key):
            continue
        for member in value if isinstance(value, list) else [value]:
            found = ref_of(member, key, container)
            if found is not None and found.kind == wanted and found in gone:
                return True
    return False


def _keep(value: object, key: str, gone: frozenset[Ref]) -> Any:
    """A reference member, or a list of them, without the ones that are gone;
    None when the member itself named only a gone record."""
    if isinstance(value, list):
        return [item for item in value if (found := ref_of(item, key)) is None or found not in gone]
    found = ref_of(value, key)
    return None if found is not None and found in gone else value


def _without(node: object, gone: frozenset[Ref]) -> Any:
    """``node`` with nothing left that a gone record is or names: the record
    itself is taken out of its list, and every reference to it with it."""
    if isinstance(node, dict):
        row = {}
        for key, item in node.items():
            if reference_key(key):
                kept = _keep(item, key, gone)
                if kept is not None:
                    row[key] = kept
            elif isinstance(item, list):
                row[key] = [
                    _without(member, gone) if isinstance(member, dict | list) else member
                    for member in item
                    if not _gone_record(member, key, gone)
                ]
            elif isinstance(item, dict):
                row[key] = _without(item, gone)
            else:
                row[key] = item
        return row
    if isinstance(node, list):
        return [_without(item, gone) for item in node]
    return node


def _refused(problems: Problems):
    """The 422 of a snapshot no plan can be made from, in the shape of a
    refusal under a code of its own."""
    return unprocessable("invalid_input", MESSAGE, {"problems": problems.as_json()})


# A string that is a location: a path of a file system, a drive letter, a
# URL with a scheme, or a network path. The free text of the person is never
# refused for its shape; an address is refused where the builder names
# something -- a reference, a key, a path, an address, and the lists of them
# -- and a value that has the form of a key of the private store is refused
# wherever it stands, under whatever key, alone or in a list.
_ADDRESS_LIKE = re.compile(
    r"^/"
    r"|^[A-Za-z]:[\\\\/]"
    r"|^[A-Za-z][A-Za-z0-9_+.-]*://"
    r"|\\\\"
)
# The keys of the builder whose values name something and are never prose:
# the names, and the suffixes they are built from, in the singular and in
# the plural. This lane's guess, until PR-15 names its own.
STRUCTURAL_KEYS = frozenset(
    {
        "key",
        "path",
        "url",
        "address",
        "keys",
        "paths",
        "urls",
        "addresses",
        "thumbnails",
        "refs",
    }
)
STRUCTURAL_SUFFIXES = (
    "_key",
    "_path",
    "_url",
    "_address",
    "_keys",
    "_paths",
    "_urls",
    "_addresses",
    "_thumbnails",
    "_refs",
)


def structural_key(key: object) -> bool:
    """Whether ``key`` names a reference, a key, a path or an address, and so
    never holds a free text of the person."""
    if not isinstance(key, str):
        return False
    return key in STRUCTURAL_KEYS or reference_key(key) or key.endswith(STRUCTURAL_SUFFIXES)


class Snapshot:
    """The input of a plan, read.

    ``usable`` is what the plan may name: every reference the snapshot
    supplies except what the user excluded. ``protected`` keeps the order of
    the snapshot. ``shows`` says what a visual request puts on the page: the
    request itself and its subject. ``records`` maps the reference of a
    record to the record.

    ``trip_id`` and ``revision`` say what the snapshot was built for. When
    they are given, the owners are asked about the records of the kinds they
    answer for, and their two verdicts are told apart: a record of another
    trip, or none at all, refuses the snapshot here; a record that is no
    longer in force is left out of what is sent, and the omission is
    recorded in ``omitted``. A kind without an owner is left as it is.

    Raises 422 ``invalid_input`` for a snapshot no plan can be made from.
    That is before anything is paid for.
    """

    def __init__(self, data: Mapping, *, trip_id=None, revision=None):
        problems = Problems()
        if not isinstance(data, Mapping):
            problems.add("$", "type", "the snapshot is not an object")
            raise _refused(problems)
        self.trip_id = trip_id
        self.revision = revision
        self.data = thaw(data)
        missing = [key for key in KEYS if key not in self.data]
        if missing:
            problems.add("$", "missing", "missing: " + ", ".join(missing))
        language = self.data.get("language")
        if not isinstance(language, str) or not language:
            problems.add("$.language", "value", "the language of the trip is missing")
        for key in (*COLLECTIONS, PROTECTED, EXCLUDED):
            if self.data.get(key) is not None and not isinstance(self.data[key], list):
                problems.add(f"$.{key}", "type", "must be a list")
        for key, value, where, _container, _draft in members(self.data):
            # A string member, and every string item of a list member: an
            # address is refused at the place it stands, index named.
            if isinstance(value, str):
                places = ((where, value),)
            elif isinstance(value, list):
                places = (
                    (f"{where}[{index}]", item)
                    for index, item in enumerate(value)
                    if isinstance(item, str)
                )
            else:
                continue
            for place, text in places:
                if shaped_like_key(text):
                    problems.add(
                        place,
                        "value",
                        f"{key} is shaped like a key of the private storage: the snapshot "
                        "carries data, not addresses of files",
                    )
                elif structural_key(key) and _ADDRESS_LIKE.search(text):
                    problems.add(
                        place,
                        "value",
                        f"{key} carries an address: the snapshot carries data, not addresses",
                    )
        self.language: str = language if isinstance(language, str) else ""
        self.collections = {key: self.data.get(key) or [] for key in COLLECTIONS}
        # Both lists are read as they stand and supply nothing by themselves:
        # a protected reference must have a record somewhere else.
        supplied = supplied_in(self.data, skip=(PROTECTED, EXCLUDED))
        excluded = _listed(self.data, EXCLUDED, problems, "excluded")
        protected = _listed(self.data, PROTECTED, problems, "protected")
        if problems:
            raise _refused(problems)

        # What the owners answer decides what is sent, and the two verdicts
        # are told apart as the reference registry tells them apart: a record
        # of another trip, or none at all, is a snapshot of the wrong trip
        # and refuses the job here, with the reference named. A record that
        # is no longer in force is left out of what the model would read,
        # and the omission is recorded (ADR-0045).
        foreign, inactive = self._owner_answers(supplied, frozenset(excluded))
        if foreign:
            for ref in sorted(foreign, key=str):
                problems.add(
                    "$",
                    "ref",
                    f"{ref} is not a record of this trip: the snapshot supplies a record "
                    "its owner refuses",
                )
            raise _refused(problems)
        self.omitted: frozenset[Ref] = inactive
        if inactive:
            counts = Counter(ref.kind for ref in inactive)
            logging.getLogger(__name__).warning(
                "the snapshot omits records its owners no longer keep in force: %s",
                ", ".join(f"{kind} {count}" for kind, count in sorted(counts.items())),
            )
        gone = inactive
        if gone:
            # The trip context is a list of answer rows, and a refused row is
            # taken out of it. A shape the purge cannot read -- anything but
            # the list -- would keep the refused record standing in it, or
            # lose it in silence: refused here, for the builder to fix,
            # rather than sent.
            frame = self.data.get("trip_context") or []
            frame_refs = supplied_in(frame) & gone
            if frame_refs and not isinstance(frame, list):
                problems.add(
                    "$.trip_context",
                    "ref",
                    f"{sorted(frame_refs, key=str)[0]} is refused by its owner, and the "
                    "trip context cannot be read around it: it is a list of answer "
                    "rows, or it is refused",
                )
                raise _refused(problems)
            self.data = _without(self.data, gone)
            self.collections = {key: self.data.get(key) or [] for key in COLLECTIONS}
            supplied = supplied_in(self.data, skip=(PROTECTED, EXCLUDED))

        self.excluded = frozenset(excluded)
        self.usable = supplied - self.excluded
        self.protected = tuple(dict.fromkeys(ref for ref in protected if ref not in self.excluded))
        self.records: dict[Ref, dict] = {}
        for collection, items in self.collections.items():
            for item in items:
                found = identity_of(item, collection)
                if found is not None:
                    self.records[found] = item
        for ref in self.protected:
            if ref in gone:
                problems.add(
                    f"$.{PROTECTED}",
                    "ref",
                    f"{ref} is protected by the user and its owner refuses it: the record "
                    "is no longer in force, and the snapshot carries it no more",
                )
            elif ref not in supplied:
                problems.add(
                    f"$.{PROTECTED}",
                    "ref",
                    f"{ref} is protected by the user and the snapshot supplies no such record",
                )
        # The offers are kept as they come: a band may be named in several
        # places, and ``band_range`` reads what every place says of it.
        self._bands = tuple(_offered(self.data["text_capacity_bands"]))
        if not self._bands:
            problems.add(
                "$.text_capacity_bands",
                "value",
                "no capacity band is named; it is one of: " + ", ".join(BANDS),
            )

        # The requests the user excluded are not available: they are named in
        # no unit and show nothing.
        self.requests = {
            ref: record
            for ref, record in self.records.items()
            if ref.kind == "request" and ref not in self.excluded
        }
        # The protected records that exist: those an input that does not fit
        # keeps whole.
        self.protected_records = frozenset(ref for ref in self.protected if ref in self.records)
        # What a visual request puts on the page: itself and its subject. A
        # request names its subject; a record that offers none keeps the
        # wider rule -- everything it mentions is shown.
        self.shows = {}
        for ref, record in self.requests.items():
            subject = subject_of(record)
            self.shows[ref] = (
                frozenset({ref, subject})
                if subject is not None
                else frozenset({ref}) | supplied_in(record)
            )
        problems.extend(_unsatisfiable(self.protected, self.shows))
        if problems:
            raise _refused(problems)

    def _owner_answers(
        self, supplied: frozenset[Ref], excluded: frozenset[Ref]
    ) -> tuple[frozenset[Ref], frozenset[Ref]]:
        """What the owners answer for the records of the kinds they own:
        ``(of another trip or none at all, no longer in force)``. Nothing is
        asked where no owner answers; a kind without one is left as it is."""
        if self.trip_id is None or self.revision is None:
            return frozenset(), frozenset()
        foreign: set[Ref] = set()
        inactive: set[Ref] = set()
        for ref in supplied - excluded:
            if ref.kind not in refs.registered():
                continue
            verdict = refs.resolve(self.trip_id, ref, revision=self.revision).verdict
            if verdict is refs.Verdict.DANGLING:
                foreign.add(ref)
            elif verdict is refs.Verdict.INACTIVE:
                inactive.add(ref)
        return frozenset(foreign), frozenset(inactive)

    def bands_for(self, component_type: str, role: str) -> frozenset[str]:
        """The capacity bands offered for a text of this type in this role,
        whether or not a range is written with them: ``band_range`` reads what
        an offered band admits."""
        wanted = {component_type, role}
        return frozenset(band for labels, band, _holder in self._bands if labels <= wanted)


__all__ = [
    "BANDS",
    "COLLECTIONS",
    "EXCLUDED",
    "KEYS",
    "MESSAGE",
    "PROTECTED",
    "Snapshot",
    "band_range",
    "identity_of",
    "ref_of",
    "reference_key",
    "subject_of",
    "supplied_in",
    "thaw",
]
