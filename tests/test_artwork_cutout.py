"""The cutout (V02): the mask is checked before anything is called a cutout,
and a local model is used only under a license this build may use.

No segmentation model runs in a test, and none runs in this build: a
stand-in (``tests/tools/photos.py``, SYNTHETIC TEST ONLY) draws a mask the way
a model would give one, and a cache directory is filled the way a deployment
fills one. What is real in every test is what is being tested: the validation
of a mask and of an alpha, the license gate of the cache, and the fallback --
with no segmenter there is no cutout, and nothing stands in for one.
"""

import json
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from tests.tools import photos as P
from travelbook.artwork import capabilities, images, segmentation

SIZE = images.Size(400, 300)
# In pixels of ``SIZE``: (160, 90, 248, 216) -- the green block of the synthetic photo.
CUP = images.Region(0.40, 0.30, 0.62, 0.72, "object:cup", protected=True)
BOX = images.pixels(CUP, SIZE)


def mask(paint) -> Image.Image:
    """A mask of the size of the picture, with ``paint`` drawing on it."""
    drawn = Image.new("L", (SIZE.width, SIZE.height), 0)
    paint(ImageDraw.Draw(drawn))
    return drawn


def ellipse(draw) -> None:
    draw.ellipse(BOX, fill=255)


def refused(function, *args, **kwargs) -> str:
    with pytest.raises(images.Refused) as caught:
        function(*args, **kwargs)
    return str(caught.value)


# --- The mask ---------------------------------------------------------------------


NOT_NAMED = "the license file does not name a license this build may use"
NOT_USED = "is not a license this build may use a model under"
OUT_OF_RANGE = "a mask value is out of range: a shade is a whole number from 0 to 255"


def test_a_mask_is_the_size_of_the_picture_and_its_shades_are_in_range():
    good = mask(ellipse)
    assert segmentation.mask_problems(good, SIZE) == []
    assert segmentation.mask_problems(good.tobytes(), SIZE) == []
    assert segmentation.mask_problems(list(good.tobytes()), SIZE) == []
    assert segmentation.mask_problems(good.convert("1"), SIZE) == []
    assert segmentation.mask_image(good.tobytes(), SIZE).tobytes() == good.tobytes()

    picture = SIZE.width * SIZE.height
    cases = [
        (
            mask(ellipse).crop((0, 0, 399, 300)),
            "the mask is 399 × 300 pixels; the picture is 400 × 300",
        ),
        (b"\0" * 10, f"the mask has 10 values; the picture has {picture} pixels"),
        ([0] * 10, f"the mask has 10 values; the picture has {picture} pixels"),
        ([0] * (picture - 1) + [256], OUT_OF_RANGE),
        ([0] * (picture - 1) + [-1], OUT_OF_RANGE),
        ([0] * (picture - 1) + [1.5], OUT_OF_RANGE),
        ([0] * (picture - 1) + [True], OUT_OF_RANGE),
        (
            Image.new("RGB", (400, 300)),
            "a mask is an image of shades from 0 to 255 (mode L)",
        ),
        ("no mask", "a mask is an image of shades from 0 to 255, or the shades themselves"),
        (None, "a mask is an image of shades from 0 to 255, or the shades themselves"),
    ]
    for given, message in cases:
        assert segmentation.mask_problems(given, SIZE) == [message], message
        assert refused(segmentation.mask_image, given, SIZE) == message


def test_the_alpha_shows_an_opaque_subject_and_transparency_around_it():
    assert segmentation.alpha_problems(mask(ellipse), CUP) == []

    def elsewhere(draw) -> None:
        ellipse(draw)
        draw.rectangle((0, 0, 9, 9), fill=255)

    # A little in front beyond the box is tolerated: an object reaches past its box.
    assert segmentation.alpha_problems(mask(elsewhere), CUP) == []

    def a_lot_elsewhere(draw) -> None:
        ellipse(draw)
        draw.rectangle((0, 0, 120, 300), fill=255)

    def nearly_everywhere(draw) -> None:
        draw.rectangle((0, 0, 400, 300), fill=255)
        draw.rectangle((5, 5, 6, 6), fill=0)

    def outside_everywhere(draw) -> None:
        ellipse(draw)
        draw.rectangle((0, 0, 400, 89), fill=255)
        draw.rectangle((0, 217, 400, 300), fill=255)

    cases = [
        (mask(lambda draw: None), "nothing is in front of the cutout"),
        (
            mask(lambda draw: draw.rectangle((0, 0, 400, 300), fill=255)),
            "the cutout has no transparency around the subject",
        ),
        (
            mask(lambda draw: draw.ellipse(BOX, fill=100)),
            "the subject is not opaque through its box",
        ),
        (mask(nearly_everywhere), "the whole box is opaque: that is a crop, not a cutout"),
        (mask(outside_everywhere), "the cutout is not transparent around the subject"),
        (mask(a_lot_elsewhere), "the cutout is not transparent around the subject"),
    ]
    for given, message in cases:
        assert segmentation.alpha_problems(given, CUP) == [message], message


def test_a_rectangle_is_a_crop_and_is_never_called_a_cutout():
    rectangle = mask(lambda draw: draw.rectangle(BOX, fill=255))
    assert segmentation.alpha_problems(rectangle, CUP) == [
        "the whole box is opaque: that is a crop, not a cutout"
    ]
    picture = images.decode(P.photo(size=(400, 300), seed=31))
    message = refused(segmentation.cutout, picture, P.StandIn(shape="rectangle"), CUP)
    assert (
        message
        == "the cutout is not a cutout: the whole box is opaque: that is a crop, not a cutout"
    )


def test_a_rectangle_inset_by_a_pixel_is_still_a_crop():
    """A transparent ring around a solid box does not make a subject: the
    mask is read by its shape, not by its border."""
    inset = mask(
        lambda draw: draw.rectangle((BOX[0] + 1, BOX[1] + 1, BOX[2] - 1, BOX[3] - 1), fill=255)
    )
    assert segmentation.alpha_problems(inset, CUP) == [
        "the subject is a rectangle: that is a crop, not a cutout"
    ]
    picture = images.decode(P.photo(size=(400, 300), seed=31))
    assert refused(segmentation.cutout, picture, P.StandIn(shape="rectangle"), CUP).startswith(
        "the cutout is not a cutout: "
    )


# --- The cutout -------------------------------------------------------------------


def test_a_cutout_is_made_by_the_segmenter_and_its_alpha_is_real():
    picture = images.decode(P.photo(size=(400, 300), seed=32))
    stand_in = P.StandIn()
    made = segmentation.cutout(picture, stand_in, CUP, (600, 600))

    assert stand_in.asked == 1 and made.suffix == "png"
    assert made.content_hash == P.sha256(made.data) and made.byte_size == len(made.data)
    shown = P.opened(made.data)
    assert shown.mode == "RGBA" and images.metadata(made.data) == {}
    alpha = shown.getchannel("A")
    assert alpha.getextrema() == (0, 255) and alpha.size == shown.size
    # Opaque through the subject; transparent at its corners, as the ellipse was drawn.
    middle = (made.width // 2, made.height // 2)
    assert alpha.getpixel(middle) == 255
    for corner in (
        (0, 0),
        (made.width - 1, 0),
        (0, made.height - 1),
        (made.width - 1, made.height - 1),
    ):
        assert alpha.getpixel(corner) == 0
    # The subject is the photo's own: the green block the stand-in was pointed at.
    assert P.close(P.mean(shown.convert("RGB"), (30, 43, 58, 83)), P.GREEN, 12)
    # The alpha of the file is the alpha that was validated: the mask's own
    # shade at its own edge, with nothing laid over it afterwards.
    assert alpha.getpixel((0, made.height // 2)) == 255

    assert made.geometry["fit"] == "contain" and made.geometry["crop"] is None
    assert {key: made.geometry[key] for key in ("target", "scale", "below_target")} == {
        "target": [600, 600],
        "scale": 1.0,
        "below_target": True,
    }
    assert {key: made.geometry[key] for key in ("source", "color")} == {
        "source": [400, 300],
        "color": "untagged",
    }
    # The file is what is in front: the box of the object, cut down to it. (The
    # stand-in's ellipse covers the pixel at the far corner of the box as well.)
    assert (made.width, made.height) == (89, 127)
    assert made.geometry["seed"] == pytest.approx([0.0, 0.0, 88 / 89, 126 / 127], abs=1e-6)
    assert {key: made.geometry[key] for key in ("model", "version", "license")} == {
        "model": "stand-in",
        "version": "1",
        "license": "Apache-2.0",
    }
    assert made.geometry["encoder"] == "pillow/" + Image.__version__
    # The same cutout again is the same file.
    assert segmentation.cutout(picture, P.StandIn(), CUP, (600, 600)).data == made.data
    # A place above what the subject has is not made up for: the file stays at
    # its own size, and says it is below its place.
    small = segmentation.cutout(picture, P.StandIn(), CUP, (300, 420))
    assert (small.width, small.height) == (89, 127)
    assert small.geometry["below_target"] is True
    assert P.opened(small.data).getchannel("A").getextrema() == (0, 255)


class Broken:
    """Stand-ins for an adapter that gives something that is no mask."""

    model, version, license = "broken", "0", "MIT"

    def __init__(self, *, raises=False):
        self.raises = raises

    def mask(self, image, seed):
        if self.raises:
            raise RuntimeError("a detail of the adapter that nobody should read")
        return Image.new("L", (10, 10))


@pytest.mark.parametrize(
    ("shape", "message"),
    [
        ("rectangle", "the whole box is opaque: that is a crop, not a cutout"),
        # The mask is a solid rectangle drawn one box lower: it is read as
        # what its shape is.
        ("shifted", "the subject is a rectangle: that is a crop, not a cutout"),
        ("small", "the subject is not opaque through its box"),
        ("nothing", "nothing is in front of the cutout"),
    ],
)
def test_a_cutout_whose_alpha_is_not_valid_is_refused(shape, message):
    picture = images.decode(P.photo(size=(400, 300), seed=33))
    assert refused(segmentation.cutout, picture, P.StandIn(shape=shape), CUP) == (
        "the cutout is not a cutout: " + message
    )


def test_a_mask_of_the_wrong_size_or_an_adapter_that_fails_makes_no_cutout():
    picture = images.decode(P.photo(size=(400, 300), seed=34))
    assert refused(segmentation.cutout, picture, Broken(), CUP) == (
        "the mask is 10 × 10 pixels; the picture is 400 × 300"
    )
    message = refused(segmentation.cutout, picture, Broken(raises=True), CUP)
    assert message == "the segmenter could not cut the object out"
    assert "nobody should read" not in message


def test_the_server_out_of_room_in_the_adapter_is_not_a_refusal():
    """The server running out of room is not the model's doing: MemoryError
    is re-raised, and the attempt is asked again."""

    class Spent:
        model, version, license = "spent", "1", "MIT"

        def mask(self, image, seed):
            raise MemoryError()

    picture = images.decode(P.photo(size=(400, 300), seed=35))
    with pytest.raises(MemoryError):
        segmentation.cutout(picture, Spent(), CUP)


# --- The local model cache --------------------------------------------------------


def test_a_license_is_read_from_what_its_file_says():
    assert segmentation.license_named(P.APACHE) == "Apache-2.0"
    assert segmentation.license_named(P.MIT) == "MIT"
    assert segmentation.license_named(P.BSD_3) == "BSD-3-Clause"
    assert segmentation.license_named(P.BSD_2) == "BSD-2-Clause"
    assert segmentation.license_named(P.SPDX) == "MIT"
    assert segmentation.license_named(P.RESEARCH_ONLY) is None
    assert segmentation.license_named("Apache License\nVersion 1.1\n") is None
    assert segmentation.license_named("SPDX-License-Identifier: GPL-3.0-only\n") is None
    assert segmentation.license_named("") is None
    assert segmentation.ALLOWED_LICENSES == ("MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause")


def test_a_four_clause_license_is_read_as_what_it_is_and_refused():
    """The advertising clause is the fourth's own: a file that carries it
    names BSD-4-Clause, and that is not a license this build may use. The
    clause is found whatever the wrapping: on one line, or wrapped in the
    middle of the sentence."""
    named = segmentation.license_named(P.BSD_4)
    assert named == "BSD-4-Clause" and named not in segmentation.ALLOWED_LICENSES
    one_line = " ".join(P.BSD_4.split())
    assert segmentation.license_named(one_line) == "BSD-4-Clause"
    wrapped = P.BSD_4.replace(
        "All advertising materials mentioning",
        "All advertising\nmaterials\nmentioning",
    )
    assert segmentation.license_named(wrapped) == "BSD-4-Clause"


def test_the_spdx_texts_of_the_two_licences_are_named_right():
    """The text the SPDX list publishes, wrapped as a license file wraps it.
    The neither-the-name clause of the three-clause license ends with the
    phrase its four-clause sibling was looked for by, and is still BSD-3;
    the four-clause one names BSD-4-Clause and is refused. What no license
    names stays refused (fail-closed)."""
    assert segmentation.license_named(P.BSD_3) == "BSD-3-Clause"
    assert segmentation.license_named(P.BSD_3) in segmentation.ALLOWED_LICENSES
    named = segmentation.license_named(P.BSD_4)
    assert named == "BSD-4-Clause" and named not in segmentation.ALLOWED_LICENSES
    assert segmentation.license_named(P.RESEARCH_ONLY) is None


def test_a_wrapped_clause_of_a_three_clause_license_is_still_found():
    """The neither-the-name clause read through a wrap: still BSD-3."""
    wrapped = P.BSD_3.replace(
        "Neither the name of",
        "Neither\nthe name of",
    )
    assert segmentation.license_named(wrapped) == "BSD-3-Clause"


def test_a_license_is_named_at_the_head_of_its_file_and_not_as_a_substring():
    """A clause quoted somewhere in a text names no license: the license's own
    opening words must be the first line of the file."""
    quoted = (
        f"{P.LABEL}: for research only.\n"
        "The text below quotes the MIT license: Permission is hereby granted, "
        "free of charge, to any person obtaining a copy of this software.\n"
    )
    assert segmentation.license_named(quoted) is None
    buried = (
        "A note of the deployment.\n"
        "MIT License\n"
        "\nPermission is hereby granted, free of charge, to any person obtaining a copy "
        "of this software.\n"
    )
    assert segmentation.license_named(buried) is None
    assert segmentation.license_named(f"{P.LABEL}: research only.\nMIT License\n") is None


def test_the_cache_is_looked_at_once_and_nothing_is_hashed_again(
    tmp_path, settings, monkeypatch, adapter
):
    settings.ART_MODEL_CACHE = tmp_path
    P.fill_cache(tmp_path)
    segmentation.refresh()
    seen: list[str] = []
    real = segmentation._hashed

    def counted(path):
        seen.append(Path(path).name)
        return real(path)

    monkeypatch.setattr(segmentation, "_hashed", counted)
    first = segmentation.status()
    second = segmentation.status()
    assert segmentation.available() is not None
    # The weights were hashed once, at the first look; what was found is kept.
    assert seen == ["weights.bin"]
    assert first["segmenter"] == second["segmenter"] == "stand-in@1"


NOT_NAMED = "the license file does not name a license this build may use"
NOT_USED = "is not a license this build may use a model under"


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({}, None),
        ({"license": "MIT", "license_text": P.MIT}, None),
        ({"license": "MIT", "license_text": P.SPDX}, None),
        ({"license": "BSD-3-Clause", "license_text": P.BSD_3}, None),
        ({"license": "BSD-2-Clause", "license_text": P.BSD_2}, None),
        ({"license_file": "LICENSE.txt"}, None),
        # No license file: a model without one is not used.
        ({"license_text": None}, "no license file: a model without one is not used"),
        # A license this build may not use a model under, in the manifest.
        (
            {"license": "CC-BY-NC-4.0", "license_text": P.RESEARCH_ONLY},
            f"'CC-BY-NC-4.0' {NOT_USED}",
        ),
        # A license file that names no allowed license.
        ({"license_text": P.RESEARCH_ONLY}, NOT_NAMED),
        # A license file that names another license than the manifest claims.
        (
            {"license": "MIT", "license_text": P.APACHE},
            "the license file names another license than the manifest",
        ),
        # A manifest that is not there, not JSON, not an object, not complete, not plain.
        ({"manifest": False}, "no manifest"),
        ({"manifest": "not json"}, "the manifest is not a JSON document"),
        ({"manifest": [1, 2]}, "the manifest is not an object"),
        (
            {"manifest": lambda said: said | {"kind": None}},
            "the manifest does not name the model, its kind, its version, its license, "
            "its file and the hash of that file",
        ),
        (
            {"manifest": lambda said: said | {"model_id": "other"}},
            "the model is not in the directory of its id",
        ),
        (
            {"manifest": lambda said: said | {"kind": "a/b"}},
            "a name in the manifest is not a plain name",
        ),
        ({"manifest": lambda said: said | {"license": "Unknown-1.0"}}, "'Unknown-1.0' " + NOT_USED),
        (
            {"manifest": lambda said: said | {"file": "../outside.bin"}},
            "the file of the weights is not a plain name",
        ),
        ({"manifest": lambda said: said | {"file": "missing.bin"}}, "the weights are missing"),
        (
            {"manifest": lambda said: said | {"sha256": "abc"}},
            "the hash of the weights is not a SHA-256",
        ),
        # Weights that are not what the manifest names.
        (
            {"sha256_of": P.sha256(b"not the weights")},
            "the weights are not what the manifest names",
        ),
    ],
)
def test_a_model_is_used_only_with_a_license_file_naming_an_allowed_license(
    tmp_path, changes, reason
):
    directory = fill(tmp_path, **changes)
    checked = segmentation.ModelCache(tmp_path).checked()["stand-in"]
    if reason is not None:
        assert checked == (None, reason)
        assert segmentation.ModelCache(tmp_path).models() == ()
        return
    assert checked == (
        segmentation.Model(
            "stand-in",
            "stand-in",
            "1",
            changes.get("license", "Apache-2.0"),
            directory / "weights.bin",
            P.sha256(P.WEIGHTS),
        ),
        None,
    )
    assert [model.name for model in segmentation.ModelCache(tmp_path).models()] == ["stand-in@1"]


def fill(root, **changes):
    """``fill_cache`` with a manifest of any kind: ``manifest`` may be a
    function that changes the manifest (to be wrong on purpose), a JSON
    document that is no object, a text that is no JSON, or False for none."""
    manifest = changes.pop("manifest", True)
    if callable(manifest):
        return P.fill_cache(root, manifest=manifest, **changes)
    directory = P.fill_cache(root, manifest=manifest is not False, **changes)
    if isinstance(manifest, str | list):
        written = manifest if isinstance(manifest, str) else json.dumps(manifest)
        (directory / "model.json").write_text(written, encoding="utf-8")
    return directory


def test_a_cache_that_is_empty_or_unreadable_simply_has_no_model(tmp_path):
    assert segmentation.ModelCache(tmp_path).checked() == {}
    assert segmentation.ModelCache(tmp_path / "nowhere").checked() == {}
    (tmp_path / "notes.txt").write_text("not a model", encoding="utf-8")
    (tmp_path / "empty").mkdir()
    broken = fill(tmp_path, license_text=None) / "LICENSE"
    broken.write_bytes(b"\xff\xfe\x00")
    assert segmentation.ModelCache(tmp_path).checked() == {
        "empty": (None, "no manifest"),
        "stand-in": (None, "the license file is not a text"),
    }
    # The weights were taken away: the model is not used, and nothing is fetched.
    (tmp_path / "stand-in" / "weights.bin").unlink()
    assert segmentation.ModelCache(tmp_path).checked()["stand-in"] == (
        None,
        "the weights are missing",
    )


# --- What this build has ----------------------------------------------------------


def test_with_no_licensed_model_and_no_adapter_there_is_no_cutout(tmp_path, settings):
    settings.ART_MODEL_CACHE = None
    segmentation.refresh()
    assert segmentation.cache_root() is None and segmentation.available() is None
    assert segmentation.status() == {
        "cache": "not configured",
        "segmenter": None,
        "models": {},
        "adapters": (),
    }
    assert capabilities.current() == capabilities.Profile(capabilities.LOCAL)
    assert not capabilities.current().can("cutout")

    # A model that passes every check, and nothing here that runs it: no
    # segmentation library is in the lock file, so no adapter is registered.
    settings.ART_MODEL_CACHE = tmp_path
    fill(tmp_path)
    segmentation.refresh()
    assert segmentation.adapters() == () and segmentation.available() is None
    assert segmentation.status() == {
        "cache": "configured",
        "segmenter": None,
        "models": {"stand-in": None},
        "adapters": (),
    }
    assert not capabilities.current().can("cutout")


@pytest.fixture
def adapter():
    """The stand-in adapter, registered for the test alone."""
    segmentation.register("stand-in", P.StandIn)
    segmentation.refresh()
    yield P.StandIn
    segmentation.unregister("stand-in", P.StandIn)
    segmentation.refresh()


def test_a_licensed_model_with_an_adapter_is_the_segmenter_and_the_license_decides(
    tmp_path, settings, adapter
):
    settings.ART_MODEL_CACHE = tmp_path
    directory = fill(tmp_path)
    segmenter = segmentation.available()
    assert isinstance(segmenter, P.StandIn)
    assert (segmenter.model, segmenter.version, segmenter.license) == (
        "stand-in",
        "1",
        "Apache-2.0",
    )
    # Looked for once: the weights are hashed when the cache is read, not on every question.
    assert segmentation.available() is segmenter
    assert capabilities.current().can("cutout")
    assert capabilities.current() == capabilities.Profile((*capabilities.LOCAL, "cutout"))
    assert segmentation.status() == {
        "cache": "configured",
        "segmenter": "stand-in@1",
        "models": {"stand-in": None},
        "adapters": ("stand-in",),
    }
    assert str(directory) not in json.dumps(segmentation.status())

    # The same weights with a license this build may not use: not used.
    (directory / "LICENSE").write_text(P.RESEARCH_ONLY, encoding="utf-8")
    segmentation.refresh()
    assert segmentation.available() is None and not capabilities.current().can("cutout")
    assert segmentation.status() == {
        "cache": "configured",
        "segmenter": None,
        "models": {"stand-in": NOT_NAMED},
        "adapters": ("stand-in",),
    }
    # And with no license file at all: not used either.
    (directory / "LICENSE").unlink()
    segmentation.refresh()
    assert segmentation.available() is None
    assert segmentation.status()["models"] == {
        "stand-in": "no license file: a model without one is not used"
    }


def test_the_first_model_by_id_that_may_be_used_is_the_one(tmp_path, settings, adapter, caplog):
    settings.ART_MODEL_CACHE = tmp_path
    fill(tmp_path, model_id="aaa-research", license_text=P.RESEARCH_ONLY)
    fill(tmp_path, model_id="bbb-kinda", kind="other-kind")
    fill(tmp_path, model_id="ccc-good", license="MIT", license_text=P.MIT)
    segmenter = segmentation.available()
    assert isinstance(segmenter, P.StandIn) and segmenter.model == "ccc-good"
    assert segmentation.status()["models"] == {
        "aaa-research": NOT_NAMED,
        "bbb-kinda": None,
        "ccc-good": None,
    }

    # An adapter that cannot start its model is not an error: the next model
    # is tried, and nothing of the adapter's error is written anywhere.
    class Exploding(P.StandIn):
        def __init__(self, model):
            raise RuntimeError("a detail of the adapter")

    segmentation.register("other-kind", Exploding)
    try:
        segmentation.refresh()
        exploding = segmentation.available()
        assert isinstance(exploding, P.StandIn) and exploding.model == "ccc-good"
    finally:
        segmentation.unregister("other-kind", Exploding)
    segmentation.refresh()


def test_one_kind_of_model_has_one_adapter(settings, tmp_path):
    with pytest.raises(ValueError, match="another adapter already runs models of kind"):
        segmentation.register("kind", P.StandIn)
        segmentation.register("kind", dict)
    segmentation.unregister("kind", list)  # not the one that registered: nothing happens
    assert segmentation.adapters() == ("kind",)
    segmentation.unregister("kind", P.StandIn)
    assert segmentation.adapters() == ()


def test_the_messages_of_the_cache_name_no_path(tmp_path, settings):
    settings.ART_MODEL_CACHE = tmp_path / "a-private-place"
    fill(tmp_path / "a-private-place", license_text=P.RESEARCH_ONLY)
    words = json.dumps(segmentation.status())
    assert "a-private-place" not in words
    for _model, reason in segmentation.ModelCache(tmp_path).checked().values():
        assert reason is None or str(tmp_path) not in reason
