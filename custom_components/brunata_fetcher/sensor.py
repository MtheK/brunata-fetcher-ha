"""Sensors of the Brunata Nutzerportal integration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .api import Meter, RoomValue
from .const import (
    CONF_UNITS,
    EXTRA_CURRENT_MONTH,
    EXTRA_LAST_MONTH,
    EXTRA_NATIONAL_AVERAGE,
    EXTRA_PREVIOUS_FORECAST,
    EXTRA_PROPERTY_AVERAGE,
    EXTRA_PROPERTY_PERCENT,
    EXTRA_PROPERTY_PERCENT_MONTH,
    EXTRA_ROOMS,
    EXTRA_ROOMS_ADJUSTED,
    WITHOUT_HOT_WATER,
)
from .coordinator import BrunataConfigEntry, BrunataCoordinator
from .entity import BrunataEntity, meter_device, room_device
from .models import MeterData, UnitData
from .names import meter_names
from .selection import (
    is_light,
    selected_extras,
    selected_meters,
    separated_water,
)
from .sensor_units import (
    device_class,
    precision,
    room_energy_key,
    unit_of_measurement,
)

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class MeterSensorDescription(SensorEntityDescription):
    """Describe a sensor that exists for every meter."""

    extra: str | None = None
    suffix: str = ""
    value_fn: Callable[[MeterData], float | None]


METER_SENSORS = (
    MeterSensorDescription(
        key="consumption",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda meter: meter.value,
    ),
    # No state class: the statistics of the consumption already have each month.
    MeterSensorDescription(
        key="last_month",
        extra=EXTRA_LAST_MONTH,
        suffix="_last_month",
        value_fn=lambda meter: meter.last_month,
    ),
    MeterSensorDescription(
        key="previous_year",
        extra=EXTRA_PREVIOUS_FORECAST,
        suffix="_previous_year",
        value_fn=lambda meter: meter.previous_year,
    ),
    MeterSensorDescription(
        key="forecast",
        extra=EXTRA_PREVIOUS_FORECAST,
        suffix="_forecast",
        value_fn=lambda meter: meter.forecast,
    ),
    # Only an estimate, so it has no state class and no statistics.
    MeterSensorDescription(
        key="current_month",
        extra=EXTRA_CURRENT_MONTH,
        suffix="_current_month",
        value_fn=lambda meter: meter.month_estimate(dt_util.now().date()),
    ),
)


PERCENT_SENSORS = (
    MeterSensorDescription(
        key="property_percent",
        extra=EXTRA_PROPERTY_PERCENT,
        state_class=SensorStateClass.MEASUREMENT,
        suffix="_property_percent",
        value_fn=lambda meter: meter.comparison.percent if meter.comparison else None,
    ),
    MeterSensorDescription(
        key="property_percent_month",
        extra=EXTRA_PROPERTY_PERCENT_MONTH,
        state_class=SensorStateClass.MEASUREMENT,
        suffix="_property_percent_month",
        value_fn=lambda meter: (
            meter.month_comparison.percent if meter.month_comparison else None
        ),
    ),
)


@dataclass(frozen=True, kw_only=True)
class UnitSensorDescription(SensorEntityDescription):
    """Describe a sensor that exists once per flat."""

    value_fn: Callable[[BrunataCoordinator, UnitData], date | datetime | None]


UNIT_SENSORS = (
    UnitSensorDescription(
        key="data_as_of",
        translation_key="data_as_of",
        device_class=SensorDeviceClass.DATE,
        value_fn=lambda _, unit: unit.as_of,
    ),
    UnitSensorDescription(
        key="last_success",
        translation_key="last_success",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda coordinator, _: coordinator.last_success,
    ),
)


def create_sensors(coordinator: BrunataCoordinator) -> list[BrunataEntity]:
    """Create the selected sensors."""
    options = coordinator.config_entry.options
    extras = selected_extras(options)
    entities: list[BrunataEntity] = []
    for unit_id in options[CONF_UNITS]:
        if not (unit := coordinator.data.units.get(unit_id)):
            continue
        entities += [
            UnitSensor(coordinator, unit_id, description)
            for description in UNIT_SENSORS
        ]
        for key in selected_meters(options):
            if key not in unit.available:
                continue
            if Meter.from_key(key).weather_adjusted:
                entities.append(
                    MeterSensor(coordinator, unit_id, key, METER_SENSORS[0])
                )
                continue
            entities += [
                MeterSensor(coordinator, unit_id, key, description)
                for description in METER_SENSORS
                if description.extra is None or description.extra in extras
            ]
            if EXTRA_PROPERTY_AVERAGE in extras:
                entities.append(PropertyAverageSensor(coordinator, unit_id, key))
            if EXTRA_NATIONAL_AVERAGE in extras and _has_national_average(unit, key):
                entities.append(NationalAverageSensor(coordinator, unit_id, key))
            entities += [
                PropertyPercentSensor(coordinator, unit_id, key, description)
                for description in PERCENT_SENSORS
                if description.extra in extras
                and (
                    description.extra != EXTRA_PROPERTY_PERCENT_MONTH
                    or _is_precise(unit, key)
                )
            ]
        if water := separated_water(options, unit.available):
            entities.append(WithoutHotWaterSensor(coordinator, unit_id, *water))
        for room in unit.rooms:
            energy = Meter(room.cost_type, True).key
            if energy in unit.available and energy not in unit.meters:
                # The unit of the sensor is not known until the meter could be read.
                continue
            if EXTRA_ROOMS in extras:
                entities.append(RoomSensor(coordinator, unit_id, room))
            if EXTRA_ROOMS_ADJUSTED in extras and room_energy_key(
                room, unit, adjusted=True
            ):
                entities.append(RoomSensor(coordinator, unit_id, room, adjusted=True))
    for entity in entities:
        entity.use_chosen_language("sensor")
    return entities


def _is_precise(unit: UnitData, key: str) -> bool:
    """Return if single months can be compared with the property."""
    meter = unit.meters.get(key)
    return bool(meter and meter.comparison and meter.comparison.precise)


def _has_national_average(unit: UnitData, key: str) -> bool:
    """Return if there is an average. The portal has none for cold water."""
    meter = unit.meters.get(key)
    return bool(
        meter and meter.comparison and meter.comparison.reference_user is not None
    )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BrunataConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the selected sensors and remove the ones no longer selected."""
    coordinator = entry.runtime_data
    entities = create_sensors(coordinator)
    extras = selected_extras(entry.options)
    wanted = {entity.unique_id for entity in entities}
    registry = er.async_get(hass)
    for known in er.async_entries_for_config_entry(registry, entry.entry_id):
        if known.domain != "sensor" or known.unique_id in wanted:
            continue
        # These may be missing for other reasons than the selection.
        if (
            "_room_" in known.unique_id
            and (
                EXTRA_ROOMS_ADJUSTED
                if known.unique_id.endswith("_adjusted")
                else EXTRA_ROOMS
            )
            in extras
        ):
            continue
        if any(
            known.unique_id.endswith(f"_{extra}") and extra in extras
            for extra in (EXTRA_NATIONAL_AVERAGE, EXTRA_PROPERTY_PERCENT_MONTH)
        ):
            continue
        registry.async_remove(known.entity_id)
    async_add_entities(entities)

    @callback
    def _async_add_new() -> None:
        """Add what the portal did not have before, e.g. a room."""
        new = [
            entity
            for entity in create_sensors(coordinator)
            if entity.unique_id not in wanted
        ]
        if new:
            wanted.update(entity.unique_id for entity in new)
            async_add_entities(new)

    entry.async_on_unload(coordinator.async_add_listener(_async_add_new))


class MeterSensor(BrunataEntity, SensorEntity):
    """A value of a meter."""

    entity_description: MeterSensorDescription

    def __init__(
        self,
        coordinator: BrunataCoordinator,
        unit_id: str,
        key: str,
        description: MeterSensorDescription,
    ) -> None:
        """Initialize the sensor."""
        self._light = is_light(coordinator.config_entry.options)
        super().__init__(
            coordinator,
            unit_id,
            f"{key}{description.suffix}",
            None
            if self._light
            else meter_device(coordinator, unit_id, Meter.from_key(key).cost_type),
        )
        self.entity_description = description
        self._key = key
        self._set_name(description.key)
        self._set_unit()

    def _set_unit(self) -> None:
        """Take the unit from the data. It may be missing at the first fetch."""
        if data := self.meter_data:
            self._attr_native_unit_of_measurement = unit_of_measurement(
                data.unit_code, data.unit_label
            )
            self._attr_device_class = device_class(data.unit_code)
            self._attr_suggested_display_precision = precision(data.unit_code)

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle new data."""
        self._set_unit()
        super()._handle_coordinator_update()

    def _set_name(self, what: str) -> None:
        """Choose the translated name. Usually the device is named after the meter."""
        meter = Meter.from_key(self._key)
        available = self.coordinator.data.units[self._unit_id].available
        unit_label = available[self._key]
        second = not meter.in_kwh and Meter(meter.cost_type, True).key in available
        if meter.weather_adjusted:
            self._attr_translation_key = "adjusted"
        elif what == "consumption":
            kind, suffix = meter_names(meter)
            self._attr_translation_key = f"{kind}_consumption"
            if self._light:
                self._attr_translation_placeholders = {
                    "suffix": suffix,
                    "unit": f" {unit_label}" if second else "",
                }
            else:
                self._attr_name = unit_label if second else None
        else:
            self._attr_translation_key = f"{what}_second_unit" if second else what
            self._attr_translation_placeholders = {"unit": unit_label}

    @property
    def meter_data(self) -> MeterData | None:
        """Return the data of the meter."""
        return unit.meters.get(self._key) if (unit := self.unit_data) else None

    @property
    def available(self) -> bool:
        """Return if there is data for the meter."""
        return self.meter_data is not None

    @property
    def native_value(self) -> float | None:
        """Return the value."""
        return (
            self.entity_description.value_fn(data)
            if (data := self.meter_data)
            else None
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return which month the last month is."""
        if self.entity_description.key != "last_month":
            return None
        data = self.meter_data
        return {"month": f"{data.as_of:%Y-%m}" if data and data.as_of else None}


class _AverageSensor(MeterSensor):
    """An average to compare with, usually per m² or per flat."""

    _description: MeterSensorDescription

    def __init__(self, coordinator: BrunataCoordinator, unit_id: str, key: str) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, unit_id, key, self._description)

    def _set_unit(self) -> None:
        """Take the unit from the comparison."""
        self._attr_suggested_display_precision = 2
        if (data := self.meter_data) and data.comparison:
            self._attr_native_unit_of_measurement = data.comparison.unit_label


class PropertyAverageSensor(_AverageSensor):
    """Average consumption in the property."""

    _description = MeterSensorDescription(
        key="property_average",
        suffix="_property_average",
        value_fn=lambda meter: meter.comparison.average if meter.comparison else None,
    )

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the values to compare with, in the same unit."""
        if not (data := self.meter_data) or not data.comparison:
            return None
        return {
            "own": data.comparison.own,
            "reference_user": data.comparison.reference_user,
        }


class NationalAverageSensor(_AverageSensor):
    """Average consumption in Germany."""

    _description = MeterSensorDescription(
        key="national_average",
        suffix="_national_average",
        value_fn=lambda meter: (
            meter.comparison.reference_user if meter.comparison else None
        ),
    )


class PropertyPercentSensor(MeterSensor):
    """Own consumption compared to the average of the property.

    Calculated here. The portal rounds heating and hot water to whole numbers
    per m², so the result is rough at the beginning of a billing period.
    """

    def _set_unit(self) -> None:
        """Use percent."""
        self._attr_suggested_display_precision = 0
        self._attr_native_unit_of_measurement = PERCENTAGE


class WithoutHotWaterSensor(BrunataEntity, SensorEntity):
    """Cold water without the hot water, which the portal adds to it.

    Calculated here, so the Energy dashboard can show both separately.
    """

    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = unit_of_measurement("MTQ", "")
    _attr_device_class = device_class("MTQ")
    _attr_suggested_display_precision = precision("MTQ")

    def __init__(
        self, coordinator: BrunataCoordinator, unit_id: str, cold: str, hot: str
    ) -> None:
        """Initialize the sensor."""
        light = is_light(coordinator.config_entry.options)
        super().__init__(
            coordinator,
            unit_id,
            f"{cold}_{WITHOUT_HOT_WATER}",
            None
            if light
            else meter_device(coordinator, unit_id, Meter.from_key(cold).cost_type),
        )
        # Usually the device is named after the meter.
        self._attr_translation_key = (
            f"cold_water_{WITHOUT_HOT_WATER}" if light else WITHOUT_HOT_WATER
        )
        self._water = cold, hot

    @property
    def _data(self) -> MeterData | None:
        """Return the difference of both meters."""
        return (
            unit.without_hot_water(*self._water) if (unit := self.unit_data) else None
        )

    @property
    def available(self) -> bool:
        """Return if there is data for both meters."""
        return self._data is not None

    @property
    def native_value(self) -> float | None:
        """Return the value."""
        return data.value if (data := self._data) else None


class RoomSensor(BrunataEntity, SensorEntity):
    """Consumption of a room.

    The portal has rooms only in units of the heat cost allocators. If the
    consumption of the flat is known in kWh, the share of the room is used.
    """

    _attr_state_class = SensorStateClass.TOTAL_INCREASING

    def __init__(
        self,
        coordinator: BrunataCoordinator,
        unit_id: str,
        room: RoomValue,
        *,
        adjusted: bool = False,
    ) -> None:
        """Initialize the sensor."""
        self._room_key = room.key
        unit = coordinator.data.units[unit_id]
        self._energy_key = room_energy_key(room, unit, adjusted=adjusted)
        suffix = "_adjusted" if adjusted else "_kwh" if self._energy_key else ""
        super().__init__(
            coordinator,
            unit_id,
            f"{room.key}{suffix}",
            room_device(coordinator, unit_id, room),
        )
        if adjusted:
            self._attr_translation_key = "room_adjusted"
        else:
            kind, _ = meter_names(Meter(room.cost_type, True))
            self._attr_translation_key = f"{kind}_room"
            self._attr_name = None
        code = "KWH" if self._energy_key else room.unit_code
        self._attr_native_unit_of_measurement = unit_of_measurement(
            code, room.unit_label
        )
        self._attr_device_class = device_class(code)
        self._attr_suggested_display_precision = precision(code)

    @property
    def _value(self) -> RoomValue | None:
        """Return the current data of the room."""
        for room in self.unit_data.rooms if self.unit_data else ():
            if room.key == self._room_key:
                return room
        return None

    @property
    def available(self) -> bool:
        """Return if the portal has data for the room."""
        return self._value is not None

    @property
    def native_value(self) -> float | None:
        """Return the value."""
        if not (room := self._value) or not (unit := self.unit_data):
            return None
        if not self._energy_key:
            return room.value
        return unit.room_value(room, self._energy_key)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the values of the portal."""
        if not (room := self._value):
            return None
        return {
            "share": room.share,
            "portal_value": room.value,
            "portal_unit": room.unit_label,
        }


class UnitSensor(BrunataEntity, SensorEntity):
    """Information about the data of a flat."""

    entity_description: UnitSensorDescription

    def __init__(
        self,
        coordinator: BrunataCoordinator,
        unit_id: str,
        description: UnitSensorDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, unit_id, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> date | datetime | None:
        """Return the value."""
        if not (unit := self.unit_data):
            return None
        return self.entity_description.value_fn(self.coordinator, unit)
