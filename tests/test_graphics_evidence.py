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
from travelbook.artwork.graphics import preparation
from travelbook.catalog import lifecycle
from travelbook.core.errors import ApiError

pytestmark = [pytest.mark.django_db(transaction=True), runs_the_handler]


def test_rating_preparation_cannot_replace_the_confirmed_value(facts):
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
            "scale_min": 0,
            "scale_max": 10,
            "unit": "points",
        },
    )
    with pytest.raises(ApiError) as caught:
        preparation.prepare(book.trip, request.pk, book.trip.current_revision)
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
    result = preparation.prepare(book.trip, request.pk, revision)
    assert result.data and b"Good" in result.data
    assert ref("claim", record) in result.manifest["evidence_hashes"]
