"""The heating curve as an image."""

from __future__ import annotations

from homeassistant.components.image import ImageEntity, ImageEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .coordinator import EcoforestConfigEntry, EcoforestCoordinator
from .ecoforest import Reading
from .entity import EcoforestEntity
from .heating_curve import CurveInput, render
from .settings import applies

# Only reads what the coordinator already holds.
PARALLEL_UPDATES = 0

HEATING_CURVE_IMAGE = ImageEntityDescription(
    key="heating_curve",
    translation_key="heating_curve",
    entity_category=EntityCategory.DIAGNOSTIC,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EcoforestConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the heating curve image when the heat pump uses a heating curve."""
    coordinator = entry.runtime_data
    if applies(HEATING_CURVE_IMAGE.key, coordinator.data.layout):
        async_add_entities([EcoforestHeatingCurve(coordinator, HEATING_CURVE_IMAGE)])


def _curve(reading: Reading) -> CurveInput:
    correction = reading.curve_correction
    return CurveInput(
        highest=reading.curve_highest_point,
        external=reading.curve_external_point,
        range_point=reading.curve_range_point,
        correction=None if correction is None else correction.degrees,
        target=reading.target_supply_temperature,
        outdoor=reading.outdoor_temperature,
    )


class EcoforestHeatingCurve(EcoforestEntity, ImageEntity):
    """The heating curve with the current target supply temperature on it.

    Drawn again on each poll, but only a new image counts as an update, so the
    history gets an entry only when the picture changes.
    """

    _attr_content_type = "image/svg+xml"

    def __init__(
        self, coordinator: EcoforestCoordinator, description: ImageEntityDescription
    ) -> None:
        """Draw the curve from the reading the coordinator already has."""
        super().__init__(coordinator, description)
        # The coordinator entity does not call it: it sets up the access tokens.
        ImageEntity.__init__(self, coordinator.hass)
        self._image: bytes | None = None
        self._redraw()

    def _redraw(self) -> None:
        image = render(_curve(self.coordinator.data))
        if image != self._image:
            self._image = image
            self._attr_image_last_updated = dt_util.utcnow()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._redraw()
        super()._handle_coordinator_update()

    @property
    def available(self) -> bool:
        """Unavailable while a setting of the curve is unknown."""
        return super().available and self._image is not None

    async def async_image(self) -> bytes | None:
        """Return the drawn curve."""
        return self._image
