"""Activate only a user's accepted structured option or real hero."""

from copy import deepcopy

from travelbook.contracts.checks import REF_KEYS
from travelbook.core.refs import Ref
from travelbook.knowledge import services as knowledge


def _rewrite(value, mapping, key=None):
    if isinstance(value, dict):
        return {k: _rewrite(v, mapping, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_rewrite(item, mapping, key) for item in value]
    if isinstance(value, str) and key in REF_KEYS:
        return mapping.get(value, value)
    return value


def activate(trip, revision, answer, selected):
    """Caller holds trip/session lock; any refused effect rolls back the answer."""
    source = f"answer:{answer.pk}"
    plan = answer.interaction.session.plan
    provenance = {
        "producer": "L3",
        "model_call": str(plan.model_call_id),
        "input_hash": plan.input_hash,
        "prompt_version": plan.prompt_version,
    }
    for option in selected:
        # Placeholder indices are scoped to one option, not all selected options.
        mapping = {}
        for index, draft in enumerate(option["claim_drafts"]):
            claim = knowledge.record_claim(
                trip,
                **draft,
                certainty="stated",
                source_refs=[source],
                provenance_value=provenance,
                expected_revision=revision,
            )
            mapping[f"claim:option{index}"] = f"claim:{claim.pk}"
        for draft in option["request_drafts"]:
            item = _rewrite(deepcopy(draft), mapping)
            item["source_refs"] = list(
                dict.fromkeys(
                    [
                        *item.get("source_refs", []),
                        source,
                        *mapping.values(),
                    ]
                )
            )
            knowledge.create_request(
                trip,
                item,
                producer="L3",
                activation={"answer_ref": source, "option_id": option["id"]},
                expected_revision=revision,
            )
    if answer.asset_ref:
        ref = Ref.parse(answer.asset_ref)
        # A context-only selection is never the documentary hero of an event.
        role = "context" if answer.photo_context_only else "hero"
        knowledge.create_request(
            trip,
            {
                "type": "V01",
                "role": role,
                "subject_ref": str(ref),
                "scope_ref": answer.interaction.funnel.scope_ref,
                "source_refs": [str(ref), source],
                "description": "User selected photograph",
                "visual_constraints": [],
                "priority": "high" if role == "hero" else "normal",
                "payload": {"asset_id": str(ref)},
            },
            producer="host",
            activation={"answer_ref": source, "context_only": answer.photo_context_only},
            expected_revision=revision,
        )
