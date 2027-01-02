"""Preheating and precooling: a little extra while power is cheaper than later.

Both follow the same rules, the other way round. This holds what is known about
one of them, without Home Assistant. The thermostat gives the demand.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Self

from .ecoforest import Reading, Season
from .schedule import hour_of

CHEAPER = 0.05
"""An hour counts when it is this much cheaper than the allowed hours after it."""
MUCH_CHEAPER = 0.25
"""From here on it gives more."""
WEATHER_CHANGE = 3.0
"""It also gives more when tomorrow is this many degrees colder or warmer."""
EXTRA = 0.4
EXTRA_MORE = 0.6
"""How far it goes past the temperature the normal thermostat stops at."""

STOPS_KEPT = 5
STOPS_NEEDED = 2
"""It starts after this many stops, and looks at the last ones it kept."""
DEMAND_MAX_AGE = timedelta(days=2)
"""Without a normal demand for this long the home needs nothing extra."""


@dataclass(slots=True)
class Extra:
    """What is known about preheating, or about precooling."""

    season: Season
    """Winter for preheating, summer for precooling."""
    sensor: str
    """The room sensor the stops belong to."""
    correction: float = 0.0
    """The correction of that sensor, which is part of the stops."""
    stops: list[float] = field(default_factory=list)
    """The room temperatures at which the th-Touch stopped asking, newest last."""
    th_touch_asked: datetime | None = None
    """The last hour the th-Touch asked for heat or cooling."""
    thermostat_asked: datetime | None = None
    """The same for the thermostat of this integration, without the extra part."""
    done: set[datetime] = field(default_factory=set)
    """The hours of today that really got something extra."""

    @classmethod
    def from_stored(
        cls, season: Season, sensor: str, correction: float, stored: Mapping[str, Any]
    ) -> Self:
        """Take over what ``as_dict`` gave before a restart.

        The stops move along with a new correction. Another sensor learns again.
        """
        stops: list[float] = []
        if stored["sensor"] == sensor:
            change = correction - stored["correction"]
            stops = [round(stop + change, 2) for stop in stored["stops"]]

        def moment(key: str) -> datetime | None:
            value = stored[key]
            return None if value is None else datetime.fromisoformat(value)

        return cls(
            season,
            sensor,
            correction,
            stops,
            moment("th_touch_asked"),
            moment("thermostat_asked"),
            {datetime.fromisoformat(hour) for hour in stored["done"]},
        )

    def as_dict(self) -> dict[str, Any]:
        """Return it as plain values, to store and for the diagnostics."""
        return {
            "sensor": self.sensor,
            "correction": self.correction,
            "stops": list(self.stops),
            "th_touch_asked": self.th_touch_asked and self.th_touch_asked.isoformat(),
            "thermostat_asked": (
                self.thermostat_asked and self.thermostat_asked.isoformat()
            ),
            "done": [hour.isoformat() for hour in sorted(self.done)],
        }

    def th_touch_asks(self, reading: Reading) -> bool:
        """Tell whether the th-Touch asks for this, also in an expensive hour."""
        if self.season is Season.WINTER:
            return reading.th_touch_asks_heat
        return reading.th_touch_asks_cooling

    def past(self, room: float, temperature: float) -> float:
        """Return how far the room is past a temperature, negative before it."""
        return (
            room - temperature if self.season is Season.WINTER else temperature - room
        )

    def learn(self, room: float) -> None:
        """Keep the room temperature at which the th-Touch stopped asking."""
        self.stops = [*self.stops, round(room, 2)][-STOPS_KEPT:]

    @property
    def learned(self) -> float | None:
        """The temperature the th-Touch stops at, ``None`` while still learning."""
        if len(self.stops) < STOPS_NEEDED:
            return None
        # A wrong stop then gives less extra, never more.
        return min(self.stops) if self.season is Season.WINTER else max(self.stops)

    def base(self, thermostat: float | None, now: datetime) -> float | None:
        """Return the temperature the normal thermostat stops at.

        ``thermostat`` is the target of the thermostat of this integration, while
        that is on. ``None`` when it is not known yet, or without a normal demand
        for days.
        """
        asked = self.th_touch_asked if thermostat is None else self.thermostat_asked
        if asked is None or hour_of(now) - asked > DEMAND_MAX_AGE:
            return None
        return self.learned if thermostat is None else thermostat

    def target(
        self, base: float, *, saving: float, warmer_tomorrow: float | None
    ) -> float:
        """Return the temperature to heat or cool to in an hour with ``saving``."""
        change = warmer_tomorrow or 0.0
        if self.season is Season.WINTER:
            change = -change
        more = saving >= MUCH_CHEAPER or round(change, 2) >= WEATHER_CHANGE
        extra = EXTRA_MORE if more else EXTRA
        return round(base + (extra if self.season is Season.WINTER else -extra), 2)
