"""The hot water tank: show it, set the temperature, turn it on and off."""

from __future__ import annotations

from freezegun.api import FrozenDateTimeFactory
from modbus_connection import ModbusTimeoutError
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
    STATE_HEAT_PUMP,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_TEMPERATURE,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.ecoforest_modbus.const import SCAN_INTERVAL

HOT_WATER = "water_heater.ecoforest_ecogeo_hot_water"


async def _call(hass: HomeAssistant, service: str, **data: object) -> None:
    await hass.services.async_call(
        WATER_HEATER, service, {ATTR_ENTITY_ID: HOT_WATER, **data}, blocking=True
    )


async def test_shows_the_tank(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    state = hass.states.get(HOT_WATER)

    assert state.state == STATE_HEAT_PUMP
    assert state.attributes[ATTR_CURRENT_TEMPERATURE] == 45.4
    assert state.attributes[ATTR_TEMPERATURE] == 45.0
    assert state.attributes[ATTR_MIN_TEMP] == 0
    assert state.attributes[ATTR_MAX_TEMP] == 82
    assert state.attributes[ATTR_OPERATION_LIST] == [STATE_OFF, STATE_HEAT_PUMP]


async def test_set_temperature_writes_the_setpoint_and_shows_it_at_once(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, writes: list[WriteEvent]
) -> None:
    await _call(hass, SERVICE_SET_TEMPERATURE, **{ATTR_TEMPERATURE: 50})

    assert [(e.address, e.values) for e in writes] == [(17, [500])]
    assert hass.states.get(HOT_WATER).attributes[ATTR_TEMPERATURE] == 50.0


async def test_turn_off_and_on(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    loaded_entry: MockConfigEntry,
    writes: list[WriteEvent],
) -> None:
    await _call(hass, SERVICE_TURN_OFF)
    assert hass.states.get(HOT_WATER).state == STATE_OFF

    await _call(hass, SERVICE_TURN_ON)
    assert hass.states.get(HOT_WATER).state == STATE_HEAT_PUMP

    assert [(e.address, e.values) for e in writes] == [(106, [False]), (106, [True])]


async def test_the_mode_choice_turns_hot_water_off_and_on(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, writes: list[WriteEvent]
) -> None:
    await _call(hass, SERVICE_SET_OPERATION_MODE, **{ATTR_OPERATION_MODE: STATE_OFF})
    assert hass.states.get(HOT_WATER).state == STATE_OFF

    await _call(
        hass, SERVICE_SET_OPERATION_MODE, **{ATTR_OPERATION_MODE: STATE_HEAT_PUMP}
    )
    assert hass.states.get(HOT_WATER).state == STATE_HEAT_PUMP

    assert [(e.address, e.values) for e in writes] == [(106, [False]), (106, [True])]


@pytest.mark.parametrize("temperature", [-1, 83])
async def test_a_temperature_out_of_range_is_refused(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    writes: list[WriteEvent],
    temperature: float,
) -> None:
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, SERVICE_SET_TEMPERATURE, **{ATTR_TEMPERATURE: temperature})

    assert err.value.translation_key == "hot_water_out_of_range"
    assert writes == []


async def test_a_silent_heat_pump_gives_an_error(
    hass: HomeAssistant, heat_pump: MockModbusUnit, loaded_entry: MockConfigEntry
) -> None:
    heat_pump.fail_write(17, ModbusTimeoutError())

    with pytest.raises(HomeAssistantError) as err:
        await _call(hass, SERVICE_SET_TEMPERATURE, **{ATTR_TEMPERATURE: 50})

    assert err.value.translation_key == "write_failed"
    assert hass.states.get(HOT_WATER).attributes[ATTR_TEMPERATURE] == 45.0


async def test_a_value_the_heat_pump_does_not_take_gives_an_error(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    loaded_entry: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "custom_components.ecoforest_modbus.ecoforest.READ_BACK_RETRY", 0
    )
    heat_pump.on_write(lambda event: heat_pump.holding.__setitem__(17, 450))

    with pytest.raises(HomeAssistantError) as err:
        await _call(hass, SERVICE_SET_TEMPERATURE, **{ATTR_TEMPERATURE: 50})

    assert err.value.translation_key == "not_applied"


async def test_a_change_from_the_thermostat_shows_up(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    loaded_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    heat_pump.holding[17] = 580
    freezer.tick(SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert hass.states.get(HOT_WATER).attributes[ATTR_TEMPERATURE] == 58.0
