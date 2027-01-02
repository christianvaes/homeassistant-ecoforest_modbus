"""Config flow: ask for the gateway and check that an ecoGEO answers."""

from __future__ import annotations

from collections.abc import Mapping
import logging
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
    BooleanSelector,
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
    CONF_CHEAPEST_HOURS,
    CONF_COOL_ABOVE,
    CONF_HEAT_BELOW,
    CONF_INSULATION,
    CONF_MINIMUM_TEMPERATURE,
    CONF_NORMAL_TEMPERATURE,
    CONF_PRECOOLING,
    CONF_PREHEATING,
    CONF_PRICE_SENSOR,
    CONF_ROOM_CORRECTION,
    CONF_ROOM_SENSOR,
    CONF_SMART_CONTROL,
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
)
from .schedule import Insulation
from .smart_control import async_read_forecast, read_prices

_LOGGER = logging.getLogger(__name__)

TITLE = "Ecoforest ecoGEO"
SECTION_ADVANCED = "advanced"
SECTION_HOT_WATER = "hot_water"
SECTION_HEATING_COOLING = "heating_cooling"
SECTION_PREHEATING_PRECOOLING = "preheating_precooling"
SECTION_OPERATING_MODE = "operating_mode"


def _whole_number(low: int, high: int) -> probatio.All[Any]:
    return probatio.All(
        NumberSelector(
            NumberSelectorConfig(min=low, max=high, mode=NumberSelectorMode.BOX)
        ),
        probatio.Coerce(int),
    )


ROOM_SENSOR = EntitySelector(
    EntitySelectorConfig(domain="sensor", device_class=SensorDeviceClass.TEMPERATURE)
)


def _data_schema(more: dict[Any, Any]) -> probatio.Schema:
    """Ask for the gateway, with ``more`` fields in the advanced section."""
    return probatio.Schema(
        {
            probatio.Required(CONF_HOST): TextSelector(),
            probatio.Required(SECTION_ADVANCED): section(
                probatio.Schema(
                    {
                        probatio.Required(
                            CONF_PORT, default=DEFAULT_PORT
                        ): _whole_number(1, 65535),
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


USER_SCHEMA = _data_schema({probatio.Optional(CONF_ROOM_SENSOR): ROOM_SENSOR})
# A changed address leaves the thermostat alone, that is in the options.
RECONFIGURE_SCHEMA = _data_schema({})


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
ROOM_VALUE = _filled(CONF_ROOM_SENSOR)
ROOM = (CONF_ROOM_SENSOR, CONF_ROOM_CORRECTION)
SOURCES = (CONF_PRICE_SENSOR, CONF_WEATHER)
SMART_SECTIONS = (
    SECTION_HOT_WATER,
    SECTION_HEATING_COOLING,
    SECTION_PREHEATING_PRECOOLING,
    SECTION_OPERATING_MODE,
)
# An emptied field with a default goes back to it.
OPTIONS_SCHEMA = probatio.Schema(
    {
        **_heading("thermostat"),
        # No default, so the sensor can be taken away again.
        Optional(CONF_ROOM_SENSOR): ROOM_SENSOR,
        Optional(CONF_ROOM_CORRECTION, default=0, visible=ROOM_VALUE): _number(
            -5, 5, 0.1
        ),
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
        Required(
            SECTION_PREHEATING_PRECOOLING, visible=[PRICES, WEATHER, ROOM_VALUE]
        ): _function(
            {
                Optional(CONF_PREHEATING, default=False): BooleanSelector(),
                Optional(CONF_PRECOOLING, default=False): BooleanSelector(),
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


def _entry_data(user_input: dict[str, Any]) -> dict[str, Any]:
    """Flatten the form, which nests the advanced fields in a section."""
    advanced = user_input[SECTION_ADVANCED]
    return {
        CONF_HOST: user_input[CONF_HOST].strip(),
        CONF_PORT: advanced[CONF_PORT],
        CONF_UNIT_ID: advanced[CONF_UNIT_ID],
    }


def _form_values(data: dict[str, Any]) -> dict[str, Any]:
    """Turn stored entry data back into the values of the form."""
    return {
        CONF_HOST: data[CONF_HOST],
        SECTION_ADVANCED: {
            CONF_PORT: data[CONF_PORT],
            CONF_UNIT_ID: data[CONF_UNIT_ID],
        },
    }


async def _async_check(hass: HomeAssistant, data: dict[str, Any]) -> str | None:
    """Ask the heat pump who it is, and return an error key or ``None`` if fine."""
    params = modbus_params(data[CONF_HOST], data[CONF_PORT])
    try:
        async with async_get_temporary_unit(hass, params, data[CONF_UNIT_ID]) as unit:
            unit.require_timeout(REQUEST_TIMEOUT)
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
        errors: dict[str, str] = {}
        if user_input is not None:
            data = _entry_data(user_input)
            self._async_abort_entries_match(data)
            if (error := await _async_check(self.hass, data)) is None:
                sensor = user_input[SECTION_ADVANCED].get(CONF_ROOM_SENSOR)
                options = {CONF_ROOM_SENSOR: sensor} if sensor else {}
                return self.async_create_entry(title=TITLE, data=data, options=options)
            errors["base"] = error
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the address, for example after the gateway got a new one."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = _entry_data(user_input)
            self._async_abort_entries_match(data)
            if (error := await _async_check(self.hass, data)) is None:
                return self.async_update_reload_and_abort(entry, data_updates=data)
            errors["base"] = error
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                RECONFIGURE_SCHEMA, user_input or _form_values(dict(entry.data))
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
