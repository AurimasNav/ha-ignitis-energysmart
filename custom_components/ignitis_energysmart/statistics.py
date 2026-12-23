"""Hourly grid import/export as external long-term statistics.

Each run continues from the last hour already stored (its running sum included),
so the first run backfills everything the service has and later runs add only
the newly published days. Only complete days are written. A day the service
publishes after later ones leaves a gap; recent gaps are asked for again on each run.
"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
import logging

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    get_last_statistics,
    statistics_during_period,
)
from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .api import EnergySmartAuthError, EnergySmartError
from .const import (
    CONF_OBJECT_NAME,
    DOMAIN,
    HISTORY_CHUNK_DAYS,
    HISTORY_FALLBACK_START,
    HISTORY_RECHECK_DAYS,
    HISTORY_REQUEST_GAP,
    STAT_EXPORT,
    STAT_IMPORT,
)
from .coordinator import EnergySmartCoordinator
from .history import HourPoint, StoredHour, fill_gaps, gap_days, parse_hours

_LOGGER = logging.getLogger(__name__)

_NAMES = {STAT_IMPORT: "grid import", STAT_EXPORT: "grid export"}


def statistic_id(kind: str, object_id: str) -> str:
    """External statistic id, e.g. ``ignitis_energysmart:grid_import_123456``."""
    return f"{DOMAIN}:{kind}_{object_id}"


def _value(point: HourPoint, kind: str) -> float:
    return point.imported if kind == STAT_IMPORT else point.exported


async def _stored_hours(hass: HomeAssistant, stat_id: str) -> list[StoredHour]:
    """The newest stored hour and those of the HISTORY_RECHECK_DAYS before it, oldest first."""
    recorder = get_instance(hass)
    newest = await recorder.async_add_executor_job(
        get_last_statistics, hass, 1, stat_id, True, {"sum"}
    )
    if not newest or not newest.get(stat_id):
        return []
    since = dt_util.utc_from_timestamp(newest[stat_id][0]["start"]) - timedelta(
        days=HISTORY_RECHECK_DAYS
    )
    rows = await recorder.async_add_executor_job(
        statistics_during_period, hass, since, None, {stat_id}, "hour", None, {"state", "sum"}
    )
    return [
        StoredHour(float(row["start"]), row.get("state"), float(row.get("sum") or 0.0))
        for row in rows.get(stat_id, [])
    ]


async def _fill_gaps(
    coordinator: EnergySmartCoordinator,
    metadata: dict[str, StatisticMetaData],
    stored: dict[str, list[StoredHour]],
) -> None:
    """Ask again for the hours missing in ``stored``, and add the ones the service has now.

    Everything is fetched first and written in one go, so a failure leaves the gap as it
    was for the next run.
    """
    found = [days for hours in stored.values() if (days := gap_days(hours))]
    if not found:
        return
    day, end_day = min(first for first, _ in found), max(last for _, last in found)
    points: list[HourPoint] = []
    while day <= end_day:
        chunk_end = min(day + timedelta(days=HISTORY_CHUNK_DAYS - 1), end_day)
        try:
            body = await coordinator.async_usage(day, chunk_end)
        except EnergySmartError as err:
            _LOGGER.debug("Missing hours not filled in, trying again later: %s", err)
            return
        points += parse_hours(body.get("data"))
        day = chunk_end + timedelta(days=1)
        await asyncio.sleep(HISTORY_REQUEST_GAP)
    for kind, hours in stored.items():
        filled = fill_gaps(hours, {p.start.timestamp(): _value(p, kind) for p in points})
        if not filled:
            continue
        rows = [
            StatisticData(
                start=dt_util.utc_from_timestamp(hour.start), state=hour.value, sum=hour.total
            )
            for hour in filled
        ]
        async_add_external_statistics(coordinator.hass, metadata[kind], rows)
        _LOGGER.info("Filled in missing hours of %s", metadata[kind]["statistic_id"])
        stored[kind] = filled


async def async_import_history(coordinator: EnergySmartCoordinator) -> None:
    """Write every complete, not yet stored hour. Safe to call repeatedly."""
    hass = coordinator.hass
    data = coordinator.data
    if data is None or data.last_complete_day is None:
        return
    end_day: date = data.last_complete_day
    object_id = coordinator.object_id
    name = coordinator.config_entry.data.get(CONF_OBJECT_NAME) or object_id

    metadata: dict[str, StatisticMetaData] = {}
    stored: dict[str, list[StoredHour]] = {}
    for kind in (STAT_IMPORT, STAT_EXPORT):
        stat_id = statistic_id(kind, object_id)
        metadata[kind] = StatisticMetaData(
            has_sum=True,
            mean_type=StatisticMeanType.NONE,
            name=f"{name} {_NAMES[kind]} (Ignitis)",
            source=DOMAIN,
            statistic_id=stat_id,
            unit_class="energy",
            unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        )
        stored[kind] = await _stored_hours(hass, stat_id)
    await _fill_gaps(coordinator, metadata, stored)
    last: dict[str, tuple[float | None, float]] = {
        kind: (hours[-1].start, hours[-1].total) if hours else (None, 0.0)
        for kind, hours in stored.items()
    }

    starts = [start for start, _ in last.values()]
    if any(start is None for start in starts):
        day = data.hourly_start or HISTORY_FALLBACK_START
    else:
        resume = dt_util.utc_from_timestamp(min(starts) + 3600)  # type: ignore[type-var]
        day = dt_util.as_local(resume).date()
    if day > end_day:
        return

    _LOGGER.debug("Importing hourly grid data %s..%s", day, end_day)
    written = 0
    while day <= end_day:
        chunk_end = min(day + timedelta(days=HISTORY_CHUNK_DAYS - 1), end_day)
        try:
            body = await coordinator.async_usage(day, chunk_end)
        except EnergySmartAuthError:
            _LOGGER.warning("History import stopped: the sign-in needs renewing")
            return
        except EnergySmartError as err:
            _LOGGER.warning("History import stopped at %s: %s", day, err)
            return
        points = [p for p in parse_hours(body.get("data")) if p.start.date() <= chunk_end]
        for kind in (STAT_IMPORT, STAT_EXPORT):
            last_start, running = last[kind]
            rows: list[StatisticData] = []
            for point in points:
                if last_start is not None and point.start.timestamp() <= last_start:
                    continue
                value = _value(point, kind)
                running += value
                rows.append(StatisticData(start=point.start, state=value, sum=running))
            if rows:
                async_add_external_statistics(hass, metadata[kind], rows)
                last[kind] = (rows[-1]["start"].timestamp(), running)
                written += len(rows)
        day = chunk_end + timedelta(days=1)
        if day <= end_day:
            await asyncio.sleep(HISTORY_REQUEST_GAP)
    if written:
        _LOGGER.info("Imported %d hourly grid statistics up to %s", written, end_day)
