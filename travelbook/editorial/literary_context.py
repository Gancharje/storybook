"""Lossless compact L5 input encoding, without choosing literary material.

Only homogeneous arrays of records are represented as tables. Column names
are explicit and canonical IDs and literal values are never shortened. The
photo table shares nested observation/object columns across the whole corpus.
All remaining values, including the original answer objects, stay verbatim.
"""

import json
from dataclasses import replace

from travelbook.gateway.prompts import build_prompt

PHOTO_COLUMNS = ("asset_id", "description", "observations", "objects")
OBSERVATION_COLUMNS = ("observation_ref", "text", "certainty")
OBJECT_COLUMNS = ("object_ref", "label", "bbox_xyxy", "attributes", "certainty")
TABLES = (
    "topics",
    "memories",
    "claims",
    "relations",
    "available_component_requests",
    "component_capabilities",
    "scopes",
)


def _values(row, columns):
    if set(row) != set(columns):
        raise ValueError("Unexpected compact record fields.")
    return [row[key] for key in columns]


def _photos(rows):
    if any(
        set(photo) != set(PHOTO_COLUMNS)
        or any(set(item) != set(OBSERVATION_COLUMNS) for item in photo["observations"])
        or any(set(item) != set(OBJECT_COLUMNS) for item in photo["objects"])
        for photo in rows
    ):
        # A future source schema may add a field. Retain the whole object
        # rather than silently dropping it from the compact form.
        return rows
    return {
        "columns": list(PHOTO_COLUMNS),
        "nested_columns": {
            "observations": list(OBSERVATION_COLUMNS),
            "objects": list(OBJECT_COLUMNS),
        },
        "rows": [
            [
                row["asset_id"],
                row["description"],
                [_values(item, OBSERVATION_COLUMNS) for item in row["observations"]],
                [_values(item, OBJECT_COLUMNS) for item in row["objects"]],
            ]
            for row in rows
        ],
    }


def _table(rows):
    if not rows:
        return rows
    columns = sorted(rows[0])
    if any(set(row) != set(columns) for row in rows):
        return rows
    return {"columns": columns, "rows": [_values(row, columns) for row in rows]}


def compact(context):
    """Encode selected lists structurally; preserve originals and complete manifests."""
    packed = dict(context)
    packed["photo_descriptions"] = _photos(context["photo_descriptions"])
    for key in TABLES:
        packed[key] = _table(context[key])
    packed["context_encoding"] = "compact-v1"
    packed["encoding_guide"] = (
        "A record table has columns and rows. Each row is an object in that column order; "
        "nested_columns describe arrays of records inside a cell. Empty or heterogeneous "
        "lists remain ordinary JSON. All IDs and literal values are original, not aliases. "
        "Use the supplied typed IDs in the output, not positions. "
        "This is the complete source, not a selection or summary."
    )
    return packed


def _expand(table):
    if isinstance(table, list):
        return table
    columns = table["columns"]
    nested = table.get("nested_columns", {})
    rows = []
    for values in table["rows"]:
        row = dict(zip(columns, values, strict=True))
        for key, names in nested.items():
            row[key] = [dict(zip(names, item, strict=True)) for item in row[key]]
        rows.append(row)
    return rows


def expand(packed):
    """Inverse for regression checks and audit tooling; not a model decoder."""
    if packed.get("context_encoding") != "compact-v1":
        raise ValueError("Unknown compact context encoding.")
    context = {
        key: value
        for key, value in packed.items()
        if key not in {"context_encoding", "encoding_guide"}
    }
    for key in ("photo_descriptions", *TABLES):
        context[key] = _expand(context[key])
    return context


def compact_prompt(context):
    packed = compact(context)
    request = build_prompt("l5_plan", packed, selector="global")
    return replace(
        request,
        user=json.dumps(
            packed, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
        ),
    )
