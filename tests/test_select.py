"""The main switch of the heat pump: off, on or emergency."""

from __future__ import annotations

from freezegun.api import FrozenDateTimeFactory
from modbus_connection.mock import MockModbusUnit, WriteEvent
import pytest

from homeassistant.components.select import (
    ATTR_OPTION,
    ATTR_OPTIONS,
    DOMAIN as SELECT,
    SERVICE_SELECT_OPTION,
)
from homeassistant.const import ATTR_ENTITY_ID, STATE_UNKNOWN, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.ecoforest_modbus.const import SCAN_INTERVAL

HEAT_PUMP = "select.ecoforest_ecogeo_heat_pump"


async def test_shows_the_mode_as_a_setting(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    state = hass.states.get(HEAT_PUMP)

    assert state.state == "on"
    assert state.attributes[ATTR_OPTIONS] == ["off", "on", "emergency"]
    entry = entity_registry.async_get(HEAT_PUMP)
    assert entry.entity_category is EntityCategory.CONFIG
    assert entry.disabled_by is None


@pytest.mark.parametrize(("option", "value"), [("off", 0), ("emergency", 2)])
async def test_select_writes_the_mode(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    writes: list[WriteEvent],
    option: str,
    value: int,
) -> None:
    await hass.services.async_call(
        SELECT,
        SERVICE_SELECT_OPTION,
        {ATTR_ENTITY_ID: HEAT_PUMP, ATTR_OPTION: option},
        blocking=True,
    )

    assert [(e.address, e.values) for e in writes] == [(5058, [value])]
    assert hass.states.get(HEAT_PUMP).state == option


async def test_an_undocumented_mode_is_unknown(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    loaded_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    heat_pump.holding[5058] = 3
    freezer.tick(SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    assert hass.states.get(HEAT_PUMP).state == STATE_UNKNOWN
