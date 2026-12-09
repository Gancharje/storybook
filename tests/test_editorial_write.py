"""The writing of one unit checked against the input it was made from.

The plan is the handoff's own (``l5_plan.json``) over its synthetic survey,
and the rich plan of ``test_editorial_plan.py``; the writing outputs are the
handoff's two, and texts written for these tests. Nothing here opens the
database, and a test makes sure the registry of the records is never asked.

What these validators cannot see is said here as it is: a text that invents a
statement under valid references (N06), or repeats its neighbour, passes. That
is the review of L5 (PR-18) and the human gate; a valid reference is not proof
of a fact.
"""

import copy
import json

import pytest

from tests import handoff
from tests.test_editorial_write_input import (
    a_write,
    codes,
    fixture,
    frozen,
    mutated,
    rich,
    rich_plan,
    sparse,
    sparse_plan,
    story_admits,
)
from travelbook.catalog import services as catalog
from travelbook.contracts import reading
from travelbook.contracts.quotes import is_exact, quoted_runs
from travelbook.core.refs import Ref
from travelbook.editorial.write_validation import (
    band_admits,
    count_words,
    read_write,
    write_validator,
)
from travelbook.editorial.writing import WrittenText, WrittenUnit

A05 = "Продавец предложил самому приготовить блинчик."
TITLE = "Не только еда"
STORY = "Запомнилось предложение продавца: мне предложили самому приготовить блинчик."
THE_FIRST = handoff.example("l5_write_first")
THE_SECOND = handoff.example("l5_write")

# The three cases of the evaluation kit for this operation: case, split, and
# what the offline test here covers of its expectation.
CASES = {
    "PE-16": ("dev", "an exact quote and a text about an observation of another scope"),
    "PE-17": ("dev", "a photo without a memory, in a short band"),
    "PE-18": ("holdout", "adjacent units that repeat a source; a story without a photo"),
}


def block(spec, text, sources, *, quote=False, links=()) -> dict:
    return {
        "spec_local_id": spec,
        "text": text,
        "source_refs": list(sources),
        "visual_links": list(links),
        "exact_quote": quote,
    }


def an_output(unit="u02", *blocks) -> dict:
    return {"unit_ref": f"unit:{unit}", "blocks": list(blocks)}


def the_second() -> dict:
    return copy.deepcopy(THE_SECOND)


def problems_of(response, local_id="u02", *, plan=None, snapshot=None, **changes):
    """The problems of a writing for the input of one unit, and that input."""
    source = a_write(local_id, plan=plan, snapshot=snapshot, **changes)
    return source.problems(response), source


CAPTION_PLAN = {
    # One unit whose text spec is about a photo that the unit itself does not cite.
    "title": "Заголовок",
    "motif": None,
    "voice": "neutral",
    "concept": "Замысел",
    "units": [
        {
            "local_id": "u",
            "kind": "topic",
            "scope_ref": "topic:food",
            "source_refs": ["answer:a01"],
            "visual_request_refs": [],
            "protected_refs": [],
            "representation_preference": "auto",
            "intent": "Замысел",
            "texts": [
                {
                    "local_id": "cap",
                    "type": "T04",
                    "role": "caption",
                    "subject_ref": "asset:p01",
                    "scope_ref": "asset:p01",
                    "source_refs": ["answer:a01"],
                    "word_band": "short",
                    "purpose": "Цель",
                }
            ],
        }
    ],
    "exclusions": [],
}
THIRTEEN = " ".join(["слово"] * 13)  # the caption band begins at thirteen words


def pe16_plan() -> dict:
    """One unit with an exact quote and a text about an observation of another
    scope (PE-16)."""
    return {
        "title": "Вкусы и маленькие встречи",
        "motif": None,
        "voice": "first_person",
        "concept": "Одна точная цитата и одна подпись.",
        "units": [
            {
                "local_id": "quote",
                "kind": "episode",
                "scope_ref": "memory:m01",
                "source_refs": ["answer:a05", "observation:ob1"],
                "visual_request_refs": [],
                "protected_refs": [],
                "representation_preference": "literary",
                "intent": "Точная цитата; рядом — подпись к чашке",
                "texts": [
                    {
                        "local_id": "said",
                        "type": "T06",
                        "role": "quote",
                        "subject_ref": "memory:m01",
                        "scope_ref": "memory:m01",
                        "source_refs": ["answer:a05"],
                        "word_band": "micro",
                        "purpose": "Точная короткая цитата",
                    },
                    {
                        "local_id": "cup",
                        "type": "T04",
                        "role": "caption",
                        "subject_ref": "observation:ob1",
                        "scope_ref": "asset:p01",
                        "source_refs": ["observation:ob1"],
                        "word_band": "micro",
                        "purpose": "Подпись к фото чашки",
                    },
                ],
            }
        ],
        "exclusions": [],
    }


PE16 = an_output(
    "quote",
    block("said", "предложил самому приготовить блинчик", ["answer:a05"], quote=True),
    block("cup", "Чашка кофе на столе", ["observation:ob1"]),
)


def pe18_plan() -> dict:
    """Two adjacent units over one story; the second has no photo (PE-18)."""
    story = {
        "local_id": "story",
        "type": "T07",
        "role": "story",
        "subject_ref": "memory:m01",
        "scope_ref": "memory:m01",
        "source_refs": ["answer:a05"],
        "word_band": "short",
        "purpose": "Предложение у жаровни",
    }
    unit = {
        "kind": "episode",
        "scope_ref": "memory:m01",
        "source_refs": ["answer:a05"],
        "visual_request_refs": [],
        "protected_refs": [],
        "representation_preference": "literary",
    }
    return {
        "title": "Вкусы и маленькие встречи",
        "motif": None,
        "voice": "first_person",
        "concept": "Один случай, рассказанный дважды.",
        "units": [
            unit
            | {
                "local_id": "first",
                "intent": "Само предложение",
                "texts": [story],
            },
            unit
            | {
                "local_id": "second",
                "intent": "Тот же случай, не повторяя сказанного",
                "texts": [story | {"local_id": "again", "role": "story_2"}],
            },
        ],
        "exclusions": [],
    }


# --- The handoff's examples --------------------------------------------------------


def test_the_first_write_of_the_handoff_is_accepted_for_its_unit():
    problems, source = problems_of(THE_FIRST, "u01")
    assert problems == []
    read = read_write(THE_FIRST, source)[1]
    assert str(read.unit) == "unit:u01"
    assert [(item.spec.local_id, item.spec.type, item.spec.role) for item in read.blocks] == [
        ("title", "T01", "title"),
        ("note", "T05", "impression"),
    ]
    assert [item.text for item in read.blocks] == [item["text"] for item in THE_FIRST["blocks"]]
    assert [list(map(str, item.sources)) for item in read.blocks] == [
        ["asset:p01", "asset:p02"],
        ["answer:a01", "answer:a02"],
    ]
    assert not any(item.exact_quote or item.visuals for item in read.blocks)


def test_pe17_a_photo_without_a_memory_in_a_short_band():
    """PE-17 (dev): no memory for a photo, a short capacity band. The first
    write of the handoff is that case: its note has exactly the ten words the
    band begins at. That the text is specific and restrained, and not a survey
    summary or an unsupported feeling, is for a reader: not run here."""
    assert CASES["PE-17"][0] == "dev"
    assert sparse()["raw_answers"][1]["text"] == "Некоторые блюда слишком острые"
    assert problems_of(THE_FIRST, "u01")[0] == []
    assert [count_words(item["text"]) for item in THE_FIRST["blocks"]] == [2, 10]
    source = a_write("u01")
    assert source.expected[1].words == (10, 40)
    # A band is approximate (spec/03): what it admits is the band widened by
    # its tolerance, here three words; below that, the text is refused.
    shorter = copy.deepcopy(THE_FIRST)
    shorter["blocks"][1]["text"] = "Не все блюда пришлись по вкусу"
    assert count_words(shorter["blocks"][1]["text"]) == 6
    problems = problems_of(shorter, "u01")[0]
    assert codes(problems) == [("$.blocks[1].text", "word_band")]
    assert problems[0].message == (
        "the text has 6 words; the short band of a T05 impression text is 10 to 40 words, "
        "and a text within 3 words of it is accepted"
    )


def test_the_story_of_the_handoff_is_admitted_by_the_band_of_the_fixture():
    """The handoff defines no band numbers; the numbers of ``sparse_snapshot``
    are the lane's, and its short story band admits the handoff's own example
    as it is: eight words, inside a band of eight to forty. Whether the real
    bands of the templates admit it is known when PR-23 delivers them."""
    assert count_words(STORY) == 8
    problems, source = problems_of(THE_SECOND)
    assert problems == []
    assert source.expected[1].words == (8, 40)


def test_the_second_write_of_the_handoff_is_accepted_where_its_band_admits_it():
    problems, source = problems_of(THE_SECOND)
    assert problems == []
    read = read_write(THE_SECOND, source)[1]
    assert [(item.spec.local_id, item.spec.type, item.spec.role) for item in read.blocks] == [
        ("title2", "T10", "title"),
        ("story", "T07", "story"),
    ]
    assert all(tuple(map(str, item.sources)) == ("answer:a05",) for item in read.blocks)
    # Below what the band admits: refused by the band it was given.
    under = the_second()
    under["blocks"][1]["text"] = " ".join(["слово"] * 4)
    assert codes(problems_of(under)[0]) == [("$.blocks[1].text", "word_band")]


def test_the_example_is_compared_with_what_its_plan_and_survey_say():
    """AC14, in part: every block of the example is for a text spec of its
    unit, rests on the sources the plan gave that spec, and cites only what
    the survey of the handoff holds. Whether a sentence means more than its
    source says is not something a program can compare."""
    survey = handoff.example("context_fixture")
    answers = {answer["id"] for answer in survey["answers"]}
    photos = {photo["id"] for photo in survey["assets"]}
    for output, local_id in ((THE_FIRST, "u01"), (THE_SECOND, "u02")):
        unit = next(item for item in sparse_plan()["units"] if item["local_id"] == local_id)
        specs = {text["local_id"]: text for text in unit["texts"]}
        assert {item["spec_local_id"] for item in output["blocks"]} == set(specs)
        for item in output["blocks"]:
            spec = specs[item["spec_local_id"]]
            assert set(item["source_refs"]) <= set(spec["source_refs"])
            assert set(item["source_refs"]) <= answers | photos
            assert item["exact_quote"] is False and item["visual_links"] == []
    # What the survey says of the episode the second unit is about.
    said = next(answer for answer in survey["answers"] if answer["id"] == "answer:a05")
    assert said["text"] == A05
    assert "memory:m01" in survey["protected_refs"]


def test_every_write_of_the_rich_fixture_is_accepted_for_its_unit():
    writes = fixture("rich_writes")
    assert writes["label"] == "SYNTHETIC TEST ONLY"
    assert list(writes["writes"]) == [unit["local_id"] for unit in rich_plan()["units"]]
    for local_id, output in writes["writes"].items():
        assert output["unit_ref"] == f"unit:{local_id}"
        problems, source = problems_of(output, local_id, plan=rich_plan(), snapshot=rich())
        assert problems == [], (local_id, problems)
        read = read_write(output, source)[1]
        unit = next(item for item in rich_plan()["units"] if item["local_id"] == local_id)
        assert [item.spec.local_id for item in read.blocks] == [
            text["local_id"] for text in unit["texts"]
        ]


# --- Every text spec is filled exactly once -----------------------------------------


def test_a_text_spec_nobody_fills_is_refused():
    output = an_output("u02", block("title2", TITLE, ["answer:a05"]))
    problems, _source = problems_of(output, snapshot=story_admits(8))
    assert codes(problems) == [("$.blocks", "missing_spec")]
    assert "'story' (T07 story)" in problems[0].message
    # The block that fills its spec is read as it was.
    read = read_write(output, a_write("u02", snapshot=story_admits(8)))[1]
    assert [(item.spec.local_id, item.text) for item in read.blocks] == [("title2", TITLE)]


def test_an_output_without_blocks_refuses_every_text_spec():
    output = an_output("u02")
    problems, _source = problems_of(output)
    assert codes(problems) == [("$.blocks", "missing_spec")] * 2
    assert ["'title2'" in problems[0].message, "'story'" in problems[1].message] == [True, True]


def test_a_block_for_a_spec_the_unit_does_not_have_is_refused():
    output = the_second()
    output["blocks"][1]["spec_local_id"] = "intro"
    problems, _source = problems_of(output, snapshot=story_admits(8))
    assert codes(problems) == [
        ("$.blocks[1].spec_local_id", "unknown_spec"),
        ("$.blocks", "missing_spec"),
    ]
    assert problems[0].message == (
        "'intro' is not a text spec of this unit; it is one of: title2, story"
    )


def test_a_text_spec_filled_twice_is_refused():
    output = an_output(
        "u02",
        block("title2", TITLE, ["answer:a05"]),
        block("title2", "Другое название", ["answer:a05"]),
        block("story", STORY, ["answer:a05"]),
    )
    problems, _source = problems_of(output, snapshot=story_admits(8))
    assert codes(problems) == [("$.blocks[1].spec_local_id", "duplicate_spec")]
    assert "first at $.blocks[0]" in problems[0].message


def test_the_blocks_are_read_in_the_order_of_the_text_specs():
    output = the_second()
    output["blocks"].reverse()
    problems, source = problems_of(output, snapshot=story_admits(8))
    assert problems == []
    assert [item.spec.local_id for item in read_write(output, source)[1].blocks] == [
        "title2",
        "story",
    ]


# --- Sources ---------------------------------------------------------------------------


def test_n12_a_source_from_another_project_is_refused():
    """N12, carried out by hand: a reference that exists only in another
    project is not supplied by the input of this write."""
    cases = {case["id"]: case for case in handoff.example("negative_cases")}
    assert (cases["N12"]["base"], cases["N12"]["mutation"]) == (
        "l5_write",
        "source ref from another project",
    )
    output = the_second()
    output["blocks"][1]["source_refs"] = ["answer:z99"]
    problems, _source = problems_of(output, snapshot=story_admits(8))
    assert codes(problems) == [("$.blocks[1].source_refs[0]", "new_ref")]
    assert problems[0].message == "answer:z99 is not supplied by the input of this write"


def test_a_source_the_user_excluded_is_refused():
    output = the_second()
    output["blocks"][1]["source_refs"] = ["answer:a04"]
    excluded = mutated(story_admits(8), lambda s: s["excluded_refs"].append("answer:a04"))
    problems, _source = problems_of(output, snapshot=excluded)
    assert codes(problems) == [("$.blocks[1].source_refs[0]", "excluded")]
    assert problems[0].message == "answer:a04 was excluded by the user and is not used"


def test_a_source_that_exists_but_is_not_this_units_is_refused():
    output = the_second()
    output["blocks"][1]["source_refs"] = ["answer:a01"]
    problems, _source = problems_of(output, snapshot=story_admits(8))
    assert codes(problems) == [("$.blocks[1].source_refs[0]", "source")]
    assert problems[0].message == "answer:a01 is not evidence this unit may cite"


def test_a_block_may_cite_what_its_spec_and_its_unit_cite_and_what_they_are_about():
    """The evidence a block may rest on: the sources of its text spec, those of
    the unit, and what the unit or the text is about."""
    # The unit is about a memory that no text spec of it cites.
    about = the_second()
    about["blocks"][1]["source_refs"] = ["answer:a05", "memory:m01"]
    assert problems_of(about, snapshot=story_admits(8))[0] == []
    # The unit cites an answer that the spec of the block does not.
    plan = mutated(sparse_plan(), lambda p: p["units"][1]["source_refs"].append("answer:a04"))
    wider = the_second()
    wider["blocks"][1]["source_refs"] = ["answer:a05", "answer:a04"]
    assert problems_of(wider, plan=plan, snapshot=story_admits(8))[0] == []
    # A text spec is about a photo: a block of it may cite the photo.
    source = a_write("u", plan=CAPTION_PLAN)
    assert source.citable == {Ref("answer", "a01"), Ref("asset", "p01")}
    caption = an_output("u", block("cap", THIRTEEN, ["asset:p01"]))
    assert problems_of(caption, "u", plan=CAPTION_PLAN)[0] == []
    # Another photo of the trip is not evidence this unit may cite.
    caption["blocks"][0]["source_refs"] = ["asset:p02"]
    assert codes(problems_of(caption, "u", plan=CAPTION_PLAN)[0]) == [
        ("$.blocks[0].source_refs[0]", "source")
    ]


def test_a_reference_is_checked_against_the_input_and_never_against_the_registry(
    monkeypatch,
):
    def asked(*_args, **_kwargs):
        raise AssertionError("the registry of the records was asked")

    monkeypatch.setattr(reading, "resolve", asked)
    assert problems_of(THE_FIRST, "u01")[0] == []
    outside = the_second()
    outside["blocks"][1]["text"] = " ".join(["слово"] * 100)
    assert codes(problems_of(outside)[0]) == [("$.blocks[1].text", "word_band")]


# --- Visual links -----------------------------------------------------------------------


def test_a_block_may_link_the_visuals_of_its_unit_and_what_they_show():
    output = copy.deepcopy(THE_FIRST)
    output["blocks"][0]["visual_links"] = ["request:hero", "asset:p01"]
    output["blocks"][1]["visual_links"] = ["request:header"]
    assert problems_of(output, "u01")[0] == []
    read = read_write(output, a_write("u01"))[1]
    assert [tuple(map(str, item.visuals)) for item in read.blocks] == [
        ("request:hero", "asset:p01"),
        ("request:header",),
    ]


def test_a_visual_that_is_not_the_units_is_refused():
    output = copy.deepcopy(THE_FIRST)
    output["blocks"][0]["visual_links"] = ["request:scene"]
    problems, _source = problems_of(output, "u01")
    assert codes(problems) == [("$.blocks[0].visual_links[0]", "visual")]
    assert problems[0].message == (
        "request:scene is not a visual this unit may link: one of its visual requests, "
        "or a photo one of them shows"
    )


def test_a_visual_the_user_excluded_or_unknown_is_refused():
    output = copy.deepcopy(THE_FIRST)
    output["blocks"][0]["visual_links"] = ["request:detail", "component:c9"]
    problems, _source = problems_of(output, "u01")
    assert codes(problems) == [
        ("$.blocks[0].visual_links[0]", "excluded"),
        ("$.blocks[0].visual_links[1]", "new_ref"),
    ]


def test_what_no_visual_at_all_is_refused_by_the_contract():
    """The contract itself admits only a request, a component or a photo where
    a block links a visual: an answer or a memory is refused before this
    module reads the block."""
    output = the_second()
    output["blocks"][1]["visual_links"] = ["answer:a05", "memory:m01"]
    problems, _source = problems_of(output, snapshot=story_admits(8))
    assert codes(problems) == [
        ("$.blocks[1].visual_links[0]", "format"),
        ("$.blocks[1].visual_links[1]", "format"),
    ]


# --- Exact quotes -----------------------------------------------------------------------


def test_pe16_an_exact_quote_and_an_observation_of_another_scope():
    """PE-16 (dev): an exact short quote of what the person said, and a text
    about an observation, in another scope. Both are accepted with their
    evidence. That the prose complements the photo and invents no sensation is
    for a reader: not run here."""
    assert CASES["PE-16"][0] == "dev"
    assert count_words("предложил самому приготовить блинчик") == 4
    problems, source = problems_of(PE16, "quote", plan=pe16_plan())
    assert problems == []
    read = read_write(PE16, source)[1]
    said, cup = read.blocks
    assert (said.spec.type, said.exact_quote, tuple(map(str, said.sources))) == (
        "T06",
        True,
        ("answer:a05",),
    )
    # The caption is about the observation, in the scope of the photo: not the scope of the quote.
    assert (source.brief.texts[1].scope, cup.spec.type) == (Ref("asset", "p01"), "T04")
    assert source.brief.texts[0].scope == Ref("memory", "m01")
    assert source.expected[0].words == (1, 15) and source.expected[1].words == (1, 12)


def test_n09_a_paraphrase_marked_as_an_exact_quote_is_refused():
    """N09, carried out by hand: the same words in another order, or with
    another letter, are not the words the person said."""
    cases = {case["id"]: case for case in handoff.example("negative_cases")}
    assert (cases["N09"]["base"], cases["N09"]["mutation"]) == (
        "l5_write",
        "exact_quote=true with paraphrase",
    )
    for paraphrase in (
        "Продавец предложил мне приготовить блинчик самому",
        "продавец предложил самому приготовить блинчик",
        "Продавец предложил самому приготовить блинчики",
        "Продавец предложил самому приготовить блинчик!",
    ):
        output = an_output(
            "u02",
            block("title2", TITLE, ["answer:a05"]),
            block("story", paraphrase, ["answer:a05"], quote=True),
        )
        problems, _source = problems_of(output, snapshot=story_admits(1))
        assert codes(problems) == [("$.blocks[1].text", "quote")], paraphrase
        assert problems[0].message == (
            "the text is marked as an exact quote, but it is not word for word in a cited answer"
        )


def test_an_exact_quote_may_be_part_of_a_cited_answer_and_keeps_its_words():
    for quote in (
        "Продавец предложил самому приготовить блинчик.",
        "самому приготовить блинчик",
        "самому   приготовить\nблинчик",  # the same words, with other whitespace
        "Продавец\u00a0предложил",  # a non-breaking space is whitespace too
    ):
        output = an_output(
            "u02",
            block("title2", TITLE, ["answer:a05"]),
            block("story", quote, ["answer:a05"], quote=True),
        )
        # Five words at most: a band that admits them is needed.
        assert problems_of(output, snapshot=story_admits(1))[0] == [], quote


def test_an_exact_quote_is_compared_with_the_answers_the_block_cites():
    # The words of another answer are not in the answer this block cites.
    output = the_second()
    output["blocks"][0].update(text="Смешанные впечатления", exact_quote=True)
    problems, _source = problems_of(output, snapshot=story_admits(8))
    assert codes(problems) == [("$.blocks[0].text", "quote")]
    # Citing that other answer too, the same words are exact.
    output["blocks"][0]["source_refs"] = ["answer:a05", "answer:a01"]
    wider = mutated(sparse_plan(), lambda p: p["units"][1]["source_refs"].append("answer:a01"))
    assert problems_of(output, plan=wider, snapshot=story_admits(8))[0] == []


def test_a_quote_nobody_can_compare_is_refused():
    output = copy.deepcopy(PE16)
    output["blocks"][0]["source_refs"] = ["memory:m01"]
    problems, _source = problems_of(output, "quote", plan=pe16_plan())
    assert codes(problems) == [("$.blocks[0].text", "quote")]
    assert problems[0].message == (
        "the text is marked as an exact quote, but none of its sources is an answer "
        "with an original text"
    )


@pytest.mark.parametrize(("type_", "role"), [("T06", "quote"), ("T08", "speech")])
def test_a_quote_and_a_speech_are_exact_quotes(type_, role):
    plan = pe16_plan()
    plan["units"][0]["texts"][0].update(type=type_, role=role)
    output = copy.deepcopy(PE16)
    output["blocks"][0]["exact_quote"] = False
    problems, _source = problems_of(output, "quote", plan=plan)
    assert codes(problems) == [("$.blocks[0].exact_quote", "quote")]
    assert problems[0].message == (
        f"a {type_} text is an exact quote: its words are in a cited answer and "
        "exact_quote is true; a paraphrase is a T05 or T07 text with exact_quote=false"
    )
    # Said to be what it is, the same text is accepted.
    output["blocks"][0]["exact_quote"] = True
    assert problems_of(output, "quote", plan=plan)[0] == []


def test_any_block_that_says_it_is_an_exact_quote_is_checked_as_one():
    output = the_second()
    output["blocks"][0]["exact_quote"] = True  # the title is nobody's words
    problems, _source = problems_of(output, snapshot=story_admits(8))
    assert codes(problems) == [("$.blocks[0].text", "quote")]


# --- A passage in quotes is somebody's words ---------------------------------------


def test_quoted_runs():
    """The passages a text puts in quotes: the one reader of the marks, shared
    with the review of L5. English curly quotes, single and double; a
    straight-quoted passage runs across a line break; a quoted single word
    counts when it has a letter; an unclosed mark takes the rest of the text;
    one straight mark on its own is no passage."""
    assert quoted_runs("He said “two words”.") == ["two words"]
    assert quoted_runs("He said ‘two words’.") == ["two words"]
    assert quoted_runs('"line one\nline two"') == ["line one\nline two"]
    assert quoted_runs("«Да»") == ["Да"]
    assert quoted_runs("Он сказал: «пойдём") == ["пойдём"]
    # The German closing mark is the English opening one, and what a pair
    # closes is not opened again.
    assert quoted_runs("„первое“, потом “второе”") == ["первое", "второе"]
    # One threshold: a run of one word that has a letter is a quotation; a
    # run without a letter (a number, a date) is not.
    assert quoted_runs("«Да»") == ["Да"]
    assert quoted_runs("«2024»") == []
    assert quoted_runs("весна «2024», лето «2025»") == []


def test_a_format_character_inside_a_run_does_not_hide_it():
    """A format character inside a passage neither hides the run nor splits
    it in two: the run is read whole, the comparison drops the character from
    both sides -- a true quotation with it still passes, an invented one is
    still refused."""
    assert quoted_runs("«блин\u00adчик был самым вкусным»") == ["блин\u00adчик был самым вкусным"]
    said = the_second()
    said["blocks"][1]["text"] = "«пред\u00adложил самому приготовить блинчик»"
    assert problems_of(said, snapshot=story_admits(1))[0] == []
    output = the_second()
    output["blocks"][1]["text"] = "Запомнилось: «блин\u00adчик был самым вкусным»."
    problems, _source = problems_of(output, snapshot=story_admits(1))
    assert codes(problems) == [("$.blocks[1].text", "quote")]
    assert "блин" in problems[0].message and "вкусным" in problems[0].message
    assert quoted_runs('Он сказал: «первое», потом „второе“, потом "третье".') == [
        "первое",
        "второе",
        "третье",
    ]
    assert quoted_runs("Без единой кавычки") == []
    assert quoted_runs("пустые «» и не считаются") == []
    assert quoted_runs("тире «-- --» и цифры «123» не цитируют") == []
    assert quoted_runs('3" в записи длины') == []
    assert quoted_runs('сказал "привет" и ушёл') == ["привет"]


def test_a_passage_in_quotes_is_the_words_of_a_cited_answer_even_when_not_exact():
    """QUOTE_NOT_SAID: quotation marks say "these are somebody's words". A
    passage in quotes is word for word in an original the block cites, whether
    or not the block says exact_quote of itself; otherwise the text is
    refused, the gateway repairs once, and nothing is stored."""
    said = the_second()
    said["blocks"][1]["text"] = (
        "Запомнилось предложение продавца: «предложил самому приготовить блинчик»."
    )
    assert count_words(said["blocks"][1]["text"]) == 7
    assert problems_of(said, snapshot=story_admits(1))[0] == []
    # The same words under the other marks of a quote.
    german = the_second()
    german["blocks"][1]["text"] = (
        "Запомнилось предложение продавца, „предложил самому приготовить блинчик“, и всё."
    )
    assert problems_of(german, snapshot=story_admits(1))[0] == []
    straight = the_second()
    straight["blocks"][1]["text"] = (
        'Запомнилось предложение продавца: "предложил самому приготовить блинчик".'
    )
    assert problems_of(straight, snapshot=story_admits(1))[0] == []


def test_an_invented_passage_in_english_quotes_is_refused_as_well():
    """The English curly marks quote as the Russian ones do: a trip in another
    language is under the same rule."""
    invented = the_second()
    invented["blocks"][1]["text"] = 'Продавец сказал: "two words", и это всё, что известно.'
    assert count_words(invented["blocks"][1]["text"]) == 9
    problems, _source = problems_of(invented, snapshot=story_admits(1))
    assert codes(problems) == [("$.blocks[1].text", "quote")]
    assert "two words" in problems[0].message
    curly = the_second()
    curly["blocks"][1]["text"] = "Продавец предложил: “приготовить блинчик самому”, больше ничего."
    assert count_words(curly["blocks"][1]["text"]) == 7
    problems, _source = problems_of(curly, snapshot=story_admits(1))
    assert codes(problems) == [("$.blocks[1].text", "quote")]


def test_a_passage_nobody_said_is_refused_and_names_the_passage_and_the_spec():
    """The refusal says what the prompt says: a title, a name or a sign is
    written without quotation marks."""
    invented = the_second()
    invented["blocks"][1]["text"] = "Запомнилось предложение продавца: «блинчик был самым вкусным»."
    problems, _source = problems_of(invented, snapshot=story_admits(1))
    assert codes(problems) == [("$.blocks[1].text", "quote")]
    assert problems[0].message == (
        "the text quotes «блинчик был самым вкусным», and the passage is in no original text "
        "of the answers this block cites; a title, a name or a sign is written without "
        "quotation marks (text spec story)"
    )
    # Not one passage, but two: each is named.
    both = the_second()
    both["blocks"][1]["text"] = "«блинчик был самым вкусным», и «все смеялись»."
    problems, _source = problems_of(both, snapshot=story_admits(1))
    assert codes(problems) == [("$.blocks[1].text", "quote"), ("$.blocks[1].text", "quote")]
    assert "все смеялись" in problems[1].message


def test_a_quoted_passage_in_a_block_that_cites_no_answer_with_text_is_refused():
    """A passage in quotes can only be the words of an answer with an original
    text. A block that cites no such answer cannot quote anybody: whatever it
    puts in quotes is refused."""
    stranger = the_second()
    stranger["blocks"][1]["source_refs"] = ["memory:m01"]  # a memory has no original text
    stranger["blocks"][1]["text"] = (
        "Запомнилось предложение продавца: «предложил самому приготовить блинчик»."
    )
    problems, _source = problems_of(stranger, snapshot=story_admits(1))
    assert codes(problems) == [("$.blocks[1].text", "quote")]
    assert "in no original text" in problems[0].message


# --- The word band ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "words"),
    [
        ("Не только еда", 3),
        ("— Не только еда…", 3),
        ("кто-то в 10:30 у T03", 5),
        ("New York", 2),
        ("e-mail", 1),
        ("[12, 34]", 2),
        ("мама, папа\nи я", 4),
        ("It's 2024", 2),
        ("«Да» — нет", 2),
        ("Мама\u200bпапа", 2),  # the zero-width space separates like a space
        ("…", 0),
        (" \n\t", 0),
        ("", 0),
    ],
)
def test_how_words_are_counted(text, words):
    assert count_words(text) == words


@pytest.mark.parametrize(
    ("count", "code"),
    [
        (0, "length"),  # an empty text: the contract itself refuses it
        (1, "word_band"),
        (4, "word_band"),  # one word below what the band admits
        (5, None),  # low - tolerance: the edge of what the band admits
        (43, None),  # high + tolerance
        (44, "word_band"),  # one word beyond it
        (200, "word_band"),
    ],
)
def test_the_length_is_inside_the_word_band(count, code):
    """The band of the fixture is eight to forty words. A band is approximate
    (spec/03): it admits three words more or fewer, the tolerance of its
    width, and the edges themselves are tested here."""
    output = the_second()
    output["blocks"][1]["text"] = " ".join(["слово"] * count)
    problems, _source = problems_of(output)
    assert codes(problems) == ([("$.blocks[1].text", code)] if code else [])
    if code == "word_band":
        assert problems[0].message == (
            f"the text has {count} words; the short band of a T07 story text is 8 to 40 words, "
            "and a text within 3 words of it is accepted"
        )


def test_a_text_outside_its_band_is_refused_whole_and_never_cut():
    """The refusal names the text and its count. Nothing is cut to make it
    fit: the service stores nothing of an output with a problem."""
    output = the_second()
    output["blocks"][1]["text"] = " ".join(["слово"] * 81)
    problems, source = problems_of(output)
    assert codes(problems) == [("$.blocks[1].text", "word_band")]
    assert problems[0].message == (
        "the text has 81 words; the short band of a T07 story text is 8 to 40 words, "
        "and a text within 3 words of it is accepted"
    )
    assert source.expected[1].words == (8, 40)


def test_a_band_never_admits_fewer_than_one_word():
    """A band begins at one word, and what its tolerance widens stays at one:
    a non-empty text without a word is refused, never accepted for a band
    that starts at one."""
    assert band_admits((1, 6)) == (1, 7)
    assert band_admits((1, 2)) == (1, 3)
    assert band_admits((8, 40)) == (5, 43)
    output = the_second()
    output["blocks"][0]["text"] = "…"  # not empty, and not one word
    problems, _source = problems_of(output)
    assert codes(problems) == [("$.blocks[0].text", "word_band")]
    assert problems[0].message == (
        "the text has 0 words; the micro band of a T10 title text is 1 to 6 words, "
        "and a text within 1 word of it is accepted"
    )


def test_the_band_of_each_text_is_the_one_offered_for_its_own_type_and_role():
    view_bands = sparse()["text_capacity_bands"]
    assert view_bands["title"]["micro"]["words"] == [1, 6]
    output = the_second()
    output["blocks"][0]["text"] = "Один два три четыре пять шесть семь восемь"  # eight words
    problems, _source = problems_of(output)
    assert codes(problems) == [("$.blocks[0].text", "word_band")]
    assert "the micro band of a T10 title text is 1 to 6 words" in problems[0].message


# --- What a text may hold ---------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Не только еда\x00",
        "Не только еда\x7f",
        "Не только еда\u202e",  # a bidi control: it can turn a line around
        "Не только еда\u2067",
        "Не только еда\ud800",  # a lone surrogate cannot be stored at all
    ],
)
def test_a_text_with_a_character_that_cannot_be_stored_is_refused(text):
    output = the_second()
    output["blocks"][0]["text"] = text
    problems, _source = problems_of(output, snapshot=story_admits(8))
    assert codes(problems) == [("$.blocks[0].text", "text")]
    # The whole sentence of the rule's home (``unstorable_message``), the
    # same words the store says.
    assert problems[0].message == (
        f"the text holds U+{ord(text[-1]):04X}, which cannot be kept as it was typed"
    )


@pytest.mark.parametrize(
    "text",
    [
        "Не\u200bтолько еда",  # the zero-width space is kept as it was typed
        "Не только еда\u00ad",  # the soft hyphen as well
        "Не\u200eтолько еда",
        "Семья \U0001f468\u200d\U0001f469\u200d\U0001f467 у входа в парк",  # the joiner of an emoji
    ],
)
def test_a_text_with_a_format_character_is_kept_as_it_was_typed(text):
    output = the_second()
    output["blocks"][0]["text"] = text
    assert problems_of(output, snapshot=story_admits(8))[0] == []


def test_the_catalog_refuses_the_same_characters_in_a_stored_text():
    """The same rule, at the place that stores a text: what the validator
    refuses, the catalog refuses again (``contracts.checks.unstorable``),
    in the same words -- the whole sentence the rule's home exports
    (``contracts.checks.unstorable_message``)."""
    refusal = ["the text holds U+202E, which cannot be kept as it was typed"]
    assert catalog.text_problems("Не только еда") == []
    assert catalog.text_problems("Не\u202eтолько еда") == refusal
    assert catalog.text_problems("Не\u200bтолько еда") == []
    assert catalog.text_problems("Семья \U0001f468\u200d\U0001f469\u200d\U0001f467") == []


def test_a_caption_with_a_family_emoji_is_accepted():
    """CAPTION_PLAN: a caption that holds the zero-width joiners of a family
    emoji is accepted, and the emoji is kept as it was typed."""
    family = "\U0001f468\u200d\U0001f469\u200d\U0001f467"
    text = f"Папа, мама, бабушка и дочка {family} у входа в парк вечером"
    caption = an_output("u", block("cap", text, ["asset:p01"]))
    assert count_words(text) == 10
    assert problems_of(caption, "u", plan=CAPTION_PLAN)[0] == []
    read = read_write(caption, a_write("u", plan=CAPTION_PLAN))[1]
    assert read.blocks[0].text.count("\u200d") == 2


def test_the_comparison_drops_the_format_characters_of_both_sides():
    """The original is compared with the quote with every format character
    dropped from both sides: a soft hyphen or a zero-width mark in the
    person's text does not make the words another. The stored text keeps what
    was typed."""
    assert is_exact("Мы очень устали.", "Мы очень\u00ad устали.")
    assert is_exact("Мы очень\u200b устали.", "Мы очень устали.")
    assert not is_exact("Мы очень устали.", "Мы устали очень.")


def test_line_breaks_and_tabulators_are_kept_as_they_are():
    output = the_second()
    output["blocks"][0]["text"] = "Не\nтолько\tеда"
    assert problems_of(output, snapshot=story_admits(8))[0] == []
    source = a_write("u02", snapshot=story_admits(8))
    assert read_write(output, source)[1].blocks[0].text == "Не\nтолько\tеда"


def test_a_text_longer_than_the_contract_holds_is_refused_by_the_contract_and_never_cut():
    output = the_second()
    output["blocks"][1]["text"] = "а " * 7000
    problems, _source = problems_of(output, snapshot=story_admits(1))
    assert codes(problems) == [("$.blocks[1].text", "length")]
    assert "12000" in problems[0].message


# --- No layout --------------------------------------------------------------------------


def test_a_field_of_the_layout_is_refused_by_name():
    output = the_second()
    output["blocks"][0]["template_id"] = "A01"
    problems, _source = problems_of(output, snapshot=story_admits(8))
    assert codes(problems) == [("$.blocks[0].template_id", "layout")]
    assert problems[0].message == (
        "the writing does not decide the layout; no template, page, font, size or "
        "coordinate is written here"
    )
    outside = the_second() | {"page_count": 3}
    assert codes(problems_of(outside, snapshot=story_admits(8))[0]) == [("$.page_count", "layout")]


def test_another_unknown_field_beside_a_layout_field_is_still_reported():
    output = the_second()
    output["blocks"][0]["font_size"] = 11
    output["blocks"][0]["mood"] = "calm"
    problems, _source = problems_of(output, snapshot=story_admits(8))
    assert codes(problems) == [
        ("$.blocks[0].font_size", "layout"),
        ("$.blocks[0]", "unknown_field"),
    ]


def test_a_position_or_a_size_written_in_a_text_is_refused():
    output = the_second()
    output["blocks"][1]["text"] = "Слово " * 25 + "x=10, y=20"
    problems, _source = problems_of(output)
    assert codes(problems) == [("$.blocks[1].text", "layout")]


@pytest.mark.parametrize(
    "text",
    [
        "Терминал T03, в 10:30 мы уже шли к выходу.",
        "Координаты места в книге не нужны: 55.7558° N, 37.6173° E.",
        "Сравнить [утро и вечер] без дат.",
        "Фонарь на первом плане; подпись короткая.",
    ],
)
def test_what_is_not_a_position_or_a_size_is_left_alone(text):
    output = the_second()
    output["blocks"][1]["text"] = text
    assert problems_of(output, snapshot=story_admits(4))[0] == []


# --- The unit, the shape, and what is read-only --------------------------------------------


def test_an_output_for_another_unit_is_refused():
    output = the_second() | {"unit_ref": "unit:u01"}
    problems, _source = problems_of(output, snapshot=story_admits(8))
    assert codes(problems) == [("$.unit_ref", "unit")]
    assert problems[0].message == "this output was asked for unit:u02, and it names unit:u01"


def test_a_shape_that_fails_the_contract_is_repaired_before_anything_else():
    output = the_second()
    del output["blocks"][1]["exact_quote"]
    output["blocks"][0]["source_refs"].append("answer:a05")  # listed twice
    problems, read = read_write(output, a_write("u02"))
    # The contract first, then what it cannot say: a reference listed twice.
    assert codes(problems) == [
        ("$.blocks[1]", "missing_field"),
        ("$.blocks[0].source_refs[1]", "duplicate"),
    ]
    assert "exact_quote" in problems[0].message
    assert read.blocks == ()  # nothing was read of an output of the wrong shape

    assert codes(problems_of({"unit_ref": "unit:u02"}, snapshot=story_admits(8))[0]) == [
        ("$", "missing_field")
    ]
    assert codes(problems_of([], snapshot=story_admits(8))[0]) == [("$", "type")]
    assert codes(
        problems_of({"unit_ref": "unit:u02", "blocks": [5]}, snapshot=story_admits(8))[0]
    ) == [("$.blocks[0]", "type")]


def test_an_output_and_an_input_may_come_read_only():
    source = a_write("u02", snapshot=story_admits(8))
    assert source.problems(frozen(the_second())) == []
    assert source.problems(frozen(the_second())) == write_validator(source)(the_second())


# --- Protected content ----------------------------------------------------------------------


def test_a_protected_source_that_only_this_unit_cites_is_cited_by_a_block():
    both = story_admits(8)
    both["protected_refs"].append("answer:a04")
    plan = mutated(sparse_plan(), lambda p: p["units"][1]["source_refs"].append("answer:a04"))
    # The handoff's output cites a05 alone: the protected a04 would be lost.
    problems, _source = problems_of(the_second(), plan=plan, snapshot=both)
    assert codes(problems) == [("$.blocks", "protected")]
    assert problems[0].message == (
        "answer:a04 is protected by the user and no other unit cites it: a block has to cite it"
    )
    citing = the_second()
    citing["blocks"][1]["source_refs"] = ["answer:a05", "answer:a04"]
    assert problems_of(citing, plan=plan, snapshot=both)[0] == []
    # Another unit cites it as well: the whole manuscript is asked, not this block.
    shared = mutated(plan, lambda p: p["units"][0]["source_refs"].append("answer:a04"))
    assert problems_of(the_second(), plan=shared, snapshot=both)[0] == []


def test_a_protected_source_the_unit_does_not_cite_is_not_demanded():
    protected = mutated(story_admits(8), lambda s: s["protected_refs"].append("answer:a01"))
    assert problems_of(the_second(), snapshot=protected)[0] == []


# --- What the programmatic check cannot see --------------------------------------------------


def test_n06_an_unsupported_statement_under_valid_references_is_not_caught_here():
    """N06 is assigned to the review of L5 (PR-18) by ``tests/test_contracts.py``.
    The statement is recorded as the limitation it is: the programmatic
    validators check references, quotes and sizes; they cannot compare a
    sentence with what its source says."""
    cases = {case["id"]: case for case in handoff.example("negative_cases")}
    assert (cases["N06"]["base"], cases["N06"]["mutation"]) == (
        "l5_write",
        "text=Я приготовил блинчик, все смеялись.",
    )
    survey = handoff.example("context_fixture")
    said = " ".join(answer.get("text", "") for answer in survey["answers"])
    assert "приготовил" not in said and "смеялись" not in said
    invented = an_output(
        "u02",
        block("title2", TITLE, ["answer:a05"]),
        block("story", "Я приготовил блинчик, все смеялись.", ["answer:a05"]),
    )
    assert problems_of(invented, snapshot=story_admits(4))[0] == []
    # What is caught is the same words offered as what the person said.
    invented["blocks"][1]["exact_quote"] = True
    assert codes(problems_of(invented, snapshot=story_admits(4))[0]) == [
        ("$.blocks[1].text", "quote")
    ]


def test_pe18_adjacent_units_that_repeat_a_source_and_a_story_without_a_photo():
    """PE-18 (holdout): the input of the second of two adjacent units that
    cite the same source carries the intent of the first and its text, and
    the unit has no visual request. That the output has continuity without
    repetition, and no fabricated sensory or causal detail, is for a reader of
    a live output: not run here. A text that repeats its neighbour word for
    word passes the programmatic validators, which is recorded."""
    assert CASES["PE-18"][0] == "holdout"
    plan = pe18_plan()
    told = WrittenUnit(
        Ref("unit", "first"), "episode", (WrittenText("T07", "story", " ".join(["слово"] * 21)),)
    )
    source = a_write("second", plan=plan, written_before=[told], snapshot=story_admits(4))
    data = json.loads(source.user)
    assert data["neighbours"]["previous"]["intent"] == "Само предложение"
    assert data["written_before"][0]["texts"][0]["text"] == " ".join(["слово"] * 21)
    assert (data["unit"]["visual_requests"], data["unit"]["may_link"]) == ([], [])
    again = an_output("second", block("again", " ".join(["слово"] * 21), ["answer:a05"]))
    assert source.problems(again) == []  # repetition is the review's to find
    stranger = an_output("second", block("again", " ".join(["слово"] * 21), ["answer:a01"]))
    assert codes(source.problems(stranger)) == [("$.blocks[0].source_refs[0]", "source")]


def test_the_cases_of_the_evaluation_kit_for_this_operation_are_named():
    assert set(CASES) == {"PE-16", "PE-17", "PE-18"}
    assert [case for case, (split, _what) in CASES.items() if split == "dev"] == ["PE-16", "PE-17"]


# --- The messages say what is wrong and nothing of the inside ---------------------------------


def test_the_messages_say_what_is_wrong_and_nothing_of_the_inside():
    wrong = the_second()
    invented = "словоизобретение " * 6
    wrong["blocks"][1].update(
        text="Слово " * 5 + f"«{invented.strip()}»",
        source_refs=["answer:z99"],
        exact_quote=True,
    )
    wrong["blocks"][0]["visual_links"] = ["request:hero"]  # a visual of another unit
    problems, _source = problems_of(wrong, snapshot=story_admits(4))
    assert codes(problems) == [
        ("$.blocks[0].visual_links[0]", "visual"),
        ("$.blocks[1].source_refs[0]", "new_ref"),
        ("$.blocks[1].text", "quote"),
        ("$.blocks[1].text", "quote"),
    ]
    # The long invented passage is named by its start, and no message grows
    # with it.
    shown = "словоизобретение " * 3 + "словоизоб"
    assert problems[3].message == (
        f"the text quotes «{shown}…», and the passage is in no original text of the "
        "answers this block cites; a title, a name or a sign is written without "
        "quotation marks (text spec story)"
    )
    for problem in problems:
        assert len(problem.message) < 240 and "travelbook" not in problem.message
        assert problem.path.startswith("$.blocks")
        assert invented.strip() not in problem.message.replace(shown, "")
