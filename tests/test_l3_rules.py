"""What the host accepts of an output of L3, from the output alone, about the
photos a variant shows, the drafts an option carries, the two orders and the
budget (``interview.l3.output_problems``), and the negative case of the
handoff that is L3's (N04).

Nothing here needs the database. Whether the references of a draft exist in
the trip -- a text draft's source, a removed photo -- is tested where the
plan is written (``tests/test_l3_plan.py``).
"""

import copy

import pytest

from tests import handoff
from tests.l1 import codes
from tests.l3 import (
    MEMORY,
    P01,
    P02,
    TOPIC,
    answer,
    case,
    cases,
    context_funnel,
    mutated,
    option,
    problems_of,
    shown,
    visual,
)
from travelbook.catalog import registry
from travelbook.interview import l3

THE = "$.funnels[0]"
FIRST = f"{THE}.steps[0].variants[0]"
SECOND = f"{THE}.steps[1].variants[0]"
THIRD = f"{THE}.steps[2].variants[0]"
SPICY = f"{SECOND}.options[0].request_drafts[0]"


def pe07() -> dict:
    return case("pe-07.json")


def third(response: dict) -> dict:
    """The variant of stage 3 of the first funnel."""
    return response["funnels"][0]["steps"][2]["variants"][0]


def spicy(response: dict) -> dict:
    """The one request draft of ``pe-07``: a pictogram citing the claim draft
    of its option."""
    return response["funnels"][0]["steps"][1]["variants"][0]["options"][0]["request_drafts"][0]


def changed(change) -> list:
    """``(path, code)`` of each problem of ``pe-07`` once ``change`` is made
    to it."""
    return codes(problems_of(mutated(change, pe07())))


def refused_of(case_id: str, number: int) -> dict:
    """The ``number``-th refused file of a case, as ``cases.json`` names it."""
    [found] = [item for item in cases() if item["id"] == case_id]
    return case(found["refused"][number]["file"])


# --- The sizes ----------------------------------------------------------------


def test_the_sizes_the_code_names_are_those_of_the_contract():
    contract = l3.schema(l3.SCHEMA)["properties"]
    funnel = contract["funnels"]["items"]["properties"]
    step = funnel["steps"]["items"]["properties"]
    variant = step["variants"]["items"]["properties"]
    option_schema = variant["options"]["items"]["properties"]
    assert l3.limits() == {
        "max_funnels": contract["funnels"]["maxItems"],
        "max_active": contract["active_order"]["maxItems"],
        "max_backlog": contract["backlog_order"]["maxItems"],
        "max_variants_per_stage": step["variants"]["maxItems"],
        "max_options_per_variant": variant["options"]["maxItems"],
        "max_guard_options": variant["guard_option_ids"]["maxItems"],
        "max_photos_per_variant": variant["photo_ids"]["maxItems"],
        "max_claim_drafts_per_option": option_schema["claim_drafts"]["maxItems"],
        "max_request_drafts_per_option": option_schema["request_drafts"]["maxItems"],
    }
    steps = funnel["steps"]
    assert (steps["minItems"], steps["maxItems"], l3.STEPS_PER_FUNNEL) == (4, 4, 4)
    assert (funnel["title"]["maxLength"], funnel["information_goal"]["maxLength"]) == (200, 500)


# --- Stage 3: real photos -----------------------------------------------------


def test_n04_a_generated_image_offered_as_a_hero_is_refused():
    """``negative_cases.json`` N04: ``photo_ids include generated image``."""
    [found] = [item for item in handoff.example("negative_cases") if item["id"] == "N04"]
    assert (found["base"], found["mutation"], found["expected"]) == (
        "l3",
        "photo_ids include generated image",
        "semantic reject",
    )
    problems = problems_of(case("n04_generated_image.json"))
    assert codes(problems) == [(f"{THIRD}.photo_ids[2]", "photo")]
    assert (
        problems[0].message
        == "asset:gen_hero is not an active photo of this trip: unknown, removed or generated"
    )


def test_an_unknown_photo_is_refused_as_a_hero():
    def ghost(response):
        third(response)["photo_ids"].__setitem__(0, "asset:ghost")

    assert changed(ghost) == [(f"{THIRD}.photo_ids[0]", "photo")]


def test_what_is_not_an_active_photo_is_refused_wherever_it_is_shown():
    def shown_elsewhere(response):
        first = response["funnels"][0]["steps"][0]["variants"][0]
        first["photo_ids"] = ["asset:gen"]

    assert changed(shown_elsewhere) == [(f"{FIRST}.photo_ids[0]", "photo")]


def test_a_photo_outside_the_topic_is_refused_inside_that_topic():
    problems = problems_of(answer([visual("street", "topic:street", [P01, P02])]))
    assert codes(problems) == [(f"{THE}.steps[2].variants[0].photo_ids[0]", "scope")]
    assert problems[0].message == f"{P01} is not a photo of topic:street"


def test_the_photos_of_the_topic_are_accepted_in_that_topic():
    assert problems_of(answer([visual("food", TOPIC, [P01, P02])])) == []


def test_a_memory_funnel_may_show_any_active_photo_of_the_trip():
    assert problems_of(answer([visual("m", MEMORY, [P01, P02])])) == []


def test_stage_3_of_kind_photo_without_a_photo_is_refused():
    def none(response):
        third(response)["photo_ids"] = []

    assert changed(none) == [(f"{THIRD}.photo_ids", "photo")]


def test_pe09_a_context_only_frame_without_real_photos_is_refused():
    """PE-09: a context-only frame is marked, and built on real photos."""
    [found] = [item for item in cases() if item["id"] == "PE-09"]
    assert (found["refused"][0]["path"], found["refused"][0]["code"]) == (
        f"{THIRD}.photo_context_only",
        "photo",
    )
    assert codes(problems_of(refused_of("PE-09", 0)))[:1] == [
        (f"{THIRD}.photo_context_only", "photo")
    ]


def test_a_context_only_frame_on_real_photos_is_accepted():
    response = pe07()
    third(response).update(photo_context_only=True)
    assert problems_of(response) == []


def test_a_context_only_flag_on_a_variant_that_asks_something_else_is_refused():
    def flagged(response):
        response["funnels"][0]["steps"][0]["variants"][0]["photo_context_only"] = True

    assert changed(flagged) == [(f"{FIRST}.photo_context_only", "photo")]


def test_a_stage_that_does_not_apply_shows_no_photo():
    def not_applicable(response):
        third(response).update(kind="not_applicable", question=None)

    assert changed(not_applicable) == [(f"{THIRD}.photo_ids", "photo")]


def test_a_stage_that_does_not_apply_is_no_context_frame():
    response = pe07()
    third(response).update(kind="not_applicable", photo_ids=[], photo_context_only=True)
    assert codes(problems_of(response)) == [(f"{THIRD}.photo_context_only", "photo")]


def test_stage_3_of_a_visual_funnel_is_of_kind_photo_or_not_applicable():
    def asking(response):
        third(response).update(kind="single", photo_ids=[])

    assert changed(asking) == [(f"{THIRD}.kind", "kind")]


def test_stage_3_of_the_trip_context_may_ask_anything():
    response = answer([context_funnel(), visual("a", TOPIC, [P01])])
    response["funnels"][0]["steps"][2]["variants"][0].update(
        kind="cue", question="Что было самым неожиданным?"
    )
    assert problems_of(response) == []


# --- Options and drafts -------------------------------------------------------


def plain(identifier: str, status: str) -> dict:
    return option(identifier, "Синтетический вариант", status)


@pytest.mark.parametrize("status", ["unknown", "not_tried", "declined", "none"])
@pytest.mark.parametrize("draft", ["claim_drafts", "request_drafts"])
def test_an_option_that_states_nothing_carries_no_draft(status, draft):
    """No forced opinion: a special option has no claim draft and no request
    draft."""

    def special(response):
        target = response["funnels"][0]["steps"][0]["variants"][0]["options"][1]
        if draft == "claim_drafts":
            kept = copy.deepcopy(target["claim_drafts"][0])
        else:
            # A request draft that cites no claim: the status is the only
            # thing wrong.
            kept = {
                "local_id": "illustration",
                "type": "V03",
                "role": "detail",
                "subject_ref": "object:cup",
                "scope_ref": TOPIC,
                "description": "Иллюстрация чашки",
                "visual_constraints": [],
                "priority": "normal",
                "payload": {
                    "subject_ref": "object:cup",
                    "reference_asset_ids": [P01],
                    "description": "Иллюстрация чашки",
                },
            }
        target["status"] = status
        target["claim_drafts"], target["request_drafts"] = [], []
        target[draft] = [kept]

    assert changed(special) == [(f"{FIRST}.options[1].{draft}", "draft")]


def test_pe07_a_draft_on_an_option_that_states_nothing_is_refused():
    [found] = [item for item in cases() if item["id"] == "PE-07"]
    assert (found["refused"][0]["path"], found["refused"][0]["code"]) == (
        f"{FIRST}.options[1].claim_drafts",
        "draft",
    )
    assert codes(problems_of(refused_of("PE-07", 0))) == [
        (f"{FIRST}.options[1].claim_drafts", "draft")
    ]


def test_an_answered_option_may_carry_a_claim_draft_and_a_request_draft():
    """The placeholder names the first claim draft of its own option."""
    assert spicy(pe07())["payload"]["claim_ref"] == "claim:option0"
    assert problems_of(pe07()) == []


def test_n11_a_request_draft_on_an_option_of_a_photo_variant_is_refused():
    """``negative_cases.json`` N11: "attach claimed favorite to hero
    selection" -- a pictogram citing a claim draft, hung on an option of the
    hero selection. A variant that shows photos asks no question: the choice
    is the photo, and nothing is drafted from an option of it."""
    i03 = copy.deepcopy(spicy(pe07()))
    i03["local_id"] = "hero_pictogram"

    def on_the_hero(response):
        hero = response["funnels"][0]["steps"][2]["variants"][0]
        hero["options"] = [
            {
                "id": "hero_extra",
                "label": "Ещё",
                "status": "answered",
                "claim_drafts": [
                    {
                        "subject_ref": TOPIC,
                        "scope_ref": TOPIC,
                        "predicate": "impression",
                        "value": "yes",
                    }
                ],
                "request_drafts": [i03],
            }
        ]

    where = f"{THIRD}.options[0].request_drafts"
    claims = f"{THIRD}.options[0].claim_drafts"
    assert changed(on_the_hero) == [(claims, "draft"), (where, "draft")]


def test_the_same_draft_is_asked_for_on_an_option_that_asks():
    """The draft of N11 on an option of a question of the same plan: asked
    for, as the example carries it."""
    assert problems_of(pe07()) == []


def test_n11_a_claim_draft_on_an_option_of_a_photo_variant_is_refused():
    """N11 is about the claim as much as the request: a claimed favorite hung
    on the hero selection states nothing that the choice of a photo does not
    state already."""

    def on_the_hero(response):
        hero = response["funnels"][0]["steps"][2]["variants"][0]
        hero["options"] = [
            {
                "id": "hero_extra",
                "label": "Ещё",
                "status": "answered",
                "claim_drafts": [
                    {
                        "subject_ref": TOPIC,
                        "scope_ref": TOPIC,
                        "predicate": "impression",
                        "value": "yes",
                    }
                ],
                "request_drafts": [],
            }
        ]

    where = f"{THIRD}.options[0].claim_drafts"
    assert changed(on_the_hero) == [(where, "draft")]


def test_the_second_claim_draft_of_an_option_is_named_by_its_index():
    response = pe07()
    spicy(response)["payload"]["claim_ref"] = "claim:option1"
    assert changed(lambda r: None) == []  # the answer as it is passes
    problems = problems_of(response)
    assert codes(problems) == [(f"{SPICY}.payload.claim_ref", "placeholder")]
    response["funnels"][0]["steps"][1]["variants"][0]["options"][0]["claim_drafts"].append(
        {"subject_ref": TOPIC, "scope_ref": TOPIC, "predicate": "scale", "value": 3}
    )
    assert problems_of(response) == []


@pytest.mark.parametrize("index", [1, 9, 999_999], ids=["one too far", "nowhere", "the last"])
def test_a_placeholder_that_names_no_claim_draft_of_the_same_option_is_refused(index):
    def nowhere(response):
        spicy(response)["payload"]["claim_ref"] = f"claim:option{index}"

    assert changed(nowhere) == [(f"{SPICY}.payload.claim_ref", "placeholder")]


def test_a_placeholder_of_another_option_does_not_count():
    """An option without a claim draft has nothing a placeholder can name,
    even when its neighbour has one."""

    def neighbour(response):
        options = response["funnels"][0]["steps"][1]["variants"][0]["options"]
        options[1]["status"] = "answered"
        options[1]["request_drafts"] = [copy.deepcopy(options[0]["request_drafts"][0])]
        options[1]["request_drafts"][0]["local_id"] = "copied"

    where = f"{SECOND}.options[1].request_drafts[0].payload.claim_ref"
    assert changed(neighbour) == [(where, "placeholder")]


def test_a_placeholder_in_the_subject_of_a_payload_is_ranged_too():
    """The placeholder is ranged wherever in the payload it is written, not
    only in the members that name a claim: the subject of a visual draft
    written as one is refused, though the contract admits the syntax."""
    v03 = {
        "local_id": "illustration",
        "type": "V03",
        "role": "detail",
        "subject_ref": TOPIC,
        "scope_ref": TOPIC,
        "description": "Иллюстрация чашки",
        "visual_constraints": [],
        "priority": "normal",
        "payload": {
            "subject_ref": "claim:option7",
            "reference_asset_ids": [P01],
            "description": "Иллюстрация чашки",
        },
    }

    def seventh(response):
        response["funnels"][0]["steps"][0]["variants"][0]["options"][0]["request_drafts"] = [v03]

    where = f"{FIRST}.options[0].request_drafts[0].payload.subject_ref"
    assert changed(seventh) == [(where, "placeholder")]


def test_a_placeholder_in_the_subject_of_the_draft_is_ranged_too():
    """The subject of the draft itself, not only the members of its payload:
    a subject written as the placeholder of another option is refused, and a
    stored draft carries no claim out of range."""

    def seventh(response):
        spicy(response)["subject_ref"] = "claim:option7"

    assert changed(seventh) == [(f"{SPICY}.subject_ref", "placeholder")]


def test_a_placeholder_outside_a_request_draft_is_refused():
    def elsewhere(response):
        draft = response["funnels"][0]["steps"][1]["variants"][0]["options"][0]["claim_drafts"][0]
        draft["subject_ref"] = "claim:option0"

    where = f"{SECOND}.options[0].claim_drafts[0].subject_ref"
    assert changed(elsewhere) == [(where, "placeholder")]


def test_a_request_draft_for_a_type_the_call_may_not_draft_for_is_refused():
    def other_type(response):
        spicy(response)["type"] = "V06"

    assert changed(other_type)[:1] == [(f"{SPICY}.type", "type")]


def test_a_long_type_is_named_bounded_in_the_problem():
    """The name of a model-written type is bounded in a problem message: a
    500-character ``type`` gives at most 80 characters of it, then the
    length -- a problem message is kept for the trip, and nothing of the
    model's is unbounded there."""
    named = repr("X" * 500)

    def long_type(response):
        spicy(response)["type"] = "X" * 500

    problems = problems_of(mutated(long_type, pe07()))
    # The contract refuses the length of the value as such; the rule's
    # problem is the one that names the type, and its message is the bounded
    # one.
    [found] = [item for item in problems if (item.path, item.code) == (f"{SPICY}.type", "type")]
    # The name the problem carries: the first 80 characters of it, then the
    # length -- never the 500 whole.
    assert "X" * 500 not in found.message
    assert found.message.split(" is not a component type", 1)[0] == (
        f"{named[:80]}… ({len(named)} characters)"
    )


def test_a_request_draft_under_a_role_its_type_does_not_have_is_refused():
    def other_role(response):
        spicy(response)["role"] = "hero"

    assert changed(other_role) == [(f"{SPICY}.role", "role")]


def test_a_payload_that_fails_the_payload_contract_is_refused():
    def broken(response):
        spicy(response)["payload"].pop("icon_key")

    assert changed(broken) == [(f"{SPICY}.payload", "missing_field")]


def test_a_text_draft_cites_existing_evidence_only():
    t05 = {
        "local_id": "comment",
        "type": "T05",
        "role": "impression",
        "subject_ref": TOPIC,
        "scope_ref": TOPIC,
        "description": "Личный комментарий",
        "visual_constraints": [],
        "priority": "normal",
        "payload": {"text": "Слишком остро", "source_refs": ["claim:option0"]},
    }

    def text(response):
        response["funnels"][0]["steps"][1]["variants"][0]["options"][0]["request_drafts"].append(
            t05
        )

    where = f"{SECOND}.options[0].request_drafts[1].payload.source_refs[0]"
    assert changed(text) == [(where, "source")]


def test_a_claim_draft_is_checked_as_a_value_the_trip_can_store():
    def control(response):
        draft = response["funnels"][0]["steps"][0]["variants"][0]["options"][0]["claim_drafts"][0]
        draft["predicate"] = "impression\u0007"

    assert changed(control) == [(f"{FIRST}.options[0].claim_drafts[0].predicate", "text")]


def test_the_types_a_plan_may_draft_for_are_ones_the_registry_knows():
    assert all(registry.get(component_type) is not None for component_type in l3.OFFERED_TYPES)
    # The host makes the hero request from the photo a person chooses, and
    # code measures the palette from the photo.
    assert "V01" not in l3.OFFERED_TYPES
    assert "I06" not in l3.OFFERED_TYPES


# --- The orders ---------------------------------------------------------------


def test_a_funnel_in_neither_order_is_refused():
    response = answer([visual("a", TOPIC, [P01]), visual("b", TOPIC, [P02])], active=["a"])
    assert codes(problems_of(response)) == [("$.funnels[1].local_id", "order")]


def test_a_funnel_in_both_orders_is_refused_as_listed_twice():
    response = answer([visual("a", TOPIC, [P01])], active=["a"], backlog=["a"])
    assert codes(problems_of(response)) == [("$.backlog_order[0]", "duplicate")]


def test_a_funnel_listed_twice_in_one_order_is_refused():
    """Said twice: once by the rule of the references (the same reference is
    not listed twice), once by the rule of the orders."""
    response = answer([visual("a", TOPIC, [P01])], active=["a", "a"])
    assert codes(problems_of(response)) == [("$.active_order[1]", "duplicate")] * 2


def test_an_order_naming_a_funnel_the_answer_does_not_hold_is_refused():
    response = answer([visual("a", TOPIC, [P01])], active=["a", "ghost"])
    assert codes(problems_of(response)) == [("$.active_order[1]", "ref")]


def test_the_trip_context_stands_in_no_order():
    response = answer([context_funnel(), visual("a", TOPIC, [P01])])
    response["active_order"].append("funnel:trip_context")
    assert codes(problems_of(response)) == [("$.active_order[1]", "ref")]


def test_an_answer_without_a_displayed_funnel_is_refused():
    """An interview that would ask nothing is not a plan: the empty answer,
    and one that holds only the trip context, are refused with one fixed
    code."""
    assert codes(problems_of(answer([]))) == [("$.funnels", "empty_plan")]
    assert codes(problems_of(answer([context_funnel()]))) == [("$.funnels", "empty_plan")]


# --- The budget ---------------------------------------------------------------


def many(total: int, *, backlog: bool = False) -> dict:
    """``total`` visual funnels on the two photos of the example: all in the
    active order, or all in the backlog."""
    listed = [visual(f"f{number:02d}", TOPIC, [P01, P02]) for number in range(total)]
    names = [funnel["local_id"] for funnel in listed]
    return answer(listed, active=[] if backlog else names, backlog=names if backlog else [])


def test_ten_visual_funnels_are_active_when_the_plan_may_hold_ten():
    assert problems_of(many(10), shown(budget=l3.Budget(40, max_initial_funnels=10))) == []


def test_the_default_plan_admits_eight_active_funnels():
    """spec/00: the base plan holds at most 8 funnels active by default; the
    rest of the steps does not raise the count."""
    assert problems_of(many(8)) == []
    assert codes(problems_of(many(9))) == [("$.active_order", "too_many_funnels")]
    assert codes(problems_of(many(10))) == [("$.active_order", "too_many_funnels")]


def test_eleven_active_funnels_are_refused_and_neither_cut_nor_reordered():
    """The backlog may hold more than the budget admits; the active list may
    not. The model orders; the code refuses a list that does not fit, and
    names both the count and the steps when both are over."""
    response = many(11)
    before = copy.deepcopy(response)
    problems = problems_of(response, shown(budget=l3.Budget(40, max_initial_funnels=11)))
    assert codes(problems) == [
        ("$.active_order", "too_many_funnels"),
        ("$.active_order", "budget_exceeded"),
    ]
    assert (
        problems[1].message
        == "the active list reserves 44 steps (11 funnels of 4) and 40 of 40 remain"
    )
    # Refused as it is: nothing is cut and nothing is put in another order.
    assert response == before
    assert (len(response["active_order"]), response["backlog_order"]) == (11, [])


def test_after_four_steps_were_spent_nine_funnels_are_the_most():
    spent = l3.Budget(40, 4, max_initial_funnels=12)
    assert (spent.remaining, spent.max_active_funnels) == (36, 9)
    assert problems_of(many(9), shown(budget=spent)) == []
    assert codes(problems_of(many(10), shown(budget=spent))) == [
        ("$.active_order", "too_many_funnels"),
        ("$.active_order", "budget_exceeded"),
    ]


def test_max_initial_funnels_cap_the_active_list_within_the_steps():
    """The count is the lesser of what the steps admit and what the plan may
    hold: after four steps, 36 of them, the default plan still holds 8."""
    spent = l3.Budget(40, 4)
    assert (spent.remaining, spent.max_active_funnels) == (36, 8)
    assert problems_of(many(8), shown(budget=spent)) == []
    assert codes(problems_of(many(9), shown(budget=spent))) == [
        ("$.active_order", "too_many_funnels")
    ]


def test_the_same_funnels_may_all_sit_in_the_backlog():
    response = many(11, backlog=True)
    assert problems_of(response, shown(budget=l3.Budget(40))) == []
    assert len(response["backlog_order"]) == 11


def test_the_trip_context_costs_the_steps_of_a_funnel():
    """The trip context stands in no order, and it is not free either: up to
    4 steps of the same global budget (spec/00)."""
    response = answer([context_funnel(), *many(10)["funnels"]])
    admitted = shown(budget=l3.Budget(40, max_initial_funnels=10))
    problems = problems_of(response, admitted)
    assert codes(problems) == [("$.active_order", "budget_exceeded")]
    assert problems[0].message == (
        "the active list and the trip context reserve 44 steps "
        "(10 funnels and the trip context, 4 steps each) and 40 of 40 remain"
    )
    # Nine funnels and the trip context fill the forty steps exactly.
    nine = answer([context_funnel(), *many(9)["funnels"]])
    assert problems_of(nine, admitted) == []
    # By default the plan holds 8 funnels active: ten do not fit either way.
    assert codes(problems_of(response)) == [
        ("$.active_order", "too_many_funnels"),
        ("$.active_order", "budget_exceeded"),
    ]


def test_a_budget_that_is_spent_wholly_admits_no_active_funnel():
    spent = l3.Budget(40, 40)
    assert codes(problems_of(many(1), shown(budget=spent))) == [
        ("$.active_order", "too_many_funnels"),
        ("$.active_order", "budget_exceeded"),
    ]
    assert problems_of(many(3, backlog=True), shown(budget=spent)) == []


def test_the_budget_the_model_is_told_is_the_one_that_is_checked():
    assert l3.Budget(40).data() == {
        "max_system_steps": 40,
        "spent_steps": 0,
        "remaining_steps": 40,
        "steps_per_funnel": 4,
        "max_initial_funnels": 8,
        "max_active_funnels": 8,
        "trip_context": False,
    }
    assert l3.Budget(40, 4, 10).data()["max_active_funnels"] == 9
    assert l3.Budget(40, 4).data()["remaining_steps"] == 36
    assert l3.DEFAULT_MAX_SYSTEM_STEPS == 40
    assert l3.DEFAULT_MAX_INITIAL_FUNNELS == 8


def test_the_number_told_is_the_number_admitted():
    """The budget counts the trip context the call plans: the plan of the
    whole trip carries it, so it admits one funnel fewer within the same
    steps; a call about a branch plans none and admits what the steps hold.
    The number the model is told is the number the host admits, whatever it
    answers."""
    whole = l3.Budget(40, max_initial_funnels=10, trip_context=True)
    assert (whole.remaining, whole.max_active_funnels) == (40, 9)
    branch = l3.Budget(40, max_initial_funnels=10)
    assert (branch.remaining, branch.max_active_funnels) == (40, 10)
    # Nine funnels and the trip context fill the forty steps exactly; ten
    # funnels without one do too.
    assert problems_of(many(9), shown(budget=whole)) == []
    assert problems_of(many(10), shown(budget=branch)) == []
    assert codes(problems_of(many(10), shown(budget=whole)))[0] == (
        "$.active_order",
        "too_many_funnels",
    )
    # The cap of the plan binds before the steps do.
    assert l3.Budget(40, trip_context=True).max_active_funnels == 8
    assert l3.Budget(4, trip_context=True).max_active_funnels == 0


@pytest.mark.parametrize(
    "given",
    [(0,), (40, 41), (True,), (-1,), (40, -1), (40, True), (40, 0, 0)],
    ids=[
        "no steps at all",
        "more spent than held",
        "a flag",
        "negative",
        "spent negative",
        "a flag spent",
        "no funnels",
    ],
)
def test_a_budget_refuses_what_is_no_whole_number_of_steps(given):
    with pytest.raises(ValueError):
        l3.Budget(*given)


def test_plain_options_are_only_a_helper():
    """The helper builds what the schema accepts for each special status."""
    for status in ("unknown", "not_tried", "declined", "none"):
        built = plain("x", status)
        assert (built["status"], built["claim_drafts"], built["request_drafts"]) == (status, [], [])
    assert plain("x", "answered")["claim_drafts"]
