"""The Ecoforest Modbus integration."""

from __future__ import annotations

from homeassistant.components.modbus import async_get_unit
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryError, HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_entity_registry_updated_event

from .const import (
    CONF_ROOM_SENSOR,
    CONF_UNIT_ID,
    DATA_DEMAND_WRITTEN,
    DOMAIN,
    THERMOSTAT_KEY,
)
from .coordinator import EcoforestConfigEntry, EcoforestCoordinator
from .ecoforest import modbus_params
from .settings import unique_id

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.CLIMATE,
    Platform.IMAGE,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.WATER_HEATER,
]


async def async_setup_entry(hass: HomeAssistant, entry: EcoforestConfigEntry) -> None:
    """Connect through the gateway and read the heat pump once."""
    params = modbus_params(entry.data[CONF_HOST], entry.data[CONF_PORT])
    try:
        unit = async_get_unit(hass, entry, params, entry.data[CONF_UNIT_ID])
    except HomeAssistantError as err:
        # Another integration uses this gateway with other link settings.
        raise ConfigEntryError(
            translation_domain=DOMAIN, translation_key="link_in_use"
        ) from err
    coordinator = EcoforestCoordinator(hass, entry, unit)
    # No answer raises ConfigEntryNotReady, so Home Assistant tries again later.
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    if not _has_thermostat(hass, entry) and entry.data.get(DATA_DEMAND_WRITTEN):
        # The thermostat could not end its demand when it went away, and
        # without a thermostat nothing else would.
        await coordinator.async_end_demand()
    _follow_room_sensor(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)


async def async_unload_entry(hass: HomeAssistant, entry: EcoforestConfigEntry) -> None:
    """Stop polling. The Modbus integration closes the connection."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)
    await entry.runtime_data.async_close()


def _follow_room_sensor(hass: HomeAssistant, entry: EcoforestConfigEntry) -> None:
    """Keep the thermostat on its room sensor when that gets a new entity id."""
    if not (sensor := entry.options.get(CONF_ROOM_SENSOR)):
        return

    @callback
    def renamed(event: Event[er.EventEntityRegistryUpdatedData]) -> None:
        data = event.data
        if data["action"] != "update" or "entity_id" not in data["changes"]:
            return
        hass.config_entries.async_update_entry(
            entry, options={**entry.options, CONF_ROOM_SENSOR: data["entity_id"]}
        )
        hass.config_entries.async_schedule_reload(entry.entry_id)

    entry.async_on_unload(
        async_track_entity_registry_updated_event(hass, sensor, renamed)
    )


def _has_thermostat(hass: HomeAssistant, entry: EcoforestConfigEntry) -> bool:
    """Tell whether the thermostat will run, and remove it when it has no sensor.

    Home Assistant keeps an entity that is no longer added in its registry.
    """
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        Platform.CLIMATE, DOMAIN, unique_id(entry.entry_id, THERMOSTAT_KEY)
    )
    if not entry.options.get(CONF_ROOM_SENSOR):
        if entity_id is not None:
            registry.async_remove(entity_id)
        return False
    entity = None if entity_id is None else registry.async_get(entity_id)
    return entity is None or entity.disabled_by is None
