"""Where a request is, and how it moves on: the lifecycle of a component.

A request is a plan; a component is a thing -- a text, or a file in the
private storage. The two are kept apart here:

* a status is written by the host alone. A model never sends one (a request
  item that carries ``status`` is refused by ``services``), no route takes one
  from a client, and there is no function that sets a status to what a caller
  names: each move is its own service with its own guard;
* a request says ``ready`` only once its component exists, and the component
  is real: a text that was checked, or a file that was opened, hashed,
  decoded and measured (``catalog.files``) -- never what a producer claims;
* every move re-reads the request under a lock, in the revision in force: a
  result made for another revision gets 409 and nothing is stored. The row
  of the trip is locked first, the row of the request second -- one order
  for every move, so that two writers take turns instead of each holding
  what the other waits for (ADR-0048).

The table of moves::

    from        to
    candidate   approved, excluded
    approved    queued, ready, excluded
    queued      ready, failed, excluded
    failed      queued, excluded
    ready       excluded
    excluded    nothing: final

``approve`` and ``exclude`` are for every module that selects or hides a
request (editorial, knowledge, interview, the pages). ``schedule``, ``fail``
and ``retry`` are called through ``artwork.services``, which alone knows
whether a way of making the type exists. ``add_text`` and ``register_file``
are where a component comes into being, and they end in ``made``. The
database repeats the table for every other path (migration ``0003``): a
request is born a candidate, an ``UPDATE`` to a status that does not follow
from the last one is refused, and so is ``ready`` for a request that has no
component.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from typing import TYPE_CHECKING

from django.db import transaction
from django.db.models import QuerySet
from django.utils import timezone

from travelbook.catalog import files, refs, rules, services
from travelbook.catalog.models import (
    PRODUCTION_VERSION_SYNTAX,
    Component,
    ComponentRequest,
    Origin,
    RequestStatus,
    ReviewStatus,
)
from travelbook.contracts.checks import EVIDENCE_KINDS, members
from travelbook.contracts.problems import Problem, Problems, refusal
from travelbook.contracts.quotes import holding
from travelbook.contracts.reading import Reader
from travelbook.core import provenance
from travelbook.core.errors import ApiError, conflict
from travelbook.core.refs import KINDS, Ref, resolve
from travelbook.trips import services as trips

if TYPE_CHECKING:
    from travelbook.contracts.checks import Expected
    from travelbook.trips.models import Trip

# The kinds a component is made from and that a person may correct or
# exclude later: the evidence of spec/02, the objects and the topics. Not the
# requests and components it depends on, and not the scopes (units, funnels).
SOURCE_KINDS = (*EVIDENCE_KINDS, "object", "topic")

# The text types whose text is a quote: exact, from the source, never edited.
QUOTE_TYPES = ("T06", "T08")
# What writes a text component, for ``production_version``.
TEXT_PRODUCTION = "text@1"
# What names a producer and its version, as ``photo@1`` (the database asks
# the same of the column).
PRODUCTION_VERSION = re.compile(PRODUCTION_VERSION_SYNTAX)
# What ``generator`` may name: the model call that made the file, the model,
# and with which settings. Values are short texts and numbers; never a key.
GENERATOR_KEYS = frozenset(
    {"config_version", "model_call", "model_id", "prompt_version", "seed", "style_version"}
)

CANDIDATE, APPROVED, QUEUED, READY, FAILED, EXCLUDED = RequestStatus.values

# From each status, to which a request may move. ``excluded`` is final. A
# request is born a candidate and nothing else; only what the host selected
# is made (AC15), so a candidate is approved first and nothing is made of a
# candidate directly.
TRANSITIONS: dict[str, frozenset[str]] = {
    CANDIDATE: frozenset({APPROVED, EXCLUDED}),
    APPROVED: frozenset({QUEUED, READY, EXCLUDED}),
    QUEUED: frozenset({READY, FAILED, EXCLUDED}),
    FAILED: frozenset({QUEUED, EXCLUDED}),
    READY: frozenset({EXCLUDED}),
    EXCLUDED: frozenset(),
}
# Text is written for a request that was selected (approved or queued): only
# selected requests are produced (AC15). L5's own requests enter the
# lifecycle as selected -- the plan selected them -- which their writer
# makes true with ``approve`` until PR-17 selects them itself (ADR-0048).
# A file is made only for a request that was selected as well.
TEXT_FROM = (APPROVED, QUEUED)
FILE_FROM = (APPROVED, QUEUED)


# --- A stored request, read again -----------------------------------------------


def item_of(request: ComponentRequest) -> dict:
    """A stored request as it was on the wire, to be read again."""
    return {
        "type": request.type,
        "role": request.role,
        "subject_ref": request.subject_ref,
        "scope_ref": request.scope_ref,
        "source_refs": request.source_refs,
        "description": request.description,
        "visual_constraints": request.visual_constraints,
        "priority": request.priority,
        "payload": request.payload,
    }


def in_force_problems(trip_id, revision: int, request: ComponentRequest) -> list[Problem]:
    """What is no longer true of a stored request at this revision: it is
    read again against the contract as it is now -- ``spec_version`` is not
    compared, for contract versioning is not in this pull request
    (ADR-0048) -- with its type and role, and every reference, which may
    have been retracted, excluded or switched off since."""
    return services.request_problems(
        trip_id,
        revision,
        item_of(request),
        draft=request.activation is not None,
    )


def source_links(request: ComponentRequest) -> list[str]:
    """The references a request is made from: its sources, what its payload
    names and what it depends on, of the kinds a person may correct or
    exclude -- each once, in the order the request names them, compared as
    they are written canonically: one record is one reference, however its
    UUID is spelled. What a request is about (its subject and its scope) is
    not a source: it is kept apart, as ``subject_ref``."""
    found: list[str] = []

    def take(value) -> None:
        if not isinstance(value, str) or value.partition(":")[0] not in SOURCE_KINDS:
            return
        try:
            written = str(Ref.parse(value))
        except ValueError:
            written = value
        if written not in found:
            found.append(written)

    for value in request.source_refs:
        take(value)
    for key, value, _where, _container, _draft in members(request.payload):
        if key in services.PAYLOAD_REFS:
            for item in value if isinstance(value, list) else [value]:
                take(item)
    for value in request.dependencies:
        take(value)
    return found


def waiting_problems(request: ComponentRequest, path: str = "$") -> list[Problem]:
    """Why a request is a draft that still waits: its option was not chosen,
    so the placeholder of a claim it cites is no claim yet."""
    problems = Problems()
    if request.activation is not None:
        problems.add(
            path,
            "waiting",
            "the request is a draft of an option that was not chosen yet",
        )
    for key, value, where, _container, _draft in members(request.payload, f"{path}.payload"):
        if key not in services.PAYLOAD_REFS:
            continue
        for item in value if isinstance(value, list) else [value]:
            try:
                placeholder = isinstance(item, str) and Ref.parse(item).placeholder_index
            except ValueError:
                continue
            if placeholder is not None:
                problems.add(where, "placeholder", f"{item} is a placeholder, not a claim")
    return problems.items


def dependency_problems(
    trip_id, revision: int, dependencies, *, path: str = "$.dependencies"
) -> list[Problem]:
    """Why what a request depends on is not there for it. A dependency must
    exist, belong to the trip and be in force like any reference (a request
    that was excluded is not). What a request depends on is the component of
    the other request: that request must be ready, and its component in force
    -- not switched off, not refused by the review. A request that was not
    made yet, or failed, is a dependency that is not there."""
    problems = Problems()
    reader = Reader(trip_id, revision, None, False, problems)
    for index, item in enumerate(dependencies):
        at = f"{path}[{index}]"
        ref = reader.ref(item, KINDS, at)
        if ref is None or ref.kind != "request":
            continue
        other = resolve(trip_id, ref, revision=revision).record
        if not isinstance(other, ComponentRequest):
            continue
        if other.status == FAILED:
            problems.add(at, "dependency", f"{ref} was to be made and failed")
        elif other.status != READY:
            problems.add(at, "dependency", f"{ref} is not made yet")
        else:
            component = component_of(other)
            if (
                component is None
                or not component.active
                or component.review_status == ReviewStatus.REJECTED
            ):
                problems.add(at, "dependency", f"{ref} has no component that is in force")
    return problems.items


def remember_inputs(request: ComponentRequest, key: str) -> ComponentRequest:
    """Write the resolved-input key of a request, which ``artwork`` computes
    from the request and from what its records said."""
    ComponentRequest.objects.filter(pk=request.pk).update(cache_key=key)
    request.cache_key = key
    return request


# --- Text -----------------------------------------------------------------------


def quote_problems(
    request: ComponentRequest, text: str, original_text: Expected | None
) -> list[str]:
    """Why ``text`` is not the quote the request asks for (T06, T08). The text
    must be word for word in a cited answer, read through ``original_text``;
    a quote nobody can compare is not made."""
    read = original_text if original_text is not None else (lambda ref: None)
    originals = []
    cited = [*request.source_refs, *(request.payload.get("source_refs") or [])]
    for source in dict.fromkeys(cited):
        try:
            ref = Ref.parse(source)
        except ValueError:
            continue
        if ref.kind == "answer":
            original = read(ref)
            if isinstance(original, str) and original:
                originals.append(original)
    if not originals:
        return ["no cited answer can be read, so the quote is not verified"]
    if holding(text, originals) is None:
        return ["the text is not word for word in a cited answer"]
    return []


def text_target(
    trip: Trip,
    request: ComponentRequest,
    text: str,
    *,
    original_text: Expected | None = None,
    expected_revision: int | None = None,
) -> tuple[ComponentRequest, Component | None]:
    """The request a text may be made for, locked for the transaction; or,
    for a request that is ready and already holds this text, the component it
    has -- so that a text given again makes nothing twice.

    Everything is said about the row as the database holds it: whether the
    text is the one an L1–L4 request was checked for, and whether a quote
    written by L5 (T06, T08) is word for word in a cited answer, which
    ``original_text`` reads. A request whose evidence is no longer in force,
    or that still waits for its option, gets none.

    Called by ``services.add_text`` inside its transaction; the caller then
    makes the component and calls ``made``.
    """
    revision = trips.revision_in_force(trip, expected_revision=expected_revision)
    current = locked(trip, request, revision)
    if not current.type.startswith("T"):
        raise ValueError("only a text request takes a text")
    if current.producer in services.LAYER_PRODUCERS and text != current.payload.get("text"):
        raise refusal(
            [
                Problem(
                    "$",
                    "content",
                    "text: a text asked for by L1–L4 is the quote the request was checked for",
                )
            ]
        )
    if current.type in QUOTE_TYPES and current.producer not in services.LAYER_PRODUCERS:
        found = [f"text: {problem}" for problem in quote_problems(current, text, original_text)]
        if found:
            raise refusal([Problem("$", "content", problem) for problem in found])
    if current.status == READY:
        component = component_of(current)
        if component is not None and component.text == text:
            return current, component
        raise _status_conflict(current)
    if current.status not in TEXT_FROM:
        raise _status_conflict(current)
    _made_for(current, revision)
    problems = [
        *in_force_problems(trip.id, revision.number, current),
        *dependency_problems(trip.id, revision.number, current.dependencies),
        *waiting_problems(current),
    ]
    if problems:
        raise refusal(problems, message="The text cannot be made for this request.")
    return current, None


# --- Files ----------------------------------------------------------------------


def generator_problems(generator: object) -> list[str]:
    """What is wrong with ``generator``: the record of what generated a file."""
    if not isinstance(generator, dict):
        return ["generated art names the model call and the model that made it"]
    found = []
    for key, value in generator.items():
        if key not in GENERATOR_KEYS:
            found.append(f"{key} is not part of a generator")
        elif key == "seed":
            if not isinstance(value, int) or isinstance(value, bool):
                found.append("seed is a whole number")
        elif (
            not isinstance(value, str)
            or not value
            or len(value) > provenance.VALUE_MAX_LENGTH
            or any(unicodedata.category(char) in ("Cc", "Cs") for char in value)
        ):
            found.append(f"{key} is a short text on one line")
        elif key == "model_call":
            try:
                identified = uuid.UUID(value)
            except ValueError:
                found.append("model_call is the id of the model call")
            else:
                if str(identified) != value:
                    found.append("model_call is the id of the model call")
    for key in ("model_call", "model_id"):
        if key not in generator:
            found.append(f"{key} is missing")
    return found


def _admitted(current: ComponentRequest, origin: str, key: str) -> Component | None:
    """Whether a file may be made for the request as the database holds it.
    A file given again for a request that is ready returns the component it
    already has; any other request that is ready, or not selected, is a
    conflict. Generated art is made only for a scheduled production."""
    if current.status == READY:
        component = component_of(current)
        if component is not None and component.file_key == key:
            return component
        raise _status_conflict(current)
    if origin == Origin.GENERATED and current.status != QUEUED:
        raise conflict(
            "Generated art is registered only for a request whose production was scheduled.",
            {"status": current.status},
        )
    if current.status not in FILE_FROM:
        raise _status_conflict(current)
    return None


def register_file(
    trip: Trip,
    request: ComponentRequest,
    key: str,
    *,
    origin: str,
    made_by: str,
    provenance_value: dict,
    geometry: dict | None = None,
    generator: dict | None = None,
    expected_revision: int | None = None,
    profile: rules.Capabilities,
) -> Component:
    """The file component made for a request of ``trip``, and the request is
    then ready.

    Nothing the producer says of its file is taken as fact: the file is
    opened under ``key`` -- a key the storage made, in the namespace of the
    trip -- hashed, decoded and measured here (``catalog.files``), and the
    ``content_hash`` of the component is the one measured. ``origin`` must be
    one the type may have: a photo is never generated, and generated art
    (``origin="generated"``, with its ``generator``) is registered only for a
    request whose production was scheduled -- it is made by a job that went
    through a provider, never beside one. The request must have been selected
    (approved or queued): nothing is made for a candidate. A cutout (V02)
    must have real transparency with something in front of it.

    ``profile`` is the ways of making a component that have a producer in
    this build and configuration (``rules.Capabilities``): ready means a
    producer stands behind the file, and a file for a production with none is
    refused, whatever the producer that made it says (ADR-0048). The type,
    the origin and the producer are said again, under the lock, about the row
    as the database holds it.
    """
    found_rule = rules.rule(request.type)
    if found_rule is None or found_rule.production == "text":
        raise ValueError("only a request for a file takes a file")
    if origin not in found_rule.origins:
        raise ValueError(f"{request.type} is not made as {origin!r}")
    if not profile.can(found_rule.production):
        raise conflict(
            f"{request.type} is made by {found_rule.production}, which has no producer here",
            {"type": request.type, "production": found_rule.production},
        )
    problems = Problems()
    for problem in provenance.problems(provenance_value):
        problems.add("$.provenance", "provenance", problem)
    if not PRODUCTION_VERSION.fullmatch(made_by):
        problems.add("$.made_by", "version", 'is what made the file and its version, as "photo@1"')
    if origin == Origin.GENERATED:
        for problem in generator_problems(generator):
            problems.add("$.generator", "generator", problem)
    elif generator is not None:
        problems.add("$.generator", "generator", "is given only for generated art")
    if geometry is not None and not isinstance(geometry, dict):
        problems.add("$.geometry", "type", "geometry is an object")
    if problems:
        raise refusal(problems.items, message="The file does not satisfy the contract.")

    # Nothing is read from the storage for a request that is in no state to
    # take a file. The same look is taken again under the lock below.
    try:
        held = ComponentRequest.objects.only("status").get(pk=request.pk, trip_id=trip.id)
    except ComponentRequest.DoesNotExist:
        raise ValueError("the request is not a request of this trip") from None
    again = _admitted(held, origin, key)
    if again is not None:
        return again

    # The file is read before anything is locked: a producer writes a file
    # once, under a key of its own, and nothing changes it afterwards. What
    # the measure refuses is the file's content, and is the producer's 422;
    # a failure of the storage itself raises as it is -- the attempt is
    # asked again (the job runner's), never a 422 for what the content is
    # not at fault for. The file a failed attempt leaves is an orphan for
    # PR-30 (ADR-0048).
    try:
        stored = files.measure(trip.id, key, found_rule.formats)
    except files.Refused as error:
        raise refusal([Problem("$.file", "file", str(error))]) from None
    if request.type == "V02" and not stored.alpha:
        raise refusal(
            [Problem("$.file", "file", files.NO_ALPHA)], message="The cutout is not a cutout."
        )
    measured = dict(geometry or {})
    for name in ("width", "height"):
        if stored.width is not None:
            if name in measured and measured[name] != getattr(stored, name):
                raise refusal(
                    [
                        Problem(
                            f"$.geometry.{name}",
                            "geometry",
                            f"the file is {stored.width} × {stored.height} pixels",
                        )
                    ]
                )
            measured[name] = getattr(stored, name)
    if stored.alpha is not None:
        if "alpha" in measured and measured["alpha"] != stored.alpha:
            raise refusal(
                [
                    Problem(
                        "$.geometry.alpha",
                        "geometry",
                        "the file has real transparency" if stored.alpha else files.NO_ALPHA,
                    )
                ]
            )
        measured["alpha"] = stored.alpha
    # What the file takes is the catalog's own measurement, never the
    # producer's number (ADR-0049, item 6).
    measured["byte_size"] = stored.size

    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        current = locked(trip, request, revision)
        # The row as the database holds it is what counts: the type, the
        # origin and the producer are said again about it.
        locked_rule = rules.rule(current.type)
        if locked_rule is None or locked_rule.production == "text":
            raise ValueError("only a request for a file takes a file")
        if origin not in locked_rule.origins:
            raise ValueError(f"{current.type} is not made as {origin!r}")
        if not profile.can(locked_rule.production):
            raise conflict(
                f"{current.type} is made by {locked_rule.production}, which has no producer here",
                {"type": current.type, "production": locked_rule.production},
            )
        if current.type == "V02" and not stored.alpha:
            raise refusal(
                [Problem("$.file", "file", files.NO_ALPHA)], message="The cutout is not a cutout."
            )
        again = _admitted(current, origin, key)
        if again is not None:
            return again
        _made_for(current, revision)
        found = [
            *in_force_problems(trip.id, revision.number, current),
            *dependency_problems(trip.id, revision.number, current.dependencies),
            *waiting_problems(current),
        ]
        if found:
            raise refusal(found, message="The file cannot be made for this request.")
        component = Component.objects.create(
            request=current,
            type=current.type,
            role=current.role,
            subject_ref=current.subject_ref,
            origin=origin,
            file_key=key,
            geometry=measured or None,
            generator=dict(generator) if generator is not None else None,
            content_hash=stored.content_hash,
            provenance=dict(provenance_value),
            source_refs=source_links(current),
            cache_key=current.cache_key,
            production_version=made_by,
            review_status=ReviewStatus.PENDING,
        )
        made(current)
        request.status = current.status
        return component


# --- The status machine ---------------------------------------------------------


def may_move(from_status: object, to_status: object) -> bool:
    """Whether a request may move from one status to the other. Staying is
    not a move."""
    return from_status != to_status and to_status in TRANSITIONS.get(from_status, ())


def locked(trip: Trip, request: ComponentRequest, revision) -> ComponentRequest:
    """The request as the database holds it now, locked for the transaction.
    ``revision`` is the one ``trips.services.revision_in_force`` returned:
    the row of the trip is locked before the row of the request, by
    construction -- there is no lock of a request without it. The lock is of
    the request's row alone, so a revision written meanwhile waits its turn
    instead of the two rows holding each other. A request of another trip,
    or none, is a mistake of the caller."""
    try:
        return (
            ComponentRequest.objects.select_for_update(of=("self",))
            .select_related("revision")
            .get(pk=request.pk, trip_id=trip.id)
        )
    except ComponentRequest.DoesNotExist:
        raise ValueError("the request is not a request of this trip") from None


def _made_for(current: ComponentRequest, revision) -> None:
    """The request must have been made for the revision in force: a request
    of an earlier revision is not approved, made or scheduled. The revision
    was read -- and the row of the trip locked -- before the request's row
    was: one order everywhere, so that two writers take turns instead of
    waiting for each other (ADR-0048)."""
    if current.revision_id != revision.pk:
        raise conflict(
            "The request was made for an earlier revision.",
            {"revision": revision.number, "request_revision": current.revision.number},
        )


def _status_conflict(current: ComponentRequest) -> ApiError:
    return conflict(
        f"The request is {current.status}; it cannot be made now.", {"status": current.status}
    )


def _move(current: ComponentRequest, to_status: str) -> None:
    """Move a locked request to ``to_status``, inside the caller's
    transaction. The table decides; a request becomes ready only once its
    component exists, which is why every caller makes the component first."""
    if to_status not in RequestStatus.values:
        raise ValueError(f"no such status of a request: {to_status}")
    if current.status == to_status:
        return
    if to_status not in TRANSITIONS.get(current.status, ()):
        raise ValueError(f"a request does not move from {current.status} to {to_status}")
    if to_status == READY and not Component.objects.filter(request_id=current.pk).exists():
        raise ValueError("a request is ready only once its component exists")
    ComponentRequest.objects.filter(pk=current.pk).update(
        status=to_status, updated_at=timezone.now()
    )
    current.status = to_status


def made(current: ComponentRequest) -> ComponentRequest:
    """The component of the request was made: the request is ready. Called
    right after the component row was written, in the same transaction."""
    _move(current, READY)
    return current


def _may_be_made(trip: Trip, current: ComponentRequest, revision) -> None:
    """What a request needs before its production is scheduled: every
    reference and dependency in force, and no option waited for. Whether a
    way of making the type exists is said by ``artwork.services``, which
    re-checks it under the same lock."""
    found = [
        *in_force_problems(trip.id, revision.number, current),
        *dependency_problems(trip.id, revision.number, current.dependencies),
        *waiting_problems(current),
    ]
    if found:
        raise refusal(found, message="The request cannot be scheduled.")


def approve(trip: Trip, request: ComponentRequest, *, expected_revision: int | None = None):
    """candidate → approved: the host takes a candidate into the book.

    Whoever calls this has the authority to: L5 selected the request in its
    plan, or the person chose it. What is checked here is what the records
    can say -- the request is a candidate of this revision, every reference
    of it is still in force, and a draft no longer waits for its option.
    Nothing is produced by an approval; approving again changes nothing.
    """
    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        current = locked(trip, request, revision)
        if current.status == APPROVED:
            return current
        if current.status != CANDIDATE:
            raise _status_conflict(current)
        _made_for(current, revision)
        problems = [
            *in_force_problems(trip.id, revision.number, current),
            *waiting_problems(current),
        ]
        if problems:
            raise refusal(problems, message="The request cannot be approved.")
        _move(current, APPROVED)
        request.status = current.status
        return current


def exclude(trip: Trip, request: ComponentRequest) -> ComponentRequest:
    """Anything but excluded → excluded: the person hid the material, or L5
    excluded the candidate. The component, if one was made, is switched off
    in the same transaction: what was excluded is not rendered. An excluded
    request is not brought back; a new revision asks again."""
    with transaction.atomic():
        revision = trips.revision_in_force(trip)
        current = locked(trip, request, revision)
        if current.status == EXCLUDED:
            return current
        _move(current, EXCLUDED)
        Component.objects.filter(request_id=current.pk).update(
            active=False, updated_at=timezone.now()
        )
        request.status = current.status
        return current


def schedule(
    trip: Trip,
    request: ComponentRequest,
    *,
    expected_revision: int | None = None,
) -> ComponentRequest:
    """approved → queued: the production of the request is scheduled.

    Whether a way of making the type exists here and now is said by
    ``artwork.services._schedule``, which re-checks it under this lock --
    ``producible`` is nobody's word but this build's. What is checked here is
    what the records can say: the request is an approved request of this
    revision, with every reference and dependency in force. Scheduling a
    request that is scheduled already changes nothing. Enqueueing the job is
    the job runner's (PR-05): this moves the record and nothing else. The
    one door to a production is the layout's ``enqueue``, which calls the
    private move inside its transaction and makes the job with it (PR-20
    closes it): a request left queued by a caller that stopped after
    ``schedule`` is the door's defect, not the lifecycle's -- what the
    lifecycle promises is that ``schedule`` alone never leaves a request it
    cannot itself move on (ADR-0048).
    """
    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        current = locked(trip, request, revision)
        _made_for(current, revision)
        if current.status == QUEUED:
            return current
        if current.status != APPROVED:
            raise _status_conflict(current)
        _may_be_made(trip, current, revision)
        _move(current, QUEUED)
        request.status = current.status
        return current


def fail(trip: Trip, request: ComponentRequest) -> ComponentRequest:
    """queued → failed: the production failed. A request that failed already,
    or was excluded meanwhile, is left as it is -- a late report of a job
    finds nothing to change. A request that is ready does not fail."""
    with transaction.atomic():
        revision = trips.revision_in_force(trip)
        current = locked(trip, request, revision)
        if current.status in (FAILED, EXCLUDED):
            return current
        if current.status != QUEUED:
            raise _status_conflict(current)
        _move(current, FAILED)
        request.status = current.status
        return current


def retry(
    trip: Trip,
    request: ComponentRequest,
    *,
    expected_revision: int | None = None,
) -> ComponentRequest:
    """failed → queued, under what ``schedule`` asks: a failed production is
    tried again only for what can be made now, as ``artwork.services._retry``
    says under this lock."""
    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        current = locked(trip, request, revision)
        _made_for(current, revision)
        if current.status == QUEUED:
            return current
        if current.status != FAILED:
            raise _status_conflict(current)
        _may_be_made(trip, current, revision)
        _move(current, QUEUED)
        request.status = current.status
        return current


def component_of(request: ComponentRequest) -> Component | None:
    """The component made for a request, as the database holds it; None when
    there is none."""
    return Component.objects.filter(request_id=request.pk).first()


def component_in_force(request: ComponentRequest) -> bool:
    """Whether the request has a component that is in force: not switched
    off, not refused by the review, and its request not excluded."""
    component = component_of(request)
    if component is None:
        return False
    found = refs.component(request.trip_id, str(component.pk))
    return found is not None and found.active


def components_from(trip: Trip, ref: Ref | str) -> QuerySet[Component]:
    """The components of a trip that were made from ``ref``: the answer to
    "what did this evidence produce", for a correction or an exclusion. The
    reference is compared as it is written canonically: a record is one
    reference, however its UUID is spelled."""
    if isinstance(ref, Ref):
        written = str(ref)
    else:
        try:
            written = str(Ref.parse(ref))
        except ValueError:
            written = ref
    return Component.objects.filter(
        request__trip_id=trip.id, source_refs__contains=[written]
    ).select_related("request")


__all__ = [
    "FILE_FROM",
    "GENERATOR_KEYS",
    "PRODUCTION_VERSION",
    "QUOTE_TYPES",
    "SOURCE_KINDS",
    "TEXT_FROM",
    "TEXT_PRODUCTION",
    "TRANSITIONS",
    "approve",
    "component_in_force",
    "component_of",
    "components_from",
    "dependency_problems",
    "exclude",
    "fail",
    "generator_problems",
    "in_force_problems",
    "item_of",
    "locked",
    "made",
    "may_move",
    "quote_problems",
    "register_file",
    "remember_inputs",
    "retry",
    "schedule",
    "source_links",
    "text_target",
    "waiting_problems",
]
