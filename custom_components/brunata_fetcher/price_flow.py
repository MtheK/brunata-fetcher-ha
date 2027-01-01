"""Enter the prices of earlier billing periods."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Any

from homeassistant.config_entries import (
    ConfigEntryState,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.const import UnitOfVolume
from homeassistant.data_entry_flow import section
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
)
import voluptuous as vol

from .const import (
    CONF_COST_HISTORY,
    CONF_IMPORT_HISTORY,
    CONF_PRICE_UNITS,
    CONF_PRICES,
    CONF_UNITS,
    COST_OFF,
    WITHOUT_HOT_WATER,
)
from .coordinator import BrunataConfigEntry
from .formats import format_period
from .history import PricedSensor
from .language import async_dialog_language, async_water_note
from .names import flat_name, meter_label
from .sensor_units import water_meters


class BrunataPriceFlow(ConfigSubentryFlow):
    """Ask for one price per meter and billing period.

    Home Assistant only offers a button on the page of the integration for subentries.
    None is created, the prices belong to the options.
    """

    def __init__(self) -> None:
        """Initialize the flow."""
        # Section and field -> sensor and first day of the billing period
        self._fields: dict[tuple[str, str], tuple[str, str]] = {}
        self._sensors: dict[str, PricedSensor] = {}

    async def async_step_user(
        self, user_input: dict[str, dict[str, float]] | None = None
    ) -> SubentryFlowResult:
        """Show the prices of all billing periods."""
        entry: BrunataConfigEntry = self._get_entry()
        if entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="not_loaded")
        if (
            not entry.options[CONF_IMPORT_HISTORY]
            or entry.options.get(CONF_COST_HISTORY, COST_OFF) == COST_OFF
        ):
            return self.async_abort(reason="costs_off")
        if user_input is not None:
            self._save(entry, user_input)
            return self.async_abort(reason="saved")
        sensors = await entry.runtime_data.history.async_priced_sensors()
        if not sensors:
            return self.async_abort(reason="no_static_price")
        self._sensors = {sensor.unique_id: sensor for sensor in sensors}
        language = await async_dialog_language(self.hass)
        return self.async_show_form(
            step_id="user",
            data_schema=self._schema(entry, sensors, language),
            description_placeholders={
                "water_note": await async_water_note(
                    self.hass, language, needed=self._counted_twice(entry, sensors)
                )
            },
        )

    def _counted_twice(
        self, entry: BrunataConfigEntry, sensors: list[PricedSensor]
    ) -> bool:
        """Return if a flat has prices for all water and for a part of it."""
        priced = {sensor.unique_id for sensor in sensors}
        for unit in entry.runtime_data.data.units.values():
            if water := water_meters(unit.available):
                cold, hot = (f"{unit.unit_id}_{key}" for key in water)
                parts = {hot, f"{cold}_{WITHOUT_HOT_WATER}"}
                if cold in priced and parts & priced:
                    return True
        return False

    def _schema(
        self, entry: BrunataConfigEntry, sensors: list[PricedSensor], language: str
    ) -> vol.Schema:
        """Return a group for each billing period, the newest one first.

        The frontend shows names without a translation as they are.
        """
        groups: dict[Any, section] = {}
        for unit_id in entry.options[CONF_UNITS]:
            periods: dict[date, list[tuple[PricedSensor, date]]] = defaultdict(list)
            for sensor in sensors:
                if sensor.unit_id == unit_id:
                    for period in sensor.periods:
                        periods[period.start].append((sensor, period.end))
            for start in sorted(periods, reverse=True):
                # The newest one goes on.
                newest = start == max(periods)
                end = None if newest else max(end for _, end in periods[start])
                title = format_period(language, start, end)
                if len(entry.options[CONF_UNITS]) > 1:
                    title = f"{flat_name(entry.options, unit_id)}: {title}"
                fields: dict[Any, NumberSelector] = {}
                for sensor, _ in periods[start]:
                    label = self._label(entry, sensor, language)
                    known = sensor.prices.get(start.isoformat())
                    if known is not None:
                        # Without the rounding error of another unit
                        known = round(known, 10)
                    field = vol.Optional(label, description={"suggested_value": known})
                    fields[field] = self._selector(sensor)
                    self._fields[title, label] = sensor.unique_id, start.isoformat()
                groups[vol.Required(title)] = section(
                    vol.Schema(fields), {"collapsed": False}
                )
        return vol.Schema(groups)

    def _label(
        self, entry: BrunataConfigEntry, sensor: PricedSensor, language: str
    ) -> str:
        """Return the name of a meter like in the other dialogs, or of a room."""
        key = sensor.unique_id.removeprefix(f"{sensor.unit_id}_")
        meters = entry.runtime_data.data.units[sensor.unit_id].meters
        if meter := meters.get(key):
            return meter_label(language, key, meter.unit_label)
        if key.endswith(WITHOUT_HOT_WATER):
            return meter_label(language, key, UnitOfVolume.CUBIC_METERS)
        state = self.hass.states.get(sensor.entity_id)
        return state.name if state else sensor.entity_id

    def _selector(self, sensor: PricedSensor) -> NumberSelector:
        """Return the field for a price, with the unit of the Energy dashboard."""
        return NumberSelector(
            NumberSelectorConfig(
                min=0,
                step="any",
                mode=NumberSelectorMode.BOX,
                unit_of_measurement=f"{self.hass.config.currency}/{sensor.unit}",
            )
        )

    def _save(
        self, entry: BrunataConfigEntry, user_input: dict[str, dict[str, float]]
    ) -> None:
        """Store the prices and calculate the costs again.

        Prices of sensors that were not in the form are kept.
        """
        prices: dict[str, dict[str, float]] = {
            unique_id: dict(known)
            for unique_id, known in entry.options.get(CONF_PRICES, {}).items()
        }
        units = dict(entry.options.get(CONF_PRICE_UNITS, {}))
        for unique_id, sensor in self._sensors.items():
            prices[unique_id] = dict(sensor.prices)
            units[unique_id] = sensor.unit
        for (title, label), (unique_id, start) in self._fields.items():
            known = prices[unique_id]
            known.pop(start, None)
            if (price := user_input.get(title, {}).get(label)) is not None:
                known[start] = price
        self.hass.config_entries.async_update_entry(
            entry,
            options={
                **entry.options,
                CONF_PRICES: {key: known for key, known in prices.items() if known},
                CONF_PRICE_UNITS: {
                    key: unit for key, unit in units.items() if prices.get(key)
                },
            },
        )
        entry.runtime_data.history.async_check()
