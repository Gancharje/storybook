"""What the interview reads from a plan (``interview.planning``): the shape of
the variants of one stage of a funnel, and the pure evaluation that picks the
variant a person is asked -- the default when nothing matches, the first
variant whose guard is fully satisfied by what the person chose before.

The plan is made from the synthetic fixtures (``tests.l3``). No model is
called.
"""

import uuid

import pytest

from tests.l1 import Photos, codes
from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.l3 import TOPIC, Grouped, answer, counts, not_applicable, visual
from tests.l3 import models_in_settings as models_in_settings
from travelbook.core.errors import CONFLICT, ApiError
from travelbook.interview import planning
from travelbook.interview.models import QuestionVariant

# The fixtures of these tests pay the stand-in calls of L2 through the real
# job's path, and the handler refuses a paid call inside a transaction: the
# tests run outside one, as the tests of L1 and L2 do.
pytestmark = [pytest.mark.django_db, runs_the_handler]

VARIANT = {
    "id",
    "guard_option_ids",
    "kind",
    "question",
    "options",
    "photo_ids",
    "photo_context_only",
    "next_stage",
}
OPTION = {"id", "label", "status", "claim_drafts", "request_drafts"}


@pytest.fixture
def photos(monkeypatch):
    """The active photos of the test, and the stand-in for the assets service."""
    book = Photos()
    book.install(monkeypatch)
    return book


@pytest.fixture
def book(world, trip, photos) -> Grouped:
    return Grouped(world, trip, photos)


def applied(book, response):
    """``planning.apply`` under the versions in force, with one call."""
    versions = book.versions()
    return planning.apply(
        book.trip,
        response,
        model_call_ids=[uuid.uuid4()],
        model_id=versions.model_id,
        prompt_version=versions.prompt_version,
        config_version=versions.config_version,
    )


@pytest.fixture
def guarded(book):
    """The funnel of ``pe-08``: at stage 2 a default question, and one variant
    for each thing the person may have done at stage 1."""
    response = answer([book.fixtured("pe-08.json")["funnels"][0]])
    return book, applied(book, response).plan.funnels.get(local_id="f01")


# --- The shape PR-11 reads ----------------------------------------------------


def test_the_variants_of_a_stage_are_given_in_the_shape_the_interview_reads(guarded):
    _book, funnel = guarded

    data = planning.stage_data(funnel, 2)

    assert [variant["id"] for variant in data] == ["s2", "s2_ate", "s2_walked"]
    for variant in data:
        assert set(variant) == VARIANT
        for option in variant["options"]:
            assert set(option) == OPTION
    assert data[1] == {
        "id": "s2_ate",
        "guard_option_ids": ["s1_ate"],
        "kind": "single",
        "question": "Какое блюдо было самым запоминающимся?",
        "options": [
            {
                "id": "s2_dish",
                "label": "Блюдо",
                "status": "answered",
                "claim_drafts": [
                    {
                        "subject_ref": funnel.scope_ref,
                        "scope_ref": funnel.scope_ref,
                        "predicate": "favorite_dish",
                        "value": "yes",
                    }
                ],
                "request_drafts": [],
            }
        ],
        "photo_ids": [],
        "photo_context_only": False,
        "next_stage": 3,
    }


def test_a_variant_without_a_question_reads_none_and_the_drafts_stay_inside(guarded):
    book, funnel = guarded
    hero = planning.stage_data(funnel, 3)[0]
    assert (hero["kind"], hero["photo_ids"], hero["options"]) == (
        "photo",
        [book.aliases["asset:p01"], book.aliases["asset:p02"]],
        [],
    )
    assert (hero["next_stage"], planning.stage_data(funnel, 4)[0]["next_stage"]) == (4, None)
    # A draft stays the data of its option: no record stands behind it.
    assert not book.trip.claim_set.exists()


def test_the_shape_the_interview_reads_is_a_copy_not_the_record(guarded):
    _book, funnel = guarded
    data = planning.stage_data(funnel, 1)
    data[0]["options"][0]["label"] = "changed"
    assert planning.stage_data(funnel, 1)[0]["options"][0]["label"] == "Ел"


def test_variant_data_names_one_variant(guarded):
    _book, funnel = guarded
    kept = QuestionVariant.objects.get(funnel=funnel, local_id="s2_walked")
    data = planning.variant_data(kept)
    assert (data["id"], data["guard_option_ids"], set(data)) == (
        "s2_walked",
        ["s1_walked"],
        VARIANT,
    )


# --- Which variant a person is asked ------------------------------------------


def test_the_default_is_asked_when_nothing_matches(guarded):
    _book, funnel = guarded
    default = QuestionVariant.objects.get(funnel=funnel, local_id="s2")
    assert planning.variant_for(funnel, 2, []) == default
    assert planning.variant_for(funnel, 2, ["s1_not_tried", "s1_declined"]) == default
    assert planning.variant_for(funnel, 2, ["nobody"]) == default


def test_the_first_variant_whose_guard_is_fully_satisfied_is_asked(guarded):
    _book, funnel = guarded
    assert planning.variant_for(funnel, 2, ["s1_ate"]).local_id == "s2_ate"
    assert planning.variant_for(funnel, 2, ["s1_walked"]).local_id == "s2_walked"
    # Both were chosen: the first in the order of the model.
    assert planning.variant_for(funnel, 2, ["s1_walked", "s1_ate"]).local_id == "s2_ate"
    # The first stage has nothing before it: its default, whatever was chosen.
    assert planning.variant_for(funnel, 1, ["s1_ate"]).local_id == "s1"
    assert planning.variant_for(funnel, 3, ["s1_ate"]).local_id == "s3"


def test_only_what_was_chosen_in_the_stages_before_counts(guarded):
    _book, funnel = guarded
    # An option of the stage itself satisfies no guard.
    assert planning.variant_for(funnel, 2, ["s2_dish"]).local_id == "s2"
    assert planning.variant_for(funnel, 2, ["s1_ate", "s2_dish"]).local_id == "s2_ate"


def test_an_option_of_another_funnel_is_no_guard_even_with_the_same_id(book):
    response = answer(
        [
            visual("a", book.aliases[TOPIC], [book.aliases["asset:p01"]]),
            visual("b", book.aliases[TOPIC], [book.aliases["asset:p02"]]),
        ]
    )
    plan = applied(book, response).plan
    other = plan.funnels.get(local_id="b")
    # The same option ID is declared in both funnels; what was chosen in the
    # one satisfies nothing in the other.
    assert planning.variant_for(other, 3, ["a_yes"]).local_id == "b_s3"
    # And a guard may not even name it: the validator refuses the plan (the
    # writer itself would reuse the plan that stands for this input, without
    # reading another answer).
    with_guard = answer(
        [
            visual("a", book.aliases[TOPIC], [book.aliases["asset:p01"]]),
            visual("b", book.aliases[TOPIC], [book.aliases["asset:p02"]]),
        ]
    )
    with_guard["funnels"][1]["steps"][2]["variants"].append(
        {**not_applicable("b_none"), "guard_option_ids": ["a_yes"]}
    )
    found = book.snapshot()
    assert ("$.funnels[1].steps[2].variants[1].guard_option_ids[0]", "guard") in codes(
        planning.validate(book.trip, 1, with_guard, found.shown)
    )


def planned_funnel(book, response):
    return applied(book, response).plan.funnels.get(local_id="a")


def test_a_guard_needs_every_option_it_names(book):
    response = answer([visual("a", book.aliases[TOPIC], [book.aliases["asset:p01"]])])
    response["funnels"][0]["steps"][2]["variants"].append(
        {**not_applicable("a_both"), "guard_option_ids": ["a_yes", "a_detail"]}
    )
    funnel = planned_funnel(book, response)
    assert planning.variant_for(funnel, 3, ["a_yes"]).local_id == "a_s3"
    assert planning.variant_for(funnel, 3, ["a_detail"]).local_id == "a_s3"
    assert planning.variant_for(funnel, 3, ["a_yes", "a_detail"]).local_id == "a_both"


def test_overlapping_guards_are_tried_in_the_order_of_the_model(book):
    response = answer([visual("a", book.aliases[TOPIC], [book.aliases["asset:p01"]])])
    variants = response["funnels"][0]["steps"][2]["variants"]
    variants.append({**not_applicable("a_narrow"), "guard_option_ids": ["a_yes", "a_detail"]})
    variants.append({**not_applicable("a_wide"), "guard_option_ids": ["a_yes"]})
    funnel = planned_funnel(book, response)
    # The first full match in the order of the model wins.
    assert planning.variant_for(funnel, 3, ["a_yes", "a_detail"]).local_id == "a_narrow"
    assert planning.variant_for(funnel, 3, ["a_yes"]).local_id == "a_wide"
    assert planning.variant_for(funnel, 3, []).local_id == "a_s3"


def test_ambiguity_cannot_happen_because_the_validator_refused_it(book):
    """Two variants of one stage with one guard set: no plan is stored, so
    no evaluation has to pick a priority."""
    response = answer([book.fixtured("pe-08_refused_ambiguous_guard.json")["funnels"][0]])
    with pytest.raises(ApiError) as caught:
        applied(book, response)
    assert ("$.funnels[0].steps[1].variants[2].guard_option_ids", "ambiguous_guard") in codes(
        caught.value.details["problems"]
    )
    assert counts(book.trip)[0] == 0


def test_the_evaluation_is_pure(guarded):
    book, funnel = guarded
    before = counts(book.trip)
    for chosen in ([], ["s1_ate"], ["s1_walked", "s1_ate"], ["nobody"]):
        for number in (1, 2, 3, 4):
            planning.variant_for(funnel, number, chosen)
    assert counts(book.trip) == before


def test_a_stage_that_is_not_there_is_refused_not_guessed(guarded):
    """A stage a client names that the funnel does not hold is 409, a
    mistake of the caller -- never a guess and never a bare error. Both
    readers of a stage answer the same: the variants of the stage, and the
    variant the person is asked."""
    _book, funnel = guarded
    for stage in (0, 5):
        for read in (
            lambda stage=stage: planning.variant_for(funnel, stage, []),
            lambda stage=stage: planning.stage_data(funnel, stage),
        ):
            with pytest.raises(ApiError) as caught:
                read()
            assert (caught.value.code, caught.value.status) == ("no_such_stage", CONFLICT)
            assert caught.value.details == {"stage": stage}
