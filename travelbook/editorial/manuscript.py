"""The manuscript of a trip: the only code that writes it.

``apply_write`` stores what the validators accepted for one unit, in the
revision in force: for every block a text request and its text component,
made through the catalog, and a manuscript that binds them to the text specs
of the unit, in the order of the plan. A result that was made for another
revision, or for a plan that was replaced since, gets 409 and nothing is
stored. A later write of the same unit supersedes the earlier one and changes
nothing of it. A model call makes one manuscript, which is what makes a
repeated delivery harmless.

``write_unit`` is what one call does: it asks the model through the completer
the gateway provides, and stores what came back. The completer returns only
an answer that satisfied the contract and the validators, after at most one
repair; the module itself asks nothing twice.

The caller is responsible for the right to the trip: a job reaches it through
its trip. The reading functions (``manuscript_view``) take the trip a caller
was given by ``trips.services.get_trip``.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Prefetch

from travelbook.catalog.refs import component_ref
from travelbook.contracts.problems import refusal
from travelbook.core.errors import conflict, unprocessable
from travelbook.core.refs import Ref
from travelbook.editorial.models import (
    Manuscript,
    ManuscriptBlock,
    NarrativeText,
    NarrativeUnit,
)
from travelbook.editorial.refs import unit_ref
from travelbook.editorial.services import current_plan, ordered_units, plan_in_force
from travelbook.editorial.snapshot import Snapshot
from travelbook.editorial.texts import PRODUCER, text_component
from travelbook.editorial.write_validation import MESSAGE, ReadWrite, read_write
from travelbook.editorial.writing import (
    CITED_KINDS,
    SCHEMA,
    Brief,
    Neighbour,
    TextToWrite,
    WriteInput,
    WrittenText,
    WrittenUnit,
    prompt_version,
)
from travelbook.gateway.interface import Completer
from travelbook.jobs import services as jobs
from travelbook.trips import services as trips

if TYPE_CHECKING:
    from travelbook.editorial.models import EditorialPlan

PLANNED = "The plan this unit belongs to is no longer in force."
NO_UNIT = "The unit this output was made for is not a record of this trip."
PROTECTED_MESSAGE = "A source the user protected is cited by no text of the manuscript."
STAMPED_MESSAGE = (
    "The snapshot this writing was made for is not stamped for this trip and the revision in force."
)
UNSTAMPED_MESSAGE = STAMPED_MESSAGE + " This one names no trip or no revision."
# What a kept paid call is stored under in ``job.result`` (the checkpoint of
# the writing), with the ref of the unit it writes: the answer as the
# gateway accepted it, the id of the call, the input it was made for, and
# the version of the prompt it was made under.
KEPT = "unit_answer"
SUPERSEDED_CALL = "This model call wrote a manuscript that a later write has superseded."
DRIFTED_CALL = (
    "This model call was made for another input of the trip: what the model"
    " was shown has moved on since the answer was stored."
)

# The blocks of a manuscript with the text and the sources of each: what every
# reading of a manuscript needs, read in two queries whatever their number.
_BLOCKS = ManuscriptBlock.objects.select_related("spec", "component", "component__request")


def _loaded(queryset):
    return queryset.select_related("unit").prefetch_related(Prefetch("blocks", queryset=_BLOCKS))


def with_blocks(manuscript: Manuscript) -> Manuscript:
    """The same manuscript read again, with its units and its blocks loaded:
    what the next unit of a pass needs to see of it."""
    return _loaded(Manuscript.objects.filter(pk=manuscript.pk)).get()


def _texts_of(manuscript: Manuscript) -> tuple[WrittenText, ...]:
    return tuple(
        WrittenText(block.component.type, block.component.role, block.component.text)
        for block in manuscript.blocks.all()
    )


def _again(earlier: Manuscript, trip, source: WriteInput) -> Manuscript:
    """The manuscript this model call already made: the same answer delivered
    twice is one manuscript. A call belongs to one trip, one unit and one
    input. A call named for another trip or unit is a ValueError: it is not
    this delivery. A call whose input is not the input of this delivery -- a
    snapshot that moved on, a prompt that changed -- is answered 409
    ``conflict`` (``DRIFTED_CALL``): the stored answer is not what this
    delivery asked for, and the runner classes it as final. A call whose
    manuscript a later write has superseded is answered 409 as well: a
    replayed call never hands back a write that is not in force."""
    if earlier.unit.plan.trip_id != trip.pk or str(earlier.unit_id) != source.ref.id:
        raise ValueError("this model call already wrote a manuscript for another trip or unit")
    if earlier.input_hash != source.input_hash or earlier.prompt_version != source.prompt_version:
        raise conflict(DRIFTED_CALL, {"manuscript_id": str(earlier.id)})
    if earlier.superseded_by.exists():
        raise conflict(SUPERSEDED_CALL, {"manuscript_id": str(earlier.id)})
    return earlier


# --- What a unit is to the writing ---------------------------------------------------


def _neighbour(row: NarrativeUnit) -> Neighbour:
    return Neighbour(unit_ref(row), row.kind, Ref.parse(row.scope_ref), row.intent)


def _cited(row: NarrativeUnit) -> set[Ref]:
    """What a unit cites, as the plan stored it: its own sources and those of
    each of its text specs."""
    return {Ref.parse(ref) for ref in row.source_refs} | {
        Ref.parse(ref) for spec in row.texts.all() for ref in spec.source_refs
    }


def brief_of(
    plan: EditorialPlan,
    unit: NarrativeUnit,
    *,
    units=None,
    written_before: Iterable[WrittenUnit] = (),
) -> Brief:
    """What the writing of ``unit`` needs of its plan, read from the rows of
    the plan. ``units`` are the units of the plan in their order, when the
    caller has them; ``written_before`` the units before this one that were
    written, in the order of the plan."""
    rows = list(units) if units is not None else ordered_units(plan)
    position = next((index for index, row in enumerate(rows) if row.pk == unit.pk), None)
    if position is None:
        raise ValueError("the unit is not a unit of this plan")
    others: set[Ref] = set()
    for row in rows:
        if row.pk != unit.pk:
            others |= _cited(row)
    return Brief(
        title=plan.title,
        motif=plan.motif or None,
        voice=plan.voice,
        concept=plan.concept,
        ref=unit_ref(unit),
        kind=unit.kind,
        scope=Ref.parse(unit.scope_ref),
        sources=tuple(Ref.parse(ref) for ref in unit.source_refs),
        intent=unit.intent,
        representation=unit.representation_preference,
        visuals=tuple(Ref.parse(ref) for ref in unit.visual_request_refs),
        texts=tuple(
            TextToWrite(
                local_id=spec.local_id,
                type=spec.type,
                role=spec.role,
                subject=Ref.parse(spec.subject_ref),
                scope=Ref.parse(spec.scope_ref),
                sources=tuple(Ref.parse(ref) for ref in spec.source_refs),
                word_band=spec.word_band,
                purpose=spec.purpose,
            )
            for spec in unit.texts.all()
        ),
        previous=_neighbour(rows[position - 1]) if position else None,
        following=_neighbour(rows[position + 1]) if position + 1 < len(rows) else None,
        others_cite=frozenset(others),
        written_before=tuple(written_before),
    )


def written_before(
    units: Iterable[NarrativeUnit], unit: NarrativeUnit, in_force: Mapping
) -> tuple[WrittenUnit, ...]:
    """The units before ``unit`` in the order of the plan that have a write in
    force, with their text: what lets the model see what was written already.
    ``in_force`` maps the id of a unit to its write in force."""
    found = []
    for row in units:
        if row.order >= unit.order:
            break
        stored = in_force.get(row.pk)
        if stored is not None:
            found.append(WrittenUnit(unit_ref(row), row.kind, _texts_of(stored)))
    return tuple(found)


# --- Reading the manuscript ------------------------------------------------------------


def manuscripts_in_force(plan: EditorialPlan) -> dict[uuid.UUID, Manuscript]:
    """``{id of the unit: its write in force}`` for the units of the plan that
    have one: the write no later write supersedes, its blocks loaded."""
    rows = _loaded(Manuscript.objects.filter(unit__plan=plan, superseded_by__isnull=True))
    return {row.unit_id: row for row in rows}


def manuscript_of(unit: NarrativeUnit) -> Manuscript | None:
    """The write in force of one unit, or None when the unit was not written."""
    return _loaded(Manuscript.objects.filter(unit=unit, superseded_by__isnull=True)).first()


def _block_payload(block: ManuscriptBlock) -> dict[str, Any]:
    return {
        "order": block.order,
        "spec_local_id": block.spec.local_id,
        "type": block.component.type,
        "role": block.component.role,
        "text": block.component.text,
        "source_refs": list(block.component.request.source_refs),
        "exact_quote": block.exact_quote,
        "visual_links": list(block.visual_links),
        "component_ref": str(component_ref(block.component)),
    }


def manuscript_view(trip) -> dict[str, Any]:
    """The manuscript in force of a trip in the revision in force: its plan,
    and every unit in the order of the plan with the write in force and its
    blocks. A trip without a plan has none. Read only."""
    return manuscript_view_of(trip, current_plan(trip))


def manuscript_view_of(trip, plan: EditorialPlan | None, *, loaded: dict | None = None):
    """The same, for a plan the caller read already (``services.manuscript_state``).
    ``loaded`` receives the units and the writes in force that were read, for
    a caller who needs them and should not read them twice."""
    view: dict[str, Any] = {
        "revision": trip.current_revision,
        "plan": None,
        "complete": False,
        "units": [],
    }
    if plan is None:
        return view
    units = ordered_units(plan)
    in_force = manuscripts_in_force(plan)
    if loaded is not None:
        loaded.update(units=units, in_force=in_force)
    view["plan"] = {
        "id": str(plan.id),
        "number": plan.number,
        "title": plan.title,
        "motif": plan.motif or None,
        "voice": plan.voice,
        "concept": plan.concept,
    }
    expected = 0
    for unit in units:
        specs = list(unit.texts.all())
        written = in_force.get(unit.pk)
        expected += bool(specs)
        view["units"].append(
            {
                "unit_ref": str(unit_ref(unit)),
                "order": unit.order,
                "kind": unit.kind,
                "scope_ref": unit.scope_ref,
                "text_specs": [spec.local_id for spec in specs],
                "written": written is not None,
                "manuscript_id": str(written.id) if written is not None else None,
                # The number of the write in force is the version of the text
                # of the unit (ADR-0046).
                "number": written.number if written is not None else None,
                "blocks": (
                    [_block_payload(block) for block in written.blocks.all()]
                    if written is not None
                    else []
                ),
            }
        )
    view["complete"] = expected > 0 and all(
        unit["written"] for unit in view["units"] if unit["text_specs"]
    )
    return view


def manuscript_payload(trip) -> dict[str, Any]:
    """The manuscript of a trip as the API sends it."""
    return {"trip_id": str(trip.id)} | manuscript_view(trip)


def manuscript_result(
    plan: EditorialPlan, units: Iterable[NarrativeUnit], in_force: Mapping
) -> dict[str, Any]:
    """What a job of the writing keeps as its result: the plan, and for each
    of its units the write in force."""
    return {
        "plan_id": str(plan.id),
        "revision": plan.revision.number,
        "prompt_version": prompt_version(),
        "manuscript": [
            {
                "unit_ref": str(unit_ref(unit)),
                "manuscript_id": str(in_force[unit.pk].id),
                "number": in_force[unit.pk].number,
                "model_call_id": str(in_force[unit.pk].model_call_id),
                "input_hash": in_force[unit.pk].input_hash,
            }
            for unit in units
            if unit.pk in in_force
        ],
    }


def uncited_protected(
    plan: EditorialPlan, snapshot: Snapshot | Mapping, *, in_force: Mapping | None = None
) -> list[Ref]:
    """The sources the user protected that no text of the manuscript cites.
    Only the kinds a unit carries by being cited are looked at: a memory, a
    topic and a visual are carried in another way. ``in_force`` is what
    ``manuscripts_in_force`` read, when the caller has it."""
    view = snapshot if isinstance(snapshot, Snapshot) else Snapshot(snapshot)
    found = manuscripts_in_force(plan) if in_force is None else in_force
    cited: set[Ref] = set()
    for manuscript in found.values():
        for block in manuscript.blocks.all():
            cited |= {Ref.parse(ref) for ref in block.component.request.source_refs}
    return [ref for ref in view.protected if ref.kind in CITED_KINDS and ref not in cited]


# --- Writing the manuscript ---------------------------------------------------------------


def _unit_in_force(trip, ref: Ref, revision) -> NarrativeUnit:
    """The unit an output names, if it is a unit of this trip whose plan is
    the plan in force in the revision in force (``services.plan_in_force``).
    Anything else is 409."""
    try:
        unit = NarrativeUnit.objects.select_related("plan").get(pk=ref.id, plan__trip_id=trip.pk)
    except (ValidationError, ValueError, TypeError, NarrativeUnit.DoesNotExist):
        raise conflict(NO_UNIT) from None
    if not plan_in_force(unit.plan, revision=revision.number):
        raise conflict(PLANNED, {"plan_id": str(unit.plan.id)})
    return unit


def _specs_of(unit: NarrativeUnit, source: WriteInput) -> dict[str, NarrativeText]:
    """The text specs of the unit as the plan stored them, by local ID. The
    input must have been built from them: the text components are bound to
    what the plan said, never to what a caller says it said."""
    specs = {spec.local_id: spec for spec in unit.texts.all()}
    if {(text.local_id, text.type, text.role) for text in source.brief.texts} != {
        (spec.local_id, spec.type, spec.role) for spec in specs.values()
    }:
        raise ValueError("the input was not built from the text specs of this unit")
    return specs


SPEC_OF_ANOTHER_UNIT = "A block fills a text spec of the unit it was written for."


def tied_specs(specs: dict[str, NarrativeText], unit: NarrativeUnit) -> dict[str, NarrativeText]:
    """The text specs a manuscript may fill: those of its own unit. A spec of
    another unit is refused (422 ``invalid_input``). What refuses it, where:
    on every path of today the writing's validator refuses first
    (``unknown_spec``, 422 ``invalid_contract``) -- a block can only be made
    from a spec the unit has. This guard is the service's, and is what a
    pairing that reaches the blocks some other way would meet. The database
    says nothing in this PR: the unit of a spec lives in another table, and a
    composite key would remake the plan's models (ADR-0046). The database
    trigger that ties a block's spec to its manuscript's unit is PR-16's to
    add; it is queued for its next round."""
    strangers = sorted(name for name, spec in specs.items() if spec.unit_id != unit.pk)
    if strangers:
        raise unprocessable(
            "invalid_input",
            SPEC_OF_ANOTHER_UNIT,
            {"unit_ref": str(unit_ref(unit)), "text_specs": strangers},
        )
    return specs


def _blocks(
    trip,
    specs: dict[str, NarrativeText],
    source: WriteInput,
    read: ReadWrite,
    revision: int,
    call,
    manuscript: Manuscript,
) -> list[ManuscriptBlock]:
    """The rows of the blocks of one manuscript, each with the text component
    made for it, in the order of the text specs. A block that is an exact
    quote keeps where it lies in the original it was verified against."""
    provenance_value = {
        "producer": PRODUCER,
        "model_call": str(call),
        "input_hash": source.input_hash,
        "prompt_version": source.prompt_version,
    }
    rows = []
    for order, block in enumerate(read.blocks):
        start, end = block.quote_range or (None, None)
        rows.append(
            ManuscriptBlock(
                manuscript=manuscript,
                order=order,
                spec=specs[block.spec.local_id],
                component=text_component(
                    trip,
                    block,
                    specs[block.spec.local_id],
                    provenance_value=provenance_value,
                    expected_revision=revision,
                    path=f"$.blocks[{order}]",
                ),
                exact_quote=block.exact_quote,
                quote_start=start,
                quote_end=end,
                visual_links=[str(ref) for ref in block.visuals],
            )
        )
    return rows


def apply_write(
    trip,
    response: Mapping,
    *,
    source: WriteInput,
    model_call_id,
    expected_revision: int | None = None,
    answers=None,
) -> Manuscript:
    """Store the writing ``response`` for one unit, in the revision in force.

    The writing is checked again here, against the input it was made from:
    nothing is stored that the validators refuse (422 ``invalid_contract``).
    A result made for another revision, for a plan that was replaced, or for
    a unit of another trip gets 409 and nothing is stored. A snapshot that
    names no trip or no revision is refused (422 ``invalid_input``), as the
    plan's store refuses an unstamped snapshot; a snapshot stamped for
    another trip or revision is refused (422 ``invalid_input``) as well: it
    is not the input this write was made from. A model call makes one
    manuscript: called again with the same call, this returns that
    manuscript. ``answers`` is the review a repair was written for (PR-18):
    the write names it, which is what counts the repairs a unit had.

    The pure work runs first, under no lock: the writing is read against its
    input, as the plan is read against its snapshot. The transaction holds
    the guard lookups, the check of the revision and the writes, and nothing
    else; the revision in force is read first, and its row is locked to the
    end of the transaction.
    """
    problems, read = read_write(response, source)
    if problems:
        raise refusal(problems, message=MESSAGE)
    try:
        with transaction.atomic():
            earlier = (
                Manuscript.objects.select_related("unit__plan")
                .filter(model_call_id=model_call_id)
                .first()
            )
            if earlier is not None:
                return _again(earlier, trip, source)
            # The revision in force is read first, and its row stays locked
            # to the end of the transaction: every write of the trip takes
            # its turn. Whether the unit's plan is still the plan in force is
            # one predicate of the services, read where the unit is
            # (``_unit_in_force``).
            revision = trips.revision_in_force(trip, expected_revision=expected_revision)
            # A snapshot that names no trip or no revision is not stamped for
            # anything, and a snapshot stamped for another trip or revision
            # is not the input this write was made from; nothing of either is
            # read. The store refuses an unstamped snapshot as the plan's
            # store refuses one.
            view = source.view
            if view.trip_id is None or view.revision is None:
                raise unprocessable(
                    "invalid_input",
                    UNSTAMPED_MESSAGE,
                    {
                        "snapshot": {"trip_id": None, "revision": None},
                        "expected": {"trip_id": str(trip.pk), "revision": revision.number},
                    },
                )
            if view.trip_id != trip.pk or view.revision != revision.number:
                raise unprocessable(
                    "invalid_input",
                    STAMPED_MESSAGE,
                    {
                        "snapshot": {"trip_id": str(view.trip_id), "revision": view.revision},
                        "expected": {"trip_id": str(trip.pk), "revision": revision.number},
                    },
                )
            unit = _unit_in_force(trip, source.ref, revision)
            specs = tied_specs(_specs_of(unit, source), unit)
            # The writes of the unit form a line; the last one is locked while
            # the next is appended to it.
            latest = (
                Manuscript.objects.select_for_update().filter(unit=unit).order_by("-number").first()
            )
            manuscript = Manuscript.objects.create(
                unit=unit,
                # The number is the version of the text of the unit (ADR-0046).
                number=1 if latest is None else latest.number + 1,
                model_call_id=model_call_id,
                input_hash=source.input_hash,
                prompt_version=source.prompt_version,
                schema_digest=source.schema_digest,
                supersedes=latest,
                answers=answers,
            )
            ManuscriptBlock.objects.bulk_create(
                _blocks(trip, specs, source, read, revision.number, model_call_id, manuscript)
            )
            return manuscript
    except IntegrityError:
        earlier = Manuscript.objects.filter(model_call_id=model_call_id).first()
        if earlier is None:
            # Not two deliveries of one call: something else broke a rule the
            # database keeps, and it is not dressed up as a refusal.
            raise
        # Two deliveries of one call raced: one of them stored the manuscript.
        return _again(earlier, trip, source)


def _kept_answer(job, source: WriteInput) -> Mapping[str, Any] | None:
    """What an earlier attempt of this job kept of the paid call for this
    unit, when it was made for this input under this version of the prompt.
    A kept answer of another input, or under another version of the prompt,
    is not kept: the unit is asked again, from the input it has now -- a
    refusal would dead-end every retry of the job the same way."""
    kept = (job.result or {}).get(f"{KEPT}:{source.ref}")
    if kept is None:
        return None
    if (
        not isinstance(kept, Mapping)
        or kept.get("input_hash") != source.input_hash
        or kept.get("prompt_version") != source.prompt_version
    ):
        return None
    return kept


def write_unit(
    trip,
    source: WriteInput,
    complete: Completer,
    *,
    job,
    expected_revision: int | None = None,
    answers=None,
) -> Manuscript:
    """Ask the model for the writing of one unit and store it. The completer
    is the gateway's: it returns only an answer that satisfied the schema and
    the validator of the writing, after at most one repair, and raises
    otherwise. ``answers`` names the review when the write is a repair.

    The job is the runner's (PR-05), and the fence of a paid call holds here
    as it holds in the plan handler (PR-16): the lease is ours before the
    call and before the write, and the gateway runs the fence again before
    every attempt of the call, the repair included (``still_held``): the
    lease is ours, and the trip is in the revision the write was made for.
    What the call gave is kept with the job before anything is written: a
    worker that dies between the call and the write never pays twice -- a
    redelivery reads the checkpoint and asks once."""

    def still_held(_job) -> None:
        """What the gateway runs before every attempt of the call, the
        repair included: the lease is ours, and the trip is still in the
        revision this write was made for -- the read the handler makes
        before every unit."""
        jobs.lease_is_ours(job)
        trips.revision_in_force(trip, expected_revision=expected_revision)

    kept = _kept_answer(job, source)
    if kept is not None:
        # A call this job already paid for: applied, never asked again.
        jobs.lease_is_ours(job)
        return apply_write(
            trip,
            kept["data"],
            source=source,
            model_call_id=uuid.UUID(kept["model_call_id"]),
            expected_revision=expected_revision,
            answers=answers,
        )
    jobs.lease_is_ours(job)
    answer = complete(
        source.prompt(),
        trip=trip,
        job=job,
        schema=SCHEMA,
        validate=source.problems,
        still_held=still_held,
    )
    # What the call gave is kept with the job before it is written: a worker
    # that stops here is answered from the checkpoint, and a redelivery asks
    # once.
    jobs.checkpoint(
        job,
        {
            f"{KEPT}:{source.ref}": {
                "data": answer.data,
                "model_call_id": str(answer.model_call_id),
                "input_hash": source.input_hash,
                "prompt_version": source.prompt_version,
            }
        },
    )
    # The lease once more before the write: the checkpoint would already
    # have refused a lost one, and a worker that loses the job between the
    # two stops here instead of writing over the next worker.
    jobs.lease_is_ours(job)
    return apply_write(
        trip,
        answer.data,
        source=source,
        model_call_id=answer.model_call_id,
        expected_revision=expected_revision,
        answers=answers,
    )


__all__ = [
    "DRIFTED_CALL",
    "PROTECTED_MESSAGE",
    "SPEC_OF_ANOTHER_UNIT",
    "STAMPED_MESSAGE",
    "SUPERSEDED_CALL",
    "UNSTAMPED_MESSAGE",
    "apply_write",
    "brief_of",
    "manuscript_of",
    "manuscript_payload",
    "manuscript_result",
    "manuscript_view",
    "manuscript_view_of",
    "manuscripts_in_force",
    "tied_specs",
    "uncited_protected",
    "with_blocks",
    "write_unit",
    "written_before",
]
