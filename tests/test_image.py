"""The heating curve image entity."""

from __future__ import annotations

from http import HTTPStatus

from freezegun.api import FrozenDateTimeFactory
from modbus_connection.mock import MockModbusUnit

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.typing import ClientSessionGenerator

from .conftest import next_poll, signed

CURVE = "image.ecoforest_ecogeo_heating_curve"


async def test_the_curve_is_shown_right_after_setup(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    hass_client: ClientSessionGenerator,
    entity_registry: er.EntityRegistry,
) -> None:
    entry = entity_registry.async_get(CURVE)
    assert entry is not None
    assert entry.entity_category is EntityCategory.DIAGNOSTIC
    assert entry.disabled_by is None
    state = hass.states.get(CURVE)
    assert state is not None
    assert state.state not in (STATE_UNKNOWN, STATE_UNAVAILABLE)

    client = await hass_client()
    response = await client.get(f"/api/image_proxy/{CURVE}")

    assert response.status == HTTPStatus.OK
    assert response.content_type == "image/svg+xml"
    assert "Now 37 °C" in await response.text()


async def test_the_image_only_changes_when_the_picture_does(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    loaded_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    drawn = hass.states.get(CURVE).state

    # A tenth of a degree does not change the shown 37 °C.
    heat_pump.holding[97] = signed(37.4)
    await next_poll(hass, freezer)
    assert hass.states.get(CURVE).state == drawn

    heat_pump.holding[5140] = 3  # +2 °C
    await next_poll(hass, freezer)
    assert hass.states.get(CURVE).state != drawn


async def test_the_curve_is_unavailable_while_a_point_is_unknown(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    loaded_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    heat_pump.holding[36] = signed(99)  # Outside the range of the highest point.
    await next_poll(hass, freezer)

    assert hass.states.get(CURVE).state == STATE_UNAVAILABLE
