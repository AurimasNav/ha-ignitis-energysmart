"""Stored-energy history from ESO's month-end table. No Home Assistant imports.

mano.eso.lt (Vartojimas → *Sukauptas energijos kiekis*) lists the balance at the
end of each month. Between two month-ends the balance moves with the hourly flows:
``kept share × export − import``. The kept share of each month is worked out from
the two month-ends themselves, so the rebuilt curve lands exactly on ESO's figure
at every month-end. The month a new settlement period starts in (see ``cycle.py``)
begins from zero.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
import re
from zoneinfo import ZoneInfo

from .const import TIMEZONE
from .cycle import LT_CYCLE, ResetCycle

_TZ = ZoneInfo(TIMEZONE)

MONTHS_LT = {
    "sausis": 1,
    "vasaris": 2,
    "kovas": 3,
    "balandis": 4,
    "geguze": 5,
    "birzelis": 6,
    "liepa": 7,
    "rugpjutis": 8,
    "rugsejis": 9,
    "spalis": 10,
    "lapkritis": 11,
    "gruodis": 12,
}
_FOLD = str.maketrans("ąčęėįšųūž", "aceeisuuz")
# "1234.56", "1234,56", "1 234.56": a space (plain or no-break) only as a thousands
# separator, so two columns of a row are never read as one number.
_NUMBER = re.compile(r"-?(?:\d{1,3}(?:[ \u00a0\u202f]\d{3})+|\d+)(?:[.,]\d+)?(?![\d.,])")
# "2025 m. gruodis …" (the table)
_LT_MONTH = re.compile(r"(\d{4})\s*m\.?\s*([a-ząčęėįšųūž]+)", re.IGNORECASE)
# "2025-12 …" / "2025-12-31 …"
_ISO_MONTH = re.compile(r"^(\d{4})-(\d{1,2})(?:-\d{1,2})?(?=[\s;,:=])")

# A month's kept share is believed when it falls in this range.
SHARE_MIN, SHARE_MAX = 0.2, 1.0
# Below this much export (kWh) a month's share can't be measured; the month-end
# difference is spread evenly over the month instead.
MIN_EXPORT_FOR_SHARE = 20.0
# A month is rebuilt only when at least this part of its hours has flow data: with
# a gap the totals, and so the kept share, would be wrong without any sign of it.
MIN_COVERAGE = 0.99
# The unanchored tail tolerates a hole this long (the clock-change hour), no more.
_MAX_GAP = 2 * 3600
# Telling a month ESO has not closed from one that really ended empty: a kept share
# deliberately below what the percentage plan keeps (68 % in 2024, 62 % from 2027) …
UNCLOSED_SHARE = 0.5
# … and stored energy (kWh) that is clearly more than nothing.
CLEARLY_STORED = 5.0


def _month_of(line: str) -> tuple[tuple[int, int], str] | None:
    """The (year, month) a row is about and the rest of the row, if it names a month."""
    match = _LT_MONTH.search(line)
    if match:
        month = MONTHS_LT.get(match.group(2).lower().translate(_FOLD))
        return ((int(match.group(1)), month), line[match.end() :]) if month else None
    match = _ISO_MONTH.search(line)
    if match and 1 <= int(match.group(2)) <= 12:
        return (int(match.group(1)), int(match.group(2))), line[match.end() :]
    return None


def read_table(text: str) -> tuple[dict[tuple[int, int], float], list[str]]:
    """Month-end balances by (year, month), and the month rows that could not be read.

    A row must carry exactly one number after its month: with two (another series
    copied along) there is no telling which one is the stored energy. Later rows win.
    """
    result: dict[tuple[int, int], float] = {}
    unread: list[str] = []
    for line in (text or "").splitlines():
        line = line.strip()
        found = _month_of(line) if line else None
        if found is None:
            continue
        month, rest = found
        numbers = _NUMBER.findall(rest)
        if len(numbers) != 1:
            unread.append(line)
            continue
        result[month] = float(re.sub(r"\s", "", numbers[0]).replace(",", "."))
    return result, unread


def parse_table(text: str) -> dict[tuple[int, int], float]:
    """Month-end balances by (year, month) from pasted text."""
    return read_table(text)[0]


@dataclass(frozen=True)
class Flow:
    """One hour of grid energy (kWh), ``start`` as a UTC timestamp."""

    start: float
    imported: float
    exported: float


@dataclass
class MonthResult:
    """How one month was rebuilt (for the summary shown to the user)."""

    year: int
    month: int
    start_balance: float
    end_balance: float
    share: float | None
    hours: int
    note: str = ""


def _share(end: float, begin: float, imported: float, exported: float) -> float | None:
    """Kept share that takes the balance from ``begin`` to ``end`` with these flows."""
    if exported < MIN_EXPORT_FOR_SHARE:
        return None
    return (end - begin + imported) / exported


def _month_bounds(year: int, month: int) -> tuple[float, float]:
    start = datetime(year, month, 1, tzinfo=_TZ)
    nxt = datetime(year + month // 12, month % 12 + 1, 1, tzinfo=_TZ)
    return start.timestamp(), nxt.timestamp()


def _prev(year: int, month: int) -> tuple[int, int]:
    return (year - 1, 12) if month == 1 else (year, month - 1)


def rebuild(
    anchors: dict[tuple[int, int], float],
    flows: Iterable[Flow],
    cycle: ResetCycle = LT_CYCLE,
    *,
    before: float | None = None,
) -> tuple[list[tuple[float, float, float]], list[MonthResult]]:
    """Hourly balance points ``(hour start ts, balance at hour start, at hour end)``.

    Only months with a month-end in ``anchors`` and a usable start (the previous
    month-end, or zero where ``cycle`` starts a new period) are rebuilt, and only
    hours with flow data and starting before ``before`` are returned. ESO's figures
    have the last word: a start that can't lead to the month-end gives way to the
    other one when that can. The balance stops at zero, so a month that ends empty
    measures no share, and one that also starts empty is drawn flat.
    """
    by_hour = {f.start: f for f in flows}
    points: list[tuple[float, float, float]] = []
    results: list[MonthResult] = []
    for year, month in sorted(anchors):
        end_balance = anchors[(year, month)]
        lo, hi = _month_bounds(year, month)
        hours = sorted(ts for ts in by_hour if lo <= ts < hi)
        expected = round((hi - lo) / 3600)
        if len(hours) < MIN_COVERAGE * expected:
            note = f"skipped: hourly data incomplete ({len(hours)} of {expected} hours)"
            results.append(MonthResult(year, month, float("nan"), end_balance, None, 0, note))
            continue
        imported = sum(by_hour[ts].imported for ts in hours)
        exported = sum(by_hour[ts].exported for ts in hours)

        def share_for(begin: float) -> float | None:
            return _share(end_balance, begin, imported, exported)  # noqa: B023 (used in-loop)

        def fits(begin: float) -> bool:
            share = share_for(begin)  # noqa: B023 (used in-loop)
            if share is None:
                return True
            if end_balance == 0:  # noqa: B023 (used in-loop)
                # Ending empty only caps the share: any lower one ends empty too.
                return share >= SHARE_MIN
            return SHARE_MIN <= share <= SHARE_MAX

        prev = anchors.get(_prev(year, month))
        resets = cycle.resets_in(year, month)
        note = ""
        start_balance: float | None = None
        if resets and fits(0.0):
            start_balance, note = 0.0, "new settlement period (started from 0)"
        elif prev is not None and fits(prev):
            start_balance = prev
            if resets:
                note = "carried over, although the reset cycle starts a new period here"
        elif prev is not None and fits(0.0):
            start_balance, note = 0.0, "started from 0, outside the reset cycle"
        elif prev is not None:
            start_balance, note = prev, "month-ends don't fit the flows; spread evenly"
        if start_balance is None:
            results.append(
                MonthResult(
                    year,
                    month,
                    float("nan"),
                    end_balance,
                    None,
                    0,
                    "skipped: previous month-end missing",
                )
            )
            continue

        share = share_for(start_balance)
        if end_balance == 0 or (share is not None and not SHARE_MIN <= share <= SHARE_MAX):
            share = None
        empty = start_balance == 0 and end_balance == 0
        used_share = share if share is not None else 0.0
        residual = end_balance - (start_balance + used_share * exported - imported)
        span = hi - lo
        balance = start_balance
        count = 0
        for ts in hours:
            f = by_hour[ts]
            begin = balance
            balance = begin + used_share * f.exported - f.imported
            # Spread whatever the flows don't explain evenly over the month (zero
            # when the share was measured; the whole month-end change otherwise).
            shown_begin = max(0.0, begin + residual * (ts - lo) / span)
            shown_end = max(0.0, balance + residual * (ts + 3600 - lo) / span)
            if empty:
                shown_begin = shown_end = 0.0
            if before is None or ts < before:
                points.append((ts, shown_begin, shown_end))
                count += 1
        results.append(MonthResult(year, month, start_balance, end_balance, share, count, note))
    return points, results


def unclosed_newest(
    anchors: dict[tuple[int, int], float],
    flows: Iterable[Flow],
    cycle: ResetCycle = LT_CYCLE,
) -> tuple[int, int] | None:
    """The newest month, when its 0 can only mean "not closed yet".

    ESO's table shows 0 for a month it has not closed. Export only adds to the
    balance, so a month cannot end at 0 when the previous month-end is more than
    everything imported during it. The first month of a new period starts from
    zero instead: it cannot end at 0 when its hourly flows leave stored energy at
    the end even with a kept share as low as ``UNCLOSED_SHARE``.
    """
    if not anchors:
        return None
    year, month = newest = max(anchors)
    if anchors[newest] != 0:
        return None
    lo, hi = _month_bounds(year, month)
    hours = sorted((f for f in flows if lo <= f.start < hi), key=lambda f: f.start)
    if cycle.resets_in(year, month):
        lowest = 0.0  # the real month-end can't be below this
        for f in hours:
            lowest = max(0.0, lowest + UNCLOSED_SHARE * f.exported - f.imported)
        return newest if lowest > CLEARLY_STORED else None
    prev = anchors.get(_prev(year, month))
    if prev is None:
        return None
    imported = sum(f.imported for f in hours)
    return newest if prev - imported > max(CLEARLY_STORED, 0.02 * prev) else None


def tail_applies(last: tuple[int, int], today: date) -> bool:
    """Whether the hours after month-end ``last`` may be built without an end anchor.

    Only when the month after it is the current one or the one just ended (not in
    ESO's table yet). After an older month-end the missing month-ends are needed.
    """
    return 1 <= (today.year * 12 + today.month) - (last[0] * 12 + last[1]) <= 2


def current_month_tail(
    last_anchor: tuple[tuple[int, int], float],
    share: float,
    flows: Iterable[Flow],
    cycle: ResetCycle = LT_CYCLE,
    *,
    before: float | None = None,
) -> list[tuple[float, float, float]]:
    """Points after the last month-end, using the latest known share (no end anchor).

    Starts from zero in a month ``cycle`` resets in. Stops at the first gap in the
    flow data: past it the balance is unknown.
    """
    (year, month), balance = last_anchor
    lo = datetime(year + month // 12, month % 12 + 1, 1, tzinfo=_TZ).timestamp()
    points: list[tuple[float, float, float]] = []
    expected = lo
    here = (year, month)
    for f in sorted((f for f in flows if f.start >= lo), key=lambda f: f.start):
        if before is not None and f.start >= before:
            break
        if f.start - expected > _MAX_GAP:
            break
        expected = f.start + 3600
        local = datetime.fromtimestamp(f.start, _TZ)
        if here != (local.year, local.month):
            here = (local.year, local.month)
            if cycle.resets_in(*here):
                balance = 0.0
        begin = balance
        balance = begin + share * f.exported - f.imported
        points.append((f.start, max(0.0, begin), max(0.0, balance)))
    return points


def month_label(year: int, month: int) -> str:
    """``2025-12`` style label."""
    return date(year, month, 1).strftime("%Y-%m")


def hour_floor(ts: float) -> float:
    """Start of the UTC hour containing ``ts`` (Vilnius is whole hours from UTC)."""
    return ts - ts % 3600
