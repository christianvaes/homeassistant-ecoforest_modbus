"""Diagnostics: the last poll and a wider register dump, without the address."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from modbus_connection import ModbusError

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant

from .coordinator import EcoforestConfigEntry
from .ecoforest import async_read_dump

TO_REDACT = {CONF_HOST, "sensor"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: EcoforestConfigEntry
) -> dict[str, Any]:
    """Return what the integration knows, redacted.

    The register dump also holds registers without an entity, which helps to
    support other models and firmware versions.
    """
    coordinator = entry.runtime_data
    registers: dict[str, Any]
    try:
        registers = await async_read_dump(coordinator.unit)
    except ModbusError as err:
        registers = {"error": type(err).__name__}
    return {
        # The title can hold an address, so it is left out.
        "entry": {"data": async_redact_data(dict(entry.data), TO_REDACT)},
        "coordinator": {
            "last_update_success": coordinator.last_update_success,
            "update_interval": str(coordinator.update_interval),
            "curve_target_known": coordinator.curve_target_known,
            "curve_target": coordinator.curve_target,
        },
        # Preheating and precooling: where the th-Touch stops and who asked last.
        "extra": {}
        if (control := coordinator.smart_control) is None
        else async_redact_data(control.diagnostics, TO_REDACT),
        # The last settings this integration changed, for an installer.
        "writes": [
            {
                "time": write.time,
                "register": str(write.change.target),
                "old": write.change.old,
                "new": write.change.new,
                "outcome": write.outcome,
            }
            for write in coordinator.writes
        ],
        "reading": {
            **asdict(coordinator.data),
            # Named, as a plain tuple would show as [true, false].
            "layout": coordinator.data.layout._asdict(),
        },
        "registers": registers,
    }
