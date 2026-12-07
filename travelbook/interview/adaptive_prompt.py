"""Optional L4 text interactions; callers hold trip, session and ledger locks."""

import hashlib
import unicodedata

from django.utils import timezone

from travelbook.core.errors import conflict, invalid
from travelbook.core.refs import TRIP_CONTEXT, Ref, resolve
from travelbook.interview.models import AdaptivePrompt, Answer
from travelbook.trips import limits

_COUNTERS = [
    "reserved_steps",
    "spent_steps",
    "reserved_extra_steps",
    "spent_extra_steps",
    "reserved_clarifications",
    "spent_clarifications",
]


def active_for(session):
    return session.adaptive_prompts.filter(state__in=["reserved", "displayed"]).first()


def _epoch(session):
    session.action_epoch += 1
    session.save(update_fields=["action_epoch"])


def _scope(trip, session, action):
    target = action["target_ref"]
    parent = action["parent_memory_ref"]
    if parent and target and parent != target:
        return None
    ref = target or parent
    if not ref:
        return "" if action["type"] == "invite_story" else None
    try:
        parsed = Ref.parse(ref)
        if str(parsed) != ref:
            return None
        if parsed.kind == "funnel" and action["type"] == "invite_story":
            if parsed == TRIP_CONTEXT:
                return ""
            target = resolve(trip.pk, parsed, revision=session.plan.revision.number)
            funnel = target.record
            if not target.ok or funnel is None or funnel.plan_id != session.plan_id:
                return None
            if funnel.scope_kind == "trip":
                return ""
            ref = funnel.scope_ref
            parsed = Ref.parse(ref)
        if parsed.kind not in {"memory", "topic"}:
            return None
        if action["type"] == "clarify_memory" and parsed.kind != "memory":
            return None
        if not resolve(trip.pk, parsed, revision=session.plan.revision.number).ok:
            return None
    except (ValueError, TypeError):
        return None
    return ref


def reserve(trip, session, ledger, action, job_id):
    """Reserve one actual optional question, with no charge before display."""
    question = action["question"]
    if (
        not isinstance(question, str)
        or not question.strip()
        or len(question) > 600
        or any(unicodedata.category(char) in {"Cc", "Cs"} for char in question)
        or action["new_goal"] is not None
        or action["replace_unstarted_funnel_ref"] is not None
    ):
        return "invalid_prompt"
    scope = _scope(trip, session, action)
    if scope is None:
        return "invalid_target"
    budget = limits.load(session.plan.revision.limits)
    if session.stories.count() >= budget.max_story_submissions:
        return "story_limit"
    if ledger.spent_steps + ledger.reserved_steps >= ledger.max_steps:
        return "system_step_limit"
    if ledger.spent_extra_steps + ledger.reserved_extra_steps >= budget.max_extra_steps:
        return "extra_step_limit"
    clarification = action["type"] == "clarify_memory"
    if clarification and (
        ledger.spent_clarifications + ledger.reserved_clarifications >= budget.max_clarifications
    ):
        return "clarification_limit"
    row = AdaptivePrompt(
        session=session, job_id=job_id, kind=action["type"], scope_ref=scope, question=question
    )
    row.question_version = hashlib.sha256(
        f"{row.pk}:{row.kind}:{scope}:{question}".encode()
    ).hexdigest()
    row.save()
    ledger.reserved_steps += 1
    ledger.reserved_extra_steps += 1
    ledger.reserved_clarifications += int(clarification)
    ledger.save(update_fields=_COUNTERS)
    _epoch(session)
    return "applied"


def _release(ledger, row, *, spend):
    clarification = int(row.kind == "clarify_memory")
    if (
        ledger.reserved_steps < 1
        or ledger.reserved_extra_steps < 1
        or ledger.reserved_clarifications < clarification
    ):
        raise conflict("The adaptive reservation is unavailable.")
    ledger.reserved_steps -= 1
    ledger.reserved_extra_steps -= 1
    ledger.reserved_clarifications -= clarification
    if spend:
        ledger.spent_steps += 1
        ledger.spent_extra_steps += 1
        ledger.spent_clarifications += clarification
    ledger.save(update_fields=_COUNTERS)


def cancel(session, ledger):
    """Stop invalidates both reserved and displayed prompts; no spent refund."""
    row = active_for(session)
    if row is not None:
        if row.state == "reserved":
            _release(ledger, row, spend=False)
        row.state = "canceled"
        row.save(update_fields=["state"])
        _epoch(session)


def display(session, ledger):
    row = active_for(session)
    if row is None:
        return None
    if row.state == "reserved":
        budget = limits.load(session.plan.revision.limits)
        if session.stories.count() >= budget.max_story_submissions:
            cancel(session, ledger)
            return None
        _release(ledger, row, spend=True)
        row.state = "displayed"
        row.displayed_at = timezone.now()
        row.save(update_fields=["state", "displayed_at"])
        _epoch(session)
    return {
        "interaction_id": str(row.pk),
        "question_version": row.question_version,
        "funnel_ref": None,
        "funnel_title": "",
        "scope_ref": row.scope_ref,
        "stage": None,
        "kind": "adaptive_text",
        "adaptive_kind": row.kind,
        "question": row.question,
        "options": [],
        "photo_ids": [],
        "photo_context_only": False,
    }


def accept(session, row, *, interaction_id, question_version, status, option_ids, asset_id, text):
    if (
        row.state != "displayed"
        or str(row.pk) != interaction_id
        or row.question_version != question_version
    ):
        raise conflict("The displayed question changed.")
    if option_ids or asset_id or status not in {"answered", "skipped", "declined", "unknown"}:
        raise invalid("Invalid adaptive answer.")
    budget = limits.load(session.plan.revision.limits)
    record = None
    if status == "answered":
        if (
            not text.strip()
            or len(text) > budget.max_story_chars
            or any(
                unicodedata.category(char) in {"Cc", "Cs"} and char not in "\r\n\t"
                for char in text
            )
        ):
            raise invalid("Provide a non-empty story as text.")
        if session.stories.count() >= budget.max_story_submissions:
            raise conflict("The story submission limit is reached.")
        record = Answer.objects.create(
            story_session=session, story_scope_ref=row.scope_ref, status="answered", text=text
        )
        row.answer = record
    elif text:
        raise invalid("A skipped or exceptional answer has no text.")
    row.state = status
    row.save(update_fields=["state", "answer"])
    _epoch(session)
    return record
