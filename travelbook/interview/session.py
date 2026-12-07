"""Deterministic interview execution, serialized by the trip and session rows."""

import hashlib
import json
import unicodedata
from copy import deepcopy

from django.db import transaction
from django.utils import timezone

from travelbook.core.errors import conflict, invalid
from travelbook.core.refs import Ref, resolve, valid_id
from travelbook.interview import (
    adaptive,
    adaptive_prompt,
    branches,
    effects,
    interpretation,
    validation,
)
from travelbook.interview.models import (
    Answer,
    BudgetLedger,
    Funnel,
    FunnelPlan,
    Interaction,
    InterviewReceipt,
    InterviewSession,
)
from travelbook.knowledge import services as knowledge
from travelbook.trips import limits
from travelbook.trips import services as trips


def _digest(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=True, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def _locked(user, trip_id, revision):
    if type(revision) is not int or revision < 1:
        raise invalid("Provide expected_revision.")
    trip = trips.get_trip(user, trip_id)
    stamp = trips.revision_in_force(trip, expected_revision=revision)
    trip.refresh_from_db(fields=["phase"])
    plan = FunnelPlan.objects.filter(trip=trip, revision=stamp).order_by("-version").first()
    if plan is None or trip.phase not in {"interviewing", "interview_closed"}:
        raise conflict("The interview is unavailable.")
    session = InterviewSession.objects.select_for_update().filter(plan=plan).first()
    budget = limits.load(stamp.limits)
    if session is None:
        # A future adaptive plan must transfer the same ledger explicitly;
        # changing the plan version cannot silently create a fresh allowance.
        if InterviewSession.objects.filter(plan__trip=trip, plan__revision=stamp).exists():
            raise conflict("The changed plan requires an explicit session transition.")
        if trip.phase != "interviewing":
            raise conflict("The interview is closed.")
        if (
            plan.reserved_steps != 4 * len(plan.active_order)
            or len(plan.active_order) > budget.max_initial_funnels
            or len(set(plan.active_order)) != len(plan.active_order)
            or plan.reserved_steps > budget.max_system_steps
        ):
            raise conflict("The interview plan exceeds its limits.")
        session = InterviewSession.objects.create(plan=plan, finished=not plan.active_order)
        BudgetLedger.objects.create(
            session=session, max_steps=budget.max_system_steps, reserved_steps=plan.reserved_steps
        )
    ledger = BudgetLedger.objects.select_for_update().get(session=session)
    return trip, session, ledger


def _state(session, ledger):
    return {
        "session_id": str(session.pk),
        "plan_version": session.plan.version,
        "revision": session.plan.revision.number,
        "stopped": session.stopped,
        "held_steps": session.held_steps,
        "finished": session.finished,
        "completed_funnels": len(session.completed_funnels),
        "total_funnels": len(adaptive.order_for(session)),
        "closed_funnels": len(session.closed_funnels),
        "budget": {
            "max_steps": ledger.max_steps,
            "reserved_steps": ledger.reserved_steps,
            "spent_steps": ledger.spent_steps,
        },
    }


def _funnel(session):
    try:
        ref = Ref.parse(adaptive.order_for(session)[session.root_index])
        if ref.kind != "funnel":
            raise ValueError
        return Funnel.objects.get(pk=ref.id, plan=session.plan)
    except (IndexError, ValueError, Funnel.DoesNotExist):
        raise conflict("The interview cursor is invalid.") from None


def _variant(session, funnel):
    chosen = set()
    for ids in Answer.objects.filter(
        interaction__session=session,
        interaction__funnel=funnel,
        interaction__stage_number__lt=session.stage_number,
    ).values_list("option_ids", flat=True):
        chosen.update(ids)
    variants = list(funnel.stages.get(number=session.stage_number).variants.all())
    matches = [
        row
        for row in variants
        if row.draft["guard_option_ids"] and set(row.draft["guard_option_ids"]) <= chosen
    ]
    defaults = [row for row in variants if not row.draft["guard_option_ids"]]
    if len(matches) > 1 or len(defaults) != 1:
        raise conflict("The planned question is ambiguous.")
    return matches[0] if matches else defaults[0]


def _release(ledger, amount):
    if not 0 <= amount <= ledger.reserved_steps:
        raise conflict("The question reservation is unavailable.")
    ledger.reserved_steps -= amount


def _advance(session, ledger, interaction):
    current = session.stage_number
    target = interaction.draft["next_stage"]
    if target is None:
        _release(ledger, 4 - current)
        branches.consume(session, ledger, interaction.funnel, 4 - current)
        branches.complete_branch(session, ledger, interaction.funnel)
        session.completed_funnels.append(f"funnel:{interaction.funnel_id}")
        session.root_index += 1
        session.stage_number = 1
        session.finished = session.root_index == len(adaptive.order_for(session))
    elif current < target <= 4:
        _release(ledger, target - current - 1)
        branches.consume(session, ledger, interaction.funnel, target - current - 1)
        session.stage_number = target
    else:
        raise conflict("The planned transition is invalid.")
    session.action_epoch += 1
    session.save(
        update_fields=[
            "root_index",
            "stage_number",
            "finished",
            "completed_funnels",
            "action_epoch",
        ]
    )
    ledger.save(update_fields=["reserved_steps", "spent_steps"])
    if target is None:
        interpretation.schedule_boundary(
            interaction.session.plan.trip, session, f"funnel:{interaction.funnel_id}"
        )


def _public(interaction):
    draft = interaction.draft
    return {
        "interaction_id": str(interaction.pk),
        "question_version": interaction.question_version,
        "funnel_ref": f"funnel:{interaction.funnel_id}",
        "funnel_title": interaction.funnel.title,
        "scope_ref": interaction.funnel.scope_ref,
        "stage": interaction.stage_number,
        "kind": draft["kind"],
        "question": draft["question"],
        "options": [
            {"id": row["id"], "label": row["label"], "status": row["status"]}
            for row in draft["options"]
        ],
        "photo_ids": draft["photo_ids"],
        "photo_context_only": draft["photo_context_only"],
    }


@transaction.atomic
def current(user, trip_id, *, revision):
    """Charge only the first display of a real question, never a reload."""
    trip, session, ledger = _locked(user, trip_id, revision)
    if not session.stopped and trip.phase == "interviewing":
        if branches.waiting(trip, session, ledger) or interpretation.waiting_for_decision(
            trip, session
        ):
            return {**_state(session, ledger), "interaction": None, "adaptation_pending": True}
        extra = adaptive_prompt.display(session, ledger)
        if extra is not None:
            return {**_state(session, ledger), "interaction": extra}
    while not session.stopped and not session.finished and trip.phase == "interviewing":
        funnel = _funnel(session)
        existing = Interaction.objects.filter(
            session=session, funnel=funnel, stage_number=session.stage_number
        ).first()
        if existing is not None:
            if Answer.objects.filter(interaction=existing).exists() or not existing.displayed_at:
                raise conflict("The current interaction is inconsistent.")
            return {**_state(session, ledger), "interaction": _public(existing)}
        variant = _variant(session, funnel)
        draft = deepcopy(variant.draft)
        if draft["kind"] == "photo" and any(
            not resolve(trip.pk, Ref.parse(ref), revision=revision).ok for ref in draft["photo_ids"]
        ):
            raise conflict("A planned photograph is no longer available.")
        _release(ledger, 1)
        row = Interaction(
            session=session,
            funnel=funnel,
            variant=variant,
            stage_number=session.stage_number,
            draft=draft,
        )
        row.question_version = _digest([str(row.pk), session.plan.version, draft])
        if draft["kind"] == "not_applicable":
            branches.consume(session, ledger, funnel, 1)
            row.save()
            Answer.objects.create(interaction=row, status="not_applicable")
            _advance(session, ledger, row)
            if interpretation.waiting_for_decision(trip, session):
                return {**_state(session, ledger), "interaction": None, "adaptation_pending": True}
            continue
        row.displayed_at = timezone.now()
        row.save()
        ledger.spent_steps += 1
        branches.consume(session, ledger, funnel, 1, spend=True)
        session.action_epoch += 1
        session.save(update_fields=["action_epoch"])
        ledger.save(update_fields=["reserved_steps", "spent_steps"])
        return {**_state(session, ledger), "interaction": _public(row)}
    return {**_state(session, ledger), "interaction": None}


def _replay(session, key, body):
    if not valid_id(key):
        raise invalid("Provide a valid Idempotency-Key.")
    digest = _digest(body)
    prior = InterviewReceipt.objects.filter(session=session, key=key).first()
    if prior and prior.body_hash != digest:
        raise conflict("This idempotency key was already used for a different action.")
    return digest, prior


def _receipt(session, key, digest, response):
    InterviewReceipt.objects.create(session=session, key=key, body_hash=digest, response=response)
    return response


def _selection(trip, revision, row, status, option_ids, asset_id):
    draft = row.draft
    if (
        status not in {"answered", "skipped", "unknown", "declined"}
        or not isinstance(option_ids, list)
        or any(not valid_id(key) for key in option_ids)
        or len(set(option_ids)) != len(option_ids)
        or not isinstance(asset_id, str)
    ):
        raise invalid("Invalid answer selection.")
    if status != "answered":
        if option_ids or asset_id:
            raise invalid("A skipped or exceptional answer has no selection.")
        return status, [], "", ""
    kind = draft["kind"]
    if kind in {"single", "multiple"}:
        by_id = {option["id"]: option for option in draft["options"]}
        if (
            asset_id
            or not option_ids
            or not set(option_ids) <= set(by_id)
            or (kind == "single" and len(option_ids) != 1)
        ):
            raise invalid("Select only the offered options.")
        selected = [option for option in draft["options"] if option["id"] in option_ids]
        special = [option for option in selected if option["status"] in validation.SPECIAL]
        if special and len(selected) != 1:
            raise invalid("An exceptional option is exclusive.")
        return (
            selected[0]["status"] if special else "answered",
            selected,
            "",
            "\n".join(option["label"] for option in selected),
        )
    if kind == "photo":
        if option_ids or asset_id not in draft["photo_ids"]:
            raise invalid("Choose one of the offered photographs.")
        if not resolve(trip.pk, Ref.parse(asset_id), revision=revision).ok:
            raise conflict("The photograph is no longer available.")
        return "answered", [], asset_id, ""
    if kind != "cue" or option_ids or asset_id:
        raise invalid("This stage does not accept a selection.")
    return "answered", [], "", ""


@transaction.atomic
def answer(
    user,
    trip_id,
    *,
    revision,
    key,
    interaction_id,
    question_version,
    status="answered",
    option_ids=None,
    asset_id="",
    text="",
):
    """Persist the original selection, its selected effects and the cursor atomically."""
    option_ids = [] if option_ids is None else option_ids
    if not isinstance(status, str) or not isinstance(option_ids, list) or not isinstance(text, str):
        raise invalid("Invalid answer.")
    if not isinstance(interaction_id, str) or not isinstance(question_version, str):
        raise invalid("Provide the interaction and its version.")
    if any(not isinstance(item, str) for item in option_ids) or not isinstance(asset_id, str):
        raise invalid("Invalid answer selection.")
    trip, session, ledger = _locked(user, trip_id, revision)
    digest, prior = _replay(
        session,
        key,
        [
            "answer",
            interaction_id,
            question_version,
            status,
            option_ids,
            asset_id,
            *([text] if text else []),
        ],
    )
    if prior:
        return prior.response
    if session.stopped or trip.phase != "interviewing":
        raise conflict("The interview is not accepting answers.")
    extra = adaptive_prompt.active_for(session)
    if extra is not None:
        record = adaptive_prompt.accept(
            session,
            extra,
            interaction_id=interaction_id,
            question_version=question_version,
            status=status,
            option_ids=option_ids,
            asset_id=asset_id,
            text=text,
        )
        if record:
            interpretation.schedule_story(trip, session, record)
        return _receipt(
            session,
            key,
            digest,
            {
                **_state(session, ledger),
                "answer_id": str(record.pk) if record else None,
                "answer_status": status,
            },
        )
    if session.finished:
        raise conflict("The interview is not accepting answers.")
    funnel = _funnel(session)
    row = Interaction.objects.filter(
        session=session, funnel=funnel, stage_number=session.stage_number
    ).first()
    if (
        row is None
        or str(row.pk) != interaction_id
        or row.question_version != question_version
        or row.displayed_at is None
        or Answer.objects.filter(interaction=row).exists()
    ):
        raise conflict("The displayed question changed.")
    if text:
        raise invalid("This stage does not accept text.")
    status, selected, photo, text = _selection(trip, revision, row, status, option_ids, asset_id)
    record = Answer.objects.create(
        interaction=row,
        status=status,
        option_ids=[option["id"] for option in selected],
        asset_ref=photo,
        photo_context_only=bool(photo and row.draft["photo_context_only"]),
        text=text,
    )
    if record.status == "answered":
        effects.activate(trip, revision, record, selected)
    _advance(session, ledger, row)
    return _receipt(
        session,
        key,
        digest,
        {
            **_state(session, ledger),
            "answer_id": str(record.pk),
            "answer_status": record.status,
        },
    )


@transaction.atomic
def stop(user, trip_id, *, revision, key):
    trip, session, ledger = _locked(user, trip_id, revision)
    digest, prior = _replay(session, key, ["stop"])
    if prior:
        return prior.response
    if not session.stopped:
        if trip.phase != "interviewing":
            raise conflict("The interview is closed.")
        adaptive_prompt.cancel(session, ledger)
        branches.cancel_unstarted(session, ledger)
        session.held_steps = ledger.reserved_steps
        ledger.reserved_steps = 0
        ledger.save(update_fields=["reserved_steps"])
        session.stopped = True
        session.action_epoch += 1
        session.save(update_fields=["stopped", "held_steps", "action_epoch"])
        trips.hold_interview(trip, revision=revision)
    return _receipt(session, key, digest, _state(session, ledger))


@transaction.atomic
def resume(user, trip_id, *, revision, key):
    trip, session, ledger = _locked(user, trip_id, revision)
    digest, prior = _replay(session, key, ["resume"])
    if prior:
        return prior.response
    if (
        not session.stopped
        or session.finished
        or trip.phase != "interview_closed"
        or ledger.spent_steps + session.held_steps > ledger.max_steps
    ):
        raise conflict("The interview cannot resume.")
    ledger.reserved_steps = session.held_steps
    ledger.save(update_fields=["reserved_steps"])
    session.held_steps = 0
    session.stopped = False
    session.action_epoch += 1
    session.save(update_fields=["stopped", "held_steps", "action_epoch"])
    trips.resume_interview(trip, revision=revision)
    return _receipt(session, key, digest, _state(session, ledger))


@transaction.atomic
def story(user, trip_id, *, revision, key, text, scope_ref="", corrects_claim_ref=""):
    """Persist the original and durable interpretation trigger in one transaction."""
    if (
        not isinstance(text, str)
        or not text.strip()
        or not isinstance(scope_ref, str)
        or not isinstance(corrects_claim_ref, str)
        or any(unicodedata.category(char) in {"Cc", "Cs"} and char not in "\r\n\t" for char in text)
    ):
        raise invalid("Provide a non-empty story as text.")
    trip, session, ledger = _locked(user, trip_id, revision)
    budget = limits.load(session.plan.revision.limits)
    if len(text) > budget.max_story_chars:
        raise invalid("The story exceeds the configured character limit.")
    body = _story_body(text, scope_ref, corrects_claim_ref)
    digest, prior = _replay(session, key, body)
    if prior:
        return prior.response
    if scope_ref:
        try:
            ref = Ref.parse(scope_ref)
        except ValueError:
            raise invalid("Choose a valid story scope.") from None
        if (
            ref.kind not in {"topic", "memory"}
            or str(ref) != scope_ref
            or not resolve(trip.pk, ref, revision=revision).ok
        ):
            raise invalid("Choose a valid story scope.")
    if corrects_claim_ref:
        targets = knowledge.correction_targets(trip, revision=revision)
        if corrects_claim_ref not in {item["claim_ref"] for item in targets}:
            raise invalid("Choose an active fact to correct.")
    if session.stories.count() >= budget.max_story_submissions:
        raise conflict("The story submission limit is reached.")
    record = Answer.objects.create(
        story_session=session,
        story_scope_ref=scope_ref,
        corrects_claim_ref=corrects_claim_ref,
        status="answered",
        text=text,
    )
    session.action_epoch += 1
    session.save(update_fields=["action_epoch"])
    interpretation.schedule_story(trip, session, record)
    return _receipt(
        session,
        key,
        digest,
        {
            **_state(session, ledger),
            "answer_id": str(record.pk),
            "story_status": "pending_interpretation",
        },
    )


@transaction.atomic
def story_status(user, trip_id, *, revision):
    """Public counters only, no raw original text or model output."""
    _, session, _ = _locked(user, trip_id, revision)
    budget = limits.load(session.plan.revision.limits)
    count = session.stories.count()
    return {
        "saved": count,
        **interpretation.story_counts(session.plan.trip, session),
        "remaining": max(0, budget.max_story_submissions - count),
        "max_chars": budget.max_story_chars,
    }


def _story_body(text, scope_ref, corrects_claim_ref):
    body = ["story", text, scope_ref]
    if corrects_claim_ref:
        body.append(corrects_claim_ref)
    return body


@transaction.atomic
def replay_story(user, trip_id, *, revision, key, text, scope_ref, corrects_claim_ref):
    """Read an existing receipt even after its acquisition revision was sealed."""
    if type(revision) is not int or revision < 1 or not valid_id(key):
        raise invalid("Provide a revision and a valid Idempotency-Key.")
    if not all(isinstance(value, str) for value in (text, scope_ref, corrects_claim_ref)):
        raise invalid("Provide valid story fields.")
    trip = trips.get_trip(user, trip_id)
    trips.revision_in_force(trip)
    prior = (
        InterviewReceipt.objects.filter(
            session__plan__trip=trip,
            session__plan__revision__number=revision,
            key=key,
        )
        .order_by("-session__plan__version")
        .first()
    )
    if prior is None:
        return None
    if prior.body_hash != _digest(_story_body(text, scope_ref, corrects_claim_ref)):
        raise conflict("This idempotency key was already used for a different action.")
    return prior.response


@transaction.atomic
def append_editorial_original(
    user, trip_id, *, revision, source_revision, plan_id, text, scope_ref, corrects_claim_ref
):
    """Persist an original against the sealed session without reviving that plan.

    The editorial caller has already checked all referenced sources against
    the current snapshot and opened the matching revision in its transaction.
    This service owns the Answer and the original session's submission limit.
    It does not enqueue a model with the old acquisition context.
    """
    if (
        not isinstance(text, str)
        or not text.strip()
        or not isinstance(scope_ref, str)
        or not isinstance(corrects_claim_ref, str)
        or any(unicodedata.category(char) in {"Cc", "Cs"} and char not in "\r\n\t" for char in text)
    ):
        raise invalid("Provide a non-empty story as text.")
    trip = trips.get_trip(user, trip_id)
    stamp = trips.revision_in_force(trip, expected_revision=revision)
    trip.refresh_from_db(fields=["phase"])
    if (
        trip.phase != "editing"
        or stamp.reason != "editorial_edit"
        or type(source_revision) is not int
        or not 1 <= source_revision < revision
    ):
        raise conflict("The editorial source lineage is unavailable.")
    session = (
        InterviewSession.objects.select_for_update()
        .filter(plan_id=plan_id, plan__trip=trip, plan__revision__number=source_revision)
        .select_related("plan__revision")
        .first()
    )
    if session is None or not (session.stopped or session.finished):
        raise conflict("The original interview is not closed.")
    budget = limits.load(session.plan.revision.limits)
    if len(text) > budget.max_story_chars:
        raise invalid("The story exceeds the configured character limit.")
    if session.stories.count() >= budget.max_story_submissions:
        raise conflict("The story submission limit is reached.")
    record = Answer.objects.create(
        story_session=session,
        editorial_revision=stamp,
        story_scope_ref=scope_ref,
        corrects_claim_ref=corrects_claim_ref,
        status="answered",
        text=text,
    )
    item = {
        "answer_ref": f"answer:{record.pk}",
        "kind": "story",
        "scope_ref": scope_ref,
        "question": None,
        "question_version": None,
        "status": "answered",
        "text": record.text,
        "option_ids": [],
        "asset_ref": None,
        "photo_context_only": False,
        "editorial_revision": revision,
        "interpretation_status": "unprocessed",
    }
    if corrects_claim_ref:
        item["corrects_claim_ref"] = corrects_claim_ref
    return item
