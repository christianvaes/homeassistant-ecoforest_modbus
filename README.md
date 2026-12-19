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
- **Heating and cooling settings**: make the heating curve warmer or cooler,
  change the curve itself, and set the supply temperature for cooling.
- **Heating curve image**: see your heating curve as a picture, with the
  current target supply temperature on it.
- **Status**: see if it is heating, making hot water, cooling or idle, and
  which alarm it has when something is wrong.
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
| Yearly efficiency (SPF) | The average efficiency over the year, as on the display of the heat pump. It counts cooling as well, so for heating alone it is lower |
| Compressor speed | In rpm, 0 when the compressor is off |
| Activity | What it is doing: Idle, Heating, Hot water, Cooling or Defrosting. Defrosting only happens with an air unit |
| Alarm | On when the heat pump reports an alarm |
| Alarm cause | Which alarm, with the name Ecoforest uses. None when all is well. Other when the alarm has no known name. Then look at the display. The attribute *active* lists every active alarm |

These are under *Diagnostic* on the device page:

| Sensor | What it shows |
|---|---|
| Brine pressure | Pressure of the brine, in bar |
| Compressor running hours | Total since the heat pump was installed |
| Compressor starts | Total since the heat pump was installed |
| Heat, cooling and electricity, last 12 months | In kWh, as counted by the heat pump |

Also under *Diagnostic* is the image *Heating curve*. See
[Heating curve](#heating-curve).

## How the heat pump works

- **Heating and cooling**: your thermostat asks for it when the room is too
  cold or too warm. When heating, the heat pump sets the water temperature
  with its heating curve. You see it as *Heating supply target*.
- **Hot water**: the heat pump heats the tank by itself when it drops a few
  degrees below the temperature you set.
- **Defrosting**: an air unit defrosts with heat from the hot water tank. In
  winter, keep hot water on and at 40 °C or more.

Switching the heat pump on or choosing a mode does not start heating or
cooling. The thermostat decides when.

## Controlling the heat pump

| Entity | What you can do |
|---|---|
| Hot water | Set the tank temperature and turn hot water on or off |
| Heat pump | Switch the heat pump off, on or to emergency mode. Emergency mode heats with the electric heater only, which costs several times more |
| Operating mode | Choose heat, cool or auto mode. In auto mode the heat pump chooses by itself, based on the outdoor temperature |
| Heating curve correction | Make the whole heating curve warmer or cooler: −4, −2, 0, +2 or +4 °C |
| Cooling supply temperature | How cold the water for cooling is |

You can keep using a thermostat, an app or a cloud integration for the same
heat pump. They can change these settings too. The last change wins. Let one
of them own each setting, so they do not keep changing it back.

You only see the settings that apply to your heat pump. The heating curve and
its correction show when the heat pump heats with a curve, the fixed supply
temperature when it heats with a fixed temperature, and the cooling setting
when cooling is on. When your installer changes this, the settings follow by
themselves after about a minute. A setting that comes back keeps the name
and area you gave it.

### Heating curve

The heating curve sets the supply temperature from the outdoor temperature.
These are under *Configuration* on the device page and are off until you turn
them on. They are installer settings, so talk to your installer before you
change them.

| Setting | What it does |
|---|---|
| Heating curve highest point | The supply temperature at the external point |
| Heating curve external point | The cold outdoor temperature where the highest point applies |
| Heating curve range point | The outdoor temperature where heating stops. At this point the supply equals the outdoor temperature |
| Heating fixed supply temperature | The supply temperature when the heat pump heats with a fixed temperature instead of a curve |

The image *Heating curve* shows the curve with the values of the points on the
axes, as the display of the heat pump does. The supply values include the
correction, which is shown at the top right. The blue dot is the current
*Heating supply target*. On the slope the dot sits where the target is on the
curve. That can differ from the outdoor temperature of this moment, because
the heat pump follows a damped outdoor temperature. On the flat part the
target is the same at any outdoor temperature, so the dot sits at the current
outdoor temperature. The dot is missing when the target does not come from the
curve, for example on a warm day. The image does not show a maximum supply
temperature your installer may have set.

<img src="images/heating-curve.svg" alt="The heating curve image: flat at 42 °C up to 0 °C outdoor, then down to 21 °C at 21 °C outdoor, with the current target of 37 °C on the curve" width="500">

To add it to a dashboard, use a *Picture entity* card:

```yaml
type: picture-entity
entity: image.ecoforest_ecogeo_heating_curve
show_state: false
```

The names are the same as in eModul. The external point must stay below the
range point, and the highest point must not be lower than the range point. To
move the curve a lot, change the points one by one in an order that keeps
these rules.

Before you change anything, download the diagnostics (see
[Troubleshooting](#troubleshooting)). They hold all current settings.

*Heating supply target* changes right away. Your home takes longer: judge the
comfort after two or three days, and change one step at a time. If an app or
automation blocks heating in expensive hours, check the comfort at the end of
the longest block.

With floor heating, do not set a higher supply temperature than your
installer advises. With floor cooling, do not go lower than your installer
set, or water can condense on the floor.

The heating curve, the fixed supply and the cooling setting use steps of
0.5 °C, hot water whole degrees. The integration only writes a setting when it
differs from what the heat pump holds, and reads it back. The
last changes are in the diagnostics. These are settings, not controls to
change all the time.

## Energy dashboard

The heat pump has no energy counter that only goes up. Make one with an
Integral helper:

1. Go to *Settings → Devices & services → Helpers → Create helper →
   Integral sensor*.
2. Choose *Power consumption* as input.
3. Set *Integration method* to *Left Riemann sum*, *Metric prefix* to *k* and
   *Time unit* to *Hours*.
4. Add the new sensor to the Energy dashboard as an individual device.

Do the same with *Heat output* to follow your own efficiency. Heat is not
electricity, so do not add that one to the Energy dashboard.

The heat pump reports 0 W in standby, so a separate energy meter measures a
little more.

## Known limitations

- The room temperature is measured by the thermostat, not by the heat pump.
  The integration cannot read it.
- Alarm cause has not been tested with a real alarm yet.
- The heating curve settings, the correction and the cooling setting were
  tested on an ecoGEO B4 3-12 with firmware 0.4.52. The fixed heating supply
  and the effect of the cooling setting have not been tested. The cooling
  setting only works when the heat pump cools with a fixed temperature.
- Defrosting in Activity has not been seen during a real defrost yet.
- A setting the heat pump holds outside the known range shows as unknown and
  is not changed. Change it on the heat pump itself.

## Troubleshooting

| Problem | What to do |
|---|---|
| No answer from the heat pump | Check that the IP address and all settings of the gateway and the heat pump are correct. Still nothing? Swap the two data wires on the gateway |
| A device answers, but it is not an Ecoforest ecoGEO | The gateway is wired to another device, or the address on the heat pump is wrong |
| The values jump or drop out | Connect only one program to the gateway at a time. Two programs disturb each other |
| The gateway has a new IP address | Choose *Reconfigure* in the menu of the integration |
| Alarm cause shows low brine circuit pressure | The brine holds antifreeze. Never top it up with tap water. Call your installer |
| Alarm cause shows low heating-cooling circuit pressure | Top up the heating system. If you need to do that again soon, there is a leak. Call your installer |
| A change gives "did not confirm the new value" | The connection dropped during the change. Check the value, then try again |
| Alarm cause shows Other | The alarm has no known name. The display of the heat pump shows which one |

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
