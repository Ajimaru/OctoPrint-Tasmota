# Development Guide

How the Tasmota plugin is built and how to work on it. Function-level documentation generated
from the docstrings and JSDoc comments is on the [Code Reference][code-reference] page.

## Setup

```bash
git clone https://github.com/Ajimaru/OctoPrint-Tasmota.git
cd OctoPrint-Tasmota
python -m venv .venv && source .venv/bin/activate
pip install octoprint pytest pre-commit
pip install -e .
pre-commit install

python -m pytest tests
node --test tests/js/*.test.js                # JavaScript tests, needs only Node.js
pre-commit run --all-files
```

`pre-commit run --all-files` reports `don't commit to branch` as **Failed** while `main`,
`master`, `dev` or `testing` is checked out: the `no-commit-to-branch` hook blocks direct
commits to those branches on purpose. Work on a feature branch, or skip that hook for a
one-off check: `SKIP=no-commit-to-branch pre-commit run --all-files`.

Python lines are limited to 90 characters, comments, docstrings and strings included
(`ruff.toml`, `.flake8` and `.editorconfig` agree). The `ruff-check` hook and CI reject
longer lines, and `ruff format` does not wrap comments or strings, so break those by hand:
long strings by implicit concatenation, long dict values in parentheses. `# noqa: E501` is
only for what cannot be broken, such as URLs, long regexes or hex test data.

Every module, public class, function and method needs a docstring, and every named
JavaScript function, class and method a JSDoc block: they are what the
[Code Reference][code-reference] shows. The `check-code-docs` hook and CI reject code
without them; anonymous callbacks passed as object properties (`success:`, `read:`, ...)
are exempt. Check the whole plugin with `python .github/scripts/check_code_docs.py`.

Unit tests live in `tests/`. CI runs the Python tests on OctoPrint 1.x and 2.x, the hooks and
the translation check, builds the wheel and loads it. It does not run the JavaScript tests in
`tests/js/`, so run those yourself after a change to `tasmota.js`.

## Project layout

| Path                                       | Responsibility                                                                 |
| ------------------------------------------ | ------------------------------------------------------------------------------ |
| `octoprint_tasmota/__init__.py`            | The whole plugin: settings, events, hooks, device HTTP calls, idle timer, API. |
| `octoprint_tasmota/static/js/tasmota.js`   | View model: navbar buttons, settings, device editor, energy graph.            |
| `octoprint_tasmota/static/js/ko.iconpicker.js` | Knockout binding for the icon picker.                                     |
| `octoprint_tasmota/static/js/settings_help.js` | The "?" icons with help texts in the settings (`help()` macro in the template). |
| `octoprint_tasmota/static/vendor/`         | Bundled third-party JS, CSS and fonts (Plotly, icon picker).                   |
| `octoprint_tasmota/templates/`             | Navbar, sidebar, tab and settings templates.                                   |
| `translations/`                            | Babel catalogs (see `translations/README.txt`).                                |
| `tests/`                                   | Unit tests (pytest).                                                           |
| `tests/js/`                                | Node.js tests: the energy graph and the device states.                         |

## Architecture

```mermaid
sequenceDiagram
    participant UI as Navbar / settings
    participant P as Plugin
    participant D as Tasmota device
    UI->>P: POST turnOn {ip, idx}
    P->>D: GET /cm?cmnd=Power1 on (or Backlog with delay)
    D-->>P: {"POWER1": "ON"}
    P-->>UI: push currentState
    loop polling (if enabled)
        P->>D: GET /cm?cmnd=Status 0
        D-->>P: StatusSTS, StatusSNS (energy, sensors)
        P->>P: store in energy_data.db / sensor_data.db
    end
```

Hooks the plugin registers:

| Hook                                          | Purpose                                                    |
| --------------------------------------------- | ---------------------------------------------------------- |
| `octoprint.comm.protocol.gcode.queuing`       | `M80`/`M81` device switching; activity for the idle timer. |
| `octoprint.comm.protocol.gcode.received`      | Printer responses (echo handling).                         |
| `octoprint.comm.protocol.atcommand.sending`   | `@TASMOTAON`, `@TASMOTAOFF`, `@TASMOTAIDLEON`, `@TASMOTAIDLEOFF`. |
| `octoprint.comm.protocol.temperatures.received` | Thermal runaway monitoring.                              |
| `octoprint.access.permissions`                | Adds the Control Devices and View UI Elements permissions. |

Events drive the automation: `Connecting`, `Connected`, `Disconnected`, `Error`, `Upload`,
`PrintStarted`, `PrintDone`, `PrintCancelled`, `Shutdown` and the timelapse rendering events.
`PrinterStateChanged` tells a resumed print from a new one, as some connectors report both as
`PrintStarted`: the energy cost counts from the real start.
Besides polling, the plugin runs a keepalive timer when enabled; both stop on shutdown. The
energy and sensor databases get a `timestamp` index at startup and are pruned by the optional
retention period.

## API

SimpleAPI under `/api/plugin/tasmota`. Commands need the **Control Devices** permission;
`checkSetOption26` and `setSetOption26` contact the host from the request and also need the
**Settings** permission.

| Command                    | Fields                        | Description                                        |
| -------------------------- | ----------------------------- | -------------------------------------------------- |
| `turnOn` / `turnOff`       | `ip`, `idx`                   | Switch a configured device. `turnOff` returns 403 for devices with **Disable Manual Off**. |
| `setDimmer`                | `ip`, `idx`, `value`          | Set the brightness (0–100) of a device marked as dimmable; 0 powers it off. Returns the device status. |
| `checkSetOption26` / `setSetOption26` | `ip`, `username`, `password` | Read or set Tasmota's `SetOption26`.      |
| `enableAutomaticShutdown` / `disableAutomaticShutdown` | — | Switch power off on idle.                  |
| `abortAutomaticShutdown`   | —                             | Cancel a running power-off countdown.              |

`GET /api/plugin/tasmota?checkStatus=true&ip=…&idx=…` reads a device's state;
`GET /api/plugin/tasmota?getEnergyData=true&start_date=…&end_date=…` returns the energy and
sensor data for the graph: one row per device, `"ip:idx"` followed by comma-joined timestamps
and values. A missing reading is an empty entry, so every value list stays as long as the
timestamps (`query_series()` in `__init__.py`). The view model adds the device names and the
units (`tasmotaGraphNames()` and `plotEnergyData()` in `tasmota.js`).

## Translations

English and German are included; the interface follows OctoPrint's language setting.

- Templates mark text with `{{ _("…") }}`, the JavaScript with `gettext()`. Sentences with
  values use placeholders, `_.sprintf(gettext("… %(name)s …"), {name: …})`, never concatenated
  pieces. In templates a literal `%` is written `%%`.
- `gettext` only exists once OctoPrint has started: call it inside functions or getters, never
  while a script loads.
- Messages the server sends and the permission names stay English.
- Strings OctoPrint itself translates (Save, Cancel, …) take OctoPrint's German wording. All
  catalogs are merged at runtime, so a different translation would also change OctoPrint's own
  interface.
- The catalogs are `translations/messages.pot` and
  `translations/<locale>/LC_MESSAGES/messages.po` with its compiled `.mo`. Both files are copied
  to `octoprint_tasmota/translations/`: templates read the `.mo`, the JavaScript strings come
  from the `.po`. `translations/README.txt` has the pybabel commands.
- The Translations job of the CI workflow fails when `messages.pot` or a catalog no longer
  matches the sources.

## Releases

The version is set in `pyproject.toml`. Pushing a tag that matches it runs
`release.yaml`, which builds wheel, sdist and the plugin zip and creates a draft release;
publish it by hand. Tags with `a`, `b`, `rc` or `dev` become pre-releases.

## Documentation and wiki sync

`docs/` is the source of this wiki: every `docs/*.md` file is a wiki page and the filename is
the page name. The `wiki-sync` workflow copies them to the wiki on every push to the release
or the development branch that touches the docs, the screenshots or the code, and regenerates
the [Code Reference][code-reference] from the docstrings and JSDoc comments,
leaving out the `test/` and `tests/` folders. Edits made directly in the wiki are
overwritten by the next sync; change the file under `docs/` instead, and link another page as
`Page.md`: the sync turns that into a wiki link. `Home`, `_Sidebar` and `_Footer` live only
in the wiki. Preview the generated pages locally with:

```bash
python .github/scripts/build_wiki.py /tmp/wiki-preview
```

[code-reference]: https://github.com/Ajimaru/OctoPrint-Tasmota/wiki/Code-Reference
