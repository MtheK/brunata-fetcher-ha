"""Tests for the devices of flats, meters and rooms."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_LANGUAGE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
import pytest

from custom_components.brunata_fetcher.const import (
    CONF_EXTRAS,
    CONF_IMPORT_HISTORY,
    CONF_LIGHT,
    CONF_METERS,
    CONF_UNITS,
)

from .common import MockConfigEntry
from .fake_portal import SECOND_UNIT, UNIT, FakePortal

ROOMS = [("001", "Bad", "12.5"), ("002", "Küche", "3")]


async def _setup(hass: HomeAssistant, entry: MockConfigEntry, **options: Any) -> None:
    hass.config_entries.async_update_entry(entry, options={**entry.options, **options})
    if entry.state is ConfigEntryState.LOADED:
        await hass.config_entries.async_reload(entry.entry_id)
    else:
        await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


def _devices(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, Any]:
    """Return the devices by their identifier."""
    return {
        identifier: device
        for device in dr.async_entries_for_config_entry(
            dr.async_get(hass), entry.entry_id
        )
        for _, identifier in device.identifiers
    }


def _sensors(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, str]:
    """Return the entity ids of the sensors by their unique id."""
    return {
        known.unique_id.removeprefix(f"{UNIT}_"): known.entity_id
        for known in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if known.domain == "sensor"
    }


def _buttons(hass: HomeAssistant, entry: MockConfigEntry) -> set[str]:
    return {
        known.unique_id
        for known in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if known.domain == "button"
    }


def _language(hass: HomeAssistant, language: str, chosen: bool) -> dict[str, str]:
    """Use a language, either the one of Home Assistant or a different one."""
    if not chosen:
        hass.config.language = language
        return {}
    hass.config.language = {"de": "en", "en": "de"}[language]
    return {CONF_LANGUAGE: language}


@pytest.mark.parametrize(
    ("language", "names", "entities"),
    [
        (
            "en",
            ["Heating", "Hot water", "Cold water"],
            {
                "heating": "BRUdirekt Heating",
                "heating_forecast": "BRUdirekt Heating Forecast",
                "heating_weather_adjusted": "BRUdirekt Heating Weather adjusted",
                "hot_water_m3": "BRUdirekt Hot water m³",
                "hot_water_m3_forecast": "BRUdirekt Hot water m³ forecast",
                "heating_kuche": "BRUdirekt Heating Küche",
                "data_as_of": "BRUdirekt Data as of",
            },
        ),
        (
            "de",
            ["Heizung", "Warmwasser", "Kaltwasser"],
            {
                "heizung": "BRUdirekt Heizung",
                "heizung_prognose": "BRUdirekt Heizung Prognose",
                "heizung_witterungsbereinigt": "BRUdirekt Heizung Witterungsbereinigt",
                "warmwasser_m3": "BRUdirekt Warmwasser m³",
                "warmwasser_m3_prognose": "BRUdirekt Warmwasser m³ Prognose",
                "heizung_kuche": "BRUdirekt Heizung Küche",
                "datenstand": "BRUdirekt Datenstand",
            },
        ),
    ],
)
@pytest.mark.parametrize("chosen", [False, True], ids=["system", "chosen"])
async def test_structure(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    language: str,
    names: list[str],
    entities: dict[str, str],
    chosen: bool,
) -> None:
    """There is a device for the flat, each meter and each room."""
    portal.rooms["HZ01"] = ROOMS
    await _setup(
        hass,
        entry,
        **{CONF_EXTRAS: ["rooms", "previous_forecast"]},
        **_language(hass, language, chosen),
    )
    devices = _devices(hass, entry)
    heating, hot_water, cold_water = names
    assert {key: device.name for key, device in devices.items()} == {
        UNIT: "BRUdirekt",
        f"{UNIT}_hz01": f"BRUdirekt {heating}",
        f"{UNIT}_ww01": f"BRUdirekt {hot_water}",
        f"{UNIT}_kw01": f"BRUdirekt {cold_water}",
        f"{UNIT}_hz01_room_001": f"BRUdirekt {heating} Bad",
        f"{UNIT}_hz01_room_002": f"BRUdirekt {heating} Küche",
    }
    flat = devices.pop(UNIT)
    assert flat.via_device_id is None
    assert {device.via_device_id for device in devices.values()} == {flat.id}
    for entity_id, name in entities.items():
        state = hass.states.get(f"sensor.brudirekt_{entity_id}")
        assert state, entity_id
        assert state.attributes["friendly_name"] == name


async def test_unselected(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """Devices disappear together with their last sensor."""
    portal.rooms["HZ01"] = ROOMS
    await _setup(hass, entry, **{CONF_EXTRAS: ["rooms"]})
    assert len(_devices(hass, entry)) == 6
    await _setup(hass, entry, **{CONF_METERS: ["hz01_kwh", "kw01_native"]})
    assert f"{UNIT}_ww01" not in _devices(hass, entry)
    await _setup(hass, entry, **{CONF_EXTRAS: []})
    assert set(_devices(hass, entry)) == {UNIT, f"{UNIT}_hz01", f"{UNIT}_kw01"}


async def test_missing_for_a_while(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """A room without data at a restart keeps its device, area and sensor."""
    portal.rooms["HZ01"] = ROOMS
    await _setup(hass, entry, **{CONF_EXTRAS: ["rooms"]})
    area = ar.async_get(hass).async_create("Bad")
    device = _devices(hass, entry)[f"{UNIT}_hz01_room_001"]
    dr.async_get(hass).async_update_device(device.id, area_id=area.id)
    portal.rooms["HZ01"] = ROOMS[1:]
    await entry.runtime_data.async_refresh()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert _devices(hass, entry)[f"{UNIT}_hz01_room_001"].area_id == area.id
    assert er.async_get(hass).async_get("sensor.brudirekt_heating_bad")


async def test_new_room(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """A new room gets its sensors and its device without a restart."""
    portal.rooms["HZ01"] = ROOMS[:1]
    await _setup(hass, entry, **{CONF_EXTRAS: ["rooms", "rooms_adjusted"]})
    assert f"{UNIT}_hz01_room_002" not in _devices(hass, entry)
    portal.rooms["HZ01"] = ROOMS
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get("sensor.brudirekt_heating_kuche").state == "310.0"
    adjusted = hass.states.get("sensor.brudirekt_heating_kuche_weather_adjusted")
    assert adjusted.state == "279.0"
    devices = _devices(hass, entry)
    assert devices[f"{UNIT}_hz01_room_002"].via_device_id == devices[UNIT].id


async def test_selected_meter_appears(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """A selected meter that the portal did not offer gets its sensors later."""
    offered, portal.offered = portal.offered, portal.offered[:2]
    await _setup(hass, entry, **{CONF_METERS: ["hz01_kwh", "kw01_native"]})
    assert hass.states.get("sensor.brudirekt_cold_water") is None
    portal.offered = offered
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get("sensor.brudirekt_cold_water").state == "33.4"
    devices = _devices(hass, entry)
    assert set(devices) == {UNIT, f"{UNIT}_hz01", f"{UNIT}_kw01"}
    assert devices[f"{UNIT}_kw01"].via_device_id == devices[UNIT].id


async def test_several_flats(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """Devices of different flats are not mixed up."""
    portal.units = [UNIT, SECOND_UNIT]
    selected = {CONF_METERS: ["hz01_kwh"], CONF_EXTRAS: []}
    await _setup(hass, entry, **{CONF_UNITS: [UNIT, SECOND_UNIT], **selected})
    devices = _devices(hass, entry)
    assert set(devices) == {
        UNIT,
        f"{UNIT}_hz01",
        SECOND_UNIT,
        f"{SECOND_UNIT}_hz01",
    }
    for unit in (UNIT, SECOND_UNIT):
        assert devices[f"{unit}_hz01"].via_device_id == devices[unit].id
    await _setup(hass, entry, **{CONF_UNITS: [SECOND_UNIT]})
    assert set(_devices(hass, entry)) == {SECOND_UNIT, f"{SECOND_UNIT}_hz01"}
    assert _buttons(hass, entry) == {
        f"{SECOND_UNIT}_refresh",
        f"{SECOND_UNIT}_reload_history",
    }


async def test_button_without_history(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """The button for the history disappears together with the history."""
    await _setup(hass, entry)
    assert _buttons(hass, entry) == {f"{UNIT}_refresh", f"{UNIT}_reload_history"}
    await _setup(hass, entry, **{CONF_IMPORT_HISTORY: False})
    assert _buttons(hass, entry) == {f"{UNIT}_refresh"}


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        (
            "en",
            {
                "heating": "Heating",
                "heating_2": "Heating 2",
                "hot_water": "Hot water",
                "hot_water_m3": "Hot water m³",
                "cold_water": "Cold water",
                "cold_water_without_hot_water": "Cold water without hot water",
                "consumption_xy01": "Consumption XY01",
                "data_as_of": "Data as of",
                "last_successful_update": "Last successful update",
            },
        ),
        (
            "de",
            {
                "heizung": "Heizung",
                "heizung_2": "Heizung 2",
                "warmwasser": "Warmwasser",
                "warmwasser_m3": "Warmwasser m³",
                "kaltwasser": "Kaltwasser",
                "kaltwasser_ohne_warmwasser": "Kaltwasser ohne Warmwasser",
                "verbrauch_xy01": "Verbrauch XY01",
                "datenstand": "Datenstand",
                "letzter_erfolgreicher_abruf": "Letzter erfolgreicher Abruf",
            },
        ),
    ],
)
@pytest.mark.parametrize("chosen", [False, True], ids=["system", "chosen"])
async def test_light_mode(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    language: str,
    expected: dict[str, str],
    chosen: bool,
) -> None:
    """There is one device with the measured values. Nothing else is read."""
    portal.rooms["HZ01"] = ROOMS
    portal.offered += [("HZ02", "VBW", "Einh."), ("XY01", "ABC", "Stk")]
    portal.series[("HZ02", False)] = ([10.0] * 12, "VBW", "Einh.")
    portal.series[("XY01", False)] = ([1.0] * 12, "ABC", "Stk")
    meters = [*entry.options[CONF_METERS], "hz02_native", "xy01_native"]
    extras = [*entry.options[CONF_EXTRAS], "rooms", "rooms_adjusted"]
    selected = {CONF_METERS: meters, CONF_EXTRAS: extras}
    selected |= _language(hass, language, chosen)
    await _setup(hass, entry, **{CONF_LIGHT: True, **selected})
    assert set(_devices(hass, entry)) == {UNIT}
    assert {
        state.entity_id.removeprefix("sensor.brudirekt_"): state.attributes[
            "friendly_name"
        ].removeprefix("BRUdirekt ")
        for state in hass.states.async_all("sensor")
    } == expected
    assert len(_buttons(hass, entry)) == 2
    for service in (
        "CumuConsumptionRoomSet",
        "CumuConsLGCompSet",
        "CumuConsumptionMonSet",
    ):
        assert portal.calls[service] == 0, service


async def test_light_mode_and_back(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """The entity ids stay the same, also the ones changed by the user."""
    portal.rooms["HZ01"] = ROOMS
    extras = [*entry.options[CONF_EXTRAS], "rooms", "rooms_adjusted"]
    await _setup(hass, entry, **{CONF_EXTRAS: extras})
    er.async_get(hass).async_update_entity(
        "sensor.brudirekt_heating", new_entity_id="sensor.my_heating"
    )
    await hass.async_block_till_done()
    devices, sensors = set(_devices(hass, entry)), _sensors(hass, entry)
    values = {key: hass.states.get(sensors[key]).state for key in sensors}
    assert (len(devices), len(sensors)) == (6, 39)

    await _setup(hass, entry, **{CONF_LIGHT: True})
    assert set(_devices(hass, entry)) == {UNIT}
    water = {"kw01_native", "kw01_native_without_hot_water", "ww01_native"}
    measured = {"hz01_kwh", "ww01_kwh", *water}
    assert _sensors(hass, entry) == {
        key: sensors[key] for key in (*measured, "data_as_of", "last_success")
    }
    assert hass.states.get("sensor.my_heating").state == "3100.0"
    assert (
        hass.states.get("sensor.my_heating").attributes["friendly_name"]
        == "BRUdirekt Heating"
    )

    await _setup(hass, entry, **{CONF_LIGHT: False})
    assert set(_devices(hass, entry)) == devices
    assert _sensors(hass, entry) == sensors
    del values["last_success"]
    assert {key: hass.states.get(sensors[key]).state for key in values} == values


async def test_change_language(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """All names change, but no entity id and no name given by the user."""
    portal.rooms["HZ01"] = ROOMS
    extras = [*entry.options[CONF_EXTRAS], "rooms", "rooms_adjusted"]
    await _setup(hass, entry, **{CONF_EXTRAS: extras})
    entities = er.async_get(hass)
    entities.async_update_entity("sensor.brudirekt_cold_water", name="Garden")
    dr.async_get(hass).async_update_device(
        _devices(hass, entry)[f"{UNIT}_hz01_room_001"].id, name_by_user="Bath"
    )

    def _names() -> tuple[dict[str, str | None], dict[str, str | None]]:
        return (
            {key: device.name for key, device in _devices(hass, entry).items()},
            {
                known.entity_id: known.original_name
                for known in er.async_entries_for_config_entry(entities, entry.entry_id)
            },
        )

    def _translation_keys() -> dict[str, str | None]:
        return {
            known.entity_id: known.translation_key
            for known in er.async_entries_for_config_entry(entities, entry.entry_id)
        }

    english, translation_keys = _names(), _translation_keys()
    await _setup(hass, entry, **{CONF_LANGUAGE: "de"})
    german = _names()
    assert german[0][f"{UNIT}_ww01"] == "BRUdirekt Warmwasser"
    assert german[1]["sensor.brudirekt_heating_last_month"] == "Letzter Monat"
    assert german[1]["button.brudirekt_update_now"] == "Jetzt abrufen"
    assert set(german[1]) == set(english[1])
    # The icons depend on them.
    assert _translation_keys() == translation_keys
    same = {key for key, name in english[1].items() if german[1][key] == name}
    # Named like their device, or only after the unit
    assert {english[1][key] for key in same} == {None, "m³"}
    state = hass.states.get("sensor.brudirekt_heating_forecast")
    assert state.attributes["friendly_name"] == "BRUdirekt Heizung Prognose"
    assert (
        hass.states.get("sensor.brudirekt_cold_water").attributes["friendly_name"]
    ).endswith("Garden")
    assert _devices(hass, entry)[f"{UNIT}_hz01_room_001"].name_by_user == "Bath"

    hass.config.language = "de"
    await _setup(hass, entry, **{CONF_LANGUAGE: "en"})
    assert _names() == english
    await _setup(hass, entry, **{CONF_LANGUAGE: "auto"})
    assert _names() == german
