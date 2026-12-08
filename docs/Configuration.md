<!-- markdownlint-disable MD033 -->

# Configuration

The settings are under **OctoPrint Settings → Tasmota**. The upper part lists your devices;
the lower part holds the options that apply to all of them. Each device has its own options
in the **Tasmota Editor**.

<img src="../assets/img/settings.png" width="640" alt="Tasmota settings with device list and general options">

> [!IMPORTANT]
> - Tasmota firmware **5.11.0** or newer is required.
> - Single-relay devices use **1** as index.
> - Tasmota **15.5.0** and newer needs `SetOption128 ON` before it accepts HTTP API calls
>   ([upstream issue 221](https://github.com/jneilliii/OctoPrint-Tasmota/issues/221)).

## General options

### Safety and events

| Setting                              | Description                                                                                       |
| ------------------------------------ | ------------------------------------------------------------------------------------------------- |
| Enable thermal runaway monitoring    | Power off devices with **Thermal Runaway** enabled when a temperature exceeds the maximum.        |
| Max Bed Temp / Max Extruder Temp     | Limits for thermal runaway monitoring.                                                            |
| Error Event Monitoring               | Power off devices with **Off on Error** when the printer reports an error.                       |
| Disconnect Event Monitoring          | Power off devices with **Off on Disconnect** when the printer disconnects.                       |
| Upload Event Monitoring              | Power on devices with **On with Upload** when a file is uploaded with "print after upload".       |
| Include uploads via web interface    | Also react to uploads from the web interface, not only from slicers.                             |
| Automatically start print after on   | Start the uploaded print once the device is on and the printer has connected.                    |
| Connect Event Monitoring             | Power on devices with **On with Connect** when you press **Connect** in OctoPrint.                |

### Status, cost and logging

| Setting                   | Description                                                                                      |
| ------------------------- | ------------------------------------------------------------------------------------------------ |
| Enable polling of status  | Check the state of all devices regularly.                                                        |
| Polling Interval          | Minutes between two status checks.                                                               |
| Cost per kWh              | Multiplied with the total kWh for the cost graph; leave 0 without an energy-monitoring device.   |
| Request Timeout           | Seconds to wait for a device before it counts as offline.                                        |
| Enable debug logging      | Write details to `plugin_tasmota_debug.log`.                                                     |

### Power off on idle

| Setting                          | Description                                                                                    |
| -------------------------------- | ---------------------------------------------------------------------------------------------- |
| Power Off on Idle                | Power off all devices with **Off on Idle** after the printer has been idle.                    |
| Abort Power Off Timeout          | Seconds the "power off" countdown is shown, so you can cancel it.                              |
| Idle Timeout                     | Minutes without activity before the printer counts as idle.                                    |
| Idle Target Temperature          | Power off waits until all heaters are below this temperature.                                  |
| GCode Commands to Ignore for Idle | Comma-separated commands that do not count as activity (default `M105`).                      |
| Heaters to Ignore for Idle       | Heaters that are not checked against the idle target temperature.                              |
| Wait for Timelapse               | Wait until the timelapse is rendered before powering off; turn off for very long renders.      |

## Device options (Tasmota Editor)

<img src="../assets/img/device-editor.png" width="640" alt="Tasmota Editor with the options of one device">

### Connection and appearance

| Field                          | Description                                                                                 |
| ------------------------------ | ------------------------------------------------------------------------------------------- |
| IP                             | IP or host name of the Tasmota device.                                                      |
| Index                          | Relay number on multi-relay devices; 1 for single-relay devices.                            |
| Label                          | Name shown when hovering the navbar button.                                                 |
| Username / Password            | Credentials of the device's web admin; the user name is `admin`.                            |
| Sensor Identifier              | Name of a connected sensor, e.g. `DHT11` or `BME280`; its values are recorded and graphed.  |
| Verify                         | Test that the plugin can reach the device.                                                  |
| LED                            | The device drives an LED or WS2812 strip; enter the brightness in percent.                  |
| On / Off / Unknown Color       | Colour of the navbar icon per state.                                                        |
| Icon Class                     | A [Font Awesome](https://fontawesome.com/icons?d=gallery&m=free) icon class.                |
| Dimmer                         | Single-channel dimmable light: adds a brightness slider next to the navbar button.          |

### Automation

| Option               | Description                                                                                       |
| -------------------- | ------------------------------------------------------------------------------------------------- |
| On with Upload       | Power on when a file is uploaded with "print after upload".                                       |
| On with Connect      | Power on when you press **Connect** in OctoPrint.                                                 |
| Off on Idle          | Power off when the printer is idle (see power off on idle).                                       |
| Thermal Runaway      | Power off when a temperature exceeds the configured maximum.                                     |
| Off on Error         | Power off when the printer reports an error.                                                      |
| Off on Disconnect    | Power off when the printer disconnects.                                                           |
| Auto Connect         | Connect to the printer this many seconds after powering on.                                       |
| Auto Disconnect      | Disconnect from the printer this many seconds before powering off.                               |
| Warning Prompt       | Ask before powering off from the navbar.                                                          |
| Warn While Printing  | Ask before powering off while a print is running.                                                 |

### Delays, G-code and system commands

| Option                         | Description                                                                                          |
| ------------------------------ | ---------------------------------------------------------------------------------------------------- |
| Use Countdown Timers           | Let the device switch after a delay with Tasmota's own countdown, e.g. for a safe shutdown of the Pi. |
| On / Off Delay Countdown       | Delay in seconds for powering on and off.                                                            |
| GCODE On / Off Trigger         | Switch with `M80`/`M81` from G-code: `M80 <ip> <index>`, e.g. `M80 192.0.2.2 1`.                      |
| GCODE On / Off Delay           | Delay in seconds before switching.                                                                   |
| Run System Command After On    | Run a command on the OctoPrint host after the on command, with a delay.                              |
| Run System Command Before Off  | Run a command on the OctoPrint host before the off command, with a delay.                            |

Changes in the editor are saved with the **Save** button of the settings dialog.

Next: the [User Guide](User-Guide.md) explains everyday use and the energy graph.
