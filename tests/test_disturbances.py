"""Every single request goes wrong once, in every way."""

from __future__ import annotations

import asyncio
from collections.abc import Generator
from datetime import date
import logging
from typing import Any
from unittest.mock import patch

import aiohttp
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
import pytest

from custom_components.brunata_fetcher import api
from custom_components.brunata_fetcher.const import (
    CONF_EXTRAS,
    CONF_METERS,
    CONF_PORTAL,
    DOMAIN,
)
from custom_components.brunata_fetcher.history import HistoryWriter

from .common import MockConfigEntry
from .conftest import ALL_EXTRAS, ALL_METERS, defaults
from .fake_portal import EMAIL, NETWORK_PROBLEMS, PASSWORD, WRONG_ANSWERS, FakePortal

BY_KIND = {"disconnect": 0, "http_401": 1, "login_page": 0, "null_row": 1}
EXTRAS = [*ALL_EXTRAS, "rooms", "rooms_adjusted"]
PROBLEMS = [*NETWORK_PROBLEMS, *WRONG_ANSWERS]


@pytest.fixture(autouse=True)
def _short_timeout() -> Generator[None]:
    with patch.object(api, "_TIMEOUT", aiohttp.ClientTimeout(total=0.3)):
        yield


@pytest.fixture(autouse=True)
async def _less_logging(hass: HomeAssistant, caplog: pytest.LogCaptureFixture) -> None:
    """Most of the time would be spent on debug messages."""
    caplog.set_level(logging.INFO)
    asyncio.get_running_loop().set_debug(False)


@pytest.fixture(autouse=True)
def _rooms(portal: FakePortal) -> None:
    portal.rooms["HZ01"] = [("001", "Bad", "12.5"), ("002", "Küche", "3")]


@pytest.fixture
def options(options: dict[str, Any]) -> dict[str, Any]:
    """Select everything."""
    return {**options, CONF_EXTRAS: EXTRAS}


def _states(hass: HomeAssistant) -> dict[str, str]:
    """Return the states of all sensors except the time of the last update."""
    return {
        state.entity_id: state.state
        for state in hass.states.async_all("sensor")
        if not state.entity_id.endswith("last_successful_update")
    }


def _data(entry: MockConfigEntry) -> dict[str, Any]:
    """Return everything that was read."""
    data: dict[str, Any] = entry.runtime_data.data.as_dict()
    return {
        key: value
        for key, value in data.items()
        if key not in ("fetched_at", "statistics")
    }


async def _set_up(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


async def _update(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)


def _tracebacks(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Return the messages with a traceback that is not meant for debugging."""
    return [
        record.getMessage()
        for record in caplog.records
        if record.exc_info and record.levelname != "DEBUG"
    ]


@pytest.mark.parametrize("kind", PROBLEMS)
async def test_update(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
    kind: str,
) -> None:
    """No sensor loses its value, and the next update is complete."""
    await _set_up(hass, entry)
    portal.requests = 0
    await _update(hass, entry)
    requests, states, data = portal.requests, _states(hass), _data(entry)
    assert (requests, len(states)) == (17, 38)
    for number in range(requests):
        logins = portal.logins
        portal.requests, portal.disturb = 0, (number, kind)
        await _update(hass, entry)
        assert portal.logins <= logins + 1
        assert _states(hass) == states, number
        assert _tracebacks(caplog) == []
        portal.disturb = None
        for flow in hass.config_entries.flow.async_progress():
            hass.config_entries.flow.async_abort(flow["flow_id"])
        await _update(hass, entry)
        assert entry.runtime_data.last_update_success
        assert (_states(hass), _data(entry)) == (states, data), number


@pytest.mark.usefixtures("recorder_mock")
@pytest.mark.parametrize("kind", BY_KIND)
async def test_first_update(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    kind: str,
) -> None:
    """The next update adds what is missing, also in the history."""
    portal.periods = [
        (date(2026, 1, 1), date(2026, 3, 31)),
        (date(2025, 11, 1), date(2025, 12, 31)),
    ]
    await _set_up(hass, entry)
    requests, states, data = portal.requests, _states(hass), _data(entry)
    assert len(data["units"][0]["comparisons"]["kw01_native"]) == 5
    # Every request with two problems, otherwise it takes too long
    for number in range(BY_KIND[kind], requests, 2):
        await hass.config_entries.async_remove(entry.entry_id)
        entry = MockConfigEntry(
            domain=DOMAIN,
            title=entry.title,
            unique_id=entry.unique_id,
            data=dict(entry.data),
            options=dict(entry.options),
        )
        entry.add_to_hass(hass)
        portal.requests, portal.disturb = 0, (number, kind)
        await _set_up(hass, entry)
        portal.disturb = None
        if entry.state is ConfigEntryState.LOADED:
            await _update(hass, entry)
        else:
            assert await hass.config_entries.async_reload(entry.entry_id)
            await hass.async_block_till_done(wait_background_tasks=True)
        assert (_states(hass), _data(entry)) == (states, data), number


async def _press(hass: HomeAssistant) -> None:
    """Press the button while the entry goes away."""
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "button",
            "press",
            {"entity_id": "button.brudirekt_update_now"},
            blocking=True,
        )


async def test_unload_while_updating(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The update ends quietly and nothing is lost."""
    await _set_up(hass, entry)
    states, data = _states(hass), _data(entry)
    for number in range(17):
        portal.requests, portal.disturb = 0, (number, "wait")
        portal.waiting.clear()
        portal.release.clear()
        press = hass.async_create_task(_press(hass))
        await portal.waiting.wait()
        assert await hass.config_entries.async_unload(entry.entry_id)
        portal.release.set()
        await press
        assert portal.requests == number + 1
        await _set_up(hass, entry)
        assert (_states(hass), _data(entry)) == (states, data)
    assert [
        record.getMessage()
        for record in caplog.records
        if record.levelname in ("WARNING", "ERROR")
        and record.name.startswith(("custom_components", "homeassistant.config"))
    ] == []


@pytest.mark.parametrize("number", [0, 8, 16])
async def test_remove_while_updating(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    number: int,
) -> None:
    """No data stays behind, even if the last request was already running."""
    await _set_up(hass, entry)
    key = f"{DOMAIN}.{entry.entry_id}"
    assert key in hass_storage
    portal.requests, portal.disturb = 0, (number, "wait")
    press = hass.async_create_task(_press(hass))
    await portal.waiting.wait()
    await hass.config_entries.async_remove(entry.entry_id)
    portal.release.set()
    await press
    await hass.async_block_till_done(wait_background_tasks=True)
    assert key not in hass_storage


@pytest.mark.usefixtures("recorder_mock")
@pytest.mark.parametrize("number", [0, 8, 16])
async def test_stop_while_updating(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry, number: int
) -> None:
    """Nothing starts anymore and nobody gets an error."""
    await _set_up(hass, entry)
    states = _states(hass)
    portal.requests, portal.disturb = 0, (number, "wait")
    press = hass.async_create_task(
        hass.services.async_call(
            "button",
            "press",
            {"entity_id": "button.brudirekt_update_now"},
            blocking=True,
        )
    )
    await portal.waiting.wait()
    with patch.object(HistoryWriter, "async_run") as write:
        # The same order as in HomeAssistant.async_stop
        for task in tuple(hass._background_tasks):
            task.cancel()
        hass.set_state(CoreState.stopping)
        portal.release.set()
        await press
        await hass.async_block_till_done(wait_background_tasks=True)
    hass.set_state(CoreState.running)
    write.assert_not_called()
    assert portal.requests == number + 1
    assert _states(hass) == states


async def _run_dialog(hass: HomeAssistant) -> dict[str, Any]:
    """Go to the selection. Stop as soon as the user can see a problem."""
    flow = hass.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    for step, data in (
        ("user", {CONF_PORTAL: "munich"}),
        ("account", {CONF_EMAIL: EMAIL, CONF_PASSWORD: PASSWORD}),
    ):
        if result.get("step_id") != step or result.get("errors"):
            break
        result = await flow.async_configure(result["flow_id"], data)
    return result


@pytest.mark.parametrize("kind", PROBLEMS)
async def test_dialog(hass: HomeAssistant, portal: FakePortal, kind: str) -> None:
    """The user gets everything to choose from or sees that something is wrong."""
    result = await _run_dialog(hass)
    assert result["step_id"] == "data"
    requests = portal.requests
    complete = 0
    for number in range(requests):
        portal.requests, portal.disturb = 0, (number, kind)
        result = await _run_dialog(hass)
        if result["type"] is FlowResultType.ABORT:
            assert result["reason"] in ("portal_check_failed", "unsupported_portal")
        elif result["step_id"] == "data":
            assert result["errors"] == {}
            selected = defaults(result)
            assert selected[CONF_METERS] == ALL_METERS, number
            assert selected[CONF_EXTRAS] == EXTRAS, number
            complete += 1
        else:
            assert result["errors"]["base"] in (
                "cannot_connect",
                "invalid_auth",
                "login_rejected",
            )
    assert requests == 20
    if kind not in (*NETWORK_PROBLEMS, "http_500", "http_503"):
        # Only the first contact, the login and the list of flats are not repeated.
        assert complete >= requests - 4
