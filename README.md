# <img src="custom_components/ecoforest_modbus/brand/icon@2x.png" alt="" width="40" align="top"> Ecoforest Modbus for Home Assistant

<!-- ha-marketplace:exclude-start -->
[![Release](https://img.shields.io/github/v/release/christianvaes/homeassistant-ecoforest_modbus)](https://github.com/christianvaes/homeassistant-ecoforest_modbus/releases)
[![Marketplace](https://img.shields.io/badge/Marketplace-default-41BDF5)](https://www.home-assistant.io/integrations/marketplace/)
[![CI](https://github.com/christianvaes/homeassistant-ecoforest_modbus/actions/workflows/ci.yml/badge.svg)](https://github.com/christianvaes/homeassistant-ecoforest_modbus/actions/workflows/ci.yml)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2026.12%2B-18BCF2)](https://www.home-assistant.io)
[![Maintained](https://img.shields.io/badge/Maintained-yes-brightgreen)](https://github.com/christianvaes/homeassistant-ecoforest_modbus/commits/main)
[![Donate](https://img.shields.io/badge/Donate-PayPal-00457C)](https://www.paypal.com/donate/?business=FAQ9J5JDQY7NW&no_recurring=1&currency_code=EUR)
<!-- ha-marketplace:exclude-end -->

Monitor and control your Ecoforest ecoGEO heat pump in Home Assistant,
locally over Modbus.

<img src="images/dashboard.png" alt="A dashboard with the heat output, power, temperatures, hot water, efficiency and the controls of the heat pump">

- **Control**: set the hot water temperature, turn the heat pump, heating or
  cooling on or off, and choose heating, cooling or auto mode.
- **Thermostat**: set a room temperature and Home Assistant turns on the
  heating or cooling until it is reached.
- **Temperatures**: follow the outdoor, supply, return, hot water and brine
  temperatures, and the heating pressure.
- **Status**: see whether it is heating, making hot water, cooling or
  defrosting, and why it has an alarm.
- **Energy**: follow the power and heat output, the efficiency now and over
  the year, and the energy of the last 12 months.
- **Fine-tune**: adjust the heating curve, make it warmer or cooler, and set
  the cooling temperature.
- **Heating curve image**: see your heating curve with the current supply
  target on it.

Unofficial, not affiliated with Ecoforest.

<img src="images/device-page.png" alt="The device page with the sensors of the heat pump" width="500">

## What you need

| Heat pump | Status |
|---|---|
| ecoGEO B4 3-12 with an air unit | Tested |
| Other ecoGEO 1-6, 1-9, 3-12 and 5-22, with an air unit or a ground loop | Should work |
| ecoGEO HP and ecoAIR | Not supported |

- An RS485 to Ethernet gateway with a fixed IP address. Tested with the
  Waveshare RS485 TO POE ETH (B).
- An RS485 card in the heat pump. The built-in port (BMS2) is usually taken by
  the thermostat (th-Touch or th-Tune) or an EasyNet module, so the card adds
  a second port. Not needed if BMS2 is free. Tested with the Carel PCOS004850.
- Home Assistant 2026.12.0 or newer.

My [step-by-step guide](https://cvaes.nl/blog/local-control-of-my-ecoforest-heat-pump-with-modbus-and-home-assistant)
shows how to fit the RS485 card and set up the gateway and the heat pump.

## Installation

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=christianvaes&repository=homeassistant-ecoforest_modbus&category=integration)

Install *Ecoforest Modbus* from the Marketplace. The setup asks for the IP
address of the gateway. Leave the advanced settings as they are, unless you
changed the port on the gateway or the Modbus address on the heat pump. You can
also choose a room sensor there for the [thermostat](#thermostat).

Closed the setup? Start it again:

[![Open your Home Assistant instance and start setting up Ecoforest Modbus.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=ecoforest_modbus)

## Entities

The values update every 5 seconds.

| Sensor | Description |
|---|---|
| Outdoor temperature | Measured by the outdoor sensor of the heat pump |
| Heating supply / return temperature | Water going to and coming back from your floor heating or radiators |
| Heating supply target | The supply temperature the heating curve asks for now |
| Hot water temperature | Temperature in the hot water tank |
| Brine in / out temperature | Fluid between the heat pump and the air unit or ground loop |
| Heating circuit pressure | In bar. Too low? Top up the heating system |
| Power consumption | Electricity the heat pump uses, in W |
| Heat output / cooling output | Heat or cooling it delivers, in W |
| Current heating efficiency (COP) / cooling efficiency (EER) | Efficiency now. A COP of 5 means 5 kW of heat from 1 kW of electricity |
| Yearly efficiency (SPF) | Efficiency over the year, of heating and cooling combined |
| Compressor speed | In rpm, 0 when the compressor is off |
| Activity | Idle, Heating, Hot water, Cooling or Defrosting |
| Alarm | On when the heat pump has an alarm |
| Alarm cause | What the alarm is about. Shows *Other* for an alarm the integration does not know. The display of the heat pump then tells you which one |

Under *Diagnostic*: brine pressure, compressor running hours and starts, heat,
cooling and electricity of the last 12 months, the season (winter or summer)
and the image *Heating curve*.

## How the heat pump works

Your thermostat decides when to heat or cool, and so can the
[thermostat of this integration](#thermostat). Switching the heat pump on or
choosing a mode does not start it. When heating, the heat pump sets the water
temperature with its heating curve. Hot water heats by itself when the tank
drops a few degrees below the temperature you set.

## Controlling the heat pump

| Entity | What you can do |
|---|---|
| Hot water | Set the tank temperature and turn hot water on or off |
| Heating | Turn heating on or off. Turn it off while electricity is expensive, for example. Hot water keeps working |
| Cooling | Turn cooling on or off. Only when the heat pump can cool |
| Heat pump | Off, on or emergency. Emergency heats with the electric heater only, which costs several times more |
| Operating mode | Heat, cool or auto. In auto the heat pump chooses by the outdoor temperature |
| Heating curve correction | Make the whole curve −4, −2, 0, +2 or +4 °C warmer or cooler |
| Cooling supply temperature | How cold the water for cooling is. Keep it above the dew point, or water condenses on the floor. You can follow the dew point with an automation. Only when the heat pump cools with a fixed temperature |

Turning *Heating* or *Cooling* on does not start the heat pump. It starts when a
thermostat asks for it. When *Heating* is off, the heat pump does not heat for any
thermostat, also not for a wired one. If Home Assistant stops while it is off,
your house can get cold until you turn it on again. Does a price schedule already
block heating? Then use that or your own automation, not both.

The heating and cooling settings are for the first heating group (DG1). The
extra groups SG2 to SG4 are currently not supported.

A thermostat, app or cloud integration can change the same settings. The
last change wins, so let one of them own each setting.

You only see the settings that apply to how your heat pump is set up. When
the setup changes, the settings follow within a minute.

### Heating curve

The heating curve sets the supply temperature from the outdoor temperature.
When it is as cold as the external point or colder, the supply is at the
highest point. As it gets warmer, the supply drops in a straight line. At the
range point it stops dropping. The range point is both an outdoor and a supply
temperature: at 21 °C outside, a range point of 21 °C means 21 °C supply.
The correction moves the whole curve up or down.

The settings are under *Configuration* and off until you turn them on.

| Setting | What it does |
|---|---|
| Heating curve highest point | The highest supply temperature |
| Heating curve external point | The outdoor temperature from which the highest point applies |
| Heating curve range point | The outdoor temperature where the supply stops dropping |
| Heating fixed supply temperature | Used instead of a curve, if your heat pump heats with a fixed temperature |

<img src="images/heating-curve.png" alt="The heating curve image: flat at 42 °C up to 0 °C outdoor, then down to 21 °C at 21 °C outdoor, with the current target of 34 °C on the curve" width="500">

The image *Heating curve* shows your curve, with a blue dot for the current
supply target.

Download the diagnostics before you change anything (see
[Troubleshooting](#troubleshooting)). They hold all current settings.

## Thermostat

Use Home Assistant as the thermostat for your heat pump. Set a room temperature
and Home Assistant turns on the heating or cooling until the desired temperature
is reached.

Use it next to your current thermostat or as a replacement. If you use both, the
heat pump heats when one of them asks for heat. Do you have a th-Touch?
See [Known limitations](#known-limitations) first.

It is disabled by default. To set it up:

1. On the display of the heat pump, go to the installer menu, *Remote
   control*, and turn on *BMS remote control*.
2. In Home Assistant, go to *Settings → Devices & services → Ecoforest
   Modbus → Configure* and choose a room sensor that reports at least once an
   hour. Does it read too high or too low? Fill in a correction.
3. Open the thermostat on the device page, turn it on and choose a temperature.
   The heat pump can take a few minutes to start.

To stop using it, turn the thermostat off.

Good to know:

- While it is on, it heats in winter and cools in summer, if your heat pump can
  cool. With *Operating mode* on auto, the heat pump switches between the two by
  itself. There is one temperature for both.
- Don't want heating or cooling? Turn the thermostat off or change the
  temperature.
- Heating starts at 0.2 °C below the temperature you set, cooling at 0.2 °C
  above it.
- Heating uses your heating curve or *Heating fixed supply temperature*. The
  water temperature from the curve follows the weather, also while heating.
  Cooling uses *Cooling supply temperature*.
- The thermostat shows idle when the heat pump is busy with hot water or is
  blocked, for example by a price schedule or because *Heating* or *Cooling* is
  off.
- It stops when the room sensor is unavailable or sends nothing for 2 hours.
- If Home Assistant stops while the thermostat is heating or cooling, the heat
  pump keeps going until Home Assistant is back.
- Replacing a wired thermostat? Check *Heating relay thermostats* in the
  installer menu. If DG1 is set to NC, change it to NO. With NC and no
  thermostat connected, the heat pump keeps heating.

## Energy dashboard

The heat pump has no energy counter that only goes up. Make one with an
*Integral sensor* helper on *Power consumption*: method *Left Riemann sum*,
metric prefix *k*, time unit *Hours*. Add it to the Energy dashboard as an
individual device. The heat pump reports 0 W in standby, so a separate
energy meter measures a little more.

## Known limitations

- The room temperature of a th-Touch or other wired thermostat cannot be
  read. The thermostat of this integration uses a sensor of your choice.
- A th-Touch can overwrite the water temperature set by the thermostat of this
  integration, even when the th-Touch does not ask for heat. The water can then
  stay cooler than your heating curve.

## Troubleshooting

| Problem | What to do |
|---|---|
| No answer from the heat pump | Check the settings of the gateway and the heat pump against the [guide](https://cvaes.nl/blog/local-control-of-my-ecoforest-heat-pump-with-modbus-and-home-assistant). Still nothing? Swap the two data wires on the gateway |
| A device answers, but it is not an Ecoforest ecoGEO | The gateway is wired to another device, or the Modbus address is wrong |
| Values jump or drop out | Connect only one program to the gateway at a time |
| The gateway has a new IP address | Choose *Reconfigure* under *Settings → Devices & services → Ecoforest Modbus* (⋮) |
| A setting shows *unknown* | The heat pump holds a value outside the known range. Change it on the heat pump |
| Repair *Turn on BMS remote control* | The heat pump ignores the thermostat. Turn on BMS remote control as described under [Thermostat](#thermostat) |

To report a problem, choose *Download diagnostics* in the menu of the
integration and add the file to an
[issue](https://github.com/christianvaes/homeassistant-ecoforest_modbus/issues).
It contains no IP address.

## Removing the integration

Delete it under *Settings → Devices & services*. The heat pump keeps its
current settings. Did you use the thermostat? Turn it off first, and turn *BMS
remote control* off again on the heat pump.

## Support the project

Star this repository or [buy me a coffee](https://www.paypal.com/donate/?business=FAQ9J5JDQY7NW&no_recurring=1&currency_code=EUR).
