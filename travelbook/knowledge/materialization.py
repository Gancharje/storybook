"""Strict materialization predicates for the knowledge owner.

The wire schema describes requests, not evidence that the depicted fact is
true. No natural-language interpretation or default unit, period, permission,
relation or ordering is performed here. Explicit host-verified structured
evidence can substantiate fields that the request already expresses. Missing
contract fields (notably numeric I04/I09 periods and identity consent) remain
unavailable. The editorial graph is the existing currentness/correction
projection, not another semantic layer.
"""

from __future__ import annotations

import hashlib
import json
import re
from uuid import UUID

from travelbook.catalog import capabilities, lifecycle, verified
from travelbook.catalog.corpus import payload_refs
from travelbook.core.errors import ApiError, unprocessable
from travelbook.core.refs import RESERVED, Ref, resolve
from travelbook.knowledge import services
from travelbook.knowledge.models import (
    Certainty,
    Claim,
    ObjectCandidate,
    Observation,
    PhotoAnalysis,
)
from travelbook.trips import services as trips

_graph_reader = None
_SHA = re.compile(r"[0-9a-f]{64}")
_HEX_COLOUR = re.compile(r"#[0-9a-fA-F]{6}")


def register_graph_reader(read):
    global _graph_reader
    if _graph_reader is not None and _graph_reader is not read:
        raise RuntimeError("The materialization graph owner is already registered.")
    _graph_reader = read


def _unavailable(message):
    raise unprocessable("component_unavailable", message)


def _require(condition, message):
    if not condition:
        _unavailable(message)


def _hash(value):
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _ref(value):
    try:
        ref = Ref.parse(value)
        if ref in RESERVED:
            return str(ref)
        return str(Ref(ref.kind, str(UUID(ref.id))))
    except (ValueError, TypeError):
        _unavailable("Materialization requires persisted references, not placeholders.")


def _artifact_digest(data):
    _require(isinstance(data, bytes), "Actual image bytes are required.")
    return hashlib.sha256(data).hexdigest()


def _request_refs(request):
    return [
        request.subject_ref,
        request.scope_ref,
        *request.source_refs,
        *request.dependencies,
        *payload_refs(request.payload),
    ]


def _specification(request):
    return {
        name: getattr(request, name)
        for name in (
            "type",
            "role",
            "subject_ref",
            "scope_ref",
            "source_refs",
            "payload",
            "description",
            "visual_constraints",
            "priority",
        )
    }


class _Evidence:
    def __init__(self, trip, request, graph, ancestors):
        self.trip = trip
        self.request = request
        self.revision = trip.current_revision
        self.graph = graph
        self.rows = graph["rows"]
        self.issues = graph["issues"]
        self.manifest = graph["kept"]["evidence_manifest"]
        self.current = graph["current_evidence"]
        self.by_target = {}
        for key, edge in sorted(self.manifest.items()):
            if key in self.current:
                self.by_target.setdefault(edge["target_ref"], []).append(edge)
        self.root = f"request:{request.pk}"
        self.hashes = {}
        self.visiting = {self.root}
        self.ancestors = ancestors | {self.root}
        self.proofs = []

    def record(self, value):
        ident = _ref(value)
        result = resolve(self.trip.pk, Ref.parse(ident), revision=self.revision)
        _require(result.ok, "A materialization reference is unavailable.")
        return result.record

    def edges(self, target):
        return self.by_target.get(target, [])

    def _production(self, ident, *, allowed_types=None):
        ref = Ref.parse(ident)

        def authenticate(request, origin, data, *, local=False):
            return checked_hashes(
                self.trip,
                request,
                origin,
                data=data,
                graph=self.graph,
                ancestors=self.ancestors,
                local=local,
            )

        return lifecycle.current_production(
            self.trip, ref.kind, ref.id, authenticate, allowed_types=allowed_types
        )

    def visit(self, value):
        ident = _ref(value)
        if Ref.parse(ident) in RESERVED:
            return
        _require(
            ident not in self.visiting, "Materialization evidence contains a dependency cycle."
        )
        if ident in self.hashes:
            return
        record = self.record(ident)
        self.visiting.add(ident)
        row = self.rows.get(ident)
        kind = Ref.parse(ident).kind
        if kind in ("request", "component"):
            request, production = self._production(ident)
            row = {"request": _specification(request), "production": production}
            dependencies = _request_refs(request)
        elif row is not None:
            _require(ident not in self.issues, "A required evidence record is no longer current.")
            dependencies = list(row["_requires"])
            if isinstance(record, Claim):
                _require(
                    record.status in (Claim.Status.USER_CONFIRMED, Claim.Status.OBSERVED)
                    and services._same_value(row["value"], record.value),
                    "A claim is uncertain or its original value was corrected.",
                )
                if record.scope_ref.startswith("memory:"):
                    _require(
                        self.factual_member(record.subject_ref, record.scope_ref)
                        and all(
                            self.factual_member(source, record.scope_ref)
                            for source in record.source_refs
                        )
                        and all(
                            self.factual_member(edge["source_ref"], record.scope_ref)
                            for edge in self.edges(ident)
                        ),
                        "Context photographs cannot substantiate episode-specific claims.",
                    )
            if isinstance(record, (ObjectCandidate, Observation)):
                _require(record.certainty == Certainty.VISIBLE, "The visual evidence is uncertain.")
            if kind == "asset":
                _require(
                    trips.verified_original(self.trip, Ref.parse(ident).id) is not None,
                    "The original photo is missing or its bytes differ.",
                )
                # The accepted analysis has an intentional back-reference to
                # its photo, not a user-authored dependency cycle. Bind it
                # inside the photo hash; analysis is not a wire ref kind.
                analyses = [self.rows[ref] for ref in dependencies if ref.startswith("analysis:")]
                dependencies = [ref for ref in dependencies if not ref.startswith("analysis:")]
                row = {"photo": row, "accepted_analyses": analyses}
        elif kind == "unit":
            # The editorial resolver has already checked the current plan.
            row = record.document
            dependencies = [row["scope_ref"], *row["source_refs"]]
        else:
            _unavailable("This evidence kind has no current materialization projection.")
        edges = self.edges(ident)
        for source in [*dependencies, *(edge["source_ref"] for edge in edges)]:
            # A memory's explicit membership and a claim/answer's scope
            # can be reciprocal. They bind both rows, but are not an
            # invented production-dependency cycle.
            if _ref(source) in self.visiting and self.reciprocal_memory(ident, _ref(source)):
                continue
            self.visit(source)
        self.hashes[ident] = _hash({"row": row, "evidence": edges})
        self.visiting.remove(ident)

    def proof(self, target, kind, expected, *, source_refs=None, selector=None):
        """Read an explicit host-verified structured original, never a model label.

        Different current assertions of the same selected fact are ambiguous.
        Existing Evidence.original_data is the typed evidence carrier, not an
        extension of the frozen request schema. No API accepts these from a
        model as verified facts.
        """
        candidates = []
        for edge in self.edges(target):
            data = edge["original_data"]
            if (
                edge["status"] == "verified"
                and edge["provenance"].get("producer") == "host"
                and isinstance(data, dict)
                and data.get("kind") == kind
                and (selector is None or all(data.get(k) == v for k, v in selector.items()))
            ):
                candidates.append(edge)
        _require(candidates, "Required structured verification is unavailable.")
        for edge in candidates:
            _require(
                source_refs is None or edge["source_ref"] in source_refs,
                "The verification is not from the cited evidence.",
            )
            _require(
                _hash(edge["original_data"]) == _hash(expected),
                "The verified evidence does not match the requested fact.",
            )
            self.visit(edge["source_ref"])
            self.proofs.append(edge)

    def reciprocal_memory(self, left, right):
        memory, member = (left, right) if left.startswith("memory:") else (right, left)
        if not memory.startswith("memory:") or not member.startswith(("claim:", "answer:")):
            return False
        held = self.rows.get(memory, {})
        linked = self.rows.get(member, {})
        return member in {
            *held.get("claim_refs", []),
            *held.get("original_answer_refs", []),
        } and memory in (
            linked.get("scope_ref"),
            linked.get("subject_ref"),
            linked.get("memory_ref"),
        )

    def scope_member(self, subject, scope):
        if subject == scope or Ref.parse(scope) in RESERVED:
            return True
        row = self.rows.get(scope, {})
        member = self.rows.get(subject, {})
        if scope in (member.get("scope_ref"), member.get("topic_ref"), member.get("memory_ref")):
            return True
        if scope.startswith("topic:"):
            assets = {
                *row.get("asset_refs", []),
                *(item["asset_ref"] for item in row.get("memberships", [])),
            }
            if subject in assets or subject in row.get("object_refs", []):
                return True
            if member.get("asset_ref") in assets or scope in member.get("topic_refs", []):
                return True
            # A freely submitted story may acquire a factual scope through
            # its explicit memory association, never from mere proximity.
            if subject.startswith("answer:"):
                return any(
                    ident.startswith("memory:")
                    and ident not in self.issues
                    and scope in memory.get("topic_refs", [])
                    and subject in memory.get("original_answer_refs", [])
                    for ident, memory in self.rows.items()
                )
            return False
        if scope.startswith("memory:"):
            return subject in {
                *row.get("event_asset_ids", []),
                *row.get("context_asset_ids", []),
                *row.get("claim_refs", []),
                *row.get("original_answer_refs", []),
            }
        if scope.startswith("asset:"):
            return scope in (
                member.get("asset_ref"),
                member.get("hero_ref"),
                member.get("context_ref"),
            )
        return False

    def factual_member(self, subject, scope, seen=frozenset()):
        """Memory context is illustrative, including its derived details.

        Re-check nested claims rather than letting a claim's own scope label
        launder a contextual photo into evidence of the event.
        """
        if not scope.startswith("memory:"):
            return self.scope_member(subject, scope)
        subject = _ref(subject)
        if subject == scope:
            return True
        if subject in seen:
            return False
        memory = self.rows.get(scope, {})
        member = self.rows.get(subject, {})
        events = set(memory.get("event_asset_ids", []))
        if subject.startswith("asset:"):
            return subject in events
        if subject.startswith(("object:", "observation:")):
            return member.get("asset_ref") in events
        if subject.startswith("claim:"):
            if not self.scope_member(subject, scope):
                return False
            sources = [
                *member.get("source_refs", []),
                *(edge["source_ref"] for edge in self.edges(subject)),
            ]
            return bool(sources) and all(
                self.factual_member(source, scope, seen | {subject}) for source in sources
            )
        if subject.startswith("answer:"):
            if member.get("context_ref") and not member.get("original_text"):
                return False
            return subject in memory.get("original_answer_refs", []) or (
                self.scope_member(subject, scope) and bool(member.get("original_text"))
            )
        return False

    def claim(self, ident, *, predicate=None, multiple_subjects=False, confirmed=False):
        ident = _ref(ident)
        self.visit(ident)
        record = self.record(ident)
        _require(isinstance(record, Claim), "A typed claim is required.")
        _require(
            record.scope_ref == self.request.scope_ref
            and (
                record.subject_ref == self.request.subject_ref
                or (
                    multiple_subjects
                    and self.request.subject_ref == self.request.scope_ref
                    and self.factual_member(record.subject_ref, record.scope_ref)
                )
            ),
            "The claim's subject or scope is incompatible with the request.",
        )
        _require(predicate is None or record.predicate == predicate, "The claim predicate differs.")
        _require(
            all(self.factual_member(source, record.scope_ref) for source in record.source_refs),
            "The claim's sources are outside its scope.",
        )
        if confirmed:
            _require(
                record.status == Claim.Status.USER_CONFIRMED,
                "An explicit confirmed claim is required.",
            )
        return record

    def value(self, record, value):
        _require(
            services._same_value(record.value, value),
            "The requested value differs from its claim.",
        )

    def asset(self, ident):
        self.visit(ident)
        record = self.record(ident)
        _require(
            Ref.parse(ident).kind == "asset" and record is not None,
            "A real original asset is required.",
        )
        _require(
            self.scope_member(ident, self.request.scope_ref),
            "The asset is not in the request scope.",
        )
        return record

    def object(self, ident, asset=None):
        self.visit(ident)
        record = self.record(ident)
        _require(isinstance(record, ObjectCandidate), "A visible object is required.")
        _require(asset is None or record.asset_ref == asset, "The object belongs to another photo.")
        return record

    def artifact(self, kind, facts, data, *, sources):
        # A verification must bind the actual bytes and the exact factual
        # source identity. A bbox or a nonempty alpha channel is not a mask
        # verification. No file path or caller assertion can substitute.
        candidates = [
            edge["original_data"]
            for edge in self.edges(self.root)
            if edge["status"] == "verified"
            and edge["provenance"].get("producer") == "host"
            and isinstance(edge["original_data"], dict)
            and edge["original_data"].get("kind") == kind
        ]
        _require(candidates, "The actual artifact has no verified source-bound evidence.")
        digest = candidates[0].get("content_hash")
        _require(isinstance(digest, str) and _SHA.fullmatch(digest), "Invalid artifact digest.")
        self.proof(
            self.root,
            kind,
            {"kind": kind, **facts, "content_hash": digest},
            source_refs=sources,
        )
        if data is not None:
            _require(
                _artifact_digest(data) == digest, "Actual bytes differ from the verified artifact."
            )

    def visual(self, origin, data, *, local=False):
        request, payload = self.request, self.request.payload
        kind = request.type
        if kind in ("V01", "V02", "V07", "V10", "V12"):
            photo = payload["asset_id"]
            original = self.asset(photo)
            obj = payload.get("object_ref")
            if obj:
                candidate = self.object(obj, photo)
                _require(
                    request.subject_ref in (obj, photo), "The photo does not depict the subject."
                )
                if kind == "V02" or (kind == "V10" and not local):
                    _require(candidate.bbox_xmin is not None, "The object has no confirmed anchor.")
            else:
                _require(request.subject_ref == photo, "The photo does not depict the subject.")
            if local:
                # The separate downstream verifier owns transformation proof.
                # This path still authenticates exact semantic inputs, never
                # grants a generic host artifact assertion. V12's original
                # rights remain semantic evidence, not output verification.
                if kind == "V12":
                    self.artifact(
                        "verified_artifact",
                        {"asset_ref": photo, "object_ref": obj, "rights_confirmed": True},
                        None,
                        sources={photo},
                    )
                return
            if origin == "photo_crop" and kind in ("V01", "V07", "V12"):
                _require(
                    photo not in self.graph["protected"],
                    "A protected photo cannot be replaced by an unapproved crop.",
                )
            if kind == "V02":
                self.artifact(
                    "verified_cutout",
                    {"asset_ref": photo, "object_ref": obj},
                    data,
                    sources={photo},
                )
            elif kind == "V10" or (origin == "photo_crop" and kind != "V12"):
                self.artifact(
                    "verified_crop",
                    {"asset_ref": photo, "object_ref": obj},
                    data,
                    sources={photo},
                )
            elif kind == "V12":
                self.artifact(
                    "verified_artifact",
                    {"asset_ref": photo, "object_ref": obj, "rights_confirmed": True},
                    data,
                    sources={photo},
                )
            elif data is not None:
                _require(
                    _artifact_digest(data) == original.content_hash,
                    "The documentary output must be the same original photo.",
                )
        elif kind in ("V03", "V04"):
            _require(payload["subject_ref"] == request.subject_ref, "The visual subject differs.")
            obj = self.object(request.subject_ref)
            _require(
                self.scope_member(obj.asset_ref, request.scope_ref), "The object is out of scope."
            )
            references = payload["reference_asset_ids"]
            _require(
                (references and all(ref == obj.asset_ref for ref in references))
                or (kind == "V03" and not references and payload["description"] == obj.label),
                "The illustration lacks a source of this exact object.",
            )
            for ref in references:
                self.asset(ref)
            self.proof(
                self.root,
                "verified_illustration",
                {
                    "kind": "verified_illustration",
                    "payload": payload,
                    "description": request.description,
                    "visual_constraints": request.visual_constraints,
                    "allowed_representation": request.allowed_representation,
                },
                source_refs=set(request.source_refs),
            )
        elif kind == "V05":
            _unavailable(
                "The frozen payload cannot establish face consent or an approved silhouette."
            )
        elif kind == "V06":
            _require(
                payload["topic_ref"] == request.subject_ref == request.scope_ref,
                "The montage topic does not match the scope.",
            )
            for ref in payload["asset_ids"]:
                self.asset(ref)
            _require(
                origin == "photo_crop", "An interpretive header has no verified production input."
            )
            if local:
                return
            self.artifact(
                "verified_montage",
                {"asset_ids": payload["asset_ids"]},
                data,
                sources=set(payload["asset_ids"]),
            )
        elif kind in ("V08", "V09"):
            memory = payload["memory_ref"]
            _require(
                memory == request.subject_ref == request.scope_ref, "The episode scope differs."
            )
            row = self.rows[memory]
            actions = (
                payload["action_claim_refs"]
                if kind == "V09"
                else [ref for ref in request.source_refs if ref.startswith("claim:")]
            )
            _require(actions and set(actions) <= set(row["claim_refs"]), "No confirmed actions.")
            for ref in actions:
                self.claim(ref, predicate="action", multiple_subjects=True, confirmed=True)
            _require(
                kind != "V08" or payload["constraints"] == row["visual_constraints"],
                "The episode constraints differ from the evidence.",
            )
            # No invented appearance, dialogue or event can be authorized by
            # the description alone. The producer must supply a verified brief.
            self.proof(
                self.root,
                "verified_scene",
                {
                    "kind": "verified_scene",
                    "payload": payload,
                    "description": request.description,
                    "visual_constraints": request.visual_constraints,
                    "allowed_representation": request.allowed_representation,
                },
                source_refs=set(request.source_refs),
            )
        elif kind == "V11":
            self.schematic()
        else:
            _unavailable("No visual evidence predicate is available.")

    def schematic_nodes(self):
        payload = self.request.payload
        nodes = {}
        for node in payload["nodes"]:
            _require(node["id"] not in nodes, "Schematic node IDs must be unique.")
            places = []
            for source in node["source_refs"]:
                if source.startswith("claim:"):
                    claim = self.claim(source, multiple_subjects=True, confirmed=True)
                    if claim.predicate == "place" and services._same_value(
                        claim.value, node["label"]
                    ):
                        places.append((source, claim.subject_ref))
            _require(len(places) == 1, "The schematic node is not a confirmed place.")
            nodes[node["id"]] = places[0]
        _require(len(set(nodes.values())) == len(nodes), "Schematic places must be distinct.")
        return nodes

    def schematic(self):
        payload = self.request.payload
        nodes = self.schematic_nodes()
        _require(payload["edges"], "No confirmed schematic relations.")
        seen = set()
        for edge in payload["edges"]:
            key = (edge["a"], edge["b"], edge["relation"])
            _require(key not in seen, "Duplicate schematic relation.")
            seen.add(key)
            a, b = edge["a"], edge["b"]
            _require(a in nodes and b in nodes and a != b, "Invalid schematic endpoints.")
            left, right = nodes[a], nodes[b]
            # Existing current L2 relations are typed. A free route description
            # is not one. Alternatively a host verified an explicit schematic
            # relation between the two confirmed place claims.
            links = [
                link
                for link in self.graph["kept"]["links"]
                if link["_issue"] is None
                and link["left_ref"] == left[1]
                and link["right_ref"] == right[1]
                and link["kind"] == edge["relation"]
                and set(link["source_refs"]) == set(edge["source_refs"])
            ]
            if links:
                for link in links:
                    for ref in link["source_refs"]:
                        self.visit(ref)
                    self.proofs.append(link)
            else:
                self.proof(
                    self.root,
                    "schematic_relation",
                    {
                        "kind": "schematic_relation",
                        "a": left[0],
                        "b": right[0],
                        "relation": edge["relation"],
                    },
                    selector={"a": left[0], "b": right[0]},
                    source_refs=set(edge["source_refs"]),
                )

    def infographic(self, data, *, local=False):
        request, payload = self.request, self.request.payload
        kind = request.type
        if kind == "I01":
            claim = self.claim(payload["claim_ref"], predicate="rating", confirmed=True)
            value = payload["numeric_value"]
            if value is None:
                self.value(claim, payload["label"])
                _require(
                    all(payload[key] is None for key in ("scale_min", "scale_max", "unit")),
                    "A qualitative rating must not invent a numeric scale.",
                )
            else:
                self.value(claim, value)
                low, high, unit = payload["scale_min"], payload["scale_max"], payload["unit"]
                _require(
                    low is not None
                    and high is not None
                    and low < high
                    and low <= value <= high
                    and isinstance(unit, str)
                    and unit.strip(),
                    "The exact confirmed scale and unit are required.",
                )
                self.proof(
                    payload["claim_ref"],
                    "rating",
                    {
                        "kind": "rating",
                        "predicate": claim.predicate,
                        "value": claim.value,
                        "label": payload["label"],
                        "scale_min": low,
                        "scale_max": high,
                        "unit": unit,
                    },
                    source_refs=set(claim.source_refs),
                )
        elif kind == "I02":
            claim = self.claim(payload["claim_ref"], predicate="sensory", confirmed=True)
            # The existing spicy marker is the only vetted mapping here.
            _require(
                payload["icon_key"] == "spicy" and claim.value == "some_dishes_too_spicy",
                "There is no vetted icon for this confirmed predicate and value.",
            )
            self.proof(
                payload["claim_ref"],
                "pictogram",
                {
                    "kind": "pictogram",
                    "predicate": claim.predicate,
                    "value": claim.value,
                    "icon_key": payload["icon_key"],
                    "label": payload["label"],
                },
                source_refs=set(claim.source_refs),
            )
        elif kind == "I03":
            claim = self.claim(payload["claim_ref"], confirmed=True)
            _require(
                claim.predicate in ("favorite", "favorite_dish")
                and (claim.value is True or claim.value == "yes"),
                "A favorite requires an explicit preference, not photo selection.",
            )
            self.proof(
                payload["claim_ref"],
                "favorite",
                {
                    "kind": "favorite",
                    "predicate": claim.predicate,
                    "value": claim.value,
                    "label": payload["label"],
                },
                source_refs=set(claim.source_refs),
            )
        elif kind == "I04":
            _unavailable("The frozen numeric payload does not express a measurement period.")
        elif kind == "I05":
            _require(payload["subject_ref"] == request.subject_ref, "The callout subject differs.")
            obj = self.object(request.subject_ref)
            _require(obj.bbox_xmin is not None, "The callout has no anchored detail.")
            claim = self.claim(payload["claim_ref"])
            _require(claim.predicate in ("detail", "attribute"), "A detail claim is required.")
            self.value(claim, payload["text"])
        elif kind == "I06":
            for asset in payload["asset_ids"]:
                self.asset(asset)
            if local:
                # Local verification independently recomputes swatches from
                # these exact originals. No previously produced artifact or
                # minted semantic Evidence is required by this narrow path.
                _require(
                    len(set(payload["asset_ids"])) == len(payload["asset_ids"]),
                    "Palette originals must be distinct.",
                )
                return
            candidates = [
                edge["original_data"]
                for edge in self.edges(self.root)
                if edge["status"] == "verified"
                and edge["provenance"].get("producer") == "host"
                and isinstance(edge["original_data"], dict)
                and edge["original_data"].get("kind") == "measured_palette"
            ]
            _require(candidates, "Measured swatches are unavailable.")
            swatches = candidates[0].get("swatches")
            _require(
                isinstance(swatches, list)
                and len(swatches) == payload["count"]
                and all(isinstance(s, str) and _HEX_COLOUR.fullmatch(s) for s in swatches),
                "Measured swatches do not satisfy the palette request.",
            )
            self.artifact(
                "measured_palette",
                {"asset_ids": payload["asset_ids"], "swatches": swatches},
                data,
                sources=set(payload["asset_ids"]),
            )
        elif kind == "I07":
            self.measurements()
        elif kind == "I08":
            steps = payload["steps"]
            labels = [step["label"] for step in steps]
            _require(
                len(set(labels)) == len(labels)
                and len({step["claim_ref"] for step in steps}) == len(steps),
                "Process steps must be distinct confirmed actions.",
            )
            for step in steps:
                claim = self.claim(step["claim_ref"], predicate="action", confirmed=True)
                self.value(claim, step["label"])
            ordered = []
            for source in request.source_refs:
                if source.startswith("claim:"):
                    claim = self.claim(source, confirmed=True)
                    if claim.predicate == "process_steps":
                        ordered.append(claim.value)
            _require(
                ordered and all(services._same_value(value, labels) for value in ordered),
                "The ordering of the process is not confirmed.",
            )
        elif kind == "I09":
            if payload["unit"] is not None or any(
                type(entry["value"]) in (int, float) for entry in payload["items"]
            ):
                _unavailable("The frozen numeric comparison does not express a measurement period.")
            subjects = set()
            for entry in payload["items"]:
                claim = self.claim(
                    entry["claim_ref"], predicate=payload["basis"], multiple_subjects=True
                )
                self.value(claim, entry["value"])
                _require(claim.subject_ref not in subjects, "Comparison subjects must be distinct.")
                subjects.add(claim.subject_ref)
                self.proof(
                    entry["claim_ref"],
                    "comparison",
                    {
                        "kind": "comparison",
                        "predicate": claim.predicate,
                        "value": claim.value,
                        "label": entry["label"],
                        "basis": payload["basis"],
                        "unit": None,
                    },
                    source_refs=set(claim.source_refs),
                )

    def measurements(self):
        payload = self.request.payload
        predicates, bases, seen = set(), set(), set()
        _require(
            payload["unit"].strip() and payload["period"].strip(), "Unit and period are required."
        )
        for entry in payload["items"]:
            ident = entry["claim_ref"]
            _require(ident not in seen, "A chart cannot count the same claim twice.")
            seen.add(ident)
            claim = self.claim(ident, multiple_subjects=True)
            self.value(claim, entry["value"])
            predicates.add(claim.predicate)
            candidates = [
                edge["original_data"]
                for edge in self.edges(ident)
                if edge["status"] == "verified"
                and edge["provenance"].get("producer") == "host"
                and isinstance(edge["original_data"], dict)
                and edge["original_data"].get("kind") == "measurement"
            ]
            _require(candidates, "No verified unit, period and basis for this measurement.")
            basis = candidates[0].get("basis")
            _require(isinstance(basis, str) and basis.strip(), "A comparison basis is required.")
            bases.add(basis)
            self.proof(
                ident,
                "measurement",
                {
                    "kind": "measurement",
                    "predicate": claim.predicate,
                    "value": claim.value,
                    "label": entry["label"],
                    "unit": payload["unit"],
                    "period": payload["period"],
                    "basis": basis,
                },
                source_refs=set(claim.source_refs),
            )
        _require(
            len(predicates) == len(bases) == 1, "Measurements lack a common predicate and basis."
        )
        return {"predicate": next(iter(predicates)), "basis": next(iter(bases))}

    def finish(self):
        # Every current request evidence edge (including verification) binds
        # the identity, even when it is not one of the payload's direct refs.
        edges = self.edges(self.root)
        for edge in edges:
            self.visit(edge["source_ref"])
        if edges or self.proofs:
            _require(self.hashes, "Materialization has no source evidence.")
            anchor = _ref(self.request.subject_ref)
            if anchor not in self.hashes:
                anchor = min(self.hashes)
            self.hashes[anchor] = _hash(
                {
                    "source": self.hashes[anchor],
                    "request_evidence": edges,
                    "predicate_proofs": self.proofs,
                }
            )
        return dict(sorted(self.hashes.items()))


def _checked_evidence(trip, request, origin, *, graph=None, ancestors=frozenset()):
    """Authenticate the common evidence closure before type-specific checks."""
    _require(_graph_reader is not None, "The currentness graph is unavailable.")
    _require(
        request.status != "excluded" and request.activation is None,
        "An excluded or conditional request is not materializable.",
    )
    _require(capabilities.allows_origin(request.type, origin), "The origin is not permitted.")
    _require(not request.type.startswith("D"), "Decorations are owned by the template.")
    revision = trip.current_revision
    _require(
        not services.request_problems(
            trip,
            revision,
            _specification(request),
            producer=request.producer,
            dependencies=tuple(request.dependencies),
            draft=False,
        ),
        "The persisted request does not satisfy its evidence contract.",
    )
    _require(
        f"request:{request.pk}" not in ancestors,
        "Materialization evidence contains a production dependency cycle.",
    )
    if graph is None:
        graph = _graph_reader(trip)
    evidence = _Evidence(trip, request, graph, ancestors)
    issue = graph["issues"].get(evidence.root)
    _require(
        issue is None or issue == "unresolved_dependency",
        "The request is no longer current.",
    )
    if request.type == "V01":
        analysis = PhotoAnalysis.objects.filter(photo_request=request).first()
        if analysis is not None:
            _require(
                graph["kept"]["accepted"].get(analysis.asset_ref) == str(analysis.pk),
                "The photo request belongs to a superseded analysis.",
            )
    if request.producer == "L5":
        _require(request.type.startswith("T"), "L5 materialization is restricted to literary text.")
        # The existing editorial owner checks the exact accepted manuscript,
        # quotation, current plan and clear review; a standalone L5 row is
        # not enough. Nothing here changes the review or corpus eligibility.
        _require(
            resolve(trip.pk, Ref.parse(evidence.root), revision=revision).ok,
            "The L5 manuscript is not review-eligible.",
        )
    for ref in _request_refs(request):
        evidence.visit(ref)
    if request.producer != "L5":
        # Photos may illustrate a memory without proving any of its facts.
        # Claim validation above always uses the factual relation, even
        # when the request is a visual scene.
        member = (
            evidence.scope_member
            if request.type.startswith("V") or request.type == "I06"
            else evidence.factual_member
        )
        _require(
            member(request.subject_ref, request.scope_ref)
            and all(member(ref, request.scope_ref) for ref in request.source_refs),
            "The request subject or its cited sources are outside the factual scope.",
        )
    return evidence


def checked_hashes(
    trip, request, origin, *, data=None, graph=None, ancestors=frozenset(), local=False
):
    """Authenticate canonical evidence and its transitive content under the trip fence."""
    evidence = _checked_evidence(trip, request, origin, graph=graph, ancestors=ancestors)
    if request.type.startswith("V"):
        evidence.visual(origin, data, local=local)
    elif request.type.startswith("I"):
        evidence.infographic(data, local=local)
    elif request.type.startswith("T"):
        _require(
            evidence.hashes and not services.catalog.text_problems(request.payload["text"]),
            "The text has no eligible source or is not storable.",
        )
    else:
        _unavailable("There is no evidence predicate for this type.")
    return evidence.finish()


def graphics_preparation_requirements(trip, request, *, displayed=None):
    """I04–I09 semantic snapshot; never certifies newly rendered bytes.

    The displayed placement is supplied by the trusted layout caller, not
    by a wire request. Recover the actual current photographic production
    under the same evidence fence before accepting its placement identity.
    """
    _require(
        request.type in ("I04", "I05", "I06", "I07", "I08", "I09", "V11"),
        "Not a local infographic or schematic.",
    )
    _require(
        request.status in ("approved", "queued", "failed", "ready"),
        "Graphic request is not approved.",
    )
    _require(_graph_reader is not None, "The currentness graph is unavailable.")
    graph = _graph_reader(trip)
    facts = {}
    if request.type == "V11":
        # A failed relation must not authorize a map. Authenticate the
        # places separately to return only factual textual place names.
        evidence = _checked_evidence(trip, request, "diagram", graph=graph)
        evidence.schematic_nodes()
        facts["place_names"] = [node["label"] for node in request.payload["nodes"]]
        try:
            evidence.schematic()
        except ApiError as error:
            if error.code != "component_unavailable":
                raise
            facts["supported"] = False
        else:
            facts["supported"] = True
        hashes = evidence.finish()
    else:
        hashes = checked_hashes(trip, request, "diagram", graph=graph, local=request.type == "I06")
        evidence = _Evidence(trip, request, graph, frozenset())
    if request.type == "I07":
        facts = evidence.measurements()
    elif request.type == "I05":
        _require(
            isinstance(displayed, dict)
            and set(displayed)
            == {"component_ref", "cache_key", "content_hash", "rect_um", "clip_um"},
            "The actual displayed placement is required.",
        )
        ident = _ref(displayed["component_ref"])
        _require(Ref.parse(ident).kind == "component", "A displayed component is required.")
        obj = evidence.object(request.subject_ref)
        photo, production = evidence._production(ident, allowed_types=("V01", "V07", "V10"))
        _require(
            photo.type in ("V01", "V07", "V10")
            and photo.subject_ref in (obj.asset_ref, request.subject_ref)
            and photo.scope_ref in (obj.asset_ref, request.scope_ref)
            and evidence.factual_member(obj.asset_ref, request.scope_ref),
            "The displayed photo is not the same subject and scope.",
        )
        _require(
            production["cache_key"] == displayed["cache_key"]
            and production["content_hash"] == displayed["content_hash"]
            and production["production_version"].startswith("pr20-local-")
            and "verification" in production,
            "The displayed production is stale.",
        )
        manifest = production["verification"]["manifest"]
        cells = [cell for cell in manifest["cells"] if cell["source_ref"] == obj.asset_ref]
        _require(len(cells) == 1, "The displayed source transformation is unavailable.")
        cell = cells[0]
        facts["anchor"] = {
            "subject_ref": request.subject_ref,
            "scope_ref": request.scope_ref,
            "asset_ref": obj.asset_ref,
            "bbox": [obj.bbox_xmin, obj.bbox_ymin, obj.bbox_xmax, obj.bbox_ymax],
            "component_ref": ident,
            "cache_key": production["cache_key"],
            "content_hash": production["content_hash"],
            "source_dimensions": cell["source_dimensions"],
            "source_rectangle": cell["geometry"]["source_rectangle"],
            "destination_rectangle": cell["destination_rectangle"],
            "output_dimensions": manifest["target_pixels"],
            "orientation": cell["orientation"],
            "rect_um": displayed["rect_um"],
            "clip_um": displayed["clip_um"],
        }
        hashes[ident] = _hash({"production": production, "placement": displayed})
    elif request.type == "I09":
        facts["subjects"] = [
            evidence.claim(item["claim_ref"], multiple_subjects=True).subject_ref
            for item in request.payload["items"]
        ]
    return {
        "type": request.type,
        "payload": request.payload,
        "facts": facts,
        "evidence_hashes": hashes,
        "request_digest": _hash(
            {
                **_specification(request),
                "dependencies": request.dependencies,
                "producer": request.producer,
                "variant": request.variant,
                "spec_version": request.spec_version,
            }
        ),
    }


def artifact_preparation_requirements(
    trip, request, *, graph=None, hashes=None, require_approval=True
):
    """Read pre-existing semantic permissions, never mint production evidence.

    The legacy verified_artifact proof must authenticate the uploaded original
    itself. The separately host-verified legibility observation names the
    minimum full-frame raster dimensions at which it was inspected. Neither
    permission nor a legibility assertion is derived from the image encoder.
    """
    _require(
        request.type == "V12"
        and (not require_approval or request.status in ("approved", "queued", "failed", "ready")),
        "A real artifact requires an admitted request.",
    )
    _require(_graph_reader is not None, "The currentness graph is unavailable.")
    graph = _graph_reader(trip) if graph is None else graph
    if hashes is None:
        hashes = checked_hashes(trip, request, "document", graph=graph)
    evidence = _Evidence(trip, request, graph, frozenset())
    photo = request.payload["asset_id"]
    original = evidence.asset(photo)
    obj = request.payload["object_ref"]
    facts = {"asset_ref": photo, "object_ref": obj, "content_hash": original.content_hash}
    evidence.proof(
        evidence.root,
        "verified_artifact",
        {"kind": "verified_artifact", **facts, "rights_confirmed": True},
        source_refs={photo},
    )
    candidates = [
        edge["original_data"]
        for edge in evidence.edges(evidence.root)
        if edge["status"] == "verified"
        and edge["provenance"].get("producer") == "host"
        and isinstance(edge["original_data"], dict)
        and edge["original_data"].get("kind") == "verified_artifact_legibility"
    ]
    _require(candidates, "The artifact has no verified legibility evidence.")
    minimum = candidates[0].get("minimum_content_pixels")
    _require(
        isinstance(minimum, list)
        and len(minimum) == 2
        and all(type(n) is int and n > 0 for n in minimum)
        and minimum[0] <= original.width
        and minimum[1] <= original.height,
        "The verified artifact legibility dimensions are invalid.",
    )
    evidence.proof(
        evidence.root,
        "verified_artifact_legibility",
        {"kind": "verified_artifact_legibility", **facts, "minimum_content_pixels": minimum},
        source_refs={photo},
    )
    return {
        **facts,
        "minimum_content_pixels": tuple(minimum),
        "evidence_hash": _hash({"semantic": hashes, "permissions": evidence.proofs}),
    }


def local_preparation_requirements(
    trip, request, *, hashes=None, graph=None, require_approval=True
):
    """Server-owned semantic and geometry inputs for the downstream verifier.

    Unknown protection means preserve the full original, not infer a subject.
    No coordinates are extracted from prose. A confirmed object rectangle is
    used only for that object's current, exact original.
    """
    _require(_graph_reader is not None, "The currentness graph is unavailable.")
    _require(
        request.type in ("V01", "V02", "V06", "V07", "V10", "V12"),
        "There is no local visual production capability.",
    )
    _require(
        not require_approval or request.status in ("approved", "queued", "failed", "ready"),
        "Local production requires an approved request.",
    )
    graph = _graph_reader(trip) if graph is None else graph
    origin = "document" if request.type == "V12" else "photo_crop"
    if hashes is None:
        hashes = checked_hashes(trip, request, origin, graph=graph, local=True)
    evidence = _Evidence(trip, request, graph, frozenset())
    assets = (
        request.payload["asset_ids"] if request.type == "V06" else [request.payload["asset_id"]]
    )
    _require(
        1 <= len(assets) <= 4 and len(set(assets)) == len(assets),
        "The selected local sources exceed the production bounds.",
    )
    anchor_ref = request.payload.get("object_ref")
    bbox = None
    if anchor_ref is not None:
        candidate = evidence.object(anchor_ref, assets[0])
        if candidate.bbox_xmin is not None:
            bbox = [
                candidate.bbox_xmin,
                candidate.bbox_ymin,
                candidate.bbox_xmax,
                candidate.bbox_ymax,
            ]
    constraints = []
    for asset in assets:
        boxes = []
        # A selected/protected whole photo, prose restriction, or a protected
        # story with no spatial anchor cannot authorize a destructive crop.
        if asset in graph["protected"] or request.visual_constraints:
            boxes.append(None)
        for ref in sorted(graph["protected"]):
            if ref.startswith("asset:"):
                continue
            row = graph["rows"].get(ref, {})
            if ref.startswith("object:"):
                if row.get("asset_ref") != asset:
                    continue
                if (
                    row.get("bbox")
                    and row.get("certainty") == "visible"
                    and ref not in graph["issues"]
                ):
                    boxes.append(row["bbox"])
                else:
                    boxes.append(None)
            else:
                # No spatial coordinates for story/claim/observation protection.
                # Preserve all selected originals conservatively.
                boxes.append(None)
        constraints.append(
            {
                "fit": "contain" if request.type == "V12" else "cover",
                "protected_boxes": boxes,
                "detail_box": bbox if request.type == "V10" else None,
            }
        )
    permissions = (
        artifact_preparation_requirements(
            trip, request, graph=graph, hashes=hashes, require_approval=require_approval
        )
        if request.type == "V12"
        else None
    )
    return {
        "type": request.type,
        "origin": origin,
        "source_refs": assets,
        "anchor_ref": anchor_ref,
        "bbox": bbox,
        "constraints": constraints,
        "evidence_hashes": hashes,
        "permissions": permissions,
        "producer": request.producer,
        "request_digest": _hash(
            {
                **_specification(request),
                "request": str(request.pk),
                "trip": str(trip.pk),
                "revision": request.revision.number,
                "producer": request.producer,
                "dependencies": request.dependencies,
                "activation": request.activation,
                "allowed_representation": request.allowed_representation,
                "variant": request.variant,
                "spec_version": request.spec_version,
            }
        ),
    }


def reachability_diagnostics(trip, requests):
    """Reuse the current evidence predicates, without certifying production.

    The caller holds the current trip fence. A single read of the editorial
    graph is shared across the candidates. The return is diagnostics only:
    neither the evidence digests nor content or production credentials leave
    this owner. An absent producer is not a reason to invent missing facts.
    """
    if not requests:
        return {}
    if _graph_reader is None:
        return {
            (request.pk, origin): "The currentness graph is unavailable."
            for request in requests
            for origin in capabilities.entries()[request.type].origins
        }
    graph = _graph_reader(trip)
    findings = {}
    for request in requests:
        for origin in capabilities.entries()[request.type].origins:
            try:
                if (request.type, origin) in capabilities.GRAPHIC_ROUTES:
                    if request.type == "I05":
                        # Only an actual, immutable displayed placement may
                        # supply this prerequisite; a read cannot select one.
                        _, production = lifecycle.current_production(
                            trip,
                            "request",
                            request.pk,
                            lambda row, route, data, **kw: checked_hashes(
                                trip, row, route, graph=graph, data=data, **kw
                            ),
                        )
                        # current_production authenticates the immutable proof,
                        # including the exact displayed crop, for reserved SVG
                        # versions. A current legacy raster is not that proof.
                        proof = production.get("verification", {})
                        manifest = proof.get("manifest", {})
                        _require(
                            verified.graphics_version(production["production_version"])
                            and production["origin"] == "diagram"
                            and manifest.get("type") == "I05"
                            and isinstance(manifest.get("displayed"), dict),
                            "The callout requires a verified SVG displayed placement.",
                        )
                    else:
                        checked_hashes(trip, request, origin, graph=graph, local=True)
                elif (request.type, origin) in capabilities.LOCAL_ROUTES:
                    requirements = local_preparation_requirements(
                        trip, request, graph=graph, require_approval=False
                    )
                    if request.type == "V10":
                        _require(
                            requirements["bbox"] is not None
                            and all(
                                None not in item["protected_boxes"]
                                for item in requirements["constraints"]
                            ),
                            "An anchored detail requires confirmed spatial evidence.",
                        )
                else:
                    checked_hashes(trip, request, origin, graph=graph)
            except ApiError as error:
                if error.code != "component_unavailable":
                    raise
                findings[(request.pk, origin)] = error.message
            else:
                findings[(request.pk, origin)] = None
    return findings
