"""Fixtures."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Generator
from typing import Any
from unittest.mock import patch

import aiohttp
from aiohttp.test_utils import TestServer
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant
import pytest

from custom_components.brunata_fetcher.config_flow import SECTIONS
from custom_components.brunata_fetcher.const import (
    CONF_AVAILABLE_EXTRAS,
    CONF_BASE_URL,
    CONF_EXTRAS,
    CONF_IMPORT_HISTORY,
    CONF_METERS,
    CONF_REWRITE_STATISTICS,
    CONF_SAP_CLIENT,
    CONF_SCAN_INTERVAL_HOURS,
    CONF_UNITS,
    DOMAIN,
    PORTALS,
)

from .common import MockConfigEntry
from .fake_portal import EMAIL, PASSWORD, UNIT, USER_ID, FakePortal

ALL_METERS = [
    "hz01_kwh",
    "hz01_kwh_adjusted",
    "kw01_native",
    "kw01_native_without_hot_water",
    "ww01_kwh",
    "ww01_native",
]
ALL_EXTRAS = [
    "last_month",
    "previous_forecast",
    "current_month",
    "property_average",
    "national_average",
    "property_percent",
    "property_percent_month",
]


def in_sections(fields: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Return fields as the dialogs send them."""
    return {
        name: {field: value for field, value in fields.items() if field in names}
        for name, names in SECTIONS.items()
    }


def defaults(
    result: dict[str, Any], fields: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Return the fields of a dialog with their defaults, without the groups."""
    data = result["data_schema"](in_sections(fields or {}))
    return {field: value for group in data.values() for field, value in group.items()}


@pytest.fixture(autouse=True)
def _allow_local_portal(
    recorder_db_first: None, socket_enabled: None, enable_custom_integrations: None
) -> None:
    """Allow connections to the fake portal and load the integration."""


@pytest.fixture(autouse=True)
def _no_deprecated_calls(caplog: pytest.LogCaptureFixture) -> Generator[None]:
    """Fail if Home Assistant reports a call that will stop working."""
    yield
    reports = [
        record.getMessage()
        for phase in ("setup", "call")
        for record in caplog.get_records(phase)
        if record.name == "homeassistant.helpers.frame"
    ]
    assert reports == []


@pytest.fixture
def recorder_db_first(request: pytest.FixtureRequest) -> None:
    """Prepare the recorder before anything uses hass."""
    if "recorder_mock" in request.fixturenames:
        request.getfixturevalue("recorder_db_url")


@pytest.fixture
async def portal(socket_enabled: None) -> AsyncGenerator[FakePortal]:
    """Run the fake portal and make it the "Munich" portal."""
    fake = FakePortal()
    server = TestServer(fake.app(), host="127.0.0.1")
    # Tests jump in time, which must not close idle connections.
    await server.start_server(keepalive_timeout=1e9, access_log=None)
    fake.base_url = f"http://127.0.0.1:{server.port}"
    with patch.dict(PORTALS, {"munich": fake.base_url}):
        yield fake
    await server.close()


@pytest.fixture(autouse=True)
def _cookies_for_ip_addresses() -> Generator[None]:
    """Accept cookies of the fake portal, which has no host name."""
    original = aiohttp.CookieJar
    with patch("aiohttp.CookieJar", lambda **_: original(unsafe=True)):
        yield


@pytest.fixture
def options() -> dict[str, Any]:
    """Return the options of the entry."""
    return {
        CONF_UNITS: [UNIT],
        CONF_METERS: list(ALL_METERS),
        CONF_EXTRAS: list(ALL_EXTRAS),
        CONF_IMPORT_HISTORY: True,
        CONF_SCAN_INTERVAL_HOURS: 24,
        CONF_REWRITE_STATISTICS: False,
    }


@pytest.fixture
def entry(
    hass: HomeAssistant, portal: FakePortal, options: dict[str, Any]
) -> MockConfigEntry:
    """Return an entry for the fake portal."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="BRUdirekt",
        unique_id=f"{portal.base_url.removeprefix('http://')}_{USER_ID}",
        data={
            CONF_BASE_URL: portal.base_url,
            CONF_SAP_CLIENT: "201",
            CONF_EMAIL: EMAIL,
            CONF_PASSWORD: PASSWORD,
            CONF_AVAILABLE_EXTRAS: list(ALL_EXTRAS),
        },
        options=options,
    )
    entry.add_to_hass(hass)
    return entry
