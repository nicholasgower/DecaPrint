"""Fixtures for the in-process REST API tests.

The application lives in ``tests/_fakes/app.py`` so the API tests and any other
test that needs a running app share one implementation. Importing the fixtures
here makes them available to every module in this directory.
"""

import pytest
from _fakes.app import api_app, api_client  # noqa: F401

API_VERSION_2 = {"X-OctoPrint-Api-Version": "2.0.0"}


@pytest.fixture
def v2():
    """Headers that select the 2.0.0 API variant."""
    return dict(API_VERSION_2)


@pytest.fixture
def connected(request):
    """Connect the fake printer and return the connector.

    Connecting directly (instead of through ``POST /api/connection``) keeps the
    permission table independent of the connection permission.
    """
    client = request.getfixturevalue("api_client")
    printer = client.application.printer
    if not printer.is_operational():
        printer.connect(connector="fake", parameters={})
    assert printer.is_operational()
    yield printer.current_connection
