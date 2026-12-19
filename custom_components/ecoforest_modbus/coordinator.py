"""Polls the heat pump and hands the values to the entities."""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
from typing import override

from modbus_connection import ModbusError, ModbusUnit

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailedUnreachable,
)
from homeassistant.util import dt as dt_util

from .const import DOMAIN, SCAN_INTERVAL
from .ecoforest import (
    HOT_WATER_SETPOINT,
    REQUEST_TIMEOUT,
    Change,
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
from .settings import remove_entities_that_do_not_apply

_LOGGER = logging.getLogger(__name__)

ATTEMPTS = 2
"""A poll is tried twice: a first request on a new connection can fail once."""

LAYOUT_HOLD = timedelta(minutes=1)
"""How long a layout must hold before the settings follow it.

A short odd reading, for example while the controller starts after a power
cut, changes nothing.
"""

WRITE_HISTORY = 20
"""The last writes kept for the diagnostics."""

type EcoforestConfigEntry = ConfigEntry[EcoforestCoordinator]


@dataclass(frozen=True, slots=True)
class Write:
    """A write this integration sent, for the diagnostics."""

    time: str
    change: Change
    outcome: str
    """``applied``, ``refused``, ``not_applied`` or ``unconfirmed``."""


class EcoforestCoordinator(DataUpdateCoordinator[Reading]):
    """Read the heat pump every 5 seconds.

    The connection belongs to Home Assistant's Modbus integration. It opens on
    the first request and again after it was lost, so nothing is reloaded for
    that. The entry is reloaded when the installer changes how the heat pump
    heats or turns cooling on or off, so only the settings that apply show.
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
        self.writes: deque[Write] = deque(maxlen=WRITE_HISTORY)

    @override
    async def _async_update_data(self) -> Reading:
        error: ModbusError | None = None
        async with self._lock:
            for _ in range(ATTEMPTS):
                try:
                    reading = await async_read(self.unit)
                except ModbusError as err:
                    error = err
                else:
                    self._follow_layout(reading.layout, dt_util.utcnow())
                    return reading
            # A layout must hold without a gap, so start counting again.
            self._seen_layout = None
        raise UpdateFailedUnreachable(
            translation_domain=DOMAIN, translation_key="cannot_connect"
        ) from error

    def _follow_layout(self, layout: Layout, now: datetime) -> None:
        """Make the settings follow a layout once it held for a minute.

        The entities are made for the layout of the first poll. When that
        layout held, settings left in the registry from another layout are
        removed, for example after the installer changed the heat pump while
        Home Assistant was off. A new layout that holds reloads the entry.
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

    async def async_write(self, target: Register, value: SettingValue) -> None:
        """Set one setting, then show the heat pump as it is now.

        All checks happen in the register model. After a write the heat pump
        is read again, so the entities show what it holds.
        """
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
                reading = await async_read(self.unit)
            except ModbusError:
                # The write held. The next poll shows it.
                return
        self.async_set_updated_data(reading)

    async def async_close(self) -> None:
        """Finish a running write and refuse writes that arrive after it.

        Unloading calls this after the entities are gone and before the
        connection closes, so no write runs while it closes.
        """
        async with self._lock:
            self._closing = True

    def _remember(self, change: Change, outcome: str) -> None:
        """Keep a write for the diagnostics."""
        _LOGGER.debug(
            "Wrote %s from %s to %s: %s", change.target, change.old, change.new, outcome
        )
        self.writes.append(Write(dt_util.utcnow().isoformat(), change, outcome))
