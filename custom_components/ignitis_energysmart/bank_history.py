"""Write the rebuilt stored-energy curve into the stored-energy sensor's statistics."""

from __future__ import annotations

from datetime import datetime, timedelta
import logging

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_import_statistics,
    statistics_during_period,
)
from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .bank import (
    Flow,
    current_month_tail,
    hour_floor,
    month_label,
    read_table,
    rebuild,
    tail_applies,
    unclosed_newest,
)
from .const import DOMAIN, STAT_EXPORT, STAT_IMPORT
from .coordinator import EnergySmartCoordinator
from .statistics import statistic_id

_LOGGER = logging.getLogger(__name__)


class BankHistoryError(Exception):
    """Reason the history could not be written; ``args[0]`` is a translation key."""


def _next(month: tuple[int, int]) -> tuple[int, int]:
    return (month[0] + 1, 1) if month[1] == 12 else (month[0], month[1] + 1)


async def _flows(hass: HomeAssistant, object_id: str, start: datetime, end: datetime) -> list[Flow]:
    ids = {kind: statistic_id(kind, object_id) for kind in (STAT_IMPORT, STAT_EXPORT)}
    rows = await get_instance(hass).async_add_executor_job(
        statistics_during_period, hass, start, end, set(ids.values()), "hour", None, {"state"}
    )
    imported = {r["start"]: float(r.get("state") or 0.0) for r in rows.get(ids[STAT_IMPORT], [])}
    exported = {r["start"]: float(r.get("state") or 0.0) for r in rows.get(ids[STAT_EXPORT], [])}
    return [
        Flow(start=float(ts), imported=imported[ts], exported=exported.get(ts, 0.0))
        for ts in sorted(imported)
    ]


async def async_import_bank_history(
    hass: HomeAssistant, coordinator: EnergySmartCoordinator, text: str
) -> str:
    """Rebuild and import; returns a Markdown summary. Raises BankHistoryError."""
    now = dt_util.now()
    table, unread = read_table(text)
    # The open month reads 0 in ESO's table.
    anchors = {ym: value for ym, value in table.items() if ym < (now.year, now.month)}
    if not anchors:
        raise BankHistoryError("no_rows")

    registry = er.async_get(hass)
    unique_id = f"{coordinator.object_id}_stored_energy"
    entity_id = registry.async_get_entity_id("sensor", DOMAIN, unique_id)
    entry = registry.async_get(entity_id) if entity_id else None
    if entry is None:
        raise BankHistoryError("not_ready")
    # Never overwrite hours the live sensor has recorded itself.
    cutoff = hour_floor(entry.created_at.timestamp())

    first_year, first_month = min(anchors)
    start = datetime(first_year, first_month, 1, tzinfo=dt_util.get_default_time_zone())
    flows = await _flows(hass, coordinator.object_id, start - timedelta(days=1), now)
    if not flows:
        raise BankHistoryError("no_flows")

    remarks: list[str] = []
    unclosed = unclosed_newest(anchors, flows, coordinator.cycle)
    if unclosed:  # so does a month that ended a few days ago
        del anchors[unclosed]
        remarks.append(
            f"- {month_label(*unclosed)}: left out, the 0 kWh in the table means ESO has not "
            "closed the month yet; paste again once it shows a value"
        )
    if not anchors:
        raise BankHistoryError("no_rows")

    points, months = rebuild(anchors, flows, coordinator.cycle, before=cutoff)
    shares = [m.share for m in months if m.share is not None]
    last = max(anchors)
    if shares and tail_applies(last, now.date()):
        tail = current_month_tail(
            (last, anchors[last]), shares[-1], flows, coordinator.cycle, before=cutoff
        )
        points += tail
        if tail:
            remarks.append(
                f"- after {month_label(*last)}: {len(tail)} hours up to the sensor's own "
                f"history, kept share {shares[-1]:.1%} assumed"
            )
    elif shares and hour_floor(datetime(*_next(last), 1, tzinfo=now.tzinfo).timestamp()) < cutoff:
        remarks.append(
            f"- after {month_label(*last)}: nothing written; add the later month-ends to fill it"
        )
    if not points:
        raise BankHistoryError("no_flows")

    stats = [
        StatisticData(
            start=dt_util.utc_from_timestamp(ts),
            mean=round((a + b) / 2, 3),
            min=round(min(a, b), 3),
            max=round(max(a, b), 3),
        )
        for ts, a, b in sorted(points)
    ]
    metadata = StatisticMetaData(
        has_sum=False,
        mean_type=StatisticMeanType.ARITHMETIC,
        name=None,
        source="recorder",
        statistic_id=entity_id,
        unit_class="energy",
        unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
    )
    async_import_statistics(hass, metadata, stats)

    lines = [f"Wrote {len(stats)} hours of stored-energy history to `{entity_id}`.", ""]
    for m in months:
        label = month_label(m.year, m.month)
        if m.hours == 0 and m.note:
            lines.append(f"- {label}: {m.note}")
            continue
        share = f"kept share {m.share:.1%}" if m.share is not None else "share not measurable"
        extra = f" — {m.note}" if m.note else ""
        lines.append(f"- {label}: {m.start_balance:.0f} → {m.end_balance:.2f} kWh, {share}{extra}")
    lines += remarks
    if unread:
        lines += ["", "Rows not read (more than one number, or none, after the month):"]
        lines += [f"- `{row[:80]}`" for row in unread[:12]]
    _LOGGER.info("Imported %d hours of stored-energy history into %s", len(stats), entity_id)
    return "\n".join(lines)
