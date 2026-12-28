"""Helpers for tests with a real recorder database."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .common import (
    async_fire_time_changed,
    async_wait_recording_done,
    do_adhoc_statistics,
)


async def set_time(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, moment: datetime
) -> None:
    """Jump to a time without running timers."""
    freezer.move_to(moment)
    await hass.async_block_till_done()


async def compile_hour(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, hour: datetime
) -> None:
    """Let the recorder compile a full hour like it does in real life."""
    for minute in range(0, 60, 5):
        start = hour + timedelta(minutes=minute)
        if start >= datetime.now(UTC) - timedelta(minutes=5):
            freezer.move_to(start + timedelta(minutes=5, seconds=10))
        do_adhoc_statistics(hass, start=start)
    await async_wait_recording_done(hass)


async def run_timers(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Run the retries of the history writer.

    On a slow computer the recorder may not be ready for the first one.
    """
    for _ in range(2):
        freezer.tick(timedelta(seconds=400))
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
        await async_wait_recording_done(hass)


async def pass_time(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, minutes: int
) -> None:
    """Let time pass like in real life.

    There are statistics every five minutes, hourly ones only after a full hour,
    and the history writer retries in between.
    """
    for _ in range(minutes // 5):
        now = datetime.now(UTC)
        start = now.replace(minute=now.minute // 5 * 5, second=0, microsecond=0)
        freezer.move_to(start + timedelta(minutes=5, seconds=10))
        do_adhoc_statistics(hass, start=start)
        await async_wait_recording_done(hass)
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
        await async_wait_recording_done(hass)


async def rows(
    hass: HomeAssistant, entity_id: str, period: str = "hour"
) -> list[dict[str, float]]:
    """Return the long-term statistics."""
    await async_wait_recording_done(hass)
    found = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        datetime(2000, 1, 1, tzinfo=UTC),
        None,
        {entity_id},
        period,
        None,
        {"change", "state", "sum"},
    )
    return found.get(entity_id, [])


async def means(hass: HomeAssistant, entity_id: str) -> dict[str, float]:
    """Return the hourly mean values with their local time."""
    await async_wait_recording_done(hass)
    found = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        datetime(2000, 1, 1, tzinfo=UTC),
        None,
        {entity_id},
        "hour",
        None,
        {"mean"},
    )
    return {
        dt_util.as_local(dt_util.utc_from_timestamp(row["start"])).strftime(
            "%Y-%m-%d %H"
        ): round(row["mean"], 2)
        for row in found.get(entity_id, [])
    }


async def monthly(hass: HomeAssistant, entity_id: str) -> dict[str, float]:
    """Return the consumption per month as shown in the energy dashboard."""
    zone = hass.config.time_zone
    assert zone == "Europe/Berlin"
    return {
        dt_util.as_local(dt_util.utc_from_timestamp(row["start"])).strftime(
            "%Y-%m"
        ): round(row["change"], 3)
        for row in await rows(hass, entity_id, "month")
    }
