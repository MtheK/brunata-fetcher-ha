"""Tests for the statistics with a real recorder."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
import json
from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.energy import async_get_manager
from homeassistant.components.recorder import Recorder, get_instance
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
import pytest

from custom_components.brunata_fetcher import statistics
from custom_components.brunata_fetcher.const import (
    CONF_COST_HISTORY,
    CONF_EXTRAS,
    CONF_IMPORT_HISTORY,
    CONF_LIGHT,
    CONF_METERS,
    CONF_REWRITE_STATISTICS,
    CONF_SPREAD_MONTHS,
    DOMAIN,
)
from custom_components.brunata_fetcher.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.brunata_fetcher.models import (
    MeterData,
    PeriodHistory,
    UnitData,
)

from .common import (
    MockConfigEntry,
    async_fire_time_changed,
    async_wait_recording_done,
)
from .fake_portal import UNIT, FakePortal
from .recorder import (
    compile_hour,
    means,
    monthly,
    pass_time,
    rows,
    run_timers,
    set_time,
)

HEATING = "sensor.brudirekt_heating"
HOT_WATER_M3 = "sensor.brudirekt_hot_water_m3"
COLD_WATER = "sensor.brudirekt_cold_water"
WITHOUT_HOT_WATER = "sensor.brudirekt_cold_water_without_hot_water"
ADJUSTED = "sensor.brudirekt_heating_weather_adjusted"


@pytest.fixture(autouse=True)
async def _december(
    recorder_mock: Recorder, hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Start on 5 December 2026. The portal has data until November."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to(datetime(2026, 12, 5, 10, 0, 30, tzinfo=UTC))
    # The recorder compiles statistics for the sensor integration.
    assert await async_setup_component(hass, "sensor", {})


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    hass.config_entries.async_update_entry(entry)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)


def _set_spread(hass: HomeAssistant, entry: MockConfigEntry, spread: bool) -> None:
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_SPREAD_MONTHS: spread}
    )


async def _by_hour(hass: HomeAssistant, month: str) -> dict[str, dict[str, float]]:
    """Return the statistics of a month with their local time."""
    result = {
        dt_util.as_local(dt_util.utc_from_timestamp(row["start"])).strftime(
            "%Y-%m-%d %H"
        ): row
        for row in await rows(hass, HEATING)
    }
    return {key: row for key, row in result.items() if key.startswith(month)}


def _expected(portal: FakePortal, key: tuple[str, bool]) -> dict[str, float]:
    """Return the consumption of every month the portal knows."""
    return {
        f"{year}-{month:02}": round(portal.consumption(key, year, month), 3)
        for start, end in portal.periods
        for year in [start.year]
        for month in range(start.month, end.month + 1)
    }


def _without_zeros(months: dict[str, float]) -> dict[str, float]:
    return {month: value for month, value in months.items() if value}


@pytest.mark.parametrize("spread", [False, True])
async def test_whole_life(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    spread: bool,
) -> None:
    """Setup, new month, new year, correction: every month stays right."""
    _set_spread(hass, entry, spread)
    await _setup(hass, entry)
    # Nothing may be written before the recorder knows the sensor.
    assert await rows(hass, HEATING) == []
    assert set(entry.runtime_data.history.results.values()) == {"pending"}

    await compile_hour(hass, freezer, datetime(2026, 12, 5, 10, tzinfo=UTC))
    await run_timers(hass, freezer)
    await run_timers(hass, freezer)
    assert set(entry.runtime_data.history.results.values()) == {"done"}
    heating = _expected(portal, ("HZ01", True))
    assert len(heating) == 29
    assert _without_zeros(await monthly(hass, HEATING)) == heating
    assert _without_zeros(await monthly(hass, HOT_WATER_M3)) == _expected(
        portal, ("WW01", False)
    )

    assert _without_zeros(await monthly(hass, ADJUSTED)) == {
        month: round(value * 0.9, 3) for month, value in heating.items()
    }

    # The recorder continues on top of the history.
    await compile_hour(hass, freezer, datetime(2026, 12, 5, 11, tzinfo=UTC))
    total = sum(heating.values())
    assert (await rows(hass, HEATING))[-1]["sum"] == pytest.approx(total)

    # December is published on 6 January. It belongs to December.
    await compile_hour(hass, freezer, datetime(2027, 1, 3, 12, tzinfo=UTC))
    await set_time(hass, freezer, datetime(2027, 1, 6, 8, 0, 30, tzinfo=UTC))
    portal.periods[0] = (date(2026, 1, 1), date(2026, 12, 31))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)
    await compile_hour(hass, freezer, datetime(2027, 1, 6, 8, tzinfo=UTC))
    await run_timers(hass, freezer)
    months = await monthly(hass, HEATING)
    assert (months["2026-12"], months["2027-01"]) == (650, 0)

    # January is published on 4 February in a new billing period.
    await set_time(hass, freezer, datetime(2027, 2, 4, 8, 0, 30, tzinfo=UTC))
    portal.periods.insert(0, (date(2027, 1, 1), date(2027, 1, 31)))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)
    assert float(hass.states.get(HEATING).state) == pytest.approx(630)
    await compile_hour(hass, freezer, datetime(2027, 2, 4, 8, tzinfo=UTC))
    await run_timers(hass, freezer)
    assert _without_zeros(await monthly(hass, HEATING)) == _expected(
        portal, ("HZ01", True)
    )

    # The portal corrects a closed year. The button reads everything again.
    portal.corrections[("HZ01", 2025, 11)] = 111
    await hass.services.async_call(
        "button",
        "press",
        {"entity_id": "button.brudirekt_rebuild_history"},
        blocking=True,
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    await run_timers(hass, freezer)
    months = await monthly(hass, HEATING)
    assert months["2025-11"] == 111
    assert _without_zeros(months) == _expected(portal, ("HZ01", True))
    await compile_hour(hass, freezer, datetime(2027, 2, 4, 9, tzinfo=UTC))
    assert _without_zeros(await monthly(hass, HEATING)) == _expected(
        portal, ("HZ01", True)
    )


@pytest.mark.parametrize(
    ("spread", "light"), [(False, False), (True, False), (False, True)]
)
async def test_without_hot_water(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    spread: bool,
    light: bool,
) -> None:
    """Both kinds of water together are the cold water of the portal, every month."""

    async def check() -> None:
        cold = _expected(portal, ("KW01", False))
        hot = _expected(portal, ("WW01", False))
        months = _without_zeros(await monthly(hass, WITHOUT_HOT_WATER))
        assert months == {
            month: pytest.approx(value - hot[month], abs=0.002)
            for month, value in cold.items()
        }
        hot_months = await monthly(hass, HOT_WATER_M3)
        for month, value in (await monthly(hass, COLD_WATER)).items():
            assert value == pytest.approx(
                months.get(month, 0) + hot_months[month], abs=0.002
            )
        assert set(entry.runtime_data.history.results.values()) == {"done"}

    _set_spread(hass, entry, spread)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_LIGHT: light}
    )
    await _setup(hass, entry)
    await compile_hour(hass, freezer, datetime(2026, 12, 5, 10, tzinfo=UTC))
    await run_timers(hass, freezer)
    await run_timers(hass, freezer)
    await check()
    before = hass.states.get(WITHOUT_HOT_WATER).state

    # The hot water of December is published later.
    portal.periods[0] = (date(2026, 1, 1), date(2026, 12, 31))
    portal.delayed.add("WW01")
    await _publish(hass, entry, freezer, datetime(2027, 1, 6, tzinfo=UTC))
    assert hass.states.get(WITHOUT_HOT_WATER).state == before
    portal.delayed.clear()
    await _publish(hass, entry, freezer, datetime(2027, 1, 8, tzinfo=UTC))
    await check()

    # The same in a new billing period
    december = hass.states.get(WITHOUT_HOT_WATER).state
    assert float(december) > float(before)
    portal.periods.insert(0, (date(2027, 1, 1), date(2027, 1, 31)))
    portal.delayed.add("WW01")
    await _publish(hass, entry, freezer, datetime(2027, 2, 4, tzinfo=UTC))
    assert hass.states.get(WITHOUT_HOT_WATER).state == december
    portal.delayed.clear()
    await _publish(hass, entry, freezer, datetime(2027, 2, 6, tzinfo=UTC))
    assert float(hass.states.get(WITHOUT_HOT_WATER).state) < float(before)
    await check()

    # The totals go on, also after a restart.
    logins = portal.logins
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    await compile_hour(hass, freezer, datetime(2027, 2, 6, 9, tzinfo=UTC))
    await run_timers(hass, freezer)
    await check()
    assert portal.logins == logins


async def test_switch_spreading(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The option can be changed at any time without asking the portal again."""
    await _setup(hass, entry)
    await _finish(hass, freezer)
    expected = _expected(portal, ("HZ01", True))
    end, before = 3100, 2600
    logins = portal.logins
    for spread in (True, False, True):
        _set_spread(hass, entry, spread)
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        await run_timers(hass, freezer)
        assert _without_zeros(await monthly(hass, HEATING)) == expected
        november = await _by_hour(hass, "2026-11")
        assert november["2026-11-30 23"]["state"] == end
        if spread:
            assert len(november) == 30
            for day in range(1, 31):
                row = november[f"2026-11-{day:02} 23"]
                assert row["change"] == pytest.approx((end - before) / 30)
                assert row["state"] == pytest.approx(before + (end - before) * day / 30)
        else:
            # The rows of the days still exist, but have no consumption.
            assert len(november) == 30
            for key, row in november.items():
                if key != "2026-11-30 23":
                    assert (row["change"], row["state"]) == (0, before)
    assert portal.logins == logins


async def test_spreading_keeps_recorded_states(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A new month is spread, but what the sensor has shown is not changed."""
    _set_spread(hass, entry, True)
    await _setup(hass, entry)
    await _finish(hass, freezer)
    await compile_hour(hass, freezer, datetime(2026, 12, 20, 22, tzinfo=UTC))
    await set_time(hass, freezer, datetime(2027, 1, 6, 8, 0, 30, tzinfo=UTC))
    portal.periods[0] = (date(2026, 1, 1), date(2026, 12, 31))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    await _finish(hass, freezer)
    december = await _by_hour(hass, "2026-12")
    assert december["2026-12-20 23"]["state"] == 3100
    assert december["2026-12-21 23"]["sum"] - december["2026-12-20 23"][
        "sum"
    ] == pytest.approx(650 / 31)
    assert _without_zeros(await monthly(hass, HEATING)) == _expected(
        portal, ("HZ01", True)
    )


async def test_restart_does_not_write_again(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The signature is stored, closed years are not read again."""
    await _setup(hass, entry)
    await compile_hour(hass, freezer, datetime(2026, 12, 5, 10, tzinfo=UTC))
    await run_timers(hass, freezer)
    reads = portal.calls["CumuConsMonCompSet"]
    assert reads == 12
    assert portal.calls["CumuConsumptionMonSet"] == 3
    before = await rows(hass, HEATING)

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert portal.calls["CumuConsMonCompSet"] == reads
    assert set(entry.runtime_data.history.results.values()) == {"done"}
    assert await rows(hass, HEATING) == before

    await entry.runtime_data.async_refresh()
    assert portal.calls["CumuConsMonCompSet"] == reads + 4


@pytest.mark.parametrize("restart", [False, True])
async def test_lost_statistics(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    restart: bool,
) -> None:
    """Home Assistant crashed before the recorder had written everything."""
    await _setup(hass, entry)
    # A retry may already run while the hour is compiled.
    with patch.object(statistics, "async_import_statistics") as lost:
        await compile_hour(hass, freezer, datetime(2026, 12, 5, 10, tzinfo=UTC))
        freezer.tick(timedelta(seconds=400))
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert lost.call_count > 5
    assert "written" in entry.runtime_data.history.results.values()
    assert "done" not in entry.runtime_data.history.results.values()
    assert len(_without_zeros(await monthly(hass, HEATING))) < 2

    if restart:
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
    await run_timers(hass, freezer)
    await run_timers(hass, freezer)
    assert set(entry.runtime_data.history.results.values()) == {"done"}
    assert _without_zeros(await monthly(hass, HEATING)) == _expected(
        portal, ("HZ01", True)
    )
    assert "2025-01-31 23" in await means(hass, COMPARED)


async def test_without_history(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Nothing but the recorder touches the statistics."""
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_IMPORT_HISTORY: False}
    )
    await _setup(hass, entry)
    await compile_hour(hass, freezer, datetime(2026, 12, 5, 10, tzinfo=UTC))
    await run_timers(hass, freezer)
    assert portal.calls["CumuConsMonCompSet"] == 4
    assert [row["sum"] for row in await rows(hass, HEATING)] == [0]
    assert float(hass.states.get(WITHOUT_HOT_WATER).state) == pytest.approx(17.57)
    assert [row["sum"] for row in await rows(hass, WITHOUT_HOT_WATER)] == [0]
    assert hass.states.get("button.brudirekt_rebuild_history") is None


async def test_foreign_statistics(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Existing statistics are only changed after the user has agreed."""
    freezer.move_to(datetime(2026, 11, 20, 9, 0, 30, tzinfo=UTC))
    attributes = {
        "state_class": "total_increasing",
        "device_class": "energy",
        "unit_of_measurement": "kWh",
    }
    hass.states.async_set(HEATING, "2600", attributes)
    await async_wait_recording_done(hass)
    await compile_hour(hass, freezer, datetime(2026, 11, 20, 9, tzinfo=UTC))
    hass.states.async_remove(HEATING)
    await async_wait_recording_done(hass)

    freezer.move_to(datetime(2026, 12, 5, 10, 0, 30, tzinfo=UTC))
    new = MockConfigEntry(
        domain=DOMAIN,
        unique_id=entry.unique_id,
        data=dict(entry.data),
        options=dict(entry.options),
    )
    await hass.config_entries.async_remove(entry.entry_id)
    new.add_to_hass(hass)
    await _setup(hass, new)
    await compile_hour(hass, freezer, datetime(2026, 12, 5, 10, tzinfo=UTC))
    await run_timers(hass, freezer)
    before = await rows(hass, HEATING)
    assert [row["sum"] for row in before] == [0, 500]
    issue_id = f"statistics_exist_{new.entry_id}"
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue.translation_placeholders == {"entities": HEATING}

    hass.config_entries.async_update_entry(
        new, options={**new.options, CONF_REWRITE_STATISTICS: True}
    )
    assert await hass.config_entries.async_reload(new.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    await run_timers(hass, freezer)
    assert _without_zeros(await monthly(hass, HEATING)) == _expected(
        portal, ("HZ01", True)
    )
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_other_display_unit(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The user shows MWh. The statistics are in MWh then."""
    from homeassistant.helpers import entity_registry as er  # noqa: PLC0415

    registry = er.async_get(hass)
    known = registry.async_get_or_create(
        "sensor", DOMAIN, "2000000001_hz01_kwh", config_entry=entry
    )
    registry.async_update_entity_options(
        known.entity_id, "sensor", {"unit_of_measurement": "MWh"}
    )
    await _setup(hass, entry)
    state = hass.states.get(known.entity_id)
    assert (state.state, state.attributes["unit_of_measurement"]) == ("3.1", "MWh")
    await compile_hour(hass, freezer, datetime(2026, 12, 5, 10, tzinfo=UTC))
    await run_timers(hass, freezer)
    months = _without_zeros(await monthly(hass, known.entity_id))
    assert months["2026-01"] == 0.7
    assert sum(months.values()) == pytest.approx(
        sum(_expected(portal, ("HZ01", True)).values()) / 1000, abs=0.01
    )


async def test_added_again(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """After removing and adding the integration nothing has to be changed."""
    await _setup(hass, entry)
    await compile_hour(hass, freezer, datetime(2026, 12, 5, 10, tzinfo=UTC))
    await run_timers(hass, freezer)
    await compile_hour(hass, freezer, datetime(2026, 12, 5, 11, tzinfo=UTC))
    before = await rows(hass, HEATING)
    data, options = dict(entry.data), dict(entry.options)
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    freezer.move_to(datetime(2026, 12, 20, 9, 0, 30, tzinfo=UTC))
    new = MockConfigEntry(
        domain=DOMAIN, unique_id=entry.unique_id, data=data, options=options
    )
    new.add_to_hass(hass)
    await _setup(hass, new)
    await compile_hour(hass, freezer, datetime(2026, 12, 20, 9, tzinfo=UTC))
    await run_timers(hass, freezer)
    assert set(new.runtime_data.history.results.values()) == {"done"}
    assert (await rows(hass, HEATING))[: len(before)] == before
    assert not ir.async_get(hass).issues
    assert _without_zeros(await monthly(hass, HEATING)) == _expected(
        portal, ("HZ01", True)
    )


@pytest.mark.parametrize("rewrite", [False, True])
async def test_added_again_after_the_portal_dropped_a_year(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    rewrite: bool,
) -> None:
    """Statistics before the first month of the portal are never touched."""
    await _setup(hass, entry)
    await _finish(hass, freezer)
    expected = _expected(portal, ("HZ01", True))
    before = await rows(hass, HEATING)
    data = dict(entry.data)
    options = {**entry.options, CONF_REWRITE_STATISTICS: rewrite}
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    portal.periods.pop()
    freezer.move_to(datetime(2026, 12, 20, 9, 0, 30, tzinfo=UTC))
    new = MockConfigEntry(
        domain=DOMAIN, unique_id=entry.unique_id, data=data, options=options
    )
    new.add_to_hass(hass)
    await _setup(hass, new)
    await _finish(hass, freezer)
    assert set(new.runtime_data.history.results.values()) == {"done"}
    after = {row["start"]: row for row in await rows(hass, HEATING)}
    assert [after[row["start"]] for row in before] == before
    # The recorder continues without a jump.
    await compile_hour(hass, freezer, datetime(2026, 12, 20, 10, tzinfo=UTC))
    assert _without_zeros(await monthly(hass, HEATING)) == expected
    assert not ir.async_get(hass).issues


COMPARED = "sensor.brudirekt_heating_compared_to_property"
COMPARED_WATER = "sensor.brudirekt_cold_water_compared_to_property"
COMPARED_MONTH = "sensor.brudirekt_cold_water_compared_to_property_last_month"


async def _finish(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Compile an hour and let the writer do its work."""
    now = datetime.now(UTC)
    await compile_hour(hass, freezer, now.replace(minute=0, second=0, microsecond=0))
    await run_timers(hass, freezer)
    await run_timers(hass, freezer)


async def _prices(hass: HomeAssistant, price: float) -> dict[str, str]:
    """Configure real Energy sources and let HA create the cost sensors."""
    if "energy" not in hass.config.components:
        assert await async_setup_component(hass, "energy", {})
        await hass.async_block_till_done()
    manager = await async_get_manager(hass)
    await manager.async_update(
        {
            "energy_sources": [
                {
                    "type": "grid",
                    "stat_energy_from": HEATING,
                    "number_energy_price": price,
                    "stat_energy_to": None,
                    "stat_cost": None,
                    "entity_energy_price": None,
                },
                {
                    "type": "water",
                    "stat_energy_from": HOT_WATER_M3,
                    "number_energy_price": 2,
                    "stat_cost": None,
                    "entity_energy_price": None,
                },
                {
                    "type": "gas",
                    "stat_energy_from": ADJUSTED,
                    "entity_energy_price": "sensor.price",
                    "number_energy_price": None,
                    "stat_cost": None,
                },
            ]
        }
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    return hass.data["energy"]["cost_sensors"]


@pytest.mark.parametrize("spread", [False, True])
@pytest.mark.parametrize("mode", ["missing", "recalculate"])
async def test_static_cost_history(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    spread: bool,
    mode: str,
) -> None:
    """Backfill generated cost sensors even when the meter was imported before."""
    _set_spread(hass, entry, spread)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_COST_HISTORY: mode}
    )
    await _setup(hass, entry)
    await _finish(hass, freezer)
    sensors = await _prices(hass, 0.25)
    await entry.runtime_data.history.async_run()
    await _finish(hass, freezer)
    for meter, price in ((HEATING, 0.25), (HOT_WATER_M3, 2)):
        assert _without_zeros(await monthly(hass, sensors[meter])) == {
            month: round(value * price, 3)
            for month, value in _without_zeros(await monthly(hass, meter)).items()
        }
    assert not _without_zeros(await monthly(hass, sensors[ADJUSTED]))
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["statistics"]["unit_1_hz01_kwh_cost"] == "done"
    assert sensors[HEATING] not in json.dumps(diagnostics, default=str)

    await _prices(hass, 0.5)
    await entry.runtime_data.history.async_run()
    await async_wait_recording_done(hass)
    await entry.runtime_data.history.async_run()
    heating = _expected(portal, ("HZ01", True))
    rate = 0.25 if mode == "missing" else 0.5
    assert _without_zeros(await monthly(hass, sensors[HEATING])) == {
        month: value * rate for month, value in heating.items()
    }
    assert set(entry.runtime_data.history.results.values()) == {"done"}

    get_instance(hass).async_clear_statistics([sensors[HEATING]])
    await async_wait_recording_done(hass)
    await hass.services.async_call(
        "button",
        "press",
        {"entity_id": "button.brudirekt_rebuild_history"},
        blocking=True,
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    await _finish(hass, freezer)
    assert _without_zeros(await monthly(hass, sensors[HEATING])) == {
        month: value * 0.5 for month, value in heating.items()
    }


@pytest.mark.parametrize("mode", [None, "off", "missing", "recalculate"])
async def test_live_cost_month(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    mode: str | None,
) -> None:
    """A live charge is moved to the month of the consumption, unless it is off."""
    if mode is not None:
        hass.config_entries.async_update_entry(
            entry, options={**entry.options, CONF_COST_HISTORY: mode}
        )
    await _setup(hass, entry)
    cost = (await _prices(hass, 0.25))[HEATING]
    await _finish(hass, freezer)
    await compile_hour(hass, freezer, datetime(2027, 1, 3, 12, tzinfo=UTC))
    await set_time(hass, freezer, datetime(2027, 1, 6, 8, 0, 30, tzinfo=UTC))
    portal.periods[0] = (date(2026, 1, 1), date(2026, 12, 31))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    await _finish(hass, freezer)
    amounts = _without_zeros(await monthly(hass, cost))
    if mode in (None, "off"):
        assert amounts == {"2027-01": 162.5}
    else:
        assert amounts == _priced(portal, 0.25)


async def _publish(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    day: datetime,
) -> None:
    """Read a new month in the morning of a day."""
    await compile_hour(hass, freezer, day.replace(hour=5))
    await set_time(hass, freezer, day.replace(hour=8, second=30))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)
    await compile_hour(hass, freezer, day.replace(hour=8))
    await run_timers(hass, freezer)


def _use_costs(hass: HomeAssistant, entry: MockConfigEntry, mode: str) -> None:
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_COST_HISTORY: mode}
    )


def _priced(portal: FakePortal, price: float) -> dict[str, float]:
    return {
        month: value * price
        for month, value in _expected(portal, ("HZ01", True)).items()
    }


@pytest.mark.parametrize("before", ["off", "missing"])
@pytest.mark.parametrize("spread", [False, True])
async def test_costs_published_after_setup(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    before: str,
    spread: bool,
) -> None:
    """A month that is published after the cost sensor was created counts once."""
    portal.periods[0] = (date(2026, 1, 1), date(2026, 10, 31))
    _set_spread(hass, entry, spread)
    _use_costs(hass, entry, before)
    await _setup(hass, entry)
    cost = (await _prices(hass, 0.25))[HEATING]
    await _finish(hass, freezer)
    portal.periods[0] = (date(2026, 1, 1), date(2026, 11, 30))
    await _publish(hass, entry, freezer, datetime(2026, 12, 8, tzinfo=UTC))
    _use_costs(hass, entry, "missing")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    await run_timers(hass, freezer)
    expected = _priced(portal, 0.25)
    if before == "off":
        # It was booked before the option was turned on and stays there.
        expected["2026-12"] = expected.pop("2026-11")
    assert _without_zeros(await monthly(hass, cost)) == expected
    assert set(entry.runtime_data.history.results.values()) == {"done"}


@pytest.mark.parametrize("hour_over", [False, True])
async def test_costs_published_in_the_first_hour(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    hour_over: bool,
) -> None:
    """The first hourly row of the meter may already contain the new month."""
    portal.periods[0] = (date(2026, 1, 1), date(2026, 10, 31))
    _use_costs(hass, entry, "off" if hour_over else "missing")
    await _setup(hass, entry)
    cost = (await _prices(hass, 0.25))[HEATING]
    portal.periods[0] = (date(2026, 1, 1), date(2026, 11, 30))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    if hour_over:
        await _finish(hass, freezer)
        _use_costs(hass, entry, "missing")
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
    await run_timers(hass, freezer)
    await _finish(hass, freezer)
    # Home Assistant has booked it before the first months were added.
    expected = _priced(portal, 0.25)
    expected["2026-12"] = expected.pop("2026-11")
    assert _without_zeros(await monthly(hass, cost)) == expected
    assert set(entry.runtime_data.history.results.values()) == {"done"}


@pytest.mark.parametrize("mode", ["missing", "recalculate"])
@pytest.mark.parametrize(
    ("wait", "minute", "new_year"),
    [(20, 1, False), (20, 51, False), (140, 26, False), (30, 48, True)],
)
async def test_costs_in_real_time(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    mode: str,
    wait: int,
    minute: int,
    new_year: bool,
) -> None:
    """The writer runs before the hour of a new month has its statistics.

    The month may also appear in the hour of the setup, or two in a new year.
    """
    start = datetime(2026, 12, 8, 8, minute, 30, tzinfo=UTC)
    if new_year:
        start = start.replace(year=2027, month=2)
    else:
        portal.periods[0] = (date(2026, 1, 1), date(2026, 10, 31))
    _use_costs(hass, entry, mode)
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
    await pass_time(hass, freezer, 60)
    expected = _priced(portal, 0.25)
    assert _without_zeros(await monthly(hass, cost)) == expected
    # The recorder goes on from here.
    total = (await rows(hass, cost, "5minute"))[-1]["sum"]
    assert total == pytest.approx(sum(expected.values()))
    assert set(entry.runtime_data.history.results.values()) == {"done"}


async def test_costs_after_an_older_version(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Version 0.2 replaces the mark if it rebuilds the history."""
    _use_costs(hass, entry, "missing")
    await _setup(hass, entry)
    cost = (await _prices(hass, 0.25))[HEATING]
    await _finish(hass, freezer)
    marks = entry.runtime_data.data.statistics
    booked = [key for key in marks if key.endswith("_booked")]
    assert booked
    for key in booked:
        marks[key] = "outdated"
    await entry.runtime_data.history.async_run()
    assert set(entry.runtime_data.history.results.values()) == {"done"}
    assert "outdated" not in [marks[key] for key in booked]
    # New months are assigned as before.
    portal.periods[0] = (date(2026, 1, 1), date(2026, 12, 31))
    await _publish(hass, entry, freezer, datetime(2027, 1, 6, tzinfo=UTC))
    assert _without_zeros(await monthly(hass, cost)) == _priced(portal, 0.25)


async def test_new_costs_keep_their_price(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A new price only counts for later months, even after a rebuild."""
    _use_costs(hass, entry, "missing")
    await _setup(hass, entry)
    cost = (await _prices(hass, 0.25))[HEATING]
    await _finish(hass, freezer)
    portal.periods[0] = (date(2026, 1, 1), date(2026, 12, 31))
    await _publish(hass, entry, freezer, datetime(2027, 1, 6, tzinfo=UTC))
    expected = _priced(portal, 0.25)
    assert _without_zeros(await monthly(hass, cost)) == expected

    await _prices(hass, 0.5)
    portal.periods.insert(0, (date(2027, 1, 1), date(2027, 1, 31)))
    await compile_hour(hass, freezer, datetime(2027, 2, 4, 5, tzinfo=UTC))
    await set_time(hass, freezer, datetime(2027, 2, 4, 8, 0, 30, tzinfo=UTC))
    await hass.services.async_call(
        "button",
        "press",
        {"entity_id": "button.brudirekt_rebuild_history"},
        blocking=True,
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)
    await compile_hour(hass, freezer, datetime(2027, 2, 4, 8, tzinfo=UTC))
    await run_timers(hass, freezer)
    expected["2027-01"] = 315
    assert _without_zeros(await monthly(hass, cost)) == expected
    # The recorder continues without a jump.
    await compile_hour(hass, freezer, datetime(2027, 2, 4, 9, tzinfo=UTC))
    assert _without_zeros(await monthly(hass, cost)) == expected


@pytest.mark.parametrize("sensor", [True, False])
async def test_missed_costs(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    sensor: bool,
) -> None:
    """Months that Home Assistant has not booked get the current price.

    Two months appear at once in a new year. With a cost sensor only January is
    booked, without one neither of them.
    """
    _use_costs(hass, entry, "missing")
    await _setup(hass, entry)
    cost = (await _prices(hass, 0.25))[HEATING]
    await _finish(hass, freezer)
    marks = dict(entry.runtime_data.data.statistics)
    manager = await async_get_manager(hass)
    if not sensor:
        await manager.async_update({"energy_sources": []})
        await hass.async_block_till_done()
    await compile_hour(hass, freezer, datetime(2027, 2, 4, 5, tzinfo=UTC))
    await set_time(hass, freezer, datetime(2027, 2, 4, 8, 0, 30, tzinfo=UTC))
    portal.periods[0] = (date(2026, 1, 1), date(2026, 12, 31))
    portal.periods.insert(0, (date(2027, 1, 1), date(2027, 1, 31)))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    await _prices(hass, 0.5)
    await compile_hour(hass, freezer, datetime(2027, 2, 4, 8, tzinfo=UTC))
    await entry.runtime_data.history.async_run()
    await run_timers(hass, freezer)
    expected = {
        **_priced(portal, 0.25),
        "2026-12": 325,
        "2027-01": 157.5 if sensor else 315,
    }
    assert _without_zeros(await monthly(hass, cost)) == expected

    # Home Assistant crashed before it was stored that this is done.
    entry.runtime_data.data.statistics.clear()
    entry.runtime_data.data.statistics.update(marks)
    await entry.runtime_data.history.async_run()
    assert _without_zeros(await monthly(hass, cost)) == expected


async def test_costs_older_than_the_integration(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The month before is left out, because it may have been booked already."""
    _use_costs(hass, entry, "missing")
    created = entry.created_at + timedelta(days=9)
    object.__setattr__(entry, "created_at", created)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_REWRITE_STATISTICS: True}
    )
    await _setup(hass, entry)
    cost = (await _prices(hass, 0.25))[HEATING]
    await _finish(hass, freezer)
    expected = _priced(portal, 0.25)
    del expected["2026-11"]
    assert _without_zeros(await monthly(hass, cost)) == expected


async def test_comparison_history(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The comparison has a value for each month end before the setup."""
    await _setup(hass, entry)
    # 4 meters: 29 month ends in the background, 1 now, 1 month before for water
    assert portal.comparison_calls == 4 * 29 + 4 + 1
    assert portal.logins == 1
    await _finish(hass, freezer)
    values = await means(hass, COMPARED)
    assert len(values) == 29 + 1
    own, average = portal.comparison(
        ("HZ01", True), date(2025, 1, 1), date(2025, 10, 31)
    )
    assert values["2025-10-31 23"] == round(own / average * 100, 2)
    assert values["2026-12-05 11"] == 91.23
    single = await means(hass, COMPARED_MONTH)
    assert len(single) == 29 + 1
    # The other flats use 36.4 m³ in 12 months. The portal rounds to 0.01 m³.
    assert single["2025-06-30 23"] == pytest.approx(3.3 * 1.1 / 3.033 * 100, abs=0.5)
    assert single["2025-01-31 23"] == pytest.approx(3.0 * 1.1 / 3.033 * 100, abs=0.5)

    # The next update only checks the last two months again.
    calls = portal.comparison_calls
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert portal.comparison_calls == calls + 4 * 2 + 4 + 1
    await _finish(hass, freezer)
    assert {
        key: value
        for key, value in (await means(hass, COMPARED)).items()
        if key[:7] < "2026-12"
    } == {key: value for key, value in values.items() if key[:7] < "2026-12"}


async def test_comparison_not_following_meter(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Single months need values that follow the meter.

    In a first, incomplete period the portal has returned higher values that
    dropped later. The difference of two months was negative.
    """
    portal.comparison_factors = {
        (2024, 7): 6,
        (2024, 8): 3.9,
        (2024, 9): 2,
        (2024, 10): 1.33,
        (2024, 11): 1.25,
    }
    await _setup(hass, entry)
    await _finish(hass, freezer)
    single = await means(hass, COMPARED_MONTH)
    assert min(single) == "2025-01-31 23"
    assert len(single) == 23 + 1
    assert min(single.values()) > 0
    # The comparison since the start of the period is not affected.
    assert len(await means(hass, COMPARED)) == 29 + 1


async def test_comparison_not_following_meter_now(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """The sensor has no value instead of a wrong one."""
    await _setup(hass, entry)
    assert float(hass.states.get(COMPARED_MONTH).state) > 0
    for factors in ({(2026, 10): 1.3}, {(2026, 10): 1.05}, {(2026, 11): 1.25}):
        portal.comparison_factors = factors
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert hass.states.get(COMPARED_MONTH).state == "unknown"
        assert float(hass.states.get(COMPARED).state) > 0


async def test_comparison_history_is_continued(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """If the session ends, the next update reads the rest."""
    portal.logout_after = 40
    await _setup(hass, entry)
    assert portal.logins == 1
    [unit] = entry.runtime_data.data.units.values()
    known = sum(len(values) for values in unit.comparisons.values())
    assert 30 < known < 40
    assert entry.runtime_data.last_update_success
    await _finish(hass, freezer)
    assert 1 < len(await means(hass, COMPARED_WATER)) < 29

    # What is known survives a restart.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert portal.logins == 1
    [unit] = entry.runtime_data.data.units.values()
    assert sum(len(values) for values in unit.comparisons.values()) == known

    portal.logout_after = 0
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    [unit] = entry.runtime_data.data.units.values()
    assert [len(values) for values in unit.comparisons.values()] == [29] * 4
    # The months read later are added to the statistics, too.
    await _finish(hass, freezer)
    values = await means(hass, COMPARED_WATER)
    assert len([key for key in values if key.endswith(" 23")]) == 29


async def test_comparison_without_data(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Months without remotely read meters are not asked for every day."""
    portal.years_without_data = {2024}
    await _setup(hass, entry)
    [unit] = entry.runtime_data.data.units.values()
    assert len(unit.comparisons["hz01_kwh"]) == 23
    calls = portal.comparison_calls
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert portal.comparison_calls == calls + 4 * 2 + 4 + 1


async def test_comparison_not_overwritten(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Existing values, e.g. of an add-on, are never changed."""
    freezer.move_to(datetime(2026, 10, 10, 9, 0, 30, tzinfo=UTC))
    hass.states.async_set(
        COMPARED, "77", {"state_class": "measurement", "unit_of_measurement": "%"}
    )
    await async_wait_recording_done(hass)
    await compile_hour(hass, freezer, datetime(2026, 10, 10, 9, tzinfo=UTC))
    hass.states.async_remove(COMPARED)
    freezer.move_to(datetime(2026, 12, 5, 10, 0, 30, tzinfo=UTC))
    await _setup(hass, entry)
    await _finish(hass, freezer)
    values = await means(hass, COMPARED)
    assert values["2026-10-10 11"] == 77
    assert "2026-09-30 23" in values
    assert "2026-10-31 23" not in values


def _use_rooms(hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry) -> None:
    portal.rooms["HZ01"] = [("BAD", "Bad", "5"), ("SZ", "Schlafzimmer", "15")]
    portal.rooms_ignore_cost_type = True
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            # The adjusted total is read although it is not selected.
            CONF_METERS: ["hz01_kwh", "kw01_native"],
            CONF_EXTRAS: ["rooms", "rooms_adjusted"],
        },
    )


async def test_room_history(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Every month has the distribution the portal has for it."""
    _use_rooms(hass, portal, entry)
    # The bathroom uses 40 % in winter and nothing from June to August.
    used = {month: 0.0 if month in (6, 7, 8) else 0.4 for month in range(1, 13)}
    expected: dict[str, float] = {}
    for start, end in portal.periods:
        total = bath = 0.0
        for month in range(start.month, end.month + 1):
            value = portal.consumption(("HZ01", True), start.year, month)
            total += value
            bath += value * used[month]
            expected[f"{start.year}-{month:02}"] = value * used[month]
            share = bath / total * 100
            portal.shares[(start.year, month, "BAD")] = f"{share:.6f}"
            portal.shares[(start.year, month, "SZ")] = f"{100 - share:.6f}"
    await _setup(hass, entry)
    assert portal.logins == 1
    # 1 for each cost type now, 28 earlier months
    assert portal.calls["CumuConsumptionRoomSet"] == 2 + 28
    assert hass.states.get(ADJUSTED) is None
    await _finish(hass, freezer)
    heating = await monthly(hass, HEATING)
    bath_months = await monthly(hass, "sensor.brudirekt_heating_bad")
    bedroom = await monthly(hass, "sensor.brudirekt_heating_schlafzimmer")
    adjusted = await monthly(hass, "sensor.brudirekt_heating_bad_weather_adjusted")
    assert bath_months["2026-07"] == 0
    for month, value in expected.items():
        assert bath_months.get(month, 0) == pytest.approx(value, abs=0.01), month
        assert adjusted.get(month, 0) == pytest.approx(value * 0.9, abs=0.01), month
        assert bath_months.get(month, 0) + bedroom[month] == pytest.approx(
            heating[month], abs=0.01
        )

    # Only the month before is read again.
    calls = portal.calls["CumuConsumptionRoomSet"]
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert portal.calls["CumuConsumptionRoomSet"] == calls + 2 + 1


def _meter(history: list[PeriodHistory], **values: Any) -> MeterData:
    return MeterData("MTQ", "m³", **{"value": None, "history": history, **values})


def _without_hot_water(cold: MeterData, hot: MeterData) -> MeterData:
    meters = {"kw01_native": cold, "ww01_native": hot}
    unit = UnitData(UNIT, date(2026, 4, 30), dict.fromkeys(meters, "m³"), meters)
    result = unit.without_hot_water(*meters)
    assert result
    del unit.meters["ww01_native"]
    assert unit.without_hot_water("kw01_native", "ww01_native") is None
    return result


def test_without_hot_water_gaps() -> None:
    """Months without both values are left out, and the total never drops."""
    january, february, march, april = (
        date(2026, 1, 31),
        date(2026, 2, 28),
        date(2026, 3, 31),
        date(2026, 4, 30),
    )
    year = date(2026, 1, 1), date(2026, 12, 31)
    last_year = date(2025, 1, 1), date(2025, 12, 31)
    november, december = date(2025, 11, 30), date(2025, 12, 31)
    cold = [
        PeriodHistory(*last_year, {november: 36.0, december: 40.0}),
        PeriodHistory(*year, {january: 5.0, february: 9.0, march: 10.0, april: 15.3}),
    ]
    # February is missing, and March has more hot water than all water.
    hot = [PeriodHistory(*year, {january: 1.5, march: 7.0, april: 8.1})]
    result = _without_hot_water(_meter(cold), _meter(hot))
    assert [item.months for item in result.history] == [
        {},
        {january: 3.5, march: 3.5, april: 7.2},
    ]
    assert (result.value, result.as_of, result.last_month) == (7.2, april, 3.7)
    # The new period has no common month yet, so the last one stays.
    hot = [
        PeriodHistory(*last_year, {november: 10.0, december: 12.5}),
        PeriodHistory(*year, {}),
    ]
    result = _without_hot_water(_meter(cold), _meter(hot))
    assert (result.value, result.as_of, result.last_month) == (27.5, december, 1.5)
    # Without any hot water
    result = _without_hot_water(_meter(cold, as_of=april), _meter([]))
    assert (result.value, result.as_of, result.last_month) == (None, None, None)


@pytest.mark.parametrize(
    ("hot", "expected"),
    [
        ({"value": 7.03, "as_of": date(2026, 3, 31), "last_month": 2.4}, (10.31, 3.2)),
        # More hot water than all water is not possible.
        ({"value": 20.0, "as_of": date(2026, 3, 31), "last_month": 9.0}, (0, 0)),
        ({"value": 7.03, "as_of": date(2026, 3, 31)}, (10.31, None)),
        ({"value": 7.03, "as_of": date(2026, 2, 28)}, (None, None)),
        ({"value": None, "as_of": None, "start": None}, (None, None)),
    ],
)
def test_without_hot_water_and_history(
    hot: dict[str, Any], expected: tuple[float | None, float | None]
) -> None:
    """If the history is not wanted, both values must be of the same day."""
    start = date(2026, 1, 1)
    result = _without_hot_water(
        _meter([], value=17.34, as_of=date(2026, 3, 31), start=start, last_month=5.6),
        _meter([], **{"start": start, **hot}),
    )
    assert (result.value, result.last_month) == expected
    assert result.history == []


async def test_portal_drops_a_year(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A year that the portal no longer lists is kept and can be restored."""
    bath = "sensor.brudirekt_heating_bad"
    _use_rooms(hass, portal, entry)
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            CONF_EXTRAS: ["rooms", "rooms_adjusted", "property_percent"],
        },
    )
    await _setup(hass, entry)
    await _finish(hass, freezer)
    expected = _expected(portal, ("HZ01", True))
    rooms, percent = await monthly(hass, bath), await means(hass, COMPARED)
    assert rooms["2024-07"] == pytest.approx(expected["2024-07"] / 10)

    portal.periods = [(date(2026, 1, 1), date(2026, 12, 31)), portal.periods[1]]
    freezer.move_to(datetime(2026, 12, 6, 10, 0, 30, tzinfo=UTC))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    await _finish(hass, freezer)
    expected["2026-12"] = 650
    assert _without_zeros(await monthly(hass, HEATING)) == expected
    assert (await monthly(hass, bath))["2024-07"] == rooms["2024-07"]

    # This is the only place where the year still exists.
    get_instance(hass).async_clear_statistics([HEATING, bath, COMPARED])
    await async_wait_recording_done(hass)
    await entry.runtime_data.async_reload_history()
    await hass.async_block_till_done(wait_background_tasks=True)
    freezer.move_to(datetime(2026, 12, 6, 13, 0, 30, tzinfo=UTC))
    await _finish(hass, freezer)
    assert _without_zeros(await monthly(hass, HEATING)) == expected
    after = await monthly(hass, bath)
    assert {key: after[key] for key in rooms if key < "2026-12"} == {
        key: value for key, value in rooms.items() if key < "2026-12"
    }
    after = await means(hass, COMPARED)
    assert {key: value for key, value in after.items() if key < "2025"} == {
        key: value for key, value in percent.items() if key < "2025"
    }


async def test_rounded_room_shares(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A rounded share must not look like negative consumption."""
    _use_rooms(hass, portal, entry)
    for month, share in ((8, "25.10"), (9, "24.40"), (10, "22.40"), (11, "18.70")):
        portal.shares[(2026, month, "BAD")] = share
    for month in range(1, 8):
        portal.shares[(2026, month, "BAD")] = "25"
    await _setup(hass, entry)
    await _finish(hass, freezer)
    bath = "sensor.brudirekt_heating_bad"
    months = await monthly(hass, bath)
    assert min(months.values()) >= 0
    # 3100 kWh * 18.7 % is less than the 582.4 kWh that were already reached.
    assert hass.states.get(bath).state == "582.4"
    results = entry.runtime_data.history.results
    assert results["2000000001_hz01_room_BAD_kwh"] == "done"
    year = [value for month, value in months.items() if month.startswith("2026")]
    assert sum(year) == pytest.approx(float(hass.states.get(bath).state), abs=0.01)


async def test_rooms_start_later(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Months without room values are left out and not asked for again."""
    _use_rooms(hass, portal, entry)
    portal.years_without_rooms = {2024}
    await _setup(hass, entry)
    await _finish(hass, freezer)
    months = _without_zeros(await monthly(hass, "sensor.brudirekt_heating_bad"))
    assert min(months) == "2025-01"
    assert len(months) == 23
    calls = portal.calls["CumuConsumptionRoomSet"]
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert portal.calls["CumuConsumptionRoomSet"] == calls + 2 + 1


async def test_changed_room_shares(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The button corrects earlier years."""
    _use_rooms(hass, portal, entry)
    await _setup(hass, entry)
    await _finish(hass, freezer)
    bath = "sensor.brudirekt_heating_bad"
    assert (await monthly(hass, bath))["2025-03"] == pytest.approx(55)
    for month in range(1, 13):
        portal.shares[(2025, month, "BAD")] = "20"
    await entry.runtime_data.async_reload_history()
    await hass.async_block_till_done(wait_background_tasks=True)
    await _finish(hass, freezer)
    months = await monthly(hass, bath)
    assert months["2025-03"] == pytest.approx(110)
    assert months["2026-03"] == pytest.approx(50)


async def test_rooms_of_two_meters(
    hass: HomeAssistant, portal: FakePortal, entry: MockConfigEntry
) -> None:
    """Every month has the shares of all cost types."""
    portal.rooms = {"HZ01": [("BAD", "Bad", "5")], "WW01": [("KUE", "Küche", "5")]}
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_EXTRAS: ["rooms"]}
    )
    await _setup(hass, entry)
    shares = entry.runtime_data.data.units[UNIT].room_shares
    assert len(shares) == 29
    for values in shares.values():
        assert set(values) == {"hz01_room_BAD", "ww01_room_KUE"}


async def test_rooms_are_continued(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """If the session ends, no month is mistaken for one without rooms."""
    _use_rooms(hass, portal, entry)
    portal.logout_after_rooms = 12
    await _setup(hass, entry)
    [unit] = entry.runtime_data.data.units.values()
    assert 5 < len(unit.room_shares) < 15
    assert all(unit.room_shares.values())
    portal.logout_after_rooms = 0
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    [unit] = entry.runtime_data.data.units.values()
    assert len(unit.room_shares) == 29
    assert all(unit.room_shares.values())


async def test_new_room(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Earlier months of a room that appears later are read once."""

    async def update() -> int:
        """Return how many months were read apart from the current one."""
        calls = portal.calls["CumuConsumptionRoomSet"]
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done(wait_background_tasks=True)
        # The current month is read for each cost type.
        return portal.calls["CumuConsumptionRoomSet"] - calls - 2

    _use_rooms(hass, portal, entry)
    both, portal.rooms["HZ01"] = portal.rooms["HZ01"], portal.rooms["HZ01"][:1]
    await _setup(hass, entry)
    await _finish(hass, freezer)
    bath, bedroom = (f"{HEATING}_{name}" for name in ("bad", "schlafzimmer"))
    before = await monthly(hass, bath)
    assert hass.states.get(bedroom) is None

    # The session ends after five of the earlier months.
    portal.rooms["HZ01"] = both
    portal.logout_after_rooms = portal.calls["CumuConsumptionRoomSet"] + 2 + 5
    assert await update() == 5 + 1
    shares = entry.runtime_data.data.units[UNIT].room_shares
    assert sum("hz01_room_SZ" in values for values in shares.values()) == 1 + 5
    # What is known about the other room stays valid.
    assert all("hz01_room_BAD" in values for values in shares.values())

    # After a restart it is still known that they are missing.
    portal.logout_after_rooms = 0
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert await update() == 28
    assert await update() == 1
    freezer.move_to(datetime(2026, 12, 5, 13, 0, 30, tzinfo=UTC))
    await _finish(hass, freezer)
    after = await monthly(hass, bedroom)
    assert len(_without_zeros(after)) == 29
    assert after["2024-10"] == pytest.approx(before["2024-10"])
    assert _without_zeros(await monthly(hass, bath)) == _without_zeros(before)


async def test_diagnostics_with_statistics(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The results of the statistics do not reveal the flat either."""
    caplog.set_level("DEBUG", logger="custom_components.brunata_fetcher")
    _use_rooms(hass, portal, entry)
    await _setup(hass, entry)
    await _finish(hass, freezer)
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["statistics"]["unit_1_hz01_kwh"] == "done"
    assert diagnostics["statistics"]["unit_1_hz01_room_BAD_kwh"] == "done"
    assert diagnostics["units"]["unit_1"]["room_shares"] == {
        "months": 29,
        "without_data": 0,
    }
    own_log = "\n".join(
        record.getMessage()
        for record in caplog.records
        if record.name.startswith("custom_components.brunata_fetcher")
    )
    for secret in (UNIT, "3000000001", "775", "Schlafzimmer"):
        assert secret not in json.dumps(diagnostics, default=str)
        assert secret not in own_log


@pytest.mark.parametrize("spread", [False, True])
@pytest.mark.parametrize("damage", ["cleared", "bent"])
async def test_rebuild_damaged_statistics(
    hass: HomeAssistant,
    portal: FakePortal,
    entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    damage: str,
    spread: bool,
) -> None:
    """The button restores statistics that were deleted or changed."""
    _set_spread(hass, entry, spread)
    await _setup(hass, entry)
    await _finish(hass, freezer)
    percent = await means(hass, COMPARED)
    recorder = get_instance(hass)
    if damage == "cleared":
        recorder.async_clear_statistics([HEATING, COMPARED])
    else:
        recorder.async_adjust_statistics(
            HEATING, datetime(2025, 5, 1, tzinfo=UTC), 1234, "kWh"
        )
        recorder.async_adjust_statistics(
            HEATING, datetime(2026, 2, 1, tzinfo=UTC), -5000, "kWh"
        )
    await async_wait_recording_done(hass)
    expected = _expected(portal, ("HZ01", True))
    assert _without_zeros(await monthly(hass, HEATING)) != expected

    await hass.services.async_call(
        "button",
        "press",
        {"entity_id": "button.brudirekt_rebuild_history"},
        blocking=True,
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    freezer.move_to(datetime(2026, 12, 5, 13, 0, 30, tzinfo=UTC))
    await _finish(hass, freezer)
    assert _without_zeros(await monthly(hass, HEATING)) == expected
    after = await means(hass, COMPARED)
    assert {key: value for key, value in percent.items() if key < "2026-12"} == {
        key: value for key, value in after.items() if key < "2026-12"
    }
