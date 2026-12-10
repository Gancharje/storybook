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

What a command of the person takes out of force is closed here too
(``invalidate``, SN6): the only code that flips ``Memory.active``, it takes
the memories whose basis the command changed out of force first, then
demotes the claims that lost the person's confirmation, then the memories
holding those, and names what cites them.
"""

from __future__ import annotations

import json
import math
import uuid
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.db.models import BooleanField, F, Func, Q, Value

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
    Correction,
    Evidence,
    Funnel,
    Memory,
    ObjectCandidate,
    Observation,
    Plan,
    Priority,
    Relation,
    Variant,
)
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
    """A non-empty text of at most ``maximum`` characters, without anything
    that cannot be stored as it was typed (``contracts.checks.unstorable``):
    every format character is kept -- the zero-width joiner of a family emoji
    too --, and the bidirectional controls are refused."""
    if not isinstance(value, str) or not value:
        problems.add(at, "text", f"{name} is empty")
    elif len(value) > maximum:
        problems.add(at, "length", f"{name} is longer than {maximum} characters")
    elif (character := unstorable(value)) is not None:
        problems.add(at, "text", f"{name} holds {named(character)}, which cannot be stored")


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
    together. A memory the person excluded is not extended: the exclusion's
    set is what the readers honour, and the row keeps its state (L1). 422
    ``invalid_contract`` names every problem; 409 when the trip is not at
    ``expected_revision``.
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
        elif str(refs.memory_ref(memory)) in _out_of_force_refs(trip):
            # A memory the person excluded by name: the closure's set is the
            # one read of what stands out of force (F5) -- the exclusion has
            # no way back, and no reader extends the memory.
            problems.add("$.memory", "ref", "is a memory the person excluded")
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
    scoped to the memory it belongs to; that memory then has to exist first,
    and a memory the person excluded takes none, as no reader extends one
    (F5)."""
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
        elif str(refs.memory_ref(memory)) in _out_of_force_refs(trip):
            # The same clause the other writers hold (F5): a memory the person
            # excluded by name stands in force by its row -- the exclusion is
            # the commands' --, and no reader extends it.
            problems.add("$.memory", "ref", "is a memory the person excluded")
        _check_claims(trip, claims, problems, "$.claims")
        if problems:
            raise refusal(problems)
        memory.claims.add(*claims)
    return memory


# --- What a command of the person closes (SN6) -------------------------------------


def _memories_holding(trip, claim_id: str, *, in_force: bool | None) -> list[Memory]:
    """The memories of the trip that hold the claim ``claim_id`` -- the ones in
    force when ``in_force`` is true, every row when it is None (Q1: the plans a
    command names are read from the rows, not from what still stands)."""
    try:
        key = uuid.UUID(claim_id)
    except (ValueError, AttributeError, TypeError):
        return []
    rows = Memory.objects.filter(trip_id=trip.id, claims=key)
    if in_force is not None:
        rows = rows.filter(active=in_force)
    return list(rows.order_by("created_at", "pk"))


def _memories_made_from(trip, ref: str, *, in_force: bool | None) -> list[Memory]:
    """The memories of the trip that were made from the answer ``ref`` -- the
    ones in force when ``in_force`` is true, every row when it is None."""
    rows = Memory.objects.filter(trip_id=trip.id, original_answer_refs__contains=[ref])
    if in_force is not None:
        rows = rows.filter(active=in_force)
    return list(rows.order_by("created_at", "pk"))


def plans_citing(trip, cited: Iterable[str]) -> list[Plan]:
    """The accepted plans of the interview that cite any of ``cited``: a funnel
    about one of them, or a member of a variant's drafts or photo choices that
    names one. Deterministic: the order the plans were made in. Read by query,
    filtered by the references (Q14): a funnel by its scope, the variants
    through a match anywhere in their JSON -- the same few queries, whatever
    the plans number, and no plan's variants loaded but the matching ones."""
    wanted = {item for item in cited if isinstance(item, str)}
    if not wanted:
        return []
    plans = list(
        Plan.objects.filter(trip_id=trip.id, status=Plan.Status.ACCEPTED).order_by(
            "created_at", "pk"
        )
    )
    if not plans:
        return []
    hits = set(
        Funnel.objects.filter(plan__in=plans, scope_ref__in=wanted).values_list(
            "plan_id", flat=True
        )
    )
    matches = Q()
    for field in ("options", "guard_option_ids", "photo_ids"):
        matches |= Func(
            F(field),
            Value(_json_path_of(wanted)),
            function="jsonb_path_exists",
            output_field=BooleanField(),
        )
    hits.update(
        Variant.objects.filter(funnel__plan__in=plans)
        .filter(matches)
        .values_list("funnel__plan_id", flat=True)
    )
    return [plan for plan in plans if plan.id in hits]


def _json_path_of(wanted: set[str]) -> str:
    """One sql/json path that matches a text carrying any of ``wanted`` at any
    depth. A reference is a kind, a colon and an id -- nothing that would break
    out of the string literal, and the two characters that could are escaped."""
    alternatives = " || ".join(
        '@ == "{}"'.format(ref.replace("\\", "\\\\").replace('"', '\\"')) for ref in sorted(wanted)
    )
    return f"$.** ? ({alternatives})"


def _memories_made_from_any(trip, refs: Iterable[str]) -> list[Memory]:
    """The memories of the trip that were made from any of the answers
    ``refs`` -- every row, whatever their ``active`` stands at."""
    return list(
        Memory.objects.filter(trip_id=trip.id, original_answer_refs__overlap=list(refs)).order_by(
            "created_at", "pk"
        )
    )


def _memories_holding_any(trip, claim_ids: Iterable[str]) -> list[Memory]:
    """The memories of the trip that hold any of the claims ``claim_ids``
    names by its id -- every row, whatever their ``active`` stands at."""
    ids = []
    for claim_id in claim_ids:
        try:
            ids.append(uuid.UUID(claim_id))
        except (ValueError, AttributeError, TypeError):
            continue
    if not ids:
        return []
    return list(
        Memory.objects.filter(trip_id=trip.id, claims__in=ids)
        .distinct()
        .order_by("created_at", "pk")
    )


def memories_out_of_force(trip) -> list[Memory]:
    """Every memory of the trip that is in force no more (``Memory.active``
    false), in the order they were made. ``invalidate`` is the only writer of
    the flip (W1): every memory here was named by a command of the person,
    whatever its row says -- a memory the closure of an earlier command took
    out of force through the demotion chain stands in no corpus either."""
    return list(Memory.objects.filter(trip_id=trip.id, active=False).order_by("created_at", "pk"))


def _out_of_force_refs(trip) -> set[str]:
    """Every reference of the trip that stands out of force for the demotion
    of the closure (L3): what its ``exclude`` commands name, of every kind,
    and what its ``correct`` commands name of an answer or a claim -- a
    corrected memory keeps its force, so the memory a ``correct`` names is no
    part of this (F7) --, and the memories the closures deactivated
    (``memories_out_of_force``). One query for the commands, one for the
    memories. The demotion compares with all of it: a claim confirmed on two
    answers stands when one of them is corrected and loses the confirmation
    when the other follows -- each command kept it alive until the trip held
    nothing it stood on."""
    named = {
        row.target_ref
        for row in Correction.objects.filter(trip_id=trip.id).only("action", "target_ref")
        if row.action == Correction.Action.EXCLUDE
        or (
            row.action == Correction.Action.CORRECT
            and row.target_ref.startswith(("answer:", "claim:"))
        )
    }
    named.update(str(refs.memory_ref(memory)) for memory in memories_out_of_force(trip))
    return named


def named_refs_of_trip(trip) -> set[str]:
    """What the commands of the person name out of force in the trip, read
    once for the trip (Q1, W3): the references its correct and exclude
    commands name, the memories made from the answers they named, the memories
    holding the claims they corrected, every memory of the trip that is in
    force no more (W1), and the requests that stand ``excluded`` and cite any
    of these (F2) -- the set ``named_refs_of`` folded over the rows, in five
    queries whatever the commands number. The one function the planning's
    read is (``corrections.invalidated_plans``); the receipt of a command
    names its own reach instead, per command (``invalidate``, F6) -- the plans
    that cite what THAT command took out of force."""
    named: set[str] = set()
    rows = list(
        Correction.objects.filter(trip_id=trip.id)
        .exclude(action__in=(Correction.Action.PROTECT, Correction.Action.UNPROTECT))
        .only("id", "action", "target_ref")
    )
    named.update(row.target_ref for row in rows)
    answers = [
        row.target_ref
        for row in rows
        if row.action in (Correction.Action.CORRECT, Correction.Action.EXCLUDE)
        and row.target_ref.startswith("answer:")
    ]
    claims = [
        row.target_ref.removeprefix("claim:")
        for row in rows
        if row.action == Correction.Action.CORRECT and row.target_ref.startswith("claim:")
    ]
    if answers:
        named.update(
            str(refs.memory_ref(memory)) for memory in _memories_made_from_any(trip, answers)
        )
    if claims:
        named.update(str(refs.memory_ref(memory)) for memory in _memories_holding_any(trip, claims))
    named.update(str(refs.memory_ref(memory)) for memory in memories_out_of_force(trip))
    # A request the closure stood excluded is what a command took out of force
    # as much as the record it cited (F2): a plan whose drafts name it stands
    # for a corpus that no longer stands. A request the person excluded over
    # the catalog with no command behind it names nothing here while nothing
    # it cites is named by a command; the read above adds it when one of its
    # citations is (the carried item of F2).
    named.update(str(ref_of(asked)) for asked in catalog.citing_excluded(trip, named))
    return named


def invalidate(trip, record: Correction) -> dict[str, list[str]]:
    """What one command of the person took out of force: the set closed once,
    in the order memories first, then what cites them, and named (SN6).

    The memories go first: those made from the answer the command corrected or
    barred from the book -- their spoken basis changed, or is out of the book
    --, and those holding the claim the command corrected. Then a claim the
    person stated loses that confirmation when everything it was confirmed on
    left force with this command, and the memories holding a claim so demoted
    go out of force with their reason. What cites what left: the component
    requests that named the record the command names, or that have a memory
    taken out of force as their subject or among their sources, stand
    ``excluded`` from then on, as far as they could still be chosen; the plans
    of the interview that cite what this command took out of force are named,
    per command (F6), and the plans that cite anything any command of the trip
    has taken out of force are the one read the planning makes
    (``named_refs_of_trip``, W3; the barrier of the interview answers for the
    cause, ``knowledge.planning``). Nothing of what the command cites is
    erased: a request keeps its row, a plan keeps its rows, a memory keeps its
    row and its evidence.

    ``record`` is the row of the command (``knowledge.models.Correction``):
    its target and its action are what the closure reads. Every memory it
    deactivates keeps the reason beside the flip -- what the command was, and,
    when a claim that lost its confirmation took the memory, that claim
    (``Memory.inactive_reason``, Q2): this function is the only writer of
    either. The caller holds the transaction and the lock of the trip
    (``knowledge.corrections.create``).
    """
    ref = Ref.parse(record.target_ref)
    action = record.action
    named_ref = str(ref)
    changed = action in (Correction.Action.CORRECT, Correction.Action.EXCLUDE)
    taken: dict[str, list[str]] = {"requests": [], "memories": [], "plans": [], "claims": []}
    # What a deactivation keeps as its reason (Q2): what the command was -- its
    # action and its target. Written here alone, beside the flip it explains;
    # the memory that a demoted claim takes keeps the claim in its reason too.
    command = f"{action} {named_ref}"

    # The memories first: whose spoken basis the command changed or barred
    # from the book, and whose claim the command corrected.
    flipped: dict[int, Memory] = {}
    if changed and ref.kind == "answer":
        for memory in _memories_made_from(trip, named_ref, in_force=True):
            flipped[memory.pk] = memory
    if action == Correction.Action.CORRECT and ref.kind == "claim":
        for memory in _memories_holding(trip, ref.id, in_force=True):
            flipped[memory.pk] = memory
    for memory in flipped.values():
        memory.active = False
        memory.inactive_reason = command
        memory.save(update_fields=["active", "inactive_reason", "updated_at"])

    # A claim the person confirmed can claim that confirmation no more when
    # everything it was confirmed on is out of force in the trip (L3): what
    # its commands named, and the memories their closures deactivated -- this
    # command's reach alone does not decide it, for a claim confirmed on two
    # answers stands when one of them is corrected and loses the confirmation
    # when the other follows. The demotion repeats until nothing flips (L4):
    # a memory this chain takes out of force stands behind a claim of its own,
    # and that claim's turn comes only after the memory's -- each pass reads
    # what the last pass wrote, and the chain stops when a pass demotes
    # nothing.
    demoted: dict[int, Claim] = {}
    if changed:
        while True:
            fresh = list(
                Claim.objects.filter(
                    trip_id=trip.id,
                    status=Claim.Status.USER_CONFIRMED,
                    source_refs__contained_by=sorted(_out_of_force_refs(trip)),
                ).order_by("created_at", "pk")
            )
            if not fresh:
                break
            for claim in fresh:
                claim.status = Claim.Status.UNCERTAIN
                claim.save(update_fields=["status", "updated_at"])
                demoted[claim.pk] = claim
            # The memories holding a claim that lost its confirmation stand for
            # what the person said no more: they leave force with their reason
            # -- the command, and the claim that no longer stands confirmed
            # (Q2). The next pass reads them as out of force.
            for claim in fresh:
                for memory in _memories_holding(trip, refs.claim_ref(claim).id, in_force=True):
                    if memory.pk not in flipped:
                        flipped[memory.pk] = memory
                        memory.active = False
                        memory.inactive_reason = (
                            f"{command}; {refs.claim_ref(claim)} no longer confirmed"
                        )
                        memory.save(update_fields=["active", "inactive_reason", "updated_at"])
    taken["claims"] = [str(refs.claim_ref(claim)) for claim in demoted.values()]

    ordered = sorted(flipped.values(), key=lambda memory: (memory.created_at, memory.pk))
    taken["memories"] = [str(refs.memory_ref(memory)) for memory in ordered]

    # What cites what left force: the requests that named the record, or that
    # hold a memory taken out of force as their subject, their scope, or among
    # their sources, can no longer be chosen. A protection and its withdrawal
    # take nothing out of force (ADR-0044). Read through the catalog, by one
    # query filtered by the references (Q14), and written by it (SN8).
    stopped: list[ComponentRequest] = []
    if changed:
        gone = [str(refs.memory_ref(memory)) for memory in ordered]
        stopped = catalog.citing(trip, {named_ref, *gone})
        catalog.exclude(trip, stopped)
    taken["requests"] = [str(ref_of(asked)) for asked in stopped]

    # The receipt names the plans that cite what THIS command took out of
    # force -- its target, a memory it deactivated, the demotion chain
    # included (W1), or a request it stood excluded (F2) --, per command (F6):
    # the same few queries whatever the command rows number. What the whole
    # trip holds out of force is the one read the planning makes
    # (``named_refs_of_trip``, W3).
    if changed:
        taken["plans"] = [
            str(plan.id) for plan in plans_citing(trip, {named_ref, *gone, *taken["requests"]})
        ]
    return taken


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


def _barred_request_problems(item: dict, path: str, barred: frozenset[str], problems) -> None:
    """A request names records the book may still use (L2): its subject, its
    scope and its sources, and every reference member of its payload. The
    refusal is the one the readers of a barred record give elsewhere."""
    refs_by_place: list[tuple[str, object]] = [
        (f"{path}.{name}", item[name]) for name in ("subject_ref", "scope_ref") if item.get(name)
    ]
    if item.get("source_refs"):
        refs_by_place.append((f"{path}.source_refs", item["source_refs"]))
    payload = item.get("payload")
    if isinstance(payload, dict):
        for key, value, where, _container, _draft in members(payload, f"{path}.payload"):
            if key in catalog.PAYLOAD_REFS and value is not None:
                refs_by_place.append((where, value))
    for where, value in refs_by_place:
        listed = value if isinstance(value, list) else [value]
        for text in listed:
            if not isinstance(text, str):
                continue
            try:
                ref = Ref.parse(text)
            except ValueError:
                continue  # written wrongly: the envelope says so
            if str(ref) in barred:
                problems.add(where, "ref", f"{ref} is a record the person excluded")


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
    barred: frozenset[str] = frozenset(),
) -> list[Problem]:
    """What is wrong with a request item: everything the catalog checks, and
    what its payload says about the evidence of this trip.

    ``barred`` is what the person excluded (``knowledge.corrections.state``):
    a request that names a barred record is refused, and both readers of the
    drafts hold the set (L2). An object a picture is asked for must lie in the
    photo the payload names. A value a picture shows must equal the claim it
    cites. A text asked for by L1–L4 must be a word-for-word quote of a cited
    answer, or repeat the value of a cited claim (ADR-0015).
    """
    problems = Problems()
    problems.extend(
        catalog.request_problems(
            trip.id, revision, item, local=local, draft=draft, dependencies=dependencies, path=path
        )
    )
    if barred:
        _barred_request_problems(item, path, barred, problems)
    payload = item.get("payload")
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


def ref_of(request: ComponentRequest) -> Ref:
    """The canonical reference of a request: to declare it in a ``LocalIds``."""
    return request_ref(request)


__all__ = [
    "add_claims",
    "append_evidence",
    "create_request",
    "invalidate",
    "memories_out_of_force",
    "merge_memory",
    "named_refs_of_trip",
    "plans_citing",
    "record_claim",
    "record_memory",
    "record_object",
    "record_observation",
    "record_relation",
    "ref_of",
    "request_problems",
]
