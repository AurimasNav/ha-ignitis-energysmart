"""Turn the service's hourly records into hourly statistic points. No HA imports."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from itertools import pairwise
from typing import Any, NamedTuple
from zoneinfo import ZoneInfo

from .const import TIMEZONE

_TZ = ZoneInfo(TIMEZONE)


@dataclass(frozen=True)
class HourPoint:
    """One hour of grid energy (kWh) starting at ``start`` (aware, local time zone)."""

    start: datetime
    imported: float
    exported: float


def parse_hours(records: list[dict[str, Any]] | None) -> list[HourPoint]:
    """Parse ``data`` records (``startTime`` in local time, ``consumed``/``supplied``).

    Records come in time order. On the autumn clock change the local hour repeats;
    the second copy is placed after the first (``fold=1``) instead of being dropped
    or overwriting it. Records without a usable ``startTime`` are skipped.
    """
    points: list[HourPoint] = []
    seen: set[float] = set()
    previous: datetime | None = None
    for record in records or []:
        try:
            naive = datetime.strptime(str(record["startTime"]), "%Y-%m-%d %H:%M:%S")
        except (KeyError, TypeError, ValueError):
            continue
        start = naive.replace(tzinfo=_TZ)
        if previous is not None and start <= previous:
            start = naive.replace(tzinfo=_TZ, fold=1)
        stamp = start.timestamp()
        if stamp in seen:
            continue
        seen.add(stamp)
        previous = start
        points.append(
            HourPoint(
                start=start,
                imported=_kwh(record.get("consumed")),
                exported=_kwh(record.get("supplied")),
            )
        )
    points.sort(key=lambda p: p.start.timestamp())
    return points


class StoredHour(NamedTuple):
    """One hour already in the statistics: start timestamp, kWh and running sum."""

    start: float
    value: float | None
    total: float


def gap_days(hours: list[StoredHour]) -> tuple[date, date] | None:
    """The first and last local day with an hour missing between the stored ones."""
    missing = [
        stamp
        for hour, following in pairwise(hours)
        if following.start - hour.start > 3600
        for stamp in (hour.start + 3600, following.start - 3600)
    ]
    if not missing:
        return None
    return (
        datetime.fromtimestamp(min(missing), _TZ).date(),
        datetime.fromtimestamp(max(missing), _TZ).date(),
    )


def fill_gaps(hours: list[StoredHour], values: dict[float, float]) -> list[StoredHour]:
    """Put the missing hours found in ``values`` between the stored ones.

    Returns the hours to write, from the first one added to the newest, or nothing when
    none was added. The sums after an added hour move up by its energy; they are not
    counted anew, so a sum the user has adjusted stays adjusted.
    """
    result: list[StoredHour] = []
    added = 0.0
    for hour, following in pairwise(hours):
        stamp = hour.start + 3600
        while stamp < following.start:
            if stamp in values:
                added += values[stamp]
                result.append(StoredHour(stamp, values[stamp], hour.total + added))
            stamp += 3600
        if result:
            result.append(following._replace(total=following.total + added))
    return result


def _kwh(value: Any) -> float:
    try:
        return abs(float(value)) if value is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


def last_complete_day(summary: dict[str, Any] | None) -> date | None:
    """The last day the service has published in full (``summary.last_date``)."""
    raw = (summary or {}).get("last_date")
    try:
        return date.fromisoformat(str(raw))
    except ValueError:
        return None


def hourly_data_start(summary: dict[str, Any] | None) -> date | None:
    """The first day with hourly data (``summary.data_range_by_interval.hour.min``)."""
    try:
        raw = summary["data_range_by_interval"]["hour"]["min"]  # type: ignore[index]
        return date.fromisoformat(str(raw))
    except (KeyError, TypeError, ValueError):
        return None
