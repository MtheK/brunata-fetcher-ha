"""Readable names of flats and meters."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .api import Meter
from .const import CONF_UNITS, DEVICE_NAME, WITHOUT_HOT_WATER

_KINDS = {"HZ": "heating", "WW": "hot_water", "KW": "cold_water"}
_KIND_NAMES = {
    "de": {
        "heating": "Heizung",
        "hot_water": "Warmwasser",
        "cold_water": "Kaltwasser",
        "other": "Verbrauch",
        "adjusted": "witterungsbereinigt",
        "comparison": "Vergleich mit der Liegenschaft",
        "rooms": "Verbrauch je Raum",
        WITHOUT_HOT_WATER: "Kaltwasser ohne Warmwasser",
        "calculated": "berechnet",
    },
    "en": {
        "heating": "Heating",
        "hot_water": "Hot water",
        "cold_water": "Cold water",
        "other": "Consumption",
        "adjusted": "weather adjusted",
        "comparison": "Comparison with the property",
        "rooms": "Consumption per room",
        WITHOUT_HOT_WATER: "Cold water without hot water",
        "calculated": "calculated",
    },
}


def supported_language(language: str) -> str:
    """Return the language of texts that are not in the translation files."""
    return "de" if language.startswith("de") else "en"


def flat_name(options: Mapping[str, Any], unit_id: str) -> str:
    """Return the name of a flat. Only several flats need a number."""
    if len(options[CONF_UNITS]) > 1:
        return f"{DEVICE_NAME} {unit_id[-3:]}"
    return DEVICE_NAME


def meter_names(meter: Meter) -> tuple[str, str]:
    """Return the kind for the translation key and the suffix of the name."""
    kind = _KINDS.get(meter.cost_type[:2], "other")
    number = meter.cost_type[2:]
    suffix = f" {meter.cost_type}" if kind == "other" else ""
    if kind != "other" and number not in ("", "01"):
        suffix = f" {number.lstrip('0') or number}"
    return kind, suffix


def extra_label(language: str, what: str) -> str:
    """Return a readable name of data that is not a meter."""
    return _KIND_NAMES[supported_language(language)][what]


def meter_label(language: str, key: str, unit_label: str) -> str:
    """Return a readable name of a meter."""
    names = _KIND_NAMES[supported_language(language)]
    if key.endswith(WITHOUT_HOT_WATER):
        return f"{names[WITHOUT_HOT_WATER]} ({unit_label}, {names['calculated']})"
    meter = Meter.from_key(key)
    kind, suffix = meter_names(meter)
    adjusted = f", {names['adjusted']}" if meter.weather_adjusted else ""
    return f"{names[kind]}{suffix} ({unit_label}{adjusted})"
