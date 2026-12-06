"""What a visitor without a session can reach: the whole route table.

The routes are read from the root URL configuration, so that a route added
later is checked without being listed here. A visitor gets a successful
answer from the account pages and the probes alone; everything else sends
them to the sign-in page, refuses them, or says nothing (404).
"""

import re
import uuid

import pytest
from django.urls import get_resolver

STAND_IN = str(uuid.UUID(int=42))
FILE = f"{STAND_IN}/pdf/{STAND_IN}.pdf"

# Readable without a session: making and entering an account, and the probes.
PUBLIC = {
    "/",
    "/healthz",
    "/healthz/",
    "/readyz",
    "/readyz/",
    "/accounts/signup/",
    "/accounts/login/",
}
METHODS = ("get", "head", "post", "put", "patch", "delete", "options")


def every_route(prefix="/", patterns=None) -> list[str]:
    """Every path of the root configuration, with a stand-in for a parameter."""
    routes = []
    for item in get_resolver().url_patterns if patterns is None else patterns:
        route = prefix + str(item.pattern)
        if hasattr(item, "url_patterns"):
            routes += every_route(route, item.url_patterns)
        else:
            route = re.sub(r"<path:[^>]+>", FILE, route)
            routes.append(re.sub(r"<[^>]+>", STAND_IN, route))
    return routes


@pytest.mark.django_db
def test_a_visitor_gets_a_successful_answer_from_the_account_pages_and_the_probes_alone(client):
    routes = every_route()
    # The table was really read, and the list of public routes has no stale entry.
    assert PUBLIC | {"/trips/", f"/trips/{STAND_IN}/files/{FILE}", "/api/v1/trips"} <= set(routes)

    for route in PUBLIC:
        if route == "/":
            # The root sends a visitor on to the trips, and so to the sign-in page.
            assert client.get(route).status_code == 302
        else:
            # Readiness may say 503: a test run has no broker.
            assert client.get(route).status_code in (200, 503), route

    for route in [route for route in routes if route not in PUBLIC]:
        for method in METHODS:
            response = getattr(client, method)(route)
            status = response.status_code
            if status == 200 and method == "options":
                # The methods a class-based route has, and no content at all.
                assert response.content == b"", (route, response.content)
            else:
                assert not 200 <= status < 300, (method, route, status)
