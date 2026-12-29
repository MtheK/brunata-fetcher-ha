"""Fetch the portal data, keep it across restarts and handle outages."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    BrunataAuthError,
    BrunataClient,
    BrunataConnectionError,
    BrunataError,
    BrunataLoginRejectedError,
    BrunataRefusedError,
    BrunataResponseError,
    BrunataSessionError,
    Comparison,
    Meter,
    MonthSeries,
    Period,
    RoomValue,
    UserUnit,
    current_options,
    derive_meters,
)
from .const import (
    CONF_IMPORT_HISTORY,
    CONF_SCAN_INTERVAL_HOURS,
    CONF_UNITS,
    DEFAULT_SCAN_INTERVAL_HOURS,
    DOMAIN,
    EXTRA_NATIONAL_AVERAGE,
    EXTRA_PROPERTY_AVERAGE,
    EXTRA_PROPERTY_PERCENT,
    EXTRA_PROPERTY_PERCENT_MONTH,
    EXTRA_ROOMS,
    EXTRA_ROOMS_ADJUSTED,
    FAILURES_BEFORE_ISSUE,
    ISSUE_UPDATE_FAILING,
    MAX_LOGIN_REJECTIONS,
    REPO_URL,
    RETRY_CONNECTION_SECONDS,
)
from .models import BrunataData, MeterData, PeriodHistory, UnitData, last_month
from .notification import async_notify_new_meters, async_notify_new_months
from .selection import selected_extras, selected_meters, separated_water
from .statistics import BOOKED, Mark

if TYPE_CHECKING:
    from .history import HistoryWriter

_LOGGER = logging.getLogger(__name__)
_STORAGE_VERSION = 1
# More wrong answers for single months mean that the portal has a problem.
_MAX_SKIPPED_MONTHS = 3

_EXTRAS_WITH_DETAILS = {
    EXTRA_PROPERTY_PERCENT,
    EXTRA_PROPERTY_PERCENT_MONTH,
    EXTRA_ROOMS,
    EXTRA_ROOMS_ADJUSTED,
}

type BrunataConfigEntry = ConfigEntry[BrunataCoordinator]


def storage(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    """Return the store of a config entry."""
    return Store(hass, _STORAGE_VERSION, f"{DOMAIN}.{entry_id}", private=True)


def _shares(rooms: list[RoomValue]) -> dict[str, float]:
    """Return the percentage of each room."""
    return {room.key: room.share for room in rooms if room.share is not None}


class BrunataCoordinator(DataUpdateCoordinator[BrunataData]):
    """Update the portal data once per interval.

    The portal only has month end values, so the last known data stays valid
    while the portal is down. It is stored to survive a restart, which also
    avoids a login on every restart of Home Assistant.
    """

    config_entry: BrunataConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: BrunataConfigEntry, client: BrunataClient
    ) -> None:
        """Initialize the coordinator."""
        self._interval = timedelta(
            hours=entry.options.get(
                CONF_SCAN_INTERVAL_HOURS, DEFAULT_SCAN_INTERVAL_HOURS
            )
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=self._interval,
        )
        self.client = client
        self.failures = 0
        self.last_error: str | None = None
        self._login_rejections = 0
        self._reload_requested = False
        self._reload_history = False
        self._account: dict[str, UserUnit] = {}
        self._logged_in = False
        self._details_task: asyncio.Task[None] | None = None
        self._skipped_months = 0
        self._store = storage(hass, entry.entry_id)
        # Names in the chosen language, empty if they follow Home Assistant
        self.texts: dict[str, str] = {}
        # Set after the platforms are ready, because it needs the entity ids.
        self.history: HistoryWriter

    async def async_restore(self) -> bool:
        """Load stored data. Return False if there is nothing usable."""
        if not (stored := await self._store.async_load()):
            return False
        try:
            data = BrunataData.from_dict(stored)
        except (KeyError, TypeError, ValueError) as err:
            _LOGGER.warning("Ignoring unreadable stored data (%s)", type(err).__name__)
            return False
        if data.selection != self._selection or any(
            not set(separated_water(self.config_entry.options, unit.available) or ())
            <= set(unit.meters)
            for unit in data.units.values()
        ):
            # Keep the history that is already known, but fetch what is missing.
            self.data = data
            return False
        self.data = data
        # Continue the interval where it was before the restart.
        due_in = data.fetched_at + self._interval - dt_util.utcnow()
        self.update_interval = min(max(due_in, timedelta(seconds=30)), self._interval)
        return True

    @property
    def _selection(self) -> list[Any]:
        """Return the options that decide what is fetched."""
        options = self.config_entry.options
        return [
            options[CONF_UNITS],
            selected_meters(options),
            selected_extras(options),
            options[CONF_IMPORT_HISTORY],
        ]

    async def async_save(self) -> None:
        """Store the data."""
        await self._store.async_save(self.data.as_dict())

    async def async_reload_history(self) -> None:
        """Read all billing periods again and rebuild the statistics."""
        # An update may be running. It must not take this for done.
        self._reload_requested = True
        await self.async_refresh()

    async def _async_update_data(self) -> BrunataData:
        """Fetch the data and translate errors."""
        self.update_interval = self._interval
        self._reload_history |= self._reload_requested
        self._reload_requested = False
        try:
            # The entry may be unloaded or removed during an update that was started
            # by a button. It ends then, too, so nothing is stored afterwards.
            data = await self.config_entry.async_create_background_task(
                self.hass, self._fetch(), f"{DOMAIN} update"
            )
        except asyncio.CancelledError:
            self.last_error = "cancelled"
            raise
        except BrunataAuthError as err:
            self._failed(err)
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from err
        except BrunataLoginRejectedError as err:
            self._failed(err)
            self._login_rejections += 1
            # Never repeat an unclear login automatically without a pause: SAP
            # locks accounts after several failed logins.
            if self.data is None or self._login_rejections >= MAX_LOGIN_REJECTIONS:
                raise ConfigEntryAuthFailed(
                    translation_domain=DOMAIN, translation_key="invalid_auth"
                ) from err
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="login_rejected",
                translation_placeholders={"code": err.code},
            ) from err
        except BrunataConnectionError as err:
            self._failed(err)
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"code": err.code},
                retry_after=RETRY_CONNECTION_SECONDS,
            ) from err
        except BrunataError as err:
            self._failed(err)
            exception = ConfigEntryError if self.data is None else UpdateFailed
            raise exception(
                translation_domain=DOMAIN,
                translation_key="unexpected_response",
                translation_placeholders={"code": err.code},
            ) from err
        self._succeeded()
        self._logged_in = True
        # Listeners and the storage need the new data, so set it first.
        old, self.data = self.data, data
        await self.async_save()
        if old:
            async_notify_new_months(self.hass, self.config_entry, old, data)
            async_notify_new_meters(self.hass, self.config_entry, old, data)
        return data

    def _failed(self, err: BrunataError) -> None:
        """Remember a failure and tell the user if it does not go away."""
        self.failures += 1
        self.last_error = f"{type(err).__name__}: {err.code}"
        if self.failures >= FAILURES_BEFORE_ISSUE:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                f"{ISSUE_UPDATE_FAILING}_{self.config_entry.entry_id}",
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_UPDATE_FAILING,
                translation_placeholders={"code": err.code},
                learn_more_url=f"{REPO_URL}#troubleshooting",
            )

    def _succeeded(self) -> None:
        """Reset the failure state."""
        self.failures = 0
        self.last_error = None
        self._login_rejections = 0
        self._reload_history = False
        entry_id = self.config_entry.entry_id
        ir.async_delete_issue(self.hass, DOMAIN, f"{ISSUE_UPDATE_FAILING}_{entry_id}")

    async def _fetch(self) -> BrunataData:
        """Log in once and read everything that is selected."""
        entry = self.config_entry
        # The new login replaces the session.
        if self._details_task:
            self._details_task.cancel()
            self._details_task = None
        self._logged_in = False
        await self.client.login(entry.data[CONF_EMAIL], entry.data[CONF_PASSWORD])
        account = {unit.unit_id: unit for unit in await self.client.user_units()}
        self._account = account
        old = self.data
        units: dict[str, UnitData] = {}
        for unit_id in entry.options[CONF_UNITS]:
            if unit_id not in account:
                _LOGGER.warning("A selected flat is not part of the account anymore")
                continue
            units[unit_id] = await self._fetch_unit(
                account[unit_id], old.units.get(unit_id) if old else None
            )
        if not units:
            raise BrunataError("no_selected_unit")
        return BrunataData(
            dt_util.utcnow(),
            self._selection,
            units,
            self._statistics_marks(),
        )

    async def _fetch_unit(self, unit: UserUnit, old: UnitData | None) -> UnitData:
        """Read one flat."""
        periods = await self.client.periods(unit)
        options = current_options(periods, dt_util.now().date())
        available = {meter.key: label for meter, label in derive_meters(options)}
        if not available and old and old.available:
            raise BrunataResponseError("no_meters")
        meters: dict[str, MeterData] = {}
        error: BrunataError | None = None
        for key in self._needed_meters(available):
            known = old.meters.get(key) if old else None
            try:
                meters[key] = await self._fetch_meter(unit, periods, key, known)
            except BrunataConnectionError:
                raise
            except BrunataError as err:
                _LOGGER.warning("Could not read %s (%s)", key, err.code)
                error = err
                if known:
                    meters[key] = known
        if error and not any(
            data is not (old.meters.get(key) if old else None)
            for key, data in meters.items()
        ):
            raise error

        rooms, shares, outdated = await self._fetch_rooms(unit, periods, meters, old)
        as_of = max(
            (meter.as_of for meter in meters.values() if meter.as_of),
            default=periods[0].end,
        )
        comparisons = old.comparisons if old else {}
        if self._reload_history:
            # The portal does not have earlier periods anymore.
            comparisons = {
                key: {
                    day: value
                    for day, value in values.items()
                    if day < periods[-1].start
                }
                for key, values in comparisons.items()
            }
        return UnitData(
            unit.unit_id,
            as_of,
            available,
            meters,
            rooms,
            shares,
            comparisons,
            outdated,
        )

    def _needed_meters(self, available: dict[str, str]) -> list[str]:
        """Return the selected meters and the ones needed to calculate others."""
        options = self.config_entry.options
        keys = list(selected_meters(options))
        keys += separated_water(options, available) or ()
        for extra, adjusted in ((EXTRA_ROOMS, False), (EXTRA_ROOMS_ADJUSTED, True)):
            if extra in selected_extras(options):
                keys += [
                    key
                    for key in available
                    if key.startswith("hz")
                    and (meter := Meter.from_key(key)).in_kwh
                    and meter.weather_adjusted is adjusted
                ]
        return [key for key in dict.fromkeys(keys) if key in available]

    async def _fetch_rooms(
        self,
        unit: UserUnit,
        periods: list[Period],
        meters: dict[str, MeterData],
        old: UnitData | None,
    ) -> tuple[list[RoomValue], dict[date, dict[str, float]], set[date]]:
        """Read the rooms. Earlier months are read in the background.

        Also returns the month ends whose shares have to be read again.
        """
        if not {EXTRA_ROOMS, EXTRA_ROOMS_ADJUSTED} & set(
            selected_extras(self.config_entry.options)
        ):
            return [], {}, set()
        known = old.room_shares if old else {}
        outdated = set(old.outdated_shares) if old else set()
        # Values of a new period may not exist yet, see _fetch_meter.
        as_of = max(
            (meter.as_of for meter in meters.values() if meter.as_of),
            default=periods[0].end,
        )
        current = next(
            (period for period in periods if period.start <= as_of), periods[0]
        )
        if old and as_of > current.end:
            # The values of the meters are older data, see _fetch_meter.
            return old.rooms, known, outdated
        rooms: list[RoomValue] = []
        try:
            for cost_type in dict.fromkeys(
                Meter.from_key(key).cost_type for key in meters
            ):
                found = await self.client.rooms(unit, current, cost_type)
                # Within a month rooms do not disappear, so that is a wrong answer.
                if (
                    not found
                    and old
                    and known.get(as_of)
                    and any(room.cost_type == cost_type for room in old.rooms)
                ):
                    raise BrunataResponseError("no_rooms")
                rooms += found
        except BrunataConnectionError:
            raise
        except BrunataError as err:
            _LOGGER.warning("Could not read the rooms (%s)", err.code)
            return (old.rooms if old else []), known, outdated
        shares = _shares(rooms)
        # Earlier months may have values for a room that has just appeared.
        appeared = shares.keys() - {key for values in known.values() for key in values}
        if self._reload_history or appeared:
            outdated |= {day for day in known if day >= periods[-1].start}
        return rooms, {**known, as_of: shares}, outdated - {as_of}

    async def _fetch_meter(
        self,
        unit: UserUnit,
        periods: list[Period],
        key: str,
        old: MeterData | None,
    ) -> MeterData:
        """Read the current period and, if wanted, older periods not known yet."""
        options = self.config_entry.options
        meter = Meter.from_key(key)
        newest = periods[0]
        had_values = bool(old and old.start and old.start >= newest.start)
        current, series = await self.client.newest_months(
            unit,
            periods,
            meter,
            may_fail=newest.is_new(dt_util.now().date()) and not had_values,
        )
        if (
            old
            and old.start
            and old.as_of
            and (current.start < old.start or not series.months)
            and max(series.months, default=date.min) < old.as_of
        ):
            # An earlier period would look like a new cycle of the meter.
            _LOGGER.info("The portal has no values of %s, keeping the last ones", key)
            return old

        history: list[PeriodHistory] = []
        if options[CONF_IMPORT_HISTORY]:
            known = {period.start: period for period in (old.history if old else [])}
            if old and old.unit_code == series.unit_code:
                # The portal does not list these anymore, so they are only known here.
                history += [
                    period for period in old.history if period.end < periods[-1].start
                ]
            older = [period for period in periods if period.start < current.start]
            for period in reversed(older):
                stored = known.get(period.start)
                if (
                    stored
                    and stored.months
                    and stored.end == period.end
                    and not self._reload_history
                ):
                    history.append(stored)
                    continue
                if key not in {item.key for item, _ in derive_meters(period.options)}:
                    continue
                try:
                    past = await self.client.months(unit, period, meter)
                    if not past.months and stored and stored.months:
                        raise BrunataResponseError("no_months")
                except BrunataConnectionError:
                    raise
                except BrunataError as err:
                    # The portal lists periods without remotely read meters, but
                    # answers with an error. That must not affect other periods.
                    _LOGGER.info(
                        "No history of %s for %s (%s)", key, period.start.year, err.code
                    )
                    if stored:
                        history.append(stored)
                    continue
                if past.months and series.months and past.unit_code != series.unit_code:
                    _LOGGER.info(
                        "Skipping %s in %s: other unit", key, period.start.year
                    )
                    continue
                history.append(PeriodHistory(period.start, period.end, past.months))
            history.append(PeriodHistory(current.start, current.end, series.months))

        comparison, month_comparison = await self._fetch_comparison(
            unit, current, meter, series, old
        )
        return MeterData(
            series.unit_code,
            series.unit_label,
            series.months[max(series.months)] if series.months else None,
            max(series.months, default=None),
            series.previous_year,
            series.forecast,
            comparison,
            series.projections,
            last_month(series.months, current.start),
            month_comparison,
            history,
            current.start if series.months else None,
        )

    async def _fetch_comparison(
        self,
        unit: UserUnit,
        period: Period,
        meter: Meter,
        series: MonthSeries,
        old: MeterData | None,
    ) -> tuple[Comparison | None, Comparison | None]:
        """Compare with the property: since the start of the period, last month."""
        extras = set(selected_extras(self.config_entry.options))
        if meter.weather_adjusted or not extras & {
            EXTRA_NATIONAL_AVERAGE,
            EXTRA_PROPERTY_AVERAGE,
            EXTRA_PROPERTY_PERCENT,
            EXTRA_PROPERTY_PERCENT_MONTH,
        }:
            return None, None
        # Within a month the values do not disappear, so that is a wrong answer.
        known = old if old and old.as_of == max(series.months, default=None) else None
        month = None
        try:
            total = await self.client.comparison(unit, period, meter)
            if not total and known and known.comparison:
                raise BrunataResponseError("no_comparison")
            if (
                EXTRA_PROPERTY_PERCENT_MONTH in extras
                and total
                and total.precise
                and series.months
            ):
                *before, last = sorted(series.months)
                earlier = None
                if before:
                    earlier = await self.client.comparison(
                        unit, period, meter, before[-1]
                    )
                    if not earlier and known and known.month_comparison:
                        raise BrunataResponseError("no_comparison")
                    if earlier and not earlier.follows(series.months[before[-1]]):
                        earlier = None
                if total.follows(series.months[last]) and (earlier or not before):
                    month = total.minus(earlier)
        except BrunataConnectionError:
            raise
        except BrunataError as err:
            _LOGGER.warning(
                "Could not read the comparison of %s (%s)", meter.key, err.code
            )
            return (old.comparison, old.month_comparison) if old else (None, None)
        return total, month

    def _statistics_marks(self) -> dict[str, str]:
        """Return what was written to the statistics."""
        if not self.data:
            return {}
        if not self._reload_history:
            return self.data.statistics
        # Everything has to be compared again. It stays known which statistics
        # belong to this integration, and which costs are finished.
        return {
            key: mark if mark == Mark.KEPT or key.endswith(BOOKED) else Mark.OUTDATED
            for key, mark in self.data.statistics.items()
        }

    @callback
    def async_start_details(self) -> None:
        """Read rooms and comparisons of earlier months in the background.

        The portal needs one request per month, which takes too long for the
        setup. It uses the session of the update that has just finished.
        """
        options = self.config_entry.options
        if (
            not options[CONF_IMPORT_HISTORY]
            or not self._logged_in
            or not _EXTRAS_WITH_DETAILS & set(selected_extras(options))
        ):
            return
        self._logged_in = False
        self._details_task = self.config_entry.async_create_background_task(
            self.hass, self._fetch_details(), f"{DOMAIN} details"
        )

    async def _fetch_details(self) -> None:
        """Read all month ends that are not known yet."""
        data = self.data
        extras = set(selected_extras(self.config_entry.options))
        new = 0
        self._skipped_months = 0
        try:
            for unit in data.units.values():
                account = self._account[unit.unit_id]
                new += await self._fetch_room_shares(account, unit)
                if not extras & {EXTRA_PROPERTY_PERCENT, EXTRA_PROPERTY_PERCENT_MONTH}:
                    continue
                for key in selected_meters(self.config_entry.options):
                    if key in unit.meters and not Meter.from_key(key).weather_adjusted:
                        new += await self._fetch_meter_comparisons(account, unit, key)
        except BrunataError as err:
            # The next update continues here.
            _LOGGER.info(
                "The details of earlier months are not complete (%s)", err.code
            )
        finally:
            if new and self.data is data:
                await asyncio.shield(self.async_save())
        if new and self.data is data:
            self.async_update_listeners()

    def _skip_month(self, err: BrunataError) -> None:
        """Leave out a month after a wrong answer. The next update reads it again."""
        self._skipped_months += 1
        if self._skipped_months > _MAX_SKIPPED_MONTHS or isinstance(
            err, BrunataConnectionError | BrunataSessionError
        ):
            raise err
        _LOGGER.info("Could not read an earlier month (%s)", err.code)

    async def _fetch_room_shares(self, account: UserUnit, unit: UnitData) -> int:
        """Read the shares of the rooms. Return the number of new months."""
        months: dict[date, list[tuple[PeriodHistory, str]]] = {}
        for cost_type in dict.fromkeys(room.cost_type for room in unit.rooms):
            # All meters of a cost type have the same months.
            meter = next(
                meter
                for key, meter in unit.meters.items()
                if Meter.from_key(key).cost_type == cost_type
            )
            for period in meter.history:
                for day in period.months:
                    months.setdefault(day, []).append((period, cost_type))
        days = sorted(months)
        known, outdated = unit.room_shares, unit.outdated_shares
        # The current month has just been read, the one before may change.
        missing = [day for day in days[:-2] if day not in known or day in outdated]
        new = 0
        for day in missing + days[-2:-1]:
            shares: dict[str, float] = {}
            complete = True
            for period, cost_type in months[day]:
                try:
                    rooms = await self.client.rooms(
                        account, Period(period.start, period.end, ()), cost_type, day
                    )
                except BrunataRefusedError:
                    # Months without remotely read meters
                    continue
                except BrunataError as err:
                    self._skip_month(err)
                    complete = False
                    continue
                shares |= _shares(rooms)
            if not complete:
                continue
            merged = {**known.get(day, {}), **shares}
            if day not in known or known[day] != merged or day in outdated:
                known[day] = merged
                outdated.discard(day)
                new += 1
        return new

    async def _fetch_meter_comparisons(
        self, account: UserUnit, unit: UnitData, key: str
    ) -> int:
        """Read the comparisons of a meter. Return the number of new ones."""
        known = unit.comparisons.setdefault(key, {})
        days = [
            (period, day)
            for period in unit.meters[key].history
            for day in sorted(period.months)
        ]
        # The values of the last months may still be corrected.
        missing = [item for item in days[:-2] if item[1] not in known] + days[-2:]
        new = 0
        for period, day in missing:
            try:
                comparison = await self.client.comparison(
                    account,
                    Period(period.start, period.end, ()),
                    Meter.from_key(key),
                    day,
                )
            except BrunataRefusedError:
                # Months without remotely read meters
                comparison = None
            except BrunataError as err:
                self._skip_month(err)
                continue
            if day not in known or known[day] != comparison:
                known[day] = comparison
                new += 1
        return new

    @property
    def last_success(self) -> datetime | None:
        """Return the time of the last successful fetch."""
        return self.data.fetched_at if self.data else None
