"""Ignitis EnergySmart: stored-energy balance and hourly grid data for Home Assistant."""

from __future__ import annotations

import asyncio

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import EnergySmartApi
from .coordinator import EnergySmartConfigEntry, EnergySmartCoordinator
from .statistics import async_import_history

PLATFORMS: list[Platform] = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: EnergySmartConfigEntry) -> bool:
    """Set up one metering object."""
    coordinator = EnergySmartCoordinator(hass, entry, EnergySmartApi(async_get_clientsession(hass)))
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    lock = asyncio.Lock()

    async def _run_import() -> None:
        async with lock:
            await async_import_history(coordinator)

    @callback
    def _schedule_import() -> None:
        # The first run backfills years of hours; never start a second one alongside it.
        if coordinator.last_update_success and not lock.locked():
            entry.async_create_background_task(hass, _run_import(), f"{entry.domain}_history")

    entry.async_on_unload(coordinator.async_add_listener(_schedule_import))
    _schedule_import()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: EnergySmartConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
