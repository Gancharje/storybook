"""The live gate of PR-22: ``python manage.py art_probe --live --stage
PR-22``.

Four smokes -- one FLUX text-to-image, one FLUX edit, one Qwen
text-to-image, one Qwen edit -- each a reserved and settled call through the
art road: the gate is paid too, and nothing in it asks the provider
unguarded. It refuses to start without ``ART_PROVIDER=runware``,
``LLM_MODE=live``, the key, ``PROJECT_BUDGET_USD`` and a cap for the stage
named. The Qwen smokes run only when ``RUNWARE_QWEN_ROUTE_CONFIRMED`` is
set; the others are never switched to Qwen, and a refusal never changes the
model.

Every picture is synthetic and made here: a plain square of one colour as a
PNG, and a prompt that names no person and no place. The accepted pictures
are stored in the private store under the prefix of ``--trip`` -- the id of
a trip made for this probe, as ``smoke_jobs`` takes one -- or, without it,
under a scope of the probe's own: an id with no record, which the output
names so that its files can be removed with it. The gate prints, per smoke,
what was observed -- the code of a refusal, or the model call, its task
UUID, the cost and the facts of the picture -- and nothing else: no key, no
prompt text, no image. One smoke that ends in a refusal of the budget or an
unknown fate stops the gate.

The command reaches a trip by nothing but its id (the gateway imports
nothing of ``trips``): the trip itself is made by the step that calls this.

Nothing calls this command on its own. Offline fixtures are not live
evidence: there is no ``--offline`` here, because the card's smokes are the
live gate (G3), and a rehearsal would prove nothing about it.
"""

from __future__ import annotations

import json
import struct
import uuid
import zlib
from types import SimpleNamespace
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.test import override_settings

from travelbook.core.errors import ApiError
from travelbook.core.storage import LocalStorage
from travelbook.gateway import art, budget, config, runtime
from travelbook.gateway.interface import Image
from travelbook.gateway.transport import FLUX_AIR, QWEN_AIR

# What is asked: synthetic text, and the synthetic picture as the one
# reference of an edit. Nothing of a person, nothing read from a file.
PROMPT_TEXT = (
    "Synthetic probe, not user content: a plain ink square of one colour on "
    "a plain paper ground, no people, no text, no lettering."
)
PROMPT_EDIT = (
    "Synthetic probe, not user content: keep the supplied object recognisable "
    "and redraw it as a plain ink study on plain paper, no people, no text."
)

# (the smoke, the operation, the model, carries a reference)
SMOKES = (
    ("flux_text", "art_scene", FLUX_AIR, False),
    ("flux_edit", "art_edit", FLUX_AIR, True),
    ("qwen_text", "art_scene", QWEN_AIR, False),
    ("qwen_edit", "art_edit", QWEN_AIR, True),
)

# The model each operation is configured with (``gateway.config``).
MODEL_SETTINGS = {"art_scene": "RUNWARE_ART_COMPLEX_MODEL", "art_edit": "RUNWARE_ART_SIMPLE_MODEL"}

# What ends the gate: a refusal of the budget, a call of unknown fate (a 5xx
# and an undocumented answer among them -- ruling 2), the provider refusing
# the credentials (an invalid key would refuse every smoke that follows), a
# picture the build refused after it was paid for (L6: the next smoke would
# pay for what this build cannot accept again), and a road that is disabled
# here. An overload or a rate limit ran nothing: its smoke is recorded and
# the gate goes on.
STOP = frozenset(
    {
        budget.EXHAUSTED,
        budget.FROZEN,
        "outcome_unknown",
        "provider_refused",
        art.INVALID_OUTPUT,
        art.ART_DISABLED,
    }
)


def _png(size: int = 16) -> bytes:
    """A tiny picture made here: a plain square of one colour, as a PNG.
    Nothing of a person, nothing read from a file."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    row = b"\x00" + bytes((40, 96, 160)) * size
    header = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(row * size))
        + chunk(b"IEND", b"")
    )


def _probe_scope(asked: str | None) -> tuple[Any, str]:
    """The scope the probe's pictures are stored under: the trip the
    operator named, or a scope of the probe's own -- an id with no record,
    which the output names so that its files can be removed with it."""
    if asked:
        scope = str(uuid.UUID(asked))  # a malformed id is refused before anything
        return SimpleNamespace(id=scope), scope
    made = str(uuid.uuid4())
    return SimpleNamespace(id=made), made


def _require_paid(stage: str | None) -> str:
    """The paid gate runs only with everything that lets a call be made."""
    if str(getattr(settings, "ART_PROVIDER", "local")) != "runware":
        raise CommandError("ART_PROVIDER is not runware: the art road makes no live call.")
    if runtime.mode() != "live":
        raise CommandError("LLM_MODE is not live: the paid gate does not run.")
    if not getattr(settings, "RUNWARE_API_KEY", ""):
        raise CommandError("RUNWARE_API_KEY is not set: the paid gate does not run.")
    if getattr(settings, "PROJECT_BUDGET_USD", None) is None:
        raise CommandError("PROJECT_BUDGET_USD is unset: live calls are blocked.")
    if not stage:
        raise CommandError("--stage is required: it names the cap the calls are made under.")
    try:
        caps = budget.read_caps()
    except config.ConfigError as error:
        raise CommandError(str(error)) from None
    if caps.stage_usd is None or stage not in caps.stage_usd:
        raise CommandError(
            f"DEV_STAGE_BUDGETS_PATH authorizes no cap for the stage {stage!r}: "
            "live calls are blocked."
        )
    return stage


def _saying(
    artwork: art.Artwork | None, smoke: str, model: str, observed: str, *, key: str | None = None
) -> dict[str, Any]:
    """One line of the gate: the smoke, the model, what was observed and --
    for an accepted picture -- its facts, its cost and the key the probe
    stored it under. Nothing of what was sent, and no image."""
    if artwork is None:
        return {"smoke": smoke, "model": model, "observed": observed}
    return {
        "smoke": smoke,
        "model": artwork.model,
        "observed": observed,
        "model_call_id": str(artwork.model_call_id),
        "task_uuid": str(artwork.task_uuid),
        "mode": artwork.mode,
        "label": artwork.label,
        "seed": artwork.seed,
        "cost_usd": None if artwork.cost_usd is None else budget.text(artwork.cost_usd),
        "width": artwork.width,
        "height": artwork.height,
        "alpha_channel": artwork.alpha_channel,
        "transparent_pixels": artwork.transparent_pixels,
        "key": key,
        "stored": key is not None,
    }


def run(*, stage: str, trip: str | None = None) -> dict[str, Any]:
    """The gate, as the document it prints. Every call is made under the
    stage, through the guarded road."""
    stage = _require_paid(stage)
    scope, named = _probe_scope(trip)
    result: dict[str, Any] = {
        "live": True,
        "stage": stage,
        "snapshot_version": config.version(),
        "qwen_route_confirmed": bool(getattr(settings, "RUNWARE_QWEN_ROUTE_CONFIRMED", False)),
        "scope": named,
        "smokes": [],
        "stopped": None,
    }
    road = art.make_art_caller()
    for smoke, operation, model, with_reference in SMOKES:
        if model == QWEN_AIR and not result["qwen_route_confirmed"]:
            result["smokes"].append(
                {"smoke": smoke, "model": model, "observed": "skipped: route not confirmed"}
            )
            continue
        references = (Image(data=_png(), media_type="image/png"),) if with_reference else ()
        entry_model = model
        observed, artwork, stored_key = "accepted", None, None
        stops = False
        with override_settings(**{MODEL_SETTINGS[operation]: model}):
            try:
                with budget.stage(stage):
                    artwork = road(
                        trip=scope,
                        operation=operation,
                        positive_prompt=PROMPT_EDIT if with_reference else PROMPT_TEXT,
                        width=1024,
                        height=1024,
                        references=references,
                    )
            except ApiError as error:
                observed, stops = error.code, error.code in STOP
            except config.ConfigError as error:
                observed = f"not_configured ({error})"[:120]
        if artwork is not None:
            # The caller stores (ruling 5 of the review): the road returned
            # the validated, metadata-free bytes, and the probe puts them in
            # the private store under the scope of its own. The save is
            # whole-or-nothing, and what was paid for is never asked of the
            # model again: a smoke that was refused after payment is
            # recorded with its code and no file of it exists.
            stored_key = LocalStorage(settings.MEDIA_ROOT_PRIVATE).save(
                scope.id, "art", artwork.png, "png"
            )
        result["smokes"].append(_saying(artwork, smoke, entry_model, observed, key=stored_key))
        if stops:
            result["stopped"] = observed
            break
    ledger = budget.current()
    result["ledger"] = {
        "spent_usd": budget.text(ledger.spent_usd),
        "reserved_usd": budget.text(ledger.reserved_usd),
        "unknown_usd": budget.text(ledger.unknown_usd),
        "frozen": ledger.frozen,
    }
    return result


class Command(BaseCommand):
    help = (
        "The gate of PR-22: four paid smokes through the guarded art road "
        "(--live --stage <stage>), synthetic pictures only."
    )

    def add_arguments(self, parser):
        parser.add_argument("--live", action="store_true", help="the paid run")
        parser.add_argument("--stage", help="the stage of development the calls are made under")
        parser.add_argument(
            "--trip",
            help="the id of a trip made for this probe; its pictures are stored under it",
        )

    def handle(self, *args, **options):
        if not options["live"]:
            raise CommandError(
                "The gate is the live run: give --live --stage <stage>. "
                "Offline fixtures are not live evidence."
            )
        try:
            result = run(stage=options["stage"], trip=options["trip"])
        except ValueError as error:
            raise CommandError(str(error)) from None
        self.stdout.write(json.dumps(result, indent=2))
