"""Shared fixtures: a mock heat pump seeded from a captured register dump."""

from __future__ import annotations

from collections.abc import AsyncIterator, Generator
from contextlib import asynccontextmanager
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
from modbus_connection.mock import MockModbusConnection, MockModbusUnit, WriteEvent
import pytest

from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.ecoforest_modbus.const import (
    CONF_UNIT_ID,
    DEFAULT_PORT,
    DEFAULT_UNIT_ID,
    DOMAIN,
    SCAN_INTERVAL,
)
from custom_components.ecoforest_modbus.ecoforest import WRITABLE

FIXTURES = Path(__file__).parent / "fixtures"

HOST = "192.0.2.10"
ENTRY_DATA = {"host": HOST, "port": DEFAULT_PORT, CONF_UNIT_ID: DEFAULT_UNIT_ID}
USER_INPUT = {
    "host": HOST,
    "port": DEFAULT_PORT,
    "advanced": {CONF_UNIT_ID: DEFAULT_UNIT_ID},
}


def signed(value: float) -> int:
    """Encode a value in tenths as the register the heat pump would hold."""
    return round(value * 10) & 0xFFFF


@pytest.fixture
def heat_pump(mock_modbus_connection: MockModbusConnection) -> MockModbusUnit:
    """A mock ecoGEO on Modbus address 17, captured while it was heating."""
    unit = mock_modbus_connection.for_unit(DEFAULT_UNIT_ID)
    capture = json.loads((FIXTURES / "ecogeo_heating.json").read_text())
    unit.load_raw({"holding": capture["holding"], "coil": capture["coil"]})
    return unit


@pytest.fixture(autouse=True)
def mock_shared_connection(
    mock_modbus_connection: MockModbusConnection,
) -> Generator[None]:
    """Hand the integration mock units instead of a real Modbus connection."""

    def get_unit(hass: Any, entry: Any, params: Any, unit_id: int) -> MockModbusUnit:
        return mock_modbus_connection.for_unit(unit_id)

    @asynccontextmanager
    async def get_temporary_unit(
        hass: Any, params: Any, unit_id: int
    ) -> AsyncIterator[MockModbusUnit]:
        yield mock_modbus_connection.for_unit(unit_id)

    with (
        patch("custom_components.ecoforest_modbus.async_get_unit", get_unit),
        patch(
            "custom_components.ecoforest_modbus.config_flow.async_get_temporary_unit",
            get_temporary_unit,
        ),
    ):
        yield


@pytest.fixture(autouse=True)
def writes(mock_modbus_connection: MockModbusConnection) -> Generator[list[WriteEvent]]:
    """Record every write, and fail the test on a write outside ``WRITABLE``."""
    events: list[WriteEvent] = []
    for unit_id in (DEFAULT_UNIT_ID, 20):
        mock_modbus_connection.for_unit(unit_id).on_write(events.append)
    yield events
    outside = [e for e in events if (e.register_type, e.address) not in WRITABLE]
    assert outside == [], f"written outside the allowed settings: {outside}"
    assert all(len(e.values) == 1 for e in events), "only single writes allowed"


@pytest.fixture
def mock_config_entry() -> MockConfigEntry:
    """A config entry for the mock heat pump."""
    return MockConfigEntry(domain=DOMAIN, title="Ecoforest ecoGEO", data=ENTRY_DATA)


@pytest.fixture(autouse=True)
def no_read_back_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    """Read back a second time at once, so no test waits a second."""
    monkeypatch.setattr(
        "custom_components.ecoforest_modbus.ecoforest.READ_BACK_RETRY", 0
    )
    monkeypatch.setattr(
        "custom_components.ecoforest_modbus.ecoforest.DEMAND_READ_BACK_WAIT", 0
    )


async def setup_entry(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Set the integration up for ``entry`` and wait until it is done."""
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def next_poll(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Let the next poll run."""
    freezer.tick(SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


@pytest.fixture
async def loaded_entry(
    hass: HomeAssistant, heat_pump: MockModbusUnit, mock_config_entry: MockConfigEntry
) -> MockConfigEntry:
    """The integration set up against the mock heat pump."""
    await setup_entry(hass, mock_config_entry)
    return mock_config_entry
