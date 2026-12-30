"""The entities that depend on how the heat pump is set up."""

from __future__ import annotations

from custom_components.ecoforest_modbus.const import (
    COOLING_BY_PRICE,
    MODE_BY_WEATHER,
)
from custom_components.ecoforest_modbus.image import HEATING_CURVE_IMAGE
from custom_components.ecoforest_modbus.number import NUMBERS
from custom_components.ecoforest_modbus.select import CURVE_CORRECTION_SELECT
from custom_components.ecoforest_modbus.settings import LAYOUT_ENTITIES
from custom_components.ecoforest_modbus.switch import COOLING


def test_every_layout_entity_has_a_description() -> None:
    keys = {d.key for d in NUMBERS} | {
        CURVE_CORRECTION_SELECT.key,
        HEATING_CURVE_IMAGE.key,
        COOLING.key,
        COOLING_BY_PRICE,
        MODE_BY_WEATHER,
    }

    assert set(LAYOUT_ENTITIES) == keys
