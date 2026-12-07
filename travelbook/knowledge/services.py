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
import unicodedata
from typing import TYPE_CHECKING, Any

from django.db import transaction

from travelbook.catalog import services as catalog
from travelbook.catalog.refs import request_ref
from travelbook.contracts.checks import (
    EVIDENCE_KINDS,
    Expected,
    cited_texts,
)
from travelbook.contracts.geometry import bbox_problems
from travelbook.contracts.problems import Problem, Problems, refusal
from travelbook.contracts.quotes import excerpt_problem, holding, is_exact
from travelbook.contracts.reading import Reader
from travelbook.contracts.status import claim_status
from travelbook.core import provenance
from travelbook.core.refs import KINDS, LocalIds, Ref, projected_source_allowed, resolve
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
    """A non-empty text of at most ``maximum`` characters, without a control
    character other than tabulator and line break, and without anything that
    cannot be stored."""
    if not isinstance(value, str) or not value:
        problems.add(at, "text", f"{name} is empty")
    elif len(value) > maximum:
        problems.add(at, "length", f"{name} is longer than {maximum} characters")
    elif any(
        (unicodedata.category(char) == "Cs")
        or (unicodedata.category(char) == "Cc" and char not in "\n\t\r")
        for char in value
    ):
        problems.add(at, "text", f"{name} holds a character that cannot be stored")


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
        elif any(unicodedata.category(char) == "Cs" for char in original_text):
            problems.add("$.original_text", "text", "the original cannot be stored as text")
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
    deduplicate: bool = False,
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

        if deduplicate and supersedes is None:
            # Validate the new evidence before reuse. No semantic matching:
            # exact scope, value, status, sources and excerpt only.
            prior = Claim.objects.filter(
                trip=trip,
                revision=revision,
                subject_ref=str(subject),
                scope_ref=str(scope),
                predicate=predicate,
                value=value,
                status=status,
                source_refs=[str(ref) for ref in sources],
                excerpt=excerpt or "",
            ).first()
            if prior is not None:
                return prior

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
    existing: Memory | None = None,
) -> Memory:
    """One memory and everything it rests on. The original of every answer it
    was made from must be readable: it is kept as evidence. Event photos and
    context photos do not overlap."""
    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        problems = Problems()
        prior_answers = set()
        if existing is not None:
            existing = Memory.objects.filter(
                pk=existing.pk, trip=trip, revision=revision, active=True
            ).first()
            if existing is None:
                problems.add("$.existing_ref", "ref", "memory is not active in this revision")
                raise refusal(problems)
            prior_answers = set(existing.original_answer_refs)
            answer_refs = list(dict.fromkeys([*existing.original_answer_refs, *answer_refs]))
            topic_refs = list(dict.fromkeys([*existing.topic_refs, *topic_refs]))
            event_asset_ids = list(dict.fromkeys([*existing.event_asset_ids, *event_asset_ids]))
            context_asset_ids = list(
                dict.fromkeys([*existing.context_asset_ids, *context_asset_ids])
            )
            visual_constraints = list(
                dict.fromkeys([*existing.visual_constraints, *visual_constraints])
            )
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

        fields = {
            "summary": summary,
            "original_answer_refs": [str(ref) for ref in answers],
            "topic_refs": [str(ref) for ref in topics],
            "event_asset_ids": [str(ref) for ref in events],
            "context_asset_ids": [str(ref) for ref in contexts],
            "visual_constraints": list(visual_constraints),
            "priority": priority,
        }
        if existing is None:
            memory = Memory.objects.create(trip=trip, revision=revision, **fields)
        else:
            memory = existing
            for key, value in fields.items():
                setattr(memory, key, value)
            memory.save(update_fields=[*fields, "updated_at"])
        memory.claims.add(*claims)
        for answer, text in originals.items():
            if str(answer) in prior_answers:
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
        memory.claims.add(*claims)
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
    "record_claim",
    "record_memory",
    "record_object",
    "record_observation",
    "record_relation",
    "ref_of",
    "request_problems",
]


@transaction.atomic
def extraction_memories(trip, *, revision):
    """Stable current-revision memory context; no cross-domain ORM access."""
    stamp = trips.revision_in_force(trip, expected_revision=revision)
    return [
        {
            "memory_ref": str(refs.memory_ref(row)),
            "summary": row.summary,
            "original_answer_refs": row.original_answer_refs,
            "claim_refs": sorted(
                str(refs.claim_ref(claim))
                for claim in row.claims.all()
                if claim.status != Claim.Status.RETRACTED
            ),
            "topic_refs": row.topic_refs,
            "event_asset_ids": row.event_asset_ids,
            "context_asset_ids": row.context_asset_ids,
            "visual_constraints": row.visual_constraints,
            "priority": row.priority,
        }
        for row in Memory.objects.filter(trip=trip, revision=stamp, active=True)
        .prefetch_related("claims")
        .order_by("pk")
    ]


def correction_targets(trip, *, revision):
    """Only current, user-confirmed facts may be explicitly corrected."""
    stamp = trips.revision_in_force(trip, expected_revision=revision)
    return [
        {
            "claim_ref": str(refs.claim_ref(row)),
            "subject_ref": row.subject_ref,
            "scope_ref": row.scope_ref,
            "predicate": row.predicate,
            "value": row.value,
            "excerpt": row.excerpt,
            "memory_refs": sorted(
                str(refs.memory_ref(memory))
                for memory in Memory.objects.filter(
                    trip=trip, revision=stamp, active=True, claims=row
                )
            ),
        }
        for row in Claim.objects.filter(
            trip=trip, revision=stamp, status=Claim.Status.USER_CONFIRMED
        ).order_by("pk")
    ]


@transaction.atomic
def correct_claim(trip, *, target_ref, expected_revision, preserve_prior=False, **new):
    """A user explicitly selected the target. No semantic matching heuristic."""
    stamp = trips.revision_in_force(trip, expected_revision=expected_revision)
    target = resolve(trip.pk, Ref.parse(target_ref), revision=expected_revision)
    prior = target.record
    problems = Problems()
    if (
        not target.ok
        or not isinstance(prior, Claim)
        or (
            preserve_prior
            and not projected_source_allowed(trip.pk, expected_revision, target_ref)
        )
        or (not preserve_prior and prior.revision_id != stamp.pk)
        or prior.status != Claim.Status.USER_CONFIRMED
    ):
        problems.add("$.corrects_claim_ref", "ref", "correction target is no longer active")
    elif (
        new["subject_ref"] != prior.subject_ref
        or new["scope_ref"] != prior.scope_ref
        or new["predicate"] != prior.predicate
        or _same_value(new["value"], prior.value)
        or new["certainty"] != "stated"
        or not new["excerpt"]
    ):
        problems.add("$.claims", "correction", "replacement does not match the selected fact")
    if problems:
        raise refusal(problems)
    claim = record_claim(trip, expected_revision=expected_revision, supersedes=prior, **new)
    if not preserve_prior:
        prior.status = Claim.Status.RETRACTED
        prior.save(update_fields=["status", "updated_at"])
        catalog.exclude_claim_requests(trip, revision=expected_revision, claim_ref=target_ref)
    return claim
