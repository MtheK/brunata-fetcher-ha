"""Diagnostics that can be attached to an issue."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant

from .const import (
    CONF_BASE_URL,
    CONF_PRICE_UNITS,
    CONF_PRICES,
    CONF_SAP_CLIENT,
    CONF_TOOK_OVER,
    CONF_UNITS,
)
from .coordinator import BrunataConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: BrunataConfigEntry
) -> dict[str, Any]:
    """Return structure and errors.

    Built from an allow list instead of redacting the raw data, so new fields
    can never leak. Flats are numbered. There are no consumption values.
    """
    basics: dict[str, Any] = {
        "portal": {
            "url": entry.data[CONF_BASE_URL],
            "sap_client": entry.data[CONF_SAP_CLIENT],
        },
        "options": {
            # These contain the numbers of the flats.
            key: len(value)
            if key in (CONF_UNITS, CONF_PRICES, CONF_PRICE_UNITS)
            else value
            for key, value in entry.options.items()
        },
        "took_over_addon": entry.data.get(CONF_TOOK_OVER, False),
        "state": entry.state.value,
        # Contains only the code of the problem, see the exceptions.
        "reason": entry.reason,
    }
    if entry.state is not ConfigEntryState.LOADED:
        return basics
    coordinator = entry.runtime_data
    data = coordinator.data
    numbers = {unit_id: f"unit_{i}" for i, unit_id in enumerate(data.units, 1)}
    return {
        **basics,
        "last_success": data.fetched_at.isoformat(),
        "failures": coordinator.failures,
        "last_error": coordinator.last_error,
        "requests": [asdict(item) for item in coordinator.client.requests],
        "statistics": {
            _anonymous(unique_id, numbers): result
            for unique_id, result in coordinator.history.results.items()
        },
        "units": {
            numbers[unit.unit_id]: {
                "as_of": unit.as_of.isoformat(),
                "available": unit.available,
                "rooms": len(unit.rooms),
                "room_shares": {
                    "months": len(unit.room_shares),
                    "without_data": sum(not item for item in unit.room_shares.values()),
                },
                "comparisons": {
                    key: {
                        "months": len(values),
                        "without_data": sum(value is None for value in values.values()),
                    }
                    for key, values in unit.comparisons.items()
                },
                "meters": {
                    key: {
                        "unit_code": meter.unit_code,
                        "unit_label": meter.unit_label,
                        "has_value": meter.value is not None,
                        "has_previous_year": meter.previous_year is not None,
                        "has_forecast": meter.forecast is not None,
                        "comparison_unit": (
                            meter.comparison.unit_label if meter.comparison else None
                        ),
                        "history": [
                            {
                                "start": period.start.isoformat(),
                                "end": period.end.isoformat(),
                                "months": len(period.months),
                            }
                            for period in meter.history
                        ],
                    }
                    for key, meter in unit.meters.items()
                },
            }
            for unit in data.units.values()
        },
    }


def _anonymous(unique_id: str, numbers: dict[str, str]) -> str:
    """Replace the id of the flat in a unique id."""
    unit_id, _, key = unique_id.partition("_")
    return f"{numbers.get(unit_id, 'unit')}_{key}"
