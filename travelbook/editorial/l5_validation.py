"""Deterministic L5 plan acceptance, against one pinned snapshot only.

A unit local ID names a unit of this output (unit:<local_id>). A text local
ID names a future text request, not an available visual request. Both use
the envelope's single unique local-ID namespace. All other references must
be exact canonical IDs in the frozen selectable index; the reserved trip
scope is allowed only as a subject or scope. No live resolver or ORM read
can enlarge that set. Ordering and meaning remain the editor's decisions.
"""

from travelbook.catalog.corpus import payload_refs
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
# R1: only representable protection is mandatory. Other protections
# remain in the snapshot and still forbid explicit exclusion.
STORY_KINDS = ("memory:", "claim:")


def _has_words(row):
    if row.get("status", "answered") != "answered":
        return False
    if row.get("corrected_text") or row.get("original_text"):
        return True
    # A photo-choice label is not a textual recollection.
    return bool(row.get("option_labels")) and not (row.get("hero_ref") or row.get("context_ref"))


def _is_visual(row):
    return row.get("type", "").startswith(("V", "I"))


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
        self.units = {f"unit:{unit['local_id']}": unit for unit in output["units"]}
        self.source_scopes = self._source_scopes(context)
        self.requests = {row["ref"]: row for row in context["available_component_requests"]}
        self.capabilities = context["component_capabilities"]
        self.bands = context["text_capacity_bands"]
        self.protected = set(context["protected_refs"])
        self.excluded = set(context["excluded_refs"])
        self.selected = set(self.units)
        self.covered = set()

    def _source_scopes(self, context):
        """Explicit evidence relationships, without following editorial placement.

        A photo and its details inherit its topic memberships. An answer or
        claim keeps its own scope, and may also be used in a memory that
        explicitly cites it. Do not spread scope through arbitrary links.
        """
        scopes = {ident: {ident} for ident in self.rows}
        for ident, row in self.rows.items():
            scopes[ident].update(
                ref
                for ref in (row.get("scope_ref"), row.get("topic_ref"), row.get("memory_ref"))
                if ref
            )
            subject = row.get("subject_ref", "")
            if subject.startswith(("asset:", "memory:", "topic:")):
                scopes[ident].add(subject)
        for topic in context["topics"]:
            for asset in topic.get("asset_refs", ()):
                if asset in scopes:
                    scopes[asset].add(topic["ref"])
            for obj in topic.get("object_refs", ()):
                if obj in scopes:
                    scopes[obj].add(topic["ref"])
            for member in topic.get("memberships", ()):
                ident = member.get("object_ref") or member.get("asset_ref")
                if ident in scopes:
                    scopes[ident].add(topic["ref"])
        for memory in context["memories"]:
            ident = memory["ref"]
            scopes[ident].update(memory.get("topic_refs", ()))
            scopes[ident].update(memory.get("event_asset_ids", ()))
            # Event photos can support text about this memory; context
            # photos cannot be promoted to event evidence by proximity.
            sources = (
                *memory.get("original_answer_refs", ()),
                *memory.get("claim_refs", ()),
                *memory.get("event_asset_ids", ()),
            )
            for source in sources:
                if source in scopes:
                    scopes[source].add(ident)
        for photo in context["photo_descriptions"]:
            for detail in (*photo["observations"], *photo["objects"]):
                scopes[detail["ref"]].update(scopes[photo["ref"]])
        return scopes

    def _compatible_scope(self, scope, sources):
        if scope == CONTEXT:
            # The reserved global scope may synthesize material across topics.
            return True
        if scope in self.units:
            # Local units are editorial containers, not new factual scopes.
            return set(sources) <= set(self.units[scope]["source_refs"])
        return all(scope in self.source_scopes.get(ref, ()) for ref in sources)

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
        if row is None or not _is_visual(row):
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
                *payload_refs(request["payload"]),
            }
            self.selected.update(dependencies)
            pending.extend(ref for ref in dependencies if ref in self.requests)
        return row

    def text(self, text, path):
        self.select(text["subject_ref"], f"{path}.subject_ref", local=True)
        self.select(text["scope_ref"], f"{path}.scope_ref", local=True)
        self.selects(text["source_refs"], f"{path}.source_refs")
        scope = text["scope_ref"]
        if (
            (scope in self.units or scope == CONTEXT or self.index.get(scope) == "material")
            and all(self.index.get(ref) == "material" for ref in text["source_refs"])
            and not self._compatible_scope(scope, text["source_refs"])
        ):
            self.found.add(
                f"{path}.scope_ref", "scope_mismatch", "The scope must relate to the cited sources."
            )
        if text["type"] in STORY_TYPES:
            for number, ref in enumerate(text["source_refs"]):
                # Declined answers supply no story. R1 permits leaving them
                # unused; it does not make them substantive protected sources.
                if (
                    ref in self.protected
                    and ref.startswith("answer:")
                    and self.rows.get(ref, {}).get("status", "answered") != "answered"
                ):
                    self.found.add(
                        f"{path}.source_refs[{number}]",
                        "ineligible_story_source",
                        f"{ref} is a declined answer, not protected story evidence.",
                    )
        allowed = self.capabilities.get(text["type"], {}).get("slot_roles", ())
        if text["role"] not in allowed:
            self.found.add(f"{path}.role", "text_role", "Use a role allowed by the pinned type.")
        if text["word_band"] not in self.bands:
            self.found.add(f"{path}.word_band", "word_band", "Use a pinned text capacity band.")

    def _story_source(self, ref):
        return ref.startswith(STORY_KINDS) or (
            ref.startswith("answer:") and _has_words(self.rows.get(ref, {}))
        )

    def _requires_coverage(self, ref):
        if ref.startswith(("asset:", *STORY_KINDS)):
            return True
        row = self.rows.get(ref, {})
        if ref.startswith("answer:"):
            return _has_words(row) or (
                row.get("status", "answered") == "answered" and bool(row.get("hero_ref"))
            )
        return ref.startswith("request:") and _is_visual(row)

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
        self.covered.update(ref for ref in sources & story_sources if self._story_source(ref))
        # An answer that chose a hero without words may be used through
        # that exact photograph; a textual story needs actual text sources.
        for ident in sources:
            row = self.rows.get(ident, {})
            if (
                ident.startswith("answer:")
                and row.get("status", "answered") == "answered"
                and not _has_words(row)
                and row.get("hero_ref") in heroes
            ):
                self.covered.add(ident)
        for ident in self.protected:
            row = self.rows.get(ident, {})
            if ident.startswith("memory:"):
                originals = {
                    ident,
                    *(
                        ref
                        for ref in row.get("original_answer_refs", ())
                        if self._story_source(ref)
                    ),
                }
                # A memory may be developed elsewhere than its triggering topic.
                anchored = ident in sources or unit["scope_ref"] == ident
                if any(
                    (anchored or text["subject_ref"] == ident or text["scope_ref"] == ident)
                    and originals & set(text["source_refs"])
                    for text in stories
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
            if not item["reason"].strip():
                self.found.add(
                    f"$.exclusions[{number}].reason", "empty_reason", "Give a reason for omission."
                )
            if ident in seen:
                self.found.add(path, "duplicate", "An exclusion is recorded only once.")
            seen.add(ident)
            if ident in self.protected:
                self.found.add(path, "protected_exclusion", "Protected material cannot be omitted.")
            if ident in self.selected:
                self.found.add(path, "selected_excluded", "Selected material cannot be excluded.")
            self.ref(ident, path, exclusion=True)

    def finish(self):
        required = {ref for ref in self.protected if self._requires_coverage(ref)}
        for ident in sorted(required - self.covered):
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
