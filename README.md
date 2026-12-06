# <img src="custom_components/ecoforest_modbus/brand/icon@2x.png" alt="" width="40" align="top"> Ecoforest Modbus for Home Assistant

<!-- ha-marketplace:exclude-start -->
[![Release](https://img.shields.io/github/v/release/christianvaes/homeassistant-ecoforest_modbus)](https://github.com/christianvaes/homeassistant-ecoforest_modbus/releases)
[![CI](https://github.com/christianvaes/homeassistant-ecoforest_modbus/actions/workflows/ci.yml/badge.svg)](https://github.com/christianvaes/homeassistant-ecoforest_modbus/actions/workflows/ci.yml)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2026.12%2B-18BCF2)](https://www.home-assistant.io)
[![Maintained](https://img.shields.io/badge/Maintained-yes-brightgreen)](https://github.com/christianvaes/homeassistant-ecoforest_modbus/commits/main)
[![Donate](https://img.shields.io/badge/Donate-PayPal-00457C)](https://www.paypal.com/donate/?business=FAQ9J5JDQY7NW&no_recurring=1&currency_code=EUR)
<!-- ha-marketplace:exclude-end -->

Fully local Home Assistant integration for [Ecoforest](https://ecoforest.com)
ecoGEO heat pumps. It reads the heat pump directly over your home network,
without the Ecoforest cloud.

<img src="images/dashboard.png" alt="A dashboard with the heat output, power, temperatures, hot water, efficiency and the controls of the heat pump">

Features:

- **Temperatures and pressure**: outside, the water to and from your heating,
  the hot water tank, the air unit or ground loop, and the heating pressure.
- **Power and efficiency**: how much electricity the heat pump uses, how much
  heat or cooling it delivers, and how efficient it is right now and over the
  year.
- **What the heat pump is doing**: heating, hot water, cooling or nothing, and
  an alarm when something is wrong.
- **Counters**: running hours, number of starts, and the energy of the last
  12 months.
- **Control**: hot water temperature, hot water on or off, the heat pump
  off, on or in emergency mode, and heat, cool or auto.

Unofficial, not affiliated with Ecoforest. Use at your own risk.

This is not the `ecoforest` integration that comes with Home Assistant. That
one is for Ecoforest stoves.

<img src="images/device-page.png" alt="The device page with the sensors of the heat pump" width="500">

## Supported hardware

| Heat pump | Status |
|---|---|
| ecoGEO B4 3-12 with an air unit (software 0.4.52) | Tested |
| ecoGEO 1-6, 1-9, 3-12 and 5-22, with an air unit or a ground loop | Should work |
| ecoGEO HP (12-40, 15-70, 25-100) | Not supported |
| ecoAIR | Not supported |

You also need a small box that connects the heat pump to your network (a
gateway). Tested with the **Waveshare RS485 TO POE ETH (B)**. Similar
gateways should work too.

Control was tested on the same heat pump: hot water temperature, hot water
on and off, and the heat pump on and off. Emergency and cooling have not been
tested yet. Cooling is tested in the first summer.

Have another model? Open an issue with the diagnostics (see
[Troubleshooting](#troubleshooting)).

## Before you start

1. **Connect the heat pump to your network.** The heat pump has no network
   connection of its own. The [hardware guide](docs/hardware-setup.md) shows
   what to buy (about €90), how to wire it and which settings to change.
2. **Give the gateway a fixed IP address**, for example with a reservation in
   your router.
3. **Home Assistant 2026.12.0 or newer.**

## Installation and setup

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=christianvaes&repository=homeassistant-ecoforest_modbus&category=integration)

1. Click the button above. Or open *Settings → Marketplace* in Home Assistant
   and search for *Ecoforest Modbus*.
   Not found yet? Add it with this link:
   `https://github.com/christianvaes/homeassistant-ecoforest_modbus`
2. Choose *Install*. Home Assistant then starts the setup, no restart needed.
3. Enter the IP address of the gateway and choose *Submit*.

You can also start the setup with this button:

[![Open your Home Assistant instance and start setting up Ecoforest Modbus.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=ecoforest_modbus)

| Field | What to enter |
|---|---|
| IP address of the gateway | The address of the gateway, as shown in your router |
| Port (under Advanced) | Leave it at 502 if you followed the hardware guide. Otherwise the port set on the gateway |
| Modbus address (under Advanced) | Leave it at 17, unless you changed it in the menu of the heat pump |

## Entities

You get one device, *Ecoforest ecoGEO*, with these entities.

Entity ids stay English, so a shared automation works in every language.
Names stay English too. States like Heating show in Dutch, German, French or
Spanish.

| Sensor | What it shows |
|---|---|
| Outdoor temperature | The outdoor sensor of the heat pump |
| Heating supply temperature | Water going to your floor heating or radiators |
| Heating return temperature | Water coming back from them |
| Heating supply target | The supply temperature the heating curve asks for right now: higher when it is colder outside, lower when it is warmer. Compare it with Heating supply temperature to see whether the heat pump reaches it |
| Hot water temperature | The hot water tank |
| Brine in temperature | Brine coming in from the air unit or ground loop. Brine is the fluid that runs between the heat pump and its source |
| Brine out temperature | Brine going back to it |
| Heating circuit pressure | Water pressure of the heating circuit, in bar. When it drops too low, the heating system needs topping up |
| Power consumption | Electricity the heat pump uses right now, in W. Your installer decides whether the backup heater and the pumps count too |
| Heat output | Heat it delivers right now, in W |
| Cooling output | Cooling it delivers right now, in W |
| Current heating efficiency (COP) | How efficient heating and hot water are right now: heat output divided by power consumption. A COP of 5 means 5 kW of heat from 1 kW of electricity. Unknown while the compressor is off |
| Current cooling efficiency (EER) | The same for cooling. Unknown while it is not cooling |
| Yearly efficiency (SPF) | How efficient it was over the year, as the heat pump shows on its display |
| Compressor speed | In rpm, 0 when the compressor is off |
| Activity | What it does right now: Idle, Heating, Hot water or Cooling |

| Binary sensor | What it shows |
|---|---|
| Alarm | On while the heat pump reports an alarm. The display of the heat pump shows which one |

| Diagnostic sensor | What it shows |
|---|---|
| Brine pressure | Pressure of the brine circuit, in bar |
| Compressor running hours | How many hours the compressor has run in total |
| Compressor starts | Total number of starts |
| Heat delivered, last 12 months | In kWh, as counted by the heat pump |
| Cooling delivered, last 12 months | In kWh, as counted by the heat pump |
| Electricity used, last 12 months | In kWh, as counted by the heat pump |

## Controlling the heat pump

| Entity | What you can do |
|---|---|
| Hot water | Set the tank temperature (0 to 82 °C). Turn hot water on or off |
| Heat pump | Off, On or Emergency, the same choices as in the app of Ecoforest |
| Operating mode | Heat, Cool or Auto, the same as Verwarming, Koeling and Auto Wp in the app. With Auto the heat pump switches by itself on the outdoor temperature. It only heats or cools when the thermostat asks for it |

Your thermostat and app keep working. The last change wins. If the app uses
energy prices, it sets the hot water temperature again at the next price
change.

## Energy dashboard

The heat pump has no kWh total that only goes up. Make one yourself with the
Integral helper of Home Assistant:

1. Go to **Settings**, **Devices & services**, **Helpers**, **Create helper**,
   **Integral sensor**.
2. Pick **Heat output** (or **Power consumption**) as input sensor.
3. Set **Integration method** to **Left Riemann sum**, **Metric prefix** to **k** and
   **Time unit** to **Hours**.
4. Add the new sensor in the Energy dashboard.

The heat pump reports 0 W in standby, so a kWh meter on the heat pump shows
more than the Power consumption counter, mostly over hours when it is idle.

## Data updates

The values update every 5 seconds.

## Known limitations

- The heating curve, the cooling temperature and preheating cannot be set yet.
- Only the direct heating group (DG1) is shown. The mixing groups SG2 to SG4 are not.
- The heat pump counts energy per month in steps of 100 kWh and has no total
  that only goes up. For the Energy dashboard, see above.
- The room temperature is not available. It is measured by the thermostat, not
  by the heat pump.
- Connect only one Modbus program to the gateway at a time. The gateway sends
  every answer to every program that is connected, so two programs disturb
  each other. A thermostat on the other port of the heat pump is not affected.

## Troubleshooting

| Problem | What to do |
|---|---|
| No answer from the heat pump | 1. Check the IP address of the gateway<br>2. Check the settings of the gateway and the heat pump in the [hardware guide](docs/hardware-setup.md)<br>3. Swap the two data wires on the gateway (485A and 485B) |
| A device answers, but it is not an Ecoforest ecoGEO | The gateway is wired to another device, or the Modbus address is wrong |
| Another integration already uses this gateway | Remove the gateway from the other integration, or give both the same settings |
| The entities are unavailable | The gateway or the heat pump does not answer. They come back by themselves |
| The gateway has a new IP address | Choose *Reconfigure* in the menu of the integration |

**Reporting an issue:** download the diagnostics from the menu of the
integration and add them to the issue. They contain no IP address. If you can
make the problem happen again, turn on debug logging in the same menu first.

## Removing the integration

Delete the integration under *Settings → Devices & services*. The integration
changes nothing on the heat pump, so there is nothing to undo.

## Support the project

If this integration is useful to you:

- **Star this repository** on GitHub
- [Buy me a coffee](https://www.paypal.com/donate/?business=FAQ9J5JDQY7NW&no_recurring=1&currency_code=EUR)
