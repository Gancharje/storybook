"""Whole-manuscript L5 review input, without transport or persistence.

The caller supplies the pinned immutable draft under its consumption fence.
Every selectable original travels with the complete ordered manuscript or
the request refuses unpaid. Diagnostic-only material never travels.
"""

import hashlib
import json
from copy import deepcopy

from travelbook.contracts import loader
from travelbook.core.errors import conflict, unprocessable
from travelbook.editorial import l5_plan
from travelbook.gateway import runtime
from travelbook.gateway.interface import Prompt, TextBudget, response_format

OPERATION = SCHEMA = "l5_review"
ASSEMBLY_VERSION = "1"
REQUEST_FORMAT = {"type": "json_object"}


def request_frame():
    return response_format(REQUEST_FORMAT)


def system_prompt():
    return loader.prompt("common")[0] + loader.prompt(OPERATION)[0]


def _require(condition):
    if not condition:
        raise conflict("The literary review input is incomplete or inconsistent.")


def _drafted_units(manuscript):
    plan = manuscript.plan
    _require(manuscript.plan_id == plan.pk and manuscript.trip_id == plan.trip_id)
    _require(manuscript.acceptance["structural_status"] == "accepted")
    units = manuscript.acceptance["units"]
    expected = plan.document["units"]
    _require(bool(expected) and len(units) == len(expected))
    result = []
    for unit, written in zip(expected, units, strict=True):
        _require(written["unit_ref"] == f"unit:{unit['local_id']}")
        blocks = written["blocks"]
        _require(
            [block["spec_local_id"] for block in blocks]
            == [spec["local_id"] for spec in unit["texts"]]
        )
        result.append({"unit_ref": written["unit_ref"], "blocks": deepcopy(blocks)})
    return result


def _identity(manuscript, units, budget):
    plan = manuscript.plan
    kept = plan.snapshot
    _require(plan.revision == kept.revision.number)
    return {
        "manuscript_id": str(manuscript.pk),
        "manuscript_version": manuscript.version,
        "manuscript_input_hash": manuscript.input_hash,
        "manuscript_digest": runtime.response_digest({"units": units}),
        "plan_id": str(plan.pk),
        "plan_input_hash": plan.input_hash,
        "plan_digest": runtime.response_digest(plan.document),
        "snapshot_id": str(kept.pk),
        "snapshot_version": kept.version,
        "snapshot_schema_version": kept.schema_version,
        "snapshot_digest": kept.digest,
        "revision": plan.revision,
        "corpus_generation": kept.corpus_generation,
        "assembly_version": ASSEMBLY_VERSION,
        "model_id": budget.model,
        "config_version": budget.config_version,
        "prompt_version": hashlib.sha256(system_prompt().encode("utf-8")).hexdigest(),
        "schema_digest": loader.digest(SCHEMA),
        "output_tokens": budget.output_tokens,
        "response_format": dict(REQUEST_FORMAT),
        "execution_mode": runtime.mode(),
    }


def identity_of(manuscript, *, budget: TextBudget | None = None):
    """Logical identity, independent of the two admission-only ceilings."""
    if budget is None:
        budget = runtime.text_budget(OPERATION)
    return _identity(manuscript, _drafted_units(manuscript), budget)


def build_prompt(manuscript, *, budget: TextBudget | None = None, check_fit=True):
    """Build the whole request under its supplied limits (also on recovery).

    Prospective payment must additionally verify the current gateway limits;
    historical authentication uses the original recorded limits.
    """
    if budget is None:
        budget = runtime.text_budget(OPERATION)
    units = _drafted_units(manuscript)
    context = l5_plan.context_of(manuscript.plan.snapshot)
    identity = _identity(manuscript, units, budget)
    manifest = context["manifest"]
    manifest["projection_assembly_version"] = manifest["assembly_version"]
    manifest["assembly_version"] = ASSEMBLY_VERSION
    manifest["schema_digest"] = identity["schema_digest"]
    manifest["drafted_units"] = [
        {
            "unit_ref": unit["unit_ref"],
            "spec_local_ids": [block["spec_local_id"] for block in unit["blocks"]],
        }
        for unit in units
    ]
    context.update(
        global_plan=deepcopy(manuscript.plan.document),
        drafted_units=units,
        request_identity=identity,
        output_schema=l5_plan._json_value(loader.schema(SCHEMA)),
    )
    built = Prompt(
        operation=OPERATION,
        prompt_version=identity["prompt_version"],
        system=system_prompt(),
        user=json.dumps(
            context, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ),
        selector=f"manuscript:{identity['manuscript_id']}",
        text_budget=budget,
    )
    if check_fit:
        runtime.check_text_request(built, response_format=REQUEST_FORMAT)
    return built


def preflight_replacement(parent):
    """Bound the complete future review before a replacement can cost anything.

    The frozen writing schema bounds each block's text and reference arrays.
    Count the current complete request, then add a conservative envelope for
    every replacement block (including the double JSON escaping of Unicode).
    This deliberately overestimates, rather than assuming a measured word
    band or a provider tokenizer. Admission is not part of logical identity.
    """
    budget = runtime.text_budget(OPERATION)
    prompt = build_prompt(parent, budget=budget)
    base = runtime.check_text_request(prompt, response_format=REQUEST_FORMAT)
    # l5_write permits 12,000 Unicode codepoints, 200 source references,
    # 20 visual references, each typed ID at most 112 ASCII characters.
    # An astral codepoint becomes two escaped surrogate pairs (14 bytes
    # after the outer JSON escape). Reserve additional punctuation and
    # version growth. Existing fixed plan/spec metadata is already counted.
    block_bound = 12000 * 14 + (200 + 20) * 120 + 128
    blocks = sum(len(unit["texts"]) for unit in parent.plan.document["units"])
    required = base + blocks * block_bound + 128
    if required > budget.context_tokens:
        raise unprocessable(
            "no_fit",
            "The complete replacement review cannot be bounded within the context.",
            {"required": required, "budget": budget.context_tokens},
        )
    return required
