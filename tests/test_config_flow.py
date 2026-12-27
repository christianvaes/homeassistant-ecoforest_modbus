"""The config flow: adding a heat pump and changing its address."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from unittest.mock import patch

from modbus_connection import ModbusTimeoutError
from modbus_connection.mock import MockModbusUnit
import pytest

from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ecoforest_modbus.const import (
    CONF_ROOM_CORRECTION,
    CONF_ROOM_SENSOR,
    CONF_UNIT_ID,
    DOMAIN,
)

from .conftest import ENTRY_DATA, HOST, USER_INPUT, setup_entry

TEMPORARY_UNIT = (
    "custom_components.ecoforest_modbus.config_flow.async_get_temporary_unit"
)
NEW_INPUT = {"host": "192.0.2.20", "advanced": {"port": 4196, CONF_UNIT_ID: 20}}
NEW_DATA = {"host": "192.0.2.20", "port": 4196, CONF_UNIT_ID: 20}


@asynccontextmanager
async def _link_in_use(hass: Any, params: Any, unit_id: int) -> AsyncIterator[None]:
    raise HomeAssistantError("in use")
    yield


async def _start(hass: HomeAssistant) -> str:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {}
    return str(result["flow_id"])


async def test_user_adds_a_heat_pump(
    hass: HomeAssistant, heat_pump: MockModbusUnit
) -> None:
    flow_id = await _start(hass)

    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Ecoforest ecoGEO"
    assert result["data"] == ENTRY_DATA
    assert result["options"] == {}
    assert result["result"].unique_id is None


async def test_a_room_sensor_at_setup_gives_a_thermostat_that_is_off(
    hass: HomeAssistant, heat_pump: MockModbusUnit
) -> None:
    flow_id = await _start(hass)
    advanced = {**USER_INPUT["advanced"], CONF_ROOM_SENSOR: "sensor.room"}

    result = await hass.config_entries.flow.async_configure(
        flow_id, {**USER_INPUT, "advanced": advanced}
    )
    await hass.async_block_till_done()

    assert result["data"] == ENTRY_DATA
    assert result["options"] == {CONF_ROOM_SENSOR: "sensor.room"}
    assert hass.states.get("climate.ecoforest_ecogeo_thermostat").state == "off"


async def test_spaces_around_the_address_are_dropped(
    hass: HomeAssistant, heat_pump: MockModbusUnit
) -> None:
    flow_id = await _start(hass)

    result = await hass.config_entries.flow.async_configure(
        flow_id, {**USER_INPUT, "host": f" {HOST} "}
    )

    assert result["data"]["host"] == HOST


async def test_no_answer_can_be_corrected(
    hass: HomeAssistant, heat_pump: MockModbusUnit
) -> None:
    flow_id = await _start(hass)
    heat_pump.fail_requests(ModbusTimeoutError())

    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}

    heat_pump.fail_requests(None)
    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_another_device_is_refused(
    hass: HomeAssistant, heat_pump: MockModbusUnit
) -> None:
    flow_id = await _start(hass)
    month = heat_pump.holding[5096]
    heat_pump.holding[5096] = 0

    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "not_ecoforest"}

    heat_pump.holding[5096] = month
    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_a_gateway_in_use_with_other_settings_is_reported(
    hass: HomeAssistant, heat_pump: MockModbusUnit
) -> None:
    flow_id = await _start(hass)

    with patch(TEMPORARY_UNIT, _link_in_use):
        result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "link_in_use"}

    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_an_unexpected_error_is_reported(
    hass: HomeAssistant, heat_pump: MockModbusUnit
) -> None:
    flow_id = await _start(hass)
    heat_pump.fail_requests(RuntimeError("boom"))

    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "unknown"}

    heat_pump.fail_requests(None)
    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_the_same_heat_pump_is_not_added_twice(
    hass: HomeAssistant, heat_pump: MockModbusUnit, mock_config_entry: MockConfigEntry
) -> None:
    mock_config_entry.add_to_hass(hass)
    flow_id = await _start(hass)

    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reconfigure_moves_to_a_new_address(
    hass: HomeAssistant,
    mock_modbus_connection: Any,
    loaded_entry: MockConfigEntry,
) -> None:
    moved = mock_modbus_connection.for_unit(20)
    moved.load_raw(
        {
            "holding": dict(mock_modbus_connection.for_unit(17).holding),
            "coil": dict(mock_modbus_connection.for_unit(17).coil),
        }
    )
    result = await loaded_entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], NEW_INPUT
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert loaded_entry.data == NEW_DATA


async def test_reconfigure_with_the_same_address_is_fine(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    result = await loaded_entry.start_reconfigure_flow(hass)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert loaded_entry.data == ENTRY_DATA


@pytest.mark.parametrize(
    ("error", "expected"),
    [(ModbusTimeoutError(), "cannot_connect"), (RuntimeError("boom"), "unknown")],
)
async def test_reconfigure_keeps_the_entry_when_the_new_address_fails(
    hass: HomeAssistant,
    mock_modbus_connection: Any,
    loaded_entry: MockConfigEntry,
    error: Exception,
    expected: str,
) -> None:
    mock_modbus_connection.for_unit(20).fail_requests(error)
    result = await loaded_entry.start_reconfigure_flow(hass)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], NEW_INPUT
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": expected}
    assert loaded_entry.data == ENTRY_DATA

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"


async def test_reconfigure_refuses_the_address_of_another_entry(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    MockConfigEntry(domain=DOMAIN, title="Other", data=NEW_DATA).add_to_hass(hass)
    result = await loaded_entry.start_reconfigure_flow(hass)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], NEW_INPUT
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert loaded_entry.data == ENTRY_DATA


async def test_options_choose_a_room_sensor_and_reload(
    hass: HomeAssistant, heat_pump: MockModbusUnit, mock_config_entry: MockConfigEntry
) -> None:
    hass.states.async_set("sensor.room", "20.0", {"unit_of_measurement": "°C"})
    await setup_entry(hass, mock_config_entry)
    assert hass.states.get("climate.ecoforest_ecogeo_thermostat") is None

    result = await hass.config_entries.options.async_init(mock_config_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_ROOM_SENSOR: "sensor.room", CONF_ROOM_CORRECTION: -1.4},
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert mock_config_entry.options == {
        CONF_ROOM_SENSOR: "sensor.room",
        CONF_ROOM_CORRECTION: -1.4,
    }
    assert hass.states.get("climate.ecoforest_ecogeo_thermostat") is not None


async def test_options_without_a_sensor_leave_it_out(
    hass: HomeAssistant, heat_pump: MockModbusUnit
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Ecoforest ecoGEO",
        data=ENTRY_DATA,
        options={CONF_ROOM_SENSOR: "sensor.room"},
    )
    await setup_entry(hass, entry)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {CONF_ROOM_CORRECTION: 0}
    assert hass.states.get("climate.ecoforest_ecogeo_thermostat") is None
