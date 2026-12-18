"""The choices: heat pump on, off or emergency, operating mode and curve correction."""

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
from homeassistant.const import ATTR_ENTITY_ID, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from .conftest import next_poll

HEAT_PUMP = "select.ecoforest_ecogeo_heat_pump"
MODE = "select.ecoforest_ecogeo_operating_mode"
CORRECTION = "select.ecoforest_ecogeo_heating_curve_correction"


async def _select(hass: HomeAssistant, entity_id: str, option: str) -> None:
    await hass.services.async_call(
        SELECT,
        SERVICE_SELECT_OPTION,
        {ATTR_ENTITY_ID: entity_id, ATTR_OPTION: option},
        blocking=True,
    )


@pytest.mark.parametrize(
    ("entity_id", "state", "options"),
    [
        (HEAT_PUMP, "on", ["off", "on", "emergency"]),
        (MODE, "heat", ["heat", "cool", "auto"]),
        # In ascending order, so select_next and select_previous step the curve.
        (CORRECTION, "none", ["minus_4", "minus_2", "none", "plus_2", "plus_4"]),
    ],
)
async def test_choices_are_controls_showing_what_is_set(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    *,
    entity_id: str,
    state: str,
    options: list[str],
) -> None:
    shown = hass.states.get(entity_id)

    assert shown.state == state
    assert shown.attributes[ATTR_OPTIONS] == options
    entry = entity_registry.async_get(entity_id)
    assert entry.entity_category is None
    assert entry.disabled_by is None


@pytest.mark.parametrize(
    ("entity_id", "option", "address", "value"),
    [
        (HEAT_PUMP, "off", 5058, 0),
        (HEAT_PUMP, "emergency", 5058, 2),
        (MODE, "cool", 5024, 1),
        (MODE, "auto", 5024, 2),
        (CORRECTION, "minus_4", 5140, 0),
        (CORRECTION, "plus_2", 5140, 3),
    ],
)
async def test_a_choice_writes_its_register(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    writes: list[WriteEvent],
    *,
    entity_id: str,
    option: str,
    address: int,
    value: int,
) -> None:
    await _select(hass, entity_id, option)

    assert [(e.address, e.values) for e in writes] == [(address, [value])]
    assert hass.states.get(entity_id).state == option


@pytest.mark.parametrize(
    ("entity_id", "address", "value"),
    [(HEAT_PUMP, 5058, 3), (MODE, 5024, 7), (CORRECTION, 5140, 7)],
)
async def test_an_undocumented_value_is_unknown(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    loaded_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    *,
    entity_id: str,
    address: int,
    value: int,
) -> None:
    heat_pump.holding[address] = value
    await next_poll(hass, freezer)

    assert hass.states.get(entity_id).state == STATE_UNKNOWN
