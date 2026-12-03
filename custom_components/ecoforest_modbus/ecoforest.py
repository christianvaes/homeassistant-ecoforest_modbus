"""Register model of an Ecoforest ecoGEO heat pump.

This module knows nothing about Home Assistant. It only needs a ``ModbusUnit``
from modbus-connection, so it can be tested against the in-memory mock.

The heat pump has a Carel pCO controller that answers Modbus RTU on its BMS
port (19200 baud, 8 data bits, no parity, 2 stop bits). An RS485 to Ethernet
gateway in transparent mode carries those frames over TCP.

The addresses come from the Ecoforest "Quick guide to Modbus communications"
for the ecoGEO 1-6, 1-9, 3-12 and 5-22 kW units and from measurements on an
ecoGEO B4 3-12 (firmware 0.4.52). Analog values are tenths, so 251 is 25.1.

Only function codes 1 (read coils) and 3 (read holding registers) are used.
Nothing is ever written.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from modbus_connection import ModbusSerialParams, ModbusUnit

MANUFACTURER = "Ecoforest"
MODEL = "ecoGEO"

REQUEST_TIMEOUT = 3.0
"""Seconds to wait for one reply. The controller answers within 0.2 s."""

ABSENT_BELOW = -99.0
"""A sensor that is not fitted reads -99.9 or -999.9."""

HOLDING_BLOCKS = (
    (1, 30),
    (202, 202),
    (5002, 5083),
    (5144, 5187),
    (5281, 5287),
)
"""Holding registers read every poll, as first and last address of a block."""
COIL_BLOCK = (50, 128)

CLOCK_BLOCK = (5093, 5097)
FIRMWARE_BLOCK = (5285, 5287)

DUMP_HOLDING_BLOCKS = (
    (1, 125),
    (126, 250),
    (5001, 5100),
    (5101, 5200),
    (5201, 5300),
)
DUMP_COIL_BLOCK = (1, 250)


class Activity(StrEnum):
    """What the heat pump is working on."""

    IDLE = "idle"
    HEATING = "heating"
    HOT_WATER = "hot_water"
    COOLING = "cooling"


class Season(StrEnum):
    """The program the heat pump runs in."""

    SUMMER = "summer"
    WINTER = "winter"


class NotEcoforestError(Exception):
    """The device answers, but not like an Ecoforest ecoGEO."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Reading:
    """The values of one poll."""

    outdoor_temperature: float | None
    supply_temperature: float | None
    return_temperature: float | None
    hot_water_temperature: float | None
    source_in_temperature: float | None
    source_out_temperature: float | None
    heating_pressure: float | None
    source_pressure: float | None
    power_consumption: int
    heat_output: int
    cooling_output: int
    cop: float | None
    eer: float | None
    seasonal_performance_factor: float | None
    compressor_speed: int
    compressor_hours: int
    compressor_starts: int
    heat_last_12_months: int
    cooling_last_12_months: int
    electricity_last_12_months: int
    activity: Activity
    season: Season | None
    alarm: bool
    firmware: str


def modbus_params(host: str, port: int) -> ModbusSerialParams:
    """Describe the gateway as a serial line carried over TCP.

    The line settings are set on the gateway itself. They are given here as
    well, so every user of the same gateway asks for the same link.
    """
    return ModbusSerialParams(
        device=f"socket://{host}:{port}",
        baudrate=19200,
        bytesize=8,
        parity="N",
        stopbits=2,
    )


def _signed(value: int) -> int:
    """Read a register as a signed 16-bit number."""
    return value - 0x10000 if value > 0x7FFF else value


def _temperature(value: int) -> float | None:
    """Convert tenths of a degree; ``None`` for a sensor that is not fitted."""
    degrees = _signed(value) / 10
    return None if degrees <= ABSENT_BELOW else degrees


def _pressure(value: int) -> float | None:
    """Convert tenths of a bar; ``None`` for a sensor that is not fitted."""
    bar = _signed(value) / 10
    return None if bar <= ABSENT_BELOW else bar


def _ratio(value: int) -> float | None:
    """Convert a COP in tenths; 0 means the heat pump is not producing."""
    return value / 10 if value else None


def _firmware(parts: list[int]) -> str:
    return ".".join(str(part) for part in parts)


async def _async_holding(unit: ModbusUnit, first: int, last: int) -> dict[int, int]:
    """Read one block of holding registers, keyed by address."""
    values = await unit.read_holding_registers(first, last - first + 1)
    return dict(zip(range(first, last + 1), values, strict=True))


async def _async_coils(unit: ModbusUnit, first: int, last: int) -> dict[int, bool]:
    """Read one block of coils, keyed by address."""
    values = await unit.read_coils(first, last - first + 1)
    return dict(zip(range(first, last + 1), values, strict=False))


def _activity(*, hot_water: bool, zone: bool, summer: bool) -> Activity:
    """Tell what the heat pump works on from its demands."""
    if hot_water:
        return Activity.HOT_WATER
    if zone:
        return Activity.COOLING if summer else Activity.HEATING
    return Activity.IDLE


async def async_read(unit: ModbusUnit) -> Reading:
    """Read everything the entities show, in six requests."""
    holding: dict[int, int] = {}
    for first, last in HOLDING_BLOCKS:
        holding.update(await _async_holding(unit, first, last))
    coils = await _async_coils(unit, *COIL_BLOCK)

    summer, winter = coils[127], coils[128]
    season = Season.SUMMER if summer else Season.WINTER if winter else None
    return Reading(
        source_out_temperature=_temperature(holding[1]),
        source_in_temperature=_temperature(holding[2]),
        supply_temperature=_temperature(holding[3]),
        return_temperature=_temperature(holding[4]),
        hot_water_temperature=_temperature(holding[8]),
        outdoor_temperature=_temperature(holding[11]),
        source_pressure=_pressure(holding[13]),
        heating_pressure=_pressure(holding[14]),
        cop=_ratio(holding[30]),
        eer=_ratio(holding[202]),
        compressor_speed=holding[5002],
        compressor_hours=holding[5081] * 1000 + holding[5080],
        power_consumption=holding[5082],
        heat_output=holding[5083],
        heat_last_12_months=sum(holding[a] for a in range(5144, 5156)),
        cooling_last_12_months=sum(holding[a] for a in range(5156, 5168)),
        electricity_last_12_months=sum(holding[a] for a in range(5168, 5180)),
        cooling_output=holding[5185],
        seasonal_performance_factor=_ratio(holding[5187]),
        compressor_starts=holding[5282] * 10000 + holding[5281],
        firmware=_firmware([holding[a] for a in range(5285, 5288)]),
        # Coil 50 is 1 while there is no alarm.
        alarm=not coils[50],
        activity=_activity(hot_water=coils[58], zone=coils[60], summer=summer),
        season=season,
    )


async def async_probe(unit: ModbusUnit) -> str:
    """Check that an ecoGEO answers and return its firmware version.

    The controller has no marker or serial number to read. Its clock and its
    firmware version sit at fixed addresses, so a device that answers with a
    valid time of day and date and a version is taken to be one.

    Raises ``NotEcoforestError`` for any other answer.
    """
    clock = await unit.read_holding_registers(CLOCK_BLOCK[0], 5)
    hour, minute, day, month, year = clock
    valid_clock = (
        hour < 24 and minute < 60 and 1 <= day <= 31 and 1 <= month <= 12 and year < 100
    )
    firmware = await unit.read_holding_registers(FIRMWARE_BLOCK[0], 3)
    if not valid_clock or not any(firmware):
        raise NotEcoforestError(f"clock {clock}, firmware {firmware}")
    return _firmware(firmware)


async def async_read_dump(unit: ModbusUnit) -> dict[str, dict[int, int]]:
    """Read a wider range for diagnostics; only values that are not 0 are kept."""
    holding: dict[int, int] = {}
    for first, last in DUMP_HOLDING_BLOCKS:
        holding.update(await _async_holding(unit, first, last))
    coils = await _async_coils(unit, *DUMP_COIL_BLOCK)
    return {
        "holding": {address: value for address, value in holding.items() if value},
        "coil": {address: 1 for address, value in coils.items() if value},
    }
