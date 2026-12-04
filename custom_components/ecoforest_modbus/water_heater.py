"""The hot water tank of the heat pump."""

from __future__ import annotations

from dataclasses import replace
from typing import cast

from homeassistant.components.water_heater import (
    STATE_HEAT_PUMP,
    WaterHeaterEntity,
    WaterHeaterEntityDescription,
    WaterHeaterEntityFeature,
)
from homeassistant.const import ATTR_TEMPERATURE, STATE_OFF, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .coordinator import EcoforestConfigEntry
from .ecoforest import (
    HOT_WATER_ENABLED,
    HOT_WATER_MAX,
    HOT_WATER_MIN,
    HOT_WATER_SETPOINT,
)
from .entity import EcoforestEntity

# One write at a time, so each one is read back before the next.
PARALLEL_UPDATES = 1

HOT_WATER = WaterHeaterEntityDescription(key="hot_water", translation_key="hot_water")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EcoforestConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the hot water tank."""
    async_add_entities([EcoforestHotWater(entry.runtime_data, HOT_WATER)])


class EcoforestHotWater(EcoforestEntity, WaterHeaterEntity):
    """Tank temperature, setpoint and hot water on or off.

    The thermostat and app of Ecoforest change the same settings. The last
    change wins.
    """

    _attr_supported_features = (
        WaterHeaterEntityFeature.TARGET_TEMPERATURE
        | WaterHeaterEntityFeature.OPERATION_MODE
        | WaterHeaterEntityFeature.ON_OFF
    )
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_min_temp = HOT_WATER_MIN
    _attr_max_temp = HOT_WATER_MAX
    _attr_target_temperature_step = 1.0

    @property
    def native_current_temperature(self) -> float | None:
        """Temperature of the tank."""
        return self.coordinator.data.hot_water_temperature

    @property
    def native_target_temperature(self) -> float | None:
        """Temperature the heat pump keeps the tank at."""
        return self.coordinator.data.hot_water_setpoint

    @property
    def operation_list(self) -> list[str]:
        """Off or on, as a choice in the dialog of the entity."""
        return [STATE_OFF, STATE_HEAT_PUMP]

    @property
    def current_operation(self) -> str:
        """Heat pump while hot water is on, otherwise off."""
        return STATE_HEAT_PUMP if self.coordinator.data.hot_water_enabled else STATE_OFF

    async def async_set_temperature(self, **kwargs: object) -> None:
        """Set the hot water setpoint."""
        # The water heater action has already checked that this is a number.
        temperature = float(cast(float, kwargs[ATTR_TEMPERATURE]))
        if not HOT_WATER_MIN <= temperature <= HOT_WATER_MAX:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="hot_water_out_of_range",
                translation_placeholders={
                    "min": f"{HOT_WATER_MIN:.0f}",
                    "max": f"{HOT_WATER_MAX:.0f}",
                },
            )
        await self.coordinator.async_write(
            HOT_WATER_SETPOINT,
            round(temperature * 10),
            lambda reading: replace(reading, hot_water_setpoint=round(temperature, 1)),
        )

    async def async_set_operation_mode(self, operation_mode: str) -> None:
        """Turn hot water off, or on with the heat pump."""
        if operation_mode == STATE_OFF:
            await self.async_turn_off()
        else:
            await self.async_turn_on()

    async def async_turn_on(self, **kwargs: object) -> None:
        """Turn hot water on."""
        await self.coordinator.async_write(
            HOT_WATER_ENABLED,
            1,
            lambda reading: replace(reading, hot_water_enabled=True),
        )

    async def async_turn_off(self, **kwargs: object) -> None:
        """Turn hot water off."""
        await self.coordinator.async_write(
            HOT_WATER_ENABLED,
            0,
            lambda reading: replace(reading, hot_water_enabled=False),
        )
