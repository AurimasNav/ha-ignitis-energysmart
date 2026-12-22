"""Stored-energy ("Sukaupta tinkle") sensors."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfEnergy, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_OBJECT_NAME, DOMAIN, FORECAST_MAX_DAYS
from .coordinator import EnergySmartConfigEntry, EnergySmartCoordinator, EnergySmartData

PARALLEL_UPDATES = 0


def _number(balance: dict[str, Any] | None, key: str) -> float | None:
    try:
        return round(float(balance[key]), 3) if balance and balance.get(key) is not None else None
    except (TypeError, ValueError):
        return None


def _date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _days_left(d: EnergySmartData) -> float | None:
    """Days until the stored energy reaches zero at the current average drain."""
    balance = _number(d.balance, "balance")
    if balance is None or d.daily_change is None or d.daily_change >= 0:
        return None
    days = max(balance, 0.0) / -d.daily_change
    return round(days, 1) if days <= FORECAST_MAX_DAYS else None


def _runs_out(d: EnergySmartData) -> date | None:
    days = _days_left(d)
    base = _date((d.balance or {}).get("liveAccumulatedConsumptionTo")) or d.last_complete_day
    if days is None or base is None:
        return None
    return base + timedelta(days=int(days))


def _forecast_attributes(d: EnergySmartData) -> dict[str, Any]:
    runs_out = _runs_out(d)
    return {
        "before_reset": runs_out < d.next_reset if runs_out and d.next_reset else None,
        "daily_change": round(d.daily_change, 2) if d.daily_change is not None else None,
        "basis": d.daily_change_basis,
    }


def _usage_attributes(d: EnergySmartData) -> dict[str, Any]:
    summary, similar = d.summary or {}, d.similar or {}
    return {
        "published": d.data_updated_at,
        "daily_use_average": summary.get("avg_usage"),
        "daily_use_min": summary.get("min_usage"),
        "daily_use_max": summary.get("max_usage"),
        "daily_use_days": summary.get("avgDays"),
        "last_day_use": summary.get("last_usage"),
        "similar_homes_daily_use": similar.get("similarObjectsAvg"),
        "similar_homes_count": similar.get("similarObjectsCount"),
        "own_daily_use_same_period": similar.get("myObjectAvg"),
    }


@dataclass(frozen=True, kw_only=True)
class EnergySmartSensorDescription(SensorEntityDescription):
    """A sensor reading one value of the poll result."""

    value: Callable[[EnergySmartData], Any]
    attributes: Callable[[EnergySmartData], dict[str, Any]] = lambda _: {}


SENSORS: tuple[EnergySmartSensorDescription, ...] = (
    EnergySmartSensorDescription(
        key="stored_energy",
        translation_key="stored_energy",
        device_class=SensorDeviceClass.ENERGY_STORAGE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=1,
        value=lambda d: _number(d.balance, "balance"),
        attributes=lambda d: {
            "data_through": (d.balance or {}).get("liveAccumulatedConsumptionTo"),
        },
    ),
    EnergySmartSensorDescription(
        key="stored_energy_month_start",
        translation_key="stored_energy_month_start",
        device_class=SensorDeviceClass.ENERGY_STORAGE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=1,
        value=lambda d: _number(d.balance, "lastAccumulatedConsumptionAmount"),
        attributes=lambda d: {
            "month": (d.balance or {}).get("lastAccumulatedConsumptionPeriod"),
        },
    ),
    EnergySmartSensorDescription(
        key="stored_energy_month_change",
        translation_key="stored_energy_month_change",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=1,
        value=lambda d: _number(d.balance, "liveAccumulatedConsumptionAmount"),
        attributes=lambda d: {
            "from": (d.balance or {}).get("liveAccumulatedConsumptionFrom"),
            "to": (d.balance or {}).get("liveAccumulatedConsumptionTo"),
        },
    ),
    EnergySmartSensorDescription(
        key="stored_energy_days_left",
        translation_key="stored_energy_days_left",
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTime.DAYS,
        suggested_display_precision=0,
        value=_days_left,
        attributes=_forecast_attributes,
    ),
    EnergySmartSensorDescription(
        key="stored_energy_runs_out",
        translation_key="stored_energy_runs_out",
        device_class=SensorDeviceClass.DATE,
        value=_runs_out,
        attributes=_forecast_attributes,
    ),
    EnergySmartSensorDescription(
        key="stored_energy_reset",
        translation_key="stored_energy_reset",
        device_class=SensorDeviceClass.DATE,
        value=lambda d: d.next_reset,
        attributes=lambda d: {
            "period_start": d.period_start.isoformat() if d.period_start else None,
        },
    ),
    EnergySmartSensorDescription(
        key="data_through",
        translation_key="data_through",
        device_class=SensorDeviceClass.DATE,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda d: (
            _date((d.balance or {}).get("liveAccumulatedConsumptionTo")) or d.last_complete_day
        ),
        attributes=_usage_attributes,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EnergySmartConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors of one metering object."""
    coordinator = entry.runtime_data
    async_add_entities(EnergySmartSensor(coordinator, d) for d in SENSORS)


class EnergySmartSensor(CoordinatorEntity[EnergySmartCoordinator], SensorEntity):
    """One value of the stored-energy balance."""

    _attr_has_entity_name = True
    entity_description: EnergySmartSensorDescription

    def __init__(
        self, coordinator: EnergySmartCoordinator, description: EnergySmartSensorDescription
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        object_id = coordinator.object_id
        name = coordinator.config_entry.data.get(CONF_OBJECT_NAME) or object_id
        self._attr_unique_id = f"{object_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, object_id)},
            name=f"EnergySmart {name}",
            manufacturer="Ignitis",
            model="EnergySmart",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def native_value(self) -> Any:
        return self.entity_description.value(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            k: v
            for k, v in self.entity_description.attributes(self.coordinator.data).items()
            if v is not None
        }
