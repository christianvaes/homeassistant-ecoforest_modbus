"""The hot water tank: show it, set the temperature, turn it on and off."""

from __future__ import annotations

from modbus_connection import IllegalDataValueError, ModbusTimeoutError
from modbus_connection.mock import MockModbusUnit, WriteEvent
import pytest

from homeassistant.components.water_heater import (
    ATTR_CURRENT_TEMPERATURE,
    ATTR_MAX_TEMP,
    ATTR_MIN_TEMP,
    ATTR_OPERATION_LIST,
    ATTR_OPERATION_MODE,
    DOMAIN as WATER_HEATER,
    SERVICE_SET_OPERATION_MODE,
    SERVICE_SET_TEMPERATURE,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_TEMPERATURE,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

HOT_WATER = "water_heater.ecoforest_ecogeo_hot_water"


async def _call(hass: HomeAssistant, service: str, **data: object) -> None:
    await hass.services.async_call(
        WATER_HEATER, service, {ATTR_ENTITY_ID: HOT_WATER, **data}, blocking=True
    )


async def test_shows_the_tank(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    state = hass.states.get(HOT_WATER)

    assert state.state == STATE_ON
    assert state.attributes[ATTR_CURRENT_TEMPERATURE] == 45.4
    assert state.attributes[ATTR_TEMPERATURE] == 45.0
    assert state.attributes[ATTR_MIN_TEMP] == 0
    assert state.attributes[ATTR_MAX_TEMP] == 82
    assert state.attributes[ATTR_OPERATION_LIST] == [STATE_OFF, STATE_ON]


async def test_set_temperature_writes_the_setpoint_and_shows_it_at_once(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, writes: list[WriteEvent]
) -> None:
    await _call(hass, SERVICE_SET_TEMPERATURE, **{ATTR_TEMPERATURE: 50})

    assert [(e.address, e.values) for e in writes] == [(17, [500])]
    assert hass.states.get(HOT_WATER).attributes[ATTR_TEMPERATURE] == 50.0


async def test_set_temperature_with_a_mode_sets_both(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, writes: list[WriteEvent]
) -> None:
    await _call(
        hass,
        SERVICE_SET_TEMPERATURE,
        **{ATTR_TEMPERATURE: 50, ATTR_OPERATION_MODE: STATE_OFF},
    )

    assert [(e.address, e.values) for e in writes] == [(17, [500]), (106, [False])]
    assert hass.states.get(HOT_WATER).state == STATE_OFF


async def test_turn_off_and_on(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, writes: list[WriteEvent]
) -> None:
    await _call(hass, SERVICE_TURN_OFF)
    assert hass.states.get(HOT_WATER).state == STATE_OFF

    await _call(hass, SERVICE_TURN_ON)
    assert hass.states.get(HOT_WATER).state == STATE_ON

    assert [(e.address, e.values) for e in writes] == [(106, [False]), (106, [True])]


async def test_the_mode_choice_turns_hot_water_off_and_on(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, writes: list[WriteEvent]
) -> None:
    await _call(hass, SERVICE_SET_OPERATION_MODE, **{ATTR_OPERATION_MODE: STATE_OFF})
    assert hass.states.get(HOT_WATER).state == STATE_OFF

    await _call(hass, SERVICE_SET_OPERATION_MODE, **{ATTR_OPERATION_MODE: STATE_ON})
    assert hass.states.get(HOT_WATER).state == STATE_ON

    assert [(e.address, e.values) for e in writes] == [(106, [False]), (106, [True])]


async def test_a_temperature_out_of_range_is_refused(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, writes: list[WriteEvent]
) -> None:
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, SERVICE_SET_TEMPERATURE, **{ATTR_TEMPERATURE: 83})

    assert err.value.translation_key == "hot_water_out_of_range"
    assert err.value.translation_placeholders == {"min": "0", "max": "82"}
    assert writes == []


async def test_a_silent_heat_pump_gives_an_error(
    hass: HomeAssistant, heat_pump: MockModbusUnit, loaded_entry: MockConfigEntry
) -> None:
    heat_pump.fail_read(17, ModbusTimeoutError())

    with pytest.raises(HomeAssistantError) as err:
        await _call(hass, SERVICE_SET_TEMPERATURE, **{ATTR_TEMPERATURE: 50})

    assert err.value.translation_key == "write_failed"
    assert hass.states.get(HOT_WATER).attributes[ATTR_TEMPERATURE] == 45.0


async def test_a_lost_answer_to_the_write_may_have_changed_it(
    hass: HomeAssistant, heat_pump: MockModbusUnit, loaded_entry: MockConfigEntry
) -> None:
    heat_pump.fail_write(17, ModbusTimeoutError())

    with pytest.raises(HomeAssistantError) as err:
        await _call(hass, SERVICE_SET_TEMPERATURE, **{ATTR_TEMPERATURE: 50})

    assert err.value.translation_key == "write_unconfirmed"
    assert [w.outcome for w in loaded_entry.runtime_data.writes] == ["unconfirmed"]


async def test_a_refused_value_is_not_changed(
    hass: HomeAssistant, heat_pump: MockModbusUnit, loaded_entry: MockConfigEntry
) -> None:
    heat_pump.fail_write(17, IllegalDataValueError())

    with pytest.raises(HomeAssistantError) as err:
        await _call(hass, SERVICE_SET_TEMPERATURE, **{ATTR_TEMPERATURE: 50})

    assert err.value.translation_key == "write_refused"
    assert [w.outcome for w in loaded_entry.runtime_data.writes] == ["refused"]
