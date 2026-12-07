"""Resolvers for the kinds this module owns, and the canonical references of
its records.

A resolver answers for one trip: the record, the revision it was made in and
whether it is still in force. An observation or an object is in force while it
is active; a claim unless it was retracted; a memory while it is active. A
relation links records; it is not a kind a reference can name.
"""

from django.core.exceptions import ValidationError
from django.db.models import F

from travelbook.core import refs
from travelbook.core.refs import Ref, Target
from travelbook.knowledge.models import Claim, Memory, ObjectCandidate, Observation, Topic


def _found(model, ref_id: str, trip_id, in_force) -> Target | None:
    try:
        row = model.objects.annotate(made_in=F("revision__number")).get(pk=ref_id, trip_id=trip_id)
    except (ValidationError, ValueError, TypeError):
        # Not the id of a record: a local ID the response did not declare.
        return None
    except model.DoesNotExist:
        return None
    return Target(row, row.made_in, in_force(row))


def observation(trip_id, ref_id: str) -> Target | None:
    return _found(Observation, ref_id, trip_id, lambda row: row.active)


def object(trip_id, ref_id: str) -> Target | None:
    return _found(ObjectCandidate, ref_id, trip_id, lambda row: row.active)


def claim(trip_id, ref_id: str) -> Target | None:
    return _found(Claim, ref_id, trip_id, lambda row: row.status != Claim.Status.RETRACTED)


def memory(trip_id, ref_id: str) -> Target | None:
    return _found(Memory, ref_id, trip_id, lambda row: row.active)


def observation_ref(observation: Observation) -> Ref:
    return Ref("observation", str(observation.id))


def object_ref(candidate: ObjectCandidate) -> Ref:
    return Ref("object", str(candidate.id))


def claim_ref(claim: Claim) -> Ref:
    return Ref("claim", str(claim.id))


def memory_ref(memory: Memory) -> Ref:
    return Ref("memory", str(memory.id))


def register_resolvers() -> None:
    """Tell the shared registry who answers for these kinds. Called once, when
    the application starts."""
    refs.register("observation", observation)
    refs.register("object", object)
    refs.register("claim", claim)
    refs.register("memory", memory)
    refs.register("topic", topic)


def topic(trip_id, ref_id: str) -> Target | None:
    try:
        row = Topic.objects.select_related("snapshot__revision", "snapshot__trip").get(
            pk=ref_id, snapshot__trip_id=trip_id
        )
    except (ValidationError, ValueError, TypeError, Topic.DoesNotExist):
        return None
    revision = row.snapshot.revision.number
    active = row.active and row.snapshot.trip.active
    return Target(
        row, revision, active and row.snapshot.trip.current_revision == revision, historical=active
    )


def topic_ref(row: Topic) -> Ref:
    return Ref("topic", str(row.pk))
