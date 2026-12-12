"""Structural acceptance of written units against one immutable accepted plan.

The model returns prose and references only. The host supplies all component
metadata and manuscript order. Findings are advisory and never go to the
gateway as repair problems. Persistence must consume the acceptance record
only after revalidating the pinned input, response and gateway provenance.
"""

import hashlib
import json
from copy import deepcopy
from dataclasses import dataclass

from travelbook.catalog.corpus import payload_refs
from travelbook.contracts import loader
from travelbook.contracts.checks import reference_problems
from travelbook.contracts.problems import Problem, Problems, refusal
from travelbook.core.errors import conflict, unprocessable
from travelbook.core.refs import valid_id
from travelbook.core.text import named, unstorable
from travelbook.editorial import l5_validation
from travelbook.editorial.l5_plan import context_of

ACCEPTANCE_LIMIT = l5_validation.ACCEPTANCE_LIMIT
QUOTE_TYPES = frozenset({"T06", "T08"})


@dataclass(frozen=True, slots=True)
class BandPin:
    """Immutable host-approved ranges, bound to the snapshot capacity version.

    Empty ranges explicitly mean unmeasured, not invented template limits.
    The hash travels with the exact request and the acceptance records.
    """

    capacity_version: str
    ranges: tuple[tuple[str, tuple[int, int]], ...]

    @classmethod
    def create(cls, capacity_version, ranges=None):
        if not isinstance(capacity_version, str) or not capacity_version:
            raise ValueError("A text capacity version is required.")
        entries = []
        for band, bounds in sorted((ranges or {}).items()):
            low, high = bounds
            if type(low) is not int or type(high) is not int or not 0 <= low <= high:
                raise ValueError("A word-band range must be nonnegative and ordered.")
            entries.append((band, (low, high)))
        return cls(capacity_version, tuple(entries))

    def _content(self):
        return {
            "capacity_version": self.capacity_version,
            "ranges": {band: list(bounds) for band, bounds in self.ranges},
        }

    @property
    def version(self):
        encoded = json.dumps(self._content(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    def as_json(self):
        return {**self._content(), "version": self.version}

    @classmethod
    def from_json(cls, value):
        try:
            pin = cls.create(value["capacity_version"], value["ranges"])
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            raise ValueError("Invalid word-band pin.") from error
        if pin.as_json() != value:
            raise ValueError("Invalid word-band pin.")
        return pin


def pin_bands(context, *, band_ranges=None, band_pin=None):
    """Select once before payment; use the same pin for acceptance on replay."""
    if band_pin is not None and band_ranges is not None:
        raise ValueError("Supply either new ranges or the recovered pin, not both.")
    if band_pin is None:
        band_pin = BandPin.create(context["text_capacity_version"], band_ranges)
    if (
        band_pin.capacity_version != context["text_capacity_version"]
        or not set(dict(band_pin.ranges)) <= set(context["text_capacity_bands"])
        or BandPin.from_json(band_pin.as_json()) != band_pin
    ):
        raise conflict("The writing word-band configuration does not match the pinned input.")
    return band_pin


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


def _original_refs(check, root):
    """Follow only explicitly authorized original-answer dependency edges."""
    pending = [root]
    seen = set()
    while pending:
        ref = pending.pop()
        if ref in seen or check.index.get(ref) != "material":
            continue
        seen.add(ref)
        row = check.rows[ref]
        if ref.startswith("answer:"):
            yield ref
        elif ref.startswith("memory:"):
            pending.extend(reversed(row.get("original_answer_refs", ())))
        elif ref.startswith("claim:"):
            pending.extend(reversed(row.get("source_refs", ())))


def _originals(check, spec, cited):
    """Only original authored words, never corrections or displayed options.

    Answer.original() is broader for upstream use. Selecting a displayed
    label is not authorship of a spoken quotation; L5 does not quote labels.
    Each result retains its authorized citation root as well as the answer.
    """
    for root in cited:
        if root not in spec["source_refs"]:
            continue
        for ref in _original_refs(check, root):
            row = check.rows[ref]
            text = row.get("original_text")
            if row.get("status") == "answered" and isinstance(text, str) and text.strip():
                yield root, ref, text


def _anchor(check, subject, root, ref, seen=frozenset()):
    if subject in seen:
        return False
    if subject == l5_validation.CONTEXT:
        return True
    if subject.startswith("answer:"):
        return ref == subject
    if subject.startswith("claim:"):
        return ref in _original_refs(check, subject)
    if subject in check.requests:
        scope = check.requests[subject]["scope_ref"]
        return _anchor(check, scope, root, ref, seen | {subject})
    if subject in check.units:
        unit = check.units[subject]
        if root not in unit["source_refs"]:
            return False
        return _anchor(check, unit["scope_ref"], root, ref, seen | {subject})
    return subject in check.source_scopes.get(ref, ())


def _quote_scope(check, spec, root, ref):
    """The citation root fits the editorial scope; the original fits the facts."""
    scope = spec["scope_ref"]
    if scope in check.units:
        if not check._compatible_scope(scope, [root]):
            return False
    elif not _anchor(check, scope, root, ref):
        return False
    return _anchor(check, spec["subject_ref"], root, ref)


def require_quote_inputs(context, document):
    """An impossible mandatory quote blocks the whole batch before admission."""
    check = l5_validation._PlanCheck(context, document, Problems())
    for unit in document["units"]:
        for spec in unit["texts"]:
            if spec["type"] not in QUOTE_TYPES:
                continue
            if not any(
                _quote_scope(check, spec, root, ref)
                for root, ref, _ in _originals(check, spec, spec["source_refs"])
            ):
                raise unprocessable(
                    "quote_unavailable",
                    "A required quotation has no eligible original in its pinned scope.",
                    {"unit_ref": _unit_ref(unit), "spec_local_id": spec["local_id"]},
                )


def _quote(check, spec, block, path, found):
    if spec["type"] in QUOTE_TYPES and not block["exact_quote"]:
        found.add(f"{path}.exact_quote", "quote_required", "This text type requires exact_quote.")
    if not block["exact_quote"]:
        return
    matches = [
        (root, ref)
        for root, ref, original in _originals(check, spec, block["source_refs"])
        if block["text"] in original
    ]
    if not matches:
        found.add(
            f"{path}.text",
            "invented_quote",
            "Use one contiguous passage of a cited, eligible original answer exactly as stored.",
        )
    elif not any(_quote_scope(check, spec, root, ref) for root, ref in matches):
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


def _unit_record(check, unit, output, found, band_pin):
    band_ranges = dict(band_pin.ranges)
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
        band_pin=band_pin.as_json(),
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


def validate(plan, unit_ref, output, *, band_ranges=None, band_pin=None, prior_outputs=()):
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
    context = context_of(plan.snapshot)
    band_pin = pin_bands(context, band_ranges=band_ranges, band_pin=band_pin)
    check = l5_validation._PlanCheck(context, plan.document, found)
    record = _unit_record(check, unit, output, found, band_pin)
    if not found:
        records = {unit_ref: record}
        # Only the authenticated, contiguous earlier responses belong here.
        # All still-unwritten units retain their planned coverage.
        for earlier, previous in zip(units, prior_outputs, strict=False):
            if _unit_ref(earlier) == unit_ref:
                found.add("$.unit_ref", "unit_order", "Prior writing must precede this unit.")
                break
            schema = loader.schema_problems("l5_write", previous)
            if schema:
                found.extend(schema)
                break
            records[_unit_ref(earlier)] = _unit_record(check, earlier, previous, found, band_pin)
        if not found:
            _coverage(check, units, records)
    return Acceptance(tuple(found), None if found else record)


def problems(plan, unit_ref, output, *, band_ranges=None, band_pin=None, prior_outputs=()):
    """Gateway validator: only hard failures may cause a paid repair."""
    result = validate(
        plan,
        unit_ref,
        output,
        band_ranges=band_ranges,
        band_pin=band_pin,
        prior_outputs=prior_outputs,
    )
    return list(result.problems)


def validate_manuscript(plan, outputs, *, band_ranges=None, band_pin=None):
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
    context = context_of(plan.snapshot)
    band_pin = pin_bands(context, band_ranges=band_ranges, band_pin=band_pin)
    check = l5_validation._PlanCheck(context, plan.document, found)
    for i, (unit, output) in enumerate(zip(units, outputs, strict=True)):
        local = Problems()
        check.found = local
        record = _unit_record(check, unit, output, local, band_pin)
        records[_unit_ref(unit)] = record
        found.extend(Problem(f"$.units[{i}]{p.path[1:]}", p.code, p.message) for p in local)
    check.found = found
    if not found:
        _coverage(check, units, records)
    return Acceptance(
        tuple(found),
        None
        if found
        else _accepted(
            units=[records[_unit_ref(unit)] for unit in units], band_pin=band_pin.as_json()
        ),
    )
