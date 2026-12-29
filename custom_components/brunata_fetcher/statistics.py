"""Write the monthly history into the long-term statistics of the sensors.

The portal publishes a month some time after it has ended. Home Assistant would
count that consumption on the day it was published. This module knows the real
month end values, so it

* adds the months before the sensor existed and
* moves the consumption of new months to the end of the month it belongs to.

The recorder keeps compiling statistics from the state of the sensor. Its next
sum is always "last short-term sum + change of the state". So the sums must not
simply be overwritten: first all existing sums are shifted so that the newest
one equals the known total, then single hours are corrected. A month is put
into its last hour because there is no finer data. On request it is spread evenly
over its days instead, the total of the month stays the same.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from enum import StrEnum
import hashlib
from itertools import takewhile
import logging
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_import_statistics,
    get_last_short_term_statistics,
    get_metadata,
    statistics_during_period,
)
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import (
    BaseUnitConverter,
    EnergyConverter,
    VolumeConverter,
)

from .models import PeriodHistory

_LOGGER = logging.getLogger(__name__)
_EPSILON = 1e-6
# End of the key under which ``Booked`` is stored
BOOKED = "_booked"
_CONVERTERS: tuple[type[BaseUnitConverter], ...] = (EnergyConverter, VolumeConverter)
# Metadata, the newest short-term row and all hourly rows
type _Stored = tuple[StatisticMetaData, dict[str, Any], list[dict[str, Any]]]


class Result(StrEnum):
    """Outcome of an attempt to write the history."""

    DONE = "done"
    # Everything was handed over to the recorder. That is lost if Home Assistant
    # crashes, so it only counts as done after it was found in the database.
    WRITTEN = "written"
    # The recorder has not processed the current state yet.
    PENDING = "pending"
    # There are statistics that this integration did not create. They were kept
    # and are continued, but no history was added.
    KEPT = "kept"
    # The sensor uses a unit that cannot be converted.
    INCOMPATIBLE = "incompatible"


class Mark(StrEnum):
    """What is stored instead of a signature."""

    # Older statistics were kept, see Result.KEPT.
    KEPT = "kept"
    # Written by this integration, but it has to be compared again.
    OUTDATED = "outdated"


@dataclass(frozen=True, slots=True)
class Point:
    """A known value at the start of an hour."""

    start: datetime
    state: float
    total: float
    # Values of the days within a month are calculated, not read.
    reading: bool = True


@dataclass(frozen=True, slots=True)
class Tariff:
    """The price that was entered for a billing period, none if it was left empty."""

    start: datetime
    rate: float | None


def _hour(day: date, hour: int, time_zone: tzinfo) -> datetime:
    """Return a local hour in UTC."""
    return datetime.combine(day, time(hour), time_zone).astimezone(UTC)


def build_points(
    history: list[PeriodHistory], time_zone: tzinfo, *, spread: bool = False
) -> list[Point]:
    """Turn the billing periods into a continuous total.

    With ``spread`` each month is divided evenly among its days.
    """
    points: list[Point] = []
    total = 0.0
    for period in sorted(history, key=lambda item: item.start):
        if not period.months:
            continue
        if not points:
            points.append(Point(_hour(period.start, 0, time_zone), 0.0, 0.0))
        before = 0.0
        for day, value in sorted(period.months.items()):
            if spread:
                first = max(day.replace(day=1), period.start)
                days = (day - first).days + 1
                for index in range(1, days):
                    state = before + (value - before) * index / days
                    start = _hour(first + timedelta(days=index - 1), 23, time_zone)
                    points.append(Point(start, state, total + state, reading=False))
            before = value
            points.append(Point(_hour(day, 23, time_zone), value, total + value))
        total = points[-1].total
    return points


def build_tariffs(
    history: list[PeriodHistory], time_zone: tzinfo, rates: Mapping[date, float]
) -> list[Tariff]:
    """Return the prices of all billing periods with data."""
    return [
        Tariff(_hour(period.start, 0, time_zone), rates.get(period.start))
        for period in sorted(history, key=lambda item: item.start)
        if period.months
    ]


def _period_at(tariffs: list[Tariff], moment: datetime) -> int:
    """Return the index of the billing period, -1 before the first one."""
    return bisect_right(tariffs, moment, key=lambda tariff: tariff.start) - 1


def price_points(
    points: list[Point], tariffs: list[Tariff], rate: float
) -> list[Point]:
    """Turn consumption into costs.

    ``rate`` is the price of billing periods for which none was entered.
    """
    priced: list[Point] = []
    before = total = 0.0
    for point in points:
        entered = tariffs[_period_at(tariffs, point.start)].rate if tariffs else None
        price = rate if entered is None else entered
        total += (point.total - before) * price
        before = point.total
        priced.append(replace(point, state=point.state * price, total=total))
    return priced


def signature(statistic_id: str, points: list[Point]) -> str:
    """Identify a history that has been written."""
    text = f"{statistic_id}|" + "|".join(
        f"{point.start.timestamp():.0f}:{point.total:.6f}" for point in points
    )
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def point_at(points: list[Point], moment: datetime) -> Point | None:
    """Return the last known value at a moment."""
    index = bisect_right(points, moment, key=lambda point: point.start)
    return points[index - 1] if index else None


def total_at(points: list[Point], moment: datetime) -> float:
    """Return the total that was reached at a moment."""
    point = point_at(points, moment)
    return point.total if point else 0.0


def _same(stored: float | None, wanted: float | None) -> bool:
    """Compare two values of the statistics."""
    if stored is None or wanted is None:
        return stored is wanted
    return abs(stored - wanted) <= _EPSILON


def _read(hass: HomeAssistant, statistic_id: str) -> _Stored | None:
    """Read what the recorder has. Runs in the executor of the recorder."""
    if not (found := get_metadata(hass, statistic_ids={statistic_id})):
        return None
    metadata = found[statistic_id][1]
    last = get_last_short_term_statistics(
        hass, 1, statistic_id, False, {"state", "sum"}
    ).get(statistic_id)
    if not last:
        return None
    unit_class, unit = metadata["unit_class"], metadata["unit_of_measurement"]
    rows = statistics_during_period(
        hass,
        dt_util.utc_from_timestamp(0),
        None,
        {statistic_id},
        "hour",
        {unit_class: unit} if unit_class and unit else None,
        {"state", "sum"},
    ).get(statistic_id, [])
    return metadata, dict(last[0]), [dict(row) for row in rows]


def _converted(points: list[Point], unit: str, wanted: str) -> list[Point]:
    """Convert to the unit in which the statistics are stored."""
    if unit == wanted:
        return points
    for converter in _CONVERTERS:
        if unit in converter.VALID_UNITS and wanted in converter.VALID_UNITS:
            convert = converter.converter_factory(unit, wanted)
            return [
                replace(point, state=convert(point.state), total=convert(point.total))
                for point in points
            ]
    raise ValueError("incompatible unit")


def _position(points: list[Point], moment: datetime, state: float) -> float:
    """Return the total that belongs to a state of an earlier sensor.

    The add-ons may already include an estimate for the running month, so the
    state can be higher than the last known point. A much lower state belongs to
    a billing period that has started after this point.
    """
    if not (point := point_at(points, moment)):
        return state
    base = point.total - point.state
    if state < point.state / 2:
        base = point.total
    return base + state


async def _async_join(
    hass: HomeAssistant,
    statistic_id: str,
    points: list[Point],
    last: dict[str, Any],
    unit: str,
    created: datetime,
) -> Result:
    """Continue older statistics without a jump.

    If the new sensor starts with a lower value, the recorder may take that for
    a new cycle of the meter and would count the whole value again. Only
    statistics since the change are corrected. That is checked again later.
    """
    instance = get_instance(hass)
    before = await instance.async_add_executor_job(
        _read_before, hass, statistic_id, created
    )
    if before is None:
        return Result.KEPT
    moment, state, total = before
    # An earlier sensor only knew the readings.
    readings = [point for point in points if point.reading]
    expected = total + points[-1].total - _position(readings, moment, state)
    offset = expected - last["sum"]
    if abs(offset) <= _EPSILON:
        return Result.KEPT
    start = created.replace(
        minute=created.minute - created.minute % 5, second=0, microsecond=0
    )
    instance.async_adjust_statistics(statistic_id, start, offset, unit)
    _LOGGER.debug("Joined the statistics of %s", statistic_id)
    return Result.PENDING


def _read_before(
    hass: HomeAssistant, statistic_id: str, created: datetime
) -> tuple[datetime, float, float] | None:
    """Return the last statistics of the earlier sensor.

    The moment is when the sensor got its last state. If the add-on has not read
    the portal for a long time, that state belongs to an earlier month.
    """
    metadata = get_metadata(hass, statistic_ids={statistic_id})[statistic_id][1]
    unit_class, unit = metadata["unit_class"], metadata["unit_of_measurement"]
    units = {unit_class: unit} if unit_class and unit else None
    rows: list[Any] = []
    # Short-term statistics are newer, but only kept for some days.
    for period, length in (("hour", 3600), ("5minute", 300)):
        rows += [
            row
            for row in statistics_during_period(
                hass,
                dt_util.utc_from_timestamp(0),
                created,
                {statistic_id},
                period,  # type: ignore[arg-type]
                units,
                {"state", "sum"},
            ).get(statistic_id, [])
            if row["start"] + length <= created.timestamp()
            and row.get("state") is not None
            and row.get("sum") is not None
        ]
    if not rows:
        return None
    state, total = rows[-1]["state"], rows[-1]["sum"]
    unchanged = takewhile(lambda row: _same(row["state"], state), reversed(rows))
    moment = min(row["start"] for row in unchanged)
    return dt_util.utc_from_timestamp(moment), state, total


@dataclass(frozen=True, slots=True)
class Booked:
    """What needs no more work in the statistics of a cost sensor.

    ``until`` is the last month that is finished. What Home Assistant has booked
    after ``since`` belongs to later months. Both are timestamps.
    """

    until: float
    since: float

    @classmethod
    def from_mark(cls, mark: str | None) -> Booked | None:
        """Restore from storage. Version 0.2 may have replaced it by another mark."""
        until, _, since = (mark or "").partition(":")
        try:
            return cls(float(until), float(since))
        except ValueError:
            return None

    def as_mark(self) -> str:
        """Return what is stored."""
        return f"{self.until:.0f}:{self.since:.0f}"


def _in_meter_at_start(
    costs: list[dict[str, Any]],
    last_cost: dict[str, Any],
    rate: float,
    meter: _Stored,
    unit: str,
    points: list[Point],
    created: datetime,
) -> list[Point]:
    """Return the history that the meter had when its cost sensor started.

    Home Assistant books every later month itself as soon as it is published, so
    adding it would count it twice. ``last_cost`` is used without hourly rows.
    """
    metadata, last, rows = meter
    # Rows that were added are at the first point or in the last hour of a day.
    known = {point.start.timestamp() for point in points}
    first_cost = next(
        (
            row
            for row in costs
            if row["start"] not in known
            and dt_util.as_local(dt_util.utc_from_timestamp(row["start"])).hour != 23
        ),
        last_cost,
    )
    started = first_cost["start"] - first_cost["start"] % 3600
    moment = dt_util.utc_from_timestamp(started)
    state = next((row["state"] for row in rows if row["start"] == started), None)
    if state is None and (not rows or rows[-1]["start"] < started):
        # The first hour is not over yet.
        state, first_cost = last["state"], last_cost
    # Both have the values at the end of the hour. What is booked by then was
    # published after the start.
    booked = first_cost["state"] or 0.0
    # Older rows may have been rewritten and no longer show the earlier state.
    if state is not None and moment >= created - timedelta(hours=1):
        stored_unit = metadata["unit_of_measurement"] or ""
        shown: float | None = None
        for point, stored in zip(
            reversed(points),
            reversed(_converted(points, unit, stored_unit)),
            strict=True,
        ):
            if not point.reading or point.start > moment:
                continue
            if shown is None and _same(stored.state, state):
                shown = point.total
            if shown is not None and _same((shown - point.total) * rate, booked):
                return [item for item in points if item.start <= point.start]
    # The month before may have been published later, so it is left out.
    first = dt_util.as_local(moment).replace(day=1, hour=0)
    first = (first - timedelta(days=1)).replace(day=1)
    return [point for point in points if point.start < first]


def _not_shown(
    meter: _Stored,
    unit: str,
    points: list[Point],
    booked: Booked,
) -> set[float]:
    """Return the start of new points that the meter has never shown.

    If several months appear at once in a new billing period, the meter goes on
    with the new reading. The end of the period before is never booked.
    """
    metadata, _, rows = meter
    stored_unit = metadata["unit_of_measurement"] or ""
    known = {point.start.timestamp() for point in points}
    shown = [
        row["state"]
        for row in rows
        if row["start"] > booked.since and row["start"] not in known
    ]
    period = points[-1].total - points[-1].state
    missed: set[float] = set()
    for point, stored in zip(
        reversed(points), reversed(_converted(points, unit, stored_unit)), strict=True
    ):
        start = point.start.timestamp()
        if point.total > period + _EPSILON:
            continue
        if start <= booked.until or (
            point.reading and any(_same(state, stored.state) for state in shown)
        ):
            break
        missed.add(start)
    return missed


def _new_in_marked_hour(
    meter: _Stored,
    unit: str,
    points: list[Point],
    booked: Booked,
) -> bool:
    """Return if a new month was published in the hour of the mark.

    The hourly row does not tell what was booked before and after the mark.
    """
    metadata, _, rows = meter
    state = next((row["state"] for row in rows if row["start"] == booked.since), None)
    if state is None:
        return False
    return any(
        stored.reading
        and stored.start.timestamp() > booked.until
        and _same(stored.state, state)
        for stored in _converted(points, unit, metadata["unit_of_measurement"] or "")
    )


def _place_new_costs(
    hass: HomeAssistant,
    metadata: StatisticMetaData,
    points: list[Point],
    rows: list[dict[str, Any]],
    last: dict[str, Any],
    booked: Booked,
    missed: set[float],
) -> Result:
    """Move what was booked for new months to these months.

    The amounts stay the same, so an earlier price is kept. The current price is
    only used for months that Home Assistant has missed.
    """
    new: list[tuple[Point, float]] = []
    previous = 0.0
    for point in points:
        if point.start.timestamp() > booked.until:
            new.append((point, point.total - previous))
        previous = point.total
    starts = {point.start.timestamp() for point, _ in new}

    # Split the total into what stays and what was booked for the new months.
    stored: list[tuple[dict[str, Any], float]] = []
    placed: set[float] = set()
    kept = before = 0.0
    for row in rows:
        if row["sum"] is None:
            continue
        change, before = row["sum"] - before, row["sum"]
        if row["start"] in starts and abs(change) > _EPSILON:
            # Done by an earlier attempt.
            placed.add(row["start"])
            kept += change
        elif row["start"] <= booked.since:
            kept += change
        stored.append((row, kept))
    live = last["sum"] - kept
    new = [item for item in new if item[0].start.timestamp() not in placed]
    starts -= placed
    expected = sum(amount for _, amount in new)
    if expected <= _EPSILON:
        return Result.DONE

    if abs(live) <= _EPSILON:
        # There was no cost sensor, or Home Assistant was not running.
        missed = starts
    shift = sum(amount for point, amount in new if point.start.timestamp() in missed)
    factor = live / (expected - shift) if expected - shift > _EPSILON else 1.0
    amounts = [
        (start, amount if start in missed else amount * factor)
        for start, amount in ((point.start.timestamp(), item) for point, item in new)
    ]

    def added(moment: float) -> float:
        return sum(amount for start, amount in amounts if start <= moment)

    first = new[0][0].start
    statistics: list[StatisticData] = []
    for row, kept in stored:
        wanted = kept + added(row["start"])
        current = row["sum"] + (shift if row["start"] >= first.timestamp() else 0.0)
        if abs(wanted - current) > _EPSILON:
            start = dt_util.utc_from_timestamp(row["start"])
            statistics.append({"start": start, "state": row["state"], "sum": wanted})
    existing = [row["start"] for row, _ in stored]
    for point, _ in new:
        moment = point.start.timestamp()
        index = bisect_right(existing, moment)
        if index and existing[index - 1] == moment:
            continue
        kept = stored[index - 1][1] if index else 0.0
        statistics.append(
            {"start": point.start, "state": point.state, "sum": kept + added(moment)}
        )
    if shift:
        get_instance(hass).async_adjust_statistics(
            metadata["statistic_id"],
            first,
            shift,
            metadata["unit_of_measurement"] or "",
        )
    async_import_statistics(hass, metadata, statistics)
    return Result.WRITTEN


async def async_add_costs(
    hass: HomeAssistant,
    cost_id: str,
    meter_id: str,
    unit: str,
    rate: float,
    points: list[Point],
    tariffs: list[Tariff],
    created: datetime,
    booked: Booked | None,
) -> tuple[Result, Booked | None]:
    """Add costs of missing and new months, keep everything else.

    Billing periods with an entered price are calculated again. Return the result and
    what is finished now.
    """
    if not points:
        return Result.DONE, booked
    instance = get_instance(hass)
    # What was handed over before must not be corrected twice.
    await instance.async_block_till_done()
    costs = await instance.async_add_executor_job(_read, hass, cost_id)
    meter = await instance.async_add_executor_job(_read, hass, meter_id)
    if costs is None or meter is None or not _is_recorded(hass, cost_id, costs[1]):
        return Result.PENDING, booked
    metadata, last, rows = costs
    if metadata["unit_of_measurement"] != hass.config.currency:
        return Result.INCOMPATIBLE, booked

    earlier = _in_meter_at_start(rows, last, rate, meter, unit, points, created)
    result = _fill_missing_costs(
        hass, metadata, price_points(earlier, tariffs, rate), rows, last
    )
    newest = points[-1].start.timestamp()
    if result is Result.DONE and booked:
        missed = _not_shown(meter, unit, points, booked)
        since = booked.since
        if _new_in_marked_hour(meter, unit, points, booked):
            since -= 1
        result = _place_new_costs(
            hass,
            metadata,
            # Home Assistant has booked them with its own price.
            price_points(points, [], rate),
            rows,
            last,
            replace(booked, since=since),
            missed,
        )
    if result is not Result.DONE:
        return result, booked
    if booked:
        booked = Booked(max(booked.until, newest), max(booked.since, newest))
    else:
        # What was booked until now stays where it is.
        booked = Booked(newest, last["start"] - last["start"] % 3600)
    if any(tariff.rate is not None for tariff in tariffs):
        result = await _async_apply_tariffs(
            hass, cost_id, costs, meter, unit, rate, points, tariffs, created
        )
    return result, booked


def _booked_for(
    index: int,
    start: float,
    state: float | None,
    live: bool,
    readings: list[list[tuple[float, float]]],
) -> int:
    """Return the billing period to which costs in an hour belong, -1 if unknown.

    The last month of a period is published in the next one, and Home Assistant books
    it then. ``state`` is what the meter has shown, ``live`` if its cost sensor went up
    by these costs. ``readings`` are the times and values of the months in each period.
    """
    if dt_util.as_local(dt_util.utc_from_timestamp(start)).hour == 23:
        # This integration writes costs into the last hour of a day.
        if live and index and _same(readings[index - 1][-1][1], state):
            return index - 1
        return index
    if start < readings[index][0][0]:
        # No month of this period was over.
        return index - 1
    for period in (index, index - 1):
        if period >= 0 and any(
            moment <= start and _same(value, state)
            for moment, value in readings[period]
        ):
            return period
    return index


async def _async_apply_tariffs(
    hass: HomeAssistant,
    cost_id: str,
    costs: _Stored,
    meter: _Stored,
    unit: str,
    rate: float,
    points: list[Point],
    tariffs: list[Tariff],
    created: datetime,
) -> Result:
    """Calculate the billing periods with an entered price, keep the other ones.

    What was booked in January for December belongs to the year before. If only one of
    both has a price, it must neither count twice nor get lost.
    """
    metadata, last, rows = costs
    booked = [row for row in rows if row["sum"] is not None]
    if abs(last["sum"] - (booked[-1]["sum"] if booked else 0.0)) > _EPSILON:
        # Something was booked in this hour, which has no row yet.
        return Result.PENDING
    readings: list[list[tuple[float, float]]] = [[] for _ in tariffs]
    stored_unit = meter[0]["unit_of_measurement"] or ""
    for point, stored in zip(
        points, _converted(points, unit, stored_unit), strict=True
    ):
        if point.reading and point is not points[0]:
            readings[_period_at(tariffs, point.start)].append(
                (point.start.timestamp(), stored.state)
            )
    shown = {row["start"]: row["state"] for row in meter[2]}
    since = created.timestamp() - 3600

    amounts: dict[float, float] = {}
    total = state = 0.0
    for row in booked:
        start: float = row["start"]
        amount, total = row["sum"] - total, row["sum"]
        increase, state = (row["state"] or 0.0) - state, row["state"] or 0.0
        index = _period_at(tariffs, dt_util.utc_from_timestamp(start))
        if not amount or index < 0:
            continue
        live = start > since and _same(amount, increase)
        period = _booked_for(index, start, shown.get(start), live, readings)
        if period >= 0:
            if tariffs[period].rate is not None:
                continue
            if period != index and tariffs[index].rate is not None:
                start = readings[period][-1][0]
        amounts[start] = amounts.get(start, 0.0) + amount
    states = {row["start"]: row["state"] for row in booked}
    total = 0.0
    for point in price_points(points, tariffs, rate):
        amount, total = point.total - total, point.total
        if tariffs[_period_at(tariffs, point.start)].rate is not None:
            amounts[point.start.timestamp()] = amount
            states.setdefault(point.start.timestamp(), point.state)

    total = 0.0
    wanted: list[Point] = []
    for start, amount in sorted(amounts.items()):
        total += amount
        wanted.append(
            Point(dt_util.utc_from_timestamp(start), states.get(start, 0.0), total)
        )
    return await async_write_history(
        hass,
        cost_id,
        metadata["unit_of_measurement"] or "",
        wanted,
        created,
        rewrite=True,
        cost=True,
        found=costs,
    )


def _is_recorded(hass: HomeAssistant, entity_id: str, last: dict[str, Any]) -> bool:
    """Return if the statistics already contain the current state of a sensor."""
    state = hass.states.get(entity_id)
    try:
        current = float(state.state) if state else None
    except ValueError:
        return False
    if current is None or last["state"] is None or last["sum"] is None:
        return False
    return abs(last["state"] - current) <= max(_EPSILON, abs(current) * _EPSILON)


def _fill_missing_costs(
    hass: HomeAssistant,
    metadata: StatisticMetaData,
    points: list[Point],
    rows: list[dict[str, Any]],
    last: dict[str, Any],
) -> Result:
    """Add only months without cost records, preserving even zero-cost months."""

    def month(moment: datetime) -> tuple[int, int]:
        local = dt_util.as_local(moment)
        return local.year, local.month

    occupied = {
        month(dt_util.utc_from_timestamp(row["start"])) for row in [*rows, last]
    }
    # Each gap adds a constant to later sums, not to later monthly expenses.
    # Group adjacent missing months so the recorder shifts each gap only once.
    stored = [row for row in rows if row["sum"] is not None]
    starts = [row["start"] for row in stored]
    shifts: dict[int, float] = {}
    additions: list[StatisticData] = []
    offset = previous = 0.0
    for point in points:
        delta = point.total - previous
        previous = point.total
        if month(point.start) in occupied:
            continue
        index = bisect_right(starts, point.start.timestamp())
        base = stored[index - 1]["sum"] if index else 0.0
        offset += delta
        shifts[index] = shifts.get(index, 0.0) + delta
        additions.append(
            {"start": point.start, "state": point.state, "sum": base + offset}
        )
    if not additions:
        return Result.DONE

    instance = get_instance(hass)
    for index, amount in shifts.items():
        if amount:
            start = starts[index] if index < len(starts) else last["start"]
            instance.async_adjust_statistics(
                metadata["statistic_id"],
                dt_util.utc_from_timestamp(start).replace(minute=0),
                amount,
                metadata["unit_of_measurement"] or "",
            )
    async_import_statistics(hass, metadata, additions)
    return Result.WRITTEN


async def async_write_history(
    hass: HomeAssistant,
    statistic_id: str,
    unit: str,
    points: list[Point],
    created: datetime,
    *,
    rewrite: bool,
    cost: bool = False,
    found: _Stored | None = None,
) -> Result:
    """Bring the statistics of a sensor in line with the known history.

    ``created`` is when this integration was set up. Older statistics belong to
    something else, e.g. the add-on. They are only changed with ``rewrite``.
    Months before the first point are not known to the portal (anymore). They always
    stay as they are and the known total continues them. ``found`` is what was just
    read, if the points were made from it.
    """
    if not points:
        return Result.DONE
    instance = get_instance(hass)
    if found is None:
        # What was handed over before must not be corrected twice.
        await instance.async_block_till_done()
        found = await instance.async_add_executor_job(_read, hass, statistic_id)
    if found is None:
        return Result.PENDING
    metadata, last, rows = found
    stored_unit = metadata["unit_of_measurement"] or ""
    try:
        points = _converted(points, unit, stored_unit)
    except ValueError:
        return Result.INCOMPATIBLE

    newest = points[-1]
    if last["state"] is None or last["sum"] is None:
        return Result.PENDING
    # Energy starts counting costs at setup, not at the start of the billing
    # period, so the state of a cost sensor is not the one of the last point.
    if cost:
        if not _is_recorded(hass, statistic_id, last):
            return Result.PENDING
    elif abs(last["state"] - newest.state) > max(
        _EPSILON, abs(newest.state) * _EPSILON
    ):
        return Result.PENDING

    first_known = points[0].start.timestamp()
    unknown = [row for row in rows if row["start"] < first_known]
    base = next((row["sum"] for row in reversed(unknown) if row["sum"] is not None), 0)
    unshifted = points
    points = [replace(point, total=point.total + base) for point in points]
    newest = points[-1]

    known = {point.start.timestamp() for point in points}
    old_until = (created - timedelta(hours=1)).timestamp()
    offset = newest.total - last["sum"]
    corrections: list[StatisticData] = []
    recorded: dict[float, float] = {}
    changes_old = False
    for row in rows:
        if row["sum"] is None:
            continue
        start = dt_util.utc_from_timestamp(row["start"])
        is_unknown = row["start"] < first_known
        expected = row["sum"] if is_unknown else total_at(points, start)
        is_old = row["start"] < old_until
        if not is_old and row["state"] is not None:
            recorded[row["start"]] = row["state"]
        # A constant shift would be harmless, but it is a change, too.
        if is_old and abs(row["sum"] - expected) > _EPSILON:
            changes_old = True
        if row["start"] not in known and abs(row["sum"] + offset - expected) > _EPSILON:
            # States that this sensor had are kept.
            state = row["state"]
            if is_old and not is_unknown:
                point = point_at(points, start)
                state = point.state if point else 0.0
            corrections.append({"start": start, "state": state, "sum": expected})
    if changes_old and not rewrite:
        return await _async_join(
            hass, statistic_id, unshifted, last, stored_unit, created
        )

    statistics: list[StatisticData] = [
        {
            "start": point.start,
            "state": point.state
            if point.reading
            else recorded.get(point.start.timestamp(), point.state),
            "sum": point.total,
        }
        for point in points
    ]
    stored = {row["start"]: row for row in rows}
    if (
        abs(offset) <= _EPSILON
        and not corrections
        and all(
            (existing := stored.get(item["start"].timestamp()))
            and _same(existing["state"], item["state"])
            and _same(existing["sum"], item["sum"])
            for item in statistics
        )
    ):
        return Result.DONE

    if abs(offset) > _EPSILON:
        first = min([last["start"], *(row["start"] for row in rows)])
        instance.async_adjust_statistics(
            statistic_id,
            # Short-term statistics may start earlier than the first full hour.
            dt_util.utc_from_timestamp(first) - timedelta(hours=1),
            offset,
            stored_unit,
        )
    statistics += corrections
    async_import_statistics(
        hass,
        {
            "mean_type": StatisticMeanType.NONE,
            "has_sum": True,
            "name": None,
            "source": "recorder",
            "statistic_id": statistic_id,
            "unit_class": metadata["unit_class"],
            "unit_of_measurement": metadata["unit_of_measurement"],
        },
        statistics,
    )
    _LOGGER.debug("Wrote %d statistics for %s", len(statistics), statistic_id)
    return Result.WRITTEN


async def async_write_measurements(
    hass: HomeAssistant,
    statistic_id: str,
    values: dict[date, float],
    time_zone: tzinfo,
) -> Result:
    """Add earlier values of a sensor that measures, e.g. a percentage.

    The values are put into the last hour of each month, but only before the
    first statistics from somewhere else. So these are never changed.
    """
    if not values:
        return Result.DONE
    hours = {_hour(day, 23, time_zone): value for day, value in values.items()}
    own = {start.timestamp() for start in hours}

    def _read_means() -> tuple[StatisticMetaData, float, dict[float, Any]] | None:
        if not (found := get_metadata(hass, statistic_ids={statistic_id})):
            return None
        rows = statistics_during_period(
            hass,
            dt_util.utc_from_timestamp(0),
            None,
            {statistic_id},
            "hour",
            None,
            {"mean"},
        ).get(statistic_id, [])
        first = next((row["start"] for row in rows if row["start"] not in own), 0)
        if not first:
            return None
        return (
            found[statistic_id][1],
            first,
            {row["start"]: row["mean"] for row in rows},
        )

    instance = get_instance(hass)
    await instance.async_block_till_done()
    found = await instance.async_add_executor_job(_read_means)
    if found is None:
        return Result.PENDING
    metadata, first, stored = found
    if metadata["has_sum"] or metadata["mean_type"] is StatisticMeanType.NONE:
        return Result.INCOMPATIBLE
    statistics: list[StatisticData] = [
        {"start": start, "mean": value, "min": value, "max": value}
        for start, value in sorted(hours.items())
        if start.timestamp() < first
    ]
    if all(
        _same(stored.get(item["start"].timestamp()), item["mean"])
        for item in statistics
    ):
        return Result.DONE
    async_import_statistics(
        hass,
        {
            "mean_type": metadata["mean_type"],
            "has_sum": False,
            "name": None,
            "source": "recorder",
            "statistic_id": statistic_id,
            "unit_class": metadata["unit_class"],
            "unit_of_measurement": metadata["unit_of_measurement"],
        },
        statistics,
    )
    return Result.WRITTEN


def measurement_signature(statistic_id: str, values: dict[date, float]) -> str:
    """Identify measurements that have been written."""
    text = f"{statistic_id}|" + "|".join(
        f"{day}:{value:.3f}" for day, value in sorted(values.items())
    )
    return hashlib.sha256(text.encode()).hexdigest()[:16]
