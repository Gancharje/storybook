"""Structural L3 checks. The host validates, it never invents interview semantics."""

from dataclasses import dataclass, field

from travelbook.catalog import registry
from travelbook.contracts.checks import REF_KEYS, envelope_problems, members
from travelbook.contracts.loader import payload_problems
from travelbook.contracts.problems import Problems
from travelbook.core.refs import TRIP_CONTEXT, Ref, valid_id

ALLOWED_COMPONENTS = frozenset(
    {
        "V02",
        "V03",
        "V11",
        "V12",
        "I01",
        "I02",
        "I03",
        "I04",
        "I05",
        "I06",
        "I07",
        "I09",
        "T04",
        "T05",
        "T09",
    }
)
# All exceptional options carry no positive or other claim effects.
SPECIAL = frozenset({"unknown", "declined", "not_tried", "none"})


@dataclass(frozen=True)
class Scope:
    kind: str
    event_photos: frozenset[str]
    context_photos: frozenset[str]
    refs: frozenset[str]
    owners: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class PlanContext:
    scopes: dict[str, Scope]
    max_steps: int
    max_active: int
    target: str | None = None


def _exclusive(left, right):
    """Two previous options cannot both be selected in these structural cases."""
    stage1, variant1, kind1, status1 = left
    stage2, variant2, _, status2 = right
    return stage1 == stage2 and (
        variant1 != variant2 or kind1 == "single" or status1 in SPECIAL or status2 in SPECIAL
    )


def _disjoint(a, b, prior):
    return any(
        x != y and x in prior and y in prior and _exclusive(prior[x], prior[y])
        for x in a
        for y in b
    )


def _drafts(option, scope_ref, scope, path, found):
    claims = option["claim_drafts"]
    requests = option["request_drafts"]
    if option["status"] in SPECIAL and (claims or requests):
        found.add(path, "effects", "exceptional answer must not activate effects")
    for claim in claims:
        if claim["subject_ref"] not in scope.refs:
            found.add(path, "scope", "claim subject outside supplied scope")
        if claim["scope_ref"] != scope_ref and claim["scope_ref"] not in scope.event_photos:
            found.add(path, "scope", "claim scope outside supplied scope")
        subject = claim["subject_ref"]
        photo = scope.owners.get(subject, subject)
        if claim["scope_ref"] in scope.event_photos and photo != claim["scope_ref"]:
            found.add(path, "scope", "claim subject must belong to its photo scope")
        if photo in scope.context_photos and photo not in scope.event_photos:
            found.add(path, "scope", "context-only photograph is not event evidence")
    for request in requests:
        kind = request["type"]
        payload = request["payload"]
        if kind not in ALLOWED_COMPONENTS or not registry.allows(kind, request["role"]):
            found.add(path, "type", "unsupported L3 component type or role")
        errors = payload_problems(kind, payload, path=path + ".payload")
        found.extend(errors)
        if errors:
            continue
        for key, value, where, _, _ in members(request, path):
            if key not in REF_KEYS or value is None:
                continue
            for raw in value if isinstance(value, list) else [value]:
                ref = Ref.parse(raw)
                index = ref.placeholder_index
                if index is not None:
                    if index >= len(claims):
                        found.add(where, "placeholder", "not a claim draft of this option")
                    elif claims[index]["scope_ref"] != request["scope_ref"]:
                        found.add(where, "scope", "placeholder claim and request scopes differ")
                    elif claims[index]["subject_ref"] != request["subject_ref"]:
                        found.add(where, "scope", "placeholder claim and request subjects differ")
                elif raw not in scope.refs:
                    found.add(where, "scope", "request reference outside supplied scope")
        if request["scope_ref"] != scope_ref and request["scope_ref"] not in scope.event_photos:
            found.add(path, "scope", "request scope outside supplied scope")
        if (
            request["scope_ref"] in scope.event_photos
            and scope.owners.get(request["subject_ref"], request["subject_ref"])
            != request["scope_ref"]
        ):
            found.add(path, "scope", "request subject must belong to its photo scope")
        # Check typed values against the same option's declarative claim.
        rows = payload.get("items", []) if kind in {"I07", "I09"} else [payload]
        if isinstance(rows, list) and kind in {"I01", "I04", "I07", "I09"}:
            for row in rows:
                if not isinstance(row, dict):
                    continue
                raw = row.get("claim_ref")
                if not isinstance(raw, str):
                    continue
                try:
                    index = Ref.parse(raw).placeholder_index
                except ValueError:
                    continue
                value = row.get("numeric_value" if kind == "I01" else "value")
                if index is not None and index < len(claims) and value is not None:
                    expected = claims[index]["value"]
                    if value != expected or isinstance(value, bool) != isinstance(expected, bool):
                        found.add(path, "value", "payload differs from its option claim")


def problems(context, response):
    found = Problems()
    if not isinstance(response, dict):
        found.add("$", "type", "L3 must return an object")
        return found.items
    found.extend(envelope_problems("l3", response))
    if found.items:
        return found.items
    declared = {"funnel:" + item["local_id"] for item in response["funnels"]}
    active = response["active_order"]
    backlog = response["backlog_order"]
    if (
        set(active) & set(backlog)
        or set(active) | set(backlog) != declared
        or str(TRIP_CONTEXT) in declared
    ):
        found.add("$", "order", "active/backlog must partition declared funnels")
    if len(active) > context.max_active or len(active) * 4 > context.max_steps:
        found.add("$.active_order", "budget", "active roots exceed reserved four-step budget")
    if context.target is not None and len(response["funnels"]) > 1:
        found.add("$.funnels", "scope", "targeted plan may propose only one funnel")
    for i, funnel in enumerate(response["funnels"]):
        path = f"$.funnels[{i}]"
        scope_ref = funnel["scope_ref"]
        scope = context.scopes.get(scope_ref)
        if (
            scope is None
            or scope.kind != funnel["scope_kind"]
            or (context.target is not None and scope_ref != context.target)
        ):
            found.add(path, "scope", "unknown or inappropriate supplied scope")
            continue
        if [step["stage"] for step in funnel["steps"]] != [1, 2, 3, 4]:
            found.add(path, "stage", "exact stages 1–4 in order required")
            continue
        used = set()
        prior = {}
        for step in funnel["steps"]:
            stage = step["stage"]
            variants = step["variants"]
            guards = [v["guard_option_ids"] for v in variants if v["guard_option_ids"]]
            if len(variants) - len(guards) != 1:
                found.add(path, "guard", "exactly one default per stage")
            for n, guard in enumerate(guards):
                if len(set(guard)) != len(guard) or not set(guard) <= set(prior):
                    found.add(path, "guard", "guard must reference earlier options only")
                for other in guards[:n]:
                    if not _disjoint(guard, other, prior):
                        found.add(path, "guard", "ambiguous overlapping guards")
                for index, key in enumerate(guard):
                    if any(
                        key != prev
                        and key in prior
                        and prev in prior
                        and _exclusive(prior[key], prior[prev])
                        for prev in guard[:index]
                    ):
                        found.add(path, "guard", "impossible guard")
            current = {}
            for variant in variants:
                here = f"{path}.steps[{stage - 1}].{variant['id']}"
                kind = variant["kind"]
                next_stage = variant["next_stage"]
                if not valid_id(variant["id"]) or variant["id"] in used:
                    found.add(here, "duplicate", "variant ID reused in funnel")
                used.add(variant["id"])
                if next_stage is not None and next_stage <= stage:
                    found.add(here, "transition", "next stage must be strictly forward")
                photos = set(variant["photo_ids"])
                if kind == "photo":
                    available = (
                        scope.context_photos
                        if variant["photo_context_only"]
                        else scope.event_photos
                    )
                    if stage != 3 or not photos or not photos <= available or variant["options"]:
                        found.add(here, "photo", "photo stage must offer real allowed photo IDs")
                elif photos or variant["photo_context_only"]:
                    found.add(here, "photo", "only photo choice may contain photo IDs")
                if stage == 3 and kind not in {"photo", "not_applicable"}:
                    found.add(here, "stage", "stage 3 is photo choice or not applicable")
                if stage == 3 and kind == "not_applicable" and scope.kind == "topic":
                    found.add(here, "stage", "visual topic needs a real hero choice")
                if kind == "not_applicable":
                    if variant["question"] is not None or variant["options"]:
                        found.add(here, "stage", "not applicable is not a displayed question")
                elif not variant["question"] or not variant["question"].strip():
                    found.add(here, "question", "displayed question must have text")
                if kind in {"single", "multiple"} and not variant["options"]:
                    found.add(here, "option", "structured question needs options")
                if kind not in {"single", "multiple"} and variant["options"]:
                    found.add(here, "option", "non-choice stage cannot have option effects")
                for option in variant["options"]:
                    key = option["id"]
                    if not valid_id(key) or key in used:
                        found.add(here, "duplicate", "option ID reused in funnel")
                    used.add(key)
                    current[key] = (stage, variant["id"], kind, option["status"])
                    _drafts(option, scope_ref, scope, here, found)
            prior.update(current)
    return found.items
