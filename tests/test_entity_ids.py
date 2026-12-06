"""Entity ids are the same English ids in every language.

Home Assistant builds an entity id from the entity name in the language of
the user for many languages, Dutch, German and French among them. Entity
names are only in English (states are translated), so the ids stay English
and an automation shared between users works in every language. This test
fails if a translated entity name or a renamed entity changes an id.
"""

from __future__ import annotations

from modbus_connection.mock import MockModbusUnit
import pytest

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

ENTITY_IDS = [
    "binary_sensor.ecoforest_ecogeo_alarm",
    "select.ecoforest_ecogeo_heat_pump",
    "select.ecoforest_ecogeo_operating_mode",
    "sensor.ecoforest_ecogeo_activity",
    "sensor.ecoforest_ecogeo_brine_in_temperature",
    "sensor.ecoforest_ecogeo_brine_out_temperature",
    "sensor.ecoforest_ecogeo_brine_pressure",
    "sensor.ecoforest_ecogeo_compressor_running_hours",
    "sensor.ecoforest_ecogeo_compressor_speed",
    "sensor.ecoforest_ecogeo_compressor_starts",
    "sensor.ecoforest_ecogeo_cooling_delivered_last_12_months",
    "sensor.ecoforest_ecogeo_cooling_output",
    "sensor.ecoforest_ecogeo_current_cooling_efficiency_eer",
    "sensor.ecoforest_ecogeo_current_heating_efficiency_cop",
    "sensor.ecoforest_ecogeo_electricity_used_last_12_months",
    "sensor.ecoforest_ecogeo_heat_delivered_last_12_months",
    "sensor.ecoforest_ecogeo_heat_output",
    "sensor.ecoforest_ecogeo_heating_circuit_pressure",
    "sensor.ecoforest_ecogeo_heating_return_temperature",
    "sensor.ecoforest_ecogeo_heating_supply_target",
    "sensor.ecoforest_ecogeo_heating_supply_temperature",
    "sensor.ecoforest_ecogeo_hot_water_temperature",
    "sensor.ecoforest_ecogeo_outdoor_temperature",
    "sensor.ecoforest_ecogeo_power_consumption",
    "sensor.ecoforest_ecogeo_yearly_efficiency_spf",
    "water_heater.ecoforest_ecogeo_hot_water",
]


@pytest.mark.parametrize("language", ["en", "nl", "de", "fr", "es"])
async def test_entity_ids_are_english_in_every_language(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    mock_config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    language: str,
) -> None:
    hass.config.language = language
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    entries = er.async_entries_for_config_entry(
        entity_registry, mock_config_entry.entry_id
    )
    assert sorted(entry.entity_id for entry in entries) == ENTITY_IDS
