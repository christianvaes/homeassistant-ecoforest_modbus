"""Choosing the cheap hours of a day."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.ecoforest_modbus.schedule import (
    HOUR,
    Insulation,
    as_text,
    blocks,
    cheapest_hours,
    cooling_hours_off,
    heating_hours_off,
    hourly_prices,
    hours_of_day,
    savings,
)

ZONE = ZoneInfo("Europe/Amsterdam")
START = datetime(2026, 12, 29, tzinfo=UTC)


@pytest.mark.parametrize(
    ("outdoor", "hours"),
    [(-10.1, 0), (-10, 2), (-5, 4), (0, 9), (5, 13), (10, 17), (15, 21), (25, 22)],
)
def test_heating_is_off_longer_when_it_is_warmer(outdoor: float, hours: int) -> None:
    assert heating_hours_off(outdoor, Insulation.NORMAL) == hours


@pytest.mark.parametrize(("outdoor", "hours"), [(19.9, 17), (20, 13), (25, 9), (30, 4)])
def test_cooling_is_off_shorter_when_it_is_warmer(outdoor: float, hours: int) -> None:
    assert cooling_hours_off(outdoor, Insulation.NORMAL) == hours


def test_better_insulation_keeps_it_off_longer() -> None:
    assert [heating_hours_off(7, level) for level in Insulation] == [4, 9, 13, 17, 21]
    assert [cooling_hours_off(27, level) for level in Insulation] == [4, 4, 9, 13, 17]


def test_quarters_are_averaged_per_hour() -> None:
    quarters = [
        (START + timedelta(minutes=15 * n), price)
        for n, price in enumerate([1, 1, 1, 5, 3, 3, 3, 3])
    ]

    assert hourly_prices(quarters) == {START: 2, START + HOUR: 3}


def test_the_earliest_hour_wins_at_the_same_price() -> None:
    prices = {START + HOUR * n: 1.0 for n in range(24)}

    assert blocks(cheapest_hours(prices, 3)) == [(START, START + HOUR * 3)]


@pytest.mark.parametrize(
    ("day", "count"),
    [(date(2026, 12, 29), 24), (date(2026, 3, 29), 23), (date(2026, 10, 25), 25)],
)
def test_a_day_has_all_its_hours_when_the_clock_changes(day: date, count: int) -> None:
    hours = hours_of_day(day, ZONE)

    assert len(hours) == count
    assert as_text(frozenset(hours), ZONE) == "0-24"


def _savings(*prices: float) -> list[float | None]:
    """Return the saving of each hour, for prices in a row that may all run."""
    hours = {START + HOUR * n: price for n, price in enumerate(prices)}
    found = savings(hours, frozenset(hours))
    return [found.get(hour) for hour in hours]


@pytest.mark.parametrize(
    ("prices", "expected"),
    [
        ((19, 20, 20), [0.05, None, None]),
        ((19.1, 20, 20), [0.045, None, None]),
        ((15, 10, 30), [0.25, 0.666667, None]),
        ((20, 20), [None, None]),
        ((20, 10), [None, None]),
        # Prices can be negative. The size of the mean counts.
        ((-10.5, -10), [0.05, None]),
        ((-5, -10), [None, None]),
        ((-1, 0), [float("inf"), None]),
    ],
)
def test_an_hour_is_compared_with_the_hours_after_it(
    prices: tuple[float, ...], expected: list[float | None]
) -> None:
    assert _savings(*prices) == expected


def test_only_the_allowed_hours_count() -> None:
    prices = {START + HOUR * n: price for n, price in enumerate((10, 50, 10))}

    assert savings(prices, frozenset((START, START + HOUR * 2))) == {}
