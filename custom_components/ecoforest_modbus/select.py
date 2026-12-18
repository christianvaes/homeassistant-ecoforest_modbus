"""Settings of the heat pump that have a few fixed choices."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import EcoforestConfigEntry
from .ecoforest import (
    CURVE_CORRECTION,
    HEAT_PUMP_MODE,
    OPERATING_MODE,
    CurveCorrection,
    HeatPumpMode,
    OperatingMode,
)
from .entity import EcoforestEntity
from .settings import applies

# One write at a time, so each one is read back before the next.
PARALLEL_UPDATES = 1

HEAT_PUMP = SelectEntityDescription(
    key="heat_pump",
    translation_key="heat_pump",
    options=[mode.name.lower() for mode in HeatPumpMode],
)

OPERATING_MODE_SELECT = SelectEntityDescription(
    key="operating_mode",
    translation_key="operating_mode",
    options=[mode.value for mode in OperatingMode],
)


CURVE_CORRECTION_SELECT = SelectEntityDescription(
    key="curve_correction",
    translation_key="curve_correction",
    options=[correction.name.lower() for correction in CurveCorrection],
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EcoforestConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the main switch, the operating mode and the curve correction.

    The curve correction only works with the heating curve, so it is only
    added when it applies.
    """
    coordinator = entry.runtime_data
    entities: list[SelectEntity] = [
        EcoforestHeatPump(coordinator, HEAT_PUMP),
        EcoforestOperatingMode(coordinator, OPERATING_MODE_SELECT),
    ]
    if applies(CURVE_CORRECTION_SELECT.key, coordinator.data.layout):
        entities.append(EcoforestCurveCorrection(coordinator, CURVE_CORRECTION_SELECT))
    async_add_entities(entities)


class EcoforestHeatPump(EcoforestEntity, SelectEntity):
    """Off, on or emergency, the choices the app of Ecoforest offers."""

    @property
    def current_option(self) -> str | None:
        """The mode the heat pump is in, unknown for a value Ecoforest does not document."""
        mode = self.coordinator.data.heat_pump_mode
        return mode.name.lower() if mode is not None else None

    async def async_select_option(self, option: str) -> None:
        """Switch the heat pump to ``option``."""
        mode = HeatPumpMode[option.upper()]
        await self.coordinator.async_write(HEAT_PUMP_MODE, mode)


class EcoforestOperatingMode(EcoforestEntity, SelectEntity):
    """Heat, cool or auto, the same as Verwarming, Koeling and Auto Wp in the app.

    The heat pump only heats or cools when the thermostat asks for it.
    """

    @property
    def current_option(self) -> str | None:
        """The operating mode that is set, unknown for any other value."""
        mode = self.coordinator.data.operating_mode
        return mode.value if mode is not None else None

    async def async_select_option(self, option: str) -> None:
        """Set the operating mode to ``option``."""
        mode = OperatingMode(option)
        await self.coordinator.async_write(OPERATING_MODE, mode)


class EcoforestCurveCorrection(EcoforestEntity, SelectEntity):
    """Make the whole heating curve warmer or cooler, as eModul offers it."""

    @property
    def current_option(self) -> str | None:
        """The correction that is set, unknown for any other value."""
        correction = self.coordinator.data.curve_correction
        return correction.name.lower() if correction is not None else None

    async def async_select_option(self, option: str) -> None:
        """Set the correction to ``option``."""
        correction = CurveCorrection[option.upper()]
        await self.coordinator.async_write(CURVE_CORRECTION, correction)
