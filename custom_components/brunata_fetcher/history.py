"""Keep the statistics of the consumption sensors up to date."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import date, datetime
import logging
from math import isfinite
from typing import Any

from homeassistant.components.energy import async_get_manager
from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT, UnitOfEnergy, UnitOfVolume
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.event import async_call_later
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import EnergyConverter, VolumeConverter
from homeassistant.util.unit_system import METRIC_SYSTEM

from .api import Meter
from .const import (
    CONF_COST_HISTORY,
    CONF_IMPORT_HISTORY,
    CONF_PRICE_UNITS,
    CONF_PRICES,
    CONF_REWRITE_STATISTICS,
    CONF_SPREAD_MONTHS,
    CONF_TOOK_OVER,
    COST_MISSING,
    COST_OFF,
    COST_RECALCULATE,
    DOMAIN,
    ISSUE_STATISTICS_EXIST,
    WITHOUT_HOT_WATER,
)
from .coordinator import BrunataConfigEntry
from .models import BrunataData, PeriodHistory, UnitData
from .selection import selected_meters
from .sensor_units import room_energy_key, unit_of_measurement, water_meters
from .statistics import (
    BOOKED,
    Booked,
    Mark,
    Point,
    Result,
    Tariff,
    async_add_costs,
    async_write_history,
    async_write_measurements,
    build_points,
    build_tariffs,
    measurement_signature,
    price_points,
    signature,
)

_LOGGER = logging.getLogger(__name__)
# The recorder compiles short-term statistics every five minutes. Until then the
# operating system has also saved what the recorder has written.
_RETRY_SECONDS = 330
_MAX_TRIES = 24
# Sources are saved one by one, and their cost sensors are created afterwards.
_ENERGY_SETTLED_SECONDS = 10
# Energy's source types before Home Assistant 2027.1 -> resource
_LEGACY_SOURCES = {"grid": "electricity", "gas": "gas", "water": "water"}
_RESOURCES = ("electricity", "gas", "water", "heat")


@dataclass(frozen=True, slots=True)
class _Consumption:
    """History of a sensor that counts."""

    unique_id: str
    unit: str
    history: list[PeriodHistory]


@dataclass(frozen=True, slots=True)
class _Measurement:
    """History of a sensor that measures."""

    unique_id: str
    values: dict[date, float]


@dataclass(frozen=True, slots=True)
class _Cost:
    """Energy's generated cost sensor and fixed tariff."""

    entity_id: str
    resource: str
    price: float

    def priced_unit(self, hass: HomeAssistant, meter: str, unit: str) -> str:
        """Return the unit that has this price, which is Energy's default unit."""
        if self.resource in ("electricity", "heat"):
            return UnitOfEnergy.KILO_WATT_HOUR
        if self.resource == "water":
            return (
                UnitOfVolume.CUBIC_METERS
                if hass.config.units is METRIC_SYSTEM
                else UnitOfVolume.GALLONS
            )
        # Gas is priced per displayed meter unit.
        return _displayed_unit(hass, meter, unit)

    def entered_unit(self, hass: HomeAssistant, meter: str, unit: str) -> str:
        """Return the unit of entered prices that were stored without one.

        Heat did not exist then, so the source was gas.
        """
        if self.resource == "heat":
            return _displayed_unit(hass, meter, unit)
        return self.priced_unit(hass, meter, unit)


@dataclass(frozen=True, slots=True)
class PricedSensor:
    """A sensor with a static price in the Energy dashboard."""

    unique_id: str
    entity_id: str
    unit_id: str
    # What the price is for
    unit: str
    periods: list[PeriodHistory]
    # First day of a billing period -> entered price
    prices: dict[str, float]


def history_enabled(hass: HomeAssistant, options: Mapping[str, Any]) -> bool:
    """Return if the history is written to the statistics."""
    return options[CONF_IMPORT_HISTORY] and "recorder" in hass.config.components


def _displayed_unit(hass: HomeAssistant, meter: str, unit: str) -> str:
    """Return the unit that the user sees, or the one of the portal."""
    state = hass.states.get(meter)
    displayed = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) if state else None
    return displayed or unit


def _convert_price(price: float, old: str, new: str) -> float:
    """Return a price per old unit as price per new unit."""
    if old == new:
        return price
    converter = (
        EnergyConverter if new in EnergyConverter.VALID_UNITS else VolumeConverter
    )
    return converter.convert(price, new, old)


def _energy_meters(
    preferences: Mapping[str, Any],
) -> Iterator[tuple[str, Mapping[str, Any]]]:
    """Return the resource and the settings of each meter in Energy.

    Home Assistant 2027.1 has changed the format.
    """
    if "sources" in preferences:
        for source in preferences["sources"]:
            if source["type"] == "meter" and source["resource"] in _RESOURCES:
                yield source["resource"], source
        return
    for source in preferences["energy_sources"]:
        if resource := _LEGACY_SOURCES.get(source["type"]):
            yield resource, source


async def _async_costs(hass: HomeAssistant) -> dict[str, _Cost]:
    """Look up actual generated entity IDs, including renamed sensors."""
    sensors = hass.data.get("energy", {}).get("cost_sensors", {})
    if not sensors or not (preferences := (await async_get_manager(hass)).data):
        return {}
    costs = {}
    for resource, source in _energy_meters(preferences):
        meter = source.get("stat_energy_from")
        price = source.get("number_energy_price")
        if (
            meter is not None
            and meter in sensors
            and price is not None
            and isfinite(price)
            and source.get("stat_cost") is None
            and source.get("entity_energy_price") is None
        ):
            costs[meter] = _Cost(sensors[meter], resource, price)
    return costs


class HistoryWriter:
    """Write new months after the recorder has seen the new state."""

    def __init__(self, hass: HomeAssistant, entry: BrunataConfigEntry) -> None:
        """Initialize the writer."""
        self._hass = hass
        self._entry = entry
        self._coordinator = entry.runtime_data
        self._cancel_retry: CALLBACK_TYPE | None = None
        self._tries = 0
        self._running = False
        self._again = False
        self._active = False
        self._energy_changed = Debouncer(
            hass,
            _LOGGER,
            cooldown=_ENERGY_SETTLED_SECONDS,
            immediate=False,
            function=self.async_check,
        )
        self.results: dict[str, str] = {}

    @callback
    def async_start(self) -> None:
        """Start listening for new data."""
        if not history_enabled(self._hass, self._entry.options):
            return
        self._active = True
        self._entry.async_on_unload(
            self._coordinator.async_add_listener(self._async_updated)
        )
        self._entry.async_on_unload(self._async_cancel_retry)
        self._entry.async_on_unload(self._energy_changed.async_shutdown)
        self._async_updated()

    @callback
    def async_check(self) -> None:
        """Compare the statistics again, e.g. with other prices.

        That needs no new data from the portal.
        """
        if self._active and not self._hass.is_stopping:
            self._tries = 0
            self._async_schedule()

    @callback
    def async_energy_changed(self) -> None:
        """Handle other settings of the Energy dashboard."""
        if self._active:
            self._energy_changed.async_schedule_call()

    async def async_priced_sensors(self) -> list[PricedSensor]:
        """Return the sensors for which prices can be entered."""
        costs = await _async_costs(self._hass)
        registry = er.async_get(self._hass)
        sensors = []
        for unit in self._coordinator.data.units.values():
            for series in self._series(unit):
                entity_id = registry.async_get_entity_id(
                    "sensor", DOMAIN, series.unique_id
                )
                if (
                    not isinstance(series, _Consumption)
                    or entity_id not in costs
                    or not (periods := [item for item in series.history if item.months])
                ):
                    continue
                cost = costs[entity_id]
                priced = cost.priced_unit(self._hass, entity_id, series.unit)
                try:
                    prices = self._entered_prices(cost, entity_id, series, priced)
                except HomeAssistantError:
                    # Entered for another kind of source, e.g. per kWh and now per m³
                    continue
                sensors.append(
                    PricedSensor(
                        series.unique_id,
                        entity_id,
                        unit.unit_id,
                        priced,
                        periods,
                        prices,
                    )
                )
        return sensors

    @callback
    def _async_cancel_retry(self) -> None:
        """Cancel a planned retry."""
        if self._cancel_retry:
            self._cancel_retry()
            self._cancel_retry = None

    @callback
    def _async_updated(self) -> None:
        """Handle new data."""
        if self._hass.is_stopping:
            # The update was cancelled, and the recorder closes its database.
            return
        self._tries = 0
        self._async_schedule()
        self._coordinator.async_start_details()

    @callback
    def _async_schedule(self, _now: datetime | None = None) -> None:
        """Run in the background."""
        self._async_cancel_retry()
        self._entry.async_create_background_task(
            self._hass, self.async_run(), f"{DOMAIN} statistics"
        )

    async def async_run(self) -> None:
        """Write the history of all sensors that have changed."""
        if self._running:
            self._again = True
            return
        self._running = True
        try:
            while True:
                self._again = False
                pending = await self._async_write_all()
                if not self._again:
                    break
        finally:
            self._running = False
        if not pending:
            return
        self._tries += 1
        if self._tries < _MAX_TRIES:
            self._cancel_retry = async_call_later(
                self._hass, _RETRY_SECONDS, self._async_schedule
            )
        else:
            _LOGGER.info(
                "The recorder has no statistics for some sensors, "
                "their history was not added"
            )

    def _series(self, unit: UnitData) -> Iterator[_Consumption | _Measurement]:
        """Return the history of everything that may be a sensor."""
        water = water_meters(unit.available)
        without_hot_water = unit.without_hot_water(*water) if water else None
        for key, meter in unit.meters.items():
            yield _Consumption(
                f"{unit.unit_id}_{key}",
                unit_of_measurement(meter.unit_code, meter.unit_label),
                meter.history,
            )
            if water and without_hot_water and key == water[0]:
                yield _Consumption(
                    f"{unit.unit_id}_{key}_{WITHOUT_HOT_WATER}",
                    UnitOfVolume.CUBIC_METERS,
                    without_hot_water.history,
                )
        for room in unit.rooms:
            for adjusted in (False, True):
                if energy := room_energy_key(room, unit, adjusted=adjusted):
                    yield _Consumption(
                        f"{unit.unit_id}_{room.key}{'_adjusted' if adjusted else '_kwh'}",
                        unit_of_measurement("KWH", "kWh"),
                        unit.room_history(room, energy),
                    )
        # Later values are recorded by Home Assistant.
        created = dt_util.as_local(self._entry.created_at).date()
        for key in selected_meters(self._entry.options):
            if Meter.from_key(key).weather_adjusted:
                continue
            for suffix, values in (
                ("property_percent", unit.comparison_history(key)),
                ("property_percent_month", unit.month_comparison_history(key)),
            ):
                yield _Measurement(
                    f"{unit.unit_id}_{key}_{suffix}",
                    {day: value for day, value in values.items() if day < created},
                )

    async def _async_write_all(self) -> bool:
        """Write all sensors. Return True if something has to wait."""
        data = self._coordinator.data
        changed = False
        kept: list[str] = []
        registry = er.async_get(self._hass)
        mode = self._entry.options.get(CONF_COST_HISTORY, COST_OFF)
        costs = (
            await _async_costs(self._hass)
            if mode in (COST_MISSING, COST_RECALCULATE)
            else {}
        )
        if mode != COST_MISSING:
            # Switched on again, it starts with what is booked then.
            for key in [key for key in data.statistics if key.endswith(BOOKED)]:
                del data.statistics[key]
                changed = True
        self.results = {}
        for unit in data.units.values():
            for series in self._series(unit):
                entity_id = registry.async_get_entity_id(
                    "sensor", DOMAIN, series.unique_id
                )
                if not entity_id:
                    continue
                before = data.statistics.get(series.unique_id)
                result: Result | None
                if isinstance(series, _Consumption):
                    points = build_points(
                        series.history,
                        dt_util.get_default_time_zone(),
                        spread=self._entry.options.get(CONF_SPREAD_MONTHS, False),
                    )
                    result = await self._async_write_consumption(
                        data, entity_id, series.unique_id, series.unit, points
                    )
                    if result is Result.KEPT:
                        kept.append(entity_id)
                    elif result in (Result.DONE, Result.WRITTEN) and entity_id in costs:
                        cost = costs[entity_id]
                        key = f"{series.unique_id}_cost"
                        marks = dict(data.statistics)
                        self.results[key] = await self._async_write_cost(
                            data, key, cost, entity_id, series, points
                        )
                        changed |= data.statistics != marks
                else:
                    result = await self._async_write_measurement(
                        data, entity_id, series
                    )
                if result:
                    self.results[series.unique_id] = result
                changed |= data.statistics.get(series.unique_id) != before
        if changed and self._coordinator.data is data:
            await self._coordinator.async_save()
        self._async_report_kept(kept)
        return bool({Result.PENDING, Result.WRITTEN} & set(self.results.values()))

    async def _async_write_cost(
        self,
        data: BrunataData,
        key: str,
        cost: _Cost,
        meter: str,
        series: _Consumption,
        points: list[Point],
    ) -> Result:
        """Price the same monthly or daily increments as the meter."""
        try:
            rate = _convert_price(
                cost.price,
                cost.priced_unit(self._hass, meter, series.unit),
                series.unit,
            )
            tariffs = self._tariffs(cost, meter, series)
        except HomeAssistantError, ValueError:
            return Result.INCOMPATIBLE
        if self._entry.options[CONF_COST_HISTORY] == COST_MISSING:
            booked = f"{key}{BOOKED}"
            result, done = await async_add_costs(
                self._hass,
                cost.entity_id,
                meter,
                series.unit,
                rate,
                points,
                tariffs,
                self._entry.created_at,
                Booked.from_mark(data.statistics.get(booked)),
            )
            if done:
                data.statistics[booked] = done.as_mark()
            return result
        return await self._async_write_consumption(
            data,
            cost.entity_id,
            key,
            self._hass.config.currency,
            price_points(points, tariffs, rate),
            cost=True,
        )

    def _tariffs(self, cost: _Cost, meter: str, series: _Consumption) -> list[Tariff]:
        """Return the entered prices of a sensor per portal unit."""
        prices = self._entered_prices(cost, meter, series, series.unit)
        return build_tariffs(
            series.history,
            dt_util.get_default_time_zone(),
            {date.fromisoformat(start): price for start, price in prices.items()},
        )

    def _entered_prices(
        self, cost: _Cost, meter: str, series: _Consumption, unit: str
    ) -> dict[str, float]:
        """Return the entered prices of a sensor per unit.

        They keep the unit they were entered for, even if the unit of the meter or the
        kind of source changes in the Energy dashboard.
        """
        options = self._entry.options
        entered = options.get(CONF_PRICE_UNITS, {}).get(
            series.unique_id
        ) or cost.entered_unit(self._hass, meter, series.unit)
        return {
            start: _convert_price(price, entered, unit)
            for start, price in options.get(CONF_PRICES, {})
            .get(series.unique_id, {})
            .items()
        }

    async def _async_write_consumption(
        self,
        data: BrunataData,
        entity_id: str,
        key: str,
        unit: str,
        points: list[Point],
        *,
        cost: bool = False,
    ) -> Result:
        """Write the history of a sensor that counts."""
        rewrite = self._entry.options[CONF_REWRITE_STATISTICS]
        mark = signature(f"{entity_id}:{unit}" if cost else entity_id, points)
        known = data.statistics.get(key)
        if known == mark:
            return Result.DONE
        if known == Mark.KEPT and not rewrite:
            return Result.KEPT
        result = await async_write_history(
            self._hass,
            entity_id,
            unit,
            points,
            self._entry.created_at,
            cost=cost,
            # Statistics that were written before may always be corrected.
            rewrite=rewrite or cost or known not in (None, Mark.KEPT),
        )
        if result is Result.DONE:
            data.statistics[key] = mark
        elif result is Result.WRITTEN:
            data.statistics[key] = Mark.OUTDATED
        elif result is Result.KEPT:
            data.statistics[key] = Mark.KEPT
        return result

    async def _async_write_measurement(
        self, data: BrunataData, entity_id: str, series: _Measurement
    ) -> Result | None:
        """Write the history of a sensor that measures."""
        if not series.values:
            return None
        mark = measurement_signature(entity_id, series.values)
        if data.statistics.get(series.unique_id) == mark:
            return Result.DONE
        result = await async_write_measurements(
            self._hass, entity_id, series.values, dt_util.get_default_time_zone()
        )
        if result is Result.DONE:
            data.statistics[series.unique_id] = mark
        return result

    @callback
    def _async_report_kept(self, entity_ids: list[str]) -> None:
        """Tell the user why the history is missing."""
        issue_id = f"{ISSUE_STATISTICS_EXIST}_{self._entry.entry_id}"
        # With a takeover the user was already asked.
        if not entity_ids or self._entry.data.get(CONF_TOOK_OVER):
            ir.async_delete_issue(self._hass, DOMAIN, issue_id)
            return
        ir.async_create_issue(
            self._hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_STATISTICS_EXIST,
            translation_placeholders={"entities": ", ".join(entity_ids)},
        )
