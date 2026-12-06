"""Candidate model policy. A published price is not a verified live route."""

import hashlib
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from travelbook.contracts.parsing import NotAnObject, parse_output
from travelbook.gateway.transport import BASE_URL, OPERATIONS, Route

CANDIDATE_FILE = Path(__file__).with_name("data") / "runware_models.json"
ROLE = {
    "l1": "L1",
    "l2": "L2",
    "l3": "L3",
    "l4": "L4",
    "l5_plan": "L5",
    "l5_write": "L5",
    "l5_review": "L5",
}


@dataclass(frozen=True, slots=True)
class Candidate:
    route: Route
    snapshot_hash: str
    context_limit: int
    input_price: Decimal
    output_price: Decimal


def _price(value):
    if not isinstance(value, str):
        raise ValueError("Price must be an exact decimal string.")
    try:
        price = Decimal(value)
    except InvalidOperation:
        raise ValueError("Invalid price.") from None
    if not price.is_finite() or price <= 0:
        raise ValueError("Invalid price.")
    return price


def candidate(operation, *, output_limit, path=CANDIDATE_FILE, model=None):
    if operation not in OPERATIONS or type(output_limit) is not int or output_limit < 1:
        raise ValueError("Invalid operation or limit.")
    with Path(path).open("rb") as stream:
        raw = stream.read(256 * 1024 + 1)
    try:
        data = parse_output(raw, limit=256 * 1024)
        if data.get("provider") != "runware" or data.get("api_base") != BASE_URL:
            raise ValueError("Invalid provider.")
        selected = model or data["llm_default_by_role"][ROLE[operation]]
        row = data["models"][selected]
        modalities = row["modalities"]
        context = row["context_tokens_candidate"]
        if (
            row["kind"] != "chat"
            or row.get("candidate_only")
            or "text" not in modalities
            or (operation == "l1" and "image" not in modalities)
            or type(context) is not int
            or not output_limit < context
        ):
            raise ValueError("Unsupported candidate.")
        return Candidate(
            Route(selected, operation, output_limit, "max_tokens", verified=False),
            hashlib.sha256(raw).hexdigest(),
            context,
            _price(row["input_per_million_usd"]),
            _price(row["output_per_million_usd"]),
        )
    except (KeyError, TypeError, NotAnObject):
        raise ValueError("Invalid candidate configuration.") from None
