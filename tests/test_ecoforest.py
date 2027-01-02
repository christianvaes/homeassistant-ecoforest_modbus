"""The register model, without Home Assistant."""

from __future__ import annotations

import math

from modbus_connection import ModbusError, ModbusSerialParams
from modbus_connection.mock import MockModbusUnit, ReadEvent, WriteEvent
import pytest

from custom_components.ecoforest_modbus.ecoforest import (
    BUS_COOLING_SUPPLY,
    BUS_DEMAND,
    BUS_HEATING_SUPPLY,
    COOLING_ENABLED,
    COOLING_FIXED_SUPPLY,
    CURVE_CORRECTION,
    CURVE_EXTERNAL_POINT,
    CURVE_HIGHEST_POINT,
    CURVE_RANGE_POINT,
    DEFROST_MODE,
    HEAT_PUMP_MODE,
    HEATING_ENABLED,
    HOT_WATER_ENABLED,
    HOT_WATER_SETPOINT,
    OPERATING_MODE,
    Activity,
    CurveCorrection,
    CurveStart,
    Demand,
    HeatPumpMode,
    InvalidCurveError,
    Layout,
    NotAppliedError,
    NotEcoforestError,
    OperatingMode,
    OutOfRangeError,
    Register,
    Season,
    SettingValue,
    UnconfirmedWriteError,
    UnknownSettingError,
    async_check_curve,
    async_probe,
    async_read,
    async_read_dump,
    async_write,
    encode,
    modbus_params,
    serial_modbus_params,
)

from .conftest import signed


async def test_reading_matches_the_capture(heat_pump: MockModbusUnit) -> None:
    reading = await async_read(heat_pump)

    assert reading.outdoor_temperature == 8.8
    assert reading.supply_temperature == 25.1
    assert reading.target_supply_temperature == 37.3
    assert reading.return_temperature == 22.0
    assert reading.hot_water_temperature == 45.4
    assert reading.hot_water_setpoint == 45.0
    assert reading.hot_water_enabled is True
    assert reading.source_in_temperature == 3.0
    assert reading.source_out_temperature == -0.3
    assert reading.heating_pressure == 1.1
    assert reading.source_pressure == 1.4
    assert reading.power_consumption == 1400
    assert reading.heat_output == 8570
    assert reading.cooling_output == 0
    assert reading.cop == 6.1
    assert reading.eer is None
    assert reading.seasonal_performance_factor == 5.2
    assert reading.compressor_speed == 3472
    assert reading.compressor_hours == 8569
    assert reading.compressor_starts == 6617
    assert reading.heat_last_12_months == 10400
    assert reading.cooling_last_12_months == 4300
    assert reading.electricity_last_12_months == 2800
    assert reading.activity is Activity.HEATING
    assert reading.operating_mode is OperatingMode.HEAT
    assert reading.heat_pump_mode is HeatPumpMode.ON
    assert reading.alarm is False
    assert reading.alarm_cause == "none"
    assert reading.active_alarms == ()
    assert reading.layout == Layout(heating_curve=True, can_cool=True)
    assert reading.curve_correction is CurveCorrection.NONE
    assert reading.curve_highest_point == 42.0
    assert reading.curve_external_point == 0.0
    assert reading.curve_range_point == 21.0
    assert reading.heating_fixed_supply == 40.0
    assert reading.cooling_fixed_supply == 18.0
    assert reading.firmware == "0.4.52"


async def test_a_poll_is_the_same_six_requests(heat_pump: MockModbusUnit) -> None:
    await async_read(heat_pump)

    assert heat_pump.read_events == [
        ReadEvent("holding", 1, 97),
        ReadEvent("holding", 135, 68),
        ReadEvent("holding", 5002, 82),
        ReadEvent("holding", 5140, 88),
        ReadEvent("holding", 5277, 11),
        ReadEvent("coil", 1, 163),
    ]


async def test_yearly_efficiency_ignores_the_alarm_log(
    heat_pump: MockModbusUnit,
) -> None:
    """Register 5187 is the minute of the alarm shown in the alarm log."""
    heat_pump.holding[5187] = 4

    assert (await async_read(heat_pump)).seasonal_performance_factor == 5.2


async def test_no_yearly_efficiency_without_electricity(
    heat_pump: MockModbusUnit,
) -> None:
    for address in range(5168, 5180):
        heat_pump.holding[address] = 0

    assert (await async_read(heat_pump)).seasonal_performance_factor is None


@pytest.mark.parametrize("absent", [-99.9, -999.9])
async def test_a_sensor_that_is_not_fitted_has_no_value(
    heat_pump: MockModbusUnit, absent: float
) -> None:
    heat_pump.holding[8] = signed(absent)
    heat_pump.holding[97] = signed(absent)

    reading = await async_read(heat_pump)

    assert reading.hot_water_temperature is None
    assert reading.target_supply_temperature is None


async def test_a_stopped_heat_pump_has_no_cop(heat_pump: MockModbusUnit) -> None:
    heat_pump.holding[30] = 0

    assert (await async_read(heat_pump)).cop is None


async def test_cooling_values(heat_pump: MockModbusUnit) -> None:
    heat_pump.holding[202] = 43
    heat_pump.holding[5185] = 3200

    reading = await async_read(heat_pump)

    assert reading.eer == 4.3
    assert reading.cooling_output == 3200


@pytest.mark.parametrize(
    ("hot_water", "zone", "summer", "expected"),
    [
        (False, False, False, Activity.IDLE),
        (False, True, False, Activity.HEATING),
        (False, True, True, Activity.COOLING),
        (True, False, False, Activity.HOT_WATER),
        (True, True, False, Activity.HOT_WATER),
    ],
)
async def test_activity_follows_the_demands(
    heat_pump: MockModbusUnit,
    hot_water: bool,
    zone: bool,
    summer: bool,
    expected: Activity,
) -> None:
    heat_pump.coil[58] = hot_water
    heat_pump.coil[60] = zone
    heat_pump.coil[127] = summer
    heat_pump.coil[128] = not summer

    assert (await async_read(heat_pump)).activity is expected


async def test_activity_is_idle_while_heating_is_off(heat_pump: MockModbusUnit) -> None:
    # The demand of the zone stays on for minutes after heating was turned off.
    heat_pump.coil[60] = True
    heat_pump.coil[105] = False

    assert (await async_read(heat_pump)).activity is Activity.IDLE


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0, OperatingMode.HEAT),
        (1, OperatingMode.COOL),
        (2, OperatingMode.AUTO),
        (3, None),
    ],
)
async def test_operating_mode(
    heat_pump: MockModbusUnit, value: int, expected: OperatingMode | None
) -> None:
    heat_pump.holding[5024] = value

    assert (await async_read(heat_pump)).operating_mode is expected


async def test_counters_use_their_high_part(heat_pump: MockModbusUnit) -> None:
    heat_pump.holding[5080] = 12
    heat_pump.holding[5081] = 21
    heat_pump.holding[5281] = 345
    heat_pump.holding[5282] = 2

    reading = await async_read(heat_pump)

    assert reading.compressor_hours == 21012
    assert reading.compressor_starts == 20345


async def test_probe_returns_the_firmware(heat_pump: MockModbusUnit) -> None:
    assert await async_probe(heat_pump) == "0.4.52"


@pytest.mark.parametrize(
    ("address", "value"),
    [(5093, 24), (5094, 60), (5095, 0), (5095, 32), (5096, 13), (5097, 2026)],
)
async def test_probe_refuses_an_impossible_clock(
    heat_pump: MockModbusUnit, address: int, value: int
) -> None:
    heat_pump.holding[address] = value

    with pytest.raises(NotEcoforestError):
        await async_probe(heat_pump)


async def test_probe_refuses_a_device_without_firmware_version(
    heat_pump: MockModbusUnit,
) -> None:
    heat_pump.holding[5286] = 0
    heat_pump.holding[5287] = 0

    with pytest.raises(NotEcoforestError):
        await async_probe(heat_pump)


async def test_dump_keeps_what_is_not_zero(heat_pump: MockModbusUnit) -> None:
    dump = await async_read_dump(heat_pump)

    assert dump["holding"][11] == 88
    assert dump["holding"][5187] == 51
    assert 202 not in dump["holding"]
    assert dump["coil"][60] == 1
    assert 58 not in dump["coil"]


def test_the_gateway_is_a_serial_line_over_tcp() -> None:
    assert modbus_params("192.0.2.10", 502) == ModbusSerialParams(
        device="socket://192.0.2.10:502", baudrate=19200, stopbits=2
    )


def test_a_serial_device_has_the_configured_line_settings() -> None:
    assert serial_modbus_params(
        "/dev/serial/by-id/test-adapter",
        baudrate=38400,
        bytesize=7,
        parity="E",
        stopbits=1,
    ) == ModbusSerialParams(
        device="/dev/serial/by-id/test-adapter",
        baudrate=38400,
        bytesize=7,
        parity="E",
        stopbits=1,
    )


@pytest.mark.parametrize(
    ("value", "expected"),
    [(0, HeatPumpMode.OFF), (2, HeatPumpMode.EMERGENCY), (3, None)],
)
async def test_heat_pump_mode(
    heat_pump: MockModbusUnit, value: int, expected: HeatPumpMode | None
) -> None:
    heat_pump.holding[5058] = value

    assert (await async_read(heat_pump)).heat_pump_mode is expected


@pytest.mark.parametrize(
    ("target", "value", "old", "sent"),
    [
        (HOT_WATER_SETPOINT, 50.0, 450, 500),
        (HOT_WATER_ENABLED, False, 1, 0),
        (HEATING_ENABLED, False, 1, 0),
        (COOLING_ENABLED, False, 1, 0),
        (HEAT_PUMP_MODE, HeatPumpMode.OFF, 1, 0),
        (OPERATING_MODE, OperatingMode.AUTO, 0, 2),
        (CURVE_CORRECTION, CurveCorrection.PLUS_2, 2, 3),
    ],
)
async def test_a_setting_is_encoded_written_and_read_back(
    heat_pump: MockModbusUnit,
    writes: list[WriteEvent],
    *,
    target: Register,
    value: SettingValue,
    old: int,
    sent: int,
) -> None:
    change = await async_write(heat_pump, target, value)

    assert change is not None
    assert (change.target, change.old, change.new) == (target, old, sent)
    assert [(e.register_type, e.address) for e in writes] == [tuple(target)]
    assert writes[0].values in ([sent], [bool(sent)])
    assert writes[0].function_code == (6 if target.space == "holding" else 5)


async def test_any_other_address_is_refused_before_a_request(
    heat_pump: MockModbusUnit, writes: list[WriteEvent]
) -> None:
    with pytest.raises(ValueError, match="not writable"):
        await async_write(heat_pump, Register("holding", 74), 0.0)

    assert writes == []


async def test_a_value_that_does_not_read_back_is_an_error(
    heat_pump: MockModbusUnit,
) -> None:
    heat_pump.on_write(lambda event: heat_pump.holding.__setitem__(17, 450))

    with pytest.raises(NotAppliedError):
        await async_write(heat_pump, HOT_WATER_SETPOINT, 50.0)


async def test_a_value_that_reads_back_late_is_accepted(
    heat_pump: MockModbusUnit, monkeypatch: pytest.MonkeyPatch
) -> None:
    read = heat_pump.read_holding_registers
    # The check before the write and the first read back still see 45.0.
    stale = [450, 450]

    async def late(address: int, count: int) -> list[int]:
        if address == 17 and stale:
            return [stale.pop()]
        return await read(address, count)

    monkeypatch.setattr(heat_pump, "read_holding_registers", late)

    assert await async_write(heat_pump, HOT_WATER_SETPOINT, 50.0) is not None


async def test_a_setting_that_already_holds_the_value_is_not_written(
    heat_pump: MockModbusUnit, writes: list[WriteEvent]
) -> None:
    change = await async_write(heat_pump, HOT_WATER_SETPOINT, 45.0)

    assert change is None
    assert writes == []


async def test_a_negative_setting_is_written_as_16_bits(
    heat_pump: MockModbusUnit, writes: list[WriteEvent]
) -> None:
    await async_write(heat_pump, CURVE_EXTERNAL_POINT, -0.5)

    assert [(e.address, e.values) for e in writes] == [(35, [0xFFFB])]
    assert (await async_read(heat_pump)).curve_external_point == -0.5


@pytest.mark.parametrize(
    ("coils", "cause", "active"),
    [
        ({}, "none", ()),
        ({18: True}, "high_discharge_pressure", ("high_discharge_pressure",)),
        (
            {18: True, 17: True},
            "low_brine_inlet_temperature",
            ("low_brine_inlet_temperature", "high_discharge_pressure"),
        ),
        ({39: True}, "low_evaporation", ("low_evaporation",)),
        ({33: True, 39: True}, "low_evaporation", ("low_evaporation",)),
        ({24: True}, "other", ("coil_24",)),
        # A named alarm wins over one without a name on a lower coil.
        (
            {1: True, 18: True},
            "high_discharge_pressure",
            ("coil_1", "high_discharge_pressure"),
        ),
        # Coils 29 and 30 are settings, so this alarm has no known cause.
        ({29: True, 30: True}, "other", ()),
    ],
)
async def test_alarm_cause_names_the_lowest_alarm(
    heat_pump: MockModbusUnit, coils: dict[int, bool], cause: str, active: tuple
) -> None:
    alarm = bool(coils) or cause == "other"
    heat_pump.coil[50] = not alarm
    for address, value in coils.items():
        heat_pump.coil[address] = value

    reading = await async_read(heat_pump)

    assert reading.alarm is alarm
    assert reading.alarm_cause == cause
    assert reading.active_alarms == active


async def test_a_latched_alarm_coil_without_alarm_shows_none(
    heat_pump: MockModbusUnit,
) -> None:
    heat_pump.coil[18] = True

    reading = await async_read(heat_pump)

    assert reading.alarm_cause == "none"
    assert reading.active_alarms == ("high_discharge_pressure",)


async def test_a_setting_outside_its_range_is_unknown(
    heat_pump: MockModbusUnit,
) -> None:
    heat_pump.holding[17] = signed(95.0)
    heat_pump.holding[36] = signed(70.0)
    heat_pump.holding[54] = signed(-5.0)
    heat_pump.holding[5140] = 9

    reading = await async_read(heat_pump)

    assert reading.hot_water_setpoint is None
    assert reading.curve_highest_point is None
    assert reading.cooling_fixed_supply is None
    assert reading.curve_correction is None


async def test_the_layout_follows_the_coils(heat_pump: MockModbusUnit) -> None:
    heat_pump.coil[118] = False
    heat_pump.coil[163] = False

    reading = await async_read(heat_pump)

    assert reading.layout == Layout(heating_curve=False, can_cool=False)


@pytest.mark.parametrize(
    ("target", "degrees", "raw"),
    [
        (CURVE_HIGHEST_POINT, 45.5, 455),
        (CURVE_EXTERNAL_POINT, -15.0, -150),
        (CURVE_HIGHEST_POINT, 40.3, 405),
        (CURVE_HIGHEST_POINT, 42.25, 425),
        (CURVE_EXTERNAL_POINT, -0.75, -10),
        (CURVE_HIGHEST_POINT, 42.2222, 420),
        (HOT_WATER_SETPOINT, 45.3, 450),
        (HOT_WATER_SETPOINT, 45.5, 460),
    ],
)
def test_encode_rounds_to_the_step(target: Register, degrees: float, raw: int) -> None:
    assert encode(target, degrees) == raw


@pytest.mark.parametrize(
    ("target", "degrees"),
    [
        (CURVE_HIGHEST_POINT, 55.5),
        (COOLING_FIXED_SUPPLY, 5.5),
        (HOT_WATER_SETPOINT, 90.0),
        (BUS_HEATING_SUPPLY, 14.9),
        (BUS_HEATING_SUPPLY, 55.1),
        (BUS_COOLING_SUPPLY, 30.1),
        (BUS_HEATING_SUPPLY, math.nan),
    ],
)
def test_encode_refuses_a_value_out_of_range(target: Register, degrees: float) -> None:
    with pytest.raises(OutOfRangeError):
        encode(target, degrees)


@pytest.mark.parametrize(
    ("target", "value"),
    [
        (CURVE_HIGHEST_POINT, True),
        (CURVE_CORRECTION, 3.0),
        (HEAT_PUMP_MODE, OperatingMode.COOL),
        (HOT_WATER_ENABLED, 1.0),
        (BUS_DEMAND, 1),
        (BUS_DEMAND, True),
    ],
)
def test_encode_refuses_the_wrong_kind_of_value(
    target: Register, value: SettingValue
) -> None:
    with pytest.raises(TypeError):
        encode(target, value)


async def test_a_curve_point_is_checked_before_it_is_written(
    heat_pump: MockModbusUnit, writes: list[WriteEvent]
) -> None:
    with pytest.raises(InvalidCurveError):
        await async_write(heat_pump, CURVE_HIGHEST_POINT, 20.0)

    assert writes == []


@pytest.mark.parametrize(
    ("target", "degrees"),
    [
        (CURVE_HIGHEST_POINT, 30.0),
        (CURVE_EXTERNAL_POINT, -10.0),
        (CURVE_RANGE_POINT, 25.0),
        (CURVE_HIGHEST_POINT, 21.0),
    ],
)
async def test_a_curve_that_still_falls_is_accepted(
    heat_pump: MockModbusUnit, target: tuple, degrees: float
) -> None:
    await async_check_curve(heat_pump, target, degrees)


@pytest.mark.parametrize(
    ("target", "degrees", "rule"),
    [
        (CURVE_EXTERNAL_POINT, 21.0, "external_below_range"),
        (CURVE_RANGE_POINT, -1.0, "external_below_range"),
        (CURVE_HIGHEST_POINT, 20.5, "highest_above_range"),
        (CURVE_RANGE_POINT, 42.5, "highest_above_range"),
    ],
)
async def test_a_curve_the_wrong_way_round_is_refused(
    heat_pump: MockModbusUnit, target: tuple, degrees: float, rule: str
) -> None:
    with pytest.raises(InvalidCurveError) as caught:
        await async_check_curve(heat_pump, target, degrees)

    assert caught.value.rule == rule


async def test_defrosting_comes_before_hot_water(heat_pump: MockModbusUnit) -> None:
    heat_pump.holding[5277] = DEFROST_MODE
    heat_pump.coil[58] = True

    assert (await async_read(heat_pump)).activity is Activity.DEFROSTING


@pytest.mark.parametrize(
    ("target", "address", "held", "value"),
    [
        (OPERATING_MODE, 5024, 7, OperatingMode.HEAT),
        (HEAT_PUMP_MODE, 5058, 9, HeatPumpMode.ON),
        (HOT_WATER_SETPOINT, 17, signed(95.0), 50.0),
        (CURVE_CORRECTION, 5140, 9, CurveCorrection.PLUS_2),
    ],
)
async def test_an_unknown_value_is_never_overwritten(
    heat_pump: MockModbusUnit,
    writes: list[WriteEvent],
    *,
    target: Register,
    address: int,
    held: int,
    value: SettingValue,
) -> None:
    heat_pump.holding[address] = held

    with pytest.raises(UnknownSettingError):
        await async_write(heat_pump, target, value)

    assert writes == []


async def test_a_curve_with_an_unknown_point_cannot_be_judged(
    heat_pump: MockModbusUnit, writes: list[WriteEvent]
) -> None:
    heat_pump.holding[34] = signed(80.0)

    with pytest.raises(UnknownSettingError) as caught:
        await async_write(heat_pump, CURVE_HIGHEST_POINT, 40.0)

    assert caught.value.target == CURVE_RANGE_POINT
    assert writes == []


async def test_no_answer_after_the_write_is_unconfirmed(
    heat_pump: MockModbusUnit,
    writes: list[WriteEvent],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    read = heat_pump.read_holding_registers
    calls = [0]

    async def stops_after_the_write(address: int, count: int) -> list[int]:
        calls[0] += 1
        if calls[0] > 1:
            raise ModbusError("no answer")
        return await read(address, count)

    monkeypatch.setattr(heat_pump, "read_holding_registers", stops_after_the_write)

    with pytest.raises(UnconfirmedWriteError) as caught:
        await async_write(heat_pump, COOLING_FIXED_SUPPLY, 19.0)

    assert (caught.value.change.old, caught.value.change.new) == (180, 190)
    assert len(writes) == 1


@pytest.mark.parametrize("value", [math.nan, math.inf])
def test_encode_refuses_a_value_that_is_not_a_number(value: float) -> None:
    with pytest.raises(OutOfRangeError):
        encode(CURVE_HIGHEST_POINT, value)


@pytest.mark.parametrize(
    ("summer", "winter", "season"),
    [
        (False, True, Season.WINTER),
        (True, False, Season.SUMMER),
        (False, False, None),
        (True, True, None),
    ],
)
async def test_season_follows_the_coils(
    heat_pump: MockModbusUnit, summer: bool, winter: bool, season: Season | None
) -> None:
    heat_pump.coil[127] = summer
    heat_pump.coil[128] = winter

    assert (await async_read(heat_pump)).season is season


async def test_the_bus_registers_are_read_raw(heat_pump: MockModbusUnit) -> None:
    heat_pump.holding[5224] = 11
    heat_pump.holding[135] = 278
    heat_pump.holding[139] = 170
    heat_pump.holding[5065] = 200

    reading = await async_read(heat_pump)

    assert (reading.bus_demand, reading.bus_heating_supply) == (11, 278)
    assert (reading.bus_cooling_supply, reading.zone_target) == (170, 20.0)


@pytest.mark.parametrize(
    ("target", "value", "raw"),
    [
        (BUS_DEMAND, Demand.COOL, 2),
        (BUS_HEATING_SUPPLY, 27.8, 278),
        (BUS_HEATING_SUPPLY, 33.25, 332),
        (BUS_COOLING_SUPPLY, 6.0, 60),
    ],
)
def test_bus_values_are_encoded_in_tenths(
    target: Register, value: SettingValue, raw: int
) -> None:
    assert encode(target, value) == raw


async def test_any_supply_read_is_written_over(
    heat_pump: MockModbusUnit, writes: list[WriteEvent]
) -> None:
    heat_pump.holding[135] = 0xFFFF

    change = await async_write(heat_pump, BUS_HEATING_SUPPLY, 27.8)

    assert change is not None
    assert (change.old, change.new) == (-1, 278)


async def test_a_demand_of_another_tool_is_only_set_back_to_0(
    heat_pump: MockModbusUnit, writes: list[WriteEvent]
) -> None:
    heat_pump.holding[5224] = 11

    with pytest.raises(UnknownSettingError):
        await async_write(heat_pump, BUS_DEMAND, Demand.HEAT)
    assert writes == []

    assert await async_write(heat_pump, BUS_DEMAND, Demand.NONE) is not None
    assert heat_pump.holding[5224] == 0


async def test_a_demand_set_back_at_once_is_not_applied(
    heat_pump: MockModbusUnit, monkeypatch: pytest.MonkeyPatch
) -> None:
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr(
        "custom_components.ecoforest_modbus.ecoforest.DEMAND_READ_BACK_WAIT", 2.0
    )
    monkeypatch.setattr(
        "custom_components.ecoforest_modbus.ecoforest.asyncio.sleep", sleep
    )
    heat_pump.on_write(lambda event: heat_pump.holding.__setitem__(5224, 0))

    with pytest.raises(NotAppliedError):
        await async_write(heat_pump, BUS_DEMAND, Demand.HEAT)

    # The first read back waits 2 s, as the heat pump needs a moment.
    assert waits[0] == 2.0


@pytest.mark.parametrize(
    ("supply", "before", "after", "expected"),
    [
        pytest.param(37.3, 88, 88, 37.3, id="same weather"),
        pytest.param(37.3, 88, 68, 38.3, id="half of 2 degrees colder"),
        pytest.param(37.3, 88, -200, 42.0, id="never above the highest point"),
        pytest.param(37.3, 88, 450, 21.0, id="never below the range point"),
        pytest.param(42.0, -80, 100, 41.0, id="from the flat cold part"),
        pytest.param(21.0, 250, 150, 22.0, id="from the flat warm part"),
        pytest.param(37.3, 88, -9999, 37.3, id="outdoor unknown now"),
        pytest.param(37.3, -9999, 68, 37.3, id="outdoor unknown at the start"),
    ],
)
async def test_the_supply_follows_the_weather_on_the_curve(
    heat_pump: MockModbusUnit, supply: float, before: int, after: int, expected: float
) -> None:
    # The curve of the capture: 42 up to 0 °C outdoors, down to 21 at 21 °C.
    heat_pump.holding[11] = signed(before / 10)
    start = CurveStart.of(await async_read(heat_pump), supply)
    heat_pump.holding[11] = signed(after / 10)

    assert start.supply_at(await async_read(heat_pump)) == pytest.approx(expected)


async def test_the_supply_starts_on_a_corrected_curve_and_stays_within_the_limits(
    heat_pump: MockModbusUnit,
) -> None:
    heat_pump.holding[5140] = 3  # The whole curve 2 °C warmer.
    heat_pump.holding[36] = 540
    start = CurveStart.of(await async_read(heat_pump), 50.0)
    assert start.supply_at(await async_read(heat_pump)) == pytest.approx(50.0)

    heat_pump.holding[11] = signed(-20)
    assert start.supply_at(await async_read(heat_pump)) == 55.0  # Not 56.
