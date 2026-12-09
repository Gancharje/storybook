"""The input of the plan: the prompt the model is given for a snapshot.

The system message is the two prompt files of the handoff, as they were
copied, followed by what the contract asks to supply with them; the user
message is the snapshot as data. The snapshots are synthetic (see
``test_editorial_plan.py``). Nothing here opens the database and nothing is
sent anywhere.
"""

import hashlib
import json
from types import MappingProxyType

import pytest

from tests import handoff
from travelbook.contracts import loader
from travelbook.core.errors import ApiError
from travelbook.editorial.assembly import (
    CUT_LADDER,
    INPUT_CHAR_BUDGET,
    KEEP_CHARS,
    OPERATION,
    SELECTOR,
    PlanInput,
    build_input,
    prompt_version,
    system_text,
)
from travelbook.editorial.models import InputMode
from travelbook.editorial.snapshot import KEYS, Snapshot, thaw
from travelbook.gateway import config as gateway_config
from travelbook.gateway.completer import estimate as gateway_estimate
from travelbook.gateway.interface import Prompt

FIXTURES = handoff.FIXTURES / "editorial"
PROMPTS = handoff.ROOT / "travelbook/contracts/prompts"
SENTENCE = "Мы шли по улице и считали фонари. "


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_bytes())


def sparse() -> dict:
    return fixture("sparse_snapshot")


def rich() -> dict:
    return fixture("rich_snapshot")


def serialized(snapshot: dict) -> str:
    """The snapshot as it is sent: the twelve keys of the contract, as one
    JSON object, as compact as it goes, keys in order."""
    return json.dumps(
        {key: snapshot[key] for key in KEYS},
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def frozen(value):
    """A read-only copy: mappings and tuples."""
    if isinstance(value, dict):
        return MappingProxyType({key: frozen(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(frozen(item) for item in value)
    return value


def large(photos: int = 60, length: int = 400) -> dict:
    """The rich snapshot with many photos and answers whose text is long."""
    text = (SENTENCE * 1_000)[:length]
    snapshot = rich()
    snapshot["photo_descriptions"] += [
        {
            "asset_ref": f"asset:p{number:03d}",
            "description": f"Фото {number}. " + text,
            "observations": [],
            "object_refs": [],
        }
        for number in range(10, 10 + photos)
    ]
    snapshot["raw_answers"] += [
        {"answer_ref": f"answer:b{number:02d}", "status": "answered", "text": "Ответ. " + text}
        for number in range(photos)
    ]
    return snapshot


def refused(function, *args, **kwargs) -> ApiError:
    with pytest.raises(ApiError) as caught:
        function(*args, **kwargs)
    return caught.value


def smallest_budget(snapshot: dict) -> int:
    """The smallest bound, to a character, at which the snapshot still fits."""
    low, high = 1, len(serialized(snapshot))
    while high - low > 1:
        middle = (low + high) // 2
        try:
            build_input(snapshot, budget=middle)
            high = middle
        except ApiError:
            low = middle
    return high


def manifests(snapshot: dict) -> dict[str, tuple[int, object]]:
    """The input at three bounds at which ``snapshot`` goes as a manifest:
    the smallest one that fits, the largest one that is not complete, and one
    in between. ``(bound, input)`` for each."""
    tight = smallest_budget(snapshot)
    loose = len(serialized(snapshot)) - 1
    found = {}
    for name, bound in (("tight", tight), ("middle", (tight + loose) // 2), ("loose", loose)):
        source = build_input(snapshot, budget=bound)
        assert source.input_mode == InputMode.MANIFEST, (name, bound)
        found[name] = (bound, source)
    return found


# --- The system message ----------------------------------------------------------


def test_the_system_message_is_the_two_prompt_files_and_what_is_supplied_with_them():
    common, role = loader.prompt("common")[0], loader.prompt("l5_plan")[0]
    system = system_text()
    assert system.startswith(common + "\n\n" + role + "\n\n")
    # The two files are the copied ones, as their bytes were read.
    assert common == (PROMPTS / "common.md").read_bytes().decode("utf-8")
    assert role == (PROMPTS / "l5_plan.md").read_bytes().decode("utf-8")
    # What follows is three labelled lines: the output schema, the text types
    # with their roles, and the version of the prompt.
    supplied = system[len(common) + len(role) + 4 :]
    schema_line, types_line, version_line = supplied.split("\n\n")
    assert schema_line.startswith("Output schema (urn:travelbook:l5_plan:v1):\n")
    assert json.loads(schema_line.split("\n", 1)[1]) == thaw(loader.schema("l5_plan"))
    assert types_line.startswith("Text types and the roles each may take:\n")
    assert json.loads(types_line.split("\n", 1)[1]) == {
        "T01": ["title"],
        "T02": ["intro"],
        "T03": ["caption"],
        "T04": ["caption"],
        "T05": ["impression", "caption", "sensory"],
        "T06": ["quote"],
        "T07": ["story", "story_2"],
        "T08": ["speech"],
        "T09": ["meta"],
        "T10": ["title", "pull"],
    }
    assert version_line == f"Prompt version: {prompt_version()}"


def test_nothing_is_added_to_the_prompts_and_no_motif_is_forced():
    """Outside the three labelled lines the system message holds nothing but
    the two prompt files: no instruction was written here, and the schema is
    the only place that names a motif."""
    contract = json.dumps(thaw(loader.schema("l5_plan")), ensure_ascii=False)
    system = system_text()
    for word in ("motif", "chronology", "template", "coordinates", "page"):
        in_the_files = sum(loader.prompt(name)[0].count(word) for name in ("common", "l5_plan"))
        assert system.count(word) == in_the_files + contract.count(word), word
    assert "SYNTHETIC TEST ONLY" not in system  # nothing of a snapshot is in the rules


def test_the_prompt_version_is_the_hash_of_the_two_copied_prompt_files():
    recorded = handoff.baseline()
    assert prompt_version() == "+".join(
        recorded[f"prompts/runtime/{name}.md"] for name in ("common", "l5_plan")
    )
    assert prompt_version() == "+".join(
        handoff.sha256(PROMPTS / f"{name}.md") for name in ("common", "l5_plan")
    )
    left, right = prompt_version().split("+")
    assert len(left) == len(right) == 64


# --- A snapshot that fits goes complete -------------------------------------------


def test_a_complete_snapshot_is_sent_as_it_is():
    source = build_input(sparse())
    assert isinstance(source, PlanInput)
    assert (source.input_mode, source.compaction) == (InputMode.COMPLETE, None)
    assert json.loads(source.user) == {key: sparse()[key] for key in KEYS}
    assert source.user == serialized({key: sparse()[key] for key in KEYS})
    assert source.system == system_text()
    assert source.prompt_version == prompt_version()
    assert source.schema_digest == loader.digest("l5_plan")
    assert source.schema_digest == handoff.baseline()["contracts/l5_plan.schema.json"]


def test_only_the_twelve_keys_of_the_contract_are_sent():
    """Whatever else the builder returned is not sent: the fixtures carry a
    ``label``, and it does not reach the model -- complete, not as a
    manifest."""
    source = build_input(sparse())
    sent = json.loads(source.user)
    assert set(sent) == set(KEYS)
    assert "label" not in sent and "SYNTHETIC TEST ONLY" not in source.user

    snapshot = large()
    _bound, source = manifests(snapshot)["loose"]
    assert source.input_mode == InputMode.MANIFEST
    assert set(json.loads(source.user)["snapshot"]) == set(KEYS)
    assert "label" not in json.loads(source.user)["snapshot"]


def test_the_input_hash_is_the_hash_of_what_was_sent_as_data():
    source = build_input(rich())
    assert source.input_hash == sha256(source.user)
    assert len(source.input_hash) == 64
    assert source.input_hash != build_input(sparse()).input_hash


def test_the_prompt_the_gateway_is_asked():
    prompt = build_input(rich()).prompt()
    assert isinstance(prompt, Prompt)
    assert prompt.operation == OPERATION
    assert prompt.prompt_version == prompt_version()
    assert prompt.images == ()  # the plan is text only
    assert prompt.selector == SELECTOR
    assert json.loads(prompt.user)["language"] == "ru"  # the language travels with the data
    assert prompt.system.startswith("You are a functional role of TravelBook")


def test_the_same_snapshot_is_always_the_same_input():
    first = build_input(rich())
    assert build_input(rich()).input_hash == first.input_hash
    # The order of the keys and a read-only copy change nothing.
    reordered = {key: rich()[key] for key in reversed(list(rich()))}
    assert build_input(reordered).user == first.user
    assert build_input(frozen(rich())).user == first.user


def test_the_snapshot_a_plan_is_checked_against_is_the_one_that_was_sent():
    sparse_source, rich_source = build_input(sparse()), build_input(rich())
    assert sparse_source.problems(handoff.example("l5_plan")) == []
    assert rich_source.problems(fixture("rich_plan")) == []
    # Each plan is refused against the other snapshot, and for what that
    # snapshot does not supply.
    assert sparse_source.problems(fixture("rich_plan"))[0].code == "new_ref"
    assert rich_source.problems(handoff.example("l5_plan"))[0].code == "new_ref"


def test_the_bound_must_be_a_positive_number_of_characters():
    for budget in (0, -1, "many", None):
        with pytest.raises(ValueError, match="positive number"):
            build_input(sparse(), budget=budget)


def test_a_snapshot_no_plan_can_be_made_from_makes_no_input():
    error = refused(build_input, {"language": "ru"})
    assert (error.code, error.status) == ("invalid_input", 422)
    assert error.details["problems"][0]["code"] == "missing"


# --- A snapshot that does not fit goes as a compact manifest ----------------------


def test_a_large_snapshot_goes_as_a_manifest_in_which_every_record_stays():
    snapshot = large()
    complete = serialized(snapshot)
    for name, (bound, source) in manifests(snapshot).items():
        assert len(complete) > bound, name
        assert len(source.user) <= bound, name
        assert source.input_hash == sha256(source.user)

        sent = json.loads(source.user)
        assert set(sent) == {"compact", "snapshot"}
        facts = sent["compact"]
        assert facts["snapshot_chars"] == len(complete)
        assert facts["input_bound_chars"] == bound
        assert facts["cut_after_chars"] in CUT_LADDER
        assert facts["long_text"] == {
            "beginning": "the first characters of a long text",
            "total_chars": "the length of the whole text",
        }
        # Nothing was dropped: every reference the snapshot supplies is still
        # there, and every record is still in its collection.
        assert all(str(ref) in source.user for ref in Snapshot(snapshot).usable), name
        assert [item["asset_ref"] for item in sent["snapshot"]["photo_descriptions"]] == [
            item["asset_ref"] for item in snapshot["photo_descriptions"]
        ], name
        # What was cut is written next to the beginning, and the host keeps
        # the account of it: the truncation is not silent.
        assert facts["texts_cut"] == source.compaction["texts_cut"] > 0, name
        assert source.compaction == facts | {"snapshot_hash": sha256(complete)}, name


def test_the_less_room_the_more_is_cut_down_to_the_floor():
    snapshot = large()
    snapshot["photo_descriptions"][0]["where"] = "у" * KEEP_CHARS
    snapshot["photo_descriptions"][0]["note"] = "я" * (KEEP_CHARS + 1)
    found = manifests(snapshot)
    cuts = [
        json.loads(source.user)["compact"]["cut_after_chars"] for _bound, source in found.values()
    ]
    # tight, middle, loose: the more room, the longer the beginnings, down to
    # KEEP_CHARS at the smallest bound.
    assert cuts == sorted(cuts), cuts
    assert cuts[0] < cuts[-1]
    # At the smallest bound that fits, a long text keeps its beginning of
    # KEEP_CHARS characters: nothing is cut down to nothing.
    _bound, tight = found["tight"]
    assert json.loads(tight.user)["compact"]["cut_after_chars"] == CUT_LADDER[-1] == KEEP_CHARS
    photo = json.loads(tight.user)["snapshot"]["photo_descriptions"][0]
    # A text of at most KEEP_CHARS characters is never cut; a longer one
    # keeps the first KEEP_CHARS of itself.
    assert photo["where"] == "у" * KEEP_CHARS
    assert photo["note"] == {"beginning": "я" * KEEP_CHARS, "total_chars": KEEP_CHARS + 1}
    assert all(str(ref) in tight.user for ref in Snapshot(snapshot).usable)


def test_a_long_text_is_cut_to_its_beginning_with_its_whole_length_beside_it():
    snapshot = large(photos=6, length=400)
    _bound, source = manifests(snapshot)["loose"]
    sent = json.loads(source.user)
    cut = sent["compact"]["cut_after_chars"]
    whole = snapshot["photo_descriptions"][-1]
    assert sent["snapshot"]["photo_descriptions"][-1] == whole | {
        "description": {
            "beginning": whole["description"][:cut],
            "total_chars": len(whole["description"]),
        }
    }
    # A status is a short text and is never cut.
    assert {answer["status"] for answer in sent["snapshot"]["raw_answers"]} == {"answered"}


def test_the_records_the_user_protected_stay_whole():
    snapshot = large()
    _bound, source = manifests(snapshot)["loose"]
    sent = json.loads(source.user)
    assert sent["compact"]["shown_in_full"] == ["asset:p03", "memory:m02"]
    memories = {item["memory_ref"]: item for item in sent["snapshot"]["memories"]}
    assert memories["memory:m02"] == snapshot["memories"][1]
    photos = {item["asset_ref"]: item for item in sent["snapshot"]["photo_descriptions"]}
    assert photos["asset:p03"] == snapshot["photo_descriptions"][2]
    # A photo nobody protected is cut like the others.
    assert set(photos["asset:p010"]["description"]) == {"beginning", "total_chars"}


def test_a_protected_record_too_large_to_fit_is_cut_like_the_others_and_said_so():
    snapshot = large()
    summary = SENTENCE * 1_100
    snapshot["memories"][1]["summary"] = summary
    # The smallest bound at which the snapshot fits cannot hold the whole story.
    _bound, source = manifests(snapshot)["tight"]
    sent = json.loads(source.user)
    assert sent["compact"]["shown_in_full"] == []
    story = next(
        item for item in sent["snapshot"]["memories"] if item["memory_ref"] == "memory:m02"
    )
    assert story["summary"]["total_chars"] == len(summary)
    assert set(story["summary"]) == {"beginning", "total_chars"}


def test_a_plan_is_still_checked_against_the_whole_snapshot():
    """What was cut for the model is not lost for the check: the references
    are those of the complete snapshot."""
    snapshot = large(photos=4, length=600)
    _bound, source = manifests(snapshot)["tight"]
    assert source.input_mode == InputMode.MANIFEST
    assert source.problems(fixture("rich_plan")) == []
    # A record the model saw only as the beginning of is supplied.
    left_out = fixture("rich_plan") | {"exclusions": [{"ref": "answer:b03", "reason": "…"}]}
    assert source.problems(left_out) == []
    invented = fixture("rich_plan") | {"exclusions": [{"ref": "answer:b99", "reason": "…"}]}
    assert [problem.code for problem in source.problems(invented)] == ["new_ref"]


def test_a_snapshot_that_fits_not_even_compact_is_refused_before_anything_is_asked():
    snapshot = large()
    error = refused(build_input, snapshot, budget=100)
    assert (error.code, error.status) == ("invalid_input", 422)
    assert error.details == {
        "characters": len(serialized(snapshot)),
        "bound": 100,
        "cut_after_chars": KEEP_CHARS,
    }
    # The reason says the count against the bound, in words as well.
    assert str(len(serialized(snapshot))) in error.message
    assert "against a bound of 100" in error.message


# --- The ladder of a full trip ----------------------------------------------------


def two_hundred_photos() -> dict:
    """A synthetic trip of 200 photos, as the load of spec/01 goes: every
    description and half of the answers carry a long text."""
    text = SENTENCE * 40  # 1,520 characters
    snapshot = rich()
    snapshot["photo_descriptions"] = [
        {
            "asset_ref": f"asset:p{number:03d}",
            "description": f"Фото {number}. " + text,
            "observations": [],
            "object_refs": [],
        }
        for number in range(1, 201)
    ]
    snapshot["raw_answers"] += [
        {"answer_ref": f"answer:b{number:03d}", "status": "answered", "text": "Ответ. " + text}
        for number in range(10, 110)
    ]
    return snapshot


def at_each_rung(snapshot: dict):
    """``(cut, bound, input)`` for every manifest the walk builds, and the
    bound at which nothing fits any more. Each bound is one character below
    the manifest before it; the facts name the bound, so a rung can appear
    at a few neighbouring bounds, and the first manifest of each rung is
    the one the test reads."""
    bound = len(serialized(snapshot)) - 1
    found = []
    while True:
        try:
            source = build_input(snapshot, budget=bound)
        except ApiError:
            return found, bound
        cut = json.loads(source.user)["compact"]["cut_after_chars"]
        found.append((cut, bound, source))
        bound = len(source.user) - 1


def test_the_ladder_of_a_200_photo_trip_holds_the_bound_and_the_floor():
    """The trip of 200 photos goes as a manifest at every rung of the
    ladder: the bound holds, no reference and no photo is dropped, and the
    share of the text the model still reads is exactly the one the rung
    promises -- at the last rung, KEEP_CHARS of every beginning, never
    nothing."""
    snapshot = two_hundred_photos()
    whole = len(serialized(snapshot))
    descriptions = [item["description"] for item in snapshot["photo_descriptions"]]
    total = sum(len(text) for text in descriptions)
    found, dead_bound = at_each_rung(snapshot)

    first_of_rung: dict[int, tuple[int, object]] = {}
    for cut, bound, source in found:
        first_of_rung.setdefault(cut, (bound, source))
    assert list(first_of_rung) == list(CUT_LADDER)
    for cut, (bound, source) in first_of_rung.items():
        assert len(source.user) <= bound
        assert source.input_mode == InputMode.MANIFEST
        sent = json.loads(source.user)["snapshot"]
        # Nothing is dropped: every photo is there, and every reference the
        # snapshot supplies is still named in what was sent.
        assert [item["asset_ref"] for item in sent["photo_descriptions"]] == [
            item["asset_ref"] for item in snapshot["photo_descriptions"]
        ]
        assert all(str(ref) in source.user for ref in Snapshot(snapshot).usable)
        # The share of the text left is the one the rung keeps: a text keeps
        # min(cut, its length) characters, and the length of the whole is
        # said next to it.
        kept = 0
        for item in sent["photo_descriptions"]:
            description = item["description"]
            if isinstance(description, dict):
                assert set(description) == {"beginning", "total_chars"}
                assert len(description["beginning"]) == min(cut, description["total_chars"])
                kept += len(description["beginning"])
            else:
                kept += len(description)
        assert kept == sum(min(cut, len(text)) for text in descriptions)
        assert kept / total == sum(min(cut, len(text)) for text in descriptions) / total
    # The last rung keeps KEEP_CHARS of a beginning and no bound below it
    # fits: nothing is sent, nothing is paid.
    last_cut, _bound, last = found[-1]
    assert last_cut == KEEP_CHARS
    tight = json.loads(last.user)["snapshot"]["photo_descriptions"][0]["description"]
    assert tight["beginning"] == descriptions[0][:KEEP_CHARS]
    with pytest.raises(ApiError) as caught:
        build_input(snapshot, budget=dead_bound)
    error = caught.value
    assert (error.code, error.status) == ("invalid_input", 422)
    assert error.details["characters"] == whole
    assert error.details["bound"] == dead_bound
    assert error.details["cut_after_chars"] == KEEP_CHARS
    assert "against a bound of" in error.message


def test_the_input_bound_stays_within_the_context_the_snapshot_prices():
    """The character bound of the plan against the model the dated snapshot
    prices for ``l5_plan`` -- the row of ``deepseek:v4@flash`` (snapshot
    ``1.1-candidate-2026-12-05``, prices 0.076 and 0.153 USD per million
    tokens, source ``https://runware.ai/models/deepseek-v4-flash``). The
    gateway estimates one token per UTF-8 byte of the messages, framing on
    top, and reserves the output bound beside the input: at the input bound,
    the estimate of a maximal input stays inside the context the snapshot
    documents. A snapshot or a constant that drifts breaks this test."""
    model, capability, prices = gateway_config.check_call(OPERATION)
    assert "deepseek" in model
    assert prices.input_per_million is not None and prices.output_per_million is not None
    assert prices.source == "https://runware.ai/models/deepseek-v4-flash"
    assert prices.version == "1.1-candidate-2026-12-05"
    context = capability.context_tokens_candidate
    assert context is not None

    # The greatest input the plan sends complete: a snapshot that fills the
    # bound to its last characters.
    snapshot = fixture("sparse_snapshot")
    one_answer = {
        "answer_ref": "answer:x0",
        "status": "answered",
        "text": SENTENCE * 30,
    }
    empty = len(json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")))
    whole = len(json.dumps(one_answer, ensure_ascii=False, separators=(",", ":")))
    room = INPUT_CHAR_BUDGET - 2_000 - empty
    snapshot["raw_answers"] = [
        {**one_answer, "answer_ref": f"answer:x{number}"} for number in range(room // whole)
    ]
    source = build_input(snapshot)
    assert source.input_mode == InputMode.COMPLETE
    assert len(source.user) <= INPUT_CHAR_BUDGET

    input_tokens, output_tokens = gateway_estimate(source.prompt())
    assert input_tokens + output_tokens <= context
