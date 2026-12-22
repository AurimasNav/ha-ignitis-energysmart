"""Polling coordinator: keeps the tokens fresh and fetches the stored-energy balance."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import date, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import EnergySmartApi, EnergySmartAuthError, EnergySmartError, token_expiry
from .const import (
    CONF_ACCESS_TOKEN,
    CONF_OBJECT_ID,
    CONF_PRIVATE_KEY,
    CONF_REFRESH_TOKEN,
    DOMAIN,
    FORECAST_FALLBACK_DAYS,
    FORECAST_FALLBACK_SHARE,
    FORECAST_MIN_MONTH_DAYS,
    TOKEN_RENEW_MARGIN,
    UPDATE_INTERVAL,
)
from .cycle import ResetCycle
from .history import hourly_data_start, last_complete_day, parse_hours

_LOGGER = logging.getLogger(__name__)


@dataclass
class EnergySmartData:
    """What one poll learned."""

    balance: dict[str, Any] | None
    last_complete_day: date | None
    hourly_start: date | None
    data_updated_at: str | None
    daily_change: float | None = None
    daily_change_basis: str | None = None
    summary: dict[str, Any] | None = None
    similar: dict[str, Any] | None = None
    period_start: date | None = None
    next_reset: date | None = None


def _float(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _retrieve_exception(task: asyncio.Task[Any]) -> None:
    """Mark a failure as seen when the caller was cancelled and can't receive it."""
    if not task.cancelled():
        task.exception()


type EnergySmartConfigEntry = ConfigEntry[EnergySmartCoordinator]


class EnergySmartCoordinator(DataUpdateCoordinator[EnergySmartData]):
    """One per config entry (one metering object)."""

    config_entry: EnergySmartConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: EnergySmartConfigEntry, api: EnergySmartApi
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
        )
        self.api = api
        self.object_id: str = str(entry.data[CONF_OBJECT_ID])
        self.cycle = ResetCycle.from_options(entry.options)  # an options change reloads
        self._token_lock = asyncio.Lock()

    async def async_access_token(self, *, force_renew: bool = False) -> str:
        """A valid access token, renewing it (and storing the new refresh token) if needed.

        Raises EnergySmartAuthError when the refresh token is refused: only a new
        sign-in helps then.

        The renewal runs in its own task and is shielded: the service spends the
        old refresh token the moment it answers, so a caller cancelled mid-way (a
        reload, a shutdown) must not stop the new one from being stored.
        """
        task = self.hass.loop.create_task(
            self._async_access_token(force_renew), name=f"{DOMAIN} access token"
        )
        task.add_done_callback(_retrieve_exception)
        return await asyncio.shield(task)

    async def _async_access_token(self, force_renew: bool) -> str:
        async with self._token_lock:
            data = self.config_entry.data
            token = data.get(CONF_ACCESS_TOKEN)
            expiry = token_expiry(token)
            if (
                token
                and not force_renew
                and expiry is not None
                and expiry - dt_util.utcnow() > TOKEN_RENEW_MARGIN
            ):
                return token
            tokens = await self.api.renew(data[CONF_REFRESH_TOKEN], data[CONF_PRIVATE_KEY])
            # The old refresh token is spent: store the new one before anything else.
            self.hass.config_entries.async_update_entry(
                self.config_entry,
                data={
                    **data,
                    CONF_ACCESS_TOKEN: tokens["accessToken"],
                    CONF_REFRESH_TOKEN: tokens["refreshToken"],
                },
            )
            _LOGGER.debug(
                "Access token renewed, valid until %s", token_expiry(tokens["accessToken"])
            )
            return tokens["accessToken"]

    async def async_usage(self, first: date, last: date) -> dict[str, Any]:
        """Usage for first..last; renews the token once if the service refuses it."""
        token = await self.async_access_token()
        try:
            return await self.api.usage(token, self.object_id, first, last)
        except EnergySmartAuthError:
            token = await self.async_access_token(force_renew=True)
            return await self.api.usage(token, self.object_id, first, last)

    async def _async_update_data(self) -> EnergySmartData:
        today = dt_util.now().date()
        yesterday = today - timedelta(days=1)
        try:
            body = await self.async_usage(yesterday - timedelta(days=1), yesterday)
            summary_body = await self._async_optional(f"v2/objects/summary/{self.object_id}")
            data = self._parse(body, summary_body)
            if data.balance is not None:
                data.period_start = self.cycle.period_start(today)
                data.next_reset = self.cycle.next_reset(today)
                try:
                    await self._async_forecast(data)
                except EnergySmartAuthError:
                    raise
                except EnergySmartError as err:
                    _LOGGER.debug("Run-out forecast skipped: %s", err)
        except EnergySmartAuthError as err:
            raise ConfigEntryAuthFailed("Ignitis refused the saved sign-in; sign in again") from err
        except EnergySmartError as err:
            raise UpdateFailed(str(err)) from err
        return data

    async def _async_optional(self, path: str) -> dict[str, Any] | None:
        """A nice-to-have read: failures are logged, never fatal."""
        token = await self.async_access_token()  # a refused sign-in still counts
        try:
            body = await self.api.get(token, path)
        except EnergySmartError as err:  # incl. a 401/403 for this path alone
            _LOGGER.debug("%s not available: %s", path, err)
            return None
        return body if isinstance(body, dict) else None

    @staticmethod
    def _parse(body: dict[str, Any], summary_body: dict[str, Any] | None) -> EnergySmartData:
        summary = body.get("summary") if isinstance(body.get("summary"), dict) else {}
        balance = body.get("exportBalance")
        trends = body.get("trends") if isinstance(body.get("trends"), dict) else {}
        similar = trends.get("similar") if isinstance(trends.get("similar"), dict) else None
        return EnergySmartData(
            balance=balance if isinstance(balance, dict) else None,
            last_complete_day=last_complete_day(summary),
            hourly_start=hourly_data_start(summary),
            data_updated_at=summary.get("data_updated_at"),
            summary=summary_body,
            similar=similar,
        )

    async def _async_forecast(self, data: EnergySmartData) -> None:
        """Average daily change of the stored energy (kWh/day, negative = draining).

        From this month's change when the month has run long enough; in a month's
        first days from the last two weeks of hourly import/export instead, with an
        assumed kept share (export is small when the bank drains, so it matters little).
        """
        balance = data.balance or {}
        live = _float(balance.get("liveAccumulatedConsumptionAmount"))
        first, last = (
            _day(balance.get("liveAccumulatedConsumptionFrom")),
            _day(balance.get("liveAccumulatedConsumptionTo")),
        )
        if live is not None and first and last:
            days = (last - first).days + 1
            if days >= FORECAST_MIN_MONTH_DAYS:
                data.daily_change = live / days
                data.daily_change_basis = f"this month ({days} days)"
                return
        end = last or data.last_complete_day
        if end is None:
            return
        start = end - timedelta(days=FORECAST_FALLBACK_DAYS - 1)
        middle = start + timedelta(days=FORECAST_FALLBACK_DAYS // 2 - 1)
        points = []
        for a, b in ((start, middle), (middle + timedelta(days=1), end)):
            points += parse_hours((await self.async_usage(a, b)).get("data"))
        points = [p for p in points if start <= p.start.date() <= end]
        if len(points) < 24 * (FORECAST_FALLBACK_DAYS - 1):
            return
        net = sum(FORECAST_FALLBACK_SHARE * p.exported - p.imported for p in points)
        data.daily_change = net / FORECAST_FALLBACK_DAYS
        data.daily_change_basis = (
            f"last {FORECAST_FALLBACK_DAYS} days of hourly data, "
            f"{FORECAST_FALLBACK_SHARE:.0%} of export assumed kept"
        )
