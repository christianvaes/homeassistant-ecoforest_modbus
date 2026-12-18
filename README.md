# <img src="custom_components/ecoforest_modbus/brand/icon@2x.png" alt="" width="40" align="top"> Ecoforest Modbus for Home Assistant

<!-- ha-marketplace:exclude-start -->
[![Release](https://img.shields.io/github/v/release/christianvaes/homeassistant-ecoforest_modbus)](https://github.com/christianvaes/homeassistant-ecoforest_modbus/releases)
[![Marketplace](https://img.shields.io/badge/Marketplace-default-41BDF5)](https://www.home-assistant.io/integrations/marketplace/)
[![CI](https://github.com/christianvaes/homeassistant-ecoforest_modbus/actions/workflows/ci.yml/badge.svg)](https://github.com/christianvaes/homeassistant-ecoforest_modbus/actions/workflows/ci.yml)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2026.12%2B-18BCF2)](https://www.home-assistant.io)
[![Maintained](https://img.shields.io/badge/Maintained-yes-brightgreen)](https://github.com/christianvaes/homeassistant-ecoforest_modbus/commits/main)
[![Donate](https://img.shields.io/badge/Donate-PayPal-00457C)](https://www.paypal.com/donate/?business=FAQ9J5JDQY7NW&no_recurring=1&currency_code=EUR)
<!-- ha-marketplace:exclude-end -->

Fully local Home Assistant integration for [Ecoforest](https://ecoforest.com)
ecoGEO heat pumps. It reads the heat pump directly over your home network,
without the cloud, and updates every 5 seconds.

<img src="images/dashboard.png" alt="A dashboard with the heat output, power, temperatures, hot water, efficiency and the controls of the heat pump">

Features:

- **Control**: set the hot water temperature and turn hot water on or off.
  Switch the heat pump off, on or to emergency mode, and choose heat, cool or
  auto mode.
- **Status**: see if it is heating, making hot water, cooling or idle, and
  get an alarm when something is wrong.
- **Power and efficiency**: see the power it uses, the heat or cooling it
  delivers, and the efficiency now and over the year.
- **Temperatures and pressure**: see the outdoor, heating, hot water and
  brine temperatures, and the heating pressure.
- **Counters**: see the total running hours and starts of the compressor,
  and the energy of the last 12 months.

Unofficial, not affiliated with Ecoforest. Use at your own risk.

This is not the `ecoforest` integration that comes with Home Assistant. That
one is for Ecoforest stoves.

<img src="images/device-page.png" alt="The device page with the sensors of the heat pump" width="500">

## What you need

| Heat pump | Status |
|---|---|
| ecoGEO B4 3-12 with an air unit | Tested |
| Other ecoGEO 1-6, 1-9, 3-12 and 5-22, with an air unit or a ground loop | Should work |
| ecoGEO HP and ecoAIR | Not supported |

- **An RS485 to Ethernet gateway.** It connects the heat pump to your
  network. Tested with the **Waveshare RS485 TO POE ETH (B)**.
- **Optional: an RS485 card** that you fit inside the heat pump. It adds a
  second Modbus port. You only need it if the built-in port (J11 BMS2) is
  already in use, for example by a thermostat. Tested with the **Carel
  PCOS004850**.
- **A fixed IP address for the gateway**, for example with a reservation in
  your router.
- **Home Assistant 2026.12.0 or newer.**

My [step-by-step guide](https://cvaes.nl/blog/local-control-of-my-ecoforest-heat-pump-with-modbus-and-home-assistant)
shows how to fit the card, wire the gateway and set up the gateway and the
heat pump.

Cooling has not been tested yet. Have another model? Open an issue with the
diagnostics (see [Troubleshooting](#troubleshooting)).

## Installation

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=christianvaes&repository=homeassistant-ecoforest_modbus&category=integration)

1. Click the button above. Or open *Settings → Marketplace* and search for
   *Ecoforest Modbus*. The first time, Home Assistant asks you to connect
   your GitHub account.
2. Choose *Install*, check the version and choose *Install* again.
3. The setup opens. Enter the IP address of the gateway and choose *Submit*.
   Closed it? Start the setup again with this button:

[![Open your Home Assistant instance and start setting up Ecoforest Modbus.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=ecoforest_modbus)

Leave the advanced settings as they are, unless you changed the port on the
gateway or the address on the heat pump.

After an update, restart Home Assistant. A repair under *Settings → System →
Repairs* does it for you.

## Entities

You get one device, *Ecoforest ecoGEO*.

| Sensor | What it shows |
|---|---|
| Outdoor temperature | Measured by the outdoor sensor of the heat pump |
| Heating supply temperature | Water going to your floor heating or radiators |
| Heating return temperature | Water coming back to the heat pump |
| Heating supply target | The supply temperature the heating curve asks for. Higher when it is colder outside |
| Hot water temperature | Temperature of the hot water tank |
| Brine in / out temperature | The fluid between the heat pump and the air unit or ground loop |
| Heating circuit pressure | In bar. When it drops too low, top up the heating system |
| Power consumption | Electricity the heat pump uses right now, in W |
| Heat output | Heat it delivers right now to your heating or hot water tank, in W |
| Cooling output | Cooling it delivers right now, in W |
| Current heating efficiency (COP) | Heat output divided by power consumption. A COP of 5 means 5 kW of heat from 1 kW of electricity |
| Current cooling efficiency (EER) | Cooling output divided by power consumption. Like the COP, but for cooling |
| Yearly efficiency (SPF) | The average COP over the year, as on the display of the heat pump |
| Compressor speed | In rpm, 0 when the compressor is off |
| Activity | What it is doing: Idle, Heating, Hot water or Cooling |
| Alarm | On when the heat pump reports an alarm. The display shows which one |

These are under *Diagnostic* on the device page:

| Sensor | What it shows |
|---|---|
| Brine pressure | Pressure of the brine, in bar |
| Compressor running hours | Total since the heat pump was installed |
| Compressor starts | Total since the heat pump was installed |
| Heat, cooling and electricity, last 12 months | In kWh, as counted by the heat pump |

## How the heat pump works

- **Heating and cooling**: your thermostat asks for it when the room is too
  cold or too warm. When heating, the heat pump sets the water temperature
  with its heating curve. You see it as *Heating supply target*.
- **Hot water**: the heat pump heats the tank by itself when it drops a few
  degrees below the temperature you set.

Switching the heat pump on or choosing a mode does not start heating or
cooling. The thermostat decides when.

## Controlling the heat pump

| Entity | What you can do |
|---|---|
| Hot water | Set the tank temperature and turn hot water on or off |
| Heat pump | Switch the heat pump off, on or to emergency mode |
| Operating mode | Choose heat, cool or auto mode. In auto mode the heat pump chooses by itself, based on the outdoor temperature |

You can keep using a thermostat, an app or a cloud integration for the same
heat pump. They can change these settings too. The last change wins.

## Energy dashboard

The heat pump has no energy counter that only goes up. Make one with an
Integral helper:

1. Go to *Settings → Devices & services → Helpers → Create helper →
   Integral sensor*.
2. Choose *Heat output* or *Power consumption* as input.
3. Set *Integration method* to *Left Riemann sum*, *Metric prefix* to *k* and
   *Time unit* to *Hours*.
4. Add the new sensor to the Energy dashboard.

## Known limitations

- The room temperature is measured by the thermostat, not by the heat pump.
  The integration cannot read it.

## Troubleshooting

| Problem | What to do |
|---|---|
| No answer from the heat pump | Check that the IP address and all settings of the gateway and the heat pump are correct. Still nothing? Swap the two data wires on the gateway |
| A device answers, but it is not an Ecoforest ecoGEO | The gateway is wired to another device, or the address on the heat pump is wrong |
| The values jump or drop out | Connect only one program to the gateway at a time. Two programs disturb each other |
| The gateway has a new IP address | Choose *Reconfigure* in the menu of the integration |

**Reporting an issue:**

1. Go to *Settings → Devices & services → Ecoforest Modbus*.
2. In the menu (⋮), choose *Download diagnostics*. This saves a file with the
   values of the heat pump. It contains no IP address.
3. [Open an issue](https://github.com/christianvaes/homeassistant-ecoforest_modbus/issues)
   and add the file.

Can you make the problem happen again? Choose *Enable debug logging* in the
same menu first. Make the problem happen, then choose *Disable debug logging*.
Home Assistant then saves the log as a file. Add it to the issue too.

## Removing the integration

Delete the integration under *Settings → Devices & services*. The heat pump
keeps the settings it has at that moment.

## Support the project

If this integration is useful to you:

- **Star this repository** on GitHub
- [Buy me a coffee](https://www.paypal.com/donate/?business=FAQ9J5JDQY7NW&no_recurring=1&currency_code=EUR)
