"""The heating and cooling switches: turn them on and off, follow others."""

from __future__ import annotations

from freezegun.api import FrozenDateTimeFactory
from modbus_connection.mock import MockModbusUnit, WriteEvent
import pytest

from homeassistant.components.switch import DOMAIN as SWITCH
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
)
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from .conftest import next_poll, setup_entry

HEATING = "switch.ecoforest_ecogeo_heating"
COOLING = "switch.ecoforest_ecogeo_cooling"
BOTH = pytest.mark.parametrize(("entity_id", "coil"), [(HEATING, 105), (COOLING, 107)])


@BOTH
async def test_turn_off_and_on(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    writes: list[WriteEvent],
    *,
    entity_id: str,
    coil: int,
) -> None:
    assert hass.states.get(entity_id).state == STATE_ON

    for service, state in ((SERVICE_TURN_OFF, STATE_OFF), (SERVICE_TURN_ON, STATE_ON)):
        await hass.services.async_call(
            SWITCH, service, {ATTR_ENTITY_ID: entity_id}, blocking=True
        )
        assert hass.states.get(entity_id).state == state

    assert [(e.address, e.values) for e in writes] == [(coil, [False]), (coil, [True])]


@BOTH
async def test_follows_a_change_by_another_controller(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    loaded_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    writes: list[WriteEvent],
    *,
    entity_id: str,
    coil: int,
) -> None:
    heat_pump.load_raw({"coil": {coil: 0}})
    await next_poll(hass, freezer)

    assert hass.states.get(entity_id).state == STATE_OFF
    # It never puts the other controller's choice back.
    assert writes == []


async def test_no_cooling_switch_when_the_heat_pump_does_not_cool(
    hass: HomeAssistant, heat_pump: MockModbusUnit, mock_config_entry: MockConfigEntry
) -> None:
    heat_pump.load_raw({"coil": {163: 0}})
    await setup_entry(hass, mock_config_entry)

    assert hass.states.get(HEATING) is not None
    assert hass.states.get(COOLING) is None
