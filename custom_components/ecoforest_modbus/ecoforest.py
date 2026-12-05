"""Register model of an Ecoforest ecoGEO heat pump.

This module knows nothing about Home Assistant. It only needs a ``ModbusUnit``
from modbus-connection, so it can be tested against the in-memory mock.

The heat pump has a Carel pCO controller that answers Modbus RTU on its BMS
port (19200 baud, 8 data bits, no parity, 2 stop bits). An RS485 to Ethernet
gateway in transparent mode carries those frames over TCP.

The addresses come from the Ecoforest "Quick guide to Modbus communications"
for the ecoGEO 1-6, 1-9, 3-12 and 5-22 kW units and from measurements on an
ecoGEO B4 3-12 (firmware 0.4.52). Analog values are tenths, so 251 is 25.1.

Reading uses function codes 1 (coils) and 3 (holding registers). Writing uses
5 (one coil) and 6 (one register), and only for the few settings in
``WRITABLE``. Ecoforest documents bus registers for control, which need "BMS
remote control" on. These are the settings the thermostat and app of
Ecoforest change themselves. They work with BMS remote control off, so the
thermostat stays in charge (tested on an ecoGEO B4 3-12, firmware 0.4.52).
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from enum import IntEnum, StrEnum
from types import MappingProxyType
from typing import Literal

from modbus_connection import ModbusSerialParams, ModbusUnit

MANUFACTURER = "Ecoforest"
MODEL = "ecoGEO"

REQUEST_TIMEOUT = 3.0
"""Seconds to wait for one reply. The controller answers within 0.2 s."""

ABSENT_BELOW = -99.0
"""A sensor that is not fitted reads -99.9 or -999.9."""

HOLDING_BLOCKS = (
    (1, 97),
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


class OperatingMode(StrEnum):
    """What the heat pump may do when there is demand: heat, cool, or choose.

    The app of Ecoforest calls these Verwarming, Koeling and Auto Wp. With
    Auto the heat pump switches between heat and cool on the outdoor
    temperature by itself.
    """

    HEAT = "heat"
    COOL = "cool"
    AUTO = "auto"


OPERATING_MODE_VALUES: Mapping[OperatingMode, int] = MappingProxyType(
    {OperatingMode.HEAT: 0, OperatingMode.COOL: 1, OperatingMode.AUTO: 2}
)
"""Register 5024. Not in the Ecoforest guide: found and tested on an ecoGEO B4."""
_OPERATING_MODES = {value: mode for mode, value in OPERATING_MODE_VALUES.items()}


class HeatPumpMode(IntEnum):
    """The main switch of the heat pump, as the app of Ecoforest shows it."""

    OFF = 0
    ON = 1
    EMERGENCY = 2


HOT_WATER_MIN = 0.0
HOT_WATER_MAX = 82.0
"""The range the app of Ecoforest offers for the hot water setpoint."""

Space = Literal["holding", "coil"]

HOT_WATER_SETPOINT: tuple[Space, int] = ("holding", 17)
HOT_WATER_ENABLED: tuple[Space, int] = ("coil", 106)
HEAT_PUMP_MODE: tuple[Space, int] = ("holding", 5058)
OPERATING_MODE: tuple[Space, int] = ("holding", 5024)

WRITABLE = frozenset(
    {HOT_WATER_SETPOINT, HOT_WATER_ENABLED, HEAT_PUMP_MODE, OPERATING_MODE}
)
"""The only addresses this integration ever writes. Anything else is refused."""

READ_BACK_RETRY = 1.0
"""Seconds before reading back a second time. In tests the controller held a new value at once."""


class NotEcoforestError(Exception):
    """The device answers, but not like an Ecoforest ecoGEO."""


class NotAppliedError(Exception):
    """The heat pump answered the write, but does not hold the new value."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Reading:
    """The values of one poll."""

    outdoor_temperature: float | None
    supply_temperature: float | None
    target_supply_temperature: float | None
    return_temperature: float | None
    hot_water_temperature: float | None
    hot_water_setpoint: float | None
    hot_water_enabled: bool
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
    operating_mode: OperatingMode | None
    heat_pump_mode: HeatPumpMode | None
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


def _operating_mode(value: int) -> OperatingMode | None:
    """Map the operating mode register; an unknown value is unknown."""
    return _OPERATING_MODES.get(value)


def _heat_pump_mode(value: int) -> HeatPumpMode | None:
    """Map the mode register; a value Ecoforest does not document is unknown."""
    try:
        return HeatPumpMode(value)
    except ValueError:
        return None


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

    summer = coils[127]
    return Reading(
        source_out_temperature=_temperature(holding[1]),
        source_in_temperature=_temperature(holding[2]),
        supply_temperature=_temperature(holding[3]),
        # The supply temperature the heating curve asks for right now. It
        # stays the heating target while the heat pump cools.
        target_supply_temperature=_temperature(holding[97]),
        return_temperature=_temperature(holding[4]),
        hot_water_temperature=_temperature(holding[8]),
        hot_water_setpoint=_temperature(holding[17]),
        hot_water_enabled=coils[106],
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
        operating_mode=_operating_mode(holding[5024]),
        heat_pump_mode=_heat_pump_mode(holding[5058]),
    )


async def _async_read_one(unit: ModbusUnit, space: Space, address: int) -> int:
    if space == "holding":
        return (await unit.read_holding_registers(address, 1))[0]
    return int((await unit.read_coils(address, 1))[0])


async def async_write(unit: ModbusUnit, target: tuple[Space, int], value: int) -> None:
    """Write one setting and check that the heat pump holds it.

    ``value`` is the raw register value, or 0 and 1 for a coil. Only addresses
    in ``WRITABLE`` are written; any other raises ``ValueError`` before a
    request is sent. Raises ``NotAppliedError`` if the value does not read
    back, and ``ModbusError`` if the heat pump does not answer.
    """
    if target not in WRITABLE:
        raise ValueError(f"{target} is not writable")
    space, address = target
    if space == "holding":
        await unit.write_register(address, value)
    else:
        await unit.write_coil(address, bool(value))
    for attempt in range(2):
        if attempt:
            await asyncio.sleep(READ_BACK_RETRY)
        if await _async_read_one(unit, space, address) == value:
            return
    raise NotAppliedError(f"{space} {address} did not take {value}")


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
