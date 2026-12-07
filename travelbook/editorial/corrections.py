"""Preview and apply explicit source exclusions/protections under one trip lock.

The first version is deliberately a closed-interview editorial boundary.
Text corrections and adding stories after entering editing remain separate
work; do not make an old acquisition plan appear current again.
"""

import re

from django.db import transaction

from travelbook.core.errors import conflict, invalid
from travelbook.core.refs import valid_id
from travelbook.editorial import projection, snapshot
from travelbook.editorial.models import EditorialEdit, KnowledgeSnapshot
from travelbook.interview import session
from travelbook.jobs import services as jobs
from travelbook.trips import services as trips

_HEX = re.compile(r"[0-9a-f]{64}")


def _request(revision, exclude, protect, preview_hash, key, correction_answer_ref):
    if type(revision) is not int or revision < 1:
        raise invalid("Provide expected_revision.")
    if not isinstance(exclude, list) or not isinstance(protect, list):
        raise invalid("Provide lists of source references.")
    if not isinstance(correction_answer_ref, str):
        raise invalid("Provide a correction answer reference.")
    if not exclude and not protect and not correction_answer_ref:
        raise invalid("Choose at least one source edit.")
    if any(not isinstance(ref, str) for ref in [*exclude, *protect]):
        raise invalid("Provide source references as strings.")
    if preview_hash is not None and (
        not isinstance(preview_hash, str) or not _HEX.fullmatch(preview_hash)
    ):
        raise invalid("Provide the confirmed preview hash.")
    if preview_hash is not None and not valid_id(key):
        raise invalid("Provide a valid Idempotency-Key.")
    return {
        "expected_revision": revision,
        "exclude": sorted(exclude),
        "protect": sorted(protect),
        "preview_hash": preview_hash,
        "correction_answer_ref": correction_answer_ref,
    }


def _confirmed_replacement(data, ref):
    if not ref.startswith("answer:"):
        raise invalid("Choose a correction answer.")
    original = snapshot.read_ref(data, ref)
    target = original.get("corrects_claim_ref")
    if not target or original.get("interpretation_status") != "succeeded":
        raise conflict("The text correction has not been interpreted.")
    replacements = [
        row["claim_ref"]
        for row in data["claims"]
        if row["supersedes_ref"] == target and ref in row["source_refs"]
    ]
    if len(replacements) != 1 or target not in data["excluded_refs"]:
        raise conflict("The text correction has no active grounded replacement.")
    return {"answer_ref": ref, "supersedes_ref": target, "replacement_ref": replacements[0]}


def _preview(base, *, exclude, protect, correction_answer_ref=""):
    if base.data["pending_originals"]:
        raise conflict(
            "Finish interpreting the saved originals before editing.",
            {"pending_originals": base.data["pending_originals"]},
        )
    candidate = projection.apply(base.data, exclude=exclude, protect=protect)
    correction = None
    if correction_answer_ref:
        correction = _confirmed_replacement(candidate, correction_answer_ref)
        prior = candidate.get("confirmed_text_corrections", [])
        if any(row["answer_ref"] == correction_answer_ref for row in prior):
            raise conflict("This text correction is already confirmed.")
        candidate["confirmed_text_corrections"] = [*prior, correction]
    if correction is None and (
        candidate["excluded_refs"] == base.data["excluded_refs"]
        and candidate["protected_refs"] == base.data["protected_refs"]
    ):
        raise conflict("The proposed edit makes no change.")
    candidate["source_revision"] = base.data.get("source_revision", base.data["revision"])
    candidate["revision"] = base.revision.number + 1
    candidate["parent_snapshot_hash"] = base.content_hash
    old_omissions = set(base.data["excluded_refs"])
    summary = {
        "preview_hash": snapshot.digest(candidate),
        "revision": base.revision.number,
        "next_revision": candidate["revision"],
        "source_snapshot_hash": base.content_hash,
        "omissions": [row for row in candidate["omissions"] if row["ref"] not in old_omissions],
        "protected_refs": candidate["protected_refs"],
        "source_complete": candidate["source_complete"],
        "diagnostics": candidate["diagnostics"],
        "text_correction": correction,
    }
    return candidate, summary


@transaction.atomic
def edit(
    user,
    trip_id,
    *,
    revision,
    exclude,
    protect,
    preview_hash=None,
    key=None,
    correction_answer_ref="",
):
    """Without a hash return the exact proposal; with a hash commit it once."""
    request = _request(revision, exclude, protect, preview_hash, key, correction_answer_ref)
    body_hash = snapshot.digest(request)
    trip = trips.get_trip(user, trip_id)
    current = trips.revision_in_force(trip)
    if preview_hash is not None:
        prior = EditorialEdit.objects.filter(trip=trip, key=key).first()
        if prior is not None:
            if prior.body_hash != body_hash:
                raise conflict("This idempotency key was already used for a different edit.")
            return prior.response
    if current.number != revision:
        raise conflict("The trip changed.", {"revision": current.number})
    trip.refresh_from_db(fields=["phase"])
    if trip.phase not in {"interview_closed", "editing"}:
        raise conflict("Close the interview before editing the source.")
    if revision >= 32767:
        raise conflict("The revision limit is reached.")
    base = snapshot.capture(user, trip_id, revision=revision)
    candidate, summary = _preview(
        base, exclude=exclude, protect=protect, correction_answer_ref=correction_answer_ref
    )
    if preview_hash is None:
        return {**summary, "applied": False}
    if preview_hash != summary["preview_hash"]:
        raise conflict("The source changed. Review the new preview.", summary)
    stamp = trips.advance_for_editorial_edit(trip, revision=revision)
    result = KnowledgeSnapshot.objects.create(
        trip=trip,
        revision=stamp,
        schema_version=base.schema_version,
        content_hash=summary["preview_hash"],
        data=candidate,
    )
    invalidated = jobs.invalidate_prior(trip, revision=stamp.number)
    response = {
        **summary,
        "applied": True,
        "revision": stamp.number,
        "snapshot_id": str(result.pk),
        "invalidated_jobs": invalidated,
    }
    EditorialEdit.objects.create(
        trip=trip,
        source=base,
        result=result,
        key=key,
        body_hash=body_hash,
        changes=request,
        response=response,
    )
    return response


@transaction.atomic
def submit_text(user, trip_id, *, revision, key, text, corrects_claim_ref, scope_ref=""):
    """Save an explicit user correction through the already validated L4 path.

    A completed interpretation can be sealed by the existing preview/confirm
    transaction. Never mark a pending or failed interpretation confirmed.
    """
    if not isinstance(corrects_claim_ref, str) or not corrects_claim_ref.startswith("claim:"):
        raise invalid("Choose a fact to correct.")
    trip = trips.get_trip(user, trip_id)
    stamp = trips.revision_in_force(trip)
    fields = {
        "revision": revision,
        "key": key,
        "text": text,
        "scope_ref": scope_ref,
        "corrects_claim_ref": corrects_claim_ref,
    }
    receipt = session.replay_story(user, trip_id, **fields)
    if receipt is None:
        if stamp.number != revision:
            raise conflict("The trip changed.", {"revision": stamp.number})
        trip.refresh_from_db(fields=["phase"])
        if trip.phase != "interview_closed":
            raise conflict("Text corrections currently require the closed source interview.")
        # Retain the pre-correction snapshot for audit before L4 changes claims.
        snapshot.capture(user, trip_id, revision=stamp.number)
        receipt = session.story(user, trip_id, **fields)
    ref = f"answer:{receipt['answer_id']}"
    queued = [
        row
        for row in jobs.operation_records(trip, revision=revision, operation="l4")
        if row["payload"].get("ref") == ref
    ]
    if len(queued) != 1:
        raise conflict("The correction has no unique interpretation job.")
    return {
        **receipt,
        "correction_answer_ref": ref,
        "job_id": queued[0]["job_id"],
    }
