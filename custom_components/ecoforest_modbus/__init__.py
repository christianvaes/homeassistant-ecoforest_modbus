"""The Ecoforest Modbus integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.modbus import async_get_unit
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryError, HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_entity_registry_updated_event

from .const import (
    CONF_BAUDRATE,
    CONF_BYTESIZE,
    CONF_DELAY,
    CONF_PARITY,
    CONF_PRICE_SENSOR,
    CONF_ROOM_SENSOR,
    CONF_SERIAL_PORT,
    CONF_SMART_CONTROL,
    CONF_STOPBITS,
    CONF_UNIT_ID,
    CONF_WEATHER,
    COOLING_BY_PRICE,
    DATA_DEMAND_WRITTEN,
    DOMAIN,
    HEATING_BY_PRICE,
    HOT_WATER_BY_PRICE,
    MODE_BY_WEATHER,
    THERMOSTAT_KEY,
)
from .coordinator import EcoforestConfigEntry, EcoforestCoordinator
from .ecoforest import modbus_params, serial_modbus_params
from .settings import unique_id
from .smart_control import (
    SmartControl,
    async_remove_stored,
    async_turn_on_what_was_left_off,
    smart_functions,
)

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
    serial_port = entry.data.get(CONF_SERIAL_PORT)
    params = (
        serial_modbus_params(
            serial_port,
            entry.data.get(CONF_BAUDRATE, 19200),
            entry.data.get(CONF_BYTESIZE, 8),
            entry.data.get(CONF_PARITY, "N"),
            entry.data.get(CONF_STOPBITS, 2),
        )
        if serial_port
        else modbus_params(
            entry.data[CONF_HOST],
            entry.data[CONF_PORT],
        )
    )
    try:
        unit = async_get_unit(hass, entry, params, entry.data[CONF_UNIT_ID])
    except HomeAssistantError as err:
        # Another integration uses this gateway with other link settings.
        raise ConfigEntryError(
            translation_domain=DOMAIN, translation_key="link_in_use"
        ) from err
    if serial_port:
        unit.require_connect_delay(entry.data.get(CONF_DELAY, 5))
    coordinator = EcoforestCoordinator(hass, entry, unit)
    # No answer raises ConfigEntryNotReady, so Home Assistant tries again later.
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    if not _has_thermostat(hass, entry) and entry.data.get(DATA_DEMAND_WRITTEN):
        # The thermostat could not end its demand when it went away, and
        # without a thermostat nothing else would.
        await coordinator.async_end_demand()
    await async_turn_on_what_was_left_off(coordinator)
    _remove_unused_functions(hass, entry)
    if smart_functions(entry.options):
        coordinator.smart_control = SmartControl(hass, entry)
        entry.async_on_unload(await coordinator.smart_control.async_start())
    _follow_chosen_entities(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)


async def async_unload_entry(hass: HomeAssistant, entry: EcoforestConfigEntry) -> None:
    """Stop polling. The Modbus integration closes the connection."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)
    await entry.runtime_data.async_close()


def _follow_chosen_entities(hass: HomeAssistant, entry: EcoforestConfigEntry) -> None:
    """Keep using a sensor or weather source when it gets a new entity id."""
    options = entry.options
    smart = options.get(CONF_SMART_CONTROL, {})
    chosen = [
        entity_id
        for entity_id in (
            options.get(CONF_ROOM_SENSOR),
            smart.get(CONF_PRICE_SENSOR),
            smart.get(CONF_WEATHER),
        )
        if entity_id
    ]
    if not chosen:
        return

    @callback
    def renamed(event: Event[er.EventEntityRegistryUpdatedData]) -> None:
        data = event.data
        if data["action"] != "update" or "entity_id" not in data["changes"]:
            return
        old, new = data["changes"]["entity_id"], data["entity_id"]

        def follow(values: dict[str, Any]) -> dict[str, Any]:
            return {
                key: new if value == old else value for key, value in values.items()
            }

        options = follow(dict(entry.options))
        if CONF_SMART_CONTROL in options:
            options[CONF_SMART_CONTROL] = follow(options[CONF_SMART_CONTROL])
        hass.config_entries.async_update_entry(entry, options=options)
        hass.config_entries.async_schedule_reload(entry.entry_id)

    entry.async_on_unload(
        async_track_entity_registry_updated_event(hass, chosen, renamed)
    )


async def async_remove_entry(hass: HomeAssistant, entry: EcoforestConfigEntry) -> None:
    """Forget what smart control stored."""
    await async_remove_stored(hass, entry.entry_id)


def _remove_unused_functions(hass: HomeAssistant, entry: EcoforestConfigEntry) -> None:
    """Remove the switch of a function that is no longer filled in."""
    registry = er.async_get(hass)
    used = smart_functions(entry.options)
    for key in (
        HOT_WATER_BY_PRICE,
        HEATING_BY_PRICE,
        COOLING_BY_PRICE,
        MODE_BY_WEATHER,
    ):
        entity_id = registry.async_get_entity_id(
            Platform.SWITCH, DOMAIN, unique_id(entry.entry_id, key)
        )
        if entity_id is not None and key not in used:
            registry.async_remove(entity_id)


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
