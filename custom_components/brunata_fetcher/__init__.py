"""Brunata Nutzerportal (BRUdirekt): consumption data without a browser."""

from __future__ import annotations

from datetime import datetime

import aiohttp
from homeassistant.components.energy import async_get_manager
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.typing import ConfigType
from homeassistant.setup import async_when_setup

from .api import BrunataClient
from .const import (
    CONF_BASE_URL,
    CONF_SAP_CLIENT,
    CONF_TAKE_OVER,
    CONF_TOOK_OVER,
    CONF_UNITS,
    DOMAIN,
    ISSUE_ADDON_ACTIVE,
    ISSUE_STATISTICS_EXIST,
    ISSUE_UPDATE_FAILING,
)
from .coordinator import BrunataConfigEntry, BrunataCoordinator, storage
from .history import HistoryWriter
from .language import async_chosen_texts
from .sensor import create_sensors
from .takeover import (
    async_check_addon,
    async_take_over,
    async_watch_addon,
    room_slug,
)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [Platform.BUTTON, Platform.SENSOR]
# Home Assistant saves the entry after a second, but new entities up to three
# minutes later.
_TAKEOVER_SAVED_SECONDS = 300


def create_client(hass: HomeAssistant, base_url: str, sap_client: str) -> BrunataClient:
    """Create a client with cookies of its own."""
    session = async_create_clientsession(hass, cookie_jar=aiohttp.CookieJar())
    return BrunataClient(session, base_url, sap_client)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Follow the prices in the Energy dashboard.

    Its manager cannot remove a listener, so there is one for all accounts.
    """

    async def _changed() -> None:
        entry: BrunataConfigEntry
        for entry in hass.config_entries.async_loaded_entries(DOMAIN):
            entry.runtime_data.history.async_energy_changed()

    async def _listen(hass: HomeAssistant, _component: str) -> None:
        (await async_get_manager(hass)).async_listen_updates(_changed)

    # The consumption does not need the dashboard, so a problem there must not stop it.
    async_when_setup(hass, "energy", _listen)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: BrunataConfigEntry) -> bool:
    """Set up an account."""
    coordinator = BrunataCoordinator(
        hass,
        entry,
        create_client(hass, entry.data[CONF_BASE_URL], entry.data[CONF_SAP_CLIENT]),
    )
    coordinator.texts = await async_chosen_texts(hass, entry.options)
    if not await coordinator.async_restore():
        await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    areas: dict[str, str] = {}
    if entry.data.get(CONF_TAKE_OVER):
        unit_id = entry.options[CONF_UNITS][0]
        unit = coordinator.data.units.get(unit_id)
        areas = await async_take_over(
            hass,
            entry,
            unit_id,
            {str(entity.unique_id) for entity in create_sensors(coordinator)},
            {room_slug(room.name): room.key for room in unit.rooms} if unit else {},
        )
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_TOOK_OVER: True}
        )
        _finish_takeover_later(hass, entry)
    if entry.data.get(CONF_TOOK_OVER):
        async_watch_addon(hass, entry)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _arrange_devices(hass, entry, areas)
    coordinator.history = HistoryWriter(hass, entry)
    coordinator.history.async_start()
    return True


def _finish_takeover_later(hass: HomeAssistant, entry: BrunataConfigEntry) -> None:
    """Repeat the takeover after a restart until its result is saved.

    After a crash the entities of the add-on are back, and the new ones would get
    other entity ids.
    """

    @callback
    def _finish(_now: datetime) -> None:
        hass.config_entries.async_update_entry(
            entry, data={k: v for k, v in entry.data.items() if k != CONF_TAKE_OVER}
        )
        async_check_addon(hass, entry)

    entry.async_on_unload(async_call_later(hass, _TAKEOVER_SAVED_SECONDS, _finish))


def _arrange_devices(
    hass: HomeAssistant, entry: BrunataConfigEntry, areas: dict[str, str]
) -> None:
    """Set the areas of rooms and remove devices that are no longer selected.

    ``areas`` maps identifiers to the areas taken over from an add-on.
    """
    registry = dr.async_get(hass)
    devices = {
        identifier: device
        for device in dr.async_entries_for_config_entry(registry, entry.entry_id)
        for domain, identifier in device.identifiers
        if domain == DOMAIN
    }
    for identifier, device in devices.items():
        if identifier in entry.options[CONF_UNITS]:
            continue
        if er.async_entries_for_device(
            er.async_get(hass), device.id, include_disabled_entities=True
        ):
            if area_id := areas.get(identifier):
                registry.async_update_device(device.id, area_id=area_id)
        else:
            registry.async_remove_device(device.id)


async def async_unload_entry(hass: HomeAssistant, entry: BrunataConfigEntry) -> bool:
    """Unload an account."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: BrunataConfigEntry) -> None:
    """Delete everything that belongs to the account."""
    await storage(hass, entry.entry_id).async_remove()
    for issue in (ISSUE_ADDON_ACTIVE, ISSUE_STATISTICS_EXIST, ISSUE_UPDATE_FAILING):
        ir.async_delete_issue(hass, DOMAIN, f"{issue}_{entry.entry_id}")
