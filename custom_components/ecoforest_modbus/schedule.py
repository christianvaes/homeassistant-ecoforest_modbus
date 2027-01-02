"""Which hours of a day are cheap enough to run in, without Home Assistant."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from enum import StrEnum
import math

HOUR = timedelta(hours=1)

type Hours = frozenset[datetime]
"""The starts of whole hours, in UTC."""


class Insulation(StrEnum):
    """How well the house keeps its temperature, from worst to best."""

    VERY_POOR = "very_poor"
    POOR = "poor"
    NORMAL = "normal"
    GOOD = "good"
    VERY_GOOD = "very_good"


HEATING_HOURS_OFF = ((-10, 0), (-5, 2), (0, 4), (5, 9), (10, 13), (15, 17), (25, 21))
HEATING_HOURS_OFF_ABOVE = 22
COOLING_HOURS_OFF = ((20, 17), (25, 13), (30, 9))
COOLING_HOURS_OFF_ABOVE = 4
"""Hours off per day while the mean outdoor temperature is below each limit."""

DEGREES_PER_STEP = 5
"""One step of insulation counts as this much milder weather."""


def _steps(insulation: Insulation) -> int:
    levels = list(Insulation)
    return levels.index(insulation) - levels.index(Insulation.NORMAL)


def heating_hours_off(outdoor: float, insulation: Insulation) -> int:
    """Return how many hours heating is off on a day with this mean temperature."""
    outdoor += DEGREES_PER_STEP * _steps(insulation)
    return next(
        (hours for limit, hours in HEATING_HOURS_OFF if outdoor < limit),
        HEATING_HOURS_OFF_ABOVE,
    )


def cooling_hours_off(outdoor: float, insulation: Insulation) -> int:
    """Return how many hours cooling is off on a day with this mean temperature."""
    outdoor -= DEGREES_PER_STEP * _steps(insulation)
    return next(
        (hours for limit, hours in COOLING_HOURS_OFF if outdoor < limit),
        COOLING_HOURS_OFF_ABOVE,
    )


def hour_of(moment: datetime) -> datetime:
    """Return the start of the hour, in UTC."""
    return moment.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


def hourly_prices(prices: Iterable[tuple[datetime, float]]) -> dict[datetime, float]:
    """Average the prices per hour. They can be per quarter of an hour."""
    per_hour: dict[datetime, list[float]] = {}
    for start, price in prices:
        per_hour.setdefault(hour_of(start), []).append(price)
    return {hour: sum(values) / len(values) for hour, values in per_hour.items()}


def hours_of_day(day: date, zone: tzinfo) -> list[datetime]:
    """Return the hours of a local day: 24, or 23 or 25 when the clock changes."""
    start = datetime.combine(day, time(), zone).astimezone(UTC)
    end = datetime.combine(day + timedelta(days=1), time(), zone).astimezone(UTC)
    return [start + HOUR * n for n in range((end - start) // HOUR)]


def cheapest_hours(prices: Mapping[datetime, float], count: int) -> Hours:
    """Return the ``count`` cheapest hours, the earliest first at the same price."""
    return frozenset(sorted(prices, key=lambda hour: (prices[hour], hour))[:count])


def savings(prices: Mapping[datetime, float], allowed: Hours) -> dict[datetime, float]:
    """Return how much cheaper each hour is than the allowed hours after it.

    As a share of their mean: 0.05 is 5 percent cheaper. Only for the hours that
    are cheaper. The size of the mean counts, as prices can be negative.
    """
    found = {}
    later: list[float] = []
    for hour in sorted(allowed, reverse=True):
        mean = sum(later) / len(later) if later else prices[hour]
        if (less := mean - prices[hour]) > 0:
            # Rounded, so exactly 5 percent counts.
            found[hour] = round(less / abs(mean), 6) if mean else math.inf
        later.append(prices[hour])
    return found


def blocks(hours: Hours) -> list[tuple[datetime, datetime]]:
    """Join hours that follow each other into blocks with a start and an end."""
    joined: list[tuple[datetime, datetime]] = []
    for hour in sorted(hours):
        if joined and joined[-1][1] == hour:
            joined[-1] = (joined[-1][0], hour + HOUR)
        else:
            joined.append((hour, hour + HOUR))
    return joined


def as_text(hours: Hours, zone: tzinfo) -> str:
    """Write the hours down in local time, for example ``0-8, 13-14, 22-24``."""
    return ", ".join(
        f"{start.astimezone(zone).hour}-{end.astimezone(zone).hour or 24}"
        for start, end in blocks(hours)
    )
