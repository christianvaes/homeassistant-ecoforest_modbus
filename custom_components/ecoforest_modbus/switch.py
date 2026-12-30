"""Heating and cooling on or off, and the functions of smart control."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import EcoforestConfigEntry
from .ecoforest import COOLING_ENABLED, HEATING_ENABLED, Reading, Register
from .entity import EcoforestEntity
from .settings import applies
from .smart_control import create_switches

# One write at a time, so each one is read back before the next.
PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class EcoforestSwitchDescription(SwitchEntityDescription):
    """An on or off setting and where it lives."""

    target: Register
    value_fn: Callable[[Reading], bool]


HEATING = EcoforestSwitchDescription(
    key="heating",
    translation_key="heating",
    target=HEATING_ENABLED,
    value_fn=lambda reading: reading.heating_enabled,
)
COOLING = EcoforestSwitchDescription(
    key="cooling",
    translation_key="cooling",
    target=COOLING_ENABLED,
    value_fn=lambda reading: reading.cooling_enabled,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EcoforestConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the switches that apply."""
    coordinator = entry.runtime_data
    async_add_entities(
        EcoforestSwitch(coordinator, description)
        for description in (HEATING, COOLING)
        if applies(description.key, coordinator.data.layout)
    )
    async_add_entities(
        switch
        for switch in create_switches(coordinator)
        if applies(switch.entity_description.key, coordinator.data.layout)
    )


class EcoforestSwitch(EcoforestEntity, SwitchEntity):
    """Whether the heat pump may heat or cool when a thermostat asks for it.

    A price schedule can change the same setting. The last change wins.
    """

    entity_description: EcoforestSwitchDescription

    @property
    def is_on(self) -> bool:
        """True while it is turned on, also when the heat pump is idle."""
        return self.entity_description.value_fn(self.coordinator.data)

    async def async_turn_on(self, **kwargs: object) -> None:
        """Turn heating or cooling on."""
        await self.coordinator.async_write(self.entity_description.target, True)

    async def async_turn_off(self, **kwargs: object) -> None:
        """Turn heating or cooling off. Hot water keeps working."""
        await self.coordinator.async_write(self.entity_description.target, False)
