"""The reset cycle: when the stored energy starts again from zero. No HA imports."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any

from .const import CONF_RESET_DATE, CONF_RESET_YEARS, DEFAULT_RESET_DATE, DEFAULT_RESET_YEARS


@dataclass(frozen=True)
class ResetCycle:
    """Resets on ``reset`` and every ``years`` years before and after it.

    ``reset`` is the first day of a new period, always the first of a month (ESO
    accounts for the stored energy by calendar month).
    """

    reset: date = DEFAULT_RESET_DATE
    years: int = DEFAULT_RESET_YEARS

    @classmethod
    def from_options(cls, options: Mapping[str, Any]) -> ResetCycle:
        """The cycle saved in the entry's options, or the Lithuanian rules."""
        try:
            reset = date.fromisoformat(options[CONF_RESET_DATE])
            years = int(options[CONF_RESET_YEARS])
        except (KeyError, TypeError, ValueError):
            return cls()
        return cls(reset, years) if reset.day == 1 and years >= 1 else cls()

    def resets_in(self, year: int, month: int) -> bool:
        """Whether a new period starts on the first of this month."""
        return month == self.reset.month and (year - self.reset.year) % self.years == 0

    def period_start(self, day: date) -> date:
        """First day of the period ``day`` belongs to."""
        year = day.year if day >= date(day.year, self.reset.month, 1) else day.year - 1
        return date(year - (year - self.reset.year) % self.years, self.reset.month, 1)

    def next_reset(self, day: date) -> date:
        """The first reset after ``day``."""
        start = self.period_start(day)
        return start.replace(year=start.year + self.years)


LT_CYCLE = ResetCycle()
