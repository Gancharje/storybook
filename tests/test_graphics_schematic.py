"""V11 preparation authenticates every edge, not just its place endpoints."""

import pytest

from tests.test_artwork_production import approve
from tests.test_materialization_evidence import (
    book as book,
)
from tests.test_materialization_evidence import (
    claim,
    make,
    ref,
    runs_the_handler,
)
from tests.test_materialization_evidence import (
    facts as facts,
)
from tests.test_materialization_evidence import (
    models_in_settings as models_in_settings,
)
from tests.test_materialization_evidence import (
    paid_calls_outside_a_transaction as paid_calls_outside_a_transaction,
)
from travelbook.artwork.graphics import identity, preparation, svg
from travelbook.core.errors import ApiError
from travelbook.knowledge import services
from travelbook.knowledge.models import Evidence

pytestmark = [pytest.mark.django_db(transaction=True), runs_the_handler]


def test_schematic_relations_and_text_fallback(facts):
    book, answer, scope = facts
    one = claim(book, answer, scope, scope, "place", "One")
    two = claim(book, answer, scope, scope, "place", "Two")
    payload = {
        "schematic": True,
        "nodes": [
            {"id": "a", "label": "One", "source_refs": [ref("claim", one)]},
            {"id": "b", "label": "Two", "source_refs": [ref("claim", two)]},
        ],
        "edges": [{"a": "a", "b": "b", "relation": "route", "source_refs": [answer]}],
    }
    revision = book.trip.current_revision

    def request(data):
        return approve(book.trip, make(book, "V11", "map", scope, scope, [answer], data))

    def render(row):
        return preparation.prepare(book.trip, row.pk, revision, width=140, height=80)

    unsupported = request(payload)
    missing = render(unsupported)
    assert missing.data is None and missing.fallback == "text"
    assert missing.manifest["place_names"] == ["One", "Two"]
    empty = request(payload | {"edges": []})
    assert render(empty).fallback == "text"
    with pytest.raises(ApiError):
        services.materialization_evidence(
            book.trip, empty.pk, "diagram", expected_revision=revision
        )
    services.append_evidence(
        book.trip,
        source_ref=answer,
        target_ref=ref("request", unsupported),
        original_text="A first measurement, then a second measurement.",
        original_data={
            "kind": "schematic_relation",
            "a": ref("claim", one),
            "b": ref("claim", two),
            "relation": "route",
        },
        status=Evidence.Status.VERIFIED,
        provenance_value={"producer": "host"},
    )
    rendered = render(unsupported)
    assert rendered.data
    _, root = svg.parse(rendered.data)
    assert len(list(root.iter("line"))) == 1
    labels = [node.text for node in root.iter("text")]
    assert "1. One" in labels and "2. Two" in labels
    assert any("route" in label for label in labels)
    assert identity.matches(rendered.manifest, render(unsupported).manifest)
    assert (
        preparation.reconstruct(book.trip, unsupported.pk, revision, rendered, width=140, height=80)
        == rendered
    )
    altered = request(payload | {"edges": [payload["edges"][0] | {"relation": "near"}]})
    assert render(altered).fallback == "text"
    # Same confirmed endpoints and one valid relation cannot authorize an
    # additional unsupported connection, even in a valid schema.
    from travelbook.catalog.models import ComponentRequest

    ComponentRequest.objects.filter(pk=unsupported.pk).update(
        payload=payload
        | {"edges": [payload["edges"][0], payload["edges"][0] | {"relation": "near"}]}
    )
    result = render(unsupported)
    assert result.data is None and result.fallback == "text"
    with pytest.raises(ApiError):
        preparation.reconstruct(book.trip, unsupported.pk, revision, rendered, width=140, height=80)
