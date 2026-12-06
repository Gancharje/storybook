"""Operator-supplied verified route; the bundled candidate file cannot authorize."""

import hashlib
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from django.conf import settings

from travelbook.contracts.parsing import NotAnObject, parse_output
from travelbook.gateway.budget import BudgetDenied, Quote, money, quote_text, token_count
from travelbook.gateway.model_policy import ROLE
from travelbook.gateway.transport import BASE_URL, Route


@dataclass(frozen=True, slots=True)
class LivePlan:
    route: Route
    quote: Quote
    stage: str
    accepted_models: tuple[str, ...]
    max_wire_bytes: int
    input_price: Decimal
    output_price: Decimal
    verified_at: str


def load_live_plan(operation):
    """Only explicit measured configurations; ordinary development stays offline."""
    try:
        if operation not in ROLE or settings.RUNWARE_BASE_URL != BASE_URL:
            raise ValueError
        with Path(settings.MODEL_CONFIG_PATH).open("rb") as stream:
            raw = stream.read(256 * 1024 + 1)
        data = parse_output(raw, limit=256 * 1024)
        if (
            data.get("provider") != "runware"
            or data.get("api_base") != BASE_URL
            or data.get("verified_live") is not True
            or data.get("approved_stage") not in {"PR-32", "PR-33"}
        ):
            raise ValueError
        # PR-07 synthetic probes and PR-22 graphic smoke are separate entry points.
        model = getattr(settings, f"RUNWARE_MODEL_{ROLE[operation]}")
        row = data["models"][model]
        if (
            row["kind"] != "chat"
            or row.get("candidate_only")
            or any(
                row.get(flag) is not True
                for flag in (
                    "capability_verified",
                    "price_verified",
                    "privacy_verified",
                    "input_bound_approved",
                )
            )
            or "text" not in row["modalities"]
            or (operation == "l1" and "image" not in row["modalities"])
        ):
            raise ValueError
        verified_at = row["verified_at"]
        if date.fromisoformat(verified_at) > date.today():
            raise ValueError
        operation_row = row["operations"][operation]
        input_bound = token_count(operation_row["max_input_tokens"])
        output = token_count(operation_row["max_output_tokens"])
        context = token_count(row["context_tokens_verified"])
        wire_bound = operation_row["max_wire_bytes"]
        limit_field = operation_row["limit_field"]
        models = row["accepted_response_models"]
        path = row.get("cost_path", [])
        if (
            not input_bound
            or not output
            or input_bound + output > context
            or type(wire_bound) is not int
            or not 1 <= wire_bound <= 32 * 1024 * 1024
            or limit_field not in {"max_tokens", "max_completion_tokens"}
            or not isinstance(models, list)
            or not models
            or any(not isinstance(item, str) or not item or len(item) > 160 for item in models)
            or not isinstance(path, list)
            or any(not isinstance(part, str) or not part or len(part) > 60 for part in path)
            or not isinstance(row["input_per_million_usd"], str)
            or not isinstance(row["output_per_million_usd"], str)
        ):
            raise ValueError
        input_price = money(row["input_per_million_usd"])
        output_price = money(row["output_per_million_usd"])
        if not input_price or not output_price:
            raise ValueError
        quote = quote_text(
            modality="vision" if operation == "l1" else "text",
            max_input=input_bound,
            max_output=output,
            input_per_million=input_price,
            output_per_million=output_price,
            snapshot_hash=hashlib.sha256(raw).hexdigest(),
            model=model,
            source=row["source"],
            verified=True,
        )
        return LivePlan(
            Route(model, operation, output, limit_field, True, tuple(path)),
            quote,
            data["approved_stage"],
            tuple(models),
            wire_bound,
            input_price,
            output_price,
            verified_at,
        )
    except (OSError, KeyError, TypeError, ValueError, NotAnObject, BudgetDenied):
        raise BudgetDenied("unverified_price") from None
