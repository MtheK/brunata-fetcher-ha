"""Tests for the prices of the billing periods."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.energy import async_get_manager
from homeassistant.components.recorder import Recorder
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.translation import async_get_translations
from homeassistant.setup import async_setup_component
import pytest

from custom_components.brunata_fetcher import price_flow
from custom_components.brunata_fetcher.const import (
    CONF_COST_HISTORY,
    CONF_IMPORT_HISTORY,
    CONF_PRICES,
    CONF_REWRITE_STATISTICS,
    CONF_UNITS,
    DOMAIN,
)
from custom_components.brunata_fetcher.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .common import MockConfigEntry, async_wait_recording_done
from .conftest import defaults, in_sections
from .fake_portal import SECOND_UNIT, UNIT, FakePortal
from .recorder import compile_hour, monthly, pass_time, rows, run_timers, set_time
from .test_history import (
    COLD_WATER,
    HEATING,
    HOT_WATER_M3,
    WITHOUT_HOT_WATER,
    _expected,
    _finish,
    _prices,
    _publish,
    _set_spread,
    _setup,
    _use_costs,
    _without_zeros,
)

HEATING_ID = f"{UNIT}_hz01_kwh"
RUNNING, LAST_YEAR, FIRST = (
    "From 2026-01-01",
    "2025-01-01 – 2025-12-31",
    "2024-07-01 – 2024-12-31",
)
LABEL = "Heating (kWh)"
WATER = "Hot water (m³)"


@pytest.fixture(autouse=True)
async def _december(
    recorder_mock: Recorder, hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Start on 5 December 2026. The portal has data until November."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to(datetime(2026, 12, 5, 10, 0, 30, tzinfo=UTC))
    assert await async_setup_component(hass, "sensor", {})


async def _open(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, Any]:
    """Use the button on the page of the integration."""
    return await hass.config_entries.subentries.async_init(
        (entry.entry_id, CONF_PRICES), context={"source": SOURCE_USER}
    )


def _shown(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Return the fields of the form with their values."""
    return {
        str(title): {
            str(field): field.description["suggested_value"]
            for field in group.schema.schema
        }
        for title, group in result["data_schema"].schema.items()
    }


async def _enter(
    hass: HomeAssistant, entry: MockConfigEntry, changes: dict[str, dict[str, Any]]
) -> None:
    """Change prices in the form. None empties a field, the others stay."""
    result = await _open(hass, entry)
    assert result["type"] is FlowResultType.FORM
    values = _shown(result)
    for title, prices in changes.items():
        values[title] |= prices
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {
            title: {
                label: price for label, price in fields.items() if price is not None
            }
            for title, fields in values.items()
        },
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "saved"
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)


def _costs(portal: FakePortal, years: dict[int, float]) -> dict[str, float]:
    """Return the costs of heating with a price for each year."""
    return {
        month: pytest.approx(value * years[int(month[:4])], abs=0.002)
        for month, value in _expected(portal, ("HZ01", True)).items()
    }


async def _check(
    hass: HomeAssistant, entry: MockConfigEntry, cost: str, expected: dict[str, float]
) -> None:
    """Compare every month and what the recorder goes on with."""
    assert _without_zeros(await monthly(hass, cost)) == expected
    total = (await rows(hass, cost, "5minute"))[-1]["sum"]
    assert total == pytest.approx(sum(item.expected for item in expected.values()))
    assert set(entry.runtime_data.history.results.values()) == {"done"}


async def test_form(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """There is a field for every meter with a static price and every period."""
    _use_costs(hass, entry, "missing")
    await _setup(hass, entry)
    await _prices(hass, 0.25)
    result = await _open(hass, entry)
    assert (result["type"], result["step_id"]) == (FlowResultType.FORM, "user")
    # The third source has a price from an entity.
    empty = {LABEL: None, WATER: None}
    assert _shown(result) == {RUNNING: empty, LAST_YEAR: empty, FIRST: empty}
    assert list(_shown(result)) == [RUNNING, LAST_YEAR, FIRST]
    groups = result["data_schema"].schema.values()
    assert not any(group.options["collapsed"] for group in groups)
    assert [
        field.config["unit_of_measurement"]
        for field in next(iter(groups)).schema.schema.values()
    ] == ["EUR/kWh", "EUR/m³"]

    await _enter(hass, entry, {LAST_YEAR: {LABEL: 0.2, WATER: 3.7}, FIRST: {LABEL: 0}})
    assert entry.options[CONF_PRICES] == {
        HEATING_ID: {"2025-01-01": 0.2, "2024-07-01": 0},
        f"{UNIT}_ww01_native": {"2025-01-01": 3.7},
    }
    # The devices of an entry with subentries would be grouped.
    assert not entry.subentries
    assert _shown(await _open(hass, entry)) == {
        RUNNING: empty,
        LAST_YEAR: {LABEL: 0.2, WATER: 3.7},
        FIRST: {LABEL: 0, WATER: None},
    }
    await _enter(hass, entry, {LAST_YEAR: {WATER: None}})
    assert entry.options[CONF_PRICES] == {
        HEATING_ID: {"2025-01-01": 0.2, "2024-07-01": 0}
    }

    # Prices of a meter that is not in the form are kept.
    prices = {**entry.options[CONF_PRICES], f"{UNIT}_kw01_native": {"2025-01-01": 3}}
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_PRICES: prices}
    )
    await _enter(hass, entry, {})
    assert entry.options[CONF_PRICES] == prices


async def test_form_of_several_flats(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """Every flat has its own prices. The dialog has the language of the user."""
    portal.units.append(SECOND_UNIT)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_UNITS: [UNIT, SECOND_UNIT]}
    )
    _use_costs(hass, entry, "recalculate")
    await _setup(hass, entry)
    await _prices(hass, 0.25)
    # None of the meters has these entity ids.
    assert (await _open(hass, entry))["reason"] == "no_static_price"
    source = {
        "type": "gas",
        "number_energy_price": 0.1,
        "entity_energy_price": None,
        "stat_cost": None,
    }
    await (await async_get_manager(hass)).async_update(
        {
            "energy_sources": [
                {**source, "stat_energy_from": f"sensor.brudirekt_{number}_heating"}
                for number in ("001", "002")
            ]
        }
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    hass.config.language = "de"
    shown = _shown(await _open(hass, entry))
    assert list(shown) == [
        f"BRUdirekt {number}: {period}"
        for number in ("001", "002")
        for period in (
            "Ab 01.01.2026",
            "01.01.2025 – 31.12.2025",
            "01.07.2024 – 31.12.2024",
        )
    ]
    assert all(fields == {"Heizung (kWh)": None} for fields in shown.values())


@pytest.mark.parametrize(
    ("language", "names"),
    [
        (
            "en",
            (
                "Cold water (m³)",
                "Hot water (m³)",
                "Cold water without hot water (m³, calculated)",
            ),
        ),
        (
            "de",
            (
                "Kaltwasser (m³)",
                "Warmwasser (m³)",
                "Kaltwasser ohne Warmwasser (m³, berechnet)",
            ),
        ),
    ],
)
async def test_water_counted_twice(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    language: str,
    names: tuple[str, str, str],
) -> None:
    """The form warns about a wrong selection. The right ones cost the same."""
    _use_costs(hass, entry, "recalculate")
    await _setup(hass, entry)
    await _prices(hass, 0.25)
    hass.config.language = language
    entities = COLD_WATER, HOT_WATER_M3, WITHOUT_HOT_WATER
    total, hot, rest = entities
    for sources, wrong in (
        ({total}, False),
        ({hot}, False),
        ({rest}, False),
        ({hot, rest}, False),
        ({total, hot}, True),
        ({total, rest}, True),
        ({total, hot, rest}, True),
    ):
        await (await async_get_manager(hass)).async_update(
            {
                "energy_sources": [
                    {
                        "type": "water",
                        "stat_energy_from": entity_id,
                        "number_energy_price": 4,
                        "entity_energy_price": None,
                        "stat_cost": None,
                    }
                    for entity_id in entities
                    if entity_id in sources
                ]
            }
        )
        await hass.async_block_till_done(wait_background_tasks=True)
        result = await _open(hass, entry)
        shown = {
            name
            for name, entity_id in zip(names, entities, strict=True)
            if entity_id in sources
        }
        assert all(set(fields) == shown for fields in _shown(result).values())
        # Next to the cold water, not at the end
        assert WITHOUT_HOT_WATER not in sources or names[2] == next(
            name for name in next(iter(_shown(result).values())) if name != names[0]
        )
        note = result["description_placeholders"]["water_note"]
        assert note.startswith("<ha-alert") == wrong, sources
        assert bool(note) == wrong

    # All of them have a cost sensor now, so the costs can be compared.
    label = names[2]
    title = list(_shown(result))[1]
    prices = dict.fromkeys(names, 3.7)
    await _enter(hass, entry, {title: prices})
    assert entry.options[CONF_PRICES][f"{UNIT}_kw01_native_without_hot_water"] == {
        "2025-01-01": 3.7
    }
    assert _shown(await _open(hass, entry))[title][label] == 3.7
    await _finish(hass, freezer)
    costs = hass.data["energy"]["cost_sensors"]
    all_water, hot_water, cold_water = [
        await monthly(hass, costs[entity_id]) for entity_id in entities
    ]
    assert len(_without_zeros(all_water)) == 29
    volume = _expected(portal, ("KW01", False))
    for month, value in _without_zeros(all_water).items():
        price = 3.7 if month.startswith("2025") else 4
        assert value == pytest.approx(volume[month] * price, abs=0.01)
        assert value == pytest.approx(hot_water[month] + cold_water[month], abs=0.01)


async def test_form_not_possible(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """The dialog tells what is missing."""
    texts = {
        language: json.loads(
            (
                Path(price_flow.__file__).parent / f"translations/{language}.json"
            ).read_text(encoding="utf-8")
        )["config_subentries"][CONF_PRICES]
        for language in ("de", "en")
    }
    for text in texts.values():
        assert text["initiate_flow"]["user"]
        assert set(text["step"]) == {"user"}
        assert set(text["abort"]) == {
            "saved",
            "not_loaded",
            "costs_off",
            "no_static_price",
        }

    async def reason() -> str:
        result = await _open(hass, entry)
        assert result["type"] is FlowResultType.ABORT
        return result["reason"]

    assert await reason() == "not_loaded"
    await _setup(hass, entry)
    await _prices(hass, 0.25)
    assert await reason() == "costs_off"
    _use_costs(hass, entry, "off")
    assert await reason() == "costs_off"
    _use_costs(hass, entry, "missing")
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_IMPORT_HISTORY: False}
    )
    assert await reason() == "costs_off"


async def test_settings_keep_prices(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """The prices are not part of the settings, but survive a change there."""
    _use_costs(hass, entry, "missing")
    await _setup(hass, entry)
    await _prices(hass, 0.25)
    await _enter(hass, entry, {LAST_YEAR: {LABEL: 0.2}})
    result = await hass.config_entries.options.async_init(entry.entry_id)
    fields = defaults(result)
    assert CONF_PRICES not in fields
    await hass.config_entries.options.async_configure(
        result["flow_id"], in_sections({**fields, CONF_COST_HISTORY: "recalculate"})
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.options[CONF_COST_HISTORY] == "recalculate"
    assert entry.options[CONF_PRICES] == {HEATING_ID: {"2025-01-01": 0.2}}
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["options"][CONF_PRICES] == 1
    assert UNIT not in json.dumps(diagnostics, default=str)


async def _submit_settings(hass: HomeAssistant, entry: MockConfigEntry) -> bool:
    """Press OK in the settings without a change. Return if something was changed."""
    before = dict(entry.options)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        result["flow_id"], in_sections(defaults(result))
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)
    return before != dict(entry.options)


@pytest.mark.parametrize("mode", ["missing", "recalculate"])
async def test_price_added_later(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    mode: str,
) -> None:
    """A price in the Energy dashboard counts without an update from the portal."""
    _use_costs(hass, entry, mode)
    await _setup(hass, entry)
    # The percentages wait for the first full hour.
    await pass_time(hass, freezer, 90)
    assert set(entry.runtime_data.history.results.values()) == {"done"}
    logins = portal.logins
    cost = (await _prices(hass, 0.25))[HEATING]
    await pass_time(hass, freezer, 15)
    old = dict.fromkeys((2024, 2025, 2026), 0.25)
    await _check(hass, entry, cost, _costs(portal, old))

    # The old months only follow another price if this was chosen, and never one of a
    # period with its own price.
    await _enter(hass, entry, {LAST_YEAR: {LABEL: 0.2}})
    await pass_time(hass, freezer, 15)
    await _prices(hass, 0.5)
    await pass_time(hass, freezer, 15)
    new = old if mode == "missing" else dict.fromkeys(old, 0.5)
    await _check(hass, entry, cost, _costs(portal, {**new, 2025: 0.2}))
    assert portal.logins == logins


async def test_settings_without_change(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """OK in the settings applies a new price at once, even if nothing was changed."""
    _use_costs(hass, entry, "recalculate")
    await _setup(hass, entry)
    # The test entry does not have all options yet.
    assert await _submit_settings(hass, entry)
    cost = (await _prices(hass, 0.25))[HEATING]
    await pass_time(hass, freezer, 60)
    await _prices(hass, 0.5)
    # No time passes, so nothing else can have started it.
    assert not await _submit_settings(hass, entry)
    assert _without_zeros(await monthly(hass, cost)) == _costs(
        portal, dict.fromkeys((2024, 2025, 2026), 0.5)
    )


async def test_settings_after_unload(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """The settings can still be saved if the integration was stopped meanwhile."""
    await _setup(hass, entry)
    await _submit_settings(hass, entry)
    before = dict(entry.options)
    history = entry.runtime_data.history
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert await hass.config_entries.async_unload(entry.entry_id)
    history.results = {}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], in_sections(defaults(result))
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    # Nothing is running.
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "saved")
    assert dict(entry.options) == before
    assert history.results == {}


@pytest.mark.parametrize("changed", [True, False])
@pytest.mark.parametrize(
    ("history", "mode", "price", "reason"),
    [
        (False, "missing", 0.25, "saved"),
        (True, "off", 0.25, "saved_history"),
        (True, "missing", None, "saved_no_price"),
        (True, "missing", 0.25, "saved_costs"),
        (True, "recalculate", 0.25, "saved_costs"),
    ],
)
async def test_settings_message(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    history: bool,
    mode: str,
    price: float | None,
    reason: str,
    changed: bool,
) -> None:
    """The settings tell what is running after OK, in all languages."""
    await _setup(hass, entry)
    if price:
        await _prices(hass, price)
    options = hass.config_entries.options
    new = {CONF_IMPORT_HISTORY: history, CONF_COST_HISTORY: mode}
    for _ in range(1 if changed else 2):
        before = dict(entry.options)
        result = await options.async_init(entry.entry_id)
        result = await options.async_configure(
            result["flow_id"], in_sections({**defaults(result), **new})
        )
        await hass.async_block_till_done(wait_background_tasks=True)
        assert entry.state is ConfigEntryState.LOADED
        assert (result["type"], result["reason"]) == (FlowResultType.ABORT, reason)
    assert (before != dict(entry.options)) is changed
    assert entry.options.items() >= new.items()
    assert bool(entry.runtime_data.history.results) is history
    for language in ("de", "en"):
        texts = await async_get_translations(hass, language, "options", {DOMAIN})
        assert texts[f"component.{DOMAIN}.options.abort.{reason}"]


async def test_energy_broken(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """The sensors work even if the Energy dashboard has a problem."""
    assert await async_setup_component(hass, "energy", {})
    with patch(
        "custom_components.brunata_fetcher.async_get_manager",
        side_effect=HomeAssistantError,
    ) as manager:
        await _setup(hass, entry)
    assert manager.called
    assert entry.state is ConfigEntryState.LOADED
    assert float(hass.states.get(HEATING).state) > 0


async def test_price_without_import(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Nothing is written if the import of the history is off."""
    _use_costs(hass, entry, "recalculate")
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_IMPORT_HISTORY: False}
    )
    await _setup(hass, entry)
    await _submit_settings(hass, entry)
    cost = (await _prices(hass, 0.25))[HEATING]
    assert not await _submit_settings(hass, entry)
    await pass_time(hass, freezer, 60)
    assert entry.runtime_data.history.results == {}
    assert _without_zeros(await monthly(hass, cost)) == {}


@pytest.mark.parametrize("spread", [False, True])
@pytest.mark.parametrize("mode", ["missing", "recalculate"])
async def test_prices(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    mode: str,
    spread: bool,
) -> None:
    """Every billing period has its own price, from the first bill to the next."""
    _set_spread(hass, entry, spread)
    _use_costs(hass, entry, mode)
    await _setup(hass, entry)
    sensors = await _prices(hass, 0.25)
    cost = sensors[HEATING]
    await _finish(hass, freezer)
    await _check(
        hass, entry, cost, _costs(portal, {2024: 0.25, 2025: 0.25, 2026: 0.25})
    )

    await _enter(hass, entry, {FIRST: {LABEL: 0.1, WATER: 3}, LAST_YEAR: {LABEL: 0.2}})
    await run_timers(hass, freezer)
    years = {2024: 0.1, 2025: 0.2, 2026: 0.25}
    await _check(hass, entry, cost, _costs(portal, years))
    water = _expected(portal, ("WW01", False))
    assert _without_zeros(await monthly(hass, sensors[HOT_WATER_M3])) == {
        month: pytest.approx(value * (3 if month < "2025" else 2), abs=0.002)
        for month, value in water.items()
    }

    # A new month counts with the price of the Energy dashboard until there is a bill.
    portal.periods[0] = (date(2026, 1, 1), date(2026, 12, 31))
    await _publish(hass, entry, freezer, datetime(2027, 1, 6, tzinfo=UTC))
    await run_timers(hass, freezer)
    await _check(hass, entry, cost, _costs(portal, years))
    await _enter(hass, entry, {RUNNING: {LABEL: 0.3}})
    await run_timers(hass, freezer)
    years[2026] = 0.3
    await _check(hass, entry, cost, _costs(portal, years))

    # Neither a rebuild nor a restart changes that.
    await hass.services.async_call(
        "button",
        "press",
        {"entity_id": "button.brudirekt_rebuild_history"},
        blocking=True,
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    await _finish(hass, freezer)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    await _finish(hass, freezer)
    await _check(hass, entry, cost, _costs(portal, years))

    # Emptied again
    await _enter(hass, entry, {LAST_YEAR: {LABEL: None}})
    await run_timers(hass, freezer)
    if mode == "recalculate":
        years[2025] = 0.25
    await _check(hass, entry, cost, _costs(portal, years))

    # The next year starts without a price.
    portal.periods.insert(0, (date(2027, 1, 1), date(2027, 1, 31)))
    await _publish(hass, entry, freezer, datetime(2027, 2, 4, tzinfo=UTC))
    await run_timers(hass, freezer)
    years[2027] = 0.25
    await _check(hass, entry, cost, _costs(portal, years))


@pytest.mark.parametrize(
    ("case", "priced"),
    [
        (case, priced)
        for case in ("january", "february", "last hour", "corrected", "older")
        for priced in ({2026: 0.3}, {2027: 0.4}, {2026: 0.3, 2027: 0.4})
    ],
)
async def test_booked_in_the_next_year(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    case: str,
    priced: dict[int, float],
) -> None:
    """December was booked in the new year. It must not count twice or get lost."""
    _use_costs(hass, entry, "off")
    # Costs of the days are written into the same hour.
    _set_spread(hass, entry, case == "last hour")
    await _setup(hass, entry)
    cost = (await _prices(hass, 0.25))[HEATING]
    await _finish(hass, freezer)
    portal.periods[0] = (date(2026, 1, 1), date(2026, 12, 31))
    await set_time(
        hass,
        freezer,
        datetime(
            2027,
            2 if case == "february" else 1,
            3,
            22 if case == "last hour" else 8,
            0,
            30,
            tzinfo=UTC,
        ),
    )
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    await pass_time(hass, freezer, 65)
    if case == "corrected":
        portal.corrections["HZ01", 2026, 12] = 40
    portal.periods.insert(0, (date(2027, 1, 1), date(2027, 1, 31)))
    await _publish(hass, entry, freezer, datetime(2027, 2, 9, tzinfo=UTC))
    if case == "corrected":
        # Earlier periods are only read again on request.
        await entry.runtime_data.async_reload_history()
    if case == "older":
        object.__setattr__(entry, "created_at", datetime(2027, 2, 8, tzinfo=UTC))
        hass.config_entries.async_update_entry(
            entry, options={**entry.options, CONF_REWRITE_STATISTICS: True}
        )
    # What was booked keeps its price.
    await _prices(hass, 0.5)
    _use_costs(hass, entry, "missing")
    titles = {2027: "From 2027-01-01", 2026: "2026-01-01 – 2026-12-31"}
    await _enter(
        hass, entry, {titles[year]: {LABEL: price} for year, price in priced.items()}
    )
    for _ in range(2):
        await run_timers(hass, freezer)
    years = {2024: 0.5, 2025: 0.5, 2026: 0.5} | priced
    expected = _costs(portal, {**years, 2027: priced.get(2027, 0.25)})
    if 2026 not in priced:
        expected["2026-12"] = pytest.approx(162.5)
        if case == "older":
            # The month before the cost sensor may have been booked already.
            del expected["2026-11"]
    if 2027 not in priced:
        # It stays in the month in which it was booked.
        expected["2027-02"] = expected.pop("2027-01")
    await _check(hass, entry, cost, expected)
    # The recorder goes on from here, and nothing is moved again.
    await compile_hour(hass, freezer, datetime(2027, 2, 9, 10, tzinfo=UTC))
    await entry.runtime_data.history.async_run()
    await _check(hass, entry, cost, expected)


async def test_booked_in_this_hour(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Prices are entered right after a month was booked, which has no row yet."""
    _use_costs(hass, entry, "off")
    await _setup(hass, entry)
    cost = (await _prices(hass, 0.25))[HEATING]
    await _finish(hass, freezer)
    portal.periods[0] = (date(2026, 1, 1), date(2026, 12, 31))
    await set_time(hass, freezer, datetime(2027, 1, 6, 8, 0, 30, tzinfo=UTC))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    await pass_time(hass, freezer, 10)
    _use_costs(hass, entry, "missing")
    await _enter(hass, entry, {LAST_YEAR: {LABEL: 0.2}})
    await pass_time(hass, freezer, 20)
    results = entry.runtime_data.history.results
    assert results[f"{HEATING_ID}_cost"] == "pending"
    await pass_time(hass, freezer, 40)
    expected = _costs(portal, {2024: 0.25, 2025: 0.2, 2026: 0.25})
    expected["2027-01"] = expected.pop("2026-12")
    await _check(hass, entry, cost, expected)


@pytest.mark.parametrize("mode", ["missing", "recalculate"])
@pytest.mark.parametrize("new_year", [False, True])
@pytest.mark.parametrize(("wait", "minute"), [(20, 1), (20, 51), (140, 26)])
async def test_new_month_with_a_price(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    wait: int,
    minute: int,
    new_year: bool,
    mode: str,
) -> None:
    """A month is published while there is already a price for its period."""
    start = datetime(2026, 12, 8, 8, minute, 30, tzinfo=UTC)
    if new_year:
        start = start.replace(year=2027, month=2)
    _use_costs(hass, entry, mode)
    portal.periods[0] = (date(2026, 1, 1), date(2026, 11 if new_year else 10, 30))
    prices = {HEATING_ID: {"2026-01-01": 0.3, "2025-01-01": 0.2}}
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_PRICES: prices}
    )
    await set_time(hass, freezer, start - timedelta(minutes=wait))
    await _setup(hass, entry)
    cost = (await _prices(hass, 0.25))[HEATING]
    await pass_time(hass, freezer, wait)
    if new_year:
        portal.periods[0] = (date(2026, 1, 1), date(2026, 12, 31))
        portal.periods.insert(0, (date(2027, 1, 1), date(2027, 1, 31)))
    else:
        portal.periods[0] = (date(2026, 1, 1), date(2026, 11, 30))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    await pass_time(hass, freezer, 80)
    years = {2024: 0.25, 2025: 0.2, 2026: 0.3, 2027: 0.25}
    await _check(hass, entry, cost, _costs(portal, years))


async def test_prices_older_than_the_integration(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """With a price the month before the setup is not left out."""
    _use_costs(hass, entry, "missing")
    created = entry.created_at + timedelta(days=9)
    object.__setattr__(entry, "created_at", created)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_REWRITE_STATISTICS: True}
    )
    await _setup(hass, entry)
    cost = (await _prices(hass, 0.25))[HEATING]
    await _finish(hass, freezer)
    assert "2026-11" not in _without_zeros(await monthly(hass, cost))
    await _enter(hass, entry, {RUNNING: {LABEL: 0.3}})
    await run_timers(hass, freezer)
    years = {2024: 0.25, 2025: 0.25, 2026: 0.3}
    await _check(hass, entry, cost, _costs(portal, years))
