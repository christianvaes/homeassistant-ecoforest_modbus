"""The thermostat: asks the heat pump for heat or cooling for a room.

It gives a bus demand to the heat pump (group DG1), next to any thermostat
wired to it. Either of them can make it heat. The supply temperature follows
the heating curve of the heat pump, or its fixed heating or cooling supply.

The heat pump has no time limit on a bus demand, so the thermostat sets it
back to 0 whenever it goes away. It needs BMS remote control on.

It also gives the demand for preheating and precooling of smart control, also
while the thermostat itself is off.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import logging
import math
from typing import Any, cast, override

from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    DOMAIN as CLIMATE_DOMAIN,
    ClimateEntity,
    ClimateEntityDescription,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import (
    ATTR_TEMPERATURE,
    PRECISION_TENTHS,
    UnitOfTemperature,
)
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.restore_state import RestoredExtraData, RestoreEntity
from homeassistant.util import dt as dt_util

from .const import (
    CONF_ROOM_SENSOR,
    DOMAIN,
    THERMOSTAT_KEY,
)
from .coordinator import (
    BusOutcome,
    BusResult,
    EcoforestConfigEntry,
    EcoforestCoordinator,
)
from .ecoforest import (
    BUS_COOLING_SUPPLY,
    BUS_DEMAND,
    BUS_HEATING_SUPPLY,
    BUS_SUPPLY_LIMITS,
    ZONE_IDLE_TARGET,
    Activity,
    CurveStart,
    Demand,
    Reading,
    Register,
    Season,
    SettingValue,
    encode,
)
from .entity import EcoforestEntity
from .room import SENSOR_MAX_AGE, RoomAverage, room_temperature

_LOGGER = logging.getLogger(__name__)

# One write at a time, so each one is read back before the next.
PARALLEL_UPDATES = 1

THERMOSTAT = ClimateEntityDescription(
    key=THERMOSTAT_KEY, translation_key=THERMOSTAT_KEY
)

DEFAULT_TARGET = 20.0
MIN_TARGET = 10.0
MAX_TARGET = 30.0
TARGET_STEP = 0.1
HYSTERESIS = 0.2
"""The demand starts this far below the target and stops at the target.

The same as the th-Touch. For cooling it is the other way round.
"""

DECIDE_INTERVAL = timedelta(seconds=60)
"""How often the room temperature is read and a decision is made."""
START_GRACE = SENSOR_MAX_AGE
"""How long after the start the thermostat waits for a first room value."""

ISSUE_BMS_REMOTE_CONTROL = "bms_remote_control_off"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EcoforestConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the thermostat when a room sensor is chosen."""
    if entry.options.get(CONF_ROOM_SENSOR):
        async_add_entities([EcoforestThermostat(entry.runtime_data, THERMOSTAT)])


class EcoforestThermostat(EcoforestEntity, ClimateEntity, RestoreEntity):
    """A room thermostat that asks the heat pump for heat or cooling.

    On heats in winter and cools in summer. One target serves both.
    """

    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_precision = PRECISION_TENTHS
    _attr_target_temperature_step = TARGET_STEP
    _attr_min_temp = MIN_TARGET
    _attr_max_temp = MAX_TARGET
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )

    def __init__(
        self, coordinator: EcoforestCoordinator, description: ClimateEntityDescription
    ) -> None:
        """Use the room sensor chosen in the options of the entry."""
        super().__init__(coordinator, description)
        self._sensor: str = coordinator.config_entry.options[CONF_ROOM_SENSOR]
        self._on = False
        self._target = DEFAULT_TARGET
        self._held = Demand.NONE
        """The demand the dead band keeps, also over a restart."""
        self._extra = Demand.NONE
        """The same for preheating or precooling, not kept over a restart."""
        self._urgent = _urgent(coordinator.data)
        self._started = dt_util.utcnow()
        self._sensor_seen = False
        self._rooms = RoomAverage()
        self._wanted: Demand | None = None
        """The demand of the last decision, ``None`` before the first."""
        self._start: CurveStart | None = None
        """Where a running demand for heat started on the heating curve."""
        self._sent: list[tuple[Register, SettingValue]] = []
        """The last writes, demand last."""
        self._sent_for = coordinator.data
        """The reading those writes were made for."""
        self._timer_only = False
        self._warned: set[str] = set()
        self._task: asyncio.Task[None] | None = None
        self._again = False
        self._removing = False

    @override
    async def async_added_to_hass(self) -> None:
        """Restore the last state and start deciding."""
        await super().async_added_to_hass()
        if (extra := await self.async_get_last_extra_data()) is not None:
            stored = extra.as_dict()
            self._on = stored["on"]
            self._target = stored["target"]
            self._held = stored["demand"]
        if (control := self.coordinator.smart_control) is not None:
            control.thermostat = self
        self.async_on_remove(
            async_track_state_change_event(
                self.hass, [self._sensor], self._on_room_value
            )
        )
        self.async_on_remove(
            async_track_time_interval(self.hass, self._on_timer, DECIDE_INTERVAL)
        )
        self._on_timer(self._started)

    @override
    async def async_will_remove_from_hass(self) -> None:
        """Set the demand back to 0. The heat pump would keep it forever."""
        self._removing = True
        if (control := self.coordinator.smart_control) is not None:
            control.thermostat = None
        if self._task is not None:
            # Let a running write finish, so it cannot land after the 0.
            await asyncio.gather(self._task, return_exceptions=True)
        await self.coordinator.async_end_demand()
        ir.async_delete_issue(self.hass, DOMAIN, self._issue_id)
        await super().async_will_remove_from_hass()

    @callback
    @override
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """Do nothing, so a new entity id does not end a running demand.

        By default Home Assistant removes the entity and adds it again.
        """

    @property
    def extra_restore_state_data(self) -> RestoredExtraData:
        """Keep the target and demand over a restart, and whether it is on."""
        return RestoredExtraData(
            {"on": self._on, "target": self._target, "demand": self._held}
        )

    @property
    def hvac_modes(self) -> list[HVACMode]:
        """Off and the mode the season of the heat pump allows."""
        reading = self.coordinator.data
        if reading.season is Season.WINTER:
            return [HVACMode.OFF, HVACMode.HEAT]
        if reading.season is Season.SUMMER and reading.layout.can_cool:
            return [HVACMode.OFF, HVACMode.COOL]
        return [HVACMode.OFF]

    @property
    def hvac_mode(self) -> HVACMode:
        """The mode of the season while on. Off when the season allows none."""
        return self.hvac_modes[-1] if self._on else HVACMode.OFF

    @property
    def hvac_action(self) -> HVACAction:
        """Heating or cooling only while the heat pump works for this demand.

        Idle while it is blocked, makes hot water, defrosts or heats for another
        thermostat.
        """
        if self.hvac_mode is HVACMode.OFF:
            return HVACAction.OFF
        return self._action_for_demand()

    def _action_for_demand(self) -> HVACAction:
        """Return what the heat pump does for the demand, also while this is off."""
        reading = self.coordinator.data
        if reading.bus_demand != self._wanted:
            return HVACAction.IDLE
        if (
            self._wanted is Demand.HEAT
            and reading.activity is Activity.HEATING
            and reading.zone_target != ZONE_IDLE_TARGET
        ):
            return HVACAction.HEATING
        if self._wanted is Demand.COOL and reading.activity is Activity.COOLING:
            return HVACAction.COOLING
        return HVACAction.IDLE

    @property
    def own_target(self) -> float | None:
        """The target for preheating to go past, ``None`` while this is off."""
        return None if self.hvac_mode is HVACMode.OFF else self._target

    @property
    def room_average(self) -> float | None:
        """The average room temperature of the last 15 minutes."""
        return self._rooms.mean

    @property
    def asks_itself(self) -> bool:
        """True while the thermostat asks, without preheating or precooling."""
        return self._held != Demand.NONE

    @property
    def gives_extra(self) -> bool:
        """True while the heat pump only works for preheating or precooling."""
        return (
            self._extra is not Demand.NONE
            and not self.asks_itself
            and self._action_for_demand() is not HVACAction.IDLE
        )

    @property
    def native_current_temperature(self) -> float | None:
        """The room temperature, with the correction."""
        return self._room()

    @property
    def native_target_temperature(self) -> float:
        """The one target for heating and cooling."""
        return self._target

    @override
    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Choose off, heat or cool."""
        self._on = hvac_mode is not HVACMode.OFF
        self._decide()

    @override
    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Set the target, and the mode when one is given."""
        target: float = kwargs[ATTR_TEMPERATURE]
        # Home Assistant does not check these two.
        if not math.isfinite(target):
            raise ServiceValidationError(
                translation_domain=CLIMATE_DOMAIN,
                translation_key="temp_out_of_range",
                translation_placeholders={
                    "check_temp": str(target),
                    "min_temp": str(MIN_TARGET),
                    "max_temp": str(MAX_TARGET),
                },
            )
        if (mode := kwargs.get(ATTR_HVAC_MODE)) is not None:
            self._valid_mode_or_raise("hvac", mode, self.hvac_modes)
            self._on = mode is not HVACMode.OFF
        self._target = round(target, 1)
        self._decide()

    @override
    async def async_turn_on(self) -> None:
        """Heat in winter, cool in summer."""
        if self.hvac_modes == [HVACMode.OFF]:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="cannot_turn_on"
            )
        await super().async_turn_on()

    @callback
    @override
    def _handle_coordinator_update(self) -> None:
        super()._handle_coordinator_update()
        if (urgent := _urgent(self.coordinator.data)) != self._urgent:
            self._urgent = urgent
            self._decide()

    @callback
    def _on_room_value(self, event: Event[EventStateChangedData]) -> None:
        self.async_write_ha_state()

    @callback
    def _on_timer(self, now: datetime) -> None:
        self._rooms.add(self._room())
        self._decide()

    def _room(self) -> float | None:
        """Return the room temperature in °C with the correction, if usable."""
        return room_temperature(self.hass, self.coordinator.config_entry.options)

    def _wanted_demands(self) -> tuple[Demand, Demand] | None:
        """Decide the demand of the thermostat and the one for preheating.

        ``None`` while it is too early to decide.
        """
        control = self.coordinator.smart_control
        targets = self.own_target, None if control is None else control.extra_target
        if targets == (None, None):
            return Demand.NONE, Demand.NONE
        if (room := self._rooms.mean) is None:
            if self._sensor_seen or dt_util.utcnow() - self._started >= START_GRACE:
                self._warn(
                    "room",
                    "No usable value from %s, so there is no demand",
                    self._sensor,
                )
                return Demand.NONE, Demand.NONE
            return None
        self._sensor_seen = True
        self._warned.discard("room")
        own, extra = targets
        return (
            self._demand_for(own, room, self._held),
            self._demand_for(extra, room, self._extra),
        )

    def _demand_for(self, target: float | None, room: float, held: Demand) -> Demand:
        """Decide the demand for one target, with the dead band."""
        if target is None:
            return Demand.NONE
        demand, short = Demand.HEAT, round(target - room, 2)
        if self.coordinator.data.season is Season.SUMMER:
            demand, short = Demand.COOL, -short
        if short >= HYSTERESIS:
            return demand
        return demand if short > 0 and held == demand else Demand.NONE

    @callback
    def _decide(self) -> None:
        """Decide the demand and start writing when the heat pump differs."""
        if self._removing:
            return
        reading = self.coordinator.data
        demands = self._wanted_demands()
        if demands is not None:
            own, extra = demands
            self._wanted = extra if own is Demand.NONE else own
            if reading.season is not None:
                # An unknown season stops the demand but does not forget it.
                self._held, self._extra = own, extra
        if self._wanted is Demand.NONE and reading.bus_demand == Demand.NONE:
            # No demand wanted and none held: the last one has ended.
            self._start = None
        control = self.coordinator.smart_control
        if not self._on and not (control and control.can_give_extra):
            # Nothing left for the user to repair.
            ir.async_delete_issue(self.hass, DOMAIN, self._issue_id)
            self._warned.discard("refused")
        self.async_write_ha_state()
        if self._wanted is None:
            return
        if self._task is not None and not self._task.done():
            # The running write may change what the heat pump holds, so the
            # newest decision is checked again once it is done.
            self._again = True
            return
        if not _differs(reading, self._writes(reading)):
            return
        self._task = self.hass.async_create_background_task(
            self._async_write(), f"{DOMAIN} thermostat"
        )

    async def _async_write(self) -> None:
        """Write the demand, once more when a newer decision came in meanwhile."""
        while True:
            self._again = False
            result = await self.coordinator.async_write_bus(self._plan)
            self._handle(result)
            if self._removing or not self._again or self._timer_only:
                # After a refusal the timer tries again.
                return

    def _plan(self, reading: Reading) -> list[tuple[Register, SettingValue]]:
        """Give the writes for the latest decision, made under the write lock."""
        self._sent, self._sent_for = self._writes(reading), reading
        if self._sent and self._sent[-1][1] != Demand.NONE:
            # Before the write: the heat pump may take it without an answer.
            self.coordinator.set_demand_written(True)
        return self._sent

    def _writes(self, reading: Reading) -> list[tuple[Register, SettingValue]]:
        """Give the supply first, then the demand. Nothing while waiting."""
        wanted = self._wanted or Demand.NONE
        if wanted is Demand.NONE:
            return _no_demand()
        if (
            not self._on
            and reading.bus_demand == wanted
            and (wanted is Demand.COOL or self._start is not None)
        ):
            # The th-Touch writes the supply too, so next to it the supply is only
            # written at the start of a demand.
            return [(BUS_DEMAND, wanted)]
        if wanted is Demand.COOL:
            target, supply = BUS_COOLING_SUPPLY, reading.cooling_fixed_supply
        elif not reading.layout.heating_curve:
            target, supply = BUS_HEATING_SUPPLY, reading.heating_fixed_supply
        elif self._start is not None:
            target, supply = BUS_HEATING_SUPPLY, self._start.supply_at(reading)
        elif self.coordinator.curve_target_known:
            target, supply = BUS_HEATING_SUPPLY, self.coordinator.curve_target
        elif reading.bus_demand == Demand.HEAT:
            # A demand runs with a supply that is not ours, for example after
            # a restart. It hides the target of the curve, so end it first.
            return _no_demand()
        else:
            # Wait until the heat pump shows the target of its curve again.
            return []
        low, high = BUS_SUPPLY_LIMITS[target]
        if supply is None or not low <= round(supply, 1) <= high:
            self._warn(
                "supply",
                "The supply temperature for the demand is unknown or out of "
                "range, so there is no demand",
            )
            return _no_demand()
        self._warned.discard("supply")
        return [(target, supply), (BUS_DEMAND, wanted)]

    def _handle(self, result: BusResult) -> None:
        """Keep what the heat pump took, and report what went wrong."""
        match result.outcome:
            case BusOutcome.CONFIRMED:
                self._timer_only = False
                self._warned -= {"refused", "write", "supply_write"}
                ir.async_delete_issue(self.hass, DOMAIN, self._issue_id)
                if self._sent[-1][1] != Demand.HEAT:
                    self._start = None
                elif self._start is None:
                    supply = cast(float, self._sent[0][1])
                    self._start = CurveStart.of(self._sent_for, supply)
            case BusOutcome.REFUSED:
                self._timer_only = True
                ir.async_create_issue(
                    self.hass,
                    DOMAIN,
                    self._issue_id,
                    config_entry_id=self.coordinator.config_entry.entry_id,
                    is_fixable=False,
                    severity=ir.IssueSeverity.WARNING,
                    translation_key=ISSUE_BMS_REMOTE_CONTROL,
                )
                self._warn(
                    "refused",
                    "The heat pump did not take the demand. Turn on BMS remote "
                    "control in its installer menu",
                )
            case BusOutcome.FAILED:
                self._warn("write", "Could not write the demand: %s", result.error)
            case BusOutcome.SUPPLY_FAILED:
                self._timer_only = True
                self._warn(
                    "supply_write",
                    "Could not write the supply temperature of the demand: %s",
                    result.error,
                )
            case BusOutcome.NOTHING:
                pass

    @property
    def _issue_id(self) -> str:
        return f"{ISSUE_BMS_REMOTE_CONTROL}_{self.coordinator.config_entry.entry_id}"

    def _warn(self, key: str, message: str, *args: object) -> None:
        """Log a warning once, until the problem has gone."""
        if key not in self._warned:
            self._warned.add(key)
            _LOGGER.warning(message, *args)


def _urgent(reading: Reading) -> tuple[Season | None, bool, bool]:
    """Return the values that cannot wait for the timer when they change.

    A new or unknown season can end or start the demand, and preheating takes over
    when the th-Touch stops.
    """
    return reading.season, reading.th_touch_asks_heat, reading.th_touch_asks_cooling


def _no_demand() -> list[tuple[Register, SettingValue]]:
    return [(BUS_DEMAND, Demand.NONE)]


def _differs(reading: Reading, writes: list[tuple[Register, SettingValue]]) -> bool:
    """Tell whether the heat pump holds other raw values than the writes."""
    held = {
        BUS_DEMAND: reading.bus_demand,
        BUS_HEATING_SUPPLY: reading.bus_heating_supply,
        BUS_COOLING_SUPPLY: reading.bus_cooling_supply,
    }
    return any(encode(target, value) != held[target] for target, value in writes)
