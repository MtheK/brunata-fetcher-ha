"""Languages of the names and of the dialogs."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from homeassistant.components.frontend.storage import async_user_store
from homeassistant.components.http.const import KEY_HASS_USER
from homeassistant.const import CONF_LANGUAGE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.http import current_request
from homeassistant.helpers.translation import async_get_translations

from .api import Meter
from .const import COLD_WATER_FAQ_URL, DOMAIN
from .names import meter_names, supported_language

LANGUAGE_AUTO: Final = "auto"
# In the order in which they are offered
LANGUAGES: Final = (LANGUAGE_AUTO, "de", "en")


def _chosen(options: Mapping[str, Any]) -> str | None:
    """Return the chosen language, none if it follows Home Assistant."""
    language: str = options.get(CONF_LANGUAGE, LANGUAGE_AUTO)
    return None if language == LANGUAGE_AUTO else language


def names_language(hass: HomeAssistant, options: Mapping[str, Any]) -> str:
    """Return the language of sensors, devices and notifications."""
    return _chosen(options) or hass.config.language


async def async_chosen_texts(
    hass: HomeAssistant, options: Mapping[str, Any]
) -> dict[str, str]:
    """Return the names in the chosen language.

    There are none if they follow Home Assistant, which translates them itself.
    """
    if not (language := _chosen(options)):
        return {}
    return {
        **await async_get_translations(hass, language, "device", {DOMAIN}),
        **await async_get_translations(hass, language, "entity", {DOMAIN}),
    }


async def async_language_labels(
    hass: HomeAssistant, dialog_language: str, key: str | None
) -> dict[str, str]:
    """Return the languages in the order in which they are offered.

    Each has the name of a meter as an example, because names only change after the
    dialog. The frontend cannot add it to its own translations.
    """
    shown = supported_language(dialog_language)
    texts = await async_get_translations(hass, shown, "selector", {DOMAIN})
    labels = {
        language: texts[f"component.{DOMAIN}.selector.language.options.{language}"]
        for language in LANGUAGES
    }
    if key is None:
        return labels
    kind, suffix = meter_names(Meter.from_key(key))
    for language in LANGUAGES:
        names = await async_get_translations(
            hass, names_language(hass, {CONF_LANGUAGE: language}), "device", {DOMAIN}
        )
        name = names[f"component.{DOMAIN}.device.{kind}.name"]
        # Without the flat, which would hide the rest on a phone
        labels[language] += f" ({name.format(flat='', suffix=suffix).strip()})"
    return labels


async def _async_note(
    hass: HomeAssistant, dialog_language: str, name: str, kind: str
) -> str:
    """Return a box for the dialogs.

    Translations cannot contain it, because Home Assistant does not allow HTML there.
    """
    shown = supported_language(dialog_language)
    texts = await async_get_translations(hass, shown, "common", {DOMAIN})
    title, note = (
        texts[f"component.{DOMAIN}.common.{name}_{part}"] for part in ("title", "note")
    )
    return f'<ha-alert alert-type="{kind}" title="{title}">{note}</ha-alert>'


async def async_water_note(
    hass: HomeAssistant, dialog_language: str, *, needed: bool
) -> str:
    """Warn if hot water could be counted twice."""
    if not needed:
        return ""
    note = await _async_note(hass, dialog_language, "cold_water", "warning")
    return note.format(url=COLD_WATER_FAQ_URL)


async def async_prices_note(hass: HomeAssistant, dialog_language: str) -> str:
    """Tell where to enter prices for each billing period."""
    return await _async_note(hass, dialog_language, "prices", "info")


async def async_dialog_language(hass: HomeAssistant) -> str:
    """Return the language in which the user sees the dialogs.

    The frontend translates the fixed texts. It uses the language in the profile of
    the user, or else the one of the browser. Names in the dialogs have to match.
    """
    if not (request := current_request.get()):
        return hass.config.language
    if user := request.get(KEY_HASS_USER):
        profile = (await async_user_store(hass, user.id)).data.get(CONF_LANGUAGE)
        if profile and profile.get(CONF_LANGUAGE):
            return str(profile[CONF_LANGUAGE])
    browser = request.headers.get("Accept-Language", "").split(",")[0].split(";")[0]
    return browser.strip() or hass.config.language
