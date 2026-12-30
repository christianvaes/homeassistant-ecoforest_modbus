"""The room temperature, from the sensor chosen in the options."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta
import math
from typing import Any

from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import TemperatureConverter

from .const import CONF_ROOM_CORRECTION, CONF_ROOM_SENSOR

SENSOR_MAX_AGE = timedelta(hours=2)
"""A room value older than this counts as no value.

A Z-Wave sensor may only report once an hour.
"""


def room_temperature(hass: HomeAssistant, options: Mapping[str, Any]) -> float | None:
    """Return the room temperature in °C with the correction, if usable."""
    sensor = options.get(CONF_ROOM_SENSOR)
    if sensor is None or (state := hass.states.get(sensor)) is None:
        return None
    try:
        value = float(state.state)
    except ValueError:  # Also unavailable and unknown.
        return None
    unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
    if not math.isfinite(value) or unit not in TemperatureConverter.VALID_UNITS:
        return None
    if dt_util.utcnow() - state.last_reported > SENSOR_MAX_AGE:
        return None
    celsius: float = TemperatureConverter.convert(
        value, unit, UnitOfTemperature.CELSIUS
    )
    return celsius + float(options.get(CONF_ROOM_CORRECTION, 0.0))
