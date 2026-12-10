"""What the host accepts of an output of L2, from the output alone
(``knowledge.l2.output_problems``): the rules of the contract and of the
role, the negative case of the handoff that is L2's (N02), and the cases of
``evals/prompt_cases.json`` that are L2's, as offline fixtures (PE-04, PE-05;
PE-06 needs a corpus and is ``tests/test_l2_scale.py``).

Nothing here needs the database. Whether the topics may be written is tested
where they are written (``tests/test_l2_grouping.py``).
"""

import copy
import json

import pytest

from tests import handoff
from tests.l1 import codes
from tests.l2 import FIXTURES, MODEL, P01, P02, case, cases, cover, entry_of, photos, ref_of
from tests.test_l2_prompt import BASELINE_PROMPT_VERSION
from travelbook.catalog import registry
from travelbook.contracts.checks import envelope_problems
from travelbook.contracts.parsing import DEFAULT_LIMIT, NotAnObject, parse_output
from travelbook.contracts.problems import Problem
from travelbook.knowledge import l2

# What a call on the two photos of the handoff's example is shown: the photo
# ``p01`` with the observation ``ob1`` and the object ``cup``, the photo
# ``p02`` with ``ob2`` and ``vendor``, as ``l1.json`` and ``l1_second.json``
# saw them.
SHOWN = l2.shown_of([entry_of("l1"), entry_of("l1_second")])


def many(total: int) -> tuple[list[dict], l2.Shown]:
    """``total`` synthetic photos with an analysis each, and what a call on
    them is shown."""
    return photos(total), l2.shown_of(photos(total))


def mutated(change, base=None) -> dict:
    response = copy.deepcopy(base if base is not None else handoff.example("l2"))
    change(response)
    return response


def problems_of(response, shown=None) -> list[Problem]:
    return l2.output_problems(response, shown=shown or SHOWN)


def fixture_files() -> set[str]:
    return {path.name for path in FIXTURES.iterdir() if path.is_file()}


# --- The grouping of the example ----------------------------------------------


def test_the_grouping_of_the_example_passes_for_the_two_photos():
    response = handoff.example("l2")
    assert problems_of(response) == []
    assert list(l2.validator(SHOWN)(response)) == []


@pytest.mark.parametrize("output", [["not", "an", "object"], None, "text", 7])
def test_an_output_that_is_not_one_object_is_refused_before_anything_else(output):
    assert problems_of(output) == [Problem("$", "not_json", "The output is not one JSON object.")]


@pytest.mark.parametrize(
    "data",
    [
        '{"topics": [{"local_id": "food", "title": "Еда'.encode(),  # cut by a token limit
        b'[{"topics": []}]',
        b'{"topics": []} {"topics": []}',
        b'{"topics": [], "topics": []}',
        b'{"topics": [], "requests": [{"priority": NaN}]}',
    ],
)
def test_invalid_or_cut_json_never_reaches_a_validator(data):
    """An output too large to be complete is cut by the provider and is not
    JSON any more: it fails, and nothing of it is used."""
    with pytest.raises(NotAnObject):
        parse_output(data)


# --- Coverage: every photo in at least one topic --------------------------------


def n02() -> dict:
    """``negative_cases.json`` N02, as the handoff writes it: ``omit asset:p02
    from all topics`` on ``l2``."""
    [found] = [item for item in handoff.example("negative_cases") if item["id"] == "N02"]
    assert (found["base"], found["mutation"], found["expected"]) == (
        "l2",
        "omit asset:p02 from all topics",
        "coverage reject",
    )
    return mutated(lambda r: r["topics"][0].__setitem__("asset_ids", [P01]))


def test_n02_a_photo_in_no_topic_is_refused():
    """``negative_cases.json`` N02: coverage reject. The header illustration
    of the topic falls out of its scope as well, since ``p02`` is no longer
    a photo of the topic: every problem is named, the first is the coverage."""
    problems = problems_of(n02())
    assert codes(problems)[:1] == [("$.topics", "coverage")]
    assert problems[0].message == "photos of the corpus that are in no topic (1 of 2): asset:p02"
    assert codes(problems)[1:] == [
        ("$.requests[0].source_refs[1]", "scope"),
        ("$.requests[0].payload.asset_ids[1]", "scope"),
    ]


@pytest.mark.parametrize("total", [18, 200], ids=["18 photos", "200 photos"])
def test_the_union_of_the_topics_covers_every_photo_of_the_corpus(total):
    """AC06: 18 of 18 and 200 of 200, in one topic or in many."""
    _photos, shown = many(total)
    assert problems_of(cover(shown.assets), shown) == []
    groups = [list(shown.assets[number : number + 8]) for number in range(0, total, 8)]
    groups[-1].append(shown.assets[0])  # the first photo is in two topics
    assert problems_of(cover(shown.assets, groups), shown) == []


@pytest.mark.parametrize("left_out", [0, 9, 17], ids=["first", "middle", "last"])
def test_one_photo_in_no_topic_fails_the_whole_output(left_out):
    """A missing photo is not passed over: the output is refused, and the
    problem names the photo."""
    _photos, shown = many(18)
    response = cover([asset for number, asset in enumerate(shown.assets) if number != left_out])
    problems = problems_of(response, shown)
    assert codes(problems) == [("$.topics", "coverage")]
    assert problems[0].message == (
        f"photos of the corpus that are in no topic (1 of 18): {ref_of(left_out)}"
    )


def test_many_missing_photos_are_counted_and_twenty_are_named():
    _photos, shown = many(30)
    problems = problems_of(cover(shown.assets[:5]), shown)
    assert codes(problems) == [("$.topics", "coverage")]
    message = problems[0].message
    assert message.startswith("photos of the corpus that are in no topic (25 of 30): asset:a005")
    assert message.endswith(f"{ref_of(24)}, … (25 in all)")


def test_a_photo_outside_the_corpus_is_refused():
    problems = problems_of(
        mutated(lambda r: r["topics"][0]["asset_ids"].append("asset:somewhere_else"))
    )
    assert codes(problems) == [("$.topics[0].asset_ids[2]", "ref")]
    assert problems[0].message == "asset:somewhere_else is not a photo shown to L2"


def test_a_photo_outside_the_corpus_does_not_count_as_coverage():
    """A photo that is not in the corpus cannot stand in for one that is."""
    response = mutated(
        lambda r: r["topics"][0].__setitem__("asset_ids", [P01, "asset:somewhere_else"])
    )
    problems = problems_of(response)
    assert codes(problems)[:2] == [
        ("$.topics[0].asset_ids[1]", "ref"),
        ("$.topics", "coverage"),
    ]
    assert problems[1].message.endswith("asset:p02")


# --- Overlap, singletons, and no taxonomy --------------------------------------


def test_a_photo_may_be_in_several_topics():
    """AC06, PE-04: overlapping topic allowed."""
    response = case("pe-04.json")
    assert problems_of(response) == []
    assert [topic["asset_ids"] for topic in response["topics"]] == [[P01, P02], [P02]]


def test_a_topic_may_hold_one_photo():
    """PE-05: a singleton topic is allowed."""
    response = case("pe-05.json")
    assert problems_of(response) == []
    assert [topic["asset_ids"] for topic in response["topics"]] == [[P01], [P02]]


def test_there_is_no_fixed_taxonomy():
    """AC06: no forced categories. The host accepts any topics at all -- one
    for everything, more than twenty, titles in any language -- and never
    adds, renames or sorts one."""
    _photos, shown = many(80)
    # One topic for everything; 27 topics (more than the twenty of no rule);
    # a topic of one photo next to topics of three.
    for groups in (
        [shown.assets],
        [shown.assets[number : number + 3] for number in range(0, 80, 3)],
        [shown.assets[:1], shown.assets[1:40], shown.assets[40:79], shown.assets[79:]],
    ):
        response = cover(shown.assets, groups)
        for number, topic in enumerate(response["topics"]):
            topic["title"] = f"Тема {number}: coffee & pancakes"
        assert problems_of(response, shown) == []


# --- Objects ------------------------------------------------------------------


def test_an_object_of_another_photo_is_refused():
    """PE-05: wrong asset/object relation rejected."""
    problems = problems_of(case("pe-05_refused_foreign_object.json"))
    assert codes(problems) == [("$.topics[1].object_ids[0]", "object")]
    assert problems[0].message == "object:cup lies in asset:p01, which is not a photo of this topic"


def test_an_object_nobody_showed_is_refused():
    problems = problems_of(mutated(lambda r: r["topics"][0]["object_ids"].append("object:ghost")))
    assert codes(problems) == [("$.topics[0].object_ids[1]", "ref")]
    assert problems[0].message == "object:ghost is not an object shown to L2"


def test_an_object_counts_for_its_topic_only_while_its_photo_is_a_member():
    response = mutated(lambda r: r["topics"][0].__setitem__("asset_ids", [P02]))
    assert ("$.topics[0].object_ids[0]", "object") in codes(problems_of(response))


# --- Relations ------------------------------------------------------------------


def relation(**changes) -> dict:
    return {
        "left_ref": "topic:food",
        "right_ref": "topic:street",
        "kind": "shared_subject",
        "source_refs": [P02],
        "description": "One vendor in both",
    } | changes


def two_topics(response: dict) -> dict:
    """The example with a second topic: ``food`` holds ``p01``, ``street``
    holds ``p02``."""
    response["topics"][0]["asset_ids"] = [P01]
    response["topics"].append(
        {
            "local_id": "street",
            "title": "Улица",
            "summary": "Продавец у жаровни",
            "asset_ids": [P02],
            "object_ids": [],
        }
    )
    response["requests"] = []
    return response


def test_a_relation_links_two_topics_of_the_same_answer():
    response = two_topics(mutated(lambda r: r["relations"].append(relation())))
    assert problems_of(response) == []


@pytest.mark.parametrize("end", ["left_ref", "right_ref"])
def test_an_endpoint_no_topic_declares_is_refused(end):
    response = two_topics(
        mutated(lambda r: r["relations"].append(relation(**{end: "topic:ghost"})))
    )
    problems = problems_of(response)
    assert codes(problems) == [(f"$.relations[0].{end}", "ref")]
    assert problems[0].message == "topic:ghost is not a topic this answer declares"


def test_a_relation_does_not_link_a_topic_to_itself():
    response = two_topics(
        mutated(
            lambda r: r["relations"].append(relation(right_ref="topic:food", source_refs=[P01]))
        )
    )
    assert codes(problems_of(response)) == [("$.relations[0].right_ref", "ref")]


def test_a_relation_cites_only_what_l2_was_shown():
    """PE-05: an answer, a claim or a memory is nothing L2 saw, so a relation
    cannot rest on it."""
    problems = problems_of(case("pe-05_refused_unshown_source.json"))
    assert codes(problems) == [("$.relations[0].source_refs[0]", "ref")]
    assert problems[0].message == "answer:a05 is not a photo or an observation shown to L2"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("asset:somewhere_else", ["ref"]),
        ("observation:never_shown", ["ref"]),
        ("claim:c1", ["ref"]),
        ("memory:m01", ["ref"]),
        # An object is no evidence at all (spec/02): the contract says so,
        # and the role says it again in words.
        ("object:cup", ["format", "ref"]),
    ],
    ids=["photo", "observation", "claim", "memory", "object"],
)
def test_a_source_that_is_no_photo_nor_observation_of_the_corpus_is_refused(source, expected):
    response = two_topics(mutated(lambda r: r["relations"].append(relation(source_refs=[source]))))
    problems = problems_of(response)
    assert [problem.path for problem in problems] == ["$.relations[0].source_refs[0]"] * len(
        expected
    )
    assert [problem.code for problem in problems] == expected
    assert problems[-1].message == f"{source} is not a photo or an observation shown to L2"


def test_a_source_of_a_relation_lies_in_a_photo_of_one_of_the_two_topics():
    """Evidence scope: what supports a link between two topics is in one of
    them. The third photo is in a topic of its own, in neither of the two."""
    _photos, shown = many(3)
    first, second, third = shown.assets
    response = cover(shown.assets, [[first], [second], [third]])
    response["relations"] = [
        {
            "left_ref": "topic:t0",
            "right_ref": "topic:t1",
            "kind": "shared_subject",
            "source_refs": ["observation:o0", second],
            "description": "The same cup",
        }
    ]
    assert problems_of(response, shown) == []
    response["relations"][0]["source_refs"] = [third]
    problems = problems_of(response, shown)
    assert codes(problems) == [("$.relations[0].source_refs[0]", "scope")]
    assert problems[0].message == (
        f"{third} is in {third}, which is not a photo of either topic the relation links"
    )


# --- Requests: what a grouping may ask for, and of what -------------------------


SUBJECT = {"subject_ref": "object:cup", "reference_asset_ids": [P01], "description": "The cup"}
MONTAGE = {"topic_ref": "topic:coffee", "asset_ids": [P01], "description": "A collage"}
PAYLOADS = {
    "V03": SUBJECT,
    "V04": SUBJECT,
    "V06": MONTAGE,
    "V07": {"asset_id": P01},
    "V12": {"asset_id": P01, "object_ref": "object:cup"},
}


def request(component_type: str, role: str, payload: dict | None = None, **changes) -> dict:
    """A request item on the wire, scoped to the topic ``coffee`` (the photo
    ``p01`` with the cup), complete; anything may be changed."""
    item = {
        "local_id": "r1",
        "type": component_type,
        "role": role,
        "subject_ref": "object:cup",
        "scope_ref": "topic:coffee",
        "source_refs": [P01],
        "description": "A picture for the topic",
        "visual_constraints": [],
        "priority": "normal",
        "payload": copy.deepcopy(PAYLOADS.get(component_type, {})) if payload is None else payload,
    }
    return item | changes


def with_request(item: dict) -> dict:
    return mutated(
        lambda r: r.__setitem__("requests", [copy.deepcopy(item)]), base=case("pe-05.json")
    )


TYPE_AND_ROLE = sorted(
    (component_type, role)
    for component_type in l2.OFFERED_TYPES
    for role in registry.get(component_type).slot_roles
)


@pytest.mark.parametrize(("component_type", "role"), TYPE_AND_ROLE)
def test_every_type_a_grouping_may_ask_for_passes_with_each_of_its_roles(component_type, role):
    assert problems_of(with_request(request(component_type, role))) == [], (component_type, role)


@pytest.mark.parametrize(
    ("component_type", "role", "payload"),
    [
        ("V01", "hero", {"asset_id": P01}),
        ("V02", "detail", {"asset_id": P01, "object_ref": "object:cup"}),
        ("V05", "character", SUBJECT | {"identity_known": False}),
        ("V08", "scene", {"memory_ref": "memory:m01", "description": "d", "constraints": []}),
        ("V11", "map", {"nodes": [], "edges": [], "schematic": True}),
        ("I04", "number", {"claim_ref": "claim:c", "value": 4, "unit": "EUR", "label": "Price"}),
        ("I06", "palette", {"asset_ids": [P01], "count": 4}),
        ("I09", "comparison", {"basis": "b", "unit": None, "items": []}),
        ("T01", "title", {"text": "Кофе", "source_refs": [P01]}),
        ("T03", "caption", {"text": "чашка кофе", "source_refs": [P01]}),
        ("X99", "detail", {}),
    ],
)
def test_what_a_grouping_may_not_ask_for_is_refused_by_its_type(component_type, role, payload):
    problems = problems_of(with_request(request(component_type, role, payload)))
    assert ("$.requests[0].type", "type") in codes(problems)
    said = next(problem for problem in problems if problem.code == "type")
    assert "it is one of: V03, V04, V06, V07, V12" in said.message


def test_a_place_nobody_supplied_is_refused():
    """PE-05: invented metadata. A map needs places that are evidence; L2
    has no claim and no allowed metadata, so a place in the output is made up."""
    problems = problems_of(case("pe-05_refused_invented_place.json"))
    assert codes(problems) == [("$.requests[0].type", "type")]


def test_a_role_that_is_not_of_the_type_is_refused():
    problems = problems_of(with_request(request("V07", "detail")))
    assert codes(problems) == [("$.requests[0].role", "role")]
    assert "'detail' is not a role of V07; it is one of: hero, scene" in problems[0].message


def test_the_material_of_a_request_comes_from_its_own_scope():
    """PE-05: the collage of the topic ``coffee`` is asked from a photo that
    is not in the topic."""
    problems = problems_of(case("pe-05_refused_outside_topic.json"))
    assert codes(problems) == [("$.requests[0].payload.asset_ids[0]", "scope")]
    assert (
        problems[0].message
        == "asset:p02 is named by the request but is not a photo of topic:coffee"
    )


def test_a_request_scoped_to_one_photo_names_that_photo_only():
    assert problems_of(with_request(request("V07", "hero", {"asset_id": P01}, scope_ref=P01))) == []
    problems = problems_of(with_request(request("V07", "hero", {"asset_id": P02}, scope_ref=P01)))
    assert codes(problems) == [("$.requests[0].payload.asset_id", "scope")]


@pytest.mark.parametrize(
    ("changes", "path"),
    [
        ({"source_refs": [P02]}, "$.requests[0].source_refs[0]"),
        (
            {"payload": SUBJECT | {"reference_asset_ids": [P02]}},
            "$.requests[0].payload.reference_asset_ids[0]",
        ),
        ({"subject_ref": "observation:ob2"}, "$.requests[0].subject_ref"),
        (
            {"payload": {"asset_id": P01, "object_ref": "object:vendor"}},
            "$.requests[0].payload.object_ref",
        ),
    ],
    ids=["source", "reference", "subject", "object"],
)
def test_every_photo_a_request_names_is_a_photo_of_its_scope(changes, path):
    component_type, role = ("V12", "artifact") if path.endswith("object_ref") else ("V03", "detail")
    problems = problems_of(with_request(request(component_type, role) | changes))
    assert [(problem.path, problem.code) for problem in problems] == [(path, "scope")], [
        problem.as_json() for problem in problems
    ]


def test_the_header_illustration_names_the_topic_it_is_scoped_to():
    item = request("V06", "header_art", MONTAGE | {"topic_ref": "topic:vendor"})
    problems = problems_of(with_request(item))
    assert codes(problems) == [("$.requests[0].payload.topic_ref", "scope")]
    assert problems[0].message == "the header illustration of a topic names that topic (scope_ref)"


@pytest.mark.parametrize(
    ("scope", "code"),
    [
        ("topic:ghost", "ref"),
        ("funnel:trip_context", "scope"),
        ("memory:m01", "scope"),
        ("asset:somewhere_else", "scope"),
    ],
)
def test_a_scope_that_is_no_topic_of_the_answer_nor_photo_of_the_corpus_is_refused(scope, code):
    problems = problems_of(with_request(request("V03", "detail", scope_ref=scope)))
    assert codes(problems) == [("$.requests[0].scope_ref", code)], [
        problem.as_json() for problem in problems
    ]


@pytest.mark.parametrize(
    ("changes", "path", "named"),
    [
        ({"subject_ref": "object:ghost"}, "$.requests[0].subject_ref", "object:ghost"),
        ({"subject_ref": "answer:a05"}, "$.requests[0].subject_ref", "answer:a05"),
        (
            {"source_refs": ["asset:somewhere_else"]},
            "$.requests[0].source_refs[0]",
            "asset:somewhere_else",
        ),
        (
            {"payload": SUBJECT | {"subject_ref": "topic:ghost"}},
            "$.requests[0].payload.subject_ref",
            "topic:ghost",
        ),
    ],
)
def test_a_reference_of_a_request_is_in_the_corpus_or_a_topic_of_the_answer(changes, path, named):
    """AC06, fake object: unknown refs fail safely."""
    problems = problems_of(with_request(request("V03", "detail") | changes))
    assert [(problem.path, problem.code) for problem in problems] == [(path, "ref")], [
        problem.as_json() for problem in problems
    ]
    assert named in problems[0].message


def test_a_placeholder_of_l3_is_written_nowhere_in_an_output_of_l2():
    item = request("V03", "detail", SUBJECT | {"subject_ref": "claim:option0"})
    assert ("$.requests[0].payload.subject_ref", "placeholder") in codes(
        problems_of(with_request(item))
    )


# --- Too large to be complete: it fails, it is not cut --------------------------


@pytest.mark.parametrize(
    "change",
    [
        lambda r: r["topics"].extend(  # 201 topics: one more than the contract allows
            cover([P01], [[P01]] * 201)["topics"][1:]
        ),
        lambda r: r["requests"].extend([request("V07", "hero")] * 400),  # 401 with the example's
        lambda r: r["topics"][0].__setitem__("asset_ids", [P01] * 201),
        lambda r: r["topics"][0].__setitem__("title", "Д" * 201),
    ],
    ids=["201 topics", "401 requests", "201 photos in a topic", "title of 201 characters"],
)
def test_what_is_over_a_limit_of_the_contract_is_refused_whole_and_never_cut(change):
    response = mutated(change)
    before = copy.deepcopy(response)
    problems = problems_of(response)
    # The contract names the list or the text that is too long ...
    assert [problem.code for problem in problems].count("length") == 1, [
        problem.as_json() for problem in problems
    ]
    # ... and nothing was taken out of the output to make it pass: it is
    # refused as it is, and it is what it was.
    assert response == before


@pytest.mark.parametrize(
    ("at_the_limit", "one_more"),
    [
        (
            lambda r: r["topics"].extend(cover([P01], [[P01]] * 200)["topics"][1:]),
            lambda r: r["topics"].extend(cover([P01], [[P01]] * 201)["topics"][1:]),
        ),
        (
            lambda r: r["requests"].extend([request("V07", "hero")] * 399),
            lambda r: r["requests"].extend([request("V07", "hero")] * 400),
        ),
        (
            lambda r: r["topics"][0].__setitem__("asset_ids", [P01] * 200),
            lambda r: r["topics"][0].__setitem__("asset_ids", [P01] * 201),
        ),
    ],
    ids=["200 topics", "400 requests", "200 photos in a topic"],
)
def test_the_limit_itself_is_allowed_and_one_more_is_refused(at_the_limit, one_more):
    """Exactly at a limit of the contract an output passes that limit; one
    item more is refused -- and never cut back to the limit."""
    assert "length" not in {problem.code for problem in problems_of(mutated(at_the_limit))}
    assert "length" in {problem.code for problem in problems_of(mutated(one_more))}


def test_an_output_over_what_the_host_reads_is_refused_and_not_read_in_part():
    big = json.dumps(cover([P01])).encode("utf-8")
    with pytest.raises(NotAnObject) as caught:
        parse_output(big, limit=len(big) - 1)
    assert caught.value.problems[0].code == "too_large"
    assert "at most" in caught.value.problems[0].message
    assert parse_output(big, limit=DEFAULT_LIMIT)["topics"]  # the same output, whole, is read


# --- The rule of the records for the texts an output carries ---------------------


@pytest.mark.parametrize(
    ("change", "path", "code_point"),
    [
        (lambda r: r["topics"][0].__setitem__("title", "Еда\x00"), "$.topics[0].title", "U+0000"),
        (
            lambda r: r["topics"][0].__setitem__("summary", "Что объединяет\x1f"),
            "$.topics[0].summary",
            "U+001F",
        ),
        (
            lambda r: r["relations"].append(relation(description="Одна и та же чашка\x1f")),
            "$.relations[0].description",
            "U+001F",
        ),
        # A surrogate cannot be stored, and comes back from a cut output.
        (
            lambda r: r["topics"][0].__setitem__("summary", "Что объединяет \ud800 снимки"),
            "$.topics[0].summary",
            "U+D800",
        ),
    ],
    ids=["title", "summary", "relation description", "surrogate"],
)
def test_a_text_that_cannot_be_stored_is_named_by_the_validators_of_the_answer(
    change, path, code_point
):
    """The rule the records apply when they write a title, a summary or a
    relation description is said here as well (ADR-0038): the gateway runs
    the validators on the answer, so a character that cannot be stored is
    named, with its code point, before anything is written or another call is
    paid for."""
    problems = problems_of(mutated(change, base=two_topics(handoff.example("l2"))))
    [found] = [problem for problem in problems if problem.path == path]
    assert found.code == "text"
    assert found.message.endswith(f"holds {code_point}, a character that cannot be stored")


def test_the_line_breaks_a_record_keeps_are_allowed():
    response = mutated(
        lambda r: r["topics"][0].__setitem__("summary", "Кофе\nулица\tпродавец\r"),
    )
    assert problems_of(response) == []


def test_a_format_character_is_kept_as_typed():
    """The zero-width joiner of a family emoji, the soft hyphen and the
    zero-width space are a person's text: they are kept as they were typed
    (ADR-0038)."""
    joined = "Семья 👨\u200d👩\u200d👧"
    response = mutated(lambda r: r["topics"][0].__setitem__("title", joined))
    assert problems_of(response) == []
    response = mutated(
        lambda r: r["topics"][0].__setitem__("summary", "Кофе\u200b — кофе\xad — кофе\u200e"),
    )
    assert problems_of(response) == []


@pytest.mark.parametrize(
    ("character", "code_point"),
    [
        ("\x1f", "U+001F"),
        ("\x00", "U+0000"),
        ("\u202e", "U+202E"),
        ("\ud800", "U+D800"),
    ],
    ids=["u001f", "u0000", "bidi-control", "surrogate"],
)
def test_a_request_description_that_cannot_be_stored_is_named_with_its_code_point(
    character, code_point
):
    """The rule of a storable text (``unstorable``) for what a request itself
    says: the description of a grouping's request among them, refused with
    the code point the refusal names (ADR-0038)."""
    item = request("V03", "detail", description=f"A picture{character}")
    problems = problems_of(with_request(item))
    assert codes(problems) == [("$.requests[0].description", "text")]
    assert problems[0].message == (
        f"description holds {code_point}, a character that cannot be stored"
    )


def test_a_payload_text_that_cannot_be_stored_is_named_where_it_is():
    item = request("V06", "header_art", MONTAGE | {"description": "A collage\x00"})
    problems = problems_of(with_request(item))
    assert codes(problems) == [("$.requests[0].payload.description", "text")]
    assert problems[0].message == "description holds U+0000, a character that cannot be stored"


def test_a_visual_constraint_that_cannot_be_stored_is_named():
    item = request("V03", "detail", visual_constraints=["sharp\x1f"])
    problems = problems_of(with_request(item))
    assert codes(problems) == [("$.requests[0].visual_constraints[0]", "text")]
    assert problems[0].message == (
        "visual constraint holds U+001F, a character that cannot be stored"
    )


# --- What the contract of L2 has no room for ---------------------------------------


def test_an_unknown_field_is_named_where_it_is():
    response = mutated(lambda r: r["topics"][0].__setitem__("date", "2024-05-01"))
    assert codes(problems_of(response)) == [("$.topics[0].date", "unknown_field")]


def test_every_problem_of_the_envelope_is_kept():
    """A member the contract has no room for is reported by the envelope, and
    the rules of the role add nothing to it."""
    response = mutated(lambda r: r.__setitem__("timeline", []))
    assert (
        [problem.as_json() for problem in problems_of(response)]
        == [problem.as_json() for problem in envelope_problems("l2", response)]
        == [
            {
                "path": "$.timeline",
                "code": "unknown_field",
                "message": "timeline: not a field of this object",
            }
        ]
    )


def test_a_date_or_a_place_nobody_supplied_has_no_field_to_go_in():
    """AC06: no required date/GPS -- and no field for an invented one."""
    assert set(handoff.example("l2")["topics"][0]) == {
        "local_id",
        "title",
        "summary",
        "asset_ids",
        "object_ids",
    }


# --- The cases of ``evals/prompt_cases.json`` that are L2's ----------------------


def test_the_cases_are_the_three_of_the_evaluation_kit_with_their_split():
    assert [(found["id"], found["split"]) for found in cases()] == [
        ("PE-04", "dev"),
        ("PE-05", "dev"),
        ("PE-06", "holdout"),
    ]
    # Every file of the folder is named by a case; nothing lies around unlabelled.
    named = {"cases.json", "README.md"}
    for found in cases():
        named.update(found.get("accepted", []))
        named.update(refused["file"] for refused in found["refused"] if "file" in refused)
        assert found["semantic"].endswith("not_run"), found["id"]
    assert fixture_files() == named


@pytest.mark.parametrize("found", cases(), ids=lambda found: found["id"])
def test_an_output_of_a_case_is_accepted_or_refused_where_the_case_says(found):
    for name in found.get("accepted", []):
        assert problems_of(case(name)) == [], name
    for refused in found["refused"]:
        if "file" in refused:
            problems = problems_of(case(refused["file"]))
            assert (refused["path"], refused["code"]) in codes(problems), refused


def test_the_prompt_was_not_changed_to_make_a_case_pass():
    """The holdout case (PE-06) is run against the baseline and nothing else:
    the prompts are the v1.3 baseline, byte for byte."""
    assert l2.PROMPT_VERSION == BASELINE_PROMPT_VERSION
    assert len(l2.config_version(MODEL)) == 64


def test_the_validator_of_the_gateway_is_the_one_of_the_layer():
    assert list(l2.validator(SHOWN)(handoff.example("l2"))) == []
    problems = list(l2.validator(SHOWN)(n02()))
    assert [problem.as_json() for problem in problems] == [
        problem.as_json() for problem in problems_of(n02())
    ]
    assert problems[0].code == "coverage"
