"""Owner commands for versioned corrections, exclusions and protection."""

import json
import uuid
from dataclasses import dataclass

from travelbook.catalog import corpus as catalog
from travelbook.core.errors import conflict, invalid, not_found, unprocessable
from travelbook.core.refs import REF_MAX_LENGTH, TRIP_CONTEXT, Ref, resolve
from travelbook.core.text import named, unstorable
from travelbook.editorial import overlay
from travelbook.editorial.models import Correction
from travelbook.interview import corpus as interview
from travelbook.knowledge import corpus as knowledge
from travelbook.trips import corpus as trip_corpus
from travelbook.trips import services as trips

KINDS = frozenset(
    {"asset", "observation", "object", "topic", "answer", "claim", "memory", "request"}
)
FIELDS = {"answer": "text", "claim": "value", "memory": "summary"}
FLAGS = {"exclude": "excluded", "protect": "protected"}
PHOTOGRAPHIC = frozenset({"asset", "observation", "object"})


@dataclass(frozen=True)
class Command:
    operation: str
    target: Ref
    revision: int
    field: str
    value: object


def _malformed():
    return invalid("Send exactly the members of one editorial operation.")


def _envelope(body):
    operation = body.get("operation")
    if not isinstance(operation, str) or operation not in ("correct", *FLAGS):
        raise _malformed()
    member = "replacement" if operation == "correct" else FLAGS[operation]
    if set(body) != {"operation", "target_ref", "expected_revision", member}:
        raise _malformed()
    revision = body["expected_revision"]
    if type(revision) is not int or revision < 1:
        raise _malformed()
    reference = body["target_ref"]
    if not isinstance(reference, str) or len(reference) > REF_MAX_LENGTH:
        raise _malformed()
    try:
        target = Ref.parse(reference)
    except ValueError:
        raise _malformed() from None
    if operation == "correct":
        replacement = body[member]
        if not isinstance(replacement, dict) or set(replacement) != {"field", "value"}:
            raise _malformed()
        field, value = replacement["field"], replacement["value"]
        if not isinstance(field, str):
            raise _malformed()
    else:
        field, value = member, body[member]
        if type(value) is not bool:
            raise _malformed()
    return Command(operation, target, revision, field, value)


def _invalid_value():
    return unprocessable("invalid_input", "This replacement is not allowed for the target.")


def _original(trip, command, row):
    if FIELDS.get(command.target.kind) != command.field:
        raise _invalid_value()
    if command.field == "text":
        original = row["original_text"] or "\n".join(row["option_labels"])
        if row["status"] != "answered" or not original:
            raise _invalid_value()
        value = command.value
        if not isinstance(value, str):
            raise _invalid_value()
        # Name the first prohibited code point even when stripping the text
        # would make it empty. Never normalize or echo the proposed words.
        character = unstorable(value)
        if character is not None:
            message = (
                f"The replacement holds {named(character)}, a character that cannot be stored."
            )
            raise unprocessable("invalid_input", message, {"replacement.value": [message]})
        if not value.strip() or len(value) > trips.limits_of(trip).max_story_chars:
            raise _invalid_value()
        return original
    knowledge.validate_replacement(command.field, command.value)
    return row[command.field]


def _inputs(trip):
    photos = trip_corpus.photos(trip)
    known = knowledge.read(trip)
    answers = interview.answers(trip)
    requests = catalog.requests(trip)
    rows = {row["ref"]: row for row in [*photos, *known["rows"], *answers, *requests]}
    return rows, answers, known["evidence"], known["links"]


def _receipt(operation_id, revision, affected, *, changed):
    return trips.Answer(
        200,
        {
            "operation_id": str(operation_id),
            "revision": revision,
            "invalidation": {"affected_refs": sorted(affected)},
            "changed": changed,
        },
    )


def _same_value(old, new):
    # JSON booleans are not the numbers zero and one.
    if isinstance(old, bool) or isinstance(new, bool):
        return type(old) is type(new) and old == new
    return old == new


def _change(trip, body):
    command = _envelope(body)
    trips.revision_in_force(trip, expected_revision=command.revision)
    target = str(command.target)
    if command.target.kind not in KINDS:
        raise not_found()
    resolved = resolve(trip.pk, command.target, revision=command.revision)
    if not resolved.ok:
        raise not_found()
    rows, answers, evidence, links = _inputs(trip)
    row = rows.get(target)
    if row is None or row["revision"] > command.revision:
        raise not_found()

    # Every operation must address a locally scoped record. A historical
    # local dependency can still be read; missing, foreign and future ones
    # must not be made eligible through any editorial operation.
    known = set(rows) | {str(TRIP_CONTEXT)}
    dependencies = set(row.get("_requires", ()))
    if (
        not dependencies <= known
        or row.get("_issue") == "unresolved_dependency"
        or any(rows[ref]["revision"] > command.revision for ref in dependencies & rows.keys())
    ):
        raise _invalid_value()

    history = overlay.history(trip)
    previous = overlay.latest(history, command.operation, target)
    excluded = overlay.exclusions(history)
    protected = overlay.protections(history, answers)
    if command.operation == "correct":
        original = _original(trip, command, row)
        old = previous.replacement if previous is not None else original
    elif command.operation == "exclude":
        old = target in excluded
        if command.value and target in protected:
            raise conflict("Withdraw protection before excluding this record.")
    else:
        old = target in protected
        if command.value and (target in excluded or row.get("_issue") == "excluded"):
            raise conflict("Restore the excluded record before protecting it.")

    if _same_value(old, command.value):
        # If there was no matching operation, the receipt itself supplies a
        # stable ID. A no-op is not a new operation or revision.
        ident = previous.pk if previous is not None else uuid.uuid4()
        return _receipt(ident, command.revision, (), changed=False)

    edges = overlay.reverse_edges(rows, evidence, links)
    affected = (
        overlay.descendants(edges, {target}) if command.operation != "protect" else {target}
    )
    photographic = command.operation == "exclude" and command.target.kind in PHOTOGRAPHIC
    if command.operation == "exclude":
        if command.value:
            excluded.add(target)
        else:
            excluded.discard(target)
        trip_corpus.set_exclusions(trip, excluded)
    revision = trips.advance_editorial(trip, command.operation, photographic=photographic)
    kept = Correction.objects.create(
        trip=trip,
        revision=revision,
        actor=trip.owner,
        operation=command.operation,
        target_ref=target,
        field=command.field,
        original=old,
        replacement=command.value,
        provenance={"producer": "person", "actor_id": str(trip.owner_id)},
        affected_refs=sorted(affected),
        supersedes=previous,
    )
    return _receipt(kept.pk, revision.number, affected, changed=True)


def apply(user, trip_id, body, *, idempotency_key):
    """Owner lock and receipt lookup precede validation against changing state.

    The shared receipt, revision, operation and corpus fence commit together.
    No generation is enqueued by this command.
    """
    key = trips.idempotency_key(idempotency_key)
    canonical = json.dumps(body, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    fingerprint = trips.request_fingerprint("corrections", canonical)
    return trips.answer_request(user, trip_id, key, fingerprint, lambda trip: _change(trip, body))
