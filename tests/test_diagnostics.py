"""The diagnostics download."""

from __future__ import annotations

from modbus_connection import ModbusTimeoutError
from modbus_connection.mock import MockModbusUnit
from syrupy.assertion import SnapshotAssertion

from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ecoforest_modbus.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.ecoforest_modbus.ecoforest import COOLING_FIXED_SUPPLY

from .conftest import HOST


async def test_diagnostics_match_the_snapshot_and_hide_the_address(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, snapshot: SnapshotAssertion
) -> None:
    result = await async_get_config_entry_diagnostics(hass, loaded_entry)

    assert result == snapshot
    assert HOST not in str(result)


async def test_diagnostics_without_an_answer_still_give_the_last_reading(
    hass: HomeAssistant, heat_pump: MockModbusUnit, loaded_entry: MockConfigEntry
) -> None:
    heat_pump.fail_requests(ModbusTimeoutError())

    result = await async_get_config_entry_diagnostics(hass, loaded_entry)

    assert result["registers"] == {"error": "ModbusTimeoutError"}
    assert result["reading"]["firmware"] == "0.4.52"


async def test_diagnostics_list_the_writes_of_the_integration(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    await loaded_entry.runtime_data.async_write(COOLING_FIXED_SUPPLY, 19.0)

    result = await async_get_config_entry_diagnostics(hass, loaded_entry)

    assert [
        {key: value for key, value in write.items() if key != "time"}
        for write in result["writes"]
    ] == [{"register": "holding 54", "old": 180, "new": 190, "outcome": "applied"}]
    assert result["writes"][0]["time"]
