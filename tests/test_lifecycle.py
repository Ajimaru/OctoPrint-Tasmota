"""Startup, shutdown, settings and registration hooks."""

# pylint: disable=protected-access,redefined-outer-name

import importlib.util
import logging
import sqlite3
import threading
from unittest import mock

import pytest

import octoprint_tasmota


def device(**overrides):
    plug = {"ip": "10.0.0.7", "idx": "1", "username": "admin", "password": "secret"}
    plug.update(overrides)
    return plug


@pytest.fixture
def started(make_plugin, tmp_path):
    """Run on_startup against a temporary data folder and close the log handler."""
    handlers = []

    def run(**settings):
        plugin = make_plugin(**settings)
        plugin._data_folder = str(tmp_path)
        plugin._settings.get_plugin_logfile_path = lambda postfix=None: str(
            tmp_path / "plugin_tasmota_debug.log"
        )
        plugin.on_startup("127.0.0.1", 5000)
        handlers.append(plugin._tasmota_logger.addHandler.call_args[0][0])
        return plugin

    yield run
    for handler in handlers:
        handler.close()


def tables(db_path):
    db = sqlite3.connect(db_path)
    try:
        return {row[0] for row in db.execute("SELECT name FROM sqlite_master")}
    finally:
        db.close()


# --- fallback timer for OctoPrint versions without ResettableTimer --------------------


@pytest.fixture
def fallback_timer(monkeypatch):
    monkeypatch.delattr(octoprint_tasmota.octoprint.util, "ResettableTimer")
    spec = importlib.util.spec_from_file_location(
        "tasmota_without_resettable_timer", octoprint_tasmota.__file__
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.ResettableTimer


def test_fallback_timer_runs_the_function_once(fallback_timer):
    done = threading.Event()
    calls = []

    def task(value, key=None):
        calls.append((value, key))
        done.set()

    timer = fallback_timer(0.01, task, args=[1], kwargs={"key": "k"})
    if not hasattr(timer._event, "isSet"):
        pytest.skip("Python without Event.isSet; the fallback only runs on old OctoPrint")
    timer.start()

    assert done.wait(2)
    timer.join(2)
    assert calls == [(1, "k")]


def test_fallback_timer_cancel_and_reset_call_their_hooks(fallback_timer):
    on_cancelled, on_reset = mock.Mock(), mock.Mock()
    timer = fallback_timer(30, mock.Mock(), on_reset=on_reset, on_cancelled=on_cancelled)

    timer.reset(interval=60)
    timer.cancel()

    assert timer.interval == 60
    assert timer.args == [] and timer.kwargs == {}
    on_reset.assert_called_once_with()
    on_cancelled.assert_called_once_with()


# --- startup and shutdown ---------------------------------------------------------------


def test_startup_creates_both_databases(started, tmp_path):
    plugin = started(idleIgnoreCommands="M105,M155", debug_logging=True)

    assert "energy_data" in tables(plugin.energy_db_path)
    assert "sensor_data" in tables(plugin.sensor_db_path)
    assert plugin.energy_db_path == str(tmp_path / "energy_data.db")
    assert plugin._idleIgnoreCommandsArray == ["M105", "M155"]
    assert plugin.abortTimeout == 30
    assert plugin._idleTimer is None
    plugin._tasmota_logger.setLevel.assert_called_with(logging.DEBUG)


def test_startup_keeps_existing_readings(started):
    first = started()
    db = sqlite3.connect(first.energy_db_path)
    db.execute("INSERT INTO energy_data(ip, idx, timestamp) VALUES('a', '1', 't')")
    db.commit()
    db.close()

    second = started()

    db = sqlite3.connect(second.energy_db_path)
    assert db.execute("SELECT count(*) FROM energy_data").fetchone()[0] == 1
    db.close()


def test_startup_arms_the_idle_timer_when_enabled(started):
    with mock.patch.object(octoprint_tasmota, "ResettableTimer") as timer:
        plugin = started(powerOffWhenIdle=True, idleTimeout=2)

    timer.assert_called_once_with(120, plugin._idle_poweroff)
    timer.return_value.start.assert_called_once_with()


def test_after_startup_starts_polling(make_plugin):
    plugin = make_plugin(polling_enabled=True, polling_interval=2)

    with mock.patch.object(octoprint_tasmota, "RepeatedTimer") as timer:
        plugin.on_after_startup()

    timer.assert_called_once_with(120.0, plugin.check_statuses)
    timer.return_value.start.assert_called_once_with()


def test_after_startup_without_polling(make_plugin):
    plugin = make_plugin(polling_enabled=False)

    with mock.patch.object(octoprint_tasmota, "RepeatedTimer") as timer:
        plugin.on_after_startup()

    timer.assert_not_called()
    assert plugin.poll_status is None


def test_shutdown_ignores_timer_errors(make_plugin):
    plugin = make_plugin()
    plugin.poll_status = mock.Mock(cancel=mock.Mock(side_effect=RuntimeError("gone")))

    plugin.on_shutdown()

    assert plugin.poll_status is None


# --- settings ---------------------------------------------------------------------------


@pytest.mark.parametrize("may_edit, expected", [(True, "secret"), (False, "")])
def test_settings_load_hides_passwords_from_viewers(make_plugin, may_edit, expected):
    plugin = make_plugin()
    stored = {"arrSmartplugs": [device(), "not a device"]}
    with (
        mock.patch.object(
            octoprint_tasmota.octoprint.plugin.SettingsPlugin,
            "on_settings_load",
            return_value=stored,
        ),
        mock.patch.object(octoprint_tasmota, "Permissions") as permissions,
    ):
        permissions.SETTINGS.can.return_value = may_edit
        data = plugin.on_settings_load()

    assert data["arrSmartplugs"][0]["password"] == expected


def save_settings(plugin, **new):
    def store(_self, data):
        plugin._settings.values.update(data)

    with (
        mock.patch.object(
            octoprint_tasmota.octoprint.plugin.SettingsPlugin, "on_settings_save", store
        ),
        mock.patch.object(octoprint_tasmota, "ResettableTimer") as timer,
    ):
        plugin.on_settings_save(new)
    return timer


def test_saving_automatic_power_off_starts_the_idle_timer(make_plugin):
    plugin = make_plugin(powerOffWhenIdle=False)
    plugin._restart_keepalive_timer = mock.Mock()
    plugin._prune_databases = mock.Mock()

    timer = save_settings(
        plugin, powerOffWhenIdle=True, idleTimeout=5, debug_logging=True
    )

    timer.assert_called_once_with(300, plugin._idle_poweroff)
    plugin._plugin_manager.send_plugin_message.assert_called_once_with(
        "tasmota", {"powerOffWhenIdle": True, "type": "timeout", "timeout_value": None}
    )
    plugin._tasmota_logger.setLevel.assert_called_once_with(logging.DEBUG)


def test_saving_without_automatic_power_off_stops_the_idle_timer(make_plugin):
    plugin = make_plugin(powerOffWhenIdle=True, debug_logging=True)
    plugin._restart_keepalive_timer = mock.Mock()
    plugin._prune_databases = mock.Mock()
    idle_timer = plugin._idleTimer = mock.Mock()

    save_settings(plugin, powerOffWhenIdle=False, debug_logging=False)

    idle_timer.cancel.assert_called_once_with()
    assert plugin._idleTimer is None
    plugin._tasmota_logger.setLevel.assert_called_once_with(logging.INFO)


def test_settings_version(make_plugin):
    assert make_plugin().get_settings_version() == 15


def test_migration_from_version_6_adds_every_newer_field(make_plugin):
    plugin = make_plugin(arrSmartplugs=[device()])

    plugin.on_settings_migrate(15, 6)

    plug = plugin._settings.values["arrSmartplugs"][0]
    assert plug["automaticShutdownEnabled"] is False
    for flag in (
        "event_on_error",
        "event_on_disconnect",
        "event_on_upload",
        "event_on_connecting",
        "is_led",
        "is_sensor_only",
        "is_dimmable",
        "event_on_shutdown",
        "hide_off",
        "confirm_off",
        "keepalive",
    ):
        assert plug[flag] is False, flag
    assert plug["brightness"] == 50


def test_migration_without_version_keeps_current_devices(make_plugin):
    current = device(event_on_shutdown=True)
    plugin = make_plugin(arrSmartplugs=[current])

    plugin.on_settings_migrate(15, None)

    assert plugin._settings.values["arrSmartplugs"] == [current]


def test_migration_without_version_resets_ancient_devices(make_plugin):
    plugin = make_plugin(arrSmartplugs=[device()])

    plugin.on_settings_migrate(15, None)

    assert plugin._settings.values["arrSmartplugs"] == []


# --- registration ---------------------------------------------------------------------


def test_assets_and_templates(make_plugin):
    plugin = make_plugin()

    assets = plugin.get_assets()
    assert "js/tasmota.js" in assets["js"]
    assert "css/tasmota.css" in assets["css"]
    assert plugin.is_template_autoescaped() is True
    assert [t["type"] for t in plugin.get_template_configs()] == [
        "navbar",
        "settings",
        "tab",
        "sidebar",
    ]
    assert plugin.is_api_protected() is True


def test_permissions_and_update_information(make_plugin):
    plugin = make_plugin()
    plugin._plugin_version = "2.0.0"

    permissions = {p["key"]: p for p in plugin.get_additional_permissions()}
    info = plugin.get_update_information()["tasmota"]

    assert set(permissions) == {"CONTROL", "VIEW"}
    assert permissions["CONTROL"]["dangerous"] is True
    assert (info["user"], info["repo"], info["current"]) == (
        "Ajimaru",
        "OctoPrint-Tasmota",
        "2.0.0",
    )
    assert info["prerelease_branches"][0]["branch"] == "rc"
