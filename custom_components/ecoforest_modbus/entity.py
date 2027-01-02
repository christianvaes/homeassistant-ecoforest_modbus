"""Base entity and device information for the heat pump."""

from __future__ import annotations

from homeassistant.const import CONF_HOST
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_SERIAL_PORT, DOMAIN
from .coordinator import EcoforestCoordinator
from .ecoforest import MANUFACTURER, MODEL
from .settings import unique_id


class EcoforestEntity(CoordinatorEntity[EcoforestCoordinator]):
    """An entity on the heat pump device."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: EcoforestCoordinator, description: EntityDescription
    ) -> None:
        """Attach to the heat pump of this config entry."""
        super().__init__(coordinator)
        self.entity_description = description
        entry = coordinator.config_entry
        # The controller has no serial number to read, so the entry names it.
        self._attr_unique_id = unique_id(entry.entry_id, description.key)
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer=MANUFACTURER,
            model=MODEL,
            sw_version=coordinator.data.firmware,
            # The settings page of the gateway.
            configuration_url=(
                None
                if CONF_SERIAL_PORT in entry.data
                else f"http://{entry.data[CONF_HOST]}"
            ),
        )
