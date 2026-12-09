"""The model configuration: read from the dated snapshot, never guessed.

``MODEL_CONFIG_PATH`` names a dated snapshot of the provider's models
(``config/runware_models.json``): what each model is, what it accepts, what
its tokens cost, where that was read and when. Everything here is read from
that file or refused. Nothing is inferred, completed from a built-in table or
routed to another model: a model the snapshot does not list is not used, and
an operation whose setting is empty has no model.

The snapshot is dated data. Its prices and context sizes are the candidate
values of the day, not measured limits (spec/07): a row records the version
of the snapshot it was estimated with. What is measured -- token counts,
parameter names, real charges -- is PR-07's calibration, written into a later
snapshot.

The mode (``LLM_MODE``) and the key are validated by ``core.config`` at
start-up, in every process. ``problems`` adds what needs the contents of the
snapshot; ``travelbook.gateway.apps`` refuses to start on any of it.

Nothing here writes, and nothing here sends.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from types import MappingProxyType
from typing import Any

from django.core.exceptions import ImproperlyConfigured

logger = logging.getLogger(__name__)

# The setting that names the model of each operation a call is made for. L1
# and its barrier share one model (the barrier calls no model: it counts);
# L2, L3, L4 and the three L5 stages have a setting each for L2..L5.
MODEL_SETTINGS = {
    "l1": "RUNWARE_MODEL_L1",
    "l1_barrier": "RUNWARE_MODEL_L1",
    "l2": "RUNWARE_MODEL_L2",
    "l3": "RUNWARE_MODEL_L3",
    "l4": "RUNWARE_MODEL_L4",
    "l5_plan": "RUNWARE_MODEL_L5",
    "l5_write": "RUNWARE_MODEL_L5",
    "l5_review": "RUNWARE_MODEL_L5",
    # The image operations of PR-22: an edit works from real crops, a scene
    # from several references. PR-22 may map these differently; this is the
    # one place where it would.
    "art_edit": "RUNWARE_ART_SIMPLE_MODEL",
    "art_scene": "RUNWARE_ART_COMPLEX_MODEL",
}

# The operations the completer serves: a text or a vision call.
TEXT_OPERATIONS = ("l1", "l2", "l3", "l4", "l5_plan", "l5_write", "l5_review")

# The most output a call asks the provider for, by operation: sent as the
# completion bound (so that a runaway output is cut off, and refused) and
# reserved before the call. L1 is the planning value of the handoff (spec/07:
# 2270 input + 500 output per photo); the barrier makes no call at all (it
# counts), so it has no bound here. The others are PR-06 planning values
# that leave room for a full answer -- an output cut off is refused, so a
# bound that is too low costs a repair, and one that is too high only
# reserves more than is spent. To be replaced by measured values.
OUTPUT_TOKENS = {
    "l1": 500,
    "l2": 8000,
    "l3": 8000,
    "l4": 8000,
    "l5_plan": 6000,
    "l5_write": 8000,
    "l5_review": 4000,
}

TOKENS_PER_MILLION = Decimal(1_000_000)

# The precision the ledger keeps a figure at: the amounts of the gateway are
# columns of eight decimal places, and a ceiling that rounds to nothing
# there, or one that does not fit it at all, authorizes nothing (PR-22,
# review M4).
LEDGER_CENTS = Decimal("0.00000001")

# The roles the snapshot names a default model for, and the setting each one
# is configured with. A snapshot whose default for a role differs from the
# setting is a mismatched configuration, refused at start-up in every mode.
ROLE_SETTINGS = {
    "L1": "RUNWARE_MODEL_L1",
    "L2": "RUNWARE_MODEL_L2",
    "L3": "RUNWARE_MODEL_L3",
    "L4": "RUNWARE_MODEL_L4",
    "L5": "RUNWARE_MODEL_L5",
}

# The largest file a model snapshot can be: a dated table of a few dozen
# models with their prices, not a document that grows without bound.
MAX_SNAPSHOT_BYTES = 1_048_576

# The setting that names the document of the operator-supplied ceilings
# (PR-22): one entry per compute-billed image model, with the USD figure of
# one image, where it was read, when, and who approved it. The document lives
# outside this repository; the setting is unset by default and in every
# profile, so that a compute-billed model is refused live until the operator
# names its bound here.
CEILINGS = "ART_COMPUTE_CEILINGS_PATH"


class ConfigError(ImproperlyConfigured):
    """The configuration cannot serve a call. Its text names the setting or
    the file and nothing private."""


@dataclass(frozen=True, slots=True)
class Capability:
    """What the snapshot documents about a model -- candidate values.

    ``kind`` is ``chat`` or ``image``; ``modalities`` is what it reads
    (``text``, ``image``). ``accepts_images``: a chat model that reads images.
    ``candidate_only``: listed, not confirmed for the account. ``documented``
    is the model's entry of the snapshot, read-only at every depth, for the
    callers that need what it says about images (PR-22). Nothing here is a
    measured limit."""

    model_id: str
    kind: str
    modalities: frozenset[str]
    candidate_only: bool
    context_tokens_candidate: int | None
    accepts_images: bool
    documented: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class Prices:
    """The candidate prices of one model, as the snapshot documents them:
    USD per million input and output tokens, or USD per image. A field is
    None when the snapshot has no price for it. ``complete`` says whether a
    call can be estimated at all; without it no call is made."""

    input_per_million: Decimal | None
    output_per_million: Decimal | None
    per_image: Decimal | None
    source: str
    version: str
    verified_live: bool

    @property
    def complete(self) -> bool:
        token_prices = self.input_per_million is not None and self.output_per_million is not None
        return token_prices or self.per_image is not None

    def cost(self, *, input_tokens: int, output_tokens: int) -> Decimal | None:
        """The cost of that usage at these prices, to eight places, never
        rounded down; None when the snapshot has no token prices."""
        if self.input_per_million is None or self.output_per_million is None:
            return None
        total = Decimal(input_tokens) * self.input_per_million + Decimal(output_tokens) * (
            self.output_per_million
        )
        return (total / TOKENS_PER_MILLION).quantize(
            Decimal("0.00000001"), rounding="ROUND_CEILING"
        )

    def snapshot(self, model_id: str) -> dict[str, Any]:
        """What a ``ModelCall`` keeps: the dated prices the estimate was made
        with, and their source."""
        return {
            "model": model_id,
            "version": self.version,
            "input_per_million_usd": _text(self.input_per_million),
            "output_per_million_usd": _text(self.output_per_million),
            "per_image_usd": _text(self.per_image),
            "source": self.source,
            "verified_live": self.verified_live,
        }


def _freeze(value: Any) -> Any:
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


def _text(amount: Decimal | None) -> str | None:
    return None if amount is None else format(amount, "f")


def _bytes(path: object) -> bytes:
    """The bytes of the snapshot file, bounded: a file larger than a snapshot
    can be is refused before it is read as JSON."""
    if not path:
        raise ConfigError("MODEL_CONFIG_PATH: not set, so no model is known")
    try:
        data = Path(path).read_bytes()
    except OSError:
        raise ConfigError("MODEL_CONFIG_PATH: cannot be read") from None
    if len(data) > MAX_SNAPSHOT_BYTES:
        raise ConfigError(f"MODEL_CONFIG_PATH: is larger than {MAX_SNAPSHOT_BYTES} bytes")
    return data


def _read(path: object) -> dict[str, Any]:
    """The parsed snapshot, checked for what every reader needs: an object,
    dated by a ``version`` the column of a row can keep, with a ``models``
    object."""
    from travelbook.gateway.models import VERSION_MAX_LENGTH

    try:
        document = json.loads(_bytes(path))
    except ValueError:
        raise ConfigError("MODEL_CONFIG_PATH: is not JSON") from None
    if not isinstance(document, dict):
        raise ConfigError("MODEL_CONFIG_PATH: must hold one JSON object")
    version = document.get("version")
    if not isinstance(version, str) or not version.strip():
        raise ConfigError("MODEL_CONFIG_PATH: has no version; a snapshot is dated data")
    if len(version) > VERSION_MAX_LENGTH:
        raise ConfigError(
            f"MODEL_CONFIG_PATH: the version is longer than {VERSION_MAX_LENGTH} characters"
        )
    models = document.get("models")
    if not isinstance(models, dict) or not models:
        raise ConfigError('MODEL_CONFIG_PATH: has no "models" object')
    for model_id, entry in models.items():
        if not isinstance(model_id, str) or not model_id.strip() or not isinstance(entry, dict):
            raise ConfigError('MODEL_CONFIG_PATH: "models" must map a model id to an object')
    provider = document.get("provider", "runware")
    if provider != "runware":
        raise ConfigError(
            f"MODEL_CONFIG_PATH: the snapshot is of {provider!r}; the gateway speaks to runware"
        )
    return document


def models() -> Mapping[str, Mapping[str, Any]]:
    """Every model of the snapshot, by exact AIR id, read-only at every depth.
    ``ConfigError`` when it cannot be read: nothing is assumed instead."""
    return _freeze(_read(_setting("MODEL_CONFIG_PATH"))["models"])


def version() -> str:
    """The SHA-256 of the bytes of the snapshot file: ``config_version`` of a
    call (ruling H). A different file is a different configuration, even when
    the date it names has not moved."""
    return hashlib.sha256(_bytes(_setting("MODEL_CONFIG_PATH"))).hexdigest()


def dated_version() -> str:
    """The date the snapshot gives itself: what ``price_snapshot`` keeps."""
    return _read(_setting("MODEL_CONFIG_PATH"))["version"]


def api_base() -> str | None:
    """The API base the snapshot was read for, when it names one."""
    base = _read(_setting("MODEL_CONFIG_PATH")).get("api_base")
    return base if isinstance(base, str) and base else None


def _setting(name: str) -> Any:
    from django.conf import settings

    return getattr(settings, name, None)


def _entry(model_id: str) -> Mapping[str, Any]:
    try:
        return models()[model_id]
    except KeyError:
        raise ConfigError(
            f"the snapshot of MODEL_CONFIG_PATH does not list {model_id!r}; "
            "no other model is taken in its place"
        ) from None


def model_for(operation: str) -> str:
    """The exact AIR id the operation is configured with, or ``ConfigError``:
    it names the setting when none is configured, and names the setting and
    the model when the snapshot does not list it. There is no route to
    another model."""
    name = MODEL_SETTINGS.get(operation)
    if name is None:
        known = ", ".join(sorted(MODEL_SETTINGS))
        raise ConfigError(
            f"no model is configured for the operation {operation!r} (known: {known})"
        )
    model = str(_setting(name) or "").strip()
    if not model:
        raise ConfigError(f"{name} is not set, so the operation {operation} has no model")
    try:
        models()[model]
    except KeyError:
        raise ConfigError(
            f"{name} names {model!r}, which the snapshot of MODEL_CONFIG_PATH does not list: "
            "no other model is taken in its place"
        ) from None
    return model


def capability(model_id: str) -> Capability:
    """What the snapshot documents about the model -- candidate values, not
    measured limits. ``ConfigError`` for a model the snapshot does not list."""
    entry = _entry(model_id)
    kind = entry.get("kind")
    if kind not in ("chat", "image"):
        raise ConfigError(f"MODEL_CONFIG_PATH: {model_id} has no kind of chat or image")
    listed = entry.get("modalities", ())
    if not isinstance(listed, (list, tuple)) or not all(isinstance(item, str) for item in listed):
        raise ConfigError(f"MODEL_CONFIG_PATH: the modalities of {model_id} are not a list")
    context = entry.get("context_tokens_candidate")
    if context is not None and (
        isinstance(context, bool) or not isinstance(context, int) or context < 1
    ):
        raise ConfigError(
            f"MODEL_CONFIG_PATH: the context size of {model_id} is not a whole number"
        )
    candidate_only = entry.get("candidate_only", False)
    if not isinstance(candidate_only, bool):
        raise ConfigError(f"MODEL_CONFIG_PATH: candidate_only of {model_id} is not true or false")
    modalities = frozenset(listed)
    return Capability(
        model_id=model_id,
        kind=kind,
        modalities=modalities,
        candidate_only=candidate_only,
        context_tokens_candidate=context,
        accepts_images=kind == "chat" and "image" in modalities,
        documented=entry,
    )


def _amount(model_id: str, entry: Mapping[str, Any], field: str) -> Decimal | None:
    value = entry.get(field)
    if value is None:
        return None
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        raise ConfigError(f"MODEL_CONFIG_PATH: {field} of {model_id} is not a price") from None
    if not amount.is_finite() or amount < 0:
        raise ConfigError(f"MODEL_CONFIG_PATH: {field} of {model_id} is not a price")
    return amount


def ceilings(settings: object | None = None) -> Mapping[str, Mapping[str, Any]]:
    """The ceilings the operator supplied for the models the snapshot bills
    by compute (PR-22), read from the document ``ART_COMPUTE_CEILINGS_PATH``
    names -- of ``settings`` when one is given, else of the process's own
    settings, which is what ``problems`` must not do (review M4). The
    setting is unset by default and in every profile, and no ceiling stands
    in this repository: unset, this is empty, and a compute-billed model has
    no price a call could be reserved at. A document that cannot be read, an
    entry without its figure, its source, its date and its approval, a
    figure the ledger cannot keep, or facts that are not text authorizes
    nothing: ``ConfigError``."""
    path = _setting(CEILINGS) if settings is None else getattr(settings, CEILINGS, None)
    if not path:
        return MappingProxyType({})
    try:
        document = json.loads(Path(path).read_bytes())
    except OSError:
        raise ConfigError(
            f"{CEILINGS}: cannot be read, so no compute-billed call is authorized"
        ) from None
    except ValueError:
        raise ConfigError(
            f"{CEILINGS}: is not JSON, so no compute-billed call is authorized"
        ) from None
    listed = document.get("models") if isinstance(document, dict) else None
    if not isinstance(listed, dict):
        raise ConfigError(f'{CEILINGS}: has no "models" object of a model and its ceiling')
    found: dict[str, Mapping[str, Any]] = {}
    for model_id, entry in listed.items():
        if not isinstance(model_id, str) or not model_id.strip() or not isinstance(entry, dict):
            raise ConfigError(f"{CEILINGS}: a ceiling is a model id and its object")
        for name in ("source", "date", "approval"):
            fact = entry.get(name)
            if not isinstance(fact, str) or not fact.strip() or len(fact) > 200:
                raise ConfigError(f"{CEILINGS}: the {name} of {model_id} is a short text")
        missing = [
            name for name in ("usd_per_image", "source", "date", "approval") if not entry.get(name)
        ]
        if missing:
            raise ConfigError(
                f"{CEILINGS}: the ceiling of {model_id} is missing {', '.join(missing)}"
            )
        try:
            amount = Decimal(str(entry["usd_per_image"]))
        except InvalidOperation:
            raise ConfigError(f"{CEILINGS}: the ceiling of {model_id} is not a price") from None
        try:
            bounded = amount.quantize(LEDGER_CENTS)
        except InvalidOperation:
            # A figure too large or too fine for the ledger's columns -- a
            # "1E+400" -- keeps no price: it would not survive the row.
            raise ConfigError(
                f"{CEILINGS}: the ceiling of {model_id} is not a price the ledger keeps"
            ) from None
        if bounded <= 0:
            # Finer than the columns keep -- a "0.000000001" -- is nothing
            # reserved and nothing bounded: it authorizes nothing.
            raise ConfigError(f"{CEILINGS}: the ceiling of {model_id} is not a positive price")
        found[model_id] = entry
    return _freeze(found)


def prices(model_id: str) -> Prices:
    """The candidate prices the snapshot documents for the model, and their
    source and date. A price the snapshot does not give is None -- except for
    an image model the snapshot bills by compute (it holds a measurement, not
    a price): for one of those, the ceiling the operator supplied in the
    document ``ART_COMPUTE_CEILINGS_PATH`` names stands as the price of an
    image, and its source is recorded where the snapshot's would be. Nothing
    else is looked up elsewhere. ``ConfigError`` for a model the snapshot
    does not list, for a price that is not one, and for a ceilings document
    that cannot be read."""
    document = _read(_setting("MODEL_CONFIG_PATH"))
    entry = _entry(model_id)
    per_image = _amount(model_id, entry, "output_usd")
    source = entry.get("source")
    if (
        per_image is None
        and entry.get("kind") == "image"
        # The ceilings stand for the models the snapshot bills by compute
        # alone (review L3): one billed by a fixed candidate price never
        # takes an operator's figure in place of its own.
        and entry.get("billing") == "compute"
    ):
        supplied = ceilings().get(model_id)
        if supplied is not None:
            per_image = Decimal(str(supplied["usd_per_image"]))
            source = supplied.get("source")
    verified = document.get("verified_live", False)
    if not isinstance(verified, bool):
        raise ConfigError("MODEL_CONFIG_PATH: verified_live is not true or false")
    return Prices(
        input_per_million=_amount(model_id, entry, "input_per_million_usd"),
        output_per_million=_amount(model_id, entry, "output_per_million_usd"),
        per_image=per_image,
        source=source if isinstance(source, str) and source else "",
        version=document["version"],
        verified_live=verified,
    )


def output_bound(operation: str) -> int:
    """The most output a call of the operation asks for and reserves.
    ``ConfigError`` for an operation that makes no text call."""
    bound = OUTPUT_TOKENS.get(operation)
    if bound is None:
        raise ConfigError(f"the operation {operation!r} makes no text call")
    return bound


def check_call(operation: str) -> tuple[str, Capability, Prices]:
    """``(model, capability, prices)`` for a call of ``operation``, or
    ``ConfigError`` before anything is written or asked: the model is
    configured and listed, it is a chat model, and its tokens have prices --
    a call that cannot be estimated is not made."""
    model = model_for(operation)
    capability_ = capability(model)
    if capability_.kind != "chat":
        raise ConfigError(f"{MODEL_SETTINGS[operation]} names {model!r}, which is an image model")
    price = prices(model)
    if price.input_per_million is None or price.output_per_million is None:
        raise ConfigError(
            f"{MODEL_SETTINGS[operation]} names {model!r}, for which the snapshot of "
            "MODEL_CONFIG_PATH has no token prices: a call cannot be estimated, so none is made"
        )
    return model, capability_, price


def bound_problems(path: object) -> list[str]:
    """The bounds of the snapshot itself, in every mode: a file larger than a
    snapshot can be, or a version longer than the column of a row keeps, is
    named even offline -- nothing can be spent there, but the file is broken
    and would be refused the moment it was read. What cannot be read at all
    is left to ``problems``, which knows the mode."""
    from travelbook.gateway.models import VERSION_MAX_LENGTH

    found: list[str] = []
    if not path:
        return found
    try:
        data = Path(path).read_bytes()
    except OSError:
        return found
    if len(data) > MAX_SNAPSHOT_BYTES:
        found.append(f"MODEL_CONFIG_PATH: is larger than {MAX_SNAPSHOT_BYTES} bytes")
        return found
    try:
        document = json.loads(data)
    except ValueError:
        return found
    version = document.get("version") if isinstance(document, dict) else None
    if isinstance(version, str) and len(version) > VERSION_MAX_LENGTH:
        found.append(
            f"MODEL_CONFIG_PATH: the version is longer than {VERSION_MAX_LENGTH} characters"
        )
    return found


def problems(settings: object) -> list[str]:
    """One human-readable line per problem of the model configuration; empty
    when it is usable. Called when Django starts.

    Offline, a snapshot that cannot be read is not a problem: nothing can be
    spent, and the gateway refuses when it is asked for a model. In a paid
    mode it is. Whatever can be read is checked in every mode: the bounds of
    the file and of its version, a configured model the snapshot does not
    list or lists as another kind than its use needs, and a default model a
    role of the snapshot names that differs from the setting -- and in live
    mode a model without token prices, and an L1 model that does not read
    images.
    """
    found: list[str] = []
    llm_mode = getattr(settings, "LLM_MODE", "offline")
    art_provider = getattr(settings, "ART_PROVIDER", "local")
    paid = llm_mode == "live" or art_provider == "runware"
    path = getattr(settings, "MODEL_CONFIG_PATH", None)
    found.extend(bound_problems(path))
    try:
        document = _read(path)
    except ConfigError as error:
        if paid:
            found.append(str(error))
        return found

    # The default model a role of the snapshot names is compared with the
    # setting in every mode: a deployment configured against the snapshot's
    # own defaults is drift, whatever the mode (ruling H).
    named_defaults = document.get("llm_default_by_role")
    if isinstance(named_defaults, dict):
        for role, setting in ROLE_SETTINGS.items():
            default = named_defaults.get(role)
            configured = str(getattr(settings, setting, "") or "").strip()
            if not configured or not isinstance(default, str) or default == configured:
                continue
            found.append(
                f"{setting}: names {configured}, but the snapshot names {default} "
                f"as the default for {role}"
            )

    base = document.get("api_base")
    configured_base = str(getattr(settings, "RUNWARE_BASE_URL", "") or "")
    if (
        isinstance(base, str)
        and base
        and configured_base
        and base.rstrip("/") != configured_base.rstrip("/")
    ):
        found.append("RUNWARE_BASE_URL: differs from the api_base of the model snapshot")

    # (PR-22) In a paid art mode, a ceilings document that cannot be read
    # authorizes nothing: it is named at start-up, not on the first call --
    # read from the settings this call was given, not from the process's own
    # (review M4). The route is confirmed by a person with a true or a
    # false: any other value would be read as its truthiness.
    if art_provider == "runware":
        confirmed = getattr(settings, "RUNWARE_QWEN_ROUTE_CONFIRMED", False)
        if not isinstance(confirmed, bool):
            found.append("RUNWARE_QWEN_ROUTE_CONFIRMED: is not true or false")
        try:
            ceilings(settings)
        except ConfigError as error:
            found.append(str(error))

    for name in dict.fromkeys(MODEL_SETTINGS.values()):
        model = str(getattr(settings, name, "") or "").strip()
        if not model:
            continue
        image_model = name.startswith("RUNWARE_ART_")
        entry = document["models"].get(model)
        if entry is None:
            found.append(
                f"{name}: names {model}, which the snapshot of MODEL_CONFIG_PATH does not list"
            )
            continue
        wanted = "image" if image_model else "chat"
        if entry.get("kind") != wanted:
            found.append(
                f"{name}: names {model}, which the snapshot lists as {entry.get('kind')!r}, "
                f"not as {'an' if wanted == 'image' else 'a'} {wanted} model"
            )
        if llm_mode == "live" and not image_model:
            if (
                entry.get("input_per_million_usd") is None
                or entry.get("output_per_million_usd") is None
            ):
                found.append(
                    f"{name}: names {model}, which the snapshot lists without token prices"
                )
            if name == "RUNWARE_MODEL_L1" and "image" not in tuple(entry.get("modalities", ())):
                found.append(
                    f"{name}: names {model}, which the snapshot lists without image input; "
                    "L1 reads photos"
                )

    return found


def verify(settings: object) -> None:
    """``ImproperlyConfigured`` when the model configuration has a problem.
    What a usable configuration is served under is written for the log: the
    date the snapshot gives itself and the digest every row will keep, so
    that a changed file is visible at once (ruling H)."""
    found = problems(settings)
    if found:
        raise ConfigError("Invalid model configuration:\n- " + "\n- ".join(found))
    try:
        dated, digest = dated_version(), version()
    except ConfigError:
        return  # offline with nothing readable: problems already said what matters
    logger.info("gateway: the model snapshot is dated %s (config version %s)", dated, digest)


__all__ = [
    "CEILINGS",
    "MAX_SNAPSHOT_BYTES",
    "MODEL_SETTINGS",
    "OUTPUT_TOKENS",
    "ROLE_SETTINGS",
    "TEXT_OPERATIONS",
    "Capability",
    "ConfigError",
    "Prices",
    "api_base",
    "bound_problems",
    "capability",
    "ceilings",
    "check_call",
    "dated_version",
    "model_for",
    "models",
    "output_bound",
    "prices",
    "problems",
    "verify",
    "version",
]
