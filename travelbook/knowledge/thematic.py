"""L2 corpus assembly and structural scope checks. No semantic host classifier."""

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass

from django.db import transaction

from travelbook.catalog import registry
from travelbook.contracts.checks import envelope_problems
from travelbook.contracts.loader import payload_problems, schema
from travelbook.contracts.problems import Problem
from travelbook.core.errors import ApiError, conflict
from travelbook.core.refs import LocalIds, Ref, resolve
from travelbook.gateway.prompts import build_prompt
from travelbook.gateway.services import accepted_provenance
from travelbook.jobs.interface import JobFailure
from travelbook.knowledge import refs, services
from travelbook.knowledge.models import (
    Claim,
    Memory,
    ObjectCandidate,
    Observation,
    PhotoAnalysis,
    Relation,
    Topic,
    TopicMembership,
    TopicSnapshot,
)
from travelbook.trips import assets
from travelbook.trips import services as trips


def _digest(data):
    wire = json.dumps(data, ensure_ascii=True, sort_keys=True, allow_nan=False)
    return hashlib.sha256(wire.encode()).hexdigest()


@dataclass(frozen=True)
class Corpus:
    language: str
    photos: tuple
    analysis_ids: tuple

    @property
    def asset_refs(self):
        return tuple(photo["asset_id"] for photo in self.photos)

    @property
    def digest(self):
        return _digest([self.language, self.photos, self.analysis_ids])


def _box(row):
    return (
        None
        if row.bbox_xmin is None
        else [row.bbox_xmin, row.bbox_ymin, row.bbox_xmax, row.bbox_ymax]
    )


@transaction.atomic
def assemble(trip, *, revision):
    """All active accepted L1 IDs, stable order; no images or invented metadata."""
    stamp = trips.revision_in_force(trip, expected_revision=revision)
    active = {
        str(Ref("asset", str(row.pk)))
        for row in assets.active_assets_for_revision(trip, revision=revision)
    }
    analyses = list(PhotoAnalysis.objects.filter(trip=trip, revision=stamp).order_by("asset_ref"))
    if not active or {row.asset_ref for row in analyses} != active:
        raise JobFailure("invalid_contract")
    observations = {}
    objects = {}
    for row in Observation.objects.filter(trip=trip, revision=stamp, active=True):
        observations.setdefault(row.asset_ref, {})[str(refs.observation_ref(row))] = row
    for row in ObjectCandidate.objects.filter(trip=trip, revision=stamp, active=True):
        objects.setdefault(row.asset_ref, {})[str(refs.object_ref(row))] = row
    photos = []
    for row in analyses:
        obs = observations.get(row.asset_ref, {})
        obj = objects.get(row.asset_ref, {})
        # Never pass extra or foreign evidence just because it has the same revision.
        declared = set(row.local_refs.values())
        scoped = set(obs) | set(obj)
        if {ref for ref in declared if ref.startswith(("observation:", "object:"))} != scoped:
            raise JobFailure("invalid_contract")
        photos.append(
            {
                "asset_id": row.asset_ref,
                "description": row.description,
                "observations": [
                    {"observation_ref": ref, "text": item.text, "certainty": item.certainty}
                    for ref, item in sorted(obs.items())
                ],
                "objects": [
                    {
                        "object_ref": ref,
                        "label": item.label,
                        "bbox_xyxy": _box(item),
                        "attributes": item.attributes,
                        "certainty": item.certainty,
                    }
                    for ref, item in sorted(obj.items())
                ],
            }
        )
    return Corpus(trip.language, tuple(photos), tuple(str(row.pk) for row in analyses))


def request_for(corpus, *, selector="global", reconciliation=None):
    """The unchanged role prompt and exact V06 payload schema."""
    definitions = {}
    for branch in schema("component_payloads")["oneOf"]:
        properties = branch["properties"]
        if properties["type"]["const"] == "V06":
            definitions["V06"] = {
                "roles": list(registry.get("V06").slot_roles),
                "payload": properties["payload"],
            }
    context = {
        "language": corpus.language,
        "photos": list(corpus.photos),
        "allowed_component_types": ["V06"],
        "component_payloads": definitions,
        "constraints": [
            "Every supplied asset ID belongs to at least one topic.",
            "Overlaps and singleton topics are allowed.",
            "Use only supplied object and observation IDs.",
            "No new place, date, personal opinion or same-event assertion.",
        ],
    }
    if reconciliation is not None:
        context["photos"] = [
            {
                "asset_id": photo["asset_id"],
                "description": photo["description"],
                "observations": [
                    {"observation_ref": item["observation_ref"]} for item in photo["observations"]
                ],
                "objects": [
                    {
                        "object_ref": item["object_ref"],
                        "label": item["label"],
                        "certainty": item["certainty"],
                    }
                    for item in photo["objects"]
                ],
            }
            for photo in corpus.photos
        ]
        context["chunk_reconciliation"] = reconciliation
    return build_prompt("l2", context, selector=selector)


def problems(corpus, response):
    """Check all memberships, sources and V06 scopes against the exact input."""
    if not isinstance(response, Mapping):
        return [Problem("$", "type", "L2 must return an object")]
    found = envelope_problems("l2", dict(response))
    if found:
        return found
    asset_ids = set(corpus.asset_refs)
    if len(asset_ids) != len(corpus.photos):
        return [Problem("$", "coverage", "input has duplicate asset IDs")]
    owners = {}
    for photo in corpus.photos:
        for item in photo["objects"]:
            if item["object_ref"] in owners:
                return [Problem("$", "coverage", "input has duplicate object IDs")]
            owners[item["object_ref"]] = photo["asset_id"]
        for item in photo["observations"]:
            if item["observation_ref"] in owners:
                return [Problem("$", "coverage", "input has duplicate observation IDs")]
            owners[item["observation_ref"]] = photo["asset_id"]
    topics = {}
    covered = set()
    for i, item in enumerate(response["topics"]):
        path = f"$.topics[{i}]"
        members = set(item["asset_ids"])
        topics["topic:" + item["local_id"]] = members
        covered |= members
        if not members <= asset_ids:
            found.append(Problem(path, "ref", "unknown member asset"))
        if any(owners.get(ref) not in members for ref in item["object_ids"]):
            found.append(Problem(path, "scope", "object is outside member assets"))
        if not item["title"].strip() or not item["summary"].strip():
            found.append(Problem(path, "text", "empty theme text"))
    if covered != asset_ids:
        found.append(Problem("$.topics", "coverage", "must cover the exact input asset set"))

    def source_photo(ref):
        return ref if ref in asset_ids else owners.get(ref)

    def supports(sources, allowed):
        return all(
            (ref in asset_ids or ref.startswith("observation:")) and source_photo(ref) in allowed
            for ref in sources
        )

    for i, item in enumerate(response["relations"]):
        path = f"$.relations[{i}]"
        left, right = topics.get(item["left_ref"]), topics.get(item["right_ref"])
        if left is None or right is None or item["left_ref"] == item["right_ref"]:
            found.append(Problem(path, "ref", "relation needs two declared topics"))
        elif not supports(item["source_refs"], left | right):
            found.append(Problem(path, "scope", "relation cites evidence outside its topics"))
        elif not all(
            any(source_photo(ref) in members for ref in item["source_refs"])
            for members in (left, right)
        ):
            found.append(Problem(path, "source", "relation must cite both topics"))
    for i, item in enumerate(response["requests"]):
        path = f"$.requests[{i}]"
        if item["type"] != "V06" or not registry.allows("V06", item["role"]):
            found.append(Problem(path, "type", "L2 may propose only V06 group artwork"))
            continue
        bad_payload = payload_problems("V06", item["payload"], path=path + ".payload")
        found.extend(bad_payload)
        if bad_payload:
            continue
        payload = item["payload"]
        scope = item["scope_ref"]
        members = topics.get(scope)
        if (
            members is None
            or payload["topic_ref"] != scope
            or item["subject_ref"] != scope
            or not set(payload["asset_ids"]) <= members
            or len(set(payload["asset_ids"])) != len(payload["asset_ids"])
            or not supports(item["source_refs"], members)
            or not set(payload["asset_ids"]) <= {source_photo(ref) for ref in item["source_refs"]}
        ):
            found.append(Problem(path, "scope", "V06 must cite its own topic and source photos"))
    return found


@transaction.atomic
def accept(trip, *, revision, corpus, answer, job):
    """Canonicalize local topics and persist the accepted snapshot atomically."""
    stamp = trips.revision_in_force(trip, expected_revision=revision)
    if (
        job.trip_id != trip.pk
        or job.revision != revision
        or job.operation != "l2"
        or assemble(trip, revision=revision).digest != corpus.digest
    ):
        raise JobFailure("invalid_contract")
    if problems(corpus, answer.data):
        raise JobFailure("invalid_contract")
    previous = TopicSnapshot.objects.filter(trip=trip, revision=stamp).first()
    if previous:
        if previous.model_call_id != answer.model_call_id:
            raise JobFailure("invalid_contract")
        return previous
    provenance = accepted_provenance(
        trip, answer.model_call_id, revision=revision, operation="l2", job_id=job.id
    )
    snapshot = TopicSnapshot.objects.create(
        trip=trip,
        revision=stamp,
        model_call_id=answer.model_call_id,
        corpus_hash=corpus.digest,
        input_hash=provenance["input_hash"],
        prompt_version=provenance["prompt_version"],
        config_version=job.config_version,
        asset_refs=list(corpus.asset_refs),
        analysis_ids=list(corpus.analysis_ids),
        local_refs={},
        relation_ids=[],
        request_refs=[],
    )
    local = LocalIds()
    for position, item in enumerate(answer.data["topics"]):
        topic = Topic.objects.create(
            snapshot=snapshot, title=item["title"], summary=item["summary"], position=position
        )
        local.declare("topic", item["local_id"], refs.topic_ref(topic))
        TopicMembership.objects.bulk_create(
            [
                TopicMembership(topic=topic, member_ref=ref)
                for ref in item["asset_ids"] + item["object_ids"]
            ]
        )
    for item in answer.data["relations"]:
        relation = services.record_relation(
            trip,
            kind=item["kind"],
            left_ref=local.canonical(Ref.parse(item["left_ref"])),
            right_ref=local.canonical(Ref.parse(item["right_ref"])),
            source_refs=item["source_refs"],
            description=item["description"],
            provenance_value=provenance,
            expected_revision=revision,
        )
        snapshot.relation_ids.append(str(relation.pk))
    for item in answer.data["requests"]:
        row = services.create_request(
            trip, item, producer="L2", local=local, expected_revision=revision
        )
        ref = services.ref_of(row)
        local.declare("request", item["local_id"], ref)
        snapshot.request_refs.append(str(ref))
    snapshot.local_refs = local.mapping()
    snapshot.save(update_fields=["relation_ids", "request_refs", "local_refs"])
    return snapshot


class ContextLimit(Exception):
    """No complete request fits the configured bound. Never drop a photo."""


def context_size(request):
    """Conservative serialized text size, not a measured provider token count."""
    return len(request.system.encode("utf-8")) + len(request.user.encode("utf-8")) + 512


def partition(corpus, *, max_bytes):
    """Partition only at whole-photo boundaries; preserve every analysis ID."""
    if type(max_bytes) is not int or max_bytes < 1:
        raise ValueError("Invalid context limit.")
    if not corpus.photos or len(corpus.photos) != len(corpus.analysis_ids):
        raise ContextLimit("invalid_corpus")
    if len(set(corpus.asset_refs)) != len(corpus.photos):
        raise ContextLimit("duplicate_asset")
    if len(set(corpus.analysis_ids)) != len(corpus.photos):
        raise ContextLimit("duplicate_analysis")
    if context_size(request_for(corpus)) <= max_bytes:
        return (corpus,)
    parts = []
    photos, ids = [], []
    for photo, analysis_id in zip(corpus.photos, corpus.analysis_ids, strict=True):
        candidate = Corpus(corpus.language, (*photos, photo), (*ids, analysis_id))
        if context_size(request_for(candidate)) > max_bytes:
            if not photos:
                raise ContextLimit("single_photo_exceeds_context")
            parts.append(Corpus(corpus.language, tuple(photos), tuple(ids)))
            candidate = Corpus(corpus.language, (photo,), (analysis_id,))
            if context_size(request_for(candidate)) > max_bytes:
                raise ContextLimit("single_photo_exceeds_context")
            photos, ids = [], []
        photos.append(photo)
        ids.append(analysis_id)
    parts.append(Corpus(corpus.language, tuple(photos), tuple(ids)))
    return tuple(parts)


def reconciliation_request(corpus, parts, responses, *, max_bytes):
    """Final L2 role with all canonical IDs and every validated chunk proposal.

    Local topic IDs remain namespaced by their chunk. Do not join titles or
    deduce cross-chunk semantics in Python. If the compact index cannot fit,
    refuse explicitly rather than truncate it.
    """
    if not parts or len(parts) != len(responses):
        raise ContextLimit("missing_chunk_response")
    merged_photos = tuple(photo for part in parts for photo in part.photos)
    merged_ids = tuple(ref for part in parts for ref in part.analysis_ids)
    if (
        merged_photos != corpus.photos
        or merged_ids != corpus.analysis_ids
        or any(part.language != corpus.language for part in parts)
    ):
        raise ContextLimit("chunk_manifest_mismatch")
    manifest = []
    for index, (part, response) in enumerate(zip(parts, responses, strict=True)):
        if problems(part, response):
            raise ContextLimit("invalid_chunk_response")
        manifest.append(
            {
                "chunk_index": index,
                "asset_ids": list(part.asset_refs),
                "topics": response["topics"],
                "relations": response["relations"],
            }
        )
    request = request_for(corpus, selector="reconcile", reconciliation=manifest)
    if context_size(request) > max_bytes:
        raise ContextLimit("reconciliation_exceeds_context")
    return request


@transaction.atomic
def public_topics(trip):
    """Read only the current accepted snapshot; no raw output or provider IDs."""
    stamp = trips.revision_in_force(trip, expected_revision=trip.current_revision)
    snapshot = TopicSnapshot.objects.filter(trip=trip, revision=stamp).first()
    if snapshot is None:
        raise conflict("Thematic grouping is not complete.")
    topics = []
    covered = set()
    for topic in snapshot.topics.filter(active=True).prefetch_related("members"):
        members = sorted(row.member_ref for row in topic.members.all())
        photos = [ref for ref in members if ref.startswith("asset:")]
        covered.update(photos)
        topics.append(
            {
                "topic_ref": str(refs.topic_ref(topic)),
                "title": topic.title,
                "summary": topic.summary,
                "asset_ids": photos,
                "object_ids": [ref for ref in members if ref.startswith("object:")],
            }
        )
    return {
        "revision": stamp.number,
        "topics": topics,
        "coverage": {
            "total": len(snapshot.asset_refs),
            "covered": len(covered),
            "ready": covered == set(snapshot.asset_refs),
        },
    }


@transaction.atomic
def preview(trip):
    """Bounded display only; the API keeps complete memberships."""
    try:
        result = public_topics(trip)
    except ApiError as error:
        if error.status != 409:
            raise
        return None
    photos = {
        str(Ref("asset", str(row.pk))): assets.asset_payload(row)
        for row in assets.active_assets_for_revision(trip, revision=trip.current_revision)
    }
    for topic in result["topics"]:
        members = topic["asset_ids"]
        topic["member_count"] = len(members)
        topic["preview_photos"] = [photos[ref] for ref in members[:6] if ref in photos]
    return result


@transaction.atomic
def initial_interview_source(trip, *, revision):
    """Read the exact accepted corpus and its current L2 topic snapshot."""
    stamp = trips.revision_in_force(trip, expected_revision=revision)
    corpus = assemble(trip, revision=revision)
    snapshot = TopicSnapshot.objects.filter(trip=trip, revision=stamp).first()
    if snapshot is None or snapshot.corpus_hash != corpus.digest:
        raise JobFailure("invalid_contract")
    public = public_topics(trip)
    if not public["coverage"]["ready"]:
        raise JobFailure("invalid_contract")
    claims = [
        {
            "claim_ref": str(refs.claim_ref(row)),
            "subject_ref": row.subject_ref,
            "scope_ref": row.scope_ref,
            "predicate": row.predicate,
            "value": row.value,
            "status": row.status,
        }
        for row in Claim.objects.filter(trip=trip, revision=stamp)
        .exclude(status=Claim.Status.RETRACTED)
        .order_by("pk")
    ]
    requested = set(snapshot.request_refs)
    for row in PhotoAnalysis.objects.filter(trip=trip, revision=stamp):
        requested.update(row.request_refs)
    requests = []
    for value in sorted(requested):
        outcome = resolve(trip.pk, Ref.parse(value), revision=revision)
        if not outcome.ok or outcome.record is None:
            raise JobFailure("invalid_contract")
        item = outcome.record
        requests.append(
            {
                "request_ref": value,
                "type": item.type,
                "role": item.role,
                "subject_ref": item.subject_ref,
                "scope_ref": item.scope_ref,
                "source_refs": item.source_refs,
                "description": item.description,
            }
        )
    return {
        "snapshot_id": str(snapshot.pk),
        "language": corpus.language,
        "topics": public["topics"],
        "photos": list(corpus.photos),
        "known_claims": claims,
        "available_requests": requests,
        "limits": stamp.limits,
    }


def interview_source_hash(source):
    return _digest(source)


@transaction.atomic
def memory_interview_source(trip, *, revision, memory_ref):
    """The targeted L3 input, with event/context membership kept separate."""
    stamp = trips.revision_in_force(trip, expected_revision=revision)
    try:
        ref = Ref.parse(memory_ref)
    except ValueError:
        raise JobFailure("invalid_contract") from None
    outcome = resolve(trip.pk, ref, revision=revision)
    memory = outcome.record
    if (
        ref.kind != "memory"
        or not outcome.ok
        or not isinstance(memory, Memory)
        or memory.revision_id != stamp.pk
        or str(ref) != memory_ref
    ):
        raise JobFailure("invalid_contract")
    source = initial_interview_source(trip, revision=revision)
    events = set(memory.event_asset_ids)
    contexts = set(memory.context_asset_ids)
    photos = {photo["asset_id"] for photo in source["photos"]}
    if events & contexts or not (events | contexts) <= photos:
        raise JobFailure("invalid_contract")
    topics = set(memory.topic_refs)
    if not topics <= {topic["topic_ref"] for topic in source["topics"]}:
        raise JobFailure("invalid_contract")
    linked_claims = {str(refs.claim_ref(row)) for row in memory.claims.all()}
    source["topics"] = [topic for topic in source["topics"] if topic["topic_ref"] in topics]
    source["photos"] = [
        photo for photo in source["photos"] if photo["asset_id"] in events | contexts
    ]
    source["known_claims"] = [
        row
        for row in source["known_claims"]
        if row["scope_ref"] in {memory_ref, *events} or row["claim_ref"] in linked_claims
    ]
    source["available_requests"] = [
        row for row in source["available_requests"] if row["scope_ref"] in {memory_ref, *events}
    ]
    source["memory"] = {
        "ref": memory_ref,
        "summary": memory.summary,
        "event_asset_ids": sorted(events),
        "context_asset_ids": sorted(contexts),
        "original_answer_refs": memory.original_answer_refs,
        "visual_constraints": memory.visual_constraints,
    }
    return source


@transaction.atomic
def editorial_source(trip, *, revision):
    """Complete current L1/L2 corpus and L3/L4 knowledge, without inactive facts."""
    stamp = trips.revision_in_force(trip, expected_revision=revision)
    active = {
        f"asset:{row.pk}" for row in assets.active_assets_for_revision(trip, revision=revision)
    }
    accepted = set(
        PhotoAnalysis.objects.filter(trip=trip, revision=stamp).values_list("asset_ref", flat=True)
    )
    if not active or active != accepted:
        raise conflict(
            "The photo corpus is incomplete.",
            {
                "missing_asset_refs": sorted(active - accepted),
                "unexpected_asset_refs": sorted(accepted - active),
            },
        )
    try:
        corpus = assemble(trip, revision=revision)
    except JobFailure:
        raise conflict("The accepted photo descriptions are inconsistent.") from None
    snapshot = TopicSnapshot.objects.filter(trip=trip, revision=stamp).first()
    if snapshot is None or snapshot.corpus_hash != corpus.digest:
        raise conflict("Thematic grouping does not match the current photo corpus.")
    public = public_topics(trip)
    if not public["coverage"]["ready"] or set(snapshot.asset_refs) != active:
        raise conflict("Thematic coverage is incomplete.")
    claims, excluded, retracted = editorial_claims(trip, revision=revision)
    return {
        "photo_descriptions": list(corpus.photos),
        "topics": public["topics"],
        "relations": [
            {
                "relation_id": str(row.pk),
                "kind": row.kind,
                "left_ref": row.left_ref,
                "right_ref": row.right_ref,
                "source_refs": row.source_refs,
                "description": row.description,
            }
            for row in Relation.objects.filter(trip=trip, revision=stamp, active=True).order_by(
                "pk"
            )
        ],
        "claims": claims,
        "memories": services.extraction_memories(trip, revision=revision),
        "excluded_refs": excluded,
        "retracted_claim_sources": retracted,
        "corpus_hash": corpus.digest,
        "topic_snapshot_id": str(snapshot.pk),
    }


@transaction.atomic
def editorial_claims(trip, *, revision):
    """Current-revision claims independent of the historical photo corpus."""
    stamp = trips.revision_in_force(trip, expected_revision=revision)
    claims = []
    excluded = []
    retracted = []
    for row in Claim.objects.filter(trip=trip, revision=stamp).order_by("pk"):
        ref = str(refs.claim_ref(row))
        if row.status == Claim.Status.RETRACTED:
            excluded.append(ref)
            retracted.append({"claim_ref": ref, "source_refs": row.source_refs})
            continue
        claims.append(
            {
                "claim_ref": ref,
                "subject_ref": row.subject_ref,
                "scope_ref": row.scope_ref,
                "predicate": row.predicate,
                "value": row.value,
                "status": row.status,
                "source_refs": row.source_refs,
                "excerpt": row.excerpt,
                "supersedes_ref": f"claim:{row.supersedes_id}" if row.supersedes_id else None,
            }
        )
    return claims, excluded, retracted
