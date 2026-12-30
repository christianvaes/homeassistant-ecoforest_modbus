"""Polls the heat pump and hands the values to the entities."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
import logging
from typing import TYPE_CHECKING, override

from modbus_connection import ModbusError, ModbusUnit

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailedUnreachable,
)
from homeassistant.util import dt as dt_util

from .const import DATA_DEMAND_WRITTEN, DOMAIN, SCAN_INTERVAL
from .ecoforest import (
    BUS_DEMAND,
    HOT_WATER_SETPOINT,
    REQUEST_TIMEOUT,
    Change,
    Demand,
    InvalidCurveError,
    Layout,
    NotAppliedError,
    OutOfRangeError,
    Reading,
    RefusedError,
    Register,
    SettingValue,
    UnconfirmedWriteError,
    UnknownSettingError,
    async_read,
    async_write as async_write_setting,
)
from .settings import remove_entities_that_do_not_apply, unique_id

if TYPE_CHECKING:
    from .smart_control import SmartControl

_LOGGER = logging.getLogger(__name__)

ATTEMPTS = 2
"""A poll is tried twice: a first request on a new connection can fail once."""

LAYOUT_HOLD = timedelta(minutes=1)
"""How long a layout must hold before the settings follow it.

So a short odd reading, for example after a power cut, changes nothing.
"""

WRITE_HISTORY = 20
"""The last writes kept for the diagnostics."""

CURVE_TARGET_SETTLE = timedelta(seconds=90)
"""How long after a bus demand for heat the target is the curve's again.

During the demand the heat pump shows the supply of that demand instead. In a
test its own target was back within 66 seconds.
"""

type EcoforestConfigEntry = ConfigEntry[EcoforestCoordinator]


@dataclass(frozen=True, slots=True)
class Write:
    """A write this integration sent, for the diagnostics."""

    time: str
    change: Change
    outcome: str
    """``applied``, ``refused``, ``not_applied`` or ``unconfirmed``."""


class BusOutcome(StrEnum):
    """How a list of bus writes ended."""

    NOTHING = "nothing"
    """Nothing to write."""
    CONFIRMED = "confirmed"
    """The heat pump holds the demand: written, or it held it already."""
    REFUSED = "refused"
    """The heat pump did not take the demand. BMS remote control is off."""
    FAILED = "failed"
    """The demand was not written or not confirmed."""
    SUPPLY_FAILED = "supply_failed"
    """A supply temperature failed, so the demand was not written."""


@dataclass(frozen=True, slots=True)
class BusResult:
    """The outcome of a list of bus writes."""

    outcome: BusOutcome
    error: Exception | None = None


type BusPlan = Callable[[Reading], Sequence[tuple[Register, SettingValue]]]
"""Gives the bus writes for the latest reading, demand last."""


class EcoforestCoordinator(DataUpdateCoordinator[Reading]):
    """Read the heat pump every 5 seconds.

    Home Assistant's Modbus integration owns the connection and opens it again
    after it was lost. The entry is only reloaded when the heat pump is set up
    differently, so only the settings that apply show.
    """

    config_entry: EcoforestConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: EcoforestConfigEntry, unit: ModbusUnit
    ) -> None:
        """Poll ``unit``, the heat pump behind the gateway."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=entry.title,
            update_interval=SCAN_INTERVAL,
            # Entities are only written when a value changed.
            always_update=False,
        )
        self.unit = unit
        unit.require_timeout(REQUEST_TIMEOUT)
        # Polls and writes never overlap, so a poll cannot show the old value
        # again right after a write, and two writes run one by one.
        self._lock = asyncio.Lock()
        self._shown_layout: Layout | None = None
        self._seen_layout: Layout | None = None
        self._seen_since = dt_util.utcnow()
        self._settled_layout: Layout | None = None
        self._closing = False
        self.smart_control: SmartControl | None = None
        """Set when a function of smart control is filled in."""
        self.writes: deque[Write] = deque(maxlen=WRITE_HISTORY)
        # Counts as a bus demand for heat, as one may run from before the start.
        self._heat_demand_seen = dt_util.utcnow()
        self.curve_target_known = False
        """True once ``curve_target`` is the heat pump's own target."""
        self.curve_target: float | None = None
        """The target supply as last read without a bus demand for heat."""

    @override
    async def _async_update_data(self) -> Reading:
        error: ModbusError | None = None
        async with self._lock:
            for _ in range(ATTEMPTS):
                try:
                    reading = await self._async_read()
                except ModbusError as err:
                    error = err
                else:
                    now = dt_util.utcnow()
                    self._follow_layout(reading.layout, now)
                    self._follow_curve_target(reading, now)
                    return reading
            # A layout must hold without a gap, so start counting again.
            self._seen_layout = None
        raise UpdateFailedUnreachable(
            translation_domain=DOMAIN, translation_key="cannot_connect"
        ) from error

    async def _async_read(self) -> Reading:
        """Read the heat pump.

        With cooling off it may say that it cannot cool. A cooling switch that
        was there before tells that it can, and must stay to turn it on again.
        """
        reading = await async_read(self.unit)
        if reading.cooling_enabled or reading.layout.can_cool:
            return reading
        cooling = unique_id(self.config_entry.entry_id, "cooling")
        if not er.async_get(self.hass).async_get_entity_id(
            Platform.SWITCH, DOMAIN, cooling
        ):
            return reading
        return replace(reading, layout=reading.layout._replace(can_cool=True))

    def _follow_layout(self, layout: Layout, now: datetime) -> None:
        """Make the settings follow a layout once it held for a minute.

        Removes the entities that do not apply, also those left from before Home
        Assistant started. A layout other than the shown one reloads the entry.
        """
        if self._shown_layout is None:
            self._shown_layout = layout
        if layout != self._seen_layout:
            self._seen_layout = layout
            self._seen_since = now
        if now - self._seen_since < LAYOUT_HOLD or layout == self._settled_layout:
            return
        self._settled_layout = layout
        remove_entities_that_do_not_apply(self.hass, self.config_entry.entry_id, layout)
        if layout != self._shown_layout:
            _LOGGER.debug("Layout changed to %s, updating the entities", layout)
            self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)

    def _follow_curve_target(self, reading: Reading, now: datetime) -> None:
        """Keep the target supply of the heating curve, from outside a demand.

        See ``CURVE_TARGET_SETTLE``.
        """
        if reading.bus_demand == Demand.HEAT:
            self._heat_demand_seen = now
            self.curve_target_known = False
            self.curve_target = None
        elif now - self._heat_demand_seen >= CURVE_TARGET_SETTLE:
            self.curve_target_known = True
            self.curve_target = reading.target_supply_temperature

    async def async_write(self, target: Register, value: SettingValue) -> None:
        """Set one setting, then read the heat pump again to show what it holds."""
        async with self._lock:
            if self._closing:
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="closing"
                )
            try:
                change = await async_write_setting(self.unit, target, value)
            except OutOfRangeError as err:
                hot_water = err.target == HOT_WATER_SETPOINT
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key=(
                        "hot_water_out_of_range"
                        if hot_water
                        else "setting_out_of_range"
                    ),
                    translation_placeholders={
                        "min": f"{err.low:.{0 if hot_water else 1}f}",
                        "max": f"{err.high:.{0 if hot_water else 1}f}",
                    },
                ) from err
            except UnknownSettingError as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key=(
                        "setting_unknown"
                        if err.target == target
                        else "curve_point_unknown"
                    ),
                ) from err
            except InvalidCurveError as err:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key=err.rule.value,
                    translation_placeholders={
                        "highest": f"{err.highest:.1f}",
                        "external": f"{err.external:.1f}",
                        "range": f"{err.range_point:.1f}",
                    },
                ) from err
            except NotAppliedError as err:
                self._remember(err.change, "not_applied")
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="not_applied"
                ) from err
            except RefusedError as err:
                self._remember(err.change, "refused")
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="write_refused"
                ) from err
            except UnconfirmedWriteError as err:
                self._remember(err.change, "unconfirmed")
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="write_unconfirmed"
                ) from err
            except ModbusError as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="write_failed"
                ) from err
            if change is not None:
                self._remember(change, "applied")
            try:
                reading = await self._async_read()
            except ModbusError:
                # The write held. The next poll shows it.
                return
            self._follow_curve_target(reading, dt_util.utcnow())
        self.async_set_updated_data(reading)

    async def async_write_bus(self, plan: BusPlan) -> BusResult:
        """Write a bus demand and its supply temperature, in one go.

        ``plan`` runs under the lock, so an older decision never lands after a
        newer one. A supply that does not read back does not stop the demand: the
        th-Touch may have written it too. Any other failed supply does.
        """
        async with self._lock:
            writes = plan(self.data)
            if not writes:
                return BusResult(BusOutcome.NOTHING)
            result, wrote = await self._async_write_list(writes)
            if not wrote:
                return result
            try:
                reading = await self._async_read()
            except ModbusError:
                # The next poll shows what the heat pump holds.
                return result
            self._follow_curve_target(reading, dt_util.utcnow())
        self.async_set_updated_data(reading)
        return result

    async def async_end_demand(self) -> None:
        """Set the demand to 0. The heat pump would keep it forever."""
        for _ in range(ATTEMPTS):
            result = await self.async_write_bus(
                lambda reading: [(BUS_DEMAND, Demand.NONE)]
            )
            if result.outcome is BusOutcome.CONFIRMED:
                self.set_demand_written(False)
                return
        _LOGGER.warning(
            "Could not set the demand of the heat pump back to 0: %s", result.error
        )

    def set_demand_written(self, written: bool) -> None:
        """Remember whether a demand may be left behind."""
        data = self.config_entry.data
        if data.get(DATA_DEMAND_WRITTEN, False) != written:
            self.hass.config_entries.async_update_entry(
                self.config_entry, data={**data, DATA_DEMAND_WRITTEN: written}
            )

    async def _async_write_list(
        self, writes: Sequence[tuple[Register, SettingValue]]
    ) -> tuple[BusResult, bool]:
        """Write in order. Return the result and whether anything was sent."""
        wrote = False
        result = BusResult(BusOutcome.NOTHING)
        for target, value in writes:
            demand = target == BUS_DEMAND
            failed = BusOutcome.FAILED if demand else BusOutcome.SUPPLY_FAILED
            try:
                change = await async_write_setting(self.unit, target, value)
            except NotAppliedError as err:
                self._remember(err.change, "not_applied")
                wrote = True
                if demand:
                    return BusResult(BusOutcome.REFUSED, error=err), wrote
                _LOGGER.debug("%s did not read back, going on", target)
                continue
            except RefusedError as err:
                self._remember(err.change, "refused")
                outcome = BusOutcome.REFUSED if demand else failed
                return BusResult(outcome, error=err), wrote
            except UnconfirmedWriteError as err:
                self._remember(err.change, "unconfirmed")
                return BusResult(failed, error=err), True
            except (ModbusError, UnknownSettingError, OutOfRangeError) as err:
                return BusResult(failed, error=err), wrote
            if change is not None:
                self._remember(change, "applied")
                wrote = True
            if demand:
                result = BusResult(BusOutcome.CONFIRMED)
        return result, wrote

    async def async_close(self) -> None:
        """Finish a running write and refuse writes that arrive after it.

        Called before the connection closes.
        """
        async with self._lock:
            self._closing = True

    def _remember(self, change: Change, outcome: str) -> None:
        """Keep a write for the diagnostics."""
        _LOGGER.debug(
            "Wrote %s from %s to %s: %s", change.target, change.old, change.new, outcome
        )
        self.writes.append(Write(dt_util.utcnow().isoformat(), change, outcome))
