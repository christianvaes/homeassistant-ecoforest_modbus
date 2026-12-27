"""Sensors of the heat pump."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    REVOLUTIONS_PER_MINUTE,
    EntityCategory,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfPressure,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType

from .coordinator import EcoforestConfigEntry
from .ecoforest import ALARM_CAUSES, Activity, Reading, Season
from .entity import EcoforestEntity

# The coordinator does the reading, so entities never update in parallel.
PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class EcoforestSensorDescription(SensorEntityDescription):
    """A sensor and how to take its value from a reading."""

    value_fn: Callable[[Reading], StateType]
    attributes_fn: Callable[[Reading], Mapping[str, Any]] | None = None


def _temperature(
    key: str, value_fn: Callable[[Reading], StateType]
) -> EcoforestSensorDescription:
    return EcoforestSensorDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=value_fn,
    )


def _power(
    key: str, value_fn: Callable[[Reading], StateType]
) -> EcoforestSensorDescription:
    return EcoforestSensorDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_fn=value_fn,
    )


def _performance(
    key: str, value_fn: Callable[[Reading], StateType]
) -> EcoforestSensorDescription:
    """Describe a COP-like ratio. Home Assistant has no device class for it."""
    return EcoforestSensorDescription(
        key=key,
        translation_key=key,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=value_fn,
    )


def _last_12_months(
    key: str, value_fn: Callable[[Reading], StateType]
) -> EcoforestSensorDescription:
    """Describe the heat pump's own counters of the last 12 months, added up.

    No state class: the sum drops when the oldest month falls out, so it is
    not a counter for the Energy dashboard.
    """
    return EcoforestSensorDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=0,
        value_fn=value_fn,
    )


SENSORS: tuple[EcoforestSensorDescription, ...] = (
    _temperature("outdoor_temperature", lambda r: r.outdoor_temperature),
    _temperature("supply_temperature", lambda r: r.supply_temperature),
    _temperature("target_supply_temperature", lambda r: r.target_supply_temperature),
    _temperature("return_temperature", lambda r: r.return_temperature),
    _temperature("hot_water_temperature", lambda r: r.hot_water_temperature),
    _temperature("source_in_temperature", lambda r: r.source_in_temperature),
    _temperature("source_out_temperature", lambda r: r.source_out_temperature),
    EcoforestSensorDescription(
        key="heating_pressure",
        translation_key="heating_pressure",
        device_class=SensorDeviceClass.PRESSURE,
        native_unit_of_measurement=UnitOfPressure.BAR,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda r: r.heating_pressure,
    ),
    EcoforestSensorDescription(
        key="source_pressure",
        translation_key="source_pressure",
        device_class=SensorDeviceClass.PRESSURE,
        native_unit_of_measurement=UnitOfPressure.BAR,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=1,
        value_fn=lambda r: r.source_pressure,
    ),
    _power("power_consumption", lambda r: r.power_consumption),
    _power("heat_output", lambda r: r.heat_output),
    _power("cooling_output", lambda r: r.cooling_output),
    _performance("cop", lambda r: r.cop),
    _performance("eer", lambda r: r.eer),
    _performance(
        "seasonal_performance_factor", lambda r: r.seasonal_performance_factor
    ),
    EcoforestSensorDescription(
        key="compressor_speed",
        translation_key="compressor_speed",
        native_unit_of_measurement=REVOLUTIONS_PER_MINUTE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_fn=lambda r: r.compressor_speed,
    ),
    EcoforestSensorDescription(
        key="activity",
        translation_key="activity",
        device_class=SensorDeviceClass.ENUM,
        options=[activity.value for activity in Activity],
        value_fn=lambda r: r.activity.value,
    ),
    EcoforestSensorDescription(
        key="alarm_cause",
        translation_key="alarm_cause",
        device_class=SensorDeviceClass.ENUM,
        options=list(ALARM_CAUSES),
        value_fn=lambda r: r.alarm_cause,
        attributes_fn=lambda r: {"active": list(r.active_alarms)},
    ),
    EcoforestSensorDescription(
        key="season",
        translation_key="season",
        device_class=SensorDeviceClass.ENUM,
        options=[season.value for season in Season],
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda r: None if r.season is None else r.season.value,
    ),
    EcoforestSensorDescription(
        key="compressor_hours",
        translation_key="compressor_hours",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=0,
        value_fn=lambda r: r.compressor_hours,
    ),
    EcoforestSensorDescription(
        key="compressor_starts",
        translation_key="compressor_starts",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda r: r.compressor_starts,
    ),
    _last_12_months("heat_last_12_months", lambda r: r.heat_last_12_months),
    _last_12_months("cooling_last_12_months", lambda r: r.cooling_last_12_months),
    _last_12_months(
        "electricity_last_12_months", lambda r: r.electricity_last_12_months
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EcoforestConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors of the heat pump."""
    coordinator = entry.runtime_data
    async_add_entities(
        EcoforestSensor(coordinator, description) for description in SENSORS
    )


class EcoforestSensor(EcoforestEntity, SensorEntity):
    """One value of the heat pump."""

    entity_description: EcoforestSensorDescription

    @property
    def native_value(self) -> StateType:
        """The value from the last poll, unknown when the pump gives none."""
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        """Extra values, such as every active alarm next to the cause."""
        attributes_fn = self.entity_description.attributes_fn
        return attributes_fn(self.coordinator.data) if attributes_fn else None
