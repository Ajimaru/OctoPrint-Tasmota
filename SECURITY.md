# Security Policy

## Supported versions

Security fixes are provided for the latest released version. Please make sure
you are running the most recent release before reporting an issue.

## Security model

How the Tasmota plugin handles devices and commands:

- **Permissions.** Switching devices needs the plugin's *Control Devices*
  permission (marked dangerous; admins and users by default); its UI elements
  need *View UI Elements*. The plugin's API requires a logged-in user. The
  device editor's `SetOption26` check needs OctoPrint's *Settings* permission.
- **Device access.** Devices are controlled through the Tasmota web API over
  plain HTTP. Optional device credentials are stored in OctoPrint's settings
  and sent to the device as URL parameters, as that API expects. Device
  passwords only reach the browsers of users who can change the settings. Keep
  the devices on a trusted network.
- **G-code control.** Print files can switch a configured device with
  `M80 <ip> <index>` or `M81 <ip> <index>`, but only if G-code control is
  enabled for that device.
- **System commands.** Commands configured to run when a device is switched on
  or off are executed through the shell as the OctoPrint user. Only users who
  can change OctoPrint's settings can configure them.
- **Local storage.** Energy and sensor readings are stored in SQLite databases
  in the plugin's data folder.

## Reporting a vulnerability

**Please do not open a public GitHub issue for security vulnerabilities.**

Report it privately through GitHub's
[private vulnerability reporting](https://github.com/Ajimaru/OctoPrint-Tasmota/security/advisories/new)
or by email to **ajimaru_gdr [at] pm [dot] me**. Include:

- A description of the vulnerability and its potential impact.
- Steps to reproduce or a proof-of-concept (if safe to share).
- Any suggested mitigations you are aware of.

You will receive an acknowledgement of your report, followed by a status update
once it has been reviewed. If the issue is confirmed, a patch and coordinated
disclosure will follow as quickly as possible.

## Scope

Issues in scope for this project:

- Authentication or authorization bypasses in the plugin's API endpoints.
- Shell command execution beyond the configured system commands.
- Disclosure of device credentials beyond what the Tasmota web API requires.
- Arbitrary file read/write via plugin settings or API.

Out of scope:

- Vulnerabilities in OctoPrint itself — please report those to the
  [OctoPrint project](https://github.com/OctoPrint/OctoPrint/security).
- Vulnerabilities in the Tasmota firmware — please report those to the
  [Tasmota project](https://github.com/arendst/Tasmota).
- Issues that require physical access to the OctoPrint host or to a device.
