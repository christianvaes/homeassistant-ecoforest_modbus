"""The register model, without Home Assistant."""

from __future__ import annotations

from modbus_connection import ModbusSerialParams
from modbus_connection.mock import MockModbusUnit, ReadEvent
import pytest

from custom_components.ecoforest_modbus.ecoforest import (
    Activity,
    NotEcoforestError,
    Season,
    async_probe,
    async_read,
    async_read_dump,
    modbus_params,
)

from .conftest import signed


async def test_reading_matches_the_capture(heat_pump: MockModbusUnit) -> None:
    reading = await async_read(heat_pump)

    assert reading.outdoor_temperature == 8.8
    assert reading.supply_temperature == 25.1
    assert reading.return_temperature == 22.0
    assert reading.hot_water_temperature == 45.4
    assert reading.source_in_temperature == 3.0
    assert reading.source_out_temperature == -0.3
    assert reading.heating_pressure == 1.1
    assert reading.source_pressure == 1.4
    assert reading.power_consumption == 1400
    assert reading.heat_output == 8570
    assert reading.cooling_output == 0
    assert reading.cop == 6.1
    assert reading.eer is None
    assert reading.seasonal_performance_factor == 5.1
    assert reading.compressor_speed == 3472
    assert reading.compressor_hours == 8569
    assert reading.compressor_starts == 6617
    assert reading.heat_last_12_months == 10400
    assert reading.cooling_last_12_months == 4300
    assert reading.electricity_last_12_months == 2800
    assert reading.activity is Activity.HEATING
    assert reading.season is Season.WINTER
    assert reading.alarm is False
    assert reading.firmware == "0.4.52"


async def test_a_poll_is_the_same_six_requests(heat_pump: MockModbusUnit) -> None:
    await async_read(heat_pump)

    assert heat_pump.read_events == [
        ReadEvent("holding", 1, 30),
        ReadEvent("holding", 202, 1),
        ReadEvent("holding", 5002, 82),
        ReadEvent("holding", 5144, 44),
        ReadEvent("holding", 5281, 7),
        ReadEvent("coil", 50, 79),
    ]


@pytest.mark.parametrize("absent", [-99.9, -999.9])
async def test_a_sensor_that_is_not_fitted_has_no_value(
    heat_pump: MockModbusUnit, absent: float
) -> None:
    heat_pump.holding[8] = signed(absent)

    assert (await async_read(heat_pump)).hot_water_temperature is None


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


@pytest.mark.parametrize(
    ("summer", "winter", "expected"),
    [(True, False, Season.SUMMER), (False, True, Season.WINTER), (False, False, None)],
)
async def test_season(
    heat_pump: MockModbusUnit, summer: bool, winter: bool, expected: Season | None
) -> None:
    heat_pump.coil[127] = summer
    heat_pump.coil[128] = winter

    assert (await async_read(heat_pump)).season is expected


async def test_alarm_is_on_when_the_no_alarm_coil_drops(
    heat_pump: MockModbusUnit,
) -> None:
    heat_pump.coil[50] = False

    assert (await async_read(heat_pump)).alarm is True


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
