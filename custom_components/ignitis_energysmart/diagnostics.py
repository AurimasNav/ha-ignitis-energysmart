"""Diagnostics: entry settings and the last poll, with secrets and addresses removed."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .api import token_expiry
from .const import (
    CONF_ACCESS_TOKEN,
    CONF_CALLBACK,
    CONF_OBJECT_ID,
    CONF_OBJECT_NAME,
    CONF_PRIVATE_KEY,
    CONF_REFRESH_TOKEN,
    CONF_USER_ID,
)
from .coordinator import EnergySmartConfigEntry

TO_REDACT = {
    CONF_PRIVATE_KEY,
    CONF_ACCESS_TOKEN,
    CONF_REFRESH_TOKEN,
    CONF_USER_ID,
    CONF_OBJECT_ID,
    CONF_OBJECT_NAME,
    CONF_CALLBACK,
}
# Only these fields of the service's answers are shown; anything else it sends
# (it may name the object or the customer) stays out of the file.
SHOWN = {
    "balance": {
        "balance",
        "date_from",
        "lastAccumulatedConsumptionAmount",
        "lastAccumulatedConsumptionPeriod",
        "liveAccumulatedConsumptionAmount",
        "liveAccumulatedConsumptionFrom",
        "liveAccumulatedConsumptionTo",
    },
    "summary": {"avg_usage", "min_usage", "max_usage", "last_usage", "avgDays", "data_updated_at"},
    "similar": {"myObjectAvg", "similarObjectsAvg", "similarObjectsCount"},
}


def _shown(key: str, value: Any) -> Any:
    if key in SHOWN and isinstance(value, dict):
        return {k: v for k, v in value.items() if k in SHOWN[key]}
    return value.isoformat() if hasattr(value, "isoformat") else value


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: EnergySmartConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = entry.runtime_data
    expiry = token_expiry(entry.data.get(CONF_ACCESS_TOKEN))
    refresh_expiry = token_expiry(entry.data.get(CONF_REFRESH_TOKEN))
    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "options": dict(entry.options),
        "access_token_expires": expiry.isoformat() if expiry else None,
        "refresh_token_expires": refresh_expiry.isoformat() if refresh_expiry else None,
        "last_update_success": coordinator.last_update_success,
        "data": (
            {k: _shown(k, v) for k, v in asdict(coordinator.data).items()}
            if coordinator.data
            else None
        ),
    }
