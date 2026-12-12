"""Assemble and preflight the writing requests of an immutable L5 plan.

This is the host-side, read-only part of writing. The runner must revalidate
accepted outputs before supplying them here, retain the pinned request on
reclaim, and call only payment-ready units. There is no transport here.
"""

import hashlib
import json
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass

from travelbook.catalog.corpus import payload_refs
from travelbook.contracts import loader
from travelbook.core.errors import ApiError, conflict
from travelbook.core.refs import TRIP_CONTEXT, valid_id
from travelbook.editorial import l5_plan, l5_write_validation
from travelbook.gateway import runtime
from travelbook.gateway.interface import Prompt, TextBudget, response_format

OPERATION = SCHEMA = "l5_write"
ASSEMBLY_VERSION = "2"
REQUEST_FORMAT = {"type": "json_object"}
CONTEXT = str(TRIP_CONTEXT)


def request_frame():
    """The framing used for preflight, payment admission and provenance."""
    return response_format(REQUEST_FORMAT)


def system_prompt() -> str:
    return loader.prompt("common")[0] + loader.prompt(OPERATION)[0]


@dataclass(frozen=True, slots=True)
class PreparedUnit:
    """Ready means predecessors are complete (empty units need no predecessors).

    Completed units can still carry their request for provenance checks, but
    only payment_ready identifies a pending unit eligible for a call.
    """

    position: int
    unit_ref: str
    prompt: Prompt | None
    ready: bool
    completed: bool
    band_pin: l5_write_validation.BandPin

    @property
    def payment_ready(self) -> bool:
        return self.ready and not self.completed and self.prompt is not None

    @property
    def empty_record(self):
        """A host completion, not a model response or a paid checkpoint."""
        if self.prompt is not None:
            return None
        return {
            "position": self.position,
            "status": "completed",
            "output": {"unit_ref": self.unit_ref, "blocks": []},
            "model_call_ids": [],
        }


def _require(condition):
    if not condition:
        raise conflict("The literary writing input is incomplete or inconsistent.")


def _unit_ref(unit):
    return f"unit:{unit['local_id']}"


class _Relevant:
    """Select by declared dependencies, not by a heuristic or a live lookup.

    Start with unit/spec sources, scopes, subjects, protected and visual refs,
    and explicit trip context. Follow original answers, claims, memory
    assets, evidence edges and typed request dependencies. A selected photo
    or one of its details brings that photo's accepted L1 description and
    details. A topic supplies its summary and membership refs, not every
    original in the topic unless another selected dependency requires it.
    A topic link is relevant when both endpoints are selected; its original
    sources are required, but a link to an unselected topic does not expand
    the unit merely because one endpoint happens to be selected.
    """

    def __init__(self, context, units):
        self.context = context
        self.local_units = {_unit_ref(unit) for unit in units}
        self.rows = {}
        self.photo_group = {}
        for photo in context["photo_descriptions"]:
            group = [photo, photo["analysis"], *photo["observations"], *photo["objects"]]
            refs = tuple(row["ref"] for row in group)
            for row in group:
                self.rows[row["ref"]] = row
                self.photo_group[row["ref"]] = refs
        for section in l5_plan.ROW_SECTIONS:
            for row in context[section]:
                self.rows[row["ref"]] = row
        _require(
            self.rows.keys()
            == {
                ref
                for ref, status in context["manifest"]["sources"].items()
                if status == "material"
            }
        )

    def _dependencies(self, row):
        for field in (
            "source_refs",
            "original_answer_refs",
            "claim_refs",
            "topic_refs",
            "event_asset_ids",
            "context_asset_ids",
            "dependencies",
        ):
            yield from row.get(field, ())
        for field in (
            "subject_ref",
            "scope_ref",
            "asset_ref",
            "topic_ref",
            "memory_ref",
            "hero_ref",
            "context_ref",
        ):
            if ref := row.get(field):
                yield ref
        yield from (edge["source_ref"] for edge in row.get("evidence", ()))
        if row["ref"].startswith("request:"):
            yield from payload_refs(row["payload"])

    def select(self, unit):
        pending = [
            unit["scope_ref"],
            *unit["source_refs"],
            *unit["visual_request_refs"],
            *unit["protected_refs"],
        ]
        for spec in unit["texts"]:
            pending.extend((spec["subject_ref"], spec["scope_ref"], *spec["source_refs"]))
        if supplied := self.context["trip_context"]:
            pending.extend((*supplied["answer_refs"], *supplied["claim_refs"]))
        selected = set()
        while True:
            while pending:
                ref = pending.pop()
                if ref in selected or ref in self.local_units or ref == CONTEXT:
                    continue
                _require(ref in self.rows)
                selected.add(ref)
                pending.extend(self.photo_group.get(ref, ()))
                pending.extend(self._dependencies(self.rows[ref]))
            eligible = selected | {CONTEXT}
            pending = [
                ref
                for link in self.context["topic_links"]
                if {link["left_ref"], link["right_ref"]} <= eligible
                for ref in link["source_refs"]
                if ref not in eligible
            ]
            if not pending:
                return selected

    def material(self, unit):
        selected = self.select(unit)
        context = self.context
        result = {key: deepcopy(context[key]) for key in l5_plan.CONTEXT_FIELDS}
        result["photo_descriptions"] = [
            deepcopy(row) for row in context["photo_descriptions"] if row["ref"] in selected
        ]
        for section in l5_plan.ROW_SECTIONS:
            result[section] = [deepcopy(row) for row in context[section] if row["ref"] in selected]
        result["topic_links"] = [
            deepcopy(link)
            for link in context["topic_links"]
            if {link["left_ref"], link["right_ref"], *link["source_refs"]} <= selected | {CONTEXT}
        ]
        manifest = deepcopy(context["manifest"])
        manifest["projection_assembly_version"] = manifest["assembly_version"]
        manifest["assembly_version"] = ASSEMBLY_VERSION
        manifest["schema_digest"] = loader.digest(SCHEMA)
        # Keep the global coverage ledger distinct from the unit selection.
        # Selectable but unselected originals are neither lost nor diagnostic.
        manifest["unit_sources"] = sorted(selected)
        manifest["unit_evidence"] = sorted(
            edge["evidence_id"] for ref in selected for edge in self.rows[ref].get("evidence", ())
        )
        manifest["unit_topic_links"] = sorted(link["ref"] for link in result["topic_links"])
        result["manifest"] = manifest
        result["output_schema"] = l5_plan._json_value(loader.schema(SCHEMA))
        return result


def _neighbor(units, position):
    if 0 <= position < len(units):
        unit = units[position]
        return {"unit_ref": _unit_ref(unit), "intent": unit["intent"]}
    return None


def _motif_state(motif, output):
    # This records literal occurrences only; interpreting an allusion is
    # literary review, not a deterministic host decision.
    if motif and any(motif in block["text"] for block in output["blocks"]):
        return "used"
    return "none"


def _prompt(plan, position, relevant, history, budget, band_pin):
    units = plan.document["units"]
    unit = units[position]
    unit_ref = _unit_ref(unit)
    material = relevant.material(unit)
    material.update(
        global_plan=deepcopy(plan.document),
        unit=deepcopy(unit),
        unit_ref=unit_ref,
        neighbors={
            "previous": _neighbor(units, position - 1),
            "next": _neighbor(units, position + 1),
        },
        motif_history=deepcopy(history),
        request_identity={
            "plan_id": str(plan.pk),
            "plan_input_hash": plan.input_hash,
            "unit_ref": unit_ref,
            "position": position,
            "assembly_version": ASSEMBLY_VERSION,
            "model_id": budget.model,
            "config_version": budget.config_version,
            "output_tokens": budget.output_tokens,
            "response_format": REQUEST_FORMAT,
            "execution_mode": runtime.mode(),
            "band_pin": band_pin.as_json(),
        },
    )
    system = system_prompt()
    built = Prompt(
        operation=OPERATION,
        prompt_version=hashlib.sha256(system.encode("utf-8")).hexdigest(),
        system=system,
        user=json.dumps(
            material, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ),
        # This is the selector hashed by the gateway's actual logical_key.
        # The complete serialized request additionally binds the plan and pin.
        selector=unit_ref,
        text_budget=budget,
    )
    try:
        runtime.check_text_request(built, response_format=REQUEST_FORMAT)
    except ApiError as error:
        if error.code == "no_fit":
            error.details["unit_ref"] = unit_ref
            error.details["position"] = position
        raise
    return built


def preflight(
    plan,
    *,
    budget: TextBudget | None = None,
    accepted_outputs: Mapping[str, dict] | None = None,
    band_ranges=None,
    band_pin: l5_write_validation.BandPin | None = None,
) -> tuple[PreparedUnit, ...]:
    """Return all ordered requests or refuse the entire purchase before calls.

    The caller supplies only the already revalidated, accepted prefix. Empty
    units are complete locally. For future units the prior motif markers are
    "open", replaced after acceptance by "used" or "none". All three are
    exactly four ASCII bytes, including in the escaped request body; thus the
    first preflight accounts for the complete eventual serialized request,
    not an estimate of unknown-length prose. Rebuild before each call and
    require payment_ready=True; the eventual request has the same preflight size.
    Reclaim and persistence must supply the original band_pin rather than
    selecting new ranges. Mandatory quotation inputs are checked globally.
    """
    units = plan.document["units"]
    _require(bool(units) and all(valid_id(unit["local_id"]) for unit in units))
    refs = {_unit_ref(unit) for unit in units}
    _require(len(refs) == len(units))
    outputs = {} if accepted_outputs is None else accepted_outputs
    _require(outputs.keys() <= refs)
    context = l5_plan.context_of(plan.snapshot)
    band_pin = l5_write_validation.pin_bands(context, band_ranges=band_ranges, band_pin=band_pin)
    l5_write_validation.require_quote_inputs(context, plan.document)
    relevant = _Relevant(context, units)
    if budget is None and any(unit["texts"] for unit in units):
        budget = runtime.text_budget(OPERATION)
    history = []
    prepared = []
    ready = True
    motif = plan.document["motif"]
    for position, unit in enumerate(units):
        ref = _unit_ref(unit)
        if not unit["texts"]:
            expected = {"unit_ref": ref, "blocks": []}
            _require(ref not in outputs or outputs[ref] == expected)
            prepared.append(PreparedUnit(position, ref, None, True, True, band_pin))
            state = "none"
        else:
            built = _prompt(plan, position, relevant, history, budget, band_pin)
            prepared.append(PreparedUnit(position, ref, built, ready, ref in outputs, band_pin))
            if ref in outputs:
                output = outputs[ref]
                _require(ready and output["unit_ref"] == ref)
                state = _motif_state(motif, output)
            else:
                ready = False
                state = "open"
        history.append({"unit_ref": ref, "state": state})
    return tuple(prepared)
