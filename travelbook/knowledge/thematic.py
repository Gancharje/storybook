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
from travelbook.core.refs import LocalIds, Ref
from travelbook.gateway.prompts import build_prompt
from travelbook.gateway.services import accepted_provenance
from travelbook.jobs.interface import JobFailure
from travelbook.knowledge import refs, services
from travelbook.knowledge.models import (
    ObjectCandidate,
    Observation,
    PhotoAnalysis,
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
    analyses = list(
        PhotoAnalysis.objects.filter(trip=trip, revision=stamp).order_by("asset_ref")
    )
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
            owners[item["object_ref"]] = photo["asset_id"]
        for item in photo["observations"]:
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
            (ref in asset_ids or ref.startswith("observation:"))
            and source_photo(ref) in allowed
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
            or not set(payload["asset_ids"]) <= {
                source_photo(ref) for ref in item["source_refs"]
            }
        ):
            found.append(Problem(path, "scope", "V06 must cite its own topic and source photos"))
    return found


@transaction.atomic
def accept(trip, *, revision, corpus, answer, job):
    """Canonicalize local topics and persist the accepted snapshot atomically."""
    stamp = trips.revision_in_force(trip, expected_revision=revision)
    if assemble(trip, revision=revision).digest != corpus.digest:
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
