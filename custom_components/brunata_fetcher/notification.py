"""Tell the user in Home Assistant about new months and meters of the portal."""

from __future__ import annotations

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback

from .api import Meter
from .const import CONF_METERS, CONF_NOTIFY, DOMAIN, WITHOUT_HOT_WATER
from .formats import format_value
from .language import names_language
from .models import BrunataData, UnitData
from .names import flat_name, meter_label, supported_language
from .selection import is_light, selected_consumption, separated_water

_TITLES = {
    "de": "{name}: neue Werte für {month}",
    "en": "{name}: new values for {month}",
}
_MESSAGES = {
    "de": "Verbrauch im letzten Monat:",
    "en": "Consumption in the last month:",
}
_METER_TITLES = {
    "de": "{name}: neuer Zähler im Portal",
    "en": "{name}: new meter in the portal",
}
_METER_MESSAGES = {
    "de": (
        "Das Portal liefert jetzt auch:\n\n{meters}\n\n"
        "Den Sensor dafür kannst du in den Einstellungen der Integration einschalten."
    ),
    "en": (
        "The portal now also has:\n\n{meters}\n\n"
        "You can enable the sensor for it in the settings of the integration."
    ),
}


def _has_new_month(old: UnitData, new: UnitData) -> bool:
    """Return if a meter that was known before has a later month."""
    return any(
        meter.as_of and known.as_of and meter.as_of > known.as_of
        for key, meter in new.meters.items()
        if (known := old.meters.get(key))
    )


@callback
def async_notify_new_months(
    hass: HomeAssistant, entry: ConfigEntry, old: BrunataData, new: BrunataData
) -> None:
    """Create a notification for each flat with a new month.

    A later one replaces the one before. Corrections of earlier months are not
    announced.
    """
    if not entry.options.get(CONF_NOTIFY, False):
        return
    language = supported_language(names_language(hass, entry.options))
    for unit_id, unit in new.units.items():
        before = old.units.get(unit_id)
        if not before or not _has_new_month(before, unit):
            continue
        meters = dict(unit.meters)
        if (water := separated_water(entry.options, unit.available)) and (
            difference := unit.without_hot_water(*water)
        ):
            meters[f"{water[0]}_{WITHOUT_HOT_WATER}"] = difference
        # Meters may be published on different days. The others are added later.
        lines = [
            f"- {meter_label(language, key, meter.unit_label)}: "
            f"**{format_value(language, meter.last_month, meter.unit_label)}**"
            for key in selected_consumption(entry.options)
            if (meter := meters.get(key))
            and meter.as_of == unit.as_of
            and meter.last_month is not None
        ]
        name = flat_name(entry.options, unit_id)
        persistent_notification.async_create(
            hass,
            "\n".join([_MESSAGES[language], "", *lines]),
            _TITLES[language].format(name=name, month=f"{unit.as_of:%m/%Y}"),
            f"{DOMAIN}_{unit_id}",
        )


@callback
def async_notify_new_meters(
    hass: HomeAssistant, entry: ConfigEntry, old: BrunataData, new: BrunataData
) -> None:
    """Create a notification if a flat has a meter that can be selected now."""
    if not entry.options.get(CONF_NOTIFY, False):
        return
    language = supported_language(names_language(hass, entry.options))
    for unit_id, unit in new.units.items():
        if not (before := old.units.get(unit_id)):
            continue
        lines = [
            f"- {meter_label(language, key, unit_label)}"
            for key, unit_label in unit.available.items()
            if key not in before.available
            and key not in entry.options[CONF_METERS]
            and not (is_light(entry.options) and Meter.from_key(key).weather_adjusted)
        ]
        if not lines:
            continue
        name = flat_name(entry.options, unit_id)
        persistent_notification.async_create(
            hass,
            _METER_MESSAGES[language].format(meters="\n".join(lines)),
            _METER_TITLES[language].format(name=name),
            f"{DOMAIN}_{unit_id}_meters",
        )
