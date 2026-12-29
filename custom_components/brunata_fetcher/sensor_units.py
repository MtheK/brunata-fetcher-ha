"""Translate the units of the portal."""

from __future__ import annotations

from collections.abc import Mapping

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import PERCENTAGE, UnitOfEnergy, UnitOfVolume

from .api import Meter, RoomValue
from .models import UnitData

_UNITS: dict[str, tuple[str, SensorDeviceClass, int]] = {
    "KWH": (UnitOfEnergy.KILO_WATT_HOUR, SensorDeviceClass.ENERGY, 0),
    "MWH": (UnitOfEnergy.MEGA_WATT_HOUR, SensorDeviceClass.ENERGY, 3),
    "MTQ": (UnitOfVolume.CUBIC_METERS, SensorDeviceClass.WATER, 2),
}


def unit_of_measurement(code: str, label: str) -> str:
    """Return the unit. Unknown units, e.g. of heat cost allocators, stay as is."""
    return _UNITS[code][0] if code in _UNITS else label


def device_class(code: str) -> SensorDeviceClass | None:
    """Return the device class."""
    return _UNITS[code][1] if code in _UNITS else None


def precision(code: str) -> int:
    """Return the suggested number of decimals."""
    return _UNITS[code][2] if code in _UNITS else 1


def unit_precision(unit: str) -> int:
    """Return the same for a unit of measurement."""
    if unit == PERCENTAGE:
        return 0
    return next((digits for name, _, digits in _UNITS.values() if name == unit), 1)


def room_energy_key(
    room: RoomValue, unit: UnitData, *, adjusted: bool = False
) -> str | None:
    """Return the meter whose value is distributed to the rooms.

    The portal has rooms only in units of the heat cost allocators. Without a
    meter in kWh or without a share these units are used instead.
    """
    key = Meter(room.cost_type, True, adjusted).key
    meter = unit.meters.get(key)
    if room.share is None or not meter or meter.unit_code != "KWH":
        return None
    return None if room.unit_code == "KWH" and not adjusted else key


def water_meters(available: Mapping[str, str]) -> tuple[str, str] | None:
    """Return the meters of cold and hot water in m³, if there is one of each.

    The portal adds the hot water to the cold water. With more meters it is not
    known which ones belong together.
    """
    in_m3 = [key for key, unit in available.items() if unit == _UNITS["MTQ"][0]]
    cold = [key for key in in_m3 if Meter.from_key(key).cost_type.startswith("KW")]
    hot = [key for key in in_m3 if Meter.from_key(key).cost_type.startswith("WW")]
    return (cold[0], hot[0]) if len(cold) == len(hot) == 1 else None
