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
