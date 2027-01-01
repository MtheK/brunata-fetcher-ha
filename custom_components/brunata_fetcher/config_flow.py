"""Set up an account."""

from __future__ import annotations

from collections.abc import Collection, Mapping
import logging
from typing import Any
from urllib.parse import urlsplit

from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    OptionsFlow,
)
from homeassistant.const import CONF_EMAIL, CONF_LANGUAGE, CONF_PASSWORD, CONF_URL
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.loader import async_get_integration
import voluptuous as vol

from . import create_client
from .addon import async_can_stop_addons, async_stop_addons
from .api import (
    DEFAULT_SAP_CLIENT,
    BrunataAuthError,
    BrunataClient,
    BrunataConnectionError,
    BrunataError,
    BrunataLoginRejectedError,
    BrunataSessionError,
    Portal,
    UserUnit,
    parse_portal_url,
)
from .const import (
    CONF_AVAILABLE_EXTRAS,
    CONF_BASE_URL,
    CONF_COST_HISTORY,
    CONF_EXTRAS,
    CONF_IMPORT_HISTORY,
    CONF_LIGHT,
    CONF_METERS,
    CONF_NOTIFY,
    CONF_PORTAL,
    CONF_PRICE_UNITS,
    CONF_PRICES,
    CONF_REWRITE_STATISTICS,
    CONF_SAP_CLIENT,
    CONF_SCAN_INTERVAL_HOURS,
    CONF_SPREAD_MONTHS,
    CONF_STOP_ADDON,
    CONF_TAKE_OVER,
    CONF_UNITS,
    COST_MISSING,
    COST_OFF,
    COST_RECALCULATE,
    DEFAULT_SCAN_INTERVAL_HOURS,
    DEVICE_NAME,
    DOMAIN,
    EXTRA_LAST_MONTH,
    EXTRA_PROPERTY_PERCENT,
    EXTRA_PROPERTY_PERCENT_MONTH,
    EXTRA_ROOMS,
    EXTRA_ROOMS_ADJUSTED,
    EXTRAS,
    MAX_SCAN_INTERVAL_HOURS,
    MIN_SCAN_INTERVAL_HOURS,
    PORTAL_ALIASES,
    PORTAL_OTHER,
    PORTALS,
    REPO_URL,
    WITHOUT_HOT_WATER,
)
from .coordinator import BrunataConfigEntry
from .formats import NO_VALUE, format_date, format_state, format_value
from .history import history_enabled
from .language import (
    LANGUAGE_AUTO,
    async_dialog_language,
    async_language_labels,
    async_prices_note,
    async_water_note,
)
from .names import extra_label, meter_label
from .portal_check import PortalCheck, async_check, create_report, issue_url
from .price_flow import BrunataPriceFlow
from .selection import (
    is_light,
    selected_consumption,
    selected_extras,
    selected_meters,
)
from .sensor_units import water_meters
from .takeover import find_addon_entities

try:
    from homeassistant.data_entry_flow import Optional as VisibleOptional
except ImportError:
    VisibleOptional = None

_LOGGER = logging.getLogger(__name__)

SECTION_SENSORS = "sensors"
# The groups in the dialogs. Options are stored without them.
SECTIONS = {
    SECTION_SENSORS: (CONF_LIGHT, CONF_METERS, CONF_EXTRAS, CONF_LANGUAGE),
    "history": (
        CONF_IMPORT_HISTORY,
        CONF_COST_HISTORY,
        CONF_SPREAD_MONTHS,
        CONF_REWRITE_STATISTICS,
    ),
    "updates": (CONF_NOTIFY, CONF_SCAN_INTERVAL_HOURS),
}

_EMAIL = TextSelector(
    TextSelectorConfig(type=TextSelectorType.EMAIL, autocomplete="username")
)
_PASSWORD = TextSelector(
    TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="current-password")
)


def _in_sections(fields: Mapping[Any, Any]) -> vol.Schema:
    """Return the form with the fields in groups that are open at first."""
    return vol.Schema(
        {
            vol.Required(name): section(
                vol.Schema(
                    {
                        field: selector
                        for field, selector in fields.items()
                        if str(field) in names
                    }
                ),
                {"collapsed": False},
            )
            for name, names in SECTIONS.items()
        }
    )


def _without_sections(
    user_input: Mapping[str, Mapping[str, Any]], extras: Collection[str]
) -> dict[str, Any]:
    """Return the fields of all groups.

    Hidden fields are not sent. The light mode remembers the additional sensors.
    """
    fields = {
        field: value for group in user_input.values() for field, value in group.items()
    }
    if is_light(fields):
        fields.setdefault(CONF_EXTRAS, list(extras))
    return fields


def _optional_if(switch: str, value: bool, field: str, default: Any) -> vol.Optional:
    """Return a field that is only visible while a switch has this value.

    Home Assistant before 2026.11 cannot hide it.
    """
    if VisibleOptional is None:
        return vol.Optional(field, default=default)
    return VisibleOptional(
        field, default=default, visible={"field": switch, "value": value}
    )


async def _async_data_fields(
    hass: HomeAssistant,
    meters: Mapping[str, str],
    extras: list[str],
    options: Mapping[str, Any],
) -> dict[Any, Any]:
    """Return the fields used by the setup and by the options."""
    language = await async_dialog_language(hass)
    languages = await async_language_labels(hass, language, next(iter(meters), None))
    offered: dict[str, str] = {}
    water = water_meters(meters)
    for key, label in meters.items():
        offered[key] = label
        if water and key == water[0]:
            offered[f"{key}_{WITHOUT_HOT_WATER}"] = label
    schema: dict[Any, Any] = {
        vol.Required(
            CONF_LIGHT, default=options.get(CONF_LIGHT, False)
        ): BooleanSelector(),
        vol.Required(
            CONF_METERS,
            default=[
                key for key in options.get(CONF_METERS, list(offered)) if key in offered
            ],
        ): SelectSelector(
            SelectSelectorConfig(
                options=[
                    SelectOptionDict(value=key, label=meter_label(language, key, label))
                    for key, label in offered.items()
                ],
                multiple=True,
                mode=SelectSelectorMode.LIST,
            )
        ),
    }
    if extras:
        schema[
            _optional_if(
                CONF_LIGHT,
                False,
                CONF_EXTRAS,
                [extra for extra in options.get(CONF_EXTRAS, []) if extra in extras],
            )
        ] = SelectSelector(
            SelectSelectorConfig(
                options=extras,
                multiple=True,
                mode=SelectSelectorMode.LIST,
                translation_key="extras",
            )
        )
    schema[
        vol.Required(CONF_LANGUAGE, default=options.get(CONF_LANGUAGE, LANGUAGE_AUTO))
    ] = SelectSelector(
        SelectSelectorConfig(
            options=[
                SelectOptionDict(value=value, label=label)
                for value, label in languages.items()
            ],
            mode=SelectSelectorMode.DROPDOWN,
        )
    )
    schema[
        vol.Required(
            CONF_IMPORT_HISTORY, default=options.get(CONF_IMPORT_HISTORY, True)
        )
    ] = BooleanSelector()
    schema[
        vol.Required(
            CONF_COST_HISTORY, default=options.get(CONF_COST_HISTORY, COST_OFF)
        )
    ] = SelectSelector(
        SelectSelectorConfig(
            options=[COST_OFF, COST_MISSING, COST_RECALCULATE],
            translation_key=CONF_COST_HISTORY,
            mode=SelectSelectorMode.LIST,
        )
    )
    schema[
        vol.Required(CONF_SPREAD_MONTHS, default=options.get(CONF_SPREAD_MONTHS, False))
    ] = BooleanSelector()
    schema[vol.Required(CONF_NOTIFY, default=options.get(CONF_NOTIFY, True))] = (
        BooleanSelector()
    )
    schema[
        vol.Required(
            CONF_SCAN_INTERVAL_HOURS,
            default=options.get(CONF_SCAN_INTERVAL_HOURS, DEFAULT_SCAN_INTERVAL_HOURS),
        )
    ] = NumberSelector(
        NumberSelectorConfig(
            min=MIN_SCAN_INTERVAL_HOURS,
            max=MAX_SCAN_INTERVAL_HOURS,
            step=1,
            unit_of_measurement="h",
            mode=NumberSelectorMode.BOX,
        )
    )
    return schema


def _available_extras(entry: BrunataConfigEntry, meters: Collection[str]) -> list[str]:
    """Return the extras found at the setup and the ones added in an update."""
    extras = {EXTRA_LAST_MONTH, *entry.data[CONF_AVAILABLE_EXTRAS]}
    if EXTRA_PROPERTY_PERCENT in extras and any(key.startswith("kw") for key in meters):
        extras.add(EXTRA_PROPERTY_PERCENT_MONTH)
    if EXTRA_ROOMS in extras and any(key.endswith("_kwh_adjusted") for key in meters):
        extras.add(EXTRA_ROOMS_ADJUSTED)
    return [extra for extra in EXTRAS if extra in extras]


def _selection_error(user_input: dict[str, Any]) -> dict[str, str]:
    """Return an error if there would be no sensor for the consumption."""
    if selected_consumption(user_input):
        return {}
    # Home Assistant only shows errors of a group, not of the fields in it.
    return {
        SECTION_SENSORS: "nothing_measured"
        if user_input[CONF_METERS]
        else "no_meter_selected"
    }


def _clean(user_input: dict[str, Any]) -> dict[str, Any]:
    """Return options in their stored form."""
    return {
        CONF_EXTRAS: [],
        **user_input,
        CONF_SCAN_INTERVAL_HOURS: int(user_input[CONF_SCAN_INTERVAL_HOURS]),
    }


class BrunataConfigFlow(ConfigFlow, domain=DOMAIN):
    """Portal -> credentials -> portal check -> selection -> takeover."""

    VERSION = 1

    _client: BrunataClient
    _portal: Portal
    _account: list[UserUnit]
    _units: list[UserUnit]
    _check: PortalCheck
    _options: dict[str, Any]

    def __init__(self) -> None:
        """Initialize the flow."""
        self._data: dict[str, Any] = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: BrunataConfigEntry) -> BrunataOptionsFlow:
        """Return the options flow."""
        return BrunataOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: BrunataConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Return the button for the prices, which never creates a subentry."""
        return {CONF_PRICES: BrunataPriceFlow}

    @property
    def _host(self) -> str:
        """Return the host for messages and reports."""
        return urlsplit(self._portal.base_url).netloc

    async def _async_abort_with_report(
        self, reason: str, problem: str, check: PortalCheck | None = None
    ) -> ConfigFlowResult:
        """Stop and offer to report the problem."""
        report = create_report(
            await async_get_integration(self.hass, DOMAIN),
            self._client,
            self._host,
            problem,
            check,
        )
        return self.async_abort(
            reason=reason,
            description_placeholders={
                "host": self._host,
                "code": problem,
                "issue_url": issue_url(self._host, report),
                "report": report,
                "portals_url": f"{REPO_URL}#supported-portals",
            },
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the portal."""
        if user_input is not None:
            if user_input[CONF_PORTAL] == PORTAL_OTHER:
                return await self.async_step_portal_url()
            self._portal = Portal(PORTALS[user_input[CONF_PORTAL]])
            return await self._async_probe("user") or await self.async_step_account()
        return self._show_portals({})

    def _show_portals(self, errors: dict[str, str]) -> ConfigFlowResult:
        """Show the known portals."""
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_PORTAL, default=next(iter(PORTALS))
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=[*PORTALS, PORTAL_OTHER],
                            mode=SelectSelectorMode.LIST,
                            translation_key="portal",
                        )
                    )
                }
            ),
            errors=errors,
        )

    def _show_portal_url(
        self, errors: dict[str, str], url: str = ""
    ) -> ConfigFlowResult:
        """Ask for an address."""
        return self.async_show_form(
            step_id="portal_url",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_URL, default=url): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.URL)
                    )
                }
            ),
            errors=errors,
            description_placeholders={
                "example": f"{PORTALS['munich']}/np_anmeldung/index.html"
            },
        )

    async def async_step_portal_url(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Enter the login address of another portal."""
        if user_input is None:
            return self._show_portal_url({})
        try:
            self._portal = parse_portal_url(user_input[CONF_URL])
        except ValueError:
            return self._show_portal_url(
                {CONF_URL: "invalid_url"}, user_input[CONF_URL]
            )
        if known := PORTAL_ALIASES.get(self._portal.base_url):
            self._portal = Portal(PORTALS[known])
        return (
            await self._async_probe("portal_url", user_input[CONF_URL])
            or await self.async_step_account()
        )

    async def _async_probe(self, step: str, url: str = "") -> ConfigFlowResult | None:
        """Check the portal before any credentials are entered."""
        self._client = create_client(
            self.hass,
            self._portal.base_url,
            self._portal.sap_client or DEFAULT_SAP_CLIENT,
        )
        try:
            sap_client = await self._client.probe()
            if not self._portal.sap_client:
                sap_client = await self._client.detect_sap_client()
        except BrunataConnectionError as err:
            _LOGGER.debug("Portal not reachable: %s", err.code)
            errors = {"base": "cannot_connect"}
            if step == "user":
                return self._show_portals(errors)
            return self._show_portal_url(errors, url)
        except BrunataError as err:
            return await self._async_abort_with_report("unsupported_portal", err.code)
        self._data = {
            CONF_BASE_URL: self._portal.base_url,
            CONF_SAP_CLIENT: sap_client,
        }
        return None

    async def _async_login(
        self, email: str, password: str
    ) -> tuple[str | None, dict[str, str]]:
        """Try the credentials once. Return the user id or errors."""
        try:
            return await self._client.login(email.strip(), password), {}
        except BrunataAuthError as err:
            _LOGGER.debug("Login refused: %s", err.code)
            return None, {"base": "invalid_auth"}
        except BrunataLoginRejectedError as err:
            _LOGGER.debug("Login rejected: %s", err.code)
            return None, {"base": "login_rejected"}
        except BrunataConnectionError as err:
            _LOGGER.debug("Login not possible: %s", err.code)
            return None, {"base": "cannot_connect"}

    async def async_step_account(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Enter the credentials and check the account."""
        errors: dict[str, str] = {}
        if user_input is not None:
            email, password = user_input[CONF_EMAIL].strip(), user_input[CONF_PASSWORD]
            try:
                user_id, errors = await self._async_login(email, password)
                if user_id:
                    # A dialog may be left over, e.g. from a closed browser tab.
                    await self.async_set_unique_id(
                        f"{self._host}_{user_id}", raise_on_progress=False
                    )
                    self._abort_if_unique_id_configured()
                    self._data |= {CONF_EMAIL: email, CONF_PASSWORD: password}
                    self._account = await self._client.user_units()
                    if len(self._account) > 1:
                        return await self.async_step_units()
                    return await self._async_check_units(self._account)
            except BrunataConnectionError:
                errors = {"base": "cannot_connect"}
            except BrunataError as err:
                return await self._async_abort_with_report(
                    "portal_check_failed", err.code
                )
        return self.async_show_form(
            step_id="account",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Required(CONF_EMAIL): _EMAIL,
                        vol.Required(CONF_PASSWORD): _PASSWORD,
                    }
                ),
                {CONF_EMAIL: (user_input or {}).get(CONF_EMAIL)},
            ),
            errors=errors,
            description_placeholders={"host": self._host},
        )

    async def async_step_units(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose flats if the account has more than one."""
        errors: dict[str, str] = {}
        if user_input is not None:
            chosen = [
                unit for unit in self._account if unit.unit_id in user_input[CONF_UNITS]
            ]
            if chosen:
                try:
                    return await self._async_check_units(chosen)
                except BrunataConnectionError:
                    errors = {"base": "cannot_connect"}
                except BrunataError as err:
                    return await self._async_abort_with_report(
                        "portal_check_failed", err.code
                    )
            else:
                errors = {CONF_UNITS: "nothing_selected"}
        return self.async_show_form(
            step_id="units",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_UNITS, default=[self._account[0].unit_id]
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                SelectOptionDict(
                                    value=unit.unit_id,
                                    label=f"{unit.label or DEVICE_NAME} "
                                    f"(…{unit.unit_id[-3:]})",
                                )
                                for unit in self._account
                            ],
                            multiple=True,
                            mode=SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
            errors=errors,
        )

    async def _async_check_units(self, units: list[UserUnit]) -> ConfigFlowResult:
        """Find out what the portal offers."""
        self._units = units
        try:
            self._check = await async_check(self._client, units)
        except BrunataSessionError:
            # The dialog was open for a long time. These credentials have worked.
            await self._client.login(self._data[CONF_EMAIL], self._data[CONF_PASSWORD])
            self._check = await async_check(self._client, units)
        if not self._check.meters:
            return await self._async_abort_with_report(
                "no_meters", "no_meters", self._check
            )
        return await self.async_step_data()

    async def async_step_data(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose from what was found."""
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input = _without_sections(user_input, self._check.extras)
            errors = _selection_error(user_input)
            if not errors:
                self._options = {
                    CONF_UNITS: [unit.unit_id for unit in self._units],
                    CONF_REWRITE_STATISTICS: False,
                    **_clean(user_input),
                }
                self._data[CONF_AVAILABLE_EXTRAS] = self._check.extras
                if find_addon_entities(self.hass):
                    return await self.async_step_takeover()
                return self._create_entry()
        elif self._check.unreadable:
            errors = {"base": "incomplete"}
        report = create_report(
            await async_get_integration(self.hass, DOMAIN),
            self._client,
            self._host,
            None,
            self._check,
        )
        language = await async_dialog_language(self.hass)
        return self.async_show_form(
            step_id="data",
            data_schema=_in_sections(
                await _async_data_fields(
                    self.hass,
                    self._check.meters,
                    self._check.extras,
                    user_input or {CONF_EXTRAS: self._check.extras},
                )
            ),
            errors=errors,
            description_placeholders={
                "values": self._values(language),
                "periods": str(len(self._check.periods)),
                "start": format_date(language, self._check.periods[-1].start),
                "end": format_date(language, self._check.periods[0].end),
                "issue_url": issue_url(self._host, report),
                "missing": self._missing(language),
                "water_note": await async_water_note(
                    self.hass,
                    language,
                    needed=water_meters(self._check.meters) is not None,
                ),
                "prices_note": await async_prices_note(self.hass, language),
            },
        )

    def _missing(self, language: str) -> str:
        """List what could not be read."""
        return ", ".join(
            meter_label(language, key, label) if label else extra_label(language, key)
            for key, label in self._check.unreadable.items()
        )

    def _values(self, language: str) -> str:
        """List the newest values so the user can compare them."""
        return "\n".join(
            f"- {meter_label(language, key, label)}: "
            + (
                f"**{format_value(language, *self._check.values[key])}**"
                if key in self._check.values
                else NO_VALUE
            )
            for key, label in self._check.meters.items()
        )

    async def async_step_takeover(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer to continue the entities of the add-on and to stop it."""
        errors: dict[str, str] = {}
        if user_input is not None:
            stop = user_input[CONF_TAKE_OVER] and user_input.get(CONF_STOP_ADDON)
            if not stop or await async_stop_addons(self.hass):
                self._data[CONF_TAKE_OVER] = user_input[CONF_TAKE_OVER]
                self._options[CONF_REWRITE_STATISTICS] = user_input.get(
                    CONF_REWRITE_STATISTICS, False
                )
                return self._create_entry()
            errors = {"base": "addon_not_stopped"}
        schema: dict[Any, Any] = {
            vol.Required(CONF_TAKE_OVER, default=True): BooleanSelector()
        }
        if errors or await async_can_stop_addons(self.hass):
            schema[_optional_if(CONF_TAKE_OVER, True, CONF_STOP_ADDON, True)] = (
                BooleanSelector()
            )
        if self._options[CONF_IMPORT_HISTORY]:
            schema[
                vol.Required(
                    CONF_REWRITE_STATISTICS,
                    default=(user_input or {}).get(CONF_REWRITE_STATISTICS, False),
                )
            ] = BooleanSelector()
        return self.async_show_form(
            step_id="takeover",
            data_schema=vol.Schema(schema),
            errors=errors,
            description_placeholders={
                "entities": self._addon_values(await async_dialog_language(self.hass))
            },
        )

    def _addon_values(self, language: str) -> str:
        """Compare the values of the add-on with the portal."""
        lines = []
        for entity in find_addon_entities(self.hass):
            state = self.hass.states.get(entity.entry.entity_id)
            line = f"- `{entity.entry.entity_id}`: {format_state(language, state)}"
            replacement = entity.replacement(self._check.rooms)
            if not self._is_selected(replacement):
                line += " → ✗"
            elif replacement in self._check.values:
                value = format_value(language, *self._check.values[replacement])
                line += f" → {value}"
            else:
                line += " → ✓"
            lines.append(line)
        return "\n".join(lines)

    def _is_selected(self, replacement: str | None) -> bool:
        """Return if the sensor that replaces an entity will exist."""
        if replacement is None:
            return False
        if replacement in ("data_as_of", "last_success"):
            return True
        extras = selected_extras(self._options)
        if "_room_" in replacement:
            adjusted = replacement.endswith("_adjusted")
            return (EXTRA_ROOMS_ADJUSTED if adjusted else EXTRA_ROOMS) in extras
        meters = selected_meters(self._options)
        for extra in (EXTRA_PROPERTY_PERCENT_MONTH, EXTRA_PROPERTY_PERCENT):
            if replacement.endswith(f"_{extra}"):
                return extra in extras and replacement.removesuffix(f"_{extra}") in (
                    meters
                )
        return replacement in meters

    def _create_entry(self) -> ConfigFlowResult:
        """Finish the setup."""
        title = DEVICE_NAME
        if self._async_current_entries():
            title = f"{DEVICE_NAME} {self._units[0].unit_id[-3:]}"
        return self.async_create_entry(
            title=title, data=self._data, options=self._options
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Ask for the password again."""
        return await self.async_step_credentials()

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the credentials and look for data that was not there before."""
        return await self.async_step_credentials()

    async def async_step_credentials(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Check new credentials of an existing account."""
        entry = (
            self._get_reauth_entry()
            if self.source == SOURCE_REAUTH
            else self._get_reconfigure_entry()
        )
        self._portal = Portal(entry.data[CONF_BASE_URL])
        self._client = create_client(
            self.hass, entry.data[CONF_BASE_URL], entry.data[CONF_SAP_CLIENT]
        )
        errors: dict[str, str] = {}
        if user_input is not None:
            email, password = user_input[CONF_EMAIL].strip(), user_input[CONF_PASSWORD]
            updates: dict[str, Any] = {CONF_EMAIL: email, CONF_PASSWORD: password}
            reason = f"{self.source}_successful"
            try:
                user_id, errors = await self._async_login(email, password)
                if user_id:
                    await self.async_set_unique_id(f"{self._host}_{user_id}")
                    self._abort_if_unique_id_mismatch(reason="wrong_account")
                    if self.source == SOURCE_RECONFIGURE:
                        check = await self._async_check_again(entry)
                        updates[CONF_AVAILABLE_EXTRAS] = [
                            extra
                            for extra in EXTRAS
                            if extra in check.extras
                            or extra in entry.data[CONF_AVAILABLE_EXTRAS]
                        ]
                        if check.unreadable:
                            reason = "reconfigure_incomplete"
            except BrunataConnectionError:
                errors = {"base": "cannot_connect"}
            except BrunataError as err:
                return await self._async_abort_with_report(
                    "portal_check_failed", err.code
                )
            if not errors:
                return self.async_update_reload_and_abort(
                    entry, data_updates=updates, reason=reason
                )
        return self.async_show_form(
            step_id="credentials",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Required(CONF_EMAIL): _EMAIL,
                        vol.Required(CONF_PASSWORD): _PASSWORD,
                    }
                ),
                {CONF_EMAIL: (user_input or entry.data).get(CONF_EMAIL)},
            ),
            errors=errors,
            description_placeholders={"host": self._host},
        )

    async def _async_check_again(self, entry: BrunataConfigEntry) -> PortalCheck:
        """Find out what the portal offers for the flats of an existing account."""
        units = await self._client.user_units()
        return await async_check(
            self._client,
            [unit for unit in units if unit.unit_id in entry.options[CONF_UNITS]],
        )


class BrunataOptionsFlow(OptionsFlow):
    """Change what is read and how often."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the options."""
        entry: BrunataConfigEntry = self.config_entry
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input = _without_sections(user_input, entry.options[CONF_EXTRAS])
            errors = _selection_error(user_input)
            if not errors:
                # These are not part of this dialog.
                kept = {
                    key: entry.options[key]
                    for key in (CONF_UNITS, CONF_PRICES, CONF_PRICE_UNITS)
                    if key in entry.options
                }
                return await self._async_save(entry, {**kept, **_clean(user_input)})
        if not (coordinator := getattr(entry, "runtime_data", None)):
            return self.async_abort(reason="not_loaded")
        meters: dict[str, str] = {}
        for unit in coordinator.data.units.values():
            meters = {**unit.available, **meters}
        options = user_input or entry.options
        fields = await _async_data_fields(
            self.hass,
            meters,
            _available_extras(entry, meters),
            options,
        )
        fields[
            vol.Required(
                CONF_REWRITE_STATISTICS,
                default=options.get(CONF_REWRITE_STATISTICS, False),
            )
        ] = BooleanSelector()
        language = await async_dialog_language(self.hass)
        return self.async_show_form(
            step_id="init",
            data_schema=_in_sections(fields),
            errors=errors,
            description_placeholders={
                "water_note": await async_water_note(
                    self.hass, language, needed=water_meters(meters) is not None
                ),
                "prices_note": await async_prices_note(self.hass, language),
            },
        )

    async def _async_save(
        self, entry: BrunataConfigEntry, options: dict[str, Any]
    ) -> ConfigFlowResult:
        """Save the options, apply them and tell what is running now.

        After a normal end of this dialog, Home Assistant only says that the options
        were saved.
        """
        reason = "saved"
        loaded = entry.state is ConfigEntryState.LOADED
        if loaded and history_enabled(self.hass, options):
            reason = "saved_history"
            if options.get(CONF_COST_HISTORY, COST_OFF) != COST_OFF:
                priced = await entry.runtime_data.history.async_priced_sensors()
                reason = "saved_costs" if priced else "saved_no_price"
        if self.hass.config_entries.async_update_entry(entry, options=options):
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
        elif loaded:
            entry.runtime_data.history.async_check()
        return self.async_abort(reason=reason)
