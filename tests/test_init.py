"""Tests for updates, outages, restarts and diagnostics."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import date, timedelta
import json
from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.recorder import Recorder
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.json import JSONEncoder
import pytest

from custom_components.brunata_fetcher.api import (
    BrunataClient,
    Meter,
    MonthSeries,
    Period,
    UserUnit,
)
from custom_components.brunata_fetcher.const import (
    CONF_EXTRAS,
    CONF_IMPORT_HISTORY,
    CONF_METERS,
    CONF_UNITS,
    DOMAIN,
)
from custom_components.brunata_fetcher.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.brunata_fetcher.models import BrunataData, last_month

from .common import MockConfigEntry, async_fire_time_changed
from .fake_portal import EMAIL, PASSWORD, SECOND_UNIT, UNIT, USER_ID, FakePortal

HEATING = "sensor.brudirekt_heating"


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _tick(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, **delta: float
) -> None:
    freezer.tick(timedelta(**delta))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_sensors(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """All selected sensors have the right values and units."""
    await _setup(hass, entry)
    expected = {
        "heating": ("3100.0", "kWh", "energy", "total_increasing"),
        "heating_last_month": ("500", "kWh", "energy", None),
        "heating_previous_year": ("3410.0", "kWh", "energy", None),
        "heating_forecast": ("3750.0", "kWh", "energy", None),
        "heating_property_average": ("57", "kWh/m²", None, None),
        "heating_national_average": ("49", "kWh/m²", None, None),
        "heating_compared_to_property": ("91.23", "%", None, "measurement"),
        "heating_weather_adjusted": ("2790", "kWh", "energy", "total_increasing"),
        "hot_water": ("950.0", "kWh", "energy", "total_increasing"),
        "hot_water_m3": ("15.83", "m³", "water", "total_increasing"),
        "cold_water": ("33.4", "m³", "water", "total_increasing"),
        "cold_water_without_hot_water": ("17.57", "m³", "water", "total_increasing"),
        "cold_water_last_month": ("2.8", "m³", "water", None),
        "cold_water_property_average": ("33.37", "m³/Nutzeinheit", None, None),
        "cold_water_compared_to_property_last_month": (
            "92.11",
            "%",
            None,
            "measurement",
        ),
        "data_as_of": ("2026-11-30", None, "date", None),
    }
    for name, (state, unit, device_class, state_class) in expected.items():
        found = hass.states.get(f"sensor.brudirekt_{name}")
        assert found, name
        assert (
            float(found.state) == pytest.approx(float(state), abs=0.01)
            if unit
            else (found.state == state)
        )
        assert found.attributes.get("unit_of_measurement") == unit, name
        assert found.attributes.get("device_class") == device_class, name
        assert found.attributes.get("state_class") == state_class, name
    average = hass.states.get("sensor.brudirekt_heating_property_average")
    assert (average.attributes["own"], average.attributes["reference_user"]) == (
        52,
        49,
    )
    month = hass.states.get("sensor.brudirekt_heating_last_month")
    assert month.attributes["month"] == "2026-11"
    # The portal has no national average for volumes.
    assert not hass.states.get("sensor.brudirekt_cold_water_national_average")
    # 4 meters with 7 sensors, 2 national averages, 1 adjusted meter,
    # 1 month alone, 1 without hot water, 2 about the data
    assert len(hass.states.async_all("sensor")) == 35
    assert portal.logins == 1


async def test_national_average_missing_for_a_while(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """The sensor is only removed if it is not selected anymore."""
    await _setup(hass, entry)
    entity_id = "sensor.brudirekt_heating_national_average"
    assert hass.states.get(entity_id).state == "49.0"
    assert await hass.config_entries.async_unload(entry.entry_id)
    # Nothing can be compared in the new month yet.
    portal.periods[0] = (date(2026, 1, 1), date(2026, 12, 31))
    portal.failures["CumuConsLGCompSet"] = (200, '{"d": {"results": []}}')
    registry = er.async_get(hass)
    options = {**entry.options, CONF_METERS: ["hz01_kwh"]}
    hass.config_entries.async_update_entry(entry, options=options)
    await _setup(hass, entry)
    assert registry.async_get(entity_id)

    assert await hass.config_entries.async_unload(entry.entry_id)
    extras = [extra for extra in options[CONF_EXTRAS] if extra != "national_average"]
    hass.config_entries.async_update_entry(
        entry, options={**options, CONF_EXTRAS: extras}
    )
    await _setup(hass, entry)
    assert not registry.async_get(entity_id)


async def test_only_national_average(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """It does not depend on the average of the property."""
    options = {**entry.options, CONF_EXTRAS: ["national_average"]}
    hass.config_entries.async_update_entry(entry, options=options)
    await _setup(hass, entry)
    state = hass.states.get("sensor.brudirekt_heating_national_average")
    assert state.state == "49.0"
    assert not hass.states.get("sensor.brudirekt_heating_property_average")


@pytest.mark.parametrize(
    ("months", "expected"),
    [
        ({}, None),
        ({date(2026, 1, 31): 700.0}, 700.0),
        ({date(2026, 1, 31): 700.0, date(2026, 2, 28): 1300.0}, 600.0),
        # Without January, the value would be the consumption of two months.
        ({date(2026, 2, 28): 1300.0}, None),
        ({date(2026, 1, 31): 700.0, date(2026, 3, 31): 1800.0}, None),
    ],
)
def test_last_month(months: dict[date, float], expected: float | None) -> None:
    """The consumption of a single month is only known without gaps."""
    assert last_month(months, date(2026, 1, 1)) == expected


async def test_german_names(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """In German the entity ids match the ones of the add-on."""
    hass.config.language = "de"
    await _setup(hass, entry)
    for name in ("heizung", "warmwasser", "kaltwasser", "warmwasser_m3"):
        assert hass.states.get(f"sensor.brudirekt_{name}"), name
    state = hass.states.get("sensor.brudirekt_heizung_durchschnitt_liegenschaft")
    assert state.name == "BRUdirekt Heizung Durchschnitt Liegenschaft"
    assert hass.states.get("button.brudirekt_jetzt_abrufen")


async def test_outage_keeps_values(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The last month end values stay. A lasting outage is reported."""
    await _setup(hass, entry)
    portal.failures["CredentialSet"] = (503, "")
    issue_id = f"update_failing_{entry.entry_id}"
    await _tick(hass, freezer, hours=24, minutes=1)
    assert portal.logins == 2
    assert hass.states.get(HEATING).state == "3100.0"
    # Connection problems are retried after three hours, not after a day.
    await _tick(hass, freezer, hours=3, minutes=1)
    assert portal.logins == 3
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    await _tick(hass, freezer, hours=3, minutes=1)
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue.translation_placeholders == {"code": "http_503"}

    portal.failures.clear()
    portal.periods[0] = (date(2026, 1, 1), date(2026, 12, 31))
    await _tick(hass, freezer, hours=3, minutes=1)
    assert hass.states.get(HEATING).state == "3750.0"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_unclear_login_problem(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """At most one attempt per day, then the user has to look at it."""
    await _setup(hass, entry)
    portal.failures["CredentialSet"] = (500, FakePortal.error("/BME/X/1"))
    for attempt in range(1, 4):
        assert not hass.config_entries.flow.async_progress()
        await _tick(hass, freezer, hours=12)
        assert portal.logins == attempt
        await _tick(hass, freezer, hours=12, minutes=1)
        assert portal.logins == attempt + 1
    [flow] = hass.config_entries.flow.async_progress()
    assert flow["context"]["source"] == "reauth"
    # No further attempts with these credentials.
    await _tick(hass, freezer, hours=100)
    assert portal.logins == 4


async def test_wrong_password_stops_immediately(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A clear refusal is never repeated, because SAP locks accounts."""
    await _setup(hass, entry)
    portal.password = "geaendert"
    await _tick(hass, freezer, hours=24, minutes=1)
    assert len(hass.config_entries.flow.async_progress()) == 1
    await _tick(hass, freezer, hours=100)
    assert portal.logins == 2
    assert hass.states.get(HEATING).state == "3100.0"


@pytest.mark.parametrize(
    ("step", "status", "body", "state"),
    [
        ("CredentialSet", 503, "", ConfigEntryState.SETUP_RETRY),
        (
            "CredentialSet",
            500,
            FakePortal.error("X"),
            ConfigEntryState.SETUP_ERROR,
        ),
        ("DatesSet", 500, FakePortal.error("X"), ConfigEntryState.SETUP_ERROR),
        ("UserContextSet", 200, "[]", ConfigEntryState.SETUP_ERROR),
    ],
)
async def test_first_setup_fails(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    step: str,
    status: int,
    body: str,
    state: ConfigEntryState,
) -> None:
    """Without data there is no endless repetition of the login."""
    portal.failures[step] = (status, body)
    await _setup(hass, entry)
    assert entry.state is state


async def test_restart(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A restart uses the stored data and keeps the interval."""
    await _setup(hass, entry)
    await _tick(hass, freezer, hours=20)
    portal.failures["CredentialSet"] = (503, "")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert portal.logins == 1
    assert hass.states.get(HEATING).state == "3100.0"
    average = hass.states.get("sensor.brudirekt_heating_property_average")
    assert average.state == "57.0"

    portal.failures.clear()
    await _tick(hass, freezer, hours=4, minutes=1)
    assert portal.logins == 2
    await _tick(hass, freezer, hours=23)
    assert portal.logins == 2


async def test_unreadable_storage(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
) -> None:
    """Broken data is replaced."""
    hass_storage[f"{DOMAIN}.{entry.entry_id}"] = {
        "version": 1,
        "key": f"{DOMAIN}.{entry.entry_id}",
        "data": {"units": [{}]},
    }
    await _setup(hass, entry)
    assert portal.logins == 1
    assert hass.states.get(HEATING).state == "3100.0"


async def test_partial_failure(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Problems with extras do not affect the consumption."""
    portal.failures["CumuConsLGCompSet"] = (500, FakePortal.error("X"))
    await _setup(hass, entry)
    assert hass.states.get(HEATING).state == "3100.0"
    average = hass.states.get("sensor.brudirekt_heating_property_average")
    assert average.state == "unknown"
    assert "Could not read the comparison of hz01_kwh (X)" in caplog.text


async def test_meter_missing_at_first(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """A meter that could not be read at the setup gets its unit later."""
    portal.failures["CumuConsMonCompSet"] = (500, FakePortal.error("X"))
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(HEATING).state == "unavailable"
    portal.failures.clear()
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get(HEATING)
    assert (state.state, state.attributes["unit_of_measurement"]) == ("3100.0", "kWh")
    assert state.attributes["device_class"] == "energy"


async def test_new_year_without_values(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """A new billing period may exist before its first month is published."""
    portal.periods = [
        (date(2027, 1, 1), date(2027, 1, 1)),
        (date(2026, 1, 1), date(2026, 12, 31)),
    ]
    await _setup(hass, entry)
    assert hass.states.get(HEATING).state == "3750.0"
    assert hass.states.get("sensor.brudirekt_data_as_of").state == "2026-12-31"


async def test_new_year_with_an_error(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The portal may list a new year, but not be able to answer for it yet."""
    freezer.move_to("2027-01-10 12:00:00")
    portal.periods[0] = (date(2026, 1, 1), date(2026, 12, 31))
    portal.periods.insert(0, (date(2027, 1, 1), date(2027, 1, 31)))
    portal.years_without_data = {2027}
    await _setup(hass, entry)
    coordinator = entry.runtime_data
    assert hass.states.get(HEATING).state == "3750.0"
    assert hass.states.get("sensor.brudirekt_data_as_of").state == "2026-12-31"
    [unit] = coordinator.data.units.values()
    years = [period.start.year for period in unit.meters["hz01_kwh"].history]
    assert years == [2024, 2025, 2026]
    await coordinator.async_refresh()
    assert coordinator.failures == 0

    portal.years_without_data = set()
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(HEATING).state == "630.0"
    # From now on an error is a failure.
    portal.years_without_data = {2027}
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert (coordinator.failures, hass.states.get(HEATING).state) == (1, "630.0")


async def test_error_within_the_year(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The total of the last year must not look like the current one."""
    freezer.move_to("2026-12-05 12:00:00")
    portal.years_without_data = {2026}
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert hass.states.get(HEATING) is None


@pytest.mark.parametrize(
    "periods",
    [
        [(date(2026, 1, 1), date(2026, 1, 1)), (date(2025, 1, 1), date(2025, 12, 31))],
        [(date(2025, 1, 1), date(2025, 12, 31))],
        [(date(2026, 1, 1), date(2026, 1, 1))],
    ],
    ids=["empty", "not listed", "the only one"],
)
async def test_current_period_missing_for_a_while(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    periods: list[tuple[date, date]],
) -> None:
    """The total of an earlier year would count as new consumption."""
    portal.rooms["HZ01"] = [("001", "Bad", "12.5")]
    portal.shares[(2025, "001")] = "50"
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_EXTRAS: ["rooms", "last_month"]}
    )
    await _setup(hass, entry)
    names = ("", "_last_month", "_weather_adjusted", "_bad")
    states = [hass.states.get(f"{HEATING}{name}").state for name in names]
    assert [float(state) for state in states] == [3100, 500, 2790, 310]
    # It has to be known after a restart, too.
    assert await hass.config_entries.async_reload(entry.entry_id)
    before, portal.periods = portal.periods, periods
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert entry.runtime_data.last_update_success
    assert [hass.states.get(f"{HEATING}{name}").state for name in names] == states
    assert hass.states.get("sensor.brudirekt_data_as_of").state == "2026-11-30"
    [unit] = entry.runtime_data.data.units.values()
    assert unit.room_shares[date(2026, 11, 30)] == {"hz01_room_001": 10}

    portal.periods = [(date(2026, 1, 1), date(2026, 12, 31)), *before[1:]]
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(HEATING).state == "3750.0"


async def test_billing_periods_changed(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """A period that starts earlier is used as soon as it has newer values."""
    await _setup(hass, entry)
    for meter in entry.runtime_data.data.units[UNIT].meters.values():
        meter.start = date(2026, 7, 1)
    portal.periods[0] = (date(2026, 1, 1), date(2026, 12, 31))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(HEATING).state == "3750.0"


async def test_rooms(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """Rooms are in kWh if possible. They survive a problem of the portal."""
    portal.rooms["HZ01"] = [("001", "Bad", "12.5"), ("002", "Küche", "3")]
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_EXTRAS: ["rooms"]}
    )
    await _setup(hass, entry)
    state = hass.states.get("sensor.brudirekt_heating_bad")
    # 10 % of 3100 kWh
    assert (state.state, state.attributes["unit_of_measurement"]) == ("310.0", "kWh")
    assert state.attributes["portal_value"] == 12.5
    assert state.attributes["portal_unit"] == "Einh."
    portal.failures["CumuConsumptionRoomSet"] = (500, FakePortal.error("X"))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("sensor.brudirekt_heating_kuche").state == "310.0"


async def test_empty_answers(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Within a month values do not disappear, after it the portal is right."""
    portal.rooms["HZ01"] = [("001", "Bad", "12.5")]
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_EXTRAS: ["rooms", "property_percent"]}
    )
    await _setup(hass, entry)
    bath = "sensor.brudirekt_heating_bad"
    percent = "sensor.brudirekt_heating_compared_to_property"
    known = hass.states.get(percent).state
    empty = (200, '{"d": {"results": []}}')
    portal.failures["CumuConsumptionRoomSet"] = empty
    portal.failures["CumuConsLGCompSet"] = empty
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(bath).state == "310.0"
    assert hass.states.get(percent).state == known
    assert "Could not read the rooms (no_rooms)" in caplog.text
    assert "Could not read the comparison of hz01_kwh (no_comparison)" in caplog.text

    portal.periods[0] = (date(2026, 1, 1), date(2026, 12, 31))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(HEATING).state == "3750.0"
    assert hass.states.get(bath).state == "unavailable"
    assert hass.states.get(percent).state == "unknown"


async def test_deselected_meter_with_rooms(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """Rooms that are not read anymore are not missing."""
    portal.rooms["HZ01"] = [("001", "Bad", "12.5")]
    portal.rooms["KW01"] = [("002", "Küche", "3")]
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_EXTRAS: ["rooms"]}
    )
    await _setup(hass, entry)
    assert hass.states.get("sensor.brudirekt_cold_water_kuche").state == "3.0"
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_METERS: ["hz01_kwh"]}
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    [unit] = entry.runtime_data.data.units.values()
    assert [room.name for room in unit.rooms] == ["Bad"]


@pytest.mark.parametrize("history", [True, False])
async def test_rooms_fail_in_a_new_month(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    history: bool,
) -> None:
    """The share of the month before must not be used for the new total."""
    portal.rooms["HZ01"] = [("001", "Bad", "12.5")]
    portal.shares[(2026, 12, "001")] = "20"
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            CONF_EXTRAS: ["rooms"],
            CONF_IMPORT_HISTORY: history,
        },
    )
    await _setup(hass, entry)
    await hass.async_block_till_done(wait_background_tasks=True)
    bath = "sensor.brudirekt_heating_bad"
    portal.periods[0] = (date(2026, 1, 1), date(2026, 12, 31))
    portal.failures["CumuConsumptionRoomSet"] = (500, FakePortal.error("X"))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(HEATING).state == "3750.0"
    assert hass.states.get(bath).state == ("310.0" if history else "unknown")
    portal.failures.clear()
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(bath).state == "750.0"


async def test_rooms_before_the_meter(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """There is only one sensor per room if the meter fails at first."""
    portal.rooms["HZ01"] = [("001", "Bad", "12.5")]
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_EXTRAS: ["rooms"]}
    )
    portal.failures["CumuConsMonCompSet"] = (500, FakePortal.error("X"))
    await _setup(hass, entry)
    portal.failures.clear()
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert {
        state.entity_id: state.state
        for state in hass.states.async_all("sensor")
        if "_bad" in state.entity_id
    } == {"sensor.brudirekt_heating_bad": "310.0"}


async def test_portal_offers_nothing_for_a_while(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """A list without meters is a problem of the portal."""
    await _setup(hass, entry)
    portal.offered = []
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert entry.runtime_data.last_error == "BrunataResponseError: no_meters"
    assert hass.states.get(HEATING).state == "3100.0"


async def test_wrong_answers_for_earlier_months(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
) -> None:
    """Only "no data" is remembered. A few wrong answers end the attempt."""
    portal.rooms["HZ01"] = [("001", "Bad", "12.5")]
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            CONF_METERS: ["hz01_kwh"],
            CONF_EXTRAS: ["rooms", "property_percent"],
        },
    )
    await _setup(hass, entry)
    await hass.async_block_till_done(wait_background_tasks=True)
    [unit] = entry.runtime_data.data.units.values()
    assert (len(unit.room_shares), len(unit.comparisons["hz01_kwh"])) == (29, 29)

    unit.room_shares = {unit.as_of: unit.room_shares[unit.as_of]}
    portal.failures["CumuConsumptionRoomSet"] = (200, "<html>")
    calls = portal.calls["CumuConsumptionRoomSet"]
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    [unit] = entry.runtime_data.data.units.values()
    assert len(unit.room_shares) == 1
    # 1 for the current month, then 4 attempts
    assert portal.calls["CumuConsumptionRoomSet"] == calls + 1 + 4

    portal.failures.clear()
    portal.years_without_rooms = {2024}
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    [unit] = entry.runtime_data.data.units.values()
    assert len(unit.room_shares) == 29
    assert unit.room_shares[date(2024, 12, 31)] == {}


async def test_rooms_only_for_heating(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """Heating values must not show up as water."""
    portal.rooms["HZ01"] = [("BAD", "Bad", "12.5")]
    portal.rooms_ignore_cost_type = True
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_EXTRAS: ["rooms"]}
    )
    await _setup(hass, entry)
    assert [
        state.entity_id
        for state in hass.states.async_all("sensor")
        if state.entity_id.endswith("_bad")
    ] == ["sensor.brudirekt_heating_bad"]


async def test_old_period_without_data(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """Years before the meters were read remotely do not prevent the setup."""
    portal.years_without_data = {2024}
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(HEATING).state == "3100.0"
    [unit] = entry.runtime_data.data.units.values()
    history = unit.meters["hz01_kwh"].history
    assert [period.start.year for period in history] == [2025, 2026]

    # A problem while rebuilding does not lose a year that is already known.
    portal.years_without_data = {2024, 2025}
    await entry.runtime_data.async_reload_history()
    [unit] = entry.runtime_data.data.units.values()
    history = unit.meters["hz01_kwh"].history
    assert [period.start.year for period in history] == [2025, 2026]


async def test_empty_answer_for_an_earlier_year(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """It is asked for again, and known values stay."""
    read = BrunataClient.months

    async def _months(
        client: BrunataClient, unit: UserUnit, period: Period, meter: Meter
    ) -> MonthSeries:
        series = await read(client, unit, period, meter)
        return replace(series, months={}) if period.start.year == 2025 else series

    def _known() -> list[int]:
        [unit] = entry.runtime_data.data.units.values()
        return [len(period.months) for period in unit.meters["hz01_kwh"].history]

    with patch.object(BrunataClient, "months", _months):
        await _setup(hass, entry)
    assert _known() == [6, 0, 11]
    await entry.runtime_data.async_refresh()
    assert _known() == [6, 12, 11]
    with patch.object(BrunataClient, "months", _months):
        await entry.runtime_data.async_reload_history()
    assert _known() == [6, 12, 11]


@pytest.mark.parametrize(
    ("today", "expected"),
    [
        ("2026-12-15", "650.0"),
        ("2026-11-15", "500.0"),
        ("2026-01-10", "700.0"),
        # The portal does not know the new year yet.
        ("2027-01-03", "unknown"),
    ],
)
async def test_current_month(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    today: str,
    expected: str,
) -> None:
    """The estimate is separate and has no statistics."""
    freezer.move_to(f"{today} 12:00:00")
    await _setup(hass, entry)
    state = hass.states.get("sensor.brudirekt_heating_current_month_estimate")
    assert state.state == expected
    assert "state_class" not in state.attributes


async def test_unit_disappears(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """After moving out of one flat the other one keeps working."""
    portal.units = [UNIT, SECOND_UNIT]
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_UNITS: [UNIT, SECOND_UNIT]}
    )
    await _setup(hass, entry)
    portal.units = [SECOND_UNIT]
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("sensor.brudirekt_001_heating").state == "unavailable"
    assert hass.states.get("sensor.brudirekt_002_heating").state == "3100.0"


async def test_buttons(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """The user can fetch immediately and sees errors."""
    await _setup(hass, entry)
    data = {"entity_id": "button.brudirekt_update_now"}
    await hass.services.async_call("button", "press", data, blocking=True)
    assert portal.logins == 2
    portal.failures["DatesSet"] = (500, FakePortal.error("/BME/KP_MSG_CORE/224"))
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call("button", "press", data, blocking=True)
    assert err.value.translation_placeholders == {
        "code": "BrunataRefusedError: /BME/KP_MSG_CORE/224"
    }


async def test_rebuild_while_updating(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """An update that is about to finish does not swallow the request."""
    await _setup(hass, entry)
    coordinator = entry.runtime_data
    fetch = coordinator._fetch
    presses: list[asyncio.Task[None]] = []

    async def fetch_and_press() -> BrunataData:
        data = await fetch()
        if not presses:
            portal.corrections["HZ01", 2025, 12] = 111
            presses.append(
                hass.async_create_task(
                    hass.services.async_call(
                        "button",
                        "press",
                        {"entity_id": "button.brudirekt_rebuild_history"},
                        blocking=True,
                    )
                )
            )
            await asyncio.sleep(0.05)
        return data

    with patch.object(coordinator, "_fetch", fetch_and_press):
        await coordinator.async_refresh()
        await presses[0]
    assert portal.logins == 3
    [_, last_year, _] = coordinator.data.units[UNIT].meters["hz01_kwh"].history
    assert last_year.months[date(2025, 12, 31)] == pytest.approx(3410 + 111)


async def test_diagnostics(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Diagnostics and debug log can be published."""
    caplog.set_level("DEBUG", logger="custom_components.brunata_fetcher")
    await _setup(hass, entry)
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    text = json.dumps(diagnostics, cls=JSONEncoder)
    own_log = "\n".join(
        record.getMessage()
        for record in caplog.records
        if record.name.startswith("custom_components.brunata_fetcher")
    )
    for secret in (EMAIL, PASSWORD, USER_ID, UNIT, "30000001", "Muster", "3100"):
        assert secret not in text
        assert secret not in own_log
    unit = diagnostics["units"]["unit_1"]
    assert unit["meters"]["hz01_kwh"]["history"][0]["months"] == 6
    assert diagnostics["options"][CONF_METERS] == entry.options[CONF_METERS]
    assert diagnostics["requests"][0]["name"] == "validate_credentials"


async def test_diagnostics_after_failed_setup(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """Diagnostics are most important if the setup does not work."""
    portal.failures["DatesSet"] = (500, FakePortal.error("/BME/KP_MSG_CORE/224"))
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["state"] == "setup_error"
    assert "/BME/KP_MSG_CORE/224" in diagnostics["reason"]
    text = json.dumps(diagnostics, cls=JSONEncoder)
    for secret in (EMAIL, PASSWORD, USER_ID, UNIT):
        assert secret not in text


async def test_remove(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
) -> None:
    """Nothing is left behind."""
    await _setup(hass, entry)
    assert f"{DOMAIN}.{entry.entry_id}" in hass_storage
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert f"{DOMAIN}.{entry.entry_id}" not in hass_storage
    assert not hass.states.async_all("sensor")
