"""Local artwork adapter, without publication or spending authority.

The request and source descriptors are server-owned snapshots. Local producers
prepare actual rasters; durable approval, authorization and reuse belong to
the lifecycle integration. The bounded memo is scoped to one request object,
never shared across trips or persisted as a production record.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from math import gcd
from threading import Lock
from typing import BinaryIO
from uuid import UUID

from PIL import __version__ as pillow_version
from PIL import features

from travelbook.core.errors import unprocessable
from travelbook.core.text import unstorable

MAX_INPUT_BYTES = 20 * 1024 * 1024
MAX_INPUT_PIXELS = 50_000_000
MAX_MONTAGE_CELLS = 4
MAX_OUTPUT_EDGE = 4096
MAX_OUTPUT_PIXELS = 16_000_000
MAX_ENCODED_BYTES = 64 * 1024 * 1024
MAX_WORKING_BYTES = 1536 * 1024 * 1024
MAX_ICC_BYTES = 1024 * 1024
MAX_PROTECTION_BOXES = 200

PRODUCTION_VERSION = "local-photo-v2"
PADDING = (255, 255, 255)
RESAMPLING = "lanczos"
ENCODING = "rgb-png-compress-6"
COLOR_POLICY = "icc-to-srgb-or-untagged-rgb-white-v1"
MONTAGE_VERSION = "fixed-cells-v1"
MONTAGE_GUTTER = 8
LOCAL_TYPES = ("V01", "V06", "V07", "V10", "V12")
BACKEND_VERSION = "pillow-local-v1"
WEIGHTS_VERSION = "none"

Box = tuple[float, float, float, float]
Rect = tuple[int, int, int, int]
Size = tuple[int, int]


def refused(code: str, message: str):
    return unprocessable(code, message)


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _hash(value) -> str:
    try:
        return _digest(
            json.dumps(
                value, sort_keys=True, separators=(",", ":"), allow_nan=False, ensure_ascii=True
            ).encode("ascii")
        )
    except (ValueError, TypeError):
        raise refused("invalid_configuration", "The production configuration is invalid.") from None


def _sha(value):
    return isinstance(value, str) and len(value) == 64 and not set(value) - set("0123456789abcdef")


def _uuid(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except (ValueError, TypeError, AttributeError):
        return False


def _asset_ref(value):
    return isinstance(value, str) and value.startswith("asset:") and _uuid(value[6:])


def validate_target(target_pixels):
    if (
        not isinstance(target_pixels, (tuple, list))
        or len(target_pixels) != 2
        or any(type(n) is not int or n < 1 or n > MAX_OUTPUT_EDGE for n in target_pixels)
        or target_pixels[0] * target_pixels[1] > MAX_OUTPUT_PIXELS
    ):
        raise refused(
            "target_limit", "The requested artwork dimensions exceed the production bounds."
        )
    return tuple(target_pixels)


def validate_source_count(count):
    if type(count) is not int or not 1 <= count <= MAX_MONTAGE_CELLS:
        raise refused(
            "source_limit", "The number of artwork sources exceeds the production bounds."
        )


def validate_working_size(source_size, target_pixels, *, resident_bytes=0):
    """Conservative per-operation buffer admission, not a measured RSS guarantee.

    Source decode, EXIF transpose, white/alpha composition, ICC conversion,
    proxy regeneration and resampling use sequential bounded images. Account
    for intermediate buffers, a canvas and a cached/encoded artifact. Native
    codec allocations are not represented as a claimed hard process RSS cap.
    """
    source_pixels = source_size[0] * source_size[1]
    target_pixels = validate_target(target_pixels)
    canvas = target_pixels[0] * target_pixels[1]
    if source_pixels > MAX_INPUT_PIXELS or source_pixels < 1:
        raise refused("input_limit", "The original exceeds the input pixel limit.")
    estimate = (
        24 * source_pixels
        + 16 * canvas
        + 2 * MAX_INPUT_BYTES
        + 2 * MAX_ENCODED_BYTES
        + resident_bytes
    )
    if estimate > MAX_WORKING_BYTES:
        raise refused("working_limit", "The artwork exceeds the working buffer allowance.")


@dataclass(frozen=True)
class SourceAsset:
    """A trusted descriptor of a current original and its L1 proxy.

    Openers return fresh binary streams; no model-supplied path or URL is
    consumed by the adapter. The caller owns trip authorization/currentness.
    """

    asset_ref: str
    original_hash: str
    proxy_hash: str
    oriented_size: Size
    open_original: Callable[[], BinaryIO] = field(repr=False, compare=False)
    open_proxy: Callable[[], BinaryIO] = field(repr=False, compare=False)


@dataclass(frozen=True)
class PhotoConstraints:
    fit: str = "cover"
    # None is explicit unknown protection, never evidence of no protection.
    protected_boxes: tuple[Box | None, ...] = ()
    focal_box: Box | None = None
    focal_point: tuple[float, float] | None = None
    detail_box: Box | None = None


@dataclass(frozen=True)
class EffectiveConfiguration:
    aspect: Size
    target_pixels: Size
    padding: tuple[int, int, int]
    resampling: str
    encoding: str
    color_policy: str
    montage_version: str
    montage_gutter: int
    constraints: tuple[PhotoConstraints, ...]
    backend_version: str
    weights_version: str
    production_version: str
    encoder_version: str
    resource_limits: tuple[int, ...]


def effective_configuration(aspect, target_pixels, constraints) -> EffectiveConfiguration:
    from travelbook.artwork.photos import validate_constraints

    target = validate_target(target_pixels)
    if (
        not isinstance(aspect, (tuple, list))
        or len(aspect) != 2
        or any(type(n) is not int or not 1 <= n <= MAX_OUTPUT_EDGE for n in aspect)
        or aspect[0] * target[1] != aspect[1] * target[0]
    ):
        raise refused("invalid_aspect", "The aspect does not match the target dimensions.")
    divisor = gcd(*aspect)
    if not isinstance(constraints, tuple):
        raise refused("invalid_constraints", "Artwork constraints must be an ordered tuple.")
    validate_source_count(len(constraints))
    for item in constraints:
        validate_constraints(item)
    return EffectiveConfiguration(
        aspect=(aspect[0] // divisor, aspect[1] // divisor),
        target_pixels=target,
        padding=PADDING,
        resampling=RESAMPLING,
        encoding=ENCODING,
        color_policy=COLOR_POLICY,
        montage_version=MONTAGE_VERSION,
        montage_gutter=MONTAGE_GUTTER,
        constraints=constraints,
        backend_version=BACKEND_VERSION,
        weights_version=WEIGHTS_VERSION,
        production_version=PRODUCTION_VERSION,
        encoder_version="/".join(
            (
                f"pillow:{pillow_version}",
                *(
                    f"{name}:{features.version(name)}"
                    for name in ("jpg", "zlib", "webp", "littlecms2")
                ),
            )
        ),
        resource_limits=(
            MAX_INPUT_BYTES,
            MAX_INPUT_PIXELS,
            MAX_MONTAGE_CELLS,
            MAX_OUTPUT_EDGE,
            MAX_OUTPUT_PIXELS,
            MAX_ENCODED_BYTES,
            MAX_WORKING_BYTES,
            MAX_ICC_BYTES,
            MAX_PROTECTION_BOXES,
        ),
    )


def configuration_identity(configuration: EffectiveConfiguration) -> str:
    return _hash(asdict(configuration))


@dataclass(frozen=True)
class Geometry:
    source_rectangle: Rect
    destination_rectangle: Rect
    effective_source_pixels: Size
    output_dimensions: Size
    fit_mode: str
    padding: tuple[int, int, int]
    fallback_reason: str | None = None


@dataclass(frozen=True)
class SourcePlacement:
    """One exact original and its cell; local and canvas coordinates are distinct."""

    source_ref: str
    original_hash: str
    proxy_hash: str
    source_dimensions: Size
    orientation: int
    color_policy: str
    cell_rectangle: Rect
    geometry: Geometry

    @property
    def destination_rectangle(self) -> Rect:
        x, y = self.cell_rectangle[:2]
        x0, y0, x1, y1 = self.geometry.destination_rectangle
        return x + x0, y + y0, x + x1, y + y1


@dataclass(frozen=True)
class Artifact:
    """Prepared bytes, not a catalog Component or a claim of publication."""

    data: bytes = field(repr=False)
    content_hash: str
    configuration_hash: str
    input_identity: str
    request_id: str
    component_type: str
    representation: str
    output_dimensions: Size
    cells: tuple[SourcePlacement, ...]
    anchor_ref: str | None = None
    artifact_evidence_hash: str | None = None

    @property
    def source_refs(self):
        return tuple(cell.source_ref for cell in self.cells)

    @property
    def _single(self):
        # Even a one-cell montage is a montage, not a documentary single.
        return self.cells[0] if self.representation != "montage" and len(self.cells) == 1 else None

    @property
    def source_ref(self):
        return self._single.source_ref if self._single else None

    @property
    def original_hash(self):
        return self._single.original_hash if self._single else None

    @property
    def proxy_hash(self):
        return self._single.proxy_hash if self._single else None

    @property
    def source_dimensions(self):
        return self._single.source_dimensions if self._single else None

    @property
    def orientation(self):
        return self._single.orientation if self._single else None

    @property
    def color_policy(self):
        return self._single.color_policy if self._single else None

    @property
    def geometry(self):
        return self._single.geometry if self._single else None


class _Memo:
    def __init__(self):
        self.lock = Lock()
        self.artifact = None


@dataclass(frozen=True)
class ProductionRequest:
    """Trusted request projection; the caller authenticates approval and evidence.

    The semantic request digest is supplied by the owning service, not a
    client. Keeping a memo here bounds its lifetime to this preparation run.
    """

    trip_id: str
    request_id: str
    revision: int
    corpus_generation: int
    component_type: str
    source_refs: tuple[str, ...]
    request_digest: str
    # The V10 anchor is the exact object named by the admitted request.
    anchor_ref: str | None = None
    # V12 reads current host verification through the knowledge owner. This
    # trusted server object is not serialized and is never supplied by a model.
    evidence_trip: object | None = field(default=None, repr=False, compare=False)
    _memo: _Memo = field(default_factory=_Memo, init=False, repr=False, compare=False)


@dataclass(frozen=True)
class Capabilities:
    component_types: tuple[str, ...]
    production_version: str
    max_input_bytes: int
    max_input_pixels: int
    max_montage_cells: int
    max_output_edge: int
    max_output_pixels: int
    max_encoded_bytes: int
    max_working_bytes: int


def capabilities() -> Capabilities:
    """Installed preparation primitive only; not catalog readiness."""
    return Capabilities(
        LOCAL_TYPES,
        PRODUCTION_VERSION,
        MAX_INPUT_BYTES,
        MAX_INPUT_PIXELS,
        MAX_MONTAGE_CELLS,
        MAX_OUTPUT_EDGE,
        MAX_OUTPUT_PIXELS,
        MAX_ENCODED_BYTES,
        MAX_WORKING_BYTES,
    )


def _artifact_permissions(request, asset):
    # The owner resolves persisted facts; a caller flag, a matching asset
    # label, or merely readable pixels cannot establish documentary rights.
    from travelbook.knowledge import services as knowledge

    trip = request.evidence_trip
    if trip is None or str(getattr(trip, "pk", "")) != request.trip_id:
        raise refused(
            "component_unavailable", "The artifact has no current documentary permission."
        )
    facts = knowledge.artifact_preparation_requirements(
        trip, request.request_id, expected_revision=request.revision
    )
    if facts["asset_ref"] != asset.asset_ref or facts["content_hash"] != asset.original_hash:
        raise refused("component_unavailable", "The artifact differs from its verified original.")
    return facts


def produce(
    request, aspect, target_pixels, source_assets, constraints, idempotency_key
) -> Artifact:
    """Prepare a bounded deterministic raster, or raise a named refusal.

    Exact retries reauthenticate every original/proxy and any documentary
    permission first. A changed input cannot reuse a previous artifact.
    This is request-local preparation, not lifecycle admission or publication.
    """
    from travelbook.artwork import local, photos

    configuration = effective_configuration(aspect, target_pixels, constraints)
    if not isinstance(source_assets, tuple):
        raise refused("invalid_sources", "Artwork sources must be an ordered tuple.")
    validate_source_count(len(source_assets))
    if (
        not isinstance(request, ProductionRequest)
        or not _uuid(request.trip_id)
        or not _uuid(request.request_id)
        or type(request.revision) is not int
        or request.revision < 1
        or type(request.corpus_generation) is not int
        or request.corpus_generation < 0
        or not _sha(request.request_digest)
    ):
        raise refused("invalid_request", "The production request identity is invalid.")
    if request.component_type not in LOCAL_TYPES:
        raise refused("component_unavailable", "This local preparation capability is unavailable.")
    if (
        len(source_assets) != len(constraints)
        or not all(isinstance(asset, SourceAsset) for asset in source_assets)
        or tuple(asset.asset_ref for asset in source_assets) != request.source_refs
        or not all(_asset_ref(ref) for ref in request.source_refs)
        or len(set(request.source_refs)) != len(request.source_refs)
        or (request.component_type != "V06" and len(source_assets) != 1)
    ):
        raise refused("invalid_sources", "The original sources differ from the request.")
    if request.anchor_ref is not None and (
        request.component_type != "V10"
        or not isinstance(request.anchor_ref, str)
        or not request.anchor_ref.startswith("object:")
        or not _uuid(request.anchor_ref[7:])
    ):
        raise refused("invalid_request", "The artwork anchor identity is invalid.")
    if (
        not isinstance(idempotency_key, str)
        or not idempotency_key
        or len(idempotency_key) > 200
        or unstorable(idempotency_key)
    ):
        raise refused("invalid_idempotency_key", "The production idempotency key is invalid.")
    target = configuration.target_pixels
    if request.component_type == "V06":
        local.validate_montage(source_assets, target)
    else:
        photos.validate_source_size(source_assets[0].oriented_size)
        validate_working_size(source_assets[0].oriented_size, target)
    config_hash = configuration_identity(configuration)
    with request._memo.lock:
        # Permission is independently recovered on each delivery, including a
        # memo hit. Do not retain a collection of original/proxy byte buffers.
        permissions = (
            _artifact_permissions(request, source_assets[0])
            if request.component_type == "V12"
            else None
        )
        for asset in source_assets:
            photos.read_source(asset)
        identity = _hash(
            {
                "trip": request.trip_id,
                "request": request.request_id,
                "revision": request.revision,
                "corpus_generation": request.corpus_generation,
                "type": request.component_type,
                "request_digest": request.request_digest,
                "anchor": request.anchor_ref,
                "sources": [
                    (asset.asset_ref, asset.original_hash, asset.proxy_hash, asset.oriented_size)
                    for asset in source_assets
                ],
                "configuration": config_hash,
                "permissions": permissions,
                "idempotency": idempotency_key,
            }
        )
        cached = request._memo.artifact
        if cached is not None and cached.input_identity == identity:
            return cached
        request._memo.artifact = None
        del cached
        data, cells, representation, anchor = local.prepare(
            request, source_assets, target, constraints, permissions
        )
        artifact = Artifact(
            data=data,
            content_hash=_digest(data),
            configuration_hash=config_hash,
            input_identity=identity,
            request_id=request.request_id,
            component_type=request.component_type,
            representation=representation,
            output_dimensions=target,
            cells=cells,
            anchor_ref=anchor,
            artifact_evidence_hash=permissions["evidence_hash"] if permissions else None,
        )
        request._memo.artifact = artifact
        return artifact
