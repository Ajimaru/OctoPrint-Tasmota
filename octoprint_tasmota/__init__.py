"""OctoPrint-Tasmota: control Tasmota smart plugs from OctoPrint.

Switches plugs manually, by G-code, @-commands and events, powers off when idle
or on thermal runaway, and records energy and sensor data in SQLite databases.
"""

import logging
import os
import re
import sqlite3
import threading
import time
from contextlib import closing
from datetime import datetime, timedelta
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _pkg_version
from urllib.parse import unquote_plus

import flask
import octoprint.plugin
import requests
from flask_babel import gettext
from octoprint.access.permissions import ADMIN_GROUP, USER_GROUP, Permissions
from octoprint.events import Events
from octoprint.util import RepeatedTimer
from octoprint.util.version import is_octoprint_compatible
from uptime import uptime

try:
    from octoprint.util import ResettableTimer
except ImportError:

    class ResettableTimer(threading.Thread):
        def __init__(
            self,
            interval,
            function,
            args=None,
            kwargs=None,
            on_reset=None,
            on_cancelled=None,
        ):
            threading.Thread.__init__(self)
            self._event = threading.Event()
            self._mutex = threading.Lock()
            self.is_reset = True

            if args is None:
                args = []
            if kwargs is None:
                kwargs = {}

            self.interval = interval
            self.function = function
            self.args = args
            self.kwargs = kwargs
            self.on_cancelled = on_cancelled
            self.on_reset = on_reset

        def run(self):
            while self.is_reset:
                with self._mutex:
                    self.is_reset = False
                self._event.wait(self.interval)

            if not self._event.is_set():
                self.function(*self.args, **self.kwargs)
            with self._mutex:
                self._event.set()

        def cancel(self):
            with self._mutex:
                self._event.set()

            if callable(self.on_cancelled):
                self.on_cancelled()

        def reset(self, interval=None):
            with self._mutex:
                if interval:
                    self.interval = interval

                self.is_reset = True
                self._event.set()
                self._event.clear()

            if callable(self.on_reset):
                self.on_reset()


# Device passwords in request URLs ("password=...") and in logged dicts or JSON.
_URL_PASSWORD = re.compile(r"(password=)([^&\s'\"]*)", re.IGNORECASE)
_DICT_PASSWORD = re.compile(r"""(['"]password['"]\s*:\s*)(['"])(.*?)\2""", re.IGNORECASE)


# OctoPrint's printer states of a print, from its start to its end.
PRINTING_STATES = (
    "STARTING",
    "PRINTING",
    "PAUSING",
    "PAUSED",
    "RESUMING",
    "FINISHING",
    "CANCELLING",
)

# How old the last poll of a device may be to stand in for a meter that does not
# answer at the start or end of a print. What was used since then counts wrongly.
MAX_METER_AGE = timedelta(hours=1)


def redact_credentials(text):
    """Replace device passwords in a log text by one * per character."""
    text = _URL_PASSWORD.sub(
        lambda m: m.group(1) + "*" * len(unquote_plus(m.group(2))), text
    )
    return _DICT_PASSWORD.sub(
        lambda m: m.group(1) + m.group(2) + "*" * len(m.group(3)) + m.group(2), text
    )


class RedactingFormatter(logging.Formatter):
    """Formatter that masks device passwords, tracebacks included."""

    def format(self, record):
        """Format the record and mask device passwords in the result."""
        return redact_credentials(super().format(record))


def query_series(db_path, table, columns, start_date, end_date):
    """Return one row per plug: "ip:idx", then comma-joined timestamps and values.

    A missing reading becomes an empty entry instead of being dropped, so every
    value list stays aligned with the timestamps.
    """
    values = ", ".join(f"group_concat(ifnull({c}, '')) AS {c}" for c in columns)
    query = (
        f"SELECT ip || ':' || idx AS ip, group_concat(timestamp) AS timestamp, {values} "
        f"FROM (SELECT * FROM {table} WHERE timestamp BETWEEN ? AND ? ORDER BY "
        f"timestamp) "
        "GROUP BY ip, idx"
    )
    db = sqlite3.connect(db_path)
    try:
        return db.execute(query, [start_date, end_date]).fetchall()
    finally:
        db.close()


class tasmotaPlugin(
    octoprint.plugin.SettingsPlugin,
    octoprint.plugin.AssetPlugin,
    octoprint.plugin.TemplatePlugin,
    octoprint.plugin.SimpleApiPlugin,
    octoprint.plugin.StartupPlugin,
    octoprint.plugin.ProgressPlugin,
    octoprint.plugin.ShutdownPlugin,
    octoprint.plugin.EventHandlerPlugin,
):
    """OctoPrint plugin that controls Tasmota smart plugs."""

    def __init__(self):
        self.print_job_power = 0.0
        self.print_job_power_start = {}
        self._logger = logging.getLogger("octoprint.plugins.tasmota")
        self._tasmota_logger = logging.getLogger("octoprint.plugins.tasmota.debug")
        self.thermal_runaway_triggered = False
        self.poll_status = None
        self.keepalive_timer = None
        self._last_prune = None
        self.abortTimeout = 0
        self._timeout_value = None
        self._abort_timer = None
        self._countdown_active = False
        self._waitForHeaters = False
        self._waitForTimelapse = False
        self._timelapse_active = False
        self._skipIdleTimer = False
        self.powerOffWhenIdle = False
        self._idleTimer = None
        self._autostart_file = None
        self.print_job_started = False
        self._printer_was_idle = False
        self._storage_interface = None

    ##~~ StartupPlugin mixin

    def on_startup(self, host, port):
        """Set up the debug log file handler and the plugin's databases."""
        # setup customized logger
        from octoprint.logging.handlers import CleaningTimedRotatingFileHandler

        tasmota_logging_handler = CleaningTimedRotatingFileHandler(
            self._settings.get_plugin_logfile_path(postfix="debug"),
            when="D",
            backupCount=3,
        )
        tasmota_logging_handler.setFormatter(
            RedactingFormatter("[%(asctime)s] %(levelname)s: %(message)s")
        )
        tasmota_logging_handler.setLevel(logging.DEBUG)

        self._tasmota_logger.addHandler(tasmota_logging_handler)
        self._tasmota_logger.setLevel(
            logging.DEBUG
            if self._settings.get_boolean(["debug_logging"])
            else logging.INFO
        )
        self._tasmota_logger.propagate = False

        self.energy_db_path = os.path.join(
            self.get_plugin_data_folder(), "energy_data.db"
        )
        if not os.path.exists(self.energy_db_path):
            db = sqlite3.connect(self.energy_db_path)
            cursor = db.cursor()
            cursor.execute(
                "CREATE TABLE energy_data(id INTEGER PRIMARY KEY, ip TEXT, idx TEXT, "
                "timestamp TEXT, current REAL, power REAL, total REAL, voltage REAL)"
            )
            db.commit()
            db.close()

        self.sensor_db_path = os.path.join(
            self.get_plugin_data_folder(), "sensor_data.db"
        )
        if not os.path.exists(self.sensor_db_path):
            db = sqlite3.connect(self.sensor_db_path)
            cursor = db.cursor()
            cursor.execute(
                "CREATE TABLE sensor_data(id INTEGER PRIMARY KEY, ip TEXT, idx TEXT, "
                "timestamp TEXT, temperature REAL, humidity REAL)"
            )
            db.commit()
            db.close()

        # Outside the creation guards, so existing databases get the index too
        self._create_db_indexes()
        self._prune_databases()

        self.abortTimeout = self._settings.get_int(["abortTimeout"])
        self._tasmota_logger.debug("abortTimeout: %s" % self.abortTimeout)

        self.powerOffWhenIdle = self._settings.get_boolean(["powerOffWhenIdle"])
        self._tasmota_logger.debug("powerOffWhenIdle: %s" % self.powerOffWhenIdle)

        self.idleTimeout = self._settings.get_int(["idleTimeout"])
        self._tasmota_logger.debug("idleTimeout: %s" % self.idleTimeout)
        self.idleIgnoreCommands = self._settings.get(["idleIgnoreCommands"])
        self._idleIgnoreCommandsArray = self.idleIgnoreCommands.split(",")
        self._tasmota_logger.debug("idleIgnoreCommands: %s" % self.idleIgnoreCommands)
        self.idleTimeoutWaitTemp = self._settings.get_int(["idleTimeoutWaitTemp"])
        self._tasmota_logger.debug("idleTimeoutWaitTemp: %s" % self.idleTimeoutWaitTemp)

        self._start_idle_timer()

    def on_after_startup(self):
        """Start status polling (if enabled) and the idle and keepalive timers."""
        self._logger.info("Tasmota loaded!")
        if (
            self._settings.get_boolean(["polling_enabled"])
            and self._settings.get_float(["polling_interval"]) > 0
        ):
            self.poll_status = RepeatedTimer(
                float(self._settings.get_float(["polling_interval"])) * 60,
                self.check_statuses,
            )
            self.poll_status.start()
        self._restart_keepalive_timer()

    ##~~ ShutdownPlugin mixin

    def on_shutdown(self):
        """Cancel the polling and keepalive timers without blocking."""
        # Stop our timers so they cannot fire while OctoPrint shuts down. Must not
        # block; the power off itself happens in the Shutdown event handler.
        for timer in (self.poll_status, self.keepalive_timer):
            if timer is not None:
                try:
                    timer.cancel()
                except Exception:
                    pass
        self.poll_status = None
        self.keepalive_timer = None

    ##~~ SettingsPlugin mixin

    def get_settings_defaults(self):
        """Return the default plugin settings."""
        return {
            "debug_logging": False,
            "polling_enabled": False,
            "polling_interval": 5,
            "thermal_runaway_monitoring": False,
            "thermal_runaway_max_bed": 120,
            "thermal_runaway_max_extruder": 300,
            "event_on_error_monitoring": False,
            "event_on_disconnect_monitoring": False,
            "event_on_connecting_monitoring": False,
            "event_on_shutdown_monitoring": False,
            # cool down before an error/disconnect power off, against heat creep
            "event_off_wait_for_heaters": False,
            "arrSmartplugs": [],
            "abortTimeout": 30,
            "powerOffWhenIdle": False,
            "idleTimeout": 30,
            "idleIgnoreCommands": "M105",
            "idleIgnoreHeaters": "",
            "idleTimeoutWaitTemp": 50,
            "idleWaitForTimelapse": True,
            "event_on_upload_monitoring": False,
            "event_on_upload_monitoring_always": False,
            "event_on_upload_monitoring_start_print": False,
            "cost_rate": 0,
            # symbol shown with the cost in the energy graph
            "cost_currency": "",
            "request_timeout": 3,
            # periodic command for a watchdog rule on the device
            "keepalive_enabled": False,
            "keepalive_interval": 1,
            "keepalive_command": "Event KEEPALIVE=1",
            "keepalive_only_while_printing": False,
            # 0 keeps all readings
            "data_retention_days": 0,
        }

    def on_settings_load(self):
        """Return the settings, without device passwords for users who cannot edit
        them.
        """
        data = super().on_settings_load()
        # Device passwords only go to users who may change the settings; the others
        # never send them back, and switching uses the stored credentials.
        if not Permissions.SETTINGS.can():
            for plug in data.get("arrSmartplugs") or []:
                if isinstance(plug, dict) and "password" in plug:
                    plug["password"] = ""
        return data

    def on_settings_save(self, data):
        """Save the settings and update logging, polling and the idle timer
        accordingly.
        """
        old_debug_logging = self._settings.get_boolean(["debug_logging"])
        old_polling_value = self._settings.get_boolean(["polling_enabled"])
        old_polling_timer = self._settings.get(["polling_interval"])
        old_powerOffWhenIdle = self._settings.get_boolean(["powerOffWhenIdle"])

        octoprint.plugin.SettingsPlugin.on_settings_save(self, data)

        self.abortTimeout = self._settings.get_int(["abortTimeout"])
        self.powerOffWhenIdle = self._settings.get_boolean(["powerOffWhenIdle"])

        self.idleTimeout = self._settings.get_int(["idleTimeout"])
        self.idleIgnoreCommands = self._settings.get(["idleIgnoreCommands"])
        self._idleIgnoreCommandsArray = self.idleIgnoreCommands.split(",")
        self.idleTimeoutWaitTemp = self._settings.get_int(["idleTimeoutWaitTemp"])

        if self.powerOffWhenIdle != old_powerOffWhenIdle:
            self._plugin_manager.send_plugin_message(
                self._identifier,
                {
                    "powerOffWhenIdle": self.powerOffWhenIdle,
                    "type": "timeout",
                    "timeout_value": self._timeout_value,
                },
            )

        if self.powerOffWhenIdle == True:
            self._tasmota_logger.debug(
                "Settings saved, Automatic Power Off Enabled, starting idle timer..."
            )
            self._start_idle_timer()
        else:
            self._tasmota_logger.debug(
                "Settings saved, Automatic Power Off Disabled, stopping idle timer..."
            )
            self._stop_idle_timer()

        new_debug_logging = self._settings.get_boolean(["debug_logging"])
        new_polling_value = self._settings.get_boolean(["polling_enabled"])
        new_polling_timer = self._settings.get(["polling_interval"])

        if old_debug_logging != new_debug_logging:
            if new_debug_logging:
                self._tasmota_logger.setLevel(logging.DEBUG)
            else:
                self._tasmota_logger.setLevel(logging.INFO)

        if (
            new_polling_value != old_polling_value
            or old_polling_timer != new_polling_timer
        ):
            if self.poll_status:
                self.poll_status.cancel()
                self.poll_status = None

            if new_polling_value and self._settings.get_float(["polling_interval"]) > 0:
                self.poll_status = RepeatedTimer(
                    self._settings.get_float(["polling_interval"]) * 60,
                    self.check_statuses,
                )
                self.poll_status.start()

        self._restart_keepalive_timer()
        self._prune_databases()

    def get_settings_version(self):
        """Return the current settings schema version."""
        # 14 was used by unreleased test builds; 15 also migrates those.
        return 15

    def on_settings_migrate(self, target, current=None):
        """Migrate the stored plug settings to the current schema version.

        Args:
            target: Settings version to migrate to.
            current: Stored settings version, or None if there is none.
        """
        if current is None:
            # No stored version: a fresh install, or one whose earlier migration failed
            # before OctoPrint wrote the version. Plugs that already carry the newest
            # field were saved by this version and are kept.
            plugs = self._settings.get(["arrSmartplugs"]) or []
            if all("event_on_shutdown" in plug for plug in plugs):
                return
            current = 0
        if current < 6:
            # Reset plug settings to defaults.
            self._logger.debug("Resetting arrSmartplugs for tasmota settings.")
            self._settings.set(
                ["arrSmartplugs"], self.get_settings_defaults()["arrSmartplugs"]
            )
        if current == 6:
            # Add new fields
            arrSmartplugs_new = []
            for plug in self._settings.get(["arrSmartplugs"]):
                plug["automaticShutdownEnabled"] = False
                arrSmartplugs_new.append(plug)
            self._settings.set(["arrSmartplugs"], arrSmartplugs_new)
        if current == 7 or current == 6:
            # Add new fields
            arrSmartplugs_new = []
            for plug in self._settings.get(["arrSmartplugs"]):
                plug["event_on_error"] = False
                plug["event_on_disconnect"] = False
                arrSmartplugs_new.append(plug)
            self._settings.set(["arrSmartplugs"], arrSmartplugs_new)
        if current < 9:
            # Add new fields
            arrSmartplugs_new = []
            for plug in self._settings.get(["arrSmartplugs"]):
                plug["event_on_upload"] = False
                arrSmartplugs_new.append(plug)
            self._settings.set(["arrSmartplugs"], arrSmartplugs_new)
        if current < 10:
            # Add new fields
            arrSmartplugs_new = []
            for plug in self._settings.get(["arrSmartplugs"]):
                plug["event_on_connecting"] = False
                arrSmartplugs_new.append(plug)
            self._settings.set(["arrSmartplugs"], arrSmartplugs_new)
        if current < 11:
            # Add new fields
            arrSmartplugs_new = []
            for plug in self._settings.get(["arrSmartplugs"]):
                plug["is_led"] = False
                plug["brightness"] = 50
                arrSmartplugs_new.append(plug)
            self._settings.set(["arrSmartplugs"], arrSmartplugs_new)
        if current < 12:
            # Add new fields
            arrSmartplugs_new = []
            for plug in self._settings.get(["arrSmartplugs"]):
                plug["is_sensor_only"] = False
                arrSmartplugs_new.append(plug)
            self._settings.set(["arrSmartplugs"], arrSmartplugs_new)
        if current < 13:
            # Brightness slider for dimmable lights, off by default
            arrSmartplugs_new = []
            for plug in self._settings.get(["arrSmartplugs"]):
                plug["is_dimmable"] = False
                arrSmartplugs_new.append(plug)
            self._settings.set(["arrSmartplugs"], arrSmartplugs_new)
        if current < 15:
            # Off for every device; setdefault keeps values from test builds.
            arrSmartplugs_new = []
            for plug in self._settings.get(["arrSmartplugs"]):
                plug.setdefault("event_on_shutdown", False)
                plug.setdefault("hide_off", False)
                plug.setdefault("confirm_off", False)
                plug.setdefault("keepalive", False)
                arrSmartplugs_new.append(plug)
            self._settings.set(["arrSmartplugs"], arrSmartplugs_new)

    ##~~ AssetPlugin mixin

    def get_assets(self):
        """Return the plugin's JavaScript and CSS assets for the running OctoPrint
        version.
        """
        css = [
            "vendor/css/fontawesome-iconpicker.css",
            "css/tasmota.css",
            "css/settings_help.css",
        ]

        if not is_octoprint_compatible(">=1.5.0"):
            css += [
                "vendor/css/font-awesome.min.css",
                "vendor/css/font-awesome-v4-shims.min.css",
            ]

        return {
            "js": [
                "vendor/js/jquery-ui.min.js",
                "vendor/js/knockout-sortable.1.2.0.js",
                "vendor/js/fontawesome-iconpicker.js",
                "js/ko.iconpicker.js",
                "vendor/js/plotly-latest.min.js",
                "vendor/js/knockout-bootstrap.min.js",
                "vendor/js/ko.observableDictionary.js",
                "js/tasmota.js",
                "js/settings_help.js",
            ],
            "css": css,
        }

    ##~~ TemplatePlugin mixin

    def get_template_vars(self):
        """Expose the plugin version to the settings header."""
        return {"version": self._plugin_version}

    def is_template_autoescaped(self):
        """Enable autoescaping for the plugin's templates."""
        return True

    def get_template_configs(self):
        """Register the navbar, settings, tab and sidebar templates."""
        return [
            {
                "type": "navbar",
                "custom_bindings": True,
                "classes": ["hide_popover_content"],
            },
            {"type": "settings", "custom_bindings": True},
            {
                "type": "tab",
                "custom_bindings": True,
                "data_bind": "visible: show_ui_elements",
            },
            {
                "type": "sidebar",
                "icon": "plug",
                "custom_bindings": True,
                "data_bind": "visible: show_sidebar",
                "template": "tasmota_sidebar.jinja2",
                "template_header": "tasmota_sidebar_header.jinja2",
            },
        ]

    ##~~ ProgressPlugin mixin

    def on_print_progress(self, storage, path, progress):
        """Reset the idle timer while a print makes progress."""
        if self.powerOffWhenIdle == True and not (self._skipIdleTimer == True):
            self._tasmota_logger.debug(
                "Resetting idle timer during print progress (%s)..." % progress
            )
            self._waitForHeaters = False
            self._reset_idle_timer()

    ##~~ EventHandlerPlugin mixin

    def on_event(self, event, payload):
        """Switch plugs and manage the idle timer in response to OctoPrint events."""
        # Error Event
        if event == Events.ERROR and self._settings.get_boolean(
            ["event_on_error_monitoring"]
        ):
            self._tasmota_logger.debug("powering off due to %s event." % event)
            self._power_off_for_event(event, "event_on_error")

        if (
            event == Events.CONNECTING
            and self._settings.get_boolean(["event_on_connecting_monitoring"])
            and self._printer.is_closed_or_error
        ):
            self._tasmota_logger.debug("powering on due to %s event." % event)
            for plug in self._settings.get(["arrSmartplugs"]):
                if plug["event_on_connecting"] == True:
                    self._tasmota_logger.debug(
                        "powering on %s:%s due to %s event."
                        % (plug["ip"], plug["idx"], event)
                    )
                    self.turn_on(plug["ip"], plug["idx"])

        # Disconnected Event
        if event == Events.DISCONNECTED and self._settings.get_boolean(
            ["event_on_disconnect_monitoring"]
        ):
            self._tasmota_logger.debug("powering off due to %s event." % event)
            self._power_off_for_event(event, "event_on_disconnect")

        # Shutdown Event
        if event == Events.SHUTDOWN and self._settings.get_boolean(
            ["event_on_shutdown_monitoring"]
        ):
            # Synchronous on purpose: this is the last event OctoPrint handles, so a
            # background thread would be stopped before it sent anything.
            self._tasmota_logger.debug("powering off due to %s event." % event)
            for plug in self._settings.get(["arrSmartplugs"]):
                if plug.get("event_on_shutdown"):
                    self._tasmota_logger.debug(
                        "powering off %s:%s due to %s event."
                        % (plug["ip"], plug["idx"], event)
                    )
                    self.turn_off(plug["ip"], plug["idx"])

        # Client Opened Event
        if event == Events.CLIENT_OPENED:
            self._plugin_manager.send_plugin_message(
                self._identifier,
                {
                    "powerOffWhenIdle": self.powerOffWhenIdle,
                    "type": "timeout",
                    "timeout_value": self._timeout_value,
                },
            )
            return

        # Printer Connected Event
        if event == Events.CONNECTED:
            if self.thermal_runaway_triggered:
                self._plugin_manager.send_plugin_message(
                    self._identifier, {"thermal_runaway": True, "type": "connection"}
                )
                self._tasmota_logger.debug(
                    "thermal runaway event triggered prior to last connection."
                )
                self.thermal_runaway_triggered = False
            if self._autostart_file:
                self._tasmota_logger.debug(
                    "printer connected starting print of %s" % self._autostart_file
                )
                self._printer.select_file(
                    self._autostart_file, False, printAfterSelect=True
                )
                self._autostart_file = None

        # File Uploaded Event
        if event == Events.UPLOAD and self._settings.get_boolean(
            ["event_on_upload_monitoring"]
        ):
            if payload.get("print", False) or self._settings.get_boolean(
                ["event_on_upload_monitoring_always"]
            ):  # implemented in OctoPrint version 1.4.1
                self._tasmota_logger.debug(
                    "File uploaded: %s. Turning enabled plugs on."
                    % payload.get("name", "")
                )
                self._tasmota_logger.debug("Clearing autostart.")
                self._autostart_file = None
                self._tasmota_logger.debug(payload)
                for plug in self._settings.get(["arrSmartplugs"]):
                    self._tasmota_logger.debug(plug)
                    if plug["event_on_upload"] is True:
                        self._tasmota_logger.debug(
                            "powering on %s due to %s event." % (plug["ip"], event)
                        )
                        self.turn_on(plug["ip"], plug["idx"])
                        response = self.check_status(plug["ip"], plug["idx"])
                        if response["currentState"] == "on":
                            self._tasmota_logger.debug(
                                "power on successful for %s attempting connection in %s "
                                "seconds"
                                % (plug["ip"], plug.get("autoConnectDelay", "0"))
                            )
                            if (
                                payload.get("path", False)
                                and payload.get("target") == "local"
                                and (
                                    payload.get("print", False)
                                    or self._settings.get_boolean(
                                        ["event_on_upload_monitoring_start_print"]
                                    )
                                )
                            ):
                                if self._printer.is_ready():
                                    self._printer.select_file(
                                        payload.get("path"), False, printAfterSelect=True
                                    )
                                else:
                                    self._autostart_file = payload.get("path")

        if event == Events.PRINTER_STATE_CHANGED:
            if (payload or {}).get("state_id") not in PRINTING_STATES:
                self._printer_was_idle = True

        # Print Started Event. Some connectors report a resumed print as started again;
        # unless the printer was idle in between, its energy counts from the real start.
        goes_on = self.print_job_started and not self._printer_was_idle
        if (
            event == Events.PRINT_STARTED
            and not goes_on
            and self._settings.get_float(["cost_rate"]) > 0
        ):
            self._printer_was_idle = False
            self.print_job_started = True
            self._tasmota_logger.debug(payload.get("path", None))
            if self.thermal_runaway_triggered:
                self._plugin_manager.send_plugin_message(
                    self._identifier, {"thermal_runaway": True, "type": "connection"}
                )
                self._tasmota_logger.debug(
                    "thermal runaway event triggered prior to last connection."
                )
                self.thermal_runaway_triggered = False
            # Meter readings per device, so the print end can take the difference
            self.print_job_power_start = {}
            for plug in self._settings.get(["arrSmartplugs"]):
                total = self._energy_total(plug)
                if total is not None:
                    self.print_job_power_start[self._plug_key(plug)] = total
            self._tasmota_logger.debug(
                "energy counters at print start: %s" % self.print_job_power_start
            )

        if event == Events.PRINT_STARTED:
            self._autostart_file = None

        if event == Events.PRINT_STARTED and self.powerOffWhenIdle:
            if self._abort_timer is not None:
                self._abort_timer.cancel()
                self._abort_timer = None
                self._tasmota_logger.debug(
                    "Power off aborted because starting new print."
                )
            if self._idleTimer is not None:
                self._reset_idle_timer()
            self._timeout_value = None
            self._plugin_manager.send_plugin_message(
                self._identifier,
                {
                    "powerOffWhenIdle": self.powerOffWhenIdle,
                    "type": "timeout",
                    "timeout_value": self._timeout_value,
                },
            )

        # Print Cancelled/Done Events
        if event == Events.PRINT_DONE and self.print_job_started:
            self._tasmota_logger.debug(payload)

            try:
                self.print_job_power = self._print_energy_used()
                self._tasmota_logger.debug("power used: %s kWh" % self.print_job_power)
                power_cost = self.print_job_power * self._settings.get_float(
                    ["cost_rate"]
                )
                self._tasmota_logger.debug("power total cost: %s" % power_cost)
                try:
                    self._storage_interface = self._file_manager._storage(
                        payload.get("origin", "local")
                    )
                    self._storage_interface.set_additional_metadata(
                        payload.get("path"),
                        "statistics",
                        {
                            "lastPowerCost": {
                                "_default": float("{:.4f}".format(power_cost))
                            }
                        },
                        merge=True,
                    )
                except Exception:
                    # Some storages (SD card, connector-backed ones) keep no custom
                    # metadata; that must not abort the rest of this handler.
                    self._tasmota_logger.debug(
                        "could not store power cost metadata for %s"
                        % payload.get("path"),
                        exc_info=True,
                    )
            finally:
                self._autostart_file = None
                self.print_job_power = 0.0
                self.print_job_power_start = {}
                self.print_job_started = False

        if event == Events.PRINT_CANCELLED:
            self._autostart_file = None
            self.print_job_power = 0.0
            self.print_job_power_start = {}
            self.print_job_started = False

        # Timelapse events
        if self.powerOffWhenIdle == True and event == Events.MOVIE_RENDERING:
            self._tasmota_logger.debug(
                "Timelapse generation started: %s" % payload.get("movie_basename", "")
            )
            self._timelapse_active = True
        if (
            self._timelapse_active
            and event == Events.MOVIE_DONE
            or event == Events.MOVIE_FAILED
        ):
            self._tasmota_logger.debug(
                "Timelapse generation finished: %s. Return Code: %s"
                % (
                    payload.get("movie_basename", ""),
                    payload.get("returncode", "completed"),
                )
            )
            self._timelapse_active = False

    def _connect_printer(self):
        """Connect to the printer with the connection saved in OctoPrint.

        OctoPrint 2 connects through a connector (serial, Moonraker, Bambu, …)
        and takes the serial one if none is named. OctoPrint 1 only knows the
        serial port.
        """
        try:
            preferred = ["printerConnection", "preferred"]
            connector = self._settings.global_get([*preferred, "connector"])
            if connector:
                self._logger.info("Connecting to the printer via %s", connector)
                self._printer.connect(
                    connector=connector,
                    parameters=self._settings.global_get([*preferred, "parameters"])
                    or {},
                )
            else:
                self._logger.info("Connecting to the printer")
                self._printer.connect(
                    port=self._settings.global_get(["serial", "port"]),
                    baudrate=self._settings.global_get(["serial", "baudrate"]),
                )
        except Exception:
            self._logger.exception("Could not connect to the printer")

    ##~~ SimpleApiPlugin mixin

    def turn_on(self, plugip, plugidx):
        """Turn a plug on, optionally with a delayed backlog command, and report the
        state.

        Args:
            plugip: Host of the plug.
            plugidx: Relay index on the plug.
        """
        self._tasmota_logger.debug("Turning on %s index %s." % (plugip, plugidx))
        plug = self.plug_search(
            self._settings.get(["arrSmartplugs"]), "ip", plugip, "idx", plugidx
        )
        try:
            if plug["use_backlog"] and int(plug["backlog_on_delay"]) > 0:
                backlog_command = "backlog delay {};Power{} on;".format(
                    int(plug["backlog_on_delay"]) * 10, plug["idx"]
                )
                requests.get(
                    "http://{}/cm".format(plugip),
                    params={
                        "user": plug["username"],
                        "password": plug["password"],
                        "cmnd": backlog_command,
                    },
                    timeout=self._settings.get_int(["request_timeout"]),
                )
                response = {}
                response["POWER%s" % plug["idx"]] = "ON"
            else:
                webresponse = requests.get(
                    "http://{}/cm".format(plugip),
                    params={
                        "user": plug["username"],
                        "password": plug["password"],
                        "cmnd": "Power{} on".format(plug["idx"]),
                    },
                    timeout=self._settings.get_int(["request_timeout"]),
                )
                response = webresponse.json()
            chk = self._power_state(response, plug["idx"]) or "UNKNOWN"
        except Exception as e:
            self._log_connection_error(plug["ip"], e)
            response = "Unknown error turning on %s index %s." % (plugip, plugidx)
            chk = "UNKNOWN"

        self._tasmota_logger.debug("Response: %s" % response)

        if chk.upper() in ["ON", "1"]:
            if plug["autoConnect"] and self._printer.is_closed_or_error():
                c = threading.Timer(int(plug["autoConnectDelay"]), self._connect_printer)
                c.daemon = True
                c.start()
            if plug["sysCmdOn"]:
                t = threading.Timer(
                    int(plug["sysCmdOnDelay"]), os.system, args=[plug["sysRunCmdOn"]]
                )
                t.daemon = True
                t.start()
            if self.powerOffWhenIdle == True and plug["automaticShutdownEnabled"] == True:
                self._tasmota_logger.debug(
                    "Resetting idle timer since plug %s:%s was just turned on."
                    % (plugip, plugidx)
                )
                self._waitForHeaters = False
                self._reset_idle_timer()
            self._plugin_manager.send_plugin_message(
                self._identifier, {"currentState": "on", "ip": plugip, "idx": plugidx}
            )

    def turn_off(self, plugip, plugidx):
        """Turn a plug off, optionally with a delayed backlog command, and report the
        state.

        Args:
            plugip: Host of the plug.
            plugidx: Relay index on the plug.
        """
        plug = self.plug_search(
            self._settings.get(["arrSmartplugs"]), "ip", plugip, "idx", plugidx
        )
        self._tasmota_logger.debug("Turning off %s " % plug)
        try:
            if plug["use_backlog"] and int(plug["backlog_off_delay"]) > 0:
                self._tasmota_logger.debug(
                    "Using backlog commands with a delay value of %s"
                    % str(int(plug["backlog_off_delay"]) * 10)
                )
                backlog_command = "backlog delay {};Power{} off;".format(
                    int(plug["backlog_off_delay"]) * 10, plug["idx"]
                )
                requests.get(
                    "http://{}/cm".format(plugip),
                    params={
                        "user": plug["username"],
                        "password": plug["password"],
                        "cmnd": backlog_command,
                    },
                    timeout=self._settings.get_int(["request_timeout"]),
                )
                response = {}
                response["POWER%s" % plug["idx"]] = "OFF"
            if plug["sysCmdOff"]:
                self._tasmota_logger.debug(
                    "Running system command: %s in %s"
                    % (plug["sysRunCmdOff"], plug["sysCmdOffDelay"])
                )
                t = threading.Timer(
                    int(plug["sysCmdOffDelay"]), os.system, args=[plug["sysRunCmdOff"]]
                )
                t.daemon = True
                t.start()
            if plug["autoDisconnect"] and self._printer.is_operational():
                self._tasmota_logger.debug("Disconnnecting from printer")
                self._printer.disconnect()
                time.sleep(int(plug["autoDisconnectDelay"]))
            if not plug["use_backlog"]:
                self._tasmota_logger.debug("Not using backlog commands")
                webresponse = requests.get(
                    "http://{}/cm".format(plugip),
                    params={
                        "user": plug["username"],
                        "password": plug["password"],
                        "cmnd": "Power{} off".format(plug["idx"]),
                    },
                    timeout=self._settings.get_int(["request_timeout"]),
                )
                response = webresponse.json()
            chk = self._power_state(response, plug["idx"]) or "UNKNOWN"
            if chk.upper() in ["OFF", "0"]:
                self._plugin_manager.send_plugin_message(
                    self._identifier,
                    {"currentState": "off", "ip": plugip, "idx": plugidx},
                )
        except Exception as e:
            self._log_connection_error(plug["ip"], e)
            response = "Unknown error turning off %s index %s." % (plugip, plugidx)

        self._tasmota_logger.debug(response)

    def _log_connection_error(self, host, error):
        """Log a failed device request; the traceback only with debug logging on."""
        self._tasmota_logger.error(
            "Invalid ip or unknown error connecting to %s: %s"
            % (host, type(error).__name__),
            exc_info=self._tasmota_logger.isEnabledFor(logging.DEBUG),
        )

    def check_statuses(self):
        """Check the state of every configured plug, pruning the databases once a day."""
        # Long-running instances prune once a day, not only at startup.
        if self._last_prune is None or datetime.now() - self._last_prune > timedelta(
            days=1
        ):
            self._prune_databases()
        for plug in self._settings.get(["arrSmartplugs"]):
            self.check_status(plug["ip"], plug["idx"])

    def check_status(self, plugip, plugidx):
        """Query a plug's power and sensor state and send it to the frontend.

        Args:
            plugip: Host of the plug.
            plugidx: Relay index on the plug.
        """
        self._tasmota_logger.debug("Checking status of %s index %s." % (plugip, plugidx))
        if plugip != "":
            try:
                plug = self.plug_search(
                    self._settings.get(["arrSmartplugs"]), "ip", plugip, "idx", plugidx
                )
                self._tasmota_logger.debug(plug)
                webresponse = requests.get(
                    "http://{}/cm".format(plugip),
                    params={
                        "user": plug["username"],
                        "password": plug["password"],
                        "cmnd": "Status 0",
                    },
                    timeout=self._settings.get_int(["request_timeout"]),
                )
                self._tasmota_logger.debug(
                    "check status code: {}".format(webresponse.status_code)
                )
                self._tasmota_logger.debug(
                    "check status text: {}".format(webresponse.text)
                )
                response = webresponse.json()
                self._tasmota_logger.debug(
                    "%s index %s response: %s" % (plugip, plugidx, response)
                )
                chk = self._power_state(response.get("StatusSTS") or {}, plugidx)
                if chk is None:
                    chk = "UNKNOWN"
                # Status 0 already carries the brightness; lights with several
                # separately dimmable channels are not covered.
                dimmer = (
                    self.lookup(response, *["StatusSTS", "Dimmer"])
                    if plug.get("is_dimmable")
                    else None
                )
                energy_data = self.lookup(response, *["StatusSNS", "ENERGY"])
                if energy_data is not None:
                    today = datetime.today()
                    c = self.lookup(response, *["StatusSNS", "ENERGY", "Current"])
                    if isinstance(c, list):
                        c = c[int(plugidx) - 1]
                    p = self.lookup(response, *["StatusSNS", "ENERGY", "Power"])
                    if isinstance(p, list):
                        p = p[int(plugidx) - 1]
                    t = self.lookup(response, *["StatusSNS", "ENERGY", "Total"])
                    if isinstance(t, list):
                        t = t[int(plugidx) - 1]
                    v = self.lookup(response, *["StatusSNS", "ENERGY", "Voltage"])
                    if isinstance(v, list):
                        v = v[int(plugidx) - 1]
                    self._tasmota_logger.debug("Energy Data: %s" % energy_data)
                    self._logger.debug(
                        "Inserting data: {} : {}".format(
                            [
                                "ip",
                                "idx",
                                "timestamp",
                                "current",
                                "power",
                                "total",
                                "voltage",
                            ],
                            [plugip, plugidx, today.isoformat(" "), c, p, t, v],
                        )
                    )
                    db = sqlite3.connect(self.energy_db_path)
                    cursor = db.cursor()
                    cursor.execute(
                        "INSERT INTO energy_data(ip, idx, timestamp, current, power, "
                        "total, voltage) VALUES(?,?,?,?,?,?,?)",
                        [plugip, plugidx, today.isoformat(" "), c, p, t, v],
                    )
                    db.commit()
                    db.close()
                if plug["sensor_identifier"] != "":
                    sensor_data = self.lookup(
                        response, *["StatusSNS", plug["sensor_identifier"]]
                    )
                    if sensor_data is not None:
                        today = datetime.today()
                        t = self.lookup(
                            response,
                            *["StatusSNS", plug["sensor_identifier"], "Temperature"],
                        )
                        h = self.lookup(
                            response,
                            *["StatusSNS", plug["sensor_identifier"], "Humidity"],
                        )
                        self._tasmota_logger.debug("Sensor Data: %s" % sensor_data)
                        db = sqlite3.connect(self.sensor_db_path)
                        cursor = db.cursor()
                        cursor.execute(
                            "INSERT INTO sensor_data(ip, idx, timestamp, temperature, "
                            "humidity) VALUES(?,?,?,?,?)",
                            [plugip, plugidx, today.isoformat(" "), t, h],
                        )
                        db.commit()
                        db.close()
                else:
                    sensor_data = None
            except Exception as e:
                self._log_connection_error(plugip, e)
                response = "unknown error with %s." % plugip
                chk = "UNKNOWN"
                energy_data = None
                sensor_data = None
                dimmer = None

            self._tasmota_logger.debug("%s index %s is %s" % (plugip, plugidx, chk))
            if chk.upper() in ["ON", "1"]:
                response = {
                    "currentState": "on",
                    "ip": plugip,
                    "idx": plugidx,
                    "energy_data": energy_data,
                    "sensor_data": sensor_data,
                }
                if (
                    self._settings.get_boolean(["powerOffWhenIdle"])
                    and plug["automaticShutdownEnabled"]
                    and self._abort_timer is None
                    and (self._idleTimer is None or not self._idleTimer.is_alive())
                ):
                    self._tasmota_logger.debug(
                        "Starting idle timer since ON state was detected for %s:%s"
                        % (plugip, plugidx)
                    )
                    self._reset_idle_timer()
            elif chk.upper() in ["OFF", "0"]:
                response = {
                    "currentState": "off",
                    "ip": plugip,
                    "idx": plugidx,
                    "energy_data": energy_data,
                    "sensor_data": sensor_data,
                }
            else:
                self._tasmota_logger.debug(response)
                response = {
                    "currentState": "unknown",
                    "ip": plugip,
                    "idx": plugidx,
                    "energy_data": energy_data,
                    "sensor_data": sensor_data,
                }

            if dimmer is not None:
                response["dimmer"] = dimmer
            self._plugin_manager.send_plugin_message(self._identifier, response)
            return response

    def set_dimmer(self, plugip, plugidx, value):
        """
        Set the brightness (0-100) of a dimmable plug and return its fresh status,
        or None if the plug is unknown or not dimmable. 0 is sent as Power off:
        "Dimmer 0" would be stored, and the next power on would stay dark.
        """
        plug = self.plug_search(
            self._settings.get(["arrSmartplugs"]), "ip", plugip, "idx", plugidx
        )
        if plug is None or not plug.get("is_dimmable"):
            return None
        self._tasmota_logger.debug(
            "Setting dimmer of %s index %s to %s." % (plugip, plugidx, value)
        )
        command = (
            "Dimmer {}".format(value) if value > 0 else "Power{} off".format(plugidx)
        )
        try:
            requests.get(
                "http://{}/cm".format(plugip),
                params={
                    "user": plug["username"],
                    "password": plug["password"],
                    "cmnd": command,
                },
                timeout=self._settings.get_int(["request_timeout"]),
            )
        except Exception as e:
            # Only the type: the request URL in the message carries the password.
            self._tasmota_logger.warning(
                "Could not set dimmer of %s index %s: %s"
                % (plugip, plugidx, type(e).__name__)
            )
        return self.check_status(plugip, plugidx)

    def checkSetOption26(self, plugip, username, password):
        """Return the plug's SetOption26 response (relay numbering for single relays)."""
        webresponse = requests.get(
            "http://{}/cm".format(plugip),
            params={"user": username, "password": password, "cmnd": "SetOption26"},
            timeout=self._settings.get_int(["request_timeout"]),
        )
        response = webresponse.json()
        self._tasmota_logger.debug(response)
        return response

    def setSetOption26(self, plugip, username, password):
        """Enable SetOption26 on the plug and return its response."""
        webresponse = requests.get(
            "http://{}/cm".format(plugip),
            params={"user": username, "password": password, "cmnd": "SetOption26 ON"},
            timeout=self._settings.get_int(["request_timeout"]),
        )
        response = webresponse.json()
        self._tasmota_logger.debug(response)
        return response

    def get_api_commands(self):
        """Return the simple API commands and their required parameters."""
        return {
            "turnOn": ["ip", "idx"],
            "turnOff": ["ip", "idx"],
            "setDimmer": ["ip", "idx", "value"],
            "checkSetOption26": ["ip", "username", "password"],
            "setSetOption26": ["ip", "username", "password"],
            "enableAutomaticShutdown": [],
            "disableAutomaticShutdown": [],
            "abortAutomaticShutdown": [],
        }

    def on_api_command(self, command, data):
        """Handle a simple API command; requires the control permission.

        checkSetOption26 and setSetOption26 also require the settings
        permission, because they contact the host and credentials from the request.
        """
        self._tasmota_logger.debug(data)
        if not Permissions.PLUGIN_TASMOTA_CONTROL.can():
            return flask.make_response("Insufficient rights", 403)
        # These two contact the host and credentials named in the request: settings
        # editors only, like the device editor that sends them.
        if command in ("checkSetOption26", "setSetOption26") and not (
            Permissions.SETTINGS.can()
        ):
            return flask.make_response("Insufficient rights", 403)

        if command == "turnOn":
            self.turn_on("{ip}".format(**data), "{idx}".format(**data))
        # return flask.jsonify(
        #     self.check_status("{ip}".format(**data), "{idx}".format(**data))
        # )
        elif command == "turnOff":
            # Manual power off can be disabled per device; enforced here too, not
            # only in the UI. Automation calls turn_off directly and still works.
            plug = self.plug_search(
                self._settings.get(["arrSmartplugs"]),
                "ip",
                "{ip}".format(**data),
                "idx",
                "{idx}".format(**data),
            )
            if plug is not None and plug.get("hide_off"):
                return flask.make_response(
                    "Manual power off is disabled for this device", 403
                )
            self.turn_off("{ip}".format(**data), "{idx}".format(**data))
        # return flask.jsonify(
        #     self.check_status("{ip}".format(**data), "{idx}".format(**data))
        # )
        elif command == "setDimmer":
            try:
                value = int(data["value"])
            except (TypeError, ValueError):
                value = None
            if value is None or not 0 <= value <= 100:
                return flask.make_response(
                    "Dimmer value must be a number from 0 to 100", 400
                )
            result = self.set_dimmer("{ip}".format(**data), "{idx}".format(**data), value)
            if result is None:
                return flask.make_response("Device is not configured as dimmable", 400)
            return flask.jsonify(result)
        elif command == "checkSetOption26":
            response = self.checkSetOption26(
                "{ip}".format(**data),
                "{username}".format(**data),
                "{password}".format(**data),
            )
            return flask.jsonify(response)
        elif command == "setSetOption26":
            response = self.setSetOption26(
                "{ip}".format(**data),
                "{username}".format(**data),
                "{password}".format(**data),
            )
            return flask.jsonify(response)
        elif command == "enableAutomaticShutdown":
            self.powerOffWhenIdle = True
        elif command == "disableAutomaticShutdown":
            self.powerOffWhenIdle = False
        elif command == "abortAutomaticShutdown":
            if self._abort_timer is not None:
                self._abort_timer.cancel()
                self._abort_timer = None
            self._timeout_value = None
            for plug in self._settings.get(["arrSmartplugs"]):
                if plug["use_backlog"] and int(plug["backlog_off_delay"]) > 0:
                    webresponse = requests.get(
                        "http://{}/cm".format(plug["ip"]),
                        params={
                            "user": plug["username"],
                            "password": plug["password"],
                            "cmnd": "backlog",
                        },
                        timeout=self._settings.get_int(["request_timeout"]),
                    )
                    self._tasmota_logger.debug(
                        "Cleared countdown rules for %s" % plug["ip"]
                    )
                    self._tasmota_logger.debug(webresponse)
            self._tasmota_logger.debug("Power off aborted.")
            self._tasmota_logger.debug("Restarting idle timer.")
            self._reset_idle_timer()

        if command == "enableAutomaticShutdown" or command == "disableAutomaticShutdown":
            self._tasmota_logger.debug(
                "Automatic power off setting changed: %s" % self.powerOffWhenIdle
            )
            self._settings.set_boolean(["powerOffWhenIdle"], self.powerOffWhenIdle)
            self._settings.save()
        # eventManager().fire(Events.SETTINGS_UPDATED)
        if (
            command == "enableAutomaticShutdown"
            or command == "disableAutomaticShutdown"
            or command == "abortAutomaticShutdown"
        ):
            self._plugin_manager.send_plugin_message(
                self._identifier,
                {
                    "powerOffWhenIdle": self.powerOffWhenIdle,
                    "type": "timeout",
                    "timeout_value": self._timeout_value,
                },
            )

    def on_api_get(self, request):
        """Return energy data or trigger a status check; needs the view permission."""
        if not Permissions.PLUGIN_TASMOTA_VIEW.can():
            return flask.make_response("Insufficient rights", 403)

        if request.args.get("getEnergyData"):
            self._logger.info(request.args)
            response = {}
            start_date = request.args.get(
                "start_date", datetime.now().date() - timedelta(days=1)
            )
            end_date = request.args.get(
                "end_date", datetime.now().date() + timedelta(days=1)
            )

            response["energy_data"] = query_series(
                self.energy_db_path,
                "energy_data",
                ["current", "power", "total"],
                start_date,
                end_date,
            )
            response["sensor_data"] = query_series(
                self.sensor_db_path,
                "sensor_data",
                ["temperature", "humidity"],
                start_date,
                end_date,
            )

            return flask.jsonify(response)

        if request.args.get("checkStatus"):
            return flask.jsonify(
                self.check_status(request.args.get("ip"), request.args.get("idx"))
            )
        return None

    def is_api_protected(self):
        """Restrict the simple API to logged-in users."""
        return True

    ##~~ Gcode processing hook

    def gcode_off(self, plug):
        """Turn a plug off from G-code unless it warns while the printer is printing."""
        self._tasmota_logger.debug("Sending gcode off")
        if plug["warnPrinting"] and self._printer.is_printing():
            self._tasmota_logger.info(
                "Not powering off %s because printer is printing." % plug["label"]
            )
        else:
            self._tasmota_logger.debug(
                "Sending turn off for %s index %s" % (plug["ip"], plug["idx"])
            )
            self.turn_off(plug["ip"], plug["idx"])

    def gcode_on(self, plug):
        """Turn a plug on from G-code."""
        self.turn_on(plug["ip"], plug["idx"])

    def gcode_led(self, plugip, led_data):
        """Set the color and brightness of the LED plugs from an M150 command.

        Args:
            plugip: Host of the LED plug.
            led_data: Parsed LEDRed, LEDGreen, LEDBlue, LEDWhite and
                LEDBrightness values.
        """
        self._tasmota_logger.debug(
            "Received LED Command for {} with parameters {}".format(plugip, led_data)
        )
        for plug in self._settings.get(["arrSmartplugs"]):
            if plug["is_led"]:
                if led_data["LEDBrightness"] == -1:
                    led_data["LEDBrightness"] = plug["brightness"]
                try:
                    requests.get(
                        "http://{}/cm".format(plugip),
                        params={
                            "user": plug["username"],
                            "password": plug["password"],
                            "cmnd": "backlog dimmer {}; color2 {},{},{}; white {}; "
                            "power{} on".format(
                                led_data["LEDBrightness"],
                                led_data["LEDRed"],
                                led_data["LEDGreen"],
                                led_data["LEDBlue"],
                                led_data["LEDWhite"],
                                plug["idx"],
                            ),
                        },
                        timeout=self._settings.get_int(["request_timeout"]),
                    )
                    self._plugin_manager.send_plugin_message(
                        self._identifier,
                        {
                            "currentState": "on",
                            "ip": plug["ip"],
                            "idx": plug["idx"],
                            "color": led_data,
                        },
                    )
                except Exception as e:
                    self._logger.debug("Error: {}".format(e))

    def process_echo(self, comm, line, *args, **kwargs):
        """Received-line hook: turn a TASMOTA_M150 echo into an LED command.

        Returns:
            The unchanged line.
        """
        if not line.startswith("TASMOTA_M150"):
            return line

        plugip = None
        workleds = {
            "LEDRed": 0,
            "LEDBlue": 0,
            "LEDGreen": 0,
            "LEDWhite": 0,
            "LEDBrightness": -1,
        }
        workval = line.upper().split()
        for i in workval:
            firstchar = str(i[0].upper())
            leddata = str(i[1:].strip())
            if not leddata.isdigit() and firstchar not in ["I", "T"]:
                self._tasmota_logger.debug(leddata)
                return line

            if firstchar == "T":
                continue
            elif firstchar == "I":
                plugip = leddata
            elif firstchar == "R":
                workleds["LEDRed"] = int(leddata)
            elif firstchar == "G" or firstchar == "U":
                workleds["LEDGreen"] = int(leddata)
            elif firstchar == "B":
                workleds["LEDBlue"] = int(leddata)
            elif firstchar == "W":
                workleds["LEDWhite"] = int(float(leddata) / 255 * 100)
            elif firstchar == "P":
                workleds["LEDBrightness"] = int(float(leddata) / 255 * 100)
            else:
                self._tasmota_logger.debug(leddata)

        if plugip is not None:
            t = threading.Timer(0, self.gcode_led, [plugip, workleds])
            t.daemon = True
            t.start()

    def processGCODE(self, comm_instance, phase, cmd, cmd_type, gcode, *args, **kwargs):
        """Queuing hook: handle M80/M81 plug commands and M150 LED commands."""
        if gcode:
            if gcode in ["M80", "M81"] and cmd.count(" ") >= 2:
                plugip = cmd.split()[1]
                plugidx = cmd.split()[2]
                for plug in self._settings.get(["arrSmartplugs"]):
                    if (
                        plug["ip"].upper() == plugip.upper()
                        and plug["idx"] == plugidx
                        and plug["gcodeEnabled"]
                    ):
                        if cmd.startswith("M80"):
                            self._tasmota_logger.debug(
                                "Received M80 command, attempting power on of %s index "
                                "%s." % (plugip, plugidx)
                            )
                            t = threading.Timer(
                                int(plug["gcodeOnDelay"]), self.gcode_on, [plug]
                            )
                            t.daemon = True
                            t.start()
                            return
                        elif cmd.startswith("M81"):
                            self._tasmota_logger.debug(
                                "Received M81 command, attempting power off of %s index "
                                "%s." % (plugip, plugidx)
                            )
                            t = threading.Timer(
                                int(plug["gcodeOffDelay"]), self.gcode_off, [plug]
                            )
                            t.daemon = True
                            t.start()
                            return
                        else:
                            return
            elif gcode == "M150":
                self.process_echo(
                    comm_instance, "TASMOTA_{}".format(cmd), *args, **kwargs
                )
            elif self.powerOffWhenIdle and gcode not in self._idleIgnoreCommandsArray:
                self._waitForHeaters = False
                self._reset_idle_timer()
            return

    def processAtCommand(
        self, comm_instance, phase, command, parameters, tags=None, *args, **kwargs
    ):
        """@-command hook: handle the TASMOTA* commands for idle power off and plugs."""
        if command == "TASMOTAIDLEON":
            self.powerOffWhenIdle = True
            self._reset_idle_timer()
        elif command == "TASMOTAIDLEOFF":
            self.powerOffWhenIdle = False
            self._stop_idle_timer()
            if self._abort_timer is not None:
                self._abort_timer.cancel()
                self._abort_timer = None
            self._timeout_value = None
        elif command == "TASMOTAON":
            plugip, plugidx = parameters.split(" ")
            self._tasmota_logger.debug(
                "Received TASMOTAON command, attempting power on of %s:%s."
                % (plugip, plugidx)
            )
            plug = self.plug_search(
                self._settings.get(["arrSmartplugs"]), "ip", plugip, "idx", plugidx
            )
            self._tasmota_logger.debug(plug)
            if plug and plug["gcodeEnabled"]:
                t = threading.Timer(int(plug["gcodeOnDelay"]), self.gcode_on, [plug])
                t.daemon = True
                t.start()
            return None
        elif command == "TASMOTAOFF":
            plugip, plugidx = parameters.split(" ")
            self._tasmota_logger.debug(
                "Received TASMOTAOFF command, attempting power off of %s:%s."
                % (plugip, plugidx)
            )
            plug = self.plug_search(
                self._settings.get(["arrSmartplugs"]), "ip", plugip, "idx", plugidx
            )
            self._tasmota_logger.debug(plug)
            if plug and plug["gcodeEnabled"]:
                t = threading.Timer(int(plug["gcodeOffDelay"]), self.gcode_off, [plug])
                t.daemon = True
                t.start()
            return None

        if command in ["TASMOTAIDLEON", "TASMOTAIDLEOFF"]:
            self._plugin_manager.send_plugin_message(
                self._identifier,
                dict(
                    powerOffWhenIdle=self.powerOffWhenIdle,
                    type="timeout",
                    timeout_value=self._timeout_value,
                ),
            )

    ##~~ Temperatures received hook

    def check_temps(self, parsed_temps):
        """Power off the thermal runaway plugs when a bed or tool temperature is too high.

        Args:
            parsed_temps: Temperatures as parsed by OctoPrint, keyed by heater.
        """
        process_items = parsed_temps.items()
        try:
            for k, v in process_items:
                if k == "B" and v[0] > int(
                    self._settings.get(["thermal_runaway_max_bed"])
                ):
                    self._tasmota_logger.debug(
                        "Max bed temp reached, shutting off plugs."
                    )
                    self._plugin_manager.send_plugin_message(
                        self._identifier, {"thermal_runaway": True, "type": "bed"}
                    )
                    self.thermal_runaway_triggered = True
                if k.startswith("T") and v[0] > int(
                    self._settings.get(["thermal_runaway_max_extruder"])
                ):
                    self._tasmota_logger.debug(
                        "Extruder max temp reached, shutting off plugs."
                    )
                    self._plugin_manager.send_plugin_message(
                        self._identifier, {"thermal_runaway": True, "type": "extruder"}
                    )
                    self.thermal_runaway_triggered = True
                if self.thermal_runaway_triggered == True:
                    for plug in self._settings.get(["arrSmartplugs"]):
                        if plug["thermal_runaway"] == True:
                            self.turn_off(plug["ip"], plug["idx"])
        except BaseException as e:
            self._logger.debug(e)

    def monitor_temperatures(self, comm, parsed_temps):
        """Temperature hook: check for thermal runaway in a separate thread.

        Returns:
            The unchanged parsed_temps.
        """
        if (
            self._settings.get(["thermal_runaway_monitoring"])
            and self.thermal_runaway_triggered == False
        ):
            # Run inside it's own thread to prevent communication blocking
            t = threading.Timer(0, self.check_temps, [parsed_temps])
            t.daemon = True
            t.start()
        return parsed_temps

    ##~~ Idle Timeout

    def _start_idle_timer(self):
        self._stop_idle_timer()

        if self.powerOffWhenIdle:
            self._idleTimer = ResettableTimer(self.idleTimeout * 60, self._idle_poweroff)
            self._idleTimer.daemon = True
            self._idleTimer.start()

    def _stop_idle_timer(self):
        if self._idleTimer:
            self._idleTimer.cancel()
            self._idleTimer = None

    def _reset_idle_timer(self):
        try:
            if self._idleTimer.is_alive():
                self._idleTimer.reset()
            else:
                raise Exception()
        except Exception:
            self._start_idle_timer()

    def _idle_poweroff(self):
        if not self.powerOffWhenIdle:
            return

        if self._waitForHeaters:
            return

        if self._waitForTimelapse:
            return

        if self._printer.is_printing() or self._printer.is_paused():
            return

        if (uptime() / 60) <= (self._settings.get_int(["idleTimeout"])):
            self._tasmota_logger.debug("Just booted so wait for time sync.")
            self._tasmota_logger.debug(
                "uptime: {}, comparison: {}".format(
                    (uptime() / 60), (self._settings.get_int(["idleTimeout"]))
                )
            )
            self._reset_idle_timer()
            return

        self._tasmota_logger.debug(
            "Idle timeout reached after %s minute(s). Turning heaters off prior to "
            "powering off plugs." % self.idleTimeout
        )
        if self._wait_for_heaters():
            self._tasmota_logger.debug("Heaters below temperature.")
            if self._wait_for_timelapse():
                self._timer_start()
        else:
            self._tasmota_logger.debug("Aborted power off due to activity.")
            self._reset_idle_timer()

    ##~~ Timelapse Monitoring

    def _wait_for_timelapse(self):
        self._waitForTimelapse = True
        self._tasmota_logger.debug(
            "Checking timelapse status before shutting off power..."
        )

        while True:
            if not self._waitForTimelapse:
                return False

            if not self._timelapse_active or not self._settings.get_boolean(
                ["idleWaitForTimelapse"]
            ):
                self._waitForTimelapse = False
                return True

            self._tasmota_logger.debug(
                "Waiting for timelapse before shutting off power..."
            )
            time.sleep(5)

    ##~~ Temperature Cooldown

    def _wait_for_heaters(self):
        self._waitForHeaters = True
        heaters = self._printer.get_current_temperatures()
        ignored_heaters = [
            heater.strip()
            for heater in self._settings.get(["idleIgnoreHeaters"]).split(",")
        ]

        for heater, entry in heaters.items():
            target = entry.get("target")
            if target is None or heater in ignored_heaters:
                # heater doesn't exist in fw or set to be ignored
                continue

            try:
                temp = float(target)
            except ValueError:
                # not a float for some reason, skip it
                continue

            if temp != 0:
                self._tasmota_logger.debug("Turning off heater: %s" % heater)
                self._skipIdleTimer = True
                self._printer.set_temperature(heater, 0)
                self._skipIdleTimer = False
            else:
                self._tasmota_logger.debug("Heater %s already off." % heater)

        while True:
            if not self._waitForHeaters:
                return False

            heaters = self._printer.get_current_temperatures()

            highest_temp = 0
            heaters_above_waittemp = []
            for heater, entry in heaters.items():
                # All heaters count, as the setting's tooltip says; anything the
                # user does not want to wait for goes into idleIgnoreHeaters.
                if heater in ignored_heaters:
                    continue

                actual = entry.get("actual")
                if actual is None:
                    # heater doesn't exist in fw
                    continue

                try:
                    temp = float(actual)
                except ValueError:
                    # not a float for some reason, skip it
                    continue

                self._tasmota_logger.debug("Heater %s = %sC" % (heater, temp))
                if temp > self.idleTimeoutWaitTemp:
                    heaters_above_waittemp.append(heater)

                if temp > highest_temp:
                    highest_temp = temp

            if highest_temp <= self.idleTimeoutWaitTemp:
                self._waitForHeaters = False
                return True

            self._tasmota_logger.debug(
                "Waiting for heaters(%s) before shutting power off..."
                % ", ".join(heaters_above_waittemp)
            )
            time.sleep(5)

    ##~~ Abort Power Off Timer

    def _timer_start(self):
        if self._abort_timer is not None:
            return

        self._tasmota_logger.debug("Starting abort power off timer.")

        self._timeout_value = self.abortTimeout
        self._abort_timer = RepeatedTimer(1, self._timer_task)
        self._abort_timer.start()

    def _timer_task(self):
        if self._timeout_value is None:
            return

        self._timeout_value -= 1
        self._plugin_manager.send_plugin_message(
            self._identifier,
            {
                "powerOffWhenIdle": self.powerOffWhenIdle,
                "type": "timeout",
                "timeout_value": self._timeout_value,
            },
        )
        if self._timeout_value <= 0:
            if self._abort_timer is not None:
                self._abort_timer.cancel()
                self._abort_timer = None
            self._shutdown_system()

    def _shutdown_system(self):
        self._tasmota_logger.debug("Automatically powering off enabled plugs.")
        for plug in self._settings.get(["arrSmartplugs"]):
            if plug.get("automaticShutdownEnabled", False):
                self.turn_off("{ip}".format(**plug), "{idx}".format(**plug))

    ##~~ Utility functions

    def lookup(self, dic, key, *keys):
        """Return the value at a nested key path in dicts, or None."""
        if keys:
            return self.lookup(dic.get(key, {}), *keys)
        return dic.get(key)

    ##~~ Database maintenance

    def _db_targets(self):
        return (
            (self.energy_db_path, "energy_data"),
            (self.sensor_db_path, "sensor_data"),
        )

    def _create_db_indexes(self):
        """Index the timestamp range the graph query filters on."""
        for db_path, table in self._db_targets():
            if not os.path.exists(db_path):
                continue
            try:
                db = sqlite3.connect(db_path)
                try:
                    db.execute(
                        "CREATE INDEX IF NOT EXISTS idx_%s_timestamp ON %s(timestamp)"
                        % (table, table)
                    )
                    db.commit()
                finally:
                    db.close()
            except sqlite3.Error as e:
                self._tasmota_logger.warning(
                    "could not create index on %s: %s" % (table, e)
                )

    def _prune_databases(self):
        """Delete readings older than the configured retention; 0 keeps all."""
        self._last_prune = datetime.now()
        try:
            retention_days = int(self._settings.get_int(["data_retention_days"]) or 0)
        except (TypeError, ValueError):
            retention_days = 0
        if retention_days <= 0:
            return
        cutoff = (datetime.today() - timedelta(days=retention_days)).isoformat(" ")
        for db_path, table in self._db_targets():
            if not os.path.exists(db_path):
                continue
            try:
                db = sqlite3.connect(db_path)
                try:
                    removed = db.execute(
                        "DELETE FROM %s WHERE timestamp < ?" % table, [cutoff]
                    ).rowcount
                    db.commit()
                finally:
                    db.close()
                if removed > 0:
                    self._tasmota_logger.info(
                        "pruned %s rows older than %s from %s" % (removed, cutoff, table)
                    )
            except sqlite3.Error as e:
                self._tasmota_logger.warning("could not prune %s: %s" % (table, e))

    ##~~ Keepalive

    def _restart_keepalive_timer(self):
        """
        (Re)start the keepalive timer from the settings. It sends a command to
        the selected devices, so a watchdog rule on the device can cut power when
        OctoPrint stops checking in.
        """
        if self.keepalive_timer is not None:
            self.keepalive_timer.cancel()
            self.keepalive_timer = None
        if not self._settings.get_boolean(["keepalive_enabled"]):
            return
        try:
            interval = float(self._settings.get_float(["keepalive_interval"]))
        except (TypeError, ValueError):
            interval = 0
        if interval <= 0:
            self._tasmota_logger.warning(
                "keepalive enabled but the interval is not positive, not starting"
            )
            return
        self.keepalive_timer = RepeatedTimer(interval * 60, self._send_keepalive)
        self.keepalive_timer.start()
        self._tasmota_logger.debug("keepalive every %s minute(s)" % interval)

    def _send_keepalive(self):
        command = self._settings.get(["keepalive_command"])
        if not command:
            return
        if (
            self._settings.get_boolean(["keepalive_only_while_printing"])
            and not self._printer.is_printing()
        ):
            return
        for plug in self._settings.get(["arrSmartplugs"]):
            if not plug.get("keepalive"):
                continue
            try:
                requests.get(
                    "http://{}/cm".format(plug["ip"]),
                    params={
                        "user": plug["username"],
                        "password": plug["password"],
                        "cmnd": command,
                    },
                    timeout=self._settings.get_int(["request_timeout"]),
                )
                self._tasmota_logger.debug("keepalive sent to %s" % plug["ip"])
            except Exception as e:
                self._log_connection_error(plug["ip"], e)

    def _power_off_for_event(self, event, plug_flag):
        """
        Power off every device that opted into this event. With
        event_off_wait_for_heaters the power off waits in a background thread
        until the heaters have cooled down; thermal runaway never waits.
        """
        plugs = [p for p in self._settings.get(["arrSmartplugs"]) if p.get(plug_flag)]
        if not plugs:
            return

        def power_off():
            for plug in plugs:
                self._tasmota_logger.debug(
                    "powering off %s:%s due to %s event."
                    % (plug["ip"], plug["idx"], event)
                )
                self.turn_off(plug["ip"], plug["idx"])

        if not self._settings.get_boolean(["event_off_wait_for_heaters"]):
            power_off()
            return

        def wait_then_power_off():
            try:
                if self._wait_for_heaters():
                    power_off()
                else:
                    self._tasmota_logger.debug("cool down aborted, power stays on.")
            except Exception:
                # Never leave the power on because of an error while waiting.
                self._tasmota_logger.error(
                    "error while waiting for heaters, powering off anyway.",
                    exc_info=self._tasmota_logger.isEnabledFor(logging.DEBUG),
                )
                power_off()

        thread = threading.Thread(target=wait_then_power_off, daemon=True)
        thread.start()

    def _power_state(self, response, idx):
        """
        Relay state from a Tasmota reply. Single-relay devices answer with a plain
        "POWER", also to "Power1" commands, and never match a blank index.
        """
        state = response.get("POWER%s" % idx)
        if state is None and idx in ("", "1"):
            state = response.get("POWER")
        return state

    def _plug_key(self, plug):
        return "%s:%s" % (plug["ip"], plug["idx"])

    def _energy_total(self, plug):
        """
        Current kWh meter reading of a device, or the one of its last poll if it does
        not answer. None if there is neither.
        """
        status = self.check_status(plug["ip"], plug["idx"])
        total = self.deep_get(status, ["energy_data", "Total"], default=None)
        if total is None:
            total = self._last_polled_total(plug)
        try:
            return None if total is None else float(total)
        except (TypeError, ValueError):
            return None

    def _last_polled_total(self, plug):
        """Newest stored kWh meter reading of a device, or None without a recent one."""
        since = (datetime.today() - MAX_METER_AGE).isoformat(" ")
        try:
            with closing(sqlite3.connect(self.energy_db_path)) as db:
                row = db.execute(
                    "SELECT total FROM energy_data WHERE ip = ? AND idx = ? "
                    "AND timestamp >= ? AND total IS NOT NULL "
                    "ORDER BY timestamp DESC LIMIT 1",
                    [plug["ip"], plug["idx"], since],
                ).fetchone()
        except sqlite3.Error as e:
            self._tasmota_logger.warning(
                "Could not read the last meter reading of %s: %s" % (plug["ip"], e)
            )
            return None
        return None if row is None else row[0]

    def _print_energy_used(self):
        """
        kWh used since the print started. Tasmota's Total is a cumulative meter,
        so the difference per device is the energy; devices without a reading at
        either end, or whose meter was reset during the print, are skipped.
        """
        used_total = 0.0
        for plug in self._settings.get(["arrSmartplugs"]):
            key = self._plug_key(plug)
            if key not in self.print_job_power_start:
                continue
            total = self._energy_total(plug)
            if total is None:
                continue
            used = total - self.print_job_power_start[key]
            if used < 0:
                self._tasmota_logger.debug("energy counter for %s went backwards" % key)
                continue
            self._tasmota_logger.debug("%s used %s kWh" % (key, used))
            used_total += used
        return used_total

    def plug_search(self, list, key1, value1, key2, value2):
        """Return the first plug whose two given keys match the values, or None."""
        for item in list:
            if item[key1] == value1 and item[key2] == value2:
                return item

    def deep_get(self, d, keys, default=None):
        """
        Example:
                d = {'meta': {'status': 'OK', 'status_code': 200}}
                deep_get(d, ['meta', 'status_code'])		  # => 200
                deep_get(d, ['garbage', 'status_code'])	   # => None
                deep_get(d, ['meta', 'garbage'], default='-') # => '-'
        """
        assert type(keys) is list
        if d is None:
            return default
        if not keys:
            return d
        return self.deep_get(d.get(keys[0]), keys[1:], default)

    ##~~ Access Permissions Hook

    def get_additional_permissions(self, *args, **kwargs):
        """Register the plugin's control and view permissions."""
        return [
            {
                "key": "CONTROL",
                "name": "Control Devices",
                "description": gettext("Allows control of configured devices."),
                "roles": ["control"],
                "dangerous": True,
                "default_groups": [ADMIN_GROUP, USER_GROUP],
            },
            {
                "key": "VIEW",
                "name": "View UI Elements",
                "description": gettext(
                    "Allows seeing UI elements like the graphing tab and navbar buttons."
                ),
                "roles": ["view"],
                "dangerous": False,
                "default_groups": [ADMIN_GROUP, USER_GROUP],
            },
        ]

    ##~~ Softwareupdate hook

    def get_update_information(self):
        """Provide the softwareupdate check configuration for this plugin."""
        # Updates come from this fork's releases, not from the upstream repository.
        return {
            "tasmota": {
                "displayName": "Tasmota",
                "displayVersion": self._plugin_version,
                "type": "github_release",
                "user": "Ajimaru",
                "repo": "OctoPrint-Tasmota",
                "current": self._plugin_version,
                # Pre-releases are offered only on the pre-release channel; its key must
                # differ from the stable branch, or OctoPrint treats the channel as
                # stable.
                "stable_branch": {
                    "name": "Stable",
                    "branch": "master",
                    "commitish": ["master"],
                },
                "prerelease_branches": [
                    {
                        "name": "Pre-release",
                        "branch": "rc",
                        "commitish": ["master", "dev"],
                    }
                ],
                "pip": "https://github.com/Ajimaru/OctoPrint-Tasmota/archive/{target_version}.zip",  # noqa: E501
            }
        }


__plugin_name__ = "Tasmota"
__plugin_pythoncompat__ = ">=3.9,<3.16"

# The version lives only in pyproject.toml; read it from the package metadata.
try:
    __plugin_version__ = _pkg_version("OctoPrint-Tasmota")
except PackageNotFoundError:
    __plugin_version__ = "0.0.0+unknown"


def __plugin_load__():
    global __plugin_implementation__
    __plugin_implementation__ = tasmotaPlugin()

    global __plugin_hooks__
    __plugin_hooks__ = {
        "octoprint.comm.protocol.gcode.queuing": __plugin_implementation__.processGCODE,
        "octoprint.comm.protocol.gcode.received": __plugin_implementation__.process_echo,
        "octoprint.comm.protocol.atcommand.sending": (
            __plugin_implementation__.processAtCommand
        ),
        "octoprint.comm.protocol.temperatures.received": (
            __plugin_implementation__.monitor_temperatures
        ),
        "octoprint.access.permissions": (
            __plugin_implementation__.get_additional_permissions
        ),
        "octoprint.plugin.softwareupdate.check_config": (
            __plugin_implementation__.get_update_information
        ),
    }
