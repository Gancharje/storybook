"""Non-geographic V11 diagram: fixed node legend and explicit relation rows.

No distance, coordinate or implicit adjacency is derived from the payload.
Every connector corresponds to exactly one authenticated relation; the fixed
row layout avoids crossing labels or implying a geographical path.
"""

from travelbook.artwork.graphics import diagrams, identity, ratings, svg, typography

MAX_NODES = 12
MAX_EDGES = 24


def _fallback(facts):
    return ratings.Graphic(None, {"place_names": list(facts["place_names"])}, "text")


def render(kind, payload, *, facts, width, height, evidence_hashes=None, request_binding=None):
    if kind != "V11":
        raise svg.GraphicUnavailable("Not a schematic contract.")
    nodes, edges = payload["nodes"], payload["edges"]
    if (
        facts.get("supported") is not True
        or payload["schematic"] is not True
        or not 1 <= len(nodes) <= MAX_NODES
        or not 1 <= len(edges) <= MAX_EDGES
    ):
        return _fallback(facts)
    labels = [node["label"] for node in nodes]
    ids = {node["id"]: index + 1 for index, node in enumerate(nodes)}
    if (
        labels != facts["place_names"]
        or len(ids) != len(nodes)
        or any(
            edge["a"] not in ids or edge["b"] not in ids or edge["a"] == edge["b"] for edge in edges
        )
    ):
        return _fallback(facts)
    geometry = identity.geometry(width, height)
    width, height = geometry["width_um"] / 1000, geometry["height_um"] / 1000
    root = svg.canvas(width, height)
    font = typography.face(diagrams.STYLE["family"])
    # The ordered node legend has two columns; relation rows use one column
    # for <=12 edges and two otherwise. No graph-layout or coordinate solver.
    node_rows = (len(nodes) + 1) // 2
    columns = 1 if len(edges) <= 12 else 2
    edge_rows = (len(edges) + columns - 1) // columns
    edge_start = 18 + 8 * node_rows
    if width < 70 or height < edge_start + 10 * edge_rows + 5:
        return _fallback(facts)
    try:
        diagrams._text(root, font, "Schematic (not geographic)", 5, 8, width)
        for index, label in enumerate(labels):
            x = 5 + (index % 2) * width / 2
            y = 16 + 8 * (index // 2)
            typography.line(root, font, f"{index + 1}. {label}", x, y, 4, width / 2 - 10)
        cell = width / columns
        for index, edge in enumerate(edges):
            column, row = divmod(index, edge_rows)
            left = column * cell + 5
            y = edge_start + 10 * row
            a, b = ids[edge["a"]], ids[edge["b"]]
            # The exact relation text sits above its own connector. Endpoint
            # numbers refer only to the confirmed node legend.
            typography.line(root, font, f"{a} {edge['relation']} {b}", left, y, 4, cell - 10)
            diagrams._line(root, left + 1, y + 3, left + cell - 11, y + 3)
        return diagrams._finish(
            kind, payload, facts, root, font, geometry, evidence_hashes, request_binding
        )
    except svg.GraphicUnavailable:
        return _fallback(facts)
