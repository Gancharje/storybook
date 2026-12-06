"""Durable L2 plan, independent chunks and final reconciliation."""

import hashlib
import json

from django.db import transaction

from travelbook.gateway.prompts import build_prompt, input_digest
from travelbook.gateway.services import accepted_provenance, complete, grouping_context_limit
from travelbook.jobs import services as jobs
from travelbook.jobs.interface import JobFailure, PreparedResult
from travelbook.knowledge import thematic
from travelbook.knowledge.models import GroupingPart, GroupingRun
from travelbook.trips import services as trips


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _enqueue(trip, revision, config, payload, version, digest):
    return jobs.enqueue(
        trip,
        revision=revision,
        operation="l2",
        input_hash=_hash([payload, digest]),
        prompt_version=version,
        config_version=config,
        payload=payload,
    )


def schedule(trip, *, revision, config_version):
    """Called from L1 barrier commit; no provider work under row locks."""
    return _enqueue(trip, revision, config_version, {"mode": "plan"}, "l2-plan-v1", str(revision))


def _corpus(job):
    corpus = thematic.assemble(job.trip, revision=job.revision)
    job.trip.refresh_from_db(fields=["phase"])
    if job.trip.phase != "grouping":
        raise JobFailure("invalid_contract")
    return corpus


def _plan(job):
    corpus = _corpus(job)
    bound = grouping_context_limit(job.config_version)
    try:
        parts = thematic.partition(corpus, max_bytes=bound)
    except thematic.ContextLimit:
        raise JobFailure("invalid_contract") from None

    def apply():
        if _corpus(job).digest != corpus.digest:
            raise JobFailure("invalid_contract")
        stamp = trips.revision_in_force(job.trip, expected_revision=job.revision)
        if GroupingRun.objects.filter(trip=job.trip, revision=stamp).exists():
            raise JobFailure("invalid_contract")
        run = GroupingRun.objects.create(
            trip=job.trip,
            revision=stamp,
            corpus_hash=corpus.digest,
            config_version=job.config_version,
            max_bytes=bound,
            manifest=[],
        )
        mode = "global" if len(parts) == 1 else "chunk"
        for index, part in enumerate(parts):
            selector = "global" if mode == "global" else f"chunk-{index}"
            request = thematic.request_for(part, selector=selector)
            payload = {"mode": mode, "run_id": str(run.pk), "index": index}
            child = _enqueue(
                job.trip,
                job.revision,
                run.config_version,
                payload,
                request.prompt_version,
                input_digest(request),
            )
            run.manifest.append(
                {
                    "analysis_ids": list(part.analysis_ids),
                    "digest": part.digest,
                    "job_id": str(child.pk),
                }
            )
            if mode == "global":
                run.final_job_id = child.pk
        run.save(update_fields=["manifest", "final_job_id"])
        return {"run_id": str(run.pk), "parts": len(parts), "mode": mode}

    return PreparedResult(apply)


def _load(job):
    corpus = _corpus(job)
    run = GroupingRun.objects.filter(
        pk=job.payload.get("run_id"), trip=job.trip, revision__number=job.revision
    ).first()
    if (
        run is None
        or run.corpus_hash != corpus.digest
        or run.config_version != job.config_version
        or grouping_context_limit(job.config_version) != run.max_bytes
    ):
        raise JobFailure("invalid_contract")
    by_id = dict(zip(corpus.analysis_ids, corpus.photos, strict=True))
    parts = []
    for item in run.manifest:
        ids = tuple(item["analysis_ids"])
        if any(ref not in by_id for ref in ids):
            raise JobFailure("invalid_contract")
        part = thematic.Corpus(corpus.language, tuple(by_id[ref] for ref in ids), ids)
        if part.digest != item["digest"]:
            raise JobFailure("invalid_contract")
        parts.append(part)
    if tuple(ref for part in parts for ref in part.analysis_ids) != corpus.analysis_ids:
        raise JobFailure("invalid_contract")
    return run, corpus, tuple(parts)


def _responses(run):
    rows = list(run.parts.order_by("position"))
    if len(rows) != len(run.manifest):
        raise JobFailure("invalid_contract")
    for index, row in enumerate(rows):
        if row.position != index or str(row.job_id) != run.manifest[index]["job_id"]:
            raise JobFailure("invalid_contract")
        accepted_provenance(
            run.trip,
            row.model_call_id,
            revision=run.revision.number,
            operation="l2",
            job_id=row.job_id,
        )
    return [row.response for row in rows]


def _prepare_request(job, run, corpus, parts):
    mode = job.payload.get("mode")
    if mode == "reconcile":
        if run.final_job_id != job.pk or len(parts) < 2:
            raise JobFailure("invalid_contract")
        try:
            request = thematic.reconciliation_request(
                corpus, parts, _responses(run), max_bytes=run.max_bytes
            )
        except thematic.ContextLimit:
            raise JobFailure("invalid_contract") from None
        scope = corpus
    else:
        index = job.payload.get("index")
        if (
            type(index) is not int
            or not 0 <= index < len(parts)
            or run.manifest[index]["job_id"] != str(job.pk)
            or mode != ("global" if len(parts) == 1 else "chunk")
        ):
            raise JobFailure("invalid_contract")
        scope = parts[index]
        request = thematic.request_for(
            scope, selector="global" if mode == "global" else f"chunk-{index}"
        )
    if (
        thematic.context_size(request) > run.max_bytes
        or request.prompt_version != job.prompt_version
    ):
        raise JobFailure("invalid_contract")
    # Reconciliation's job key is derived from the exact committed chunk set;
    # all other model jobs bind the exact input digest.
    digest = (
        _hash([run.corpus_hash, run.manifest, _responses(run)])
        if mode == "reconcile"
        else input_digest(request)
    )
    if job.input_hash != _hash([job.payload, digest]):
        raise JobFailure("invalid_contract")
    return request, scope


def prepare(job, *, completer=complete):
    if job.payload.get("mode") == "plan":
        return _plan(job)
    run, corpus, parts = _load(job)
    request, scope = _prepare_request(job, run, corpus, parts)
    answer = completer(
        request,
        trip=job.trip,
        job=job,
        schema="l2",
        validate=lambda output: thematic.problems(scope, output),
    )

    def apply():
        current, current_corpus, current_parts = _load(job)
        current_request, _ = _prepare_request(job, current, current_corpus, current_parts)
        if input_digest(current_request) != input_digest(request):
            raise JobFailure("invalid_contract")
        if job.payload["mode"] == "chunk":
            accepted_provenance(
                job.trip,
                answer.model_call_id,
                revision=job.revision,
                operation="l2",
                job_id=job.id,
            )
            if thematic.problems(scope, answer.data):
                raise JobFailure("invalid_contract")
            GroupingPart.objects.create(
                run=current,
                position=job.payload["index"],
                job_id=job.pk,
                model_call_id=answer.model_call_id,
                response=dict(answer.data),
            )
            if current.parts.count() == len(parts):
                # Commit the final job even if its compact context is too large:
                # it will fail visibly before any network call, not lose this chunk.
                payload = {"mode": "reconcile", "run_id": str(current.pk)}
                version = thematic.request_for(corpus).prompt_version
                digest = _hash([current.corpus_hash, current.manifest, _responses(current)])
                final = _enqueue(
                    job.trip, job.revision, current.config_version, payload, version, digest
                )
                current.final_job_id = final.pk
                current.save(update_fields=["final_job_id"])
            return {"run_id": str(current.pk), "part": job.payload["index"]}
        result = thematic.accept(
            job.trip, revision=job.revision, corpus=current_corpus, answer=answer, job=job
        )
        trips.advance_after_grouping(job.trip, revision=job.revision)
        source = thematic.initial_interview_source(job.trip, revision=job.revision)
        next_job = jobs.enqueue(
            job.trip,
            revision=job.revision,
            operation="l3",
            input_hash=thematic.interview_source_hash(source),
            prompt_version=build_prompt("l3", {}).prompt_version,
            config_version=job.config_version,
            payload={"snapshot_id": str(result.pk)},
        )
        return {"snapshot_id": str(result.pk), "next": "l3", "job_id": str(next_job.pk)}

    return PreparedResult(apply)


def worker_prepare(job):
    if job.payload.get("mode") != "plan" and job.config_version == "offline-fixture-v1":
        raise JobFailure("budget_paused", safe_to_retry=True, paused=True)
    return prepare(job)


@transaction.atomic
def status(trip):
    """Only queue counters and public safe retry targets."""
    stage = jobs.progress(trip)
    return {
        "counts": stage["stages"].get("l2", {}),
        "errors": [item for item in stage["errors"] if item["operation"] == "l2"],
        "retryable_jobs": [item for item in stage["retryable_jobs"] if item["operation"] == "l2"],
    }
