"""Data held by the coordinator, including its storage format."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from .api import Comparison, RoomValue


def _days_to_json(values: dict[date, float]) -> dict[str, float]:
    """Make the days usable as JSON keys."""
    return {day.isoformat(): value for day, value in values.items()}


def _days_from_json(values: dict[str, Any]) -> dict[date, float]:
    """Restore the days."""
    return {date.fromisoformat(day): float(value) for day, value in values.items()}


def last_month(months: dict[date, float], start: date) -> float | None:
    """Return the consumption of the last month from cumulated values."""
    if not months:
        return None
    last = max(months)
    if (last.year, last.month) == (start.year, start.month):
        return months[last]
    before = months.get(last.replace(day=1) - timedelta(days=1))
    # A gap would add the consumption of more than one month.
    return None if before is None else round(months[last] - before, 6)


def _difference(value: float | None, part: float | None) -> float | None:
    """Return the rest without a part, never less than nothing."""
    if value is None or part is None:
        return None
    return max(0.0, round(value - part, 6))


@dataclass(slots=True)
class PeriodHistory:
    """Cumulated month end values of one billing period."""

    start: date
    end: date
    months: dict[date, float]

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON serializable dict."""
        return {
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "months": _days_to_json(self.months),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PeriodHistory:
        """Restore from storage."""
        return cls(
            date.fromisoformat(data["start"]),
            date.fromisoformat(data["end"]),
            _days_from_json(data["months"]),
        )


@dataclass(slots=True)
class MeterData:
    """Current state and history of one meter."""

    unit_code: str
    unit_label: str
    value: float | None
    as_of: date | None = None
    previous_year: float | None = None
    forecast: float | None = None
    comparison: Comparison | None = None
    projections: dict[date, float] = field(default_factory=dict)
    # Consumption of the last published month alone
    last_month: float | None = None
    # Comparison of the last published month alone
    month_comparison: Comparison | None = None
    # Newest period last.
    history: list[PeriodHistory] = field(default_factory=list)
    # First day of the billing period of the value
    start: date | None = None

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON serializable dict."""
        return {
            "unit_code": self.unit_code,
            "unit_label": self.unit_label,
            "value": self.value,
            "as_of": self.as_of.isoformat() if self.as_of else None,
            "previous_year": self.previous_year,
            "forecast": self.forecast,
            "comparison": asdict(self.comparison) if self.comparison else None,
            "projections": _days_to_json(self.projections),
            "last_month": self.last_month,
            "month_comparison": (
                asdict(self.month_comparison) if self.month_comparison else None
            ),
            "history": [period.as_dict() for period in self.history],
            "start": self.start.isoformat() if self.start else None,
        }

    def month_estimate(self, today: date) -> float | None:
        """Return the portal's estimate for the month of a day."""
        month_end = next(
            (
                day
                for day in self.projections
                if (day.year, day.month) == (today.year, today.month)
            ),
            None,
        )
        if month_end is None:
            return None
        before = [day for day in self.projections if day < month_end]
        start = self.projections[max(before)] if before else 0.0
        return round(self.projections[month_end] - start, 6)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MeterData:
        """Restore from storage."""
        comparison = data["comparison"]
        month = data.get("month_comparison")
        return cls(
            data["unit_code"],
            data["unit_label"],
            data["value"],
            date.fromisoformat(data["as_of"]) if data["as_of"] else None,
            data["previous_year"],
            data["forecast"],
            Comparison(**comparison) if comparison else None,
            _days_from_json(data["projections"]),
            data.get("last_month"),
            Comparison(**month) if month else None,
            [PeriodHistory.from_dict(period) for period in data["history"]],
            date.fromisoformat(data["start"]) if data.get("start") else None,
        )


@dataclass(slots=True)
class UnitData:
    """Everything known about one flat."""

    unit_id: str
    as_of: date
    # Meter key -> unit label, as offered by the portal.
    available: dict[str, str]
    meters: dict[str, MeterData]
    rooms: list[RoomValue] = field(default_factory=list)
    # Month end -> room key -> percentage of the flat since the start of the period.
    # Empty if the portal has no rooms for the month.
    room_shares: dict[date, dict[str, float]] = field(default_factory=dict)
    # Meter key -> month end -> comparison since the start of the period.
    # None means that the portal has no data for the month.
    comparisons: dict[str, dict[date, Comparison | None]] = field(default_factory=dict)
    # Month ends whose shares have to be read again. They stay valid until then.
    outdated_shares: set[date] = field(default_factory=set)

    def room_history(self, room: RoomValue, meter_key: str) -> list[PeriodHistory]:
        """Return the consumption of a room.

        Each month end has a share of its own, so the distribution of every
        single month is as exact as in the portal. The share is rounded, which
        could let a total drop a little in summer.
        """
        if not (meter := self.meters.get(meter_key)):
            return []
        history: list[PeriodHistory] = []
        for period in meter.history:
            months: dict[date, float] = {}
            highest = 0.0
            for day, value in sorted(period.months.items()):
                share = self.room_shares.get(day, {}).get(room.key)
                if share is not None:
                    highest = max(highest, round(value * share / 100, 3))
                    months[day] = highest
            history.append(PeriodHistory(period.start, period.end, months))
        return history

    def room_value(self, room: RoomValue, meter_key: str) -> float | None:
        """Return the consumption of a room in the current period."""
        meter = self.meters.get(meter_key)
        if not meter or meter.value is None or room.share is None:
            return None
        value = round(meter.value * room.share / 100, 3)
        history = self.room_history(room, meter_key)
        months = history[-1].months.values() if history else ()
        if self.as_of not in self.room_shares:
            # The rooms of the newest month could not be read, so this is the share
            # of an earlier one. Its value stays until the next update.
            return max(months, default=None)
        return max([value, *months])

    def without_hot_water(self, cold_key: str, hot_key: str) -> MeterData | None:
        """Return the cold water without the hot water, which the portal adds to it.

        Only months with both values count. A total never drops, even if the portal
        should assign the hot water to another month.
        """
        cold, hot = self.meters.get(cold_key), self.meters.get(hot_key)
        if not cold or not hot:
            return None
        result = MeterData(cold.unit_code, cold.unit_label, None)
        hot_months = {period.start: period.months for period in hot.history}
        for period in cold.history:
            months: dict[date, float] = {}
            highest = 0.0
            for day, value in sorted(period.months.items()):
                hot_value = hot_months.get(period.start, {}).get(day)
                if hot_value is not None:
                    highest = max(highest, round(value - hot_value, 6))
                    months[day] = highest
            result.history.append(PeriodHistory(period.start, period.end, months))
            if months:
                result.value = highest
                result.as_of = max(months)
                result.last_month = last_month(months, period.start)
                result.start = period.start
        # The history is not read if it is not wanted.
        if result.as_of or (cold.start, cold.as_of) != (hot.start, hot.as_of):
            return result
        result.as_of, result.start = cold.as_of, cold.start
        result.value = _difference(cold.value, hot.value)
        result.last_month = _difference(cold.last_month, hot.last_month)
        return result

    def comparison_history(self, meter_key: str) -> dict[date, float]:
        """Return the comparison in percent for each month end."""
        return {
            day: comparison.percent
            for day, comparison in self.comparisons.get(meter_key, {}).items()
            if comparison and comparison.percent is not None
        }

    def month_comparison_history(self, meter_key: str) -> dict[date, float]:
        """Return the comparison of single months in percent."""
        if not (meter := self.meters.get(meter_key)):
            return {}
        known = self.comparisons.get(meter_key, {})
        result: dict[date, float] = {}
        for period in meter.history:
            earlier: Comparison | None = None
            for index, day in enumerate(sorted(period.months)):
                comparison = known.get(day)
                if comparison and not comparison.follows(period.months[day]):
                    comparison = None
                # Without the month before the difference is unknown.
                if comparison and (index == 0 or earlier):
                    percent = comparison.minus(earlier).percent
                    if percent is not None:
                        result[day] = percent
                earlier = comparison
        return result

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON serializable dict."""
        return {
            "unit_id": self.unit_id,
            "as_of": self.as_of.isoformat(),
            "available": self.available,
            "meters": {key: meter.as_dict() for key, meter in self.meters.items()},
            "rooms": [asdict(room) for room in self.rooms],
            "room_shares": {
                day.isoformat(): shares for day, shares in self.room_shares.items()
            },
            "comparisons": {
                key: {
                    day.isoformat(): asdict(value) if value else None
                    for day, value in values.items()
                }
                for key, values in self.comparisons.items()
            },
            "outdated_shares": sorted(day.isoformat() for day in self.outdated_shares),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> UnitData:
        """Restore from storage."""
        return cls(
            data["unit_id"],
            date.fromisoformat(data["as_of"]),
            data["available"],
            {key: MeterData.from_dict(meter) for key, meter in data["meters"].items()},
            [RoomValue(**room) for room in data["rooms"]],
            {
                date.fromisoformat(day): shares
                for day, shares in data.get("room_shares", {}).items()
            },
            {
                key: {
                    date.fromisoformat(day): Comparison(**value) if value else None
                    for day, value in values.items()
                }
                for key, values in data.get("comparisons", {}).items()
            },
            {date.fromisoformat(day) for day in data.get("outdated_shares", [])},
        )


@dataclass(slots=True)
class BrunataData:
    """Data of all selected flats."""

    fetched_at: datetime
    # The options that decide what is fetched
    selection: list[Any]
    units: dict[str, UnitData]
    # Unique id of an entity -> signature of the history written to statistics.
    statistics: dict[str, str] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON serializable dict."""
        return {
            "fetched_at": self.fetched_at.isoformat(),
            "selection": self.selection,
            "units": [unit.as_dict() for unit in self.units.values()],
            "statistics": self.statistics,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BrunataData:
        """Restore from storage."""
        units = [UnitData.from_dict(unit) for unit in data["units"]]
        return cls(
            datetime.fromisoformat(data["fetched_at"]),
            data["selection"],
            {unit.unit_id: unit for unit in units},
            data["statistics"],
        )
