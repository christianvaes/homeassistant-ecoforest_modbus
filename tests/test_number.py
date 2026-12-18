"""The temperature settings: heating curve and fixed supply temperatures."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import logging

from freezegun.api import FrozenDateTimeFactory
from modbus_connection import ModbusError
from modbus_connection.mock import MockModbusUnit, WriteEvent
import pytest

from homeassistant.components.number import (
    ATTR_MAX,
    ATTR_MIN,
    ATTR_STEP,
    ATTR_VALUE,
    DOMAIN as NUMBER,
    SERVICE_SET_VALUE,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID, STATE_UNKNOWN, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.ecoforest_modbus.const import SCAN_INTERVAL
from custom_components.ecoforest_modbus.coordinator import LAYOUT_HOLD
from custom_components.ecoforest_modbus.ecoforest import (
    CURVE_HIGHEST_POINT as HIGHEST_POINT,
)
from custom_components.ecoforest_modbus.number import NUMBERS
from custom_components.ecoforest_modbus.select import CURVE_CORRECTION_SELECT
from custom_components.ecoforest_modbus.settings import SETTINGS

from .conftest import next_poll, setup_entry, signed

PREFIX = "number.ecoforest_ecogeo_"
LAYOUT_POLLS = int(LAYOUT_HOLD / SCAN_INTERVAL)
"""Polls in a minute. A new layout is first seen one poll after it changed."""
HIGHEST = f"{PREFIX}heating_curve_highest_point"
EXTERNAL = f"{PREFIX}heating_curve_external_point"
RANGE = f"{PREFIX}heating_curve_range_point"
HEATING_FIXED = f"{PREFIX}heating_fixed_supply_temperature"
COOLING = f"{PREFIX}cooling_supply_temperature"
CORRECTION = "select.ecoforest_ecogeo_heating_curve_correction"


async def _enable_all(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Turn on the settings that are off by default, as a user would.

    Home Assistant reloads the entry by itself a while after that.
    """
    registry = er.async_get(hass)
    for item in er.async_entries_for_config_entry(registry, entry.entry_id):
        if item.disabled_by is not None:
            registry.async_update_entity(item.entity_id, disabled_by=None)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=1))
    await hass.async_block_till_done()


@pytest.fixture
async def enabled_entry(
    hass: HomeAssistant, heat_pump: MockModbusUnit, mock_config_entry: MockConfigEntry
) -> MockConfigEntry:
    """The integration with every setting turned on."""
    await setup_entry(hass, mock_config_entry)
    await _enable_all(hass, mock_config_entry)
    return mock_config_entry


async def _set(hass: HomeAssistant, entity_id: str, value: float) -> None:
    await hass.services.async_call(
        NUMBER,
        SERVICE_SET_VALUE,
        {ATTR_ENTITY_ID: entity_id, ATTR_VALUE: value},
        blocking=True,
    )


async def test_installer_settings_are_off_by_default_except_cooling(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    for entity_id in (HIGHEST, EXTERNAL, RANGE):
        entry = entity_registry.async_get(entity_id)
        assert entry.entity_category is EntityCategory.CONFIG
        assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    cooling = entity_registry.async_get(COOLING)
    assert cooling.entity_category is EntityCategory.CONFIG
    assert cooling.disabled_by is None
    assert entity_registry.async_get(HEATING_FIXED) is None


async def test_settings_show_the_heat_pump_values_and_ranges(
    hass: HomeAssistant, enabled_entry: MockConfigEntry
) -> None:
    expected = {
        HIGHEST: ("42.0", 15.0, 55.0),
        EXTERNAL: ("0.0", -15.0, 30.0),
        RANGE: ("21.0", 0.0, 35.0),
        COOLING: ("18.0", 6.0, 30.0),
    }
    for entity_id, (value, low, high) in expected.items():
        state = hass.states.get(entity_id)
        assert state.state == value, entity_id
        assert state.attributes[ATTR_MIN] == low
        assert state.attributes[ATTR_MAX] == high
        assert state.attributes[ATTR_STEP] == 0.5


@pytest.mark.parametrize(
    ("entity_id", "value", "address", "raw"),
    [
        (HIGHEST, 40.5, 36, 405),
        (EXTERNAL, -0.5, 35, 0xFFFB),
        (RANGE, 20.0, 34, 200),
        (COOLING, 19.5, 54, 195),
    ],
)
async def test_a_setting_is_written(
    hass: HomeAssistant,
    enabled_entry: MockConfigEntry,
    *,
    writes: list[WriteEvent],
    entity_id: str,
    value: float,
    address: int,
    raw: int,
) -> None:
    await _set(hass, entity_id, value)

    assert [(e.address, e.values) for e in writes] == [(address, [raw])]
    assert float(hass.states.get(entity_id).state) == value


async def test_a_write_is_logged_and_kept_for_the_diagnostics(
    hass: HomeAssistant,
    enabled_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)

    await _set(hass, HIGHEST, 40.0)

    assert "Wrote holding 36 from 420 to 400: applied" in caplog.text
    writes = list(enabled_entry.runtime_data.writes)
    assert [
        (str(w.change.target), w.change.old, w.change.new, w.outcome) for w in writes
    ] == [("holding 36", 420, 400, "applied")]


async def test_the_same_value_is_not_written_again(
    hass: HomeAssistant, enabled_entry: MockConfigEntry, writes: list[WriteEvent]
) -> None:
    await _set(hass, COOLING, 18.0)

    assert writes == []
    assert list(enabled_entry.runtime_data.writes) == []


async def test_a_curve_the_wrong_way_round_is_refused(
    hass: HomeAssistant, enabled_entry: MockConfigEntry, writes: list[WriteEvent]
) -> None:
    with pytest.raises(ServiceValidationError) as caught:
        await _set(hass, EXTERNAL, 21.0)

    assert caught.value.translation_key == "external_below_range"
    assert caught.value.translation_placeholders == {
        "highest": "42.0",
        "external": "21.0",
        "range": "21.0",
    }
    assert writes == []


async def test_the_curve_check_uses_the_heat_pump_values_now(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    enabled_entry: MockConfigEntry,
    writes: list[WriteEvent],
) -> None:
    # Raised in eModul a moment ago, before the next poll. With the polled
    # range point of 21.0 this external point would be refused.
    heat_pump.holding[34] = signed(25.0)

    await _set(hass, EXTERNAL, 22.0)

    assert [(e.address, e.values) for e in writes] == [(35, [220])]


async def test_the_range_holds_even_when_the_action_is_bypassed(
    hass: HomeAssistant, enabled_entry: MockConfigEntry, writes: list[WriteEvent]
) -> None:
    entity = hass.data["entity_components"][NUMBER].get_entity(HIGHEST)

    with pytest.raises(ServiceValidationError) as caught:
        await entity.async_set_native_value(60.0)

    assert caught.value.translation_key == "setting_out_of_range"
    assert caught.value.translation_placeholders == {"min": "15.0", "max": "55.0"}
    assert writes == []


async def test_a_setting_outside_its_range_is_unknown_and_not_written(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    enabled_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    writes: list[WriteEvent],
) -> None:
    heat_pump.holding[54] = signed(40.0)
    await next_poll(hass, freezer)

    assert hass.states.get(COOLING).state == STATE_UNKNOWN
    with pytest.raises(HomeAssistantError) as caught:
        await _set(hass, COOLING, 18.0)
    assert not isinstance(caught.value, ServiceValidationError)
    assert caught.value.translation_key == "setting_unknown"
    assert writes == []


async def test_a_value_that_does_not_read_back_is_an_error(
    hass: HomeAssistant, heat_pump: MockModbusUnit, enabled_entry: MockConfigEntry
) -> None:
    heat_pump.on_write(lambda event: heat_pump.holding.__setitem__(54, 180))

    with pytest.raises(HomeAssistantError) as caught:
        await _set(hass, COOLING, 20.0)

    assert caught.value.translation_key == "not_applied"
    assert [w.outcome for w in enabled_entry.runtime_data.writes] == ["not_applied"]


async def test_a_fixed_temperature_shows_the_fixed_supply_instead_of_the_curve(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    mock_config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    heat_pump.coil[118] = False
    await setup_entry(hass, mock_config_entry)
    await _enable_all(hass, mock_config_entry)

    assert hass.states.get(HEATING_FIXED).state == "40.0"
    for entity_id in (HIGHEST, EXTERNAL, RANGE, CORRECTION):
        assert entity_registry.async_get(entity_id) is None


async def test_no_cooling_setting_when_cooling_is_off(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    mock_config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    heat_pump.coil[163] = False
    await setup_entry(hass, mock_config_entry)

    assert entity_registry.async_get(COOLING) is None


async def test_the_settings_follow_when_the_installer_changes_the_heating(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    enabled_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    freezer: FrozenDateTimeFactory,
) -> None:
    heat_pump.coil[118] = False

    for _ in range(LAYOUT_POLLS):
        await next_poll(hass, freezer)
    # Less than a minute is not enough: an odd reading must change nothing.
    assert entity_registry.async_get(HIGHEST) is not None

    await next_poll(hass, freezer)

    assert enabled_entry.state is ConfigEntryState.LOADED
    for entity_id in (HIGHEST, EXTERNAL, RANGE, CORRECTION):
        assert entity_registry.async_get(entity_id) is None
    assert entity_registry.async_get(HEATING_FIXED) is not None


async def test_a_short_change_does_not_reload(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    enabled_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    freezer: FrozenDateTimeFactory,
) -> None:
    coordinator = enabled_entry.runtime_data
    for _ in range(2):
        heat_pump.coil[163] = False
        for _ in range(LAYOUT_POLLS - 1):
            await next_poll(hass, freezer)
        heat_pump.coil[163] = True
        await next_poll(hass, freezer)

    assert enabled_entry.runtime_data is coordinator
    assert entity_registry.async_get(COOLING) is not None


async def test_alternating_odd_readings_do_not_reload(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    enabled_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    coordinator = enabled_entry.runtime_data
    for poll in range(2 * LAYOUT_POLLS):
        heat_pump.coil[118] = poll % 2 == 0
        heat_pump.coil[163] = poll % 2 == 1
        await next_poll(hass, freezer)

    assert enabled_entry.runtime_data is coordinator


async def test_an_odd_layout_at_startup_settles_on_the_real_one(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    enabled_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    freezer: FrozenDateTimeFactory,
) -> None:
    # Home Assistant starts while the controller still reports odd values.
    heat_pump.coil[118] = False
    heat_pump.coil[163] = False
    await hass.config_entries.async_reload(enabled_entry.entry_id)
    await hass.async_block_till_done()
    heat_pump.coil[118] = True
    heat_pump.coil[163] = True
    for _ in range(LAYOUT_POLLS - 1):
        await next_poll(hass, freezer)
    # Nothing is removed while the odd layout is shown.
    for entity_id in (HIGHEST, EXTERNAL, RANGE, CORRECTION, COOLING):
        assert entity_registry.async_get(entity_id) is not None

    for _ in range(LAYOUT_POLLS + 1):
        await next_poll(hass, freezer)

    assert enabled_entry.state is ConfigEntryState.LOADED
    assert hass.states.get(HIGHEST).state == "42.0"
    assert hass.states.get(COOLING).state == "18.0"
    assert entity_registry.async_get(HEATING_FIXED) is None


async def test_unloading_finishes_a_running_write_and_refuses_later_ones(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    enabled_entry: MockConfigEntry,
    writes: list[WriteEvent],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    read = heat_pump.read_holding_registers
    release = asyncio.Event()
    reading_back = asyncio.Event()

    async def slow_read_back(address: int, count: int) -> list[int]:
        if address == 54 and writes:
            reading_back.set()
            await release.wait()
        return await read(address, count)

    monkeypatch.setattr(heat_pump, "read_holding_registers", slow_read_back)
    coordinator = enabled_entry.runtime_data
    write = hass.async_create_task(_set(hass, COOLING, 19.0))
    await reading_back.wait()
    unload = hass.async_create_task(
        hass.config_entries.async_unload(enabled_entry.entry_id)
    )
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    # The unload waits for the running write.
    assert not unload.done()
    release.set()
    await write
    assert await unload

    # A write that still arrives, for example from a script, is refused.
    with pytest.raises(HomeAssistantError) as caught:
        await coordinator.async_write(HIGHEST_POINT, 40.0)
    assert caught.value.translation_key == "closing"
    assert [e.address for e in writes] == [54]


async def test_another_unknown_curve_point_is_named(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    enabled_entry: MockConfigEntry,
    writes: list[WriteEvent],
) -> None:
    heat_pump.holding[34] = signed(80.0)

    with pytest.raises(HomeAssistantError) as caught:
        await _set(hass, HIGHEST, 40.0)

    assert caught.value.translation_key == "curve_point_unknown"
    assert writes == []


async def test_fahrenheit_is_rounded_to_half_degrees_celsius(
    hass: HomeAssistant, enabled_entry: MockConfigEntry, writes: list[WriteEvent]
) -> None:
    hass.config.units = US_CUSTOMARY_SYSTEM

    # 110 °F is 43.3 °C, which becomes 43.5 °C.
    await _set(hass, HIGHEST, 110)

    assert [(e.address, e.values) for e in writes] == [(36, [435])]


async def test_a_failed_read_after_the_write_is_no_error(
    hass: HomeAssistant,
    enabled_entry: MockConfigEntry,
    writes: list[WriteEvent],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def no_answer(unit: object) -> None:
        raise ModbusError("no answer")

    monkeypatch.setattr(
        "custom_components.ecoforest_modbus.coordinator.async_read", no_answer
    )

    await _set(hass, COOLING, 19.0)

    assert [(e.address, e.values) for e in writes] == [(54, [190])]


async def test_settings_left_from_before_a_restart_are_removed_after_a_minute(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    enabled_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    freezer: FrozenDateTimeFactory,
) -> None:
    # The installer switched to a fixed temperature while Home Assistant was off.
    await hass.config_entries.async_unload(enabled_entry.entry_id)
    heat_pump.coil[118] = False
    await hass.config_entries.async_setup(enabled_entry.entry_id)
    await hass.async_block_till_done()
    coordinator = enabled_entry.runtime_data
    assert entity_registry.async_get(HIGHEST) is not None

    for _ in range(LAYOUT_POLLS):
        await next_poll(hass, freezer)

    for entity_id in (HIGHEST, EXTERNAL, RANGE, CORRECTION):
        assert entity_registry.async_get(entity_id) is None
    assert enabled_entry.state is ConfigEntryState.LOADED
    # Cleaning up needs no reload.
    assert enabled_entry.runtime_data is coordinator


async def test_a_setting_that_comes_back_keeps_its_name(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    enabled_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    freezer: FrozenDateTimeFactory,
) -> None:
    entity_registry.async_update_entity(HIGHEST, name="Stooklijn hoogste punt")
    for heating_curve in (False, True):
        heat_pump.coil[118] = heating_curve
        for _ in range(LAYOUT_POLLS + 1):
            await next_poll(hass, freezer)

    assert entity_registry.async_get(HIGHEST).name == "Stooklijn hoogste punt"


async def test_a_setting_appears_when_cooling_is_turned_on(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    mock_config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    freezer: FrozenDateTimeFactory,
) -> None:
    heat_pump.coil[163] = False
    await setup_entry(hass, mock_config_entry)
    assert entity_registry.async_get(COOLING) is None

    heat_pump.coil[163] = True
    for _ in range(LAYOUT_POLLS + 1):
        await next_poll(hass, freezer)

    assert hass.states.get(COOLING).state == "18.0"


def test_every_setting_has_an_entity() -> None:
    keys = {d.key for d in NUMBERS} | {CURVE_CORRECTION_SELECT.key}

    assert set(SETTINGS) == keys


async def test_a_layout_with_a_gap_must_hold_again(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    enabled_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    coordinator = enabled_entry.runtime_data
    heat_pump.coil[163] = False
    for _ in range(LAYOUT_POLLS // 2):
        await next_poll(hass, freezer)
    heat_pump.fail_requests(ModbusError("gateway off"))
    for _ in range(LAYOUT_POLLS):
        await next_poll(hass, freezer)
    heat_pump.fail_requests(None)
    for _ in range(LAYOUT_POLLS // 2 + 1):
        await next_poll(hass, freezer)

    assert enabled_entry.runtime_data is coordinator
