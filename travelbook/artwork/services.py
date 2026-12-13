"""The trusted local artwork job boundary; no provider or payment path."""

from contextlib import contextmanager
from uuid import UUID

from travelbook.artwork import interface, verification
from travelbook.catalog import lifecycle
from travelbook.core.errors import ApiError, conflict
from travelbook.jobs import registry
from travelbook.jobs import services as jobs

OPERATION = "artwork_local"


def production_payload(
    trip, request_id, revision, target, *, model=None, backend=None, displayed=None
):
    """Build the trusted acquisition from its exact effective configuration."""
    target = interface.validate_target(target)
    payload = {
        "request_id": str(UUID(str(request_id))),
        "target_pixels": list(target),
        "configuration_hash": verification.configuration_for(
            trip, request_id, revision, target, model=model, backend=backend, displayed=displayed
        ),
    }
    if displayed is not None:
        payload["displayed"] = displayed
    return payload


def _input(job):
    payload = job.payload
    if (
        getattr(job, "operation", None) != OPERATION
        or not isinstance(payload, dict)
        or set(payload)
        not in (
            {"request_id", "target_pixels", "configuration_hash"},
            {"request_id", "target_pixels", "configuration_hash", "displayed"},
        )
        or not interface._sha(payload["configuration_hash"])
        or job.input_hash != jobs.input_hash(payload)
    ):
        raise conflict("The local artwork acquisition has different inputs.")
    try:
        request_id = str(UUID(payload["request_id"]))
        if request_id != payload["request_id"]:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise conflict("The local artwork request identity is invalid.") from None
    return (
        request_id,
        interface.validate_target(payload["target_pixels"]),
        payload["configuration_hash"],
        payload.get("displayed"),
    )


def _requested(job, model, backend):
    request_id, target, configuration, displayed = _input(job)
    actual = verification.configuration_for(
        job.trip,
        request_id,
        job.revision,
        target,
        model=model,
        backend=backend,
        displayed=displayed,
    )
    if actual != configuration:
        raise conflict("The local artwork effective configuration differs from the acquisition.")
    return request_id, target, configuration, displayed


def acquisition(job):
    """The factory enters inside catalog's own durable transaction.

    The lease fence takes trip then job. Catalog takes the request lock
    only after entry, and calls the expiry check after all writes.
    """

    @contextmanager
    def held():
        expected = _input(job)
        with jobs.lease_fence(job) as locked:
            if _input(locked) != expected:
                raise conflict("The local artwork acquisition inputs changed.")

            def recheck():
                if not jobs.lease_is_ours(job):
                    raise conflict("The local artwork acquisition expired before commit.")

            yield recheck

    return held


def prepare(job, *, model=None, backend=None):
    request_id, target, configuration, displayed = _requested(job, model, backend)
    proposal = verification.prepare(
        job.trip,
        request_id,
        job.revision,
        target,
        model=model,
        backend=backend,
        displayed=displayed,
    )
    if proposal.configuration_hash != configuration:
        raise conflict("The prepared artwork configuration differs from the acquisition.")
    return proposal


def admit(job, proposal, *, model=None, backend=None):
    request_id, target, configuration, displayed = _requested(job, model, backend)
    if (
        not isinstance(proposal, verification.Proposal)
        or proposal.configuration_hash != configuration
        or proposal.manifest.get("displayed") != displayed
    ):
        raise conflict("The proposed artwork configuration differs from the acquisition.")
    return lifecycle.admit_local(
        job.trip,
        request_id,
        expected_revision=job.revision,
        target=target,
        proposal=proposal,
        acquisition=acquisition(job),
        model=model,
        backend=backend,
        displayed=displayed,
    )


def complete(job, proposal, attempt):
    request_id, target, configuration, displayed = _input(job)
    if (
        proposal.manifest.get("target_pixels") != list(target)
        or proposal.configuration_hash != configuration
        or proposal.manifest.get("displayed") != displayed
    ):
        raise conflict("The artwork inputs differ from the acquisition.")
    # The producer is pinned by the independently reconstructed manifest.
    # Catalog also checks it against the locked persisted request.
    return lifecycle.complete(
        job.trip,
        request_id,
        expected_revision=job.revision,
        attempt_id=attempt.pk,
        origin=proposal.origin,
        data=proposal.data,
        production_version=proposal.production_version,
        configuration_hash=proposal.configuration_hash,
        evidence_hashes=proposal.evidence_hashes,
        provenance_value={"producer": proposal.manifest["producer"]},
        acquisition=acquisition(job),
    )


def _reuse(job, model, backend):
    request_id, target, configuration, _displayed = _requested(job, model, backend)
    return lifecycle.reuse_local(
        job.trip,
        request_id,
        expected_revision=job.revision,
        target=target,
        configuration=configuration,
        acquisition=acquisition(job),
    )


def produce(job, *, model=None, backend=None):
    """An identical redelivery returns the authenticated committed component."""
    existing = _reuse(job, model, backend)
    if existing is not None:
        return existing
    proposal = prepare(job, model=model, backend=backend)
    try:
        attempt = admit(job, proposal, model=model, backend=backend)
        return complete(job, proposal, attempt)
    except ApiError as error:
        if error.status != 409:
            raise
        # A concurrent identical delivery may have won. Only current,
        # independently authenticated committed content may be returned.
        existing = _reuse(job, model, backend)
        if existing is None:
            raise
        return existing


def review_mask(user, trip_id, request_id):
    return lifecycle.review_mask(user, trip_id, request_id)


def review_cutout(user, trip_id, request_id, *, expected_revision, mask_hash, accepted):
    return lifecycle.review_cutout(
        user,
        trip_id,
        request_id,
        expected_revision=expected_revision,
        mask_hash=mask_hash,
        accepted=accepted,
    )


def handler(job):
    component = produce(job)
    return {"component_id": str(component.pk), "content_hash": component.content_hash}


def register():
    registry.register(OPERATION, handler)
