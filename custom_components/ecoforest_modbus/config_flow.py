"""Config flow: ask for the gateway and check that an ecoGEO answers."""

from __future__ import annotations

import logging
from typing import Any, override

from modbus_connection import ModbusError
import probatio

from homeassistant.components.modbus import async_get_temporary_unit
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_HOST, CONF_PORT, UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import section
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
)

from .const import (
    CONF_ROOM_CORRECTION,
    CONF_ROOM_SENSOR,
    CONF_UNIT_ID,
    DEFAULT_PORT,
    DEFAULT_UNIT_ID,
    DOMAIN,
)
from .ecoforest import (
    REQUEST_TIMEOUT,
    NotEcoforestError,
    async_probe,
    modbus_params,
)

_LOGGER = logging.getLogger(__name__)

TITLE = "Ecoforest ecoGEO"
SECTION_ADVANCED = "advanced"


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
OPTIONS_SCHEMA = probatio.Schema(
    {
        # No default, so the sensor can be taken away again.
        probatio.Optional(CONF_ROOM_SENSOR): ROOM_SENSOR,
        probatio.Optional(CONF_ROOM_CORRECTION, default=0): NumberSelector(
            NumberSelectorConfig(
                min=-5,
                max=5,
                step=0.1,
                mode=NumberSelectorMode.BOX,
                unit_of_measurement=UnitOfTemperature.CELSIUS,
            )
        ),
    }
)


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
        """Choose a room sensor for the thermostat."""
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
    """Choose the room sensor of the thermostat, or take it away.

    The thermostat only exists with a room sensor. Saving reloads the entry.
    """

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the room sensor and its correction."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                OPTIONS_SCHEMA, self.config_entry.options
            ),
        )
