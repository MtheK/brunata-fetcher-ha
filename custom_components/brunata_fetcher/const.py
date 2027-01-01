"""Constants for the Brunata Nutzerportal integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "brunata_fetcher"
MANUFACTURER: Final = "BRUNATA-METRONA"
DEVICE_NAME: Final = "BRUdirekt"
REPO_URL: Final = "https://github.com/MtheK/brunata-fetcher-ha"
# Says that the portal adds the hot water to the cold water
COLD_WATER_FAQ_URL: Final = (
    "https://www.brunata-metrona.de/bewohner/verbrauch-und-abrechnung/"
    "unterjaehrige-verbrauchsinformation-uvi/nutzerhilfe-zur-uvi/"
    "faq-rubriken-in-der-uebersicht/"
)

# Portals that are known to work. Anything else goes through "other portal".
PORTALS: Final[dict[str, str]] = {
    "munich": "https://nutzerportal.brunata-muenchen.de",
}
PORTAL_OTHER: Final = "other"
# The portal for property managers runs on the same server and passes the check,
# but the services for residents always refer to the address above.
PORTAL_ALIASES: Final[dict[str, str]] = {
    "https://portal.brunata-muenchen.de": "munich",
}

CONF_PORTAL: Final = "portal"
CONF_BASE_URL: Final = "base_url"
CONF_SAP_CLIENT: Final = "sap_client"
CONF_UNITS: Final = "units"
CONF_LIGHT: Final = "light"
CONF_METERS: Final = "meters"
# Added to the key of the cold water for a sensor that is calculated
WITHOUT_HOT_WATER: Final = "without_hot_water"
CONF_EXTRAS: Final = "extras"
CONF_AVAILABLE_EXTRAS: Final = "available_extras"
CONF_SCAN_INTERVAL_HOURS: Final = "scan_interval_hours"
CONF_IMPORT_HISTORY: Final = "import_history"
CONF_COST_HISTORY: Final = "cost_history"
COST_OFF: Final = "off"
COST_MISSING: Final = "missing"
COST_RECALCULATE: Final = "recalculate"
# Unique id of a sensor -> first day of a billing period -> price
CONF_PRICES: Final = "prices"
# Unique id of a sensor -> unit its prices are for, e.g. kWh. Missing before 0.4.2
CONF_PRICE_UNITS: Final = "price_units"
CONF_REWRITE_STATISTICS: Final = "rewrite_statistics"
CONF_SPREAD_MONTHS: Final = "spread_months"
CONF_NOTIFY: Final = "notify"
CONF_TAKE_OVER: Final = "take_over"
CONF_TOOK_OVER: Final = "took_over"
CONF_STOP_ADDON: Final = "stop_addon"

EXTRA_LAST_MONTH: Final = "last_month"
EXTRA_PREVIOUS_FORECAST: Final = "previous_forecast"
EXTRA_CURRENT_MONTH: Final = "current_month"
EXTRA_PROPERTY_AVERAGE: Final = "property_average"
EXTRA_NATIONAL_AVERAGE: Final = "national_average"
EXTRA_PROPERTY_PERCENT: Final = "property_percent"
EXTRA_PROPERTY_PERCENT_MONTH: Final = "property_percent_month"
EXTRA_ROOMS: Final = "rooms"
EXTRA_ROOMS_ADJUSTED: Final = "rooms_adjusted"
# In the order in which they are offered
EXTRAS: Final = (
    EXTRA_LAST_MONTH,
    EXTRA_PREVIOUS_FORECAST,
    EXTRA_CURRENT_MONTH,
    EXTRA_PROPERTY_AVERAGE,
    EXTRA_NATIONAL_AVERAGE,
    EXTRA_PROPERTY_PERCENT,
    EXTRA_PROPERTY_PERCENT_MONTH,
    EXTRA_ROOMS,
    EXTRA_ROOMS_ADJUSTED,
)

DEFAULT_SCAN_INTERVAL_HOURS: Final = 24
MIN_SCAN_INTERVAL_HOURS: Final = 6
MAX_SCAN_INTERVAL_HOURS: Final = 168

# Connection problems are retried sooner than the regular interval.
RETRY_CONNECTION_SECONDS: Final = 3 * 3600
# The portal's login is known to fail for days now and then. An unclear
# rejection only triggers a re-authentication after this many attempts.
MAX_LOGIN_REJECTIONS: Final = 3
# Create a repair issue after this many failed updates in a row.
FAILURES_BEFORE_ISSUE: Final = 3

ISSUE_UPDATE_FAILING: Final = "update_failing"
ISSUE_ADDON_ACTIVE: Final = "addon_still_active"
ISSUE_STATISTICS_EXIST: Final = "statistics_exist"
