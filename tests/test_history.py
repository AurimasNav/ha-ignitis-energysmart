"""Hourly records -> statistic points, including the clock changes."""

from __future__ import annotations

from datetime import date, timedelta

from .conftest import load_pure

history = load_pure("history")


def _rec(start: str, consumed=0.5, supplied=0.0) -> dict:
    return {"startTime": start, "consumed": consumed, "supplied": supplied}


def test_parses_values_and_local_time() -> None:
    points = history.parse_hours(
        [_rec("2026-12-19 00:00:00", 1.25, 0), _rec("2026-12-19 01:00:00")]
    )
    assert [p.imported for p in points] == [1.25, 0.5]
    assert points[0].start.utcoffset() == timedelta(hours=2)
    assert points[0].start.hour == 0


def test_none_and_negative_values() -> None:
    (point,) = history.parse_hours([_rec("2026-07-01 12:00:00", None, -2.5)])
    assert point.imported == 0.0
    assert point.exported == 2.5


def test_autumn_repeated_hour_is_kept_in_order() -> None:
    # Europe/Vilnius 2026-10-25: 04:00 EEST -> 03:00 EET, so 03:00 happens twice.
    records = [_rec(f"2026-10-25 {h:02d}:00:00") for h in (2, 3, 3, 4)]
    points = history.parse_hours(records)
    stamps = [p.start.timestamp() for p in points]
    assert len(points) == 4
    assert stamps == sorted(stamps)
    assert all(b - a == 3600 for a, b in zip(stamps, stamps[1:], strict=False))


def test_spring_day_has_no_duplicates() -> None:
    # 2026-03-29: 03:00 EET -> 04:00 EEST; the service sends 23 hours.
    hours = [h for h in range(24) if h != 3]
    points = history.parse_hours([_rec(f"2026-03-29 {h:02d}:00:00") for h in hours])
    assert len(points) == 23
    assert len({p.start.timestamp() for p in points}) == 23


def test_bad_records_are_skipped() -> None:
    assert history.parse_hours([{"consumed": 1}, {"startTime": "yesterday"}, None and {}]) == []
    assert history.parse_hours(None) == []


def test_summary_dates() -> None:
    summary = {
        "last_date": "2026-12-20",
        "data_range_by_interval": {"hour": {"min": "2023-03-01", "max": "2026-12-20"}},
    }
    assert history.last_complete_day(summary) == date(2026, 12, 20)
    assert history.hourly_data_start(summary) == date(2023, 3, 1)
    assert history.last_complete_day({}) is None
    assert history.hourly_data_start({"data_range_by_interval": {}}) is None


def _stored(*hours: int, total: float = 10.0) -> list:
    """Stored hours of 0.5 kWh each, their sum running on from ``total``."""
    return [
        history.StoredHour(h * 3600.0, 0.5, total + 0.5 * n) for n, h in enumerate(hours, start=1)
    ]


def test_gap_days_are_local() -> None:
    assert history.gap_days([]) is None
    assert history.gap_days(_stored(5)) is None
    assert history.gap_days(_stored(5, 6, 7)) is None
    # 1970-01-01 22:00 UTC is 2 January in Vilnius.
    assert history.gap_days(_stored(20, 21, 23)) == (date(1970, 1, 2), date(1970, 1, 2))
    assert history.gap_days(_stored(0, 2, 60, 61)) == (date(1970, 1, 1), date(1970, 1, 3))


def test_fill_gaps_moves_the_sums_after_an_added_hour() -> None:
    hours = _stored(0, 1, 4, 5, 7)
    filled = history.fill_gaps(hours, {2 * 3600.0: 1.0, 3 * 3600.0: 2.0, 6 * 3600.0: 4.0})
    assert [h.start / 3600 for h in filled] == [2, 3, 4, 5, 6, 7]
    assert [h.value for h in filled] == [1.0, 2.0, 0.5, 0.5, 4.0, 0.5]
    assert [h.total for h in filled] == [12.0, 14.0, 14.5, 15.0, 19.0, 19.5]


def test_fill_gaps_takes_what_there_is() -> None:
    hours = _stored(0, 3)
    assert history.fill_gaps(hours, {}) == []
    assert history.fill_gaps(hours, {0.0: 9.0, 3 * 3600.0: 9.0}) == []
    assert [h.start / 3600 for h in history.fill_gaps(hours, {2 * 3600.0: 1.0})] == [2, 3]


def test_fill_gaps_keeps_an_adjusted_sum() -> None:
    hours = [*_stored(0), *_stored(2, 3, total=-90.0)]  # 100 kWh taken off from hour 2 on
    filled = history.fill_gaps(hours, {3600.0: 1.0})
    assert [h.total for h in filled] == [11.5, -88.5, -88.0]
