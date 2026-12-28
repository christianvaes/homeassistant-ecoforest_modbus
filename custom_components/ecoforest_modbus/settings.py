"""Which entities apply to how the heat pump is set up.

The one place that knows this. The platforms only add the entities that
apply, and the coordinator removes the ones that no longer apply after the
installer changed the heat pump.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from types import MappingProxyType

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN
from .ecoforest import Layout


def _heating_curve(layout: Layout) -> bool:
    return layout.heating_curve


def _fixed_temperature(layout: Layout) -> bool:
    return not layout.heating_curve


def _cooling(layout: Layout) -> bool:
    return layout.can_cool


LAYOUT_ENTITIES: Mapping[str, tuple[Platform, Callable[[Layout], bool]]] = (
    MappingProxyType(
        {
            "heating_curve": (Platform.IMAGE, _heating_curve),
            "curve_correction": (Platform.SELECT, _heating_curve),
            "curve_highest_point": (Platform.NUMBER, _heating_curve),
            "curve_external_point": (Platform.NUMBER, _heating_curve),
            "curve_range_point": (Platform.NUMBER, _heating_curve),
            "heating_fixed_supply": (Platform.NUMBER, _fixed_temperature),
            "cooling_fixed_supply": (Platform.NUMBER, _cooling),
            "cooling": (Platform.SWITCH, _cooling),
        }
    )
)
"""Each entity that depends on the layout: its platform and when it applies."""


def applies(key: str, layout: Layout) -> bool:
    """Tell whether the entity ``key`` applies to a heat pump with ``layout``."""
    entity = LAYOUT_ENTITIES.get(key)
    return entity is None or entity[1](layout)


def unique_id(entry_id: str, key: str) -> str:
    """Return the unique id of the entity ``key`` of a config entry."""
    return f"{entry_id}-{key}"


def remove_entities_that_do_not_apply(
    hass: HomeAssistant, entry_id: str, layout: Layout
) -> None:
    """Remove the entities that do not apply to ``layout`` from the registry."""
    registry = er.async_get(hass)
    for key, (platform, applies_to) in LAYOUT_ENTITIES.items():
        if applies_to(layout):
            continue
        entity_id = registry.async_get_entity_id(
            platform, DOMAIN, unique_id(entry_id, key)
        )
        if entity_id is not None:
            registry.async_remove(entity_id)
