"""Binary sensors of the heat pump."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import EcoforestConfigEntry
from .entity import EcoforestEntity

# The coordinator does the reading, so entities never update in parallel.
PARALLEL_UPDATES = 0

ALARM = BinarySensorEntityDescription(
    key="alarm",
    translation_key="alarm",
    device_class=BinarySensorDeviceClass.PROBLEM,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EcoforestConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the alarm of the heat pump."""
    async_add_entities([EcoforestAlarm(entry.runtime_data, ALARM)])


class EcoforestAlarm(EcoforestEntity, BinarySensorEntity):
    """On while the heat pump reports an alarm."""

    @property
    def is_on(self) -> bool:
        """Whether an alarm is active."""
        return self.coordinator.data.alarm
