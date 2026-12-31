<!-- markdownlint-disable MD033 -->

# User Guide

The Tasmota plugin switches devices flashed with [Tasmota](https://github.com/arendst/Tasmota)
from OctoPrint: the printer's power, lights, fans or anything else on a smart plug or relay.
It can switch them automatically around prints, records the energy use of devices with power
monitoring and reads attached sensors. Settings are described on the
[Configuration](Configuration.md) page.

The interface follows OctoPrint's language setting; English and German are included.

## Navbar buttons

<img src="../assets/img/navbar.png" width="325" alt="Navbar with one icon per Tasmota device">

Each device gets an icon in the navbar, coloured by its state (on, off, unknown). Click it to
switch the device; with **Warning Prompt** or **Always Confirm Off** on, the plugin asks first,
and with **Warn While Printing** also during a print. With **Disable Manual Off** the device
cannot be switched off from the navbar at all; automatic power off still works.

With **Cost per kWh** set, the energy a print used (the difference of each device's kWh meter
between print start and end) is multiplied with the rate and stored with the file as its last
power cost. A device that does not answer at that moment counts with its last poll, as long as
that is less than an hour old.

Devices marked as **Dimmer** get a small arrow next to their icon. It opens a slider that sets
the brightness from 1 to 100 % (Tasmota's `Dimmer` command); the value is sent when the slider
is released and is also shown in the icon's tooltip. Lights with several separately dimmable
channels are not supported.

## How it works

```mermaid
flowchart LR
    ui["Navbar buttons<br/>and settings"] -- "turnOn / turnOff<br/>setDimmer" --> plugin["Tasmota plugin"]
    events["OctoPrint events<br/>connect · upload · error<br/>disconnect · print done"] --> plugin
    gcode["G-code<br/>M80 / M81"] --> plugin
    temps["Temperatures"] -- "thermal runaway" --> plugin
    idle["Idle timer"] -- "power off on idle" --> plugin
    plugin -- "HTTP /cm?cmnd=…" --> device["Tasmota device"]
    device -- "Status 0: power, energy, sensors" --> plugin
    plugin --> db[("energy_data.db<br/>sensor_data.db")]
    db --> chart["Energy graph tab"]
```

The plugin talks to each device over Tasmota's HTTP API (`/cm?cmnd=…`). Status requests
return the relay state and, if available, energy and sensor readings; those are stored in two
small SQLite databases in the plugin's data folder.

## Energy graph

<img src="../assets/img/energy.png" width="588" alt="Energy graph with total energy, current, power and cost">

The **Tasmota** tab plots total energy, current, power and cost (total kWh × **Cost per
kWh**) for devices with power monitoring, plus temperature and humidity of attached sensors.
Pick the time range with **Start** and **End** and click **Update**; the legend can be toggled.
Unless you pick another **End**, the range ends now whenever you open the tab, and with polling
on the open graph is redrawn and moves along at the polling interval. A range with an **End** in
the past or in the future stays as it is.
A value a sensor does not report (a temperature-only sensor has no humidity) gets no curve,
and a single missing reading leaves a gap in its curve.

<img src="../assets/img/energy-hover.png" width="588" alt="Power curve with the box that names the device, its power in watts and the time">

Point at a curve to see the device, the reading with its unit and the time. Devices are shown
with their **Label**. Without a label the graph shows `IP:index` instead, and devices that
share a label get it added, e.g. `Light (192.0.2.13:1)`. Readings of a device that is no
longer set up stay in the graph as `IP:index`.

Temperatures are plotted as the device sends them, in °C or °F depending on its own setting
(`SetOption8`), so the graph only shows `°`. The cost is in the currency of your **Cost per
kWh**. Pick its symbol under **Currency** in the settings to see it at the axis and in the box;
without one the cost has no unit. The details of a file in OctoPrint's file list show the cost of
its last print as **Last power cost**, with the same symbol.

## Automatic switching

- **Power on** when you press **Connect** or upload a file with "print after upload", and
  optionally connect to the printer and start the print once it is on.
- **Power off** on idle, after the idle timeout, once the heaters have cooled down and the
  timelapse is rendered. A countdown with a cancel button appears first.
- **Safety:** power off on thermal runaway, on a printer error or when the printer
  disconnects; after an error or disconnect optionally only once the heaters have cooled
  down. Devices can also be powered off when OctoPrint shuts down.
- **Keepalive:** a command sent to the device at a fixed interval lets a rule on the device
  cut power when OctoPrint stops responding (see [Configuration](Configuration.md)).
- **G-code:** `M80 <ip> <index>` and `M81 <ip> <index>` switch a device from a print file.
- **@-commands:** `@TASMOTAON <ip> <index>` and `@TASMOTAOFF <ip> <index>` do the same;
  `@TASMOTAIDLEON` and `@TASMOTAIDLEOFF` switch "power off on idle" on and off.

## Example: safe shutdown of the Raspberry Pi

<img src="../assets/img/safe-shutdown.png" width="640" alt="Tasmota Editor configured for a safe Pi shutdown">

With these options the plugin runs `sudo shutdown -h now` 5 seconds after the idle timeout is
reached and sends the device a countdown command, so the plug switches off 60 seconds later,
after the Pi has shut down.

## Troubleshooting

### A device stays grey (unknown)

The device did not answer. An error message tells you once when that happens, and again when you
click the grey icon. After a short dropout of the Wi-Fi the next poll brings the colour back.

If the device stays grey, check the IP and index with **Verify** in the editor, and the
**Request Timeout**. On Tasmota 15.5.0 or newer, enable `SetOption128 ON` on the device.

### Nothing in the energy graph

Only devices with power monitoring report energy data. Make sure status polling is on or
the device has been checked recently, and pick a time range that contains data.

### More information

Enable **debug logging** and look at `plugin_tasmota_debug.log`. Failed device requests are
always logged with the device and the error type; the full traceback is only written with debug
logging on. Device passwords never appear in the log: they are replaced by one `*` per
character, so you can still check that the expected password length was sent.
