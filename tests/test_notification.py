"""Tests for the notification about a new month."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.persistent_notification import (
    _async_get_or_create_notifications as notifications,
)
from homeassistant.const import CONF_LANGUAGE
from homeassistant.core import HomeAssistant
import pytest

from custom_components.brunata_fetcher.const import (
    CONF_EXTRAS,
    CONF_IMPORT_HISTORY,
    CONF_LIGHT,
    CONF_METERS,
    CONF_NOTIFY,
    CONF_UNITS,
)

from .common import MockConfigEntry, async_fire_time_changed
from .fake_portal import SECOND_UNIT, UNIT, FakePortal

JANUARY = date(2026, 1, 1)
DECEMBER = date(2026, 12, 31)


@pytest.fixture
def options(options: dict[str, Any]) -> dict[str, Any]:
    """Return the options of the entry."""
    return {
        **options,
        CONF_METERS: ["hz01_kwh", "hz01_kwh_adjusted", "kw01_native"],
        CONF_EXTRAS: [],
        CONF_NOTIFY: True,
    }


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _next_day(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.tick(timedelta(hours=24, minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


def _texts(hass: HomeAssistant) -> list[tuple[str | None, str]]:
    return [(item["title"], item["message"]) for item in notifications(hass).values()]


@pytest.mark.parametrize("import_history", [True, False])
async def test_new_month(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    import_history: bool,
) -> None:
    """There is one notification per month, but none for the setup."""
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_IMPORT_HISTORY: import_history}
    )
    await _setup(hass, entry)
    await _next_day(hass, freezer)
    assert portal.logins == 2
    assert not _texts(hass)

    portal.periods[0] = (JANUARY, DECEMBER)
    await _next_day(hass, freezer)
    expected = (
        "BRUdirekt: new values for 12/2026",
        "Consumption in the last month:\n\n"
        "- Heating (kWh): **650 kWh**\n"
        "- Heating (kWh, weather adjusted): **585 kWh**\n"
        "- Cold water (m³): **3.00 m³**",
    )
    assert _texts(hass) == [expected]

    # It does not come back after the user has dismissed it.
    notifications(hass).clear()
    await _next_day(hass, freezer)
    assert not _texts(hass)

    # The first month of a new period replaces the notification before.
    portal.periods.insert(0, (date(2027, 1, 1), date(2027, 1, 31)))
    await _next_day(hass, freezer)
    [(title, message)] = _texts(hass)
    assert title == "BRUdirekt: new values for 01/2027"
    assert "**630 kWh**" in message


@pytest.mark.parametrize("light", [False, True])
@pytest.mark.parametrize("import_history", [True, False])
async def test_new_month_without_hot_water(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    import_history: bool,
    light: bool,
) -> None:
    """The calculated sensor has a line, the meters that are not selected do not."""
    meters = ["kw01_native_without_hot_water", "ww01_native"]
    changes = {
        CONF_METERS: meters,
        CONF_IMPORT_HISTORY: import_history,
        CONF_LIGHT: light,
    }
    hass.config_entries.async_update_entry(entry, options={**entry.options, **changes})
    await _setup(hass, entry)
    portal.periods[0] = (JANUARY, DECEMBER)
    await _next_day(hass, freezer)
    cold = portal.consumption(("KW01", False), 2026, 12)
    hot = portal.consumption(("WW01", False), 2026, 12)
    [(_, message)] = _texts(hass)
    assert message == (
        "Consumption in the last month:\n\n"
        f"- Cold water without hot water (m³, calculated): **{cold - hot:.2f} m³**\n"
        f"- Hot water (m³): **{hot:.2f} m³**"
    )


async def test_corrections_are_not_announced(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Only a new month is worth a notification."""
    await _setup(hass, entry)
    portal.corrections["HZ01", 2026, 11] = 510
    await _next_day(hass, freezer)
    assert hass.states.get("sensor.brudirekt_heating").state == "3110.0"
    assert not _texts(hass)


async def test_disabled(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Nothing happens without the option."""
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_NOTIFY: False}
    )
    await _setup(hass, entry)
    portal.periods[0] = (JANUARY, DECEMBER)
    await _next_day(hass, freezer)
    assert hass.states.get("sensor.brudirekt_heating").state == "3750.0"
    assert not _texts(hass)


async def test_published_on_different_days(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The second one adds the missing meter."""
    await _setup(hass, entry)
    portal.periods[0] = (JANUARY, DECEMBER)
    portal.delayed = {"KW01"}
    await _next_day(hass, freezer)
    [(_, message)] = _texts(hass)
    assert "Heating" in message
    assert "Cold water" not in message

    portal.delayed.clear()
    await _next_day(hass, freezer)
    [(_, message)] = _texts(hass)
    assert "Heating" in message
    assert "Cold water (m³): **3.00 m³**" in message


@pytest.mark.parametrize(
    ("language", "chosen"), [("de", "auto"), ("en", "de")], ids=["system", "chosen"]
)
async def test_published_while_not_running(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    language: str,
    chosen: str,
) -> None:
    """The month is compared with the stored data after a restart."""
    hass.config.language = language
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_LANGUAGE: chosen}
    )
    await _setup(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    portal.periods[0] = (JANUARY, DECEMBER)
    freezer.tick(timedelta(days=3))
    await _setup(hass, entry)
    assert not _texts(hass)
    freezer.tick(timedelta(minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _texts(hass) == [
        (
            "BRUdirekt: neue Werte für 12/2026",
            "Verbrauch im letzten Monat:\n\n"
            "- Heizung (kWh): **650 kWh**\n"
            "- Heizung (kWh, witterungsbereinigt): **585 kWh**\n"
            "- Kaltwasser (m³): **3,00 m³**",
        )
    ]


async def test_new_meter_and_flats(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A meter that is selected later is not new. Each flat has its own text."""
    portal.units = [UNIT, SECOND_UNIT]
    portal.delayed = {"KW01"}
    options = {**entry.options, CONF_UNITS: [UNIT, SECOND_UNIT]}
    hass.config_entries.async_update_entry(
        entry, options={**options, CONF_METERS: ["kw01_native"]}
    )
    await _setup(hass, entry)
    hass.config_entries.async_update_entry(entry, options=options)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert portal.logins == 2
    assert not _texts(hass)

    portal.periods[0] = (JANUARY, DECEMBER)
    await _next_day(hass, freezer)
    assert [title for title, _ in _texts(hass)] == [
        f"BRUdirekt {unit[-3:]}: new values for 12/2026" for unit in portal.units
    ]


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        (
            "en",
            (
                "BRUdirekt: new meter in the portal",
                "The portal now also has:\n\n- Cold water (m³)\n- Hot water (kWh)\n\n"
                "You can enable the sensor for it in the settings of the integration.",
            ),
        ),
        (
            "de",
            (
                "BRUdirekt: neuer Zähler im Portal",
                "Das Portal liefert jetzt auch:\n\n- Kaltwasser (m³)\n"
                "- Warmwasser (kWh)\n\nDen Sensor dafür kannst du in den "
                "Einstellungen der Integration einschalten.",
            ),
        ),
    ],
)
@pytest.mark.parametrize("chosen", [False, True], ids=["system", "chosen"])
async def test_new_meter_in_the_portal(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    language: str,
    expected: tuple[str, str],
    chosen: bool,
) -> None:
    """The user hears once about a meter that is not selected."""
    options = {**entry.options, CONF_METERS: ["hz01_kwh", "ww01_native"]}
    if chosen:
        options[CONF_LANGUAGE] = language
        language = {"de": "en", "en": "de"}[language]
    hass.config.language = language
    hass.config_entries.async_update_entry(entry, options=options)
    offered, portal.offered = portal.offered, portal.offered[:1]
    await _setup(hass, entry)
    assert not _texts(hass)
    portal.offered = offered
    # MWh is the same as kWh. The hot water in m³ is already selected.
    portal.weather_adjustable = set()
    await _next_day(hass, freezer)
    assert _texts(hass) == [expected]
    notifications(hass).clear()
    await _next_day(hass, freezer)
    assert not _texts(hass)


@pytest.mark.parametrize(
    "changes",
    [{CONF_NOTIFY: False}, {CONF_LIGHT: True}],
    ids=["disabled", "not possible in light mode"],
)
async def test_new_meter_not_announced(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    changes: dict[str, bool],
) -> None:
    """Only what can be selected is announced, and only if it is wanted."""
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_METERS: ["hz01_kwh"], **changes}
    )
    portal.weather_adjustable = set()
    await _setup(hass, entry)
    portal.weather_adjustable = {"HZ01"}
    await _next_day(hass, freezer)
    [unit] = entry.runtime_data.data.units.values()
    assert "hz01_kwh_adjusted" in unit.available
    assert not _texts(hass)


async def test_meters_missing_in_a_new_year(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A new period that is filled step by step does not have new meters."""
    freezer.move_to("2026-12-30 12:00:00")
    portal.periods[0] = (JANUARY, DECEMBER)
    await _setup(hass, entry)
    portal.periods.insert(0, (date(2027, 1, 1), date(2027, 1, 1)))
    portal.offered_in[2027] = portal.offered[:1]
    for _ in range(4):
        await _next_day(hass, freezer)
    [unit] = entry.runtime_data.data.units.values()
    assert "kw01_native" in unit.meters
    assert hass.states.get("sensor.brudirekt_cold_water").state != "unavailable"
    portal.offered_in.clear()
    await _next_day(hass, freezer)
    assert not _texts(hass)
