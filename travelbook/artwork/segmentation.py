"""Optional bbox-seeded local segmentation; no model is installed by default.

Only a trusted, installed offline backend may be handed to this server-side
interface. Model approval, license and weight bytes are checked locally;
there is no downloader, executable path, provider or model-driven import.
Preparation returns an immutable raster and its review mask together. Durable
private publication of that pair belongs to the catalog integration, not
this pre-admission operation.
"""

from __future__ import annotations

import hashlib
import multiprocessing
import os
import signal
import stat
import sys
import warnings
from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import UUID

from PIL import Image

from travelbook.artwork import interface, photos
from travelbook.core.errors import ApiError
from travelbook.core.text import unstorable

WORKER_TIMEOUT_SECONDS = 30
WORKER_MEMORY_BYTES = 1536 * 1024 * 1024
MAX_WEIGHT_BYTES = 512 * 1024 * 1024
SEGMENTATION_VERSION = "local-mask-v1"
EXCHANGE_PREFIX = "travelbook-mask-"
LICENSES = frozenset({"Apache-2.0", "MIT", "BSD-2-Clause", "BSD-3-Clause", "CC0-1.0", "CC-BY-4.0"})
FOREGROUND_THRESHOLD = 128
MIN_FOREGROUND_PERCENT = 5
MIN_NONRECTANGULAR_PERCENT = 1

_EXIT_ISOLATION = 20
_EXIT_CACHE = 21
_EXIT_FAILED = 22


@dataclass(frozen=True)
class ModelApproval:
    """Explicit host-reviewed configuration for the weights, not the code license."""

    model_id: str
    model_version: str
    backend_id: str
    backend_version: str
    cache_root: Path = field(repr=False)
    weight_name: str
    weight_sha256: str
    license_id: str
    license_review: str
    attribution: str
    redistribution_verified: bool
    commercial_use_verified: bool
    approved: bool


@dataclass(frozen=True)
class LocalBackend:
    """Trusted installed implementation, never selected by a user/model import.

    infer receives oriented RGB pixels, normalized confirmed XYXY, protection
    constraints and verified weight bytes; it returns a full-source L PNG
    mask. The implementation must be local-only and must not spawn descendants.
    No backend is registered implicitly, and this is not a sandbox for
    arbitrary third-party executable code.
    """

    backend_id: str
    backend_version: str
    infer: Callable[[Image.Image, interface.Box, interface.PhotoConstraints, bytes], bytes] = field(
        repr=False, compare=False
    )


@dataclass(frozen=True)
class CutoutArtifact:
    data: bytes = field(repr=False)
    mask_data: bytes = field(repr=False)
    content_hash: str
    mask_hash: str
    source_pixel_hash: str
    dimensions: interface.Size
    bbox: interface.Box
    configuration_hash: str
    component_type: str = "V02"
    review_required: bool = True

    def review_mask(self) -> bytes:
        """Retrieve the exact mask attached to this prepared artifact."""
        if _digest(self.mask_data) != self.mask_hash:
            raise interface.refused("invalid_mask", "The review mask differs from its digest.")
        return self.mask_data


@dataclass(frozen=True)
class SegmentationResult:
    status: str
    reason: str | None
    artifact: CutoutArtifact | None
    # A same-source V01 is a fallback suggestion, not a produced V02 or
    # permission to change a mandatory component. Its own admission applies.
    fallback_types: tuple[str, ...]


class _Unavailable(Exception):
    pass


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _reject(reason):
    raise _Unavailable(reason)


def _text(value):
    return (
        isinstance(value, str)
        and 0 < len(value) <= 1000
        and bool(value.strip())
        and not unstorable(value)
    )


def configuration_identity(model: ModelApproval, backend: LocalBackend) -> str:
    """Bind the effective offline model and its permission review, not its path."""
    return interface._hash(
        {
            "version": SEGMENTATION_VERSION,
            "photo_configuration": interface.configuration_identity(
                interface.effective_configuration((1, 1), (1, 1), (interface.PhotoConstraints(),))
            ),
            "model_id": model.model_id,
            "model_version": model.model_version,
            "backend_id": model.backend_id,
            "backend_version": model.backend_version,
            "installed_backend": (backend.backend_id, backend.backend_version),
            "weight_sha256": model.weight_sha256,
            "license_id": model.license_id,
            "license_review": model.license_review,
            "attribution": model.attribution,
            "redistribution_verified": model.redistribution_verified,
            "commercial_use_verified": model.commercial_use_verified,
            "approved": model.approved,
            "limits": (WORKER_TIMEOUT_SECONDS, WORKER_MEMORY_BYTES, MAX_WEIGHT_BYTES),
            "mask_policy": (
                FOREGROUND_THRESHOLD,
                MIN_FOREGROUND_PERCENT,
                MIN_NONRECTANGULAR_PERCENT,
            ),
        }
    )


def _approved_cache(model, backend):
    if not isinstance(backend, LocalBackend) or not callable(backend.infer):
        _reject("backend_unavailable")
    if (
        not isinstance(model, ModelApproval)
        or model.approved is not True
        or model.redistribution_verified is not True
        or model.commercial_use_verified is not True
        or not isinstance(model.license_id, str)
        or model.license_id not in LICENSES
        or not all(
            _text(value)
            for value in (
                model.model_id,
                model.model_version,
                model.backend_id,
                model.backend_version,
                model.license_review,
                model.attribution,
            )
        )
        or not interface._sha(model.weight_sha256)
    ):
        _reject("model_unapproved")
    if (model.backend_id, model.backend_version) != (backend.backend_id, backend.backend_version):
        _reject("backend_unavailable")
    if (
        not isinstance(model.cache_root, Path)
        or not model.cache_root.is_absolute()
        or not _text(model.weight_name)
        or model.weight_name in (".", "..")
        or "/" in model.weight_name
        or "\\" in model.weight_name
        or ":" in model.weight_name
    ):
        _reject("cache_invalid")
    root = model.cache_root
    try:
        # Keep the optional cache outside the entire checkout, even if a path
        # inside it happens to be ignored by git.
        if root.resolve() != root or root.is_relative_to(Path(__file__).resolve().parents[2]):
            _reject("cache_invalid")
        path = root / model.weight_name
        if path.is_symlink():
            _reject("cache_invalid")
    except (OSError, RuntimeError):
        _reject("cache_invalid")
    return path


def _weights(model, backend, *, keep=False):
    """Check actual bytes, and repeat in the isolated worker before inference."""
    path = _approved_cache(model, backend)
    parts = []
    digest = hashlib.sha256()
    count = 0
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        flags |= getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_WEIGHT_BYTES:
                _reject("cache_invalid")
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                count += len(chunk)
                if count > MAX_WEIGHT_BYTES:
                    _reject("cache_invalid")
                digest.update(chunk)
                if keep:
                    parts.append(chunk)
    except FileNotFoundError:
        _reject("cache_missing")
    except OSError:
        _reject("cache_invalid")
    if count == 0 or digest.hexdigest() != model.weight_sha256:
        _reject("cache_digest_mismatch")
    return b"".join(parts) if keep else None


def _isolation_supported():
    # Linux has the hard address-space and file-size limits used here.
    # No unsandboxed in-process fallback on Windows or other hosts.
    if not sys.platform.startswith("linux") or multiprocessing.current_process().daemon:
        return False
    try:
        import resource

        return all(hasattr(resource, name) for name in ("RLIMIT_AS", "RLIMIT_FSIZE", "RLIMIT_CORE"))
    except ImportError:
        return False


def _apply_limits():
    import resource

    for kind, requested in (
        (resource.RLIMIT_AS, WORKER_MEMORY_BYTES),
        (resource.RLIMIT_FSIZE, interface.MAX_ENCODED_BYTES),
        (resource.RLIMIT_CORE, 0),
    ):
        soft, hard = resource.getrlimit(kind)
        limit = min(value for value in (requested, soft, hard) if value != resource.RLIM_INFINITY)
        if limit <= 0 and requested > 0:
            _reject("isolation_unavailable")
        resource.setrlimit(kind, (limit, limit))
        if resource.getrlimit(kind) != (limit, limit):
            _reject("isolation_unavailable")


def exchange_parent(storage_root, trip_id, *, create=False):
    """Private, server-named exchange namespace, never a public storage key."""
    root = Path(storage_root).resolve()
    directory = root / str(UUID(str(trip_id))) / "segmentation"
    if (
        directory.is_symlink()
        or directory.parent.is_symlink()
        or not directory.resolve().is_relative_to(root)
    ):
        raise OSError("Invalid segmentation exchange directory")
    if create:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory.parent.mkdir(mode=0o700, exist_ok=True)
        directory.mkdir(mode=0o700, exist_ok=True)
    return directory


@contextmanager
def exchange_lock(directory, *, exclusive=False):
    """The child owns its own shared lock, even if the parent is killed."""
    import fcntl

    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        fcntl.flock(descriptor, mode | fcntl.LOCK_NB)
        yield descriptor
    finally:
        os.close(descriptor)


@contextmanager
def _private_exchange(parent=None):
    options = {} if parent is None else {"dir": parent}
    with TemporaryDirectory(prefix=EXCHANGE_PREFIX, **options) as directory:
        root = Path(directory)
        with exchange_lock(root):
            yield root


@contextmanager
def _exchange(trip):
    # Create the production exchange under the trip fence, but do not
    # retain database locks through image encoding or worker execution.
    with ExitStack() as stack:
        if trip is None:
            root = stack.enter_context(_private_exchange())
        else:
            from django.conf import settings
            from django.db import transaction

            from travelbook.trips import services as trips

            with transaction.atomic():
                trips.revision_in_force(trip)
                parent = exchange_parent(settings.MEDIA_ROOT_PRIVATE, trip.pk, create=True)
                root = stack.enter_context(_private_exchange(parent))
        yield root


def _worker_main(source_path, result_path, bbox, constraints, model, backend):
    # Acquire independently before reading any private pixels. If a
    # reconciler won the lock after a parent's death, fail without reading.
    # The child retains its own deadline if the supervising parent dies.
    signal.alarm(WORKER_TIMEOUT_SECONDS)
    try:
        with exchange_lock(source_path.parent):
            _worker_body(source_path, result_path, bbox, constraints, model, backend)
    except (ImportError, OSError):
        raise SystemExit(_EXIT_ISOLATION) from None
    finally:
        signal.alarm(0)


def _worker_body(source_path, result_path, bbox, constraints, model, backend):
    """Spawned child; establish hard limits before loading weights or pixels."""
    try:
        _apply_limits()
    except (ImportError, OSError, ValueError, _Unavailable):
        raise SystemExit(_EXIT_ISOLATION) from None
    try:
        weights = _weights(model, backend, keep=True)
    except _Unavailable:
        raise SystemExit(_EXIT_CACHE) from None
    try:
        with Image.open(source_path) as image:
            if image.mode != "RGB" or image.format != "PNG":
                _reject("invalid_source")
            interface.validate_target(image.size)
            image.load()
            mask = backend.infer(image, bbox, constraints, weights)
        if not isinstance(mask, bytes) or not 0 < len(mask) <= interface.MAX_ENCODED_BYTES:
            _reject("invalid_mask")
        with result_path.open("xb") as output:
            output.write(mask)
    except Exception:
        # No model exception text, paths or private content leave the child.
        raise SystemExit(_EXIT_FAILED) from None


def _png(image):
    with photos.BoundedOutput(interface.MAX_ENCODED_BYTES) as output:
        image.save(output, "PNG", compress_level=6, optimize=False)
        return output.getvalue()


def _run_isolated(image, bbox, constraints, model, backend, trip=None):
    if not _isolation_supported():
        _reject("isolation_unavailable")
    # Temporary private worker exchange only; no persistent art keys before
    # admission. The result file avoids blocking a parent on a partially sent
    # pipe message while enforcing the process deadline.
    try:
        with _exchange(trip) as root:
            source_path, result_path = root / "source.png", root / "mask.png"
            with image.copy() as clean:
                clean.info.clear()
                source_path.write_bytes(_png(clean))
            context = multiprocessing.get_context("spawn")
            process = context.Process(
                target=_worker_main,
                args=(source_path, result_path, bbox, constraints, model, backend),
            )
            started = False
            try:
                deadline = monotonic() + WORKER_TIMEOUT_SECONDS
                process.start()
                started = True
                process.join(max(0, deadline - monotonic()))
                if process.is_alive() or monotonic() > deadline:
                    _reject("segmentation_timeout")
                if process.exitcode == _EXIT_ISOLATION:
                    _reject("isolation_unavailable")
                if process.exitcode == _EXIT_CACHE:
                    _reject("cache_digest_mismatch")
                if process.exitcode != 0:
                    _reject("worker_failed")
                with result_path.open("rb") as handle:
                    data = handle.read(interface.MAX_ENCODED_BYTES + 1)
                if not data or len(data) > interface.MAX_ENCODED_BYTES:
                    _reject("invalid_mask")
                return data
            finally:
                if started and process.is_alive():
                    process.kill()
                    process.join()
                process.close()
    except (ImportError, OSError, RuntimeError, AssertionError, TypeError, ValueError):
        _reject("isolation_unavailable")


def _read_mask(data, size):
    if not isinstance(data, bytes) or not 0 < len(data) <= interface.MAX_ENCODED_BYTES:
        _reject("invalid_mask")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(data)) as probe:
                if probe.format != "PNG" or probe.mode != "L" or getattr(probe, "n_frames", 1) != 1:
                    _reject("invalid_mask")
                if probe.size != size:
                    _reject("mask_alignment")
                probe.verify()
            with Image.open(BytesIO(data)) as opened:
                opened.load()
                mask = opened.copy()
                mask.info.clear()
                return mask
    except (
        OSError,
        ValueError,
        SyntaxError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ):
        _reject("invalid_mask")


def _inside(inner, outer):
    return (
        outer[0] <= inner[0] < inner[2] <= outer[2] and outer[1] <= inner[1] < inner[3] <= outer[3]
    )


def _validate_mask(mask, bbox, constraints):
    low, high = mask.getextrema()
    if high < FOREGROUND_THRESHOLD:
        _reject("empty_foreground")
    if low != 0:
        _reject("empty_background")
    subject = photos.pixel_box(bbox, mask.size)
    # Even soft foreground must lie within the confirmed oriented source box.
    # A shifted or unrelated mask may not become a cutout merely by having
    # transparency. The seed must have substantial foreground support.
    if not _inside(mask.getbbox(), subject):
        _reject("mask_alignment")
    table = [0 if alpha < FOREGROUND_THRESHOLD else 255 for alpha in range(256)]
    with mask.point(table) as foreground:
        hard_bounds = foreground.getbbox()
        with foreground.crop(hard_bounds) as interior:
            holes = interior.histogram()[0]
            area = interior.width * interior.height
            if holes * 100 < MIN_NONRECTANGULAR_PERCENT * area:
                _reject("rectangular_mask")
        with foreground.crop(subject) as seeded:
            area = seeded.width * seeded.height
            if seeded.histogram()[255] * 100 < MIN_FOREGROUND_PERCENT * area:
                _reject("mask_alignment")
            with seeded.crop(
                (
                    seeded.width // 4,
                    seeded.height // 4,
                    max(seeded.width // 4 + 1, (3 * seeded.width + 3) // 4),
                    max(seeded.height // 4 + 1, (3 * seeded.height + 3) // 4),
                )
            ) as center:
                if not center.getbbox():
                    _reject("mask_alignment")
        # A protected rectangle is conservatively retained in full at the
        # foreground threshold. Unknown protection was refused before inference.
        # Holes and soft edges elsewhere are legitimate, never filled in.
        boxes = [*constraints.protected_boxes]
        if constraints.focal_box is not None:
            boxes.append(constraints.focal_box)
        if constraints.detail_box is not None:
            boxes.append(constraints.detail_box)
        for box in boxes:
            with foreground.crop(photos.pixel_box(box, mask.size)) as retained:
                if retained.getextrema()[0] != 255:
                    _reject("protected_subject")
        if constraints.focal_point is not None:
            pixel = photos.pixel_point(constraints.focal_point, mask.size)
            if foreground.getpixel(pixel) != 255:
                _reject("protected_subject")


def segment(
    oriented_image, bbox, constraints, *, model=None, backend=None, trip=None, _pinned_mask=None
) -> SegmentationResult:
    """Return a prepared V02 + review mask or an explicit unavailable result.

    Input is the authenticated, color-managed oriented image from photos.py.
    The backend supplies only alpha, not replacement RGB. Both PNGs remain
    aligned to the full source; there is no stretch, crop, enlargement or
    fabricated detail. Large sources requiring a different alignment fail
    closed in this version. Geometry checks cannot establish semantic mask
    correctness; human review is required independently.
    """
    try:
        if not isinstance(oriented_image, Image.Image) or oriented_image.mode != "RGB":
            _reject("invalid_source")
        interface.validate_target(oriented_image.size)
        interface.validate_working_size(oriented_image.size, oriented_image.size)
        if oriented_image.getexif().get(274, 1) != 1:
            _reject("invalid_source")
        if bbox is None:
            _reject("missing_anchor")
        photos.pixel_box(bbox, oriented_image.size)
        photos.validate_constraints(constraints)
        if None in constraints.protected_boxes:
            _reject("unknown_protection")
        _approved_cache(model, backend)
        config_hash = configuration_identity(model, backend)
        if _pinned_mask is None:
            _weights(model, backend)
            returned = (
                _run_isolated(oriented_image, bbox, constraints, model, backend)
                if trip is None
                else _run_isolated(oriented_image, bbox, constraints, model, backend, trip)
            )
        else:
            # The caller is the durable verifier and has authenticated the
            # immutable proof. Revalidate alignment and protections below.
            returned = _pinned_mask
        with _read_mask(returned, oriented_image.size) as mask:
            _validate_mask(mask, bbox, constraints)
            mask_data = _png(mask)
            # Construct the cutout ourselves from exact source pixels. The
            # model never gets to supply the visible RGB of a documentary asset.
            with oriented_image.convert("RGBA") as cutout:
                cutout.info.clear()
                cutout.putalpha(mask)
                data = _png(cutout)
        artifact = CutoutArtifact(
            data=data,
            mask_data=mask_data,
            content_hash=_digest(data),
            mask_hash=_digest(mask_data),
            source_pixel_hash=_digest(oriented_image.tobytes()),
            dimensions=oriented_image.size,
            bbox=bbox,
            configuration_hash=config_hash,
        )
        return SegmentationResult("prepared", None, artifact, ())
    except _Unavailable as error:
        return SegmentationResult("unavailable", str(error), None, ("V01",))
    except ApiError as error:
        return SegmentationResult("unavailable", error.code, None, ("V01",))
    except MemoryError:
        return SegmentationResult("unavailable", "working_limit", None, ("V01",))
