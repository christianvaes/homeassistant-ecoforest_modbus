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
5 (one coil) and 6 (one register), and only for the addresses in
``WRITABLE``. The settings are the ones the thermostat, eModul and the app of
Ecoforest change themselves. They work with BMS remote control off. All
except the fixed heating supply and cooling on or off were tested on an
ecoGEO B4 3-12, firmware 0.4.52.

The thermostat of this integration also writes three bus registers from the
Ecoforest guide: the demand of group DG1 and its heating and cooling supply
temperature. The heat pump only takes those with BMS remote control on. With
it off, it sets them back within about a second. The heat pump has no time
limit on a bus demand: it stays until it is set back to 0.

A setting is checked and encoded here, read first, and only written when it
differs. Home Assistant code never handles raw register values.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from enum import IntEnum, StrEnum
import math
from types import MappingProxyType
from typing import Literal, NamedTuple

from modbus_connection import (
    IllegalDataAddressError,
    IllegalDataValueError,
    IllegalFunctionError,
    ModbusError,
    ModbusSerialParams,
    ModbusUnit,
)

MANUFACTURER = "Ecoforest"
MODEL = "ecoGEO"

REQUEST_TIMEOUT = 3.0
"""Seconds to wait for one reply. The controller answers within 0.2 s."""

ABSENT_BELOW = -99.0
"""A sensor that is not fitted reads -99.9 or -999.9."""

HOLDING_BLOCKS = (
    (1, 97),
    (135, 202),
    (5002, 5083),
    (5140, 5227),
    (5277, 5287),
)
"""Holding registers read every poll, as first and last address of a block."""
COIL_BLOCK = (1, 163)

CLOCK_ADDRESS = 5093
"""Hour, minute, day, month and year, from this address on."""
FIRMWARE_ADDRESS = 5285
"""Three parts of the firmware version, from this address on."""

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
    DEFROSTING = "defrosting"


DEFROST_MODE = 4
"""Register 5277 holds this value while the air unit defrosts.

The register reads 0 when idle and 2 while heating or making hot water, so it
holds the mode of the heat pump. The value 4 has not been seen during a real
defrost yet.
"""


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


class Season(StrEnum):
    """The program the heat pump runs: heating in winter, cooling in summer."""

    WINTER = "winter"
    SUMMER = "summer"


class Demand(IntEnum):
    """A bus demand for group DG1 (register 5224)."""

    NONE = 0
    HEAT = 1
    COOL = 2


class HeatPumpMode(IntEnum):
    """The main switch of the heat pump, as the app of Ecoforest shows it."""

    OFF = 0
    ON = 1
    EMERGENCY = 2


class CurveCorrection(IntEnum):
    """Shift of the whole heating curve, as eModul offers it (register 5140)."""

    MINUS_4 = 0
    MINUS_2 = 1
    NONE = 2
    PLUS_2 = 3
    PLUS_4 = 4

    @property
    def degrees(self) -> int:
        """The shift in degrees: each step is 2 °C."""
        return (self - CurveCorrection.NONE) * 2


ALARM_COILS: Mapping[int, str] = MappingProxyType(
    {
        7: "probe_ai3",
        8: "probe_ai4",
        9: "probe_ai5",
        10: "probe_ai6",
        11: "probe_ai7",
        12: "probe_ai8",
        13: "probe_ai9",
        14: "probe_ai10",
        15: "probe_ai11",
        17: "low_brine_inlet_temperature",
        18: "high_discharge_pressure",
        19: "high_discharge_temperature",
        20: "high_inverter_temperature",
        21: "low_brine_outlet_temperature",
        25: "low_brine_circuit_pressure",
        26: "low_heating_circuit_pressure",
        33: "low_evaporation",
        34: "low_suction_pressure",
        36: "probe_ai2",
        37: "probe_ai1",
        38: "low_superheat",
        39: "low_evaporation",
    }
)
"""Alarm coils with the name Ecoforest gives the alarm.

From the Ecoforest alarm guide for the ecoGEO. Not yet seen with a real alarm.
Coils 33 and 39 share one name in that guide. Coils 29 and 30 in the same
range are settings, not alarms.
"""
UNNAMED_ALARM_COILS = (1, 3, 16, 24, 40, 41)
"""Alarm coils without a name from Ecoforest. They show as ``other``."""
ALARM_NONE = "none"
ALARM_OTHER = "other"
ALARM_CAUSES = (ALARM_NONE, *dict.fromkeys(ALARM_COILS.values()), ALARM_OTHER)
"""Every state of the alarm cause, in coil order."""

HOT_WATER_MIN = 0.0
HOT_WATER_MAX = 82.0
"""The range the app of Ecoforest offers for the hot water setpoint."""

Space = Literal["holding", "coil"]


class Register(NamedTuple):
    """One address of the controller: a holding register or a coil."""

    space: Space
    address: int

    def __str__(self) -> str:
        """Name the register as ``holding 36`` in logs and diagnostics."""
        return f"{self.space} {self.address}"


HOT_WATER_SETPOINT = Register("holding", 17)
HOT_WATER_ENABLED = Register("coil", 106)
HEATING_ENABLED = Register("coil", 105)
"""Off blocks heating for every thermostat. Hot water keeps working.

Not in the Ecoforest guide: found and tested on an ecoGEO B4.
"""
COOLING_ENABLED = Register("coil", 107)
"""The same for cooling. Not in the Ecoforest guide and not tested yet."""
HEAT_PUMP_MODE = Register("holding", 5058)
OPERATING_MODE = Register("holding", 5024)
CURVE_CORRECTION = Register("holding", 5140)
CURVE_RANGE_POINT = Register("holding", 34)
CURVE_EXTERNAL_POINT = Register("holding", 35)
CURVE_HIGHEST_POINT = Register("holding", 36)
HEATING_FIXED_SUPPLY = Register("holding", 73)
COOLING_FIXED_SUPPLY = Register("holding", 54)
BUS_DEMAND = Register("holding", 5224)
BUS_HEATING_SUPPLY = Register("holding", 135)
BUS_COOLING_SUPPLY = Register("holding", 139)

TEMPERATURE_LIMITS: Mapping[Register, tuple[float, float]] = MappingProxyType(
    {
        CURVE_HIGHEST_POINT: (15.0, 55.0),
        CURVE_EXTERNAL_POINT: (-15.0, 30.0),
        CURVE_RANGE_POINT: (0.0, 35.0),
        HEATING_FIXED_SUPPLY: (15.0, 55.0),
        COOLING_FIXED_SUPPLY: (6.0, 30.0),
    }
)
"""Lowest and highest value of each temperature setting, in degrees.

The heating curve and cooling ranges are the ones eModul offers. eModul offers
no range for the fixed heating supply, so it has the range of the highest
point of the curve.
"""
TEMPERATURE_STEP = 0.5
"""Temperature settings are written in steps of half a degree, as eModul does."""

BUS_SUPPLY_LIMITS: Mapping[Register, tuple[float, float]] = MappingProxyType(
    {BUS_HEATING_SUPPLY: (15.0, 55.0), BUS_COOLING_SUPPLY: (6.0, 30.0)}
)
"""The supply temperatures of a bus demand this integration writes.

The same ranges as the fixed heating and cooling supply.
"""

OUTDOOR_SHARE = 0.5
"""The share of the outdoor temperature of now in what the heating curve uses."""

ZONE_IDLE_TARGET = 20.0
"""The supply target of the zone (register 5065) while it has no demand.

It also reads this while another controller blocks heating.
"""

CURVE_POINTS = (CURVE_RANGE_POINT, CURVE_EXTERNAL_POINT, CURVE_HIGHEST_POINT)
"""The points of the heating curve, in address order, so one request reads all."""

WRITABLE = frozenset(
    {
        HOT_WATER_SETPOINT,
        HOT_WATER_ENABLED,
        HEATING_ENABLED,
        COOLING_ENABLED,
        HEAT_PUMP_MODE,
        OPERATING_MODE,
        CURVE_CORRECTION,
        *TEMPERATURE_LIMITS,
        BUS_DEMAND,
        *BUS_SUPPLY_LIMITS,
    }
)
"""The only addresses this integration ever writes. Anything else is refused."""

type SettingValue = (
    float | bool | HeatPumpMode | OperatingMode | CurveCorrection | Demand
)
"""A setting as Home Assistant knows it: degrees, on or off, or a choice."""

READ_BACK_ATTEMPTS = 2
READ_BACK_RETRY = 1.0
"""Seconds before reading back a second time. In tests the controller held a new value at once."""
DEMAND_READ_BACK_WAIT = 2.0
"""Seconds before a bus demand is read back.

With BMS remote control off the heat pump sets the demand back to 0, but the
first read back can still show the new value. It was back to 0 within a
second in tests.
"""


class Layout(NamedTuple):
    """How the heat pump is set up. It decides which settings apply."""

    heating_curve: bool
    """True when it heats with its heating curve, False for a fixed temperature."""
    can_cool: bool
    """True when it is set up to cool. Not the same as cooling on or off."""


@dataclass(frozen=True, slots=True)
class Change:
    """A setting this integration changed, as raw values."""

    target: Register
    old: int
    new: int


class NotEcoforestError(Exception):
    """The device answers, but not like an Ecoforest ecoGEO."""


class NotAppliedError(Exception):
    """The heat pump answered the write, but does not hold the new value."""

    def __init__(self, change: Change) -> None:
        """``change`` is the write that was sent."""
        super().__init__(f"{change.target} did not take {change.new}")
        self.change = change


class OutOfRangeError(ValueError):
    """A new value is outside the range of the setting."""

    def __init__(self, target: Register, low: float, high: float) -> None:
        """``low`` and ``high`` are the range of ``target``."""
        super().__init__(f"{target} must be between {low} and {high}")
        self.target = target
        self.low = low
        self.high = high


class UnconfirmedWriteError(Exception):
    """The heat pump did not confirm the new value.

    The write was sent, or may have been sent before the connection failed,
    and no answer or read back confirmed it. The setting may have changed.
    """

    def __init__(self, change: Change) -> None:
        """``change`` is the write that was sent."""
        super().__init__(f"{change.target} may hold {change.new}")
        self.change = change


class RefusedError(Exception):
    """The heat pump answered the write with a refusal, so nothing changed."""

    def __init__(self, change: Change) -> None:
        """``change`` is the write that was refused."""
        super().__init__(f"{change.target} refused {change.new}")
        self.change = change


class UnknownSettingError(Exception):
    """The heat pump holds a value outside the known range of a setting.

    The address may mean something else on this model or firmware, so the
    setting is not written. ``target`` is the setting with the unknown value,
    which may be another point of the heating curve than the one written.
    """

    def __init__(self, target: Register, raw: int) -> None:
        """``target`` holds ``raw``."""
        super().__init__(f"{target} holds {raw}")
        self.target = target


class CurveRule(StrEnum):
    """A rule that keeps the heating curve falling from cold to warm."""

    EXTERNAL_BELOW_RANGE = "external_below_range"
    HIGHEST_ABOVE_RANGE = "highest_above_range"


class InvalidCurveError(Exception):
    """The new point would turn the heating curve the wrong way round."""

    def __init__(
        self, rule: CurveRule, highest: float, external: float, range_point: float
    ) -> None:
        """``rule`` is the broken rule. The points are as they would be."""
        super().__init__(f"{rule}: {highest}, {external}, {range_point}")
        self.rule = rule
        self.highest = highest
        self.external = external
        self.range_point = range_point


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
    heating_enabled: bool
    cooling_enabled: bool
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
    alarm_cause: str
    active_alarms: tuple[str, ...]
    layout: Layout
    curve_correction: CurveCorrection | None
    curve_highest_point: float | None
    curve_external_point: float | None
    curve_range_point: float | None
    heating_fixed_supply: float | None
    cooling_fixed_supply: float | None
    season: Season | None
    zone_target: float | None
    """The supply target of the zone right now (register 5065)."""
    bus_demand: int
    """The bus demand of group DG1 as the heat pump holds it, raw."""
    bus_heating_supply: int
    """The heating supply of a bus demand, raw tenths."""
    bus_cooling_supply: int
    """The cooling supply of a bus demand, raw tenths."""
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
    """Convert tenths of a degree, ``None`` for a sensor that is not fitted."""
    degrees = _signed(value) / 10
    return None if degrees <= ABSENT_BELOW else degrees


def _pressure(value: int) -> float | None:
    """Convert tenths of a bar, ``None`` for a sensor that is not fitted."""
    bar = _signed(value) / 10
    return None if bar <= ABSENT_BELOW else bar


def _ratio(value: int) -> float | None:
    """Convert a COP in tenths, where 0 means the heat pump is not producing."""
    return value / 10 if value else None


def _operating_mode(value: int) -> OperatingMode | None:
    """Map the operating mode register. An unknown value is unknown."""
    return _OPERATING_MODES.get(value)


def _heat_pump_mode(value: int) -> HeatPumpMode | None:
    """Map the mode register. A value Ecoforest does not document is unknown."""
    try:
        return HeatPumpMode(value)
    except ValueError:
        return None


def _curve_correction(value: int) -> CurveCorrection | None:
    """Map the correction register. Any other value is unknown."""
    try:
        return CurveCorrection(value)
    except ValueError:
        return None


def _setting(target: Register, value: int) -> float | None:
    """Convert a temperature setting, unknown when it is outside its range.

    A value outside the range points to another model or firmware, where the
    address may mean something else. Such a setting is shown as unknown and
    never written.
    """
    degrees = _signed(value) / 10
    low, high = TEMPERATURE_LIMITS[target]
    return degrees if low <= degrees <= high else None


def _season(summer: bool, winter: bool) -> Season | None:
    """Map the season coils. Both on or both off is unknown."""
    if summer == winter:
        return None
    return Season.SUMMER if summer else Season.WINTER


def _hot_water_setpoint(value: int) -> float | None:
    """Convert the hot water setpoint, unknown outside the range of the app."""
    degrees = _signed(value) / 10
    return degrees if HOT_WATER_MIN <= degrees <= HOT_WATER_MAX else None


def _alarms(coils: Mapping[int, bool]) -> tuple[str, tuple[str, ...]]:
    """Return the cause to show and every active alarm coil, by name.

    Coil 50 is 1 while there is no alarm. While it reports an alarm, the cause
    is the named alarm with the lowest coil, or ``other`` when no named alarm
    coil is on. Without an alarm the cause is ``none``. The active list is
    kept even then, so a latched coil can still be seen.
    """
    active = tuple(
        dict.fromkeys(
            ALARM_COILS.get(address, f"coil_{address}")
            for address in sorted((*ALARM_COILS, *UNNAMED_ALARM_COILS))
            if coils[address]
        )
    )
    if coils[50]:
        return ALARM_NONE, active
    for address in sorted(ALARM_COILS):
        if coils[address]:
            return ALARM_COILS[address], active
    return ALARM_OTHER, active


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


def _activity(
    *, defrosting: bool, hot_water: bool, zone: bool, summer: bool
) -> Activity:
    """Tell what the heat pump works on from its demands.

    Defrosting comes first: an air unit set to defrost with the hot water
    tank may ask for hot water at the same time.
    """
    if defrosting:
        return Activity.DEFROSTING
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
    alarm_cause, active_alarms = _alarms(coils)
    return Reading(
        source_out_temperature=_temperature(holding[1]),
        source_in_temperature=_temperature(holding[2]),
        supply_temperature=_temperature(holding[3]),
        # The supply temperature the heating curve asks for right now. It
        # stays the heating target while the heat pump cools. During a bus
        # demand for heat it shows the supply of that demand (register 135).
        target_supply_temperature=_temperature(holding[97]),
        return_temperature=_temperature(holding[4]),
        hot_water_temperature=_temperature(holding[8]),
        hot_water_setpoint=_hot_water_setpoint(holding[17]),
        hot_water_enabled=coils[106],
        heating_enabled=coils[105],
        cooling_enabled=coils[107],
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
        firmware=_firmware([holding[FIRMWARE_ADDRESS + i] for i in range(3)]),
        # Coil 50 is 1 while there is no alarm.
        alarm=not coils[50],
        alarm_cause=alarm_cause,
        active_alarms=active_alarms,
        layout=Layout(heating_curve=coils[118], can_cool=coils[163]),
        curve_correction=_curve_correction(holding[5140]),
        curve_highest_point=_setting(CURVE_HIGHEST_POINT, holding[36]),
        curve_external_point=_setting(CURVE_EXTERNAL_POINT, holding[35]),
        curve_range_point=_setting(CURVE_RANGE_POINT, holding[34]),
        heating_fixed_supply=_setting(HEATING_FIXED_SUPPLY, holding[73]),
        cooling_fixed_supply=_setting(COOLING_FIXED_SUPPLY, holding[54]),
        season=_season(summer=summer, winter=coils[128]),
        zone_target=_temperature(holding[5065]),
        bus_demand=holding[5224],
        bus_heating_supply=holding[135],
        bus_cooling_supply=holding[139],
        activity=_activity(
            defrosting=holding[5277] == DEFROST_MODE,
            hot_water=coils[58],
            zone=coils[60],
            summer=summer,
        ),
        operating_mode=_operating_mode(holding[5024]),
        heat_pump_mode=_heat_pump_mode(holding[5058]),
    )


async def _async_read_one(unit: ModbusUnit, target: Register) -> int:
    """Read one setting, holding registers as signed numbers."""
    if target.space == "holding":
        return _signed((await unit.read_holding_registers(target.address, 1))[0])
    return int((await unit.read_coils(target.address, 1))[0])


def _snap(degrees: float) -> float:
    """Round to the nearest step, halves away from zero."""
    steps = degrees / TEMPERATURE_STEP
    return math.copysign(math.floor(abs(steps) + 0.5), steps) * TEMPERATURE_STEP


_CHOICES: Mapping[Register, type] = MappingProxyType(
    {
        HOT_WATER_ENABLED: bool,
        HEATING_ENABLED: bool,
        COOLING_ENABLED: bool,
        HEAT_PUMP_MODE: HeatPumpMode,
        OPERATING_MODE: OperatingMode,
        CURVE_CORRECTION: CurveCorrection,
        BUS_DEMAND: Demand,
    }
)
"""The settings that take a choice, and the kind of value they take."""


def encode(target: Register, value: SettingValue) -> int:
    """Return the raw value of ``target`` for ``value``.

    Temperatures are rounded to the step of the setting and checked against
    its range. Raises ``OutOfRangeError`` for a temperature outside it,
    ``TypeError`` for a value of the wrong kind and ``ValueError`` for an
    address that is not writable.
    """
    if target not in WRITABLE:
        raise ValueError(f"{target} is not writable")
    if (kind := _CHOICES.get(target)) is not None:
        if not isinstance(value, kind):
            raise TypeError(f"{target} takes a {kind.__name__}, not {value!r}")
        if isinstance(value, OperatingMode):
            return OPERATING_MODE_VALUES[value]
        return int(value)
    if isinstance(value, (bool, IntEnum, StrEnum)):
        raise TypeError(f"{target} takes another kind of value than {value!r}")
    return _encode_temperature(target, value)


def _encode_temperature(target: Register, value: float) -> int:
    """Return tenths of a degree, rounded to the step and checked."""
    low, high = {
        HOT_WATER_SETPOINT: (HOT_WATER_MIN, HOT_WATER_MAX),
        **TEMPERATURE_LIMITS,
        **BUS_SUPPLY_LIMITS,
    }[target]
    if not math.isfinite(value):
        raise OutOfRangeError(target, low, high)
    if target in BUS_SUPPLY_LIMITS:
        # Tenths, as the heating curve gives them.
        degrees = round(value, 1)
    elif target == HOT_WATER_SETPOINT:
        # Whole degrees, as the app of Ecoforest does.
        degrees = round_half_up(value)
    else:
        degrees = _snap(value)
    if not low <= degrees <= high:
        raise OutOfRangeError(target, low, high)
    return round(degrees * 10)


def _is_known(  # noqa: PLR0911 - one return per kind of setting
    target: Register, raw: int
) -> bool:
    """Tell whether the heat pump holds a value this integration understands.

    Any other value may mean that the address is used for something else on
    this model or firmware, so the setting is not written.
    """
    if target in BUS_SUPPLY_LIMITS:
        # Written by other controllers too, never a setting of the heat pump.
        return True
    if target in TEMPERATURE_LIMITS:
        return _setting(target, raw & 0xFFFF) is not None
    if target == CURVE_CORRECTION:
        return _curve_correction(raw) is not None
    if target == OPERATING_MODE:
        return _operating_mode(raw) is not None
    if target == HEAT_PUMP_MODE:
        return _heat_pump_mode(raw) is not None
    if target == HOT_WATER_SETPOINT:
        return _hot_water_setpoint(raw & 0xFFFF) is not None
    if target == BUS_DEMAND:
        return raw in set(Demand)
    return raw in {0, 1}


def round_half_up(value: float) -> int:
    """Round to a whole number, halves up (``round`` rounds halves to even)."""
    return math.floor(value + 0.5)


def broken_curve_rule(
    highest: float, external: float, range_point: float
) -> CurveRule | None:
    """Return the rule a heating curve breaks, ``None`` for a valid curve.

    The curve runs from the highest point at the external outdoor temperature
    down to the range point, where supply and outdoor temperature are equal.
    So the external point must be below the range point, and the highest
    point must not be below it.
    """
    if external >= range_point:
        return CurveRule.EXTERNAL_BELOW_RANGE
    if highest < range_point:
        return CurveRule.HIGHEST_ABOVE_RANGE
    return None


@dataclass(frozen=True, slots=True)
class CurveStart:
    """Where a bus demand for heat started on the heating curve.

    During such a demand the heat pump does not show the target of its own
    curve. It uses about half the outdoor temperature of now and half a slow
    average of the past days. The target at the start gives that slow half,
    and it is kept for as long as the demand runs, so a demand of many days
    can lag behind a change of the weather. In three weeks of data of
    one ecoGEO B4 3-12, at 1 to 12 °C outdoors, the result was usually within
    0.2 degrees of the heat pump after 12 hours.
    """

    supply: float
    """The target of the heat pump at the start."""
    slow: float | None
    """The slow half of the outdoor temperature, ``None`` when unknown."""

    @classmethod
    def of(cls, reading: Reading, supply: float) -> CurveStart:
        """Find ``supply`` on the curve of ``reading``."""
        outdoor, curve = reading.outdoor_temperature, _curve(reading)
        if outdoor is None or curve is None:
            return cls(supply, None)
        highest, external, range_point, correction = curve
        base = supply - correction
        if base >= highest:  # Flat: any temperature up to the external point.
            used = min(outdoor, external)
        elif base <= range_point:
            used = max(outdoor, range_point)
        else:
            share = (base - range_point) / (highest - range_point)
            used = range_point - share * (range_point - external)
        return cls(supply, used - OUTDOOR_SHARE * outdoor)

    def supply_at(self, reading: Reading) -> float:
        """Return the supply for the weather and the curve of ``reading``.

        The supply of the start while one of them is unknown.
        """
        outdoor, curve = reading.outdoor_temperature, _curve(reading)
        if self.slow is None or outdoor is None or curve is None:
            return self.supply
        highest, external, range_point, correction = curve
        used = self.slow + OUTDOOR_SHARE * outdoor
        share = (range_point - used) / (range_point - external)
        share = min(max(share, 0.0), 1.0)
        supply = range_point + share * (highest - range_point) + correction
        low, high = BUS_SUPPLY_LIMITS[BUS_HEATING_SUPPLY]
        return min(max(supply, low), high)


def _curve(reading: Reading) -> tuple[float, float, float, int] | None:
    """Return the points and correction of the curve, ``None`` if unusable."""
    highest, external = reading.curve_highest_point, reading.curve_external_point
    range_point, correction = reading.curve_range_point, reading.curve_correction
    if highest is None or external is None or range_point is None:
        return None
    if correction is None or broken_curve_rule(highest, external, range_point):
        return None
    return highest, external, range_point, correction.degrees


async def async_check_curve(unit: ModbusUnit, target: Register, degrees: float) -> None:
    """Refuse a curve point that turns the heating curve the wrong way round.

    The other points are read fresh, as eModul or the thermostat may have
    changed them since the last poll.
    """
    first = CURVE_POINTS[0].address
    values = await unit.read_holding_registers(first, len(CURVE_POINTS))
    points: dict[Register, float] = {}
    for point in CURVE_POINTS:
        raw = values[point.address - first]
        value = _setting(point, raw)
        if value is None:
            # A point outside its range: the curve cannot be judged.
            raise UnknownSettingError(point, raw)
        points[point] = value
    points[target] = degrees
    highest = points[CURVE_HIGHEST_POINT]
    external = points[CURVE_EXTERNAL_POINT]
    range_point = points[CURVE_RANGE_POINT]
    if (rule := broken_curve_rule(highest, external, range_point)) is not None:
        raise InvalidCurveError(rule, highest, external, range_point)


async def async_write(
    unit: ModbusUnit, target: Register, value: SettingValue
) -> Change | None:
    """Set one setting and check that the heat pump holds it.

    The value is encoded and checked first (see ``encode``). The setting is
    then read, and only written when it differs, so a value set elsewhere a
    moment ago is not written again. Returns the change, or ``None`` when
    nothing was written.

    Raises ``UnknownSettingError`` when the heat pump holds a value outside
    the known range, ``InvalidCurveError`` for a heating curve the wrong way
    round, ``RefusedError`` when the heat pump refuses the value,
    ``NotAppliedError`` if the value does not read back,
    ``UnconfirmedWriteError`` if the answer to the write or the read back is
    lost, and ``ModbusError`` if it does not answer before the write.
    """
    raw = encode(target, value)
    current = await _async_read_one(unit, target)
    # No demand may replace any value, also one another tool wrote.
    ends_demand = target == BUS_DEMAND and raw == Demand.NONE
    if not ends_demand and not _is_known(target, current):
        raise UnknownSettingError(target, current)
    if current == raw:
        return None
    if target in CURVE_POINTS:
        await async_check_curve(unit, target, raw / 10)
    change = Change(target, current, raw)
    try:
        if target.space == "holding":
            await unit.write_register(target.address, raw & 0xFFFF)
        else:
            await unit.write_coil(target.address, bool(raw))
    except (
        IllegalDataAddressError,
        IllegalDataValueError,
        IllegalFunctionError,
    ) as err:
        raise RefusedError(change) from err
    except ModbusError as err:
        # The request may have reached the heat pump before the answer was lost.
        raise UnconfirmedWriteError(change) from err
    if target == BUS_DEMAND:
        await asyncio.sleep(DEMAND_READ_BACK_WAIT)
    try:
        for attempt in range(READ_BACK_ATTEMPTS):
            if attempt:
                await asyncio.sleep(READ_BACK_RETRY)
            if await _async_read_one(unit, target) == raw:
                return change
    except ModbusError as err:
        raise UnconfirmedWriteError(change) from err
    raise NotAppliedError(change)


async def async_probe(unit: ModbusUnit) -> str:
    """Check that an ecoGEO answers and return its firmware version.

    The controller has no marker or serial number to read. Its clock and its
    firmware version sit at fixed addresses, so a device that answers with a
    valid time of day and date and a version is taken to be one.

    Raises ``NotEcoforestError`` for any other answer.
    """
    clock = await unit.read_holding_registers(CLOCK_ADDRESS, 5)
    hour, minute, day, month, year = clock
    valid_clock = (
        hour < 24 and minute < 60 and 1 <= day <= 31 and 1 <= month <= 12 and year < 100
    )
    firmware = await unit.read_holding_registers(FIRMWARE_ADDRESS, 3)
    if not valid_clock or not any(firmware):
        raise NotEcoforestError(f"clock {clock}, firmware {firmware}")
    return _firmware(firmware)


async def async_read_dump(unit: ModbusUnit) -> dict[str, dict[int, int]]:
    """Read a wider range for diagnostics. Only values that are not 0 are kept."""
    holding: dict[int, int] = {}
    for first, last in DUMP_HOLDING_BLOCKS:
        holding.update(await _async_holding(unit, first, last))
    coils = await _async_coils(unit, *DUMP_COIL_BLOCK)
    return {
        "holding": {address: value for address, value in holding.items() if value},
        "coil": {address: 1 for address, value in coils.items() if value},
    }
