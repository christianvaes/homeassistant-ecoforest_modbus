"""Setting up, polling and unloading the integration."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
from modbus_connection import ModbusConnectionError, ModbusTimeoutError
from modbus_connection.mock import MockModbusUnit
import pytest

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.ecoforest_modbus.const import DOMAIN, SCAN_INTERVAL

OUTDOOR = "sensor.ecoforest_ecogeo_outdoor_temperature"


async def _next_poll(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.tick(SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_setup_and_unload(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    assert loaded_entry.state is ConfigEntryState.LOADED
    assert hass.states.get(OUTDOOR).state == "8.8"

    assert await hass.config_entries.async_unload(loaded_entry.entry_id)
    await hass.async_block_till_done()

    assert loaded_entry.state is ConfigEntryState.NOT_LOADED
    assert hass.states.get(OUTDOOR).state == STATE_UNAVAILABLE


async def test_the_device_shows_what_the_heat_pump_is(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
) -> None:
    device = device_registry.async_get_device_by_identifier(
        (DOMAIN, loaded_entry.entry_id), loaded_entry.entry_id
    )

    assert device is not None
    assert device.manufacturer == "Ecoforest"
    assert device.model == "ecoGEO"
    assert device.sw_version == "0.4.52"
    assert device.configuration_url == "http://192.0.2.10"


async def test_setup_is_retried_when_the_heat_pump_is_silent(
    hass: HomeAssistant, heat_pump: MockModbusUnit, mock_config_entry: MockConfigEntry
) -> None:
    heat_pump.fail_requests(ModbusTimeoutError())
    mock_config_entry.add_to_hass(hass)

    assert not await hass.config_entries.async_setup(mock_config_entry.entry_id)

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_setup_fails_when_the_gateway_is_used_with_other_settings(
    hass: HomeAssistant, heat_pump: MockModbusUnit, mock_config_entry: MockConfigEntry
) -> None:
    def in_use(*args: Any) -> None:
        raise HomeAssistantError("in use")

    mock_config_entry.add_to_hass(hass)
    with patch("custom_components.ecoforest_modbus.async_get_unit", in_use):
        assert not await hass.config_entries.async_setup(mock_config_entry.entry_id)

    assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR


async def test_entities_follow_the_heat_pump(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    loaded_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    heat_pump.holding[11] = 91

    await _next_poll(hass, freezer)

    assert hass.states.get(OUTDOOR).state == "9.1"


async def test_a_silent_heat_pump_is_unavailable_until_it_answers_again(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    loaded_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    heat_pump.fail_requests(ModbusTimeoutError())
    await _next_poll(hass, freezer)
    await _next_poll(hass, freezer)

    assert hass.states.get(OUTDOOR).state == STATE_UNAVAILABLE
    assert loaded_entry.state is ConfigEntryState.LOADED
    assert caplog.text.count("The heat pump does not answer") == 1

    heat_pump.fail_requests(None)
    await _next_poll(hass, freezer)

    assert hass.states.get(OUTDOOR).state == "8.8"


async def test_one_failed_request_is_tried_again_in_the_same_poll(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    loaded_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    read = heat_pump.read_holding_registers
    failures = [ModbusConnectionError("could not open")]

    async def fail_once(address: int, count: int) -> list[int]:
        if failures:
            raise failures.pop()
        return await read(address, count)

    heat_pump.holding[11] = 91
    with patch.object(heat_pump, "read_holding_registers", fail_once):
        await _next_poll(hass, freezer)

    assert hass.states.get(OUTDOOR).state == "9.1"
