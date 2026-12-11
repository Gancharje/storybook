"""The interview session of a trip: what is shown, what is answered, and what
an answer makes.

Every function names the trip. The caller is responsible for the right to the
trip: an entry point gets it through ``trips.services.get_trip``. Every write
is made in one transaction that first locks the row of the trip and then the
row of the session, so that two requests to one trip take turns and the second
finds what the first did.

Nothing is shown before the plan of the trip is in force. ``interaction``
passes the barrier of L1, that of L2 and then ``interview.planning.barrier``;
when one of them blocks, the ``ApiError`` it raises is the answer (409, not
retryable). A stop is checked before anything else is answered or shown.

The move of the plan is ``planning.complete`` -- the plan persisted and
validated moves a trip from ``planning_interview`` to ``interviewing`` -- and
it is reached as ``interview.services.planning.complete``. The records of the
plan live in ``interview.planning``; this module is how the state machine
names them.

A prompt is displayed once: ``interaction`` reserves the four stages of a
funnel when the funnel starts and shows its first prompt, and a reload or a
second tab gets the same interaction, with the same ``question_version``. An
answer must name the interaction and the version that are current. The same
command sent again under its idempotency key is answered with its first result,
marked ``"replayed": True``, and stores nothing twice -- only ``job_state``,
when the result carries it, is read again as it stands now; the same key with
another body is 409.

What an option would make stays inside the option until a person chooses it.
Then -- and only for the option chosen, and only for an answer -- its claim
drafts become claims and its request drafts become requests, through
``knowledge.services``, with the answer as their source. A way of not
answering makes nothing. A photo chosen is the hero of what the funnel is
about: it is not a favorite and it makes no claim.

Nothing here reads a text to decide what it means, and nothing here calls a
model: what L4 makes of an answer is PR-13.
"""

from __future__ import annotations

import copy
import hashlib
import json
import unicodedata
import uuid
from dataclasses import dataclass
from typing import Any

from django.db import transaction
from django.utils import timezone

from travelbook.catalog import services as catalog
from travelbook.contracts.problems import Problems
from travelbook.contracts.reading import Reader
from travelbook.contracts.status import OPTION_TO_ANSWER_STATUS
from travelbook.core.errors import CONFLICT, ApiError, conflict, invalid, unprocessable
from travelbook.core.refs import Ref
from travelbook.core.text import named
from travelbook.interview import actions, l3, l4, l4_job, planning, refs, rules
from travelbook.interview.models import Answer, Interaction, Invite, Session
from travelbook.knowledge import analysis
from travelbook.knowledge import refs as known
from travelbook.knowledge import services as knowledge
from travelbook.trips import services as trips

# What a visual funnel reserves when it starts (spec/01).
STEPS = l3.STEPS_PER_FUNNEL
ANSWERED = "answered"
NOT_APPLICABLE = "not_applicable"
# The options of L3 that state nothing and stand alone in a multiple choice.
EXCLUSIVE = frozenset({"none", "unknown"})

MALFORMED = "The request is malformed."
NOT_A_STRING = "Send a string."
NOT_AN_INTEGER = "Send a whole number of 1 or more."
NOT_A_LIST = "Send a list of ids."
KEY_MESSAGE = f"Send one Idempotency-Key header: 1 to {rules.KEY_MAX_LENGTH} characters, no spaces."
NOT_OFFERED = "That is not one of the answers this question offers."
ONLY_STATUS = "A skip status is the whole answer: send nothing else with it."
ONE_OPTION = "This question takes one option."
ONE_KIND = "An answer is one of: options, or a photo, or words. Send one."
ONCE = "An option is chosen once."
ALONE = "An option that states nothing stands alone: choose it or the others."
NO_TEXT = "This question does not ask for text."
EMPTY_TEXT = "The text is empty."
EMPTY_ANSWER = "The answer holds nothing to store."
TEXT_TOO_LONG = "The text is longer than this trip keeps: {limit} characters at most."
TEXT_UNSTORABLE = "The text holds a character that cannot be stored."
STORY_LIMIT = "This trip already keeps its {limit} stories."
FUNNEL_LIMIT = (
    "The plan of this trip holds more questions than its budget of funnels: {limit} at most."
)
NOT_A_RECORD = "That is not a {kind} of this trip."
STALE = "The question shown is not the current one. Take the current interaction."
STOPPED_MESSAGE = "The interview is stopped."
NOT_STOPPED = "The interview is not stopped."
CANNOT_RESUME = "The interview cannot be resumed."
KEY_REUSE = "This key was already used for another request."
BAD_OPTION = "This option cannot be stored as the plan wrote it. Choose another answer, or skip."

# The four stages of a visual funnel (spec/01): the kind of question the
# screen calls them, and their names in the two languages of a trip.
STAGE_WORDS = {
    1: ("impression", "First impression", "Первое впечатление"),
    2: ("attributes", "Details", "Детали"),
    3: ("hero", "The leading photo", "Главное фото"),
    4: ("memory", "A memory", "Воспоминание"),
}

# The explicitly marked context-only frame (spec/01): a stage that shows the
# real photos the funnel is built on and makes no hero. Its stage word is its
# own, and the screen reads the flag next to the photos.
CONTEXT_WORDS = ("context", "A photo for context", "Фото для контекста")

OPEN, STOPPED, FINISHED = Session.Status.values


# --- Reading a command --------------------------------------------------------


def _string(value, name) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise invalid(MALFORMED, {name: [NOT_A_STRING]})
    return value


def _integer(value, name) -> int | None:
    # ``bool`` is an ``int`` in Python; a version is never a flag.
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise invalid(MALFORMED, {name: [NOT_AN_INTEGER]})
    return value


def _revision(value) -> int | None:
    """The revision the caller saw, as a number; None when the caller names
    none -- an empty text names none, as the trips service reads it too."""
    if value is None or value == "":
        return None
    return _integer(value, "expected_revision")


def _ids(value, name) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str) or not isinstance(value, list | tuple):
        raise invalid(MALFORMED, {name: [NOT_A_LIST]})
    if not all(isinstance(item, str) and item for item in value):
        raise invalid(MALFORMED, {name: [NOT_A_LIST]})
    return list(value)


def _key(value) -> str:
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= rules.KEY_MAX_LENGTH
        or not all(33 <= ord(char) < 127 for char in value)
    ):
        raise invalid(KEY_MESSAGE, {"Idempotency-Key": [KEY_MESSAGE]})
    return value


def _digest(*parts) -> str:
    """The SHA-256 of what a command asked, in one fixed form: what is
    compared when the command is sent again under the same key."""
    text = json.dumps(parts, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def _canonical(document: Any) -> str:
    """A document as one text: the same for the same document, whatever order
    the database or a dictionary happens to give."""
    return json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _refused(code: str, message: str, details: dict | None) -> ApiError:
    return ApiError(code, message, CONFLICT, details)


def _in(trip, english: str, russian: str) -> str:
    """One text of the screen in the language of the trip."""
    return russian if trip.language == "ru" else english


# --- What the session holds ---------------------------------------------------


def _locked(trip, expected_revision: int | None) -> tuple[object, Session | None]:
    """Inside the transaction of the caller: the trip's row locked and found
    at ``expected_revision`` (409 otherwise), the revision in force, and the
    session of the trip with its row locked -- None when the trip has none."""
    revision = trips.revision_in_force(trip, expected_revision=expected_revision)
    session = Session.objects.select_for_update().filter(trip_id=trip.pk).first()
    return revision, session


def _pending(session: Session | None) -> Interaction | None:
    """The prompt of the session that waits for its answer: the current
    interaction. None when the trip has no session or nothing waits."""
    if session is None:
        return None
    return (
        session.interactions.filter(pending=True)
        .select_related("variant", "variant__stage", "funnel", "funnel__plan")
        .first()
    )


def _pending_invite(session, revision, plan) -> Invite | None:
    if session is None or session.status != OPEN or plan is None or session.plan_id != plan.pk:
        return None
    return Invite.pending_for(session).filter(revision=revision).first()


def _invitation_for(invite, command):
    """Validate the exact current invitation, never the newest unanswered story."""
    if invite is None or (str(invite.pk), invite.question_version) != (
        command["interaction_id"],
        command["question_version"],
    ):
        raise _refused("stale_interaction", STALE, None)
    return invite


def _check_revision(revision, expected):
    """The trip is locked; receipt lookup has already preceded this check."""
    if expected is not None and revision.number != expected:
        raise conflict(
            "The trip changed since this result was made.",
            {"revision": revision.number, "expected_revision": expected},
        )


def _remaining(plan, session: Session | None, pending) -> int:
    """How many prompts the plan still holds for the session, as the plan
    states them: actual reservations (including waiting branches), the prompt
    that waits, and four prospective steps for each unreached root that has
    not been replaced in this plan. Replacing a root removes its prospective
    slot, never steps_reserved or funnels_started.
    Zero for a finished session or one without a plan in force.
    """
    if session is None or plan is None or session.status == FINISHED:
        return 0
    left = actions.waiting_branch_steps(session)
    if session.plan_id == plan.id:
        left += session.steps_reserved + (1 if pending is not None else 0)
        ahead = plan.active_order[session.position :]
    else:
        ahead = plan.active_order
    replaced = actions.replaced_local_ids(session, plan)
    return left + STEPS * sum(local not in replaced for local in ahead)


def _line(trip, place: int, total: int, number: int) -> str:
    """Where the person is, as the screen says it."""
    stages = rules.STAGES
    return _in(
        trip,
        f"Theme {place} of {total} · stage {number} of {stages}",
        f"Тема {place} из {total} · этап {number} из {stages}",
    )


def _resumable(trip, session: Session | None, plan, pending) -> bool:
    """Whether ``resume`` would open this stopped interview: a prompt of the
    plan in force waits, or the walk can still display one -- the very test
    ``resume`` refuses by. No plan in force, or the walk with nothing left to
    show -- the prompt that waited stale for good, the position at the end of
    the order, or no room for the next funnel -- leaves it refused."""
    if session is None or plan is None:
        return False
    limits = trips.limits_of(trip)
    follows = session.plan_id != plan.id
    position = 0 if follows else session.position
    waits = not follows and pending is not None
    if follows:
        room = session.steps_displayed + STEPS <= limits.max_system_steps
    else:
        room = admits(limits, session, steps=STEPS, funnels=1)
    return waits or (position < len(plan.active_order) and room)


def _state(trip, revision, session: Session | None, plan, pending) -> dict[str, Any]:
    """The state of the interview, as ``state``, ``stop`` and ``resume`` answer it."""
    stopped = session is not None and session.status == STOPPED
    answered, stage = 0, ""
    if session is not None:
        answered = session.steps_displayed - (1 if pending is not None else 0)
        if pending is not None:
            stage = pending.shown["progress"]["stage"]
    return {
        "stopped": stopped,
        "finished": session is not None and session.status == FINISHED,
        # A stopped interview resumes while the resume would change something:
        # the same room test ``resume`` refuses by.
        "resume_allowed": stopped and _resumable(trip, session, plan, pending),
        "progress": {
            "answered": answered,
            "remaining": _remaining(plan, session, pending),
            "stage": stage,
        },
        "revision": revision.number,
    }


def state(trip) -> dict[str, Any]:
    """Where the interview of the trip stands: ``stopped``, ``finished``,
    ``resume_allowed``, ``progress`` and the ``revision`` of the trip. Reads
    only, and raises no barrier: a trip whose plan is not in force says what
    its session holds, and that nothing may be resumed now."""
    with transaction.atomic():
        revision, session = _locked(trip, None)
        plan = planning.in_force(trip)
        pending = _pending_invite(session, revision, plan) or _pending(session)
        return _state(trip, revision, session, plan, pending)


def stop(trip, *, expected_revision: int | None = None) -> dict[str, Any]:
    """Stop the interview of the trip and answer ``{"state": ...}``. Written
    before anything else is answered or shown: an answer that comes after it
    is 409 ``stopped``, and what the dispatch still held is taken away (PR-14)
    -- an invitation that waited is never displayed, a branch that never
    started gives its reservation back. A stop that comes again finds the
    interview stopped and changes nothing; a finished interview is not
    stopped. 409 ``conflict`` when the trip is not at ``expected_revision``."""
    expected = _revision(expected_revision)
    with transaction.atomic():
        revision, session = _locked(trip, expected)
        if session is None:
            # Stopped before anything was answered: the stop is what begins.
            session = Session.objects.create(
                trip=trip, status=STOPPED, stopped_at=timezone.now(), stop_generation=1
            )
        elif session.status == OPEN:
            actions.invalidate_for_stop(session)
            session.status = STOPPED
            session.stop_generation += 1
            session.stopped_at = timezone.now()
            session.save()
        return {
            "state": _state(trip, revision, session, planning.in_force(trip), _pending(session))
        }


def resume(trip, *, expected_revision: int | None = None) -> dict[str, Any]:
    """Open a stopped interview again and answer ``{"state": ...}``: the
    explicit command of a person, and the only thing that does. 409
    ``conflict`` for an interview that is not stopped, and for one that may
    not be resumed now -- no plan of the trip is in force, or the walk has
    nothing left to show: the prompt that waits was stale for good, or the
    budget is spent. A resume that would change nothing changes nothing."""
    expected = _revision(expected_revision)
    with transaction.atomic():
        revision, session = _locked(trip, expected)
        if session is None or session.status != STOPPED:
            raise conflict(NOT_STOPPED)
        plan = planning.in_force(trip)
        if plan is None:
            raise conflict(CANNOT_RESUME, {"reason": "not_allowed_now"})
        # The walk's own answer, on the session as the walk would find it: a
        # session of another plan follows the plan in force first (``_follow``)
        # -- what was reserved and not shown is released, the position and the
        # funnels started start over, the prompt that waited is stale for good
        # -- and what was displayed is never given back. A resume is worth it
        # while a prompt of the plan in force waits, or the walk can still
        # display one; resuming an interview that would end at once changes
        # nothing, and is refused here. ``_state`` offers the resume by the
        # same test (``resume_allowed``).
        if not _resumable(trip, session, plan, _pending(session)):
            raise conflict(CANNOT_RESUME, {"reason": "not_allowed_now"})
        session.status = OPEN
        session.resumed_at = timezone.now()
        session.save()
        return {"state": _state(trip, revision, session, plan, _pending(session))}


# --- What is shown ------------------------------------------------------------


def _photos(trip, variant) -> list[dict[str, str]]:
    """The photos a prompt offers, in the order of the plan: the reference the
    plan wrote, where the thumbnail is read (an owner-checked path), and what
    the analysis of L1 saw in it, for a person who cannot see the picture."""
    ready = {f"asset:{asset.id}": asset for asset in trips.assets_ready(trip)}
    kept = analysis.accepted_in_force(trip, analysis.versions_in_force())
    found = []
    for text in variant.photo_ids:
        ref = str(Ref.parse(text))
        asset = ready.get(ref)
        if asset is None:
            # Cannot happen for a plan in force; not guessed around.
            raise RuntimeError(f"{ref} is offered and is not an active photo of the trip")
        description = kept[ref].description if ref in kept else ""
        found.append(
            {
                "ref": ref,
                "thumb_url": trips.file_url(trip.id, asset.thumbnail_key),
                "alt": description or asset.name,
            }
        )
    return found


def _place(plan, funnel) -> int:
    """The place of the funnel in the active order of the plan, one-based. A
    funnel the order does not hold -- a start beside the order, the way a
    branch of PR-14 starts one -- is 409 ``funnel_not_active``: a caller's
    mistake is named, never guessed around."""
    try:
        return plan.active_order.index(funnel.local_id) + 1
    except ValueError:
        raise ApiError(
            "funnel_not_active",
            "The funnel is not in the active order of the plan in force.",
            CONFLICT,
            {"funnel": funnel.local_id},
        ) from None


def _document(
    trip, plan, funnel, number: int, variant, ident, *, answered: int, remaining: int, branch=False
) -> dict[str, Any]:
    """What one prompt shows, before its own version: the question of the
    variant, its options and its photos exactly as the plan holds them, the
    flags the screen needs, and where the person is. Nothing is added,
    reordered or rewritten."""
    if variant.photo_context_only:
        kind, english, russian = CONTEXT_WORDS
    else:
        kind, english, russian = STAGE_WORDS[number]
    label = _in(trip, english, russian)
    words = rules.STAGES_OF["ru" if trip.language == "ru" else "en"]
    if branch:
        # A branch stands in no order of the plan: it says what it is, and
        # where in its own walk the person is (PR-14).
        stage = (
            f"{funnel.title} · {_in(trip, 'branch', 'ветвь')} · "
            f"{_in(trip, 'stage', 'этап')} {number} {words}"
        )
    elif funnel.local_id in plan.active_order:
        stage = _line(
            trip, plan.active_order.index(funnel.local_id) + 1, len(plan.active_order), number
        )
    else:
        # A funnel the plan holds out of its active order -- the one a switch
        # brought forward (PR-14), which the plan itself holds in its backlog:
        # where the person is is said by the funnel's own title.
        stage = f"{funnel.title} · {_in(trip, 'stage', 'этап')} {number} {words}"
    return {
        "interaction_id": str(ident),
        "stage": number,
        "stage_label": label,
        "kind": kind,
        "question": variant.question or variant.stage.question or label,
        "options": [{"id": option["id"], "label": option["label"]} for option in variant.options],
        "photos": _photos(trip, variant) if variant.photo_ids else [],
        "context_only": variant.photo_context_only,
        "multiple": variant.kind == "multiple",
        "skip": "skip",
        "free_text": variant.kind == "cue",
        "progress": {
            "answered": answered,
            "remaining": remaining,
            "stage": stage,
        },
        "stopped": False,
        "story_open": number == rules.STAGES,
        "revision": trip.current_revision,
    }


def _display(
    trip, revision, session: Session, plan, funnel, number: int, variant, *, after, branch=False
) -> Interaction:
    """Show one prompt of the funnel in progress and charge it: what was
    reserved for the stage is displayed. The row holds exactly what was shown
    and the digest of it; from here the prompt does not change."""
    ident = uuid.uuid4()
    reserved = session.steps_reserved - 1
    document = _document(
        trip,
        plan,
        funnel,
        number,
        variant,
        ident,
        answered=session.steps_displayed,
        # What ``state`` would answer once this prompt waits: the reserve
        # still counts this prompt until the write below, so ``_remaining``
        # alone is the number -- what is reserved and not shown, the prompt
        # that waits among them, and four for every funnel of the active
        # order ahead, less what a branch replaced.
        remaining=_remaining(plan, session, None),
        branch=branch,
    )
    digest = hashlib.sha256(_canonical(document).encode("utf-8")).hexdigest()
    # The version is a whole number the screen can carry: the first 53 bits of
    # the digest, and never zero -- a JavaScript number holds it whole.
    version = int(digest[:14], 16) >> 3 or 1
    interaction = Interaction.objects.create(
        id=ident,
        trip=trip,
        revision=revision,
        session=session,
        funnel=funnel,
        stage=variant.stage,
        variant=variant,
        question_version=version,
        digest=digest,
        shown={**document, "question_version": version},
        after=after,
    )
    session.steps_reserved = reserved
    session.steps_displayed += 1
    session.stage = number
    session.save()
    return interaction


def admits(
    limits,
    session: Session,
    *,
    steps: int = 0,
    funnels: int = 0,
    branches: int = 0,
    depth: int = 0,
    extra: int = 0,
    clarifications: int = 0,
) -> bool:
    """Whether the budget of the revision admits what a prompt would cost,
    every counter at once (spec/01): ``max_system_steps`` bounds the reserved
    plus the displayed prompts, and the funnels, the branches, the depth, the
    extra steps and the clarifications each have their cap. ``depth`` is the
    depth a branch would stand at.

    Asked under the lock, in the transaction that changes what it counts: two
    funnels started at the same moment are taken one after the other, and the
    second finds what the first reserved. What asks: the dispatch of the
    extraction (``interview.actions``) reserves a branch here -- the branch
    slot, its depth, its four extra steps and the four global steps of its
    funnel -- and a clarification of the dispatch reserves the extra step and
    the clarification it takes; ``start_funnel`` reserves the four global
    steps of a funnel of the plan.
    """
    return (
        session.steps_reserved
        + session.steps_displayed
        + actions.waiting_branch_steps(session)
        + steps
        <= limits.max_system_steps
        and (funnels == 0 or not _funnel_cap_reached(limits, session))
        and session.branches_started + branches <= limits.max_extra_branches
        and max(session.branch_depth, depth) <= limits.max_branch_depth
        and session.extra_steps_started + extra <= limits.max_extra_steps
        and session.clarifications_started + clarifications <= limits.max_clarifications
    )


def _funnel_cap_reached(limits, session: Session) -> bool:
    """Whether the cap of initial funnels of the revision is spent: one
    function decides it, for ``admits``, for the walk and for
    ``start_funnel``."""
    return session.funnels_started >= limits.max_initial_funnels


def _chosen(session: Session, funnel) -> list[str]:
    """The option ids the person chose in the stages before, in this funnel."""
    found: list[str] = []
    rows = Answer.objects.filter(session=session, interaction__funnel=funnel).order_by(
        "created_at", "id"
    )
    for option_ids in rows.values_list("option_ids", flat=True):
        found.extend(option_ids)
    return found


def _prompt_from(funnel, start: int | None, chosen) -> tuple[int, object, int] | None:
    """From stage ``start`` on, the first stage of the funnel that is shown,
    and how many stages before it do not apply. None when the funnel shows
    nothing from there: it ends at that point. Pure: nothing is written."""
    number, passed = start, 0
    while number is not None:
        variant = planning.variant_for(funnel, number, chosen)
        if variant.kind != NOT_APPLICABLE:
            return number, variant, passed
        passed += 1
        number = variant.next_stage
    return None


def _release_unused_extra(session: Session, funnel_id) -> None:
    """The extra steps a branch reserved for the stages of its funnel that
    were never shown are given back: when the funnel ends, or when another
    plan takes the session away from a branch in progress (PR-14)."""
    branch = actions.branch_of_funnel(funnel_id)
    if branch is not None and branch.funnel_id is not None:
        unused = max(0, STEPS - branch.funnel.interactions.count())
        session.extra_steps_started = max(0, session.extra_steps_started - unused)


def _end_funnel(session: Session) -> None:
    """The funnel in progress is over: the stages that were reserved for it
    and never shown are released, and nothing is in progress. When the funnel
    was a branch, what it had taken from the extra budget for the stages that
    are never shown is given back with them (PR-14): the branch reserved its
    four steps before its plan knew which of them would apply."""
    funnel_id = session.funnel_id
    session.funnel = None
    session.stage = None
    session.steps_reserved = 0
    if funnel_id is not None:
        _release_unused_extra(session, funnel_id)


def _finish(session: Session) -> None:
    """The interview has no prompt left to show, or none the budget admits:
    it ends here, with everything that was answered."""
    actions._finish(session)


def _follow(session: Session, plan) -> None:
    """Move the session to the plan in force when another plan took the place
    of the one it ran on: what was reserved and not shown is released, the
    prompt that waited is stale for good, and the funnels of this plan start
    from the first -- ``funnels_started`` counts the funnels of the plan in
    force, so it starts over with the plan. Nothing that was answered is
    touched."""
    if session.plan_id == plan.id:
        return
    for stale in session.interactions.filter(pending=True):
        stale.pending = False
        stale.save(update_fields=["pending"])
    if session.funnel_id is not None:
        # A funnel of the old plan is left in progress: what a branch it was
        # reserved for the stages that are never shown is given back with
        # them (PR-14, the re-plan mid-branch).
        _release_unused_extra(session, session.funnel_id)
    session.plan = plan
    session.funnel = None
    session.stage = None
    session.steps_reserved = 0
    session.position = 0
    session.funnels_started = 0


def start_funnel(
    trip,
    revision,
    limits,
    session: Session,
    plan,
    funnel,
    first,
    *,
    after=None,
    branch=False,
    switched=False,
) -> Interaction | None:
    """Start ``funnel`` of ``plan`` for the session and display its first
    prompt -- ``first``, as ``_prompt_from`` found it: the stage, the variant,
    and how many stages before it do not apply. The stages of the funnel are
    reserved here, in the same transaction that displays the prompt, less the
    ones passed over before the first prompt -- they are never shown and are
    charged nothing --, and the funnel counts as started.

    None when the budget does not admit the funnel: nothing is reserved and
    nothing displayed then, and the caller decides -- the interview ends with
    what it has. 409 ``stopped`` for a session that is stopped, and 422
    ``invalid_contract`` when the cap of initial funnels of the revision is
    reached -- the plan of the trip holds more funnels than the budget
    admits --, so that no caller is left guessing why nothing starts. A
    funnel the active order of the plan does not hold is 409
    ``funnel_not_active``, asked before the session changes at all: a refused
    start leaves the row exactly as it was -- the session is saved only with
    the display, so a caller that catches the refusal and saves the session
    reserves nothing in the database.

    The caller holds the locks of the trip and of the session, and has brought
    the session to ``plan`` (``_follow``). A funnel of the active order moves
    the session past its place in the order. A branch (``branch=True``) does
    not: its counters were reserved when the dispatch asked for its funnel
    (PR-14), it stands in no order of the plan, and it does not count as one
    of the plan's started funnels. A funnel an action switched to
    (``switched=True``) starts where it stands, in the order or in the
    backlog, and counts as started; a direct start of a funnel the order does
    not hold stays 409 ``funnel_not_active``.
    """
    if session.status == STOPPED:
        raise _refused("stopped", STOPPED_MESSAGE, None)
    if not branch and _funnel_cap_reached(limits, session):
        raise unprocessable(
            "invalid_contract",
            FUNNEL_LIMIT.format(limit=limits.max_initial_funnels),
            {"reason": "funnel_limit"},
        )
    if not admits(limits, session, steps=STEPS, funnels=0 if branch else 1):
        return None
    # The place is named before the session changes at all: a start beside the
    # order is refused with nothing reserved -- in memory or in the database.
    # A branch of PR-14 stands in no order; a switch takes the walk where the
    # action sent it, in the order or in the backlog -- neither is a mistake.
    if not branch and not switched:
        _place(plan, funnel)
    if not branch and funnel.local_id in plan.active_order:
        session.position = max(session.position, plan.active_order.index(funnel.local_id) + 1)
    session.funnel = funnel
    session.steps_reserved += STEPS
    if not branch:
        session.funnels_started += 1
    number, variant, passed = first
    session.steps_reserved -= passed
    return _display(
        trip, revision, session, plan, funnel, number, variant, after=after, branch=branch
    )


def _next_prompt(trip, revision, limits, session, plan, *, after=None):
    """Display what comes next, inside the transaction that holds the locks:
    the next stage of the funnel in progress, or the first prompt of the next
    funnel of the active order (``start_funnel``). A stage that does not apply
    is passed over and charged nothing. A funnel that a branch replaced, or
    whose topic an action closed, is passed over too (PR-14), and the walk
    goes to the funnel an action switched to first.

    None when the turn is the dispatch's (an invitation waiting to be shown, a
    branch being made: the interview asks again), when nothing is left to
    show, or when the budget does not admit the next funnel -- the session is
    finished then, with everything it answered. A stopped session is refused
    (409 ``stopped``): nothing is displayed after a stop.
    """
    if session.status == STOPPED:
        raise _refused("stopped", STOPPED_MESSAGE, None)
    if session.status == FINISHED:
        # An action of the dispatch finished the interview at this very turn:
        # nothing more is displayed, with everything that was answered.
        return None
    _follow(session, plan)
    while True:
        if session.status == FINISHED:
            return None
        if session.funnel is None:
            if actions.turn_holder(session) is not None:
                # The dispatch holds the turn: the invitation is shown, or the
                # branch is started or waited for, before the walk goes on.
                # The interview is not over while it holds something.
                return None
            switched = actions.pending_switch(trip, revision, session, plan)
            if session.status == FINISHED or actions.turn_holder(session) is not None:
                return None
            replaced, closed = (
                actions.replaced_local_ids(session, plan),
                actions.closed_topic_refs(session),
            )
            while session.position < len(plan.active_order):
                local = plan.active_order[session.position]
                if local in replaced:
                    session.position += 1
                    continue
                if plan.funnels.get(local_id=local).scope_ref in closed:
                    session.position += 1
                    continue
                break
            if switched is None and session.position >= len(plan.active_order):
                _finish(session)
                return None
            funnel = (
                switched.funnel
                if switched is not None
                else plan.funnels.get(local_id=plan.active_order[session.position])
            )
            first = _prompt_from(funnel, 1, ())
            if first is None:
                if switched is not None:
                    actions.refuse_switch(trip, revision, session, plan, switched, "shows_nothing")
                else:
                    # An ordinary empty root is not started or reserved.
                    session.position += 1
                continue
            if _funnel_cap_reached(limits, session):
                if switched is not None:
                    actions.refuse_switch(trip, revision, session, plan, switched, "cap")
                    continue
                # The cap of initial funnels of the budget is reached: like
                # the steps cap, the interview ends here, with everything it
                # answered -- the plan asked for more funnels than the budget
                # of the trip admits.
                _finish(session)
                return None
            shown = start_funnel(
                trip,
                revision,
                limits,
                session,
                plan,
                funnel,
                first,
                after=after,
                switched=switched is not None,
            )
            if shown is None:
                if switched is not None:
                    actions.refuse_switch(trip, revision, session, plan, switched, "cap")
                    continue
                _finish(session)
                return None
            return shown
        funnel = session.funnel
        found = _prompt_from(funnel, session.stage, _chosen(session, funnel))
        if found is None:
            _end_funnel(session)
            session.save()
            continue
        number, variant, passed = found
        session.steps_reserved -= passed
        # Every prompt of a branch names the branch, as its first does: where
        # the person is is said by the branch, not by a count of a plan it is
        # not in (third round).
        return _display(
            trip,
            revision,
            session,
            plan,
            funnel,
            number,
            variant,
            after=after,
            branch=actions.branch_of_funnel(funnel.pk) is not None,
        )


def interaction(trip) -> dict[str, Any] | None:
    """The one screen that is current: the prompt that waits, the invitation
    or branch the dispatch holds the turn for (PR-14), or the next one,
    displayed now. None when the interview is stopped or finished.

    The barriers come first: 409 ``analysis_incomplete``, ``not_grouped`` /
    ``grouping_stale`` and ``not_planned`` / ``plan_stale`` when the trip is not
    analysed, grouped and planned as it is now -- nothing is shown then. A
    prompt that waits is shown again as it is: a reload or a second tab
    changes nothing and charges nothing. It is served under the revision in
    force: what the trip moved to since it was displayed is what an answer
    names. Between prompts the dispatch takes its turn: 409 ``branch_pending``
    while a branch holds it and its call is still on its way.
    """
    waiting_status = None
    with transaction.atomic():
        revision, session = _locked(trip, None)
        if session is not None and session.status != OPEN:
            return None
        plan = planning.barrier(trip, planning.versions_in_force())
        limits = trips.limits_of(trip)
        if session is None:
            session = Session.objects.create(trip=trip)
        invitation = _pending_invite(session, revision, plan)
        if invitation is not None:
            return dict(invitation.shown)
        # A revision or plan change cannot leave an older invitation pending.
        Invite.invalidate_pending(session, "stale_interaction")
        current = _pending(session)
        document = actions.take_turn(trip, revision, limits, session, plan, pending=current)
        if document is not None:
            return document
        while session.status == OPEN:
            holder = actions.turn_holder(session)
            # Read again after the dispatch: what it closed is not served.
            current = _pending(session)
            if current is not None and session.plan_id == plan.id:
                served = dict(current.shown)
                served["revision"] = revision.number
                return served
            if (
                holder is not None
                and holder.kind == actions.BRANCH
                and holder.funnel_id is None
                and (session.funnel_id is None or session.plan_id != plan.id)
            ):
                # Leave the transaction before refusing: the reservation and
                # its job must commit before the client asks again.
                waiting_status = holder.job.status if holder.job_id is not None else ""
                break
            shown = _next_prompt(trip, revision, limits, session, plan)
            if shown is not None:
                return dict(shown.shown)
            # A switch may have been refused at the boundary, and its
            # fallback now holds the turn. Execute that holder, not another
            # extraction. The next iteration handles its wait or resumes
            # the walk if the fallback had no remaining effect.
            holder = actions.turn_holder(session)
            if holder is None or session.status != OPEN:
                return None
            document = actions.take_holder(trip, revision, limits, session, plan, holder)
            if document is not None:
                return document
    if waiting_status is not None:
        raise _refused(
            actions.BRANCH_PENDING,
            actions.BRANCH_PENDING_MESSAGE,
            {"job_status": waiting_status},
        )
    return None


# --- What is answered ---------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Choice:
    """An answer to a question, as it is stored."""

    status: str
    option_ids: list[str]
    hero_ref: str = ""
    context_ref: str = ""
    text: str = ""


def _receipt(trip, key: str) -> Answer | None:
    """The answer a command under ``key`` stored, for this trip."""
    return Answer.objects.filter(trip_id=trip.pk, idempotency_key=key).first()


def _made_a_boundary(earlier: Answer) -> bool:
    """Whether the command that stored this answer asked for an extraction
    (PR-13): a story always; an answer that ended a funnel, or that carried
    the person's own words. A structured click alone asked for none."""
    if earlier.kind == Answer.Kind.STORY:
        return True
    interaction = earlier.interaction
    return interaction is not None and (
        bool(earlier.text) or interaction.variant.next_stage is None
    )


def _replayed(trip, earlier: Answer, fingerprint: str, kind: str) -> dict[str, Any]:
    """The first result of a command sent again under its key, when it asked
    the same, marked ``"replayed": True`` -- a first result carries no marker
    (the API sets the ``Idempotency-Key-Replayed`` header from it, as the trips
    API does); 409 ``conflict`` when the command asked something else. The
    prompt its ``next`` names is served under the revision in force while it
    still waits there, as ``interaction`` serves it; one that was answered, or
    that waits under another plan, is handed back as it was shown. A command
    that asked for an extraction -- a story, or an answer that ended a
    boundary -- answers with the state of the extractions as they stand now: a
    reading, never a stored result, and never None where the first answer made
    a job (PR-13)."""
    if earlier.request_hash != fingerprint or earlier.kind != kind:
        raise conflict(KEY_REUSE)
    if kind == Answer.Kind.STORY or _made_a_boundary(earlier):
        return {
            "answer_id": str(earlier.id),
            "job_state": l4.extraction_state(trip),
            "replayed": True,
        }
    nxt = Interaction.objects.filter(after=earlier).first()
    served = dict(nxt.shown) if nxt is not None else None
    if nxt is not None and nxt.pending:
        plan = planning.in_force(trip)
        if plan is not None and nxt.session.plan_id == plan.id:
            served["revision"] = trips.revision_in_force(trip).number
    return {
        "answer_id": str(earlier.id),
        "next": served,
        "job_state": None,
        "replayed": True,
    }


def _choice(shown: dict, options: list[dict], command: dict, limits) -> _Choice:
    """What the person answered, checked against what the prompt offered
    (``shown``) and against the options of the variant as the plan holds them
    (``options``: their status is not on the screen): 422 ``invalid_input`` for
    anything the prompt does not offer, and for two kinds in one answer --
    options, a photo and words are one at a time (spec/02)."""
    offered = {option["id"]: option for option in options}
    photos = [photo["ref"] for photo in shown["photos"]]
    ids, asset, text, status = (
        command["option_ids"],
        command["asset_id"],
        command["text"],
        command["status"],
    )
    if status is not None:
        if status not in rules.SKIPS:
            raise unprocessable("invalid_input", NOT_OFFERED, {"status": [NOT_OFFERED]})
        if ids or asset is not None or text is not None:
            raise unprocessable("invalid_input", ONLY_STATUS, {"status": [ONLY_STATUS]})
        return _Choice(rules.STATUS_OF_SKIP[status], [])
    if not ids and asset is None and text is None:
        raise unprocessable("invalid_input", EMPTY_ANSWER, {"option_ids": [EMPTY_ANSWER]})
    # One kind in one answer (spec/02): options, or a photo, or words.
    # The second kind given is named, in this order.
    given = [
        name
        for name, present in (
            ("option_ids", bool(ids)),
            ("asset_id", asset is not None),
            ("text", text is not None),
        )
        if present
    ]
    if len(given) > 1:
        raise unprocessable("invalid_input", ONE_KIND, {given[1]: [ONE_KIND]})
    if any(ident not in offered for ident in ids):
        raise unprocessable("invalid_input", NOT_OFFERED, {"option_ids": [NOT_OFFERED]})
    if len(set(ids)) != len(ids):
        raise unprocessable("invalid_input", ONCE, {"option_ids": [ONCE]})
    if len(ids) > 1 and not shown["multiple"]:
        raise unprocessable("invalid_input", ONE_OPTION, {"option_ids": [ONE_OPTION]})
    if len(ids) > 1 and any(offered[ident]["status"] in EXCLUSIVE for ident in ids):
        raise unprocessable("invalid_input", ALONE, {"option_ids": [ALONE]})
    hero, context = "", ""
    if asset is not None:
        try:
            ref = Ref.parse(asset) if isinstance(asset, str) else None
        except ValueError:
            ref = None
        if ref is None or ref.kind != "asset" or str(ref) not in photos:
            raise unprocessable("invalid_input", NOT_OFFERED, {"asset_id": [NOT_OFFERED]})
        # Only the leading photo of the funnel is a hero. A photo shown on any
        # other stage is there for the context: chosen, it is kept as a
        # context reference on the answer, never as the hero.
        if shown["kind"] == "hero":
            hero = str(ref)
        else:
            context = str(ref)
    if text is not None and not shown["free_text"]:
        raise unprocessable("invalid_input", NO_TEXT, {"text": [NO_TEXT]})
    if text is not None:
        _text_problems(text, limits)
    # An option that states nothing makes the answer say so; an option that
    # states something -- or several that do not all say the same -- is
    # answered.
    stated = {offered[ident]["status"] for ident in ids}
    special = next(iter(stated)) if len(stated) == 1 else None
    return _Choice(
        OPTION_TO_ANSWER_STATUS.get(special, ANSWERED), list(ids), hero, context, text or ""
    )


def _option_problem(option_id: str, problems: list[dict]) -> ApiError:
    """422 ``invalid_contract``: the option chosen cannot be stored as the plan
    wrote it, naming the option and what is wrong with it."""
    return unprocessable(
        "invalid_contract", BAD_OPTION, {"option_id": option_id, "problems": problems}
    )


def _scope_problem(option_id: str, where: str, member: str, draft: dict, funnel) -> ApiError:
    """422 ``invalid_contract``: a draft of the option is scoped to, or is
    about, something outside the funnel. The message names what it is: the
    whole trip, another topic, another memory."""
    role = "scoped to" if member == "scope_ref" else "about"
    cause = {
        "funnel": "the whole trip",
        "topic": "another topic",
        "memory": "another memory",
    }.get(Ref.parse(draft[member]).kind, "something outside the funnel")
    return _option_problem(
        option_id,
        [
            {
                "path": f"{where}.{member}",
                "code": "scope",
                "message": (
                    f"{draft[member]} is outside {funnel.scope_ref}: a draft of this funnel is "
                    f"{role} {cause}, never {role} {funnel.scope_ref} or what lies inside it"
                ),
            }
        ],
    )


def _drafts_of(at: str, claims: list, requests: list):
    """``(where, draft)`` of every draft of an option, claims first."""
    for place, draft in enumerate(claims):
        yield f"{at}.claim_drafts[{place}]", draft
    for place, draft in enumerate(requests):
        yield f"{at}.request_drafts[{place}]", draft


def _effects(trip, revision, current: Interaction, answer: Answer) -> None:
    """What the chosen option makes: its claim drafts become claims, with the
    answer as their source and the status of what a person stated; its request
    drafts become requests, each ``claim:option<N>`` replaced by the claim
    made from that draft of the same option, and the answer among the sources.

    Only the option the person chose is read: an unchosen option leaves
    nothing. A draft scoped to something outside the funnel, one about
    something outside it, or one ``knowledge.services`` refuses, refuses the
    answer as a whole (422 ``invalid_contract``, naming the option): the
    transaction of the answer then stores nothing -- not the claims an
    earlier draft of the same option had already made.
    """
    funnel, variant = current.funnel, current.variant
    provenance_value = {"producer": "person", "input_hash": current.digest}

    def read(_ref) -> str | None:
        return answer.original()

    for index, option in enumerate(variant.options):
        if option["id"] not in answer.option_ids:
            continue
        at = f"$.options[{index}]"
        claims, requests = option["claim_drafts"], option["request_drafts"]
        # Every scope is checked before anything is written: where a draft is
        # scoped to, and what it is about. The subject of a request draft that
        # leans on a claim of the same option stands for that claim until the
        # claims are made; it is read then.
        for where, draft in _drafts_of(at, claims, requests):
            for member in ("scope_ref", "subject_ref"):
                about = draft[member]
                if member == "subject_ref" and Ref.parse(about).placeholder_index is not None:
                    continue
                # One rule judges the scope on both sides -- the validation of
                # a plan applied it before anything was stored, and the
                # session applies it here, at the choice of a person.
                if not planning.subject_in_scope(
                    trip, revision.number, funnel.scope_kind, funnel.scope_ref, about
                ):
                    raise _scope_problem(option["id"], where, member, draft, funnel)
        made: dict[int, str] = {}
        try:
            for number, draft in enumerate(claims):
                claim = knowledge.record_claim(
                    trip,
                    subject_ref=draft["subject_ref"],
                    scope_ref=draft["scope_ref"],
                    predicate=draft["predicate"],
                    value=draft["value"],
                    certainty="stated",
                    source_refs=[refs.answer_ref(answer)],
                    provenance_value=provenance_value,
                    original_text=read,
                    expected_revision=revision.number,
                )
                made[number] = known.claim_ref(claim).id
            for number, draft in enumerate(requests):
                knowledge.create_request(
                    trip,
                    _request(draft, made, answer),
                    producer=planning.PRODUCER,
                    original_text=read,
                    expected_revision=revision.number,
                    path=f"{at}.request_drafts[{number}]",
                )
        except ApiError as error:
            if error.code != "invalid_contract":
                raise
            # Not storable as the plan wrote it: refused as a whole.
            raise _option_problem(option["id"], list(error.details["problems"])) from None


def _claim(text: str, made: dict[int, str]) -> str:
    """A reference of a request draft: the placeholder of a claim draft becomes
    the claim made from it; any other reference stays as it is."""
    ref = Ref.parse(text)
    index = ref.placeholder_index
    if index is None:
        return text
    if index not in made:
        # Cannot happen for a plan that passed: refused, not guessed.
        raise unprocessable(
            "invalid_contract",
            BAD_OPTION,
            {"problems": [{"path": "$", "code": "placeholder"}]},
        )
    return f"claim:{made[index]}"


def _request(draft: dict, made: dict[int, str], answer: Answer) -> dict:
    """A request draft of the chosen option, as it is stored: the placeholders
    replaced by the claims that were made, and the answer among its sources
    (spec/01: the actual Answer ID is attached when the option is chosen)."""
    item = copy.deepcopy(dict(draft))
    item["source_refs"] = [str(refs.answer_ref(answer))]

    def walk(node, key=None):
        if isinstance(node, dict):
            return {name: walk(value, name) for name, value in node.items()}
        if isinstance(node, list):
            return [walk(value, key) for value in node]
        if key in catalog.PAYLOAD_REFS and isinstance(node, str):
            return _claim(node, made)
        return node

    item["payload"] = walk(item["payload"])
    item["subject_ref"] = _claim(item["subject_ref"], made)
    return item


def answer(
    trip,
    *,
    interaction_id,
    question_version,
    option_ids=(),
    asset_id=None,
    text=None,
    status=None,
    idempotency_key,
    expected_revision=None,
) -> dict[str, Any]:
    """Store one answer to the current interaction and answer
    ``{"answer_id", "next", "job_state"}``: ``next`` is the prompt displayed
    after it, or None when the interview ended. ``job_state`` is where the
    extractions of the trip stand when the answer ended a boundary of the
    interview -- a funnel of it ended here, or the person gave words of their
    own --, and None when it did not (PR-13). A command sent again under its
    key is answered with its first result -- ``job_state`` as it stands now,
    a reading and not a stored result --, marked ``"replayed": True``.

    Refused, and then nothing is stored: 400 ``invalid`` for a member of the
    wrong type or a key that is not a key; 409 ``stopped`` for ordinary
    answers after stop, including replays (spec/01). Only an explicit
    invitation receipt can be replayed after stop. Receipts precede revision
    rejection; 409 ``conflict``
    for a stale ``expected_revision`` and for a key sent again with another
    body; 409 ``stale_interaction`` when the interaction or the version is not
    the current one, the interview is finished, or another plan took the place
    of the one the prompt was shown under; 422 ``invalid_input`` for a choice
    the prompt does not offer; 422 ``invalid_contract`` when the option chosen
    cannot be stored as the plan wrote it. An invitation or clarification
    uses the same identity and version with text alone, stored as a linked
    story; its receipt has the story shape (answer_id and job_state).
    """
    command = {
        "interaction_id": _string(interaction_id, "interaction_id"),
        "question_version": _integer(question_version, "question_version"),
        "option_ids": _ids(option_ids, "option_ids"),
        "asset_id": _string(asset_id, "asset_id"),
        "text": _string(text, "text"),
        "status": _string(status, "status"),
        "expected_revision": _revision(expected_revision),
    }
    if command["interaction_id"] is None:
        raise invalid(MALFORMED, {"interaction_id": [NOT_A_STRING]})
    if command["question_version"] is None:
        raise invalid(MALFORMED, {"question_version": [NOT_AN_INTEGER]})
    key = _key(idempotency_key)
    fingerprint = _digest("answer", command)
    with transaction.atomic():
        revision, session = _locked(trip, None)
        earlier = _receipt(trip, key)
        invitation_receipt = earlier is not None and earlier.invites.exists()
        # Spec/01 refuses ordinary prompt answers after stop, even replays.
        # Only a stored invitation answer has the receipt-first exception.
        if session is not None and session.status == STOPPED and not invitation_receipt:
            raise _refused("stopped", STOPPED_MESSAGE, None)
        if earlier is not None:
            kind = Answer.Kind.STORY if invitation_receipt else Answer.Kind.QUESTION
            return _replayed(trip, earlier, fingerprint, kind)
        _check_revision(revision, command["expected_revision"])
        plan = planning.barrier(trip, planning.versions_in_force())
        invitation = _pending_invite(session, revision, plan)
        if invitation is not None:
            _invitation_for(invitation, command)
            # The invitation offers words, not options, a photo or a skip.
            if command["status"] is not None:
                raise unprocessable("invalid_input", NOT_OFFERED, {"status": [NOT_OFFERED]})
            choice = _choice(invitation.shown, [], command, trips.limits_of(trip))
            return _store_story(
                trip,
                revision,
                session,
                key,
                fingerprint,
                text=choice.text,
                invite=invitation,
            )
        current = _pending(session)
        if current is None or session.plan_id != plan.id:
            raise _refused("stale_interaction", STALE, None)
        if (str(current.id), current.question_version) != (
            command["interaction_id"],
            command["question_version"],
        ):
            raise _refused(
                "stale_interaction",
                STALE,
                {"interaction_id": str(current.id), "question_version": current.question_version},
            )
        limits = trips.limits_of(trip)
        choice = _choice(current.shown, current.variant.options, command, limits)
        return _store(trip, revision, limits, session, plan, current, choice, key, fingerprint)


def _store(
    trip,
    revision,
    limits,
    session: Session,
    plan,
    current: Interaction,
    choice: _Choice,
    key: str,
    fingerprint: str,
) -> dict[str, Any]:
    """The answer, what it makes, and what comes after it -- one transaction."""
    if choice.option_ids and current.variant.kind == "photo":
        # A variant that shows photos offers photos alone (N11): the plan may
        # carry options there, and a chip of them cannot be stored. The
        # answer is refused as a whole, before anything is written.
        raise _option_problem(
            choice.option_ids[0],
            [
                {
                    "path": "$",
                    "code": "variant_kind",
                    "message": (
                        "a variant that shows photos offers photos alone: its options cannot "
                        "be chosen"
                    ),
                }
            ],
        )
    answer = Answer.objects.create(
        trip=trip,
        revision=revision,
        session=session,
        interaction=current,
        kind=Answer.Kind.QUESTION,
        stop_generation=session.stop_generation,
        status=choice.status,
        option_ids=choice.option_ids,
        hero_ref=choice.hero_ref,
        context_ref=choice.context_ref,
        text=choice.text,
        idempotency_key=key,
        request_hash=fingerprint,
    )
    # From here the prompt is answered, whatever happens next: it waits no
    # more, and when it was answered is written with that, once.
    current.pending = False
    current.answered_at = answer.created_at
    current.save(update_fields=["pending", "answered_at"])
    if choice.status == ANSWERED:
        _effects(trip, revision, current, answer)
    answered = current.variant.stage.stage
    following = current.variant.next_stage
    if following is None:
        _end_funnel(session)
    else:
        # The stages the variant passes over are never shown: the steps
        # reserved for them are released with the answer.
        session.steps_reserved -= following - answered - 1
        session.stage = following
    session.save()
    shown = _next_prompt(trip, revision, limits, session, plan, after=answer)
    # The boundary of L4 (PR-13): a funnel of the interview ended here, or the
    # person gave words of their own. A structured click alone -- an option
    # chosen or a photo picked, with nothing said -- starts no extraction; its
    # answers are covered by the boundary that ends their funnel, or by this
    # one when words came with it. The job is asked for inside this
    # transaction; its message leaves at the commit.
    job_state = None
    if following is None or choice.text:
        job_state = l4_job.boundary(trip, session)
    return {
        "answer_id": str(answer.id),
        "next": dict(shown.shown) if shown is not None else None,
        "job_state": job_state,
    }


# --- A story ------------------------------------------------------------------


def _text_problems(text: str, limits) -> None:
    """One rule for free text, the answer to a cue and a story alike: words
    that can be stored, and no longer than the revision of the trip keeps. A
    text of format characters alone -- zero-width, bidi controls, the soft
    hyphen -- is an empty text: ``str.strip`` does not remove them. 422
    ``invalid_input`` naming the text, and the first character refused when
    a character is the reason.

    The session is stricter than the shared rule of ``core.text`` (which
    keeps a soft hyphen, a zero-width space and a joiner as typed): it
    refuses every format character, because the page strips them before it
    sends and the words it keeps hold none (PR-12). One rule of a storable
    text for the two is still owed."""
    words = "".join(char for char in text if unicodedata.category(char) != "Cf")
    if not words.strip():
        raise unprocessable("invalid_input", EMPTY_TEXT, {"text": [EMPTY_TEXT]})
    if len(text) > limits.max_story_chars:
        raise unprocessable(
            "invalid_input",
            TEXT_TOO_LONG.format(limit=limits.max_story_chars),
            {"text": [TEXT_TOO_LONG.format(limit=limits.max_story_chars)]},
        )
    refused = next(
        (
            char
            for char in text
            if unicodedata.category(char) in ("Cs", "Cf")
            or (unicodedata.category(char) == "Cc" and char not in "\n\t\r")
        ),
        None,
    )
    if refused is not None:
        raise unprocessable(
            "invalid_input",
            TEXT_UNSTORABLE,
            {"text": [f"{TEXT_UNSTORABLE} ({named(refused)})"]},
        )


def _about(trip, revision, command: dict) -> None:
    """A story may say what it is about: a topic in force of the trip, and a
    memory of the trip. Anything else is 422 ``invalid_input``, naming the
    member and saying why."""
    for name, kinds in (("topic_ref", ("topic",)), ("memory_ref", ("memory",))):
        if command[name] is None:
            continue
        problems = Problems()
        reader = Reader(trip.id, revision.number, None, False, problems)
        reader.ref(command[name], kinds, f"$.{name}")
        if problems:
            raise unprocessable(
                "invalid_input",
                NOT_A_RECORD.format(kind=name.partition("_")[0]),
                {name: [problem.message for problem in problems]},
            )


_OMITTED = object()


def story(
    trip,
    *,
    text,
    topic_ref=None,
    memory_ref=None,
    interaction_id=_OMITTED,
    question_version=_OMITTED,
    idempotency_key,
    expected_revision=None,
) -> dict[str, Any]:
    """Keep a story the person gave freely, exactly as it was typed, and
    answer ``{"answer_id", "job_state"}``, where ``job_state`` is where the
    extractions of the trip stand now (PR-13): the story is extracted, and
    nothing of the interview is resumed for it. The command sent again under
    its key is answered with its first result -- ``job_state`` as it stands
    now, a reading and not a stored result --, marked ``"replayed": True``.
    It counts as no question: nothing is reserved and nothing displayed.
    An ordinary story is never attached to a prompt. To answer an invitation,
    name both interaction_id and question_version; null or incomplete
    identity is 422 invalid_input. The invitation must still be current.
    Only ordinary stories may arrive
    while stopped or finished, and they never resume the interview.

    Refused: 400 ``invalid`` (a member of the wrong type, no key); 409
    ``conflict`` (a stale ``expected_revision``, a key sent again with another
    body); 422 ``invalid_input`` (a story without words, one too long for the
    revision of the trip, one more than the trip keeps, or a topic or a memory
    that is not this trip's).
    """
    command = {
        "text": _string(text, "text"),
        "topic_ref": _string(topic_ref, "topic_ref"),
        "memory_ref": _string(memory_ref, "memory_ref"),
        "expected_revision": _revision(expected_revision),
    }
    if command["text"] is None:
        raise invalid(MALFORMED, {"text": [NOT_A_STRING]})
    if interaction_id is not _OMITTED or question_version is not _OMITTED:
        # Only omission of both members means a voluntary story. An explicit
        # null or an incomplete identity must never turn into unbound words.
        problems = {}
        if not isinstance(interaction_id, str) or not interaction_id:
            problems["interaction_id"] = [NOT_A_STRING]
        if (
            isinstance(question_version, bool)
            or not isinstance(question_version, int)
            or question_version < 1
        ):
            problems["question_version"] = [NOT_AN_INTEGER]
        if problems:
            raise unprocessable("invalid_input", MALFORMED, problems)
        command["interaction_id"] = interaction_id
        command["question_version"] = question_version
    key = _key(idempotency_key)
    fingerprint = _digest("story", command)
    with transaction.atomic():
        revision, session = _locked(trip, None)
        earlier = _receipt(trip, key)
        if earlier is not None:
            return _replayed(trip, earlier, fingerprint, Answer.Kind.STORY)
        _check_revision(revision, command["expected_revision"])
        invite = None
        if "interaction_id" in command:
            if session is not None and session.status == STOPPED:
                raise _refused("stopped", STOPPED_MESSAGE, None)
            invite = _invitation_for(
                _pending_invite(session, revision, planning.in_force(trip)), command
            )
        _about(trip, revision, command)
        return _store_story(
            trip,
            revision,
            session,
            key,
            fingerprint,
            text=command["text"],
            topic_ref=command["topic_ref"],
            memory_ref=command["memory_ref"],
            invite=invite,
        )


def _store_story(
    trip,
    revision,
    session,
    key,
    fingerprint,
    *,
    text,
    topic_ref=None,
    memory_ref=None,
    invite=None,
):
    """Keep the words and the explicitly selected invitation in one transaction."""
    limits = trips.limits_of(trip)
    _text_problems(text, limits)
    # An invitation already spent its display step; only voluntary stories
    # consume the separate submission quota.
    if invite is None:
        kept = Answer.objects.filter(
            trip_id=trip.pk, kind=Answer.Kind.STORY, invites__isnull=True
        ).count()
        if kept >= limits.max_story_submissions:
            raise unprocessable(
                "invalid_input",
                STORY_LIMIT.format(limit=limits.max_story_submissions),
                {"text": [STORY_LIMIT.format(limit=limits.max_story_submissions)]},
            )
    if session is None:
        session = Session.objects.create(trip=trip)
    stored = Answer.objects.create(
        trip=trip,
        revision=revision,
        session=session,
        kind=Answer.Kind.STORY,
        status=ANSWERED,
        option_ids=[],
        text=text,
        topic_ref=topic_ref or "",
        memory_ref=memory_ref or "",
        given_while_stopped=session.status == STOPPED,
        stop_generation=session.stop_generation,
        idempotency_key=key,
        request_hash=fingerprint,
    )
    if invite is not None:
        invite.answer = stored
        invite.answered_at = stored.created_at
        invite.save(update_fields=["answer", "answered_at"])
    job_state = l4_job.boundary(trip, session)
    return {"answer_id": str(stored.id), "job_state": job_state}


__all__ = ["answer", "interaction", "planning", "resume", "state", "stop", "story"]
