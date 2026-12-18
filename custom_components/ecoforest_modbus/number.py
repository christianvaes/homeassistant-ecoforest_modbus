"""Temperature settings of the heating curve and the fixed supply temperatures."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import EntityCategory, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import EcoforestConfigEntry
from .ecoforest import (
    COOLING_FIXED_SUPPLY,
    CURVE_EXTERNAL_POINT,
    CURVE_HIGHEST_POINT,
    CURVE_RANGE_POINT,
    HEATING_FIXED_SUPPLY,
    TEMPERATURE_LIMITS,
    TEMPERATURE_STEP,
    Reading,
    Register,
)
from .entity import EcoforestEntity
from .settings import applies

# One write at a time, so each one is read back before the next.
PARALLEL_UPDATES = 1


@dataclass(frozen=True, kw_only=True)
class EcoforestNumberDescription(NumberEntityDescription):
    """A temperature setting and where it lives."""

    target: Register
    value_fn: Callable[[Reading], float | None]


def _setting(
    key: str,
    target: Register,
    value_fn: Callable[[Reading], float | None],
    *,
    enabled: bool = False,
) -> EcoforestNumberDescription:
    low, high = TEMPERATURE_LIMITS[target]
    return EcoforestNumberDescription(
        key=key,
        translation_key=key,
        device_class=NumberDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        native_min_value=low,
        native_max_value=high,
        native_step=TEMPERATURE_STEP,
        mode=NumberMode.BOX,
        entity_category=EntityCategory.CONFIG,
        # Installer settings: off until the user turns them on.
        entity_registry_enabled_default=enabled,
        target=target,
        value_fn=value_fn,
    )


NUMBERS: tuple[EcoforestNumberDescription, ...] = (
    _setting(
        "curve_highest_point", CURVE_HIGHEST_POINT, lambda r: r.curve_highest_point
    ),
    _setting(
        "curve_external_point", CURVE_EXTERNAL_POINT, lambda r: r.curve_external_point
    ),
    _setting("curve_range_point", CURVE_RANGE_POINT, lambda r: r.curve_range_point),
    _setting(
        "heating_fixed_supply", HEATING_FIXED_SUPPLY, lambda r: r.heating_fixed_supply
    ),
    _setting(
        "cooling_fixed_supply",
        COOLING_FIXED_SUPPLY,
        lambda r: r.cooling_fixed_supply,
        enabled=True,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EcoforestConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the temperature settings that apply to how the heat pump is set up."""
    coordinator = entry.runtime_data
    async_add_entities(
        EcoforestNumber(coordinator, description)
        for description in NUMBERS
        if applies(description.key, coordinator.data.layout)
    )


class EcoforestNumber(EcoforestEntity, NumberEntity):
    """One temperature setting of the heat pump.

    The thermostat, eModul and the app of Ecoforest change the same settings.
    The last change wins.
    """

    entity_description: EcoforestNumberDescription

    @property
    def native_value(self) -> float | None:
        """The setting, unknown when the heat pump holds a value outside its range."""
        return self.entity_description.value_fn(self.coordinator.data)

    async def async_set_native_value(self, value: float) -> None:
        """Set the setting to ``value`` degrees, rounded to the step."""
        await self.coordinator.async_write(self.entity_description.target, value)
