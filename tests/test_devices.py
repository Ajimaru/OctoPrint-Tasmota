"""Switching, status polling, dimming and the API commands that drive them."""

# pylint: disable=protected-access,redefined-outer-name

import json
import sqlite3
import types
from contextlib import closing
from unittest import mock

import flask
import pytest

import octoprint_tasmota


def device(**overrides):
    plug = {
        "ip": "10.0.0.7",
        "idx": "1",
        "label": "Printer",
        "username": "admin",
        "password": "secret",
        "use_backlog": False,
        "backlog_on_delay": 0,
        "backlog_off_delay": 0,
        "autoConnect": False,
        "autoConnectDelay": 5,
        "autoDisconnect": False,
        "autoDisconnectDelay": 0,
        "sysCmdOn": False,
        "sysCmdOnDelay": 0,
        "sysRunCmdOn": "",
        "sysCmdOff": False,
        "sysCmdOffDelay": 0,
        "sysRunCmdOff": "",
        "automaticShutdownEnabled": False,
        "sensor_identifier": "",
        "is_dimmable": False,
        "hide_off": False,
    }
    plug.update(overrides)
    return plug


def reply(body):
    return mock.Mock(
        status_code=200, text=json.dumps(body), json=mock.Mock(return_value=body)
    )


class RecordingTimer:
    """threading.Timer stand-in that records instead of running."""

    created = []

    def __init__(self, interval, function, args=None, kwargs=None):
        self.interval, self.function = interval, function
        self.args, self.kwargs = list(args or []), dict(kwargs or {})
        self.daemon = False
        self.started = False
        RecordingTimer.created.append(self)

    def start(self):
        self.started = True


@pytest.fixture
def timers():
    RecordingTimer.created = []
    with mock.patch.object(octoprint_tasmota.threading, "Timer", RecordingTimer):
        yield RecordingTimer.created


@pytest.fixture
def databases(tmp_path):
    energy, sensor = str(tmp_path / "energy.db"), str(tmp_path / "sensor.db")
    with closing(sqlite3.connect(energy)) as db, db:
        db.execute(
            "CREATE TABLE energy_data(id INTEGER PRIMARY KEY, ip TEXT, idx TEXT, "
            "timestamp TEXT, current REAL, power REAL, total REAL, voltage REAL)"
        )
    with closing(sqlite3.connect(sensor)) as db, db:
        db.execute(
            "CREATE TABLE sensor_data(id INTEGER PRIMARY KEY, ip TEXT, idx TEXT, "
            "timestamp TEXT, temperature REAL, humidity REAL)"
        )
    return energy, sensor


def rows(db_path, query):
    db = sqlite3.connect(db_path)
    try:
        return db.execute(query).fetchall()
    finally:
        db.close()


def messages(plugin):
    return [c.args[1] for c in plugin._plugin_manager.send_plugin_message.call_args_list]


# --- turn on / off ------------------------------------------------------------------


def test_turn_on_with_backlog_delay_and_follow_up_actions(make_plugin, timers):
    plug = device(
        use_backlog=True,
        backlog_on_delay=2,
        autoConnect=True,
        sysCmdOn=True,
        sysCmdOnDelay=3,
        sysRunCmdOn="echo on",
        automaticShutdownEnabled=True,
    )
    plugin = make_plugin(arrSmartplugs=[plug])
    plugin.powerOffWhenIdle = True
    plugin._reset_idle_timer = mock.Mock()
    plugin._printer.is_closed_or_error.return_value = True

    with mock.patch.object(octoprint_tasmota.requests, "get") as get:
        plugin.turn_on("10.0.0.7", "1")

    assert get.call_args.kwargs["params"]["cmnd"] == "backlog delay 20;Power1 on;"
    connect, system = timers
    assert (connect.interval, connect.function) == (5, plugin._connect_printer)
    assert (system.interval, system.args) == (3, ["echo on"])
    assert connect.started and system.started and connect.daemon
    plugin._reset_idle_timer.assert_called_once_with()
    assert messages(plugin)[-1] == {"currentState": "on", "ip": "10.0.0.7", "idx": "1"}


def global_settings(plugin, values):
    """Let `global_get` answer from a dict of dotted paths, None for the rest."""
    plugin._settings.global_get = mock.Mock(
        side_effect=lambda path: values.get(".".join(path))
    )


@pytest.mark.parametrize(
    ("connector", "parameters"),
    [
        ("serial", {"port": "/dev/ttyUSB0", "baudrate": 115200}),
        ("moonraker", {"host": "192.0.2.20", "port": 7125, "apikey": "secret"}),
        ("bambu", {"host": "192.0.2.21", "serial": "0", "access_code": "secret"}),
    ],
)
def test_auto_connect_uses_the_saved_connection(make_plugin, connector, parameters):
    """OctoPrint 2 falls back to the serial port if no connector is named."""
    plugin = make_plugin()
    global_settings(
        plugin,
        {
            "printerConnection.preferred.connector": connector,
            "printerConnection.preferred.parameters": parameters,
            "serial.port": "/dev/ttyACM0",
        },
    )

    plugin._connect_printer()

    plugin._printer.connect.assert_called_once_with(
        connector=connector, parameters=parameters
    )
    assert "secret" not in str(plugin._logger.mock_calls)


def test_auto_connect_on_octoprint_1_uses_the_serial_settings(make_plugin):
    plugin = make_plugin()
    global_settings(plugin, {"serial.port": "/dev/ttyUSB0", "serial.baudrate": 115200})

    plugin._connect_printer()

    plugin._printer.connect.assert_called_once_with(port="/dev/ttyUSB0", baudrate=115200)


def test_auto_connect_failure_is_logged(make_plugin):
    """It runs in a timer thread, nobody else would report the exception."""
    plugin = make_plugin()
    global_settings(plugin, {"printerConnection.preferred.connector": "moonraker"})
    plugin._printer.connect.side_effect = RuntimeError("no such connector")

    plugin._connect_printer()

    plugin._logger.exception.assert_called_once()


def test_turn_on_failure_is_logged_without_state_change(make_plugin):
    plugin = make_plugin(arrSmartplugs=[device()])

    with mock.patch.object(
        octoprint_tasmota.requests, "get", side_effect=ConnectionError("down")
    ):
        plugin.turn_on("10.0.0.7", "1")

    assert messages(plugin) == []
    assert "ConnectionError" in plugin._tasmota_logger.error.call_args[0][0]


def test_turn_off_with_backlog_system_command_and_disconnect(make_plugin, timers):
    plug = device(
        use_backlog=True,
        backlog_off_delay=1,
        sysCmdOff=True,
        sysCmdOffDelay=2,
        sysRunCmdOff="echo off",
        autoDisconnect=True,
        autoDisconnectDelay=4,
    )
    plugin = make_plugin(arrSmartplugs=[plug])
    plugin._printer.is_operational.return_value = True

    with (
        mock.patch.object(octoprint_tasmota.requests, "get") as get,
        mock.patch.object(octoprint_tasmota.time, "sleep") as sleep,
    ):
        plugin.turn_off("10.0.0.7", "1")

    assert get.call_args.kwargs["params"]["cmnd"] == "backlog delay 10;Power1 off;"
    assert (timers[0].interval, timers[0].args) == (2, ["echo off"])
    plugin._printer.disconnect.assert_called_once_with()
    sleep.assert_called_once_with(4)
    assert messages(plugin)[-1] == {"currentState": "off", "ip": "10.0.0.7", "idx": "1"}


def test_turn_off_failure_is_logged(make_plugin):
    plugin = make_plugin(arrSmartplugs=[device()])

    with mock.patch.object(octoprint_tasmota.requests, "get", side_effect=OSError("x")):
        plugin.turn_off("10.0.0.7", "1")

    assert messages(plugin) == []
    plugin._tasmota_logger.error.assert_called_once()


# --- status --------------------------------------------------------------------------


def test_status_stores_energy_and_sensor_readings(make_plugin, databases):
    plug = device(idx="2", is_dimmable=True, sensor_identifier="AM2301")
    plugin = make_plugin(arrSmartplugs=[plug])
    plugin.energy_db_path, plugin.sensor_db_path = databases
    body = {
        "StatusSTS": {"POWER2": "ON", "Dimmer": 40},
        "StatusSNS": {
            "ENERGY": {
                "Current": [0.1, 0.2],
                "Power": [10, 20],
                "Total": [1.0, 2.0],
                "Voltage": [230, 231],
            },
            "AM2301": {"Temperature": 21.5, "Humidity": 40},
        },
    }

    with mock.patch.object(octoprint_tasmota.requests, "get", return_value=reply(body)):
        status = plugin.check_status("10.0.0.7", "2")

    assert status["currentState"] == "on"
    assert status["dimmer"] == 40
    assert status["sensor_data"] == {"Temperature": 21.5, "Humidity": 40}
    assert rows(
        databases[0], "SELECT idx, current, power, total, voltage FROM energy_data"
    ) == [("2", 0.2, 20.0, 2.0, 231.0)]
    assert rows(databases[1], "SELECT temperature, humidity FROM sensor_data") == [
        (21.5, 40.0)
    ]


def test_status_on_restarts_the_idle_timer(make_plugin):
    plugin = make_plugin(
        arrSmartplugs=[device(automaticShutdownEnabled=True)], powerOffWhenIdle=True
    )
    plugin._reset_idle_timer = mock.Mock()

    with mock.patch.object(
        octoprint_tasmota.requests,
        "get",
        return_value=reply({"StatusSTS": {"POWER": "1"}}),
    ):
        plugin.check_status("10.0.0.7", "1")

    plugin._reset_idle_timer.assert_called_once_with()


@pytest.mark.parametrize(
    "body, state",
    [({"StatusSTS": {"POWER": "OFF"}}, "off"), ({"StatusSTS": {}}, "unknown")],
)
def test_status_off_and_unknown(make_plugin, body, state):
    plugin = make_plugin(arrSmartplugs=[device()])

    with mock.patch.object(octoprint_tasmota.requests, "get", return_value=reply(body)):
        status = plugin.check_status("10.0.0.7", "1")

    assert status == {
        "currentState": state,
        "ip": "10.0.0.7",
        "idx": "1",
        "energy_data": None,
        "sensor_data": None,
    }


def test_status_of_an_unreachable_device_is_unknown(make_plugin):
    plugin = make_plugin(arrSmartplugs=[device()])

    with mock.patch.object(
        octoprint_tasmota.requests, "get", side_effect=OSError("down")
    ):
        status = plugin.check_status("10.0.0.7", "1")

    assert status["currentState"] == "unknown"
    plugin._tasmota_logger.error.assert_called_once()


def test_status_without_address_returns_nothing(make_plugin):
    assert make_plugin().check_status("", "1") is None


def test_a_poll_prunes_once_and_reports_every_device_once(make_plugin):
    plugin = make_plugin(arrSmartplugs=[device(), device(ip="10.0.0.8")])
    plugin._prune_databases = mock.Mock()
    answers = [reply({"StatusSTS": {"POWER": "ON"}}), OSError("down")]

    with mock.patch.object(octoprint_tasmota.requests, "get", side_effect=answers):
        plugin.check_statuses()

    plugin._prune_databases.assert_called_once_with()
    assert [(m["ip"], m["currentState"]) for m in messages(plugin)] == [
        ("10.0.0.7", "on"),
        ("10.0.0.8", "unknown"),
    ]


# --- dimmer and SetOption26 ------------------------------------------------------------


def test_dimmer_needs_a_dimmable_device(make_plugin):
    plugin = make_plugin(arrSmartplugs=[device()])

    assert plugin.set_dimmer("10.0.0.7", "1", 50) is None
    assert plugin.set_dimmer("10.0.0.99", "1", 50) is None


def test_dimmer_zero_powers_off_and_errors_are_logged(make_plugin):
    plugin = make_plugin(arrSmartplugs=[device(is_dimmable=True)])
    plugin.check_status = mock.Mock(return_value={"currentState": "off"})

    with mock.patch.object(
        octoprint_tasmota.requests, "get", side_effect=OSError("x")
    ) as get:
        result = plugin.set_dimmer("10.0.0.7", "1", 0)

    assert get.call_args.kwargs["params"]["cmnd"] == "Power1 off"
    assert result == {"currentState": "off"}
    assert "OSError" in plugin._tasmota_logger.warning.call_args[0][0]


@pytest.mark.parametrize(
    "method, command",
    [("checkSetOption26", "SetOption26"), ("setSetOption26", "SetOption26 ON")],
)
def test_set_option_26(make_plugin, method, command):
    plugin = make_plugin()

    with mock.patch.object(
        octoprint_tasmota.requests, "get", return_value=reply({"SetOption26": "ON"})
    ) as get:
        result = getattr(plugin, method)("10.0.0.7", "admin", "secret")

    assert result == {"SetOption26": "ON"}
    assert get.call_args.kwargs["params"] == {
        "user": "admin",
        "password": "secret",
        "cmnd": command,
    }


# --- API -----------------------------------------------------------------------------


@pytest.fixture
def app():
    with flask.Flask(__name__).test_request_context():
        yield


@pytest.fixture
def permissions():
    with mock.patch.object(octoprint_tasmota, "Permissions") as perms:
        yield perms


def test_api_requires_control_permission(make_plugin, app, permissions):
    permissions.PLUGIN_TASMOTA_CONTROL.can.return_value = False

    response = make_plugin().on_api_command("turnOn", {"ip": "a", "idx": "1"})

    assert response.status_code == 403


def test_set_option_26_requires_settings_permission(make_plugin, app, permissions):
    permissions.SETTINGS.can.return_value = False

    response = make_plugin().on_api_command(
        "checkSetOption26", {"ip": "a", "username": "u", "password": "p"}
    )

    assert response.status_code == 403


def test_api_switches_devices(make_plugin, app, permissions):
    plugin = make_plugin(arrSmartplugs=[device(), device(ip="10.0.0.8", hide_off=True)])
    plugin.turn_on, plugin.turn_off = mock.Mock(), mock.Mock()

    plugin.on_api_command("turnOn", {"ip": "10.0.0.7", "idx": "1"})
    plugin.on_api_command("turnOff", {"ip": "10.0.0.7", "idx": "1"})
    blocked = plugin.on_api_command("turnOff", {"ip": "10.0.0.8", "idx": "1"})

    plugin.turn_on.assert_called_once_with("10.0.0.7", "1")
    plugin.turn_off.assert_called_once_with("10.0.0.7", "1")
    assert blocked.status_code == 403


@pytest.mark.parametrize("value", ["abc", None, -1, 101])
def test_api_rejects_invalid_dimmer_values(make_plugin, app, permissions, value):
    response = make_plugin().on_api_command(
        "setDimmer", {"ip": "a", "idx": "1", "value": value}
    )

    assert response.status_code == 400


def test_api_dimmer(make_plugin, app, permissions):
    plugin = make_plugin()
    plugin.set_dimmer = mock.Mock(side_effect=[None, {"dimmer": 30}])

    not_dimmable = plugin.on_api_command(
        "setDimmer", {"ip": "a", "idx": "1", "value": "30"}
    )
    dimmed = plugin.on_api_command("setDimmer", {"ip": "a", "idx": "1", "value": "30"})

    assert not_dimmable.status_code == 400
    assert json.loads(dimmed.get_data(as_text=True)) == {"dimmer": 30}
    plugin.set_dimmer.assert_called_with("a", "1", 30)


@pytest.mark.parametrize("command", ["checkSetOption26", "setSetOption26"])
def test_api_set_option_26(make_plugin, app, permissions, command):
    plugin = make_plugin()
    setattr(plugin, command, mock.Mock(return_value={"SetOption26": "OFF"}))

    response = plugin.on_api_command(
        command, {"ip": "a", "username": "u", "password": "p"}
    )

    assert json.loads(response.get_data(as_text=True)) == {"SetOption26": "OFF"}
    getattr(plugin, command).assert_called_once_with("a", "u", "p")


@pytest.mark.parametrize(
    "command, expected",
    [("enableAutomaticShutdown", True), ("disableAutomaticShutdown", False)],
)
def test_api_toggles_automatic_power_off(
    make_plugin, app, permissions, command, expected
):
    plugin = make_plugin()
    plugin._settings.set_boolean = mock.Mock()
    plugin._settings.save = mock.Mock()

    plugin.on_api_command(command, {})

    assert plugin.powerOffWhenIdle is expected
    plugin._settings.set_boolean.assert_called_once_with(["powerOffWhenIdle"], expected)
    plugin._settings.save.assert_called_once_with()
    assert messages(plugin)[-1]["powerOffWhenIdle"] is expected


def test_api_aborts_a_running_power_off(make_plugin, app, permissions):
    plugin = make_plugin(
        arrSmartplugs=[device(use_backlog=True, backlog_off_delay=3), device(ip="b")]
    )
    abort_timer = plugin._abort_timer = mock.Mock()
    plugin._timeout_value = 12
    plugin._reset_idle_timer = mock.Mock()

    with mock.patch.object(octoprint_tasmota.requests, "get") as get:
        plugin.on_api_command("abortAutomaticShutdown", {})

    abort_timer.cancel.assert_called_once_with()
    assert plugin._abort_timer is None and plugin._timeout_value is None
    assert [c.kwargs["params"]["cmnd"] for c in get.call_args_list] == ["backlog"]
    plugin._reset_idle_timer.assert_called_once_with()
    assert messages(plugin)[-1]["timeout_value"] is None


def get_request(**args):
    return types.SimpleNamespace(args=args)


def test_api_get_requires_view_permission(make_plugin, app, permissions):
    permissions.PLUGIN_TASMOTA_VIEW.can.return_value = False

    assert make_plugin().on_api_get(get_request()).status_code == 403


def test_api_get_returns_graph_data(make_plugin, app, permissions, databases):
    plugin = make_plugin()
    plugin.energy_db_path, plugin.sensor_db_path = databases
    with closing(sqlite3.connect(databases[0])) as db, db:
        db.execute(
            "INSERT INTO energy_data(ip, idx, timestamp, current, power, total) "
            "VALUES('10.0.0.7', '1', '2024-01-01 10:00:00', 0.5, 50, 1.5)"
        )

    response = plugin.on_api_get(
        get_request(getEnergyData="1", start_date="2024-01-01", end_date="2024-01-02")
    )

    data = json.loads(response.get_data(as_text=True))
    assert data["energy_data"] == [
        ["10.0.0.7:1", "2024-01-01 10:00:00", "0.5", "50.0", "1.5"]
    ]
    assert data["sensor_data"] == []


def test_api_get_checks_status_or_returns_nothing(make_plugin, app, permissions):
    plugin = make_plugin()
    plugin.check_status = mock.Mock(return_value={"currentState": "on"})

    response = plugin.on_api_get(get_request(checkStatus="1", ip="a", idx="1"))

    assert json.loads(response.get_data(as_text=True)) == {"currentState": "on"}
    plugin.check_status.assert_called_once_with("a", "1")
    assert plugin.on_api_get(get_request()) is None
