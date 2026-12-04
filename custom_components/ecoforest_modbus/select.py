"""Settings of the heat pump that have a few fixed choices."""

from __future__ import annotations

from dataclasses import replace

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import EcoforestConfigEntry
from .ecoforest import HEAT_PUMP_MODE, HeatPumpMode
from .entity import EcoforestEntity

# One write at a time, so each one is read back before the next.
PARALLEL_UPDATES = 1

HEAT_PUMP = SelectEntityDescription(
    key="heat_pump",
    translation_key="heat_pump",
    entity_category=EntityCategory.CONFIG,
    options=[mode.name.lower() for mode in HeatPumpMode],
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EcoforestConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the main switch of the heat pump."""
    async_add_entities([EcoforestHeatPump(entry.runtime_data, HEAT_PUMP)])


class EcoforestHeatPump(EcoforestEntity, SelectEntity):
    """Off, on or emergency, the choices the app of Ecoforest offers."""

    @property
    def current_option(self) -> str | None:
        """The mode the heat pump is in; unknown for a value Ecoforest does not document."""
        mode = self.coordinator.data.heat_pump_mode
        return mode.name.lower() if mode is not None else None

    async def async_select_option(self, option: str) -> None:
        """Switch the heat pump to ``option``."""
        mode = HeatPumpMode[option.upper()]
        await self.coordinator.async_write(
            HEAT_PUMP_MODE,
            mode.value,
            lambda reading: replace(reading, heat_pump_mode=mode),
        )
