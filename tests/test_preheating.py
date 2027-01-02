"""Preheating and precooling: learning, the hours, the demand and the chart."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from typing import Any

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
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
    mock_restore_cache_with_extra_data,
)

from custom_components.ecoforest_modbus.const import SCAN_INTERVAL
from custom_components.ecoforest_modbus.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.ecoforest_modbus.ecoforest import Season
from custom_components.ecoforest_modbus.preheating import Extra
from custom_components.ecoforest_modbus.settings import unique_id

from .test_smart_control import (
    COOLING,
    HEATING,
    OPTIONS,
    PRICES,
    ROOM,
    WEATHER,
    at,
    quarters,
    set_prices,
    set_room,
    start,
    turn,
)

THERMOSTAT = "climate.ecoforest_ecogeo_thermostat"
DEMAND, HEATING_SUPPLY, COOLING_SUPPLY = 5224, 135, 139
HEATS, COOLS = 73, 66
"""The coils that are 0 while the th-Touch asks for heat or for cooling."""
NOW = datetime(2026, 12, 29, 12, tzinfo=UTC)

type Run = Callable[..., Awaitable[None]]


def chosen(*, preheating: bool = True, precooling: bool = True) -> dict[str, Any]:
    """The options with these checkboxes."""
    options = deepcopy(OPTIONS)
    options["smart_control"] |= {"preheating": preheating, "precooling": precooling}
    return options


def known(
    *stops: float, asked: datetime | None = None, **more: Any
) -> dict[str, dict[str, Any]]:
    """What was learned before, the same for heating and cooling."""
    moment = (asked or at("0:00")).isoformat()
    extra = {
        "sensor": ROOM,
        "correction": 0.0,
        "stops": list(stops),
        "th_touch_asked": moment,
        "thermostat_asked": None,
        "done": [],
        **more,
    }
    return {"heating_by_price": extra, "cooling_by_price": deepcopy(extra)}


@pytest.fixture
async def forecast(hass: HomeAssistant) -> dict[int, tuple[float, float]]:
    """The high and low per day in December, which a test can change."""
    days = {29: (10.0, 4.0), 30: (10.0, 4.0)}

    async def get_forecasts(call: ServiceCall) -> ServiceResponse:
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


@pytest.fixture(autouse=True)
def store(hass_storage: dict[str, Any], mock_config_entry: MockConfigEntry) -> Any:
    """Leave what smart control stored before the start."""

    def leave(extra: dict[str, Any] | None) -> None:
        data = {"prices": {}, "forecast": {}, "day": None, "weather": None}
        key = f"ecoforest_modbus.{mock_config_entry.entry_id}"
        hass_storage[key] = {
            "version": 1,
            "minor_version": 1,
            "key": key,
            "data": data if extra is None else data | {"extra": extra},
        }

    leave(known(20.5, 20.4))
    return leave


@pytest.fixture
async def entry(
    hass: HomeAssistant,
    heat_pump: MockModbusUnit,
    mock_config_entry: MockConfigEntry,
    forecast: dict[int, tuple[float, float]],
    freezer: FrozenDateTimeFactory,
) -> MockConfigEntry:
    """An entry with both chosen, not set up yet. It is 2:30, and 20.5 inside.

    The th-Touch stopped at 20.5 and 20.4. The hours 3-7 are cheap enough.
    """
    heat_pump.load_raw({"holding": {17: 580}, "coil": {HEATS: 1, COOLS: 1}})
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    freezer.move_to(at("2:30"))
    set_prices(hass)
    set_room(hass, 20.5)
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(mock_config_entry, options=chosen())
    return mock_config_entry


@pytest.fixture
def run(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> Run:
    """Let every minute pass until a time."""

    async def until(clock: str, day: int = 29) -> None:
        now = datetime.now(UTC)
        while now < at(clock, day):
            now += timedelta(minutes=1)
            freezer.move_to(now)
            set_room(hass, float(hass.states.get(ROOM).state))
            async_fire_time_changed(hass, now)
            await hass.async_block_till_done(wait_background_tasks=True)

    return until


@pytest.fixture
def jump(hass: HomeAssistant, freezer: FrozenDateTimeFactory, run: Run) -> Run:
    """Go to a time at once, then let two minutes pass."""

    async def to(clock: str, day: int = 29) -> None:
        freezer.move_to(at(clock, day) - timedelta(minutes=2))
        await run(clock, day)

    return to


@pytest.fixture
def summer(heat_pump: MockModbusUnit, forecast: dict[int, tuple[float, float]]) -> None:
    """A warm day, with the heat pump in summer."""
    heat_pump.load_raw({"coil": {127: 1, 128: 0}})
    forecast.update({29: (28.0, 18.0), 30: (28.0, 18.0)})


async def th_touch(
    hass: HomeAssistant, run: Run, heat_pump: MockModbusUnit, coil: int, *, asks: bool
) -> None:
    """Let the th-Touch start or stop asking, and let two minutes pass."""
    heat_pump.load_raw({"coil": {coil: not asks}})
    then = datetime.now(UTC) + timedelta(minutes=2)
    local = then.astimezone(at("0:00").tzinfo)
    await run(f"{local.hour}:{local.minute}", local.day)


def bus(writes: list[WriteEvent]) -> list[tuple[int, int]]:
    """Return the writes for the thermostat, and forget all."""
    found = [(event.address, int(event.values[0])) for event in writes]
    writes.clear()
    return [w for w in found if w[0] in (DEMAND, HEATING_SUPPLY, COOLING_SUPPLY)]


def extra(hass: HomeAssistant, name: str = "preheat") -> tuple[Any, Any]:
    """Return the schedule and the target of now."""
    state = hass.states.get(HEATING if name == "preheat" else COOLING)
    return state.attributes[f"{name}_schedule"], state.attributes[f"{name}_target"]


def stops(entry: MockConfigEntry, key: str = "heating_by_price") -> list[float]:
    """Return the room temperatures it learned."""
    return entry.runtime_data.smart_control.extras[key].stops


# The rules


def winter_and_summer(**more: Any) -> tuple[Extra, Extra]:
    return (
        Extra(Season.WINTER, ROOM, **deepcopy(more)),
        Extra(Season.SUMMER, ROOM, **more),
    )


def test_it_needs_two_stops_and_uses_the_careful_one_of_the_last_five() -> None:
    heating, cooling = winter_and_summer(th_touch_asked=NOW)
    for known_one in (heating, cooling):
        known_one.learn(18)
        assert known_one.base(None, NOW) is None
        for stop in (20.4, 20.5, 20.3, 20.6, 20.4):
            known_one.learn(stop)

    assert (heating.base(None, NOW), cooling.base(None, NOW)) == (20.3, 20.6)


@pytest.mark.parametrize(("hours", "runs"), [(48, True), (49, False)])
def test_two_days_without_a_demand_end_it(hours: int, *, runs: bool) -> None:
    now = NOW + timedelta(hours=hours)
    by_th_touch, _ = winter_and_summer(stops=[20, 20], th_touch_asked=NOW)
    assert (by_th_touch.base(None, now) is not None) is runs
    # The thermostat of this integration has its own demand to look at.
    assert by_th_touch.base(20.0, now) is None

    own, _ = winter_and_summer(thermostat_asked=NOW)
    assert (own.base(20.0, now) == 20.0) is runs
    assert own.base(None, now) is None


@pytest.mark.parametrize(
    ("saving", "warmer", "heating", "cooling"),
    [
        (0.2499, None, 20.4, 19.6),
        (0.25, None, 20.6, 19.4),
        (0.1, -2.9, 20.4, 19.6),
        (0.1, -3.0, 20.6, 19.6),
        (0.1, 3.0, 20.4, 19.4),
        (0.3, -5.0, 20.6, 19.4),
    ],
)
def test_it_gives_more_for_the_price_or_the_weather(
    saving: float, warmer: float | None, heating: float, cooling: float
) -> None:
    assert [
        one.target(20.0, saving=saving, warmer_tomorrow=warmer)
        for one in winter_and_summer()
    ] == [heating, cooling]


def test_it_is_the_same_after_storing() -> None:
    one = Extra(Season.WINTER, ROOM, -1.4, [20.4], NOW, None, {NOW})

    assert Extra.from_stored(Season.WINTER, ROOM, -1.4, one.as_dict()) == one


# Learning


@pytest.mark.parametrize(
    ("coil", "key"), [(HEATS, "heating_by_price"), (COOLS, "cooling_by_price")]
)
async def test_it_learns_when_the_th_touch_stops_asking(
    hass: HomeAssistant,
    *,
    entry: MockConfigEntry,
    heat_pump: MockModbusUnit,
    store: Any,
    run: Run,
    coil: int,
    key: str,
) -> None:
    store(None)  # A file from before 0.10.
    heat_pump.load_raw(
        {"coil": {coil: 0, 127: coil == COOLS, 128: coil == HEATS, 105: 0, 107: 0}}
    )
    await start(hass, entry)
    await run("2:40")
    await th_touch(hass, run, heat_pump, coil, asks=False)
    assert stops(entry, key) == []  # Less than 15 minutes after the start.

    await th_touch(hass, run, heat_pump, coil, asks=True)
    await run("2:50")
    await th_touch(hass, run, heat_pump, coil, asks=False)
    # Heating and cooling are off, as in an expensive hour. It counts.
    assert stops(entry, key) == [20.5]

    await th_touch(hass, run, heat_pump, coil, asks=True)
    set_room(hass, 20.8)
    await th_touch(hass, run, heat_pump, coil, asks=False)
    assert stops(entry, key) == [20.5]  # The sensor just jumped.


async def test_a_stop_around_a_gap_or_without_a_room_does_not_count(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    heat_pump: MockModbusUnit,
    store: Any,
    run: Run,
) -> None:
    store(None)
    heat_pump.load_raw({"coil": {HEATS: 0}})
    await start(hass, entry)
    await run("2:50")
    heat_pump.fail_requests(ModbusTimeoutError())
    await run("2:51")
    heat_pump.fail_requests(None)
    await th_touch(hass, run, heat_pump, HEATS, asks=False)
    assert stops(entry) == []

    await th_touch(hass, run, heat_pump, HEATS, asks=True)
    hass.states.async_set(ROOM, "unavailable")
    heat_pump.load_raw({"coil": {HEATS: 1}})
    async_fire_time_changed(hass, at("2:56"))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert stops(entry) == []


async def test_a_change_of_season_is_not_a_stop(
    hass: HomeAssistant, entry: MockConfigEntry, heat_pump: MockModbusUnit, run: Run
) -> None:
    heat_pump.load_raw({"coil": {HEATS: 0}})
    await start(hass, entry)
    await run("2:50")
    # To summer, and back with a stop shortly after.
    heat_pump.load_raw({"coil": {127: 1, 128: 0, HEATS: 1, COOLS: 0}})
    await run("2:55")
    heat_pump.load_raw({"coil": {127: 0, 128: 1, HEATS: 0, COOLS: 1}})
    await run("3:00")
    await th_touch(hass, run, heat_pump, HEATS, asks=False)
    # And one just before it changes again.
    await th_touch(hass, run, heat_pump, HEATS, asks=True)
    set_room(hass, 20.6)
    await run("3:25")
    await th_touch(hass, run, heat_pump, HEATS, asks=False)
    assert stops(entry) == [20.5, 20.4, 20.6]
    heat_pump.load_raw({"coil": {127: 1, 128: 0}})
    await run("3:30")

    assert stops(entry) == [20.5, 20.4]
    assert stops(entry, "cooling_by_price") == [20.5, 20.4]


# The demand


async def test_it_preheats_past_the_th_touch_in_the_cheap_hours(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    heat_pump: MockModbusUnit,
    run: Run,
    writes: list[WriteEvent],
) -> None:
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    await run("2:59")
    assert extra(hass) == ("3-7", None)
    assert bus(writes) == []

    await run("3:02")
    assert extra(hass) == ("3-7", 20.8)
    assert hass.states.get(HEATING).attributes["preheat_learned"] == 20.4
    assert bus(writes) == [(HEATING_SUPPLY, 373), (DEMAND, 1)]
    thermostat = hass.states.get(THERMOSTAT)
    assert thermostat.state == "off"
    assert thermostat.attributes["hvac_action"] == "off"

    # The th-Touch writes its own supply, and keeps it.
    heat_pump.load_raw({"holding": {HEATING_SUPPLY: 350}})
    await run("3:10")
    assert bus(writes) == []

    set_room(hass, 20.7)
    await run("3:30")
    assert bus(writes) == []
    set_room(hass, 20.8)
    await run("3:50")
    assert bus(writes) == [(DEMAND, 0)]
    set_room(hass, 20.7)
    await run("4:10")
    assert bus(writes) == []
    set_room(hass, 20.5)
    await run("4:30")
    assert bus(writes) == [(HEATING_SUPPLY, 373), (DEMAND, 1)]

    await run("7:02")
    assert bus(writes) == [(DEMAND, 0)]
    assert extra(hass) == ("3-7", None)


@pytest.mark.usefixtures("summer")
async def test_it_precools_the_same_way(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    heat_pump: MockModbusUnit,
    run: Run,
    writes: list[WriteEvent],
) -> None:
    await start(hass, entry)
    await turn(hass, COOLING, "on")
    await run("3:02")
    assert extra(hass, "precool") == ("3-7", 20.1)
    assert hass.states.get(COOLING).attributes["precool_learned"] == 20.5
    assert extra(hass) == (None, None)
    assert bus(writes) == [(COOLING_SUPPLY, 180), (DEMAND, 2)]

    heat_pump.load_raw({"holding": {COOLING_SUPPLY: 170}})
    set_room(hass, 20.2)
    await run("3:30")
    assert bus(writes) == []
    set_room(hass, 20.1)
    await run("3:50")
    assert bus(writes) == [(DEMAND, 0)]


async def test_the_target_of_a_much_cheaper_hour_goes_back_after_it(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    run: Run,
    writes: list[WriteEvent],
) -> None:
    cheap = quarters(29)
    for quarter in cheap[12:16]:
        quarter["value"] = 10
    hass.states.async_set(PRICES, "20", {"raw_today": cheap, "raw_tomorrow": []})
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    await run("3:02")
    assert extra(hass)[1] == 21.0
    set_room(hass, 20.9)
    await run("3:58")
    assert bus(writes)[-1] == (DEMAND, 1)

    await run("4:02")
    assert extra(hass)[1] == 20.8
    assert bus(writes) == [(DEMAND, 0)]


@pytest.mark.parametrize(("tomorrow", "target"), [((7.0, 1.0), 21.0), (None, 20.8)])
async def test_a_colder_day_tomorrow_gives_more(
    hass: HomeAssistant,
    *,
    entry: MockConfigEntry,
    forecast: dict[int, tuple[float, float]],
    jump: Run,
    tomorrow: tuple[float, float] | None,
    target: float,
) -> None:
    del forecast[30]
    if tomorrow is not None:
        forecast[30] = tomorrow
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    await jump("3:02")

    assert extra(hass)[1] == target


async def test_an_expensive_hour_for_comfort_gives_nothing_extra(
    hass: HomeAssistant, entry: MockConfigEntry, run: Run, writes: list[WriteEvent]
) -> None:
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    await run("7:55")
    set_room(hass, 19.4)
    await run("9:00")

    assert hass.states.get("switch.ecoforest_ecogeo_heating").state == "on"
    assert extra(hass)[1] is None
    assert bus(writes)[-1] == (DEMAND, 0)


async def test_no_extra_while_something_is_missing(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    heat_pump: MockModbusUnit,
    run: Run,
    writes: list[WriteEvent],
) -> None:
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    await run("3:02")
    assert bus(writes)[-1] == (DEMAND, 1)

    # The switch.
    await turn(hass, HEATING, "off")
    await run("3:04")
    assert bus(writes) == [(DEMAND, 0)]
    assert extra(hass)[1] is None
    await turn(hass, HEATING, "on")
    await run("3:10")
    assert bus(writes)[-1] == (DEMAND, 1)

    # The room sensor.
    hass.states.async_set(ROOM, "unavailable")
    now = datetime.now(UTC)
    for _ in range(16):
        now += timedelta(minutes=1)
        async_fire_time_changed(hass, now)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert bus(writes) == [(DEMAND, 0)]
    set_room(hass, 20.5)
    await run("3:40")
    assert bus(writes)[-1] == (DEMAND, 1)

    # The season.
    heat_pump.load_raw({"coil": {127: 1, 128: 0}})
    await run("3:41")
    assert bus(writes) == [(DEMAND, 0)]


@pytest.mark.parametrize(
    ("change", "learned"),
    [
        ({"room_correction": -1.0}, [19.5, 19.4]),
        ({"room_sensor": "sensor.other"}, []),
    ],
)
async def test_the_stops_belong_to_the_sensor_and_its_correction(
    hass: HomeAssistant,
    *,
    entry: MockConfigEntry,
    run: Run,
    writes: list[WriteEvent],
    change: dict[str, Any],
    learned: list[float],
) -> None:
    # Too warm to preheat on the old scale, so also on the new one.
    set_room(hass, 20.9)
    hass.states.async_set("sensor.other", "19.0", {"unit_of_measurement": "°C"})
    hass.config_entries.async_update_entry(entry, options=chosen() | change)
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    await run("3:05")

    assert stops(entry) == learned
    assert bus(writes) == []


async def test_a_demand_from_before_a_crash_ends_when_it_is_not_needed(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    heat_pump: MockModbusUnit,
    run: Run,
    writes: list[WriteEvent],
) -> None:
    heat_pump.load_raw({"holding": {DEMAND: 1}})
    await start(hass, entry)
    await run("2:32")

    assert bus(writes) == [(DEMAND, 0)]


@pytest.mark.parametrize("coil", [HEATS, COOLS])
async def test_it_waits_while_the_th_touch_asks(
    hass: HomeAssistant,
    *,
    entry: MockConfigEntry,
    heat_pump: MockModbusUnit,
    forecast: dict[int, tuple[float, float]],
    freezer: FrozenDateTimeFactory,
    run: Run,
    writes: list[WriteEvent],
    coil: int,
) -> None:
    """A demand next to it would take the supply temperature of the th-Touch."""
    if coil == COOLS:
        heat_pump.load_raw({"coil": {127: 1, 128: 0}})
        forecast.update({29: (28.0, 18.0), 30: (28.0, 18.0)})
    heat_pump.load_raw({"coil": {coil: 0}})
    await start(hass, entry)
    await turn(hass, HEATING if coil == HEATS else COOLING, "on")
    await run("3:10")
    assert bus(writes) == []

    # It takes over with the next poll, so the compressor can go on.
    heat_pump.load_raw({"coil": {coil: 1}})
    freezer.tick(SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert bus(writes)[-1] == (DEMAND, 1 if coil == HEATS else 2)

    heat_pump.load_raw({"coil": {coil: 0}})
    freezer.tick(SCAN_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert bus(writes) == [(DEMAND, 0)]


async def test_preheating_goes_on_past_midnight(
    hass: HomeAssistant, entry: MockConfigEntry, jump: Run, run: Run
) -> None:
    """The night starts cheap, and the prices of both days are known."""
    dear = [item | {"value": 30} for item in quarters(30)]
    for quarter in dear[:8]:
        quarter["value"] = 15
    hass.states.async_set(
        PRICES, "20", {"raw_today": quarters(29), "raw_tomorrow": dear}
    )
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    await jump("23:55")
    assert extra(hass)[1] is not None
    hass.states.async_set(PRICES, "20", {"raw_today": dear, "raw_tomorrow": []})
    await run("0:05", 30)
    assert extra(hass)[1] is not None
    assert hass.states.get(HEATING).attributes["preheat_schedule"] == "0-2"


async def test_removing_the_integration_ends_the_demand(
    hass: HomeAssistant, entry: MockConfigEntry, run: Run, writes: list[WriteEvent]
) -> None:
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    await run("3:02")
    bus(writes)

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    assert bus(writes) == [(DEMAND, 0)]


async def test_without_a_normal_demand_it_stops_after_two_days(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    heat_pump: MockModbusUnit,
    store: Any,
    run: Run,
) -> None:
    store(known(20.5, 20.4, asked=at("3:00", 27)))
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    await run("3:02")
    assert extra(hass) == ("3-7", 20.8)
    await run("4:02")
    assert extra(hass)[1] is None

    # It begins again once the th-Touch asks.
    await th_touch(hass, run, heat_pump, HEATS, asks=True)
    assert extra(hass) == ("3-7", None)
    await th_touch(hass, run, heat_pump, HEATS, asks=False)
    assert extra(hass)[1] == 20.8


async def test_with_the_thermostat_on_it_uses_that_target(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    store: Any,
    run: Run,
    writes: list[WriteEvent],
) -> None:
    store(None)
    mock_restore_cache_with_extra_data(
        hass, [(State(THERMOSTAT, "heat"), {"on": True, "target": 20.0, "demand": 0})]
    )
    set_room(hass, 19.9)
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    await run("3:02")
    # Its own demand did not run yet, so the home may need no heat.
    assert extra(hass) == (None, None)
    assert bus(writes) == []

    set_room(hass, 19.8)
    await run("3:20")
    assert extra(hass) == ("3-7", 20.4)
    assert bus(writes) == [(HEATING_SUPPLY, 373), (DEMAND, 1)]
    set_room(hass, 20.2)
    await run("3:50")
    thermostat = entry.runtime_data.smart_control.thermostat
    assert (thermostat.asks_itself, thermostat.gives_extra) == (False, True)
    state = hass.states.get(THERMOSTAT)
    assert state.attributes["temperature"] == 20.0
    assert state.attributes["hvac_action"] == "heating"
    assert bus(writes) == []
    asked = entry.runtime_data.smart_control.extras["heating_by_price"]
    first = asked.thermostat_asked
    await run("5:10")
    # The extra demand does not count as a normal one.
    assert asked.thermostat_asked == first
    set_room(hass, 20.4)
    await run("5:30")
    assert bus(writes) == [(DEMAND, 0)]


async def test_the_repair_issue_stays_between_the_demands(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    heat_pump: MockModbusUnit,
    run: Run,
    issue_registry: ir.IssueRegistry,
) -> None:
    issue = f"bms_remote_control_off_{entry.entry_id}"

    def set_back(event: WriteEvent) -> None:
        if event.address in (DEMAND, HEATING_SUPPLY):
            heat_pump.holding[event.address] = 0

    heat_pump.on_write(set_back)
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    await run("3:02")
    assert issue_registry.async_get_issue("ecoforest_modbus", issue)
    await run("7:05")
    assert issue_registry.async_get_issue("ecoforest_modbus", issue)

    await turn(hass, HEATING, "off")
    await run("7:07")
    assert issue_registry.async_get_issue("ecoforest_modbus", issue) is None


# The chart


async def test_the_hours_that_passed_are_the_ones_that_got_something_extra(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    run: Run,
    jump: Run,
) -> None:
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    # Until 5:00 the th-Touch does not even reach its own temperature.
    set_room(hass, 20.1)
    await run("5:00")
    set_room(hass, 20.5)
    await run("5:59")
    set_room(hass, 20.9)
    await run("7:05")
    assert extra(hass) == ("5-7", None)

    set_prices(hass, tomorrow=True)
    await jump("13:10")
    state = hass.states.get(HEATING)
    allowed = state.attributes["blocks"]
    blocks = state.attributes["preheat_blocks"]
    assert blocks[0] == {
        "start": "2026-12-29T05:00:00+01:00",
        "end": "2026-12-29T07:00:00+01:00",
    }
    assert "2026-12-30" in blocks[-1]["start"]
    for block in blocks:
        assert any(
            a["start"] <= block["start"] and block["end"] <= a["end"] for a in allowed
        )

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(HEATING).attributes["preheat_blocks"] == blocks

    set_prices(hass, 30)
    await jump("0:02", 30)
    assert hass.states.get(HEATING).attributes["preheat_schedule"] == "3-7"
    blocks = hass.states.get(HEATING).attributes["preheat_blocks"]
    assert not [block for block in blocks if "12-29" in block["start"]]


async def test_normal_heating_is_not_shown_as_extra(
    hass: HomeAssistant, entry: MockConfigEntry, heat_pump: MockModbusUnit, run: Run
) -> None:
    """The heat pump makes hot water, so the demand gives nothing extra."""
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    heat_pump.load_raw({"coil": {58: 1}})
    await run("4:05")

    assert extra(hass)[0] == "4-7"


async def test_nothing_is_planned_without_stops(
    hass: HomeAssistant, entry: MockConfigEntry, store: Any, run: Run
) -> None:
    store(known(20.4))
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    await run("3:02")

    assert extra(hass) == (None, None)
    assert hass.states.get(HEATING).attributes["preheat_learned"] is None
    assert hass.states.get(HEATING).attributes["preheat_blocks"] == []
    assert hass.states.get(HEATING).attributes["schedule"] is not None


async def test_it_stays_empty_without_prices(
    hass: HomeAssistant, entry: MockConfigEntry, run: Run
) -> None:
    hass.states.async_set(PRICES, "20", {"raw_today": [], "raw_tomorrow": []})
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    await run("3:02")

    assert extra(hass) == (None, None)


# The settings


@pytest.mark.parametrize("without_sensor", [False, True])
async def test_when_not_chosen_nothing_changes(
    hass: HomeAssistant,
    *,
    entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    run: Run,
    writes: list[WriteEvent],
    without_sensor: bool,
) -> None:
    options = chosen(preheating=without_sensor, precooling=without_sensor)
    if without_sensor:
        del options["room_sensor"]
    hass.config_entries.async_update_entry(entry, options=options)
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    await run("3:10")

    assert set(hass.states.get(HEATING).attributes) >= {"schedule", "blocks"}
    assert not [a for a in hass.states.get(HEATING).attributes if "pre" in a]
    assert bus(writes) == []
    # What it learned stays for when it is chosen again.
    stored = hass_storage[f"ecoforest_modbus.{entry.entry_id}"]["data"]
    assert stored["extra"] == known(20.5, 20.4)


async def test_a_disabled_thermostat_gives_no_extra(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    run: Run,
    writes: list[WriteEvent],
) -> None:
    entity_registry.async_get_or_create(
        "climate",
        "ecoforest_modbus",
        unique_id(entry.entry_id, "thermostat"),
        config_entry=entry,
        disabled_by=er.RegistryEntryDisabler.USER,
    )
    await start(hass, entry)
    await turn(hass, HEATING, "on")
    await run("3:02")

    assert extra(hass) == (None, None)
    assert bus(writes) == []


async def test_the_diagnostics_show_what_was_learned(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    await start(hass, entry)
    result = await async_get_config_entry_diagnostics(hass, entry)

    assert result["extra"]["heating_by_price"]["stops"] == [20.5, 20.4]
    assert ROOM not in str(result)
