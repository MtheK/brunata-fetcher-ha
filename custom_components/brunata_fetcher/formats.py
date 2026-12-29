"""Values in dialogs and notifications, written like Home Assistant shows them.

The sensors have the exact values of the portal. Home Assistant only rounds them
for the display, with the same number of decimals as here.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import State
from homeassistant.util import dt as dt_util

from .names import supported_language
from .sensor_units import unit_precision

NO_VALUE = "–"
_GERMAN_SEPARATORS = str.maketrans(",.", ".,")


def format_value(language: str, value: float, unit: str) -> str:
    """Return a value with its unit.

    Halves are rounded up like in the frontend, f"{436.5:.0f}" would be 436.
    """
    step = Decimal(1).scaleb(-unit_precision(unit))
    number = f"{Decimal(str(value)).quantize(step, ROUND_HALF_UP):,}"
    if supported_language(language) == "de":
        number = number.translate(_GERMAN_SEPARATORS)
    return f"{number} {unit}"


def format_date(language: str, day: date) -> str:
    """Return a date."""
    return f"{day:%d.%m.%Y}" if supported_language(language) == "de" else f"{day}"


def format_period(language: str, start: date, end: date | None) -> str:
    """Return a billing period, without an end if it is still running."""
    if end:
        return f"{format_date(language, start)} – {format_date(language, end)}"
    since = "Ab" if supported_language(language) == "de" else "From"
    return f"{since} {format_date(language, start)}"


def format_state(language: str, state: State | None) -> str:
    """Return the state of an entity from another integration."""
    if state is None or state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE):
        return NO_VALUE
    if unit := state.attributes.get(ATTR_UNIT_OF_MEASUREMENT):
        try:
            return format_value(language, float(state.state), unit)
        except ValueError, ArithmeticError:  # no number, infinite
            return state.state
    if moment := dt_util.parse_datetime(state.state):
        moment = dt_util.as_local(moment)
        return f"{format_date(language, moment.date())} {moment:%H:%M}"
    return state.state
