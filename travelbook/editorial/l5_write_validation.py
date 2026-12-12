"""Structural acceptance of written units against one immutable accepted plan.

The model returns prose and references only. The host supplies all component
metadata and manuscript order. Findings are advisory and never go to the
gateway as repair problems. Persistence must consume the acceptance record
only after revalidating the pinned input, response and gateway provenance.
"""

from copy import deepcopy
from dataclasses import dataclass

from travelbook.catalog.corpus import payload_refs
from travelbook.contracts import loader
from travelbook.contracts.checks import reference_problems
from travelbook.contracts.problems import Problem, Problems, refusal
from travelbook.core.refs import valid_id
from travelbook.core.text import named, unstorable
from travelbook.editorial import l5_validation
from travelbook.editorial.l5_plan import context_of

ACCEPTANCE_LIMIT = l5_validation.ACCEPTANCE_LIMIT
QUOTE_TYPES = frozenset({"T06", "T08"})


@dataclass(frozen=True)
class Acceptance:
    problems: tuple[Problem, ...]
    record: dict | None = None

    def acceptance_record(self):
        """JSON-ready acceptance metadata; never a record of a refused output."""
        if self.problems:
            raise refusal(self.problems)
        return deepcopy(self.record)


def _accepted(**fields):
    return {
        "structural_status": "accepted",
        "acceptance_limit": ACCEPTANCE_LIMIT,
        **fields,
    }


def _unit_ref(unit):
    return f"unit:{unit['local_id']}"


def _allowed_visuals(check, unit, spec):
    # The plan authorizes actual requests, plus the documentary assets
    # explicitly selected by the unit/spec or by those visual requests.
    allowed = set(unit["visual_request_refs"])
    allowed.update(
        ref
        for ref in (*unit["source_refs"], *spec["source_refs"], spec["subject_ref"])
        if ref.startswith("asset:")
    )
    for ident in unit["visual_request_refs"]:
        row = check.requests[ident]
        allowed.update(
            ref
            for ref in (
                row["subject_ref"],
                *row["source_refs"],
                *payload_refs(row["payload"]),
            )
            if ref.startswith("asset:")
        )
    return allowed


def _quote_scope(check, spec, ref):
    """Editorial unit scopes do not manufacture a new factual quote scope.

    A factual subject (e.g. a memory in another topic's unit) still anchors
    a quotation; a claim subject may cite its explicitly linked original.
    The accepted spec alone supplies the scope and subject.
    """
    if not check._compatible_scope(spec["scope_ref"], [ref]):
        return False
    subject = spec["subject_ref"]
    if subject.startswith("answer:"):
        return ref == subject
    if subject.startswith("claim:"):
        return ref in check.rows[subject].get("source_refs", ())
    if subject.startswith(("topic:", "memory:", "asset:", "observation:", "object:")):
        return subject in check.source_scopes[ref]
    return True


def _quote(check, spec, block, path, found):
    if spec["type"] in QUOTE_TYPES and not block["exact_quote"]:
        found.add(f"{path}.exact_quote", "quote_required", "This text type requires exact_quote.")
    if not block["exact_quote"]:
        return
    matches = []
    for ref in block["source_refs"]:
        if not ref.startswith("answer:") or ref not in spec["source_refs"]:
            continue
        row = check.rows.get(ref, {})
        original = row.get("original_text")
        if (
            row.get("status") == "answered"
            and isinstance(original, str)
            and block["text"] in original
        ):
            matches.append(ref)
    if not matches:
        found.add(
            f"{path}.text",
            "invented_quote",
            "Use one contiguous passage of a cited, eligible original answer exactly as stored.",
        )
    elif not any(_quote_scope(check, spec, ref) for ref in matches):
        found.add(
            f"{path}.source_refs",
            "scope_mismatch",
            "The original quotation must belong to the specified factual scope.",
        )


def _band_finding(spec, text, path, band_ranges):
    # The snapshot currently pins band names, not measured word limits.
    # Do not invent template capacity: if a range has not been supplied,
    # preserve the measurement and explicitly report that limitation.
    band = spec["word_band"]
    words = len(text.split())
    bounds = None if band_ranges is None else band_ranges.get(band)
    finding = {"path": path, "spec_local_id": spec["local_id"], "band": band, "words": words}
    if bounds is None:
        return {**finding, "code": "word_band_unmeasured"}
    low, high = bounds
    if type(low) is not int or type(high) is not int or not 0 <= low <= high:
        raise ValueError("A word-band range must be nonnegative and ordered.")
    if not low <= words <= high:
        return {**finding, "code": "word_band", "minimum": low, "maximum": high}
    return None


def _block(check, unit, spec, block, path, found):
    text = block["text"]
    if not text.strip():
        found.add(f"{path}.text", "blank_text", "Write nonblank text.")
    if character := unstorable(text):
        found.add(
            f"{path}.text",
            "unstorable",
            f"The text contains prohibited character {named(character)}.",
        )
    for i, ref in enumerate(block["source_refs"]):
        at = f"{path}.source_refs[{i}]"
        if check.ref(ref, at) and ref not in spec["source_refs"]:
            found.add(
                at, "source_not_allowed", "Use a source authorized by this text specification."
            )
    if all(ref in check.rows for ref in block["source_refs"]) and not check._compatible_scope(
        spec["scope_ref"], block["source_refs"]
    ):
        found.add(f"{path}.source_refs", "scope_mismatch", "Use evidence of the specified scope.")
    allowed = _allowed_visuals(check, unit, spec)
    for i, ref in enumerate(block["visual_links"]):
        at = f"{path}.visual_links[{i}]"
        if check.ref(ref, at) and ref not in allowed:
            found.add(at, "visual_not_allowed", "Link only a visual authorized by the plan.")
    _quote(check, spec, block, path, found)


def _unit_record(check, unit, output, found, band_ranges):
    if output["unit_ref"] != _unit_ref(unit):
        found.add("$.unit_ref", "unit_ref", "Return the unit requested by the host.")
    found.extend(reference_problems(output))
    specs = {spec["local_id"]: spec for spec in unit["texts"]}
    matched = {}
    findings = []
    for i, block in enumerate(output["blocks"]):
        path = f"$.blocks[{i}]"
        ident = block["spec_local_id"]
        if not valid_id(ident) or ident not in specs:
            found.add(f"{path}.spec_local_id", "unknown_spec", "Use a text spec of this unit.")
            continue
        if ident in matched:
            found.add(f"{path}.spec_local_id", "duplicate_spec", "Fill each text spec once.")
            continue
        spec = specs[ident]
        _block(check, unit, spec, block, path, found)
        matched[ident] = {
            **deepcopy(block),
            **{key: spec[key] for key in ("type", "role", "subject_ref", "scope_ref", "word_band")},
        }
        note = _band_finding(spec, block["text"], f"{path}.text", band_ranges)
        if note is not None:
            findings.append(note)
    for ident in sorted(specs.keys() - matched.keys()):
        found.add("$.blocks", "missing_spec", f"Supply the text specification {ident}.")
    # Canonical component sequence follows the plan; raw gateway response
    # stays untouched for digest verification. No semantic reordering.
    return _accepted(
        unit_ref=_unit_ref(unit),
        blocks=[matched[ident] for ident in specs if ident in matched],
        findings=findings,
    )


def _coverage(check, units, records):
    """Use actual block citations where written, planned citations elsewhere.

    The individual unit gate catches loss of indispensable protected
    material. The complete manuscript gate replaces every unit, so two
    units cannot both drop a source on the assumption the other kept it.
    Fixed visual requests still cover selected heroes, even in empty units.
    """
    for unit in units:
        record = records.get(_unit_ref(unit))
        if record is None:
            actual = unit
        else:
            actual = {
                **unit,
                "texts": [
                    {
                        **spec,
                        "source_refs": block["source_refs"],
                    }
                    for spec, block in zip(unit["texts"], record["blocks"], strict=True)
                ],
            }
        check.coverage(actual, [check.requests[ref] for ref in unit["visual_request_refs"]])
    check.finish()


def validate(plan, unit_ref, output, *, band_ranges=None):
    """Validate one response; return hard problems separately from findings.

    The caller supplies a structurally accepted plan. Invalid schema must
    be refused before the plan or snapshot is consulted. No live resolver.
    """
    schema = loader.schema_problems("l5_write", output)
    if schema:
        return Acceptance(tuple(schema))
    units = plan.document["units"]
    unit = next((row for row in units if _unit_ref(row) == unit_ref), None)
    if unit is None:
        return Acceptance((Problem("$.unit_ref", "unknown_unit", "Use a unit of the plan."),))
    found = Problems()
    check = l5_validation._PlanCheck(context_of(plan.snapshot), plan.document, found)
    record = _unit_record(check, unit, output, found, band_ranges)
    if not found:
        _coverage(check, units, {unit_ref: record})
    return Acceptance(tuple(found), None if found else record)


def problems(plan, unit_ref, output, *, band_ranges=None):
    """Gateway validator: only hard failures may cause a paid repair."""
    return list(validate(plan, unit_ref, output, band_ranges=band_ranges).problems)


def validate_manuscript(plan, outputs, *, band_ranges=None):
    """Accept the complete ordered set; recompute coverage from actual sources."""
    units = plan.document["units"]
    found = Problems()
    if len(outputs) != len(units):
        found.add(
            "$.units", "unit_count", "Supply every unit, including empty units, exactly once."
        )
        return Acceptance(tuple(found))
    records = {}
    for i, output in enumerate(outputs):
        schema = loader.schema_problems("l5_write", output)
        if schema:
            found.extend(Problem(f"$.units[{i}]{p.path[1:]}", p.code, p.message) for p in schema)
    if found:
        return Acceptance(tuple(found))
    check = l5_validation._PlanCheck(context_of(plan.snapshot), plan.document, found)
    for i, (unit, output) in enumerate(zip(units, outputs, strict=True)):
        local = Problems()
        check.found = local
        record = _unit_record(check, unit, output, local, band_ranges)
        records[_unit_ref(unit)] = record
        found.extend(Problem(f"$.units[{i}]{p.path[1:]}", p.code, p.message) for p in local)
    check.found = found
    if not found:
        _coverage(check, units, records)
    return Acceptance(
        tuple(found),
        None if found else _accepted(units=[records[_unit_ref(unit)] for unit in units]),
    )
