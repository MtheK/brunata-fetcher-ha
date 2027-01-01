"""Both formats of the Energy dashboard, and heat as a source."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any
from unittest.mock import Mock, patch

from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.recorder import Recorder
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
import pytest

from custom_components.brunata_fetcher.const import (
    CONF_PRICE_UNITS,
    CONF_PRICES,
    DOMAIN,
)
from custom_components.brunata_fetcher.history import _async_costs

from .common import MockConfigEntry
from .energy import NEW_FORMAT, as_legacy, set_sources
from .fake_portal import FakePortal
from .recorder import compile_hour, monthly, set_time
from .test_history import (
    HEATING,
    _expected,
    _finish,
    _priced,
    _setup,
    _use_costs,
    _without_zeros,
)
from .test_prices import HEATING_ID, LABEL, LAST_YEAR, _enter, _open, _shown

only_new = pytest.mark.skipif(
    not NEW_FORMAT, reason="Home Assistant 2027.1 introduced heat"
)


@pytest.fixture(autouse=True)
async def _december(
    recorder_mock: Recorder, hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Start on 5 December 2026. The portal has data until November."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to(datetime(2026, 12, 5, 10, 0, 30, tzinfo=UTC))
    assert await async_setup_component(hass, "sensor", {})
    assert await async_setup_component(hass, "energy", {})


async def _gas_to_heat(hass: HomeAssistant) -> None:
    """Accept the repair of Home Assistant."""
    from homeassistant.components.energy.repairs import (  # noqa: PLC0415
        async_migrate_gas_to_heat,
    )

    assert await async_migrate_gas_to_heat(hass, HEATING)
    await hass.async_block_till_done(wait_background_tasks=True)


def _cost(hass: HomeAssistant) -> str:
    return hass.data["energy"]["cost_sensors"][HEATING]


async def _show_mwh(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Let the user choose MWh for the heating."""
    registry = er.async_get(hass)
    known = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        HEATING_ID,
        config_entry=entry,
        suggested_object_id=HEATING.removeprefix("sensor."),
    )
    registry.async_update_entity_options(
        known.entity_id, "sensor", {"unit_of_measurement": "MWh"}
    )
    await _setup(hass, entry)
    assert hass.states.get(HEATING).attributes["unit_of_measurement"] == "MWh"


async def _form(hass: HomeAssistant, entry: MockConfigEntry) -> tuple[Any, str]:
    """Return the price of the last year in the form, and its unit."""
    result = await _open(hass, entry)
    group = next(iter(result["data_schema"].schema.values()))
    field = next(iter(group.schema.schema.values()))
    return _shown(result)[LAST_YEAR][LABEL], field.config["unit_of_measurement"]


@pytest.mark.parametrize("new", [False, True])
async def test_formats(hass: HomeAssistant, new: bool) -> None:
    """Only meters count, and each price is for the unit that Energy uses."""
    units = {"electricity": "kWh", "gas": "MWh", "water": "m³"}
    if new:
        units |= {"heat": "kWh"}
    sources: list[dict[str, Any]] = [
        {
            "resource": resource,
            "type": "meter",
            "stat_energy_from": f"sensor.{resource}",
            "number_energy_price": 2,
        }
        for resource in units
    ]
    others = ("solar", "battery")
    if new:
        data = {
            "sources": [
                *sources,
                *(
                    {**sources[0], "type": kind, "stat_energy_from": f"sensor.{kind}"}
                    for kind in others
                ),
                # A kind of meter that does not exist yet
                {**sources[0], "resource": "x", "stat_energy_from": "sensor.x"},
            ]
        }
    else:
        data = {
            "energy_sources": [
                *(as_legacy(source) for source in sources),
                *(
                    {"type": kind, "stat_energy_from": f"sensor.{kind}"}
                    for kind in others
                ),
            ]
        }
    for resource in units:
        hass.states.async_set(f"sensor.{resource}", "1", {"unit_of_measurement": "MWh"})
    hass.data["energy"] = {
        "cost_sensors": {
            f"sensor.{name}": f"sensor.{name}_cost" for name in (*units, *others, "x")
        }
    }
    with patch(
        "custom_components.brunata_fetcher.history.async_get_manager",
        return_value=Mock(data=data),
    ):
        costs = await _async_costs(hass)
    assert {
        meter: cost.priced_unit(hass, meter, "kWh") for meter, cost in costs.items()
    } == {f"sensor.{resource}": unit for resource, unit in units.items()}


@only_new
@pytest.mark.parametrize("mode", ["missing", "recalculate"])
async def test_gas_to_heat(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    mode: str,
) -> None:
    """The costs stay, and the next month goes to the month of the consumption."""
    _use_costs(hass, entry, mode)
    await _setup(hass, entry)
    await set_sources(
        hass,
        {
            "resource": "gas",
            "stat_energy_from": HEATING,
            "number_energy_price": 0.25,
        },
    )
    cost = _cost(hass)
    await _finish(hass, freezer)
    costs = _priced(portal, 0.25)
    assert _without_zeros(await monthly(hass, cost)) == costs

    await _gas_to_heat(hass)
    assert _cost(hass) == cost
    await _finish(hass, freezer)
    assert _without_zeros(await monthly(hass, cost)) == costs

    await compile_hour(hass, freezer, datetime(2027, 1, 3, 12, tzinfo=UTC))
    await set_time(hass, freezer, datetime(2027, 1, 6, 8, 0, 30, tzinfo=UTC))
    portal.periods[0] = (date(2026, 1, 1), date(2026, 12, 31))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    await _finish(hass, freezer)
    months = _without_zeros(await monthly(hass, cost))
    assert months == _priced(portal, 0.25)
    assert set(months) - set(costs) == {"2026-12"}
    assert set(entry.runtime_data.history.results.values()) == {"done"}


@pytest.mark.parametrize(
    ("resource", "stored"),
    [
        ("electricity", True),
        pytest.param("heat", True, marks=only_new),
        # Entered before 0.4.2
        pytest.param("heat", False, marks=only_new),
    ],
)
async def test_price_keeps_unit(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    resource: str,
    stored: bool,
) -> None:
    """A price per MWh stays one when the source changes to a price per kWh."""
    _use_costs(hass, entry, "recalculate")
    await _show_mwh(hass, entry)
    await set_sources(
        hass,
        {
            "resource": "gas",
            "stat_energy_from": HEATING,
            "number_energy_price": 100,
        },
    )
    assert await _form(hass, entry) == (None, "EUR/MWh")
    await _enter(hass, entry, {LAST_YEAR: {LABEL: 210.7}})
    assert entry.options[CONF_PRICE_UNITS] == {HEATING_ID: "MWh"}
    await _finish(hass, freezer)
    expected = {
        month: pytest.approx(
            value * (0.2107 if month.startswith("2025") else 0.1), abs=0.01
        )
        for month, value in _expected(portal, ("HZ01", True)).items()
    }
    assert _without_zeros(await monthly(hass, _cost(hass))) == expected
    if not stored:
        options = {
            key: value
            for key, value in entry.options.items()
            if key != CONF_PRICE_UNITS
        }
        hass.config_entries.async_update_entry(entry, options=options)

    if resource == "heat":
        await _gas_to_heat(hass)
    else:
        # Like in the dialog: remove the old source, then add another one
        await set_sources(hass)
        await set_sources(
            hass,
            {
                "resource": resource,
                "stat_energy_from": HEATING,
                "number_energy_price": 0.1,
                "stat_energy_to": None,
            },
        )
    await _finish(hass, freezer)
    assert _without_zeros(await monthly(hass, _cost(hass))) == expected
    assert await _form(hass, entry) == (0.2107, "EUR/kWh")

    await _enter(hass, entry, {})
    assert entry.options[CONF_PRICES] == {HEATING_ID: {"2025-01-01": 0.2107}}
    assert entry.options[CONF_PRICE_UNITS] == {HEATING_ID: "kWh"}
    await _finish(hass, freezer)
    assert _without_zeros(await monthly(hass, _cost(hass))) == expected


async def test_price_of_another_kind(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Prices per kWh are kept, but not offered for a source per m³."""
    _use_costs(hass, entry, "missing")
    await _setup(hass, entry)
    source = {"stat_energy_from": HEATING, "number_energy_price": 0.25}
    await set_sources(hass, {**source, "resource": "gas"})
    await _enter(hass, entry, {LAST_YEAR: {LABEL: 0.2}})
    await set_sources(hass)
    await set_sources(hass, {**source, "resource": "water"})
    assert (await _open(hass, entry))["reason"] == "no_static_price"
    assert entry.options[CONF_PRICES] == {HEATING_ID: {"2025-01-01": 0.2}}
    await _finish(hass, freezer)
    assert entry.runtime_data.history.results[f"{HEATING_ID}_cost"] == "incompatible"
