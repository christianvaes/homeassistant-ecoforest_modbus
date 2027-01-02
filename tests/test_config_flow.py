"""The config flow: adding a heat pump and changing its address."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from unittest.mock import patch

from modbus_connection import ModbusTimeoutError
from modbus_connection.mock import MockModbusUnit
import pytest

from homeassistant.config_entries import SOURCE_USER, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.data_entry_flow import FlowResultType, section
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ecoforest_modbus.const import (
    CONF_BAUDRATE,
    CONF_BYTESIZE,
    CONF_CONNECTION_TYPE,
    CONF_DELAY,
    CONF_PARITY,
    CONF_ROOM_CORRECTION,
    CONF_ROOM_SENSOR,
    CONF_SERIAL_PORT,
    CONF_STOPBITS,
    CONF_UNIT_ID,
    DEFAULT_UNIT_ID,
    DOMAIN,
)

from .conftest import ENTRY_DATA, HOST, USER_INPUT

TEMPORARY_UNIT = (
    "custom_components.ecoforest_modbus.config_flow.async_get_temporary_unit"
)
NEW_INPUT = {"host": "192.0.2.20", "port": 4196, "advanced": {CONF_UNIT_ID: 20}}
NEW_DATA = {"host": "192.0.2.20", "port": 4196, CONF_UNIT_ID: 20}
SERIAL_PORTS = "custom_components.ecoforest_modbus.config_flow._serial_ports"
SERIAL_INPUT = {
    CONF_CONNECTION_TYPE: "serial",
    CONF_SERIAL_PORT: "/dev/serial/by-id/test-adapter",
    "advanced": {CONF_UNIT_ID: DEFAULT_UNIT_ID},
}


@asynccontextmanager
async def _link_in_use(hass: Any, params: Any, unit_id: int) -> AsyncIterator[None]:
    raise HomeAssistantError("in use")
    yield


async def _start(hass: HomeAssistant) -> str:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {}
    return str(result["flow_id"])


async def test_connection_fields_have_visibility_conditions(
    hass: HomeAssistant,
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    fields = {
        str(key): (key, value) for key, value in result["data_schema"].schema.items()
    }

    assert fields[CONF_HOST][0].visible["value"] == "serial"
    assert fields[CONF_HOST][0].visible["operator"] == "not_eq"
    assert fields[CONF_SERIAL_PORT][0].visible["value"] == "serial"

    assert fields[CONF_PORT][0].visible["value"] == "serial"
    assert fields[CONF_PORT][0].visible["operator"] == "not_eq"
    assert fields[CONF_BAUDRATE][0].visible["value"] == "serial"
    assert fields[CONF_DELAY][0].visible["value"] == "serial"


async def test_user_adds_a_heat_pump(
    hass: HomeAssistant, heat_pump: MockModbusUnit
) -> None:
    flow_id = await _start(hass)

    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Ecoforest ecoGEO"
    assert result["data"] == ENTRY_DATA
    assert result["options"] == {}
    assert result["result"].unique_id is None


async def test_user_can_add_a_serial_heat_pump(
    hass: HomeAssistant, heat_pump: MockModbusUnit
) -> None:
    flow_id = await _start(hass)
    serial_input = {
        CONF_CONNECTION_TYPE: "serial",
        CONF_SERIAL_PORT: "/dev/serial/by-id/test-adapter",
        CONF_BAUDRATE: 19200,
        CONF_STOPBITS: 2,
        CONF_BYTESIZE: 8,
        CONF_PARITY: "N",
        CONF_DELAY: 5,
        "advanced": {
            CONF_UNIT_ID: DEFAULT_UNIT_ID,
        },
    }

    result = await hass.config_entries.flow.async_configure(flow_id, serial_input)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {
        CONF_CONNECTION_TYPE: "serial",
        CONF_SERIAL_PORT: "/dev/serial/by-id/test-adapter",
        CONF_BAUDRATE: 19200,
        CONF_STOPBITS: 2,
        CONF_BYTESIZE: 8,
        CONF_PARITY: "N",
        CONF_DELAY: 5,
        CONF_UNIT_ID: DEFAULT_UNIT_ID,
    }


async def test_a_room_sensor_at_setup_gives_a_thermostat_that_is_off(
    hass: HomeAssistant, heat_pump: MockModbusUnit
) -> None:
    flow_id = await _start(hass)
    advanced = {**USER_INPUT["advanced"], CONF_ROOM_SENSOR: "sensor.room"}

    result = await hass.config_entries.flow.async_configure(
        flow_id, {**USER_INPUT, "advanced": advanced}
    )
    await hass.async_block_till_done()

    assert result["data"] == ENTRY_DATA
    assert result["options"] == {CONF_ROOM_SENSOR: "sensor.room"}
    assert hass.states.get("climate.ecoforest_ecogeo_thermostat").state == "off"


async def test_spaces_around_the_address_are_dropped(
    hass: HomeAssistant, heat_pump: MockModbusUnit
) -> None:
    flow_id = await _start(hass)

    result = await hass.config_entries.flow.async_configure(
        flow_id, {**USER_INPUT, "host": f" {HOST} "}
    )

    assert result["data"]["host"] == HOST


async def test_no_answer_can_be_corrected(
    hass: HomeAssistant, heat_pump: MockModbusUnit
) -> None:
    flow_id = await _start(hass)
    heat_pump.fail_requests(ModbusTimeoutError())

    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}

    heat_pump.fail_requests(None)
    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_another_device_is_refused(
    hass: HomeAssistant, heat_pump: MockModbusUnit
) -> None:
    flow_id = await _start(hass)
    month = heat_pump.holding[5096]
    heat_pump.holding[5096] = 0

    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "not_ecoforest"}

    heat_pump.holding[5096] = month
    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_a_gateway_in_use_with_other_settings_is_reported(
    hass: HomeAssistant, heat_pump: MockModbusUnit
) -> None:
    flow_id = await _start(hass)

    with patch(TEMPORARY_UNIT, _link_in_use):
        result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "link_in_use"}

    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_an_unexpected_error_is_reported(
    hass: HomeAssistant, heat_pump: MockModbusUnit
) -> None:
    flow_id = await _start(hass)
    heat_pump.fail_requests(RuntimeError("boom"))

    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "unknown"}

    heat_pump.fail_requests(None)
    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_the_same_heat_pump_is_not_added_twice(
    hass: HomeAssistant, heat_pump: MockModbusUnit, mock_config_entry: MockConfigEntry
) -> None:
    mock_config_entry.add_to_hass(hass)
    flow_id = await _start(hass)

    result = await hass.config_entries.flow.async_configure(flow_id, USER_INPUT)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reconfigure_moves_to_a_new_address(
    hass: HomeAssistant,
    mock_modbus_connection: Any,
    loaded_entry: MockConfigEntry,
) -> None:
    moved = mock_modbus_connection.for_unit(20)
    moved.load_raw(
        {
            "holding": dict(mock_modbus_connection.for_unit(17).holding),
            "coil": dict(mock_modbus_connection.for_unit(17).coil),
        }
    )
    result = await loaded_entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], NEW_INPUT
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert loaded_entry.data == NEW_DATA


async def test_reconfigure_with_the_same_address_is_fine(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    result = await loaded_entry.start_reconfigure_flow(hass)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert loaded_entry.data == ENTRY_DATA


@pytest.mark.parametrize(
    ("error", "expected"),
    [(ModbusTimeoutError(), "cannot_connect"), (RuntimeError("boom"), "unknown")],
)
async def test_reconfigure_keeps_the_entry_when_the_new_address_fails(
    hass: HomeAssistant,
    mock_modbus_connection: Any,
    loaded_entry: MockConfigEntry,
    error: Exception,
    expected: str,
) -> None:
    mock_modbus_connection.for_unit(20).fail_requests(error)
    result = await loaded_entry.start_reconfigure_flow(hass)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], NEW_INPUT
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": expected}
    assert loaded_entry.data == ENTRY_DATA

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"


async def test_reconfigure_refuses_the_address_of_another_entry(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    MockConfigEntry(domain=DOMAIN, title="Other", data=NEW_DATA).add_to_hass(hass)
    result = await loaded_entry.start_reconfigure_flow(hass)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], NEW_INPUT
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert loaded_entry.data == ENTRY_DATA


async def test_reconfigure_from_serial_to_gateway_and_back(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    result = await loaded_entry.start_reconfigure_flow(hass)
    await hass.config_entries.flow.async_configure(result["flow_id"], SERIAL_INPUT)
    await hass.async_block_till_done()
    assert loaded_entry.data[CONF_SERIAL_PORT] == SERIAL_INPUT[CONF_SERIAL_PORT]
    assert CONF_HOST not in loaded_entry.data

    result = await loaded_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_CONNECTION_TYPE: "gateway", **USER_INPUT}
    )
    await hass.async_block_till_done()

    assert result["reason"] == "reconfigure_successful"
    assert loaded_entry.data == ENTRY_DATA


async def test_a_serial_adapter_plugged_in_later_is_listed(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    for ports in ([], ["/dev/serial/by-id/new-adapter"]):
        with patch(SERIAL_PORTS, return_value=ports):
            user = await hass.config_entries.flow.async_init(
                DOMAIN, context={"source": SOURCE_USER}
            )
            reconfigure = await loaded_entry.start_reconfigure_flow(hass)
        for result in (user, reconfigure):
            selector = result["data_schema"].schema[CONF_SERIAL_PORT]
            assert selector.config["options"] == ports


@pytest.mark.parametrize("blank", [None, "  "])
@pytest.mark.parametrize(
    ("good_input", "field", "error"),
    [
        (USER_INPUT, CONF_HOST, "host_required"),
        (SERIAL_INPUT, CONF_SERIAL_PORT, "serial_port_required"),
    ],
)
@pytest.mark.parametrize("reconfigure", [False, True])
async def test_an_empty_address_can_be_corrected(
    hass: HomeAssistant,
    *,
    heat_pump: MockModbusUnit,
    mock_config_entry: MockConfigEntry,
    good_input: dict[str, Any],
    field: str,
    error: str,
    blank: str | None,
    reconfigure: bool,
) -> None:
    if reconfigure:
        mock_config_entry.add_to_hass(hass)
        flow_id = (await mock_config_entry.start_reconfigure_flow(hass))["flow_id"]
    else:
        flow_id = await _start(hass)
    empty = {key: value for key, value in good_input.items() if key != field}
    if blank is not None:
        empty[field] = blank

    result = await hass.config_entries.flow.async_configure(flow_id, empty)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {field: error}

    result = await hass.config_entries.flow.async_configure(flow_id, good_input)
    await hass.async_block_till_done()
    assert result["type"] is (
        FlowResultType.ABORT if reconfigure else FlowResultType.CREATE_ENTRY
    )


ROOM = {CONF_ROOM_SENSOR: "sensor.room", CONF_ROOM_CORRECTION: -1.4}
SMART: dict[str, Any] = {
    "price_sensor": "sensor.prices",
    "weather": "weather.home",
    "hot_water": {
        "cheapest_hours": 4,
        "normal_temperature": 55,
        "minimum_temperature": 40,
    },
    "heating_cooling": {"insulation": "good", "always_heat_below": 19.5},
    "operating_mode": {"cool_above": 24, "heat_below": 12},
}
SOURCES = {key: SMART[key] for key in ("price_sensor", "weather")}
STORED = {
    **SOURCES,
    **SMART["hot_water"],
    **SMART["heating_cooling"],
    **SMART["operating_mode"],
}


@pytest.fixture
def sources(hass: HomeAssistant) -> None:
    """A price sensor and a weather source."""

    async def get_forecasts(call: ServiceCall) -> ServiceResponse:
        day = {"datetime": "2026-12-29T12:00:00+01:00", "temperature": 8, "templow": 2}
        if call.data["entity_id"] != ["weather.home"]:
            del day["templow"]
        return {call.data["entity_id"][0]: {"forecast": [day]}}

    hass.services.async_register(
        "weather",
        "get_forecasts",
        get_forecasts,
        schema=cv.make_entity_service_schema({"type": str}),
        supports_response=SupportsResponse.ONLY,
    )
    prices = {"raw_today": [], "raw_tomorrow": []}
    hass.states.async_set("sensor.prices", "0.2", prices)
    hass.states.async_set("sensor.other", "0.2")
    hass.states.async_set("sensor.room", "20.0", {"unit_of_measurement": "°C"})


async def _submit(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    thermostat: dict[str, Any],
    smart: dict[str, Any],
) -> ConfigFlowResult:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {**thermostat, **smart},
    )
    await hass.async_block_till_done()
    return result


def _filled_in(fields: Any) -> dict[str, Any]:
    """Return the values that are filled in on the form, also in its sections."""
    return {
        str(key): _filled_in(value.schema)
        if isinstance(value, section)
        else key.description["suggested_value"]
        for key, value in fields.schema.items()
        if isinstance(value, section) or key.description
    }


async def test_options_choose_and_remove_a_room_sensor(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    hass.states.async_set("sensor.room", "20.0", {"unit_of_measurement": "°C"})
    assert hass.states.get("climate.ecoforest_ecogeo_thermostat") is None

    result = await _submit(hass, loaded_entry, ROOM, {})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert loaded_entry.options == {**ROOM, "smart_control": {}}
    assert hass.states.get("climate.ecoforest_ecogeo_thermostat") is not None

    await _submit(hass, loaded_entry, {}, {})

    assert CONF_ROOM_SENSOR not in loaded_entry.options
    assert hass.states.get("climate.ecoforest_ecogeo_thermostat") is None


@pytest.mark.usefixtures("sources")
async def test_options_show_what_is_stored(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    result = await _submit(hass, loaded_entry, ROOM, SMART)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert loaded_entry.options == {**ROOM, "smart_control": STORED}

    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    assert _filled_in(result["data_schema"]) == {**ROOM, **SMART}


@pytest.mark.usefixtures("sources")
@pytest.mark.parametrize(
    ("source", "function"),
    [("price_sensor", "hot_water"), ("weather", "operating_mode")],
)
async def test_clearing_a_source_removes_its_functions(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, source: str, function: str
) -> None:
    await _submit(hass, loaded_entry, ROOM, SMART)
    smart = {key: SMART[key] for key in SMART if key == source or key not in SOURCES}

    await _submit(hass, loaded_entry, ROOM, smart)

    assert loaded_entry.options["smart_control"] == {
        source: SMART[source],
        **SMART[function],
    }


@pytest.mark.usefixtures("sources")
async def test_a_source_that_is_away_does_not_block_other_changes(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    await _submit(hass, loaded_entry, ROOM, SMART)
    hass.states.async_remove("sensor.prices")
    hass.services.async_remove("weather", "get_forecasts")

    room = {**ROOM, CONF_ROOM_CORRECTION: 0.5}
    result = await _submit(hass, loaded_entry, room, SMART)

    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.usefixtures("sources")
@pytest.mark.parametrize(
    ("room", "change", "error"),
    [
        (
            ROOM,
            {"hot_water": {**SMART["hot_water"], "minimum_temperature": 55}},
            "minimum_not_lower",
        ),
        ({}, {}, "limit_needs_room_sensor"),
        (ROOM, {"price_sensor": "sensor.other"}, "no_price_list"),
        (ROOM, {"weather": "weather.no_low"}, "no_daily_forecast"),
    ],
)
async def test_options_tell_what_is_wrong(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    room: dict[str, Any],
    change: dict[str, Any],
    error: str,
) -> None:
    result = await _submit(hass, loaded_entry, room, {**SMART, **change})

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}
    assert loaded_entry.options == {}
    assert _filled_in(result["data_schema"]) == {**room, **SMART, **change}


@pytest.mark.usefixtures("sources")
async def test_options_can_be_cleared_all_at_once(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    await _submit(hass, loaded_entry, ROOM, SMART)

    cleared = {key: SMART[key] for key in SMART if key not in SOURCES}
    result = await _submit(hass, loaded_entry, {}, cleared)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert loaded_entry.options == {"smart_control": {}}
