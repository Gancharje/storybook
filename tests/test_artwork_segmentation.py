"""Synthetic segmentation masks: no model download, provider, or real media."""

import multiprocessing
import os
import signal
from dataclasses import replace
from functools import partial
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from time import sleep

import pytest
from PIL import Image, ImageDraw

from travelbook.artwork import interface, photos, segmentation

SIZE = (64, 64)
BBOX = (0.125, 0.125, 0.875, 0.875)
WEIGHTS = b"synthetic test weights, not a model"


def png(image):
    with BytesIO() as output:
        image.save(output, "PNG")
        return output.getvalue()


def drawn_mask(kind="valid"):
    with Image.new("L", SIZE, 0) as mask:
        draw = ImageDraw.Draw(mask)
        if kind == "opaque":
            draw.rectangle((0, 0, 63, 63), fill=255)
        elif kind == "rectangle":
            draw.rectangle((8, 8, 55, 55), fill=255)
        elif kind == "soft_rectangle":
            draw.rectangle((8, 8, 55, 55), fill=64)
            draw.rectangle((9, 9, 54, 54), fill=255)
        elif kind != "empty":
            # A nonrectangular silhouette with antialiased edge and a hole.
            draw.ellipse((9, 9, 54, 54), fill=96)
            draw.ellipse((10, 10, 53, 53), fill=255)
            draw.ellipse((38, 38, 43, 43), fill=0)
            if kind == "outside":
                draw.point((2, 2), fill=255)
            if kind == "missing_seed":
                draw.rectangle((8, 8, 55, 55), fill=0)
                draw.ellipse((9, 9, 19, 19), fill=255)
        return png(mask)


@pytest.fixture
def oriented():
    with Image.new("RGB", SIZE, (15, 70, 180)) as image:
        ImageDraw.Draw(image).rectangle((20, 20, 34, 34), fill=(200, 30, 50))
        yield image


def synthetic_backend(image, bbox, constraints, weights):
    # This function is trusted test code, not a model, and runs in a spawned
    # process. A successful result also proves the child saw the hard limit.
    import resource

    soft, hard = resource.getrlimit(resource.RLIMIT_AS)
    assert 0 < soft <= segmentation.WORKER_MEMORY_BYTES
    assert 0 < hard <= segmentation.WORKER_MEMORY_BYTES
    assert weights == WEIGHTS
    assert image.size == SIZE
    assert bbox == BBOX
    assert isinstance(constraints, interface.PhotoConstraints)
    return drawn_mask()


@pytest.fixture
def approved(tmp_path):
    root = tmp_path.resolve()
    (root / "synthetic.weights").write_bytes(WEIGHTS)
    model = segmentation.ModelApproval(
        model_id="synthetic-mask-test",
        model_version="1",
        backend_id="synthetic-worker",
        backend_version="1",
        cache_root=root,
        weight_name="synthetic.weights",
        weight_sha256=sha256(WEIGHTS).hexdigest(),
        license_id="Apache-2.0",
        license_review="synthetic-license-review",
        attribution="Synthetic test only",
        redistribution_verified=True,
        commercial_use_verified=True,
        approved=True,
    )
    backend = segmentation.LocalBackend(
        backend_id=model.backend_id,
        backend_version=model.backend_version,
        infer=synthetic_backend,
    )
    return model, backend


def run(image, approved, **kwargs):
    model, backend = approved
    return segmentation.segment(
        image,
        BBOX,
        kwargs.pop("constraints", interface.PhotoConstraints()),
        model=model,
        backend=backend,
        **kwargs,
    )


def unavailable(result, reason):
    assert result.status == "unavailable"
    assert result.reason == reason
    assert result.artifact is None
    assert result.fallback_types == ("V01",)


def test_no_backend_or_confirmed_anchor_is_explicitly_unavailable(oriented):
    result = segmentation.segment(oriented, BBOX, interface.PhotoConstraints())
    unavailable(result, "backend_unavailable")
    result = segmentation.segment(oriented, None, interface.PhotoConstraints())
    unavailable(result, "missing_anchor")


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("empty", "empty_foreground"),
        ("opaque", "empty_background"),
        ("rectangle", "rectangular_mask"),
        ("soft_rectangle", "rectangular_mask"),
        ("outside", "mask_alignment"),
        ("missing_seed", "mask_alignment"),
        ("corrupt", "invalid_mask"),
        ("wrong_size", "mask_alignment"),
        ("rgb", "invalid_mask"),
    ],
)
def test_invalid_masks_are_refused_in_production(oriented, approved, monkeypatch, case, reason):
    if case == "corrupt":
        data = b"not a PNG"
    elif case in ("wrong_size", "rgb"):
        with Image.new(
            "L" if case == "wrong_size" else "RGB", (32, 32) if case == "wrong_size" else SIZE
        ) as image:
            data = png(image)
    else:
        data = drawn_mask(case)
    monkeypatch.setattr(segmentation, "_run_isolated", lambda *args: data)
    unavailable(run(oriented, approved), reason)


def test_unknown_or_removed_protection_fails_closed(oriented, approved, monkeypatch):
    monkeypatch.setattr(segmentation, "_run_isolated", lambda *args: drawn_mask())
    for box, reason in (
        (None, "unknown_protection"),
        ((0.125, 0.125, 0.25, 0.25), "protected_subject"),
        ((0.59, 0.59, 0.69, 0.69), "protected_subject"),
    ):
        result = run(
            oriented, approved, constraints=interface.PhotoConstraints(protected_boxes=(box,))
        )
        unavailable(result, reason)


def test_mask_is_retrievable_with_source_aligned_cutout(oriented, approved, monkeypatch):
    original = oriented.tobytes()
    monkeypatch.setattr(segmentation, "_run_isolated", lambda *args: drawn_mask())
    result = run(
        oriented,
        approved,
        constraints=interface.PhotoConstraints(protected_boxes=((0.33, 0.33, 0.45, 0.45),)),
    )
    assert result.status == "prepared"
    assert result.reason is None and result.fallback_types == ()
    artifact = result.artifact
    assert artifact.component_type == "V02"
    assert artifact.review_required is True
    assert artifact.content_hash == sha256(artifact.data).hexdigest()
    mask_data = artifact.review_mask()
    assert artifact.mask_hash == sha256(mask_data).hexdigest()
    assert artifact.source_pixel_hash == sha256(original).hexdigest()
    assert artifact.bbox == BBOX and artifact.dimensions == SIZE
    with Image.open(BytesIO(mask_data)) as mask, Image.open(BytesIO(artifact.data)) as cutout:
        assert mask.mode == "L" and cutout.mode == "RGBA"
        assert mask.size == cutout.size == oriented.size
        assert cutout.getchannel("A").tobytes() == mask.tobytes()
        assert cutout.getpixel((25, 25)) == (200, 30, 50, 255)
        assert cutout.getpixel((40, 40))[3] == 0  # Legitimate hole.
        assert sum(mask.histogram()[1:255]) > 0
        assert cutout.convert("RGB").tobytes() == original
    assert oriented.tobytes() == original
    assert artifact.configuration_hash == segmentation.configuration_identity(*approved)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("missing_cache", "cache_missing"),
        ("wrong_digest", "cache_digest_mismatch"),
        ("unapproved", "model_unapproved"),
        ("redistribution", "model_unapproved"),
        ("commercial", "model_unapproved"),
        ("license", "model_unapproved"),
        ("attribution", "model_unapproved"),
        ("backend", "backend_unavailable"),
        ("traversal", "cache_invalid"),
        ("checkout_cache", "cache_invalid"),
    ],
)
def test_optional_cache_and_license_fail_before_worker(
    oriented, approved, monkeypatch, change, reason
):
    model, backend = approved

    def never(*args):
        pytest.fail("unavailable configuration started a worker")

    monkeypatch.setattr(segmentation, "_run_isolated", never)
    if change == "missing_cache":
        (model.cache_root / model.weight_name).unlink()
    elif change == "wrong_digest":
        (model.cache_root / model.weight_name).write_bytes(b"other")
    elif change == "unapproved":
        model = replace(model, approved=False)
    elif change == "redistribution":
        model = replace(model, redistribution_verified=False)
    elif change == "commercial":
        model = replace(model, commercial_use_verified=False)
    elif change == "license":
        model = replace(model, license_id="CC-BY-NC-4.0")
    elif change == "attribution":
        model = replace(model, attribution="")
    elif change == "backend":
        backend = replace(backend, backend_version="other")
    elif change == "traversal":
        model = replace(model, weight_name="../synthetic.weights")
    elif change == "checkout_cache":
        model = replace(model, cache_root=Path(segmentation.__file__).resolve().parent)
    unavailable(run(oriented, (model, backend)), reason)


def test_segmentation_configuration_binds_review_and_weights(approved):
    model, backend = approved
    before = segmentation.configuration_identity(model, backend)
    for field, value in (
        ("model_version", "2"),
        ("weight_sha256", "a" * 64),
        ("license_review", "another-review"),
        ("attribution", "another attribution"),
        ("commercial_use_verified", False),
    ):
        assert (
            segmentation.configuration_identity(replace(model, **{field: value}), backend) != before
        )


def test_isolation_unavailable_never_calls_backend(oriented, approved, monkeypatch):
    monkeypatch.setattr(segmentation, "_isolation_supported", lambda: False)

    def never(*args, **kwargs):
        pytest.fail("unisolated process started")

    monkeypatch.setattr(segmentation.multiprocessing, "get_context", never)
    unavailable(run(oriented, approved), "isolation_unavailable")


def test_worker_deadline_kills_process_and_returns_unavailable(oriented, approved, monkeypatch):
    events = []

    class StuckProcess:
        exitcode = None

        def start(self):
            events.append("start")

        def join(self, timeout=None):
            events.append(("join", timeout))

        def is_alive(self):
            return "kill" not in events

        def kill(self):
            events.append("kill")

        def close(self):
            events.append("close")

    class Harness:
        def Process(self, **kwargs):
            assert kwargs["target"] is segmentation._worker_main
            return StuckProcess()

    monkeypatch.setattr(segmentation, "_isolation_supported", lambda: True)
    monkeypatch.setattr(segmentation.multiprocessing, "get_context", lambda mode: Harness())
    monkeypatch.setattr(segmentation, "monotonic", lambda: 100.0)
    unavailable(run(oriented, approved), "segmentation_timeout")
    assert segmentation.WORKER_TIMEOUT_SECONDS == 30
    assert events[:3] == ["start", ("join", 30.0), "kill"]
    assert events[-1] == "close"


def test_real_worker_is_memory_limited_or_explicitly_unavailable(oriented, approved):
    result = run(oriented, approved)
    if not segmentation._isolation_supported() or os.name != "posix":
        unavailable(result, "isolation_unavailable")
    else:
        assert result.status == "prepared", result.reason
        assert result.artifact.review_mask()


def test_worker_refuses_to_infer_when_hard_limits_fail(approved, tmp_path, monkeypatch):
    model, backend = approved

    def denied():
        raise OSError("synthetic resource limit failure")

    def never(*args):
        pytest.fail("worker invoked inference without hard limits")

    monkeypatch.setattr(segmentation, "_apply_limits", denied)
    monkeypatch.setattr(segmentation, "_weights", never)
    with pytest.raises(SystemExit) as caught:
        segmentation._worker_main(
            tmp_path / "source.png",
            tmp_path / "mask.png",
            BBOX,
            interface.PhotoConstraints(),
            model,
            backend,
        )
    assert caught.value.code == segmentation._EXIT_ISOLATION
    assert not (tmp_path / "mask.png").exists()


def test_exact_focal_pixel_cannot_be_removed_by_mask(approved, monkeypatch):
    # 0.58 * 50 in binary floating point falls just below 29.
    # A legitimate hole elsewhere remains allowed; this hole removes the
    # exact protected pixel, not its retained neighbor.
    size = (50, 50)
    point = (0.58, 0.58)
    bbox = (0.1, 0.1, 0.9, 0.9)
    constraints = interface.PhotoConstraints(focal_point=point)
    model, backend = approved
    with Image.new("RGB", size, "red") as image, Image.new("L", size, 0) as mask:
        ImageDraw.Draw(mask).ellipse((6, 6, 43, 43), fill=255)
        assert mask.getpixel((28, 28)) == mask.getpixel((29, 29)) == 255
        mask.putpixel((28, 28), 0)
        data = png(mask)
        monkeypatch.setattr(segmentation, "_run_isolated", lambda *args: data)
        good = segmentation.segment(image, bbox, constraints, model=model, backend=backend)
        assert good.status == "prepared"
        mask.putpixel((28, 28), 255)
        mask.putpixel((29, 29), 0)
        data = png(mask)
        bad = segmentation.segment(image, bbox, constraints, model=model, backend=backend)
        unavailable(bad, "protected_subject")
    assert photos.pixel_point(point, size) == (29, 29)
    assert photos.pixel_point((1, 1), size) == (49, 49)
    assert photos.pixel_point((0, 0), size) == (0, 0)


def sleeping_backend(marker, image, bbox, constraints, weights):
    # Top-level, pickleable backend for a real spawned child. A marker
    # proves inference actually began, rather than only testing startup.
    marker.write_text("entered", encoding="ascii")
    sleep(120)
    return drawn_mask()


def test_real_sleeping_worker_is_killed_and_exchange_removed(
    oriented, approved, tmp_path, monkeypatch
):
    if not segmentation._isolation_supported():
        unavailable(run(oriented, approved), "isolation_unavailable")
        return

    model, backend = approved
    marker = tmp_path / "entered"
    backend = replace(backend, infer=partial(sleeping_backend, marker))
    exchange = tmp_path / "exchange"
    exchange.mkdir()
    real_directory = segmentation.TemporaryDirectory
    real_context = segmentation.multiprocessing.get_context("spawn")
    created = []
    outcomes = []

    def directory(**kwargs):
        temporary = real_directory(dir=exchange, **kwargs)
        created.append(Path(temporary.name))
        return temporary

    class RecordingProcess:
        # Keep the actual spawned process pickleable.
        def __init__(self, process):
            self.process = process

        def __getattr__(self, name):
            return getattr(self.process, name)

        def close(self):
            outcomes.append((self.process.exitcode, self.process.is_alive()))
            self.process.close()

    class RecordingContext:
        def Process(self, **kwargs):
            return RecordingProcess(real_context.Process(**kwargs))

    monkeypatch.setattr(segmentation, "TemporaryDirectory", directory)
    monkeypatch.setattr(
        segmentation.multiprocessing, "get_context", lambda mode: RecordingContext()
    )
    # Allow normal spawn/import startup on CI; still much shorter than the
    # production deadline and the backend's sleep.
    monkeypatch.setattr(segmentation, "WORKER_TIMEOUT_SECONDS", 8)
    unavailable(run(oriented, (model, backend)), "segmentation_timeout")
    assert marker.read_text(encoding="ascii") == "entered"
    assert outcomes == [(-signal.SIGKILL, False)]
    assert len(created) == 1
    assert not created[0].exists()
    assert list(exchange.iterdir()) == []


def _hold_exchange(root, ready, release, finished):
    with segmentation.exchange_lock(root):
        ready.set()
        assert release.wait(25)
        assert (root / "source.png").read_bytes() == b"synthetic source"
    finished.set()


def abandon_exchange(directory, ready, release, finished):
    # A real abrupt exit: neither the parent context nor its finalizers run.
    with segmentation._private_exchange(directory) as root:
        (root / "source.png").write_bytes(b"synthetic source")
        child = multiprocessing.get_context("spawn").Process(
            target=_hold_exchange, args=(root, ready, release, finished)
        )
        child.start()
        os._exit(0 if ready.wait(15) else 1)
