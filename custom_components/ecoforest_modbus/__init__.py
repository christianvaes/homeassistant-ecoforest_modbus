"""The Ecoforest Modbus integration."""

from __future__ import annotations

from homeassistant.components.modbus import async_get_unit
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError, HomeAssistantError
from homeassistant.helpers import entity_registry as er

from .const import CONF_UNIT_ID, DOMAIN
from .coordinator import EcoforestConfigEntry, EcoforestCoordinator
from .ecoforest import modbus_params

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.SELECT,
    Platform.SENSOR,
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
    _remove_season_sensor(hass, entry)
    coordinator = EcoforestCoordinator(hass, entry, unit)
    # No answer raises ConfigEntryNotReady, so Home Assistant tries again later.
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)


async def async_unload_entry(hass: HomeAssistant, entry: EcoforestConfigEntry) -> None:
    """Stop polling; the Modbus integration closes the connection."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)


def _remove_season_sensor(hass: HomeAssistant, entry: EcoforestConfigEntry) -> None:
    """Remove the Season sensor of 0.1. Operating mode replaced it in 0.2."""
    registry = er.async_get(hass)
    if entity_id := registry.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{entry.entry_id}-season"
    ):
        registry.async_remove(entity_id)
