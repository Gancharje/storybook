"""What the host accepts of an output of L3, from the output alone
(``interview.l3.output_problems``): the contract of the project first, then
what code can prove of the stages, the IDs, the scopes and the guards, and
the cases of ``evals/prompt_cases.json`` that are L3's, as offline fixtures
(PE-07 to PE-09). The photos, the drafts, the orders and the budget are
``tests/test_l3_rules.py``.

Nothing here needs the database. Whether the references of a draft exist in
the trip, and whether the plan may be written, is tested where it is written
(``tests/test_l3_plan.py``). What no validator can judge -- the meaning of a
question, the grounding of a cue -- is not judged here at all.
"""

import copy
import json
import uuid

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
    mutated,
    not_applicable,
    option,
    problems_of,
    shown,
    source,
    visual,
)
from travelbook.contracts.parsing import DEFAULT_LIMIT, NotAnObject, parse_output
from travelbook.contracts.problems import Problem
from travelbook.core.refs import TRIP_CONTEXT
from travelbook.interview import l3

THE = "$.funnels[0]"
FIRST = f"{THE}.steps[0].variants[0]"
SECOND = f"{THE}.steps[1].variants[0]"
SPICY = f"{SECOND}.options[0].request_drafts[0]"


def pe07() -> dict:
    return case("pe-07.json")


def first(response: dict) -> dict:
    """The first variant of the first stage of the first funnel."""
    return response["funnels"][0]["steps"][0]["variants"][0]


def spicy(response: dict) -> dict:
    """The one request draft of ``pe-07``: a pictogram citing the claim draft
    of its option."""
    return response["funnels"][0]["steps"][1]["variants"][0]["options"][0]["request_drafts"][0]


def changed(change, base: dict | None = None) -> list:
    """``(path, code)`` of each problem of ``base`` once ``change`` is made to
    it (``pe-07`` by default)."""
    return codes(problems_of(mutated(change, pe07() if base is None else base)))


# --- The contract ------------------------------------------------------------


def test_the_example_of_the_handoff_passes_for_its_trip():
    response = handoff.example("l3")
    assert problems_of(response) == []
    assert list(l3.validator(shown())(response)) == []


def test_the_cases_of_the_handoff_are_the_three_that_are_l3s():
    assert [(found["id"], found["split"]) for found in cases()] == [
        ("PE-07", "dev"),
        ("PE-08", "dev"),
        ("PE-09", "holdout"),
    ]


@pytest.mark.parametrize("name", ["pe-07.json", "pe-08.json", "context.json"])
def test_a_funnel_of_four_stages_with_guards_and_drafts_is_accepted(name):
    """PE-07 and PE-08: four stages, stage 3 a real hero, guarded variants
    after earlier options, a claim and a request draft inside their option."""
    response = case(name)
    assert problems_of(response) == []
    for funnel in response["funnels"]:
        assert [step["stage"] for step in funnel["steps"]] == [1, 2, 3, 4]
        if funnel["scope_kind"] != "trip":
            hero = funnel["steps"][2]["variants"][0]
            assert (hero["photo_ids"], hero["kind"]) == ([P01, P02], "photo")
    if name == "pe-08.json":
        guards = [
            variant["guard_option_ids"]
            for variant in response["funnels"][0]["steps"][1]["variants"]
        ]
        assert guards == [[], ["s1_ate"], ["s1_walked"]]
    if name == "context.json":
        # The trip context is stored, and stands in no order.
        assert (response["active_order"], response["backlog_order"]) == (["funnel:f01"], [])


def test_a_memory_without_a_photo_is_accepted_when_it_does_not_apply_at_stage_3():
    """PE-09: stage 3 ``not_applicable``; a declined option states nothing."""
    response = case("pe-09.json")
    assert problems_of(response) == []
    hero = response["funnels"][0]["steps"][2]["variants"][0]
    assert (hero["kind"], hero["photo_ids"], hero["next_stage"]) == ("not_applicable", [], 4)


def test_a_memory_the_trip_does_not_hold_is_not_accepted():
    """The scope is checked against what the trip holds -- and so is every
    draft that names it: a memory the call was not sent is nothing its
    drafts may cite."""
    found = l3.output_problems(case("pe-09.json"), shown=shown(memories=()))
    assert codes(found)[0] == (f"{THE}.scope_ref", "ref")
    assert found[0].message == "memory:m01 is not a memory of this trip"
    assert all(code == "ref" for _path, code in codes(found))


@pytest.mark.parametrize("output", [["not", "an", "object"], None, "text", 7, []])
def test_an_output_that_is_not_one_object_is_refused_before_anything_else(output):
    assert problems_of(output) == [Problem("$", "not_json", "The output is not one JSON object.")]


CUT = '{"funnels": [{"local_id": "f01", "title": "Вку'.encode()  # cut by a token limit
TWO = b'{"funnels": [], "active_order": [], "backlog_order": []} {"funnels": []}'
TWICE = b'{"funnels": [], "funnels": [], "active_order": [], "backlog_order": []}'
NOT_A_NUMBER = b'{"funnels": [], "active_order": [NaN], "backlog_order": []}'
BOM = b'\xef\xbb\xbf{"funnels": [], "active_order": [], "backlog_order": []}'


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (CUT, "not_json"),
        (TWO, "not_json"),
        (TWICE, "duplicate_key"),
        (NOT_A_NUMBER, "not_json"),
        (BOM, "not_json"),
    ],
    ids=["cut", "two objects", "a key twice", "not a number", "a byte-order mark"],
)
def test_a_cut_or_doubled_answer_never_reaches_a_validator(data, code):
    """A truncated answer, two objects after each other and a key written
    twice are not one JSON object: refused, and nothing of them is used."""
    with pytest.raises(NotAnObject):
        parse_output(data)
    problems = l3.response_problems(data, shown=shown())
    assert [(problem.path, problem.code) for problem in problems] == [("$", code)]


def test_an_answer_too_large_to_be_whole_is_refused_by_its_size():
    data = json.dumps(answer([])).encode() + b" " * DEFAULT_LIMIT
    problems = l3.response_problems(data, shown=shown())
    assert [(problem.path, problem.code) for problem in problems] == [("$", "too_large")]


def test_the_reader_refuses_what_is_not_bytes_or_text():
    with pytest.raises(TypeError):
        parse_output({"funnels": []})


@pytest.mark.parametrize(
    "where",
    [
        lambda r: r.__setitem__("extra", 1),
        lambda r: r["funnels"][0].__setitem__("extra", 1),
        lambda r: r["funnels"][0]["steps"][0].__setitem__("extra", 1),
        lambda r: first(r).__setitem__("extra", 1),
        lambda r: first(r)["options"][0].__setitem__("extra", 1),
        lambda r: first(r)["options"][0]["claim_drafts"][0].__setitem__("extra", 1),
        lambda r: r["funnels"][0]["steps"][1]["variants"][0]["options"][0]["request_drafts"][
            0
        ].__setitem__("extra", 1),
        lambda r: spicy(r)["payload"].__setitem__("extra", 1),
    ],
    ids=[
        "answer",
        "funnel",
        "step",
        "variant",
        "option",
        "claim draft",
        "request draft",
        "payload",
    ],
)
def test_a_key_the_contract_does_not_name_is_refused(where):
    """Strict: no extra key anywhere, down to the payload of a draft."""
    found = changed(where)
    assert found == [(found[0][0], "unknown_field")]
    assert found[0][0].endswith(".extra")


def test_a_member_the_contract_needs_is_refused():
    assert changed(lambda r: first(r).pop("kind")) == [(FIRST, "missing_field")]
    assert changed(lambda r: first(r).__setitem__("kind", "essay")) == [(f"{FIRST}.kind", "value")]


# --- Four stages, each once ---------------------------------------------------


def test_three_steps_are_refused_and_the_fourth_is_named_missing():
    problems = problems_of(mutated(lambda r: r["funnels"][0]["steps"].pop()))
    assert codes(problems) == [(f"{THE}.steps", "length"), (f"{THE}.steps", "stage")]
    assert problems[1].message == "stage 4 is missing: a funnel has the stages 1 to 4, each once"


def test_five_steps_are_refused_and_the_one_given_twice_is_named():
    def fifth(response):
        response["funnels"][0]["steps"].append(copy.deepcopy(response["funnels"][0]["steps"][-1]))

    problems = problems_of(mutated(fifth))
    assert codes(problems) == [(f"{THE}.steps", "length"), (f"{THE}.steps[4].stage", "stage")]
    assert problems[1].message == (
        "stage 4 is given twice: each of the stages 1 to 4 is given once"
    )


def test_a_stage_given_twice_leaves_another_one_missing():
    problems = problems_of(mutated(lambda r: r["funnels"][0]["steps"][2].__setitem__("stage", 2)))
    assert codes(problems) == [(f"{THE}.steps[2].stage", "stage"), (f"{THE}.steps", "stage")]
    assert problems[1].message == "stage 3 is missing: a funnel has the stages 1 to 4, each once"


def test_the_stages_need_not_come_in_order():
    assert problems_of(mutated(lambda r: r["funnels"][0]["steps"].reverse())) == []


# --- IDs ----------------------------------------------------------------------


def test_a_local_id_used_twice_is_refused():
    def twice(response):
        second = copy.deepcopy(response["funnels"][0])
        second["local_id"] = "f01"
        response["funnels"].append(second)

    assert ("$.funnels[1].local_id", "duplicate_local_id") in changed(twice)


def test_the_local_id_of_the_reserved_scope_names_no_funnel():
    assert changed(lambda r: r["funnels"][0].__setitem__("local_id", "trip_context"))[:1] == [
        (f"{THE}.local_id", "reserved_local_id")
    ]


def test_a_local_id_that_reads_as_another_spelling_is_refused():
    """A funnel id written as a UUID in the upper-case, unhyphenated spelling
    reads as another string: the orders could not name the funnel and its
    row under one spelling. Refused whatever the order writes -- the same
    spelling, which found nothing, or the canonical one, which would have
    been stored under another name than the order gives."""
    shouted = "F" * 32
    canonical = str(uuid.UUID(shouted))
    assert canonical != shouted
    same = answer([visual(shouted, TOPIC, [P01])], active=[shouted])
    assert ("$.funnels[0].local_id", "local_id") in codes(problems_of(same))
    other = answer([visual(shouted, TOPIC, [P01])], active=[canonical])
    # The order is refused with the funnel: it names no funnel of the answer
    # under the id the funnel was given.
    found = codes(problems_of(other))
    assert found[0] == ("$.funnels[0].local_id", "local_id")
    assert ("$.active_order[0]", "ref") in found


def test_a_variant_id_used_twice_in_one_funnel_is_refused():
    def twice(response):
        second = copy.deepcopy(response["funnels"][0]["steps"][1]["variants"][0])
        second["id"] = "s1"
        response["funnels"][0]["steps"][1]["variants"].append(second)

    assert (f"{THE}.steps[1].variants[1].id", "duplicate_variant_id") in changed(twice)


def test_the_same_variant_id_in_two_funnels_is_not_a_duplicate():
    response = answer([visual("a", TOPIC, [P01]), visual("b", TOPIC, [P02])])
    for funnel in response["funnels"]:
        funnel["steps"][0]["variants"][0]["id"] = "same"
    assert problems_of(response) == []


def test_an_option_id_used_twice_in_one_funnel_is_refused():
    def twice(response):
        response["funnels"][0]["steps"][1]["variants"][0]["options"][1]["id"] = "s1_taste"

    assert (f"{SECOND}.options[1].id", "duplicate_option_id") in changed(twice)


def test_the_same_option_id_in_two_funnels_is_not_a_duplicate():
    assert problems_of(answer([visual("a", TOPIC, [P01]), visual("b", TOPIC, [P02])])) == []


# --- The scope ----------------------------------------------------------------


def test_an_unknown_topic_is_refused():
    problems = problems_of(
        mutated(lambda r: r["funnels"][0].__setitem__("scope_ref", "topic:ghost"))
    )
    assert codes(problems) == [(f"{THE}.scope_ref", "ref")]
    assert problems[0].message == "topic:ghost is not a topic in force"


def test_an_unknown_memory_is_refused():
    def elsewhere(response):
        response["funnels"][0].update(scope_kind="memory", scope_ref="memory:ghost")

    problems = problems_of(mutated(elsewhere))
    assert codes(problems) == [(f"{THE}.scope_ref", "ref")]
    assert problems[0].message == "memory:ghost is not a memory of this trip"


def test_a_funnel_scope_is_not_accepted_from_an_initial_plan():
    """The only scope of kind ``funnel`` is the reserved trip context; a
    branch that hangs on another funnel comes with PR-14."""

    def other(response):
        response["funnels"][0].update(scope_kind="trip", scope_ref="funnel:f01")

    def mixed(response):
        response["funnels"][0].update(scope_kind="topic", scope_ref=str(TRIP_CONTEXT))

    assert (f"{THE}.scope_ref", "scope") in changed(other)
    assert (f"{THE}.scope_ref", "scope") in changed(mixed)


def test_the_trip_context_is_planned_once_and_only_by_the_plan_of_the_whole_trip():
    context = copy.deepcopy(case("context.json")["funnels"][0])

    def twice(response):
        again = copy.deepcopy(context)
        again["local_id"] = "again"
        response["funnels"].extend([context, again])

    assert ("$.funnels[2].scope_ref", "duplicate_scope") in changed(twice)

    once = mutated(lambda r: r["funnels"].append(copy.deepcopy(context)), pe07())
    branch = l3.shown_of(
        source(scope=l3.Scope.of("memory", MEMORY)).context(), assets=[P01, P02], memories=[MEMORY]
    )
    assert ("$.funnels[1].scope_kind", "scope") in codes(l3.output_problems(once, shown=branch))


# --- Guards and transitions ---------------------------------------------------


def refused_of(case_id: str, number: int) -> dict:
    """The ``number``-th refused file of a case, as ``cases.json`` names it."""
    [found] = [item for item in cases() if item["id"] == case_id]
    return case(found["refused"][number]["file"])


def test_pe08_a_guard_on_the_same_stage_is_refused():
    """PE-08: a variant of stage 2 guards on an option of stage 2."""
    [found] = [item for item in cases() if item["id"] == "PE-08"]
    assert (found["refused"][0]["path"], found["refused"][0]["code"]) == (
        f"{THE}.steps[1].variants[1].guard_option_ids[0]",
        "guard",
    )
    assert codes(problems_of(refused_of("PE-08", 0))) == [
        (f"{THE}.steps[1].variants[1].guard_option_ids[0]", "guard")
    ]


def test_a_guard_on_a_later_stage_is_refused():
    def later(response):
        response["funnels"][0]["steps"][3]["variants"][0]["options"] = [
            option("s4_more", "Ещё", "none")
        ]
        guarded = copy.deepcopy(response["funnels"][0]["steps"][1]["variants"][0])
        guarded.update(id="s2_late", guard_option_ids=["s4_more"])
        response["funnels"][0]["steps"][1]["variants"].append(guarded)

    assert (f"{THE}.steps[1].variants[1].guard_option_ids[0]", "guard") in changed(later)


def test_a_guard_on_an_option_nobody_declared_is_refused():
    response = answer([visual("a", TOPIC, [P01])])
    response["funnels"][0]["steps"][2]["variants"].append(
        {**not_applicable("a_none"), "guard_option_ids": ["a_nope"]}
    )
    assert codes(problems_of(response)) == [
        (f"{THE}.steps[2].variants[1].guard_option_ids[0]", "guard")
    ]


def test_a_guard_may_name_several_options_and_needs_all_of_them():
    response = answer([visual("a", TOPIC, [P01])])
    response["funnels"][0]["steps"][2]["variants"].append(
        {**not_applicable("a_none"), "guard_option_ids": ["a_yes", "a_detail"]}
    )
    assert problems_of(response) == []


def test_a_guard_does_not_accept_the_same_option_twice():
    response = answer([visual("a", TOPIC, [P01])])
    response["funnels"][0]["steps"][2]["variants"].append(
        {**not_applicable("a_none"), "guard_option_ids": ["a_yes", "a_yes"]}
    )
    assert codes(problems_of(response)) == [
        (f"{THE}.steps[2].variants[1].guard_option_ids[1]", "guard")
    ]


def test_two_default_variants_in_one_stage_are_refused():
    def twice(response):
        second = copy.deepcopy(response["funnels"][0]["steps"][1]["variants"][0])
        second["id"] = "s2_again"
        response["funnels"][0]["steps"][1]["variants"].append(second)

    assert (f"{THE}.steps[1].variants[1]", "default_twice") in changed(twice)


def test_a_stage_without_a_default_variant_is_refused():
    def guarded(response):
        response["funnels"][0]["steps"][1]["variants"][0].update(guard_option_ids=["s1_taste"])

    assert (f"{THE}.steps[1].variants", "default_missing") in changed(guarded)


def test_pe08_two_variants_with_one_guard_set_are_refused():
    """PE-08: ambiguity is refused; the code picks no priority."""
    [found] = [item for item in cases() if item["id"] == "PE-08"]
    assert (found["refused"][1]["path"], found["refused"][1]["code"]) == (
        f"{THE}.steps[1].variants[2].guard_option_ids",
        "ambiguous_guard",
    )
    assert codes(problems_of(refused_of("PE-08", 1))) == [
        (f"{THE}.steps[1].variants[2].guard_option_ids", "ambiguous_guard")
    ]


def test_two_variants_whose_guards_overlap_without_being_equal_are_accepted():
    """The first full match wins (spec/01: a priority is allowed, an ambiguity
    is not)."""
    response = answer([visual("a", TOPIC, [P01])])
    both = copy.deepcopy(response["funnels"][0]["steps"][2]["variants"][0])
    both.update(id="a_s3_late", guard_option_ids=["a_yes", "a_detail"])
    response["funnels"][0]["steps"][2]["variants"].append(both)
    assert problems_of(response) == []


def test_next_stage_back_is_refused():
    def back(response):
        response["funnels"][0]["steps"][2]["variants"][0].__setitem__("next_stage", 2)

    assert changed(back) == [(f"{THE}.steps[2].variants[0].next_stage", "next_stage")]


@pytest.mark.parametrize("back", [4, 2], ids=["itself", "a loop through stage 2"])
def test_no_loop_and_no_step_back_at_the_last_stage(back):
    def loop(response):
        response["funnels"][0]["steps"][3]["variants"][0].__setitem__("next_stage", back)

    assert changed(loop) == [(f"{THE}.steps[3].variants[0].next_stage", "next_stage")]


def test_a_stage_may_be_skipped_and_the_funnel_may_end_early():
    for following in (4, None):

        def skip(response, following=following):
            response["funnels"][0]["steps"][0]["variants"][0].__setitem__("next_stage", following)

        assert changed(skip) == []


def test_n03_a_next_stage_below_two_is_refused_by_the_contract():
    """N03, the half the schema takes (PR-03): ``stage 2 next_stage=1``. The
    rule of the role says the same for any step back."""
    [found] = [item for item in handoff.example("negative_cases") if item["id"] == "N03"]
    assert (found["base"], found["mutation"], found["expected"]) == (
        "l3",
        "stage 2 next_stage=1",
        "schema reject",
    )

    def back(response):
        response["funnels"][0]["steps"][1]["variants"][0].__setitem__("next_stage", 1)

    assert changed(back) == [
        (f"{THE}.steps[1].variants[0].next_stage", "value"),
        (f"{THE}.steps[1].variants[0].next_stage", "next_stage"),
    ]
