"""L5 global-plan prompt assembly from a pinned, immutable PR-15 snapshot.

No worker, model call, plan persistence or layout decision lives here. The
complete selectable corpus is sent whole or refused; a compact manifest
accounts for diagnostic-only IDs without sending their original material.
"""

import hashlib
import json
from collections.abc import Mapping
from copy import deepcopy

from travelbook.contracts import loader
from travelbook.core.errors import conflict
from travelbook.core.refs import TRIP_CONTEXT
from travelbook.gateway import runtime
from travelbook.gateway.interface import Prompt, TextBudget, asked_response_format

OPERATION = SCHEMA = "l5_plan"
ASSEMBLY_VERSION = "2"
# Assembly understands this projection shape, not arbitrary future versions.
SNAPSHOT_SCHEMA_VERSION = 2

# The spec's global context fields, plus the capabilities and versions that
# PR-15 supplies. Only explicit sections enter the request, never arbitrary
# snapshot audit fields such as the correction history or discarded hashes.
CONTEXT_FIELDS = (
    "language",
    "trip_context",
    "protected_refs",
    "excluded_refs",
    "text_capacity_bands",
    "editorial_preferences",
    "component_capabilities",
    "component_registry_version",
    "contract_version",
    "text_capacity_version",
    "knowledge_versions",
)
ROW_SECTIONS = ("topics", "raw_answers", "memories", "claims", "available_component_requests")


def _require(condition):
    if not condition:
        raise conflict("The editorial snapshot has incomplete or blocking inputs.")


def _json_value(value):
    """The loader freezes the contract at every depth; serialize it as data."""
    if isinstance(value, Mapping):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_value(item) for item in value]
    return value


def system_prompt() -> str:
    return loader.prompt("common")[0] + loader.prompt(OPERATION)[0]


class _Material:
    """Use the frozen index, never a live resolver, to admit every source."""

    def __init__(self, source_index, evidence_targets):
        self.index = source_index
        self.evidence_targets = evidence_targets
        _require(
            all(entry["status"] in ("material", "diagnostic") for entry in source_index.values())
        )
        self.selectable = {
            ref for ref, entry in source_index.items() if entry["status"] == "material"
        }
        self.seen = set()
        self.evidence = set()

    def take(self, row, path):
        ref = row["ref"]
        _require(ref in self.index)
        entry = self.index[ref]
        if entry["status"] == "diagnostic":
            return None
        _require(entry["path"] == path and ref not in self.seen)
        self.seen.add(ref)
        for edge in row.get("evidence", ()):
            _require(
                edge["source_ref"] in self.selectable or edge["source_ref"] == str(TRIP_CONTEXT)
            )
            ident = edge["evidence_id"]
            _require(ident not in self.evidence and self.evidence_targets.get(ident) == ref)
            self.evidence.add(ident)
        return deepcopy(row)

    def photos(self, document):
        kept = []
        for number, row in enumerate(document["photo_descriptions"]):
            path = ["photo_descriptions", number]
            photo = self.take(row, path)
            if photo is None:
                continue
            analysis = row["analysis"]
            _require(analysis["ref"] == f"analysis:{row['analysis_id']}")
            photo["analysis"] = self.take(analysis, [*path, "analysis_id"])
            _require(photo["analysis"] is not None)
            for section in ("observations", "objects"):
                photo[section] = [
                    value
                    for offset, detail in enumerate(row[section])
                    if (value := self.take(detail, [*path, section, offset])) is not None
                ]
            kept.append(photo)
        return kept

    def section(self, document, name):
        kept = []
        for number, row in enumerate(document[name]):
            value = self.take(row, [name, number])
            if name == "raw_answers":
                _require(row["selectable"] is (value is not None))
            if value is not None:
                kept.append(value)
        return kept


def _account(all_ids, material, omissions):
    """Require independent, explicit grounds for every omitted auxiliary ID."""
    _require(not (material & omissions.keys()))
    _require(material | omissions.keys() == all_ids.keys())
    return {ref: "material" if ref in material else "diagnostic" for ref in sorted(all_ids)}


def _auxiliary_omissions(document, index, diagnostics):
    targets = document["evidence_targets"]
    _require(targets.keys() == document["evidence_content_hashes"].keys())
    evidence = {}
    links = {}
    for item in diagnostics:
        code = item["code"]
        if code == "retired_evidence" and "evidence_id" in item:
            ident = item["evidence_id"]
            _require(ident in targets and item["ref"] == targets[ident])
            evidence[ident] = code
        elif code == "retired_topic_link":
            links[item["ref"]] = code
    for ident, target in targets.items():
        _require(target in index)
        if index[target]["status"] == "diagnostic":
            evidence[ident] = "target_not_selectable"
    return evidence, links


def context_of(snapshot) -> dict:
    """The complete selectable dataset and an audit-safe manifest.

    The index's original paths are checked before filtering (answer offsets
    can move). Material and manifest must agree in both directions. A stale
    or blocked snapshot is not repaired, selected from or shortened here.
    Currentness is checked by the consuming job under the trip fence.
    """
    _require(snapshot.schema_version == SNAPSHOT_SCHEMA_VERSION)
    document, index = snapshot.document, snapshot.source_index
    _require(not any(item["severity"] == "blocker" for item in snapshot.diagnostics))
    required = {
        *CONTEXT_FIELDS,
        *ROW_SECTIONS,
        "photo_descriptions",
        "topic_links",
        "corpus_content_hashes",
        "evidence_content_hashes",
        "evidence_targets",
        "topic_link_hashes",
    }
    _require(required <= document.keys())
    _require(document["corpus_content_hashes"].keys() == index.keys())
    evidence_omissions, link_omissions = _auxiliary_omissions(document, index, snapshot.diagnostics)
    material = _Material(index, document["evidence_targets"])
    context = {key: deepcopy(document[key]) for key in CONTEXT_FIELDS}
    context["photo_descriptions"] = material.photos(document)
    for section in ROW_SECTIONS:
        context[section] = material.section(document, section)
    _require(material.seen == material.selectable)
    _require(set(document["protected_refs"]) <= material.selectable)
    _require(set(document["excluded_refs"]) <= index.keys() - material.selectable)
    if document["trip_context"] is not None:
        supplied = document["trip_context"]
        _require(set(supplied["answer_refs"] + supplied["claim_refs"]) <= material.selectable)
    context["topic_links"] = deepcopy(document["topic_links"])
    links = set()
    for link in context["topic_links"]:
        _require(link["ref"] not in links)
        links.add(link["ref"])
        dependencies = {link["left_ref"], link["right_ref"], *link["source_refs"]}
        _require(dependencies <= material.selectable | {str(TRIP_CONTEXT)})
    context["manifest"] = {
        "snapshot": {
            "id": str(snapshot.pk),
            "version": snapshot.version,
            "schema_version": snapshot.schema_version,
            "revision": snapshot.revision.number,
            "corpus_generation": snapshot.corpus_generation,
            "digest": snapshot.digest,
        },
        "assembly_version": ASSEMBLY_VERSION,
        "schema_digest": loader.digest(SCHEMA),
        "sources": {ref: index[ref]["status"] for ref in sorted(index)},
        "evidence": _account(
            document["evidence_content_hashes"], material.evidence, evidence_omissions
        ),
        "topic_links": _account(document["topic_link_hashes"], links, link_omissions),
        "omissions": {"evidence": evidence_omissions, "topic_links": link_omissions},
        # Diagnostic messages, remedies, original words and private metadata
        # are not context. IDs, severity and codes describe coverage only.
        "diagnostics": [
            {key: item[key] for key in ("ref", "code", "severity", "evidence_id") if key in item}
            for item in snapshot.diagnostics
        ],
    }
    context["output_schema"] = _json_value(loader.schema(SCHEMA))
    return context


def build_prompt(snapshot, *, budget: TextBudget | None = None) -> Prompt:
    """Build and admit the complete request before a completer can be called.

    No shortening rung or live call: if even this whole context does not fit
    the configured model, the caller receives an explicit no_fit blocker.
    """
    context = context_of(snapshot)
    system = system_prompt()
    built = Prompt(
        operation=OPERATION,
        prompt_version=hashlib.sha256(system.encode("utf-8")).hexdigest(),
        system=system,
        user=json.dumps(
            context, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ),
        selector="plan",
        text_budget=budget if budget is not None else runtime.text_budget(OPERATION),
    )
    runtime.check_text_request(built, response_format=asked_response_format())
    return built
