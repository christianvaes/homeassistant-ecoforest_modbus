"""Config flow: ask for the gateway and check that an ecoGEO answers."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from pathlib import Path
from typing import Any, override

from modbus_connection import ModbusError
import probatio

from homeassistant.components.modbus import async_get_temporary_unit
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.components.weather import DOMAIN as WEATHER_DOMAIN
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_HOST, CONF_PORT, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import Optional, Required, section
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.field_visibility import ConditionOperator, FieldCondition
from homeassistant.helpers.selector import (
    ConstantSelector,
    ConstantSelectorConfig,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)

from .const import (
    CONF_ALWAYS_COOL_ABOVE,
    CONF_ALWAYS_HEAT_BELOW,
    CONF_BAUDRATE,
    CONF_BYTESIZE,
    CONF_CHEAPEST_HOURS,
    CONF_CONNECTION_TYPE,
    CONF_COOL_ABOVE,
    CONF_DELAY,
    CONF_HEAT_BELOW,
    CONF_INSULATION,
    CONF_MINIMUM_TEMPERATURE,
    CONF_NORMAL_TEMPERATURE,
    CONF_PARITY,
    CONF_PRICE_SENSOR,
    CONF_ROOM_CORRECTION,
    CONF_ROOM_SENSOR,
    CONF_SERIAL_PORT,
    CONF_SMART_CONTROL,
    CONF_STOPBITS,
    CONF_UNIT_ID,
    CONF_WEATHER,
    DEFAULT_PORT,
    DEFAULT_UNIT_ID,
    DOMAIN,
)
from .ecoforest import (
    HOT_WATER_MAX,
    HOT_WATER_MIN,
    REQUEST_TIMEOUT,
    NotEcoforestError,
    async_probe,
    modbus_params,
    serial_modbus_params,
)
from .schedule import Insulation
from .smart_control import async_read_forecast, read_prices

_LOGGER = logging.getLogger(__name__)

TITLE = "Ecoforest ecoGEO"
SECTION_ADVANCED = "advanced"
SECTION_HOT_WATER = "hot_water"
SECTION_HEATING_COOLING = "heating_cooling"
SECTION_OPERATING_MODE = "operating_mode"


def _whole_number(low: int, high: int) -> probatio.All[Any]:
    return probatio.All(
        NumberSelector(
            NumberSelectorConfig(min=low, max=high, mode=NumberSelectorMode.BOX)
        ),
        probatio.Coerce(int),
    )


def _equal(field: str, value: str) -> FieldCondition:
    return {"field": field, "operator": ConditionOperator.EQ, "value": value}


def _not_equal(field: str, value: str) -> FieldCondition:
    return {"field": field, "operator": ConditionOperator.NOT_EQ, "value": value}


ROOM_SENSOR = EntitySelector(
    EntitySelectorConfig(domain="sensor", device_class=SensorDeviceClass.TEMPERATURE)
)

CONNECTION_GATEWAY = "gateway"
CONNECTION_SERIAL = "serial"


def _serial_ports() -> list[str]:
    """List stable serial-device symlinks under /dev/serial/by-id."""
    directory = Path("/dev/serial/by-id")
    if not directory.is_dir():
        return []
    return sorted(str(path) for path in directory.iterdir() if path.is_symlink())


def _serial_port_selector(ports: list[str]) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=ports,
            mode=SelectSelectorMode.DROPDOWN,
            custom_value=True,
        )
    )


def _data_schema(ports: list[str], more: dict[Any, Any]) -> probatio.Schema:
    """Ask for a gateway or serial device, with advanced settings."""
    return probatio.Schema(
        {
            Required(
                CONF_CONNECTION_TYPE,
                default=CONNECTION_GATEWAY,
            ): SelectSelector(
                SelectSelectorConfig(
                    options=[
                        CONNECTION_GATEWAY,
                        CONNECTION_SERIAL,
                    ],
                    mode=SelectSelectorMode.DROPDOWN,
                    translation_key=CONF_CONNECTION_TYPE,
                )
            ),
            Optional(
                CONF_HOST,
                visible=_not_equal(CONF_CONNECTION_TYPE, CONNECTION_SERIAL),
            ): TextSelector(),
            Optional(
                CONF_SERIAL_PORT,
                visible=_equal(CONF_CONNECTION_TYPE, CONNECTION_SERIAL),
            ): _serial_port_selector(ports),
            Required(
                CONF_PORT,
                default=DEFAULT_PORT,
                visible=_not_equal(CONF_CONNECTION_TYPE, CONNECTION_SERIAL),
            ): _whole_number(1, 65535),
            Optional(
                CONF_BAUDRATE,
                default=19200,
                visible=_equal(CONF_CONNECTION_TYPE, CONNECTION_SERIAL),
            ): _whole_number(1200, 1000000),
            Optional(
                CONF_STOPBITS,
                default=2,
                visible=_equal(CONF_CONNECTION_TYPE, CONNECTION_SERIAL),
            ): probatio.All(_whole_number(1, 2), probatio.Coerce(int)),
            Optional(
                CONF_BYTESIZE,
                default=8,
                visible=_equal(CONF_CONNECTION_TYPE, CONNECTION_SERIAL),
            ): probatio.All(_whole_number(7, 8), probatio.Coerce(int)),
            Optional(
                CONF_PARITY,
                default="N",
                visible=_equal(CONF_CONNECTION_TYPE, CONNECTION_SERIAL),
            ): SelectSelector(
                SelectSelectorConfig(
                    options=["N", "E", "O"],
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            Optional(
                CONF_DELAY,
                default=5,
                visible=_equal(CONF_CONNECTION_TYPE, CONNECTION_SERIAL),
            ): probatio.All(
                _whole_number(0, 60),
                probatio.Coerce(float),
            ),
            Required(SECTION_ADVANCED): section(
                probatio.Schema(
                    {
                        probatio.Required(
                            CONF_UNIT_ID, default=DEFAULT_UNIT_ID
                        ): _whole_number(1, 247),
                        **more,
                    }
                ),
                {"collapsed": True},
            ),
        }
    )


def _user_schema(ports: list[str]) -> probatio.Schema:
    return _data_schema(ports, {probatio.Optional(CONF_ROOM_SENSOR): ROOM_SENSOR})


def _reconfigure_schema(ports: list[str]) -> probatio.Schema:
    # A changed address leaves the thermostat alone, that is in the options.
    return _data_schema(ports, {})


def _number(
    low: float,
    high: float,
    step: float = 1,
    unit: str = UnitOfTemperature.CELSIUS,
) -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(
            min=low,
            max=high,
            step=step,
            mode=NumberSelectorMode.BOX,
            unit_of_measurement=unit,
        )
    )


def _filled(key: str) -> FieldCondition:
    return {"field": key, "operator": ConditionOperator.EXISTS}


def _heading(name: str) -> dict[Any, Any]:
    """Show a title with a description, above the fields that belong to it."""
    description = f"{name}_description"
    return {
        # A fixed text without a value, so only its label shows.
        Optional(f"{name}_title"): "",
        # The form shows the translation that is called "value" under this key.
        Optional(description): ConstantSelector(
            ConstantSelectorConfig(value="", translation_key=f"{description}.options")
        ),
    }


def _function(fields: dict[Any, Any]) -> section:
    """Show the settings of a function, closed until the user opens them."""
    return section(probatio.Schema(fields), {"collapsed": True})


# A function appears once its sources are chosen. The sources are not in a section,
# as a condition cannot look inside one.
PRICES = _filled(CONF_PRICE_SENSOR)
WEATHER = _filled(CONF_WEATHER)
ROOM = (CONF_ROOM_SENSOR, CONF_ROOM_CORRECTION)
SOURCES = (CONF_PRICE_SENSOR, CONF_WEATHER)
SMART_SECTIONS = (
    SECTION_HOT_WATER,
    SECTION_HEATING_COOLING,
    SECTION_OPERATING_MODE,
)
# An emptied field with a default goes back to it.
OPTIONS_SCHEMA = probatio.Schema(
    {
        **_heading("thermostat"),
        # No default, so the sensor can be taken away again.
        Optional(CONF_ROOM_SENSOR): ROOM_SENSOR,
        Optional(
            CONF_ROOM_CORRECTION, default=0, visible=_filled(CONF_ROOM_SENSOR)
        ): _number(-5, 5, 0.1),
        **_heading("smart_control"),
        Optional(CONF_PRICE_SENSOR): EntitySelector(
            EntitySelectorConfig(
                domain="sensor", device_class=SensorDeviceClass.MONETARY
            )
        ),
        Optional(CONF_WEATHER): EntitySelector(
            EntitySelectorConfig(domain=WEATHER_DOMAIN)
        ),
        Required(SECTION_HOT_WATER, visible=PRICES): _function(
            {
                Optional(CONF_CHEAPEST_HOURS, default=3): probatio.All(
                    _number(1, 23, unit=UnitOfTime.HOURS), probatio.Coerce(int)
                ),
                Optional(CONF_NORMAL_TEMPERATURE, default=58): _number(
                    HOT_WATER_MIN, HOT_WATER_MAX
                ),
                Optional(CONF_MINIMUM_TEMPERATURE, default=45): _number(
                    HOT_WATER_MIN, HOT_WATER_MAX
                ),
            }
        ),
        Required(SECTION_HEATING_COOLING, visible=[PRICES, WEATHER]): _function(
            {
                Optional(
                    CONF_INSULATION, default=Insulation.NORMAL.value
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[level.value for level in Insulation],
                        mode=SelectSelectorMode.DROPDOWN,
                        translation_key=CONF_INSULATION,
                    )
                ),
                Optional(CONF_ALWAYS_HEAT_BELOW): _number(10, 30, 0.1),
                Optional(CONF_ALWAYS_COOL_ABOVE): _number(10, 35, 0.1),
            }
        ),
        Required(SECTION_OPERATING_MODE, visible=WEATHER): _function(
            {
                Optional(CONF_COOL_ABOVE, default=25): _number(0, 45, 0.5),
                Optional(CONF_HEAT_BELOW, default=13): _number(-20, 30, 0.5),
            }
        ),
    }
)


def _options(user_input: dict[str, Any]) -> dict[str, Any]:
    """Flatten the form, with everything of smart control together."""
    room = {key: user_input[key] for key in ROOM if key in user_input}
    smart = {key: user_input[key] for key in SOURCES if key in user_input}
    for name in SMART_SECTIONS:
        smart |= user_input.get(name, {})
    return {**room, CONF_SMART_CONTROL: smart}


def _options_form_values(options: Mapping[str, Any]) -> dict[str, Any]:
    """Turn stored options back into the values of the form."""
    smart = options.get(CONF_SMART_CONTROL, {})
    return {**options, **smart, **dict.fromkeys(SMART_SECTIONS, smart)}


async def _async_check_sources(
    hass: HomeAssistant, smart: Mapping[str, Any], current: Mapping[str, Any]
) -> str | None:
    """Check that a newly chosen source has the prices or temperatures."""
    prices, weather = smart.get(CONF_PRICE_SENSOR), smart.get(CONF_WEATHER)
    if (
        prices
        and prices != current.get(CONF_PRICE_SENSOR)
        and read_prices(hass, prices) is None
    ):
        return "no_price_list"
    if (
        weather
        and weather != current.get(CONF_WEATHER)
        and not await async_read_forecast(hass, weather)
    ):
        return "no_daily_forecast"
    return None


def _check_functions(smart: Mapping[str, Any], room_sensor: str | None) -> str | None:
    """Return what is wrong with the settings of a function, as an error key."""
    if (
        CONF_NORMAL_TEMPERATURE in smart
        and smart[CONF_MINIMUM_TEMPERATURE] >= smart[CONF_NORMAL_TEMPERATURE]
    ):
        return "minimum_not_lower"
    limits = {CONF_ALWAYS_HEAT_BELOW, CONF_ALWAYS_COOL_ABOVE}
    if not room_sensor and limits & smart.keys():
        return "limit_needs_room_sensor"
    return None


def _missing_address(user_input: dict[str, Any]) -> dict[str, str]:
    """Return an error for the address field of the chosen connection if empty.

    The form cannot require these fields, because only one of them is shown.
    """
    if user_input.get(CONF_CONNECTION_TYPE) == CONNECTION_SERIAL:
        field, error = CONF_SERIAL_PORT, "serial_port_required"
    else:
        field, error = CONF_HOST, "host_required"
    return {} if user_input.get(field, "").strip() else {field: error}


def _entry_data(user_input: dict[str, Any]) -> dict[str, Any]:
    """Flatten the form, which nests the advanced fields in a section."""
    advanced = user_input[SECTION_ADVANCED]
    connection_type = user_input.get(CONF_CONNECTION_TYPE, CONNECTION_GATEWAY)
    if connection_type == CONNECTION_SERIAL:
        return {
            CONF_CONNECTION_TYPE: CONNECTION_SERIAL,
            CONF_SERIAL_PORT: user_input[CONF_SERIAL_PORT].strip(),
            CONF_BAUDRATE: user_input.get(CONF_BAUDRATE, 19200),
            CONF_STOPBITS: user_input.get(CONF_STOPBITS, 2),
            CONF_BYTESIZE: user_input.get(CONF_BYTESIZE, 8),
            CONF_PARITY: user_input.get(CONF_PARITY, "N"),
            CONF_DELAY: user_input.get(CONF_DELAY, 5),
            CONF_UNIT_ID: advanced[CONF_UNIT_ID],
        }
    return {
        CONF_HOST: user_input[CONF_HOST].strip(),
        CONF_PORT: user_input.get(CONF_PORT, advanced.get(CONF_PORT, DEFAULT_PORT)),
        CONF_UNIT_ID: advanced[CONF_UNIT_ID],
    }


def _form_values(data: dict[str, Any]) -> dict[str, Any]:
    """Turn stored entry data back into the values of the form."""
    if data.get(CONF_CONNECTION_TYPE) == CONNECTION_SERIAL or CONF_SERIAL_PORT in data:
        return {
            CONF_CONNECTION_TYPE: CONNECTION_SERIAL,
            CONF_SERIAL_PORT: data[CONF_SERIAL_PORT],
            CONF_BAUDRATE: data.get(CONF_BAUDRATE, 19200),
            CONF_STOPBITS: data.get(CONF_STOPBITS, 2),
            CONF_BYTESIZE: data.get(CONF_BYTESIZE, 8),
            CONF_PARITY: data.get(CONF_PARITY, "N"),
            CONF_DELAY: data.get(CONF_DELAY, 5),
            SECTION_ADVANCED: {
                CONF_UNIT_ID: data[CONF_UNIT_ID],
            },
        }
    return {
        CONF_CONNECTION_TYPE: CONNECTION_GATEWAY,
        CONF_HOST: data[CONF_HOST],
        CONF_PORT: data[CONF_PORT],
        SECTION_ADVANCED: {
            CONF_UNIT_ID: data[CONF_UNIT_ID],
        },
    }


async def _async_check(hass: HomeAssistant, data: dict[str, Any]) -> str | None:
    """Ask the heat pump who it is, and return an error key or ``None`` if fine."""
    serial_port = data.get(CONF_SERIAL_PORT)
    params = (
        serial_modbus_params(
            serial_port,
            data.get(CONF_BAUDRATE, 19200),
            data.get(CONF_BYTESIZE, 8),
            data.get(CONF_PARITY, "N"),
            data.get(CONF_STOPBITS, 2),
        )
        if serial_port
        else modbus_params(data[CONF_HOST], data[CONF_PORT])
    )
    try:
        async with async_get_temporary_unit(hass, params, data[CONF_UNIT_ID]) as unit:
            unit.require_timeout(REQUEST_TIMEOUT)
            if serial_port:
                unit.require_connect_delay(data.get(CONF_DELAY, 5))
            await async_probe(unit)
    except NotEcoforestError:
        return "not_ecoforest"
    except ModbusError as err:
        _LOGGER.debug("No answer from the heat pump: %s", type(err).__name__)
        return "cannot_connect"
    except HomeAssistantError:
        # Another integration uses this gateway with other link settings.
        return "link_in_use"
    except Exception:
        _LOGGER.exception("Unexpected error while checking the heat pump")
        return "unknown"
    return None


class EcoforestConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add a heat pump, or point an existing one at a new address."""

    VERSION = 1

    @staticmethod
    @callback
    @override
    def async_get_options_flow(config_entry: ConfigEntry) -> EcoforestOptionsFlow:
        """Set up the thermostat and smart control."""
        return EcoforestOptionsFlow()

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the address of the gateway."""
        errors = _missing_address(user_input) if user_input is not None else {}
        if user_input is not None and not errors:
            data = _entry_data(user_input)
            self._async_abort_entries_match(data)
            if (error := await _async_check(self.hass, data)) is None:
                sensor = user_input[SECTION_ADVANCED].get(CONF_ROOM_SENSOR)
                options = {CONF_ROOM_SENSOR: sensor} if sensor else {}
                return self.async_create_entry(title=TITLE, data=data, options=options)
            errors["base"] = error
        # Look again every time, an adapter can be plugged in at any moment.
        ports = await self.hass.async_add_executor_job(_serial_ports)
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                _user_schema(ports), user_input
            ),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the address, for example after the gateway got a new one."""
        entry = self._get_reconfigure_entry()
        errors = _missing_address(user_input) if user_input is not None else {}
        if user_input is not None and not errors:
            data = _entry_data(user_input)
            self._async_abort_entries_match(data)
            if (error := await _async_check(self.hass, data)) is None:
                # Replace the data, so nothing of another connection type stays.
                return self.async_update_reload_and_abort(entry, data=data)
            errors["base"] = error
        ports = await self.hass.async_add_executor_job(_serial_ports)
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                _reconfigure_schema(ports), user_input or _form_values(dict(entry.data))
            ),
            errors=errors,
        )


class EcoforestOptionsFlow(OptionsFlowWithReload):
    """Set up the thermostat and smart control on one screen."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the sources and the settings of the functions they allow."""
        current = self.config_entry.options
        errors: dict[str, str] = {}
        if user_input is not None:
            options = _options(user_input)
            smart = options[CONF_SMART_CONTROL]
            error = _check_functions(
                smart, options.get(CONF_ROOM_SENSOR)
            ) or await _async_check_sources(
                self.hass, smart, current.get(CONF_SMART_CONTROL, {})
            )
            if error is None:
                return self.async_create_entry(data=options)
            errors["base"] = error
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                OPTIONS_SCHEMA,
                user_input or _options_form_values(current),
            ),
            errors=errors,
        )
