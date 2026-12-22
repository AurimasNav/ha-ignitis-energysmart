"""ESO month-end table parsing and the hourly stored-energy rebuild."""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from .conftest import load_pure

bank = load_pure("bank")
ResetCycle = load_pure("cycle").ResetCycle
TZ = ZoneInfo("Europe/Vilnius")

TABLE = """Laikotarpis\tSukaupta energija
2025 m. gruodis\t3000.25 kWh
2026 m. sausis\t2100.75 kWh
2026 m. vasaris 1400,35 kWh
2026 m. gegužė\t800.45 kWh
2026 m. Rugsėjis 2 500.65 kWh
2026-11 1600.15
"""


def test_parse_table_formats() -> None:
    assert bank.parse_table(TABLE) == {
        (2025, 12): 3000.25,
        (2026, 1): 2100.75,
        (2026, 2): 1400.35,
        (2026, 5): 800.45,
        (2026, 9): 2500.65,
        (2026, 11): 1600.15,
    }


def test_parse_table_ignores_noise() -> None:
    assert bank.parse_table("Laikotarpis\nSukaupta energija\n\nhello 12") == {}


def _flows(year: int, month: int, imported: float, exported: float) -> list:
    """Even flows over every hour of the month (totals as given)."""
    start = datetime(year, month, 1, tzinfo=TZ).timestamp()
    end = datetime(year + month // 12, month % 12 + 1, 1, tzinfo=TZ).timestamp()
    hours = int((end - start) // 3600)
    return [bank.Flow(start + 3600 * i, imported / hours, exported / hours) for i in range(hours)]


def test_rebuild_lands_on_every_month_end_and_measures_the_share() -> None:
    anchors = {(2025, 5): 1000.0, (2025, 6): 1000.0 + 0.65 * 900 - 300}
    points, months = bank.rebuild(anchors, _flows(2025, 6, 300, 900))
    *_, june = months  # the month before has no hourly data: reported, not built
    assert june.share == pytest.approx(0.65)
    assert points[0][1] == pytest.approx(1000.0)
    assert points[-1][2] == pytest.approx(anchors[(2025, 6)])
    assert len(points) == june.hours == 720


def test_rebuild_detects_a_new_period_starting_from_zero() -> None:
    anchors = {(2026, 3): 1700.5, (2026, 4): 0.63 * 1000 - 300}
    points, months = bank.rebuild(anchors, _flows(2026, 4, 300, 1000))
    *_, april = months  # the month before has no hourly data: reported, not built
    assert april.start_balance == 0.0
    assert april.share == pytest.approx(0.63)
    assert "new settlement period" in april.note
    assert points[-1][2] == pytest.approx(anchors[(2026, 4)])
    assert min(min(a, b) for _, a, b in points) >= 0.0


def test_rebuild_trusts_the_cycle_when_both_starts_fit() -> None:
    # 100 kWh left in March: a start from 100 would only look like a lower share.
    end = 0.63 * 1000 - 300
    points, months = bank.rebuild({(2026, 3): 100.0, (2026, 4): end}, _flows(2026, 4, 300, 1000))
    assert (months[-1].start_balance, months[-1].share) == (0.0, pytest.approx(0.63))
    # Mid-period (April 2025) the same figures carry over.
    _, months = bank.rebuild({(2025, 3): 100.0, (2025, 4): end}, _flows(2025, 4, 300, 1000))
    assert months[-1].start_balance == 100.0 and months[-1].note == ""


def test_rebuild_lets_the_month_ends_overrule_the_cycle() -> None:
    april = _flows(2025, 4, 300, 1000)
    yearly = ResetCycle(date(2025, 4, 1), 1)
    anchors = {(2025, 3): 1500.0, (2025, 4): 1500.0 + 0.65 * 1000 - 300}
    _, months = bank.rebuild(anchors, april, yearly)
    assert months[-1].start_balance == 1500.0 and "carried over" in months[-1].note
    anchors = {(2025, 3): 1500.0, (2025, 4): 0.65 * 1000 - 300}
    _, months = bank.rebuild(anchors, april)
    assert months[-1].start_balance == 0.0 and "outside the reset cycle" in months[-1].note


def test_rebuild_needs_no_month_end_before_a_reset() -> None:
    end = 0.63 * 1000 - 300
    _, months = bank.rebuild({(2026, 4): end}, _flows(2026, 4, 300, 1000))
    assert months[0].start_balance == 0.0 and months[0].hours == 720
    _, months = bank.rebuild({(2025, 4): end}, _flows(2025, 4, 300, 1000))
    assert months[0].hours == 0 and "skipped" in months[0].note


def test_current_month_tail_restarts_at_a_reset() -> None:
    flows = _flows(2028, 3, 300, 100) + _flows(2028, 4, 0, 720)
    tail = bank.current_month_tail(((2028, 2), 900.0), 0.5, flows)
    march = _flows(2028, 3, 0, 0)
    assert tail[len(march) - 1][2] == pytest.approx(900.0 + 50 - 300)
    assert tail[len(march)][1] == 0.0
    assert tail[-1][2] == pytest.approx(360.0)


def test_rebuild_spreads_the_change_when_export_is_too_small() -> None:
    anchors = {(2026, 1): 2100.75, (2026, 2): 1400.35}
    points, months = bank.rebuild(anchors, _flows(2026, 2, 700, 5))
    *_, feb = months  # the month before has no hourly data: reported, not built
    assert feb.share is None
    assert points[-1][2] == pytest.approx(1400.35)
    assert points[0][1] == pytest.approx(2100.75)


def test_rebuild_skips_a_month_without_a_start() -> None:
    points, months = bank.rebuild({(2025, 9): 2750.0}, _flows(2025, 9, 200, 600))
    assert points == []
    assert months[0].hours == 0 and "skipped" in months[0].note


def test_rebuild_stops_before_the_cutoff() -> None:
    anchors = {(2025, 5): 1000.0, (2025, 6): 1285.0}
    cutoff = datetime(2025, 6, 10, tzinfo=TZ).timestamp()
    points, _ = bank.rebuild(anchors, _flows(2025, 6, 300, 900), before=cutoff)
    assert points and max(ts for ts, _, _ in points) < cutoff


def test_current_month_tail_uses_the_last_share() -> None:
    tail = bank.current_month_tail(((2026, 11), 1600.15), 0.63, _flows(2026, 12, 500.0, 10.0))
    assert tail[0][1] == pytest.approx(1600.15)
    assert tail[-1][2] == pytest.approx(1600.15 + 0.63 * 10.0 - 500.0)


@pytest.mark.parametrize(
    "row",
    [
        "2025 m. gruodis\t120\t3000.25",  # another series copied along
        "2025 m. gruodis\t1234.56 kWh\t3000.25 kWh",
        "2025 m. gruodis",
        "2025-12 120 3000.25",
    ],
)
def test_read_table_refuses_rows_without_exactly_one_number(row: str) -> None:
    assert bank.read_table(row) == ({}, [row])


def test_read_table_reads_thousands_separators() -> None:
    text = "2026 m. rugsėjis 2 500.65 kWh\n2026 m. spalis 2\u00a0222,5 kWh\n2025-12-31;3000.25"
    assert bank.read_table(text) == (
        {(2026, 9): 2500.65, (2026, 10): 2222.5, (2025, 12): 3000.25},
        [],
    )


def test_rebuild_skips_a_month_with_incomplete_hourly_data() -> None:
    anchors = {(2025, 5): 1000.0, (2025, 6): 1285.0}
    half = [
        f
        for f in _flows(2025, 6, 300, 900)
        if f.start >= datetime(2025, 6, 16, tzinfo=TZ).timestamp()
    ]
    points, months = bank.rebuild(anchors, half)
    assert points == []
    assert "incomplete (360 of 720 hours)" in months[-1].note


def test_rebuild_accepts_the_hour_lost_to_the_clock_change() -> None:
    anchors = {(2025, 9): 1000.0, (2025, 10): 1000.0 + 0.65 * 400 - 300}
    flows = _flows(2025, 10, 300, 400)
    points, months = bank.rebuild(anchors, flows[:-1])
    assert len(flows) == 745 and len(points) == 744
    assert months[-1].share == pytest.approx(0.65, abs=0.01)


def test_unclosed_newest_month_is_recognised() -> None:
    december = _flows(2026, 12, 700, 5)
    assert bank.unclosed_newest({(2026, 11): 1600.15, (2026, 12): 0.0}, december) == (2026, 12)
    # Drained for real: the import covers the whole previous month-end.
    assert bank.unclosed_newest({(2026, 11): 600.0, (2026, 12): 0.0}, december) is None
    assert bank.unclosed_newest({(2026, 11): 1600.15, (2026, 12): 950.0}, december) is None
    # The first month of a new period starts from nothing: empty again only if little
    # was exported …
    assert (
        bank.unclosed_newest({(2026, 3): 1700.5, (2026, 4): 0.0}, _flows(2026, 4, 300, 250)) is None
    )
    # … with real export a 0 is an unclosed month, previous month-end or not.
    april = _flows(2026, 4, 300, 1000)
    assert bank.unclosed_newest({(2026, 3): 1700.5, (2026, 4): 0.0}, april) == (2026, 4)
    assert bank.unclosed_newest({(2026, 4): 0.0}, april) == (2026, 4)
    assert bank.unclosed_newest({(2026, 4): 0.0}, []) is None  # no hourly data: can't tell
    # Any other April is a month like the rest.
    assert bank.unclosed_newest({(2025, 3): 1700.5, (2025, 4): 0.0}, _flows(2025, 4, 300, 250)) == (
        2025,
        4,
    )
    assert bank.unclosed_newest({}, []) is None


def test_unclosed_first_month_counts_the_hours_in_order() -> None:
    # Import first, export after: over the whole month half the export does not
    # cover the import, but what was exported last is still there at the end.
    middle = datetime(2026, 4, 16, tzinfo=TZ).timestamp()
    first = [f for f in _flows(2026, 4, 1200, 0) if f.start < middle]
    second = [f for f in _flows(2026, 4, 0, 800) if f.start >= middle]
    assert sum(f.imported for f in first) > 0.5 * sum(f.exported for f in second)
    assert bank.unclosed_newest({(2026, 4): 0.0}, first + second) == (2026, 4)
    # The other way round nothing is left: a real 0.
    first = [f for f in _flows(2026, 4, 0, 800) if f.start < middle]
    second = [f for f in _flows(2026, 4, 1200, 0) if f.start >= middle]
    assert bank.unclosed_newest({(2026, 4): 0.0}, first + second) is None


def test_rebuild_draws_an_empty_first_month_flat() -> None:
    # More imported than exported: the new period's first month stays empty. The
    # old balance must not be carried into it, and it measures no share.
    anchors = {(2026, 3): 1700.5, (2026, 4): 0.0}
    points, months = bank.rebuild(anchors, _flows(2026, 4, 500, 300))
    april = months[-1]
    assert (april.start_balance, april.share) == (0.0, None)
    assert "new settlement period" in april.note
    assert len(points) == 720 and all(a == b == 0.0 for _, a, b in points)
    # The same with export that a 0 can't explain away (a month-end ESO closed at 0).
    _, months = bank.rebuild(anchors, _flows(2026, 4, 300, 1000))
    assert (months[-1].start_balance, months[-1].share) == (0.0, None)


def test_rebuild_measures_no_share_from_a_month_that_ends_empty() -> None:
    # 600 kWh left, 700 imported, 200 exported: "50 % kept" would land on 0 exactly,
    # but the balance stops at zero whatever the share was.
    points, months = bank.rebuild({(2026, 1): 600.0, (2026, 2): 0.0}, _flows(2026, 2, 700, 200))
    feb = months[-1]
    assert (feb.start_balance, feb.share, feb.note) == (600.0, None, "")
    assert points[0][1] == pytest.approx(600.0) and points[-1][2] == pytest.approx(0.0)
    assert min(min(a, b) for _, a, b in points) >= 0.0
    # Far more imported than was left: still an ordinary month, not a misfit.
    _, months = bank.rebuild({(2026, 1): 600.0, (2026, 2): 0.0}, _flows(2026, 2, 900, 100))
    assert (months[-1].start_balance, months[-1].share, months[-1].note) == (600.0, None, "")
    # Empty before and after, in the middle of a period.
    points, months = bank.rebuild({(2027, 1): 0.0, (2027, 2): 0.0}, _flows(2027, 2, 500, 300))
    assert (months[-1].share, months[-1].note) == (None, "")
    assert all(a == b == 0.0 for _, a, b in points)


def test_tail_only_right_after_the_last_month_end() -> None:
    assert bank.tail_applies((2026, 11), date(2026, 12, 22))
    assert bank.tail_applies((2026, 11), date(2027, 1, 2))  # December not in the table yet
    assert not bank.tail_applies((2024, 12), date(2026, 12, 22))
    assert not bank.tail_applies((2026, 12), date(2026, 12, 22))


def test_current_month_tail_stops_at_a_gap() -> None:
    flows = _flows(2026, 12, 500.0, 0.0)
    gap_from = datetime(2026, 12, 10, tzinfo=TZ).timestamp()
    gap_to = datetime(2026, 12, 12, tzinfo=TZ).timestamp()
    holed = [f for f in flows if not gap_from <= f.start < gap_to]
    tail = bank.current_month_tail(((2026, 11), 1600.15), 0.63, holed)
    assert len(tail) == 9 * 24 and tail[-1][0] < gap_from
    # No data for the first days after the month-end: nothing can be said.
    assert (
        bank.current_month_tail(
            ((2026, 11), 1600.15), 0.63, [f for f in flows if f.start >= gap_to]
        )
        == []
    )
