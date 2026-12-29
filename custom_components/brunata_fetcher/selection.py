"""What the options select."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .api import Meter
from .const import CONF_EXTRAS, CONF_LIGHT, CONF_METERS, WITHOUT_HOT_WATER
from .sensor_units import water_meters


def is_light(options: Mapping[str, Any]) -> bool:
    """Return if there is only one device per flat, with measured values."""
    return bool(options.get(CONF_LIGHT, False))


def selected_consumption(options: Mapping[str, Any]) -> list[str]:
    """Return the consumption sensors. The light mode has no weather adjusted ones."""
    meters: list[str] = options[CONF_METERS]
    if is_light(options):
        return [key for key in meters if not Meter.from_key(key).weather_adjusted]
    return meters


def selected_meters(options: Mapping[str, Any]) -> list[str]:
    """Return the same without the one that is calculated from two meters."""
    return [
        key
        for key in selected_consumption(options)
        if not key.endswith(WITHOUT_HOT_WATER)
    ]


def separated_water(
    options: Mapping[str, Any], available: Mapping[str, str]
) -> tuple[str, str] | None:
    """Return the meters of cold and hot water, if their difference is selected."""
    if not (water := water_meters(available)):
        return None
    return water if f"{water[0]}_{WITHOUT_HOT_WATER}" in options[CONF_METERS] else None


def selected_extras(options: Mapping[str, Any]) -> list[str]:
    """Return the additional sensors. The light mode only remembers them."""
    extras: list[str] = options[CONF_EXTRAS]
    return [] if is_light(options) else extras
