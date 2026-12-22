"""The reset cycle: Lithuanian defaults, saved options, dates before and after."""

from __future__ import annotations

from datetime import date

import pytest

from .conftest import load_pure

cycle = load_pure("cycle")


def test_defaults_are_the_lithuanian_rules() -> None:
    lt = cycle.ResetCycle.from_options({})
    assert [y for y in range(2023, 2031) if lt.resets_in(y, 4)] == [2024, 2026, 2028, 2030]
    assert not any(lt.resets_in(2026, m) for m in range(1, 13) if m != 4)


@pytest.mark.parametrize(
    ("day", "start", "following"),
    [
        (date(2026, 3, 31), date(2024, 4, 1), date(2026, 4, 1)),
        (date(2026, 4, 1), date(2026, 4, 1), date(2028, 4, 1)),
        (date(2027, 1, 15), date(2026, 4, 1), date(2028, 4, 1)),
        (date(2027, 12, 31), date(2026, 4, 1), date(2028, 4, 1)),
        (date(2028, 3, 31), date(2026, 4, 1), date(2028, 4, 1)),
        (date(2028, 4, 1), date(2028, 4, 1), date(2030, 4, 1)),
    ],
)
def test_period_around_a_day(day: date, start: date, following: date) -> None:
    lt = cycle.ResetCycle()
    assert (lt.period_start(day), lt.next_reset(day)) == (start, following)


def test_any_reset_of_the_cycle_can_be_saved() -> None:
    past = cycle.ResetCycle.from_options({"reset_date": "2020-04-01", "reset_years": 2})
    coming = cycle.ResetCycle.from_options({"reset_date": "2028-04-01", "reset_years": 2.0})
    today = date(2026, 12, 22)
    assert past.next_reset(today) == coming.next_reset(today) == date(2028, 4, 1)
    yearly = cycle.ResetCycle.from_options({"reset_date": "2026-01-01", "reset_years": 1})
    assert yearly.next_reset(today) == date(2027, 1, 1)


@pytest.mark.parametrize(
    "options",
    [
        {"reset_date": "2026-04-15", "reset_years": 2},
        {"reset_date": "soon", "reset_years": 2},
        {"reset_date": "2026-04-01", "reset_years": 0},
        {"reset_date": None, "reset_years": None},
        {"reset_date": "2027-04-01"},
    ],
)
def test_unusable_options_fall_back_to_the_defaults(options: dict) -> None:
    assert cycle.ResetCycle.from_options(options) == cycle.ResetCycle()
