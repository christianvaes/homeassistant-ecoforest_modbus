"""The thermostat: a bus demand for heat or cooling from a room sensor."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import timedelta
import logging

from freezegun.api import FrozenDateTimeFactory
from modbus_connection import IllegalDataValueError, ModbusTimeoutError
from modbus_connection.mock import MockModbusUnit, WriteEvent
import pytest

from homeassistant.components.climate import (
    ATTR_HVAC_ACTION,
    ATTR_HVAC_MODES,
    DOMAIN as CLIMATE_DOMAIN,
    HVACAction,
    HVACMode,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_TEMPERATURE,
    STATE_UNAVAILABLE,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
    mock_restore_cache_with_extra_data,
)

from custom_components.ecoforest_modbus.const import (
    CONF_ROOM_CORRECTION,
    CONF_ROOM_SENSOR,
    DATA_DEMAND_WRITTEN,
    DOMAIN,
)

from .conftest import ENTRY_DATA, setup_entry, signed

ROOM = "sensor.room"
THERMOSTAT = "climate.ecoforest_ecogeo_thermostat"
ISSUE = "bms_remote_control_off"
DEMAND, HEATING_SUPPLY, COOLING_SUPPLY = 5224, 135, 139
AVERAGE = 15 * 60
"""The seconds after which only new room values count."""
CURVE_TARGET = 373
"""Register 97 in the capture: the heating curve asks for 37.3 °C."""


@pytest.fixture
def mock_config_entry() -> MockConfigEntry:
    """An entry with a room sensor, so it has a thermostat."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Ecoforest ecoGEO",
        data=ENTRY_DATA,
        options={CONF_ROOM_SENSOR: ROOM},
    )


def set_room(
    hass: HomeAssistant, value: float | str, unit: str = UnitOfTemperature.CELSIUS
) -> None:
    """Report a room temperature."""
    hass.states.async_set(ROOM, str(value), {"unit_of_measurement": unit})


async def advance(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, seconds: int
) -> None:
    """Let time pass in poll steps, so every poll and timer runs."""
    for _ in range(seconds // 5):
        freezer.tick(timedelta(seconds=5))
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)


async def call(hass: HomeAssistant, service: str, **data: object) -> None:
    """Call a climate action on the thermostat and wait for its writes."""
    await hass.services.async_call(
        CLIMATE_DOMAIN, service, {ATTR_ENTITY_ID: THERMOSTAT, **data}, blocking=True
    )
    await hass.async_block_till_done(wait_background_tasks=True)


def restore(
    hass: HomeAssistant,
    mode: HVACMode,
    *,
    target: float = 20.0,
    demand: int = 1,
) -> None:
    """Leave what the thermostat stored before a restart."""
    stored = {
        "on": mode is not HVACMode.OFF,
        "target": target,
        "demand": demand,
    }
    mock_restore_cache_with_extra_data(hass, [(State(THERMOSTAT, mode), stored)])


def bus(writes: list[WriteEvent]) -> list[tuple[int, int]]:
    """The writes as address and value."""
    return [(event.address, int(event.values[0])) for event in writes]


def refuse_demand(heat_pump: MockModbusUnit) -> Callable[[], None]:
    """Act as a heat pump with BMS remote control off: it sets demands back.

    Returns the function that turns BMS remote control on again.
    """

    def set_back(event: WriteEvent) -> None:
        if event.address in (DEMAND, HEATING_SUPPLY, COOLING_SUPPLY):
            heat_pump.holding[event.address] = 0

    return heat_pump.on_write(set_back)


def summer(heat_pump: MockModbusUnit) -> None:
    heat_pump.coil[127] = True
    heat_pump.coil[128] = False


def winter(heat_pump: MockModbusUnit) -> None:
    heat_pump.coil[127] = False
    heat_pump.coil[128] = True


@pytest.fixture
async def thermostat(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    mock_config_entry: MockConfigEntry,
) -> MockConfigEntry:
    """The integration with a thermostat, in winter, with the room at 19.5."""
    set_room(hass, 19.5)
    await setup_entry(hass, mock_config_entry)
    return mock_config_entry


@pytest.fixture
async def heating(
    hass: HomeAssistant,
    thermostat: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    writes: list[WriteEvent],
) -> MockConfigEntry:
    """The thermostat with a running demand for heat, writes cleared."""
    await call(hass, "set_hvac_mode", hvac_mode=HVACMode.HEAT)
    await advance(hass, freezer, 120)
    assert bus(writes) == [(HEATING_SUPPLY, CURVE_TARGET), (DEMAND, 1)]
    writes.clear()
    return thermostat


async def test_no_room_sensor_no_thermostat_and_no_write(
    hass: HomeAssistant, heat_pump: MockModbusUnit, writes: list[WriteEvent]
) -> None:
    entry = MockConfigEntry(domain=DOMAIN, title="Ecoforest ecoGEO", data=ENTRY_DATA)
    set_room(hass, 14.5)
    await setup_entry(hass, entry)
    assert hass.states.get(THERMOSTAT) is None

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    assert writes == []


async def test_the_thermostat_starts_off_and_follows_the_winter(
    hass: HomeAssistant, thermostat: MockConfigEntry, writes: list[WriteEvent]
) -> None:
    state = hass.states.get(THERMOSTAT)

    assert state.state == HVACMode.OFF
    assert state.attributes[ATTR_HVAC_MODES] == [HVACMode.OFF, HVACMode.HEAT]
    assert state.attributes[ATTR_TEMPERATURE] == 20.0
    assert state.attributes["current_temperature"] == 19.5
    assert writes == []


async def test_heat_waits_for_the_curve_then_writes_supply_before_demand(
    hass: HomeAssistant,
    thermostat: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    writes: list[WriteEvent],
    caplog: pytest.LogCaptureFixture,
) -> None:
    await call(hass, "set_hvac_mode", hvac_mode=HVACMode.HEAT)
    await advance(hass, freezer, 60)

    # The target of the heating curve only counts 90 s after the start.
    assert writes == []
    assert not [
        record
        for record in caplog.records
        if record.name.startswith("custom_components")
        and record.levelno >= logging.WARNING
    ]

    await advance(hass, freezer, 60)

    assert bus(writes) == [(HEATING_SUPPLY, CURVE_TARGET), (DEMAND, 1)]
    assert thermostat.data[DATA_DEMAND_WRITTEN] is True


async def test_the_dead_band_keeps_the_demand(
    hass: HomeAssistant,
    heating: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    writes: list[WriteEvent],
) -> None:
    set_room(hass, 19.9)
    await advance(hass, freezer, AVERAGE)
    assert writes == []

    set_room(hass, 20.0)
    await advance(hass, freezer, AVERAGE - 60)
    assert writes == []
    await advance(hass, freezer, 60)
    assert bus(writes) == [(DEMAND, 0)]


async def test_a_short_jump_of_the_room_sensor_changes_nothing(
    hass: HomeAssistant,
    heating: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    writes: list[WriteEvent],
) -> None:
    set_room(hass, 20.3)
    await advance(hass, freezer, 60)
    # The card shows the sensor, not the average.
    assert hass.states.get(THERMOSTAT).attributes["current_temperature"] == 20.3
    set_room(hass, 19.5)
    await advance(hass, freezer, AVERAGE)

    assert writes == []


async def test_a_supply_from_the_th_touch_is_set_back_without_the_demand(
    hass: HomeAssistant,
    heating: MockConfigEntry,
    heat_pump: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
    writes: list[WriteEvent],
) -> None:
    heat_pump.holding[HEATING_SUPPLY] = 278
    # 97 shows the supply of the bus demand now, which must not change ours.
    heat_pump.holding[97] = 278
    await advance(hass, freezer, 60)

    assert bus(writes) == [(HEATING_SUPPLY, CURVE_TARGET)]


async def test_a_running_demand_follows_the_weather_and_the_curve(
    hass: HomeAssistant,
    heating: MockConfigEntry,
    heat_pump: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
    writes: list[WriteEvent],
) -> None:
    heat_pump.holding[11] -= 20  # 2 °C colder: 1 °C on the curve.
    await advance(hass, freezer, 60)
    assert bus(writes) == [(HEATING_SUPPLY, CURVE_TARGET + 10)]

    writes.clear()
    heat_pump.holding[5140] = 3  # The whole curve 2 °C warmer.
    await advance(hass, freezer, 60)
    assert bus(writes) == [(HEATING_SUPPLY, CURVE_TARGET + 30)]


async def test_a_demand_the_heat_pump_set_back_is_written_again(
    hass: HomeAssistant,
    heating: MockConfigEntry,
    heat_pump: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
    writes: list[WriteEvent],
) -> None:
    heat_pump.holding[DEMAND] = 0
    await advance(hass, freezer, 60)

    assert bus(writes) == [(DEMAND, 1)]


async def test_off_and_heat_again_keeps_the_supply_until_0_is_confirmed(
    hass: HomeAssistant,
    heating: MockConfigEntry,
    heat_pump: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
    writes: list[WriteEvent],
) -> None:
    # The 0 fails, so the demand still runs and keeps its supply.
    heat_pump.fail_write(DEMAND, IllegalDataValueError())
    await call(hass, "turn_off")
    heat_pump.fail_write(DEMAND, None)
    heat_pump.holding[HEATING_SUPPLY] = 300
    await advance(hass, freezer, 5)
    await call(hass, "turn_on")

    assert bus(writes) == [(HEATING_SUPPLY, CURVE_TARGET)]


async def test_heating_shows_only_while_the_heat_pump_works_for_it(
    hass: HomeAssistant,
    heating: MockConfigEntry,
    heat_pump: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
) -> None:
    assert hass.states.get(THERMOSTAT).attributes[ATTR_HVAC_ACTION] == (
        HVACAction.HEATING
    )

    # Another controller blocks: the zone target drops to 20.0 at once.
    heat_pump.holding[5065] = 200
    await advance(hass, freezer, 5)
    assert hass.states.get(THERMOSTAT).attributes[ATTR_HVAC_ACTION] == (HVACAction.IDLE)

    heat_pump.holding[5065] = CURVE_TARGET
    heat_pump.coil[58] = True  # Hot water.
    await advance(hass, freezer, 5)
    assert hass.states.get(THERMOSTAT).attributes[ATTR_HVAC_ACTION] == (HVACAction.IDLE)


async def test_bms_remote_control_off_raises_a_repair_issue(
    hass: HomeAssistant,
    thermostat: MockConfigEntry,
    heat_pump: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
    *,
    writes: list[WriteEvent],
    issue_registry: ir.IssueRegistry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    bms_on = refuse_demand(heat_pump)
    await call(hass, "set_hvac_mode", hvac_mode=HVACMode.HEAT)
    await advance(hass, freezer, 120)

    assert bus(writes) == [(HEATING_SUPPLY, CURVE_TARGET), (DEMAND, 1)]
    issue_id = f"{ISSUE}_{thermostat.entry_id}"
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is not None
    assert caplog.text.count("did not take the demand") == 1

    # A new room value does not try again, only the timer does.
    writes.clear()
    set_room(hass, 18.5)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert writes == []

    bms_on()
    heat_pump.holding[97] = 350  # Each try takes the newest curve target.
    await advance(hass, freezer, 60)

    assert bus(writes) == [(HEATING_SUPPLY, 350), (DEMAND, 1)]
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None
    assert caplog.text.count("did not take the demand") == 1

    refuse_demand(heat_pump)
    await advance(hass, freezer, 5)
    heat_pump.holding[DEMAND] = 0
    await advance(hass, freezer, 60)
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is not None
    await call(hass, "turn_off")
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None

    await call(hass, "turn_on")
    await advance(hass, freezer, 120)
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is not None
    assert await hass.config_entries.async_unload(thermostat.entry_id)
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None


async def test_a_running_demand_keeps_its_supply_while_refused(
    hass: HomeAssistant,
    heating: MockConfigEntry,
    heat_pump: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
    writes: list[WriteEvent],
) -> None:
    bms_on = refuse_demand(heat_pump)
    heat_pump.holding[DEMAND] = 0
    heat_pump.holding[97] = 350
    await advance(hass, freezer, 180)
    bms_on()
    writes.clear()
    await advance(hass, freezer, 60)

    assert bus(writes) == [(DEMAND, 1)]
    assert heat_pump.holding[HEATING_SUPPLY] == CURVE_TARGET


async def test_a_supply_that_does_not_read_back_still_writes_the_demand(
    hass: HomeAssistant,
    thermostat: MockConfigEntry,
    heat_pump: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
    *,
    writes: list[WriteEvent],
    issue_registry: ir.IssueRegistry,
) -> None:
    def set_supply_back(event: WriteEvent) -> None:
        if event.address == HEATING_SUPPLY:
            heat_pump.holding[HEATING_SUPPLY] = 0

    heat_pump.on_write(set_supply_back)
    await call(hass, "set_hvac_mode", hvac_mode=HVACMode.HEAT)
    await advance(hass, freezer, 120)

    assert bus(writes) == [(HEATING_SUPPLY, CURVE_TARGET), (DEMAND, 1)]
    assert not issue_registry.issues


async def test_fixed_supply_heats_on_its_setting_without_waiting(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    mock_config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    writes: list[WriteEvent],
) -> None:
    heat_pump.coil[118] = False
    set_room(hass, 19.5)
    await setup_entry(hass, mock_config_entry)
    await call(hass, "set_hvac_mode", hvac_mode=HVACMode.HEAT)

    assert bus(writes) == [(HEATING_SUPPLY, 400), (DEMAND, 1)]

    writes.clear()
    heat_pump.holding[73] = 380
    await advance(hass, freezer, 60)
    assert bus(writes) == [(HEATING_SUPPLY, 380)]


async def test_a_demand_from_before_the_start_is_ended_and_starts_again(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    mock_config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    writes: list[WriteEvent],
) -> None:
    heat_pump.holding[DEMAND] = 1
    heat_pump.holding[HEATING_SUPPLY] = 278
    restore(hass, HVACMode.HEAT)
    set_room(hass, 19.9)
    await setup_entry(hass, mock_config_entry)
    await hass.async_block_till_done(wait_background_tasks=True)

    # Its supply is not ours, and hides the target of the curve.
    assert bus(writes) == [(DEMAND, 0)]
    assert hass.states.get(THERMOSTAT).state == HVACMode.HEAT

    writes.clear()
    await advance(hass, freezer, 120)
    assert bus(writes) == [(HEATING_SUPPLY, CURVE_TARGET), (DEMAND, 1)]


@pytest.mark.parametrize("curve_target", [signed(-999.9), 120])
async def test_an_unknown_curve_target_means_no_demand(
    hass: HomeAssistant,
    thermostat: MockConfigEntry,
    heat_pump: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
    *,
    writes: list[WriteEvent],
    caplog: pytest.LogCaptureFixture,
    curve_target: int,
) -> None:
    heat_pump.holding[97] = curve_target  # Absent, or 12.0: below any supply.
    await call(hass, "set_hvac_mode", hvac_mode=HVACMode.HEAT)
    await advance(hass, freezer, 180)

    assert writes == []
    assert caplog.text.count("supply temperature for the demand is unknown") == 1


async def test_cooling_in_summer_uses_the_cooling_supply(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    mock_config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    writes: list[WriteEvent],
) -> None:
    summer(heat_pump)
    set_room(hass, 20.1)
    await setup_entry(hass, mock_config_entry)

    assert hass.states.get(THERMOSTAT).attributes[ATTR_HVAC_MODES] == [
        HVACMode.OFF,
        HVACMode.COOL,
    ]
    await call(hass, "turn_on")
    assert writes == []
    set_room(hass, 20.2)
    await advance(hass, freezer, AVERAGE)
    assert bus(writes) == [(COOLING_SUPPLY, 180), (DEMAND, 2)]

    # A changed cooling supply, for example for the dew point, follows.
    writes.clear()
    heat_pump.holding[54] = 200
    await advance(hass, freezer, 60)
    assert bus(writes) == [(COOLING_SUPPLY, 200)]

    writes.clear()
    set_room(hass, 20.0)
    await advance(hass, freezer, AVERAGE)
    assert bus(writes) == [(DEMAND, 0)]


async def test_cooling_turned_off_in_the_heat_pump_leaves_only_off(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    mock_config_entry: MockConfigEntry,
) -> None:
    summer(heat_pump)
    heat_pump.coil[163] = False
    set_room(hass, 21.5)
    await setup_entry(hass, mock_config_entry)

    assert hass.states.get(THERMOSTAT).attributes[ATTR_HVAC_MODES] == [HVACMode.OFF]
    with pytest.raises(ServiceValidationError):
        await call(hass, "turn_on")


async def test_on_follows_the_season_and_off_stays_off(
    hass: HomeAssistant,
    heating: MockConfigEntry,
    heat_pump: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
    writes: list[WriteEvent],
) -> None:
    summer(heat_pump)
    await advance(hass, freezer, 5)
    assert hass.states.get(THERMOSTAT).state == HVACMode.COOL
    assert bus(writes) == [(DEMAND, 0)]

    winter(heat_pump)
    await advance(hass, freezer, 5)
    assert hass.states.get(THERMOSTAT).state == HVACMode.HEAT

    await call(hass, "turn_off")
    summer(heat_pump)
    await advance(hass, freezer, 5)
    assert hass.states.get(THERMOSTAT).state == HVACMode.OFF


async def test_an_unknown_season_shows_off_and_keeps_the_mode(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    mock_config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    writes: list[WriteEvent],
) -> None:
    summer(heat_pump)
    set_room(hass, 21.5)
    await setup_entry(hass, mock_config_entry)
    await call(hass, "set_hvac_mode", hvac_mode=HVACMode.COOL)
    writes.clear()

    heat_pump.coil[128] = True  # Both on: unknown.
    await advance(hass, freezer, 5)
    state = hass.states.get(THERMOSTAT)
    assert state.state == HVACMode.OFF
    assert state.attributes[ATTR_HVAC_MODES] == [HVACMode.OFF]
    assert bus(writes) == [(DEMAND, 0)]
    with pytest.raises(ServiceValidationError):
        await call(hass, "turn_on")

    summer(heat_pump)
    await advance(hass, freezer, 60)
    assert hass.states.get(THERMOSTAT).state == HVACMode.COOL


@pytest.mark.parametrize(
    "change",
    [
        {"temperature": 21.0, "hvac_mode": HVACMode.COOL},
        {"temperature": "nan", "hvac_mode": HVACMode.HEAT},
    ],
)
async def test_an_impossible_target_or_mode_changes_nothing(
    hass: HomeAssistant, thermostat: MockConfigEntry, change: dict[str, object]
) -> None:
    with pytest.raises(ServiceValidationError):
        await call(hass, "set_temperature", **change)

    state = hass.states.get(THERMOSTAT)
    assert state.state == HVACMode.OFF
    assert state.attributes[ATTR_TEMPERATURE] == 20.0


async def test_set_temperature_with_a_mode(
    hass: HomeAssistant, thermostat: MockConfigEntry, writes: list[WriteEvent]
) -> None:
    await call(hass, "set_temperature", temperature=21.3, hvac_mode=HVACMode.HEAT)

    state = hass.states.get(THERMOSTAT)
    assert state.state == HVACMode.HEAT
    assert state.attributes[ATTR_TEMPERATURE] == 21.3


@pytest.mark.parametrize("value", [STATE_UNAVAILABLE, "unknown", None])
async def test_a_room_sensor_without_value_ends_the_demand_after_15_minutes(
    hass: HomeAssistant,
    heating: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    *,
    writes: list[WriteEvent],
    caplog: pytest.LogCaptureFixture,
    value: str | None,
) -> None:
    if value is None:
        hass.states.async_remove(ROOM)
    else:
        set_room(hass, value)
    await advance(hass, freezer, AVERAGE - 60)
    assert writes == []
    assert hass.states.get(THERMOSTAT).attributes["current_temperature"] is None

    await advance(hass, freezer, 120)
    assert bus(writes) == [(DEMAND, 0)]
    assert caplog.text.count("No usable value from sensor.room") == 1

    # The first value counts at once, without the values from before.
    writes.clear()
    set_room(hass, 19.5)
    await advance(hass, freezer, 120)
    assert bus(writes) == [(DEMAND, 1)]


async def test_a_new_target_works_at_once_without_a_room_value(
    hass: HomeAssistant,
    heating: MockConfigEntry,
    writes: list[WriteEvent],
) -> None:
    set_room(hass, STATE_UNAVAILABLE)
    await call(hass, "set_temperature", temperature=19.0)

    assert bus(writes) == [(DEMAND, 0)]


async def test_a_frozen_room_sensor_ends_the_demand(
    hass: HomeAssistant,
    heating: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    writes: list[WriteEvent],
) -> None:
    freezer.tick(timedelta(hours=2))
    await advance(hass, freezer, AVERAGE)

    assert bus(writes) == [(DEMAND, 0)]


async def test_no_room_value_after_the_start_decides_after_2_hours(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    mock_config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    *,
    writes: list[WriteEvent],
    caplog: pytest.LogCaptureFixture,
) -> None:
    heat_pump.holding[DEMAND] = 1
    restore(hass, HVACMode.HEAT)
    await setup_entry(hass, mock_config_entry)
    await advance(hass, freezer, 60)

    # A demand from before the start stays while the sensor may still come.
    assert writes == []

    freezer.tick(timedelta(hours=2))
    await advance(hass, freezer, 60)
    assert bus(writes) == [(DEMAND, 0)]
    assert "No usable value from sensor.room" in caplog.text


async def test_fahrenheit_and_the_correction(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Ecoforest ecoGEO",
        data=ENTRY_DATA,
        options={CONF_ROOM_SENSOR: ROOM, CONF_ROOM_CORRECTION: -1.4},
    )
    set_room(hass, 69.8, UnitOfTemperature.FAHRENHEIT)
    await setup_entry(hass, entry)

    assert hass.states.get(THERMOSTAT).attributes["current_temperature"] == 19.6


async def test_a_reading_that_is_no_temperature_counts_as_no_value(
    hass: HomeAssistant, thermostat: MockConfigEntry
) -> None:
    set_room(hass, "warm")
    await hass.async_block_till_done()
    assert hass.states.get(THERMOSTAT).attributes["current_temperature"] is None

    hass.states.async_set(ROOM, "20", {"unit_of_measurement": "%"})
    await hass.async_block_till_done()
    assert hass.states.get(THERMOSTAT).attributes["current_temperature"] is None


async def test_unloading_ends_the_demand_also_after_one_lost_request(
    hass: HomeAssistant,
    heating: MockConfigEntry,
    heat_pump: MockModbusUnit,
    writes: list[WriteEvent],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    read = heat_pump.read_holding_registers
    failures = [ModbusTimeoutError()]

    async def fail_once(address: int, count: int) -> list[int]:
        if address == DEMAND and failures:
            raise failures.pop()
        return await read(address, count)

    monkeypatch.setattr(heat_pump, "read_holding_registers", fail_once)
    assert await hass.config_entries.async_unload(heating.entry_id)

    assert failures == []
    assert bus(writes) == [(DEMAND, 0)]
    assert heating.data[DATA_DEMAND_WRITTEN] is False


async def test_unloading_with_a_silent_heat_pump_keeps_the_flag(
    hass: HomeAssistant,
    heating: MockConfigEntry,
    heat_pump: MockModbusUnit,
    caplog: pytest.LogCaptureFixture,
) -> None:
    heat_pump.fail_write(DEMAND, IllegalDataValueError())
    assert await hass.config_entries.async_unload(heating.entry_id)
    await hass.async_block_till_done()

    assert heating.data[DATA_DEMAND_WRITTEN] is True
    assert "Could not set the demand of the heat pump back to 0" in caplog.text


async def test_a_reload_keeps_a_running_demand(
    hass: HomeAssistant,
    heating: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    writes: list[WriteEvent],
) -> None:
    set_room(hass, 19.9)
    assert await hass.config_entries.async_reload(heating.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert bus(writes) == [(DEMAND, 0)]
    assert hass.states.get(THERMOSTAT).state == HVACMode.HEAT

    # The kept demand comes back once the curve target counts again.
    writes.clear()
    await advance(hass, freezer, 120)
    assert bus(writes) == [(DEMAND, 1)]


async def test_a_left_demand_is_ended_without_a_thermostat(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    writes: list[WriteEvent],
) -> None:
    heat_pump.holding[DEMAND] = 1
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Ecoforest ecoGEO",
        data={**ENTRY_DATA, DATA_DEMAND_WRITTEN: True},
    )
    await setup_entry(hass, entry)

    assert bus(writes) == [(DEMAND, 0)]
    assert entry.data[DATA_DEMAND_WRITTEN] is False


async def test_a_disabled_thermostat_ends_a_left_demand(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    mock_config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    writes: list[WriteEvent],
) -> None:
    heat_pump.holding[DEMAND] = 1
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry, data={**ENTRY_DATA, DATA_DEMAND_WRITTEN: True}
    )
    entity_registry.async_get_or_create(
        CLIMATE_DOMAIN,
        DOMAIN,
        f"{mock_config_entry.entry_id}-thermostat",
        config_entry=mock_config_entry,
        disabled_by=er.RegistryEntryDisabler.USER,
    )
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert bus(writes) == [(DEMAND, 0)]
    assert hass.states.get(THERMOSTAT) is None


async def test_a_restart_with_an_unknown_season_keeps_it_on(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    mock_config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    heat_pump.coil[128] = False  # Both off: unknown.
    restore(hass, HVACMode.HEAT, target=19.9, demand=0)
    set_room(hass, 20.5)
    await setup_entry(hass, mock_config_entry)
    state = hass.states.get(THERMOSTAT)
    assert state.state == HVACMode.OFF
    assert state.attributes[ATTR_TEMPERATURE] == 19.9

    winter(heat_pump)
    await advance(hass, freezer, 5)
    assert hass.states.get(THERMOSTAT).state == HVACMode.HEAT


async def test_one_write_at_a_time_and_the_newest_decision_lands_last(
    hass: HomeAssistant,
    thermostat: MockConfigEntry,
    heat_pump: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
    *,
    writes: list[WriteEvent],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await advance(hass, freezer, 120)
    gate = asyncio.Event()
    write_register = heat_pump.write_register

    async def slow(address: int, value: int) -> None:
        await gate.wait()
        await write_register(address, value)

    monkeypatch.setattr(heat_pump, "write_register", slow)
    target = {ATTR_ENTITY_ID: THERMOSTAT}
    await hass.services.async_call(
        CLIMATE_DOMAIN,
        "set_hvac_mode",
        {**target, "hvac_mode": HVACMode.HEAT},
        blocking=True,
    )
    await hass.services.async_call(CLIMATE_DOMAIN, "turn_off", target, blocking=True)
    gate.set()
    await hass.async_block_till_done(wait_background_tasks=True)

    assert bus(writes) == [(HEATING_SUPPLY, CURVE_TARGET), (DEMAND, 1), (DEMAND, 0)]
    assert hass.states.get(THERMOSTAT).state == HVACMode.OFF


async def test_a_demand_that_ended_elsewhere_releases_its_supply(
    hass: HomeAssistant,
    heating: MockConfigEntry,
    heat_pump: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
    *,
    writes: list[WriteEvent],
) -> None:
    # The heat pump lost the demand, then the target went down.
    heat_pump.holding[DEMAND] = 0
    await advance(hass, freezer, 5)
    await call(hass, "set_temperature", temperature=19.0)
    await advance(hass, freezer, 60)
    heat_pump.holding[97] = 350
    writes.clear()

    await call(hass, "set_temperature", temperature=20.0)
    await advance(hass, freezer, 120)

    assert bus(writes) == [(HEATING_SUPPLY, 350), (DEMAND, 1)]


async def test_a_demand_that_got_through_without_an_answer_starts_again(
    hass: HomeAssistant,
    thermostat: MockConfigEntry,
    heat_pump: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
    *,
    writes: list[WriteEvent],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    write_register = heat_pump.write_register

    async def answer_lost(address: int, value: int) -> None:
        await write_register(address, value)
        if address == DEMAND:
            raise ModbusTimeoutError

    monkeypatch.setattr(heat_pump, "write_register", answer_lost)
    await call(hass, "set_hvac_mode", hvac_mode=HVACMode.HEAT)
    await advance(hass, freezer, 120)
    assert heat_pump.holding[DEMAND] == 1
    # Set before the write, so an unload that fails is made good later.
    assert thermostat.data[DATA_DEMAND_WRITTEN] is True
    assert caplog.text.count("Could not write the demand") == 1

    monkeypatch.setattr(heat_pump, "write_register", write_register)
    writes.clear()
    await advance(hass, freezer, 60)
    assert bus(writes) == [(DEMAND, 0)]
    await advance(hass, freezer, 120)
    assert bus(writes) == [(DEMAND, 0), (DEMAND, 1)]


async def test_a_failed_supply_is_only_tried_again_on_the_timer(
    hass: HomeAssistant,
    thermostat: MockConfigEntry,
    heat_pump: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
    *,
    writes: list[WriteEvent],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    tries: list[int] = []
    write_register = heat_pump.write_register

    async def refuse_supply(address: int, value: int) -> None:
        if address == HEATING_SUPPLY:
            tries.append(value)
            raise IllegalDataValueError
        await write_register(address, value)

    monkeypatch.setattr(heat_pump, "write_register", refuse_supply)
    await call(hass, "set_hvac_mode", hvac_mode=HVACMode.HEAT)
    await advance(hass, freezer, 120)
    assert len(tries) == 1

    set_room(hass, 19.4)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(tries) == 1

    await advance(hass, freezer, 60)
    assert len(tries) == 2
    # The demand is never written without its supply.
    assert writes == []
    assert caplog.text.count("Could not write the supply temperature") == 1


async def test_heat_again_soon_after_an_ended_demand_waits_for_the_curve(
    hass: HomeAssistant,
    heating: MockConfigEntry,
    heat_pump: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
    *,
    writes: list[WriteEvent],
) -> None:
    await call(hass, "turn_off")
    heat_pump.holding[97] = 350
    writes.clear()
    await call(hass, "turn_on")
    await advance(hass, freezer, 60)

    # The 97 read during the last demand showed its supply, so it does not count.
    assert writes == []

    await advance(hass, freezer, 60)
    assert bus(writes) == [(HEATING_SUPPLY, 350), (DEMAND, 1)]


async def test_a_cooling_demand_in_winter_does_not_skip_the_wait(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    mock_config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    *,
    writes: list[WriteEvent],
) -> None:
    heat_pump.holding[DEMAND] = 2
    restore(hass, HVACMode.HEAT)
    set_room(hass, 19.5)
    await setup_entry(hass, mock_config_entry)
    await advance(hass, freezer, 60)

    assert writes == []

    await advance(hass, freezer, 60)
    assert bus(writes) == [(HEATING_SUPPLY, CURVE_TARGET), (DEMAND, 1)]


async def test_cooling_shows_while_the_heat_pump_cools_for_it(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    mock_config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    summer(heat_pump)
    heat_pump.holding[54] = 200
    heat_pump.holding[5065] = 200  # A cooling supply of 20.0 is valid.
    set_room(hass, 21.5)
    await setup_entry(hass, mock_config_entry)
    await call(hass, "set_hvac_mode", hvac_mode=HVACMode.COOL)

    assert hass.states.get(THERMOSTAT).attributes[ATTR_HVAC_ACTION] == (
        HVACAction.COOLING
    )


async def test_a_stored_demand_survives_a_start_with_an_unknown_season(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    mock_config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    *,
    writes: list[WriteEvent],
) -> None:
    heat_pump.coil[118] = False
    heat_pump.coil[128] = False  # Both off: unknown.
    restore(hass, HVACMode.HEAT)
    set_room(hass, 19.9)
    await setup_entry(hass, mock_config_entry)
    await advance(hass, freezer, 60)
    winter(heat_pump)
    await advance(hass, freezer, 5)

    # Inside the dead band, the stored demand comes back.
    assert bus(writes) == [(HEATING_SUPPLY, 400), (DEMAND, 1)]


async def test_our_own_supply_out_of_range_means_no_demand(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    mock_config_entry: MockConfigEntry,
    *,
    writes: list[WriteEvent],
    caplog: pytest.LogCaptureFixture,
) -> None:
    heat_pump.coil[118] = False
    heat_pump.holding[DEMAND] = 1
    heat_pump.holding[73] = 700  # Unknown: outside its range.
    set_room(hass, 18.5)
    restore(hass, HVACMode.HEAT)
    await setup_entry(hass, mock_config_entry)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert bus(writes) == [(DEMAND, 0)]
    assert caplog.text.count("supply temperature for the demand is unknown") == 1


async def test_a_new_entity_id_keeps_the_demand_running(
    hass: HomeAssistant,
    heating: MockConfigEntry,
    heat_pump: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
    *,
    writes: list[WriteEvent],
    entity_registry: er.EntityRegistry,
) -> None:
    entity_registry.async_update_entity(THERMOSTAT, new_entity_id="climate.living_room")
    heat_pump.holding[DEMAND] = 0
    await advance(hass, freezer, 60)

    # Nothing was ended, and it still acts.
    assert hass.states.get("climate.living_room").state == HVACMode.HEAT
    assert bus(writes) == [(DEMAND, 1)]


async def test_a_renamed_room_sensor_is_followed(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    mock_config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    *,
    writes: list[WriteEvent],
    entity_registry: er.EntityRegistry,
) -> None:
    entity_registry.async_get_or_create(
        "sensor", "test", "1", suggested_object_id="room"
    )
    set_room(hass, 19.5)
    await setup_entry(hass, mock_config_entry)
    await call(hass, "set_hvac_mode", hvac_mode=HVACMode.HEAT)
    await advance(hass, freezer, 120)
    writes.clear()

    entity_registry.async_update_entity(ROOM, name="Living room")
    assert mock_config_entry.options[CONF_ROOM_SENSOR] == ROOM

    entity_registry.async_update_entity(ROOM, new_entity_id="sensor.living_room")
    hass.states.async_remove(ROOM)
    hass.states.async_set(
        "sensor.living_room", "19.5", {"unit_of_measurement": UnitOfTemperature.CELSIUS}
    )
    await advance(hass, freezer, 180)

    assert mock_config_entry.options[CONF_ROOM_SENSOR] == "sensor.living_room"
    assert hass.states.get(THERMOSTAT).state == HVACMode.HEAT
    assert bus(writes)[-1] == (DEMAND, 1)


async def test_disabling_during_a_write_ends_the_demand_without_an_error(
    hass: HomeAssistant,
    thermostat: MockConfigEntry,
    heat_pump: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
    *,
    writes: list[WriteEvent],
    monkeypatch: pytest.MonkeyPatch,
    entity_registry: er.EntityRegistry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await advance(hass, freezer, 120)
    gate = asyncio.Event()
    write_register = heat_pump.write_register

    async def slow(address: int, value: int) -> None:
        await gate.wait()
        await write_register(address, value)

    monkeypatch.setattr(heat_pump, "write_register", slow)
    await hass.services.async_call(
        CLIMATE_DOMAIN,
        "set_hvac_mode",
        {ATTR_ENTITY_ID: THERMOSTAT, "hvac_mode": HVACMode.HEAT},
        blocking=True,
    )
    entity_registry.async_update_entity(
        THERMOSTAT, disabled_by=er.RegistryEntryDisabler.USER
    )
    gate.set()
    await hass.async_block_till_done(wait_background_tasks=True)

    assert bus(writes)[-1] == (DEMAND, 0)
    assert "incorrectly being triggered" not in caplog.text
