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

<img src="images/dashboard.png" alt="A dashboard with the smart control schedules, the thermostat, the heating curve, the temperatures and the controls of the heat pump">

- **Control**: set the hot water temperature, turn the heat pump, heating or
  cooling on or off, and choose heating, cooling or auto mode.
- **Thermostat**: use Home Assistant as the thermostat for your heat pump, with
  a room sensor of your choice.
- **Smart control**: heat, cool and make hot water in the cheapest hours of the
  day, and switch between heating and cooling by the weather.
- **Preheating and precooling**: heat or cool your home a little extra when
  electricity is cheap, so the heat pump runs less when it's expensive.
- **Temperatures**: follow the outdoor, supply, return, hot water and brine
  temperatures, and the heating pressure.
- **Status**: see whether the heat pump is heating, making hot water, cooling or
  defrosting, and why it has an alarm.
- **Energy**: follow the power and heat output, the efficiency now and over
  the year, and the energy of the last 12 months.
- **Fine-tune**: adjust the heating curve, make it warmer or cooler, and set
  the cooling temperature.
- **Heating curve image**: a visual of the heat pump's heating curve that shows
  where the supply target is now.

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

Modbus has no password, so never make the gateway reachable from the internet.

## Installation

<!-- ha-marketplace:exclude-start -->
[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=christianvaes&repository=homeassistant-ecoforest_modbus&category=integration)

Install *Ecoforest Modbus* from the Marketplace.
<!-- ha-marketplace:exclude-end -->

The setup asks for the IP address of the gateway. Leave the advanced settings as
they are, unless you changed the port on the gateway or the Modbus address on the
heat pump. You can also choose a room sensor there for the
[thermostat](#thermostat).

If you closed the setup, start it again here:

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
| Heating circuit pressure | In bar. Top up the heating system when it is too low |
| Power consumption | Electricity the heat pump uses, in W |
| Heat output / cooling output | Heat or cooling the heat pump delivers, in W |
| Current heating efficiency (COP) / cooling efficiency (EER) | Efficiency now. A COP of 5 means 5 kW of heat from 1 kW of electricity |
| Yearly efficiency (SPF) | Heating and cooling combined, calculated over the last 12 months |
| Compressor speed | In rpm, 0 when the compressor is off |
| Activity | Idle, Heating, Hot water, Cooling or Defrosting |
| Alarm | On when the heat pump has an alarm |
| Alarm cause | What the alarm is about. If it shows *Other*, check the display of the heat pump |

Under *Diagnostic*: brine pressure, compressor running hours and starts, heat,
cooling and electricity of the last 12 months, the season (winter or summer)
and the image *Heating curve*.

## How the heat pump works

The heat pump heats or cools when a thermostat asks for it. That can be your
current thermostat or the [thermostat of this integration](#thermostat). *Heating*
or *Cooling* must be on, and *Operating mode* must allow it.

When heating, the heat pump sets the supply temperature with its heating curve.

Hot water does not need a thermostat. The heat pump heats it when the tank drops a
few degrees below the temperature you set.

## Controlling the heat pump

| Entity | What you can do |
|---|---|
| Hot water | Set the tank temperature and turn hot water on or off |
| Heating | Turn heating on or off. Hot water keeps working when it is off |
| Cooling | Turn cooling on or off. Only when the heat pump can cool |
| Heat pump | Off, on or emergency. Emergency heats with the electric heater only, which costs several times more |
| Operating mode | Heat, cool or auto. In auto the heat pump chooses by the outdoor temperature |
| Heating curve correction | Move the whole heating curve by −4, −2, 0, +2 or +4 °C. Only when the heat pump heats with a heating curve |
| Cooling supply temperature | The supply temperature when cooling. Keep it above the dew point, or water condenses on the floor. Only when the heat pump cools with a fixed temperature |

Good to know:

- When *Heating* is off, a wired thermostat cannot turn on the heating either. If
  Home Assistant stops, *Heating* stays off and your house can get cold.
- A thermostat, app or cloud integration can change the same settings. The last
  change wins, so change each setting from one place.

### Heating curve

The heating curve sets the supply temperature from the outdoor temperature: the
colder it is outside, the higher the supply temperature. You can change the
heating curve with the settings under *Configuration* on the device page. They are
disabled by default, so enable the ones you need first.

| Setting | What it does |
|---|---|
| Heating curve highest point | The highest supply temperature |
| Heating curve external point | The outdoor temperature where the supply reaches the highest point. When it is colder, the supply stays there |
| Heating curve range point | The outdoor temperature where the supply stops dropping. A range point of 21 °C means 21 °C supply when it is 21 °C outside |
| Heating fixed supply temperature | The supply temperature if your heat pump heats with a fixed temperature instead of a heating curve |

<img src="images/heating-curve.png" alt="The heating curve image: flat at 42 °C up to 0 °C outdoor, then down to 21 °C at 21 °C outdoor, with the current target of 34 °C on the curve" width="500">

The image *Heating curve* shows the heat pump's heating curve. The blue dot is the
current supply target.

## Thermostat

The thermostat turns on the heating or cooling until the room reaches the
temperature you set. Use it next to your current thermostat or as a replacement.
If you use both, the heat pump heats when one of them asks for heat. If you have
a th-Touch, read the [known limitations](#known-limitations) first.

The thermostat appears once you choose a room sensor. To set it up:

1. On the display of the heat pump, go to *Installer menu → Configuration →
   Remote Control → BUS Control → BMS remote control* and turn it on.
2. In Home Assistant, go to *Settings → Devices & services → Ecoforest
   Modbus → Configure* and choose a room sensor under *Thermostat*. It must report
   at least once an hour. If it reads too high or too low, fill in a correction.
3. Open the thermostat on the device page, turn it on and choose a temperature.
   The heat pump can take a few minutes to start.

When the thermostat is off, it only works for
[preheating and precooling](#preheating-and-precooling), if you use that. A wired
thermostat keeps working.

Good to know:

- If Home Assistant stops while the thermostat is (pre)heating or (pre)cooling, the
  heat pump keeps going until Home Assistant is back.
- The thermostat decides on the average room temperature of the last 15 minutes,
  so the heat pump does not turn on and off for every small change.
- The thermostat stops when the room sensor is unavailable for 15 minutes or sends
  nothing for more than 2 hours.
- The thermostat heats in winter and cools in summer, if your heat pump can cool.
  There is one temperature for both.

## Smart control

The heat pump can optimize heating, cooling and making hot water based on dynamic
electricity prices. It will only heat or cool in the cheapest hours of the day, and
chooses heating or cooling by the weather forecast. Each function has its own switch,
and you can change the values.

| Switch | What it does |
|---|---|
| Hot water by price | Heats the tank to 58 °C in the three cheapest hours and keeps it at 45 °C the rest of the day |
| Heating by price | Turns *Heating* off in the most expensive hours, for fewer hours when it's cold |
| Cooling by price | Turns *Cooling* off in the most expensive hours, for fewer hours when it's hot |
| Operating mode by weather | Chooses every night if the next day will be in heat or cool mode. Heat when the minimum is below 13 °C, otherwise cool when the maximum is above 25 °C. In between, nothing changes |

You only see the last two if your heat pump can cool.

The number of hours off depends on the weather and on your *Home insulation* setting.
The temperature is the average of the lowest and highest in the forecast for that day.

| Hours heating is off | Very poor | Poor | Normal | Good | Very good |
|---|---|---|---|---|---|
| -15 to -10 °C | 0 | 0 | 0 | 2 | 4 |
| -10 to -5 °C | 0 | 0 | 2 | 4 | 9 |
| -5 to 0 °C | 0 | 2 | 4 | 9 | 13 |
| 0 to 5 °C | 2 | 4 | 9 | 13 | 17 |
| 5 to 10 °C | 4 | 9 | 13 | 17 | 21 |
| 10 to 15 °C | 9 | 13 | 17 | 21 | 21 |
| 15 to 20 °C | 13 | 17 | 21 | 21 | 22 |

| Hours cooling is off | Very poor | Poor | Normal | Good | Very good |
|---|---|---|---|---|---|
| 15 to 20 °C | 9 | 13 | 17 | 17 | 17 |
| 20 to 25 °C | 4 | 9 | 13 | 17 | 17 |
| 25 to 30 °C | 4 | 4 | 9 | 13 | 17 |
| 30 to 35 °C | 4 | 4 | 4 | 9 | 13 |

To set it up:

1. Go to *Settings → Devices & services → Ecoforest Modbus → Configure*.
2. Choose a *Price sensor* of the custom
   [Nord Pool](https://github.com/custom-components/nordpool) integration and a
   *Weather source* with a daily forecast. Heating and cooling by price need both.
3. Change the values if you want. If your home gets too cold or too warm, choose a
   lower *Home insulation*.
4. Turn off other apps or automations that control the same thing. Then turn on the
   switches on the device page.

If you have a room sensor, you can also set *Always heat below* and *Always cool above*.
The heat pump then ignores the price when the room has been too cold or too warm for
half an hour.

You can find the YAML for two dashboard cards in my
[blog post about smart control](https://cvaes.nl/blog/smart-heat-pump-control-by-energy-price-and-weather-in-home-assistant).
They show the schedule and when the heat pump ran. The switches have the schedule in
the attributes `schedule` and `blocks`, and for the extra hours in `preheat_schedule`,
`preheat_blocks`, `precool_schedule` and `precool_blocks`.

Some things to keep in mind:

- If you turn heating or cooling off yourself, the schedule can turn it on again. To
  keep it off, turn off *Heating by price* or *Cooling by price* first.
- If Home Assistant crashes in an expensive hour, heating or cooling stays off until
  it's running again.
- Keep the legionella program of the heat pump on if you use a low minimum temperature
  for hot water.

### Preheating and precooling

The heat pump can heat or cool your home a little extra when electricity is cheap, so
it runs less when it's expensive. It goes 0.4 °C past the temperature where your
thermostat stops. This is 0.6 °C when the price is much lower, or when tomorrow will be
much colder (preheating) or warmer (precooling).

To set it up:

1. Turn on *BMS remote control* on the heat pump and choose a room sensor, as for the
   [thermostat](#thermostat).
2. Turn on *Heating by price* and/or *Cooling by price*.
3. Turn on *Preheating* and/or *Precooling* in the settings. You only see them after
   you choose a price sensor, a weather source and a room sensor.

It works with a th-Touch and with the thermostat of this integration. With a th-Touch,
nothing happens the first few days. It first has to learn at which room temperature the
th-Touch stops heating or cooling. You can see this temperature in the attributes
`preheat_learned` and `precool_learned` of the switches.

Use a price sensor that includes taxes, otherwise it runs too often.

## Energy dashboard

To see the electricity use of the heat pump in the Energy dashboard, create an
*Integral sensor* helper on *Power consumption* with the method *Left Riemann
sum*. Then add that sensor to the Energy dashboard as an individual device.

## Known limitations

- The heating curve, the supply temperatures and the thermostat are for the first
  heating group (DG1). The extra groups SG2 to SG4 are not supported.
- The room temperature of a th-Touch cannot be read, so the thermostat of this
  integration needs its own room sensor.
- A th-Touch can overwrite the supply temperature set by this integration, so it can
  differ from the heating curve.

## Troubleshooting

| Problem | What to do |
|---|---|
| No answer from the heat pump | Check the settings of the gateway and the heat pump against the [guide](https://cvaes.nl/blog/local-control-of-my-ecoforest-heat-pump-with-modbus-and-home-assistant). If there is still no answer, swap the two data wires on the gateway |
| Values jump or drop out | Check that nothing else connects to the gateway, such as a second Home Assistant or a Modbus app on your computer |
| The gateway has a new IP address | Choose *Reconfigure* under *Settings → Devices & services → Ecoforest Modbus* (⋮) |

To report a problem, choose *Download diagnostics* in the menu of the
integration and add the file to an
[issue](https://github.com/christianvaes/homeassistant-ecoforest_modbus/issues).
It contains no IP address.

## Removing the integration

Delete it under *Settings → Devices & services*. The heat pump keeps its
current settings. If you used the thermostat or smart control, turn them off first.
For the thermostat, also turn *BMS remote control* off again on the heat pump.

## Support the project

Star this repository or [buy me a coffee](https://www.paypal.com/donate/?business=FAQ9J5JDQY7NW&no_recurring=1&currency_code=EUR).
