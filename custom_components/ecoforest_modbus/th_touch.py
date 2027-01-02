"""Learn from the th-Touch at which room temperature it stops asking.

Its own room temperature and target cannot be read. Preheating and precooling go
past the temperature it stops at.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from datetime import datetime, timedelta

from homeassistant.core import callback
from homeassistant.util import dt as dt_util

from .coordinator import EcoforestCoordinator
from .ecoforest import Reading
from .preheating import Extra
from .room import room_temperature

SEASON_HOLD = timedelta(minutes=15)
"""How long a season must last before and after a stop for it to count.

The th-Touch also stops asking when the heat pump changes between winter and
summer.
"""
CALM = 0.2
"""The room sensor may be this far from its average when the th-Touch stops."""


class StopLearner:
    """Keeps the room temperatures at which the th-Touch stops asking."""

    def __init__(
        self,
        coordinator: EcoforestCoordinator,
        extras: Collection[Extra],
        room_average: Callable[[], float | None],
    ) -> None:
        """Learn for these functions, from the next reading on."""
        self._coordinator = coordinator
        self._extras = extras
        self._room_average = room_average
        self._reading: Reading | None = coordinator.data
        """The last reading, ``None`` after the heat pump did not answer."""
        self._season = coordinator.data.season
        self._season_since = dt_util.utcnow()
        self._last_stop: tuple[datetime, Extra, list[float]] | None = None
        """When the last stop was learned, and the stops from before it."""

    @callback
    def async_follow(self) -> None:
        """Compare the new reading with the last one.

        The th-Touch keeps asking in an expensive hour, so that never counts as a
        stop.
        """
        before, now = self._reading, dt_util.utcnow()
        if not self._coordinator.last_update_success:
            self._reading = None
            return
        self._reading = reading = self._coordinator.data
        if reading.season is not self._season:
            self._season, self._season_since = reading.season, now
            self._forget_stop_before(now)
        if before is None or now - self._season_since < SEASON_HOLD:
            return
        for extra in self._extras:
            if (
                extra.season is reading.season
                and extra.th_touch_asks(before)
                and not extra.th_touch_asks(reading)
                and (room := self._calm_room()) is not None
            ):
                self._last_stop = now, extra, extra.stops
                extra.learn(room)

    def _forget_stop_before(self, change: datetime) -> None:
        """Forget a stop from just before the season changed."""
        if self._last_stop is not None:
            learned, extra, before = self._last_stop
            if change - learned < SEASON_HOLD:
                extra.stops = before
            self._last_stop = None

    def _calm_room(self) -> float | None:
        """Return the room temperature, ``None`` when it just moved a lot."""
        room = room_temperature(
            self._coordinator.hass, self._coordinator.config_entry.options
        )
        mean = self._room_average()
        if room is None or mean is None or round(abs(room - mean), 2) > CALM:
            return None
        return room
