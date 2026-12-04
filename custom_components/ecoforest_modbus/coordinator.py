"""Polls the heat pump and hands the values to the entities."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import logging
from typing import override

from modbus_connection import ModbusError, ModbusUnit

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailedUnreachable,
)

from .const import DOMAIN, SCAN_INTERVAL
from .ecoforest import (
    REQUEST_TIMEOUT,
    NotAppliedError,
    Reading,
    Space,
    async_read,
    async_write,
)

_LOGGER = logging.getLogger(__name__)

ATTEMPTS = 2
"""A poll is tried twice: a first request on a new connection can fail once."""

type EcoforestConfigEntry = ConfigEntry[EcoforestCoordinator]


class EcoforestCoordinator(DataUpdateCoordinator[Reading]):
    """Read the heat pump every 5 seconds.

    The connection belongs to Home Assistant's Modbus integration. It opens on
    the first request and again after it was lost, so nothing is reloaded here.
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
        # A poll and a write never overlap, so a poll cannot show the old
        # value again right after a write, and two writes run one by one.
        self._lock = asyncio.Lock()

    @override
    async def _async_update_data(self) -> Reading:
        error: ModbusError | None = None
        async with self._lock:
            for _ in range(ATTEMPTS):
                try:
                    return await async_read(self.unit)
                except ModbusError as err:
                    error = err
        raise UpdateFailedUnreachable(
            translation_domain=DOMAIN, translation_key="cannot_connect"
        ) from error

    async def async_write(
        self,
        target: tuple[Space, int],
        value: int,
        show: Callable[[Reading], Reading],
    ) -> None:
        """Write one setting, then show it at once.

        ``show`` puts the new value into the last reading. The next poll reads
        everything again from the heat pump.
        """
        async with self._lock:
            try:
                await async_write(self.unit, target, value)
            except NotAppliedError as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="not_applied"
                ) from err
            except ModbusError as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="write_failed"
                ) from err
            self.async_set_updated_data(show(self.data))
