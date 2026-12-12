"""Photo analyses: what L1 left for a photo, and whether every photo has it.

Every function names the trip. ``accept`` writes one analysis in the revision
in force and in one transaction: the record, its observations, its object
candidates, the evidence behind them and the requests it asked for. A result
made for another revision gets 409 and nothing is stored. The database allows
one accepted analysis for a photo, the hash of its content and the versions it
was made under: a second run finds that one and writes nothing, and two runs
that come back together take one lock per photo in turn. A job the runner
delivers twice therefore stores nothing twice; what can still grow is said by
``accept``. An analysis under other versions supersedes the earlier generation
of the photo: its observations and object candidates are deactivated in the
transaction that writes the new one, so that exactly one generation is in
force -- the analysis rows and the evidence are written once and stay, and
ending the requests of the earlier generation waits for PR-19.

``coverage`` counts the active photos against their accepted analyses. The
barrier passes only when every active photo has one (spec/01): 17 of 18 and
199 of 200 block, and what is run again is the photos that are not accepted,
never one that is. A photo that is not ready yet (still being normalised) is
counted among the waiting: the barrier refuses while any active photo of the
trip is not ready.

The photos come from the trips module (``trips.services.assets_ready``, the
ones it may analyse, and ``trips.services.assets_active``, every one it
counts). This module never looks at an asset record itself and names a photo
by its typed reference only.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction

from travelbook.contracts.problems import Problems, refusal
from travelbook.contracts.reading import Reader
from travelbook.core.errors import CONFLICT, ApiError, conflict
from travelbook.core.refs import LocalIds, Ref
from travelbook.core.storage import LocalStorage
from travelbook.gateway import runtime
from travelbook.knowledge import l1, refs, services
from travelbook.knowledge.models import ObjectCandidate, Observation, PhotoAnalysis
from travelbook.trips import corpus as trip_corpus
from travelbook.trips import services as trips

PRODUCER = "L1"
# The request for the photo itself, which the host makes with an accepted
# analysis (spec/03): the photo as one of the photos of the trip, no more.
PHOTO_REQUEST_TYPE = "V01"
PHOTO_REQUEST_ROLE = "collection"
PHOTO_REQUEST_PRODUCER = "host"

_HEX = frozenset("0123456789abcdef")

ACCEPTED = PhotoAnalysis.Status.ACCEPTED
FAILED = PhotoAnalysis.Status.FAILED


# --- The photos of a trip, as the trips module hands them -------------------


def field(record: object, name: str) -> object:
    """One field of a record another module returned: a mapping or an object."""
    if isinstance(record, Mapping):
        return record.get(name)
    return getattr(record, name, None)


def asset_ref_of(asset: object) -> str:
    """``asset:<id>``, the typed reference of an asset record. Its ``id`` is the
    id of the reference or the reference itself; nothing else is."""
    ident = field(asset, "id")
    if isinstance(ident, str) and ident.startswith("asset:"):
        ref = ident
    elif isinstance(ident, str | uuid.UUID) and ident:
        ref = f"asset:{ident}"
    else:
        raise ValueError("an asset has an id a reference can name")
    try:
        return str(Ref.parse(ref))
    except ValueError:
        raise ValueError("an asset has an id a reference can name") from None


def content_hash_of(asset: object) -> str:
    """The SHA-256 of the content of an asset record, as the trips module
    computed it."""
    value = field(asset, "content_hash")
    if not isinstance(value, str) or len(value) != 64 or not set(value) <= _HEX:
        raise ValueError("an asset has the SHA-256 of its content")
    return value


def active_assets(trip) -> list:
    """The active, normalised photos of the trip, oldest first."""
    return list(trips.assets_ready(trip))


def active_asset(trip, asset_ref: str) -> object:
    """The one of them that ``asset_ref`` names. 409 ``conflict`` that says
    which when the trip no longer waits for an analysis of it: the photo was
    removed, or is not removed but not ready to be analysed yet (still being
    normalised). The details let the runner tell the two apart, and both from
    a stale revision, which names the revision instead."""
    for asset in active_assets(trip):
        if asset_ref_of(asset) == asset_ref:
            return asset
    if trips.asset_waiting(trip, str(Ref.parse(asset_ref).id)):
        raise conflict(
            "The photo is not ready to be analysed yet.",
            {"asset_ref": asset_ref, "reason": "not_ready"},
        )
    raise conflict(
        "The photo is no longer waiting for an analysis.",
        {"asset_ref": asset_ref, "reason": "removed"},
    )


def admission_scope(job, *, recover=False):
    """The photo identity a job may spend against, read by the jobs registry.

    Jobs without a ready photo retain their existing handling of missing or
    malformed inputs. The real L1 worker checks the ready asset before
    transport; a gateway admission for a named photo must have this scope.
    """
    try:
        ref = Ref.parse(job.payload.get("asset_ref"))
    except (AttributeError, ValueError):
        return None
    if ref.kind != "asset":
        return None
    trip = job.trip
    for asset in active_assets(trip):
        if asset_ref_of(asset) == str(ref):
            digest = content_hash_of(asset)
            try:
                runtime.require_photo_admission(trip.pk, str(ref), digest, job_id=job.pk)
            except ApiError as error:
                # A manual requeue can recover a previously accepted checkpoint
                # without spending. The gateway never opts into this exception.
                from travelbook.knowledge import l1_job

                if not (
                    recover
                    and error.code == "provider_refused"
                    and l1_job.recoverable_checkpoint(job, asset)
                ):
                    raise
            return str(ref), digest
    return None


def private_storage() -> LocalStorage:
    """The private storage of the deployment: where a proxy is read and an
    overlay is written. The one place this module chooses the backend."""
    return LocalStorage(settings.MEDIA_ROOT_PRIVATE)


# The message of a deployment without a model, in both languages of the
# pages: what the progress route and the page send when nothing is configured.
NOT_CONFIGURED = "No model is configured for the analysis. Для анализа не настроена модель."


class NotConfigured(ApiError):
    """No model is configured for L1 (``RUNWARE_MODEL_L1``): nothing can be
    analysed or counted, and the deployment must set one. Not retryable --
    the setting is the deployment's to fix, not the person's to repeat."""

    def __init__(self):
        super().__init__("not_configured", NOT_CONFIGURED, 503, None, retryable=False)


def versions_in_force() -> l1.Versions:
    """The versions an analysis of L1 counts under: the prompt as deployed,
    the contract and the catalog as they are, and the model configured. What
    a page, a route or the barrier of the trip reads."""
    return l1.Versions.current()


# --- Writing an analysis ----------------------------------------------------


def find_accepted(
    trip, asset_ref: str, *, content_hash: str, prompt_version: str, config_version: str
) -> PhotoAnalysis | None:
    """The accepted analysis of the photo for this content and these versions
    -- the analysis in force, the one these versions select -- whichever
    revision it was made in; None when there is none. The database allows one
    per photo, content and versions; the query takes it by its moment."""
    return (
        PhotoAnalysis.objects.filter(
            trip_id=trip.id,
            asset_ref=asset_ref,
            content_hash=content_hash,
            prompt_version=prompt_version,
            config_version=config_version,
            status=ACCEPTED,
        )
        .order_by("created_at")
        .first()
    )


def _provenance(
    *, model_call_id, model_id: str, prompt_version: str, input_hash: str, attempt: int | None
) -> dict:
    """Where the records of an analysis say they come from: identifiers and
    hashes, never what was sent or what came back."""
    value = {
        "producer": PRODUCER,
        "model_call": str(model_call_id),
        "model_id": model_id,
        "prompt_version": prompt_version,
        "input_hash": input_hash,
    }
    if attempt is not None and attempt > 1:
        value["attempt"] = str(attempt)
    return value


def _photo_request(trip, description: str, asset_ref: str):
    """The request for the photo itself, made by the host (spec/03): one per
    generation, carrying that generation's description, so that the analysis
    in force always has a request of its own for its observation. The request
    of a superseded generation is not ended here: ending the requests of a
    superseded generation waits for the lifecycle of the catalog (PR-19)."""
    item = {
        "type": PHOTO_REQUEST_TYPE,
        "role": PHOTO_REQUEST_ROLE,
        "subject_ref": asset_ref,
        "scope_ref": asset_ref,
        "source_refs": [asset_ref],
        "description": description,
        "visual_constraints": [],
        "priority": "normal",
        "payload": {"asset_id": asset_ref},
    }
    return services.create_request(
        trip, item, producer=PHOTO_REQUEST_PRODUCER, path="$.description"
    )


def _linked(model, record, analysis: PhotoAnalysis):
    """``record``, linked to the analysis it was made in. The record is written
    by the service of this module that writes every record of its kind; the
    link is set right after, in the same transaction."""
    model.objects.filter(pk=record.pk).update(analysis=analysis)
    return record


@dataclass(frozen=True, slots=True)
class Applied:
    """What ``accept`` left: the analysis, the local IDs of the response as
    they were mapped, and whether an earlier analysis answered instead."""

    analysis: PhotoAnalysis
    local: LocalIds
    reused: bool


def generation_in_force(
    trip,
    asset_ref: str,
    *,
    content_hash: str,
    prompt_version: str,
    config_version: str,
) -> PhotoAnalysis | None:
    """The accepted analysis of the photo that these versions select, with its
    generation set in force: its records are the active ones and every other
    accepted generation's are not -- whichever version is back (a rollback
    re-activates an earlier generation). None when the photo has no accepted
    analysis under these versions. The one-writer lock is taken for the photo,
    so a job delivered twice answers the same and changes nothing else."""
    with transaction.atomic():
        trips.revision_in_force(trip)
        with _one_writer(trip, asset_ref):
            kept = find_accepted(
                trip,
                asset_ref,
                content_hash=content_hash,
                prompt_version=prompt_version,
                config_version=config_version,
            )
            if kept is not None:
                _chosen(trip, asset_ref, kept)
            return kept


def _chosen(trip, asset_ref: str, chosen: PhotoAnalysis) -> None:
    """``chosen`` is the generation the versions in force select: its records
    are the ones in force and every other accepted generation's are not --
    whichever version is back (a rollback re-activates an earlier generation).
    The rows themselves are written once; only the flag moves, under the
    one-writer lock, and no photo but this one is touched."""
    others = PhotoAnalysis.objects.filter(trip=trip, asset_ref=asset_ref, status=ACCEPTED).exclude(
        pk=chosen.pk
    )
    changed = 0
    for model in (Observation, ObjectCandidate):
        changed += model.objects.filter(analysis__in=others, active=True).update(active=False)
        changed += model.objects.filter(analysis=chosen, active=False).update(active=True)
    if changed:
        trip_corpus.changed(trip)


@contextmanager
def _one_writer(trip, asset_ref: str) -> Iterator[None]:
    """A lock of the database on one photo, held until the transaction around
    it ends. Runs for one photo that come back from the model together take it
    in turn, whatever versions they were made under, and each next one finds
    what the one before wrote."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
            [f"travelbook:photo-analysis:{trip.id}:{asset_ref}"],
        )
    yield


def accept(
    trip,
    response: Mapping[str, Any],
    *,
    asset_ref: str,
    content_hash: str,
    model_call_id,
    model_id: str,
    prompt_version: str,
    config_version: str,
    input_hash: str,
    attempt: int | None = None,
    expected_revision: int | None = None,
) -> Applied:
    """Store one output of L1 for one photo, in the revision in force.

    Raises 422 ``invalid_contract`` for an output or a photo that is refused,
    and 409 when the trip is not at ``expected_revision`` (or was deleted); in
    both cases nothing is stored. When the photo already has an accepted
    analysis for this content and these versions, that one is returned and
    nothing is written -- a job delivered twice stores nothing twice: the
    observations, objects, evidence and requests are written only in the
    transaction that inserts the analysis, and two runs that come back
    together are taken one after the other. A second accepted analysis is made
    only under other versions (another prompt, registry or model), and it
    supersedes the earlier generation of the photo; when the versions in
    force select an earlier generation again, that one comes back into force.
    In both paths, under the lock, the records of the generation the versions
    select are active and every other accepted generation's are not, so that
    exactly one generation is in force, whichever version is back. Each
    generation makes its own request for the photo itself, so the analysis in
    force always has one of its own. The analysis rows and the evidence are
    written once and stay as they were; ending the requests a superseded
    generation made waits for the lifecycle of the catalog (PR-19).
    """
    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        problems = Problems()
        problems.extend(l1.output_problems(response, asset_ref=asset_ref))
        Reader(trip.id, revision.number, None, False, problems).ref(
            asset_ref, ("asset",), "$.asset_id"
        )
        if problems:
            raise refusal(problems)
        provenance_value = _provenance(
            model_call_id=model_call_id,
            model_id=model_id,
            prompt_version=prompt_version,
            input_hash=input_hash,
            attempt=attempt,
        )
        versions = {
            "content_hash": content_hash,
            "prompt_version": prompt_version,
            "config_version": config_version,
        }
        try:
            # One lock and one savepoint: the database refuses a second
            # accepted analysis for the same photo and versions, and
            # everything of this attempt goes with it.
            with _one_writer(trip, asset_ref), transaction.atomic():
                again = find_accepted(trip, asset_ref, **versions)
                if again is not None:
                    _chosen(trip, asset_ref, again)
                    return Applied(again, LocalIds(), True)
                request = _photo_request(trip, response["description"], asset_ref)
                analysis = PhotoAnalysis.objects.create(
                    trip=trip,
                    revision=revision,
                    asset_ref=asset_ref,
                    status=ACCEPTED,
                    description=response["description"],
                    model_call_id=model_call_id,
                    model_id=model_id,
                    input_hash=input_hash,
                    photo_request=request,
                    **versions,
                )
                # This generation is the one the versions select: what the
                # earlier generations had in force goes out of force here.
                _chosen(trip, asset_ref, analysis)
                local = LocalIds()
                for item in response["observations"]:
                    record = _linked(
                        Observation,
                        services.record_observation(
                            trip,
                            asset_ref=asset_ref,
                            text=item["text"],
                            certainty=item["certainty"],
                            provenance_value=provenance_value,
                        ),
                        analysis,
                    )
                    local.declare("observation", item["local_id"], refs.observation_ref(record))
                for item in response["objects"]:
                    record = _linked(
                        ObjectCandidate,
                        services.record_object(
                            trip,
                            asset_ref=asset_ref,
                            label=item["label"],
                            bbox=item["bbox_xyxy"],
                            attributes=item["attributes"],
                            certainty=item["certainty"],
                            provenance_value=provenance_value,
                        ),
                        analysis,
                    )
                    local.declare("object", item["local_id"], refs.object_ref(record))
                for index, item in enumerate(response["requests"]):
                    record = services.create_request(
                        trip,
                        item,
                        producer=PRODUCER,
                        local=local,
                        path=f"$.requests[{index}]",
                    )
                    local.declare("request", item["local_id"], services.ref_of(record))
                return Applied(analysis, local, False)
        except IntegrityError:
            # A writer that did not take the lock: the constraint found what
            # the first writer committed, and this attempt -- rolled back with
            # the savepoint -- keeps nothing of its own. The generation it
            # kept comes into force here, as in the reuse path above it.
            again = find_accepted(trip, asset_ref, **versions)
            if again is None:
                raise
            _chosen(trip, asset_ref, again)
            return Applied(again, LocalIds(), True)


def record_failure(
    trip,
    *,
    asset_ref: str,
    content_hash: str,
    model_id: str,
    prompt_version: str,
    config_version: str,
    failure: Mapping[str, Any],
    input_hash: str | None = None,
    expected_revision: int | None = None,
) -> PhotoAnalysis:
    """Keep why one attempt on one photo failed, in the revision in force. A
    failure is a row of its own and never touches an accepted analysis. The
    hash of what was sent is kept when something was sent; None means nothing
    was."""
    with transaction.atomic():
        revision = trips.revision_in_force(trip, expected_revision=expected_revision)
        return PhotoAnalysis.objects.create(
            trip=trip,
            revision=revision,
            asset_ref=asset_ref,
            content_hash=content_hash,
            status=FAILED,
            model_id=model_id,
            prompt_version=prompt_version,
            config_version=config_version,
            input_hash=input_hash or "",
            failure=dict(failure),
        )


# --- Counting the photos against their analyses ------------------------------


@dataclass(frozen=True, slots=True)
class AssetState:
    """Where one active photo stands: ``accepted``; ``failed``, with why the
    last attempt failed; or ``pending`` -- nothing is accepted for it under the
    versions in force, whether an attempt was made or not."""

    asset_ref: str
    status: str
    error: Mapping[str, Any] | None = None
    terminal: bool = False


@dataclass(frozen=True)
class Coverage:
    """Every active photo with its state, oldest first."""

    states: tuple[AssetState, ...]

    @property
    def total(self) -> int:
        return len(self.states)

    def with_status(self, status: str) -> tuple[AssetState, ...]:
        return tuple(state for state in self.states if state.status == status)

    @property
    def accepted(self) -> tuple[str, ...]:
        return tuple(state.asset_ref for state in self.with_status(ACCEPTED))

    @property
    def failed(self) -> tuple[AssetState, ...]:
        return self.with_status(FAILED)

    @property
    def pending(self) -> tuple[str, ...]:
        return tuple(state.asset_ref for state in self.with_status("pending"))

    @property
    def complete(self) -> bool:
        """There is a photo, and every one has an accepted analysis."""
        return self.total > 0 and len(self.accepted) == self.total

    @property
    def outstanding(self) -> tuple[str, ...]:
        """The photos a run of L1 may still process: failed without durable
        refusal, then pending. Refused photos still block the barrier."""
        return tuple(state.asset_ref for state in self.failed if not state.terminal) + self.pending


def _under(trip, versions: l1.Versions, status: str):
    """The analyses of the trip with a status, under versions in force."""
    return PhotoAnalysis.objects.filter(
        trip_id=trip.id,
        status=status,
        prompt_version=versions.prompt_version,
        config_version=versions.config_version,
    )


def coverage(trip, versions: l1.Versions, *, observed_refusals=None) -> Coverage:
    """The state of every active photo under the versions in force, the ones
    still being normalised among them (waiting, so that the barrier cannot
    pass while a photo is not ready): what is accepted and the last failure
    per photo, in two queries, and the readiness from the trips services."""
    # Read the latest outcome of each identity/status in one query; the
    # independent durable refusal census is one more, regardless of photos.
    rows = (
        PhotoAnalysis.objects.filter(
            trip_id=trip.id,
            status__in=(ACCEPTED, FAILED),
            prompt_version=versions.prompt_version,
            config_version=versions.config_version,
        )
        .order_by("asset_ref", "content_hash", "status", "-created_at", "-pk")
        .distinct("asset_ref", "content_hash", "status")
        .values_list("asset_ref", "content_hash", "status", "failure")
    )
    accepted, failures = set(), {}
    for ref, digest, status, failure in rows:
        if status == ACCEPTED:
            accepted.add((ref, digest))
        else:
            failures[(ref, digest)] = failure
    ready = {asset_ref_of(asset): content_hash_of(asset) for asset in active_assets(trip)}
    # Reachability passes even an empty observation from its one settlement
    # census. Never substitute a later ledger view for that observation.
    refusals = (
        runtime.photo_refusals(trip.pk, ready)
        if observed_refusals is None else observed_refusals
    )
    states = []
    for asset in trips.assets_active(trip):
        asset_ref = asset_ref_of(asset)
        if asset_ref not in ready:
            states.append(AssetState(asset_ref, "pending"))
            continue
        identity = (asset_ref, ready[asset_ref])
        if identity in accepted:
            states.append(AssetState(asset_ref, ACCEPTED))
        elif asset_ref in refusals:
            states.append(AssetState(asset_ref, FAILED, refusals[asset_ref], terminal=True))
        elif identity in failures:
            states.append(AssetState(asset_ref, FAILED, failures[identity]))
        else:
            states.append(AssetState(asset_ref, "pending"))
    return Coverage(tuple(states))


def photo_reachability(trip):
    """Report analysis and independent admission blockers, with no side effects."""
    ready = {asset_ref_of(asset): content_hash_of(asset) for asset in active_assets(trip)}
    refusals, blocks = runtime.photo_settlement_census(trip.pk, ready)
    try:
        versions = versions_in_force()
    except ValueError:
        return [
            {
                "asset_ref": asset_ref_of(asset),
                "analysis_status": "not_configured",
                "admission_blocks": blocks.get(asset_ref_of(asset), []),
            }
            for asset in trips.assets_active(trip)
        ]
    return [
        {
            "asset_ref": state.asset_ref,
            "analysis_status": state.status,
            "admission_blocks": blocks.get(state.asset_ref, []),
        }
        for state in coverage(trip, versions, observed_refusals=refusals).states
    ]


class AnalysisBlocked(ApiError):
    """The L1 barrier: at least one active photo has no accepted analysis, so
    the trip does not go on to grouping. Not retryable as it is: what is run
    again is each photo that is not accepted."""

    def __init__(self, found: Coverage):
        super().__init__(
            "analysis_incomplete",
            "Not every photo has an accepted analysis yet.",
            CONFLICT,
            {
                "total": found.total,
                "accepted": len(found.accepted),
                "failed": [state.asset_ref for state in found.failed],
                "pending": list(found.pending),
            },
            retryable=False,
        )
        self.coverage = found


def barrier(trip, versions: l1.Versions) -> Coverage:
    """The coverage of the trip, or ``AnalysisBlocked`` when a photo is
    missing: every active photo is analysed or the barrier blocks."""
    found = coverage(trip, versions)
    if not found.complete:
        raise AnalysisBlocked(found)
    return found


def accepted_in_force(trip, versions: l1.Versions) -> dict[str, PhotoAnalysis]:
    """``{photo reference: accepted analysis}`` of the active photos that have
    one under the versions in force, whichever revision made it: what L2, the
    later roles and the overlay read."""
    analyses = {
        (kept.asset_ref, kept.content_hash): kept for kept in _under(trip, versions, ACCEPTED)
    }
    found = {}
    for asset in active_assets(trip):
        key = (asset_ref_of(asset), content_hash_of(asset))
        if key in analyses:
            found[key[0]] = analyses[key]
    return found


def trip_of(trip_id) -> object | None:
    """The trip ``trip_id``, reached through its analyses: a command of this
    module may read a trip through its own records or the trips services, and
    nothing else. None for a trip that has no analysis, or that does not exist."""
    try:
        row = (
            PhotoAnalysis.objects.select_related("trip")
            .filter(trip_id=trip_id)
            .order_by("created_at")
            .first()
        )
    except (ValidationError, ValueError, TypeError):  # not the id of anything
        return None
    return row.trip if row is not None else None


def progress(trip, versions: l1.Versions) -> dict[str, Any]:
    """The analysis of the trip as the API and the page send it: the counts and
    every active photo with its state, oldest first."""
    found = coverage(trip, versions)
    assets = []
    for state in found.states:
        entry = {"asset_id": state.asset_ref, "status": state.status}
        if state.error is not None:
            entry["error"] = {
                "code": state.error.get("code"),
                "message": state.error.get("message"),
            }
        assets.append(entry)
    return {
        "total": found.total,
        "accepted": len(found.accepted),
        "failed": len(found.failed),
        "pending": len(found.pending),
        "complete": found.complete,
        "assets": assets,
    }


__all__ = [
    "ACCEPTED",
    "FAILED",
    "PHOTO_REQUEST_ROLE",
    "PHOTO_REQUEST_TYPE",
    "PRODUCER",
    "AnalysisBlocked",
    "Applied",
    "AssetState",
    "Coverage",
    "accept",
    "accepted_in_force",
    "active_asset",
    "active_assets",
    "asset_ref_of",
    "barrier",
    "content_hash_of",
    "coverage",
    "field",
    "find_accepted",
    "private_storage",
    "progress",
    "record_failure",
    "trip_of",
    "versions_in_force",
]
