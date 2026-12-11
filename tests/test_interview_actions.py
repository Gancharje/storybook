"""The dispatch of the actions of L4 (``interview.actions``, PR-14): what each
action does when the interview takes it, the counters the budget reserves for
branches and clarifications, and what a stop takes away.

The clauses of the card, each with its test: two branches at depth one and
two, ten extra steps, two clarifications -- a third branch and a third level
refused; concurrent attempts on two database connections and replays safe; a
replacement of an unstarted root that releases only what was never shown; a
stop that beats what waited and what was extracted from words given after it;
and a branch that needs no visual evidence at all.

The trip is the kit's; the extractions are run against stand-ins of the
gateway (``tests.l1.Gateway`` runs the validators the layer gave), and the
branch's targeted call is driven by the real runner: under ``JOBS_EAGER`` the
delivery at the commit claims the job, runs its handler and finishes it. No
model is called.
"""

import threading
from types import SimpleNamespace

import pytest
from django.db import connection, transaction

from tests import handoff
from tests import l4 as mine
from tests.l1 import Gateway
from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.l3 import MODEL, visual
from tests.test_interview_kit import (
    P01,
    P02,
    TOPIC,
    Book,
    current,
    first_option,
    new_key,
    refused,
    say,
    session_of,
    walk,
)
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_l3_branch import branch_answer
from travelbook.core.errors import ApiError
from travelbook.interview import actions, l3_targeted, planning, services
from travelbook.interview import l4 as l4_module
from travelbook.interview.models import (
    Answer,
    Dispatch,
    Extraction,
    Funnel,
    Interaction,
    Invite,
    Plan,
)
from travelbook.jobs import registry
from travelbook.jobs import services as jobs
from travelbook.jobs.models import Job
from travelbook.trips import services as trips
from travelbook.trips.models import Revision

# The kit's photos are analysed and grouped by the real jobs of L1 and L2,
# the extractions are paid, and the branch's targeted call is driven by the
# real runner: the handlers refuse a paid call inside a transaction, so the
# tests run outside one, as the tests of the interview do on main.
pytestmark = [pytest.mark.django_db, runs_the_handler]

MEMORY = "memory:m01"
STORY = "Мы сидели у воды, пока не стемнело, и продавец предложил блинчик."
WORDS = "Помню свет на воде и длинный вечер."


def memory_ref(book) -> str:
    return book.aliases[MEMORY]


def topic_ref(book, name: str) -> str:
    return book.aliases[f"topic:{name}"]


def propose(book, act, *, fallbacks=(), text: str = STORY) -> Extraction:
    """An extraction that proposes ``act``: a story is told -- the person's
    own words, kept as they are typed -- and its boundary is extracted against
    a stand-in of the gateway."""
    services.story(book.trip, text=text, idempotency_key=new_key())
    result = mine.run(
        book.trip, mine.payload_of(book), Gateway(mine.response(act=act, fallbacks=fallbacks))
    )
    (entry,) = result["extractions"]
    return Extraction.objects.get(pk=entry["extraction_id"])


def cap_revision(book, **caps) -> None:
    """The revision of the trip keeps other caps, as a revision created under
    other settings would."""
    revision = trips.revision_in_force(book.trip)
    Revision.objects.filter(pk=revision.pk).update(limits={**revision.limits, **caps})


def branch_action(book, *, scope=None, goal="Каким был вечер у воды?", **given) -> dict:
    """A ``create_funnel`` about the memory of the trip: the goal and the
    memory parent the specification asks a branch to name. ``scope`` names
    another target -- a topic of the trip -- for a branch of another scope."""
    return mine.action(
        "create_funnel",
        target_ref=scope if scope is not None else memory_ref(book),
        parent_memory_ref=memory_ref(book),
        new_goal=goal,
        **given,
    )


def answer_branch(book) -> None:
    """The branch's three stages are answered: a choice, a choice, and words
    that end it -- its third stage does not apply, and costs nothing."""
    shown = current(book)
    assert shown["photos"] == []  # a branch needs no visual evidence
    say(book, shown, option_ids=[shown["options"][0]["id"]])
    shown = current(book)
    say(book, shown, option_ids=[shown["options"][0]["id"]])
    shown = current(book)
    assert shown["free_text"] is True
    say(book, shown, text=WORDS)


def answer_branch_with_a_photo(book) -> None:
    """A branch about a topic walks its four stages: two choices, a photo
    chosen as the hero, and words that end it."""
    for _ in range(2):
        shown = current(book)
        say(book, shown, option_ids=[shown["options"][0]["id"]])
    shown = current(book)
    assert shown["photos"], "the branch's stage of choosing a hero"
    say(book, shown, asset_id=shown["photos"][0]["ref"])
    say(book, current(book), text=WORDS)


def topic_branch_answer(book, *, local: str, scope: str, photos=(P01, P02)) -> dict:
    """One output of the targeted call about a topic, with the topic's photos:
    its stage of choosing a hero applies, and the branch walks all four
    stages."""
    answer = {
        "funnels": [visual(local, book.aliases[scope], [book.aliases[ref] for ref in photos])],
        "active_order": [f"funnel:{local}"],
        "backlog_order": [],
    }
    return handoff.substitute(answer, book.aliases)


def walk_of(book) -> list[str]:
    """The local ids of the funnels whose prompts the walk showed, in order."""
    return [
        prompt.funnel.local_id
        for prompt in Interaction.objects.filter(trip=book.trip).order_by("shown_at", "pk")
    ]


@pytest.fixture
def planned(trip):
    """The trip with the plan of the transitions fixture in force: the funnel
    about food active, the one about the street behind it, the memory funnel
    in the backlog -- and a memory for the actions to be about."""
    book = Book(trip).begin()
    book.remember()
    funnels = book.funnels("transitions.json")
    book.plan(
        funnels["kitchen"],
        funnels["street"],
        funnels["homeward"],
        active=["kitchen", "street"],
        backlog=["homeward"],
    )
    return book


@pytest.fixture
def targeted():
    """The handler the runner runs for the targeted call, over whatever
    stand-in the test registers; what was registered is back at the end."""
    before = dict(registry._handlers)

    def register(gateway):
        registry._handlers[l3_targeted.TARGETED_OPERATION] = l3_targeted.make_targeted_handler(
            gateway, model_id=MODEL
        )

    yield register
    registry._handlers.clear()
    registry._handlers.update(before)


# --- What one action does ------------------------------------------------------


def test_finish_ends_the_interview_and_the_trace_says_so(planned):
    propose(planned, mine.action("finish_interview"))

    assert current(planned.trip) is None
    session = session_of(planned)
    assert session.status == "finished"
    (dispatch,) = Dispatch.objects.filter(trip=planned.trip)
    assert (dispatch.kind, dispatch.position, dispatch.state) == ("finish_interview", 0, "done")
    assert dispatch.refusals == []
    assert not session.interactions.filter(pending=True).exists()


def test_the_walk_jumps_to_the_funnel_an_action_switched_to(planned):
    propose(planned, mine.action("switch_funnel", target_ref="funnel:homeward"))

    walk(planned, first_option)

    # The backlog funnel first, then the active order from its beginning: the
    # memory funnel shows one prompt, the topic funnels their four.
    assert walk_of(planned) == [
        "homeward",
        "kitchen",
        "kitchen",
        "kitchen",
        "street",
        "street",
        "street",
    ]
    assert session_of(planned).status == "finished"
    (dispatch,) = Dispatch.objects.filter(trip=planned.trip)
    assert (dispatch.kind, dispatch.state, dispatch.funnel.local_id) == (
        "switch_funnel",
        "done",
        "homeward",
    )


def test_a_closed_topic_is_asked_no_more(planned):
    propose(planned, mine.action("close_topic", target_ref=topic_ref(planned, "street")))

    walk(planned, first_option)

    assert walk_of(planned) == ["kitchen", "kitchen", "kitchen"]
    assert session_of(planned).status == "finished"
    assert Dispatch.objects.get(trip=planned.trip).kind == "close_topic"


def test_an_invitation_is_shown_once_counted_once_and_answered_with_words(planned):
    propose(planned, mine.action("invite_story"))

    shown = current(planned.trip)

    assert shown["kind"] == "invite"
    assert shown["free_text"] is True and shown["options"] == [] and shown["photos"] == []
    (invite,) = Invite.objects.filter(trip=planned.trip)
    assert str(invite.pk) == shown["interaction_id"]
    assert invite.question_version == shown["question_version"]
    session = session_of(planned)
    # Displayed once and counted once: a displayed prompt, and no question.
    assert (session.steps_displayed, session.steps_reserved) == (1, 0)
    assert (session.extra_steps_started, session.clarifications_started) == (0, 0)
    assert Interaction.objects.filter(trip=planned.trip).count() == 0

    # A reload preserves the pending invitation and charges nothing.
    again = current(planned.trip)
    assert again == shown
    assert session_of(planned).steps_displayed == 1

    kept = say(planned, shown, text=WORDS)
    invite.refresh_from_db()
    assert str(invite.answer_id) == kept["answer_id"]
    assert invite.answered_at is not None
    assert session_of(planned).steps_displayed == 1  # words cost no second step
    assert current(planned.trip)["kind"] != "invite"
    assert session_of(planned).steps_displayed == 2


def test_a_clarification_takes_one_extra_step_and_one_clarification(planned):
    propose(
        planned,
        mine.action("clarify_memory", target_ref=memory_ref(planned), question="Кто был с вами?"),
    )

    shown = current(planned.trip)

    assert shown["kind"] == "clarify"
    assert shown["question"] == "Кто был с вами?"
    session = session_of(planned)
    assert (session.extra_steps_started, session.clarifications_started) == (1, 1)
    (invite,) = Invite.objects.filter(trip=planned.trip)
    assert invite.kind == "clarify_memory"

    kept = services.story(
        planned.trip,
        text=WORDS,
        memory_ref=memory_ref(planned),
        idempotency_key=new_key(),
        interaction_id=shown["interaction_id"],
        question_version=shown["question_version"],
    )
    invite.refresh_from_db()
    assert str(invite.answer_id) == kept["answer_id"]


def test_the_third_clarification_is_refused_and_the_fallback_is_taken(planned):
    cap_revision(planned, max_clarifications=1, max_extra_steps=1)
    propose(
        planned,
        mine.action("clarify_memory", target_ref=memory_ref(planned), question="Кто был с вами?"),
    )
    shown = current(planned.trip)
    assert shown["kind"] == "clarify"
    say(planned, shown, text=WORDS)

    propose(
        planned,
        mine.action("clarify_memory", target_ref=memory_ref(planned), question="Что вы ели?"),
        fallbacks=[mine.action("invite_story")],
    )
    shown = current(planned.trip)

    assert shown["kind"] == "invite"
    invite = Invite.objects.filter(trip=planned.trip).order_by("created_at", "pk").last()
    dispatch = invite.dispatch
    assert (dispatch.position, dispatch.kind) == (1, "invite_story")
    assert dispatch.refusals == [{"index": 0, "type": "clarify_memory", "code": "cap"}]


# --- Every refusal has its test (R14) ---------------------------------------------


def test_an_action_of_no_kind_is_refused_and_the_walk_goes_on(planned):
    """An action of no kind the interview knows is refused, and named on the
    trace; the walk goes on as the plan has it. The contract of L4 refuses
    such a type first -- the shape a drifted contract could write is forced
    here, in memory, and the dispatch is driven with it (R14)."""
    propose(planned, mine.action("finish_interview"))
    row = Extraction.objects.get(trip=planned.trip, status="applied")
    row.action = {"type": "summon_weather"}
    row.fallback_actions = []

    with transaction.atomic():
        revision, session = services._locked(planned.trip, None)
        refusal = actions._dispatch(
            planned.trip,
            revision,
            trips.limits_of(planned.trip),
            session,
            planning.in_force(planned.trip),
            row,
            pending=None,
        )

    assert (refusal.position, refusal.state) == (None, "done")
    assert refusal.refusals == [{"index": 0, "type": "summon_weather", "code": "unknown_action"}]
    # And the walk goes on at the fetch that follows.
    shown = current(planned.trip)
    prompt = Interaction.objects.get(pk=shown["interaction_id"])
    assert prompt.funnel.local_id == "kitchen"


def test_a_switch_to_what_is_not_a_funnel_is_refused(planned):
    """A target that is the trip's but not a funnel -- here a memory, which
    the contract allows and the dispatch refuses -- is refused
    ``unknown_target``, and the walk goes on (R14)."""
    propose(planned, mine.action("switch_funnel", target_ref=memory_ref(planned)))

    shown = current(planned.trip)

    dispatch = Dispatch.objects.get(trip=planned.trip)
    assert dispatch.position is None
    assert {"index": 0, "type": "switch_funnel", "code": "unknown_target"} in dispatch.refusals
    assert shown is not None
    prompt = Interaction.objects.get(pk=shown["interaction_id"])
    assert prompt.funnel.local_id == "kitchen"


def test_a_switch_to_a_funnel_already_started_is_refused(planned):
    current(planned.trip)  # the kitchen starts
    propose(planned, mine.action("switch_funnel", target_ref="funnel:kitchen"))

    shown = current(planned.trip)

    dispatch = Dispatch.objects.get(trip=planned.trip)
    assert dispatch.position is None
    assert {"index": 0, "type": "switch_funnel", "code": "already_started"} in dispatch.refusals
    prompt = Interaction.objects.get(pk=shown["interaction_id"])
    assert prompt.funnel.local_id == "kitchen"  # the kitchen goes on


@pytest.fixture
def silent_walk(trip):
    """The planned trip with a funnel in its backlog that shows nothing at
    all: its first stage does not apply, and no stage follows it."""
    book = Book(trip).begin()
    book.remember()
    funnels = book.funnels("transitions.json")
    silent = visual("silent", book.aliases[TOPIC], [])
    silent["steps"][0]["variants"][0] = {
        "id": "silent_s1",
        "guard_option_ids": [],
        "kind": "not_applicable",
        "question": None,
        "options": [],
        "photo_ids": [],
        "photo_context_only": False,
        "next_stage": None,
    }
    book.plan(funnels["kitchen"], silent, active=["kitchen"], backlog=["silent"])
    return book


def test_a_switch_to_a_funnel_that_shows_nothing_is_refused(silent_walk):
    propose(silent_walk, mine.action("switch_funnel", target_ref="funnel:silent"))

    shown = current(silent_walk.trip)

    dispatch = Dispatch.objects.get(trip=silent_walk.trip)
    assert dispatch.position is None
    assert {"index": 0, "type": "switch_funnel", "code": "shows_nothing"} in dispatch.refusals
    prompt = Interaction.objects.get(pk=shown["interaction_id"])
    assert prompt.funnel.local_id == "kitchen"  # nothing was started for the silent funnel
    assert session_of(silent_walk).funnels_started == 1


@pytest.mark.django_db(transaction=True)
def test_a_switch_to_the_plans_funnel_is_not_refused_for_a_branch_of_the_same_name(
    planned, targeted, monkeypatch
):
    """``switch_funnel`` takes its funnel from the plan in force (the lows
    round): a branch funnel that shares the local id and already holds
    interactions refuses nothing -- the switch is meant for the plan's funnel,
    and the walk goes to it."""
    targeted(Gateway(branch_answer(planned, local="aside")))
    propose(planned, branch_action(planned))
    refused(services.interaction, "branch_pending", 409, planned.trip)
    shown = current(planned.trip)  # the branch starts
    branch_funnel_id = Interaction.objects.get(pk=shown["interaction_id"]).funnel_id

    # A later plan of the whole trip holds a funnel of the same local id.
    monkeypatch.setattr("travelbook.knowledge.l2.PROMPT_VERSION", "f" * 64)
    planned.group([planned.uploads])
    funnels = planned.funnels("transitions.json")
    planned.plan(
        funnels["kitchen"],
        visual("aside", planned.aliases[TOPIC], [planned.aliases[P01]]),
        active=["kitchen"],
        backlog=["aside"],
    )

    propose(planned, mine.action("switch_funnel", target_ref="funnel:aside"))
    shown = current(planned.trip)

    prompt = Interaction.objects.get(pk=shown["interaction_id"])
    assert prompt.funnel.local_id == "aside"
    assert prompt.funnel_id != branch_funnel_id  # the plan's funnel, not the branch's
    dispatch = Dispatch.objects.get(trip=planned.trip, kind="switch_funnel")
    assert (dispatch.position, dispatch.invalidated) == (0, False)
    assert dispatch.funnel_id == prompt.funnel_id


@pytest.mark.django_db(transaction=True)
def test_a_switch_does_not_walk_the_funnel_of_a_branch_the_budget_refused(
    planned, targeted, monkeypatch
):
    """A branch of the plan's own name that the budget closed on shows nothing
    either: a plan over the cap of the revision in force is out of force, and
    the interview refuses before it displays anything -- ``plan_stale`` with
    the cause ``cap`` from the walk, and the switch that names a funnel of the
    stale plan refused for what this call was shown (``ref``). The branch
    dispatch that was made is made no further: no funnel, no prompt, nothing
    walked (the caps of the revision are a rule of ``main``'s planning, which
    the lane's base lacked)."""
    targeted(Gateway(branch_answer(planned, local="aside")))
    propose(planned, branch_action(planned))
    refused(services.interaction, "branch_pending", 409, planned.trip)  # dispatched; nothing shown

    # A later plan of the whole trip holds a funnel of the same local id.
    monkeypatch.setattr("travelbook.knowledge.l2.PROMPT_VERSION", "f" * 64)
    planned.group([planned.uploads])
    funnels = planned.funnels("transitions.json")
    planned.plan(
        funnels["kitchen"],
        visual("aside", planned.aliases[TOPIC], [planned.aliases[P01]]),
        active=["kitchen"],
        backlog=["aside"],
    )
    # The revision the re-plan made keeps the caps of its own: under it the
    # plan of the trip -- its one active funnel -- takes more steps than the
    # revision keeps, so the plan is no longer in force; the budget closed
    # while the call was in the air. Nothing was shown yet, so nothing waits.
    cap_revision(planned, max_system_steps=3)

    held = planning.latest(planned.trip)
    assert planning.in_force(planned.trip) is None  # the plan is over the cap
    assert planning.stale_cause(planned.trip, held) == "cap"

    # The switch names a funnel of the plan that is no longer in force:
    # nothing of it was shown, and the action is refused for what this call
    # was shown (``ref``) -- it never reaches the plan's funnel or the walk.
    with pytest.raises(ApiError) as caught:
        propose(planned, mine.action("switch_funnel", target_ref="funnel:aside"))
    assert caught.value.code == "invalid_contract"
    assert [problem["code"] for problem in caught.value.details["problems"]] == ["ref"]

    # The walk refuses the same way, before the branch dispatch is taken:
    # nothing of the branch's funnel was ever shown.
    error = refused(services.interaction, "plan_stale", 409, planned.trip)
    assert error.details == {"reason": "stale", "cause": "cap"}
    branch_row = Dispatch.objects.get(trip=planned.trip, kind="create_funnel")
    assert (branch_row.state, branch_row.invalidated, branch_row.refusals) == ("waiting", False, [])
    assert branch_row.funnel_id is None
    assert not Interaction.objects.filter(trip=planned.trip).exists()


def test_a_skip_with_nothing_in_progress_is_refused(planned):
    propose(planned, mine.action("skip_stage", target_ref="funnel:kitchen"))

    shown = current(planned.trip)

    dispatch = Dispatch.objects.get(trip=planned.trip)
    assert dispatch.position is None
    assert {"index": 0, "type": "skip_stage", "code": "not_in_progress"} in dispatch.refusals
    prompt = Interaction.objects.get(pk=shown["interaction_id"])
    assert prompt.funnel.local_id == "kitchen"


def test_a_clarification_without_a_question_is_refused(planned):
    propose(
        planned,
        mine.action("clarify_memory", target_ref=memory_ref(planned), question=None),
    )

    current(planned.trip)

    dispatch = Dispatch.objects.get(trip=planned.trip)
    assert dispatch.position is None
    assert {"index": 0, "type": "clarify_memory", "code": "no_question"} in dispatch.refusals
    assert Invite.objects.filter(trip=planned.trip).count() == 0
    assert session_of(planned).clarifications_started == 0  # nothing was reserved


def test_a_branch_without_a_parent_or_a_goal_is_refused(planned):
    act = branch_action(planned)
    act["parent_memory_ref"] = None
    act["new_goal"] = None
    propose(planned, act)

    current(planned.trip)

    dispatch = Dispatch.objects.get(trip=planned.trip)
    assert dispatch.position is None
    assert {"index": 0, "type": "create_funnel", "code": "no_parent"} in dispatch.refusals
    assert (
        Job.objects.filter(trip=planned.trip, operation=l3_targeted.TARGETED_OPERATION).count() == 0
    )
    assert session_of(planned).branches_started == 0  # nothing was reserved


# --- What the dispatch closed is not served (R4) ---------------------------------


def test_a_finished_interview_shows_nothing_more(planned):
    first = current(planned.trip)
    assert first is not None  # the kitchen prompt waits
    propose(planned, mine.action("finish_interview"))

    shown = current(planned.trip)

    assert shown is None  # what the dispatch closed is not served once more
    assert session_of(planned).status == "finished"
    assert not session_of(planned).interactions.filter(pending=True).exists()


def test_a_skipped_stage_is_not_served_again(planned):
    first = current(planned.trip)
    say(planned, first, option_ids=["k1_taste"])  # the kitchen's photo stage waits
    propose(planned, mine.action("skip_stage", target_ref="funnel:kitchen"))

    shown = current(planned.trip)

    assert shown["stage"] == 4  # the stage that followed, not the skipped one
    prompt = Interaction.objects.get(pk=shown["interaction_id"])
    assert (prompt.funnel.local_id, prompt.stage.stage) == ("kitchen", 4)
    session = session_of(planned)
    # The skipped prompt was displayed: its step stays counted. What is left
    # reserved is the one step of the stage that never comes.
    assert (session.steps_reserved, session.steps_displayed) == (0, 3)


def test_a_continue_leaves_the_prompt_that_waits(planned):
    first = current(planned.trip)
    say(planned, first, option_ids=["k1_taste"])  # the kitchen's photo stage waits
    propose(planned, mine.action("continue_funnel", target_ref="funnel:kitchen"))

    shown = current(planned.trip)

    assert shown["stage"] == 3  # the same prompt, still waiting
    assert Interaction.objects.get(pk=shown["interaction_id"]).funnel.local_id == "kitchen"


# --- A refused action takes no effect (R2) --------------------------------------


def test_a_branch_refused_the_cap_replaces_nothing(planned):
    """A ``create_funnel`` the budget refused names no replacement: the root it
    would have replaced stays in the walk, and its steps stay counted."""
    cap_revision(planned, max_extra_steps=1)  # the branch's four extra steps never fit
    propose(planned, branch_action(planned, replace_unstarted_funnel_ref="funnel:street"))

    walk(planned, first_option)

    session = session_of(planned)
    assert session.status == "finished"
    assert walk_of(planned).count("street") == 3  # not replaced: it is displayed
    assert walk_of(planned).count("kitchen") == 3
    dispatch = Dispatch.objects.get(trip=planned.trip)
    assert (dispatch.position, dispatch.kind) == (None, "create_funnel")
    assert {"index": 0, "type": "create_funnel", "code": "cap"} in dispatch.refusals


def test_a_branch_refused_after_a_stop_replaces_nothing(planned):
    """The action of words given while the session was stopped is refused
    whole: nothing it names is replaced (R2, with AC12)."""
    services.stop(planned.trip)
    propose(planned, branch_action(planned, replace_unstarted_funnel_ref="funnel:street"))
    services.resume(planned.trip)

    walk(planned, first_option)

    session = session_of(planned)
    assert session.status == "finished"
    assert walk_of(planned).count("street") == 3
    dispatch = Dispatch.objects.get(trip=planned.trip)
    assert {"index": 0, "type": "create_funnel", "code": "after_stop"} in dispatch.refusals
    assert (session.branches_started, session.status) == (0, "finished")


def test_a_close_refused_after_a_stop_leaves_the_topic_open(planned):
    """A ``close_topic`` refused ``after_stop`` closes nothing: the walk asks
    the topic's funnel as the plan has it (R2)."""
    services.stop(planned.trip)
    propose(planned, mine.action("close_topic", target_ref=topic_ref(planned, "street")))
    services.resume(planned.trip)

    walk(planned, first_option)

    assert session_of(planned).status == "finished"
    assert walk_of(planned).count("street") == 3  # the topic is asked as the plan has it
    dispatch = Dispatch.objects.get(trip=planned.trip)
    assert {"index": 0, "type": "close_topic", "code": "after_stop"} in dispatch.refusals


# --- What a branch takes, and when ---------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_a_branch_is_reserved_its_call_waited_for_and_its_funnel_started(planned, targeted):
    targeted(Gateway(branch_answer(planned)))
    propose(planned, branch_action(planned))

    refused(services.interaction, "branch_pending", 409, planned.trip)

    session = session_of(planned)
    assert (session.branches_started, session.branch_depth, session.extra_steps_started) == (
        1,
        1,
        services.STEPS,
    )
    dispatch = Dispatch.objects.get(trip=planned.trip)
    assert (dispatch.kind, dispatch.depth, dispatch.extra) == ("create_funnel", 1, services.STEPS)
    assert dispatch.state == "waiting"
    # One targeted call for one dispatch: asking again while it waits makes
    # no second call.
    assert (
        Job.objects.filter(trip=planned.trip, operation=l3_targeted.TARGETED_OPERATION).count() == 1
    )

    # The call has answered (the runner ran it at the commit): the branch
    # takes the turn before the plan's first funnel.
    shown = current(planned.trip)
    assert shown["photos"] == []  # a branch needs no visual evidence
    session = session_of(planned)
    assert (session.branches_started, session.funnels_started, session.steps_displayed) == (
        1,
        0,
        1,
    )
    assert session.steps_reserved == services.STEPS - 1
    dispatch.refresh_from_db()
    assert dispatch.funnel_id is not None
    assert Interaction.objects.get(pk=shown["interaction_id"]).funnel.local_id != "kitchen"
    assert services.state(planned.trip)["progress"]["remaining"] == (
        session.steps_reserved + 1 + services.STEPS * 2  # the branch's prompt waits
    )


@pytest.mark.django_db(transaction=True)
def test_a_branch_that_waits_for_its_call_serves_the_prompt_that_waits(planned, targeted):
    """A branch proposed while a prompt waits does not lock the interview: the
    prompt that waits is served -- the branch holds its turn, and is taken at
    the next fetch that has nothing waiting (R1)."""
    targeted(Gateway())  # the call never answers: the branch waits for it
    first = current(planned.trip)
    say(planned, first, option_ids=["k1_taste"])
    propose(planned, branch_action(planned))

    shown = current(planned.trip)

    assert shown["kind"] == "hero"  # the kitchen prompt that waits, not a 409
    assert Interaction.objects.get(pk=shown["interaction_id"]).funnel.local_id == "kitchen"
    # Asking again serves the same prompt: the dispatch holds its turn.
    again = current(planned.trip)
    assert again["interaction_id"] == shown["interaction_id"]
    assert (
        Job.objects.filter(trip=planned.trip, operation=l3_targeted.TARGETED_OPERATION).count() == 1
    )


@pytest.mark.django_db(transaction=True)
def test_a_branch_takes_the_turn_when_the_prompt_that_waited_is_answered(planned, targeted):
    """The same, once the call has answered: the waiting prompt is served first,
    and the branch starts when nothing waits any more (R1)."""
    targeted(Gateway(branch_answer(planned)))
    first = current(planned.trip)
    say(planned, first, option_ids=["k1_taste"])
    propose(planned, branch_action(planned))

    shown = current(planned.trip)
    assert Interaction.objects.get(pk=shown["interaction_id"]).funnel.local_id == "kitchen"

    # The kitchen funnel ends here: the branch takes the turn before the plan's
    # next funnel.
    say(planned, current(planned.trip), asset_id=current(planned.trip)["photos"][0]["ref"])
    say(planned, current(planned.trip), text=WORDS)
    branch_shown = current(planned.trip)
    assert branch_shown is not None
    branch_prompt = Interaction.objects.get(pk=branch_shown["interaction_id"])
    assert branch_prompt.funnel.local_id == "branch"


@pytest.mark.django_db(transaction=True)
def test_a_branch_is_walked_and_its_unused_extra_steps_are_released(planned, targeted):
    targeted(Gateway(branch_answer(planned)))
    propose(planned, branch_action(planned))
    refused(services.interaction, "branch_pending", 409, planned.trip)

    answer_branch(planned)

    session = session_of(planned)
    # The branch showed three of the four steps it reserved; the fourth was
    # released with the stage that did not apply.
    assert (session.extra_steps_started, session.branch_depth, session.branches_started) == (
        3,
        1,
        1,
    )
    # The walk goes on from where the plan stands: the kitchen first.
    shown = current(planned.trip)
    assert Interaction.objects.get(pk=shown["interaction_id"]).funnel.local_id == "kitchen"
    walk(planned, first_option)
    session = session_of(planned)
    assert session.status == "finished"
    assert session.steps_displayed == 3 + 3 + 3  # the branch's, then both funnels'


@pytest.mark.django_db(transaction=True)
def test_a_replacement_releases_what_the_root_never_used(planned, targeted):
    targeted(Gateway(branch_answer(planned)))
    propose(planned, branch_action(planned, replace_unstarted_funnel_ref="funnel:street"))
    refused(services.interaction, "branch_pending", 409, planned.trip)

    current(planned.trip)
    session = session_of(planned)
    # The branch walks in the root's stead: its three remaining stages and one
    # funnel of the active order -- the kitchen -- and not the replaced root.
    assert session.steps_reserved == services.STEPS - 1
    assert services.state(planned.trip)["progress"]["remaining"] == (
        session.steps_reserved + 1 + services.STEPS  # the branch's prompt waits
    )
    assert Dispatch.objects.get(trip=planned.trip).action["replace_unstarted_funnel_ref"]

    answer_branch(planned)
    assert session_of(planned).extra_steps_started == 3

    walk(planned, first_option)
    session = session_of(planned)
    assert session.status == "finished"
    assert walk_of(planned).count("street") == 0  # replaced: it is never displayed
    assert walk_of(planned).count("kitchen") == 3
    assert session.steps_displayed == 3 + 3  # the branch's and the kitchen's


@pytest.mark.django_db(transaction=True)
def test_a_replacement_still_counts_against_the_branches(planned, targeted):
    cap_revision(planned, max_extra_branches=1)
    targeted(Gateway(branch_answer(planned)))
    propose(planned, branch_action(planned, replace_unstarted_funnel_ref="funnel:street"))
    refused(services.interaction, "branch_pending", 409, planned.trip)
    propose(planned, branch_action(planned), text="Ещё одна история о другом вечере.")

    current(planned.trip)  # the branch starts
    answer_branch(planned)
    current(planned.trip)  # the second action is taken once the turn is free

    dispatches = Dispatch.objects.filter(trip=planned.trip).order_by("created_at", "pk")
    assert [found.kind for found in dispatches] == ["create_funnel", "create_funnel"]
    second = dispatches.last()
    assert second.position is None
    assert {"index": 0, "type": "create_funnel", "code": "cap"} in second.refusals
    assert session_of(planned).branches_started == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "default_caps", (False, True), ids=("depth-isolated", "default-acceptance")
)
def test_a_third_level_is_too_deep(planned, targeted, default_caps):
    """A REAL depth-2 branch is made -- the depth follows the execution parent:
    the extraction of the words given at the end of a branch covers that
    branch's answers, and stands one below it -- and the third level is
    refused ``too_deep``. No row is made by hand (R6)."""
    if not default_caps:
        cap_revision(planned, max_extra_branches=4, max_extra_steps=20)
    targeted(
        Gateway(
            branch_answer(planned),
            branch_answer(planned, local="second", scope="topic:street"),
            branch_answer(planned, local="third", scope="topic:street"),
        )
    )
    propose(planned, branch_action(planned))
    refused(services.interaction, "branch_pending", 409, planned.trip)
    current(planned.trip)  # the first branch starts
    answer_branch(planned)  # its three stages; the words end its funnel
    assert (session_of(planned).branch_depth, session_of(planned).branches_started) == (1, 1)

    # The plan's own walk goes on (the kitchen), and the story told besides is
    # extracted: its action stands over the branch's funnel, one level deeper.
    say(planned, current(planned.trip), option_ids=["k1_taste"])
    propose(
        planned,
        branch_action(planned, scope=topic_ref(planned, "street")),
        text="Ещё одна история о дороге.",
    )
    say(planned, current(planned.trip), asset_id=current(planned.trip)["photos"][0]["ref"])
    # The kitchen ends here: the walk yields to the branch that waits, instead
    # of starting the street.
    say(planned, current(planned.trip), text=WORDS)
    second = current(planned.trip)
    assert second is not None
    prompt = Interaction.objects.get(pk=second["interaction_id"])
    assert prompt.funnel.local_id == "second"
    answer_branch(planned)
    session = session_of(planned)
    assert (session.branch_depth, session.branches_started) == (2, 2)
    if default_caps:
        assert session.extra_steps_started == 6
        assert (
            Job.objects.filter(trip=planned.trip, operation=l3_targeted.TARGETED_OPERATION).count()
            == 2
        )
        return

    # The third level is refused whole: nothing is reserved, no call is made,
    # and the walk goes on.
    extraction = propose(
        planned,
        branch_action(planned, scope=topic_ref(planned, "street")),
        text="Мы вернулись домой поздней ночью.",
    )
    shown = current(planned.trip)
    last = Dispatch.objects.get(extraction=extraction)
    assert last.position is None
    assert last.refusals == [{"index": 0, "type": "create_funnel", "code": "too_deep"}]
    session = session_of(planned)
    assert (session.branches_started, session.branch_depth) == (2, 2)
    assert (
        Job.objects.filter(trip=planned.trip, operation=l3_targeted.TARGETED_OPERATION).count() == 2
    )
    assert shown is not None  # the street prompt that waits is served


# --- A dead branch takes its fallback (R3) ----------------------------------------

DEAD_CALL = ApiError("invalid_output", "The answer was not readable.", 422)


@pytest.mark.django_db(transaction=True)
def test_a_dead_branch_takes_a_switch_fallback(planned, targeted):
    targeted(Gateway(DEAD_CALL))
    propose(
        planned,
        branch_action(planned),
        fallbacks=[mine.action("switch_funnel", target_ref="funnel:homeward")],
    )
    refused(services.interaction, "branch_pending", 409, planned.trip)

    shown = current(planned.trip)

    dispatch = Dispatch.objects.get(trip=planned.trip)
    assert (dispatch.kind, dispatch.position, dispatch.invalidated) == ("switch_funnel", 1, False)
    assert dispatch.funnel.local_id == "homeward"
    # The refusal of the dead branch is on the row, once.
    assert dispatch.refusals == [{"index": 0, "type": "create_funnel", "code": "branch_failed"}]
    assert Interaction.objects.get(pk=shown["interaction_id"]).funnel.local_id == "homeward"
    session = session_of(planned)
    # Every counter the dead branch held is back.
    assert (session.branches_started, session.extra_steps_started) == (0, 0)


@pytest.mark.django_db(transaction=True)
def test_a_dead_branch_takes_a_close_fallback(planned, targeted):
    targeted(Gateway(DEAD_CALL))
    propose(
        planned,
        branch_action(planned),
        fallbacks=[mine.action("close_topic", target_ref=topic_ref(planned, "street"))],
    )
    refused(services.interaction, "branch_pending", 409, planned.trip)

    walk(planned, first_option)

    dispatch = Dispatch.objects.get(trip=planned.trip)
    assert (dispatch.kind, dispatch.position, dispatch.invalidated) == ("close_topic", 1, False)
    assert dispatch.refusals == [{"index": 0, "type": "create_funnel", "code": "branch_failed"}]
    assert walk_of(planned).count("street") == 0  # the topic is closed by the fallback
    session = session_of(planned)
    assert (session.branches_started, session.extra_steps_started) == (0, 0)


@pytest.mark.django_db(transaction=True)
def test_a_dead_branch_takes_an_invitation_fallback(planned, targeted):
    targeted(Gateway(DEAD_CALL))
    propose(planned, branch_action(planned), fallbacks=[mine.action("invite_story")])
    refused(services.interaction, "branch_pending", 409, planned.trip)

    shown = current(planned.trip)

    assert shown["kind"] == "invite"  # the invitation waits, and is shown once
    (invite,) = Invite.objects.filter(trip=planned.trip)
    dispatch = invite.dispatch
    assert (dispatch.kind, dispatch.position, dispatch.invalidated) == ("invite_story", 1, False)
    assert dispatch.refusals == [{"index": 0, "type": "create_funnel", "code": "branch_failed"}]
    session = session_of(planned)
    assert (session.steps_displayed, session.branches_started, session.extra_steps_started) == (
        1,
        0,
        0,
    )
    # Shown once, served again until answered.
    assert current(planned.trip) == shown
    assert session_of(planned).steps_displayed == 1
    assert Invite.objects.filter(trip=planned.trip).count() == 1
    say(planned, shown, text=WORDS)
    again = current(planned.trip)
    assert again is not None and again["kind"] != "invite"
    assert Invite.objects.filter(trip=planned.trip).count() == 1


@pytest.mark.django_db(transaction=True)
def test_a_final_failure_refuses_the_identical_fallback(planned, targeted):
    """``jobs.retry`` is asked only for a job a stop canceled (third round):
    after a final failure the runner's verdict stands -- an identical fallback
    is refused on the trace, and no new attempt is made."""
    calls = Gateway(DEAD_CALL)
    targeted(calls)
    propose(planned, branch_action(planned), fallbacks=[branch_action(planned)])
    refused(services.interaction, "branch_pending", 409, planned.trip)

    shown = current(planned.trip)

    assert len(calls.asked) == 1  # the dead branch's call, and no more
    dispatch = Dispatch.objects.get(trip=planned.trip)
    assert (dispatch.kind, dispatch.position, dispatch.invalidated) == (
        "create_funnel",
        None,
        True,
    )
    assert dispatch.refusals == [
        {"index": 0, "type": "create_funnel", "code": "branch_failed"},
        {"index": 1, "type": "create_funnel", "code": "branch_failed"},
    ]
    (job,) = Job.objects.filter(trip=planned.trip, operation=l3_targeted.TARGETED_OPERATION)
    assert (job.status, job.retry_after is not None) == ("failed", False)
    session = session_of(planned)
    assert (session.branches_started, session.extra_steps_started) == (0, 0)
    assert shown is not None  # the walk goes on
    assert Interaction.objects.get(pk=shown["interaction_id"]).funnel.local_id == "kitchen"


@pytest.mark.django_db(transaction=True)
def test_a_dead_branch_takes_a_branch_fallback(planned, targeted):
    """The fallback branch holds its reservation from the turn that asks for
    it: the dead branch's counters are back first, and the new call waits as
    any branch does. The fallback names a goal of its own (third round): the
    dead branch's job ended for good, and its identical call is not asked
    again -- the fallback asks for a branch of its own."""
    targeted(Gateway(DEAD_CALL, branch_answer(planned)))
    propose(
        planned,
        branch_action(planned),
        fallbacks=[branch_action(planned, goal="Что было после того вечера?")],
    )
    refused(services.interaction, "branch_pending", 409, planned.trip)

    refused(services.interaction, "branch_pending", 409, planned.trip)

    dispatch = Dispatch.objects.get(trip=planned.trip)
    assert (dispatch.kind, dispatch.position, dispatch.invalidated, dispatch.depth) == (
        "create_funnel",
        1,
        False,
        1,
    )
    assert dispatch.refusals == [{"index": 0, "type": "create_funnel", "code": "branch_failed"}]
    session = session_of(planned)
    assert (session.branches_started, session.extra_steps_started) == (1, services.STEPS)
    # A branch of its own: a second job row, made and run -- the dead one was
    # not asked again.
    attempts = Job.objects.filter(
        trip=planned.trip, operation=l3_targeted.TARGETED_OPERATION
    ).order_by("created_at", "pk")
    assert [found.status for found in attempts] == ["failed", "succeeded"]

    shown = current(planned.trip)
    assert Interaction.objects.get(pk=shown["interaction_id"]).funnel.local_id == "branch"
    attempts.last().refresh_from_db()
    assert attempts.last().status == "succeeded"


@pytest.mark.django_db(transaction=True)
def test_a_replan_releases_the_extra_steps_of_the_branch_it_leaves_behind(
    planned, targeted, monkeypatch
):
    """Another plan takes the place of the one the session runs on while a
    branch's funnel is in progress: the branch's prompt is stale for good, and
    the extra steps it reserved for the stages that are never shown are given
    back, as they are at its end (R9)."""
    targeted(Gateway(branch_answer(planned)))
    propose(planned, branch_action(planned))
    refused(services.interaction, "branch_pending", 409, planned.trip)
    shown = current(planned.trip)  # the branch starts
    say(planned, shown, option_ids=[shown["options"][0]["id"]])
    session = session_of(planned)
    assert (session.extra_steps_started, session.steps_reserved) == (
        services.STEPS,
        services.STEPS - 2,  # its first two prompts are shown, the second waits
    )

    # The plan is replaced under the branch: another grouping, another plan.
    monkeypatch.setattr("travelbook.knowledge.l2.PROMPT_VERSION", "f" * 64)
    planned.group([planned.uploads])
    planned.plan(visual("food2", planned.aliases[TOPIC], [planned.aliases[P01]]), active=["food2"])

    shown = current(planned.trip)

    session = session_of(planned)
    # Two of the branch's four extra steps were never shown: they are back.
    assert session.extra_steps_started == 2
    assert session.steps_reserved == services.STEPS - 1  # the new plan's first funnel
    assert shown is not None
    prompt = Interaction.objects.get(pk=shown["interaction_id"])
    assert prompt.funnel.local_id == "food2"  # the walk runs on the new plan
    assert not session.interactions.filter(
        funnel__local_id="branch", pending=True
    ).exists()  # the branch's prompt is stale for good


@pytest.mark.django_db(transaction=True)
def test_the_dead_branchs_refusal_is_traced_once(planned, targeted):
    """The branch's own refusal stands on the row once, before what the next
    fallbacks did (R10)."""
    targeted(Gateway(DEAD_CALL))
    propose(
        planned,
        branch_action(planned),
        fallbacks=[
            # A topic the dispatch may not close -- the target names a memory,
            # which the contract allowed and the dispatch refuses.
            mine.action("close_topic", target_ref=memory_ref(planned)),
            mine.action("invite_story"),
        ],
    )
    refused(services.interaction, "branch_pending", 409, planned.trip)

    shown = current(planned.trip)

    dispatch = Dispatch.objects.get(trip=planned.trip)
    assert dispatch.kind == "invite_story"  # the second fallback was taken
    assert dispatch.refusals == [
        {"index": 0, "type": "create_funnel", "code": "branch_failed"},
        {"index": 1, "type": "close_topic", "code": "unknown_target"},
    ]
    assert shown["kind"] == "invite"


@pytest.mark.django_db(transaction=True)
def test_the_branchs_first_prompt_says_where_the_person_is(planned, targeted):
    """The branch's first prompt carries the ``remaining`` the state carries,
    and names the branch as a branch -- no "Theme 1 of 1", which is nobody's
    count of a plan the branch is not in (R10)."""
    targeted(Gateway(branch_answer(planned)))
    propose(planned, branch_action(planned))
    refused(services.interaction, "branch_pending", 409, planned.trip)

    shown = current(planned.trip)

    prompt = Interaction.objects.get(pk=shown["interaction_id"])
    assert prompt.funnel.local_id == "branch"
    stage = shown["progress"]["stage"]
    assert "Theme 1 of 1" not in stage
    assert "branch" in stage or "ветвь" in stage
    assert shown["progress"]["remaining"] == services.state(planned.trip)["progress"]["remaining"]


@pytest.mark.django_db(transaction=True)
def test_a_branchs_second_prompt_names_the_branch_too(planned, targeted):
    """Not only the first prompt of a branch says what it is (third round):
    the second is named as a branch too -- one part of the line is the
    branch's own word, and no part is a count of a plan the branch is not
    in. (The word is read where the line's parts meet "·": the branch's title
    may hold the same letters.)"""
    targeted(Gateway(branch_answer(planned)))
    propose(planned, branch_action(planned))
    refused(services.interaction, "branch_pending", 409, planned.trip)

    shown = current(planned.trip)
    assert any(part in ("branch", "ветвь") for part in shown["progress"]["stage"].split(" · "))

    say(planned, shown, option_ids=[shown["options"][0]["id"]])
    second = current(planned.trip)

    parts = second["progress"]["stage"].split(" · ")
    assert any(part in ("branch", "ветвь") for part in parts)
    assert not any(part.startswith("Theme ") for part in parts)


@pytest.mark.django_db(transaction=True)
def test_a_funnel_reference_resolves_to_the_branchs_own_funnel(planned, targeted, monkeypatch):
    """``funnel:<id>`` names the branch's own funnel, never a funnel of the
    plan in force that took the same local id later: the store refuses a
    branch named like the plan (R12), and a plan made afterwards under the
    same name does not take the branch's funnel away from it."""
    targeted(Gateway(branch_answer(planned, local="aside")))
    propose(planned, branch_action(planned))
    refused(services.interaction, "branch_pending", 409, planned.trip)
    current(planned.trip)  # the branch starts: its funnel is on the dispatch
    branch_dispatch = Dispatch.objects.get(trip=planned.trip)
    branch_funnel_id = branch_dispatch.funnel_id

    # A later plan of the whole trip holds a funnel of the same local id.
    monkeypatch.setattr("travelbook.knowledge.l2.PROMPT_VERSION", "f" * 64)
    planned.group([planned.uploads])
    planned.plan(visual("aside", planned.aliases[TOPIC], [planned.aliases[P01]]), active=["aside"])
    new_plan = planning.in_force(planned.trip)
    assert new_plan is not None

    found = actions._funnel_of(session_of(planned), new_plan, "funnel:aside")

    assert found is not None
    assert found.pk == branch_funnel_id  # the branch's own, not the plan's


@pytest.fixture
def long_walk(trip):
    """The planned trip whose walk does not end with its second funnel: the
    memory funnel is active too, so the walk goes on while the caps are
    proven."""
    book = Book(trip).begin()
    book.remember()
    funnels = book.funnels("transitions.json")
    book.plan(
        funnels["kitchen"],
        funnels["street"],
        funnels["homeward"],
        active=["kitchen", "street", "homeward"],
    )
    return book


@pytest.mark.django_db(transaction=True)
def test_the_caps_hold_at_their_defaults(long_walk, targeted):
    """The card's caps, at the values a revision is made with: two branches
    (four extra steps each, every stage shown), ten extra steps spent with two
    clarifications, and then the third clarification and the third branch
    refused ``cap`` -- nothing revised for the test (R14; the second level is
    proven at the defaults by ``test_a_third_level_is_too_deep``)."""
    targeted(
        Gateway(
            topic_branch_answer(long_walk, local="first", scope="topic:food"),
            topic_branch_answer(long_walk, local="second", scope="topic:street", photos=(P02,)),
        )
    )
    # The first branch, all four stages shown: four extra steps spent.
    propose(long_walk, branch_action(long_walk, scope=topic_ref(long_walk, "food")))
    refused(services.interaction, "branch_pending", 409, long_walk.trip)
    current(long_walk.trip)  # the branch starts
    answer_branch_with_a_photo(long_walk)
    assert (session_of(long_walk).branches_started, session_of(long_walk).extra_steps_started) == (
        1,
        services.STEPS,
    )
    assert (
        Job.objects.filter(trip=long_walk.trip, operation=l3_targeted.TARGETED_OPERATION).count()
        == 1
    )

    # A clarification, displayed when the kitchen funnel ends and yields.
    propose(
        long_walk,
        mine.action("clarify_memory", target_ref=memory_ref(long_walk), question="Кто был с вами?"),
        text="Ещё одна история о том же вечере.",
    )
    say(long_walk, current(long_walk.trip), option_ids=["k1_taste"])
    say(long_walk, current(long_walk.trip), asset_id=current(long_walk.trip)["photos"][0]["ref"])
    say(long_walk, current(long_walk.trip), text=WORDS)  # the kitchen ends
    shown = current(long_walk.trip)
    assert shown["kind"] == "clarify"
    assert (
        session_of(long_walk).clarifications_started,
        session_of(long_walk).extra_steps_started,
    ) == (1, services.STEPS + 1)
    say(long_walk, shown, text=WORDS)

    # The second branch, all four stages shown.
    propose(
        long_walk,
        branch_action(long_walk, scope=topic_ref(long_walk, "street")),
        text="Третья история, о другой улице.",
    )
    refused(services.interaction, "branch_pending", 409, long_walk.trip)
    current(long_walk.trip)  # the branch starts
    answer_branch_with_a_photo(long_walk)
    session = session_of(long_walk)
    assert (session.branches_started, session.extra_steps_started) == (
        2,
        2 * services.STEPS + 1,
    )
    assert (
        Job.objects.filter(trip=long_walk.trip, operation=l3_targeted.TARGETED_OPERATION).count()
        == 2
    )

    # A second clarification, displayed when the street funnel ends and yields.
    propose(
        long_walk,
        mine.action("clarify_memory", target_ref=memory_ref(long_walk), question="Что вы ели?"),
        text="Четвёртая история, о дороге домой.",
    )
    say(long_walk, current(long_walk.trip), option_ids=["st1_seen"])
    say(long_walk, current(long_walk.trip), option_ids=["st2_walked"])
    say(long_walk, current(long_walk.trip), text=WORDS)  # the street ends
    shown = current(long_walk.trip)
    assert shown["kind"] == "clarify"
    session = session_of(long_walk)
    assert (session.clarifications_started, session.extra_steps_started) == (2, 10)
    say(long_walk, shown, text=WORDS)

    # The third clarification is refused: the extra steps have no room left.
    extraction = propose(
        long_walk,
        mine.action("clarify_memory", target_ref=memory_ref(long_walk), question="Ещё вопрос?"),
        text="Пятая история, короткая.",
    )
    current(long_walk.trip)  # the walk goes on
    refused_clarify = Dispatch.objects.get(extraction=extraction)
    assert refused_clarify.position is None
    assert refused_clarify.refusals == [{"index": 0, "type": "clarify_memory", "code": "cap"}]

    # The third branch is refused: the branch slots are used up.
    extraction = propose(long_walk, branch_action(long_walk), text="Шестая история, последняя.")
    current(long_walk.trip)
    refused_branch = Dispatch.objects.get(extraction=extraction)
    assert refused_branch.position is None
    assert refused_branch.refusals == [{"index": 0, "type": "create_funnel", "code": "cap"}]
    session = session_of(long_walk)
    assert session.branches_started == 2
    assert (session.extra_steps_started, session.clarifications_started) == (10, 2)
    assert (
        Job.objects.filter(trip=long_walk.trip, operation=l3_targeted.TARGETED_OPERATION).count()
        == 2
    )


# --- One scope, two branches (third round) -----------------------------------------


def _take_both_extractions(book) -> None:
    """Both extractions the trip holds are taken in one turn, under the locks:
    two branches asked at the same point of the budget, as two fetches that
    meet would be."""
    taken = set(Dispatch.objects.values_list("extraction_id", flat=True))
    extractions = [
        found for found in l4_module.applied_extractions(book.trip) if found.pk not in taken
    ]
    assert len(extractions) == 2
    with transaction.atomic():
        revision, session = services._locked(book.trip, None)
        plan = planning.in_force(book.trip)
        for extraction in extractions:
            actions._dispatch(
                book.trip,
                revision,
                trips.limits_of(book.trip),
                session,
                plan,
                extraction,
                pending=None,
            )


@pytest.mark.django_db(transaction=True)
def test_two_branches_about_one_scope_with_different_goals_make_two_funnels(planned, targeted):
    """The goal and the memory parent are part of what a branch plan is known
    by (third round): two branches about one scope whose goals differ make two
    calls and two funnels -- the second dispatch is not answered with the
    first branch's funnel, which would ask the person the same questions
    twice."""
    calls = Gateway(branch_answer(planned), branch_answer(planned, local="second"))
    targeted(calls)
    propose(planned, branch_action(planned))
    propose(
        planned,
        branch_action(planned, goal="Что было после того вечера?"),
        text="Ещё одна история о том же вечере.",
    )

    _take_both_extractions(planned)

    assert len(calls.answers) == 2
    branches = Plan.objects.filter(trip=planned.trip, status="accepted", kind="branch")
    assert branches.count() == 2
    assert sorted(branches.values_list("funnels__local_id", flat=True)) == ["branch", "second"]
    assert (
        Job.objects.filter(trip=planned.trip, operation=l3_targeted.TARGETED_OPERATION).count() == 2
    )

    # Each branch walks its own funnel, one after the other.
    shown = current(planned.trip)
    assert Interaction.objects.get(pk=shown["interaction_id"]).funnel.local_id == "second"
    answer_branch(planned)
    shown = current(planned.trip)
    assert Interaction.objects.get(pk=shown["interaction_id"]).funnel.local_id == "branch"


@pytest.mark.django_db(transaction=True)
def test_a_branch_funnel_that_already_has_interactions_is_never_started(planned, targeted):
    """A branch funnel that already holds interactions is never started again
    (third round): the plan answers a second, identical ask with the funnel
    the person is already walking -- or walked -- once, and starting it once
    more would ask the same questions twice. The branch gives up, what it
    reserved is given back, and the trace says so."""
    calls = Gateway(branch_answer(planned))
    targeted(calls)
    propose(planned, branch_action(planned))
    propose(planned, branch_action(planned), text="Ещё одна история о том же вечере.")

    refused(services.interaction, "branch_pending", 409, planned.trip)
    current(planned.trip)  # the first branch starts
    answer_branch(planned)

    # The second, identical ask is answered with the funnel already walked:
    # the branch gives up the moment its turn comes, and the walk goes on.
    shown = current(planned.trip)

    assert len(calls.answers) == 1  # one call for both asks
    funnel = Funnel.objects.get(plan__trip=planned.trip, plan__kind="branch", local_id="branch")
    assert funnel.interactions.count() == 3  # walked once, not twice
    again = Dispatch.objects.filter(kind="create_funnel").order_by("created_at", "pk").last()
    assert {"index": 0, "type": "create_funnel", "code": "already_started"} in again.refusals
    assert (again.position, again.invalidated) == (None, True)
    session = session_of(planned)
    assert (session.branches_started, session.extra_steps_started) == (1, 3)
    # The walk goes on, as the plan has it.
    assert Interaction.objects.get(pk=shown["interaction_id"]).funnel.local_id == "kitchen"


@pytest.mark.django_db(transaction=True)
def test_a_reask_that_took_no_effect_is_not_read_as_the_branch_of_the_funnel(planned, targeted):
    """A re-ask that took no effect -- here the identical ask that gave up
    ``already_started`` -- is not read as the branch of the funnel: the reader
    takes a dispatch that took effect, newest first (the lows round)."""
    calls = Gateway(branch_answer(planned))
    targeted(calls)
    propose(planned, branch_action(planned))
    propose(planned, branch_action(planned), text="Ещё одна история о том же вечере.")
    refused(services.interaction, "branch_pending", 409, planned.trip)
    current(planned.trip)  # the first branch starts
    answer_branch(planned)
    current(planned.trip)  # the re-ask gives up: its funnel was walked once

    taken, given_up = Dispatch.objects.filter(kind="create_funnel").order_by("created_at", "pk")
    funnel_id = taken.funnel_id
    assert given_up.funnel_id == funnel_id  # both rows name the same funnel
    assert (given_up.invalidated, given_up.position) == (True, None)
    found = actions.branch_of_funnel(funnel_id)
    assert found is not None
    assert found.pk == taken.pk  # the branch that took effect, never the re-ask


# --- Two at the same moment ------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_two_turns_at_the_same_moment_take_one_branch_slot(planned, targeted):
    """Two extractions proposed at once, one branch slot left: each turn is
    taken in the transaction of its own request, under the lock of the trip
    and of the session -- the second finds what the first reserved, and is
    refused with the trace saying so."""
    cap_revision(planned, max_extra_branches=1)
    targeted(Gateway(branch_answer(planned)))
    propose(planned, branch_action(planned))
    propose(planned, branch_action(planned), text="Ещё одна история о другом вечере.")
    taken = set(Dispatch.objects.values_list("extraction_id", flat=True))
    extractions = [
        found for found in l4_module.applied_extractions(planned.trip) if found.pk not in taken
    ]
    assert len(extractions) == 2
    outcome = {}
    both_here = threading.Barrier(2)

    def attempt(which: int):
        try:
            both_here.wait(timeout=30)
            with transaction.atomic():
                revision, session = services._locked(planned.trip, None)
                plan = planning.in_force(planned.trip)
                outcome[which] = actions._dispatch(
                    planned.trip,
                    revision,
                    trips.limits_of(planned.trip),
                    session,
                    plan,
                    extractions[which],
                    pending=None,
                )
        except ApiError as error:
            outcome[which] = error
        finally:
            connection.close()

    first = threading.Thread(target=attempt, args=(0,))
    second = threading.Thread(target=attempt, args=(1,))
    first.start()
    second.start()
    first.join(120)
    second.join(120)

    assert not first.is_alive() and not second.is_alive(), outcome
    session = session_of(planned)
    assert session.branches_started == 1
    reserved = Dispatch.objects.filter(trip=planned.trip, invalidated=False, position__isnull=False)
    assert reserved.count() == 1
    assert reserved.first().position == 0
    refused_rows = Dispatch.objects.filter(trip=planned.trip, position__isnull=True)
    assert refused_rows.count() == 1
    assert {"index": 0, "type": "create_funnel", "code": "cap"} in refused_rows.first().refusals
    # The slot is taken once: one targeted call, whatever asked.
    assert (
        Job.objects.filter(trip=planned.trip, operation=l3_targeted.TARGETED_OPERATION).count() == 1
    )


@pytest.mark.django_db(transaction=True)
def test_two_screens_take_one_invitation_turn(planned):
    propose(planned, mine.action("invite_story"))
    shown = []
    both_here = threading.Barrier(2)

    def attempt():
        try:
            both_here.wait(timeout=30)
            shown.append(services.interaction(planned.trip))
        except ApiError as error:
            shown.append(error)
        finally:
            connection.close()

    first = threading.Thread(target=attempt)
    second = threading.Thread(target=attempt)
    first.start()
    second.start()
    first.join(120)
    second.join(120)

    assert not first.is_alive() and not second.is_alive(), shown
    assert Invite.objects.filter(trip=planned.trip).count() == 1
    invites = [
        found for found in shown if isinstance(found, dict) and found.get("kind") == "invite"
    ]
    assert len(invites) == 2
    assert invites[0] == invites[1]
    assert session_of(planned).steps_displayed == 1
    say(planned, invites[0], text=WORDS)
    assert current(planned.trip)["stage"] == 1
    assert session_of(planned).steps_displayed == 2


@pytest.mark.django_db(transaction=True)
def test_the_turn_is_taken_before_a_stop_lands(planned):
    """The order forced: the fetch's transaction commits before the stop
    begins -- the invitation is displayed, counted once, and the stop reopens
    nothing (R14; the two transactions are serialised by the rows' locks, and
    both orders are proven here and below)."""
    propose(planned, mine.action("invite_story"))

    shown = services.interaction(planned.trip)
    assert shown["kind"] == "invite"

    services.stop(planned.trip)

    session = session_of(planned)
    assert session.status == "stopped"
    (invite,) = Invite.objects.filter(trip=planned.trip)
    assert (session.steps_displayed, invite.answered_at is None) == (1, True)
    assert Dispatch.objects.get(trip=planned.trip).invalidated is True


@pytest.mark.django_db(transaction=True)
def test_a_stop_lands_before_the_turn_is_taken(planned):
    """The other order forced: the stop's transaction commits first -- nothing
    is displayed after it, and nothing is taken in the first place: the
    dispatch acts only when the interview is fetched (R14)."""
    propose(planned, mine.action("invite_story"))

    services.stop(planned.trip)
    assert services.interaction(planned.trip) is None

    session = session_of(planned)
    assert (session.steps_displayed, session.status) == (0, "stopped")
    assert Dispatch.objects.filter(trip=planned.trip).count() == 0
    assert Invite.objects.filter(trip=planned.trip).count() == 0


# --- An invitation is written once (R13) -----------------------------------------


def test_an_invite_is_written_once_and_answered_once(planned):
    """What the invitation showed does not change; the only change a row takes
    is its answer, written with the moment and once -- and it is not removed
    on its own (R13)."""
    propose(planned, mine.action("invite_story"))
    shown = current(planned.trip)  # displayed
    (invite,) = Invite.objects.filter(trip=planned.trip)

    with pytest.raises(RuntimeError):
        invite.save(update_fields=["question"])
    with pytest.raises(RuntimeError):
        invite.save(update_fields=["answer", "answered_at"])  # the words did not come
    with pytest.raises(RuntimeError):
        invite.delete()

    kept = say(planned, shown, text=WORDS)
    invite.refresh_from_db()
    assert str(invite.answer_id) == kept["answer_id"]
    assert invite.answered_at is not None
    assert Invite.objects.filter(trip=planned.trip).count() == 1


# --- A stop beats an old command -------------------------------------------------


def test_words_given_while_stopped_are_asked_nothing_for(planned):
    """A story told while the interview is stopped is stored as it was typed;
    its extraction runs; and the action it proposes is ignored: the interview
    is not reopened, and nothing it asks for is displayed (AC12)."""
    services.stop(planned.trip)
    propose(planned, branch_action(planned))

    assert services.story(planned.trip, text=WORDS, idempotency_key=new_key())["answer_id"]

    services.resume(planned.trip)
    shown = current(planned.trip)

    # The walk takes its turn, not the branch: the plan's own next prompt.
    assert shown is not None
    prompt = Interaction.objects.get(pk=shown["interaction_id"])
    assert (prompt.funnel.local_id, prompt.stage.stage) == ("kitchen", 1)
    dispatch = Dispatch.objects.get(trip=planned.trip)
    assert dispatch.position is None
    assert {"index": 0, "type": "create_funnel", "code": "after_stop"} in dispatch.refusals
    session = session_of(planned)
    assert (session.branches_started, session.status) == (0, "open")
    assert (
        Job.objects.filter(trip=planned.trip, operation=l3_targeted.TARGETED_OPERATION).count() == 0
    )


def test_words_are_marked_where_they_were_given(planned):
    """``after_stop`` is decided where the words were stored -- the session was
    stopped as the story was written, under the lock -- and not by readings of
    the clock at the dispatch: the mark survives another stop and resume, and
    words given while the session is open carry no mark (R8)."""
    services.stop(planned.trip)
    propose(planned, branch_action(planned), text=STORY)  # words given while stopped
    services.resume(planned.trip)
    services.stop(planned.trip)  # another stop: the window of the first is gone
    services.resume(planned.trip)

    story = Answer.objects.get(kind=Answer.Kind.STORY, text=STORY)
    assert story.given_while_stopped is True

    kept = services.story(planned.trip, text=WORDS, idempotency_key=new_key())
    assert Answer.objects.get(pk=kept["answer_id"]).given_while_stopped is False
    # The words given while the session is open are extracted, and propose
    # freely.
    mine.run(
        planned.trip, mine.payload_of(planned), Gateway(mine.response(act=branch_action(planned)))
    )

    shown = current(planned.trip)
    rows = Dispatch.objects.filter(trip=planned.trip).order_by("created_at", "pk")
    assert {"index": 0, "type": "create_funnel", "code": "after_stop"} in rows.first().refusals
    assert shown is not None  # the walk takes its turn
    # The next fetch takes the extraction of the words given while open (its
    # branch waits behind the prompt that is shown, and is served first).
    current(planned.trip)
    assert Dispatch.objects.filter(trip=planned.trip).count() == 2
    assert rows.last().position == 0  # the words given while open propose freely
    session = session_of(planned)
    assert (session.branches_started, session.status) == (1, "open")


@pytest.mark.django_db(transaction=True)
def test_a_branch_paused_for_the_budget_keeps_the_dispatch_waiting(planned, targeted):
    """A branch is given up only when its job has ended for good: paused for
    the budget -- a person has to lift the pause -- the dispatch keeps the
    turn and holds what it reserved (R8)."""
    targeted(Gateway(ApiError("budget_exhausted", "The budget of the trip has no room.", 429)))
    propose(planned, branch_action(planned))
    refused(services.interaction, "branch_pending", 409, planned.trip)

    (job,) = Job.objects.filter(trip=planned.trip, operation=l3_targeted.TARGETED_OPERATION)
    assert job.status == "paused"
    dispatch = Dispatch.objects.get(trip=planned.trip)
    assert (dispatch.invalidated, dispatch.state) == (False, "waiting")
    assert {"index": 0, "type": "create_funnel", "code": "branch_failed"} not in dispatch.refusals
    session = session_of(planned)
    assert (session.branches_started, session.extra_steps_started) == (1, services.STEPS)


@pytest.mark.django_db(transaction=True)
def test_the_waiting_409_says_what_the_job_is_doing(planned, targeted):
    """The 409 ``branch_pending`` carries the job's status in its details
    (third round): the screen sees a paused job -- a person has to lift the
    pause -- and not only that the branch waits."""
    targeted(Gateway(ApiError("budget_exhausted", "The budget of the trip has no room.", 429)))
    propose(planned, branch_action(planned))

    with pytest.raises(ApiError) as queued:
        services.interaction(planned.trip)
    assert (queued.value.status, queued.value.code) == (409, "branch_pending")
    assert queued.value.details == {"job_status": "queued"}

    (job,) = Job.objects.filter(trip=planned.trip, operation=l3_targeted.TARGETED_OPERATION)
    assert job.status == "paused"  # the budget paused it at the commit

    with pytest.raises(ApiError) as paused:
        services.interaction(planned.trip)
    assert (paused.value.code, paused.value.details) == (
        "branch_pending",
        {"job_status": "paused"},
    )
    dispatch = Dispatch.objects.get(trip=planned.trip)
    assert (dispatch.invalidated, dispatch.state) == (False, "waiting")  # still holding


@pytest.mark.django_db(transaction=True)
def test_a_stop_cancels_the_job_of_a_branch_that_waits(planned, targeted):
    """A stop while a branch waits for its paused job: the job is canceled --
    nothing keeps running for a funnel nobody will be asked about -- and what
    the branch reserved is back, the trace saying ``after_stop`` at the
    branch's own position."""
    targeted(Gateway(ApiError("budget_exhausted", "The budget of the trip has no room.", 429)))
    propose(planned, branch_action(planned))
    refused(services.interaction, "branch_pending", 409, planned.trip)
    (job,) = Job.objects.filter(trip=planned.trip, operation=l3_targeted.TARGETED_OPERATION)
    assert job.status == "paused"

    services.stop(planned.trip)

    job.refresh_from_db()
    assert job.status == "canceled"  # the stop's cancel reached the paused job
    dispatch = Dispatch.objects.get(trip=planned.trip)
    assert (dispatch.invalidated, dispatch.state) == (True, "done")
    assert dispatch.refusals == [{"index": 0, "type": "create_funnel", "code": "after_stop"}]
    session = session_of(planned)
    assert (session.branches_started, session.extra_steps_started) == (0, 0)


@pytest.mark.django_db(transaction=True)
def test_the_same_ask_after_the_resume_retries_the_canceled_job_once(planned, targeted):
    """The identical ask after the resume: one job row -- the stop's canceled
    job is asked again, once, on the row it already has -- and the branch
    waits for it as at first."""
    exhausted = ApiError("budget_exhausted", "The budget of the trip has no room.", 429)
    targeted(Gateway(exhausted, exhausted))  # one pause for each attempt of the row
    propose(planned, branch_action(planned))
    refused(services.interaction, "branch_pending", 409, planned.trip)
    services.stop(planned.trip)
    services.resume(planned.trip)

    propose(planned, branch_action(planned))  # the same ask, words given while open
    refused(services.interaction, "branch_pending", 409, planned.trip)

    rows = Job.objects.filter(trip=planned.trip, operation=l3_targeted.TARGETED_OPERATION)
    assert rows.count() == 1  # no second job row: the canceled one is retried
    job = rows.get()
    assert job.attempts == 2  # retried once, on the row the stop canceled
    assert job.status == "paused"  # the retried attempt met the same budget
    dispatch = Dispatch.objects.filter(kind="create_funnel").order_by("created_at", "pk").last()
    assert (dispatch.position, dispatch.invalidated, dispatch.state) == (0, False, "waiting")
    session = session_of(planned)
    assert (session.branches_started, session.extra_steps_started) == (1, services.STEPS)


@pytest.mark.django_db(transaction=True)
def test_a_job_the_person_canceled_through_the_jobs_api_is_not_asked_again(planned, targeted):
    """The jobs API's own cancel (PR-05's ``POST .../jobs/{id}/cancel``)
    writes the same row a stop's cancel writes. The identical ask is refused
    ``branch_failed`` on the trace -- no ``after_stop`` of this session stands
    on the job -- and the canceled job is never run again (the lows round)."""
    exhausted = ApiError("budget_exhausted", "The budget of the trip has no room.", 429)
    calls = Gateway(exhausted)
    targeted(calls)
    propose(planned, branch_action(planned))
    refused(services.interaction, "branch_pending", 409, planned.trip)
    (job,) = Job.objects.filter(trip=planned.trip, operation=l3_targeted.TARGETED_OPERATION)
    jobs.cancel(planned.trip, job.id)  # what the API's ``CancelView`` calls

    # The identical ask, proposed before the interview is fetched again: the
    # dispatch reads the cancel, gives the first branch up, and refuses the
    # ask on the trace -- a person's cancel is no stop's.
    propose(planned, branch_action(planned))
    shown = current(planned.trip)

    job.refresh_from_db()
    assert (job.status, job.attempts) == ("canceled", 1)
    rows = Dispatch.objects.filter(kind="create_funnel").order_by("created_at", "pk")
    assert rows.count() == 2
    first, last = rows
    assert (first.position, first.invalidated) == (None, True)
    assert first.refusals == [{"index": 0, "type": "create_funnel", "code": "branch_failed"}]
    assert (last.position, last.invalidated, last.state) == (None, False, "done")
    assert last.refusals == [{"index": 0, "type": "create_funnel", "code": "branch_failed"}]
    assert (
        Job.objects.filter(trip=planned.trip, operation=l3_targeted.TARGETED_OPERATION).count() == 1
    )
    assert Job.objects.get(pk=job.pk).attempts == 1  # no second paid call
    assert len(calls.asked) == 1  # the model was asked once, and no more
    session = session_of(planned)
    assert (session.branches_started, session.extra_steps_started) == (0, 0)
    assert shown is not None  # the walk goes on


@pytest.mark.django_db(transaction=True)
def test_a_branch_with_a_scheduled_retry_keeps_the_dispatch_waiting(planned, targeted):
    """A failed attempt whose retry the runner has already scheduled is no end:
    the retry reaches the branch, and the dispatch keeps what it reserved
    (R8)."""
    targeted(Gateway(ApiError("overloaded", "The provider did not answer.", 503, retryable=True)))
    propose(planned, branch_action(planned))
    refused(services.interaction, "branch_pending", 409, planned.trip)

    (job,) = Job.objects.filter(trip=planned.trip, operation=l3_targeted.TARGETED_OPERATION)
    assert (job.status, job.retry_after is not None) == ("failed", True)
    dispatch = Dispatch.objects.get(trip=planned.trip)
    assert (dispatch.invalidated, dispatch.state) == (False, "waiting")
    session = session_of(planned)
    assert (session.branches_started, session.extra_steps_started) == (1, services.STEPS)


def test_what_waited_through_a_stop_is_never_shown_after_the_resume(planned):
    funnels = planned.funnels("transitions.json")
    planned.plan(funnels["kitchen"], active=["kitchen"])
    say(planned, current(planned.trip), option_ids=["k1_taste"])
    propose(planned, mine.action("invite_story"))
    # The kitchen prompt waits: the invitation waits with it.
    shown = current(planned.trip)
    assert shown["kind"] != "invite"
    assert Invite.objects.filter(trip=planned.trip).count() == 0
    dispatch = Dispatch.objects.get(trip=planned.trip)
    assert dispatch.state == "waiting"

    services.stop(planned.trip)
    services.resume(planned.trip)

    shown = current(planned.trip)
    assert shown["interaction_id"] == str(
        Interaction.objects.get(trip=planned.trip, pending=True).pk
    )
    assert Invite.objects.filter(trip=planned.trip).count() == 0
    dispatch.refresh_from_db()
    assert (dispatch.invalidated, dispatch.state) == (True, "done")
    assert {"index": 0, "type": "invite_story", "code": "after_stop"} in dispatch.refusals


@pytest.mark.parametrize("kind", ("invite_story", "clarify_memory"))
@pytest.mark.parametrize(
    ("digest", "expected"),
    [
        ("0" * 64, 1),
        ("00000000000010" + "0" * 50, 2),
        ("80000000000000" + "0" * 50, 1 << 52),
        ("f" * 64, (1 << 53) - 1),
    ],
)
def test_invitation_version_is_a_safe_integer(planned, kind, digest, expected, monkeypatch):
    act = mine.action(kind, target_ref=memory_ref(planned), question="Who was there?")
    propose(planned, act)
    # Replace only the hash object used by actions, not the shared hashlib module.
    fake_hash = SimpleNamespace(sha256=lambda _: SimpleNamespace(hexdigest=lambda: digest))
    monkeypatch.setattr(actions, "hashlib", fake_hash)

    shown = current(planned.trip)
    invite = Invite.objects.get(pk=shown["interaction_id"])
    assert invite.digest == digest
    assert type(shown["question_version"]) is int
    assert type(invite.question_version) is int
    assert invite.question_version == shown["question_version"] == expected
    assert 0 < shown["question_version"] <= (1 << 53) - 1


@pytest.mark.parametrize(
    ("kind", "field", "value", "code", "character"),
    [
        ("create_funnel", "target_ref", False, "unknown_target", None),
        ("create_funnel", "target_ref", "memory:" + "x" * 101, "unknown_target", None),
        ("create_funnel", "replace_unstarted_funnel_ref", 0, "unknown_target", None),
        (
            "create_funnel",
            "replace_unstarted_funnel_ref",
            "funnel:" + "x" * 101,
            "unknown_target",
            None,
        ),
        ("create_funnel", "parent_memory_ref", "memory:" + "x" * 101, "unknown_target", None),
        ("create_funnel", "new_goal", "x" * 501, "invalid_text", None),
        ("create_funnel", "new_goal", "A goal\u200b", "invalid_text", "U+200B"),
        ("create_funnel", "new_goal", "\x0b", "invalid_text", "U+000B"),
        ("create_funnel", "new_goal", " ", "no_parent", None),
        ("create_funnel", "parent_memory_ref", None, "no_parent", None),
        ("create_funnel", "parent_memory_ref", 1, "no_parent", None),
        ("create_funnel", "parent_memory_ref", "memory:missing", "unknown_target", None),
        ("create_funnel", "question", "Forbidden question", "invalid_action", None),
        ("invite_story", "target_ref", 1, "unknown_target", None),
        ("invite_story", "question", 1, "invalid_text", None),
        ("invite_story", "question", "A question\u200b", "invalid_text", "U+200B"),
        ("invite_story", "new_goal", "Forbidden goal", "invalid_action", None),
        ("clarify_memory", "question", "A question\x07", "invalid_text", "U+0007"),
        ("clarify_memory", "question", "\x0b", "invalid_text", "U+000B"),
        ("clarify_memory", "question", "x" * 601, "invalid_text", None),
        ("finish_interview", "target_ref", "memory:missing", "unknown_target", None),
        ("finish_interview", "question", "Forbidden question", "invalid_action", None),
        ("finish_interview", "unexpected", True, "invalid_action", None),
    ],
)
def test_malformed_action_is_refused_before_any_effect(
    planned, targeted, monkeypatch, kind, field, value, code, character
):
    """Drive the dispatch over a drifted contract, as the unknown-kind test does."""
    targeted(Gateway(branch_answer(planned)))
    extraction = propose(planned, mine.action("finish_interview"))
    if kind == "create_funnel":
        act = branch_action(planned)
    elif kind == "finish_interview":
        act = mine.action(kind)
    else:
        act = mine.action(kind, target_ref=memory_ref(planned), question="Who was there?")
    extraction.action = {**act, field: value}
    extraction.fallback_actions = [mine.action("finish_interview")]
    take = actions._take
    seen = []

    def counters(session):
        return (
            session.steps_displayed,
            session.steps_reserved,
            session.funnels_started,
            session.branches_started,
            session.branch_depth,
            session.extra_steps_started,
            session.clarifications_started,
            session.status,
        )

    def observe(trip, revision, limits, session, plan, item, kind, **kwargs):
        before = counters(session)
        outcome = take(trip, revision, limits, session, plan, item, kind, **kwargs)
        if item == extraction.action:
            assert isinstance(outcome, ApiError)
            assert outcome.code == code
            if character is not None:
                assert character in outcome.message
            assert counters(session) == before
            assert counters(session_of(planned)) == before
            seen.append(outcome.code)
        return outcome

    monkeypatch.setattr(actions, "_take", observe)
    with transaction.atomic():
        revision, session = services._locked(planned.trip, None)
        dispatch = actions._dispatch(
            planned.trip,
            revision,
            trips.limits_of(planned.trip),
            session,
            planning.in_force(planned.trip),
            extraction,
            pending=None,
        )

    assert seen == [code]
    assert (dispatch.position, dispatch.kind) == (1, "finish_interview")
    assert dispatch.refusals == [{"index": 0, "type": kind, "code": code}]
    assert not Job.objects.filter(
        trip=planned.trip, operation=l3_targeted.TARGETED_OPERATION
    ).exists()
    session = session_of(planned)
    assert (session.branches_started, session.extra_steps_started) == (0, 0)
    assert not Invite.objects.filter(trip=planned.trip).exists()


@pytest.mark.parametrize("kind", ("invite_story", "clarify_memory"))
def test_action_accepts_question_at_length_boundary(planned, kind):
    question = "q" * 600
    extraction = propose(
        planned, mine.action(kind, target_ref=memory_ref(planned), question=question)
    )
    shown = current(planned.trip)
    dispatch = Dispatch.objects.get(extraction=extraction)
    assert (dispatch.position, dispatch.refusals) == (0, [])
    assert shown["question"] == question


@pytest.mark.django_db(transaction=True)
def test_action_accepts_goal_at_length_boundary(planned, targeted):
    calls = Gateway(branch_answer(planned))
    targeted(calls)
    extraction = propose(planned, branch_action(planned, goal="g" * 500))
    refused(services.interaction, "branch_pending", 409, planned.trip)
    dispatch = Dispatch.objects.get(extraction=extraction)
    assert (dispatch.position, dispatch.refusals) == (0, [])
    assert dispatch.job.payload["new_goal"] == "g" * 500
    assert len(calls.answers) == 1


@pytest.mark.django_db(transaction=True)
def test_branch_count_boundary_is_independent(planned, targeted):
    cap_revision(planned, max_extra_steps=20, max_branch_depth=5)
    paused = ApiError("budget_exhausted", "The budget has no room.", 429)
    targeted(Gateway(paused, paused))
    # These are reservations, not three completed branches: the count limits
    # started AND reserved branches, independently of their extra steps.
    for index in range(3):
        extraction = propose(
            planned,
            branch_action(planned, goal=f"Independent goal {index}"),
            text=f"Another story {index}.",
        )
        with transaction.atomic():
            revision, session = services._locked(planned.trip, None)
            dispatch = actions._dispatch(
                planned.trip,
                revision,
                trips.limits_of(planned.trip),
                session,
                planning.in_force(planned.trip),
                extraction,
                pending=None,
            )
        if index < 2:
            assert (dispatch.position, dispatch.state) == (0, "waiting")
            assert session_of(planned).branches_started == index + 1
        else:
            assert dispatch.position is None
            assert dispatch.refusals == [{"index": 0, "type": "create_funnel", "code": "cap"}]

    session = session_of(planned)
    assert (session.branches_started, session.extra_steps_started) == (2, 8)
    assert (
        Job.objects.filter(trip=planned.trip, operation=l3_targeted.TARGETED_OPERATION).count() == 2
    )


@pytest.mark.parametrize("boundary", ("clarifications", "extra_steps"))
def test_clarification_and_extra_step_boundaries_are_independent(planned, boundary):
    if boundary == "clarifications":
        cap_revision(planned, max_extra_steps=20)
        maximum = 2
    else:
        cap_revision(planned, max_clarifications=12)
        maximum = 10

    for index in range(maximum + 1):
        extraction = propose(
            planned,
            mine.action(
                "clarify_memory",
                target_ref=memory_ref(planned),
                question=f"Question {index}?",
            ),
            fallbacks=[mine.action("invite_story")],
            text=f"Another story {index}.",
        )
        shown = current(planned.trip)
        assert shown["kind"] == ("clarify" if index < maximum else "invite")
        say(planned, shown, text=WORDS)
    dispatch = Dispatch.objects.get(extraction=extraction)
    assert dispatch.position == 1
    assert dispatch.refusals == [{"index": 0, "type": "clarify_memory", "code": "cap"}]
    session = session_of(planned)
    assert (session.clarifications_started, session.extra_steps_started) == (maximum, maximum)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("displayed", (6, 7))
def test_global_step_boundary_is_independent(planned, targeted, displayed):
    cap_revision(planned, max_system_steps=10, max_extra_steps=20, max_extra_branches=4)
    calls = Gateway(branch_answer(planned))
    targeted(calls)
    for index in range(displayed):
        extraction = propose(planned, mine.action("invite_story"), text=f"Another story {index}.")
        shown = current(planned.trip)
        assert shown["kind"] == "invite"
        invite = Invite.objects.get(pk=shown["interaction_id"])
        assert invite.dispatch.extraction_id == extraction.pk
        say(planned, shown, text=WORDS)
    extraction = propose(planned, branch_action(planned), text="A new branch.")
    with transaction.atomic():
        revision, session = services._locked(planned.trip, None)
        dispatch = actions._dispatch(
            planned.trip,
            revision,
            trips.limits_of(planned.trip),
            session,
            planning.in_force(planned.trip),
            extraction,
            pending=None,
        )

    dispatch.refresh_from_db()
    session = session_of(planned)
    assert (session.steps_displayed, session.steps_reserved) == (displayed, 0)
    jobs_for_branch = Job.objects.filter(
        trip=planned.trip, operation=l3_targeted.TARGETED_OPERATION
    )
    if displayed == 6:
        assert (dispatch.position, dispatch.state, dispatch.extra, dispatch.refusals) == (
            0,
            "waiting",
            4,
            [],
        )
        assert (session.branches_started, session.extra_steps_started) == (1, 4)
        assert session.steps_displayed + session.steps_reserved + dispatch.extra == 10
        assert jobs_for_branch.get().pk == dispatch.job_id
        assert len(calls.answers) == 1
        shown = current(planned.trip)
        prompt = Interaction.objects.get(pk=shown["interaction_id"])
        dispatch.refresh_from_db()
        session = session_of(planned)
        assert (dispatch.state, dispatch.funnel_id) == ("done", prompt.funnel_id)
        assert (session.steps_displayed, session.steps_reserved) == (7, 3)
        assert session.steps_displayed + session.steps_reserved == 10
        assert current(planned.trip)["interaction_id"] == shown["interaction_id"]
        assert jobs_for_branch.count() == 1
    else:
        assert dispatch.position is None
        assert dispatch.refusals == [{"index": 0, "type": "create_funnel", "code": "cap"}]
        assert (session.branches_started, session.extra_steps_started) == (0, 0)
        assert not jobs_for_branch.exists()
        assert calls.calls == 0


# --- Global reservations and exact root replacement ----------------------------


def dispatch_under_lock(book, extraction):
    with transaction.atomic():
        revision, session = services._locked(book.trip, None)
        return actions._dispatch(
            book.trip,
            revision,
            trips.limits_of(book.trip),
            session,
            planning.in_force(book.trip),
            extraction,
            pending=services._pending(session),
        )


@pytest.mark.django_db(transaction=True)
def test_global_reservation_counts_waiting_branches_and_survives_stop(planned, targeted):
    cap_revision(planned, max_system_steps=10, max_extra_steps=20, max_extra_branches=4)
    pause = ApiError("budget_exhausted", "The budget has no room.", 429)
    targeted(Gateway(pause, pause))
    shown = current(planned.trip)
    first = propose(planned, branch_action(planned, goal="First goal"))
    second = propose(planned, branch_action(planned, goal="Second goal"), text="Another story.")
    accepted = dispatch_under_lock(planned, first)
    denied = dispatch_under_lock(planned, second)

    assert (accepted.position, accepted.state, accepted.extra) == (0, "waiting", 4)
    assert denied.position is None
    assert denied.refusals == [{"index": 0, "type": "create_funnel", "code": "cap"}]
    session = session_of(planned)
    assert (session.steps_displayed, session.steps_reserved) == (1, 3)
    assert (session.branches_started, session.extra_steps_started) == (1, 4)
    assert not services.admits(trips.limits_of(planned.trip), session, steps=3)
    assert services.admits(trips.limits_of(planned.trip), session, steps=2)
    assert current(planned.trip)["interaction_id"] == shown["interaction_id"]

    services.stop(planned.trip)
    services.stop(planned.trip)
    accepted.refresh_from_db()
    accepted.job.refresh_from_db()
    assert (accepted.state, accepted.invalidated, accepted.job.status) == ("done", True, "canceled")
    session = session_of(planned)
    assert (session.steps_displayed, session.steps_reserved) == (1, 3)
    assert (session.branches_started, session.extra_steps_started) == (0, 0)
    assert services.admits(trips.limits_of(planned.trip), session, steps=6)
    branch_jobs = Job.objects.filter(trip=planned.trip, operation=l3_targeted.TARGETED_OPERATION)
    assert branch_jobs.get().pk == accepted.job_id
    services.resume(planned.trip)
    assert current(planned.trip)["interaction_id"] == shown["interaction_id"]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("ready", (False, True))
def test_branch_cannot_interrupt_a_funnel_between_prompts(planned, targeted, monkeypatch, ready):
    cap_revision(planned, max_system_steps=8)
    pause = ApiError("budget_exhausted", "The budget has no room.", 429)
    targeted(Gateway(branch_answer(planned) if ready else pause))
    first = current(planned.trip)
    extraction = propose(planned, branch_action(planned))
    holder = dispatch_under_lock(planned, extraction)
    # Model the gap between answering and fetching the next stage.
    with monkeypatch.context() as patch:
        patch.setattr(services, "_next_prompt", lambda *args, **kwargs: None)
        key = new_key()
        say(planned, first, key=key, option_ids=["k1_taste"])
    assert not Interaction.objects.filter(trip=planned.trip, pending=True).exists()
    shown = current(planned.trip)
    assert Interaction.objects.get(pk=shown["interaction_id"]).funnel.local_id == "kitchen"
    holder.refresh_from_db()
    assert holder.state == "waiting"
    assert session_of(planned).steps_displayed + session_of(planned).steps_reserved + 4 == 7
    say(planned, first, key=key, option_ids=["k1_taste"])
    assert current(planned.trip)["interaction_id"] == shown["interaction_id"]
    say(planned, shown, asset_id=shown["photos"][0]["ref"])
    say(planned, current(planned.trip), text=WORDS)
    if not ready:
        refused(services.interaction, "branch_pending", 409, planned.trip)
        services.stop(planned.trip)
        assert session_of(planned).extra_steps_started == 0
        return
    shown = current(planned.trip)
    holder.refresh_from_db()
    session = session_of(planned)
    assert (holder.state, session.steps_displayed, session.steps_reserved) == ("done", 4, 3)
    assert Interaction.objects.get(pk=shown["interaction_id"]).funnel_id == holder.funnel_id
    assert current(planned.trip)["interaction_id"] == shown["interaction_id"]
    assert session_of(planned).steps_displayed == 4


@pytest.mark.django_db(transaction=True)
def test_branch_failure_release_is_once_even_with_another_reservation(planned, targeted):
    cap_revision(planned, max_system_steps=10, max_extra_steps=20, max_extra_branches=4)
    pause = ApiError("budget_exhausted", "The budget has no room.", 429)
    targeted(Gateway(DEAD_CALL, pause))
    first = propose(planned, branch_action(planned, goal="First goal"))
    second = propose(planned, branch_action(planned, goal="Second goal"), text="Another story.")
    dispatch_under_lock(planned, first)
    dispatch_under_lock(planned, second)
    dead = Dispatch.objects.get(extraction=first)
    other = Dispatch.objects.get(extraction=second)
    stale = Dispatch.objects.get(pk=dead.pk)
    assert dead.job.status == "failed"
    assert other.job.status == "paused"
    limits = trips.limits_of(planned.trip)
    session = session_of(planned)
    assert actions.waiting_branch_steps(session) == 8
    assert services.admits(limits, session, steps=2)
    assert not services.admits(limits, session, steps=3)

    refused(services.interaction, "branch_pending", 409, planned.trip)
    with transaction.atomic():
        _, session = services._locked(planned.trip, None)
        actions._release_branch(stale, session, "branch_failed")
    session = session_of(planned)
    assert (session.branches_started, session.extra_steps_started) == (1, 4)
    dead.refresh_from_db()
    other.refresh_from_db()
    assert dead.refusals == [{"index": 0, "type": "create_funnel", "code": "branch_failed"}]
    assert (dead.invalidated, other.invalidated, other.state) == (True, False, "waiting")
    assert (session.steps_displayed, session.steps_reserved) == (0, 0)
    assert actions.waiting_branch_steps(session) == 4
    assert services.admits(limits, session, steps=6)
    assert not services.admits(limits, session, steps=7)
    services.stop(planned.trip)
    session = session_of(planned)
    assert session.extra_steps_started == 0
    assert actions.waiting_branch_steps(session) == 0
    assert services.admits(limits, session, steps=10)
    assert not services.admits(limits, session, steps=11)


@pytest.mark.django_db(transaction=True)
def test_branch_transfer_restores_waiting_state_before_failure_release(
    planned, targeted, monkeypatch
):
    cap_revision(planned, max_system_steps=10)
    targeted(Gateway(branch_answer(planned)))
    extraction = propose(
        planned, branch_action(planned), fallbacks=[mine.action("finish_interview")]
    )
    refused(services.interaction, "branch_pending", 409, planned.trip)
    holder = Dispatch.objects.get(extraction=extraction)
    release = actions._release_branch
    observed = []
    limits = trips.limits_of(planned.trip)

    def refuse_start(*args, **kwargs):
        return None

    def observe_release(row, session, code):
        persisted = type(session).objects.get(pk=session.pk)
        live_counters = (
            session.steps_displayed,
            session.steps_reserved,
            session.branches_started,
            session.extra_steps_started,
        )
        persisted_counters = (
            persisted.steps_displayed,
            persisted.steps_reserved,
            persisted.branches_started,
            persisted.extra_steps_started,
        )
        assert live_counters == persisted_counters == (0, 0, 1, 4)
        assert actions.waiting_branch_steps(session) == 4
        for found in (session, persisted):
            assert services.admits(limits, found, steps=6)
            assert not services.admits(limits, found, steps=7)
        observed.append(code)
        return release(row, session, code)

    monkeypatch.setattr(services, "start_funnel", refuse_start)
    monkeypatch.setattr(actions, "_release_branch", observe_release)
    assert current(planned.trip) is None
    assert observed == ["cap"]
    session = session_of(planned)
    assert (
        session.steps_displayed,
        session.steps_reserved,
        session.extra_steps_started,
    ) == (0, 0, 0)
    assert session.branches_started == 0
    assert session.status == "finished"
    assert services.admits(limits, session, steps=10)
    assert not services.admits(limits, session, steps=11)
    holder.refresh_from_db()
    assert (holder.position, holder.kind, holder.state) == (1, "finish_interview", "done")
    assert holder.refusals == [{"index": 0, "type": "create_funnel", "code": "cap"}]


@pytest.mark.django_db(transaction=True)
def test_finish_releases_active_and_waiting_branch_reservations(planned, targeted):
    pause = ApiError("budget_exhausted", "The budget has no room.", 429)
    targeted(Gateway(branch_answer(planned), pause))
    first = propose(planned, branch_action(planned))
    refused(services.interaction, "branch_pending", 409, planned.trip)
    shown = current(planned.trip)
    active = Dispatch.objects.get(extraction=first)
    second = propose(planned, branch_action(planned, goal="Second goal"), text="Another story.")
    waiting = dispatch_under_lock(planned, second)
    finish = propose(planned, mine.action("finish_interview"), text="That is all.")
    done = dispatch_under_lock(planned, finish)

    assert (done.position, done.kind) == (0, "finish_interview")
    session = session_of(planned)
    assert session.status == "finished"
    assert (
        session.steps_displayed,
        session.steps_reserved,
        session.extra_steps_started,
    ) == (1, 0, 1)
    assert session.branches_started == 1
    waiting.refresh_from_db()
    waiting.job.refresh_from_db()
    assert (waiting.state, waiting.invalidated, waiting.job.status) == ("done", True, "canceled")
    active.refresh_from_db()
    assert (active.state, active.invalidated) == ("done", False)
    assert not Interaction.objects.get(pk=shown["interaction_id"]).pending
    assert current(planned.trip) is None
    assert session_of(planned).extra_steps_started == 1


@pytest.mark.django_db(transaction=True)
def test_replacement_at_global_cap_reserves_actual_steps_not_planned_steps(planned, targeted):
    cap_revision(planned, max_system_steps=8)
    targeted(Gateway(branch_answer(planned)))
    first = current(planned.trip)
    plan = planning.in_force(planned.trip)
    root = plan.funnels.get(local_id="street")
    assert services.state(planned.trip)["progress"]["remaining"] == 8
    extraction = propose(
        planned, branch_action(planned, replace_unstarted_funnel_ref="funnel:street")
    )
    holder = dispatch_under_lock(planned, extraction)
    assert holder.replaced_funnel_id == root.pk
    session = session_of(planned)
    assert (session.funnels_started, session.steps_displayed, session.steps_reserved) == (1, 1, 3)
    assert (session.branches_started, session.extra_steps_started) == (1, 4)
    assert services.state(planned.trip)["progress"]["remaining"] == 8

    say(planned, first, option_ids=["k1_taste"])
    shown = current(planned.trip)
    say(planned, shown, asset_id=shown["photos"][0]["ref"])
    say(planned, current(planned.trip), text=WORDS)
    answer_branch(planned)
    assert current(planned.trip) is None
    session = session_of(planned)
    assert (session.funnels_started, session.steps_displayed, session.steps_reserved) == (1, 6, 0)
    assert (session.branches_started, session.extra_steps_started) == (1, 3)
    assert not root.interactions.exists()


@pytest.mark.django_db(transaction=True)
def test_failed_replacement_restores_the_exact_root_and_its_estimate(planned, targeted):
    targeted(Gateway(DEAD_CALL))
    extraction = propose(
        planned, branch_action(planned, replace_unstarted_funnel_ref="funnel:street")
    )
    root = planning.in_force(planned.trip).funnels.get(local_id="street")
    refused(services.interaction, "branch_pending", 409, planned.trip)
    holder = Dispatch.objects.get(extraction=extraction)
    assert holder.replaced_funnel_id == root.pk
    session = session_of(planned)
    assert (session.funnels_started, session.steps_reserved, session.steps_displayed) == (0, 0, 0)
    assert (session.branches_started, session.extra_steps_started) == (1, 4)
    assert services.state(planned.trip)["progress"]["remaining"] == 8

    shown = current(planned.trip)
    holder.refresh_from_db()
    assert holder.invalidated
    assert holder.refusals == [{"index": 0, "type": "create_funnel", "code": "branch_failed"}]
    session = session_of(planned)
    assert (
        session.funnels_started,
        session.branches_started,
        session.extra_steps_started,
    ) == (1, 0, 0)
    assert services.state(planned.trip)["progress"]["remaining"] == 8
    assert Interaction.objects.get(pk=shown["interaction_id"]).funnel.local_id == "kitchen"
    walk(planned, first_option)
    assert root.interactions.count() == 3


@pytest.mark.django_db(transaction=True)
def test_replacement_does_not_skip_same_local_id_of_new_plan(planned, targeted, monkeypatch):
    targeted(Gateway(branch_answer(planned)))
    extraction = propose(
        planned, branch_action(planned, replace_unstarted_funnel_ref="funnel:street")
    )
    old_root = planning.in_force(planned.trip).funnels.get(local_id="street")
    refused(services.interaction, "branch_pending", 409, planned.trip)
    answer_branch(planned)
    holder = Dispatch.objects.get(extraction=extraction)
    assert (holder.state, holder.invalidated) == ("done", False)

    monkeypatch.setattr("travelbook.knowledge.l2.PROMPT_VERSION", "f" * 64)
    planned.group([planned.uploads])
    root_data = visual("street", planned.aliases[TOPIC], [planned.aliases[P01]])
    planned.plan(root_data, active=["street"])
    new_root = planning.in_force(planned.trip).funnels.get(local_id="street")
    assert new_root.pk != old_root.pk
    shown = current(planned.trip)
    assert shown is not None
    assert Interaction.objects.get(pk=shown["interaction_id"]).funnel_id == new_root.pk
    holder.refresh_from_db()
    assert holder.replaced_funnel_id == old_root.pk
    assert not old_root.interactions.exists()


# --- Deferred refusals and switches ---------------------------------------------


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("ended", ("missing", "no_funnel"))
def test_terminal_branch_without_funnel_releases_and_falls_back(planned, targeted, ended):
    targeted(Gateway(branch_answer(planned)))
    extraction = propose(
        planned,
        branch_action(planned),
        fallbacks=[
            mine.action("close_topic", target_ref=memory_ref(planned)),
            mine.action("invite_story"),
        ],
    )
    refused(services.interaction, "branch_pending", 409, planned.trip)
    holder = Dispatch.objects.get(extraction=extraction)
    assert holder.job.status == "succeeded"
    if ended == "missing":
        holder.job.delete()
    else:
        Job.objects.filter(pk=holder.job_id).update(
            result={**holder.job.result, "funnel_local_id": "absent"}
        )
    # A later extraction must not displace this extraction's fallback.
    later = propose(planned, mine.action("finish_interview"), text="A later story.")

    shown = current(planned.trip)
    assert shown["kind"] == "invite"
    holder.refresh_from_db()
    assert (holder.position, holder.kind, holder.invalidated) == (2, "invite_story", False)
    assert holder.refusals == [
        {"index": 0, "type": "create_funnel", "code": "branch_failed"},
        {"index": 1, "type": "close_topic", "code": "unknown_target"},
    ]
    assert Invite.objects.get(pk=shown["interaction_id"]).dispatch_id == holder.pk
    assert not Dispatch.objects.filter(extraction=later).exists()
    session = session_of(planned)
    assert (session.branches_started, session.extra_steps_started, session.steps_reserved) == (
        0,
        0,
        0,
    )
    assert current(planned.trip) == shown
    say(planned, shown, text=WORDS)
    assert current(planned.trip) is None
    holder.refresh_from_db()
    assert len(holder.refusals) == 2
    assert session_of(planned).extra_steps_started == 0


@pytest.mark.django_db(transaction=True)
def test_empty_branch_takes_remaining_fallbacks_in_order(planned, targeted, monkeypatch):
    targeted(Gateway(branch_answer(planned)))
    extraction = propose(
        planned,
        mine.action("close_topic", target_ref=memory_ref(planned)),
        fallbacks=[
            branch_action(planned),
            mine.action("close_topic", target_ref=memory_ref(planned)),
            mine.action("invite_story"),
        ],
    )
    refused(services.interaction, "branch_pending", 409, planned.trip)
    holder = Dispatch.objects.get(extraction=extraction)
    assert holder.position == 1
    prompt_from = services._prompt_from

    def empty_branch(funnel, *args):
        if funnel.plan.kind == "branch":
            return None
        return prompt_from(funnel, *args)

    monkeypatch.setattr(services, "_prompt_from", empty_branch)
    later = propose(planned, mine.action("finish_interview"), text="A later story.")

    shown = current(planned.trip)
    assert shown["kind"] == "invite"
    holder.refresh_from_db()
    assert (holder.position, holder.kind, holder.invalidated) == (3, "invite_story", False)
    assert holder.refusals == [
        {"index": 0, "type": "close_topic", "code": "unknown_target"},
        {"index": 1, "type": "create_funnel", "code": "shows_nothing"},
        {"index": 2, "type": "close_topic", "code": "unknown_target"},
    ]
    assert Invite.objects.get(pk=shown["interaction_id"]).dispatch_id == holder.pk
    assert not Dispatch.objects.filter(extraction=later).exists()
    session = session_of(planned)
    assert (session.branches_started, session.extra_steps_started) == (0, 0)
    assert current(planned.trip) == shown
    say(planned, shown, text=WORDS)
    assert current(planned.trip) is None


@pytest.mark.parametrize("kind", ("invite_story", "clarify_memory"))
def test_display_refusal_takes_remaining_fallbacks(planned, kind):
    cap_revision(planned, max_system_steps=8)
    # First reserve four of the eight steps for an actual root.
    first = current(planned.trip)
    extraction = propose(
        planned,
        mine.action(kind, target_ref=memory_ref(planned), question="Who was there?"),
        fallbacks=[
            mine.action("switch_funnel", target_ref="funnel:kitchen"),
            mine.action("finish_interview"),
        ],
    )
    holder = dispatch_under_lock(planned, extraction)
    assert holder.state == "waiting"
    say(planned, first, option_ids=["k1_taste"])
    shown = current(planned.trip)
    say(planned, shown, asset_id=shown["photos"][0]["ref"])
    say(planned, current(planned.trip), text=WORDS)
    # Model steps consumed since admission, just before the deferred display.
    session = session_of(planned)
    assert (session.steps_reserved, session.steps_displayed) == (0, 3)
    session.steps_displayed = 8
    session.save(update_fields=["steps_displayed"])

    assert current(planned.trip) is None
    holder.refresh_from_db()
    assert (holder.position, holder.kind, holder.invalidated) == (2, "finish_interview", False)
    assert holder.refusals == [
        {"index": 0, "type": kind, "code": "cap"},
        {"index": 1, "type": "switch_funnel", "code": "already_started"},
    ]
    session = session_of(planned)
    assert session.status == "finished"
    assert (session.steps_displayed, session.extra_steps_started) == (8, 0)
    assert session.clarifications_started == 0
    assert not Invite.objects.filter(dispatch=holder).exists()


def test_deferred_backlog_switch_survives_last_root(planned):
    # Reach the last root before asking for the backlog.
    first = current(planned.trip)
    say(planned, first, option_ids=["k1_taste"])
    shown = current(planned.trip)
    say(planned, shown, asset_id=shown["photos"][0]["ref"])
    say(planned, current(planned.trip), text=WORDS)
    shown = current(planned.trip)
    assert Interaction.objects.get(pk=shown["interaction_id"]).funnel.local_id == "street"
    extraction = propose(planned, mine.action("switch_funnel", target_ref="funnel:homeward"))
    holder = dispatch_under_lock(planned, extraction)
    assert holder.funnel.local_id == "homeward"
    assert current(planned.trip)["interaction_id"] == shown["interaction_id"]

    say(planned, shown, option_ids=["st1_seen"])
    say(planned, current(planned.trip), option_ids=["st2_walked"])
    say(planned, current(planned.trip), text=WORDS)
    next_shown = current(planned.trip)
    assert next_shown is not None
    assert Interaction.objects.get(pk=next_shown["interaction_id"]).funnel_id == holder.funnel_id
    assert session_of(planned).funnels_started == 3


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("changed", ("closure", "replacement", "replan"))
def test_deferred_switch_is_revalidated(planned, targeted, monkeypatch, changed):
    first = current(planned.trip)
    extraction = propose(planned, mine.action("switch_funnel", target_ref="funnel:street"))
    holder = dispatch_under_lock(planned, extraction)
    old_root = holder.funnel
    assert not old_root.interactions.exists()
    if changed == "closure":
        change = propose(
            planned,
            mine.action("close_topic", target_ref=topic_ref(planned, "street")),
            text="A different story.",
        )
        dispatch_under_lock(planned, change)
    elif changed == "replacement":
        targeted(Gateway(branch_answer(planned)))
        change = propose(
            planned,
            branch_action(planned, replace_unstarted_funnel_ref="funnel:street"),
            text="A different story.",
        )
        dispatch_under_lock(planned, change)
    else:
        monkeypatch.setattr("travelbook.knowledge.l2.PROMPT_VERSION", "f" * 64)
        planned.group([planned.uploads])
        funnels = planned.funnels("transitions.json")
        # Regrouping left only food. The new backlog has the same local ID
        # as the obsolete target, but a valid scope and a different identity.
        replacement = visual("street", planned.aliases[TOPIC], [planned.aliases[P01]])
        new_plan = planned.plan(
            funnels["kitchen"], replacement, active=["kitchen"], backlog=["street"]
        )
        new_root = new_plan.funnels.get(local_id="street")
        assert new_root.pk != old_root.pk
        assert new_plan.backlog_order == ["street"]
        shown = current(planned.trip)
        prompt = Interaction.objects.get(pk=shown["interaction_id"])
        assert prompt.funnel_id == new_plan.funnels.get(local_id="kitchen").pk
        # Finish the new active funnel, including the boundary at which a
        # deferred switch would otherwise take the replacement backlog.
        seen = walk(planned, first_option)
        assert len(seen) == 3
        assert session_of(planned).status == "finished"
        assert not new_root.interactions.exists()
        assert current(planned.trip) is None

    if changed != "replan":
        say(planned, first, option_ids=["k1_taste"])
        shown = current(planned.trip)
        say(planned, shown, asset_id=shown["photos"][0]["ref"])
        say(planned, current(planned.trip), text=WORDS)
        if changed == "replacement":
            answer_branch(planned)
        assert current(planned.trip) is None

    holder.refresh_from_db()
    assert holder.invalidated
    assert holder.refusals == [
        {"index": 0, "type": "switch_funnel", "code": "unknown_target"},
    ]
    assert not old_root.interactions.exists()


def test_newer_deferred_switch_supersedes_older(planned):
    first = current(planned.trip)
    old = propose(planned, mine.action("switch_funnel", target_ref="funnel:homeward"))
    older = dispatch_under_lock(planned, old)
    new = propose(
        planned,
        mine.action("switch_funnel", target_ref="funnel:street"),
        text="A different story.",
    )
    newer = dispatch_under_lock(planned, new)
    older.refresh_from_db()
    assert older.invalidated
    assert older.refusals == [
        {"index": 0, "type": "switch_funnel", "code": "superseded"},
    ]

    assert current(planned.trip)["interaction_id"] == first["interaction_id"]
    walk(planned, first_option)
    assert newer.funnel.interactions.exists()
    assert not older.funnel.interactions.exists()
    assert session_of(planned).status == "finished"
