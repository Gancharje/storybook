"""Deterministic L5 plan acceptance, against one pinned snapshot only.

A unit local ID names a unit of this output (unit:<local_id>). A text local
ID names a future text request, not an available visual request. Both use
the envelope's single unique local-ID namespace. All other references must
be exact canonical IDs in the frozen selectable index; the reserved trip
scope is allowed only as a subject or scope. No live resolver or ORM read
can enlarge that set. Ordering and meaning remain the editor's decisions.
"""

from travelbook.contracts import loader
from travelbook.contracts.checks import local_id_problems, reference_problems
from travelbook.contracts.problems import Problems
from travelbook.core.refs import TRIP_CONTEXT
from travelbook.core.text import named, unstorable
from travelbook.editorial.l5_plan import context_of

ACCEPTANCE_LIMIT = (
    "Schema, references and structural protected coverage are checked; "
    "factual accuracy, meaningful prose and literary quality require separate review."
)
CONTEXT = str(TRIP_CONTEXT)
STORY_TYPES = frozenset({"T05", "T06", "T07", "T08"})


def _text_problems(value, path, found):
    if isinstance(value, dict):
        for key, item in value.items():
            _text_problems(item, f"{path}.{key}", found)
    elif isinstance(value, list):
        for number, item in enumerate(value):
            _text_problems(item, f"{path}[{number}]", found)
    elif (character := unstorable(value)) is not None:
        found.add(path, "unstorable", f"The text contains prohibited character {named(character)}.")


def _indexed_rows(context):
    """Rows already checked against original source-index paths by context_of."""
    for photo in context["photo_descriptions"]:
        yield photo
        yield photo["analysis"]
        yield from photo["observations"]
        yield from photo["objects"]
    for section in ("topics", "raw_answers", "memories", "claims", "available_component_requests"):
        yield from context[section]


class _PlanCheck:
    def __init__(self, context, output, found):
        self.found = found
        self.rows = {row["ref"]: row for row in _indexed_rows(context)}
        self.index = context["manifest"]["sources"]
        self.units = {f"unit:{unit['local_id']}" for unit in output["units"]}
        self.requests = {row["ref"]: row for row in context["available_component_requests"]}
        self.capabilities = context["component_capabilities"]
        self.bands = context["text_capacity_bands"]
        self.protected = set(context["protected_refs"])
        self.excluded = set(context["excluded_refs"])
        self.selected = set(self.units)
        self.covered = set()

    def ref(self, ident, path, *, local=False, exclusion=False):
        if local and (ident in self.units or ident == CONTEXT):
            return True
        status = self.index.get(ident)
        if status is None:
            self.found.add(path, "unknown_ref", "Use a reference from the pinned input.")
        elif status != "material":
            # A plan can account for an existing explicit editorial exclusion,
            # but a diagnostic record is never an available source.
            if exclusion and ident in self.excluded:
                return True
            self.found.add(path, "nonselectable_ref", "This reference is not selectable.")
        else:
            return True
        return False

    def select(self, ident, path, *, local=False):
        if self.ref(ident, path, local=local):
            self.selected.add(ident)

    def selects(self, values, path):
        for number, ident in enumerate(values):
            self.select(ident, f"{path}[{number}]")

    def visual(self, ident, path):
        if not self.ref(ident, path):
            return None
        row = self.requests.get(ident)
        if row is None or not row["type"].startswith(("V", "I")):
            self.found.add(path, "visual_request", "Select an available visual request.")
            return None
        self.selected.add(ident)
        # Selected requests commit to their existing inputs, not merely the
        # request ID. Follow request dependencies without making new requests.
        pending = [ident]
        seen = set()
        while pending:
            current = pending.pop()
            if current in seen:
                continue
            seen.add(current)
            request = self.requests[current]
            dependencies = {
                request["subject_ref"],
                request["scope_ref"],
                *request["source_refs"],
                *request["dependencies"],
            }
            self.selected.update(dependencies)
            pending.extend(ref for ref in dependencies if ref in self.requests)
        return row

    def text(self, text, path):
        self.select(text["subject_ref"], f"{path}.subject_ref", local=True)
        self.select(text["scope_ref"], f"{path}.scope_ref", local=True)
        self.selects(text["source_refs"], f"{path}.source_refs")
        allowed = self.capabilities.get(text["type"], {}).get("slot_roles", ())
        if text["role"] not in allowed:
            self.found.add(f"{path}.role", "text_role", "Use a role allowed by the pinned type.")
        if text["word_band"] not in self.bands:
            self.found.add(f"{path}.word_band", "word_band", "Use a pinned text capacity band.")

    def coverage(self, unit, visuals):
        sources = set(unit["source_refs"])
        stories = [text for text in unit["texts"] if text["type"] in STORY_TYPES]
        story_sources = {ref for text in stories for ref in text["source_refs"]}
        photos = {
            row["subject_ref"]
            for row in visuals
            if row["type"] == "V01" and row["payload"].get("asset_id") == row["subject_ref"]
        }
        heroes = sources & photos
        self.covered.update(heroes)
        self.covered.update(row["ref"] for row in visuals)
        self.covered.update(
            ref
            for ref in sources & story_sources
            if ref.startswith(("answer:", "memory:", "claim:"))
        )
        # An answer that chose a hero without words may be used through
        # that exact photograph; a textual story needs actual text sources.
        for ident in sources:
            row = self.rows.get(ident, {})
            words = row.get("original_text") or row.get("option_labels")
            words = words or row.get("corrected_text")
            if ident.startswith("answer:") and not words and row.get("hero_ref") in heroes:
                self.covered.add(ident)
        for ident in self.protected:
            row = self.rows.get(ident, {})
            if ident.startswith("memory:"):
                originals = {ident, *row.get("original_answer_refs", ())}
                # A memory may be developed elsewhere than its triggering topic.
                anchored = ident in sources or unit["scope_ref"] == ident
                if any(
                    (anchored or text["subject_ref"] == ident or text["scope_ref"] == ident)
                    and originals & set(text["source_refs"])
                    for text in stories
                ):
                    self.covered.add(ident)
            elif ident.startswith("topic:"):
                if unit["scope_ref"] == ident and (visuals or unit["texts"]):
                    self.covered.add(ident)
            elif ident.startswith("object:"):
                if any(text["subject_ref"] == ident for text in unit["texts"]) or any(
                    visual["subject_ref"] == ident for visual in visuals
                ):
                    self.covered.add(ident)

    def unit(self, unit, path):
        self.select(unit["scope_ref"], f"{path}.scope_ref", local=True)
        self.selects(unit["source_refs"], f"{path}.source_refs")
        self.selects(unit["protected_refs"], f"{path}.protected_refs")
        visuals = []
        for number, ident in enumerate(unit["visual_request_refs"]):
            row = self.visual(ident, f"{path}.visual_request_refs[{number}]")
            if row is not None:
                visuals.append(row)
        for number, text in enumerate(unit["texts"]):
            self.text(text, f"{path}.texts[{number}]")
        self.coverage(unit, visuals)

    def exclusions(self, exclusions):
        seen = set()
        for number, item in enumerate(exclusions):
            ident = item["ref"]
            path = f"$.exclusions[{number}].ref"
            if ident in seen:
                self.found.add(path, "duplicate", "An exclusion is recorded only once.")
            seen.add(ident)
            if ident in self.protected:
                self.found.add(path, "protected_exclusion", "Protected material cannot be omitted.")
            if ident in self.selected:
                self.found.add(path, "selected_excluded", "Selected material cannot be excluded.")
            self.ref(ident, path, exclusion=True)

    def finish(self):
        for ident in sorted(self.protected - self.covered):
            self.found.add(
                "$.units",
                "missing_protected",
                f"Provide substantive visual or story coverage for {ident}; metadata is not use.",
            )


def problems(snapshot, output):
    """Return repair-safe problems; never reorder, repair or persist the plan.

    The snapshot is an input precondition, not part of the untrusted output.
    Invalid or unsupported snapshot shapes block through the prompt assembler.
    A clean result is structural acceptance only (ACCEPTANCE_LIMIT).
    """
    schema = loader.schema_problems("l5_plan", output)
    if schema:
        return schema
    found = Problems()
    found.extend(local_id_problems(output))
    found.extend(reference_problems(output))
    _text_problems(output, "$", found)
    context = context_of(snapshot)
    check = _PlanCheck(context, output, found)
    for number, unit in enumerate(output["units"]):
        check.unit(unit, f"$.units[{number}]")
    check.exclusions(output["exclusions"])
    check.finish()
    return found.items
