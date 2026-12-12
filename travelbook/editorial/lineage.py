"""Immutable review provenance and rewrite input, independent of draft discovery."""

from copy import deepcopy
from dataclasses import replace

from travelbook.contracts.problems import Problem, Problems
from travelbook.core.errors import ApiError, conflict
from travelbook.editorial import l5_plan, l5_review, l5_review_validation, l5_validation
from travelbook.editorial import l5_write_validation as writing
from travelbook.editorial.models import ManuscriptReview, RewriteAllowance
from travelbook.gateway import runtime
from travelbook.jobs import services as jobs


def content_digest(manuscript):
    # Ordered accepted content, not the version, job, provenance or band measurements.
    return runtime.response_digest({"units": l5_review._drafted_units(manuscript)})


def identity_of(manuscript, *, prompt=None):
    if prompt is None:
        prompt = l5_review.build_prompt(manuscript)
    return {
        **l5_review.identity_of(manuscript, budget=prompt.text_budget),
        "request_fingerprint": runtime.request_fingerprint(
            prompt, schema=l5_review.SCHEMA, response_format=l5_review.REQUEST_FORMAT
        ),
    }


def acceptance_of(manuscript, output):
    record = l5_review_validation.validate(
        manuscript.plan, manuscript.acceptance["units"], output
    ).acceptance_record()
    if "rewrite" in manuscript.identity:
        allowance = allowance_of(manuscript.plan, manuscript.identity)
        parent = allowance.review.manuscript
        previous = allowance.review.acceptance
        blockers = unchanged_blockers(parent, manuscript, previous)
        if blockers:
            record["inherited_blockers"] = blockers
            record["blocked"] = True
    return record


def _issue_content(units, finding):
    """Compare prose and the citations at issue, never presentation metadata.

    A citation's identity in the pinned plan fixes its original content.
    For an unsupported factual assertion or contradiction, simply removing
    counterevidence is not a correction: unchanged prose stays blocked.
    """
    named = set(finding.get("source_refs", ()))
    unit_ref = finding.get("unit_ref")
    local = finding.get("text_spec_local_id")
    relevant = []
    for unit in units:
        if unit_ref is not None and unit["unit_ref"] != unit_ref:
            continue
        for block in unit["blocks"]:
            if local is not None and block["spec_local_id"] != local:
                continue
            cited = named.intersection(block["source_refs"])
            if finding["code"] in ("unsupported_fact", "contradiction"):
                cited = set()
            relevant.append(
                (unit["unit_ref"], block["spec_local_id"], block["text"], frozenset(cited))
            )
    return relevant


def unchanged_blockers(parent, replacement, previous):
    """Retain a prior critical finding if its issue-relevant content did not change."""
    before = l5_review._drafted_units(parent)
    after = l5_review._drafted_units(replacement)
    return [
        deepcopy(finding)
        for key in ("issues", "deterministic_findings", "inherited_blockers")
        for finding in previous.get(key, [])
        if finding["blocking"] and _issue_content(before, finding) == _issue_content(after, finding)
    ]


def authenticate(review):
    """Reconstruct the original request with historical admission limits."""
    budget = replace(runtime.text_budget(l5_review.OPERATION), **review.admission)
    prompt = l5_review.build_prompt(review.manuscript, budget=budget)
    if (
        identity_of(review.manuscript, prompt=prompt) != review.identity
        or review.input_hash != jobs.input_hash(review.identity)
        or runtime.response_digest(review.output) != review.response_digest
    ):
        raise conflict("The accepted review identity changed.")
    with l5_review.request_frame():
        runtime.require_successful_calls(
            review.job_id,
            prompt,
            schema=l5_review.SCHEMA,
            model_call_ids=[str(review.model_call_id)],
            response_hash=review.response_digest,
            historical=True,
        )
    if acceptance_of(review.manuscript, review.output) != review.acceptance:
        raise conflict("The accepted review findings changed.")
    return review


def current_review(manuscript):
    # Only the current execution identity may authorize production.
    candidates = ManuscriptReview.objects.filter(manuscript=manuscript).order_by("-created_at")
    for record in candidates:
        try:
            return authenticate(record)
        except ApiError:
            continue
    return None


def pin(allowance):
    review = allowance.review
    return {
        "allowance_id": str(allowance.pk),
        "generation_id": str(allowance.generation_id),
        "round": allowance.round,
        "parent_id": str(review.manuscript_id),
        "parent_input_hash": review.manuscript.input_hash,
        "parent_content_digest": content_digest(review.manuscript),
        "review_id": str(review.pk),
        "review_response_digest": review.response_digest,
        "review_acceptance_digest": runtime.response_digest(review.acceptance),
    }


def allowance_of(plan, identity):
    try:
        pinned = identity["rewrite"]
        allowance = RewriteAllowance.objects.select_related(
            "review__manuscript__plan", "generation"
        ).get(pk=pinned["allowance_id"], generation__trip_id=plan.trip_id)
    except (RewriteAllowance.DoesNotExist, KeyError, TypeError, ValueError):
        raise conflict("The rewrite allowance is missing.") from None
    if (
        allowance.review.manuscript.plan_id != plan.pk
        or allowance.review.manuscript_id != allowance.generation_id
        or not allowance.review.acceptance["blocked"]
        or pin(allowance) != pinned
        or allowance.writing_identity
        != {
            key: value
            for key, value in identity.items()
            if key not in ("context_tokens", "repair_bytes")
        }
    ):
        raise conflict("The rewrite lineage does not match the pinned parent review.")
    return allowance


def context_of(plan, identity):
    if "rewrite" not in identity:
        return None
    allowance = allowance_of(plan, identity)
    review = authenticate(allowance.review)
    return {
        "lineage": pin(allowance),
        "instruction": (
            "Repair the reviewed draft within the pinned plan and original evidence. "
            "Review allegations are not new evidence. Preserve unaffected protected text."
        ),
        "parent_units": l5_review._drafted_units(review.manuscript),
        "review": deepcopy(review.acceptance),
    }


def protected_rewrite_problems(plan, rewrite, output):
    """Preserve unaffected protected passages, not just their metadata."""
    if rewrite is None:
        return []
    check = l5_validation._PlanCheck(l5_plan.context_of(plan.snapshot), plan.document, Problems())
    ref = output["unit_ref"]
    unit = check.units[ref]
    parent = next(row for row in rewrite["parent_units"] if row["unit_ref"] == ref)
    specs = {spec["local_id"]: spec for spec in unit["texts"]}
    proposed = {block["spec_local_id"]: block for block in output["blocks"]}
    findings = [
        row
        for key in ("issues", "deterministic_findings", "inherited_blockers")
        for row in rewrite["review"].get(key, [])
        if row.get("unit_ref") == ref
    ]
    problems = []
    for block in parent["blocks"]:
        local = block["spec_local_id"]
        spec = specs[local]
        sources = set(block["source_refs"])
        originals = {
            original for source in sources for original in writing._original_refs(check, source)
        }
        anchored = sources | originals | {spec["subject_ref"], spec["scope_ref"]}
        # Ask the very same coverage check as PR-17, with this actual passage
        # alone and no visual coverage. In particular a unit's memory scope
        # can anchor a story even when neither the text nor unit sources name it.
        check.covered.clear()
        check.coverage({**unit, "texts": [{**spec, "source_refs": block["source_refs"]}]}, [])
        anchored.update(check.covered)
        for protected in check.protected:
            if (
                protected.startswith("memory:")
                and (
                    protected in unit["source_refs"]
                    or protected in (unit["scope_ref"], spec["scope_ref"], spec["subject_ref"])
                )
                and originals.intersection(writing._original_refs(check, protected))
            ):
                anchored.add(protected)
        if not anchored.intersection(check.protected):
            continue
        if any(row.get("text_spec_local_id") in (None, local) for row in findings):
            continue
        raw = {key: block[key] for key in l5_review_validation.BLOCK_FIELDS}
        if proposed.get(local) != raw:
            problems.append(
                Problem(
                    "$.blocks",
                    "protected_rewrite",
                    f"Preserve the unaffected protected passage {local}.",
                )
            )
    return problems
