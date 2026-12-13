"""What is known about a trip, and the evidence behind it: the only code that
writes it.

Every function names the trip and writes inside one transaction with the
revision in force: a result made for another revision gets 409 and nothing is
stored. Every reference given must exist in that trip, be in force, and have
been made no later than the revision. The caller is responsible for the right
to the trip: an entry point gets it through ``trips.services.get_trip``, a job
through its trip.

What a model output says is checked before it comes here (``contracts``). The
functions here refuse what they can still see: a reference of another trip, a
bounding box without order, a quote that is not exact, a claim marked as
stated that cites no answer. They never decide what a text means.

A component request is written through ``catalog.services`` after this module
checked what its payload says about the evidence it cites.
"""

from __future__ import annotations

import json
import math
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.db.models import F

from travelbook.catalog import services as catalog
from travelbook.catalog.refs import request_ref
from travelbook.contracts.checks import (
    EVIDENCE_KINDS,
    Expected,
    cited_texts,
    members,
    named,
    unstorable,
)
from travelbook.contracts.geometry import bbox_problems
from travelbook.contracts.problems import Problem, Problems, refusal
from travelbook.contracts.quotes import excerpt_problem, holding, is_exact
from travelbook.contracts.reading import Reader
from travelbook.contracts.status import claim_status
from travelbook.core import provenance
from travelbook.core.refs import KINDS, LocalIds, Ref, resolve
from travelbook.knowledge import refs
from travelbook.knowledge.models import (
    ATTRIBUTE_MAX_LENGTH,
    ATTRIBUTES_MAX,
    CLAIM_EXCERPT_MAX_LENGTH,
    CLAIM_PREDICATE_MAX_LENGTH,
    CLAIM_SCOPE_KINDS,
    CLAIM_VALUE_ITEM_MAX_LENGTH,
    CLAIM_VALUE_LIST_MAX,
    CLAIM_VALUE_MAX_LENGTH,
    CONSTRAINT_MAX_LENGTH,
    CONSTRAINTS_MAX,
    MEMORY_SUMMARY_MAX_LENGTH,
    OBJECT_LABEL_MAX_LENGTH,
    OBSERVATION_TEXT_MAX_LENGTH,
    RELATION_DESCRIPTION_MAX_LENGTH,
    Certainty,
    Claim,
    Evidence,
    Memory,
    ObjectCandidate,
    Observation,
    Priority,
    Relation,
)
from travelbook.trips import corpus as trip_corpus
from travelbook.trips import services as trips

if TYPE_CHECKING:
    from travelbook.catalog.models import ComponentRequest

# What the services accept for a reference: text on the wire, or a ``Ref``.
RefInput = str | Ref

# The component types whose payload names an object inside a photo, and those
# whose payload repeats the value of a claim.
OBJECT_IN_PHOTO = ("V02", "V10", "V12")
CLAIM_VALUE_TYPES = ("I01", "I04", "I07", "I09")
# A request from one of these roles may carry text only when the text is a
# quote. L5 is the one role whose prose is its own (ADR-0015).
QUOTING_ROLES = catalog.LAYER_PRODUCERS


def _text(value: object, at: str, name: str, maximum: int, problems: Problems) -> None:
    """A non-empty text of at most ``maximum`` characters, by the one rule of
    a storable text (``contracts.checks.unstorable``): a lone surrogate, a
    control character other than tabulator, line break and carriage return,
    and the bidi controls of Cf are refused, each named."""
    if not isinstance(value, str) or not value:
        problems.add(at, "text", f"{name} is empty")
    elif len(value) > maximum:
        problems.add(at, "length", f"{name} is longer than {maximum} characters")
    elif (character := unstorable(value)) is not None:
        problems.add(
            at, "text", f"{name} holds {named(character)}, a character that cannot be stored"
        )


def _texts(value: object, at: str, name: str, count: int, maximum: int, problems: Problems) -> None:
    """A list of such texts, at most ``count`` of them."""
    if not isinstance(value, list):
        problems.add(at, "type", f"{name} is a list")
        return
    if len(value) > count:
        problems.add(at, "length", f"{name} has more than {count} items")
    for index, item in enumerate(value):
        _text(item, f"{at}[{index}]", f"{name}[{index}]", maximum, problems)


def _value_problems(value: object, at: str, problems: Problems) -> None:
    """The typed value of a claim, as the contract of L4 defines it."""
    if isinstance(value, bool):
        return
    if isinstance(value, int | float):
        # An integer is always finite; only a float can be infinite or not a
        # number, and a whole number too long for a float is not converted.
        if isinstance(value, float) and not math.isfinite(value):
            problems.add(at, "value", "is not a finite number")
        return
    if isinstance(value, str):
        _text(value, at, "value", CLAIM_VALUE_MAX_LENGTH, problems)
        return
    if isinstance(value, list):
        if not 1 <= len(value) <= CLAIM_VALUE_LIST_MAX:
            problems.add(at, "length", f"value is a list of 1 to {CLAIM_VALUE_LIST_MAX} texts")
        _texts(value, at, "value", CLAIM_VALUE_LIST_MAX, CLAIM_VALUE_ITEM_MAX_LENGTH, problems)
        return
    problems.add(at, "type", "value is a text, a number, true or false, or a list of texts")


def _provenance(value: object, problems: Problems) -> None:
    for found in provenance.problems(value):
        problems.add("$.provenance", "provenance", found)


def _original_text(trip_id, revision: int, original_text: Expected | None) -> Expected:
    """How the original of a cited answer is read: what the caller can tell,
    and otherwise the ``text`` of the answer's record (its resolver's record),
    in the revision the caller works for."""

    def read(ref: Ref) -> str | None:
        text = original_text(ref) if original_text is not None else None
        if not (isinstance(text, str) and text):
            outcome = resolve(trip_id, ref, revision=revision)
            record = outcome.record if outcome.ok else None
            text = getattr(record, "text", None)
        return text if isinstance(text, str) and text else None

    return read


def _evidence(
    trip,
    revision,
    problems: Problems,
    *,
    source_ref: RefInput,
    target_ref: RefInput,
    provenance_value: dict,
    original_text: str | None = None,
    original_data: Any = None,
    status: str = Evidence.Status.RECORDED,
    supersedes: Evidence | None = None,
) -> Evidence:
    """Write one evidence row, or refuse with every problem found. The caller
    is inside the transaction and holds the revision in force."""
    reader = Reader(trip.id, revision.number, None, False, problems)
    source = reader.ref(source_ref, tuple(Evidence.SourceKind.values), "$.source_ref")
    target = reader.ref(target_ref, KINDS, "$.target_ref")
    if original_text is not None:
        if not isinstance(original_text, str) or not original_text:
            problems.add("$.original_text", "text", "the original is empty")
        elif (character := unstorable(original_text)) is not None:
            problems.add(
                "$.original_text",
                "text",
                f"the original holds {named(character)}, which cannot be stored",
            )
    if original_text is None and original_data is None:
        problems.add("$", "original", "an evidence row holds the original, or structured data")
    if original_data is not None:
        try:
            json.dumps(original_data, allow_nan=False)
        except (TypeError, ValueError):
            problems.add("$.original_data", "data", "is not data of JSON")
    if status not in Evidence.Status.values:
        problems.add("$.status", "value", f"status is one of: {', '.join(Evidence.Status.values)}")
    _provenance(provenance_value, problems)
    if status == Evidence.Status.VERIFIED and source is not None and source.kind == "answer":
        # A text from an answer is verified here, by comparison with its
        # original -- not on the word of the caller. What the host measured
        # itself (the data of a photo) keeps the status the host gives.
        read = _original_text(trip.id, revision.number, None)
        original = read(source)
        exact = (
            isinstance(original, str)
            and isinstance(original_text, str)
            and holding(original_text, [original]) is not None
        )
        if not exact:
            problems.add(
                "$.status",
                "status",
                "verified is given to the text of an answer only when it is word for word "
                "in its original",
            )
    replaced = None
    if supersedes is not None:
        if not _same_trip(Evidence, supersedes, trip):
            problems.add("$.supersedes", "ref", "the evidence replaced belongs to another trip")
        elif target is not None and supersedes.target_ref != str(target):
            problems.add("$.supersedes", "ref", "the evidence replaced is for another record")
        else:
            replaced = supersedes
    if problems:
        raise refusal(problems, message="The evidence does not satisfy the contract.")
    return Evidence.objects.create(
        trip=trip,
        revision=revision,
        source_ref=str(source),
        target_ref=str(target),
        original_text=original_text or "",
        original_data=original_data,
        status=status,
        provenance=dict(provenance_value),
        supersedes=replaced,
    )


def _same_trip(model, instance, trip) -> bool:
    """Whether ``instance`` is, in the database, a record of this trip. What a
    caller holds may be old or built by hand; the row is read again."""
    return model.objects.filter(pk=instance.pk, trip_id=trip.id).exists()


def append_evidence(
    trip,
    *,
    source_ref: RefInput,
    target_ref: RefInput,
    provenance_value: dict,
    original_text: str | None = None,
    original_data: Any = None,
    status: str = Evidence.Status.RECORDED,
    supersedes: Evidence | None = None,
    expected_revision: int | None = None,
) -> Evidence:
    """Write one evidence row in the revision in force. A source is a photo,
    an observation, an answer, a memory or a claim that exists in the trip; the
    target is the record the evidence is for."""
    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        return _evidence(
            trip,
            revision,
            Problems(),
            source_ref=source_ref,
            target_ref=target_ref,
            provenance_value=provenance_value,
            original_text=original_text,
            original_data=original_data,
            status=status,
            supersedes=supersedes,
        )


def record_observation(
    trip,
    *,
    asset_ref: RefInput,
    text: str,
    certainty: str,
    provenance_value: dict,
    expected_revision: int | None = None,
) -> Observation:
    """One thing an analysis saw in a photo. The photo is the source of the
    evidence row written with it."""
    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        problems = Problems()
        photo = Reader(trip.id, revision.number, None, False, problems).ref(
            asset_ref, ("asset",), "$.asset_ref"
        )
        _text(text, "$.text", "text", OBSERVATION_TEXT_MAX_LENGTH, problems)
        if certainty not in Certainty.values:
            problems.add(
                "$.certainty", "value", "certainty is one of: " + ", ".join(Certainty.values)
            )
        _provenance(provenance_value, problems)
        if problems:
            raise refusal(problems)
        observation = Observation.objects.create(
            trip=trip, revision=revision, asset_ref=str(photo), text=text, certainty=certainty
        )
        _evidence(
            trip,
            revision,
            Problems(),
            source_ref=photo,
            target_ref=refs.observation_ref(observation),
            provenance_value=provenance_value,
            original_text=text,
        )
        return observation


def record_object(
    trip,
    *,
    asset_ref: RefInput,
    label: str,
    bbox: list | None,
    attributes: list,
    certainty: str,
    provenance_value: dict,
    expected_revision: int | None = None,
) -> ObjectCandidate:
    """An object an analysis located in a photo: ``bbox`` is
    ``[xmin, ymin, xmax, ymax]`` relative to the oriented photo, or None when
    the analysis could not locate it."""
    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        problems = Problems()
        photo = Reader(trip.id, revision.number, None, False, problems).ref(
            asset_ref, ("asset",), "$.asset_ref"
        )
        _text(label, "$.label", "label", OBJECT_LABEL_MAX_LENGTH, problems)
        problems.extend(bbox_problems(bbox, "$.bbox_xyxy"))
        _texts(
            attributes, "$.attributes", "attributes", ATTRIBUTES_MAX, ATTRIBUTE_MAX_LENGTH, problems
        )
        if certainty not in Certainty.values:
            problems.add(
                "$.certainty", "value", "certainty is one of: " + ", ".join(Certainty.values)
            )
        _provenance(provenance_value, problems)
        if problems:
            raise refusal(problems)
        box = bbox if bbox is not None else [None] * 4
        candidate = ObjectCandidate.objects.create(
            trip=trip,
            revision=revision,
            asset_ref=str(photo),
            label=label,
            bbox_xmin=box[0],
            bbox_ymin=box[1],
            bbox_xmax=box[2],
            bbox_ymax=box[3],
            attributes=list(attributes),
            certainty=certainty,
        )
        _evidence(
            trip,
            revision,
            Problems(),
            source_ref=photo,
            target_ref=refs.object_ref(candidate),
            provenance_value=provenance_value,
            original_data={
                "label": label,
                "bbox_xyxy": bbox,
                "attributes": list(attributes),
                "certainty": certainty,
            },
        )
        return candidate


def record_relation(
    trip,
    *,
    kind: str,
    left_ref: RefInput,
    right_ref: RefInput,
    source_refs: list,
    description: str,
    provenance_value: dict,
    expected_revision: int | None = None,
) -> Relation:
    """A typed link between two topics of the trip, with its evidence."""
    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        problems = Problems()
        reader = Reader(trip.id, revision.number, None, False, problems)
        left = reader.ref(left_ref, ("topic",), "$.left_ref")
        right = reader.ref(right_ref, ("topic",), "$.right_ref")
        sources = reader.listed(source_refs, EVIDENCE_KINDS, "$.source_refs")
        if not sources:
            problems.add("$.source_refs", "length", "a relation names at least one source")
        if left is not None and right is not None and left == right:
            problems.add("$.right_ref", "ref", "a relation links two different topics")
        _text(
            description, "$.description", "description", RELATION_DESCRIPTION_MAX_LENGTH, problems
        )
        if kind not in Relation.Kind.values:
            problems.add("$.kind", "value", "kind is one of: " + ", ".join(Relation.Kind.values))
        _provenance(provenance_value, problems)
        if problems:
            raise refusal(problems)
        relation = Relation.objects.create(
            trip=trip,
            revision=revision,
            kind=kind,
            left_ref=str(left),
            right_ref=str(right),
            source_refs=[str(ref) for ref in sources],
            description=description,
        )
        # The evidence of a relation is its own ``source_refs``: a relation is
        # not a kind a reference can name, so no evidence row points at it.
        return relation


def record_claim(
    trip,
    *,
    subject_ref: RefInput,
    scope_ref: RefInput,
    predicate: str,
    value: Any,
    certainty: str,
    source_refs: list,
    provenance_value: dict,
    excerpt: str | None = None,
    original_text: Expected | None = None,
    supersedes: Claim | None = None,
    expected_revision: int | None = None,
) -> Claim:
    """A claim extracted from an answer or an analysis.

    ``certainty`` is what L4 wrote; the record keeps the status it maps to. A
    claim the person stated must cite the answer it comes from, and that
    answer must be readable, because its original is kept as evidence. An
    exact excerpt must be word for word in a cited answer.
    """
    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        problems = Problems()
        reader = Reader(trip.id, revision.number, None, False, problems)
        subject = reader.ref(subject_ref, KINDS, "$.subject_ref")
        scope = reader.ref(scope_ref, CLAIM_SCOPE_KINDS, "$.scope_ref")
        sources = reader.listed(source_refs, EVIDENCE_KINDS, "$.source_refs")
        if not sources:
            problems.add("$.source_refs", "length", "a claim names at least one source")
        _text(predicate, "$.predicate", "predicate", CLAIM_PREDICATE_MAX_LENGTH, problems)
        _value_problems(value, "$.value", problems)
        try:
            status = claim_status(certainty)
        except ValueError:
            problems.add("$.certainty", "value", "certainty is one of: stated, observed, uncertain")
            status = None
        _provenance(provenance_value, problems)

        read = _original_text(trip.id, revision.number, original_text)
        answers = {ref: read(ref) for ref in sources if ref.kind == "answer"}
        if status == Claim.Status.USER_CONFIRMED and not answers:
            problems.add(
                "$.source_refs",
                "source",
                "a claim the person stated must cite the answer it comes from",
            )
        unreadable = []
        for ref, text in answers.items():
            if not isinstance(text, str) or not text:
                unreadable.append(ref)
                problems.add("$.source_refs", "source", f"the original of {ref} cannot be read")
        if excerpt is not None:
            _text(excerpt, "$.excerpt", "the excerpt", CLAIM_EXCERPT_MAX_LENGTH, problems)
            originals = [text for text in answers.values() if isinstance(text, str) and text]
            if not originals:
                problems.add(
                    "$.excerpt", "excerpt", "an excerpt is word for word in a cited answer"
                )
            elif (found := excerpt_problem(excerpt, "$.excerpt", originals)) is not None:
                problems.add(found.path, found.code, found.message)
        if supersedes is not None and not _same_trip(Claim, supersedes, trip):
            problems.add("$.supersedes", "ref", "the claim replaced belongs to another trip")
        if problems:
            raise refusal(problems)

        claim = Claim.objects.create(
            trip=trip,
            revision=revision,
            subject_ref=str(subject),
            scope_ref=str(scope),
            predicate=predicate,
            value=value,
            status=status,
            source_refs=[str(ref) for ref in sources],
            excerpt=excerpt or "",
            supersedes=supersedes,
        )
        for answer, text in answers.items():
            if not isinstance(text, str) or not text:
                continue
            verified = excerpt is not None and holding(excerpt, [text]) is not None
            _evidence(
                trip,
                revision,
                Problems(),
                source_ref=answer,
                target_ref=refs.claim_ref(claim),
                provenance_value=provenance_value,
                original_text=text,
                status=Evidence.Status.VERIFIED if verified else Evidence.Status.RECORDED,
            )
        return claim


def _check_claims(trip, claims, problems: Problems, at: str) -> None:
    """A claim linked to a memory is a claim of this trip that still stands.

    What is checked is what the database holds now, not what the instance the
    caller passed remembers: a claim may have been retracted since it was
    read.
    """
    pks = [claim.pk for claim in claims if isinstance(claim, Claim)]
    stored = dict(Claim.objects.filter(pk__in=pks, trip_id=trip.id).values_list("pk", "status"))
    for index, claim in enumerate(claims):
        if not isinstance(claim, Claim):
            problems.add(f"{at}[{index}]", "ref", "is not a claim")
        elif claim.pk not in stored:
            problems.add(f"{at}[{index}]", "ref", "is not a claim of this trip")
        elif stored[claim.pk] == Claim.Status.RETRACTED:
            problems.add(f"{at}[{index}]", "ref", "is a retracted claim")


def record_memory(
    trip,
    *,
    summary: str,
    answer_refs: list,
    claims: list,
    topic_refs: list,
    event_asset_ids: list,
    context_asset_ids: list,
    visual_constraints: list,
    priority: str,
    provenance_value: dict,
    original_text: Expected | None = None,
    expected_revision: int | None = None,
) -> Memory:
    """One memory and everything it rests on. The original of every answer it
    was made from must be readable: it is kept as evidence. Event photos and
    context photos do not overlap."""
    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        problems = Problems()
        reader = Reader(trip.id, revision.number, None, False, problems)
        answers = reader.listed(answer_refs, ("answer",), "$.original_answer_refs")
        if not answers:
            problems.add(
                "$.original_answer_refs", "length", "a memory is made from at least one answer"
            )
        topics = reader.listed(topic_refs, ("topic",), "$.topic_refs")
        events = reader.listed(event_asset_ids, ("asset",), "$.event_asset_ids")
        contexts = reader.listed(context_asset_ids, ("asset",), "$.context_asset_ids")
        if set(events) & set(contexts):
            problems.add(
                "$.event_asset_ids",
                "overlap",
                "a photo is not both an event photo and a context photo",
            )
        _check_claims(trip, claims, problems, "$.claims")
        _text(summary, "$.summary", "summary", MEMORY_SUMMARY_MAX_LENGTH, problems)
        _texts(
            visual_constraints,
            "$.visual_constraints",
            "visual_constraints",
            CONSTRAINTS_MAX,
            CONSTRAINT_MAX_LENGTH,
            problems,
        )
        if priority not in Priority.values:
            problems.add("$.priority", "value", "priority is one of: " + ", ".join(Priority.values))
        _provenance(provenance_value, problems)

        read = _original_text(trip.id, revision.number, original_text)
        originals = {ref: read(ref) for ref in answers}
        for ref, text in originals.items():
            if not isinstance(text, str) or not text:
                problems.add(
                    "$.original_answer_refs", "source", f"the original of {ref} cannot be read"
                )
        if problems:
            raise refusal(problems)

        memory = Memory.objects.create(
            trip=trip,
            revision=revision,
            summary=summary,
            original_answer_refs=[str(ref) for ref in answers],
            topic_refs=[str(ref) for ref in topics],
            event_asset_ids=[str(ref) for ref in events],
            context_asset_ids=[str(ref) for ref in contexts],
            visual_constraints=list(visual_constraints),
            priority=priority,
        )
        memory.claims.add(*claims)
        for answer, text in originals.items():
            _evidence(
                trip,
                revision,
                Problems(),
                source_ref=answer,
                target_ref=refs.memory_ref(memory),
                provenance_value=provenance_value,
                original_text=text,
            )
        return memory


def _memory_contents(memory):
    """The mutable material that can change without changing the memory ID."""
    return (
        memory.summary,
        memory.priority,
        memory.visual_constraints,
        memory.original_answer_refs,
        memory.topic_refs,
        memory.event_asset_ids,
        memory.context_asset_ids,
        set(memory.claims.values_list("pk", flat=True)),
    )


def merge_memory(
    trip,
    memory: Memory,
    *,
    answer_refs: list,
    claims: list,
    topic_refs: list,
    event_asset_ids: list,
    context_asset_ids: list,
    provenance_value: dict,
    summary: str | None = None,
    priority: str | None = None,
    visual_constraints: list | None = None,
    original_text: Expected | None = None,
    expected_revision: int | None = None,
) -> Memory:
    """Extend a memory that was made before with what an answer added to it
    (PR-13). The answers, the claims, the topics and the photos given are
    added to what the memory holds, and nothing of what it holds is taken
    away: the original answer refs keep their place and order, the claims it
    linked stay linked, and a photo that was an event photo stays one. The
    summary, the priority and the visual constraints are the newest word of
    the person about the episode: a non-empty one replaces what stood, and an
    empty one -- or a field left out -- keeps what the memory holds.

    Every reference given must exist, be in force and belong to the trip, as
    ``record_memory`` reads them; the original of every answer given must be
    readable, and its text is kept as evidence with the memory as its target
    -- an answer the memory was made from already has its evidence row, and
    no second one is written for it. Event photos and context photos do not
    overlap -- over what the memory holds now and what is added to it
    together. 422 ``invalid_contract`` names every problem; 409 when the trip
    is not at ``expected_revision``.
    """
    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        problems = Problems()
        reader = Reader(trip.id, revision.number, None, False, problems)
        kept = Memory.objects.filter(pk=memory.pk, trip_id=trip.id)
        if not kept.exists():
            problems.add("$.memory", "ref", "is not a memory of this trip")
        elif not kept.filter(active=True).exists():
            problems.add("$.memory", "ref", "is a memory that was excluded")
        else:
            # The caller may have read this instance before waiting for the trip lock.
            memory.refresh_from_db()
        answers = reader.listed(answer_refs, ("answer",), "$.original_answer_refs")
        topics = reader.listed(topic_refs, ("topic",), "$.topic_refs")
        events = reader.listed(event_asset_ids, ("asset",), "$.event_asset_ids")
        contexts = reader.listed(context_asset_ids, ("asset",), "$.context_asset_ids")
        held_events = set(memory.event_asset_ids)
        held_contexts = set(memory.context_asset_ids)
        added_events = [str(ref) for ref in events if str(ref) not in held_events]
        added_contexts = [str(ref) for ref in contexts if str(ref) not in held_contexts]
        if set(held_events | {str(ref) for ref in events}) & set(
            held_contexts | {str(ref) for ref in contexts}
        ):
            problems.add(
                "$.event_asset_ids",
                "overlap",
                "a photo is not both an event photo and a context photo",
            )
        _check_claims(trip, claims, problems, "$.claims")
        # The newest word replaces what stood -- and only when there is a
        # word: an empty one, or a field left out, keeps what the memory
        # holds.
        if summary:
            _text(summary, "$.summary", "summary", MEMORY_SUMMARY_MAX_LENGTH, problems)
        if priority and priority not in Priority.values:
            problems.add("$.priority", "value", "priority is one of: " + ", ".join(Priority.values))
        if visual_constraints:
            _texts(
                visual_constraints,
                "$.visual_constraints",
                "visual_constraints",
                CONSTRAINTS_MAX,
                CONSTRAINT_MAX_LENGTH,
                problems,
            )
        _provenance(provenance_value, problems)

        read = _original_text(trip.id, revision.number, original_text)
        originals = {ref: read(ref) for ref in answers}
        for ref, text in originals.items():
            if not isinstance(text, str) or not text:
                problems.add(
                    "$.original_answer_refs", "source", f"the original of {ref} cannot be read"
                )
        if problems:
            raise refusal(problems)

        # Compare content, not the volatile updated_at timestamp.
        previous = _memory_contents(memory)
        # What the memory was made from already stands in its answers; their
        # evidence rows stand too, and a second one is written only for what
        # is new to the memory.
        held = set(memory.original_answer_refs)
        memory.original_answer_refs = list(
            dict.fromkeys([*memory.original_answer_refs, *(str(ref) for ref in answers)])
        )
        memory.topic_refs = list(dict.fromkeys([*memory.topic_refs, *(str(ref) for ref in topics)]))
        memory.event_asset_ids = [*memory.event_asset_ids, *added_events]
        memory.context_asset_ids = [*memory.context_asset_ids, *added_contexts]
        # The newest word of the person replaces what stood -- and only when
        # there is a word: an empty one keeps what the memory holds.
        if visual_constraints:
            memory.visual_constraints = list(visual_constraints)
        if summary:
            memory.summary = summary
        if priority:
            memory.priority = priority
        memory.save()
        memory.claims.add(*claims)
        if _memory_contents(memory) != previous:
            trip_corpus.changed(trip)
        for answer, text in originals.items():
            if str(answer) in held:
                continue
            _evidence(
                trip,
                revision,
                Problems(),
                source_ref=answer,
                target_ref=refs.memory_ref(memory),
                provenance_value=provenance_value,
                original_text=text,
            )
        return memory


def add_claims(
    trip, memory: Memory, *claims: Claim, expected_revision: int | None = None
) -> Memory:
    """Link claims to a memory that was made before them. A claim of L4 may be
    scoped to the memory it belongs to; that memory then has to exist first."""
    with transaction.atomic():
        trips.revision_in_force(trip, expected_revision=expected_revision)
        problems = Problems()
        # As with the claims: what the database holds now decides.
        kept = (
            Memory.objects.filter(pk=memory.pk, trip_id=trip.id)
            if isinstance(memory, Memory)
            else Memory.objects.none()
        )
        if not kept.exists():
            problems.add("$.memory", "ref", "is not a memory of this trip")
        elif not kept.filter(active=True).exists():
            problems.add("$.memory", "ref", "is a memory that was excluded")
        _check_claims(trip, claims, problems, "$.claims")
        if problems:
            raise refusal(problems)
        previous = set(memory.claims.values_list("pk", flat=True))
        memory.claims.add(*claims)
        if any(claim.pk not in previous for claim in claims):
            trip_corpus.changed(trip)
    return memory


def _same_value(given: object, stored: object) -> bool:
    """Whether a payload repeats the value of a claim. ``true`` is not ``1``."""
    if isinstance(given, bool) or isinstance(stored, bool):
        return isinstance(given, bool) and isinstance(stored, bool) and given == stored
    if isinstance(given, int | float) and isinstance(stored, int | float):
        return given == stored
    return type(given) is type(stored) and given == stored


def _check_claim_value(
    trip_id,
    revision: int,
    reader: Reader,
    value: object,
    claim_ref: object,
    at: str,
    problems: Problems,
) -> None:
    """A number, a text or a list in a payload must equal the value of the
    claim the same item cites. A placeholder of a draft cites a claim that
    does not exist yet and is not compared."""
    if value is None:
        return
    ref = reader.ref(claim_ref, ("claim",), at)
    if ref is None or ref.placeholder_index is not None:
        return
    record = resolve(trip_id, ref, revision=revision).record
    if isinstance(record, Claim) and not _same_value(value, record.value):
        problems.add(at, "value", "is not the value of the claim it cites")


def request_problems(
    trip,
    revision: int,
    item: dict,
    *,
    producer: str,
    local: LocalIds | None = None,
    draft: bool = False,
    original_text: Expected | None = None,
    dependencies: tuple[str, ...] = (),
    path: str = "$",
) -> list[Problem]:
    """What is wrong with a request item: everything the catalog checks, and
    what its payload says about the evidence of this trip.

    An object a picture is asked for must lie in the photo the payload names.
    A value a picture shows must equal the claim it cites. A text asked for by
    L1–L4 must be a word-for-word quote of a cited answer, or repeat the value
    of a cited claim (ADR-0015).
    """
    problems = Problems()
    problems.extend(
        catalog.request_problems(
            trip.id, revision, item, local=local, draft=draft, dependencies=dependencies, path=path
        )
    )
    # The one rule of a storable text (``unstorable``) for what the request
    # itself says: the same words the validators of the layer said of the
    # answer, said again before anything is written.
    if character := unstorable(item.get("description")):
        problems.add(
            f"{path}.description",
            "text",
            f"description holds {named(character)}, a character that cannot be stored",
        )
    constraints = item.get("visual_constraints")
    for index, constraint in enumerate(constraints if isinstance(constraints, list) else []):
        if character := unstorable(constraint):
            problems.add(
                f"{path}.visual_constraints[{index}]",
                "text",
                f"visual constraint holds {named(character)}, a character that cannot be stored",
            )
    payload = item.get("payload")
    if isinstance(payload, dict):
        for key, value, where, _container, _draft in members(payload, f"{path}.payload"):
            listed = value if isinstance(value, list) else [value]
            for number, text in enumerate(listed):
                if character := unstorable(text):
                    place = f"{where}[{number}]" if isinstance(value, list) else where
                    problems.add(
                        place,
                        "text",
                        f"{key} holds {named(character)}, a character that cannot be stored",
                    )
    if not isinstance(payload, dict):
        return problems.items
    reader = Reader(trip.id, revision, local, draft, Problems())
    component_type = item.get("type")

    if component_type in OBJECT_IN_PHOTO:
        photo = reader.ref(payload.get("asset_id"), ("asset",), f"{path}.payload.asset_id")
        obj = reader.ref(payload.get("object_ref"), ("object",), f"{path}.payload.object_ref")
        if obj is not None and obj.placeholder_index is None:
            record = resolve(trip.id, obj, revision=revision).record
            if (
                photo is not None
                and isinstance(record, ObjectCandidate)
                and record.asset_ref != str(photo)
            ):
                problems.add(
                    f"{path}.payload.object_ref", "evidence", "the object is not in the photo named"
                )

    if component_type in CLAIM_VALUE_TYPES:
        if component_type == "I01":
            _check_claim_value(
                trip.id,
                revision,
                reader,
                payload.get("numeric_value"),
                payload.get("claim_ref"),
                f"{path}.payload.numeric_value",
                problems,
            )
        elif component_type == "I04":
            _check_claim_value(
                trip.id,
                revision,
                reader,
                payload.get("value"),
                payload.get("claim_ref"),
                f"{path}.payload.value",
                problems,
            )
        else:
            for index, entry in enumerate(payload.get("items") or []):
                if isinstance(entry, dict):
                    _check_claim_value(
                        trip.id,
                        revision,
                        reader,
                        entry.get("value"),
                        entry.get("claim_ref"),
                        f"{path}.payload.items[{index}].value",
                        problems,
                    )

    text = payload.get("text")
    if producer in QUOTING_ROLES and isinstance(text, str):
        read = _original_text(trip.id, revision, original_text)
        originals = cited_texts(item.get("source_refs"), read) + cited_texts(
            payload.get("source_refs"), read
        )
        cited = set(reader.listed(item.get("source_refs"), EVIDENCE_KINDS, f"{path}.source_refs"))
        cited.update(
            reader.listed(payload.get("source_refs"), EVIDENCE_KINDS, f"{path}.payload.source_refs")
        )
        values = set()
        for ref in cited:
            if ref.kind == "claim" and ref.placeholder_index is None:
                record = resolve(trip.id, ref, revision=revision).record
                if (
                    isinstance(record, Claim)
                    and isinstance(record.value, str | int | float)
                    and not isinstance(record.value, bool)
                ):
                    value = record.value
                    values.add(value if isinstance(value, str) else json.dumps(value))
        if text not in values and not any(is_exact(text, original) for original in originals):
            problems.add(
                f"{path}.payload.text",
                "text",
                "the text of a request from L1–L4 must quote a cited answer word for word, "
                "or repeat the value of a cited claim",
            )
    return problems.items


def create_request(
    trip,
    item: dict,
    *,
    producer: str,
    local: LocalIds | None = None,
    draft: bool = False,
    original_text: Expected | None = None,
    dependencies: tuple[str, ...] = (),
    activation: dict | None = None,
    allowed_representation: str | None = None,
    expected_revision: int | None = None,
    path: str = "$",
) -> ComponentRequest:
    """Store a request after everything about it was checked: what the catalog
    checks, and what its payload says about the evidence. 422 ``invalid_contract``
    names every problem; 409 when the trip is not at ``expected_revision``.

    When the item was made from a model response, declare the records of that
    response in ``local`` first (``core.refs.LocalIds``), so that a temporary
    reference becomes the canonical one here.
    """
    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        problems = request_problems(
            trip,
            revision.number,
            item,
            producer=producer,
            local=local,
            draft=draft,
            original_text=original_text,
            dependencies=dependencies,
            path=path,
        )
        if problems:
            raise refusal(problems, message="The request does not satisfy the contract.")
        return catalog.create_checked_request(
            trip,
            item,
            producer=producer,
            local=local,
            draft=draft,
            dependencies=dependencies,
            activation=activation,
            allowed_representation=allowed_representation,
            expected_revision=revision.number,
            path=path,
        )


# The catalog owns lifecycle and asks this owner to authenticate evidence
# under the same lock at both queue admission and publication.
def _materialization_evidence(trip, request, origin, *, data=None, local=False):
    from travelbook.knowledge.materialization import checked_hashes

    return checked_hashes(trip, request, origin, data=data, local=local)


@transaction.atomic
def materialization_evidence(trip, request_id, origin, *, expected_revision):
    """Read the current evidence identity or report component_unavailable.

    The caller owns authorization (as for other knowledge services). This
    does not approve, queue, render, or declare a component ready.
    """
    from travelbook.core.errors import not_found

    revision = trips.revision_in_force(trip, expected_revision=expected_revision)
    request = catalog.request_for_materialization(trip, request_id, revision)
    if request is None:
        raise not_found()
    return _materialization_evidence(trip, request, origin)


@transaction.atomic
def rating_preparation_requirements(trip, request_id, *, expected_revision):
    """Authenticate I01–I03 through the existing predicates before rendering."""
    from travelbook.core.errors import not_found, unprocessable

    revision = trips.revision_in_force(trip, expected_revision=expected_revision)
    request = catalog.request_for_materialization(trip, request_id, revision)
    if request is None:
        raise not_found()
    if request.type not in ("I01", "I02", "I03"):
        raise unprocessable("component_unavailable", "Not a rating graphic.")
    hashes = _materialization_evidence(trip, request, "diagram")
    if request.status not in ("approved", "queued", "failed", "ready"):
        raise unprocessable("component_unavailable", "Graphic request is not approved.")
    claim_ref = request.payload["claim_ref"]
    record = Claim.objects.filter(
        trip_id=trip.pk, pk=Ref.parse(claim_ref).id, status=Claim.Status.USER_CONFIRMED
    ).first()
    if record is None:
        raise unprocessable("component_unavailable", "Confirmed claim unavailable.")
    return {
        "type": request.type,
        "payload": request.payload,
        "predicate": record.predicate,
        "value": record.value,
        "evidence_hashes": hashes,
    }


@transaction.atomic
def graphics_preparation_requirements(trip, request_id, *, expected_revision, displayed=None):
    """Read approved local graphics inputs under the trip revision fence."""
    from travelbook.core.errors import not_found
    from travelbook.knowledge.materialization import graphics_preparation_requirements as read

    revision = trips.revision_in_force(trip, expected_revision=expected_revision)
    request = catalog.request_for_materialization(trip, request_id, revision)
    if request is None:
        raise not_found()
    if request.type in ("I01", "I02", "I03"):
        return rating_preparation_requirements(
            trip, request_id, expected_revision=expected_revision
        )
    return read(trip, request, displayed=displayed)


@transaction.atomic
def artifact_preparation_requirements(trip, request_id, *, expected_revision):
    """Read the knowledge owner's existing source-bound documentary permissions."""
    from travelbook.core.errors import not_found
    from travelbook.knowledge.materialization import artifact_preparation_requirements as read

    revision = trips.revision_in_force(trip, expected_revision=expected_revision)
    request = catalog.request_for_materialization(trip, request_id, revision)
    if request is None:
        raise not_found()
    return read(trip, request)


@transaction.atomic
def local_preparation_requirements(trip, request_id, *, expected_revision, hashes=None):
    """The knowledge owner's current source/geometry contract, not output proof."""
    from travelbook.core.errors import not_found
    from travelbook.knowledge.materialization import local_preparation_requirements as read

    revision = trips.revision_in_force(trip, expected_revision=expected_revision)
    request = catalog.request_for_materialization(trip, request_id, revision)
    if request is None:
        raise not_found()
    return read(trip, request, hashes=hashes)


def ref_of(request: ComponentRequest) -> Ref:
    """The canonical reference of a request: to declare it in a ``LocalIds``."""
    return request_ref(request)


# --- What the plan of the interview is given ------------------------------------
# The interview reaches the records of this module through these reads (the
# module map: another module's models are reached only through its services).
# The shape is data for the planner -- identifiers, texts, statuses -- and
# nothing here decides what a text means.


def claim_inputs(trip) -> list[dict]:
    """The claims of the trip that still stand, each as the planner is given
    it: canonical reference, subject, scope, predicate, value, status."""
    return [
        {
            "ref": str(refs.claim_ref(claim)),
            "subject_ref": claim.subject_ref,
            "scope_ref": claim.scope_ref,
            "predicate": claim.predicate,
            "value": claim.value,
            "status": claim.status,
        }
        for claim in (
            Claim.objects.filter(trip_id=trip.id)
            .exclude(status=Claim.Status.RETRACTED)
            .order_by("created_at", "pk")
        )
    ]


def request_inputs(trip) -> list[dict]:
    """The component requests the trip holds, each as the planner is given
    it: canonical reference, component type, role, subject, scope."""
    return [
        {
            "ref": str(ref_of(asked)),
            "component_type": asked.type,
            "role": asked.role,
            "subject_ref": asked.subject_ref,
            "scope_ref": asked.scope_ref,
        }
        for asked in trip.component_requests.exclude(producer="L5", type__startswith="T").order_by(
            "created_at", "pk"
        )
    ]


def memory_refs(trip) -> list[str]:
    """The canonical references of the memories the trip holds active."""
    return [
        str(refs.memory_ref(memory))
        for memory in Memory.objects.filter(trip_id=trip.id, active=True)
    ]


def observation_inputs(trip, analyses) -> dict[str, list[dict]]:
    """The active observations of the given analyses, by the photo they were
    made on: canonical reference, photo, text, certainty."""
    seen: dict[str, list[dict]] = {}
    for row in Observation.objects.filter(
        trip_id=trip.id, analysis__in=analyses, active=True
    ).order_by("created_at", "pk"):
        seen.setdefault(row.asset_ref, []).append(
            {
                "ref": str(refs.observation_ref(row)),
                "asset_ref": row.asset_ref,
                "text": row.text,
                "certainty": row.certainty,
            }
        )
    return seen


def object_inputs(trip, analyses) -> dict[str, list[dict]]:
    """The active object candidates of the given analyses, by their photo:
    canonical reference and label."""
    found: dict[str, list[dict]] = {}
    for row in ObjectCandidate.objects.filter(
        trip_id=trip.id, analysis__in=analyses, active=True
    ).order_by("created_at", "pk"):
        found.setdefault(row.asset_ref, []).append(
            {"ref": str(refs.object_ref(row)), "label": row.label}
        )
    return found


# The reads an extraction (PR-13) is given: the claims and the memories that
# stand, with the links between them. The rows come ordered as they were
# made; what they mean is decided by the caller. The objects of the photos
# are ``object_inputs``, the read the planner uses.


def claims_standing(trip) -> list[Claim]:
    """The claims of the trip that still stand, oldest first: every claim the
    run may cite or count a repeat against, whatever its scope."""
    return list(
        Claim.objects.filter(trip_id=trip.id)
        .exclude(status=Claim.Status.RETRACTED)
        .order_by("created_at", "pk")
    )


def claims_of_subject(trip, *, subject_ref: str, scope_ref: str, predicate: str) -> list[Claim]:
    """The claims that still stand for one subject under one scope and one
    predicate, oldest first: what a run of L4 counts a repeat against, and
    what its correction supersedes."""
    return list(
        Claim.objects.filter(
            trip_id=trip.id,
            subject_ref=subject_ref,
            scope_ref=scope_ref,
            predicate=predicate,
        )
        .exclude(status=Claim.Status.RETRACTED)
        .order_by("created_at", "id")
    )


def memories_standing(trip) -> list[tuple[Memory, list[Claim]]]:
    """The active memories of the trip, oldest first, each with the claims
    linked to it, oldest first -- the links read in one query, a row per
    (memory, claim) of the through table. The claims are this trip's: the
    link table carries no trip of its own."""
    held = list(Memory.objects.filter(trip_id=trip.id, active=True).order_by("created_at", "pk"))
    linked = (
        Claim.objects.filter(trip_id=trip.id, memories__in=[memory.pk for memory in held])
        .annotate(memory_pk=F("memories"))
        .order_by("memory_pk", "created_at", "pk")
    )
    by_memory: dict[Any, list[Claim]] = {}
    for claim in linked:
        by_memory.setdefault(claim.memory_pk, []).append(claim)
    return [(memory, by_memory.get(memory.pk, [])) for memory in held]


__all__ = [
    "add_claims",
    "append_evidence",
    "claim_inputs",
    "claims_of_subject",
    "claims_standing",
    "create_request",
    "materialization_evidence",
    "memories_standing",
    "memory_refs",
    "merge_memory",
    "object_inputs",
    "observation_inputs",
    "record_claim",
    "record_memory",
    "record_object",
    "record_observation",
    "record_relation",
    "ref_of",
    "request_inputs",
    "request_problems",
]
