"""Constants for the Ecoforest Modbus integration."""

from __future__ import annotations

from datetime import timedelta

DOMAIN = "ecoforest_modbus"

CONF_UNIT_ID = "unit_id"
CONF_CONNECTION_TYPE = "connection_type"
CONF_SERIAL_PORT = "serial_port"
CONF_BAUDRATE = "baudrate"
CONF_STOPBITS = "stopbits"
CONF_BYTESIZE = "bytesize"
CONF_PARITY = "parity"
CONF_DELAY = "delay"
CONF_ROOM_SENSOR = "room_sensor"
CONF_ROOM_CORRECTION = "room_correction"

CONF_SMART_CONTROL = "smart_control"
"""The options of smart control, together under this key."""
CONF_PRICE_SENSOR = "price_sensor"
CONF_WEATHER = "weather"
CONF_INSULATION = "insulation"
CONF_NORMAL_TEMPERATURE = "normal_temperature"
CONF_MINIMUM_TEMPERATURE = "minimum_temperature"
CONF_CHEAPEST_HOURS = "cheapest_hours"
CONF_ALWAYS_HEAT_BELOW = "always_heat_below"
CONF_ALWAYS_COOL_ABOVE = "always_cool_above"
CONF_COOL_ABOVE = "cool_above"
CONF_HEAT_BELOW = "heat_below"

HOT_WATER_BY_PRICE = "hot_water_by_price"
HEATING_BY_PRICE = "heating_by_price"
COOLING_BY_PRICE = "cooling_by_price"
MODE_BY_WEATHER = "operating_mode_by_weather"

DATA_LEFT_OFF = "left_off"
"""The price functions that turned heating or cooling off, until it is on again."""

DATA_DEMAND_WRITTEN = "demand_written"
"""True once the thermostat wrote a demand, until it goes away and ends it."""

THERMOSTAT_KEY = "thermostat"

DEFAULT_PORT = 502
DEFAULT_UNIT_ID = 17
"""The Modbus address the controller has from the factory."""

SCAN_INTERVAL = timedelta(seconds=5)
"""Often, so automations see a change within seconds.

One round is six requests and takes under a second.
"""
