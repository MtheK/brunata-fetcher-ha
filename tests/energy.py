"""Helper for the settings of the Energy dashboard."""

from __future__ import annotations

from typing import Any

from homeassistant.components.energy import async_get_manager
from homeassistant.const import MAJOR_VERSION, MINOR_VERSION
from homeassistant.core import HomeAssistant

# Home Assistant 2027.1 has changed the format and knows heat.
NEW_FORMAT = (MAJOR_VERSION, MINOR_VERSION) >= (2027, 1)
_LEGACY_TYPES = {"electricity": "grid", "gas": "gas", "water": "water"}


def as_legacy(source: dict[str, Any]) -> dict[str, Any]:
    """Return a source in the format before Home Assistant 2027.1."""
    legacy = {key: value for key, value in source.items() if key != "resource"}
    return {**legacy, "type": _LEGACY_TYPES[source["resource"]]}


async def set_sources(hass: HomeAssistant, *sources: dict[str, Any]) -> None:
    """Save the meters with their resource and price, like the user does."""
    complete = [
        {
            "type": "meter",
            "stat_cost": None,
            "entity_energy_price": None,
            "number_energy_price": None,
            **source,
        }
        for source in sources
    ]
    manager = await async_get_manager(hass)
    await manager.async_update(
        {"sources": complete}
        if NEW_FORMAT
        else {"energy_sources": [as_legacy(source) for source in complete]}
    )
    await hass.async_block_till_done(wait_background_tasks=True)
