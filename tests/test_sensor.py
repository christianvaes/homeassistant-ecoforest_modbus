"""The entities, as Home Assistant shows them."""

from __future__ import annotations

from freezegun.api import FrozenDateTimeFactory
from modbus_connection.mock import MockModbusUnit

from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNKNOWN, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from .conftest import next_poll

PREFIX = "sensor.ecoforest_ecogeo_"
ALARM = "binary_sensor.ecoforest_ecogeo_alarm"

EXPECTED = {
    "outdoor_temperature": "8.8",
    "heating_supply_temperature": "25.1",
    "heating_supply_target": "37.3",
    "heating_return_temperature": "22.0",
    "hot_water_temperature": "45.4",
    "brine_in_temperature": "3.0",
    "brine_out_temperature": "-0.3",
    "heating_circuit_pressure": "1.1",
    "brine_pressure": "1.4",
    "power_consumption": "1400",
    "heat_output": "8570",
    "cooling_output": "0",
    "current_heating_efficiency_cop": "6.1",
    "current_cooling_efficiency_eer": STATE_UNKNOWN,
    "yearly_efficiency_spf": "5.1",
    "compressor_speed": "3472",
    "activity": "heating",
    "alarm_cause": "none",
    "compressor_running_hours": "8569",
    "compressor_starts": "6617",
    "heat_delivered_last_12_months": "10400",
    "cooling_delivered_last_12_months": "4300",
    "electricity_used_last_12_months": "2800",
    "season": "winter",
}
DIAGNOSTIC = {
    "brine_pressure",
    "compressor_running_hours",
    "compressor_starts",
    "heat_delivered_last_12_months",
    "cooling_delivered_last_12_months",
    "electricity_used_last_12_months",
    "season",
}


async def test_every_sensor_shows_the_captured_value(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    shown = {
        state.entity_id.removeprefix(PREFIX): state.state
        for state in hass.states.async_all("sensor")
    }

    assert shown == EXPECTED


async def test_diagnostic_sensors_are_marked(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    entries = er.async_entries_for_config_entry(entity_registry, loaded_entry.entry_id)
    diagnostic = {
        entry.entity_id.removeprefix(PREFIX)
        for entry in entries
        if entry.entity_category is EntityCategory.DIAGNOSTIC
        and entry.domain == "sensor"
    }

    assert diagnostic == DIAGNOSTIC
    assert all(entry.unique_id.startswith(loaded_entry.entry_id) for entry in entries)


async def test_alarm_and_its_cause_follow_the_heat_pump(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    loaded_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    cause = f"{PREFIX}alarm_cause"
    assert hass.states.get(cause).attributes["active"] == []
    assert hass.states.get(ALARM).state == STATE_OFF

    heat_pump.coil[50] = False
    heat_pump.coil[26] = True
    heat_pump.coil[40] = True
    await next_poll(hass, freezer)

    state = hass.states.get(cause)
    assert state.state == "low_heating_circuit_pressure"
    assert state.attributes["active"] == ["low_heating_circuit_pressure", "coil_40"]
    assert hass.states.get(ALARM).state == STATE_ON
