"""Smart control: the four switches, a restart and sources that go away."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from freezegun.api import FrozenDateTimeFactory
from modbus_connection import ModbusTimeoutError
from modbus_connection.mock import MockModbusUnit, WriteEvent
import pytest

from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    State,
    SupportsResponse,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
    mock_restore_cache_with_extra_data,
)

ZONE = ZoneInfo("Europe/Amsterdam")
PRICES, WEATHER, ROOM = "sensor.prices", "weather.home", "sensor.room"
HEATING, COOLING, HOT_WATER, MODE = (
    f"switch.ecoforest_ecogeo_{name}"
    for name in (
        "heating_by_price",
        "cooling_by_price",
        "hot_water_by_price",
        "operating_mode_by_weather",
    )
)
OPTIONS: dict[str, Any] = {
    "room_sensor": ROOM,
    "smart_control": {
        "price_sensor": PRICES,
        "weather": WEATHER,
        "insulation": "normal",
        "normal_temperature": 58,
        "minimum_temperature": 45,
        "cheapest_hours": 3,
        "always_heat_below": 19.5,
        "always_cool_above": 25,
        "cool_above": 25,
        "heat_below": 13,
    },
}
# The hours of 29 December 2026 in cents: a cheap night, a dip at 13.
HOURLY = (
    20.5, 20.3, 19.6, 17.4, 17.1, 17.6, 18.1, 20.6, 23.7, 24.8, 25.2, 23.8,
    23.5, 22.8, 23.6, 26.2, 27.7, 28.9, 28.1, 27.7, 26.5, 23.4, 22.2, 18.3,
)  # fmt: skip


def at(clock: str, day: int = 29) -> datetime:
    """Return a local time in December 2026. Day 32 is 1 January."""
    hour, minute = clock.split(":")
    first = datetime(2026, 12, 1, int(hour), int(minute), tzinfo=ZONE)
    return first + timedelta(days=day - 1)


def quarters(day: int) -> list[dict[str, Any]]:
    """Return the prices of a day per quarter, the way the Nord Pool sensor does."""
    start = at("0:00", day)
    return [
        {
            "start": start + timedelta(minutes=15 * quarter),
            "end": start + timedelta(minutes=15 * quarter + 15),
            "value": HOURLY[quarter // 4],
        }
        for quarter in range(96)
    ]


def set_prices(hass: HomeAssistant, day: int = 29, *, tomorrow: bool = False) -> None:
    raw_tomorrow = quarters(day + 1) if tomorrow else []
    hass.states.async_set(
        PRICES, "20", {"raw_today": quarters(day), "raw_tomorrow": raw_tomorrow}
    )


def set_room(hass: HomeAssistant, degrees: float) -> None:
    hass.states.async_set(
        ROOM, str(degrees), {"unit_of_measurement": "°C"}, force_update=True
    )


@pytest.fixture
async def forecast(hass: HomeAssistant) -> dict[int, tuple[float, float]]:
    """The high and low per day in December, which a test can change."""
    days = {29: (10.0, 4.0), 30: (10.0, 4.0)}

    async def get_forecasts(call: ServiceCall) -> ServiceResponse:
        if not days:
            raise HomeAssistantError("not ready")
        return {
            WEATHER: {
                "forecast": [
                    {
                        "datetime": at("12:00", day).isoformat(),
                        "temperature": high,
                        "templow": low,
                    }
                    for day, (high, low) in days.items()
                ]
            }
        }

    hass.services.async_register(
        "weather",
        "get_forecasts",
        get_forecasts,
        supports_response=SupportsResponse.ONLY,
    )
    return days


@pytest.fixture
async def entry(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    mock_config_entry: MockConfigEntry,
    forecast: dict[int, tuple[float, float]],
    freezer: FrozenDateTimeFactory,
) -> MockConfigEntry:
    """An entry with every function filled in, not set up yet. It is 10:30."""
    heat_pump.load_raw({"holding": {17: 580}})
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    freezer.move_to(at("10:30"))
    set_prices(hass)
    set_room(hass, 20.5)
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(mock_config_entry, options=OPTIONS)
    return mock_config_entry


async def turn(hass: HomeAssistant, entity_id: str, state: str) -> None:
    await hass.services.async_call(
        "switch", f"turn_{state}", {"entity_id": entity_id}, blocking=True
    )


type Go = Callable[..., Any]


@pytest.fixture
def go(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> Go:
    """Move to a time and let the switches decide."""

    async def move(clock: str, day: int = 29) -> None:
        freezer.move_to(at(clock, day))
        async_fire_time_changed(hass, at(clock, day))
        await hass.async_block_till_done(wait_background_tasks=True)

    return move


async def start(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def sent(writes: list[WriteEvent]) -> list[tuple[int, int]]:
    """Return the writes as address and value, and forget them."""
    found = [(event.address, int(event.values[0])) for event in writes]
    writes.clear()
    return found


async def test_the_schedule_shows_while_the_switches_are_off(
    hass: HomeAssistant, entry: MockConfigEntry, go: Go, writes: list[WriteEvent]
) -> None:
    await start(hass, entry)
    await go("13:00")

    heating = hass.states.get(HEATING)
    assert heating.state == "off"
    assert heating.attributes["schedule"] == "0-8, 13-14, 22-24"
    assert heating.attributes["blocks"][1] == {
        "start": "2026-12-29T13:00:00+01:00",
        "end": "2026-12-29T14:00:00+01:00",
    }
    assert hass.states.get(HOT_WATER).attributes["schedule"] == "3-6"
    # It is winter, so there is nothing to cool.
    assert hass.states.get(COOLING).attributes["schedule"] is None
    assert sent(writes) == []


async def test_the_blocks_have_tomorrow_once_its_prices_are_known(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    forecast: dict[int, tuple[float, float]],
    go: Go,
) -> None:
    # Colder than today, so heating is off for fewer hours.
    forecast[30] = (2.0, -4.0)
    await start(hass, entry)
    assert hass.states.get(HOT_WATER).attributes["blocks"][-1]["end"] == (
        "2026-12-29T06:00:00+01:00"
    )

    set_prices(hass, tomorrow=True)
    await go("13:10")

    hot_water, heating = hass.states.get(HOT_WATER), hass.states.get(HEATING)
    assert hot_water.attributes["schedule"] == "3-6"
    assert hot_water.attributes["blocks"] == [
        {
            "start": f"2026-12-{day}T03:00:00+01:00",
            "end": f"2026-12-{day}T06:00:00+01:00",
        }
        for day in (29, 30)
    ]
    assert heating.attributes["schedule"] == "0-8, 13-14, 22-24"
    tomorrow = [
        block for block in heating.attributes["blocks"] if "12-30" in block["end"]
    ]
    # The night is one block, from today into tomorrow.
    assert tomorrow[0]["start"] == "2026-12-29T22:00:00+01:00"

    planned = heating.attributes["blocks"][-1]
    set_prices(hass, 30)
    await go("0:00", 30)
    assert hass.states.get(HEATING).attributes["blocks"][-1] == planned


async def test_heating_follows_the_blocks(
    hass: HomeAssistant, entry: MockConfigEntry, go: Go, writes: list[WriteEvent]
) -> None:
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    assert sent(writes) == [(105, 0)]

    await go("13:00")
    assert sent(writes) == [(105, 1)]
    await go("13:30")
    assert sent(writes) == []
    await go("14:00")
    assert sent(writes) == [(105, 0)]

    await turn(hass, HEATING, "off")
    assert sent(writes) == [(105, 1)]


async def test_a_change_by_the_user_holds_until_the_next_block(
    hass: HomeAssistant, entry: MockConfigEntry, go: Go, writes: list[WriteEvent]
) -> None:
    await start(hass, entry)
    await turn(hass, HOT_WATER, "on")
    assert sent(writes) == [(17, 450)]

    await hass.services.async_call(
        "water_heater",
        "set_temperature",
        {"entity_id": "water_heater.ecoforest_ecogeo_hot_water", "temperature": 60},
        blocking=True,
    )
    await go("11:00")
    assert sent(writes) == [(17, 600)]

    set_prices(hass, 30)
    await go("3:00", 30)
    assert sent(writes) == [(17, 580)]
    await go("6:00", 30)
    assert sent(writes) == [(17, 450)]


async def test_a_cold_room_goes_before_the_price(
    hass: HomeAssistant, entry: MockConfigEntry, go: Go, writes: list[WriteEvent]
) -> None:
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    sent(writes)

    set_room(hass, 19.4)
    await go("10:40")
    set_room(hass, 19.6)
    await go("10:50")
    set_room(hass, 19.4)
    await go("11:00")
    await go("11:29")
    assert sent(writes) == []
    await go("11:30")
    assert sent(writes) == [(105, 1)]

    set_room(hass, 19.9)
    await go("11:40")
    assert sent(writes) == []
    set_room(hass, 20.0)
    await go("11:50")
    assert sent(writes) == [(105, 0)]


async def test_the_half_hour_does_not_count_from_before_a_pause(
    hass: HomeAssistant, entry: MockConfigEntry, go: Go, writes: list[WriteEvent]
) -> None:
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    set_room(hass, 19.4)
    await go("10:40")
    await turn(hass, HEATING, "off")
    set_room(hass, 20.5)
    await go("10:50")
    set_room(hass, 19.4)
    await go("11:20")
    sent(writes)

    await turn(hass, HEATING, "on")
    assert sent(writes) == [(105, 0)]


async def test_a_cheap_block_ends_the_comfort(
    hass: HomeAssistant, entry: MockConfigEntry, go: Go, writes: list[WriteEvent]
) -> None:
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    set_room(hass, 19.4)
    await go("12:00")
    await go("12:30")
    assert sent(writes) == [(105, 0), (105, 1)]

    set_room(hass, 19.7)
    await go("13:00")
    await go("14:00")
    assert sent(writes) == [(105, 0)]


async def test_without_a_room_value_only_the_price_counts(
    hass: HomeAssistant, entry: MockConfigEntry, go: Go, writes: list[WriteEvent]
) -> None:
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    sent(writes)
    hass.states.async_set(ROOM, "unavailable")
    await go("11:00")
    await go("11:40")

    assert sent(writes) == []


async def test_without_a_limit_only_the_price_counts(
    hass: HomeAssistant, entry: MockConfigEntry, go: Go, writes: list[WriteEvent]
) -> None:
    smart = {k: v for k, v in OPTIONS["smart_control"].items() if "always" not in k}
    hass.config_entries.async_update_entry(
        entry, options={**OPTIONS, "smart_control": smart}
    )
    set_room(hass, 10)
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    await go("11:00")
    await go("11:40")

    assert sent(writes) == [(105, 0)]


async def test_the_schedule_of_today_does_not_change_with_the_forecast(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    forecast: dict[int, tuple[float, float]],
    go: Go,
) -> None:
    await start(hass, entry)
    forecast[29] = (-10.0, -20.0)
    await go("12:00")

    assert hass.states.get(HEATING).attributes["schedule"] == "0-8, 13-14, 22-24"


async def test_cooling_works_in_summer_only_and_heating_goes_back_on(
    hass: HomeAssistant,
    *,
    entry: MockConfigEntry,
    heat_pump: MockModbusUnit,
    forecast: dict[int, tuple[float, float]],
    go: Go,
    writes: list[WriteEvent],
) -> None:
    forecast[29] = (28.0, 18.0)
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    await turn(hass, COOLING, "on")
    assert sent(writes) == [(105, 0)]

    heat_pump.load_raw({"coil": {127: 1, 128: 0}})
    await go("11:00")
    await go("11:01")
    assert sorted(sent(writes)) == [(105, 1), (107, 0)]
    assert hass.states.get(HEATING).attributes["schedule"] is None
    assert hass.states.get(COOLING).attributes["schedule"] is not None

    set_room(hass, 25.1)
    await go("11:10")
    await go("11:40")
    assert sent(writes) == [(107, 1)]


async def test_the_cooling_switches_stay_while_cooling_is_off(
    hass: HomeAssistant, entry: MockConfigEntry, heat_pump: MockModbusUnit, go: Go
) -> None:
    await start(hass, entry)
    # The heat pump may say it cannot cool while cooling is off.
    heat_pump.load_raw({"coil": {107: 0, 163: 0}})
    for minute in range(31, 35):
        await go(f"10:{minute}")

    assert hass.states.get(COOLING) is not None
    assert hass.states.get("switch.ecoforest_ecogeo_cooling").state == "off"


@pytest.mark.parametrize(
    ("high", "low", "written"),
    [
        (30, 19, [(5024, 1)]),
        (27, 12, [(5024, 0)]),
        (23, 17, []),
        (25, 13, []),
    ],
)
async def test_the_mode_follows_the_weather_of_the_day(
    hass: HomeAssistant,
    *,
    entry: MockConfigEntry,
    heat_pump: MockModbusUnit,
    forecast: dict[int, tuple[float, float]],
    writes: list[WriteEvent],
    high: float,
    low: float,
    written: list[tuple[int, int]],
) -> None:
    heat_pump.load_raw({"holding": {5024: 2}})
    forecast[29] = (high, low)
    await start(hass, entry)
    await turn(hass, MODE, "on")

    assert sent(writes) == written


@pytest.mark.parametrize("low", [None, float("nan")])
async def test_heating_stays_on_when_the_weather_is_away_for_days(
    hass: HomeAssistant,
    *,
    entry: MockConfigEntry,
    forecast: dict[int, tuple[float, float]],
    go: Go,
    writes: list[WriteEvent],
    low: float | None,
) -> None:
    del forecast[30]
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    sent(writes)

    del forecast[29]
    if low is not None:
        forecast.update(dict.fromkeys((30, 31), (10.0, low)))
    set_prices(hass, 31)
    await go("0:00", 31)
    await go("10:00", 31)
    # The weather of two days ago still counts.
    assert sent(writes) == [(105, 1), (105, 0)]

    set_prices(hass, 33)
    await go("10:00", 33)
    assert sent(writes) == [(105, 1)]
    assert hass.states.get(HEATING).attributes["schedule"] is None


async def test_the_mode_is_chosen_once_a_day(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    forecast: dict[int, tuple[float, float]],
    go: Go,
    writes: list[WriteEvent],
) -> None:
    forecast[30] = (30.0, 19.0)
    await start(hass, entry)
    await turn(hass, MODE, "on")
    await go("23:59")
    assert sent(writes) == []
    # The new day is no longer in the forecast. The one of yesterday is used.
    del forecast[29], forecast[30]
    await go("0:00", 30)
    assert sent(writes) == [(5024, 1)]

    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": "select.ecoforest_ecogeo_operating_mode", "option": "heat"},
        blocking=True,
    )
    await go("9:00", 30)
    assert sent(writes) == [(5024, 0)]


@pytest.mark.parametrize(
    ("chosen", "clock", "written"),
    [
        ("2026-12-28", "0:03", [(5024, 1)]),
        ("2026-12-29", "0:05", []),
        ("2026-12-29", "23:58", []),
    ],
)
async def test_a_restart_around_midnight_chooses_exactly_once(
    hass: HomeAssistant,
    *,
    entry: MockConfigEntry,
    forecast: dict[int, tuple[float, float]],
    freezer: FrozenDateTimeFactory,
    writes: list[WriteEvent],
    chosen: str,
    clock: str,
    written: list[tuple[int, int]],
) -> None:
    forecast[29] = (30.0, 19.0)
    freezer.move_to(at(clock))
    mock_restore_cache_with_extra_data(
        hass, [(State(MODE, "on"), {"on": True, "chosen": chosen})]
    )
    await start(hass, entry)

    assert sent(writes) == written


async def test_stopping_turns_heating_on_and_leaves_hot_water(
    hass: HomeAssistant, entry: MockConfigEntry, go: Go, writes: list[WriteEvent]
) -> None:
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    await turn(hass, HOT_WATER, "on")
    sent(writes)

    # Without any source, so the stored prices and weather are used.
    hass.states.async_remove(PRICES)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert sent(writes) == [(105, 1), (105, 0)]
    assert hass.states.get(HEATING).state == "on"
    assert hass.states.get(HEATING).attributes["schedule"] == "0-8, 13-14, 22-24"


async def test_home_assistant_stopping_turns_heating_on(
    hass: HomeAssistant, entry: MockConfigEntry, writes: list[WriteEvent]
) -> None:
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    sent(writes)

    await hass.async_stop(force=True)

    assert sent(writes) == [(105, 1)]


async def test_after_a_crash_heating_goes_on_in_a_cheap_hour(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    heat_pump: MockModbusUnit,
    freezer: FrozenDateTimeFactory,
    writes: list[WriteEvent],
) -> None:
    heat_pump.load_raw({"coil": {105: 0}})
    freezer.move_to(at("13:10"))
    mock_restore_cache_with_extra_data(
        hass, [(State(HEATING, "on"), {"on": True, "set": True, "again": False})]
    )
    await start(hass, entry)

    assert sent(writes) == [(105, 1)]


async def test_a_crash_right_after_turning_on_does_not_leave_heating_off(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    heat_pump: MockModbusUnit,
    writes: list[WriteEvent],
) -> None:
    """Home Assistant had not stored yet that the function was on."""
    heat_pump.load_raw({"coil": {105: 0}})
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "left_off": ["heating_by_price"]}
    )
    await start(hass, entry)

    assert hass.states.get(HEATING).state == "off"
    assert sent(writes) == [(105, 1)]
    assert entry.data["left_off"] == []


async def test_without_prices_everything_may_run(
    hass: HomeAssistant, entry: MockConfigEntry, go: Go, writes: list[WriteEvent]
) -> None:
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    await turn(hass, HOT_WATER, "on")
    sent(writes)

    # The sensor still has the prices of the day before.
    await go("9:00", 30)
    assert sorted(sent(writes)) == [(17, 580), (105, 1)]
    assert hass.states.get(HEATING).attributes["schedule"] is None

    set_prices(hass, 30)
    await go("9:01", 30)
    assert sorted(sent(writes)) == [(17, 450), (105, 0)]


@pytest.mark.parametrize("error", [TimeoutError, ValueError])
async def test_a_broken_weather_source_does_not_stop_the_switches(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    go: Go,
    writes: list[WriteEvent],
    *,
    error: type[Exception],
) -> None:
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    sent(writes)

    async def broken(call: ServiceCall) -> ServiceResponse:
        raise error

    hass.services.async_register(
        "weather", "get_forecasts", broken, supports_response=SupportsResponse.ONLY
    )
    await go("13:00")

    assert sent(writes) == [(105, 1)]


async def test_a_failed_write_is_tried_again_each_minute(
    hass: HomeAssistant,
    *,
    entry: MockConfigEntry,
    heat_pump: MockModbusUnit,
    go: Go,
    writes: list[WriteEvent],
    caplog: pytest.LogCaptureFixture,
) -> None:
    await start(hass, entry)
    heat_pump.fail_requests(ModbusTimeoutError())
    await turn(hass, HEATING, "on")
    await go("10:31")
    assert sent(writes) == []
    assert caplog.text.count("could not set the heat pump") == 1

    heat_pump.fail_requests(None)
    await go("10:32")
    assert sent(writes) == [(105, 0)]


async def test_turning_off_after_a_failed_write_turns_heating_on(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    heat_pump: MockModbusUnit,
    writes: list[WriteEvent],
) -> None:
    """The heat pump may have taken the write, although its answer got lost."""
    await start(hass, entry)
    heat_pump.fail_requests(ModbusTimeoutError())
    await turn(hass, HEATING, "on")
    heat_pump.fail_requests(None)
    heat_pump.load_raw({"coil": {105: 0}})

    await turn(hass, HEATING, "off")

    assert sent(writes) == [(105, 1)]


async def test_a_failed_write_is_tried_again_after_a_restart(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    heat_pump: MockModbusUnit,
    writes: list[WriteEvent],
) -> None:
    await start(hass, entry)
    heat_pump.fail_requests(ModbusTimeoutError())
    await turn(hass, HOT_WATER, "on")
    heat_pump.fail_requests(None)

    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert sent(writes) == [(17, 450)]


async def test_only_functions_with_their_sources_get_a_switch(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    await start(hass, entry)
    assert all(hass.states.get(s) for s in (HEATING, COOLING, HOT_WATER, MODE))

    smart = {"weather": WEATHER, "cool_above": 25, "heat_below": 13}
    hass.config_entries.async_update_entry(entry, options={"smart_control": smart})
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get(MODE)
    for switch in (HEATING, COOLING, HOT_WATER):
        assert entity_registry.async_get(switch) is None


async def test_heating_goes_on_when_its_function_is_gone(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    heat_pump: MockModbusUnit,
    writes: list[WriteEvent],
) -> None:
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    assert sent(writes) == [(105, 0)]

    # The heat pump does not answer while the function is taken away.
    heat_pump.fail_requests(ModbusTimeoutError())
    hass.config_entries.async_update_entry(entry, options={})
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert sent(writes) == []

    heat_pump.fail_requests(None)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert sent(writes) == [(105, 1)]


async def test_no_cooling_functions_when_the_heat_pump_does_not_cool(
    hass: HomeAssistant, entry: MockConfigEntry, heat_pump: MockModbusUnit
) -> None:
    heat_pump.load_raw({"coil": {163: 0, 107: 0}})
    await start(hass, entry)

    assert hass.states.get(HEATING) is not None
    assert hass.states.get(COOLING) is None
    assert hass.states.get(MODE) is None


async def test_the_sources_are_followed_when_they_are_renamed(
    hass: HomeAssistant, entry: MockConfigEntry, entity_registry: er.EntityRegistry
) -> None:
    hass.states.async_remove(PRICES)
    entity_registry.async_get_or_create(
        "sensor", "nordpool", "x", suggested_object_id="prices"
    )
    set_prices(hass)
    await start(hass, entry)

    entity_registry.async_update_entity(PRICES, new_entity_id="sensor.new")
    await hass.async_block_till_done()

    assert entry.options["smart_control"]["price_sensor"] == "sensor.new"
    assert entry.options["room_sensor"] == ROOM


async def test_removing_the_entry_forgets_what_was_stored(
    hass: HomeAssistant, entry: MockConfigEntry, hass_storage: dict[str, Any]
) -> None:
    await start(hass, entry)
    key = f"ecoforest_modbus.{entry.entry_id}"
    assert key in hass_storage

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()

    assert key not in hass_storage
