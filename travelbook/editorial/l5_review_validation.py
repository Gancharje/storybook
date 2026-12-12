"""Review issue acceptance and independent findings over pinned draft evidence.

Only invalid review responses are gateway repair problems. A valid critical
finding is an accepted response that blocks the manuscript, not a reason to
ask the reviewer to change its verdict. Neither an empty issue list nor the
host's structural checks certify truth, literary quality or human approval.

The input is a pinned plan and its ordered drafted units (the manuscript's
acceptance units). Synthetic invalid drafts can exercise this pure validator
without creating or weakening a persisted manuscript.
"""

import re
from copy import deepcopy
from dataclasses import dataclass

from travelbook.contracts import loader
from travelbook.contracts.checks import reference_problems
from travelbook.contracts.problems import Problem, Problems, refusal
from travelbook.core.refs import valid_id
from travelbook.editorial import l5_validation
from travelbook.editorial import l5_write_validation as writing
from travelbook.editorial.l5_plan import context_of

ACCEPTANCE_LIMIT = writing.ACCEPTANCE_LIMIT
REVIEW_LIMIT = (
    "Review findings are provisional; an empty issue list establishes neither "
    "factual truth nor literary quality nor human approval."
)
CRITICAL_CODES = frozenset(
    {"unsupported_fact", "invented_quote", "scope_error", "contradiction", "missing_protected"}
)
BLOCK_FIELDS = ("spec_local_id", "text", "source_refs", "visual_links", "exact_quote")


@dataclass(frozen=True)
class Acceptance:
    problems: tuple[Problem, ...]
    record: dict | None = None

    def acceptance_record(self):
        if self.problems:
            raise refusal(self.problems)
        return deepcopy(self.record)


def _finding(code, *, unit_ref=None, spec=None, sources=(), explanation, blocking=True):
    return {
        "code": code,
        "unit_ref": unit_ref,
        "text_spec_local_id": spec,
        "source_refs": list(sources),
        "explanation": explanation,
        "effective_severity": "critical" if blocking else "major",
        "blocking": blocking,
    }


def _draft_index(plan, drafted_units, check):
    """Match actual blocks to their host specs; never supply absent content.

    Reuse the writing block checks (including exact quote and factual scope).
    Keep invalid draft findings separate from malformed reviewer output.
    For coverage, use only actual, structurally eligible block citations.
    """
    findings = []
    actual = {}
    seen_text = {}
    positions = [f"unit:{unit['local_id']}" for unit in plan.document["units"]]
    if [unit["unit_ref"] for unit in drafted_units] != positions:
        findings.append(
            _finding(
                "unit_order", explanation="The draft does not contain every unit in plan order."
            )
        )
    for drafted in drafted_units:
        unit_ref = drafted["unit_ref"]
        unit = check.units.get(unit_ref)
        if unit is None or unit_ref in actual:
            continue
        specs = {spec["local_id"]: spec for spec in unit["texts"]}
        blocks = {}
        actual[unit_ref] = blocks
        for number, stored in enumerate(drafted["blocks"]):
            raw = {key: stored[key] for key in BLOCK_FIELDS if key in stored}
            local = raw.get("spec_local_id")
            spec = specs.get(local) if isinstance(local, str) else None
            if spec is None or local in blocks:
                findings.append(
                    _finding(
                        "draft_spec",
                        unit_ref=unit_ref,
                        explanation=(
                            "The draft contains an unknown or duplicate text specification."
                        ),
                    )
                )
                continue
            schema = loader.schema_problems("l5_write", {"unit_ref": unit_ref, "blocks": [raw]})
            if schema:
                findings.append(
                    _finding(
                        "draft_block",
                        unit_ref=unit_ref,
                        spec=local,
                        explanation="The draft block does not satisfy the writing contract.",
                    )
                )
                continue
            local_problems = Problems()
            check.found = local_problems
            local_problems.extend(reference_problems(raw))
            writing._block(check, unit, spec, raw, f"$.blocks[{number}]", local_problems)
            blocks[local] = (raw, not local_problems)
            for problem in local_problems:
                findings.append(
                    _finding(
                        problem.code,
                        unit_ref=unit_ref,
                        spec=local,
                        sources=[
                            ref for ref in raw["source_refs"] if check.index.get(ref) == "material"
                        ],
                        explanation=problem.message,
                    )
                )
            text = raw["text"]
            if text.strip() and text in seen_text:
                first_unit, first_spec = seen_text[text]
                findings.append(
                    {
                        **_finding(
                            "exact_repetition",
                            unit_ref=unit_ref,
                            spec=local,
                            sources=[
                                ref
                                for ref in raw["source_refs"]
                                if check.index.get(ref) == "material"
                            ],
                            explanation=(
                                "The same complete block text occurs earlier; assess whether "
                                "it is an intentional refrain or unnecessary repetition."
                            ),
                            blocking=False,
                        ),
                        "first_unit_ref": first_unit,
                        "first_spec_local_id": first_spec,
                    }
                )
            elif text.strip():
                seen_text[text] = (unit_ref, local)
        for local in sorted(specs.keys() - blocks.keys()):
            findings.append(
                _finding(
                    "missing_spec",
                    unit_ref=unit_ref,
                    explanation=f"The planned text specification {local} is absent from the draft.",
                )
            )
    return actual, findings


def _coverage(plan, actual, check):
    """PR-17 representability rules with actual text, even for an absent unit.

    Visual selections belong to the immutable plan. An absent written unit
    cannot be counted as supplying either its visual selections or text.
    """
    for unit in plan.document["units"]:
        ref = f"unit:{unit['local_id']}"
        if ref not in actual:
            continue
        texts = []
        for spec in unit["texts"]:
            matched = actual[ref].get(spec["local_id"])
            if matched is not None and matched[1]:
                texts.append({**spec, "source_refs": matched[0]["source_refs"]})
        check.coverage(
            {**unit, "texts": texts},
            [check.requests[ref] for ref in unit["visual_request_refs"]],
        )
    required = {ref for ref in check.protected if check._requires_coverage(ref)}
    return [
        _finding(
            "missing_protected",
            sources=[ref],
            explanation=(
                "Required representable protected material has no substantive draft coverage."
            ),
        )
        for ref in sorted(required - check.covered)
    ]


def _verified_quote(check, unit, block):
    """Refute only an identified complete quote with verified factual scope.

    Unmarked prose may contain embedded quotations or misattribution which
    the host cannot parse. A matching string outside the correct scope is
    not sufficient. Reuse PR-17's original-answer and scope discipline.
    """
    if block is None or not block[0]["exact_quote"]:
        return False
    raw, structurally_valid = block
    if not structurally_valid:
        return False
    spec = next(spec for spec in unit["texts"] if spec["local_id"] == raw["spec_local_id"])
    return any(
        raw["text"] in original and writing._quote_scope(check, spec, root, ref)
        for root, ref, original in writing._originals(check, spec, raw["source_refs"])
    )


def _protected_target(check, issue):
    """Anchor a protection allegation without deciding its literary merit.

    Only selectable, explicit evidence dependencies count. Sharing a topic,
    editorial unit or contextual photograph does not establish a connection.
    A named protected ID in the explanation is also an explicit target,
    including an absent block or a kind the review citation schema cannot
    express. Structural coverage never disproves an allegation of semantic
    omission, so do not require the target to be structurally uncovered.
    """
    pending = list(issue["source_refs"])
    seen = set()
    while pending:
        ref = pending.pop()
        if ref in seen or check.index.get(ref) != "material":
            continue
        seen.add(ref)
        if ref in check.protected:
            return True
        row = check.rows[ref]
        if ref.startswith("memory:"):
            pending.extend(row.get("original_answer_refs", ()))
            pending.extend(row.get("claim_refs", ()))
        elif ref.startswith("claim:"):
            pending.extend(row.get("source_refs", ()))
        elif (
            ref.startswith("answer:")
            and row.get("status") == "answered"
            and (hero := row.get("hero_ref"))
        ):
            pending.append(hero)
    # Match entire typed IDs, never a substring of a different reference.
    named = set(re.findall(r"[A-Za-z0-9_-]+:[A-Za-z0-9_-]+", issue["explanation"]))
    return bool(named & check.protected)


def _review_issue(check, actual, issue, path, found):
    unit_ref = issue["unit_ref"]
    unit = check.units.get(unit_ref)
    local = issue["text_spec_local_id"]
    matched = None
    if unit is None:
        found.add(f"{path}.unit_ref", "unknown_unit", "Name a unit of the pinned manuscript.")
    elif local is not None:
        matched = actual.get(unit_ref, {}).get(local)
        if not valid_id(local) or matched is None:
            found.add(
                f"{path}.text_spec_local_id",
                "unknown_spec",
                "Name an existing block of this unit, or null for a unit-level issue.",
            )
    for number, ref in enumerate(issue["source_refs"]):
        check.ref(ref, f"{path}.source_refs[{number}]")

    # Evidence may be missing, contradictory, or elsewhere in the whole
    # corpus. Never require a fabricated citation, nor force counterevidence
    # to be among the cited sources of the criticized block. An absent
    # protected story can be named directly even if no block uses it.
    if issue["code"] == "missing_protected":
        if not check.protected:
            found.add(
                f"{path}.code", "no_protection", "The pinned input has no protected material."
            )
        elif not _protected_target(check, issue):
            found.add(
                f"{path}.source_refs",
                "unanchored_protection",
                "Identify the protected target by an eligible citation or its exact ID.",
            )
    if (
        issue["code"] == "invented_quote"
        and unit is not None
        and _verified_quote(check, unit, matched)
    ):
        found.add(
            f"{path}.code",
            "verified_quote",
            "The identified complete quotation matches an eligible original in its scope.",
        )
    for key in ("explanation", "suggestion"):
        if not issue[key].strip():
            found.add(f"{path}.{key}", "blank_text", "Give a nonblank explanation or repair.")


def validate(plan, drafted_units, output):
    """Schema first; return review contract problems or a separate acceptance.

    All inputs are read-only. Independent critical defects remain blocking
    even if the model reported no issues. A deterministic exact repetition
    is advisory: deciding whether a refrain is effective is editorial work.
    """
    schema = loader.schema_problems("l5_review", output)
    if schema:
        return Acceptance(tuple(schema))
    found = Problems()
    found.extend(reference_problems(output))
    l5_validation._text_problems(output, "$", found)
    if not output["summary"].strip():
        found.add("$.summary", "blank_text", "Give a nonblank review summary.")
    context = context_of(plan.snapshot)
    check = l5_validation._PlanCheck(context, plan.document, Problems())
    actual, deterministic = _draft_index(plan, drafted_units, check)
    deterministic.extend(_coverage(plan, actual, check))
    check.found = found
    for number, issue in enumerate(output["issues"]):
        _review_issue(check, actual, issue, f"$.issues[{number}]", found)
    if found:
        return Acceptance(tuple(found))

    issues = []
    for issue in output["issues"]:
        severity = "critical" if issue["code"] in CRITICAL_CODES else issue["severity"]
        issues.append(
            {**deepcopy(issue), "effective_severity": severity, "blocking": severity == "critical"}
        )
    return Acceptance(
        (),
        {
            "structural_status": "accepted",
            "acceptance_limit": ACCEPTANCE_LIMIT,
            "review_limit": REVIEW_LIMIT,
            "human_approval": False,
            "summary": output["summary"],
            "issues": issues,
            "deterministic_findings": deterministic,
            "blocked": any(row["blocking"] for row in (*issues, *deterministic)),
        },
    )


def problems(plan, drafted_units, output):
    """Gateway repair receives only contract problems, never critical findings."""
    return list(validate(plan, drafted_units, output).problems)
