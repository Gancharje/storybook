"""The rating preparation boundary authenticates the real persisted request."""

import pytest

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
from travelbook.artwork.graphics import identity, preparation, ratings
from travelbook.catalog import lifecycle
from travelbook.core.errors import ApiError
from travelbook.knowledge import services
from travelbook.knowledge.models import Evidence

pytestmark = [pytest.mark.django_db(transaction=True), runs_the_handler]


@pytest.mark.parametrize("substitution", [{"scale_max": 10}, {"unit": "stars"}])
def test_rating_preparation_cannot_replace_the_confirmed_value(facts, substitution):
    book, answer, scope = facts
    record = claim(book, answer, scope, scope, "rating", 4)
    payload = {
        "claim_ref": ref("claim", record),
        "label": "Rating",
        "numeric_value": 4,
        "scale_min": 1,
        "scale_max": 5,
        "unit": "points",
    }
    request = make(book, "I01", "rating", scope, scope, [answer], payload | substitution)
    revision = book.trip.current_revision
    lifecycle.transition(book.trip, request.pk, "approved", expected_revision=revision)
    request.refresh_from_db()
    assert request.status == "approved"
    services.append_evidence(
        book.trip,
        source_ref=answer,
        target_ref=ref("claim", record),
        original_text="A first measurement, then a second measurement.",
        original_data={
            "kind": "rating",
            "predicate": "rating",
            "value": 4,
            "label": "Rating",
            "scale_min": 1,
            "scale_max": 5,
            "unit": "points",
        },
        status=Evidence.Status.VERIFIED,
        provenance_value={"producer": "host"},
    )
    assert ratings.render("I01", request.payload, predicate="rating", value=4, confirmed=True).data
    with pytest.raises(ApiError, match="verified evidence does not match") as caught:
        preparation.prepare(book.trip, request.pk, revision)
    assert caught.value.code == "component_unavailable"


def test_rating_preparation_binds_current_evidence(facts):
    book, answer, scope = facts
    record = claim(book, answer, scope, scope, "rating", "Good")
    request = make(
        book,
        "I01",
        "rating",
        scope,
        scope,
        [answer],
        {
            "claim_ref": ref("claim", record),
            "label": "Good",
            "numeric_value": None,
            "scale_min": None,
            "scale_max": None,
            "unit": None,
        },
    )
    revision = book.trip.current_revision
    lifecycle.transition(book.trip, request.pk, "approved", expected_revision=revision)
    request.refresh_from_db()
    assert request.status == "approved"
    result = preparation.prepare(book.trip, request.pk, revision)
    assert result.data and b"Good" in result.data
    assert ref("claim", record) in result.manifest["evidence_hashes"]
    services.append_evidence(
        book.trip,
        source_ref=answer,
        target_ref=ref("claim", record),
        original_text="A first measurement, then a second measurement.",
        status=Evidence.Status.VERIFIED,
        provenance_value={"producer": "host"},
    )
    changed = preparation.prepare(book.trip, request.pk, revision)
    assert changed.data == result.data
    assert changed.manifest["evidence_hashes"] != result.manifest["evidence_hashes"]
    assert not identity.matches(result.manifest, changed.manifest)
