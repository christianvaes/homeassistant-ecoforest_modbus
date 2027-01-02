"""Smart control: run in the cheapest hours, and heat or cool by the weather.

Each function has its own switch. The prices and the weather are kept here, so
a restart or a source that is away for a while does not change the schedule.
"""

from __future__ import annotations

from abc import abstractmethod
import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import logging
import math
from typing import TYPE_CHECKING, Any, override

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.components.weather import (
    ATTR_FORECAST_TEMP,
    ATTR_FORECAST_TEMP_LOW,
    ATTR_FORECAST_TIME,
    ATTR_WEATHER_TEMPERATURE_UNIT,
    DOMAIN as WEATHER_DOMAIN,
    SERVICE_GET_FORECASTS,
)
from homeassistant.const import ATTR_ENTITY_ID, EntityCategory, UnitOfTemperature
from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.restore_state import RestoredExtraData, RestoreEntity
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import TemperatureConverter

from .const import (
    CONF_ALWAYS_COOL_ABOVE,
    CONF_ALWAYS_HEAT_BELOW,
    CONF_CHEAPEST_HOURS,
    CONF_COOL_ABOVE,
    CONF_HEAT_BELOW,
    CONF_INSULATION,
    CONF_MINIMUM_TEMPERATURE,
    CONF_NORMAL_TEMPERATURE,
    CONF_PRECOOLING,
    CONF_PREHEATING,
    CONF_PRICE_SENSOR,
    CONF_ROOM_CORRECTION,
    CONF_ROOM_SENSOR,
    CONF_SMART_CONTROL,
    CONF_WEATHER,
    COOLING_BY_PRICE,
    DATA_LEFT_OFF,
    DOMAIN,
    HEATING_BY_PRICE,
    HOT_WATER_BY_PRICE,
    MODE_BY_WEATHER,
)
from .coordinator import ATTEMPTS, EcoforestConfigEntry, EcoforestCoordinator
from .ecoforest import (
    COOLING_ENABLED,
    HEATING_ENABLED,
    HOT_WATER_SETPOINT,
    OPERATING_MODE,
    OperatingMode,
    Register,
    Season,
    SettingValue,
)
from .entity import EcoforestEntity
from .preheating import CHEAPER, Extra
from .room import room_temperature
from .schedule import (
    Hours,
    Insulation,
    as_text,
    blocks,
    cheapest_hours,
    cooling_hours_off,
    heating_hours_off,
    hour_of,
    hourly_prices,
    hours_of_day,
    savings,
)
from .th_touch import StopLearner

if TYPE_CHECKING:
    from .climate import EcoforestThermostat

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1
FORECAST_INTERVAL = timedelta(hours=1)
FORECAST_TIMEOUT = 10
"""Seconds to wait for a forecast, as the switches wait for it too."""
FORECAST_MAX_AGE = timedelta(days=3)
"""How long the last known weather still counts.

Hours off for a mild day must not last into a cold spell.
"""

COMFORT_WAIT = timedelta(minutes=30)
"""How long a room must be too cold or too warm. An open door does not count."""
COMFORT_MARGIN = 0.5
"""The room must get this much better before the price counts again."""


@dataclass(frozen=True, slots=True)
class DayForecast:
    """The highest and lowest outdoor temperature of a day, in °C."""

    high: float
    low: float

    @property
    def mean(self) -> float:
        """The temperature the hours off depend on."""
        return (self.high + self.low) / 2


def read_prices(hass: HomeAssistant, sensor: str) -> dict[datetime, float] | None:
    """Return the price per hour of today and tomorrow from a Nord Pool sensor.

    ``None`` when the sensor has no price list.
    """
    state = hass.states.get(sensor)
    if state is None or not isinstance(state.attributes.get("raw_today"), list):
        return None
    if "raw_tomorrow" not in state.attributes:
        return None
    prices = []
    for item in [
        *state.attributes["raw_today"],
        *(state.attributes["raw_tomorrow"] or []),
    ]:
        try:
            start, value = item["start"], float(item["value"])
            if isinstance(start, str):
                start = dt_util.parse_datetime(start, raise_on_error=True)
            if math.isfinite(value):
                prices.append((dt_util.as_utc(start), value))
        except AttributeError, KeyError, TypeError, ValueError:
            continue  # An hour without a price.
    return hourly_prices(prices)


async def async_read_forecast(
    hass: HomeAssistant, weather: str
) -> dict[date, DayForecast]:
    """Return the days that have a high and a low, none when it goes wrong."""
    try:
        async with asyncio.timeout(FORECAST_TIMEOUT):
            return await _async_read_forecast(hass, weather)
    except Exception as err:
        _LOGGER.debug("No forecast from %s: %r", weather, err)
        return {}


async def _async_read_forecast(
    hass: HomeAssistant, weather: str
) -> dict[date, DayForecast]:
    response = await hass.services.async_call(
        WEATHER_DOMAIN,
        SERVICE_GET_FORECASTS,
        {ATTR_ENTITY_ID: weather, "type": "daily"},
        blocking=True,
        return_response=True,
    )
    state = hass.states.get(weather)
    unit = UnitOfTemperature.CELSIUS
    if state is not None:
        unit = state.attributes.get(ATTR_WEATHER_TEMPERATURE_UNIT, unit)
    found: Any = (response or {}).get(weather) or {}
    days = {}
    for item in found.get("forecast") or []:
        moment = dt_util.parse_datetime(str(item.get(ATTR_FORECAST_TIME)))
        high, low = item.get(ATTR_FORECAST_TEMP), item.get(ATTR_FORECAST_TEMP_LOW)
        if moment is None or high is None or low is None:
            continue
        if not (math.isfinite(high) and math.isfinite(low)):
            continue
        days[dt_util.as_local(moment).date()] = DayForecast(
            *(
                TemperatureConverter.convert(value, unit, UnitOfTemperature.CELSIUS)
                for value in (high, low)
            )
        )
    return days


def smart_functions(options: Mapping[str, Any]) -> list[str]:
    """Return the functions that have what they need, by the key of their switch."""
    smart = options.get(CONF_SMART_CONTROL, {})
    prices, weather = smart.get(CONF_PRICE_SENSOR), smart.get(CONF_WEATHER)
    functions = []
    # The mode comes first, as heating and cooling by price follow the season.
    if weather:
        functions.append(MODE_BY_WEATHER)
    if prices and weather:
        functions += [HEATING_BY_PRICE, COOLING_BY_PRICE]
    if prices:
        functions.append(HOT_WATER_BY_PRICE)
    return functions


def _store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}")


async def async_remove_stored(hass: HomeAssistant, entry_id: str) -> None:
    """Forget the prices and weather of a removed entry."""
    await _store(hass, entry_id).async_remove()


async def async_turn_on_what_was_left_off(coordinator: EcoforestCoordinator) -> None:
    """Turn on what a function turned off before the start.

    It does so itself when it stops, but not in a crash or without an answer
    from the heat pump. A function that is on decides again after this.
    """
    entry = coordinator.config_entry
    for kind in (HeatingByPrice, CoolingByPrice):
        if kind.key in entry.data.get(DATA_LEFT_OFF, []):
            try:
                await coordinator.async_write(kind.target, True)
            except HomeAssistantError as err:
                _LOGGER.warning(
                    "%s left its setting off, turning it on failed: %s", kind.key, err
                )
            else:
                _set_left_off(coordinator, kind.key, left_off=False)


def _set_left_off(
    coordinator: EcoforestCoordinator, key: str, *, left_off: bool
) -> None:
    """Remember whether the function ``key`` turned heating or cooling off."""
    entry = coordinator.config_entry
    keys = set(entry.data.get(DATA_LEFT_OFF, []))
    if left_off != (key in keys):
        coordinator.hass.config_entries.async_update_entry(
            entry, data={**entry.data, DATA_LEFT_OFF: sorted(keys ^ {key})}
        )


class SmartControl:
    """The prices and weather of today, and the clock of the switches."""

    def __init__(self, hass: HomeAssistant, entry: EcoforestConfigEntry) -> None:
        """Use the sources chosen in the options of the entry."""
        self.hass = hass
        self.options: Mapping[str, Any] = entry.options[CONF_SMART_CONTROL]
        self.switches: list[SmartSwitch] = []
        self._store = _store(hass, entry.entry_id)
        self._stored: dict[str, Any] = {}
        self._prices: dict[datetime, float] = {}
        self._forecast: dict[date, DayForecast] = {}
        self._day: date | None = None
        """The day of ``_weather``, which does not change during that day."""
        self._weather: DayForecast | None = None
        self._next_forecast = dt_util.utcnow()
        self.thermostat: EcoforestThermostat | None = None
        """The thermostat of this integration, which gives the extra demand."""
        self.extras: dict[str, Extra] = {}
        """Preheating and precooling when chosen, by the switch they belong to."""
        if sensor := entry.options.get(CONF_ROOM_SENSOR):
            correction = float(entry.options.get(CONF_ROOM_CORRECTION, 0.0))
            for option, key, season in (
                (CONF_PREHEATING, HEATING_BY_PRICE, Season.WINTER),
                (CONF_PRECOOLING, COOLING_BY_PRICE, Season.SUMMER),
            ):
                if self.options.get(option):
                    self.extras[key] = Extra(season, sensor, correction)
        self.savings: dict[str, dict[datetime, float]] = {}
        """How much cheaper each allowed hour is than the ones after it.

        By switch, as far ahead as the prices are known.
        """
        self.warmer_tomorrow: float | None = None
        """How many degrees warmer tomorrow is, ``None`` while not known."""
        self._coordinator = entry.runtime_data

    async def async_start(self) -> CALLBACK_TYPE:
        """Load what was stored and start the clock. Return how to stop it."""
        if (stored := await self._store.async_load()) is not None:
            self._stored = stored
            self._prices = {
                datetime.fromisoformat(hour): price
                for hour, price in stored["prices"].items()
            }
            self._forecast = {
                date.fromisoformat(day): DayForecast(*temperatures)
                for day, temperatures in stored["forecast"].items()
            }
            if stored["day"] is not None:
                self._day = date.fromisoformat(stored["day"])
                self._weather = DayForecast(*stored["weather"])
            for key, extra in self.extras.items():
                if (known := stored.get("extra", {}).get(key)) is not None:
                    self.extras[key] = Extra.from_stored(
                        extra.season, extra.sensor, extra.correction, known
                    )
        await self._async_refresh()
        stop_clock = async_track_time_change(self.hass, self._async_tick, second=0)
        if not self.extras:
            return stop_clock
        learner = StopLearner(
            self._coordinator, self.extras.values(), self._room_average
        )
        stop_following = self._coordinator.async_add_listener(learner.async_follow)

        @callback
        def stop() -> None:
            stop_following()
            stop_clock()

        return stop

    async def _async_tick(self, now: datetime) -> None:
        """Update the sources, then let every switch decide, each minute."""
        for room_switch in self._room_switches:
            room_switch.remember_extra()
        await self._async_refresh()
        for switch in list(self.switches):
            await switch.async_decide()

    async def _async_refresh(self) -> None:
        now, today = dt_util.utcnow(), dt_util.now().date()
        if sensor := self.options.get(CONF_PRICE_SENSOR):
            first = hours_of_day(today, dt_util.get_default_time_zone())[0]
            known = self._prices | (read_prices(self.hass, sensor) or {})
            self._prices = {hour: known[hour] for hour in known if hour >= first}
        if (
            (weather := self.options.get(CONF_WEATHER))
            and now >= self._next_forecast
            and (days := await async_read_forecast(self.hass, weather))
        ):
            # Without an answer it is asked again a minute later.
            self._forecast |= days
            self._next_forecast = now + FORECAST_INTERVAL
        self._forecast = {d: f for d, f in self._forecast.items() if d >= today}
        if self._day != today and today in self._forecast:
            self._day, self._weather = today, self._forecast[today]
        midnight = hours_of_day(today, dt_util.get_default_time_zone())[0]
        for extra in self.extras.values():
            extra.done = {hour for hour in extra.done if hour >= midnight}
        self._plan_extra()
        await self._async_save()

    async def _async_save(self) -> None:
        data = {
            "prices": {hour.isoformat(): p for hour, p in self._prices.items()},
            "forecast": {
                day.isoformat(): [f.high, f.low] for day, f in self._forecast.items()
            },
            "day": None if self._day is None else self._day.isoformat(),
            "weather": self._weather and [self._weather.high, self._weather.low],
        }
        # Also of a function that is not chosen now, so it does not learn again.
        extra = self._stored.get("extra", {}) | self.diagnostics
        if extra:
            data["extra"] = extra
        if data != self._stored:
            self._stored = data
            await self._store.async_save(data)

    @property
    def _room_switches(self) -> list[RoomByPrice]:
        """The switches that can preheat or precool."""
        return [switch for switch in self.switches if isinstance(switch, RoomByPrice)]

    def _room_average(self) -> float | None:
        """Return the average room temperature, from the thermostat."""
        return None if self.thermostat is None else self.thermostat.room_average

    @property
    def diagnostics(self) -> dict[str, Any]:
        """What is known about preheating and precooling, by switch."""
        return {key: extra.as_dict() for key, extra in self.extras.items()}

    @property
    def can_give_extra(self) -> bool:
        """True while a function that can preheat or precool is turned on."""
        return any(
            switch.is_on and switch.entity_description.key in self.extras
            for switch in self.switches
        )

    @property
    def extra_target(self) -> float | None:
        """The temperature to preheat or precool to now, ``None`` to do nothing."""
        targets = (switch.extra_target for switch in self._room_switches)
        return next((target for target in targets if target is not None), None)

    def _plan_extra(self) -> None:
        """Work out the cheap hours for preheating and precooling.

        Once a minute, so a source that answers slowly around midnight does not
        end a demand.
        """
        self.savings = {}
        for function in self.extras:
            if (hours := self.hours(function)) is not None:
                tomorrow = self.hours(function, tomorrow=True) or frozenset()
                self.savings[function] = savings(self._prices, hours | tomorrow)
        today = self.weather_today
        tomorrow_weather = self._forecast.get(dt_util.now().date() + timedelta(days=1))
        self.warmer_tomorrow = None
        if today is not None and tomorrow_weather is not None:
            self.warmer_tomorrow = tomorrow_weather.mean - today.mean

    @property
    def weather_today(self) -> DayForecast | None:
        """The forecast of today, ``None`` while it is not known."""
        return self._weather if self._day == dt_util.now().date() else None

    def _outdoor(self, day: date) -> float | None:
        """Return the mean temperature of a day, or of the nearest known day."""
        if day != dt_util.now().date() and day in self._forecast:
            return self._forecast[day].mean
        if (
            self._weather is not None
            and self._day is not None
            and dt_util.now().date() - self._day <= FORECAST_MAX_AGE
        ):
            return self._weather.mean
        if self._forecast:
            return self._forecast[min(self._forecast)].mean
        return None

    @property
    def _insulation(self) -> Insulation:
        return Insulation(self.options.get(CONF_INSULATION, Insulation.NORMAL))

    def hours(self, function: str, *, tomorrow: bool = False) -> Hours | None:
        """Return the hours ``function`` may run today or tomorrow.

        ``None`` while the prices or the weather are not known.
        """
        day = dt_util.now().date() + timedelta(days=tomorrow)
        hours = hours_of_day(day, dt_util.get_default_time_zone())
        if any(hour not in self._prices for hour in hours):
            return None
        prices = {hour: self._prices[hour] for hour in hours}
        if function == HOT_WATER_BY_PRICE:
            count = self.options[CONF_CHEAPEST_HOURS]
            return cheapest_hours(prices, count)
        if (outdoor := self._outdoor(day)) is None:
            return None
        hours_off = (
            heating_hours_off if function == HEATING_BY_PRICE else cooling_hours_off
        )
        return cheapest_hours(prices, len(hours) - hours_off(outdoor, self._insulation))


def create_switches(coordinator: EcoforestCoordinator) -> list[SmartSwitch]:
    """Return a switch for every function that has what it needs."""
    control = coordinator.smart_control
    if control is None:
        return []
    kinds: dict[str, type[SmartSwitch]] = {
        MODE_BY_WEATHER: ModeByWeather,
        HEATING_BY_PRICE: HeatingByPrice,
        COOLING_BY_PRICE: CoolingByPrice,
        HOT_WATER_BY_PRICE: HotWaterByPrice,
    }
    return [
        kinds[key](coordinator, control, key)
        for key in smart_functions(coordinator.config_entry.options)
    ]


class SmartSwitch(EcoforestEntity, SwitchEntity, RestoreEntity):
    """Turns one function on or off. Off until the user turns it on."""

    def __init__(
        self, coordinator: EcoforestCoordinator, control: SmartControl, key: str
    ) -> None:
        """Add the function ``key``."""
        super().__init__(
            coordinator,
            SwitchEntityDescription(
                key=key, translation_key=key, entity_category=EntityCategory.CONFIG
            ),
        )
        self._control = control
        self._on = False
        self._lock = asyncio.Lock()
        self._stopped = False
        self._warned = False

    @override
    async def async_added_to_hass(self) -> None:
        """Restore the last state and start deciding."""
        await super().async_added_to_hass()
        if (extra := await self.async_get_last_extra_data()) is not None:
            self._restore(extra.as_dict())
        self._control.switches.append(self)
        self.async_on_remove(lambda: self._control.switches.remove(self))
        self.async_on_remove(
            self.hass.async_add_shutdown_job(HassJob(self._async_stop))
        )
        await self.async_decide()

    @override
    async def async_will_remove_from_hass(self) -> None:
        """Leave the heat pump in a safe state."""
        await self._async_stop()
        await super().async_will_remove_from_hass()

    @callback
    @override
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """Do nothing, so a new entity id does not interrupt the function."""

    @property
    def is_on(self) -> bool:
        """True while the function is turned on."""
        return self._on

    @override
    async def async_turn_on(self, **kwargs: object) -> None:
        """Turn the function on. It applies at once."""
        self._on = True
        self._start_again()
        await self.async_decide()

    @override
    async def async_turn_off(self, **kwargs: object) -> None:
        """Turn the function off."""
        self._on = False
        await self.async_decide()

    async def async_decide(self) -> None:
        """Set the heat pump when something changed."""
        async with self._lock:
            if not self._stopped:
                await self._async_apply()
        if self.hass is not None:
            self.async_write_ha_state()

    async def _async_stop(self) -> None:
        """Finish a running decision and make no new ones."""
        async with self._lock:
            self._stopped = True

    async def _async_try_write(self, target: Register, value: SettingValue) -> bool:
        """Write, and return whether it worked. The next minute tries again."""
        try:
            await self.coordinator.async_write(target, value)
        except HomeAssistantError as err:
            if not self._warned:
                self._warned = True
                _LOGGER.warning("%s could not set the heat pump: %s", self.name, err)
            return False
        self._warned = False
        return True

    @abstractmethod
    def _restore(self, stored: dict[str, Any]) -> None:
        """Take over the state from before a restart."""

    @abstractmethod
    def _start_again(self) -> None:
        """Forget what was set, so turning it on sets it again."""

    @abstractmethod
    async def _async_apply(self) -> None:
        """Set the heat pump when something changed."""


class ByPriceSwitch(SmartSwitch):
    """Changes one setting in the expensive hours of the day.

    It only writes when its own choice changes. In between, the last change
    wins, also one by the user or another automation.
    """

    _unrecorded_attributes = frozenset({"blocks", "preheat_blocks", "precool_blocks"})

    target: Register
    _cheap: SettingValue
    """The value in the cheap hours, and whenever the function does nothing."""
    _expensive: SettingValue
    _season: Season | None = None
    """The season it works in, ``None`` for the whole year."""
    _set: SettingValue | None = None
    """What this function set last, ``None`` when it set nothing."""
    _set_again = False
    """True when the heat pump may hold something else than ``_set``."""

    @property
    def extra_restore_state_data(self) -> RestoredExtraData:
        """Keep over a restart what this function set."""
        return RestoredExtraData(
            {"on": self._on, "set": self._set, "again": self._set_again}
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The cheap hours of today, to read and as data for a chart.

        The data has tomorrow too, once its prices are known. Both are empty in
        the other season, as the function does nothing then.
        """
        key = self.entity_description.key
        hours = self._control.hours(key)
        in_season = self._season in (None, self.coordinator.data.season)
        if hours is None or not in_season:
            return {"schedule": None, "blocks": []}
        tomorrow = self._control.hours(key, tomorrow=True) or frozenset()
        zone = dt_util.get_default_time_zone()
        return {
            "schedule": as_text(hours, zone),
            "blocks": _for_chart(hours | tomorrow),
        }

    @override
    def _restore(self, stored: dict[str, Any]) -> None:
        self._on, self._set = stored["on"], stored["set"]
        self._set_again = stored["again"]

    @override
    def _start_again(self) -> None:
        self._set_again = True

    @override
    async def _async_apply(self) -> None:
        season = self.coordinator.data.season
        if self._on and self._season is not None and season is None:
            return  # Unknown for a moment, so change nothing.
        if self._on and self._season in (None, season):
            wanted = self._cheap if self._may_run() else self._expensive
        elif self._set in (None, self._cheap):
            self._set = None
            return
        else:
            wanted = self._cheap
        if wanted == self._set and not self._set_again:
            return
        if await self._async_try_write(self.target, wanted):
            self._set, self._set_again = wanted, False
        elif wanted == self._expensive:
            # Only the answer may be lost, so this must be undone later.
            self._set, self._set_again = wanted, True

    def _may_run(self) -> bool:
        """Tell whether this hour is cheap. Without a schedule every hour is."""
        hours = self._control.hours(self.entity_description.key)
        return hours is None or hour_of(dt_util.utcnow()) in hours


def _for_chart(hours: Hours) -> list[dict[str, str]]:
    """Return the blocks of these hours in local time, as data for a chart."""
    zone = dt_util.get_default_time_zone()
    return [
        {
            "start": start.astimezone(zone).isoformat(),
            "end": end.astimezone(zone).isoformat(),
        }
        for start, end in blocks(hours)
    ]


class HotWaterByPrice(ByPriceSwitch):
    """Heat the tank in the cheapest hours, and let it cool down after that.

    Nothing is set when it stops, so a restart does not heat the tank.
    """

    target = HOT_WATER_SETPOINT

    def __init__(
        self, coordinator: EcoforestCoordinator, control: SmartControl, key: str
    ) -> None:
        """Use the temperatures from the options."""
        super().__init__(coordinator, control, key)
        self._cheap = control.options[CONF_NORMAL_TEMPERATURE]
        self._expensive = control.options[CONF_MINIMUM_TEMPERATURE]


class RoomByPrice(ByPriceSwitch):
    """Turn heating or cooling off in the expensive hours.

    A room that is too cold or too warm goes before the price. In the hours that
    are cheaper than the ones after it, it can preheat or precool.
    """

    key: str
    _extra_name: str
    """The start of the names of the attributes for preheating or precooling."""
    _cheap = True
    _expensive = False
    _colder_is_worse: bool
    _limit: float | None = None
    _beyond_since: datetime | None = None
    _comfort = False

    @override
    def _restore(self, stored: dict[str, Any]) -> None:
        super()._restore(stored)
        # Heating or cooling was turned on when it stopped, or may be off after
        # a crash. Decide again.
        self._start_again()

    @override
    async def _async_apply(self) -> None:
        # Also while it is off or out of season, so the half hour is right.
        too_long = self._beyond_the_limit_too_long()
        self._comfort = too_long or (self._comfort and not self._comfortable())
        await super()._async_apply()
        self._remember()

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """The cheap hours, and the hours that get something extra.

        The hours of today that have passed are only the ones that really got it.
        """
        attributes = super().extra_state_attributes
        extra = self._control.extras.get(self.key)
        if extra is None:
            return attributes
        hours: Hours = frozenset()
        if self.coordinator.data.season is self._season:
            hours = frozenset(extra.done | self._extra_savings().keys())
        zone = dt_util.get_default_time_zone()
        today = hours.intersection(hours_of_day(dt_util.now().date(), zone))
        return attributes | {
            f"{self._extra_name}_schedule": as_text(today, zone) or None,
            f"{self._extra_name}_blocks": _for_chart(hours),
            f"{self._extra_name}_target": self.extra_target,
            f"{self._extra_name}_learned": extra.learned,
        }

    def _extra_base(self) -> float | None:
        """Return where the normal thermostat stops, ``None`` to give no extra."""
        extra = self._control.extras.get(self.key)
        thermostat = self._control.thermostat
        if (
            extra is None
            or thermostat is None
            or not self._on
            or self.coordinator.data.season is not self._season
        ):
            return None
        return extra.base(thermostat.own_target, dt_util.utcnow())

    def _extra_savings(self) -> dict[datetime, float]:
        """Return the hours from now on that get something extra."""
        if self._extra_base() is None:
            return {}
        now = hour_of(dt_util.utcnow())
        return {
            hour: saving
            for hour, saving in self._control.savings.get(self.key, {}).items()
            if hour >= now and saving >= CHEAPER
        }

    @property
    def extra_target(self) -> float | None:
        """The temperature to preheat or precool to now, ``None`` to do nothing.

        It waits while the th-Touch asks. A demand next to it would take the lower
        supply temperature of the th-Touch instead of the one of the heat pump.
        """
        thermostat, base = self._control.thermostat, self._extra_base()
        saving = self._extra_savings().get(hour_of(dt_util.utcnow()))
        if thermostat is None or base is None or saving is None:
            return None
        extra = self._control.extras[self.key]
        if thermostat.own_target is None and extra.th_touch_asks(self.coordinator.data):
            return None
        return extra.target(
            base, saving=saving, warmer_tomorrow=self._control.warmer_tomorrow
        )

    @callback
    def remember_extra(self) -> None:
        """Remember who asked in the past minute, and whether it was extra."""
        extra = self._control.extras.get(self.key)
        reading = self.coordinator.data
        if (
            extra is None
            or not self.coordinator.last_update_success
            or reading.season is not self._season
        ):
            return
        hour = hour_of(dt_util.utcnow() - timedelta(minutes=1))
        if extra.th_touch_asks(reading):
            extra.th_touch_asked = hour
        if (thermostat := self._control.thermostat) is None:
            return
        if thermostat.asks_itself:
            extra.thermostat_asked = hour
        base, room = self._extra_base(), thermostat.room_average
        if (
            thermostat.gives_extra
            and base is not None
            and room is not None
            and round(extra.past(room, base), 2) >= 0
        ):
            extra.done.add(hour)

    def _remember(self) -> None:
        _set_left_off(self.coordinator, self.key, left_off=self._set is False)

    @override
    def _may_run(self) -> bool:
        if super()._may_run():
            self._comfort = False
            return True
        return self._comfort

    def _worse_by(self) -> float | None:
        """Return how far the room is beyond the limit, negative when it is fine."""
        room = room_temperature(self.hass, self.coordinator.config_entry.options)
        if room is None or self._limit is None:
            return None
        worse = self._limit - room if self._colder_is_worse else room - self._limit
        return round(worse, 2)

    def _beyond_the_limit_too_long(self) -> bool:
        worse, now = self._worse_by(), dt_util.utcnow()
        if worse is None or worse <= 0:
            self._beyond_since = None
            return False
        self._beyond_since = self._beyond_since or now
        return now - self._beyond_since >= COMFORT_WAIT

    def _comfortable(self) -> bool:
        worse = self._worse_by()
        return worse is None or worse <= -COMFORT_MARGIN

    @override
    async def _async_stop(self) -> None:
        """Turn heating or cooling on again, as nothing else would."""
        async with self._lock:
            self._stopped = True
            for _ in range(ATTEMPTS):
                if self._set is False and await self._async_try_write(
                    self.target, True
                ):
                    self._set = None
            self._remember()


class HeatingByPrice(RoomByPrice):
    """Turn heating off in the expensive hours, in winter."""

    key = HEATING_BY_PRICE
    _extra_name = "preheat"
    target = HEATING_ENABLED
    _season = Season.WINTER
    _colder_is_worse = True

    def __init__(
        self, coordinator: EcoforestCoordinator, control: SmartControl, key: str
    ) -> None:
        """Use the limit from the options."""
        super().__init__(coordinator, control, key)
        self._limit = control.options.get(CONF_ALWAYS_HEAT_BELOW)


class CoolingByPrice(RoomByPrice):
    """Turn cooling off in the expensive hours, in summer."""

    key = COOLING_BY_PRICE
    _extra_name = "precool"
    target = COOLING_ENABLED
    _season = Season.SUMMER
    _colder_is_worse = False

    def __init__(
        self, coordinator: EcoforestCoordinator, control: SmartControl, key: str
    ) -> None:
        """Use the limit from the options."""
        super().__init__(coordinator, control, key)
        self._limit = control.options.get(CONF_ALWAYS_COOL_ABOVE)


class ModeByWeather(SmartSwitch):
    """Choose heating or cooling once a day, from the forecast of that day."""

    _chosen: str | None = None
    """The day of the last choice."""

    @property
    def extra_restore_state_data(self) -> RestoredExtraData:
        """Keep the day over a restart, so a day is never chosen twice."""
        return RestoredExtraData({"on": self._on, "chosen": self._chosen})

    @override
    def _restore(self, stored: dict[str, Any]) -> None:
        self._on, self._chosen = stored["on"], stored["chosen"]

    @override
    def _start_again(self) -> None:
        self._chosen = None

    @override
    async def _async_apply(self) -> None:
        today = dt_util.now().date().isoformat()
        weather = self._control.weather_today
        if not self._on or self._chosen == today or weather is None:
            return
        mode = self._mode_for(weather)
        if mode is None or await self._async_try_write(OPERATING_MODE, mode):
            self._chosen = today

    def _mode_for(self, weather: DayForecast) -> OperatingMode | None:
        """Return the mode, ``None`` to leave it. The minimum comes first."""
        options = self._control.options
        if weather.low < options[CONF_HEAT_BELOW]:
            return OperatingMode.HEAT
        if weather.high > options[CONF_COOL_ABOVE]:
            return OperatingMode.COOL
        return None
