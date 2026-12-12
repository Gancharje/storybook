"""Topics: what L2 made of the photos of a trip together, and the only code
that writes them.

Every function names the trip. ``apply`` writes one grouping in the revision
in force and in one transaction: the grouping -- the snapshot of the input,
versioned as an analysis of L1 is --, its topics, their members, the relations
between them and the requests it asked for. A result made for another revision
gets 409 and nothing is stored. The output is checked here again, against what
the trip holds now and not against what a caller says was shown: every photo
of the corpus in at least one topic, every object in a photo of its topic,
every reference inside the corpus.

The database allows one accepted grouping for a trip, the hash of its input
and the versions it was made under. A second run for the same input and the
versions finds that one: it calls nothing and stores nothing, whatever
revision it was made in -- as an analysis of L1 counts for a later revision
(spec/01). Under other versions, or for other photos, the grouping that is
applied next takes the place of the one before it: the topics of the earlier
one are retracted and its relations are no longer active, in the same
transaction. A reference to a retracted topic is out of force from then on
(``knowledge.refs``).

What is in force is read through ``grouping_in_force`` and ``barrier``: the
grouping made for exactly the photos and analyses the trip has now, under the
versions in force. The barrier is what a later role waits for (spec/01), as
the barrier of L1 is what L2 waits for.

Nothing here decides what a topic means. The topics are the ones the model
wrote; the host adds none, sorts none and names none.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from django.db import IntegrityError, connection, transaction

from travelbook.contracts.problems import Problem, Problems, refusal
from travelbook.contracts.reading import Reader
from travelbook.core.errors import CONFLICT, ApiError
from travelbook.core.refs import LocalIds, Ref
from travelbook.knowledge import analysis, l1, l2, refs, services
from travelbook.knowledge.models import (
    TOPIC_SUMMARY_MAX_LENGTH,
    TOPIC_TITLE_MAX_LENGTH,
    Certainty,
    Grouping,
    ObjectCandidate,
    Observation,
    PhotoAnalysis,
    Relation,
    Topic,
    TopicMembership,
)
from travelbook.trips import corpus as trip_corpus
from travelbook.trips import services as trips

PRODUCER = "L2"

ACCEPTED = Grouping.Status.ACCEPTED
FAILED = Grouping.Status.FAILED

# How the corpus was given to the model (``Grouping.snapshot["mode"]``).
WHOLE = "whole"
CHUNKED = "chunked"

# What the ``attempt`` column of a grouping holds at most
# (``PositiveSmallIntegerField``).
MAX_KEPT_ATTEMPT = 32767


def attempt_kept(attempt: int | None) -> int | None:
    """The attempt number the records keep: an attempt after the first, and
    no more than the column holds -- anything else is not kept (review v4,
    Q2). The attempt is not part of what identifies a grouping."""
    if (
        isinstance(attempt, int)
        and not isinstance(attempt, bool)
        and 1 < attempt <= MAX_KEPT_ATTEMPT
    ):
        return attempt
    return None


def versions_in_force(model_id: str | None = None) -> l2.Versions:
    """The versions a grouping counts under: the prompt as deployed, the
    contract and the catalog as they are, and the model configured. What a
    page, a route or the barrier of the trip reads."""
    return l2.Versions.current(model_id)


# --- The input of L2 ----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Snapshot:
    """The input of L2 for a trip at one moment: what L1 saw of every active
    photo, oldest first, and the accepted analysis each photo was taken
    from."""

    photos: tuple[dict, ...]
    analyses: Mapping[str, PhotoAnalysis]
    l1_versions: l1.Versions

    @property
    def asset_refs(self) -> tuple[str, ...]:
        return tuple(entry["asset_id"] for entry in self.photos)

    def input_hash(self, language: str) -> str:
        """What identifies the input of a grouping, with its versions."""
        return l2.snapshot_hash(self.photos, language=language)

    def manifest(self, chunks: Sequence[Sequence[Mapping]] = ()) -> dict[str, Any]:
        """The coverage manifest that is kept with a grouping: which accepted
        analysis each photo was taken from, and -- when the corpus did not fit
        one call -- which photos each chunk held. Identifiers only: never what
        was sent or what came back."""
        split = len(chunks) > 1
        return {
            "assets": [
                {
                    "asset_id": asset_ref,
                    "analysis_id": str(kept.id),
                    "content_hash": kept.content_hash,
                }
                for asset_ref, kept in self.analyses.items()
            ],
            "mode": CHUNKED if split else WHOLE,
            "chunks": [[entry["asset_id"] for entry in chunk] for chunk in chunks] if split else [],
        }


def _effective_coverage(trip, versions, excluded):
    # L1 continues to count every physical photo. Only L2's editorial
    # input, coverage and reuse omit explicitly excluded photographs.
    return analysis.Coverage(
        tuple(
            state
            for state in analysis.coverage(trip, versions).states
            if state.asset_ref not in excluded
        )
    )


def snapshot(trip, l1_versions: l1.Versions) -> Snapshot:
    """Every active photo of the trip with the analysis of L1 that is in
    force for it and what that analysis saw: its description, its observations
    and its objects that are still active.

    ``AnalysisBlocked`` (409) when a photo has no accepted analysis under the
    versions of L1 in force: the barrier of L1 is what L2 waits for, and 17 of
    18 or 199 of 200 do not go on. Three queries: the analyses, the
    observations, the objects.
    """
    excluded = trip_corpus.exclusions(trip)
    coverage = _effective_coverage(trip, l1_versions, excluded)
    if not coverage.complete:
        raise analysis.AnalysisBlocked(coverage)
    accepted = {
        ref: row
        for ref, row in analysis.accepted_in_force(trip, l1_versions).items()
        if ref not in excluded
    }
    kept = list(accepted.values())
    seen: dict[uuid.UUID, list[dict]] = {row.id: [] for row in kept}
    found: dict[uuid.UUID, list[dict]] = {row.id: [] for row in kept}
    for row in Observation.objects.filter(analysis__in=kept, active=True).order_by(
        "created_at", "pk"
    ):
        if str(refs.observation_ref(row)) in excluded:
            continue
        seen[row.analysis_id].append(
            {"id": str(refs.observation_ref(row)), "text": row.text, "certainty": row.certainty}
        )
    for row in ObjectCandidate.objects.filter(analysis__in=kept, active=True).order_by(
        "created_at", "pk"
    ):
        if str(refs.object_ref(row)) in excluded:
            continue
        found[row.analysis_id].append(
            {
                "id": str(refs.object_ref(row)),
                "label": row.label,
                "attributes": row.attributes,
                "certainty": row.certainty,
            }
        )
    photos = tuple(
        l2.photo(
            asset_ref,
            description=row.description,
            observations=seen[row.id],
            objects=found[row.id],
        )
        for asset_ref, row in accepted.items()
    )
    return Snapshot(photos, accepted, l1_versions)


def find_accepted(
    trip, *, input_hash: str, prompt_version: str, config_version: str
) -> Grouping | None:
    """The accepted grouping of the trip for this input and these versions,
    whichever revision it was made in; None when there is none."""
    return (
        Grouping.objects.filter(
            trip_id=trip.id,
            input_hash=input_hash,
            prompt_version=prompt_version,
            config_version=config_version,
            status=ACCEPTED,
        )
        .order_by("created_at")
        .first()
    )


# --- Writing a grouping -------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Applied:
    """What ``apply`` left: the grouping, the local IDs of the answer as they
    were mapped, and whether an earlier grouping answered instead."""

    grouping: Grouping
    local: LocalIds
    reused: bool


@contextmanager
def _one_writer(trip) -> Iterator[None]:
    """A lock of the database on the grouping of a trip, held until the
    transaction around it ends. Two runs that come back from the model
    together are taken one after the other, and each next one finds what the
    one before wrote."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
            [f"travelbook:l2-grouping:{trip.id}"],
        )
    yield


def _provenance(
    *, model_call_id, model_id: str, prompt_version: str, input_hash: str, attempt: int | None
) -> dict:
    """Where the records of a grouping say they come from: identifiers and
    hashes, never what was sent or what came back."""
    value = {
        "producer": PRODUCER,
        "model_call": str(model_call_id),
        "model_id": model_id,
        "prompt_version": prompt_version,
        "input_hash": input_hash,
    }
    if attempt is not None and attempt > 1:
        value["attempt"] = str(attempt)
    return value


def record_topic(
    trip,
    grouping: Grouping,
    *,
    title: str,
    summary: str,
    position: int,
    provenance_value: dict,
    expected_revision: int | None = None,
) -> Topic:
    """One topic of a grouping, in the revision in force: the title and the
    summary as the model wrote them, at the place the output gave it."""
    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        problems = Problems()
        services._text(title, "$.title", "title", TOPIC_TITLE_MAX_LENGTH, problems)
        services._text(summary, "$.summary", "summary", TOPIC_SUMMARY_MAX_LENGTH, problems)
        services._provenance(provenance_value, problems)
        if not isinstance(grouping, Grouping) or not services._same_trip(Grouping, grouping, trip):
            problems.add("$.grouping", "ref", "is not a grouping of this trip")
        elif grouping.status != ACCEPTED:
            problems.add("$.grouping", "ref", "is not an accepted grouping")
        if isinstance(position, bool) or not isinstance(position, int) or position < 0:
            problems.add("$.position", "value", "the position of a topic is zero or more")
        if problems:
            raise refusal(problems)
        return Topic.objects.create(
            trip=trip,
            revision=revision,
            grouping=grouping,
            position=position,
            title=title,
            summary=summary,
        )


def add_member(
    trip,
    topic: Topic,
    *,
    asset_ref: str,
    object_ref: str | None = None,
    expected_revision: int | None = None,
) -> TopicMembership:
    """A member of a topic, in the revision in force: the photo itself, or an
    object that lies in a photo of the topic.

    The photo must be one the grouping of the topic was made from, and an
    object must be one its accepted analysis located in exactly that photo.
    The same member is not written twice.
    """
    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        problems = Problems()
        if not isinstance(topic, Topic) or not services._same_trip(Topic, topic, trip):
            problems.add("$.topic", "ref", "is not a topic of this trip")
            raise refusal(problems)
        taken_from = {
            entry["asset_id"]: entry for entry in (topic.grouping.snapshot or {})["assets"]
        }
        photo = Reader(trip.id, revision.number, None, False, problems).ref(
            asset_ref, ("asset",), "$.asset_ref"
        )
        excluded = trip_corpus.exclusions(trip)
        if photo is not None and (str(photo) not in taken_from or str(photo) in excluded):
            problems.add("$.asset_ref", "ref", "is not a photo this grouping was made from")
        if object_ref is not None:
            obj = Reader(trip.id, revision.number, None, False, problems).ref(
                object_ref, ("object",), "$.object_ref"
            )
            if photo is not None and obj is not None:
                if str(obj) in excluded or not _lies_in(trip, taken_from, obj, str(photo)):
                    problems.add(
                        "$.object_ref",
                        "object",
                        "the object is not in the photo named, as L1 saw it",
                    )
                elif not TopicMembership.objects.filter(
                    topic=topic, asset_ref=str(photo), object_ref=""
                ).exists():
                    # An object is a member through the photo it lies in, and
                    # that photo is a member of the topic first.
                    problems.add(
                        "$.object_ref",
                        "object",
                        "the photo the object lies in is not a member of the topic",
                    )
        if problems:
            raise refusal(problems)
        try:
            with transaction.atomic():
                return TopicMembership.objects.create(
                    trip=trip,
                    revision=revision,
                    topic=topic,
                    asset_ref=str(photo),
                    object_ref=str(obj) if object_ref is not None else "",
                )
        except IntegrityError:
            problems.add(
                "$.object_ref" if object_ref is not None else "$.asset_ref",
                "duplicate",
                "this photo or object is already a member of this topic",
            )
            raise refusal(problems) from None


def _lies_in(trip, taken_from: Mapping[str, Mapping], obj: Ref, photo: str) -> bool:
    """Whether ``obj`` is an active object the analysis of L1 -- the one the
    grouping took ``photo`` from -- located in ``photo``."""
    entry = taken_from.get(photo)
    if entry is None:
        return False
    try:
        analysis_id = uuid.UUID(entry["analysis_id"])
    except (KeyError, ValueError, AttributeError):
        return False
    return ObjectCandidate.objects.filter(
        pk=obj.id, trip_id=trip.id, asset_ref=photo, analysis_id=analysis_id, active=True
    ).exists()


def _take_the_place(trip, grouping: Grouping) -> bool:
    """Make ``grouping`` the one in force: the topics of every other grouping
    of the trip are retracted and its relations inactive; the topics of this
    one are not retracted and its relations active -- they may have been, when
    a grouping under other versions took their place and this one is run
    again. Says whether anything had to change."""
    earlier = Grouping.objects.filter(trip_id=trip.id, status=ACCEPTED).exclude(pk=grouping.pk)
    changed = (
        Topic.objects.filter(trip_id=trip.id, retracted=False)
        .exclude(grouping=grouping)
        .update(retracted=True)
    )
    changed += Relation.objects.filter(trip_id=trip.id, active=True, grouping__in=earlier).update(
        active=False
    )
    changed += Topic.objects.filter(grouping=grouping, retracted=True).update(retracted=False)
    changed += Relation.objects.filter(grouping=grouping, active=False).update(active=True)
    if changed:
        trip_corpus.changed(trip)
    return bool(changed)


def apply(
    trip,
    response: Mapping[str, Any],
    *,
    model_call_ids: Sequence,
    model_id: str,
    prompt_version: str,
    config_version: str,
    chunks: Sequence[Mapping] = (),
    attempt: int | None = None,
    expected_revision: int | None = None,
) -> Applied:
    """Store one output of L2 for the trip, in the revision in force.

    ``chunks`` holds what the calls on the chunks answered when the corpus did
    not fit one call; ``response`` is then what reconciled them, and nothing
    when it did fit. Raises 422 ``invalid_contract`` for an output that is
    refused -- the chunks' as well as the final one --, ``DoesNotFit`` when
    the corpus cannot be sent as it is, and 409 when the trip is not at
    ``expected_revision`` (or was deleted); in every case nothing is stored.
    Nothing a caller says it showed the model is believed: the corpus is read
    here again, and the answer is checked against that.

    When the trip already has an accepted grouping for this input and these
    versions, that one is returned and nothing is written -- a job delivered
    twice stores nothing twice.
    """
    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        if not model_call_ids or any(not isinstance(call, uuid.UUID) for call in model_call_ids):
            raise ValueError("a grouping names the calls that made it, by their ids")
        found = snapshot(trip, analysis.versions_in_force())
        plan = l2.plan(found.photos, language=trip.language)
        # A corpus sent whole has no chunk outputs; one that was split has
        # exactly one for each chunk the plan makes of it.
        if len(chunks) != (len(plan.chunks) if plan.chunked else 0):
            raise ValueError("the chunks given are not the chunks the corpus is split into")
        problems = Problems()
        # Each chunk's answer is checked against that chunk alone: a photo
        # outside it, or one of it left out, is refused before the answers
        # are reconciled.
        for chunk, output in zip(plan.chunks if plan.chunked else (), chunks, strict=True):
            problems.extend(l2.output_problems(output, shown=l2.shown_of(chunk)))
        if plan.chunked:
            index = l2.index_of(plan.chunks, chunks)
            shown = l2.shown_of_index(found.photos, index)
        else:
            index, shown = None, l2.shown_of(found.photos)
        problems.extend(l2.output_problems(response, shown=shown))
        if problems:
            raise refusal(problems)

        input_hash = found.input_hash(trip.language)
        provenance_value = _provenance(
            model_call_id=model_call_ids[-1],
            model_id=model_id,
            prompt_version=prompt_version,
            input_hash=input_hash,
            attempt=attempt_kept(attempt),
        )
        try:
            # One lock and one savepoint: the database refuses a second
            # accepted grouping for the same input and versions, and
            # everything of this attempt goes with it.
            with _one_writer(trip), transaction.atomic():
                again = find_accepted(
                    trip,
                    input_hash=input_hash,
                    prompt_version=prompt_version,
                    config_version=config_version,
                )
                if again is not None:
                    _take_the_place(trip, again)
                    return Applied(again, LocalIds(), True)
                grouping = Grouping.objects.create(
                    trip=trip,
                    revision=revision,
                    status=ACCEPTED,
                    input_hash=input_hash,
                    model_call_ids=[str(call) for call in model_call_ids],
                    model_id=model_id,
                    prompt_version=prompt_version,
                    config_version=config_version,
                    # The attempt of the job, kept when there was more than
                    # one; it is not part of what identifies a grouping.
                    attempt=attempt_kept(attempt),
                    snapshot=found.manifest(plan.chunks),
                )
                local = _write(trip, grouping, response, provenance_value)
                _take_the_place(trip, grouping)
                return Applied(grouping, local, False)
        except IntegrityError:
            # A writer that did not take the lock: the database still allows
            # one accepted grouping, and this run keeps what the other wrote.
            again = find_accepted(
                trip,
                input_hash=input_hash,
                prompt_version=prompt_version,
                config_version=config_version,
            )
            if again is None:
                raise
            return Applied(again, LocalIds(), True)


def _write(
    trip, grouping: Grouping, response: Mapping[str, Any], provenance_value: dict
) -> LocalIds:
    """The records of an accepted output: the topics with their members, the
    relations, the requests. Inside the transaction of ``apply``."""
    local = LocalIds()
    topics: list[tuple[Mapping, Topic]] = []
    for position, item in enumerate(response["topics"]):
        topic = record_topic(
            trip,
            grouping,
            title=item["title"],
            summary=item["summary"],
            position=position,
            provenance_value=provenance_value,
        )
        local.declare("topic", item["local_id"], refs.topic_ref(topic))
        topics.append((item, topic))
    for item, topic in topics:
        for asset_ref in item["asset_ids"]:
            add_member(trip, topic, asset_ref=asset_ref)
        for object_ref in item["object_ids"]:
            add_member(
                trip, topic, asset_ref=_photo_of(trip, grouping, object_ref), object_ref=object_ref
            )
    for item in response["relations"]:
        relation = services.record_relation(
            trip,
            kind=item["kind"],
            left_ref=local.canonical(Ref.parse(item["left_ref"])),
            right_ref=local.canonical(Ref.parse(item["right_ref"])),
            source_refs=item["source_refs"],
            description=item["description"],
            provenance_value=provenance_value,
        )
        Relation.objects.filter(pk=relation.pk).update(grouping=grouping)
    for index, item in enumerate(response["requests"]):
        made = services.create_request(
            trip, item, producer=PRODUCER, local=local, path=f"$.requests[{index}]"
        )
        local.declare("request", item["local_id"], services.ref_of(made))
    return local


def _photo_of(trip, grouping: Grouping, object_ref: str) -> str:
    """The photo an object the answer names lies in, as the analyses of the
    grouping saw it. The output was checked: the object is in a photo of the
    topic."""
    row = ObjectCandidate.objects.filter(
        trip_id=trip.id,
        pk=Ref.parse(object_ref).id,
        analysis_id__in=[uuid.UUID(entry["analysis_id"]) for entry in grouping.snapshot["assets"]],
    ).first()
    if row is None:
        # Cannot happen for an output that passed: refused, not guessed.
        raise refusal(
            [Problem("$.object_ids", "object", f"{object_ref} is not an object of this grouping")]
        )
    return row.asset_ref


def record_failure(
    trip,
    *,
    model_id: str,
    prompt_version: str,
    config_version: str,
    failure: Mapping[str, Any],
    input_hash: str | None = None,
    model_call_ids: Sequence = (),
    attempt: int | None = None,
    expected_revision: int | None = None,
) -> Grouping:
    """Keep why one attempt on the photos of a trip failed, in the revision in
    force. A failure is a row of its own and never touches an accepted
    grouping, and it keeps the number of the attempt that failed, as an
    accepted grouping keeps its. What was sent is kept when something was
    sent; None means nothing was."""
    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        return Grouping.objects.create(
            trip=trip,
            revision=revision,
            status=FAILED,
            input_hash=input_hash or "",
            model_call_ids=[str(call) for call in model_call_ids],
            model_id=model_id,
            prompt_version=prompt_version,
            config_version=config_version,
            attempt=attempt_kept(attempt),
            failure=dict(failure),
        )


def in_force(trip, grouping: Grouping, *, expected_revision: int | None = None) -> bool:
    """Make ``grouping`` the grouping in force of the trip (``_take_the_place``
    is what ``apply`` does in its own transaction). Says whether anything had
    to change: for the grouping that is in force already, nothing is written.
    The caller is responsible for the right to the trip."""
    with transaction.atomic():
        trips.revision_in_force(trip, expected_revision=expected_revision)
        kept = Grouping.objects.filter(pk=grouping.pk, trip_id=trip.id, status=ACCEPTED).first()
        if kept is None:
            raise ValueError("only an accepted grouping of this trip is put in force")
        effective = snapshot(trip, analysis.versions_in_force())
        if kept.input_hash != effective.input_hash(trip.language):
            raise GroupingBlocked("stale", len(effective.photos))
        with _one_writer(trip):
            return _take_the_place(trip, kept)


# --- What is in force, and what a person reads --------------------------------


def latest(trip) -> Grouping | None:
    """The accepted grouping of the trip that was applied last; None when
    the trip has none."""
    return Grouping.objects.filter(trip_id=trip.id, status=ACCEPTED).order_by("-created_at").first()


def topics_in_force(trip) -> list[Topic]:
    """The topics of the trip that are in force, in the order of their output,
    each with its members loaded. What L3 and the later roles read."""
    topics = list(
        Topic.objects.filter(trip_id=trip.id, retracted=False).order_by(
            "grouping__created_at", "position"
        )
    )
    members = TopicMembership.objects.filter(topic__in=topics).order_by("created_at", "pk")
    by_topic: dict[uuid.UUID, list[TopicMembership]] = {}
    for member in members:
        by_topic.setdefault(member.topic_id, []).append(member)
    for topic in topics:
        topic.members = by_topic.get(topic.pk, [])
    return topics


def _the_grouping_of_now(
    trip, versions: l2.Versions, *, l1_versions: l1.Versions | None = None
) -> tuple[Grouping | None, int]:
    """The accepted grouping that was made for exactly the photos and
    analyses the trip has now, under the versions in force, and whose topics
    are the ones in force -- None when there is none, or when another
    grouping holds the topics, on record though this one is -- and the number
    of the photos it must cover. What ``grouping_in_force`` reads and what
    ``barrier`` waits for is this one look, not two."""
    found = snapshot(trip, l1_versions or analysis.versions_in_force())
    grouping = find_accepted(
        trip,
        input_hash=found.input_hash(trip.language),
        prompt_version=versions.prompt_version,
        config_version=versions.config_version,
    )
    if grouping is not None:
        # One bounded read answers both questions: at least one topic is
        # in force, and no topic of another grouping is in force. Two
        # distinct grouping IDs are enough to reject mixed generations.
        held = list(
            Topic.objects.filter(trip_id=trip.id, retracted=False)
            .order_by()
            .values_list("grouping_id", flat=True)
            .distinct()[:2]
        )
        if held != [grouping.pk]:
            grouping = None
    return grouping, len(found.photos)


def grouping_in_force(
    trip, versions: l2.Versions, *, l1_versions: l1.Versions | None = None
) -> Grouping | None:
    """The accepted grouping of the trip that was made for exactly the photos
    and analyses the trip has now, under the versions in force, and whose
    topics are the ones in force; None when there is none. A grouping whose
    every topic another grouping has taken the place of is on record and is
    not in force: it counts again when it is put back in force (``in_force``,
    or the run that finds it under its versions again). ``AnalysisBlocked``
    when a photo has no accepted analysis."""
    grouping, _photos = _the_grouping_of_now(trip, versions, l1_versions=l1_versions)
    return grouping


class GroupingBlocked(ApiError):
    """The barrier of L2: the trip has no grouping for the photos and analyses
    it has now under the versions in force, so a later role does not start.
    Not retryable as it is: what is run again is the grouping itself. It says
    whether there is none yet or the one on record is not about the photos of
    now, and how many photos the trip waits to have grouped."""

    def __init__(self, reason: str, photos: int):
        messages = {
            "missing": "The photos of the trip are not grouped yet.",
            "stale": "The photos of the trip are not grouped as they are now.",
        }
        super().__init__(
            "not_grouped" if reason == "missing" else "grouping_stale",
            messages[reason],
            CONFLICT,
            {"reason": reason, "photos": photos},
            retryable=False,
        )


def barrier(
    trip,
    versions: l2.Versions,
    *,
    l1_versions: l1.Versions | None = None,
    expected_revision: int | None = None,
) -> Grouping:
    """The grouping in force of the trip, or ``GroupingBlocked``. It passes
    when the accepted grouping for the photos and analyses the trip has now,
    under the versions in force, exists and its topics are the ones in force
    (``AnalysisBlocked`` first, when a photo has no accepted analysis). The
    revision is read and the grouping is looked for in one transaction, under
    the lock of the trip row, as every writer holds it: the grouping read is
    the one of the revision the lock was held at, and 409 when the trip is
    not at ``expected_revision`` (or was deleted)."""
    with transaction.atomic():
        trips.revision_in_force(trip, expected_revision=expected_revision)
        grouping, photos = _the_grouping_of_now(trip, versions, l1_versions=l1_versions)
    if grouping is None:
        raise GroupingBlocked("missing" if latest(trip) is None else "stale", photos)
    return grouping


def overview(trip, versions: l2.Versions, *, l1_versions: l1.Versions | None = None) -> dict:
    """The grouping of the trip as the API and the page send it: what is in
    force, whether it is still about the photos the trip has now, the topics
    with their members and where their analyses are uncertain, the relations,
    and the last failure if it is newer than the grouping. Reads only."""
    l1_versions = l1_versions or analysis.versions_in_force()
    excluded = trip_corpus.exclusions(trip)
    found = _effective_coverage(trip, l1_versions, excluded)
    active = {
        (analysis.asset_ref_of(asset), analysis.content_hash_of(asset))
        for asset in analysis.active_assets(trip)
        if analysis.asset_ref_of(asset) not in excluded
    }
    active_refs = {asset_ref for asset_ref, _hash in active}
    # The grouping in force is the one whose topics are in force: a grouping
    # applied before another may have been put back in force under its
    # versions again. Without a topic in force, the one applied last says what
    # was made of the photos.
    held = (
        Topic.objects.filter(trip_id=trip.id, retracted=False)
        .select_related("grouping")
        .order_by("grouping__created_at", "position")
        .first()
    )
    grouping = held.grouping if held is not None else latest(trip)
    failure = (
        Grouping.objects.filter(trip_id=trip.id, status=FAILED).order_by("-created_at").first()
    )
    shown_failure = (
        failure
        if failure is not None and (grouping is None or failure.created_at > grouping.created_at)
        else None
    )

    payload: dict[str, Any] = {
        "trip_id": str(trip.id),
        "revision": trip.current_revision,
        "prompt_version": versions.prompt_version,
        "config_version": versions.config_version,
        "state": "none",
        "grouping_id": None,
        "mode": None,
        "made_in_revision": None,
        "up_to_date": False,
        "photos": {"total": found.total, "analysed": len(found.accepted), "covered": 0},
        "topics": [],
        "relations": [],
        "failure": _why(shown_failure),
    }
    if grouping is None:
        return payload

    topics = list(grouping.topics.filter(retracted=False).order_by("position"))
    members = list(TopicMembership.objects.filter(topic__in=topics).order_by("created_at", "pk"))
    # Indexed once by topic, as ``topics_in_force`` does: a topic reads its
    # own members instead of the page scanning every member for every topic.
    by_topic: dict[uuid.UUID, list[TopicMembership]] = {}
    for member in members:
        by_topic.setdefault(member.topic_id, []).append(member)
    analyses = {
        entry["asset_id"]: uuid.UUID(entry["analysis_id"]) for entry in grouping.snapshot["assets"]
    }
    uncertain = set(
        Observation.objects.filter(
            trip_id=trip.id,
            analysis_id__in=analyses.values(),
            active=True,
            certainty=Certainty.UNCERTAIN,
        ).values_list("analysis_id", flat=True)
    )
    uncertain.update(
        ObjectCandidate.objects.filter(
            trip_id=trip.id,
            analysis_id__in=analyses.values(),
            active=True,
            certainty=Certainty.UNCERTAIN,
        ).values_list("analysis_id", flat=True)
    )
    union: set[str] = set()
    for topic in topics:
        mine = by_topic.get(topic.pk, [])
        photos = [member for member in mine if not member.object_ref]
        union.update(member.asset_ref for member in photos)
        payload["topics"].append(
            {
                "topic_id": str(refs.topic_ref(topic)),
                "title": topic.title,
                "summary": topic.summary,
                "assets": [
                    {
                        "asset_id": member.asset_ref,
                        "uncertain": analyses.get(member.asset_ref) in uncertain,
                    }
                    for member in photos
                ],
                "objects": [member.object_ref for member in mine if member.object_ref],
            }
        )
    # The reference of a topic names its id as a text.
    alive = {str(topic.pk) for topic in topics}
    payload["relations"] = [
        {
            "kind": relation.kind,
            "left_ref": relation.left_ref,
            "right_ref": relation.right_ref,
            "description": relation.description,
            "source_refs": relation.source_refs,
        }
        for relation in grouping.relations.filter(active=True).order_by("created_at", "pk")
        if _topic_id(relation.left_ref) in alive and _topic_id(relation.right_ref) in alive
    ]
    taken_from = {
        (entry["asset_id"], entry["content_hash"]) for entry in grouping.snapshot["assets"]
    }
    current = found.complete and taken_from == active and union == active_refs
    if current:
        effective = snapshot(trip, l1_versions)
        current = grouping.input_hash == effective.input_hash(trip.language)
    payload.update(
        {
            "state": "current" if current else "stale",
            "grouping_id": str(grouping.id),
            "mode": grouping.snapshot.get("mode"),
            "made_in_revision": grouping.revision.number,
            "up_to_date": (grouping.prompt_version, grouping.config_version)
            == (versions.prompt_version, versions.config_version),
            "photos": {
                "total": found.total,
                "analysed": len(found.accepted),
                "covered": len(union & active_refs),
            },
        }
    )
    return payload


def _topic_id(ref: str) -> str | None:
    try:
        return Ref.parse(ref).id
    except ValueError:
        return None


def _why(grouping: Grouping | None) -> dict[str, Any] | None:
    """Why a failed attempt failed, in the shape that is safe to show."""
    if grouping is None or grouping.failure is None:
        return None
    return {"code": grouping.failure.get("code"), "message": grouping.failure.get("message")}


__all__ = [
    "ACCEPTED",
    "CHUNKED",
    "FAILED",
    "MAX_KEPT_ATTEMPT",
    "PRODUCER",
    "WHOLE",
    "Applied",
    "GroupingBlocked",
    "Snapshot",
    "add_member",
    "apply",
    "attempt_kept",
    "barrier",
    "find_accepted",
    "grouping_in_force",
    "in_force",
    "latest",
    "overview",
    "record_failure",
    "record_topic",
    "snapshot",
    "topics_in_force",
    "versions_in_force",
]
