# Hardware setup

The heat pump has no network connection of its own. Its controller (a Carel
pCO) speaks Modbus over a two-wire RS485 line. A small gateway puts that line
on your network.

Switch the heat pump off at the fuse box before you open it. If you are not
sure about working inside the unit, ask your installer.

## 1. Check which Modbus port is free

The controller has a built-in port called **BMS2**. Often a thermostat is
already wired to it, such as a th-Touch or th-Tune, or an EasyNet module.

- **BMS2 is free:** wire the gateway to the BMS2 terminals. You need no extra
  card. Skip step 2.
- **BMS2 is in use:** add an RS485 card. It gives the controller a second
  port, and the thermostat keeps working as before.

## 2. Fit the RS485 card

The card is the **Carel PCOS004850**. A second-hand one was used for testing and works.

1. Take the top cover off the heat pump. Mind the cable of the display.
2. Open the flap on the controller and find the slot for the serial card.
3. Break the knock-out piece out of the slot cover, so the green connector
   fits through it.

   <img src="../images/slot-cover.jpg" alt="The slot cover with its knock-out piece" width="300">

4. Push the card straight onto the pins in the slot and put the cover back.

## 3. Wire the card to the gateway

Any network cable works. Use one twisted pair for the data and one more wire
for ground. Keep the cable short.

The connector on the card has three terminals: **−**, **+** and **GND**. The
+ is in the middle. GND is the one next to the large black chip.

<img src="../images/card-wiring.jpg" alt="The card with blue on plus, white-blue on minus and brown on ground" width="300">

| Wire | Card | Gateway |
|---|---|---|
| Blue | + (middle) | 485A |
| White-blue | − | 485B |
| Brown | GND | GND |

The wires of a network cable are thin for the terminals of most gateways.
Fold the bare end double or use ferrules, and pull on each wire to check it
holds.

## 4. Set up the gateway

Tested with the **Waveshare RS485 TO POE ETH (B)**. Any RS485 to Ethernet
gateway in transparent mode should work.

A new Waveshare has the fixed address `192.168.1.200` and listens on port
4196. If your network uses other addresses, give your computer a temporary
address in `192.168.1.x` to reach its settings page. There is no password
yet: type anything to log in.

| Setting | Value |
|---|---|
| IP mode | DHCP, with a reservation in your router. Or a fixed address in your own network |
| Work mode | TCP Server |
| Device port | 502 |
| Baud rate | 19200 |
| Data bits | 8 |
| Parity | None |
| Stop bits | 2 |
| Protocol | None (transparent). Not *Modbus TCP to RTU* |

Set a password for the settings page and save.

## 5. Set up the heat pump

Open the installer menu on the display of the heat pump and go to the
configuration of the port you use: *BMS* for the card on most units, or
*BMS2*.

<img src="../images/bms-menu.jpg" alt="The BMS configuration screen of the heat pump" width="420">

| Setting | Value |
|---|---|
| Protocol | MB Extended. On some units it is called MB Slave or MB SLV. EXT |
| Baudrate | 19200 |
| Stop bits | 2 |
| Parity | None |
| Address | 17, or another free address. Enter the same one in Home Assistant |

Leave *BMS remote control* off. Reading works without it.

## 6. Add the heat pump in Home Assistant

Go back to the [README](../README.md#installation-and-setup) and add the
integration with the IP address of the gateway.

No answer? Swap the wires on 485A and 485B. Makers label them differently,
and nothing breaks when they are the wrong way round.
